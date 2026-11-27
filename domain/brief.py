# -*- coding: utf-8 -*-
"""Analysis decision record: evidence-labeled markdown/HTML with the
data-quality appendix (every cleaned/imputed cell in the log)."""
from __future__ import annotations

import html as html_lib
import re
from typing import Any, Dict, List, Optional


def _fmt(value: Optional[float], percent: bool = False) -> str:
    if value is None:
        return "—"
    if percent:
        return "%.1f%%" % (value * 100.0)
    if abs(value) >= 1e6:
        return "{:,.0f}".format(value)
    return "%.2f" % value


def build_record(name: str,
                 quality: Dict[str, Any],
                 ratio_families: Dict[str, List[Dict[str, Any]]],
                 dupont: Dict[str, Any],
                 trends: Dict[str, Any],
                 common: Dict[str, Any],
                 flags: List[Dict[str, Any]],
                 ai_summary: Optional[str] = None,
                 flag_explanations: Optional[List[Dict[str, Any]]] = None,
                 generated_at: str = "",
                 synthetic_fixture: bool = False) -> Dict[str, str]:
    lines: List[str] = []
    lines.append("# Statement Analysis Decision Record · 财报分析决策简报")
    lines.append("_Dataset 数据集: %s%s_" % (
        name, (" · generated %s" % generated_at) if generated_at else ""))
    if synthetic_fixture:
        lines.append("> 演示用合成数据 — this record was built from a bundled "
                     "synthetic demo statement, not a real company.")
    lines.append("")

    lines.append("## 1 · Data provenance 数据来源")
    lines.append("- %s period(s) kept of %s rows; orientation %s; unit hint "
                 "%s [measured]" % (quality.get("periods_kept"),
                                    quality.get("rows_total"),
                                    quality.get("orientation"),
                                    quality.get("unit_hint") or "none"))
    counts = quality.get("counts") or {}
    if counts:
        lines.append("- Cleaning actions: " + ", ".join(
            "%s×%d" % (k, v) for k, v in sorted(counts.items())) +
            " — full log in the appendix [measured]")
    for warning in quality.get("warnings") or []:
        lines.append("- ⚠ %s" % warning)
    unmapped = quality.get("unmapped") or []
    if unmapped:
        lines.append("- Unmapped columns (ignored): " +
                     ", ".join(unmapped[:10]))
    lines.append("")

    lines.append("## 2 · Ratio board 指标板")
    for family in ("profitability", "liquidity", "leverage", "efficiency",
                   "cash"):
        rows = ratio_families.get(family) or []
        if not rows:
            continue
        lines.append("### %s" % family.title())
        periods = sorted({p for row in rows for p in row["periods"]})
        header = "| Ratio | " + " | ".join(periods) + " |"
        lines.append(header)
        lines.append("|" + " --- |" * (len(periods) + 1))
        for row in rows:
            cells = []
            for period in periods:
                cell = row["periods"].get(period) or {}
                value = _fmt(cell.get("value"), row["percent"])
                status = cell.get("status")
                tag = "" if status == "measured" else \
                    (" ˢ" if status == "estimated" else " ×")
                cells.append(value + tag)
            lines.append("| %s | %s |" % (row["label"], " | ".join(cells)))
        lines.append("")
    lines.append("_ˢ = estimated (an input was imputed or averaged); "
                 "× = unavailable. Formulas are printed in-app per ratio._")
    lines.append("")

    if dupont.get("available") and dupont.get("attributions"):
        lines.append("## 3 · DuPont driver attribution 杜邦归因")
        for att in dupont["attributions"]:
            lines.append("- %s → %s: ROE %.1f%% → %.1f%% (Δ %+.1fpp) "
                         "[measured]" % (att["from_period"], att["to_period"],
                                         att["roe_from_pct"], att["roe_to_pct"],
                                         att["delta_pp"]))
            if att.get("rows"):
                for row in att["rows"]:
                    lines.append("  - %s: %.3f → %.3f, contribution %+.1fpp "
                                 "[estimated: log-decomposition]" % (
                                     row["factor"], row["from"], row["to"],
                                     row["contribution_pp"]))
            else:
                lines.append("  - %s" % att["note"])
        lines.append("")

    if trends.get("available"):
        lines.append("## 4 · Trends 趋势")
        for row in trends["rows"]:
            cagr = row.get("cagr")
            if cagr and cagr.get("cagr_pct") is not None:
                lines.append("- %s: CAGR %.1f%% (%s → %s, %s) [measured]" % (
                    row["label"], cagr["cagr_pct"], cagr["from"], cagr["to"],
                    cagr["note"]))
        lines.append("")

    lines.append("## 5 · Red-flag screen 红旗筛查")
    for flag in flags:
        if flag["confidence"] == "not-evaluable":
            lines.append("- ▢ **%s** — not evaluable: %s" % (
                flag["id"], flag["summary"]))
            continue
        mark = "⚑" if flag["triggered"] else "▢"
        lines.append("- %s **%s** (%s severity, %s confidence) — %s "
                     "[measured; rule: %s]" % (mark, flag["id"],
                                               flag["severity"],
                                               flag["confidence"],
                                               flag["summary"],
                                               flag["citation"]))
        counterfactual = flag.get("counterfactual") or {}
        if counterfactual:
            lines.append("  - counterfactual: %s flips at %s — %s" % (
                counterfactual.get("input"), counterfactual.get("flip_at"),
                counterfactual.get("note", "")))
    lines.append("")

    if flag_explanations:
        lines.append("## 6 · AI flag walkthrough")
        for row in flag_explanations:
            lines.append("**%s**" % row["id"])
            lines.append(row["text"].strip())
            lines.append("")
    if ai_summary:
        lines.append("## 7 · Interpretation")
        lines.append(ai_summary.strip())
        lines.append("")

    lines.append("## Appendix · Cleaning log 清洗留痕")
    actions = quality.get("actions") or []
    lines.append("| # | Kind | Field | Period | Original | Result |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for i, action in enumerate(actions[:120], 1):
        lines.append("| %d | %s | %s | %s | %s | %s |" % (
            i, action["kind"], action["field"], action["period"],
            action["original"].replace("|", "\\|"),
            action["result"].replace("|", "\\|")))
    if len(actions) > 120:
        lines.append("_…%d more actions (kept in-app)._" % (len(actions) - 120))
    lines.append("")
    lines.append("## Limitations")
    lines.append("- Ratios and flags are computed from the imported table; "
                 "field mapping and units are shown so they can be audited.")
    lines.append("- The Beneish score and AAII-style rules are screens, not "
                 "accusations; verify against the source filing.")
    lines.append("- Nothing in this record is investment advice.")
    markdown = "\n".join(lines)
    return {"markdown": markdown, "html": _to_html(markdown)}


def _to_html(markdown: str) -> str:
    body: List[str] = []
    in_list = in_table = False
    for raw in markdown.split("\n"):
        line = raw.rstrip()
        if in_list and not line.startswith("- ") and not line.startswith("  - "):
            body.append("</ul>")
            in_list = False
        if in_table and not line.startswith("|"):
            body.append("</table>")
            in_table = False
        if not line:
            continue
        escaped = html_lib.escape(line)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
        if line.startswith("# "):
            body.append("<h1>%s</h1>" % escaped[2:])
        elif line.startswith("## "):
            body.append("<h2>%s</h2>" % escaped[3:])
        elif line.startswith("### "):
            body.append("<h3>%s</h3>" % escaped[4:])
        elif line.startswith("> "):
            body.append("<blockquote>%s</blockquote>" % escaped[5:])
        elif line.startswith("|"):
            cells = [c.strip() for c in escaped.strip("|").split("|")]
            if all(set(c) <= {"-", " ", ":"} for c in cells):
                continue
            if not in_table:
                body.append("<table>")
                in_table = True
                body.append("<tr>" + "".join("<th>%s</th>" % c for c in cells)
                            + "</tr>")
            else:
                body.append("<tr>" + "".join("<td>%s</td>" % c for c in cells)
                            + "</tr>")
        elif line.startswith("- ") or line.startswith("  - "):
            if not in_list:
                body.append("<ul>")
                in_list = True
            body.append("<li>%s</li>" % escaped.lstrip("- ").lstrip())
        elif line.startswith("_") and line.endswith("_"):
            body.append("<p><em>%s</em></p>" % escaped.strip("_"))
        else:
            body.append("<p>%s</p>" % escaped)
    if in_list:
        body.append("</ul>")
    if in_table:
        body.append("</table>")
    style = ("body{font-family:Georgia,'Songti SC',serif;max-width:820px;"
             "margin:40px auto;padding:0 20px;color:#20241F;line-height:1.6}"
             "h1{border-bottom:3px solid #1E5C4F;padding-bottom:8px}"
             "h2{margin-top:1.6em;color:#1E5C4F}h3{color:#4C4A40}"
             "table{border-collapse:collapse;width:100%;font-size:13px}"
             "td,th{border:1px solid #D5CDB9;padding:5px 9px;text-align:left}"
             "th{background:#F0EBDD}blockquote{border-left:4px solid #B98A2E;"
             "margin:0;padding:4px 14px;background:#F8F4E9}"
             "li{margin:4px 0}em{color:#6E685A}")
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            "<title>Statement Analysis Decision Record</title>"
            "<style>%s</style></head><body>%s</body></html>"
            % (style, "".join(body)))
