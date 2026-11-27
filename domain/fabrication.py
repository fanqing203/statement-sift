# -*- coding: utf-8 -*-
"""编造特征（fabrication fingerprints）。

这一组信号与会计准则无关，是「数字长什么样」留下的指纹：整万、整百扎堆，
首位数字违背本福特分布，毛利率连续多期精确不变，净利率平滑得不像真的。
单期即可计算，适合小微报表，但它们只能提供核查方向，不能单独定罪——
每项都给出可执行的核实动作和「其他可能解释」。

三态契约：
    pass   — 该项特征未命中
    fail   — 该项特征命中（是线索，不是结论）
    review — 样本不足或数据口径不支持检验；缺数据一律 review

本福特定律的适用前提（本模块显式检查）：
    ① 样本量 N >= 20（小样本下首位数字分布本身波动很大，强行检验误报
       率极高，规格要求 N < 20 返回 review）；
    ② 样本跨越至少一个数量级（max/min >= 10）。财务科目通常天然满足，
       集中在单一数量级的样本不适用本福特。

恒等式补全（clean.py 的 imputed）的单元格不参与任何统计：它们是算出来
的，不是报出来的，混进分布会扭曲结论。

score 是 0–1 的「可疑度」，约 0.5 对应各项的警戒线：通过项分数低、失败
项分数高，阈值处连续。total_score 只对可评估项做加权平均，某一项无法
评估不会拉低或拉高总分。
"""
from __future__ import annotations

import math
from statistics import pstdev
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import FIELDS, StatementTable

CHECK_PASS = "pass"
CHECK_FAIL = "fail"
CHECK_REVIEW = "review"
CHECK_SKIP = "skip"

FABRICATION_IDS = (
    "integer_ratio",
    "round_number_cluster",
    "benford_first_digit",
    "ratio_perfection",
    "margin_volatility",
)

# 各指纹的权重（合计 1.0）。本福特检验的统计证据最直接，给最高权重。
WEIGHTS: Dict[str, float] = {
    "integer_ratio": 0.20,
    "round_number_cluster": 0.20,
    "benford_first_digit": 0.25,
    "ratio_perfection": 0.20,
    "margin_volatility": 0.15,
}

INTEGER_UNIT = 10000       # 「整万」：1 万元的整数倍
ROUND_UNIT = 100           # 「末两位 00」：整百
INTEGER_THRESHOLD = 0.5    # 整万占比 > 50% 可疑
ROUND_THRESHOLD = 0.6      # 整百占比 > 60% 可疑
MIN_MATERIAL_VALUES = 5    # 少于 5 个大额科目不下结论
BENFORD_MIN_SAMPLE = 20    # 本福特最小样本量
BENFORD_MIN_SPREAD = 10.0  # 最大/最小金额之比下限（数量级跨度）
BENFORD_ALPHA = 0.05
BENFORD_CRITICAL = 15.507  # 卡方 df=8，alpha=0.05 的临界值（p<0.05 等价）
PERFECTION_MIN_PERIODS = 3
PERFECTION_RUN = 3         # 连续 3 期一致
VOLATILITY_THRESHOLD = 0.05  # 净利润率变异系数 < 0.05 可疑
VOLATILITY_MIN_PERIODS = 3


def _labels(table: StatementTable) -> List[str]:
    labels = list(table.period_labels)
    if labels:
        return labels
    seen = set()
    for by_period in (table.values or {}).values():
        seen.update(by_period.keys())
    return sorted(seen)


def _amount_unit(cfg: Optional[Dict[str, Any]]) -> float:
    """每个表格数值代表多少元；ingest 默认已归一到元，故默认 1.0。"""
    if not cfg or "amount_unit" not in cfg:
        return 1.0
    try:
        unit = float(cfg["amount_unit"])
    except (TypeError, ValueError):
        return 1.0
    return unit if unit > 0 else 1.0


def _cells(table: StatementTable) -> List[Tuple[str, str, float]]:
    """(field, period, value)：跳过 None、非数值与恒等式补全的单元格。"""
    out: List[Tuple[str, str, float]] = []
    for fieldname, by_period in (table.values or {}).items():
        for period, value in (by_period or {}).items():
            if value is None or isinstance(value, bool):
                continue
            if not isinstance(value, (int, float)):
                continue
            number = float(value)
            if not math.isfinite(number):
                continue
            if table.cell_status(fieldname, period) == "imputed":
                continue
            out.append((fieldname, period, number))
    return out


