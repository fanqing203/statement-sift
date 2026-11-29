# -*- coding: utf-8 -*-
"""税收规则模块测试：数据加载、身份推导、核查提示、不计入概率。"""
import os
import unittest

from domain.model import merged_config
from domain.clean import build_table
from domain.probability import compute_probability
from domain.tax_rules import (get_rules, industry_vat_rate, expected_cit_rate,
                              check_tax_consistency, format_tax_section,
                              reset_cache)


def sheet(revenue=2.06e8, pretax=2.9e7, tax=0.0):
    return ("项目,2025\n营业收入,%s\n利润总额,%s\n所得税费用,%s\n"
            % (revenue, pretax, tax))


class TestTaxRules(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("STATEMENT_SIFT_TAX_RULES", None)
        reset_cache()

    def test_rules_loaded_with_basis(self):
        rules = get_rules()
        self.assertTrue(rules.get("basis"))
        self.assertIn("vat", rules)
        self.assertIn("cit", rules)
        self.assertTrue(rules.get("usage_boundary"))

    def test_industry_vat_rate(self):
        self.assertEqual(industry_vat_rate("建材")["rate"], 0.13)
        self.assertEqual(industry_vat_rate("健身")["rate"], 0.06)
        self.assertIsNone(industry_vat_rate(""))
        self.assertIsNone(industry_vat_rate("完全未知行业xyz"))

    def test_small_low_profit_rate(self):
        r = expected_cit_rate(2e6, employees=100, assets=1e7)
        self.assertEqual(r["rate"], 0.05)
        self.assertTrue(r["small_low_profit_eligible"])

    def test_large_profit_uses_standard_rate(self):
        r = expected_cit_rate(3e7, employees=100, assets=1e7)
        self.assertEqual(r["rate"], 0.25)
        self.assertFalse(r["small_low_profit_eligible"])

    def test_high_tech_rate(self):
        r = expected_cit_rate(3e7, high_tech=True)
        self.assertEqual(r["rate"], 0.15)

    def test_scale_mismatch_hint(self):
        table, _ = build_table(sheet(), "auto", None, merged_config(None))
        r = check_tax_consistency(table, "健身")
        hints = " ".join(r["hints"])
        self.assertIn("超过小规模纳税人标准", hints)
        self.assertIn("实际税负", hints)
        self.assertIn("6%", hints)

    def test_no_tax_hint_for_small_revenue(self):
        table, _ = build_table(sheet(revenue=3e6, pretax=1e6, tax=5e4),
                               "auto", None, merged_config(None))
        r = check_tax_consistency(table)
        self.assertFalse(any("原则上应登记为一般纳税人" in h for h in r["hints"]))

    def test_tax_section_markdown(self):
        table, _ = build_table(sheet(), "auto", None, merged_config(None))
        text = "\n".join(format_tax_section(check_tax_consistency(table, "健身")))
        self.assertIn("税收规则适用性提示", text)
        self.assertIn("企业所得税标尺", text)
        self.assertIn("核查项", text)

    def test_tax_rules_do_not_change_probability(self):
        # 税收提示是独立章节，概率只由证据链计算，不受税收规则存在与否影响。
        ev = {"verdict": "pass", "data_level": {"level": "L1"},
              "reasons": [], "passed": [1] * 10, "reviewed": []}
        before = compute_probability(ev)["concern_probability"]
        table, _ = build_table(sheet(), "auto", None, merged_config(None))
        check_tax_consistency(table, "健身")
        after = compute_probability(ev)["concern_probability"]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
