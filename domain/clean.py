# -*- coding: utf-8 -*-
"""Cleaner: raw mapped grid -> StatementTable + CleanReport.

Every transformation is logged as a CleanAction: unit multipliers (万/亿 and
"单位:万元" banners), per-cell suffixes ("1.2亿"), percent strings,
parenthesised negatives, full-width digits, comma strips, duplicate periods,
derivable imputations (gross_profit = revenue - cogs), and IQR/YoY outlier
flags. Nothing is silently changed: the decision record prints this log.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .ingest import orient_and_map
from .model import (FIELDS, CleanReport, Period, StatementTable, merged_config,
                    parse_period)

_FULLWIDTH = str.maketrans("０１２３４５６７８９．－（）％，", "0123456789.-()%,")
_SUFFIX = {"万": 1e4, "萬": 1e4, "亿": 1e8, "億": 1e8, "千": 1e3, "百万": 1e6}
_SUFFIX_ORDERED = sorted(_SUFFIX.items(), key=lambda kv: len(kv[0]), reverse=True)
_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_DATE_LIKE_RE = re.compile(r"(?:19|20)\d{2}\s*[-/.年]\s*\d{1,2}")

# Fields that can be derived when missing; (target, formula, inputs)
_DERIVABLE = [
    ("gross_profit", "revenue - cogs", ("revenue", "cogs"),
     lambda r, c: r - c),
    ("sga_expense", "selling_expense + admin_expense",
     ("selling_expense", "admin_expense"), lambda s, a: s + a),
    ("total_liabilities", "total_assets - equity", ("total_assets", "equity"),
     lambda t, e: t - e),
    ("equity", "total_assets - total_liabilities",
     ("total_assets", "total_liabilities"), lambda t, l: t - l),
    ("pretax_income", "net_income + tax_expense", ("net_income", "tax_expense"),
     lambda n, t: n + t),
]


def parse_cell(raw: Any, report: CleanReport, fieldname: str,
               period: str, multiplier: float) -> Optional[float]:
    """One cell -> float with the full forensic trail. None = missing."""
    text = str(raw if raw is not None else "").strip()
    if not text or text in ("-", "--", "—", "－", "N/A", "n/a", "NA", "null",
                            "None", "nan"):
        return None
    original = text
    translated = text.translate(_FULLWIDTH)
    if translated != text:
        report.add("fullwidth", fieldname, period, text, translated)
        text = translated
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
        report.add("parens-negative", fieldname, period, original, "-" + text)
    if "," in text:
        stripped = text.replace(",", "")
        report.add("comma-strip", fieldname, period, text, stripped)
        text = stripped
    percent = False
    if text.endswith("%"):
        percent = True
        text = text[:-1].strip()
    suffix_mult = 1.0
    numeric = text[:-1].strip() if text.endswith("元") else text
    for suffix, mult in _SUFFIX_ORDERED:
        if numeric.endswith(suffix):
            suffix_mult = mult
            numeric = numeric[: -len(suffix)].strip()
            report.add("unit-suffix", fieldname, period, original,
                       numeric + "×" + str(int(mult)))
            break
    if not _NUM_RE.match(numeric):
        report.add("malformed", fieldname, period, original, "(dropped)",
                   "cell is not numeric after normalization")
        return None
    value = float(numeric)
    if negative:
        value = -value
    if percent:
        report.add("percent", fieldname, period, original, str(value / 100.0))
        return value / 100.0
    if suffix_mult != 1.0:
        return value * suffix_mult
    return value * multiplier


def build_table(content: str, preset: str = "auto",
                user_map: Optional[Dict[str, str]] = None,
                config: Optional[Dict[str, Any]] = None
                ) -> Tuple[StatementTable, CleanReport]:
    """Full clean pipeline. Raises IngestError on unusable input."""
    cfg = merged_config(config)
    front = orient_and_map(content, preset, user_map)
    report = CleanReport(
        orientation="periods-as-columns (auto-transposed)" if front["transposed"]
        else "periods-as-rows",
        transposed=front["transposed"],
        orientation_score=front["orientation_note"],
        unit_hint=front["unit_hint"],
        unit_multiplier=front["unit_multiplier"],
        delimiter=front["delimiter"],
        mapped={front["headers"][idx]: canon
                for idx, canon in front["mapping"].items()},
        unmapped=front["unmapped"],
        rows_total=len(front["rows"]))
    for header, canon in front.get("broad_aliases", {}).items():
        if canon == "cogs":
            report.warnings.append(
                f"cogs 使用了{header}（含税金及附加与期间费用），毛利率可能被低估")
    if front["transposed"]:
        report.add("transpose", "*", "*", "periods were columns",
                   "grid transposed", front["orientation_note"])
    if front["unit_hint"]:
        report.add("unit-hint", "*", "*", front["unit_hint"],
                   "×" + str(int(front["unit_multiplier"])))

    table = StatementTable()
    seen: Dict[str, int] = {}
    period_rows: List[Tuple[Period, List[str]]] = []
    for row in front["rows"]:
        raw_period = (row[front["period_col"]]
                      if front["period_col"] is not None and
                      front["period_col"] < len(row) else "")
        period = parse_period(str(raw_period).strip())
        if period is None:
            report.add("malformed", "period", "*", raw_period, "(row dropped)",
                       "unparseable period label")
            if _DATE_LIKE_RE.search(str(raw_period)):
                report.warnings.append(
                    "Period label %r looks like a date but was not recognized — "
                    "supported forms: 2023, 2023-12-31, 2023Q3, 2023H1, "
                    "2023年1-9月, 2023中报." % raw_period)
            continue
        if period.label in seen:
            report.add("duplicate-dropped", "period", period.label, raw_period,
                       "(kept first occurrence)")
            continue
        seen[period.label] = 1
        period_rows.append((period, row))

    period_rows.sort(key=lambda pr: pr[0].sort_key)
    table.periods = [p for p, _ in period_rows]
    report.periods_kept = len(table.periods)

    for period, row in period_rows:
        for idx, canon in front["mapping"].items():
            raw = row[idx] if idx < len(row) else ""
            value = parse_cell(raw, report, canon, period.label,
                               front["unit_multiplier"])
            if value is None:
                table.set(canon, period.label, None, "missing")
                report.add("missing", canon, period.label, raw, "(missing)")
            else:
                table.set(canon, period.label, value, "measured")

    _impute_derivable(table, report)
    _flag_outliers(table, report, cfg)
    _sanity_warnings(table, report)
    return table, report


def _impute_derivable(table: StatementTable, report: CleanReport) -> None:
    for target, formula, inputs, fn in _DERIVABLE:
        for label in table.period_labels:
            if table.has(target, label):
                continue
            args = [table.get(f, label) for f in inputs]
            if any(a is None for a in args):
                continue
            value = fn(*args)
            table.set(target, label, value, "imputed",
                      "derived: " + formula)
            report.add("imputed", target, label, "missing",
                       f"{value:.2f}", "derived from " + formula)


def _flag_outliers(table: StatementTable, report: CleanReport,
                   cfg: Dict[str, Any]) -> None:
    k = cfg["iqr_k"]
    jump = cfg["yoy_jump_pct"]
    for fieldname in table.fields_present():
        series = [(label, table.get(fieldname, label))
                  for label in table.period_labels
                  if table.get(fieldname, label) is not None]
        values = [v for _, v in series]
        if len(values) >= 4:
            ordered = sorted(values)
            q1 = ordered[len(ordered) // 4]
            q3 = ordered[(3 * len(ordered)) // 4]
            iqr = q3 - q1
            if iqr > 1e-9:
                lo, hi = q1 - k * iqr, q3 + k * iqr
                for label, value in series:
                    if value < lo or value > hi:
                        report.add("outlier-flag", fieldname, label,
                                   f"{value:.2f}",
                                   f"outside [{lo:.2f}, {hi:.2f}]",
                                   "IQR fence k=%.1f" % k)
        for (l0, v0), (l1, v1) in zip(series, series[1:]):
            if abs(v0) > 1e-9:
                yoy = (v1 - v0) / abs(v0) * 100.0
                if abs(yoy) > jump:
                    report.add("outlier-flag", fieldname, l1,
                               f"{v0:.2f} -> {v1:.2f}",
                               f"{yoy:+.0f}% vs prior",
                               "beyond ±%.0f%% period jump" % jump)


def _sanity_warnings(table: StatementTable, report: CleanReport) -> None:
    if not table.periods:
        report.warnings.append("No period rows survived cleaning.")
        return
    if len(table.periods) == 1:
        report.warnings.append("Single period only: trends, DuPont attribution "
                               "and several red flags are disabled.")
    if any(p.quarter in (2, 3) for p in table.periods):
        report.warnings.append(
            "检测到季度/中报累计数据（如 06-30、09-30）：本工具的增长率、CAGR、"
            "周转天数按独立单期处理，对累计口径会失真。建议改用年度数据，或理解"
            "这些指标为'累计差额'而非'单季环比'。")
    label = table.period_labels[-1]
    ta = table.get("total_assets", label)
    tl = table.get("total_liabilities", label)
    eq = table.get("equity", label)
    if ta is not None and tl is not None and eq is not None:
        gap = abs(ta - (tl + eq))
        if gap > 0.015 * max(abs(ta), 1.0):
            report.warnings.append(
                "Balance identity is off by %.1f%% in %s (assets != "
                "liabilities + equity) — check units or column mapping."
                % (gap / abs(ta) * 100.0, label))
    missing_core = [f for f in ("revenue", "net_income", "total_assets")
                    if not table.has(f, label)]
    if missing_core:
        report.warnings.append("Core fields missing in the latest period: "
                               + ", ".join(missing_core)
                               + " — many ratios will be unavailable.")
    if not table.has("ocf", label):
        report.warnings.append("Operating cash flow not mapped: cash-quality "
                               "ratios and the Beneish TATA input are off.")