def _divisible(value: float, unit: int, scale: float) -> bool:
    """value（表格单位）换算成元后，是否为 unit 的整数倍。"""
    scaled = value * scale
    rounded = round(scaled)
    if abs(scaled - rounded) > 1e-6:
        return False
    return int(rounded) % unit == 0


def _zh(fieldname: str) -> str:
    if fieldname in FIELDS:
        return FIELDS[fieldname]["zh"]
    return fieldname


def _measured(table: StatementTable, fieldname: str,
              period: str) -> Optional[float]:
    """只认实测值：恒等式补全的单元格视为不可用（不是报出来的数）。"""
    if table.cell_status(fieldname, period) == "imputed":
        return None
    return table.get(fieldname, period)


def _make(spec: Dict[str, Any], status: str, score: Optional[float],
          value: str, detail: str, why_key: Optional[str] = None,
          reason: str = "") -> Dict[str, Any]:
    if status == CHECK_PASS:
        why = spec["why_pass"]
        how = spec["how_pass"]
    elif status == CHECK_FAIL:
        why = spec[why_key or "why_fail"]
        how = spec["how_fail"]
    else:
        why = "本次无法评估（%s）。%s" % (reason or detail, spec["risk_review"])
        how = spec["how_review"]
    return {
        "id": None,
        "label": spec["label"],
        "status": status,
        "score": score,
        "value": value,
        "detail": detail,
        "why_suspicious": why,
        "verify_what": list(spec["verify"]),
        "how_to_verify": how,
        "alternative": spec["alt"],
    }


