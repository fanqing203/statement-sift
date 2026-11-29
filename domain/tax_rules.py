# -*- coding: utf-8 -*-
"""企业基本税收规则查询与核查提示（2026 现行口径）。

数据源：data/tax-rules-2026.json，与 Obsidian「企业税收规则2026」知识库同源。
本模块只输出「应有的税率/身份标尺」和「核查提示」，**不新增概率证据、不改权重**——
概率模型已锁定（MODEL_CARD.md v1.0.0），税收规则用来指导人工取证，不参与计分。

主要功能：
    industry_vat_rate(name)        按行业查一般纳税人增值税率
    expected_cit_rate(pretax, ...) 按利润/人数/资产推导应有企业所得税率
    check_tax_consistency(table)   核查身份与税负错配，输出提示列表
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "tax-rules-2026.json"
_CACHE: Dict[str, Any] = {}


def _deep_merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def rules_path() -> Path:
    override = os.environ.get("STATEMENT_SIFT_TAX_RULES")
    return Path(override).expanduser() if override else _DATA_PATH


def get_rules() -> Dict[str, Any]:
    """读取税收规则；文件不可用则返回空结构，不抛异常。结果深拷贝。"""
    cached = _CACHE.get("rules")
    if cached is not None:
        return copy.deepcopy(cached)
    result: Dict[str, Any] = {}
    try:
        with rules_path().open("r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            result = loaded
    except (OSError, ValueError, TypeError):
        pass
    _CACHE["rules"] = result
    return copy.deepcopy(result)


def reset_cache() -> None:
    _CACHE.clear()


def industry_vat_rate(name: Optional[str]) -> Optional[Dict[str, Any]]:
    """行业名 → 增值税率与税目；无法识别返回 None。"""
    rules = get_rules()
    mapping = rules.get("industry_vat") or {}
    key = str(name or "").strip()
    if not key:
        return None
    if key in mapping:
        return dict(mapping[key], industry=key)
    for alias, item in mapping.items():
        if alias in key or key in alias:
            return dict(item, industry=alias)
    return None


def expected_cit_rate(pretax: Optional[float],
                      employees: Optional[int] = None,
                      assets: Optional[float] = None,
                      high_tech: bool = False,
                      western: bool = False) -> Dict[str, Any]:
    """推导应有企业所得税率与资格说明。人数/资产缺省时给出条件提示。"""
    rules = get_rules()
    cit = rules.get("cit") or {}
    small = cit.get("small_low_profit") or {}
    conds = small.get("conditions") or {}
    base_rate = float(cit.get("standard_rate") or 0.25)

    income_ok = pretax is not None and pretax <= float(
        conds.get("annual_taxable_income_max") or 3e6)
    staff_ok = employees is None or employees <= int(conds.get("employees_max") or 300)
    asset_ok = assets is None or assets <= float(conds.get("assets_max") or 5e7)
    small_ok = bool(income_ok and staff_ok and asset_ok)

    rate = base_rate
    basis = "企业所得税基准税率 25%"
    if high_tech:
        rate = float(cit.get("high_tech_rate") or 0.15)
        basis = "高新技术企业 15%（须有效认定）"
    elif western:
        rate = float(cit.get("western_development_rate") or 0.15)
        basis = "西部大开发鼓励类产业 15%（主营收入占比≥60%）"
    elif small_ok:
        rate = float(small.get("effective_rate") or 0.05)
        basis = "小型微利企业实际税负 5%（335 条件，须资格成立）"

    missing = []
    if employees is None:
        missing.append("从业人数")
    if assets is None:
        missing.append("资产总额")
    return {
        "rate": rate,
        "basis": basis,
        "small_low_profit_eligible": small_ok,
        "conditions": conds,
        "missing_for_qualification": missing,
        "until": small.get("until") or "2027-12-31",
    }


def _latest_period(table: Any) -> tuple:
    labels = list(getattr(table, "period_labels", []) or [])
    if not labels:
        return "", 1.0
    latest = labels[-1]
    factor = 1.0
    for period in getattr(table, "periods", None) or []:
        if getattr(period, "label", None) == latest and getattr(period, "quarter", 0):
            factor = 4.0 / float(period.quarter)
            break
    return latest, factor


def check_tax_consistency(table: Any, industry: Optional[str] = None) -> Dict[str, Any]:
    """基于报表数值做税务标尺比对，返回核查提示（不含认定结论）。"""
    rules = get_rules()
    vat = rules.get("vat") or {}
    cit = rules.get("cit") or {}
    period, factor = _latest_period(table)
    revenue = table.get("revenue", period) if period else None
    pretax = table.get("pretax_income", period) if period else None
    tax = table.get("tax_expense", period) if period else None

    annual = revenue * factor if revenue is not None else None
    effective_rate = None
    if pretax and pretax > 0 and tax is not None:
        effective_rate = tax / pretax

    threshold = float(vat.get("small_taxpayer_threshold") or 5e6)
    scale_hint = None
    if annual is not None:
        if annual > threshold:
            scale_hint = (
                "年化营业收入 %s 超过小规模纳税人标准 %s，原则上应登记为一般纳税人；"
                "若仍按 1%% 征收率开票或长期免税，须核对登记状态与开票税率分布。"
                % (_fmt(annual), _fmt(threshold)))
        else:
            scale_hint = (
                "年化营业收入 %s 未超过小规模标准 %s，需结合纳税人身份确认适用征收率。"
                % (_fmt(annual), _fmt(threshold)))

    burden_hint = None
    if effective_rate is not None and pretax is not None:
        expected = expected_cit_rate(pretax)
        if effective_rate < float(expected["rate"]) * 0.5:
            burden_hint = (
                "利润总额 %s，所得税费用 %s，实际税负 %.2f%%，低于%s的 %.0f%%；"
                "须确认是否具备优惠资格（小微三项指标 / 高新证书 / 亏损弥补），"
                "资格不成立则属于两套账典型信号。"
                % (_fmt(pretax), _fmt(tax), effective_rate * 100.0,
                   expected["basis"], expected["rate"] * 100.0))

    vat_item = industry_vat_rate(industry)
    vat_hint = None
    if vat_item and annual:
        vat_hint = (
            "%s适用增值税率 %s（%s）；年化收入 %s 对应销项税额量级约 %s，"
            "与增值税申报表销售额/销项税额比对，差异过大追问账外收入或虚增收入。"
            % (vat_item.get("industry", ""),
               _pct(float(vat_item.get("rate") or 0)),
               vat_item.get("category", ""), _fmt(annual),
               _fmt(annual * float(vat_item.get("rate") or 0))))

    checks = [c for c in (rules.get("audit_checks") or [])]
    return {
        "period": period,
        "annual_revenue": annual,
        "effective_cit_rate": effective_rate,
        "expected_cit": expected_cit_rate(pretax),
        "vat_rule": vat_item,
        "hints": [h for h in (scale_hint, burden_hint, vat_hint) if h],
        "audit_checks": checks,
        "basis_as_of": rules.get("as_of") or "",
    }


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1e8:
        return "%.2f 亿元" % (value / 1e8)
    if abs(value) >= 1e4:
        return "%.2f 万元" % (value / 1e4)
    return "{:,.2f}".format(float(value))


def _pct(value: float) -> str:
    return "%.0f%%" % (value * 100.0)


def format_tax_section(result: Dict[str, Any]) -> List[str]:
    """把核查提示渲染成 Markdown 章节，并入报告末尾。"""
    lines = ["## 五、税收规则适用性提示（2026 现行口径，参考）", ""]
    if not result or not result.get("hints") and not result.get("audit_checks"):
        lines.append("本次未取得可套用税收规则的报表数值，本节不输出判断。")
        return lines
    lines.append("> 税收规则是合理性标尺，不是补税计算工具；本节不改变概率计分，仅列取证方向。")
    lines.append("")
    for hint in result.get("hints") or []:
        lines.append("- %s" % hint)
    lines.append("")
    expected = result.get("expected_cit") or {}
    lines.append("**企业所得税标尺**：%s（政策执行至 %s）" % (
        expected.get("basis") or "—", expected.get("until") or "—"))
    missing = expected.get("missing_for_qualification") or []
    if missing:
        lines.append("- 报表未提供 %s，小微资格无法自动判定，需向企业索取。" % "、".join(missing))
    vat_item = result.get("vat_rule") or {}
    if vat_item:
        lines.append("**行业增值税率**：%s → %s（%s）" % (
            vat_item.get("industry") or "—", _pct(float(vat_item.get("rate") or 0)),
            vat_item.get("category") or "—"))
    lines.append("")
    lines.append("| 核查项 | 判定逻辑 | 需索取材料 |")
    lines.append("|---|---|---|")
    for check in result.get("audit_checks") or []:
        lines.append("| %s | %s | %s |" % (
            str(check.get("title") or "").replace("|", "\\|"),
            str(check.get("logic") or "").replace("|", "\\|"),
            "、".join(check.get("verify") or []).replace("|", "\\|")))
    as_of = result.get("basis_as_of") or ""
    if as_of:
        lines.append("")
        lines.append("*规则口径截至 %s，阶段性优惠须核对最新公告。*" % as_of)
    return lines
