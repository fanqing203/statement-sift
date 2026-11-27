# -*- coding: utf-8 -*-
"""AI layer: grounded interpretation over computed ratios/flags only.

The interpretation prompt receives a compact digest of already-computed
numbers and is forbidden from inventing figures; mock mode renders a
deterministic offline template. The flag walkthrough runs per-flag as a
resumable server-side job (like a code review, one finding at a time)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import provider

from .model import parse_period

SUMMARY_SYSTEM = (
    "You are a careful financial-statement analyst. Use ONLY the numbers "
    "given in the user message — never invent, estimate, or extrapolate "
    "figures that are not present. Attach the data-quality caveats you are "
    "given (imputed cells, missing fields) to any conclusion that depends on "
    "them. Distinguish measured ratios from estimated ones. Screens like the "
    "Beneish score are screens, not accusations — say so. Your text is not "
    "investment advice; state that once at the end. 250-400 words, plain "
    "language, sections: Profitability; Cash quality; Balance-sheet risk; "
    "What to verify next.")

FLAG_SYSTEM = (
    "You explain one financial red flag to a non-expert reader. Use ONLY the "
    "evidence numbers provided. Explain what the rule measures, what these "
    "specific numbers say, the counterfactual (what input change would clear "
    "or trigger the flag), and one concrete verification step. Never invent "
    "numbers. 80-140 words. Not investment advice.")


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 3)


def _period_sort_key(label: str) -> Tuple[int, int]:
    """Chronological order, not string order: '2024Q1' must never outrank the
    '2024' full year (string-wise '2024' < '2024Q1'). A full year sorts after
    its quarters, matching Period.sort_key."""
    period = parse_period(str(label))
    if period is None:
        return (-1, -1)
    return period.sort_key


def build_summary_input(bundle: Dict[str, Any]) -> str:
    lines: List[str] = ["Computed statement analysis for %s:" %
                        bundle.get("name", "the company")]
    quality = bundle.get("quality") or {}
    lines.append("- Data quality: %s periods kept; cleaning actions %s; "
                 "warnings: %s" % (
                     quality.get("periods_kept"),
                     quality.get("counts"),
                     "; ".join(quality.get("warnings") or []) or "none"))
    for family, rows in (bundle.get("ratios") or {}).items():
        for row in rows:
            if not row["periods"]:
                continue
            latest_label = max(row["periods"],
                               key=_period_sort_key)
            latest = (latest_label, row["periods"][latest_label])
            if latest[1]["value"] is not None:
                value = latest[1]["value"]
                shown = "%.1f%%" % (value * 100) if row["percent"] else "%.2f" % value
                lines.append("- %s [%s] %s = %s (%s)" % (
                    family, latest[0], row["label"], shown,
                    latest[1]["status"]))
    for att in (bundle.get("dupont") or {}).get("attributions", [])[-1:]:
        if att.get("rows"):
            top = att["rows"][0]
            lines.append("- DuPont: ROE %.1f%% -> %.1f%%; largest driver %s "
                         "(%+.1fpp)" % (att["roe_from_pct"], att["roe_to_pct"],
                                        top["factor"], top["contribution_pp"]))
    for flag in bundle.get("flags") or []:
        if flag["confidence"] == "not-evaluable":
            lines.append("- flag %s: NOT EVALUABLE (%s)" %
                         (flag["id"], flag["summary"]))
        else:
            lines.append("- flag %s: %s | severity %s | confidence %s | %s" % (
                flag["id"], "TRIGGERED" if flag["triggered"] else "clear",
                flag["severity"], flag["confidence"], flag["summary"]))
    lines.append("\nWrite the interpretation now.")
    return "\n".join(lines)


def _mock_summary(bundle: Dict[str, Any]) -> str:
    flags = bundle.get("flags") or []
    triggered = [f for f in flags if f.get("triggered")]
    not_eval = [f for f in flags if f.get("confidence") == "not-evaluable"]
    parts = ["## Offline template interpretation (mock mode — no AI model was called)"]
    parts.append("The deterministic engine computed %d ratio series and "
                 "evaluated %d red-flag rules on %s." % (
                     sum(len(rows) for rows in (bundle.get("ratios") or {}).values()),
                     len(flags), bundle.get("name", "the dataset")))
    if triggered:
        parts.append("Triggered flags: " + "; ".join(
            "%s (%s severity, %s confidence)" % (f["id"], f["severity"],
                                                 f["confidence"])
            for f in triggered) + ".")
    else:
        parts.append("No red-flag rule triggered on this data.")
    if not_eval:
        parts.append("Not evaluable for lack of inputs: " +
                     ", ".join(f["id"] for f in not_eval) + ".")
    parts.append("_Template output rendered locally from computed numbers; "
                 "switch to a real provider for a written interpretation. "
                 "Not investment advice._")
    return "\n\n".join(parts)


def interpret(config: Dict[str, Any], bundle: Dict[str, Any]) -> Dict[str, Any]:
    resolved = provider.resolve_config(config)
    if resolved["format"] == "mock":
        return {"text": _mock_summary(bundle), "mode": "mock",
                "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    user_input = build_summary_input(bundle)
    result = provider.chat(config, SUMMARY_SYSTEM, user_input,
                           max_tokens=1400, temperature=0.2)
    result["mode"] = "live"
    return result


def flag_input(flag: Dict[str, Any]) -> str:
    return ("Flag: %s\nRule: %s\nCitation: %s\nTriggered: %s\nSeverity: %s\n"
            "Confidence: %s\nSummary: %s\nEvidence: %s\nCounterfactual: %s"
            % (flag["id"], flag["rule"], flag["citation"], flag["triggered"],
               flag["severity"], flag["confidence"], flag["summary"],
               flag["evidence"], flag["counterfactual"]))


def _mock_flag_text(flag: Dict[str, Any]) -> str:
    state = "TRIGGERED" if flag.get("triggered") else "clear"
    counterfactual = flag.get("counterfactual") or {}
    return ("[mock] %s is %s (%s severity, %s confidence). %s "
            "Counterfactual: %s at %s. Verify against the source filing "
            "before acting. Not investment advice." % (
                flag["id"], state, flag["severity"], flag["confidence"],
                flag["summary"],
                counterfactual.get("input", "n/a"),
                counterfactual.get("flip_at", "n/a")))


def explain_flag(config: Dict[str, Any], flag: Dict[str, Any]) -> Dict[str, Any]:
    resolved = provider.resolve_config(config)
    if resolved["format"] == "mock":
        return {"id": flag["id"], "text": _mock_flag_text(flag), "mode": "mock",
                "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    result = provider.chat(config, FLAG_SYSTEM, flag_input(flag),
                           max_tokens=400, temperature=0.2)
    return {"id": flag["id"], "text": result["text"], "mode": "live",
            "usage": result["usage"]}