# ---------------------------------------------------------------- 检查文案
SPECS: Dict[str, Dict[str, Any]] = {
    "integer_ratio": {
        "label": "整数化程度",
        "why_fail": (
            "过半的大额科目金额恰好是整万元倍数。真实账务的金额来自合同"
            "价、单价×数量、利息计算，末四位全为 0 的概率很低；大量「整万」"
            "通常意味着报表是按估算、按目标倒推编出来的，而不是从账簿结转"
            "的。这是编造报表最典型的指纹之一。"
        ),
        "why_pass": (
            "整万金额占比未超过 50% 的警戒线，金额分布符合真实交易的一般"
            "特征。注意本项只看「整数化」这一个指纹，不能替代对具体科目的"
            "核实。"
        ),
        "risk_review": (
            "整数化是最容易被识别的编造指纹，可用于判断的万元级科目不足时"
            "不能视为正常。"
        ),
        "verify": [
            "科目余额表（期初、本期发生额、期末）",
            "总账与明细账",
            "大额科目对应的合同、发票、银行流水",
            "纳税申报表",
        ],
        "how_fail": (
            "① 索取科目余额表，核对期末余额与报表是否一致；② 抽 3–5 个"
            "整万科目，找对应的合同、发票、流水——真实业务金额几乎不会"
            "正好是整数万；③ 若企业解释为「管理层取整」，个别科目取整可以"
            "接受，过半科目整万无法用取整解释。"
        ),
        "how_pass": (
            "无需专项核实；在抽查大额科目时顺带核对合同与流水即可。"
        ),
        "how_review": (
            "补齐科目余额表，并确认报表金额单位（元还是万元）；单位确认后"
            "重新评估。"
        ),
        "alt": (
            "预算控制、定额采购会带来少量整数金额；若数据源本身以万元为"
            "单位且未标注单位，所有金额都可能是整数万——这属于单位口径"
            "问题，不是编造，需先确认报表单位。"
        ),
    },
    "round_number_cluster": {
        "label": "整十整百集中",
        "why_fail": (
            "超过 60% 的科目金额末两位是 00，即全部是整百数。真实业务中"
            "单价、数量、税额组合出的金额很少恰好整百；整百扎堆通常说明"
            "数字是人为凑整的，常见于先定目标再倒推明细的编制方式。"
        ),
        "why_pass": (
            "整百金额占比未超过 60%，金额精度符合真实记账特征，没有大范围"
            "凑整的迹象。"
        ),
        "risk_review": (
            "整百扎堆是凑整编造的典型痕迹，可用于判断的科目不足时不能视为"
            "正常。"
        ),
        "verify": [
            "科目余额表与明细账",
            "大额科目的合同、发票与银行流水",
            "记账凭证抽查（看分录金额来源）",
        ],
        "how_fail": (
            "① 抽查整百科目对应的记账凭证，看金额是否有计算过程（单价×"
            "数量、税额加总），还是直接录入一个整数；② 对比合同金额与账面"
            "金额，真实合同价通常带零头；③ 整万与整百同时高发时，编造"
            "可能性进一步上升。"
        ),
        "how_pass": (
            "无需专项核实；抽查大额凭证时留意金额是否都有计算依据即可。"
        ),
        "how_review": (
            "补齐科目余额表，确认金额单位后重新评估。"
        ),
        "alt": (
            "以百元为单位记账、按预算切块分配资金的企业可能出现整百；"
            "但若同时大量整万，凑整解释就很难成立。"
        ),
    },
    "benford_first_digit": {
        "label": "首位数字分布（本福特）",
        "why_fail": (
            "金额首位数字的分布显著偏离本福特定律（p < 0.05）。真实财务"
            "数据跨越多个数量级时，首位 1 约占 30.1%、2 约占 17.6%，依次"
            "递减到 9 约占 4.6%；偏离显著说明数字可能经过人为调整或整批"
            "编造。注意本福特对数据构成敏感，必须结合科目性质判断，不能"
            "单独定罪。"
        ),
        "why_pass": (
            "首位数字分布与本福特定律无显著偏离（p >= 0.05），数字分布"
            "符合真实财务数据的一般特征。这不是「没问题」的证明，只说明"
            "没有这一项编造指纹。"
        ),
        "risk_review": (
            "本福特检验在样本不足或数量级跨度不够时不可靠，强行给出结论"
            "会大量误报。"
        ),
        "verify": [
            "科目余额表与明细账",
            "偏差最大的首位数字对应科目的原始凭证（合同、发票、银行流水）",
            "跨年度数据（扩大样本）",
        ],
        "how_fail": (
            "① 先确认样本金额跨越多个数量级（集中在同一区间的样本不适用"
            "本福特）；② 抽查偏离最大的数字对应的凭证；③ 补充历史年度"
            "数据扩大样本后复检，结论稳定才可采信。"
        ),
        "how_pass": (
            "无需专项核实；若其他指纹（整数化、比例完美）命中，仍应抽查"
            "原始凭证。"
        ),
        "how_review": (
            "补充更多科目或更多期间的数据：样本达到 20 个以上、且金额跨越"
            "至少一个数量级后再检验。"
        ),
        "alt": (
            "科目结构单一（如单一产品贸易）或样本集中在少数数量级时，真实"
            "数据也可能偏离本福特；预算、分配、限额等管理行为也会造成整数"
            "偏好。"
        ),
    },
    "ratio_perfection": {
        "label": "比例过于完美",
        "why_fail": (
            "毛利率或期间费用率连续 3 期以上小数点后一位完全相同。真实经营"
            "中成本、售价、产品结构每期都会变化，毛利率精确到 0.1% 连续"
            "多期不变的极少；常见于按固定利润率倒推编制的报表——先定利润率，"
            "再倒算成本。"
        ),
        "why_pass": (
            "各期毛利率与期间费用率未出现连续 3 期小数点后一位完全相同的"
            "情况，比例随经营正常波动，符合真实报表特征。"
        ),
        "risk_review": (
            "比例连续多期不变是「按固定利润率倒推报表」的典型痕迹，期数"
            "不足时无法排除。"
        ),
        "verify": [
            "各期收入、成本明细",
            "各期主要产品的售价与原材料采购价",
            "生产、销售数量记录",
            "定价文件（若企业称定价公式固定）",
        ],
        "how_fail": (
            "① 对比各期主要产品的售价和单位成本，真实业务应有波动；"
            "② 若企业解释为「定价公式固定」，要求提供定价文件，并核对"
            "成本端是否真的没变；③ 重点看毛利额是否按「收入×固定毛利率」"
            "倒算出来的。"
        ),
        "how_pass": (
            "无需专项核实；若某两期比例过于接近，可在下次检查时留意。"
        ),
        "how_review": (
            "补充历史期间数据；至少取得 3 期利润表后重新判断。"
        ),
        "alt": (
            "代工、包销等固定加成模式确实可能保持稳定毛利率；服务类企业"
            "按固定费率收费也会如此，应结合业务模式判断。"
        ),
    },
    "margin_volatility": {
        "label": "净利率波动异常小",
        "why_fail": (
            "各期净利率的变异系数低于 0.05，利润几乎逐期不变。真实企业的"
            "净利率受价格、成本、费用、税负影响，逐期波动是常态；连续多期"
            "几乎不变，通常说明利润是按固定比例「做」出来的，或存在人为"
            "平滑利润。"
        ),
        "why_pass": (
            "各期净利率的变异系数高于 0.05 的警戒线，利润随经营正常波动，"
            "没有被人为平滑的迹象。"
        ),
        "risk_review": (
            "净利率长期平滑是人为「做利润」的典型痕迹，期数不足或利润为负"
            "时无法判断。"
        ),
        "verify": [
            "各期利润表",
            "各期收入、成本、费用明细",
            "各期企业所得税申报表",
            "销量、单价、原材料价格等经营驱动数据",
        ],
        "how_fail": (
            "① 逐期核对收入与成本的关键驱动因素（销量、单价、原材料价），"
            "真实业务必有波动；② 对比各期所得税申报表的利润总额，看是否"
            "同样「平滑」；③ 若费用率也同步稳定，编造可能性进一步上升。"
        ),
        "how_pass": (
            "无需专项核实；贷后检查时把各期净利率放在一起看趋势即可。"
        ),
        "how_review": (
            "补充至少 3 期利润表数据后重新判断；亏损期间的净利率不参与"
            "本项计算。"
        ),
        "alt": (
            "公用事业、长期固定价格合同、租赁类业务利润天然稳定；企业规模"
            "很小且业务单一，波动也可能较小，需结合行业判断。"
        ),
    },
}


