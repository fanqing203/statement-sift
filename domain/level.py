# -*- coding: utf-8 -*-
"""数据丰富度分层（L0–L3）：先回答「这份报表够不够支撑判断」。

同样一句「存疑」，基于 3 个科目的报表和基于 5 期、20 多个科目的报表，
可信度天差地别。本模块在跑任何规则之前先给报表定级，并说明「本层结论
最多能说到什么程度」以及「补什么数据能升级」。

分层只看数据覆盖面，不看数字好坏：一张科目齐全但全是编造数字的报表
仍然是 L3——分层约束的是结论强度上限，不是报表的可信度本身。

判定规则（严格按规格，自上而下取第一个满足的层级）：
    L3  periods >= 5 且 有经营现金流 且 有流动资产负债明细 且 科目数 >= 18
    L2  periods >= 3 且 有经营现金流 且 科目数 >= 14
    L1  periods >= 1 且 科目数 >= 8 且 有营业收入 + 净利润 + 资产总计
    L0  其余

「科目数」统计的是在任一期间出现过非空值的规范科目（model.FIELDS），
不含 clean.py 补出来的辅助科目（如 tax_payable、icf），避免同一份数据
因辅助字段的多少而虚高。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from .model import FIELDS, StatementTable

LEVEL_ORDER = ("L0", "L1", "L2", "L3")

LEVEL_LABELS: Dict[str, str] = {
    "L0": "极简",
    "L1": "基础",
    "L2": "标准",
    "L3": "完整",
}

# 本层结论强度上限（规格固定文案，不得随数据变化）
CONFIDENCE_CEILING: Dict[str, str] = {
    "L0": "仅线索：数据不足，不能下存疑或不存疑的结论",
    "L1": "存疑/不存疑：可判有无明显异常，不下定性结论",
    "L2": "较高可信：可给出核查清单，仍需人工核实",
    "L3": "高可信：结论接近专业尽调水平",
}

# clean.py 之后主字段名是 ocf；这里兼容调用方手工塞入的长名。
_CASHFLOW_ALIASES: Sequence[str] = (
    "ocf", "operating_cash_flow", "cashflow_operating", "ocf_net")

# 直接决定层级升降的六个关键科目，顺序即展示顺序。
_KEY_FIELDS: Sequence[str] = (
    "total_assets", "revenue", "net_income", "ocf",
    "current_assets", "current_liabilities")

# 默认阈值；cfg 可覆盖（便于不同行业或演示场景微调）。
_DEFAULTS: Dict[str, int] = {
    "level1_min_fields": 8,
    "level2_min_fields": 14,
    "level2_min_periods": 3,
    "level3_min_fields": 18,
    "level3_min_periods": 5,
}


def _thresholds(cfg: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """读取数值阈值；非法值一律回退默认，绝不因配置写错而崩。"""
    out = dict(_DEFAULTS)
    for key in out:
        if not cfg or key not in cfg:
            continue
        try:
            value = int(float(cfg[key]))
        except (TypeError, ValueError):
            continue
        if value > 0:
            out[key] = value
    return out


def _labels(table: StatementTable) -> List[str]:
    """期间标签：优先用 table.periods，缺失时从 values 的键反推。"""
    labels = list(table.period_labels)
    if labels:
        return labels
    seen = set()
    for by_period in (table.values or {}).values():
        seen.update(by_period.keys())
    return sorted(seen)


def _has_any(table: StatementTable, names: Iterable[str],
             labels: Sequence[str]) -> bool:
    """任一科目在任一期间有非空值。"""
    for name in names:
        for label in labels:
            if table.get(name, label) is not None:
                return True
    return False


def _present_fields(table: StatementTable,
                    labels: Sequence[str]) -> List[str]:
    """在任一期间出现过非空值的规范科目（按 FIELDS 的展示顺序）。"""
    present = []
    for fieldname in FIELDS:
        for label in labels:
            if table.get(fieldname, label) is not None:
                present.append(fieldname)
                break
    return present


# 升级提示是给人看的，用业务口头说法而不是模型里的展示名。
_HINT_ZH = {"net_income": "净利润"}


def _zh_list(fields: Sequence[str]) -> str:
    return "、".join(_HINT_ZH.get(f, FIELDS[f]["zh"]) for f in fields)


def _hint_l0(missing_core: Sequence[str], field_count: int,
             periods: int) -> str:
    if periods == 0:
        return "导入至少 1 期资产负债表与利润表（8 个以上科目）即可升到 L1"
    if missing_core:
        hint = "补充%s即可升到 L1" % _zh_list(missing_core)
        if field_count < 8:
            hint = hint[:-len("即可升到 L1")] + \
                "，并把科目补到 8 个以上即可升到 L1"
        return hint
    return ("再补充 %d 个科目（现仅 %d 个）即可升到 L1"
            % (max(1, 8 - field_count), field_count))


def _hint_l1(has_cashflow: bool, periods: int, field_count: int) -> str:
    blockers: List[str] = []
    if not has_cashflow:
        blockers.append("补充现金流量表数据")
    if periods < 3:
        blockers.append("补齐至 3 期以上数据")
    if field_count < 14:
        blockers.append("再补充 %d 个科目" % (14 - field_count))
    return "、".join(blockers) + "可升到 L2"


def _hint_l2(periods: int, has_balance_detail: bool,
             field_count: int) -> str:
    blockers: List[str] = []
    need_periods = periods < 5
    need_detail = not has_balance_detail
    if need_periods and need_detail:
        # 与规格示例逐字一致的说法
        blockers.append("补充 5 期以上数据与资产负债明细")
    else:
        if need_periods:
            blockers.append("补充至 5 期以上数据")
        if need_detail:
            blockers.append("补充流动资产合计与流动负债合计")
    if field_count < 18:
        blockers.append("再补充 %d 个科目" % (18 - field_count))
    return "、".join(blockers) + "可升到 L3"


def assess_level(table: StatementTable,
                 cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """评估一份报表的数据丰富度并给出结论强度上限。

    返回:
      {
        "level": "L0"|"L1"|"L2"|"L3",
        "label": "极简"|"基础"|"标准"|"完整",
        "periods": int,
        "field_count": int,          # 非 None 的已映射字段数
        "has_cashflow": bool,
        "has_balance_detail": bool,
        "missing_key_fields": [...],  # 缺失的关键科目（规范字段名）
        "upgrade_hint": "...",       # 升到下一层需要什么（人话）
        "confidence_ceiling": "...", # 本层结论强度上限（人话）
      }
    """
    thresholds = _thresholds(cfg)
    labels = _labels(table)
    periods = len(labels)

    present = _present_fields(table, labels)
    field_count = len(present)
    has_cashflow = _has_any(table, _CASHFLOW_ALIASES, labels)
    has_balance_detail = (_has_any(table, ("current_assets",), labels) and
                          _has_any(table, ("current_liabilities",), labels))

    missing_key_fields = [f for f in _KEY_FIELDS
                          if not _has_any(table, (f,), labels)]

    if (periods >= thresholds["level3_min_periods"] and has_cashflow and
            has_balance_detail and
            field_count >= thresholds["level3_min_fields"]):
        level = "L3"
    elif (periods >= thresholds["level2_min_periods"] and has_cashflow and
          field_count >= thresholds["level2_min_fields"]):
        level = "L2"
    elif (periods >= 1 and field_count >= thresholds["level1_min_fields"] and
          _has_any(table, ("revenue",), labels) and
          _has_any(table, ("net_income",), labels) and
          _has_any(table, ("total_assets",), labels)):
        level = "L1"
    else:
        level = "L0"

    if level == "L0":
        missing_core = [f for f in ("total_assets", "revenue", "net_income")
                        if f in missing_key_fields]
        upgrade_hint = _hint_l0(missing_core, field_count, periods)
    elif level == "L1":
        upgrade_hint = _hint_l1(has_cashflow, periods, field_count)
    elif level == "L2":
        upgrade_hint = _hint_l2(periods, has_balance_detail, field_count)
    else:
        upgrade_hint = "已是最高层级 L3，数据完整，无需升级"

    return {
        "level": level,
        "label": LEVEL_LABELS[level],
        "periods": periods,
        "field_count": field_count,
        "has_cashflow": has_cashflow,
        "has_balance_detail": has_balance_detail,
        "missing_key_fields": missing_key_fields,
        "upgrade_hint": upgrade_hint,
        "confidence_ceiling": CONFIDENCE_CEILING[level],
    }
