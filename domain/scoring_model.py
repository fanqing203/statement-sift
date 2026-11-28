# -*- coding: utf-8 -*-
"""合理性概率模型配置加载器。

所有计分权重、阈值、上限与分档集中定义在 scoring_model.json，代码只读配置，
调权重不再改代码。加载顺序：环境变量 STATEMENT_SIFT_MODEL 指定路径 →
本模块同目录下 scoring_model.json。文件缺失或损坏时回退到内置默认值，
保证离线/移植场景不崩。

对外接口：
    get_model() -> dict             返回配置副本（调用方修改不污染全局）
    model_version() -> str          模型版本号，写进报告便于追溯
    reset_model_cache()             测试用，清缓存 forceread
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict

DEFAULT_MODEL: Dict[str, Any] = {
    "version": "1.0.0",
    "name": "报表合理性关注概率模型",
    "description": "筛查性关注概率，不是造假认定。",
    "base_score": 8,
    "hard_evidence": {"points": [30, 20, 15], "tail_points": 8,
                      "floor_when_present": 85},
    "strong_clue": {"points": 15},
    "industry_prior": {"points": 12},
    "weak_clue": {"points": 5},
    "multi_hit_bonus": {"threshold": 6, "points": 5},
    "missing_data_penalty": {"review_ratio_threshold": 0.3, "factor": 0.9,
                             "exempt_industry_points": True},
    "level_ceiling": {"L0": 60, "L1": 85, "L2": 90, "L3": 95},
    "absolute_cap": 95,
    "absolute_floor": 8,
    "attention_floor": 40,
    "bands": [
        {"max": 30, "label": "低度关注", "action": "正常核查即可"},
        {"max": 60, "label": "需核实", "action": "调取证据但不宜先下结论"},
        {"max": 80, "label": "高度可疑", "action": "逐项取证，暂停采信"},
        {"max": 95, "label": "极可能不真实", "action": "未澄清前不采信，全面取证"},
    ],
}

_CACHE: Dict[str, Any] = {}
_MODEL_PATH: Path = Path(__file__).resolve().with_name("scoring_model.json")


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def model_path() -> Path:
    override = os.environ.get("STATEMENT_SIFT_MODEL")
    return Path(override).expanduser() if override else _MODEL_PATH


def get_model() -> Dict[str, Any]:
    """读取模型配置；文件不可用则回退内置默认。结果深拷贝，改了不影响下次读取。"""
    cached = _CACHE.get("model")
    if cached is not None:
        return copy.deepcopy(cached)
    path = model_path()
    model = copy.deepcopy(DEFAULT_MODEL)
    try:
        with path.open("r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            model = _deep_merge(DEFAULT_MODEL, loaded)
    except (OSError, ValueError, TypeError):
        pass
    _CACHE["model"] = model
    return copy.deepcopy(model)


def model_version() -> str:
    return str(get_model().get("version") or "1.0.0")


def reset_model_cache() -> None:
    _CACHE.clear()