# ------------------------------------------------------------------- 检查
def _integer_ratio(table: StatementTable, scale: float) -> Dict[str, Any]:
    spec = SPECS["integer_ratio"]
    cells = _cells(table)
    material = [v for _, _, v in cells
                if abs(v * scale) >= INTEGER_UNIT]
    if len(material) < MIN_MATERIAL_VALUES:
        detail = ("金额 ≥ 1 万元的科目只有 %d 个（要求 ≥ %d 个），样本不足"
                  % (len(material), MIN_MATERIAL_VALUES))
        return _make_checked(spec, "integer_ratio", CHECK_REVIEW, None,
                             "样本不足", detail,
                             reason="可用于判断的大额科目不足 5 个")
    hits = sum(1 for v in material
               if _divisible(v, INTEGER_UNIT, scale))
    share = hits / len(material)
    status = CHECK_FAIL if share > INTEGER_THRESHOLD else CHECK_PASS
    value = "%d/%d 个科目为整万" % (hits, len(material))
    detail = ("%d 个金额 ≥ 1 万元的科目中，%d 个（%.0f%%）恰好是整万元"
              "倍数，%s 50%% 警戒线"
              % (len(material), hits, share * 100.0,
                 "超过" if share > INTEGER_THRESHOLD else "未超过"))
    # score = 整万占比：警戒线 0.5 处前后连续，通过项不会虚高
    score = min(1.0, max(0.0, share))
    return _make_checked(spec, "integer_ratio", status, score, value, detail)


