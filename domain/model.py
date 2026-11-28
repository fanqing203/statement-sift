"""Shared model for Statement Sift. Every mechanism (ingest, clean, ratios,
DuPont, trends, red flags, brief) reads and writes THIS vocabulary — a
StatementTable whose every cell carries a provenance status, plus the
CleanReport change log. Confidence is never invented downstream: a ratio or
flag can only be as trustworthy as the worst cell it consumed, and that
worst-cell logic lives here so all mechanisms share it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ------------------------------------------------------------ canonical fields
# statement: income | balance | cashflow. Order = display order.
FIELDS: "Dict[str, Dict[str, str]]" = {
    "revenue":            {"en": "Revenue",              "zh": "营业收入",   "statement": "income"},
    "cogs":               {"en": "Cost of goods sold",   "zh": "营业成本",   "statement": "income"},
    "gross_profit":       {"en": "Gross profit",         "zh": "毛利润",     "statement": "income"},
    "selling_expense":    {"en": "Selling expense",      "zh": "销售费用",   "statement": "income"},
    "admin_expense":      {"en": "Admin expense",        "zh": "管理费用",   "statement": "income"},
    "sga_expense":        {"en": "SG&A expense",         "zh": "销售及管理费用", "statement": "income"},
    "finance_expense":    {"en": "Finance expense",      "zh": "财务费用",   "statement": "income"},
    "interest_expense":   {"en": "Interest expense",     "zh": "利息费用",   "statement": "income"},
    "operating_profit":   {"en": "Operating profit",     "zh": "营业利润",   "statement": "income"},
    "pretax_income":      {"en": "Pretax income",        "zh": "利润总额",   "statement": "income"},
    "tax_expense":        {"en": "Income tax",           "zh": "所得税费用", "statement": "income"},
    "net_income":         {"en": "Net income",           "zh": "归母净利润", "statement": "income"},
    "depreciation":       {"en": "Depreciation & amort.", "zh": "折旧与摊销", "statement": "income"},
    "cash":               {"en": "Cash & equivalents",   "zh": "货币资金",   "statement": "balance"},
    "receivables":        {"en": "Receivables",          "zh": "应收账款",   "statement": "balance"},
    "inventory":          {"en": "Inventory",            "zh": "存货",       "statement": "balance"},
    "current_assets":     {"en": "Current assets",       "zh": "流动资产合计", "statement": "balance"},
    "ppe":                {"en": "PP&E (net)",           "zh": "固定资产",   "statement": "balance"},
    "total_assets":       {"en": "Total assets",         "zh": "资产总计",   "statement": "balance"},
    "short_term_debt":    {"en": "Short-term debt",      "zh": "短期借款",   "statement": "balance"},
    "current_liabilities": {"en": "Current liabilities", "zh": "流动负债合计", "statement": "balance"},
    "long_term_debt":     {"en": "Long-term debt",       "zh": "长期借款",   "statement": "balance"},
    "total_liabilities":  {"en": "Total liabilities",    "zh": "负债合计",   "statement": "balance"},
    "equity":             {"en": "Shareholders' equity", "zh": "股东权益合计", "statement": "balance"},
    "ocf":                {"en": "Operating cash flow",  "zh": "经营活动现金流净额", "statement": "cashflow"},
    "capex":              {"en": "Capital expenditure",  "zh": "资本开支",   "statement": "cashflow"},
}

# 辅助科目：参与行业先验规则，但不计入 L0–L3 的「已映射科目数」，
# 避免为行业判断额外塞字段就抬高数据层级。
AUX_FIELDS: "Dict[str, Dict[str, str]]" = {
    "advance_receipts": {"en": "Advance receipts", "zh": "预收款项", "statement": "balance"},
    "long_term_deferred": {"en": "Long-term deferred expenses", "zh": "长摊待摊费用", "statement": "balance"},
}

# Cell provenance statuses, worst-first for downgrade logic.
STATUS_ORDER = ["missing", "imputed", "measured"]


# ------------------------------------------------------------------- periods
_QUARTER_MONTH = {3: 1, 6: 2, 9: 3, 12: 0}  # month-end -> quarter; 12 = FY


@dataclass
class Period:
    raw: str
    year: int
    quarter: int  # 0 = full year, 1..4 = quarter
    label: str = ""

    def __post_init__(self):
        if not self.label:
            self.label = str(self.year) if self.quarter == 0 else f"{self.year}Q{self.quarter}"

    @property
    def sort_key(self) -> Tuple[int, int]:
        return (self.year, self.quarter if self.quarter else 5)

    @property
    def end_position(self) -> float:
        """Calendar end of the period in years (2023Q1 -> 2023.25,
        2023Q4 and FY2023 both -> 2024.0). Used for annualizing CAGR."""
        months = self.quarter * 3 if self.quarter else 12
        return self.year + months / 12.0

    def to_dict(self) -> Dict[str, Any]:
        return {"raw": self.raw, "year": self.year, "quarter": self.quarter,
                "label": self.label}


def periods_adjacent(prev: Period, cur: Period) -> bool:
    """True when cur is a comparable neighbour of prev: the same quarter one
    year later, or the next quarter inside the same year. A FY next to a
    quarter of the same year is annual-vs-quarter, so never comparable."""
    if prev.quarter == cur.quarter and cur.year - prev.year == 1:
        return True
    if prev.quarter > 0 and cur.quarter > 0 and cur.year == prev.year:
        return cur.quarter - prev.quarter == 1
    return False


_PERIOD_PATTERNS = [
    (re.compile(r"^(?:FY)?((?:19|20)\d{2})(?:年报|年度|年|A)?$"), "fy"),
    (re.compile(r"^((?:19|20)\d{2})\s*[Hh]([12])$"), "hnum"),
    (re.compile(r"^((?:19|20)\d{2})\s*年\s*(\d{1,2})\s*[-–—~至到]\s*(\d{1,2})\s*月$"),
     "cumulative"),
    (re.compile(r"^((?:19|20)\d{2})[-/.年]\s*(\d{1,2})(?:[-/.月]\s*(\d{1,2})日?)?$"), "date"),
    (re.compile(r"^((?:19|20)\d{2})\s*[Qq]([1-4])$"), "quarter"),
    (re.compile(r"^((?:19|20)\d{2})\s*年?\s*第\s*([1-4])\s*季度$"), "quarter"),
    (re.compile(r"^((?:19|20)\d{2})年?(一|二|三)季报$"), "cnq"),
    (re.compile(r"^((?:19|20)\d{2})年?(?:中报|半年报)$"), "half"),
]
_CN_Q = {"一": 1, "二": 2, "三": 3}


def parse_period(raw: str) -> Optional[Period]:
    """Recognize 2023 / 2023-12-31 / 2023年报 / 2023Q3 / 2023三季报 / FY2023,
    plus timestamps (2023-12-31 00:00:00), 2023H1/H2 and 2023年1-9月."""
    text = str(raw or "").strip().replace("　", "")
    if not text:
        return None
    text = re.split(r"[\sT]", text, maxsplit=1)[0].strip()
    if not text:
        return None
    for pattern, kind in _PERIOD_PATTERNS:
        match = pattern.match(text)
        if not match:
            continue
        year = int(match.group(1))
        if kind == "fy":
            return Period(raw=text, year=year, quarter=0)
        if kind == "hnum":
            return Period(raw=text, year=year,
                          quarter=2 if match.group(2) == "1" else 0)
        if kind == "cumulative":
            end_month = int(match.group(3))
            return Period(raw=text, year=year,
                          quarter=_QUARTER_MONTH.get(end_month, 0))
        if kind == "date":
            month = int(match.group(2))
            if month not in _QUARTER_MONTH:
                return Period(raw=text, year=year, quarter=0)
            return Period(raw=text, year=year, quarter=_QUARTER_MONTH[month])
        if kind == "quarter":
            return Period(raw=text, year=year, quarter=int(match.group(2)))
        if kind == "cnq":
            return Period(raw=text, year=year, quarter=_CN_Q[match.group(2)])
        if kind == "half":
            return Period(raw=text, year=year, quarter=2)
    return None


# ------------------------------------------------------------------ the table
@dataclass
class StatementTable:
    """periods sorted ascending; values[field][period_label] = float|None;
    status[field][period_label] = measured|imputed|missing."""
    periods: List[Period] = field(default_factory=list)
    values: Dict[str, Dict[str, Optional[float]]] = field(default_factory=dict)
    status: Dict[str, Dict[str, str]] = field(default_factory=dict)
    notes: Dict[str, Dict[str, str]] = field(default_factory=dict)

    @property
    def period_labels(self) -> List[str]:
        return [p.label for p in self.periods]

    def set(self, fieldname: str, period: str, value: Optional[float],
            status: str = "measured", note: str = "") -> None:
        self.values.setdefault(fieldname, {})[period] = value
        self.status.setdefault(fieldname, {})[period] = status
        if note:
            self.notes.setdefault(fieldname, {})[period] = note

    def get(self, fieldname: str, period: str) -> Optional[float]:
        return (self.values.get(fieldname) or {}).get(period)

    def cell_status(self, fieldname: str, period: str) -> str:
        return (self.status.get(fieldname) or {}).get(period, "missing")

    def has(self, fieldname: str, period: str) -> bool:
        return self.get(fieldname, period) is not None

    def fields_present(self) -> List[str]:
        return [f for f in FIELDS if any(v is not None for v in
                                         (self.values.get(f) or {}).values())]

    def worst_status(self, pairs: List[Tuple[str, str]]) -> str:
        """The weakest provenance among (field, period) cells — shared
        confidence logic every downstream mechanism uses."""
        worst = "measured"
        for fieldname, period in pairs:
            status = self.cell_status(fieldname, period)
            if STATUS_ORDER.index(status) < STATUS_ORDER.index(worst):
                worst = status
        return worst

    def to_dict(self) -> Dict[str, Any]:
        return {"periods": [p.to_dict() for p in self.periods],
                "values": self.values, "status": self.status}


# ---------------------------------------------------------------- clean audit
@dataclass
class CleanAction:
    kind: str          # unit-hint | unit-suffix | percent | parens-negative |
                       # comma-strip | fullwidth | imputed | missing |
                       # malformed | duplicate-dropped | outlier-flag | transpose
    field: str         # canonical field or raw column name
    period: str        # period label or "*"
    original: str
    result: str
    note: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"kind": self.kind, "field": self.field, "period": self.period,
                "original": self.original, "result": self.result, "note": self.note}


@dataclass
class CleanReport:
    orientation: str = "periods-as-rows"
    transposed: bool = False
    orientation_score: str = ""
    unit_hint: str = ""
    unit_multiplier: float = 1.0
    delimiter: str = ","
    mapped: Dict[str, str] = field(default_factory=dict)     # raw -> canonical
    unmapped: List[str] = field(default_factory=list)
    actions: List[CleanAction] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    rows_total: int = 0
    periods_kept: int = 0

    def add(self, kind: str, fieldname: str, period: str, original: Any,
            result: Any, note: str = "") -> None:
        if len(self.actions) < 600:  # bound the log, never the counting
            self.actions.append(CleanAction(kind, fieldname, period,
                                            str(original)[:80], str(result)[:80],
                                            note[:160]))
        self.counts[kind] = self.counts.get(kind, 0) + 1

    def __post_init__(self):
        self.counts: Dict[str, int] = {}

    def to_dict(self) -> Dict[str, Any]:
        return {"orientation": self.orientation, "transposed": self.transposed,
                "orientation_score": self.orientation_score,
                "unit_hint": self.unit_hint,
                "unit_multiplier": self.unit_multiplier,
                "delimiter": self.delimiter, "mapped": self.mapped,
                "unmapped": self.unmapped, "warnings": self.warnings,
                "rows_total": self.rows_total, "periods_kept": self.periods_kept,
                "counts": self.counts,
                "actions": [a.to_dict() for a in self.actions]}


# -------------------------------------------------------------------- ratios
@dataclass
class RatioValue:
    key: str
    label: str
    family: str
    period: str
    value: Optional[float]
    formula: str
    inputs: Dict[str, Any] = field(default_factory=dict)
    status: str = "measured"   # measured | estimated | unavailable
    note: str = ""
    percent: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "label": self.label, "family": self.family,
                "period": self.period, "value": self.value,
                "formula": self.formula, "inputs": self.inputs,
                "status": self.status, "note": self.note, "percent": self.percent}


# ----------------------------------------------------------------- red flags
@dataclass
class FlagRecord:
    flag_id: str
    rule: str
    citation: str
    severity: str            # low | medium | high
    confidence: str          # high | medium | low | not-evaluable
    triggered: bool
    summary: str
    detail: str
    periods: List[str] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)
    counterfactual: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.flag_id, "rule": self.rule, "citation": self.citation,
                "severity": self.severity, "confidence": self.confidence,
                "triggered": self.triggered, "summary": self.summary,
                "detail": self.detail, "periods": self.periods,
                "evidence": self.evidence, "counterfactual": self.counterfactual}


# -------------------------------------------------------------------- config
DEFAULT_CONFIG: Dict[str, Any] = {
    "avg_balances": True,          # efficiency turnovers use avg(t-1, t)
    "iqr_k": 1.5,
    "yoy_jump_pct": 300.0,         # |YoY| beyond this -> outlier flag
    "receivable_gap_pp": 10.0,     # receivables growth minus revenue growth
    "inventory_gap_pp": 10.0,
    "margin_drop_pp": 3.0,
    "leverage_jump_pp": 10.0,
    "ocf_ni_periods": 2,           # consecutive periods for persistence
    "beneish_threshold": -1.78,
}


def merged_config(overrides: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    config = dict(DEFAULT_CONFIG)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_CONFIG:
            continue
        try:
            if isinstance(DEFAULT_CONFIG[key], bool):
                config[key] = bool(value)
            elif isinstance(DEFAULT_CONFIG[key], (int, float)):
                config[key] = float(value)
        except (TypeError, ValueError):
            pass
    return config
