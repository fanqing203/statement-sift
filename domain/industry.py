# -*- coding: utf-8 -*-
"""行业先验规则（industry priors）。

把客户经理的「行业常识」变成可复核、可反驳的 strong 级线索：同一组数字，
在不同行业的含义不同。本模块只在调用方显式指定行业时运行——默认不跑，
避免用自己的行业假设误伤另一行业（工程赊销的 499 天账期、重资产的 7.9 倍
经营现金流都不该被这套规则打成分数）。

当前行业卡：
    prepaid  预付费会员制服务业（健身房、瑜伽馆、美容美发、教培、洗浴、养老卡）
             核心常识：收入靠卖卡预收 → 预收款项不该为 0；大额利润必有对应
             税负；装修器械投入分摊在长摊待摊，占比有上限。

输出三态：
    hit    —— 数值满足行业常识的「反常条件」，产出 strong 级 reason
    pass   —— 数值落在行业常识区间，进已通过校验
    review —— 缺科目 / 分母无效，进无法判定，不命中也不通过

每条都带四段文案 + 反事实翻转点（提供什么证据可以解除怀疑）+ 待取证材料。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import AUX_FIELDS, StatementTable

CHECK_HIT = "hit"
CHECK_PASS = "pass"
CHECK_REVIEW = "review"

# 行业别名 → 行业卡 id。调用方可以传中文行业名，也可以传英文简写。
INDUSTRY_ALIASES: Dict[str, str] = {
    "健身": "prepaid", "健身房": "prepaid", "健身服务": "prepaid",
    "瑜伽": "prepaid", "美容": "prepaid", "美发": "prepaid",
    "教培": "prepaid", "培训": "prepaid", "教育": "prepaid",
    "洗浴": "prepaid", "足疗": "prepaid", "会员制": "prepaid",
    "预付费": "prepaid", "prepaid": "prepaid", "fitness": "prepaid",
    "gym": "prepaid", "membership": "prepaid",
}

INDUSTRY_LABELS: Dict[str, str] = {
    "prepaid": "预付费会员制服务业（健身 / 瑜伽 / 美容 / 教培等）",
}

# 行业判据阈值（可经 config 覆盖）
_DEFAULTS: Dict[str, float] = {
    "prepaid_min_revenue": 1e7,        # 年收入低于 1000 万不套用大额收入判据
    "prepaid_tax_ceiling": 0.02,       # 利润总额≥500 万时，税负低于 2% 属反常
    "prepaid_min_pretax": 5e6,
    "prepaid_deferred_ratio": 0.30,    # 长摊待摊 / 总资产 > 30% 属反常
}


def resolve_industry(name: Optional[str]) -> Optional[str]:
    """行业名 → 行业卡 id；无法识别返回 None（不启用行业规则）。"""
    key = str(name or "").strip().lower()
    if not key:
        return None
    if key in INDUSTRY_ALIASES:
        return INDUSTRY_ALIASES[key]
    for alias, card in INDUSTRY_ALIASES.items():
        if alias in key or key in alias:
            return card
    return None


def _thresholds(cfg: Optional[Dict[str, Any]]) -> Dict[str, float]:
    out = dict(_DEFAULTS)
    for key in out:
        try:
            value = float((cfg or {}).get(key, out[key]))
        except (TypeError, ValueError):
            continue
        if value > 0:
            out[key] = value
    return out


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return "{:,.2f}".format(float(value))


def _pct(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return "%.2f%%" % (float(value) * 100.0)


def _latest(table: StatementTable) -> Tuple[str, float]:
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


def _item(item_id: str, title: str, status: str, value: Optional[float],
          finding: str, why: str, verify: Sequence[str], how: str,
          alternative: str, counterfactual: str, period: str) -> Dict[str, Any]:
    """与 evidence._reason 同形状的字典，直接可并入证据链。"""
    return {
        "id": item_id,
        "title": title,
        "status": status,
        "value": value,
        "detail": finding,
        "finding": finding,
        "why_suspicious": why,
        "verify_what": [str(v) for v in verify if str(v).strip()],
        "how_to_verify": how,
        "alternative": alternative,
        "counterfactual": counterfactual,
        "period": str(period or ""),
        "layer": "行业先验层",
    }


# ------------------------------------------------------------- 三条判据文案
_PREPAID_RULES: Dict[str, Dict[str, Any]] = {
    "industry_prepaid_zero": {
        "title": "预付费行业预收款项为零",
        "why": (
            "健身房、瑜伽馆、美容美发、教培等会员制生意，主要现金来自卖年卡、"
            "私教课包、预付储值——收款在先、服务在后，报表上应当体现为数额"
            "可观的预收款项或合同负债。年收入上亿而预收款项为零，等于说这家"
            "健身房全部业务都是「一次性现结、不卖卡」，与行业主流经营模式"
            "直接冲突。可能原因：预收被藏进其他应付款、收入按预收口径一次性"
            "确认（虚增当年收入），或者预收款被股东占用后从账上抹掉。"
        ),
        "verify": ["预收款项 / 合同负债明细账", "会员卡销售台账与卡种价目表",
                   "近 12 个月 POS 与微信支付宝收款流水", "会员合同抽样（年卡 / 课包）"],
        "how": (
            "① 索取预收款项（合同负债）明细账，按卡种汇总余额；② 抽 20 份会员"
            "合同，核对售价、期限与收款记录；③ 拉 POS 和第三方支付流水，按月"
            "汇总预收现金，与账面预收款项比对；④ 若账面为零而流水有大量售卡"
            "款，要求企业书面说明资金去向。"
        ),
        "alt": (
            "纯按次收费的场馆（单次付费、不售卡）确实可能没有预收款；新收入"
            "会计准则下预收改列「合同负债」，需确认报表是否用了新科目。这两"
            "种情形都要企业出具书面说明并提供佐证。"
        ),
        "counterfactual": (
            "提供按次收费的价目表与收款明细，证明确无会员卡销售；或提供合同"
            "负债明细，证明预收已按新准则列示且金额合理——满足其一，本项解除。"
        ),
    },
    "industry_tax_near_zero": {
        "title": "大额利润对应所得税近乎为零",
        "why": (
            "通用税负规则把 0% 判为「通过」（区间下沿），但那是给亏损或小微"
            "优惠留的口子。在预付费行业，年利润总额达到数千万仍零所得税，"
            "通常意味着两套账：账面利润为融资 / 授信而做高，所得税按真实较"
            "低利润申报。也可能是收入确认时点差异被长期挂账。"
        ),
        "verify": ["企业所得税年度纳税申报表（A 类）及附表", "税收优惠备案文件",
                   "增值税申报表（销售额与账面收入比对）", "完税凭证"],
        "how": (
            "① 索取最近一期所得税申报表，比对「利润总额」与账面数；② 核验是否"
            "符合小型微利企业条件（应纳税所得额、从业人数、资产总额三项同时"
            "满足），不符合却零税负的必须书面解释；③ 用增值税申报销售额与"
            "账面收入比对，差异超过 10% 追问账外收入或虚增收入；④ 查完税凭证"
            "确认是否真实申报。"
        ),
        "alt": (
            "当年大额亏损弥补、研发费用加计扣除、小微企业税收优惠会让税负"
            "显著低于 25%，但都有资格条件与备案文件，需逐项核对后再判断。"
        ),
        "counterfactual": (
            "提供有效的税收优惠备案 / 资格文件，或所得税申报表证明利润总额"
            "与账面一致且有合法抵减项，税负为零可解释——提供后本项解除。"
        ),
    },
    "industry_ocf_below_ni": {
        "title": "预付费行业经营现金流反而低于净利润",
        "why": (
            "会员制生意是先收钱、后服务：卖卡收现金时计入预收款，服务完成才"
            "逐步确认收入。健康状态下经营现金流应当明显好于账面净利润，"
            "常见 1.5–3 倍。若现金流只有净利润的四成，说明利润停留在应收或"
            "预收科目里没有变成现金，先收钱的模式没有体现出来——要么收入"
            "确认过于激进（把未收款的卡款一次性计收入），要么预收款被挪作"
            "他用、现金流被其他往来占用。通用规则把 0.43 倍判为「通过」，"
            "因为它按一般企业设定下沿；行业常识在这里更严格。"
        ),
        "verify": ["现金流量表及附注（间接法调节表）", "预收款项 / 合同负债明细账",
                   "近 12 个月对公账户与第三方支付流水", "应收账款与其他应收款明细"],
        "how": (
            "① 用间接法把净利润调节到经营现金流，定位差额落在应收、预收还是"
            "其他应收；② 核对预收款项变动与会员卡销售流水是否匹配；③ 抽查大额"
            "其他应收款，确认是否存在股东或关联方占款；④ 用银行流水验证销售"
            "回款，确认收入是否真实收现。"
        ),
        "alt": (
            "快速扩张期大量新店装修、押金保证金集中支付、期初集中确认前期预收"
            "收入，都会让单期现金流落后于利润；新开业门店首年尤其常见。需结合"
            "门店扩张节奏判断。"
        ),
        "counterfactual": (
            "提供间接法调节表，证明现金流偏低来自可解释的扩张性支出或预收释放"
            "节奏，而非应收虚增或预收款被占用——核实后本项解除。"
        ),
    },
    "industry_cogs_blank_high_sga": {
        "title": "营业成本空白、销售费用畸高（成本费用归属混乱）",
        "why": (
            "预付费服务业的成本主要是教练 / 技师课酬、场地租金、器械折旧。"
            "这些支出若整行不进营业成本、全部塞进销售费用，就会出现毛利率接近"
            "100% 而费用率畸高的怪象——毛利率像软件公司，费用率像重资产零售。"
            "这种归属混乱通常不是会计差错，而是为了在报表上「做平利润」：收入"
            "按预收全额确认，成本却挂进费用或预提科目，让毛利虚高、净利可控。"
        ),
        "verify": ["主营业务收入、成本明细（按会员卡 / 课程项目拆分）",
                   "销售费用明细账（按科目，重点课酬、提成、租金）",
                   "工资表与社保缴纳记录", "场地租赁合同与折旧明细"],
        "how": (
            "① 索取按业务线拆分的收入成本表，确认营业成本为何为空；② 拉销售"
            "费用明细，把教练课酬、会籍提成、场地租金逐项归位，重算毛利率；"
            "③ 用工资表和社保人数核对人工成本是否计入了正确的科目；"
            "④ 要求企业书面说明成本归集政策，并与同行业毛利率对比。"
        ),
        "alt": (
            "部分小微企业把全部成本统一计入期间费用、不设营业成本科目，属于"
            "核算简化而非造假；纯平台或代理业务按净额确认收入也会拉高毛利率。"
            "需结合明细账和同行业口径判断。"
        ),
        "counterfactual": (
            "提供成本归集政策说明与明细账，证明课酬、租金、折旧已按业务实质"
            "归位，重算后毛利率与费用率落在同行业合理区间——满足后本项解除。"
        ),
    },
    "industry_deferred_heavy": {
        "title": "长摊待摊费用占总资产比重畸高",
        "why": (
            "健身房、美容院的重资产主要花在场地装修与器械上，会计上计入固定"
            "资产或长期待摊费用并按租期摊销。长摊待摊一项就占总资产六成，"
            "意味着资产几乎全是「已经花掉、只能慢慢摊」的装修款，一旦闭店"
            "或租约终止，剩余摊销无法收回。也可能是把与经营无关的支出、股东"
            "垫付款塞进长摊科目，用来做大资产、压低当期费用。"
        ),
        "verify": ["长期待摊费用明细账（按项目、租期、摊销年限）", "场地租赁合同",
                   "装修工程合同与发票", "固定资产台账与现场照片"],
        "how": (
            "① 索取长摊待摊明细，逐项核对成因、入账时间、摊销年限与剩余期限；"
            "② 抽 3–5 笔大额装修款，核对合同、发票、付款流水与施工验收单；"
            "③ 现场查看装修与器械是否真实存在、是否仍在经营使用；④ 核对租期"
            "与摊销年限是否匹配，超出租期部分要求说明。"
        ),
        "alt": (
            "新开门店集中装修、融资租赁改造、赛道升级等会让长摊待摊短期偏高；"
            "业态本身重装修（高端会所、游泳馆）占比也高于一般服务业。需结合"
            "开业时间与租期判断。"
        ),
        "counterfactual": (
            "提供装修合同、发票与现场照片，证明长摊科目对应真实、在用的装修"
            "与器械，且摊销年限不超过租期——核实一致后本项解除。"
        ),
    },
}


# ------------------------------------------------------------------ 判据实现
def _prepaid_zero(table: StatementTable, period: str,
                  fac: float, th: Dict[str, float]) -> Dict[str, Any]:
    rule = _PREPAID_RULES["industry_prepaid_zero"]
    revenue = table.get("revenue", period)
    receipts = table.get("advance_receipts", period)
    if revenue is None or receipts is None or table.cell_status(
            "advance_receipts", period) == "imputed":
        return _item("industry_prepaid_zero", rule["title"], CHECK_REVIEW, None,
                     "缺预收款项（合同负债）或营业收入数据，无法套用行业判据",
                     rule["why"], rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    annual = revenue * fac
    ratio = receipts / annual if annual > 0 else None
    hit = annual >= th["prepaid_min_revenue"] and abs(receipts) < 1e-6
    finding = (
        "年化营业收入 %s，预收款项 / 合同负债 = %s，占收入 %s"
        % (_fmt(annual), _fmt(receipts), _pct(ratio))
    )
    if not hit:
        return _item("industry_prepaid_zero", rule["title"], CHECK_PASS, ratio,
                     finding + "，落在预付费行业可解释区间", rule["why"],
                     rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    return _item("industry_prepaid_zero", rule["title"], CHECK_HIT, ratio,
                 finding + "——预付费行业不该为零", rule["why"], rule["verify"],
                 rule["how"], rule["alt"], rule["counterfactual"], period)


def _tax_near_zero(table: StatementTable, period: str,
                   th: Dict[str, float]) -> Dict[str, Any]:
    rule = _PREPAID_RULES["industry_tax_near_zero"]
    pretax = table.get("pretax_income", period)
    tax = table.get("tax_expense", period)
    if pretax is None or tax is None or pretax <= 0:
        return _item("industry_tax_near_zero", rule["title"], CHECK_REVIEW, None,
                     "缺利润总额 / 所得税费用，或利润总额≤0，无法套用大额利润判据",
                     rule["why"], rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    rate = tax / pretax
    finding = ("利润总额 %s，所得税费用 %s，税负 %s"
               % (_fmt(pretax), _fmt(tax), _pct(rate)))
    hit = pretax >= th["prepaid_min_pretax"] and rate < th["prepaid_tax_ceiling"]
    if not hit:
        return _item("industry_tax_near_zero", rule["title"], CHECK_PASS, rate,
                     finding + "，未触发大额利润低税负判据", rule["why"],
                     rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    return _item("industry_tax_near_zero", rule["title"], CHECK_HIT, rate,
                 finding + "——大额利润几乎不纳税", rule["why"], rule["verify"],
                 rule["how"], rule["alt"], rule["counterfactual"], period)


def _ocf_below_ni(table: StatementTable, period: str,
                  th: Dict[str, float]) -> Dict[str, Any]:
    rule = _PREPAID_RULES["industry_ocf_below_ni"]
    ocf = table.get("ocf", period)
    net = table.get("net_income", period)
    if ocf is None or net is None or net <= 0:
        return _item("industry_ocf_below_ni", rule["title"], CHECK_REVIEW, None,
                     "缺经营现金流 / 净利润，或净利润≤0，无法套用行业判据",
                     rule["why"], rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    ratio = ocf / net
    finding = ("经营现金流 %s ÷ 净利润 %s = %.2f 倍"
               % (_fmt(ocf), _fmt(net), ratio))
    if ratio >= 1.0:
        return _item("industry_ocf_below_ni", rule["title"], CHECK_PASS, ratio,
                     finding + "，符合预付费行业先收钱的特征", rule["why"],
                     rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    return _item("industry_ocf_below_ni", rule["title"], CHECK_HIT, ratio,
                 finding + "——预付费行业现金流应显著好于利润", rule["why"],
                 rule["verify"], rule["how"], rule["alt"],
                 rule["counterfactual"], period)


def _cogs_blank_high_sga(table: StatementTable, period: str,
                         fac: float, th: Dict[str, float]) -> Dict[str, Any]:
    rule = _PREPAID_RULES["industry_cogs_blank_high_sga"]
    revenue = table.get("revenue", period)
    cogs = table.get("cogs", period)
    selling = table.get("selling_expense", period)
    if revenue is None or revenue <= 0 or selling is None:
        return _item("industry_cogs_blank_high_sga", rule["title"], CHECK_REVIEW,
                     None, "缺营业收入或销售费用，无法套用成本归属判据",
                     rule["why"], rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    annual = revenue * fac
    sga_ratio = selling / annual
    gm = None if cogs is None else (annual - cogs * fac) / annual
    finding = ("年化营业收入 %s，营业成本 %s，毛利率 %s；销售费用 %s，"
               "销售费用率 %s" % (_fmt(annual), _fmt(cogs), _pct(gm),
                                  _fmt(selling), _pct(sga_ratio)))
    hit = (cogs is None or abs(cogs) < 1e-6) and sga_ratio >= 0.5
    if not hit:
        return _item("industry_cogs_blank_high_sga", rule["title"], CHECK_PASS,
                     sga_ratio, finding + "，未触发成本归属异常", rule["why"],
                     rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    return _item("industry_cogs_blank_high_sga", rule["title"], CHECK_HIT,
                 sga_ratio, finding + "——成本全塞费用、毛利虚高", rule["why"],
                 rule["verify"], rule["how"], rule["alt"],
                 rule["counterfactual"], period)


def _deferred_heavy(table: StatementTable, period: str,
                    th: Dict[str, float]) -> Dict[str, Any]:
    rule = _PREPAID_RULES["industry_deferred_heavy"]
    deferred = table.get("long_term_deferred", period)
    assets = table.get("total_assets", period)
    if deferred is None or assets is None or assets <= 0:
        return _item("industry_deferred_heavy", rule["title"], CHECK_REVIEW, None,
                     "缺长摊待摊费用或资产总计，无法套用行业判据",
                     rule["why"], rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    ratio = deferred / assets
    finding = ("长摊待摊费用 %s ÷ 资产总计 %s = %s"
               % (_fmt(deferred), _fmt(assets), _pct(ratio)))
    if ratio <= th["prepaid_deferred_ratio"]:
        return _item("industry_deferred_heavy", rule["title"], CHECK_PASS, ratio,
                     finding + "，未超过行业经验上限 30%", rule["why"],
                     rule["verify"], rule["how"], rule["alt"],
                     rule["counterfactual"], period)
    return _item("industry_deferred_heavy", rule["title"], CHECK_HIT, ratio,
                 finding + "——超过 30% 经验上限", rule["why"], rule["verify"],
                 rule["how"], rule["alt"], rule["counterfactual"], period)


_PREPAID_CHECKS = (_prepaid_zero, _tax_near_zero, _ocf_below_ni,
                   _cogs_blank_high_sga, _deferred_heavy)


def run_industry(table: StatementTable, industry: Optional[str] = None,
                 config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """运行行业先验规则。

    返回 {"industry": card_id|None, "label": 行业名|"", "hits": [...],
    "passed": [...], "reviewed": [...]}。industry 无法识别时全部为空——
    这不是「通过」，只是「未启用行业假设」。
    """
    card = resolve_industry(industry)
    empty = {"industry": None, "label": "", "hits": [], "passed": [],
             "reviewed": []}
    if card is None:
        return empty
    th = _thresholds(config)
    period, fac = _latest(table)
    items: List[Dict[str, Any]] = []
    if card == "prepaid":
        for func in _PREPAID_CHECKS:
            if func is _tax_near_zero or func is _deferred_heavy or func is _ocf_below_ni:
                items.append(func(table, period, th))
            else:
                items.append(func(table, period, fac, th))
    hits = [dict(item, strength="strong", strength_label="强线索",
                 severity_score=72, source="industry")
            for item in items if item["status"] == CHECK_HIT]
    passed = [{"id": item["id"], "title": item["title"],
               "layer": "行业先验层", "note": item["detail"]}
              for item in items if item["status"] == CHECK_PASS]
    reviewed = [{"id": item["id"], "title": item["title"],
                 "reason": item["detail"]}
                for item in items if item["status"] == CHECK_REVIEW]
    return {"industry": card, "label": INDUSTRY_LABELS.get(card, card),
            "hits": hits, "passed": passed, "reviewed": reviewed}