def _round_cluster(table: StatementTable, scale: float) -> Dict[str, Any]:
    spec = SPECS["round_number_cluster"]
    cells = _cells(table)
    material = [v for _, _, v in cells if abs(v * scale) >= ROUND_UNIT]
    if len(material) < MIN_MATERIAL_VALUES:
        detail = ("金额 ≥ 100 元的科目只有 %d 个（要求 ≥ %d 个），样本不足"
                  % (len(material), MIN_MATERIAL_VALUES))
        return _make_checked(spec, "round_number_cluster", CHECK_REVIEW, None,
                             "样本不足", detail,
                             reason="可用于判断的科目不足 5 个")
    hits = sum(1 for v in material if _divisible(v, ROUND_UNIT, scale))
    share = hits / len(material)
    status = CHECK_FAIL if share > ROUND_THRESHOLD else CHECK_PASS
    value = "%d/%d 个科目末两位为 00" % (hits, len(material))
    detail = ("%d 个科目中 %d 个（%.0f%%）金额末两位为 00（整百），%s "
              "60%% 警戒线"
              % (len(material), hits, share * 100.0,
                 "超过" if share > ROUND_THRESHOLD else "未超过"))
    # score = 整百占比：警戒线 0.6 处前后连续
    score = min(1.0, max(0.0, share))
    return _make_checked(spec, "round_number_cluster", status, score, value,
                         detail)


def _chi2_sf_df8(x: float) -> float:
    """卡方分布 df=8 的生存函数 P(X > x)（形状参数 4 的伽马闭式解）。"""
    if x <= 0:
        return 1.0
    half = x / 2.0
    series = 1.0 + half + half ** 2 / 2.0 + half ** 3 / 6.0
    return math.exp(-half) * series


def _first_digit(value: float) -> int:
    magnitude = abs(value)
    while magnitude < 1.0:
        magnitude *= 10.0
    while magnitude >= 10.0:
        magnitude /= 10.0
    return int(magnitude)


def _benford(table: StatementTable) -> Dict[str, Any]:
    spec = SPECS["benford_first_digit"]
    values = [abs(v) for _, _, v in _cells(table) if abs(v) > 0]
    sample = len(values)
    if sample < BENFORD_MIN_SAMPLE:
        detail = ("样本量 N = %d < %d，本福特检验不适用（小样本下首位数字"
                  "分布波动很大，强行检验会大量误报）"
                  % (sample, BENFORD_MIN_SAMPLE))
        return _make_checked(spec, "benford_first_digit", CHECK_REVIEW, None,
                             "样本量 N=%d" % sample, detail,
                             reason="样本量 N = %d，不足 20 个" % sample)
    spread = max(values) / min(values)
    if spread < BENFORD_MIN_SPREAD:
        detail = ("金额最大/最小之比仅 %.1f 倍（要求 ≥ %.0f 倍），数据集中"
                  "在单一数量级，本福特定律不适用"
                  % (spread, BENFORD_MIN_SPREAD))
        return _make_checked(spec, "benford_first_digit", CHECK_REVIEW, None,
                             "数量级跨度不足", detail,
                             reason="样本集中在单一数量级")

    observed = {digit: 0 for digit in range(1, 10)}
    for value in values:
        observed[_first_digit(value)] += 1
    expected = {digit: math.log10(1.0 + 1.0 / digit) * sample
                for digit in range(1, 10)}
    chi2 = sum((observed[d] - expected[d]) ** 2 / expected[d]
               for d in range(1, 10))
    p_value = _chi2_sf_df8(chi2)
    status = CHECK_FAIL if p_value < BENFORD_ALPHA else CHECK_PASS
    # p >= 0.05 时没有任何统计证据，分数为 0；p 越小证据越强，p=0 时拉满
    score = (max(0.0, min(1.0, 1.0 - p_value / BENFORD_ALPHA))
             if p_value < BENFORD_ALPHA else 0.0)
    worst = max(range(1, 10),
                key=lambda d: abs(observed[d] / sample - expected[d] / sample))
    value = "N=%d，χ²=%.2f，p=%.3f" % (sample, chi2, p_value)
    detail = ("样本 %d 个非零金额，首位数字卡方统计量 χ² = %.2f（df=8），"
              "p = %.3f，%s 0.05；偏离最大的是首位 %d（实际 %.1f%%，本福特"
              "预期 %.1f%%）"
              % (sample, chi2, p_value,
                 "低于" if p_value < BENFORD_ALPHA else "不低于", worst,
                 observed[worst] / sample * 100.0,
                 expected[worst] / sample * 100.0))
    return _make_checked(spec, "benford_first_digit", status, score, value,
                         detail)


