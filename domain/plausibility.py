# -*- coding: utf-8 -*-
"""单期合理性检查（8 项）。

小微企业的报表常常只有 1–2 期：Beneish M-Score 要 5 期、趋势类规则要
同比，单期数据下全部失效。本模块的 8 项规则只依赖最新一期（季度/半年
数据先把收入、成本年化到全年口径），一份资产负债表加一份利润表就能跑。

三态契约：
    pass   — 算出比值且落在常识区间
    fail   — 算出比值且落在区间外（不等于「造假」，是「需要核实」）
    review — 缺输入、分母 <= 0、或输入含恒等式补全的数据；这不是结论
    skip   — 指标对本企业本期不适用（如既无有息负债也无财务费用）

每项都带四段可直接转给客户经理的文案：
    why_suspicious — 为什么可疑（依据与常见造假手法）
    verify_what    — 要核实什么（材料清单）
    how_to_verify  — 怎么核实（具体动作，可直接照做）
    alternative    — 其他可能解释（防止误伤正常企业）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import FIELDS, StatementTable

CHECK_PASS = "pass"
CHECK_FAIL = "fail"
CHECK_REVIEW = "review"
CHECK_SKIP = "skip"

# 输入含恒等式补全（clean.py 的 imputed）时，任何 pass/fail 都降级为 review：
# 补全值可能掩盖单位或口径问题，不能拿它下结论。
IMPUTED_NOTE = "输入科目中有由恒等式补全的数据，口径与单位无法验证，请人工核对"

PLAUSIBILITY_IDS = (
    "receivables_vs_revenue",
    "inventory_vs_cogs",
    "implied_interest_rate",
    "tax_burden",
    "gross_margin_range",
    "operating_expense_ratio",
    "ocf_to_ni",
    "asset_turnover_range",
)

_EXTRA_ZH = {
    "tax_payable": "应交税费",
    "retained_earnings": "未分配利润",
    "net_cash_change": "现金净增加额",
    "icf": "投资活动现金流净额",
    "cff": "筹资活动现金流净额",
}


def _zh(fieldname: str) -> str:
    if fieldname in FIELDS:
        return FIELDS[fieldname]["zh"]
    return _EXTRA_ZH.get(fieldname, fieldname)


def _fmt_amount(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return "{:,.2f}".format(value)


# ---------------------------------------------------------------- 检查文案
# 每项检查的静态文案；数值占位符在运行时填入。
SPECS: Dict[str, Dict[str, Any]] = {
    "receivables_vs_revenue": {
        "label": "应收账款 ÷ 年营业收入",
        "benchmark": "[0, 1]",
        "why_fail": (
            "应收账款是全年营业收入的 {ratio:.2f} 倍，意味着按当前销售速度，"
            "一年以上的收入都还没收回现金。正常赊销企业这个比值多数在 "
            "0.1–0.5；超过 1 倍说明要么收入确认跑在了回款前面（收入虚增的"
            "典型迹象：虚开发票、提前确认收入、把关联方往来包装成销售），"
            "要么客户大面积拖欠、回款能力已经出问题。"
        ),
        "why_pass": (
            "该项比值 {ratio:.2f}，落在 [0, 1] 的常识区间，全年收入基本能在"
            "一年内转化为回款，总量上看不存在「收入跑在回款前面」的迹象。"
            "单看总量正常不代表账龄健康，仍需留意 1 年以上老账的占比。"
        ),
        "risk_review": (
            "应收账款相对收入是识别收入虚增的第一道闸门：造假报表往往把"
            "收入做大、应收账款同步膨胀，缺数据不能当作正常处理。"
        ),
        "verify": [
            "应收账款明细账（含客户名称与账龄）",
            "前 5 大客户销售合同与对账单",
            "近 12 个月银行流水中的销售回款",
            "增值税纳税申报表（销售额）",
            "开票记录与发票明细",
        ],
        "how_fail": (
            "① 索取应收账款账龄表，看 1 年以上占比是否超过 30%；② 抽 3–5 "
            "个大额客户，把合同金额、发票、银行回款三条线对上；③ 用增值税"
            "申报表销售额核对账面收入，差额超过 10% 要求企业书面解释；"
            "④ 现场查看仓库发货单或物流单，确认货物真实发出。"
        ),
        "how_pass": (
            "抽 2–3 个大额客户核对合同、发票与回款流水即可；若账龄表显示 "
            "1 年以上占比超过 30%，即使总量正常也要在下次贷后检查中跟踪。"
        ),
        "how_review": (
            "向企业索取应收账款余额和营业收入；没有完整报表的，可用增值税"
            "申报表销售额作分母、近 12 个月银行回款作分子做近似判断。"
        ),
        "alt": (
            "工程、设备安装、大宗贸易等行业账期普遍 6–18 个月，比值偏高有"
            "其合理性；也可能是关联方赊销长期未结算——不一定是收入造假，"
            "但关联占款本身同样影响还款能力。"
        ),
    },
    "inventory_vs_cogs": {
        "label": "存货 ÷ 营业成本",
        "benchmark": "[0, 3]",
        "why_fail": (
            "存货是全年营业成本的 {ratio:.2f} 倍，相当于囤了三年以上的货。"
            "正常制造业一般在 0.5–2，贸易企业更低。超过 3 倍通常意味着："
            "存货虚增（为做大资产虚构库存）、产品滞销积压，或者营业成本"
            "少记（把成本挪进存货，同时虚增利润）。"
        ),
        "why_pass": (
            "存货是全年营业成本的 {ratio:.2f} 倍，处于 [0, 3] 的合理区间，"
            "存货规模与经营规模匹配，没有明显「囤货不卖」或「成本少记」的"
            "迹象。仍需关注存货结构和跌价准备。"
        ),
        "risk_review": (
            "存货是虚增资产、少记成本最常用的科目，缺数据不能视为正常。"
        ),
        "verify": [
            "存货明细表（按品类列示数量、单价、金额）",
            "最近一次实地盘点记录",
            "主要供应商采购合同与入库单",
            "近 12 个月销售出库单",
            "存货跌价准备计提明细",
        ],
        "how_fail": (
            "① 索取按品类列示的存货明细，抽查 3–5 个大类的数量×单价是否与"
            "账面一致；② 核对最近一次盘点表，没有盘点的安排现场抽盘（重点"
            "看积压品和呆滞品）；③ 用采购入库单和销售出库单粗算周转天数，"
            "与业务描述明显不符的要求解释；④ 检查跌价准备是否计提，长期不"
            "计提本身就是信号。"
        ),
        "how_pass": (
            "抽盘 2–3 个大类即可；重点看是否有长库龄、无订单对应的存货，"
            "以及跌价准备是否与库龄匹配。"
        ),
        "how_review": (
            "索取存货余额与营业成本；只有纳税数据的，可用申报表中的营业"
            "成本作分母做初步判断。"
        ),
        "alt": (
            "备货型生产、原材料涨价囤货、季节性备货会让存货短期偏高；"
            "房地产开发企业的「存货」是土地和在建项目，周期本来就长。"
        ),
    },
    "implied_interest_rate": {
        "label": "财务费用 ÷ 有息负债",
        "benchmark": "[0.5%, 30%]",
        "why_fail_low": (
            "用财务费用反推的借款利率只有 {rate:.2%}，远低于正常银行贷款"
            "利率（一年期 LPR 约 3%–4%，加风险溢价一般 4%–8%）。可能的"
            "原因：① 报表上的借款是虚构的，为做大资产或掩盖资金占用；"
            "② 借款真实但利息记到了别的科目（往来款、管理费用），利润被"
            "美化；③ 借款是股东无息拆借，属于关联方资金支持。"
        ),
        "why_fail_high": (
            "用财务费用反推的借款利率高达 {rate:.1%}，明显高于正常银行"
            "融资成本。可能的原因：① 存在民间借贷、过桥资金等高息负债未"
            "在附注披露；② 利息资本化进了在建工程，费用化的只是一部分，"
            "反推利率失真；③ 财务费用里混入了手续费、汇兑损失等非利息"
            "支出。高息负债往往伴随较大的短期偿付压力。"
        ),
        "why_fail_no_debt": (
            "账面有财务费用 {fin}，却没有任何短期或长期借款，相当于「付了"
            "利息却看不到借款」。最常见的原因是：借款未入表（民间借贷、"
            "股东以个人名义借款给公司使用）、或有负债未披露，或者借款被记"
            "在其他应付款里。这是表外负债的直接信号。"
        ),
        "why_pass": (
            "反推借款利率 {rate:.2%}，落在 [0.5%, 30%] 的合理区间，表内"
            "借款与财务费用基本匹配，没有「有借款却没利息」或「利息高得"
            "离谱」的迹象。仍需核对借款结构（银行、民间、股东）。"
        ),
        "risk_review": (
            "「有借款却几乎没有利息」是识别虚构借款和表外负债的重要线索，"
            "缺数据不能视为正常。"
        ),
        "verify": [
            "借款合同清单（银行借款、民间借贷、股东借款分类列示）",
            "企业征信报告（贷款卡信息）",
            "财务费用明细账（利息支出、手续费、汇兑损益分列）",
            "在建工程明细（检查利息资本化）",
            "近 12 个月银行流水中的还本付息记录",
        ],
        "how_fail": (
            "① 拉企业征信报告，核对表内借款与征信记录，差额就是表外负债"
            "的线索；② 索取财务费用明细，区分利息支出与其他费用；③ 拿"
            "借款合同利率与反推利率对照，对不上的追查资金去向；④ 存在"
            "股东借款的，确认是否约定利息、有无关联方资金占用。"
        ),
        "how_pass": (
            "用征信报告核对借款余额即可；若征信借款明显多于账面，说明"
            "存在表外负债，需要进一步追查。"
        ),
        "how_review": (
            "索取借款余额与财务费用；拿不到报表的，直接拉企业征信报告看"
            "贷款余额，再与利润表财务费用比对。"
        ),
        "alt": (
            "股东无息借款、财政贴息、政策性低息贷款会让利率偏低；票据"
            "贴现、融资租赁的综合成本会让利率偏高，均应结合合同判断。"
            "财务费用也可能主要来自手续费或汇兑损失，而非利息。"
        ),
    },
    "tax_burden": {
        "label": "所得税费用 ÷ 利润总额",
        "benchmark": "[0, 35%]",
        "why_fail_high": (
            "所得税费用占利润总额的 {rate:.1%}，超过 35% 的常识上限（法定"
            "税率 25%，即使考虑纳税调整也很少超过 35%）。可能的原因：① 利润"
            "总额被做小（少记收入或多记费用），所得税却按真实利润缴纳；"
            "② 补缴以前年度税款、滞纳金计入本期；③ 大量费用不能税前扣除"
            "（白条入账、招待费超标）。这个信号说明账面利润与税务口径存在"
            "较大差异。"
        ),
        "why_fail_negative": (
            "所得税费用为负（{tax}），说明本期确认了递延所得税收益或收到"
            "退税。若企业同时账面盈利，需确认是否为亏损弥补或税收优惠；"
            "若账面亏损却确认大额递延所得税资产，需评估其可实现性。"
        ),
        "why_fail_low": (
            "所得税费用只占利润总额的 {rate:.1%}，明显低于 25% 的法定"
            "税率。可能的原因：① 享受小微企业优惠（实际税负可低至 2.5%–"
            "5%，属正常）；② 高新技术企业 15% 税率；③ 利润虚增而所得税"
            "按另一套账缴纳——即「两套账」，这是最需要警惕的情形。判断"
            "关键：优惠是否有备案依据，利润与增值税、社保数据是否匹配。"
        ),
        "why_pass": (
            "所得税费用占利润总额 {rate:.1%}，落在 [0, 35%] 区间，税负与"
            "利润基本匹配。仍建议核对是否享受小微或高新优惠，确认低税负"
            "有政策依据。"
        ),
        "risk_review": (
            "税负率是校验账面利润与税务口径是否一致最直接的工具，缺数据"
            "不能视为正常。"
        ),
        "verify": [
            "企业所得税年度纳税申报表（A 类）及附表",
            "税收优惠备案或认定文件（小微、高新、研发加计扣除）",
            "所得税费用明细账",
            "增值税申报表（与利润表收入比对）",
            "完税凭证",
        ],
        "how_fail": (
            "① 索取最近一期企业所得税申报表，把「利润总额」「应纳税所得"
            "额」「应纳所得税额」与账面逐项比对，差异大的问清调整原因；"
            "② 核实优惠资格文件是否在有效期内；③ 用增值税申报销售额与"
            "账面收入比对，两套口径差异超过 10% 的，基本可判定存在账外"
            "经营或收入不实。"
        ),
        "how_pass": (
            "把申报表的应纳税所得额与账面利润总额对一下，差异合理即可；"
            "有优惠的确认备案文件在有效期内。"
        ),
        "how_review": (
            "索取最近一期企业所得税申报表；即使没有完整利润表，也可以用"
            "申报表反推利润总额。"
        ),
        "alt": (
            "小微企业年应纳税所得额 300 万元以下实际税负约 5%（现行政策），"
            "比率低至 2%–5% 完全正常；亏损弥补、研发加计扣除也会压低税负。"
            "纳税调整会让单期税负率上下波动。"
        ),
    },
    "gross_margin_range": {
        "label": "毛利率",
        "benchmark": "[-50%, 90%]",
        "why_fail_high": (
            "毛利率 {gm:.1%}，超过 90% 的常识上限。除少数特殊行业（软件、"
            "专利授权、高端服务）外，实体企业很难达到；常见造假手法是少记"
            "营业成本——把成本挂到存货、在建工程或关联方，从而同时做高毛利"
            "和利润。"
        ),
        "why_fail_low": (
            "毛利率 {gm:.1%}，低于 -50%，即卖一件亏一半以上。若不是清库存、"
            "战略亏损或行业性价格倒挂，通常说明成本被做高（如把股东个人"
            "支出、非经营性费用塞进成本），或收入被做小。"
        ),
        "why_pass": (
            "毛利率 {gm:.1%}，落在 [-50%, 90%] 的常识区间，收入与成本配比"
            "从总量看合理。仍建议按产品线看结构，防止高毛利业务掩盖低毛利"
            "业务的亏损。"
        ),
        "risk_review": (
            "毛利率是识别少记成本、虚增收入的核心指标，缺数据不能视为正常。"
        ),
        "verify": [
            "主营业务收入、成本明细（按产品、按客户）",
            "前 5 大客户销售合同与发票",
            "主要原材料采购发票与入库单",
            "同行业可比公司毛利率",
            "增值税纳税申报表",
        ],
        "how_fail": (
            "① 按产品线拆收入成本，找出拉高或拉低毛利的品类；② 抽 3 笔"
            "大额销售，核对合同价、发票价、出库单是否一致；③ 用采购发票"
            "倒算单位成本，与账面单位成本比对；④ 与同行业 2–3 家可比公司"
            "对比，偏离 20 个百分点以上要求解释。"
        ),
        "how_pass": (
            "按产品线拆一次毛利率即可；重点看是否有单一品类毛利率异常"
            "高或异常低。"
        ),
        "how_review": (
            "索取营业收入与营业成本；只有收入没有成本的，先按同行业毛利率"
            "估算，再要求补充成本数据。"
        ),
        "alt": (
            "软件、咨询、专利授权毛利率 80%–95% 属正常；贸易、大宗商品"
            "毛利率 1%–5% 也正常；新市场开拓期低价换份额会造成短期低毛利。"
            "平台或代理业务可能按净额确认收入，口径与一般企业不同。"
        ),
    },
    "operating_expense_ratio": {
        "label": "(销售费用 + 管理费用) ÷ 营业收入",
        "benchmark": "[0, 50%]",
        "why_fail": (
            "(销售费用 + 管理费用) 占营业收入的 {r:.1%}，超过 50% 的常识"
            "上限（一般企业期间费用率在 5%–30%）。可能的原因：① 费用失控、"
            "管理效率低下，侵蚀利润；② 收入少记（账外经营），费用却按真实"
            "发生额入账，导致比率虚高；③ 股东个人消费、非经营性支出混入"
            "管理费用。"
        ),
        "why_pass": (
            "销售加管理费用率 {r:.1%}，落在 [0, 50%] 区间，期间费用与收入"
            "规模匹配，没有明显的费用失控或收入少记迹象。"
        ),
        "risk_review": (
            "期间费用率异常既可能是费用失控，也可能是收入少记，缺数据不能"
            "视为正常。"
        ),
        "verify": [
            "销售费用、管理费用明细账（按明细科目）",
            "大额费用发票与合同",
            "员工人数与工资表",
            "增值税申报表销售额",
            "银行流水中的大额支出",
        ],
        "how_fail": (
            "① 拉费用明细，找出占比最大的 3–5 个科目；② 抽大额费用核对"
            "发票抬头、内容与业务是否相关；③ 用工资表、社保缴纳人数核对"
            "人工成本是否合理；④ 用增值税申报销售额比对账面收入，排除"
            "收入少记。"
        ),
        "how_pass": (
            "抽 3–5 笔大额费用核对发票与业务真实性即可；关注是否有与经营"
            "无关的股东个人支出。"
        ),
        "how_review": (
            "索取销售费用、管理费用和营业收入；明细拿不到的，至少要科目"
            "余额表。"
        ),
        "alt": (
            "初创期、转型期企业市场投入大，费用率短期超过 50% 有可能；"
            "医药、快消等行业销售费用率 30%–50% 也属常见。部分小微企业"
            "不单设销售费用，全部并入管理费用，需按合并口径判断。"
        ),
    },
    "ocf_to_ni": {
        "label": "经营现金流 ÷ 净利润",
        "benchmark": "[0.3, 3]",
        "why_fail_low": (
            "经营现金流只有净利润的 {r:.2f} 倍（{ocf} vs 净利润 {ni}），"
            "利润没有转化为现金。单期看可能是应收增加、存货积压；如果连续"
            "多期如此，说明利润质量差，甚至可能是虚构收入——利润是账面的，"
            "现金流骗不了人。"
        ),
        "why_fail_high": (
            "经营现金流是净利润的 {r:.1f} 倍，远高于正常水平。可能是利润"
            "被做小（隐藏利润）、大额预收款集中到账，或折旧摊销等非付现"
            "成本很大。需要结合业务判断是否为正常的一次性因素。"
        ),
        "why_pass": (
            "经营现金流是净利润的 {r:.2f} 倍，落在 [0.3, 3] 的合理区间，"
            "利润基本转化为了现金，单期看利润质量正常。本项只看单期，连续"
            "多期的趋势更有说服力。"
        ),
        "risk_review": (
            "经营现金流与净利润的背离是利润质量差、甚至收入虚构的核心信号，"
            "缺数据不能视为正常。"
        ),
        "verify": [
            "现金流量表及附注",
            "应收账款、存货变动明细",
            "近 12 个月银行流水",
            "增值税申报表与完税凭证",
        ],
        "how_fail": (
            "① 把净利润与经营现金流做间接法调节表，看差额主要来自应收增加"
            "还是存货增加；② 核对应收、存货变动是否与业务规模匹配；③ 用"
            "银行流水核对销售回款；④ 连续 2 期以上比值低于 0.3 的，基本可"
            "判定利润质量存在问题。"
        ),
        "how_pass": (
            "用间接法调节表核对一次即可；贷后检查时把近 3 期「经营现金流 ÷"
            " 净利润」放在一起看趋势。"
        ),
        "how_review": (
            "索取现金流量表；没有现金流量表的，可用「净利润 + 折旧摊销 − "
            "应收增加 − 存货增加」估算经营现金流。"
        ),
        "alt": (
            "快速扩张期企业应收和存货占用大量资金，经营现金流低于净利润"
            "属正常；单期大额备货也会压低现金流；预收款模式的企业（如教育、"
            "会员制）现金流天然高于净利润。"
        ),
    },
    "asset_turnover_range": {
        "label": "营业收入 ÷ 总资产",
        "benchmark": "[0.05, 10]",
        "why_fail_high": (
            "营业收入是总资产的 {r:.1f} 倍，超过 10 倍的常识上限。轻资产的"
            "贸易、代理企业周转可以很高，但超过 10 倍通常意味着：① 收入"
            "虚增（虚开票、走单走票）；② 资产被低估或大量资产在表外；"
            "③ 收入确认口径与资产口径不匹配（如把代收代付全额记收入）。"
        ),
        "why_fail_low": (
            "营业收入只有总资产的 {r:.3f} 倍，低于 0.05，相当于资产一年"
            "周转不到 5%。可能是：① 大量资产闲置或与实际经营无关（如股东"
            "占用的土地房产）；② 收入被做小（账外经营）；③ 资产虚增（虚构"
            "在建工程、存货、其他应收款）。"
        ),
        "why_pass": (
            "营业收入是总资产的 {r:.2f} 倍，落在 [0.05, 10] 的合理区间，"
            "资产规模与收入规模匹配，没有明显的资产虚增或收入异常迹象。"
        ),
        "risk_review": (
            "总资产周转率异常是识别资产虚增或收入不实的重要线索，缺数据"
            "不能视为正常。"
        ),
        "verify": [
            "资产科目明细（重点：其他应收款、在建工程、无形资产、投资性房地产）",
            "收入明细与主要销售合同",
            "固定资产台账与现场查看记录",
            "同行业总资产周转率",
            "增值税纳税申报表",
        ],
        "how_fail": (
            "① 把资产按科目拆开，找出占总资产 20% 以上却不产生收入的科目；"
            "② 其他应收款重点查股东或关联方占款；③ 现场查看厂房、设备是否"
            "真实存在、是否在用；④ 与同行业周转率对比，偏离 5 倍以上要求"
            "解释。"
        ),
        "how_pass": (
            "按科目看一次资产结构即可；重点核对占总资产比重大的科目是否与"
            "业务相关。"
        ),
        "how_review": (
            "索取资产总计与营业收入；可用纳税申报表收入与资产负债表总额"
            "做近似判断。"
        ),
        "alt": (
            "重资产行业（电力、化工、房地产）周转率低于 0.5 属正常；贸易"
            "企业周转率高于 5 也正常，应结合行业判断。期初、期末资产差异大"
            "的，用平均资产计算更准确。"
        ),
    },
}


# ------------------------------------------------------------------- 上下文
class _Ctx:
    """最新一期 + 年化系数，所有检查共用。"""

    def __init__(self, table: StatementTable, period: str, factor: float):
        self.table = table
        self.period = period
        self.factor = factor

    def get(self, fieldname: str) -> Optional[float]:
        return self.table.get(fieldname, self.period)

    def status(self, fieldname: str) -> str:
        return self.table.cell_status(fieldname, self.period)


def _labels(table: StatementTable) -> List[str]:
    labels = list(table.period_labels)
    if labels:
        return labels
    seen = set()
    for by_period in (table.values or {}).values():
        seen.update(by_period.keys())
    return sorted(seen)


def _latest(table: StatementTable) -> Tuple[str, float]:
    """最新期间标签与年化系数。

    年报 quarter=0 -> 1.0；一季报 ×4；半年报 ×2；三季报 ×4/3。
    没有 Period 对象（例如调用方手工拼表）时按全年处理。
    """
    labels = _labels(table)
    if not labels:
        return "", 1.0
    latest = labels[-1]
    factor = 1.0
    for period in getattr(table, "periods", None) or []:
        if getattr(period, "label", None) == latest:
            quarter = getattr(period, "quarter", 0) or 0
            if quarter:
                factor = 4.0 / quarter
            break
    return latest, factor


# --------------------------------------------------------------- 结果构造
def _dedup(seq: Sequence[str]) -> List[str]:
    out, seen = [], set()
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _make(spec: Dict[str, Any], status: str, value: Optional[float],
          detail: str, period: str, fmt: Optional[Dict[str, Any]] = None,
          missing: Sequence[str] = (), reason: str = "",
          why_key: Optional[str] = None,
          imputed_involved: bool = False) -> Dict[str, Any]:
    """按状态挑选四段文案；缺数据项把缺失材料补进材料清单。"""
    fmt = fmt or {}
    if status == CHECK_PASS:
        why = spec["why_pass"].format(**fmt)
        how = spec["how_pass"].format(**fmt)
        verify = list(spec["verify"])
    elif status == CHECK_FAIL:
        why = spec[why_key or "why_fail"].format(**fmt)
        how = spec["how_fail"].format(**fmt)
        verify = list(spec["verify"])
    elif status == CHECK_REVIEW:
        why = "本次无法评估（%s）。%s" % (reason, spec["risk_review"])
        how = spec["how_review"]
        verify = _dedup([_zh(f) for f in missing] + list(spec["verify"]))
    else:  # skip：指标不适用，不是放过
        why = ("本项不适用：%s。该情形本身不构成异常，但请确认业务模式属实。"
               % reason)
        how = "确认企业业务模式（确无有息负债或无存货等）后关闭本项；其余检查照常执行。"
        verify = list(spec["verify"])
    return {
        "id": None,  # 由 main 按顺序补齐
        "label": spec["label"],
        "status": status,
        "value": value,
        "benchmark": spec["benchmark"],
        "period": period,
        "detail": detail,
        "why_suspicious": why,
        "verify_what": verify,
        "how_to_verify": how,
        "alternative": spec["alt"],
        "imputed_involved": imputed_involved,
    }


def _review_missing(spec: Dict[str, Any], period: str,
                    missing: Sequence[str],
                    why_key: Optional[str] = None) -> Dict[str, Any]:
    names = "、".join(_zh(f) for f in missing)
    detail = "缺 %s 字段，无法计算 %s" % (names, spec["label"])
    return _make(spec, CHECK_REVIEW, None, detail, period,
                 missing=missing, reason="缺 %s 数据" % names,
                 why_key=why_key)


def _finish(spec: Dict[str, Any], ctx: _Ctx, status: str,
            value: Optional[float], detail: str, fmt: Dict[str, Any],
            consumed: Sequence[str], why_key: Optional[str] = None,
            ) -> Dict[str, Any]:
    """恒等式补全的输入只能得到 review（与 crosscheck 同一口径）。"""
    imputed = [f for f in consumed if ctx.status(f) == "imputed"]
    imputed_involved = bool(imputed)
    if imputed and status in (CHECK_PASS, CHECK_FAIL):
        names = "、".join(_zh(f) for f in _dedup(imputed))
        detail = IMPUTED_NOTE + "（原计算：" + detail + "）"
        return _make(spec, CHECK_REVIEW, value, detail, ctx.period, fmt,
                     missing=imputed, reason="输入含由恒等式补全的数据（%s）"
                     % names, why_key=why_key, imputed_involved=True)
    return _make(spec, status, value, detail, ctx.period, fmt,
                 why_key=why_key, imputed_involved=imputed_involved)


def _pct(value: float) -> str:
    return "%.1f%%" % (value * 100.0)


# ------------------------------------------------------------------- 8 项检查
def _receivables(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["receivables_vs_revenue"]
    revenue = ctx.get("revenue")
    receivables = ctx.get("receivables")
    missing = [f for f, v in (("revenue", revenue),
                              ("receivables", receivables)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    annual_revenue = revenue * ctx.factor
    if annual_revenue <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "年化营业收入为 %s（≤0），无法作为分母"
                     % _fmt_amount(annual_revenue), ctx.period,
                     reason="营业收入为 0 或负数")
    ratio = receivables / annual_revenue
    status = CHECK_PASS if 0.0 <= ratio <= 1.0 else CHECK_FAIL
    note = ""
    if ctx.factor != 1.0:
        note = "（季度数据已年化 ×%.2f）" % ctx.factor
    detail = ("应收账款 %s ÷ 年化营业收入 %s = %.2f，%s [0, 1] 区间%s"
              % (_fmt_amount(receivables), _fmt_amount(annual_revenue),
                 ratio, "落在" if status == CHECK_PASS else "超出", note))
    fmt = {"ratio": ratio, "ar": _fmt_amount(receivables),
           "rev": _fmt_amount(annual_revenue)}
    return _finish(spec, ctx, status, ratio, detail, fmt,
                   ("revenue", "receivables"))


def _inventory(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["inventory_vs_cogs"]
    inventory = ctx.get("inventory")
    cogs = ctx.get("cogs")
    missing = [f for f, v in (("inventory", inventory),
                              ("cogs", cogs)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    annual_cogs = cogs * ctx.factor
    if annual_cogs <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "年化营业成本为 %s（≤0），无法作为分母"
                     % _fmt_amount(annual_cogs), ctx.period,
                     reason="营业成本为 0 或负数")
    ratio = inventory / annual_cogs
    status = CHECK_PASS if 0.0 <= ratio <= 3.0 else CHECK_FAIL
    detail = ("存货 %s ÷ 年化营业成本 %s = %.2f 倍，%s [0, 3] 区间"
              % (_fmt_amount(inventory), _fmt_amount(annual_cogs), ratio,
                 "落在" if status == CHECK_PASS else "超出"))
    fmt = {"ratio": ratio, "inv": _fmt_amount(inventory),
           "cogs": _fmt_amount(annual_cogs)}
    return _finish(spec, ctx, status, ratio, detail, fmt,
                   ("inventory", "cogs"))


def _interest(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["implied_interest_rate"]
    finance = ctx.get("finance_expense")
    finance_field = "finance_expense"
    if finance is None:
        finance = ctx.get("interest_expense")
        finance_field = "interest_expense"
    short_debt = ctx.get("short_term_debt")
    long_debt = ctx.get("long_term_debt")
    missing = []
    if finance is None:
        # 利息费用是备选口径，不单独列为缺失，避免材料清单里出现两个名字
        missing.append("finance_expense")
    # 任何一侧缺失都按 review 处理：缺失的一侧可能是真实的 0，也可能是
    # 没填报，直接按 0 计会低估有息负债、把利率算高。
    if short_debt is None:
        missing.append("short_term_debt")
    if long_debt is None:
        missing.append("long_term_debt")
    if missing:
        return _review_missing(spec, ctx.period, missing)

    debt = short_debt + long_debt
    consumed = (finance_field, "short_term_debt", "long_term_debt")

    if debt == 0:
        if finance > 0:
            detail = ("财务费用 %s，但表内无任何有息负债（短期借款、长期"
                      "借款均为空）——存在利息支出却看不到借款"
                      % _fmt_amount(finance))
            fmt = {"rate": 0.0, "fin": _fmt_amount(finance), "debt": "0.00"}
            return _finish(spec, ctx, CHECK_FAIL, None, detail, fmt,
                           consumed, why_key="why_fail_no_debt")
        return _make(spec, CHECK_SKIP, None,
                     "无有息负债，财务费用为 %s" % _fmt_amount(finance),
                     ctx.period, reason="无有息负债且无财务费用")

    rate = finance / debt
    ok = 0.005 <= rate <= 0.30
    status = CHECK_PASS if ok else CHECK_FAIL
    why_key = None
    if status == CHECK_FAIL:
        why_key = "why_fail_low" if rate < 0.005 else "why_fail_high"
    detail = ("财务费用 %s ÷ 有息负债 %s = %s，%s [0.5%%, 30%%] 区间"
              % (_fmt_amount(finance), _fmt_amount(debt), _pct(rate),
                 "落在" if ok else "超出"))
    fmt = {"rate": rate, "fin": _fmt_amount(finance),
           "debt": _fmt_amount(debt)}
    return _finish(spec, ctx, status, rate, detail, fmt, consumed,
                   why_key=why_key)


def _tax(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["tax_burden"]
    pretax = ctx.get("pretax_income")
    tax = ctx.get("tax_expense")
    missing = [f for f, v in (("pretax_income", pretax),
                              ("tax_expense", tax)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    if pretax == 0:
        if tax == 0:
            return _make(spec, CHECK_SKIP, None,
                         "利润总额为 0 且所得税为 0",
                         ctx.period, reason="利润总额与所得税均为 0")
        return _make(spec, CHECK_REVIEW, None,
                     "利润总额为 0 但有所得税 %s，税负率无定义（可能存在"
                     "纳税调整）" % _fmt_amount(tax), ctx.period,
                     reason="利润总额为 0")
    if pretax < 0:
        return _make(spec, CHECK_REVIEW, None,
                     "利润总额为负（%s），亏损期间税负率无经济含义"
                     % _fmt_amount(pretax), ctx.period,
                     reason="利润总额为负（亏损）")
    rate = tax / pretax
    ok = 0.0 <= rate <= 0.35
    status = CHECK_PASS if ok else CHECK_FAIL
    why_key = None
    if status == CHECK_FAIL:
        if rate < 0:
            why_key = "why_fail_negative"
        elif rate > 0.35:
            why_key = "why_fail_high"
        else:
            why_key = "why_fail_low"
    detail = ("所得税费用 %s ÷ 利润总额 %s = %s，%s [0%%, 35%%] 区间"
              % (_fmt_amount(tax), _fmt_amount(pretax), _pct(rate),
                 "落在" if ok else "超出"))
    fmt = {"rate": rate, "tax": _fmt_amount(tax),
           "pretax": _fmt_amount(pretax)}
    return _finish(spec, ctx, status, rate, detail, fmt,
                   ("pretax_income", "tax_expense"), why_key=why_key)


def _gross_margin(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["gross_margin_range"]
    revenue = ctx.get("revenue")
    cogs = ctx.get("cogs")
    missing = [f for f, v in (("revenue", revenue),
                              ("cogs", cogs)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    if revenue <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "营业收入为 %s（≤0），毛利率无经济含义"
                     % _fmt_amount(revenue), ctx.period,
                     reason="营业收入为 0 或负数")
    if cogs < 0:
        return _make(spec, CHECK_REVIEW, None,
                     "营业成本为负（%s），科目口径异常，无法判断毛利率"
                     % _fmt_amount(cogs), ctx.period,
                     reason="营业成本为负")
    gm = (revenue - cogs) / revenue
    ok = -0.5 <= gm <= 0.9
    status = CHECK_PASS if ok else CHECK_FAIL
    why_key = None
    if status == CHECK_FAIL:
        why_key = "why_fail_high" if gm > 0.9 else "why_fail_low"
    detail = ("毛利率 = (收入 %s − 成本 %s) ÷ 收入 = %s，%s [-50%%, 90%%] "
              "区间" % (_fmt_amount(revenue), _fmt_amount(cogs), _pct(gm),
                       "落在" if ok else "超出"))
    fmt = {"gm": gm, "rev": _fmt_amount(revenue),
           "cogs": _fmt_amount(cogs)}
    return _finish(spec, ctx, status, gm, detail, fmt,
                   ("revenue", "cogs"), why_key=why_key)


def _operating_expense(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["operating_expense_ratio"]
    revenue = ctx.get("revenue")
    sga = ctx.get("sga_expense")
    selling = ctx.get("selling_expense")
    admin = ctx.get("admin_expense")
    missing = []
    if revenue is None:
        missing.append("revenue")
    if sga is None:
        if selling is None and admin is None:
            missing.extend(("selling_expense", "admin_expense"))
        elif selling is None:
            missing.append("selling_expense")
        elif admin is None:
            missing.append("admin_expense")
    if missing:
        return _review_missing(spec, ctx.period, missing)
    if revenue <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "营业收入为 %s（≤0），无法作为分母"
                     % _fmt_amount(revenue), ctx.period,
                     reason="营业收入为 0 或负数")
    sga_imputed = sga is not None and ctx.status("sga_expense") == "imputed"
    if sga is not None and not sga_imputed:
        expense = sga
        consumed = ("revenue", "sga_expense")
    elif selling is not None and admin is not None:
        # sga 若只是由这两个实测科目求和补全，用原始分项更可靠
        expense = selling + admin
        consumed = ("revenue", "selling_expense", "admin_expense")
    else:
        expense = sga
        consumed = ("revenue", "sga_expense")
    ratio = expense / revenue
    ok = 0.0 <= ratio <= 0.5
    status = CHECK_PASS if ok else CHECK_FAIL
    detail = ("(销售费用 %s + 管理费用 %s) ÷ 营业收入 %s = %s，%s "
              "[0%%, 50%%] 区间"
              % (_fmt_amount(selling or 0.0), _fmt_amount(admin or 0.0),
                 _fmt_amount(revenue), _pct(ratio),
                 "落在" if ok else "超出"))
    if consumed == ("revenue", "sga_expense"):
        detail = ("销售及管理费用合计 %s ÷ 营业收入 %s = %s，%s "
                  "[0%%, 50%%] 区间"
                  % (_fmt_amount(sga), _fmt_amount(revenue), _pct(ratio),
                     "落在" if ok else "超出"))
    fmt = {"r": ratio, "sell": _fmt_amount(selling or 0.0),
           "admin": _fmt_amount(admin or 0.0), "rev": _fmt_amount(revenue)}
    return _finish(spec, ctx, status, ratio, detail, fmt, consumed)


def _ocf_to_ni(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["ocf_to_ni"]
    ocf = ctx.get("ocf")
    net = ctx.get("net_income")
    missing = [f for f, v in (("ocf", ocf),
                              ("net_income", net)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    if net <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "净利润为 %s（≤0），经营现金流与净利润的比值没有经济"
                     "含义，请改为关注经营现金流能否覆盖利息与到期债务"
                     % _fmt_amount(net), ctx.period,
                     reason="净利润为 0 或负数（亏损）")
    ratio = ocf / net
    ok = 0.3 <= ratio <= 3.0
    status = CHECK_PASS if ok else CHECK_FAIL
    why_key = None
    if status == CHECK_FAIL:
        why_key = "why_fail_low" if ratio < 0.3 else "why_fail_high"
    detail = ("经营现金流 %s ÷ 净利润 %s = %.2f，%s [0.3, 3] 区间（本项"
              "只看单期）" % (_fmt_amount(ocf), _fmt_amount(net), ratio,
                             "落在" if ok else "超出"))
    fmt = {"r": ratio, "ocf": _fmt_amount(ocf), "ni": _fmt_amount(net)}
    return _finish(spec, ctx, status, ratio, detail, fmt,
                   ("ocf", "net_income"), why_key=why_key)


def _asset_turnover(ctx: _Ctx) -> Dict[str, Any]:
    spec = SPECS["asset_turnover_range"]
    revenue = ctx.get("revenue")
    assets = ctx.get("total_assets")
    missing = [f for f, v in (("revenue", revenue),
                              ("total_assets", assets)) if v is None]
    if missing:
        return _review_missing(spec, ctx.period, missing)
    annual_revenue = revenue * ctx.factor
    if annual_revenue <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "年化营业收入为 %s（≤0），无法作为分子"
                     % _fmt_amount(annual_revenue), ctx.period,
                     reason="营业收入为 0 或负数")
    if assets <= 0:
        return _make(spec, CHECK_REVIEW, None,
                     "资产总计为 %s（≤0），无法作为分母"
                     % _fmt_amount(assets), ctx.period,
                     reason="资产总计为 0 或负数")
    ratio = annual_revenue / assets
    ok = 0.05 <= ratio <= 10.0
    status = CHECK_PASS if ok else CHECK_FAIL
    why_key = None
    if status == CHECK_FAIL:
        why_key = "why_fail_high" if ratio > 10.0 else "why_fail_low"
    detail = ("年化营业收入 %s ÷ 总资产 %s = %.2f，%s [0.05, 10] 区间"
              % (_fmt_amount(annual_revenue), _fmt_amount(assets), ratio,
                 "落在" if ok else "超出"))
    fmt = {"r": ratio, "rev": _fmt_amount(annual_revenue),
           "assets": _fmt_amount(assets)}
    return _finish(spec, ctx, status, ratio, detail, fmt,
                   ("revenue", "total_assets"), why_key=why_key)


_CHECK_FUNCS = (
    ("receivables_vs_revenue", _receivables),
    ("inventory_vs_cogs", _inventory),
    ("implied_interest_rate", _interest),
    ("tax_burden", _tax),
    ("gross_margin_range", _gross_margin),
    ("operating_expense_ratio", _operating_expense),
    ("ocf_to_ni", _ocf_to_ni),
    ("asset_turnover_range", _asset_turnover),
)


def _summary(items: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    summary = {CHECK_PASS: 0, CHECK_FAIL: 0, CHECK_REVIEW: 0, CHECK_SKIP: 0}
    for item in items:
        summary[item["status"]] = summary.get(item["status"], 0) + 1
    return summary


def _empty_items() -> List[Dict[str, Any]]:
    """完全没有期间数据：8 项全部 review（不是 pass，也不是 fail）。"""
    items = []
    for check_id, _ in _CHECK_FUNCS:
        spec = SPECS[check_id]
        item = _make(spec, CHECK_REVIEW, None, "无任何期间数据，无法计算",
                     "", reason="没有任何期间的报表数据")
        item["id"] = check_id
        items.append(item)
    return items


def run_plausibility(table: StatementTable,
                     cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """对最新一期运行 8 项单期合理性检查。

    返回 {"items": [...], "summary": {"pass": n, "fail": n, "review": n,
    "skip": n}}。季度/半年报表按 Period.quarter 把收入、成本年化到全年
    口径再比较；cfg 预留，当前无生效参数。
    """
    period, factor = _latest(table)
    if not period:
        items = _empty_items()
        return {"items": items, "summary": _summary(items)}

    ctx = _Ctx(table, period, factor)
    items = []
    for check_id, func in _CHECK_FUNCS:
        item = func(ctx)
        item["id"] = check_id
        items.append(item)
    return {"items": items, "summary": _summary(items)}
