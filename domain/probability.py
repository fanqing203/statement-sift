# -*- coding: utf-8 -*-
"""疑似编造概率（与 small-business-report-authenticity 同口径）。

把证据力映射成概率分（0–95，永不 100%）。所有权重、阈值、上限、分档
均来自 domain/scoring_model.json，调权重只改配置不改代码：
    hard     硬证据（勾稽层）    → 第1/2/3项按配置递减、之后尾项分；命中即有下限
    strong   强线索（合理性层）  → 每项配置分（默认15）
    industry 行业先验强线索      → 每项配置分（默认12，显式行业时命中，
                                  证据力低于通用强线索，不随缺数据惩罚稀释）
    weak     弱线索（编造特征层）→ 每项配置分（默认5，单独不定论）

基础分、命中≥6项加成、缺数据×系数、层级上限、结论地板、四档标签均在配置中。
概率是「筛查性关注概率」，不是造假认定；级别与行动建议由配置分档给出，
便于客户经理对两份工具的输出用同一把尺子解读。
"""
from __future__ import annotations

from typing import Any, Dict

from .scoring_model import get_model, model_version


def _level_of(prob: int, bands: list) -> tuple:
    for band in bands:
        if prob < int(band.get("max", 96)):
            return str(band.get("label", "")), str(band.get("action", ""))
    last = bands[-1] if bands else {}
    return str(last.get("label", "")), str(last.get("action", ""))


def compute_probability(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Derive a concern probability from the already-built evidence chain."""
    model = get_model()
    bands = model.get("bands") or []
    reasons = evidence.get("reasons") or []
    n_hard = sum(1 for r in reasons if r.get("strength") == "hard")
    n_strong = sum(1 for r in reasons if r.get("strength") == "strong"
                   and r.get("source") != "industry")
    n_industry = sum(1 for r in reasons if r.get("source") == "industry")
    n_weak = sum(1 for r in reasons if r.get("strength") == "weak")

    base = int(model.get("base_score", 8))
    hcfg = model.get("hard_evidence") or {}
    hard_weights = [int(x) for x in (hcfg.get("points") or [30, 20, 15])]
    tail = int(hcfg.get("tail_points", 8))
    hard_points = 0
    for i in range(n_hard):
        hard_points += hard_weights[i] if i < len(hard_weights) else tail
    strong_each = int((model.get("strong_clue") or {}).get("points", 15))
    industry_each = int((model.get("industry_prior") or {}).get("points", 12))
    weak_each = int((model.get("weak_clue") or {}).get("points", 5))

    score = base + hard_points + n_strong * strong_each + n_industry * industry_each \
        + n_weak * weak_each

    bcfg = model.get("multi_hit_bonus") or {}
    bonus = int(bcfg.get("points", 5)) if len(reasons) >= int(bcfg.get("threshold", 6)) else 0
    score += bonus
    if n_hard > 0:
        score = max(int(hcfg.get("floor_when_present", 85)), score)

    # 缺数据降置信度（不升概率）— reviewed 是「无法验证」，不是「有问题」
    reviewed = evidence.get("reviewed") or []
    checked = len(reviewed) + len(evidence.get("passed") or [])
    missing_rate = 0.0
    if checked > 0:
        missing_rate = len(reviewed) / checked
    pcfg = model.get("missing_data_penalty") or {}
    penalty = float(pcfg.get("factor", 0.9)) \
        if missing_rate > float(pcfg.get("review_ratio_threshold", 0.3)) else 1.0
    # 行业先验命中是「已读到具体科目、已算出具体数值」的事实，不是补全或推测；
    # 缺数据惩罚只作用于通用证据分，避免小企业报表科目少就把硬疑点稀释掉。
    industry_points = n_industry * industry_each
    if pcfg.get("exempt_industry_points", True):
        score = score * penalty + industry_points * (1.0 - penalty)
    else:
        score = score * penalty

    level = str((evidence.get("data_level") or {}).get("level") or "L1")
    ceiling = int((model.get("level_ceiling") or {}).get(level, 85))
    floor = int(model.get("attention_floor", 40)) \
        if evidence.get("verdict") == "attention" else int(model.get("absolute_floor", 8))
    cap = int(model.get("absolute_cap", 95))
    prob = int(min(ceiling, cap, max(floor, round(score))))
    label, action = _level_of(prob, bands)

    return {
        "concern_probability": prob,
        "level": label,
        "recommended_action": action,
        "model_version": model_version(),
        "industry_weight_each": industry_each,
        "score_breakdown": {
            "base": base,
            "hard_count": n_hard, "hard_points": hard_points,
            "strong_count": n_strong, "strong_points": n_strong * strong_each,
            "industry_count": n_industry, "industry_points": industry_points,
            "weak_count": n_weak, "weak_points": n_weak * weak_each,
            "multi_hit_bonus": bonus,
            "missing_data_rate": round(missing_rate, 2),
            "confidence_factor": penalty,
            "data_level_ceiling": ceiling,
        },
        "note": "筛查性关注概率，非造假认定；须以原始凭证核实后定性。",
    }