def _ratio_series(table: StatementTable,
                  labels: Sequence[str]) -> Dict[str, List[Tuple[str, Optional[float]]]]:
    """每期的毛利率与期间费用率（百分数，保留 1 位小数）；无法计算的期为 None。"""
    gross: List[Tuple[str, Optional[float]]] = []
    opex: List[Tuple[str, Optional[float]]] = []
    for label in labels:
        revenue = _measured(table, "revenue", label)
        cogs = _measured(table, "cogs", label)
        if revenue is not None and cogs is not None and revenue > 0:
            gross.append((label, round((revenue - cogs) / revenue * 100.0, 1)))
        else:
            gross.append((label, None))

        selling = _measured(table, "selling_expense", label)
        admin = _measured(table, "admin_expense", label)
        sga = _measured(table, "sga_expense", label)
        if revenue is not None and revenue > 0:
            if sga is not None:
                expense = sga
            elif selling is not None and admin is not None:
                expense = selling + admin
            else:
                expense = None
            opex.append((label, None if expense is None
                         else round(expense / revenue * 100.0, 1)))
        else:
            opex.append((label, None))
    return {"毛利率": gross, "期间费用率": opex}


def _longest_run(series: Sequence[Tuple[str, Optional[float]]]
                 ) -> Tuple[int, Optional[float], Optional[str], Optional[str]]:
    """最长连续相同值：返回 (长度, 值, 起始期, 结束期)。None 会打断连续。"""
    best_len, best_value = 0, None
    best_start = best_end = None
    current, run_len, run_start = None, 0, None
    for label, value in series:
        if value is None:
            current, run_len, run_start = None, 0, None
            continue
        if current is not None and value == current:
            run_len += 1
        else:
            current, run_len, run_start = value, 1, label
        if run_len > best_len:
            best_len, best_value = run_len, value
            best_start, best_end = run_start, label
    return best_len, best_value, best_start, best_end


def _ratio_perfection(table: StatementTable,
                      labels: Sequence[str]) -> Dict[str, Any]:
    spec = SPECS["ratio_perfection"]
    if len(labels) < PERFECTION_MIN_PERIODS:
        detail = ("仅有 %d 期数据（要求 ≥ %d 期），无法判断比例是否连续"
                  "一致" % (len(labels), PERFECTION_MIN_PERIODS))
        return _make_checked(spec, "ratio_perfection", CHECK_REVIEW, None,
                             "期数不足", detail,
                             reason="仅有 %d 期数据，不足 3 期" % len(labels))
    series_map = _ratio_series(table, labels)
    longest = (0, None, None, None, None)  # len, value, start, end, metric
    for metric, series in series_map.items():
        run = _longest_run(series)
        if run[0] > longest[0]:
            longest = (run[0], run[1], run[2], run[3], metric)
    run_len, run_value, start, end, metric = longest
    if run_len == 0:
        detail = "各期收入、成本、费用数据不足，毛利率与期间费用率均无法计算"
        return _make_checked(spec, "ratio_perfection", CHECK_REVIEW, None,
                             "无可算比例", detail,
                             reason="收入成本数据不足，比例无法计算")
    if run_len >= PERFECTION_RUN:
        status = CHECK_FAIL
        value = ("%s %s–%s 连续 %d 期均为 %.1f%%"
                 % (metric, start, end, run_len, run_value))
        detail = ("%s在 %s 至 %s 连续 %d 期精确到小数点后一位完全相同"
                  "（%.1f%%），超过「连续 3 期」的警戒线"
                  % (metric, start, end, run_len, run_value))
    else:
        status = CHECK_PASS
        value = "未发现连续 3 期一致的比例（最长连续 %d 期）" % run_len
        detail = ("%s最长连续 %d 期一致，未达到连续 3 期的警戒线"
                  % (metric, run_len))
    # 连续 1 期为常态 -> 0；2 期 -> 0.5；达到 3 期警戒线 -> 1.0
    score = min(1.0, max(0.0, (run_len - 1) / float(PERFECTION_RUN - 1)))
    return _make_checked(spec, "ratio_perfection", status, score, value,
                         detail)


