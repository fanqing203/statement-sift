# -*- coding: utf-8 -*-
"""Analysis decision record: evidence-labeled markdown/HTML with the
data-quality appendix (every cleaned/imputed cell in the log)."""
from __future__ import annotations

import html as html_lib
import re
from typing import Any, Dict, List, Optional

from .ingest import ROW_WIDTH_MARKER, detect_caliber_conflicts


def _fmt(value: Optional[float], percent: bool = False) -> str:
    if value is None:
        return "—"
    if percent:
        return "%.1f%%" % (value * 100.0)
    if abs(value) >= 1e6:
        return "{:,.0f}".format(value)
    return "%.2f" % value


def _status_tag(status: Optional[str]) -> str:
    """Same vocabulary as RatioValue.status: measured / estimated /
    unavailable. An imputed cell or an averaged balance downgrades to
    estimated — the brief must not claim more confidence than the engine."""
    if status == "measured":
        return "[measured]"
    if status in ("estimated", "imputed"):
        return "[estimated]"
    return "—"


def _fmt_share(value: Optional[float]) -> str:
    return "—" if value is None else "%.1f%%" % value


def _cagr_status(row: Dict[str, Any], cagr: Dict[str, Any],
                 imputed_cells: set) -> str:
    """A CAGR is only as measured as its endpoints: if either endpoint cell
    was imputed by the cleaner, the growth figure is estimated."""
    for label in (cagr.get("from"), cagr.get("to")):
        if (row.get("field"), label) in imputed_cells:
            return "estimated"
    return "measured"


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
    # Ingest-level notices travel through the cleaning log: a row whose width
    # could not be repaired is replaced by a marker, which the cleaner records
    # as malformed. Surface it here so the drop is never silent.
    actions = quality.get("actions") or []
    malformed_rows: List[str] = []
    for action in actions:
        original = str(action.get("original") or "")
        if original.startswith(ROW_WIDTH_MARKER) and original not in malformed_rows:
            malformed_rows.append(original)
    for original in malformed_rows[:5]:
        lines.append("- ⚠ 行内列数与表头不符，整行数值已丢弃：%s" % original)
    unmapped = quality.get("unmapped") or []
    if unmapped:
        lines.append("- Unmapped columns (ignored): " +
                     ", ".join(unmapped[:10]))
    mapped = quality.get("mapped") or {}
    chosen = {canon: raw for raw, canon in mapped.items()}
    for warning in detect_caliber_conflicts(
            list(mapped.keys()) + list(unmapped), chosen):
        lines.append("- ⚠ %s" % warning)
    if mapped:
        lines.append("- Column mapping 列映射（原表头 → 字段）:")
        lines.append("| 原表头 | 字段 |")
        lines.append("| --- | --- |")
        for raw, canon in mapped.items():
            lines.append("| %s | %s |" % (str(raw).replace("|", "｜"), canon))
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
                value = cell.get("value")
                status = cell.get("status")
                if value is None:
                    cells.append("—")
                else:
                    cells.append("%s %s" % (_fmt(value, row["percent"]),
                                            _status_tag(status)))
            lines.append("| %s | %s |" % (row["label"], " | ".join(cells)))
        lines.append("")
    lines.append("_[measured] = read directly from the imported table; "
                 "[estimated] = an input was imputed, derived, or averaged; "
                 "— = unavailable. Formulas are printed in-app per ratio._")
    lines.append("")

    if dupont.get("available") and dupont.get("attributions"):
        lines.append("## 3 · DuPont driver attribution 杜邦归因")
        dupont_status = {period.get("period"): period.get("status")
                         for period in dupont.get("periods") or []}
        for att in dupont["attributions"]:
            pair_status = (dupont_status.get(att["from_period"]),
                           dupont_status.get(att["to_period"]))
            roe_tag = "[estimated]" if "estimated" in pair_status \
                else "[measured]"
            lines.append("- %s → %s: ROE %.1f%% → %.1f%% (Δ %+.1fpp) "
                         "%s" % (att["from_period"], att["to_period"],
                                 att["roe_from_pct"], att["roe_to_pct"],
                                 att["delta_pp"], roe_tag))
            if att.get("rows"):
                for row in att["rows"]:
                    lines.append("  - %s: %.3f → %.3f, contribution %+.1fpp "
                                 "[estimated: log-decomposition]" % (
                                     row["factor"], row["from"], row["to"],
                                     row["contribution_pp"]))
            else:
                lines.append("  - %s" % att["note"])
        lines.append("")

    lines.append("## 4 · Trends 趋势")
    if trends.get("available"):
        imputed_cells = {(action.get("field"), action.get("period"))
                         for action in actions
                         if action.get("kind") == "imputed"}
        for row in trends["rows"]:
            cagr = row.get("cagr")
            if cagr and cagr.get("cagr_pct") is not None:
                tag = _status_tag(_cagr_status(row, cagr, imputed_cells))
                lines.append("- %s: CAGR %.1f%% (%s → %s, %s) %s" % (
                    row["label"], cagr["cagr_pct"], cagr["from"], cagr["to"],
                    cagr["note"], tag))
    else:
        lines.append("- 数据不足，跳过（少于两个可比期间）")
    lines.append("")

    lines.append("### 结构分析（共同比） Common-size")
    if common.get("available"):
        sections = (
            ("利润表 · 各科目占营业收入", common.get("income_vs_revenue") or []),
            ("资产负债表 · 各科目占总资产", common.get("balance_vs_assets") or []),
        )
        for title, rows in sections:
            if not rows:
                continue
            share_periods = list(dict.fromkeys(
                period for row in rows for period in row["periods"]))
            lines.append("**%s**" % title)
            lines.append("| 科目 | " + " | ".join(share_periods) + " |")
            lines.append("|" + " --- |" * (len(share_periods) + 1))
            for row in rows:
                label = row.get("zh") or row.get("label") or row.get("field")
                if row.get("zh") and row.get("label"):
                    label = "%s %s" % (row["zh"], row["label"])
                cells = [_fmt_share(row["periods"].get(period))
                         for period in share_periods]
                lines.append("| %s | %s |" % (label, " | ".join(cells)))
            lines.append("")
    else:
        lines.append("- 数据不足，跳过（需要可用的利润表或资产负债表科目及其分母）")
        lines.append("")

    lines.append("## 5 · Red-flag screen 红旗筛查")
    for flag in flags:
        if flag["confidence"] == "not-evaluable":
            lines.append("- ▢ **%s** — not evaluable: %s" % (
                flag["id"], flag["summary"]))
            continue
        mark = "⚑" if flag["triggered"] else "▢"
        lines.append("- %s **%s** (%s severity, %s confidence) — %s "
                     "[rule-based screen; rule: %s]" % (mark, flag["id"],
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
