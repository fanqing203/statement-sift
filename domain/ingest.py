"""Ingest: turn a pasted/uploaded CSV, TSV or JSON export into an oriented
grid with headers mapped to canonical statement fields.

The synonyms table is data-driven (zh/en broker variants -> canonical field)
and user-extensible: a field_map passed with the request overrides any auto
mapping. Orientation (periods-as-rows vs periods-as-columns) is detected by
scoring where the statement-item names live, and the losing hypothesis is
recorded so the decision is auditable.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple

from .model import AUX_FIELDS, FIELDS, parse_period

# ------------------------------------------------------- synonyms (data-driven)
SYNONYMS: Dict[str, List[str]] = {
    "revenue": ["营业收入", "营业总收入", "主营业务收入", "revenue", "total revenue",
                "sales", "net sales", "operating revenue", "turnover"],
    "cogs": ["营业成本", "主营业务成本", "cogs", "cost of goods sold",
             "cost of revenue", "cost of sales"],
    "gross_profit": ["毛利润", "毛利", "gross profit", "gross margin amount"],
    "selling_expense": ["销售费用", "selling expense", "selling expenses"],
    "admin_expense": ["管理费用", "admin expense", "administrative expense",
                      "general and administrative", "g&a"],
    "sga_expense": ["销售及管理费用", "销售和管理费用", "sga", "sg&a", "sga expense",
                    "selling general and administrative"],
    "finance_expense": ["财务费用", "finance expense", "financial expense"],
    "interest_expense": ["利息费用", "利息支出", "interest expense", "interest paid"],
    "operating_profit": ["营业利润", "operating profit", "operating income", "ebit"],
    "pretax_income": ["利润总额", "税前利润", "pretax income", "income before tax",
                      "profit before tax", "ebt"],
    "tax_expense": ["所得税费用", "所得税", "income tax", "tax expense",
                    "income tax expense"],
    "net_income": ["净利润", "归母净利润", "归属于母公司股东的净利润",
                   "归属于母公司所有者的净利润", "net income", "net profit",
                   "profit for the year", "net earnings"],
    "depreciation": ["折旧与摊销", "折旧和摊销", "折旧摊销", "折旧",
                     "depreciation", "depreciation and amortization", "d&a",
                     "depreciation & amortization"],
    "cash": ["货币资金", "现金及现金等价物", "cash", "cash and equivalents",
             "cash and cash equivalents"],
    "receivables": ["应收账款", "应收票据及应收账款", "receivables",
                    "accounts receivable", "trade receivables"],
    "inventory": ["存货", "inventory", "inventories"],
    "current_assets": ["流动资产合计", "流动资产", "current assets",
                       "total current assets"],
    "ppe": ["固定资产", "固定资产净额", "ppe", "pp&e", "property plant and equipment",
            "net ppe", "fixed assets"],
    "total_assets": ["资产总计", "总资产", "资产合计", "total assets"],
    "short_term_debt": ["短期借款", "short-term debt", "short term debt",
                        "short-term borrowings"],
    "current_liabilities": ["流动负债合计", "流动负债", "current liabilities",
                            "total current liabilities"],
    "long_term_debt": ["长期借款", "long-term debt", "long term debt",
                       "long-term borrowings"],
    "total_liabilities": ["负债合计", "总负债", "total liabilities"],
    "equity": ["股东权益合计", "所有者权益合计", "所有者权益", "归属于母公司股东权益",
               "equity", "shareholders equity", "total equity",
               "stockholders equity"],
    "ocf": ["经营活动产生的现金流量净额", "经营活动现金流净额", "经营现金流",
            "ocf", "operating cash flow", "cash from operations",
            "net cash from operating activities"],
    "capex": ["购建固定资产无形资产和其他长期资产支付的现金", "资本开支", "资本支出",
              "capex", "capital expenditure", "capital expenditures",
              "purchase of ppe"],
    # 行业先验辅助科目：不计入数据层级字段数，只在行业规则中读取。
    "advance_receipts": ["预收款项", "预收账款", "合同负债", "advance receipts",
                          "advances from customers", "contract liabilities"],
    "long_term_deferred": ["长摊待摊费用", "长期待摊费用", "长期待摊费用净额",
                            "long term deferred expenses", "long-term deferred expenses"],
}

# Broad aliases are matched only when no strict alias of the same canonical
# field appears anywhere in the table. A Chinese income statement lists
# 营业总成本 (costs + taxes + period expenses) before 其中：营业成本 (COGS);
# letting the broad label win would silently understate gross margin.
BROAD_SYNONYMS: Dict[str, List[str]] = {
    "cogs": ["营业总成本", "营业成本合计", "总成本"],
}

# "Total" vs "attributable to the parent" variants both map to one canonical
# field, so a column-level total and a parent-level total can otherwise be
# conflated without a word of warning. When both forms appear, ingest reports
# which one the mapping actually used.
CALIBER_GROUPS: Dict[str, Dict[str, Any]] = {
    "net_income": {
        "total": ["净利润", "net income", "net profit", "profit for the year",
                  "net earnings"],
        "parent": ["归母净利润", "归属于母公司股东的净利润",
                   "归属于母公司所有者的净利润",
                   "net income attributable to parent",
                   "net profit attributable to parent",
                   "net income attributable to shareholders"],
        "zh_total": "净利润", "zh_parent": "归母净利润",
    },
    "equity": {
        "total": ["所有者权益合计", "股东权益合计", "所有者权益", "equity",
                  "shareholders equity", "stockholders equity", "total equity"],
        "parent": ["归属于母公司股东权益",
                   "equity attributable to parent",
                   "equity attributable to owners of the parent"],
        "zh_total": "所有者权益合计", "zh_parent": "归属于母公司股东权益",
    },
}

PERIOD_HEADERS = ["报告期", "报表日期", "报告日期", "日期", "期间", "年度", "period",
                  "date", "fiscal period", "fiscal year", "report date", "year"]

# Broker presets add nothing exotic today but keep the hook data-driven.
PRESET_EXTRA: Dict[str, Dict[str, List[str]]] = {
    "ths": {"net_income": ["扣非净利润前净利润"]},          # 同花顺
    "eastmoney": {"ocf": ["经营性现金流量净额"]},           # 东方财富
    "auto": {},
}

_UNIT_SUFFIX_RE = re.compile(r"[（(]([^）)]*(?:元|美元|人民币)[^）)]*)[）)]\s*$")


def normalize_header(raw: str) -> str:
    """NFKC-fold, lowercase, strip unit parentheticals and separators."""
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().lower()
    text = _UNIT_SUFFIX_RE.sub("", text)
    text = re.sub(r"[\s:：_\-/·、]+", " ", text).strip()
    return text


def _lookup_tables(preset: str) -> Tuple[Dict[str, str], Dict[str, str],
                                          List[str]]:
    lookup: Dict[str, str] = {}
    for canonical, variants in SYNONYMS.items():
        for variant in variants:
            lookup[normalize_header(variant)] = canonical
    for canonical, variants in PRESET_EXTRA.get(preset, {}).items():
        for variant in variants:
            lookup[normalize_header(variant)] = canonical
    broad: Dict[str, str] = {}
    for canonical, variants in BROAD_SYNONYMS.items():
        for variant in variants:
            broad[normalize_header(variant)] = canonical
    period_keys = [normalize_header(h) for h in PERIOD_HEADERS]
    return lookup, broad, period_keys


def _match_with_priority(header: str, preset: str = "auto"
                         ) -> Tuple[Optional[str], int]:
    """(canonical, priority): 0 = exact/strict alias, 1 = broad fallback,
    2 = no match. Broad aliases rank below every strict alias."""
    lookup, broad, period_keys = _lookup_tables(preset)
    norm = normalize_header(header)
    if not norm:
        return None, 2
    if norm in period_keys:
        return "__period__", 0
    if norm in lookup:
        return lookup[norm], 0
    compact = norm.replace(" ", "")
    for key, canonical in lookup.items():
        if key.replace(" ", "") == compact:
            return canonical, 0
    if norm in broad:
        return broad[norm], 1
    for key, canonical in broad.items():
        if key.replace(" ", "") == compact:
            return canonical, 1
    return None, 2


def match_field(header: str, preset: str = "auto") -> Optional[str]:
    return _match_with_priority(header, preset)[0]


# --------------------------------------------------------------- raw parsing
class IngestError(ValueError):
    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.hint = hint


def _sniff_delimiter(first_line: str) -> str:
    counts = {"\t": first_line.count("\t"), ";": first_line.count(";"),
              ",": first_line.count(",")}
    return max(counts, key=lambda k: (counts[k], k == ","))


def _grid_from_json(data: Any) -> List[List[str]]:
    if isinstance(data, dict) and "columns" in data and "rows" in data:
        grid = [[str(c) for c in data["columns"]]]
        for row in data["rows"]:
            grid.append([("" if c is None else str(c)) for c in row])
        return grid
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        headers: List[str] = []
        for row in data:
            for key in row:
                if key not in headers:
                    headers.append(key)
        grid = [headers]
        for row in data:
            grid.append([("" if row.get(h) is None else str(row.get(h)))
                         for h in headers])
        return grid
    raise IngestError("bad_json_shape", "JSON must be a list of objects or "
                      "{columns, rows}.", "Export the table again or paste CSV.")


def parse_grid(content: str) -> Tuple[List[List[str]], str]:
    """Raw text -> rectangular grid of strings + the delimiter used."""
    text = (content or "").lstrip("﻿").strip()
    if not text:
        raise IngestError("empty_input", "The file or paste is empty.",
                          "Export the statement table again and retry.")
    if text[0] in "[{":
        try:
            return _grid_from_json(json.loads(text)), "json"
        except json.JSONDecodeError:
            raise IngestError("bad_json", "Input looks like JSON but does not "
                              "parse.", "Check for truncation, or paste CSV.")
    first_line = text.splitlines()[0]
    delimiter = _sniff_delimiter(first_line)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    grid = [[cell.strip() for cell in row] for row in reader if any(
        cell.strip() for cell in row)]
    if not grid:
        raise IngestError("empty_input", "No non-empty rows found.",
                          "The export contains no data rows.")
    # Rows are deliberately left ragged: the header width is the reference and
    # _repair_row_widths() reconciles the rest. Padding everything to the
    # widest row up front would hide exactly the unquoted-thousands damage
    # this repair exists to undo.
    return grid, {"\t": "tab", ";": ";", ",": ","}[delimiter]


# Unquoted thousands ("1,200") arrive as two CSV fields, so a data row can be
# wider than the header. Merge surplus fragments back only when the merged
# text is a well-formed comma-grouped number; anything else is marked
# malformed so a wrong number can never be emitted silently.
ROW_WIDTH_MARKER = "列数与表头不符"
_COMMA_NUMBER_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


def _apply_boundaries(cells: List[str], chosen: Tuple[int, ...]
                      ) -> Optional[List[str]]:
    """Merge cell i with i+1 wherever boundary i is chosen. Every run of
    merged cells must form a well-formed comma-grouped number."""
    chosen_set = set(chosen)
    out: List[str] = []
    current = cells[0]
    merged_group = False
    for i in range(1, len(cells)):
        if (i - 1) in chosen_set:
            current = current + "," + cells[i]
            merged_group = True
        else:
            if merged_group and not _COMMA_NUMBER_RE.match(current):
                return None
            out.append(current)
            current = cells[i]
            merged_group = False
    if merged_group and not _COMMA_NUMBER_RE.match(current):
        return None
    out.append(current)
    return out


def _merge_surplus(cells: List[str], width: int) -> Optional[List[str]]:
    """Find a merge that reduces the row to the header width. Combinations are
    tried leftmost-first, so the earliest plausible thousands boundary wins."""
    surplus = len(cells) - width
    if surplus <= 0 or surplus > 8 or len(cells) > 40:
        return None
    for chosen in combinations(range(len(cells) - 1), surplus):
        merged = _apply_boundaries(cells, chosen)
        if merged is not None and len(merged) == width:
            return merged
    return None


def _repair_row_widths(grid: List[List[str]], strict_commas: bool
                       ) -> List[List[str]]:
    """Reconcile every row to the header width.

    strict_commas=True (comma-delimited CSV): surplus cells are merged back
    when they form comma-grouped numbers; otherwise the whole row is replaced
    by a malformed marker so no value from it can be read as data.
    Trailing empty cells (an export's dangling delimiter) are dropped first.
    """
    if not grid:
        return grid
    header = list(grid[0])
    while len(header) > 1 and not header[-1].strip():
        header.pop()  # a dangling delimiter widens the reference column count
    width = len(header)
    repaired: List[List[str]] = [header]
    for row in grid[1:]:
        row = list(row)
        while len(row) > width and not row[-1].strip():
            row.pop()
        if len(row) > width and strict_commas:
            merged = _merge_surplus(row, width)
            if merged is not None:
                repaired.append(merged)
                continue
            marker = "%s(%s)" % (ROW_WIDTH_MARKER, "|".join(row))
            repaired.append([marker] * width)
            continue
        repaired.append((row + [""] * width)[:width])
    return repaired


# --------------------------------------------------- unit hint + orientation
_UNIT_HINT_RE = re.compile(
    r"单位\s*[:：]?\s*(?:人民币)?\s*(百万元|万元|亿元|千元|元)")
_UNIT_PAREN_RE = re.compile(
    r"[（(]\s*(?:人民币)?\s*(百万元|万元|亿元|千元|元)\s*[）)]")
UNIT_MULTIPLIERS = {"元": 1.0, "千元": 1e3, "万元": 1e4, "百万元": 1e6, "亿元": 1e8}


def extract_unit_hint(grid: List[List[str]]) -> Tuple[List[List[str]], str, float]:
    """Find a 单位:万元-style hint anywhere; drop rows that carry ONLY the hint.
    An explicit banner wins; failing that, a header/unit parenthetical such as
    ＂营业收入(万元)＂ supplies the multiplier."""
    hint, multiplier = "", 1.0
    kept: List[List[str]] = []
    for row in grid:
        non_empty = [c for c in row if c]
        joined = " ".join(non_empty)
        match = _UNIT_HINT_RE.search(joined)
        if match and not hint:
            hint = match.group(0)
            multiplier = UNIT_MULTIPLIERS[match.group(1)]
        if match and len(non_empty) <= 2 and all(
                _UNIT_HINT_RE.search(c) or not re.search(r"\d", c) for c in non_empty):
            continue  # a pure banner row like "单位:万元" — drop it
        kept.append(row)
    if not hint:
        for row in kept:
            alt = _UNIT_PAREN_RE.search(" ".join(c for c in row if c))
            if alt:
                hint = alt.group(0)
                multiplier = UNIT_MULTIPLIERS[alt.group(1)]
                break
    return kept, hint, multiplier


def _score_axis(labels: List[str], preset: str) -> Tuple[int, int]:
    """(field-synonym matches, period-like matches) for a run of labels."""
    fields_hit = sum(1 for label in labels
                     if match_field(label, preset) not in (None, "__period__"))
    periods_hit = sum(1 for label in labels if parse_period(label) is not None)
    return fields_hit, periods_hit


def detect_orientation(grid: List[List[str]], preset: str = "auto"
                       ) -> Tuple[List[List[str]], bool, str]:
    """Return (grid oriented periods-as-rows, transposed?, score note)."""
    header_row = grid[0]
    first_col = [row[0] for row in grid]
    row_fields, row_periods = _score_axis(header_row, preset)
    col_fields, col_periods = _score_axis(first_col, preset)
    note = (f"header-row fields={row_fields} periods={row_periods}; "
            f"first-column fields={col_fields} periods={col_periods}")
    transpose = (col_fields > row_fields) or (
        col_fields == row_fields and row_periods > col_periods and col_fields > 0)
    if transpose:
        grid = [list(col) for col in zip(*grid)]
    return grid, transpose, note


def map_headers(headers: List[str], preset: str,
                user_map: Optional[Dict[str, str]] = None
                ) -> Tuple[Dict[int, str], Optional[int], List[str]]:
    """Column index -> canonical field; find the period column; unmapped list.
    user_map (raw header -> canonical, or "" to force-unmap) overrides auto."""
    user_map = user_map or {}
    norm_user = {normalize_header(k): v for k, v in user_map.items()}

    def resolve(header: str) -> Tuple[Optional[str], bool, int]:
        norm = normalize_header(header)
        if norm in norm_user:
            return norm_user[norm] or "", True, 0
        canonical, priority = _match_with_priority(header, preset)
        return canonical, False, priority

    period_col: Optional[int] = None
    for idx, header in enumerate(headers):     # explicit period header first
        canonical, overridden, _ = resolve(header)
        if canonical == "__period__" and not overridden:
            period_col = idx
            break
    # First pass collects every claim with its alias priority; winners are
    # then chosen per field (strict beats broad, ties keep the earliest
    # column), so column order can never hand `cogs` to 营业总成本 while a
    # 营业成本 column exists later in the sheet.
    claims: List[Tuple[int, str, str, int]] = []
    for idx, header in enumerate(headers):
        if idx == period_col:
            continue
        canonical, _, priority = resolve(header)
        if canonical == "__period__":
            canonical = None                   # a second period column: ignore
        if canonical and (canonical in FIELDS or canonical in AUX_FIELDS):
            claims.append((idx, header, canonical, priority))
        elif header.strip():
            claims.append((idx, header, "", 2))
    winners: Dict[str, Tuple[int, int]] = {}   # canonical -> (priority, idx)
    for idx, _, canonical, priority in claims:
        if not canonical:
            continue
        best = winners.get(canonical)
        if best is None or (priority, idx) < best:
            winners[canonical] = (priority, idx)
    mapping: Dict[int, str] = {}
    unmapped: List[str] = []
    for idx, header, canonical, _ in claims:
        if not canonical or winners[canonical][1] != idx:
            unmapped.append(header)            # unmapped or losing duplicate
            continue
        mapping[idx] = canonical
    return mapping, period_col, unmapped


def detect_caliber_conflicts(headers: List[str],
                             chosen: Optional[Dict[str, str]] = None
                             ) -> List[str]:
    """Warn when a total-basis and a parent-basis column for the same field
    are both present. `chosen` maps canonical field -> raw header actually
    mapped, so the notice can name the caliber the numbers really use."""
    chosen = chosen or {}
    normalized = [(str(h), normalize_header(h)) for h in headers
                  if str(h).strip()]
    warnings: List[str] = []
    for fieldname, spec in CALIBER_GROUPS.items():
        total_keys = {normalize_header(x) for x in spec["total"]}
        parent_keys = {normalize_header(x) for x in spec["parent"]}
        total_hits = [h for h, norm in normalized if norm in total_keys]
        parent_hits = [h for h, norm in normalized if norm in parent_keys]
        if not total_hits or not parent_hits:
            continue
        used = chosen.get(fieldname) or total_hits[0]
        used_is_parent = normalize_header(used) in parent_keys
        warnings.append(
            "同时检测到%s与%s，已选用%s口径；%s口径被忽略（实际使用列：%s）"
            % (spec["zh_total"], spec["zh_parent"],
               "归母" if used_is_parent else "总额",
               "总额" if used_is_parent else "归母", used))
    return warnings


def orient_and_map(content: str, preset: str = "auto",
                   user_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Full ingest front half. Returns a dict the cleaner consumes:
    {headers, rows, mapping, period_col, unmapped, transposed, orientation_note,
     unit_hint, unit_multiplier, delimiter}"""
    grid, delimiter = parse_grid(content)
    grid, hint, multiplier = extract_unit_hint(grid)
    if not grid:
        raise IngestError("empty_input", "Only a unit banner was found — no "
                          "data rows.", "The export contains no statement rows.")
    grid = _repair_row_widths(grid, strict_commas=(delimiter == ","))
    grid, transposed, note = detect_orientation(grid, preset)
    headers = grid[0]
    rows = grid[1:]
    if not rows:
        raise IngestError("no_data_rows", "A header row was found but no data "
                          "rows.", "Each period must be one row (or one column "
                          "in the transposed layout).")
    mapping, period_col, unmapped = map_headers(headers, preset, user_map)
    norm_user = {normalize_header(k) for k in (user_map or {})}
    broad_aliases: Dict[str, str] = {}
    for idx, canonical in mapping.items():
        if normalize_header(headers[idx]) in norm_user:
            continue                            # explicit user choice, not auto
        matched, priority = _match_with_priority(headers[idx], preset)
        if priority == 1 and matched == canonical:
            broad_aliases[headers[idx]] = canonical
    if period_col is None:
        # look for any unmapped column whose cells parse as periods
        for idx in range(len(headers)):
            if idx in mapping:
                continue
            hits = sum(1 for row in rows if parse_period(row[idx]))
            if hits >= max(1, len(rows) // 2):
                period_col = idx
                if headers[idx].strip() and headers[idx] in unmapped:
                    unmapped.remove(headers[idx])
                break
    chosen = {canon: headers[idx] for idx, canon in mapping.items()
              if idx < len(headers)}
    caliber_warnings = detect_caliber_conflicts(headers, chosen)
    return {"headers": headers, "rows": rows, "mapping": mapping,
            "period_col": period_col, "unmapped": unmapped,
            "broad_aliases": broad_aliases,
            "caliber_warnings": caliber_warnings,
            "transposed": transposed, "orientation_note": note,
            "unit_hint": hint, "unit_multiplier": multiplier,
            "delimiter": delimiter, "preset": preset}