def _margin_volatility(table: StatementTable,
                       labels: Sequence[str]) -> Dict[str, Any]:
    spec = SPECS["margin_volatility"]
    margins: List[Tuple[str, float]] = []
    for label in labels:
        revenue = _measured(table, "revenue", label)
        net = _measured(table, "net_income", label)
        if revenue is not None and net is not None and revenue > 0:
            margins.append((label, net / revenue))
    if len(margins) < VOLATILITY_MIN_PERIODS:
        detail = ("可计算净利率的期间只有 %d 期（要求 ≥ %d 期），无法判断"
                  "波动是否异常"
                  % (len(margins), VOLATILITY_MIN_PERIODS))
        return _make_checked(spec, "margin_volatility", CHECK_REVIEW, None,
                             "期数不足", detail,
                             reason="可计算净利率的期间不足 3 期")
    values = [m for _, m in margins]
    mean = sum(values) / len(values)
    if mean <= 0:
        detail = ("各期净利率均值为 %.2f%%（≤ 0），变异系数没有经济含义"
                  % (mean * 100.0))
        return _make_checked(spec, "margin_volatility", CHECK_REVIEW, None,
                             "净利率均值为负", detail,
                             reason="各期净利率均值为负，变异系数无意义")
    cv = pstdev(values) / abs(mean)
    status = CHECK_FAIL if cv < VOLATILITY_THRESHOLD else CHECK_PASS
    # 0.05 警戒线处 0.5 分，变异系数降到 0 拉满；>0.10 视为正常波动记 0
    score = max(0.0, min(1.0, 1.0 - cv / (2.0 * VOLATILITY_THRESHOLD)))
    shown = "/".join("%.2f%%" % (m * 100.0) for m in values)
    value = "各期净利率 %s，变异系数 %.3f" % (shown, cv)
    detail = ("%d 期净利率依次为 %s，均值 %.2f%%，变异系数（标准差 ÷ 均值）"
              "= %.3f，%s 0.05 警戒线"
              % (len(values), shown, mean * 100.0, cv,
                 "低于" if cv < VOLATILITY_THRESHOLD else "不低于"))
    return _make_checked(spec, "margin_volatility", status, score, value,
                         detail)


def _make_checked(spec: Dict[str, Any], check_id: str, status: str,
                  score: Optional[float], value: str, detail: str,
                  why_key: Optional[str] = None,
                  reason: str = "") -> Dict[str, Any]:
    item = _make(spec, status, score, value, detail, why_key, reason)
    item["id"] = check_id
    return item


def _summary(items: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    summary = {CHECK_PASS: 0, CHECK_FAIL: 0, CHECK_REVIEW: 0, CHECK_SKIP: 0}
    for item in items:
        summary[item["status"]] = summary.get(item["status"], 0) + 1
    return summary


def run_fabrication(table: StatementTable,
                    cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """运行 5 项编造特征检查。

    返回 {"items": [...], "total_score": 0–1, "summary": {...}}。
    total_score 只对可评估（pass/fail）的项按权重加权平均；全部 review 时
    返回 0.0 并在 "note" 中说明总分不具意义——0 分不等于「没有编造」。

    cfg 可选项：
        amount_unit — 表格 1 个数值代表多少元，默认 1.0（ingest 已归一到元）。
    """
    scale = _amount_unit(cfg)
    labels = _labels(table)
    items = [
        _integer_ratio(table, scale),
        _round_cluster(table, scale),
        _benford(table),
        _ratio_perfection(table, labels),
        _margin_volatility(table, labels),
    ]

    weighted, weight_sum = 0.0, 0.0
    for item in items:
        if item["status"] in (CHECK_PASS, CHECK_FAIL) and item["score"] is not None:
            weight = WEIGHTS[item["id"]]
            weighted += weight * item["score"]
            weight_sum += weight
    total = round(weighted / weight_sum, 4) if weight_sum > 0 else 0.0

    result: Dict[str, Any] = {
        "items": items,
        "total_score": total,
        "summary": _summary(items),
    }
    if weight_sum == 0:
        result["note"] = "全部检查项均无法评估，总分不具意义（0 不等于没有编造）"
    return result
