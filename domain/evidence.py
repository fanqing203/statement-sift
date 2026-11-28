# -*- coding: utf-8 -*-
"""证据汇总与排序（evidence chain）。

三层检查各说各话：勾稽层给客观对错，合理性层给统计异常，编造特征层给
行为痕迹。本模块把三层结果汇成一条按「证据力」排序的证据链，回答老板的
三个问题——凭什么这么判断、哪条理由最重、要去核实什么。

证据力分三档：
    hard   硬证据（勾稽层）   —— 客观对错，可直接支撑判断
    strong 强线索（合理性层） —— 统计异常，需结合核实
    weak   弱线索（编造特征层）—— 行为痕迹，只提供方向

排序严格按：strength（hard > strong > weak）→ severity_score 降序 →
period 降序 → id 字母序。severity_score 是 0–100 的「这一条有多重」，
由各模块自己的偏离程度换算，跨层可比。

定论规则（规格铁律）：weak 单独不合格永远不触发 attention。它们只能
加强已有证据，不能独立定论。勾稽层的 review（缺数据或恒等式补全）不
计入理由，进 reviewed——「无法验证」不是「有问题」，也不是「通过」。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .crosscheck import CHECK_FAIL, CHECK_PASS, CHECK_REVIEW, run_crosschecks
from .fabrication import run_fabrication
from .industry import run_industry
from .level import assess_level
from .plausibility import run_plausibility
from .probability import compute_probability

STRENGTH_ORDER = {"hard": 0, "strong": 1, "weak": 2}
STRENGTH_LABELS = {"hard": "硬证据", "strong": "强线索", "weak": "弱线索"}
LAYER_LABELS = {"hard": "勾稽层", "strong": "合理性层", "weak": "编造特征层"}
VERDICT_TEXT = {
    "attention": "存疑（需核实）",
    "insufficient": "证据不足",
    "pass": "未发现明显异常",
}

# 合理性层各指标的常识区间，用于把「偏离多远」换算成严重度。
_PLAUSIBILITY_BOUNDS: Dict[str, Tuple[float, float]] = {
    "receivables_vs_revenue": (0.0, 1.0),
    "inventory_vs_cogs": (0.0, 3.0),
    "implied_interest_rate": (0.005, 0.30),
    "tax_burden": (0.0, 0.35),
    "gross_margin_range": (-0.5, 0.9),
    "operating_expense_ratio": (0.0, 0.5),
    "ocf_to_ni": (0.3, 3.0),
    "asset_turnover_range": (0.05, 10.0),
}

# 勾稽检查没有四段文案，这里按检查项给出可直接转发的核实说明。
_CROSSCHECK_COPY: Dict[str, Dict[str, Any]] = {
    "balance_identity": {
        "why": (
            "资产负债表必须满足「资产 = 负债 + 所有者权益」。任何正常记账，"
            "哪怕有错，也很少让这个恒等式差出 1% 以上；差得越多，越不可能是"
            "记账尾差。常见原因有三个：单位没归一（一部分科目按万元、一部分"
            "按元填），科目漏录或重复录入，或者数字是按目标倒推拼出来的。"
        ),
        "verify": ["科目余额表（试算平衡表）", "总账",
                   "资产负债表原始填报底稿"],
        "how": (
            "① 调取企业财务软件导出的科目余额表，把资产、负债、所有者权益"
            "三大类分别加总，与报表逐项对照；② 没有软件账的，要求提供总账"
            "并逐科目加总；③ 确认所有科目金额单位一致（万元还是元），把单位"
            "不一致的科目换算后重新核对。"
        ),
        "alt": (
            "合并报表内部往来未抵销；存在应入账未入账的资产减值或往来款。"
            "这两种情况都会让报表在合并层面短暂不平，但仍需企业书面说明并"
            "附调整依据。"
        ),
    },
    "income_bridge": {
        "why": (
            "利润表内部有一条硬关系：净利润 = 利润总额 − 所得税费用。两边"
            "对不上，说明利润表不是从同一套账里连续算出来的：可能净利润取自"
            "另一份报表、所得税费用漏记或重复记，也可能数字是拼凑的。"
        ),
        "verify": ["利润表原始填报底稿",
                   "企业所得税年度纳税申报表（A 类）及附表",
                   "所得税费用明细账"],
        "how": (
            "① 索取利润表原始底稿，按「利润总额 − 所得税费用 = 净利润」重算"
            "一遍；② 对照企业所得税申报表，看账面利润总额与申报表是否一致；"
            "③ 查所得税费用明细账，确认是否有递延所得税、汇算清缴补退税等"
            "跨期项目未单独列示。"
        ),
        "alt": (
            "所得税费用里含递延所得税调整，或净利润为归母口径（扣除了少数"
            "股东损益），会让等式按字面对不上；这属于口径问题，需要企业按"
            "报表附注还原。"
        ),
    },
    "retained_earnings_roll": {
        "why": (
            "期末未分配利润应当等于期初数加本期净利润、再减分红。这条滚动"
            "关系对不上，通常意味着权益变动没有完整入账：分红记到了往来款、"
            "以前年度损益调整没有过权益，或者净利润本身不实。"
        ),
        "verify": ["所有者权益变动表", "未分配利润明细账",
                   "利润分配决议或分红凭证"],
        "how": (
            "① 索取所有者权益变动表和未分配利润明细账，逐笔核对期初、本期"
            "增加、本期减少、期末；② 找出差异对应的凭证，确认是分红、提取"
            "盈余公积还是以前年度调整；③ 没有权益变动表的，用科目余额表里"
            "的未分配利润期初期末数倒推。"
        ),
        "alt": (
            "当年做过以前年度损益调整、提取盈余公积或转增资本，都会改变滚动"
            "结果；这些属于正常权益变动，需要企业提供决议和凭证。"
        ),
    },
    "cashflow_bridge": {
        "why": (
            "现金净增加额应当等于经营、投资、筹资三部分现金流之和。对不上"
            "说明现金流量表三部分与现金余额变动不是同一套数据：可能漏了汇率"
            "变动影响，也可能现金流量表是单独「编」出来的，没有和银行流水"
            "勾稽。"
        ),
        "verify": ["现金流量表原始填报底稿", "货币资金明细账",
                   "银行对账单及余额调节表"],
        "how": (
            "① 用货币资金期初期末余额相减，得到现金净增加额，与报表核对；"
            "② 把经营、投资、筹资三项现金流加总，与净增加额比较；③ 差额"
            "对照银行对账单和余额调节表，确认是否有受限资金、汇率变动或未"
            "入账收支。"
        ),
        "alt": (
            "外币折算的汇率变动影响、受限资金（保证金、冻结款）口径差异，"
            "会造成三项之和与净增加额不一致；需要企业提供现金流量表附注"
            "说明。"
        ),
    },
    "tax_plausibility": {
        "why": (
            "应交税费是资产负债表上的欠税余额，正常情况下应与当期利润总额"
            "保持大致比例（法定税率 25%，考虑纳税调整也很少超过 50%）。"
            "比例离谱，通常说明利润总额被做小、税费长期挂账不缴，或者应交"
            "税费里混入了其他税种和往期欠税。"
        ),
        "verify": ["企业所得税年度纳税申报表（A 类）及附表",
                   "应交税费明细账（分税种）", "完税凭证"],
        "how": (
            "① 索取应交税费明细账，把增值税、企业所得税、附加税分开；"
            "② 用企业所得税申报表的应纳税所得额与账面利润总额比对；③ 核对"
            "最近一期完税凭证，确认欠税余额是否真实存在、是否长期挂账。"
        ),
        "alt": (
            "季度预缴、汇算清缴时间差，以及增值税、附加税等其他税种混在"
            "「应交税费」里，会让单期比例失真；应分税种、分期间判断。"
        ),
    },
    "interest_plausibility": {
        "why": (
            "用财务费用除以有息负债，可以反推出企业实际的借款利率。利率明显"
            "低于正常银行贷款，说明借款可能是虚构的（为做大资产），或者利息"
            "被记到了别的科目；利率高得离谱，则提示存在民间借贷、过桥资金等"
            "未披露的高息负债。"
        ),
        "verify": ["借款合同清单（银行、民间、股东分类）", "企业征信报告",
                   "财务费用明细账（利息、手续费、汇兑分列）"],
        "how": (
            "① 取得企业书面授权后拉取征信报告，把贷款余额与账面短期、长期"
            "借款逐笔核对；② 索取借款合同，用合同利率重算全年利息，与财务"
            "费用比较；③ 差额部分追查资金去向，确认是否存在表外负债或股东"
            "借款。"
        ),
        "alt": (
            "股东无息借款、财政贴息、政策性低息贷款会拉低反推利率；票据"
            "贴现、融资租赁、利息资本化会让利率偏高或偏低。这些都需要用"
            "合同和明细账还原。"
        ),
    },
    "inventory_scale": {
        "why": (
            "存货是全年营业成本的数倍，等于囤了几年都卖不完的货。正常制造业"
            "存货一般相当于几个月到两年的营业成本，贸易企业更低。存货长期"
            "远超营业成本，常见于虚构库存做大资产、产品滞销积压，或者把成本"
            "挪进存货、同时虚增利润。"
        ),
        "verify": ["存货明细表（按品类列示数量、单价、金额）",
                   "最近一次实地盘点记录", "主要供应商采购合同与入库单"],
        "how": (
            "① 索取按品类列示的存货明细，抽查 3–5 个大类的数量×单价是否与"
            "账面一致；② 核对最近一次盘点表，没有盘点的安排现场抽盘，重点"
            "看积压品和呆滞品；③ 用采购入库单和销售出库单粗算周转天数，与"
            "业务描述明显不符的要求书面解释。"
        ),
        "alt": (
            "备货型生产、原材料涨价囤货、季节性备货会让存货短期偏高；房地产"
            "开发企业的存货是土地和在建项目，周期本来就长。应结合行业和业务"
            "周期判断。"
        ),
    },
}

# 核查清单里同一材料的「怎么拿」：短、可执行，不重复整段核实步骤。
_MATERIAL_HOW: Sequence[Tuple[str, str]] = (
    # 先放「组合材料」，避免被后面更宽的关键词抢先匹配。
    ("大额科目", "抽 3–5 个大额科目，索取对应合同、发票与银行流水"),
    ("记账凭证", "抽查记账凭证，查看金额的计算过程与附件"),
    ("销售出库单", "索取近 12 个月销售出库单，与账面收入抽对"),
    ("跌价准备", "索取存货跌价准备计提明细及计提依据"),
    ("科目余额表", "向企业财务索取，或从财务软件直接导出（试算平衡表优先）"),
    ("总账", "向企业索取总账，必要时现场登录财务软件查看"),
    ("资产负债表原始", "索取报表原始填报底稿及盖章件"),
    ("纳税申报表", "索取申报表与完税凭证，或用电子税务局导出件核对"),
    ("应交税费明细", "索取分税种的应交税费明细账"),
    ("征信", "取得企业书面授权后拉取企业征信报告"),
    ("借款合同", "索取借款合同清单，并与征信记录逐笔核对"),
    ("银行流水", "要求企业提供对应期间银行流水，必要时陪同打印"),
    ("银行对账单", "要求企业提供银行对账单与余额调节表"),
    ("发票", "抽查大额发票，核对开票内容、合同与回款"),
    ("账龄", "索取应收账款账龄表，并抽查大额客户对账单"),
    ("盘点", "安排现场抽盘，重点看积压、呆滞存货"),
    ("存货明细", "索取按品类列示的存货明细表"),
    ("合同", "索取主要客户、供应商合同及对账单"),
    ("工资", "索取工资表与社保缴纳记录"),
    ("固定资产", "查看固定资产台账并现场核对实物"),
    ("明细账", "索取相关科目明细账"),
)

_PERIOD_RE = re.compile(r"^((?:19|20)\d{2})(?:Q([1-4]))?$")
_P_VALUE_RE = re.compile(r"p\s*=\s*([0-9.]+)")


def _period_rank(label: Any) -> Tuple[int, int]:
    """期间的可比较坐标；无法解析的期间排最后。"""
    match = _PERIOD_RE.match(str(label or ""))
    if match:
        return (int(match.group(1)), int(match.group(2) or 5))
    return (0, 0)


def _latest_period(table: Any) -> str:
    labels = list(getattr(table, "period_labels", []) or [])
    if labels:
        return labels[-1]
    seen = set()
    for by_period in (getattr(table, "values", {}) or {}).values():
        seen.update(by_period.keys())
    return sorted(seen)[-1] if seen else ""


def _percent(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "—"
    return ("%." + str(digits) + "f%%") % (float(value) * 100.0)


def _hard_severity(row: Dict[str, Any]) -> int:
    """勾稽 FAIL：90 + min(10, 相对差异 × 1000)。差异越大越重。"""
    relative = row.get("relative")
    if not isinstance(relative, (int, float)):
        relative = 0.0
    score = 90.0 + min(10.0, max(0.0, float(relative)) * 1000.0)
    return int(round(min(100.0, score)))


def _strong_severity(item: Dict[str, Any]) -> int:
    """合理性 fail：60–85。按越出常识区间的相对幅度换算。"""
    bounds = _PLAUSIBILITY_BOUNDS.get(str(item.get("id")))
    value = item.get("value")
    if bounds is None or not isinstance(value, (int, float)):
        return 75
    low, high = bounds
    value = float(value)
    if value > high:
        overshoot = (value - high) / max(abs(high), 1e-9)
    elif value < low:
        overshoot = (low - value) / max(abs(low), 1e-9)
    else:
        overshoot = 0.0
    return int(round(60.0 + min(25.0, max(0.0, overshoot) * 25.0)))


def _weak_severity(item: Dict[str, Any]) -> int:
    """编造特征 fail：30 + 可疑度 × 25（可疑度 0–1）。"""
    score = item.get("score")
    if not isinstance(score, (int, float)):
        score = 0.5
    return int(round(30.0 + min(1.0, max(0.0, float(score))) * 25.0))


# ------------------------------------------------------------------ 标题文案
def _hard_title(row: Dict[str, Any]) -> str:
    check_id = str(row.get("id"))
    relative = row.get("relative")
    if check_id == "balance_identity":
        return "资产负债表不平衡（差 %s）" % _percent(relative, 2)
    if check_id == "income_bridge":
        return "净利润对不上「利润总额减所得税」（差 %s）" % _percent(relative, 2)
    if check_id == "retained_earnings_roll":
        return "未分配利润滚动对不上（差资产的 %s）" % _percent(relative, 2)
    if check_id == "cashflow_bridge":
        return "现金净增加额对不上三大现金流之和（差资产的 %s）" % _percent(
            relative, 2)
    if check_id == "tax_plausibility":
        return "应交税费反推的税率异常（%s）" % _percent(relative, 1)
    if check_id == "interest_plausibility":
        return "财务费用反推的借款利率异常（%s）" % _percent(relative, 2)
    if check_id == "inventory_scale":
        return "存货是营业成本的 %.2f 倍" % float(relative or 0.0)
    return str(row.get("label") or check_id)


def _strong_title(item: Dict[str, Any]) -> str:
    check_id = str(item.get("id"))
    value = item.get("value")
    if value is None:
        if check_id == "implied_interest_rate":
            return "有财务费用，却看不到任何借款"
        return str(item.get("label") or check_id)
    value = float(value)
    if check_id == "receivables_vs_revenue":
        return "应收账款相当于 %.2f 年的营业收入" % value
    if check_id == "inventory_vs_cogs":
        return "囤的存货相当于 %.2f 年的营业成本" % value
    if check_id == "implied_interest_rate":
        return "财务费用反推的借款利率是 %s" % _percent(value, 2)
    if check_id == "tax_burden":
        return "所得税占利润总额的 %s" % _percent(value, 1)
    if check_id == "gross_margin_range":
        return "毛利率 %s，超出常识区间" % _percent(value, 1)
    if check_id == "operating_expense_ratio":
        return "销售加管理费用占收入的 %s，超过一半" % _percent(value, 1)
    if check_id == "ocf_to_ni":
        if value < 0.3:
            return "经营现金流只有净利润的 %.2f 倍" % value
        return "经营现金流是净利润的 %.1f 倍" % value
    if check_id == "asset_turnover_range":
        if value < 0.05:
            return "每 1 元资产一年只做出 %.3f 元收入" % value
        return "每 1 元资产一年做出 %.1f 元收入" % value
    return "%s 异常（%s）" % (item.get("label") or check_id, value)


def _weak_title(item: Dict[str, Any]) -> str:
    check_id = str(item.get("id"))
    value = str(item.get("value") or "")
    if check_id == "integer_ratio":
        return "整数化程度偏高（%s）" % value
    if check_id == "round_number_cluster":
        return "整百金额过于集中（%s）" % value
    if check_id == "benford_first_digit":
        match = _P_VALUE_RE.search(value)
        if match:
            return "首位数字分布明显偏离本福特分布（p = %s）" % match.group(1)
        return "首位数字分布明显偏离本福特分布"
    if check_id == "ratio_perfection":
        return "比例连续多期一模一样（%s）" % value
    if check_id == "margin_volatility":
        return "各期净利率几乎不变"
    return "%s 命中（%s）" % (item.get("label") or check_id, value)


# ------------------------------------------------------------------ 理由构造
def _reason(strength: str, item_id: str, title: str, finding: str,
            why: str, verify: Sequence[str], how: str, alternative: str,
            period: str, severity: int) -> Dict[str, Any]:
    return {
        "rank": 0,
        "strength": strength,
        "strength_label": STRENGTH_LABELS[strength],
        "layer": LAYER_LABELS[strength],
        "id": item_id,
        "title": title,
        "finding": finding,
        "why_suspicious": why,
        "verify_what": [str(v) for v in verify if str(v).strip()],
        "how_to_verify": how,
        "alternative": alternative,
        "period": str(period or ""),
        "severity_score": max(0, min(100, int(severity))),
    }


def _hard_reasons(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    reasons = []
    for row in result.get("checks") or []:
        if row.get("status") != CHECK_FAIL:
            continue
        check_id = str(row.get("id"))
        copy = _CROSSCHECK_COPY.get(check_id, {})
        reasons.append(_reason(
            "hard", check_id, _hard_title(row),
            str(row.get("detail") or row.get("label") or ""),
            str(copy.get("why") or
                "这项勾稽关系是报表内部必须成立的等式，对不上说明数字之间"
                "无法相互印证。"),
            copy.get("verify") or ["相关科目明细账", "原始报表底稿"],
            str(copy.get("how") or
                "① 索取相关科目的明细账与原始凭证；② 按报表逻辑重算一遍；"
                "③ 对差额要求企业书面解释并提供调整依据。"),
            str(copy.get("alt") or
                "口径差异（合并范围、期间归属、单位）也可能造成差额，需结合"
                "报表附注判断。"),
            str(row.get("period") or ""), _hard_severity(row)))
    return reasons


# 原有红旗（redflags.py）的文案映射。
# 这些是多期背离类证据（应收跑赢收入、OCF 跟不上利润、Beneish 超标），
# 证据力属 strong——能指向具体机制，但需结合业务核实。
_FLAG_TEXTS: Dict[str, Dict[str, Any]] = {
    "receivables_vs_revenue": {
        "title": "应收账款增速远超营业收入",
        "why": "收入在增长，但应收账款涨得更快，说明卖出去的货越来越多地挂在账上没收钱。"
               "真实经营中，客户结构稳定时这两个增速应该大致同步；应收长期跑赢收入，"
               "常见于放宽信用政策抢收入、向关联方赊销，或者直接虚增收入。",
        "verify": ["应收账款账龄表（含客户与账龄）", "前 5 大客户合同与对账单",
                   "近 12 个月银行流水中的销售回款", "增值税纳税申报表（销售额）"],
        "how": "① 索取账龄表，看 1 年以上占比是否超过 30%；② 抽 3–5 家大客户，"
               "把合同金额、发票、银行回款三条线对上；③ 用增值税申报表销售额核对账面收入，"
               "差额超过 10% 要求企业书面解释；④ 对比近两年客户名单，看是否新增大量小额新客户。",
        "alt": "放宽信用政策抢占市场、大客户账期临时拉长、年末集中发货次年回款，"
               "都可能让单期应收增速偏高。要看是否连续多期如此。",
    },
    "inventory_vs_cogs": {
        "title": "存货增速远超营业成本",
        "why": "成本没怎么涨，存货却大幅增加，说明进的货没有对应地卖出去。"
               "可能是产品滞销积压，也可能是把费用挪进存货来虚增利润，"
               "或者干脆虚构库存把资产做大。",
        "verify": ["存货明细表（按品类列数量、单价、金额）", "最近一次实地盘点记录",
                   "主要供应商采购合同与入库单", "销售出库单"],
        "how": "① 索取按品类列示的存货明细，抽查 3–5 个大类核对数量×单价；"
               "② 核对最近盘点表，无盘点的安排现场抽盘，重点看呆滞品；"
               "③ 用采购入库单和销售出库单粗算周转天数，与业务描述不符的要求解释。",
        "alt": "备货型生产、原材料涨价囤货、季节性备货、新产线投产前的原料储备。",
    },
    "ocf_below_ni": {
        "title": "经营现金流连续两期低于净利润",
        "why": "账面有利润，但经营现金流跟不上，说明利润主要停留在应收和存货里，没有变成现金。"
               "健康的生意长期看现金流应该接近甚至超过净利润；连续两期低于 1 倍，"
               "是利润质量偏弱的典型信号。",
        "verify": ["现金流量表（经营、投资、筹资全表）", "应收账款与存货变动明细",
                   "银行流水（对公账户近 12 个月）"],
        "how": "① 把净利润与经营现金流逐项调节（间接法），看差额主要落在应收、存货还是其他应收；"
               "② 核对银行流水，确认销售回款是否与收入规模匹配；"
               "③ 检查是否存在大额预付账款或关联方往来占用资金。",
        "alt": "快速扩张期垫资经营、大客户账期长、季节性备货，都会让单期现金流落后于利润。",
    },
    "negative_ocf_positive_ni": {
        "title": "有利润但经营现金流为负",
        "why": "报表显示盈利，经营却在净流出资金。这类背离要么是业务本身在垫资扩张，"
               "要么是利润的确认方式过于激进——收入确认了但钱没回来，"
               "成本费用却已经付出去。",
        "verify": ["现金流量表", "应收账款与预付款项明细", "主要客户回款记录",
                   "近 12 个月对公账户流水"],
        "how": "① 逐笔核对大额经营支出的去向；② 检查应收、预付是否异常增长；"
               "③ 与销售部门确认是否存在年末冲量、次年退货的安排。",
        "alt": "重大项目前期投入、押金保证金集中支付、季节性采购高峰。",
    },
    "margin_erosion": {
        "title": "毛利率持续下滑",
        "why": "毛利率连续下降，可能是成本端失控（原材料涨价、人工上升），"
               "也可能是为了抢收入而降价，或者收入结构里低毛利业务占比变大。"
               "如果同期收入还在增长，更要注意是不是「以价换量」。",
        "verify": ["分产品/分客户的收入成本明细", "主要原材料采购价格走势",
                   "同行业可比公司毛利率", "销售价格调整记录"],
        "how": "① 按产品线拆分毛利率，找出是哪个板块拖累；② 对比主要原材料采购单价变化；"
               "③ 与同行业上市公司毛利率走势比对，看是行业性还是个体性。",
        "alt": "行业整体下行、原材料周期性涨价、产品结构调整期。",
    },
    "leverage_spike": {
        "title": "资产负债率单期跳升超过 10 个百分点",
        "why": "杠杆在一个期间内大幅上升，通常意味着新增了大额负债或权益被侵蚀。"
               "需要确认是主动加杠杆扩张，还是经营亏损、股东抽资导致的被动上升。",
        "verify": ["负债明细（短期借款、长期借款、应付债券）", "借款合同与放款记录",
                   "所有者权益变动表", "近期重大投资或分红决议"],
        "how": "① 核对新增负债的合同与到账记录；② 检查权益变动表，确认是否有大额分红或减资；"
               "③ 计算利息保障倍数，判断新增负债的偿付压力。",
        "alt": "为重大项目集中融资、并购导致负债并入、股东增资前的过渡期。",
    },
    "beneish": {
        "title": "Beneish M-Score 超过操纵警戒线",
        "why": "Beneish M-Score 用 8 个财务指标的组合（应收、毛利率、资产质量、销售增长、"
               "折旧、费用、应计、杠杆）来衡量盈余操纵的可能性。超过 -1.78 意味着"
               "这些指标的组合特征与历史上被认定操纵的公司相似，不等于一定操纵，但值得深查。",
        "verify": ["M-Score 各分项的原始数据", "应收账款与收入确认政策",
                   "折旧政策与资产减值记录", "关联方交易清单"],
        "how": "① 先看是哪个分项贡献最大（工具会给出），重点核那一项；"
               "② 核对会计政策是否发生变更；③ 检查是否存在期末突击确认收入或推迟确认费用。",
        "alt": "高速增长期企业天然容易触发（销售增长分项高）；重资产行业折旧政策差异也会影响。",
    },
}


def _flag_finding(flag: Dict[str, Any], fid: str) -> str:
    """把红旗的英文 summary 翻成中文现象描述。

    redflags.py 的 summary 是英文直出（``M = -1.53 (above -1.78 threshold)``），
    报告是给客户经理看的，不能直接照搬，按 flag id 重新组织成中文。
    """
    raw = str(flag.get("summary") or "").strip()
    evidence = flag.get("evidence") or {}

    if fid == "beneish":
        score = evidence.get("m_score")
        if score is None:
            import re
            hit = re.search(r"-?\d+\.\d+", raw)
            score = float(hit.group(0)) if hit else None
        if score is not None:
            return (f"M-Score = {score:.2f}，高于警戒线 -1.78"
                    f"（分值越高，越接近历史上被认定操纵的公司特征）")
        return "M-Score 高于 -1.78 警戒线"

    if fid == "receivables_vs_revenue":
        recv = evidence.get("receivables_growth")
        rev = evidence.get("revenue_growth")
        if recv is not None and rev is not None:
            gap = recv - rev
            return (f"应收账款增长 {recv:+.1f}%，营业收入增长 {rev:+.1f}%，"
                    f"应收跑赢收入 {gap:.1f} 个百分点")
        import re
        nums = re.findall(r"[+-]?\d+\.\d+", raw)
        if len(nums) >= 2:
            return (f"应收账款增长 {nums[0]}%，营业收入增长 {nums[1]}%，"
                    f"应收增速明显快于收入")
        return "应收账款增速明显快于营业收入"

    if fid == "inventory_vs_cogs":
        inv = evidence.get("inventory_growth")
        cogs = evidence.get("cogs_growth")
        if inv is not None and cogs is not None:
            return (f"存货增长 {inv:+.1f}%，营业成本增长 {cogs:+.1f}%，"
                    f"存货增速明显快于成本")
        return "存货增速明显快于营业成本"

    if fid == "ocf_below_ni":
        ratios = evidence.get("ratios") or {}
        if ratios:
            parts = "、".join(f"{k} 年 {v}" for k, v in ratios.items())
            return f"经营现金流 ÷ 净利润 分别为 {parts}，均低于 1 倍"
        import re
        nums = re.findall(r"\d+\.\d+", raw)
        if nums:
            return f"经营现金流 ÷ 净利润 = {'、'.join(nums)}，均低于 1 倍"
        return "经营现金流连续两期低于净利润"

    if fid == "negative_ocf_positive_ni":
        return "报表显示盈利，但经营活动现金流为负"

    if fid == "margin_erosion":
        span = evidence.get("pp_change")
        if span is not None:
            return f"毛利率下降 {abs(float(span)):.1f} 个百分点"
        return "毛利率较上期明显下滑"

    if fid == "leverage_spike":
        jump = evidence.get("pp_change")
        if jump is not None:
            return f"资产负债率单期上升 {float(jump):.1f} 个百分点"
        return "资产负债率单期跳升超过 10 个百分点"

    return raw or "该项红旗被触发"


def _load_flags(table: Any, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """跑原有红旗规则（多期背离 + Beneish），返回触发项。"""
    try:
        from .redflags import evaluate_flags
        return [f.to_dict() if hasattr(f, "to_dict") else f
                for f in evaluate_flags(table, cfg)]
    except Exception:
        return []


def _flag_reasons(flags: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把 redflags.py 触发的红旗转成 strong 级理由。"""
    reasons: List[Dict[str, Any]] = []
    for flag in flags or []:
        if not flag.get("triggered"):
            continue
        if str(flag.get("confidence") or "") not in ("high", "medium"):
            continue
        fid = str(flag.get("id") or "")
        text = _FLAG_TEXTS.get(fid)
        if text is None:
            continue
        severity = str(flag.get("severity") or "medium")
        base = {"high": 82, "medium": 68}.get(severity, 60)
        # 有反事实的加分（说明工具能算出翻转条件，证据更实）
        if flag.get("counterfactual"):
            base = min(88, base + 3)
        periods = flag.get("periods") or []
        period = str(periods[-1]) if periods else ""
        reasons.append(_reason(
            "strong", fid, text["title"],
            _flag_finding(flag, fid),
            text["why"], text["verify"], text["how"], text["alt"],
            period, base,
        ))
    return reasons


