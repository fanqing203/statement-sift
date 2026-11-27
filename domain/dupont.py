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

from .model import StatementTable, merged_config, periods_adjacent
from .ratios import _avg, _near_zero_equity

_SIGN_NOTE = ("attribution needs positive ROE and factors in both periods — "
              "sign flip present, showing levels only")
_FLAT_NOTE = "ROE essentially flat — attribution not meaningful"
_LOG_NOTE = ("log-decomposition of the 3-factor product; exact, no residual")


def _factors(table: StatementTable, label: str, prior: Optional[str],
             use_avg: bool
             ) -> Tuple[Optional[Dict[str, Any]], str]:
    def val(fieldname):
        return table.get(fieldname, label)

    revenue, ni, ta, eq = (val("revenue"), val("net_income"),
                           val("total_assets"), val("equity"))
    if None in (revenue, ni, ta, eq):
        return None, "missing inputs — DuPont not meaningful"
    if min(abs(revenue), abs(ta), abs(eq)) < 1e-9:
        return None, "revenue, assets or equity near zero — DuPont not meaningful"
    # Same "average or period-end" decision as ratios._avg, so a ratio ROE and
    # a DuPont ROE for the same period can never use different balances.
    avg_ta, ta_periods = _avg(table, "total_assets", label, prior, use_avg)
    avg_eq, eq_periods = _avg(table, "equity", label, prior, use_avg)
    if avg_ta is None or avg_eq is None:
        return None, "missing inputs — DuPont not meaningful"
    averaged = len(ta_periods) > 1 or len(eq_periods) > 1
    # Period-end equity can be large while the average equity the multiplier
    # divides by collapses to ~0 (e.g. +500 then -500): refuse that period
    # instead of emitting an astronomically large ROE or dividing by zero.
    if abs(avg_ta) < 1e-6 or _near_zero_equity(avg_eq, ta):
        return None, "equity near zero — DuPont not meaningful"
    pretax, tax = val("pretax_income"), val("tax_expense")
    op = val("operating_profit")
    three = {
        "net_margin": ni / revenue,
        "asset_turnover": revenue / avg_ta,
        "equity_multiplier": avg_ta / avg_eq,
    }
    # Bit-identical to the ratio engine's ROE (net_income / avg(equity));
    # equal to the three-factor product, without a second rounding path.
    three_roe = ni / avg_eq
    five = None
    if pretax is not None and op is not None and abs(pretax) > 1e-9 and abs(op) > 1e-9:
        five = {
            "tax_burden": ni / pretax,
            "interest_burden": pretax / op,
            "operating_margin": op / revenue,
            "asset_turnover": three["asset_turnover"],
            "equity_multiplier": three["equity_multiplier"],
        }
    consumed = [("revenue", label), ("net_income", label)]
    consumed += [("total_assets", period) for period in ta_periods]
    consumed += [("equity", period) for period in eq_periods]
    if five is not None:
        # The 5-step split consumes pretax income and operating profit too.
        consumed += [("pretax_income", label), ("operating_profit", label)]
    worst = table.worst_status(consumed)
    status = ("estimated" if averaged or worst in ("imputed", "missing")
              else "measured")
    return {"period": label, "three": three, "three_roe": three_roe,
            "five": five, "status": status}, ""


def _attribution(prev: Dict[str, float], cur: Dict[str, float],
                 roe_prev: float, roe_cur: float
                 ) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    if roe_prev <= 0 or roe_cur <= 0:
        return None, _SIGN_NOTE  # log decomposition needs positive ROE both periods
    total_delta_pp = (roe_cur - roe_prev) * 100.0
    relative_change = abs(roe_cur - roe_prev) / abs(roe_prev)
    # When ΔROE is ~0 the log shares explode into two huge offsetting bars, so
    # report the flat line instead of a fake attribution.
    if abs(total_delta_pp) < 0.1 or relative_change < 1e-3:
        return None, _FLAT_NOTE
    ln_total = math.log(roe_cur / roe_prev)
    if abs(ln_total) < 1e-12:
        return None, _FLAT_NOTE
    rows = []
    for key in cur:
        if prev.get(key, 0) <= 0 or cur[key] <= 0:
            return None, _SIGN_NOTE
        ln_share = math.log(cur[key] / prev[key])
        contribution = ln_share / ln_total * total_delta_pp
        rows.append({"factor": key, "from": prev[key], "to": cur[key],
                     "contribution_pp": contribution})
    rows.sort(key=lambda r: -abs(r["contribution_pp"]))
    return rows, _LOG_NOTE


def decompose(table: StatementTable,
              config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = merged_config(config)
    use_avg = bool(cfg["avg_balances"])
    labels = table.period_labels
    periods: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for i, label in enumerate(labels):
        factors, note = _factors(table, label,
                                 labels[i - 1] if i > 0 else None, use_avg)
        if factors is not None:
            periods.append(factors)
        else:
            skipped.append({"period": label, "note": note})
    period_by_label = {period.label: period for period in table.periods}
    attributions: List[Dict[str, Any]] = []
    for prev_f, cur_f in zip(periods, periods[1:]):
        if not periods_adjacent(period_by_label[prev_f["period"]],
                                period_by_label[cur_f["period"]]):
            continue
        rows, note = _attribution(prev_f["three"], cur_f["three"],
                                  prev_f["three_roe"], cur_f["three_roe"])
        attributions.append({
            "from_period": prev_f["period"], "to_period": cur_f["period"],
            "roe_from_pct": prev_f["three_roe"] * 100.0,
            "roe_to_pct": cur_f["three_roe"] * 100.0,
            "delta_pp": (cur_f["three_roe"] - prev_f["three_roe"]) * 100.0,
            "rows": rows,
            "note": note,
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
