# -*- coding: utf-8 -*-
"""Render build_report() markdown into a self-contained, print-ready HTML report.

Design: the markdown produced by domain.report.build_report has a stable,
hand-controlled structure. We parse it line-by-line instead of pulling in a
markdown dependency, so the skill stays dependency-free and offline-safe.

Output uses the same visual language as the accompanying training courseware.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any, Dict, List

CSS = r"""
:root{--ink:#1a2230;--ink2:#4a5568;--ink3:#718096;--line:#dde3ea;--bg:#f5f7fa;--card:#fff;
--blue:#1e5aa8;--blue-bg:#eef4fc;--blue-line:#cfe0f5;--red:#b4232a;--red-bg:#fdf0f0;--red-line:#f3c9c9;
--amber:#9a6700;--amber-bg:#fff8e6;--amber-line:#f0dfae;--green:#1d7a56;--green-bg:#eaf7f1;--green-line:#bfe6d5;
--purple:#6b46a3;--purple-bg:#f4effc;--purple-line:#dccdf2}
*{box-sizing:border-box;margin:0;padding:0}
html{scroll-behavior:smooth}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--ink);line-height:1.75;font-size:15px}
.wrap{max-width:1080px;margin:0 auto;padding:32px 24px 70px}
.cover{background:linear-gradient(135deg,#122b4d 0%,#1e5aa8 60%,#2f7fd1 100%);color:#fff;border-radius:18px;padding:40px 44px;margin-bottom:24px;position:relative;overflow:hidden;box-shadow:0 18px 44px rgba(18,43,77,.22)}
.cover::after{content:'';position:absolute;right:-70px;top:-70px;width:280px;height:280px;border-radius:50%;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.12)}
.chapter-tag{display:inline-block;background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.3);padding:5px 14px;border-radius:99px;font-size:12px;margin-bottom:14px;letter-spacing:1px}
.cover h1{font-size:28px;margin-bottom:10px;font-weight:650;position:relative;z-index:1}
.cover .sub{font-size:14.5px;opacity:.92;margin-bottom:18px;position:relative;z-index:1}
.cover .meta{display:flex;flex-wrap:wrap;gap:9px;position:relative;z-index:1}
.cover .meta span{background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.22);padding:5px 13px;border-radius:99px;font-size:12px}
.verdict{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:24px 28px;margin-bottom:20px;box-shadow:0 2px 8px rgba(20,40,70,.03)}
.verdict .big{font-size:23px;font-weight:750;margin-bottom:8px}
.verdict .big.pass{color:var(--green)}.verdict .big.attention{color:var(--red)}.verdict .big.review{color:var(--amber)}
.kv{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}
.kv span{background:#f4f7fb;border:1px solid var(--line);border-radius:7px;padding:6px 12px;font-size:12.5px;color:var(--ink2)}
section{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:26px 30px;margin-bottom:18px;box-shadow:0 2px 8px rgba(20,40,70,.03)}
h2{font-size:18px;color:var(--ink);border-left:4px solid var(--blue);padding-left:13px;margin-bottom:16px;font-weight:650}
h3{font-size:15px;color:var(--blue);margin:20px 0 9px;font-weight:650}
p{margin:8px 0;color:var(--ink2)}
.alert{background:var(--red-bg);border:1px solid var(--red-line);border-left:4px solid var(--red);border-radius:8px;padding:14px 18px;margin:13px 0;color:#7a1c22}
.ok{background:var(--green-bg);border:1px solid var(--green-line);border-left:4px solid var(--green);border-radius:8px;padding:14px 18px;margin:13px 0;color:#125c42}
.method{background:var(--purple-bg);border:1px solid var(--purple-line);border-left:4px solid var(--purple);border-radius:8px;padding:14px 18px;margin:13px 0;color:#4c2f7a}
table{width:100%;border-collapse:collapse;margin:13px 0;font-size:13px}
th{background:#eef2f7;color:var(--ink);text-align:left;padding:9px 11px;border:1px solid var(--line);font-weight:650}
td{padding:8px 11px;border:1px solid var(--line);color:var(--ink2);vertical-align:top}
tr:nth-child(even) td{background:#fafbfd}
b{color:var(--ink)}
.tag{display:inline-block;padding:2px 8px;border-radius:5px;font-size:11px;font-weight:650;background:var(--blue-bg);color:var(--blue);margin-right:6px}
.tag.strong{background:var(--red-bg);color:var(--red)}
.tag.weak{background:var(--purple-bg);color:var(--purple)}
.tag.hard{background:var(--amber-bg);color:var(--amber)}
ul,ol{margin:8px 0 8px 22px}li{margin:4px 0;color:var(--ink2)}
hr{border:0;border-top:1px solid var(--line);margin:18px 0}
.foot{font-size:12px;color:var(--ink3);text-align:center;margin-top:24px;line-height:1.8}
@media print{body{background:#fff;font-size:11pt}.wrap{max-width:none;padding:0}section{break-inside:avoid;box-shadow:none}.cover{box-shadow:none}}
@media(max-width:700px){.cover h1{font-size:22px}}
"""


def _inline(text: str) -> str:
    """Escape then restore **bold** and *italic*."""
    out = html.escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", out)
    return out


def _table_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(md: str, evidence: Dict[str, Any], source_label: str = "") -> str:
    """Convert build_report markdown to a complete standalone HTML document."""
    lines = md.split("\n")
    body: List[str] = []
    i, n = 0, len(lines)
    in_section = False

    while i < n:
        line = lines[i].rstrip()
        if not line:
            i += 1
            continue
        if line.startswith("# "):           # report title -> cover handled outside
            i += 1
            continue
        if line.startswith("## "):
            if in_section:
                body.append("</section>")
            body.append("<section><h2>%s</h2>" % _inline(line[3:]))
            in_section = True
            i += 1
            continue
        if line.startswith("### "):
            title = line[4:]
            cls = ""
            if "硬证据" in title:
                cls = " hard"
            elif "强线索" in title:
                cls = " strong"
            elif "弱线索" in title:
                cls = " weak"
            body.append('<h3><span class="tag%s">%s</span>%s</h3>'
                        % (cls, {" hard": "硬证据", " strong": "强线索",
                                 " weak": "弱线索", "": "线索"}[cls],
                           _inline(re.sub(r"^\d+\.\s*【[^】]+】", "", title))))
            i += 1
            continue
        if line.strip() == "---":
            i += 1
            continue
        if line.startswith("|") and i + 1 < n and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1].strip()):
            hdr = _table_row(line)
            i += 2
            rows: List[List[str]] = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(_table_row(lines[i]))
                i += 1
            body.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>"
                        % ("".join("<th>%s</th>" % _inline(c) for c in hdr),
                           "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _inline(c) for c in r)
                                   for r in rows)))
            continue
        if line.startswith("- "):
            items = []
            while i < n and lines[i].strip().startswith("- "):
                items.append("<li>%s</li>" % _inline(lines[i].strip()[2:]))
                i += 1
            body.append("<ul>%s</ul>" % "".join(items))
            continue
        # plain paragraph: join wrapped lines until blank / structural line
        para = [line]
        i += 1
        while i < n and lines[i].strip() and not re.match(
                r"^(#{1,3} |- |\||---|\*本报告)", lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        text = " ".join(para)
        if text.startswith("*本报告"):
            body.append('<div class="foot">%s</div>' % _inline(text.strip("*")))
        else:
            body.append("<p>%s</p>" % _inline(text))
    if in_section:
        body.append("</section>")

    verdict = str(evidence.get("verdict_text") or "证据不足")
    v = str(evidence.get("verdict") or "")
    vcls = {"pass": "pass", "attention": "attention", "review": "review"}.get(v, "")
    level = evidence.get("data_level") or {}
    level_text = "%s %s" % (level.get("level") or "—", level.get("label") or "")
    prob = evidence.get("probability") or {}
    prob_num = int(prob.get("concern_probability") or 0)
    prob_label = str(prob.get("level") or "—")
    prob_cls = "pass" if prob_num < 30 else ("review" if prob_num < 60 else "attention")
    reasons = evidence.get("reasons") or []
    counts = {"hard": 0, "strong": 0, "weak": 0}
    n_prior = 0
    for r in reasons:
        if r.get("source") == "industry":
            n_prior += 1
            continue
        s = str(r.get("strength") or "")
        if s in counts:
            counts[s] += 1
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    sub = html.escape(source_label or "报表数据")

    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>报表合理性判断报告 · %s</title><style>%s</style></head>
<body><div class="wrap">
<div class="cover"><div class="chapter-tag">statement-sift · 财务报表核查线索</div>
<h1>报表合理性判断报告</h1>
<div class="sub">%s</div>
<div class="meta"><span>数据来源：%s</span><span>生成时间：%s</span><span>模型版本：%s</span><span>筛查性判断 · 非审计结论</span></div></div>
<div class="verdict"><div class="big %s">疑似编造概率：%d%% — %s</div>
<div class="kv"><span>筛查结论：%s</span><span>数据层级：%s</span><span>命中理由：%d 项（硬证据 %d · 强线索 %d · 行业先验 %d · 弱线索 %d）</span>
<span>数据分层上限：%s</span></div>
<div class="kv"><span>建议动作：%s</span><span>计分：基础 %d + 硬 %d + 强 %d + 行业先验 %d（%d 条×%d）+ 弱 %d + 多命中 %d</span></div></div>
%s
<div class="foot">本报告由 statement-sift 自动生成，仅作为核查线索，不构成审计结论。<br>所有疑点均须以原始凭证与现场核实结果为准。</div>
</div></body></html>""" % (
        html.escape(verdict), CSS, html.escape(verdict), sub, stamp,
        html.escape(str(prob.get("model_version") or "—")),
        prob_cls, prob_num, html.escape(prob_label),
        html.escape(verdict), level_text, len(reasons), counts["hard"],
        counts["strong"], n_prior, counts["weak"],
        html.escape(str(level.get("confidence_ceiling") or "—")),
        html.escape(str(prob.get("recommended_action") or "—")),
        int((prob.get("score_breakdown") or {}).get("base") or 0),
        int((prob.get("score_breakdown") or {}).get("hard_points") or 0),
        int((prob.get("score_breakdown") or {}).get("strong_points") or 0),
        int((prob.get("score_breakdown") or {}).get("industry_points") or 0),
        int((prob.get("score_breakdown") or {}).get("industry_count") or 0),
        int(prob.get("industry_weight_each") or 12),
        int((prob.get("score_breakdown") or {}).get("weak_points") or 0),
        int((prob.get("score_breakdown") or {}).get("multi_hit_bonus") or 0),
        "\n".join(body))
