# -*- coding: utf-8 -*-
"""Trend engine: YoY/QoQ growth, CAGR (interval-correct), and common-size
statements (income lines as % of revenue, balance lines as % of assets)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .model import FIELDS, StatementTable


def growth_series(table: StatementTable, fieldname: str) -> List[Dict[str, Any]]:
    labels = table.period_labels
    out: List[Dict[str, Any]] = []
    for prev_label, label in zip(labels, labels[1:]):
        prev, cur = table.get(fieldname, prev_label), table.get(fieldname, label)
        growth = None
        if prev is not None and cur is not None and abs(prev) > 1e-9:
            growth = (cur - prev) / abs(prev) * 100.0
        out.append({"from": prev_label, "to": label, "growth_pct": growth,
                    "from_value": prev, "to_value": cur})
    return out


def cagr(table: StatementTable, fieldname: str) -> Optional[Dict[str, Any]]:
    labels = table.period_labels
    series = [(label, table.get(fieldname, label)) for label in labels
              if table.get(fieldname, label) is not None]
    if len(series) < 2:
        return None
    (first_label, first), (last_label, last) = series[0], series[-1]
    if first <= 0 or last <= 0:
        return {"from": first_label, "to": last_label, "cagr_pct": None,
                "note": "CAGR needs positive endpoints; sign change present"}
    first_year = table.periods[labels.index(first_label)].year
    last_year = table.periods[labels.index(last_label)].year
    intervals = max(1, last_year - first_year)
    value = ((last / first) ** (1.0 / intervals) - 1.0) * 100.0
    return {"from": first_label, "to": last_label, "cagr_pct": value,
            "intervals": intervals,
            "note": "n = %d year interval(s), not data-point count" % intervals}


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
