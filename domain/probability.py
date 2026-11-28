# -*- coding: utf-8 -*-
"""疑似编造概率（与 small-business-report-authenticity 同口径）。

把证据力映射成概率分（0–95，永不 100%）：
    hard     硬证据（勾稽层）    → 第1项+30、第2项+20、第3项+15、之后+8；有L0下限85
    strong   强线索（合理性层）  → 每项+15
    industry 行业先验强线索      → 每项+10（行业常识固化，依赖行业假设，
                                  证据力略低于通用统计异常，故比 strong 低 5 分）
    weak     弱线索（编造特征层）→ 每项+5（弱线索单独不触发高概率）

基础 8 分；命中≥6 项 +5；缺数据（review 占比>30%）×0.9 降置信度；
数据层级限制概率上限：L1≤85、L2≤90、L3≤95。封顶 95，下限 8。
一致性地板：verdict=attention 时概率不低于 40，避免"结论存疑但概率显示低度关注"。

概率是「筛查性关注概率」，不是造假认定。级别/行动建议与原技能完全一致，
便于客户经理对两份工具的输出用同一把尺子解读。
"""
from __future__ import annotations

from typing import Any, Dict

LEVEL_CEILING = {"L0": 60, "L1": 85, "L2": 90, "L3": 95}


def _level_of(prob: int) -> tuple:
    if prob < 30:
        return "低度关注", "正常核查即可"
    if prob < 60:
        return "需核实", "调取证据但不宜先下结论"
    if prob < 80:
        return "高度可疑", "逐项取证，暂停采信"
    return "极可能不真实", "未澄清前不采信，全面取证"


def compute_probability(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Derive a concern probability from the already-built evidence chain."""
    reasons = evidence.get("reasons") or []
    n_hard = sum(1 for r in reasons if r.get("strength") == "hard")
    n_strong = sum(1 for r in reasons if r.get("strength") == "strong"
                   and r.get("source") != "industry")
    n_industry = sum(1 for r in reasons if r.get("source") == "industry")
    n_weak = sum(1 for r in reasons if r.get("strength") == "weak")

    score = 8
    hard_points = 0
    for i in range(n_hard):
        hard_points += [30, 20, 15][i] if i < 3 else 8
    score += hard_points
    score += n_strong * 15
    # 行业先验单列权重：证据力略低于通用强线索，且只在显式指定行业时命中。
    score += n_industry * 10
    score += n_weak * 5

    bonus = 5 if len(reasons) >= 6 else 0
    score += bonus
    if n_hard > 0:
        score = max(85, score)

    # 缺数据降置信度（不升概率）— reviewed 是「无法验证」，不是「有问题」
    reviewed = evidence.get("reviewed") or []
    checked = len(reviewed) + sum(1 for p in (evidence.get("passed") or []) if True)
    # passed 字段可能是字符串列表或字典列表，用 reason_count 兜底
    missing_rate = 0.0
    if checked > 0:
        missing_rate = len(reviewed) / checked
    penalty = 0.9 if missing_rate > 0.3 else 1.0
    # 行业先验命中是「已读到具体科目、已算出具体数值」的事实，不是补全或推测；
    # 缺数据惩罚只作用于通用证据分，避免小企业报表科目少就把硬疑点稀释掉。
    score = score * penalty + n_industry * 10 * (1.0 - penalty)

    level = str((evidence.get("data_level") or {}).get("level") or "L1")
    ceiling = LEVEL_CEILING.get(level, 85)
    floor = 40 if evidence.get("verdict") == "attention" else 8
    prob = int(min(ceiling, 95, max(floor, round(score))))
    label, action = _level_of(prob)

    return {
        "concern_probability": prob,
        "level": label,
        "recommended_action": action,
        "score_breakdown": {
            "base": 8,
            "hard_count": n_hard, "hard_points": hard_points,
            "strong_count": n_strong, "strong_points": n_strong * 15,
            "industry_count": n_industry, "industry_points": n_industry * 10,
            "weak_count": n_weak, "weak_points": n_weak * 5,
            "multi_hit_bonus": bonus,
            "missing_data_rate": round(missing_rate, 2),
            "confidence_factor": penalty,
            "data_level_ceiling": ceiling,
        },
        "note": "筛查性关注概率，非造假认定；须以原始凭证核实后定性。",
    }
