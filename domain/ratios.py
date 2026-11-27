# -*- coding: utf-8 -*-
"""Ratio engine. Every RatioValue carries its formula, its actual inputs, and
a status inherited from the worst input cell (measured / estimated when any
input was imputed or an average uses a missing prior / unavailable)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .model import RatioValue, StatementTable, merged_config

FAMILIES = ["profitability", "liquidity", "leverage", "efficiency", "cash"]


def _avg(table: StatementTable, fieldname: str, label: str,
         prior: Optional[str],
         use_avg: bool) -> Tuple[Optional[float], Tuple[str, ...]]:
    """Average balance when a prior period exists; (value, periods_used)."""
    current = table.get(fieldname, label)
    if current is None:
        return None, ()
    if use_avg and prior is not None:
        prev = table.get(fieldname, prior)
        if prev is not None:
            return (current + prev) / 2.0, (prior, label)
    return current, (label,)


def _near_zero_equity(equity: Optional[float],
                      assets: Optional[float]) -> bool:
    """An equity balance is degenerate when it is ~0 either absolutely or
    relative to total assets — dividing by it says nothing about returns."""
    if equity is None:
        return False
    if abs(equity) < 1e-6:
        return True
    return (assets is not None and
            abs(equity) / max(abs(assets), 1e-9) < 0.01)


def compute_ratios(table: StatementTable,
                   config: Optional[Dict[str, Any]] = None) -> List[RatioValue]:
    cfg = merged_config(config)
    use_avg = bool(cfg["avg_balances"])
    out: List[RatioValue] = []
    labels = table.period_labels
    for i, label in enumerate(labels):
        prior = labels[i - 1] if i > 0 else None

        def val(fieldname: str) -> Optional[float]:
            return table.get(fieldname, label)

        def emit(key: str, name: str, family: str, value: Optional[float],
                 formula: str, inputs: Dict[str, Optional[float]],
                 pairs, note: str = "", percent: bool = False,
                 averaged: bool = False,
                 status_override: Optional[str] = None) -> None:
            if value is None:
                status = "unavailable"
            elif status_override is not None:
                status = status_override
            elif table.worst_status(pairs) == "imputed" or averaged:
                status = "estimated"
            else:
                status = "measured"
            if value is None and any(v is not None for v in inputs.values()):
                note = note or "an input is missing or zero"
            out.append(RatioValue(key=key, label=name, family=family,
                                  period=label, value=value, formula=formula,
                                  inputs=inputs, status=status, note=note,
                                  percent=percent))

        def ratio(numer: Optional[float], denom: Optional[float]
                  ) -> Optional[float]:
            if numer is None or denom is None or abs(denom) < 1e-9:
                return None
            return numer / denom

        revenue, cogs = val("revenue"), val("cogs")
        gross, op = val("gross_profit"), val("operating_profit")
        ni, ta, eq = val("net_income"), val("total_assets"), val("equity")
        # profitability -------------------------------------------------------
        emit("gross_margin", "Gross margin", "profitability",
             ratio(gross, revenue), "gross_profit / revenue",
             {"gross_profit": gross, "revenue": revenue},
             [("gross_profit", label), ("revenue", label)], percent=True)
        emit("operating_margin", "Operating margin", "profitability",
             ratio(op, revenue), "operating_profit / revenue",
             {"operating_profit": op, "revenue": revenue},
             [("operating_profit", label), ("revenue", label)], percent=True)
        emit("net_margin", "Net margin", "profitability",
             ratio(ni, revenue), "net_income / revenue",
             {"net_income": ni, "revenue": revenue},
             [("net_income", label), ("revenue", label)], percent=True)
        avg_ta, ta_periods = _avg(table, "total_assets", label, prior, use_avg)
        used_a = len(ta_periods) > 1
        emit("roa", "Return on assets", "profitability",
             ratio(ni, avg_ta), "net_income / avg(total_assets)",
             {"net_income": ni, "avg_total_assets": avg_ta},
             [("net_income", label)]
             + [("total_assets", period) for period in ta_periods],
             note="average balance" if used_a else "period-end balance",
             percent=True, averaged=used_a)
        avg_eq, eq_periods = _avg(table, "equity", label, prior, use_avg)
        used_e = len(eq_periods) > 1
        roe_note = "average balance" if used_e else "period-end balance"
        if _near_zero_equity(avg_eq, ta):
            avg_eq = None
            roe_note = "equity near zero — ROE not meaningful"
        emit("roe", "Return on equity", "profitability",
             ratio(ni, avg_eq), "net_income / avg(equity)",
             {"net_income": ni, "avg_equity": avg_eq},
             [("net_income", label)]
             + [("equity", period) for period in eq_periods],
             note=roe_note, percent=True, averaged=used_e)
        tax, pretax = val("tax_expense"), val("pretax_income")
        interest = val("interest_expense")
        interest_source = "interest_expense"
        if interest is None:
            interest = val("finance_expense")
            interest_source = ("finance_expense" if interest is not None
                               else "none")
        roic_note = ""
        nopat = None
        if pretax is not None:
            if pretax <= 0:
                roic_note = ("loss-making period (pretax income <= 0) — "
                             "NOPAT and ROIC are not meaningful")
            elif op is not None and tax is not None:
                etr = tax / pretax
                if not (0.0 <= etr <= 1.0):
                    etr = 0.25
                    roic_note = ("effective tax rate out of range, fell back "
                                 "to 25%")
                nopat = op * (1.0 - etr)
        invested = None
        std_missing = False
        if ta is not None:
            cl = val("current_liabilities")
            if cl is not None:
                std_val = val("short_term_debt")
                std_missing = std_val is None
                std = 0.0 if std_missing else std_val
                invested = ta - (cl - std)
        if std_missing:
            roic_note = "; ".join(filter(None, [
                roic_note,
                "short_term_debt missing — invested capital assumes zero "
                "interest-bearing short debt"]))
        emit("roic", "Return on invested capital", "profitability",
             ratio(nopat, invested),
             "operating_profit×(1−tax/pretax) / (assets − non-debt CL)",
             {"nopat": nopat, "invested_capital": invested},
             [("operating_profit", label), ("total_assets", label),
              ("current_liabilities", label), ("short_term_debt", label)],
             note=roic_note or "NOPAT uses the effective tax rate",
             percent=True,
             status_override="estimated"
             if std_missing and invested is not None else None)
        # liquidity -----------------------------------------------------------
        ca, cl = val("current_assets"), val("current_liabilities")
        inv, cash = val("inventory"), val("cash")
        emit("current_ratio", "Current ratio", "liquidity",
             ratio(ca, cl), "current_assets / current_liabilities",
             {"current_assets": ca, "current_liabilities": cl},
             [("current_assets", label), ("current_liabilities", label)])
        quick = None if ca is None or inv is None else ca - inv
        emit("quick_ratio", "Quick ratio", "liquidity",
             ratio(quick, cl), "(current_assets − inventory) / current_liabilities",
             {"quick_assets": quick, "current_liabilities": cl},
             [("current_assets", label), ("inventory", label),
              ("current_liabilities", label)])
        emit("cash_ratio", "Cash ratio", "liquidity",
             ratio(cash, cl), "cash / current_liabilities",
             {"cash": cash, "current_liabilities": cl},
             [("cash", label), ("current_liabilities", label)])
        # leverage ------------------------------------------------------------
        tl = val("total_liabilities")
        emit("debt_to_assets", "Liabilities / assets", "leverage",
             ratio(tl, ta), "total_liabilities / total_assets",
             {"total_liabilities": tl, "total_assets": ta},
             [("total_liabilities", label), ("total_assets", label)],
             percent=True)
        emit("debt_to_equity", "Liabilities / equity", "leverage",
             ratio(tl, eq), "total_liabilities / equity",
             {"total_liabilities": tl, "equity": eq},
             [("total_liabilities", label), ("equity", label)])
        coverage, coverage_note = None, ""
        if interest is not None and interest < 0:
            coverage_note = "net interest income — coverage not meaningful"
        else:
            coverage = ratio(op, interest)
            if interest_source == "finance_expense":
                coverage_note = ("uses finance_expense when interest_expense "
                                 "is unmapped")
        coverage_pairs = [("operating_profit", label)]
        if interest_source != "none":
            coverage_pairs.append((interest_source, label))
        emit("interest_coverage", "Interest coverage", "leverage",
             coverage, "operating_profit / interest_expense",
             {"operating_profit": op, "interest_expense": interest,
              "interest_source": interest_source},
             coverage_pairs, note=coverage_note)
        # efficiency ----------------------------------------------------------
        avg_rec, rec_periods = _avg(table, "receivables", label, prior,
                                    use_avg)
        used_r = len(rec_periods) > 1
        rec_pairs = ([("revenue", label)]
                     + [("receivables", period) for period in rec_periods])
        rec_note = "average balance" if used_r else "period-end balance"
        rec_turn = ratio(revenue, avg_rec)
        emit("receivable_turnover", "Receivables turnover", "efficiency",
             rec_turn, "revenue / avg(receivables)",
             {"revenue": revenue, "avg_receivables": avg_rec},
             rec_pairs, note=rec_note, averaged=used_r)
        emit("receivable_days", "Days sales outstanding", "efficiency",
             None if rec_turn in (None, 0) else 365.0 / rec_turn,
             "365 / receivables_turnover", {"receivable_turnover": rec_turn},
             rec_pairs, note=rec_note, averaged=used_r)
        avg_inv, inv_periods = _avg(table, "inventory", label, prior, use_avg)
        used_i = len(inv_periods) > 1
        inv_pairs = ([("cogs", label)]
                     + [("inventory", period) for period in inv_periods])
        inv_note = "average balance" if used_i else "period-end balance"
        inv_turn = ratio(cogs, avg_inv)
        emit("inventory_turnover", "Inventory turnover", "efficiency",
             inv_turn, "cogs / avg(inventory)",
             {"cogs": cogs, "avg_inventory": avg_inv},
             inv_pairs, note=inv_note, averaged=used_i)
        emit("inventory_days", "Days inventory", "efficiency",
             None if inv_turn in (None, 0) else 365.0 / inv_turn,
             "365 / inventory_turnover", {"inventory_turnover": inv_turn},
             inv_pairs, note=inv_note, averaged=used_i)
        emit("asset_turnover", "Asset turnover", "efficiency",
             ratio(revenue, avg_ta), "revenue / avg(total_assets)",
             {"revenue": revenue, "avg_total_assets": avg_ta},
             [("revenue", label)]
             + [("total_assets", period) for period in ta_periods],
             note="average balance" if used_a else "period-end balance",
             averaged=used_a)
        # cash quality --------------------------------------------------------
        ocf = val("ocf")
        capex_raw = val("capex")
        capex = abs(capex_raw) if capex_raw is not None else None
        capex_note = ("capex sign normalized to positive outlay"
                      if capex_raw is not None and capex_raw < 0 else "")
        emit("ocf_to_ni", "OCF / net income", "cash",
             ratio(ocf, ni), "ocf / net_income",
             {"ocf": ocf, "net_income": ni},
             [("ocf", label), ("net_income", label)],
             note="below 1.0 for consecutive periods is an earnings-quality warning (AAII)")
        accruals = None if ni is None or ocf is None else ni - ocf
        emit("accruals_ratio", "Accruals / assets", "cash",
             ratio(accruals, avg_ta), "(net_income − ocf) / avg(total_assets)",
             {"accruals": accruals, "avg_total_assets": avg_ta},
             [("net_income", label), ("ocf", label)]
             + [("total_assets", period) for period in ta_periods],
             note="average balance" if used_a else "period-end balance",
             percent=True, averaged=used_a)
        emit("capex_intensity", "Capex / revenue", "cash",
             ratio(capex, abs(revenue) if revenue is not None else None),
             "capex / revenue",
             {"capex": capex, "capex_raw": capex_raw, "revenue": revenue},
             [("capex", label), ("revenue", label)], note=capex_note,
             percent=True)
        fcf = None if ocf is None or capex is None else ocf - capex
        emit("fcf", "Free cash flow", "cash", fcf, "ocf − capex",
             {"ocf": ocf, "capex": capex, "capex_raw": capex_raw},
             [("ocf", label), ("capex", label)],
             note="; ".join(filter(None, ["level, not a ratio", capex_note])))
    return out


def by_family(ratios: List[RatioValue]) -> Dict[str, List[Dict[str, Any]]]:
    """Group serialized ratios family -> key -> per-period values."""
    grouped: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for ratio in ratios:
        family = grouped.setdefault(ratio.family, {})
        entry = family.setdefault(ratio.key, {
            "key": ratio.key, "label": ratio.label, "formula": ratio.formula,
            "percent": ratio.percent, "periods": {}})
        entry["periods"][ratio.period] = {
            "value": ratio.value, "status": ratio.status, "note": ratio.note}
    return {family: list(entries.values())
            for family, entries in grouped.items()}
