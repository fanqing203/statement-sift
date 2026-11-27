# -*- coding: utf-8 -*-
"""Trend engine: YoY/QoQ growth, CAGR (interval-correct), and common-size
statements (income lines as % of revenue, balance lines as % of assets)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .model import FIELDS, StatementTable, periods_adjacent


def growth_series(table: StatementTable, fieldname: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for prev_period, period in zip(table.periods, table.periods[1:]):
        # Only compare genuinely adjacent periods: a FY placed next to a
        # quarter of the same year is annual-vs-quarter, not period-over-period.
        if not periods_adjacent(prev_period, period):
            continue
        prev = table.get(fieldname, prev_period.label)
        cur = table.get(fieldname, period.label)
        growth = None
        if prev is not None and cur is not None and abs(prev) > 1e-9:
            growth = (cur - prev) / abs(prev) * 100.0
        out.append({"from": prev_period.label, "to": period.label,
                    "growth_pct": growth, "from_value": prev, "to_value": cur})
    return out


def cagr(table: StatementTable, fieldname: str) -> Optional[Dict[str, Any]]:
    series = [(period, table.get(fieldname, period.label))
              for period in table.periods
              if table.get(fieldname, period.label) is not None]
    if len(series) < 2:
        return None
    (first_period, first), (last_period, last) = series[0], series[-1]
    first_label, last_label = first_period.label, last_period.label
    if first <= 0 or last <= 0:
        return {"from": first_label, "to": last_label, "cagr_pct": None,
                "note": "CAGR needs positive endpoints; sign change present"}
    if (first_period.quarter == 0) != (last_period.quarter == 0):
        return {"from": first_label, "to": last_label, "cagr_pct": None,
                "note": "endpoints mix annual and quarterly periods — "
                        "CAGR not meaningful"}
    years = last_period.end_position - first_period.end_position
    if years <= 0:
        return {"from": first_label, "to": last_label, "cagr_pct": None,
                "note": "CAGR needs endpoints with a positive time span"}
    value = ((last / first) ** (1.0 / years) - 1.0) * 100.0
    return {"from": first_label, "to": last_label, "cagr_pct": value,
            "intervals": years,
            "note": "n = %g year interval(s), not data-point count" % years}


def trend_block(table: StatementTable) -> Dict[str, Any]:
    keys = ["revenue", "gross_profit", "operating_profit", "net_income",
            "ocf", "total_assets", "equity", "receivables", "inventory"]
    rows = []
    for key in keys:
        if key not in table.fields_present():
            continue
        rows.append({"field": key, "label": FIELDS[key]["en"],
                     "zh": FIELDS[key]["zh"],
                     "growth": growth_series(table, key),
                     "cagr": cagr(table, key)})
    return {"available": len(table.periods) >= 2, "rows": rows}


def common_size(table: StatementTable) -> Dict[str, Any]:
    """Vertical analysis: income vs revenue, balance vs total assets."""
    income_rows, balance_rows = [], []
    for fieldname, meta in FIELDS.items():
        if fieldname not in table.fields_present():
            continue
        base_field = "revenue" if meta["statement"] == "income" else \
            "total_assets" if meta["statement"] == "balance" else None
        if base_field is None or fieldname == base_field:
            continue
        row = {"field": fieldname, "label": meta["en"], "zh": meta["zh"],
               "periods": {}}
        usable = False
        for label in table.period_labels:
            value = table.get(fieldname, label)
            base = table.get(base_field, label)
            share = None
            if value is not None and base is not None and abs(base) > 1e-9:
                share = value / base * 100.0
                usable = True
            row["periods"][label] = share
        if usable:
            (income_rows if meta["statement"] == "income"
             else balance_rows).append(row)
    return {
        "available": bool(income_rows or balance_rows),
        "income_vs_revenue": income_rows,
        "balance_vs_assets": balance_rows,
        "citation": ("Common-size (vertical) analysis: each line as % of "
                     "revenue (income statement) or total assets (balance "
                     "sheet) — standard definition per CFI/WallStreetPrep."),
    }
