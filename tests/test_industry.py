# -*- coding: utf-8 -*-
"""行业先验层测试：默认不启用、三条判据命中/通过/无法判定、权重与概率。"""
import unittest

from domain.evidence import build_evidence
from domain.industry import resolve_industry, run_industry
from domain.model import StatementTable
from domain.probability import compute_probability


def make_table(rows, periods=("2025",)):
    table = StatementTable()
    from domain.model import Period
    table.periods = [Period(raw=p, year=int(p), quarter=0) for p in periods]
    for field, series in rows.items():
        for p, value in zip(periods, series):
            table.set(field, p, value)
    return table


PREPAID_HIT = {
    "revenue": [2.06e8],
    "selling_expense": [1.6e8],
    "cogs": [0.0],
    "pretax_income": [2.895e7],
    "tax_expense": [0.0],
    "total_assets": [2.477e8],
    "advance_receipts": [0.0],
    "long_term_deferred": [1.49e8],
    "selling_expense": [1.6e8],
    "ocf": [1.24e7],
    "net_income": [2.895e7],
    "cash": [7.37e6],
    "current_assets": [7.39e6],
    "current_liabilities": [1.4e7],
}


class TestResolveIndustry(unittest.TestCase):
    def test_aliases(self):
        for name in ("健身房", "健身", "健身服务", "瑜伽", "美容", "教培",
                     "prepaid", "fitness", "gym", "会员制", "预付费"):
            self.assertEqual(resolve_industry(name), "prepaid", name)

    def test_unknown_is_disabled(self):
        for name in (None, "", "建材生产", "工程施工", "软件", "unknown"):
            self.assertIsNone(resolve_industry(name), name)


class TestPrepaidRules(unittest.TestCase):
    def test_all_three_hit(self):
        result = run_industry(make_table(PREPAID_HIT), "健身房")
        self.assertEqual(result["industry"], "prepaid")
        self.assertEqual(len(result["hits"]), 5)
        ids = {h["id"] for h in result["hits"]}
        self.assertEqual(ids, {"industry_prepaid_zero",
                               "industry_tax_near_zero",
                               "industry_ocf_below_ni",
                               "industry_cogs_blank_high_sga",
                               "industry_deferred_heavy"})
        for hit in result["hits"]:
            self.assertEqual(hit["strength"], "strong")
            self.assertEqual(hit["source"], "industry")
            self.assertTrue(hit["counterfactual"])
            self.assertTrue(hit["verify_what"])

    def test_disabled_by_default(self):
        result = run_industry(make_table(PREPAID_HIT), None)
        self.assertEqual(result["hits"], [])
        self.assertIsNone(result["industry"])

    def test_other_industry_not_affected(self):
        result = run_industry(make_table(PREPAID_HIT), "建材生产")
        self.assertEqual(result["hits"], [])

    def test_normal_membership_business_passes(self):
        rows = dict(PREPAID_HIT)
        rows["advance_receipts"] = [5.0e7]     # 会员卡预收充足
        rows["tax_expense"] = [6.0e6]          # 税负 20%
        rows["long_term_deferred"] = [1.0e7]   # 占总资产 4%
        rows["cogs"] = [8.0e7]                 # 成本归位
        rows["ocf"] = [4.0e7]                  # 现金流好于利润
        result = run_industry(make_table(rows), "健身房")
        self.assertEqual(result["hits"], [])
        self.assertEqual(len(result["passed"]), 5)

    def test_missing_fields_are_review_not_pass(self):
        rows = {k: v for k, v in PREPAID_HIT.items()
                if k not in ("advance_receipts", "long_term_deferred")}
        result = run_industry(make_table(rows), "健身房")
        # 预收与长摊缺科目 → 无法判定；税负数据仍在，仍应命中
        self.assertEqual({h["id"] for h in result["hits"]},
                         {"industry_tax_near_zero",
                          "industry_ocf_below_ni",
                          "industry_cogs_blank_high_sga"})
        self.assertEqual({r["id"] for r in result["reviewed"]},
                         {"industry_prepaid_zero", "industry_deferred_heavy"})

    def test_small_revenue_does_not_trigger_prepaid_zero(self):
        rows = dict(PREPAID_HIT)
        rows["revenue"] = [5.0e6]   # 低于 1000 万阈值
        result = run_industry(make_table(rows), "健身房")
        self.assertNotIn("industry_prepaid_zero",
                         {h["id"] for h in result["hits"]})


class TestIndustryProbability(unittest.TestCase):
    def test_industry_weight_fourteen(self):
        evidence = {
            "verdict": "attention", "data_level": {"level": "L1"},
            "reasons": [{"strength": "strong", "source": "industry"}] * 3
                       + [{"strength": "strong"}] * 2,
            "passed": [1] * 10, "reviewed": [],
        }
        result = compute_probability(evidence)
        breakdown = result["score_breakdown"]
        self.assertEqual(breakdown["industry_points"], 30)
        self.assertEqual(breakdown["strong_points"], 30)
        # 8 + 30 + 30 = 68：三条行业线索叠加两条通用强线索进入高度可疑
        self.assertEqual(result["concern_probability"], 68)
        self.assertEqual(result["level"], "高度可疑")

    def test_no_industry_keeps_old_math(self):
        evidence = {
            "verdict": "attention", "data_level": {"level": "L1"},
            "reasons": [{"strength": "strong"}] * 2,
            "passed": [1] * 10, "reviewed": [],
        }
        result = compute_probability(evidence)
        self.assertEqual(result["score_breakdown"]["industry_points"], 0)
        self.assertEqual(result["concern_probability"], 40)

    def test_evidence_pipeline_carries_industry(self):
        evidence = build_evidence(make_table(PREPAID_HIT), None,
                                  industry="健身房")
        self.assertEqual(evidence["industry"]["id"], "prepaid")
        # 样本含弱线索且缺数据率高（×0.9），概率低于纯行业计分；
        # 关键是三条行业线索全部进入证据链并按 14 分/条计分。
        self.assertEqual(evidence["probability"]["score_breakdown"]["industry_points"], 50)
        self.assertGreaterEqual(evidence["probability"]["concern_probability"], 55)
        self.assertGreaterEqual(sum(1 for r in evidence["reasons"]
                                    if r.get("source") == "industry"), 3)

    def test_evidence_without_industry_unchanged(self):
        evidence = build_evidence(make_table(PREPAID_HIT), None)
        self.assertIsNone(evidence["industry"]["id"])
        self.assertEqual(evidence["probability"]["score_breakdown"]["industry_points"], 0)


if __name__ == "__main__":
    unittest.main()