def _strong_reasons(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    reasons = []
    for item in result.get("items") or []:
        if item.get("status") != CHECK_FAIL:
            continue
        reasons.append(_reason(
            "strong", str(item.get("id")), _strong_title(item),
            str(item.get("detail") or item.get("label") or ""),
            str(item.get("why_suspicious") or
                "[通用建议] 该指标明显偏离常识区间，可能反映经营异常或数字被"
                "调整，需要结合业务核实。"),
            item.get("verify_what") or [],
            str(item.get("how_to_verify") or
                "[通用建议] 索取该指标的明细数据与原始凭证，按业务口径重算。"),
            str(item.get("alternative") or
                "[通用建议] 行业特性、季节性、口径差异都可能造成偏离，需结合"
                "业务模式判断。"),
            str(item.get("period") or ""), _strong_severity(item)))
    return reasons


def _weak_reasons(result: Dict[str, Any], fallback_period: str) -> List[Dict[str, Any]]:
    reasons = []
    for item in result.get("items") or []:
        if item.get("status") != CHECK_FAIL:
            continue
        reasons.append(_reason(
            "weak", str(item.get("id")), _weak_title(item),
            str(item.get("detail") or item.get("label") or ""),
            str(item.get("why_suspicious") or
                "[通用建议] 这是数字形态上的异常，只能作为核查方向，不能单独"
                "证明报表有问题。"),
            item.get("verify_what") or [],
            str(item.get("how_to_verify") or
                "[通用建议] 抽查对应科目的原始凭证，确认金额是否有计算依据。"),
            str(item.get("alternative") or
                "[通用建议] 单位口径、预算取整、业务模式都可能造成这种形态，"
                "需先排除这些解释。"),
            fallback_period, _weak_severity(item)))
    return reasons


# ---------------------------------------------------------------- 通过/复核
def _pass_note(item: Dict[str, Any]) -> str:
    check_id = str(item.get("id"))
    value = item.get("value")
    if not isinstance(value, (int, float)):
        return ""
    value = float(value)
    if check_id == "implied_interest_rate":
        return "反推利率 %s" % _percent(value, 2)
    if check_id == "tax_burden":
        return "税负 %s" % _percent(value, 1)
    if check_id == "gross_margin_range":
        return "毛利率 %s" % _percent(value, 1)
    if check_id == "operating_expense_ratio":
        return "费用率 %s" % _percent(value, 1)
    if check_id in ("receivables_vs_revenue", "inventory_vs_cogs",
                    "ocf_to_ni", "asset_turnover_range"):
        return "%.2f 倍" % value
    return ""


def _fabrication_pass_note(item: Dict[str, Any]) -> str:
    """编造特征通过项的短注：把统计术语换成一句人话。"""
    check_id = str(item.get("id"))
    value = str(item.get("value") or "")
    if check_id == "benford_first_digit":
        return "首位分布未见显著偏离"
    if check_id == "ratio_perfection":
        match = re.search(r"最长连续 (\d+) 期", value)
        if match:
            return "最长连续 %s 期一致" % match.group(1)
        return value
    if check_id == "margin_volatility":
        match = re.search(r"变异系数 ([\d.]+)", value)
        if match:
            return "净利率正常波动（变异系数 %s）" % match.group(1)
        return "净利率正常波动"
    return value


def _collect_passed(cross: Dict[str, Any], plaus: Dict[str, Any],
                    fab: Dict[str, Any]) -> List[Dict[str, Any]]:
    bucket: Dict[str, Dict[str, Any]] = {}

    def add(item_id: str, title: str, layer: str, note: str = "",
            period: str = "") -> None:
        entry = bucket.get(item_id)
        if entry is None:
            bucket[item_id] = {"id": item_id, "title": title, "layer": layer,
                               "note": note,
                               "periods": [period] if period else []}
            return
        if period and period not in entry["periods"]:
            entry["periods"].append(period)
        if not entry["note"] and note:
            entry["note"] = note

    for row in cross.get("checks") or []:
        if row.get("status") == CHECK_PASS:
            add(str(row.get("id")), str(row.get("label") or ""), "勾稽层",
                period=str(row.get("period") or ""))
    for item in plaus.get("items") or []:
        if item.get("status") == CHECK_PASS:
            add(str(item.get("id")), str(item.get("label") or ""), "合理性层",
                _pass_note(item), str(item.get("period") or ""))
    for item in fab.get("items") or []:
        if item.get("status") == CHECK_PASS:
            add(str(item.get("id")), str(item.get("label") or ""), "编造特征层",
                _fabrication_pass_note(item))
    return list(bucket.values())


def _collect_reviewed(cross: Dict[str, Any], plaus: Dict[str, Any],
                      fab: Dict[str, Any]) -> List[Dict[str, Any]]:
    reviewed: List[Dict[str, Any]] = []
    seen = set()

    def add(item_id: str, title: str, reason: str) -> None:
        key = (item_id, reason)
        if key in seen:
            return
        seen.add(key)
        reviewed.append({"id": item_id, "title": title, "reason": reason})

    for row in cross.get("checks") or []:
        if row.get("status") == CHECK_REVIEW:
            add(str(row.get("id")), str(row.get("label") or ""),
                str(row.get("detail") or ""))
    for result in (plaus, fab):
        for item in result.get("items") or []:
            if item.get("status") == CHECK_REVIEW:
                add(str(item.get("id")), str(item.get("label") or ""),
                    str(item.get("detail") or ""))
    return reviewed


# ------------------------------------------------------------------ 核查清单
def _normalize_material(name: str) -> str:
    """去掉括号里的补充说明，让同一材料只出现一次。"""
    key = re.sub(r"[（(][^）)]*[）)]", "", str(name)).strip()
    return key or str(name).strip()


def _material_how(material: str, fallback: str) -> str:
    """材料清单里的「怎么拿」只写获取途径，不写完整核实步骤。

    完整的 ①②③ 核实动作属于正文每条理由的「怎么核实」，塞进清单表会让
    二十几行读起来几乎一样。这里只答「去哪拿、找谁要」。
    """
    for needle, how in _MATERIAL_HOW:
        if needle in material:
            return how
    # 兜底：按材料性质给一句可执行的获取途径，绝不回落成整段核实步骤
    if any(k in material for k in ("流水", "回款", "对账单")):
        return "要求企业提供对应期间流水，必要时陪同打印"
    if any(k in material for k in ("申报表", "完税", "纳税", "发票")):
        return "索取申报表与完税凭证，或让企业在电子税务局导出"
    if any(k in material for k in ("合同", "协议", "订单")):
        return "向企业索取合同原件或加盖公章的复印件"
    if any(k in material for k in ("余额表", "总账", "明细账", "凭证", "账簿")):
        return "从企业财务软件直接导出（试算平衡表优先）"
    if any(k in material for k in ("盘点", "库存", "仓库")):
        return "索取最近盘点表；无盘点记录的安排现场抽盘"
    if any(k in material for k in ("政策", "决议", "文件", "制度")):
        return "向企业索取书面文件或决议记录"
    return "向企业财务或管理层书面索取"


def _build_checklist(reasons: Sequence[Dict[str, Any]]
                     ) -> List[Dict[str, Any]]:
    entries: Dict[str, Dict[str, Any]] = {}
    for reason in reasons:
        for material in reason.get("verify_what") or []:
            key = _normalize_material(material)
            entry = entries.get(key)
            if entry is None:
                entry = {"material": str(material), "needed_by": [],
                         "how": _material_how(str(material),
                                              str(reason.get("how_to_verify")
                                                  or ""))}
                entries[key] = entry
            if reason["id"] not in entry["needed_by"]:
                entry["needed_by"].append(reason["id"])
    return list(entries.values())


# ------------------------------------------------------------------ 定论
def _verdict(data_level: str, hard_fails: int, strong_fails: int,
             reviews: int, evaluated: int) -> str:
    if hard_fails > 0:
        return "attention"
    if strong_fails >= 2:
        return "attention"
    if strong_fails == 1 and data_level in ("L2", "L3"):
        return "attention"
    if evaluated == 0 or reviews * 2 > evaluated:
        return "insufficient"
    return "pass"


def _count_statuses(cross: Dict[str, Any], plaus: Dict[str, Any],
                    fab: Dict[str, Any]) -> Tuple[int, int]:
    """(review 数, 可判定项总数)；skip 不参与分母。"""
    reviews = 0
    evaluated = 0
    for result in (cross, plaus, fab):
        rows = result.get("checks") or result.get("items") or []
        for row in rows:
            status = row.get("status")
            if status in (CHECK_PASS, CHECK_FAIL):
                evaluated += 1
            elif status == CHECK_REVIEW:
                reviews += 1
                evaluated += 1
    return reviews, evaluated


# --------------------------------------------------------------------- main
# 跨模块的语义等价组：不同 id 但检查的是同一件事，只保留证据力最强的一条。
# 例：勾稽层的 inventory_scale 与合理性层的 inventory_vs_cogs 都是「存货 ÷ 营业成本」。
_SEMANTIC_GROUPS = (
    ("inventory_scale", "inventory_vs_cogs", "inventory_scale_ratio"),
    ("receivables_vs_revenue", "receivables_turnover_check"),
    ("tax_plausibility", "tax_burden"),
    ("interest_plausibility", "implied_interest_rate"),
)
_SEMANTIC_ALIAS: Dict[str, str] = {}
for _group in _SEMANTIC_GROUPS:
    _canonical = _group[0]
    for _member in _group:
        _SEMANTIC_ALIAS[_member] = _canonical


def _dedupe_key(reason: Dict[str, Any]) -> str:
    """去重键：同 id 合并多期；语义等价的不同 id 也归到同一组。"""
    raw = str(reason.get("id") or "")
    return _SEMANTIC_ALIAS.get(raw, raw)


def _merge_by_id(reasons: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把同一项校验的多期命中、以及跨模块的同一事实，合并成一条理由。

    两种重复都要处理：
    1. **同期多期**：资产负债表不平在 2022、2023 都命中时，各算一条会让报告
       开头反复说同一件事，把真正不同的强线索挤到后面。
    2. **跨模块**：``crosscheck.inventory_scale`` 与 ``plausibility.inventory_vs_cogs``
       检查的是同一个「存货 ÷ 营业成本」，证据力不同但事实相同——保留证据力
       更强的一条（hard 优先），避免同一句话出现两次。

    合并保留最严重的一期作为主体，其余各期收进 ``other_periods`` 供脚注展示。
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for reason in reasons:
        key = _dedupe_key(reason)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(reason)

    merged: List[Dict[str, Any]] = []
    for key in order:
        group = buckets[key]
        if len(group) == 1:
            merged.append(group[0])
            continue
        # 取最严重的一条作为主体：先看证据力，再看分数，最后看期间新旧
        group.sort(key=lambda r: (
            STRENGTH_ORDER.get(r.get("strength"), 9),
            -int(r.get("severity_score") or 0),
            tuple(-value for value in _period_rank(r.get("period"))),
        ))
        head = dict(group[0])
        others = [
            {"period": r.get("period"), "finding": r.get("finding"),
             "layer": r.get("layer"), "id": r.get("id")}
            for r in group[1:]
        ]
        head["other_periods"] = others
        head["periods_hit"] = len({str(r.get("period") or "") for r in group})
        head["also_seen_in"] = sorted({str(r.get("layer") or "") for r in group[1:]})
        hit_periods = [str(r.get("period") or "") for r in group if r.get("period")]
        if hit_periods:
            head["period_note"] = "、".join(sorted(set(hit_periods)))
        merged.append(head)
    return merged


def build_evidence(table: Any, clean_report: Any,
                   config: Optional[Dict[str, Any]] = None,
                   industry: Optional[str] = None) -> Dict[str, Any]:
    """汇总三层结果，输出排好序的证据链。详见模块文档与规格。

    industry 仅在调用方显式给出行业时启用行业先验层；不传则完全不改变
    既有结果（避免用自己的行业假设误伤其他行业）。
    """
    cfg = config or {}
    cross = run_crosschecks(table, clean_report, cfg)
    plaus = run_plausibility(table, cfg)
    fab = run_fabrication(table, cfg)
    level = assess_level(table, cfg)
    fallback_period = _latest_period(table)

    # 行业先验层：只在显式指定行业时运行；命中按 strong 参与排序与定论，
    # 概率引擎按 source=industry 用独立权重（14）计分。
    prior = run_industry(table, industry, cfg)

    reasons: List[Dict[str, Any]] = []
    reasons.extend(_hard_reasons(cross))
    reasons.extend(_flag_reasons(_load_flags(table, cfg)))
    reasons.extend(_strong_reasons(plaus))
    reasons.extend(prior["hits"])
    reasons.extend(_weak_reasons(fab, fallback_period))

    # 同一项校验可能跨多期命中（如 2022、2023 都不平）。合并成一条理由，
    # 否则前几条会反复说同一件事，把真正的强线索挤到后面。
    reasons = _merge_by_id(reasons)

    # 排序是核心：证据力 → 严重度 → 期间（越近越前）→ id（保证稳定）。
    reasons.sort(key=lambda r: (
        STRENGTH_ORDER.get(r["strength"], 9),
        -int(r["severity_score"]),
        tuple(-value for value in _period_rank(r["period"])),
        str(r["id"]),
    ))
    for index, reason in enumerate(reasons, start=1):
        reason["rank"] = index

    hard_fails = sum(1 for r in reasons if r["strength"] == "hard")
    strong_fails = sum(1 for r in reasons if r["strength"] == "strong")
    reviews, evaluated = _count_statuses(cross, plaus, fab)
    verdict = _verdict(level["level"], hard_fails, strong_fails,
                       reviews, evaluated)

    evidence = {
        "verdict": verdict,
        "verdict_text": VERDICT_TEXT[verdict],
        "industry": {"id": prior["industry"], "label": prior["label"]},
        "data_level": {
            "level": level["level"],
            "label": level["label"],
            "confidence_ceiling": level["confidence_ceiling"],
            "periods": level["periods"],
            "field_count": level["field_count"],
            "upgrade_hint": level["upgrade_hint"],
        },
        "reason_count": len(reasons),
        "reasons": reasons,
        "passed": _collect_passed(cross, plaus, fab) + prior["passed"],
        "reviewed": _collect_reviewed(cross, plaus, fab) + prior["reviewed"],
        "verify_checklist": _build_checklist(reasons),
    }
    evidence["probability"] = compute_probability(evidence)
    return evidence
