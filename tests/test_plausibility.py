# -*- coding: utf-8 -*-
"""单期合理性测试：pass/fail/review 三态、缺失数据不判结论、四段文案完整、
季度数据年化、恒等式补全降级为 review。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.model import Period, StatementTable
from domain.plausibility import (CHECK_FAIL, CHECK_PASS, CHECK_REVIEW,
                                 CHECK_SKIP, IMPUTED_NOTE, PLAUSIBILITY_IDS,
                                 run_plausibility)


def make_table(rows, statuses=None, periods=None):
    table = StatementTable()
    labels = periods or sorted({p for per in rows.values() for p in per})
    table.periods = [Period(raw=label, year=int(label[:4]), quarter=0)
                     for label in labels]
    for field, by_period in rows.items():
        for period, value in by_period.items():
            status = (statuses or {}).get(field, {}).get(period, "measured")
            table.set(field, period, value, status)
    return table


def base_rows():
    """一期完全合理的数据：8 项全部应 pass。"""
    return {
        "revenue": {"2023": 1000000.0},
        "cogs": {"2023": 650000.0},
        "receivables": {"2023": 200000.0},
        "inventory": {"2023": 300000.0},
        "total_assets": {"2023": 1500000.0},
        "finance_expense": {"2023": 8000.0},
        "short_term_debt": {"2023": 150000.0},
        "long_term_debt": {"2023": 50000.0},
        "pretax_income": {"2023": 180000.0},
        "tax_expense": {"2023": 45000.0},
        "net_income": {"2023": 135000.0},
        "selling_expense": {"2023": 50000.0},
        "admin_expense": {"2023": 80000.0},
        "ocf": {"2023": 120000.0},
    }


def by_id(result, check_id):
    for item in result["items"]:
        if item["id"] == check_id:
            return item
    raise AssertionError("%s not found" % check_id)


class TestStates(unittest.TestCase):
    def test_all_plausible_table_passes(self):
        result = run_plausibility(make_table(base_rows()))
        self.assertEqual(len(result["items"]), 8)
        self.assertEqual(result["summary"][CHECK_PASS], 8)
        self.assertEqual(result["summary"][CHECK_FAIL], 0)
        self.assertEqual(result["summary"][CHECK_REVIEW], 0)
        for item in result["items"]:
            self.assertEqual(item["status"], CHECK_PASS, item["id"])
            self.assertEqual(item["period"], "2023")

    def test_receivables_exceeding_revenue_fails(self):
        rows = base_rows()
        rows["receivables"]["2023"] = 1200000.0
        result = run_plausibility(make_table(rows))
        item = by_id(result, "receivables_vs_revenue")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertAlmostEqual(item["value"], 1.2)
        self.assertEqual(item["benchmark"], "[0, 1]")
        self.assertIn("1.20", item["detail"])

    def test_missing_field_is_review_not_pass_or_fail(self):
        rows = base_rows()
        del rows["inventory"]
        result = run_plausibility(make_table(rows))
        item = by_id(result, "inventory_vs_cogs")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIsNone(item["value"])
        self.assertIn("缺 存货 字段", item["detail"])
        self.assertTrue(any("存货明细表" in entry
                            for entry in item["verify_what"]))

    def test_zero_denominator_is_review(self):
        rows = base_rows()
        rows["revenue"]["2023"] = 0.0
        result = run_plausibility(make_table(rows))
        for check_id in ("receivables_vs_revenue", "gross_margin_range",
                         "operating_expense_ratio", "asset_turnover_range"):
            item = by_id(result, check_id)
            self.assertEqual(item["status"], CHECK_REVIEW, check_id)
        self.assertIn("≤0", by_id(result, "receivables_vs_revenue")["detail"])

    def test_negative_net_income_is_review_for_ocf_ratio(self):
        rows = base_rows()
        rows["net_income"]["2023"] = -50000.0
        result = run_plausibility(make_table(rows))
        item = by_id(result, "ocf_to_ni")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("净利润为", item["detail"])

    def test_no_debt_and_no_finance_expense_is_skip(self):
        rows = base_rows()
        rows["finance_expense"]["2023"] = 0.0
        rows["short_term_debt"]["2023"] = 0.0
        rows["long_term_debt"]["2023"] = 0.0
        result = run_plausibility(make_table(rows))
        item = by_id(result, "implied_interest_rate")
        self.assertEqual(item["status"], CHECK_SKIP)

    def test_one_missing_debt_leg_is_review(self):
        rows = base_rows()
        del rows["long_term_debt"]
        result = run_plausibility(make_table(rows))
        item = by_id(result, "implied_interest_rate")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("缺 长期借款 字段", item["detail"])

    def test_finance_expense_without_debt_fails(self):
        rows = base_rows()
        rows["short_term_debt"]["2023"] = 0.0
        rows["long_term_debt"]["2023"] = 0.0
        result = run_plausibility(make_table(rows))
        item = by_id(result, "implied_interest_rate")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertIn("表内无任何有息负债", item["detail"])
        self.assertIn("表外负债", item["why_suspicious"])

    def test_imputed_input_downgrades_to_review(self):
        rows = base_rows()
        statuses = {"finance_expense": {"2023": "imputed"}}
        result = run_plausibility(make_table(rows, statuses))
        item = by_id(result, "implied_interest_rate")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertTrue(item["imputed_involved"])
        self.assertIn(IMPUTED_NOTE, item["detail"])

    def test_imputed_sga_falls_back_to_measured_components(self):
        # clean.py 会用 销售+管理 求和补全 sga；两个分项是实测值时，
        # 应使用分项而不是把整项降级为 review。
        rows = base_rows()
        rows["sga_expense"] = {"2023": 130000.0}
        statuses = {"sga_expense": {"2023": "imputed"}}
        result = run_plausibility(make_table(rows, statuses))
        item = by_id(result, "operating_expense_ratio")
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertFalse(item["imputed_involved"])
        self.assertIn("销售费用", item["detail"])

    def test_empty_table_yields_eight_reviews(self):
        result = run_plausibility(StatementTable())
        self.assertEqual(len(result["items"]), 8)
        self.assertEqual(result["summary"][CHECK_REVIEW], 8)
        self.assertEqual(result["summary"][CHECK_PASS], 0)
        self.assertEqual(result["summary"][CHECK_FAIL], 0)


class TestNarratives(unittest.TestCase):
    def test_all_items_have_actionable_four_part_copy(self):
        result = run_plausibility(make_table(base_rows()))
        for item in result["items"]:
            self.assertTrue(item["why_suspicious"], item["id"])
            self.assertTrue(item["alternative"], item["id"])
            self.assertGreater(len(item["why_suspicious"]), 30, item["id"])
            self.assertGreater(len(item["how_to_verify"]), 20, item["id"])
            self.assertGreaterEqual(len(item["verify_what"]), 3, item["id"])

    def test_review_copy_explains_why_missing_data_matters(self):
        rows = base_rows()
        del rows["receivables"]
        result = run_plausibility(make_table(rows))
        item = by_id(result, "receivables_vs_revenue")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("无法评估", item["why_suspicious"])
        self.assertIn("收入虚增", item["why_suspicious"])
        self.assertTrue(any("应收账款明细账" in entry
                            for entry in item["verify_what"]))

    def test_fail_copy_gives_concrete_actions(self):
        rows = base_rows()
        rows["inventory"]["2023"] = 4000000.0  # 6.15 倍营业成本
        result = run_plausibility(make_table(rows))
        item = by_id(result, "inventory_vs_cogs")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertTrue(any("存货明细表" in entry
                            for entry in item["verify_what"]))
        self.assertIn("现场抽盘", item["how_to_verify"])
        self.assertIn("滞销", item["why_suspicious"] + item["alternative"])

    def test_ids_and_benchmarks_match_spec(self):
        result = run_plausibility(make_table(base_rows()))
        self.assertEqual([item["id"] for item in result["items"]],
                         list(PLAUSIBILITY_IDS))
        expected = {
            "receivables_vs_revenue": "[0, 1]",
            "inventory_vs_cogs": "[0, 3]",
            "implied_interest_rate": "[0.5%, 30%]",
            "tax_burden": "[0, 35%]",
            "gross_margin_range": "[-50%, 90%]",
            "operating_expense_ratio": "[0, 50%]",
            "ocf_to_ni": "[0.3, 3]",
            "asset_turnover_range": "[0.05, 10]",
        }
        for item in result["items"]:
            self.assertEqual(item["benchmark"], expected[item["id"]])
            self.assertIn(item["status"],
                          (CHECK_PASS, CHECK_FAIL, CHECK_REVIEW, CHECK_SKIP))


class TestQuarterlyAnnualization(unittest.TestCase):
    def test_quarterly_revenue_is_annualized(self):
        table = StatementTable()
        table.periods = [Period(raw="2024Q1", year=2024, quarter=1)]
        table.set("revenue", "2024Q1", 250000.0)
        table.set("receivables", "2024Q1", 300000.0)
        result = run_plausibility(table)
        item = by_id(result, "receivables_vs_revenue")
        # 不年化会得到 1.2（fail）；年化后 300k / 1M = 0.3（pass）
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertAlmostEqual(item["value"], 0.3)
        self.assertIn("已年化", item["detail"])

    def test_half_year_revenue_is_annualized_twice(self):
        table = StatementTable()
        table.periods = [Period(raw="2023H1", year=2023, quarter=2,
                                label="2023H1")]
        table.set("revenue", "2023H1", 500000.0)
        table.set("total_assets", "2023H1", 1000000.0)
        result = run_plausibility(table)
        item = by_id(result, "asset_turnover_range")
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertAlmostEqual(item["value"], 1.0)


if __name__ == "__main__":
    unittest.main()
