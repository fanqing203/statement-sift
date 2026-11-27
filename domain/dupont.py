# -*- coding: utf-8 -*-
"""DuPont decomposition (3-step and 5-step) with period-over-period driver
attribution: which factor moved ROE, and by how many percentage points.

3-step: ROE = net margin × asset turnover × equity multiplier
5-step: ROE = tax burden × interest burden × operating margin
              × asset turnover × equity multiplier

Attribution uses the log-decomposition of a product: for Y = Πxᵢ,
ΔlnY = Σ Δlnxᵢ, so each factor's share of ΔlnY allocates the ROE change in
percentage points. Exact for products, no residual term.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .model import StatementTable


def _factors(table: StatementTable, label: str, prior: Optional[str]
             ) -> Tuple[Optional[Dict[str, Any]], str]:
    def val(fieldname):
        return table.get(fieldname, label)

    revenue, ni, ta, eq = (val("revenue"), val("net_income"),
                           val("total_assets"), val("equity"))
    if None in (revenue, ni, ta, eq):
        return None, "missing inputs — DuPont not meaningful"
    if min(abs(revenue), abs(ta), abs(eq)) < 1e-9:
        return None, "revenue, assets or equity near zero — DuPont not meaningful"
    avg_ta, avg_eq = ta, eq
    if prior is not None:
        prev_ta = table.get("total_assets", prior)
        prev_eq = table.get("equity", prior)
        if prev_ta is not None:
            avg_ta = (ta + prev_ta) / 2.0
        if prev_eq is not None:
            avg_eq = (eq + prev_eq) / 2.0
    # Period-end equity can be large while the average equity the multiplier
    # divides by collapses to ~0 (e.g. +500 then -500): refuse that period
    # instead of emitting an astronomically large ROE or dividing by zero.
    if (abs(avg_ta) < 1e-6 or abs(avg_eq) < 1e-6 or
            abs(avg_eq) / max(abs(avg_ta), 1e-9) < 0.01):
        return None, "equity near zero — DuPont not meaningful"
    pretax, tax = val("pretax_income"), val("tax_expense")
    op = val("operating_profit")
    three = {
        "net_margin": ni / revenue,
        "asset_turnover": revenue / avg_ta,
        "equity_multiplier": avg_ta / avg_eq,
    }
    three_roe = three["net_margin"] * three["asset_turnover"] * three["equity_multiplier"]
    five = None
    if pretax is not None and op is not None and abs(pretax) > 1e-9 and abs(op) > 1e-9:
        five = {
            "tax_burden": ni / pretax,
            "interest_burden": pretax / op,
            "operating_margin": op / revenue,
            "asset_turnover": three["asset_turnover"],
            "equity_multiplier": three["equity_multiplier"],
        }
    status = table.worst_status([(f, label) for f in
                                 ("revenue", "net_income", "total_assets",
                                  "equity")])
    return {"period": label, "three": three, "three_roe": three_roe,
            "five": five,
            "status": "estimated" if status == "imputed" else "measured"}, ""


def _attribution(prev: Dict[str, float], cur: Dict[str, float],
                 roe_prev: float, roe_cur: float) -> Optional[List[Dict[str, Any]]]:
    if roe_prev <= 0 or roe_cur <= 0:
        return None  # log decomposition needs positive ROE both periods
    total_delta_pp = (roe_cur - roe_prev) * 100.0
    ln_total = math.log(roe_cur / roe_prev)
    rows = []
    for key in cur:
        if prev.get(key, 0) <= 0 or cur[key] <= 0:
            return None
        ln_share = math.log(cur[key] / prev[key])
        contribution = (ln_share / ln_total * total_delta_pp
                        if abs(ln_total) > 1e-12 else 0.0)
        rows.append({"factor": key, "from": prev[key], "to": cur[key],
                     "contribution_pp": contribution})
    rows.sort(key=lambda r: -abs(r["contribution_pp"]))
    return rows


def decompose(table: StatementTable) -> Dict[str, Any]:
    labels = table.period_labels
    periods: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for i, label in enumerate(labels):
        factors, note = _factors(table, label, labels[i - 1] if i > 0 else None)
        if factors is not None:
            periods.append(factors)
        else:
            skipped.append({"period": label, "note": note})
    attributions: List[Dict[str, Any]] = []
    for prev_f, cur_f in zip(periods, periods[1:]):
        rows = _attribution(prev_f["three"], cur_f["three"],
                            prev_f["three_roe"], cur_f["three_roe"])
        attributions.append({
            "from_period": prev_f["period"], "to_period": cur_f["period"],
            "roe_from_pct": prev_f["three_roe"] * 100.0,
            "roe_to_pct": cur_f["three_roe"] * 100.0,
            "delta_pp": (cur_f["three_roe"] - prev_f["three_roe"]) * 100.0,
            "rows": rows,
            "note": ("log-decomposition of the 3-factor product; exact, no "
                     "residual" if rows is not None else
                     "attribution needs positive ROE and factors in both "
                     "periods — sign flip present, showing levels only"),
        })
    return {
        "available": bool(periods),
        "periods": periods,
        "skipped": skipped,
        "attributions": attributions,
        "citation": ("DuPont identity per Corporate Finance Institute: "
                     "ROE = net margin × asset turnover × equity multiplier; "
                     "5-step splits margin into tax burden × interest burden "
                     "× operating margin."),
    }
