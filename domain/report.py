# -*- coding: utf-8 -*-
"""简易判断报告（Markdown）。

把 evidence.py 的证据链整理成一份客户经理能直接拿去用的报告：结论先行，
理由按证据力从重到轻编号，一条理由四段——现象、为什么可疑、需要核实、
怎么核实。通过项和无法判定项分开列，末尾给去重后的核查清单。

报告不引入任何新判断：它只搬运证据链里的数字和文案，因此报告里的每一句
都能回溯到某一层检查的原始输出。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

DISCLAIMER = "*本报告由 statement-sift 生成，仅作为核查线索，不构成审计结论。*"


def _cell(text: Any) -> str:
    """表格单元格：竖线转义、换行压平，避免把 Markdown 表格撑破。"""
    return str(text if text is not None else "").replace("|", "\\|") \
        .replace("\n", " ").strip()


def _bullet_list(items: Sequence[str]) -> List[str]:
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    if not cleaned:
        return ["- （材料清单暂缺，按下方核实步骤向企业索取）"]
    return ["- " + item for item in cleaned]


def _reason_block(reason: Dict[str, Any]) -> List[str]:
    rank = int(reason.get("rank") or 1)
    lines = [
        "### %d. 【%s】%s" % (rank, reason.get("strength_label") or "",
                              reason.get("title") or ""),
        "",
        "**现象**：%s" % (reason.get("finding") or "—"),
        "",
        "**为什么可疑**：%s" % (reason.get("why_suspicious") or "—"),
        "",
        "**需要核实**：",
    ]
    lines.extend(_bullet_list(reason.get("verify_what") or []))
    lines.extend([
        "",
        "**怎么核实**：%s" % (reason.get("how_to_verify") or "—"),
        "",
        "**其他可能解释**：%s" % (reason.get("alternative") or "—"),
        "",
        "---",
    ])
    return lines


def _passed_section(passed: Sequence[Dict[str, Any]]) -> List[str]:
    lines = ["## 二、已通过校验（证明本报告做过这些检查）", ""]
    if not passed:
        lines.append("本次没有可判定为通过的校验项。")
        return lines
    lines.extend(["| 校验项 | 结果 |", "|---|---|"])
    for entry in passed:
        note = entry.get("note") or ""
        result = "✅ 通过" + ("（%s）" % note if note else "")
        lines.append("| %s | %s |" % (_cell(entry.get("title")),
                                      _cell(result)))
    return lines


def _reviewed_section(reviewed: Sequence[Dict[str, Any]]) -> List[str]:
    lines = ['## 三、无法判定（缺数据，不是"通过"）', ""]
    if not reviewed:
        lines.append("本次没有无法判定的校验项。")
        return lines
    lines.extend(["| 校验项 | 原因 |", "|---|---|"])
    for entry in reviewed:
        lines.append("| %s | %s |" % (_cell(entry.get("title")),
                                      _cell(entry.get("reason"))))
    return lines


def _checklist_section(checklist: Sequence[Dict[str, Any]],
                       reasons: Sequence[Dict[str, Any]]) -> List[str]:
    lines = ["## 四、核查清单（给客户经理的行动项）", ""]
    if not checklist:
        lines.append("本次无需额外核查。")
        return lines
    title_by_id: Dict[str, str] = {}
    for reason in reasons:
        title_by_id.setdefault(str(reason.get("id")), str(reason.get("title") or ""))
    lines.extend(["| # | 要什么材料 | 用于核实 | 怎么拿 |", "|---|---|---|---|"])
    for index, entry in enumerate(checklist, start=1):
        used_for = "、".join(
            title_by_id.get(str(item_id), "")
            for item_id in entry.get("needed_by") or [])
        used_for = used_for.strip("、") or "多项核实"
        lines.append("| %d | %s | %s | %s |" % (
            index, _cell(entry.get("material")),
            _cell(used_for), _cell(entry.get("how"))))
    return lines


def build_report(evidence: Dict[str, Any], table: Any, clean_report: Any,
                 config: Optional[Dict[str, Any]] = None,
                 generated_at: Optional[str] = None,
                 tax_section: Optional[List[str]] = None) -> str:
    """生成 Markdown 格式的简易判断报告。

    evidence 必须来自 evidence.build_evidence；table/clean_report/config 预留给
    调用方补充上下文，当前版本不额外读取（报告只搬运证据链）。
    tax_section 为税收规则章节（由 domain/tax_rules.py 生成），可选。
    """
    reasons: List[Dict[str, Any]] = list(evidence.get("reasons") or [])
    counts = {"hard": 0, "strong": 0, "weak": 0}
    for reason in reasons:
        strength = str(reason.get("strength") or "")
        counts[strength] = counts.get(strength, 0) + 1

    level = evidence.get("data_level") or {}
    level_text = "%s %s" % (level.get("level") or "—",
                            level.get("label") or "")
    ceiling = level.get("confidence_ceiling") or ""
    if ceiling:
        level_text += "（%s）" % ceiling

    stamp = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M")

    prob = evidence.get("probability") or {}
    prob_line = ("**疑似编造概率：%d%% — %s**" % (
        int(prob.get("concern_probability") or 0), prob.get("level") or "—")) if prob else ""

    lines = [
        "# 报表合理性判断报告",
        "",
        prob_line,
        "**筛查结论：%s**" % (evidence.get("verdict_text") or "证据不足"),
        "- 数据层级：%s" % level_text,
        "- 命中理由：%d 项（硬证据 %d · 强线索 %d · 行业先验 %d · 弱线索 %d）"
        % (len(reasons), counts["hard"], counts["strong"],
           sum(1 for r in reasons if r.get("source") == "industry"),
           counts["weak"]),
        "- 生成时间：%s" % stamp,
        "",
        "---",
        "",
        "## 一、需要核实的理由（按证据力排序）",
        "",
    ]
    if reasons:
        for reason in reasons:
            lines.extend(_reason_block(reason))
            lines.append("")
    else:
        lines.extend(["本次没有命中任何需要核实的理由。", ""])

    lines.extend(_passed_section(evidence.get("passed") or []))
    lines.append("")
    lines.extend(_reviewed_section(evidence.get("reviewed") or []))
    lines.append("")
    lines.extend(_checklist_section(evidence.get("verify_checklist") or [],
                                    reasons))
    lines.append("")
    if tax_section:
        lines.extend(tax_section)
        lines.append("")
    lines.extend(["---", "", DISCLAIMER, ""])
    return "\n".join(lines)
