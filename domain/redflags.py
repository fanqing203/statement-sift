# -*- coding: utf-8 -*-
"""Red-flag screen: cited deterministic rules + the full Beneish M-Score.

Every flag carries severity, a confidence that is DOWNGRADED when any input
cell was imputed or missing, the evidence numbers, and a counterfactual: the
input change that would un-trigger (or trigger) it. Sources: AAII 16-red-flags
(Rotblut 2025) for the divergence/persistence rules; Beneish (1999) exact
coefficients, flag threshold M > -1.78.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .model import FlagRecord, StatementTable, merged_config

AAII = "AAII 16 red flags (Rotblut, May 2025)"
BENEISH = "Beneish M-Score (Beneish 1999); flag when M > -1.78"


def _growth(prev: Optional[float], cur: Optional[float]) -> Optional[float]:
    if prev is None or cur is None or abs(prev) < 1e-9:
        return None
    return (cur - prev) / abs(prev) * 100.0


def _confidence(table: StatementTable, pairs: List[Tuple[str, str]]) -> str:
    worst = table.worst_status(pairs)
    return {"measured": "high", "imputed": "medium", "missing": "low"}[worst]


def evaluate_flags(table: StatementTable,
                   config: Optional[Dict[str, Any]] = None) -> List[FlagRecord]:
    cfg = merged_config(config)
    labels = table.period_labels
    flags: List[FlagRecord] = []
    if len(labels) < 2:
        flags.append(FlagRecord(
            flag_id="insufficient_periods", rule="At least two periods are "
            "needed for divergence and persistence rules.", citation=AAII,
            severity="low", confidence="not-evaluable", triggered=False,
            summary="Single period: divergence flags not evaluable.",
            detail="Import at least two periods to screen growth divergences, "
                   "OCF persistence, and the Beneish score."))
        return flags

    latest, prior = labels[-1], labels[-2]

    def val(fieldname: str, label: str) -> Optional[float]:
        return table.get(fieldname, label)

    # F1 receivables growing faster than revenue -----------------------------
    rev_g = _growth(val("revenue", prior), val("revenue", latest))
    rec_g = _growth(val("receivables", prior), val("receivables", latest))
    gap_limit = cfg["receivable_gap_pp"]
    if rev_g is None or rec_g is None:
        flags.append(_not_evaluable(
            "receivables_vs_revenue", "Receivables growth vs revenue growth",
            AAII, "receivables or revenue missing in one of the two periods"))
    else:
        gap = rec_g - rev_g
        triggered = gap > gap_limit
        flags.append(FlagRecord(
            flag_id="receivables_vs_revenue",
            rule="Receivables growing more than %.0fpp faster than revenue "
                 "suggests loosened credit or aggressive recognition." % gap_limit,
            citation=AAII, severity="high" if gap > 2 * gap_limit else "medium",
            confidence=_confidence(table, [("receivables", latest),
                                           ("receivables", prior),
                                           ("revenue", latest),
                                           ("revenue", prior)]),
            triggered=triggered,
            summary=("Receivables +%.1f%% vs revenue +%.1f%% (gap %.1fpp)"
                     % (rec_g, rev_g, gap)),
            detail="Customers may be paying later, or sales may be pulled "
                   "forward. Check credit terms and revenue recognition.",
            periods=[prior, latest],
            evidence={"receivables_growth_pct": rec_g,
                      "revenue_growth_pct": rev_g, "gap_pp": gap,
                      "threshold_pp": gap_limit},
            counterfactual={"input": "receivables growth",
                            "flip_at": "%.1f%%" % (rev_g + gap_limit),
                            "note": "flag clears if receivables growth falls "
                                    "to within %.0fpp of revenue growth"
                                    % gap_limit}))

    # F2 inventory growing faster than COGS ----------------------------------
    cogs_g = _growth(val("cogs", prior), val("cogs", latest))
    inv_g = _growth(val("inventory", prior), val("inventory", latest))
    if cogs_g is None or inv_g is None:
        flags.append(_not_evaluable(
            "inventory_vs_cogs", "Inventory growth vs COGS growth", AAII,
            "inventory or cogs missing in one of the two periods"))
    else:
        gap = inv_g - cogs_g
        triggered = gap > cfg["inventory_gap_pp"]
        flags.append(FlagRecord(
            flag_id="inventory_vs_cogs",
            rule="Inventory growing much faster than COGS can signal fading "
                 "demand or obsolete stock.",
            citation=AAII, severity="medium",
            confidence=_confidence(table, [("inventory", latest),
                                           ("inventory", prior),
                                           ("cogs", latest), ("cogs", prior)]),
            triggered=triggered,
            summary="Inventory %+.1f%% vs COGS %+.1f%% (gap %.1fpp)"
                    % (inv_g, cogs_g, gap),
            detail="Rising unsold stock precedes write-downs and margin hits.",
            periods=[prior, latest],
            evidence={"inventory_growth_pct": inv_g, "cogs_growth_pct": cogs_g,
                      "gap_pp": gap, "threshold_pp": cfg["inventory_gap_pp"]},
            counterfactual={"input": "inventory growth",
                            "flip_at": "%.1f%%" % (cogs_g + cfg["inventory_gap_pp"]),
                            "note": "flag clears when the gap falls to the "
                                    "threshold"}))

    # F3 OCF persistently below net income -----------------------------------
    need = int(cfg["ocf_ni_periods"])
    tail = labels[-need:] if len(labels) >= need else labels
    ratios = []
    evaluable = True
    for label in tail:
        ni, ocf = val("net_income", label), val("ocf", label)
        if ni is None or ocf is None or abs(ni) < 1e-9:
            evaluable = False
            break
        ratios.append((label, ocf / ni))
    if not evaluable:
        flags.append(_not_evaluable(
            "ocf_below_ni", "OCF persistently below net income", AAII,
            "ocf or net_income missing/zero in the window"))
    else:
        triggered = all(r < 1.0 for _, r in ratios) and \
            all(val("net_income", label) > 0 for label, _ in ratios)
        flags.append(FlagRecord(
            flag_id="ocf_below_ni",
            rule="OCF/NI below 1.0 for %d consecutive periods with positive "
                 "profit points to aggressive accruals." % len(ratios),
            citation=AAII, severity="high",
            confidence=_confidence(table, [("ocf", label) for label, _ in ratios]
                                   + [("net_income", label) for label, _ in ratios]),
            triggered=triggered,
            summary="OCF/NI = " + ", ".join("%s %.2f" % (label, r)
                                            for label, r in ratios),
            detail="Profit that never becomes cash is the classic "
                   "earnings-quality warning.",
            periods=[label for label, _ in ratios],
            evidence={"ocf_ni_ratios": {label: r for label, r in ratios}},
            counterfactual={"input": "OCF in %s" % latest,
                            "flip_at": "OCF >= net income (ratio >= 1.0)",
                            "note": "any window period at or above 1.0 clears "
                                    "the persistence rule"}))

    # F4 negative OCF with positive profit -----------------------------------
    ni_l, ocf_l = val("net_income", latest), val("ocf", latest)
    if ni_l is None or ocf_l is None:
        flags.append(_not_evaluable(
            "negative_ocf_positive_ni", "Negative OCF with positive profit",
            AAII, "ocf or net_income missing in the latest period"))
    else:
        triggered = ocf_l < 0 and ni_l > 0
        flags.append(FlagRecord(
            flag_id="negative_ocf_positive_ni",
            rule="Reporting profit while operations burn cash is a severe "
                 "quality warning.",
            citation=AAII, severity="high",
            confidence=_confidence(table, [("ocf", latest),
                                           ("net_income", latest)]),
            triggered=triggered,
            summary="%s: OCF %.0f vs net income %.0f" % (latest, ocf_l, ni_l),
            detail="Where is the profit? Usually in receivables or inventory.",
            periods=[latest],
            evidence={"ocf": ocf_l, "net_income": ni_l},
            counterfactual={"input": "OCF", "flip_at": ">= 0",
                            "note": "flag clears when operating cash flow "
                                    "turns non-negative"}))

    # F5 margin erosion -------------------------------------------------------
    gm_prev = _safe_margin(table, "gross_profit", prior)
    gm_cur = _safe_margin(table, "gross_profit", latest)
    if gm_prev is None or gm_cur is None:
        flags.append(_not_evaluable("margin_erosion", "Gross-margin erosion",
                                    AAII, "gross margin not computable in "
                                    "both periods"))
    else:
        drop = (gm_prev - gm_cur) * 100.0
        triggered = drop > cfg["margin_drop_pp"]
        flags.append(FlagRecord(
            flag_id="margin_erosion",
            rule="A gross-margin drop beyond %.1fpp flags pricing power or "
                 "cost trouble." % cfg["margin_drop_pp"],
            citation=AAII, severity="medium",
            confidence=_confidence(table, [("gross_profit", latest),
                                           ("revenue", latest),
                                           ("gross_profit", prior),
                                           ("revenue", prior)]),
            triggered=triggered,
            summary="Gross margin %.1f%% -> %.1f%% (%.1fpp)"
                    % (gm_prev * 100, gm_cur * 100, -drop),
            detail="Narrowing margins with growing revenue is buying growth.",
            periods=[prior, latest],
            evidence={"gross_margin_prior_pct": gm_prev * 100,
                      "gross_margin_latest_pct": gm_cur * 100,
                      "drop_pp": drop},
            counterfactual={"input": "gross margin", "flip_at":
                            "%.1f%%" % ((gm_prev - cfg["margin_drop_pp"] / 100.0) * 100),
                            "note": "flag clears above this margin"}))

    # F6 leverage spike -------------------------------------------------------
    lev_prev = _safe_ratio(table, "total_liabilities", "total_assets", prior)
    lev_cur = _safe_ratio(table, "total_liabilities", "total_assets", latest)
    if lev_prev is None or lev_cur is None:
        flags.append(_not_evaluable("leverage_spike", "Leverage spike", AAII,
                                    "liabilities/assets not computable in "
                                    "both periods"))
    else:
        jump = (lev_cur - lev_prev) * 100.0
        triggered = jump > cfg["leverage_jump_pp"]
        flags.append(FlagRecord(
            flag_id="leverage_spike",
            rule="Liabilities/assets jumping more than %.0fpp in one period "
                 "changes the risk profile." % cfg["leverage_jump_pp"],
            citation=AAII, severity="medium",
            confidence=_confidence(table, [("total_liabilities", latest),
                                           ("total_assets", latest),
                                           ("total_liabilities", prior),
                                           ("total_assets", prior)]),
            triggered=triggered,
            summary="Liabilities/assets %.1f%% -> %.1f%% (%+.1fpp)"
                    % (lev_prev * 100, lev_cur * 100, jump),
            detail="Fast-rising leverage plus any cash-quality flag deserves "
                   "priority attention.",
            periods=[prior, latest],
            evidence={"leverage_prior_pct": lev_prev * 100,
                      "leverage_latest_pct": lev_cur * 100, "jump_pp": jump},
            counterfactual={"input": "total liabilities", "flip_at":
                            "%.0f" % ((lev_prev + cfg["leverage_jump_pp"] / 100.0)
                                      * (val("total_assets", latest) or 0)),
                            "note": "flag clears below this liability level"}))

    flags.append(beneish_flag(table, cfg))
    return flags


def _not_evaluable(flag_id: str, rule: str, citation: str, why: str) -> FlagRecord:
    return FlagRecord(flag_id=flag_id, rule=rule, citation=citation,
                      severity="low", confidence="not-evaluable",
                      triggered=False,
                      summary="Not evaluable: " + why,
                      detail="Provide the missing fields to evaluate this rule.")


def _safe_margin(table: StatementTable, fieldname: str, label: str
                 ) -> Optional[float]:
    value, revenue = table.get(fieldname, label), table.get("revenue", label)
    if value is None or revenue is None or abs(revenue) < 1e-9:
        return None
    return value / revenue


def _safe_ratio(table: StatementTable, numer: str, denom: str, label: str
                ) -> Optional[float]:
    n, d = table.get(numer, label), table.get(denom, label)
    if n is None or d is None or abs(d) < 1e-9:
        return None
    return n / d


BENEISH_INPUTS = ("revenue", "receivables", "cogs", "current_assets",
                  "total_assets", "ppe", "depreciation", "sga_expense",
                  "net_income", "ocf", "total_liabilities")


def beneish_flag(table: StatementTable, cfg: Dict[str, Any]) -> FlagRecord:
    """M = -4.84 + 0.920·DSRI + 0.528·GMI + 0.404·AQI + 0.892·SGI
           + 0.115·DEPI - 0.172·SGAI + 4.679·TATA - 0.327·LVGI"""
    labels = table.period_labels
    if len(labels) < 2:
        return _not_evaluable("beneish", "Beneish M-Score", BENEISH,
                              "needs two consecutive periods")
    latest, prior = labels[-1], labels[-2]
    missing = [f for f in BENEISH_INPUTS
               if table.get(f, latest) is None or table.get(f, prior) is None]
    if missing:
        record = _not_evaluable(
            "beneish", "Beneish M-Score (8 components)", BENEISH,
            "insufficient inputs: " + ", ".join(missing))
        record.evidence = {"missing_inputs": missing}
        return record

    def val(fieldname, label):
        return table.get(fieldname, label)

    zero_denominators: set = set()

    def sdiv(a, b, denom_label=None):
        """None when the denominator is ~0 — a silent 1.0 would fabricate a
        'no change' component and hand a zero-revenue filer a clean score."""
        if b is None:
            return None
        if abs(b) <= 1e-9:
            if denom_label:
                zero_denominators.add(denom_label + "=0")
            return None
        return a / b

    rev_t, rev_p = val("revenue", latest), val("revenue", prior)
    rec_t, rec_p = val("receivables", latest), val("receivables", prior)
    cogs_t, cogs_p = val("cogs", latest), val("cogs", prior)
    ca_t, ca_p = val("current_assets", latest), val("current_assets", prior)
    ta_t, ta_p = val("total_assets", latest), val("total_assets", prior)
    ppe_t, ppe_p = val("ppe", latest), val("ppe", prior)
    dep_t, dep_p = val("depreciation", latest), val("depreciation", prior)
    sga_t, sga_p = val("sga_expense", latest), val("sga_expense", prior)
    ni_t, ocf_t = val("net_income", latest), val("ocf", latest)
    tl_t, tl_p = val("total_liabilities", latest), val("total_liabilities", prior)

    def nested(a, b, c, d, labels):
        """sdiv(a/b, c/d) where either inner denominator may be zero."""
        numer = sdiv(a, b, labels[0])
        denom = sdiv(c, d, labels[1])
        if numer is None or denom is None:
            return None
        return sdiv(numer, denom)

    dsri = nested(rec_t, rev_t, rec_p, rev_p, ("revenue", "revenue"))
    gmi = nested(rev_p - cogs_p, rev_p, rev_t - cogs_t, rev_t,
                 ("revenue", "revenue"))
    aqi_n = None if ca_t is None or ppe_t is None else \
        1.0 - sdiv(ca_t + ppe_t, ta_t, "total_assets")
    aqi_d = None if ca_p is None or ppe_p is None else \
        1.0 - sdiv(ca_p + ppe_p, ta_p, "total_assets")
    aqi = None if aqi_n is None or aqi_d is None else sdiv(aqi_n, aqi_d)
    sgi = sdiv(rev_t, rev_p, "revenue")
    depi = nested(dep_p, (dep_p + ppe_p) if None not in (dep_p, ppe_p) else None,
                  dep_t, (dep_t + ppe_t) if None not in (dep_t, ppe_t) else None,
                  ("depreciation+ppe", "depreciation+ppe"))
    sgai = nested(sga_t, rev_t, sga_p, rev_p, ("revenue", "revenue"))
    # TATA is the one component with an accepted 0 convention when assets are 0.
    tata = sdiv(ni_t - ocf_t, ta_t, "total_assets")
    if tata is None and abs(ta_t or 0.0) <= 1e-9:
        tata = 0.0
        zero_denominators.discard("total_assets=0")
    lvgi = nested(tl_t, ta_t, tl_p, ta_p, ("total_assets", "total_assets"))

    components = {"DSRI": dsri, "GMI": gmi, "AQI": aqi, "SGI": sgi,
                  "DEPI": depi, "SGAI": sgai, "TATA": tata, "LVGI": lvgi}
    unusable = [name for name, value in components.items() if value is None]
    if unusable:
        record = _not_evaluable(
            "beneish", "Beneish M-Score (8 components)", BENEISH,
            "components not computable: " + ", ".join(unusable))
        record.evidence = {"not_evaluable_components": unusable,
                           "zero_denominators": sorted(zero_denominators)}
        return record

    m = (-4.84 + 0.920 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi
         + 0.115 * depi - 0.172 * sgai + 4.679 * tata - 0.327 * lvgi)
    threshold = cfg["beneish_threshold"]
    triggered = m > threshold
    # counterfactual: TATA has the largest coefficient — flip level for it
    tata_flip = tata - (m - threshold) / 4.679
    components = {"DSRI": dsri, "GMI": gmi, "AQI": aqi, "SGI": sgi,
                  "DEPI": depi, "SGAI": sgai, "TATA": tata, "LVGI": lvgi}
    top = sorted(components.items(),
                 key=lambda kv: -abs({"DSRI": 0.920, "GMI": 0.528, "AQI": 0.404,
                                      "SGI": 0.892, "DEPI": 0.115,
                                      "SGAI": -0.172, "TATA": 4.679,
                                      "LVGI": -0.327}[kv[0]] * kv[1]))[:3]
    confidence = _confidence(table, [(f, latest) for f in BENEISH_INPUTS]
                             + [(f, prior) for f in BENEISH_INPUTS])
    return FlagRecord(
        flag_id="beneish", rule="Full 8-component Beneish M-Score; flag when "
        "M > %.2f." % threshold, citation=BENEISH,
        severity="high" if triggered else "low",
        confidence=confidence, triggered=triggered,
        summary="M = %.2f (%s %.2f threshold)" % (m, "above" if triggered
                                                  else "below", threshold),
        detail="Largest weighted components: " +
               ", ".join("%s %.2f" % (k, v) for k, v in top) +
               ". The score estimates manipulation likelihood; it is a "
               "screen, not an accusation.",
        periods=[prior, latest],
        evidence={"m_score": m, "threshold": threshold, **{k: v for k, v in
                                                           components.items()}},
        counterfactual={"input": "TATA (accruals/assets)",
                        "flip_at": "%.4f" % tata_flip,
                        "note": "holding the other seven components, the "
                                "score crosses the threshold at this TATA "
                                "level (largest coefficient, 4.679)"})
