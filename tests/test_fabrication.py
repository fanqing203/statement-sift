# -*- coding: utf-8 -*-
"""编造特征测试：整数化正常/异常、整百集中、本福特小样本 review、
比例完美、净利率波动、总分与三态汇总。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.fabrication import (CHECK_FAIL, CHECK_PASS, CHECK_REVIEW,
                                FABRICATION_IDS, run_fabrication)
from domain.model import Period, StatementTable


def make_table(rows, labels=None, statuses=None):
    table = StatementTable()
    labels = labels or sorted({p for per in rows.values() for p in per})
    table.periods = [Period(raw=label, year=int(label[:4]), quarter=0)
                     for label in labels]
    for field, by_period in rows.items():
        for period, value in by_period.items():
            status = (statuses or {}).get(field, {}).get(period, "measured")
            table.set(field, period, value, status)
    return table


def one_period(values):
    return {field: {"2023": value} for field, value in values.items()}


def by_id(result, check_id):
    for item in result["items"]:
        if item["id"] == check_id:
            return item
    raise AssertionError("%s not found" % check_id)


NORMAL_VALUES = {
    "revenue": 123457.0, "cogs": 78913.0, "gross_profit": 44544.0,
    "selling_expense": 11111.0, "admin_expense": 9876.0,
    "finance_expense": 1234.0, "operating_profit": 23457.0,
    "pretax_income": 15432.0, "tax_expense": 3858.0,
    "net_income": 12345.0, "cash": 54321.0, "receivables": 45678.0,
    "inventory": 34567.0, "current_assets": 98765.0, "ppe": 87654.0,
    "total_assets": 234567.0, "short_term_debt": 22222.0,
    "current_liabilities": 65432.0, "long_term_debt": 33333.0,
    "total_liabilities": 123456.0, "equity": 111111.0, "ocf": 13579.0,
}

ROUND_VALUES = {
    "revenue": 1000000.0, "cogs": 600000.0, "gross_profit": 400000.0,
    "selling_expense": 50000.0, "admin_expense": 80000.0,
    "finance_expense": 10000.0, "operating_profit": 260000.0,
    "pretax_income": 250000.0, "tax_expense": 62000.0,
    "net_income": 188000.0, "cash": 100000.0, "receivables": 200000.0,
    "inventory": 150000.0, "current_assets": 500000.0, "ppe": 300000.0,
    "total_assets": 800000.0, "short_term_debt": 100000.0,
    "current_liabilities": 200000.0, "long_term_debt": 50000.0,
    "total_liabilities": 300000.0, "equity": 500000.0, "ocf": 180000.0,
}


class TestIntegerRatio(unittest.TestCase):
    def test_normal_amounts_pass(self):
        result = run_fabrication(make_table(one_period(NORMAL_VALUES)))
        item = by_id(result, "integer_ratio")
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertEqual(item["value"], "0/19 个科目为整万")
        self.assertEqual(item["score"], 0.0)

    def test_round_amounts_fail(self):
        result = run_fabrication(make_table(one_period(ROUND_VALUES)))
        item = by_id(result, "integer_ratio")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertTrue(item["value"].endswith("/22 个科目为整万"))
        self.assertGreater(item["score"], 0.9)
        self.assertIn("整万", item["why_suspicious"])

    def test_small_sample_is_review(self):
        values = {"revenue": 123457.0, "cogs": 78913.0,
                  "net_income": 12345.0}
        result = run_fabrication(make_table(one_period(values)))
        item = by_id(result, "integer_ratio")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("样本不足", item["detail"])


class TestRoundCluster(unittest.TestCase):
    def test_seventy_percent_ending_00_fails(self):
        values = {
            "revenue": 12300.0, "cogs": 45600.0, "gross_profit": 78900.0,
            "selling_expense": 23400.0, "admin_expense": 56700.0,
            "finance_expense": 89000.0, "net_income": 11100.0,
            "receivables": 12345.0, "inventory": 67891.0,
            "total_assets": 23457.0,
        }
        result = run_fabrication(make_table(one_period(values)))
        item = by_id(result, "round_number_cluster")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertEqual(item["value"], "7/10 个科目末两位为 00")
        # 同表里没有整万科目，整数化不应误报
        self.assertEqual(by_id(result, "integer_ratio")["status"],
                         CHECK_PASS)


class TestBenford(unittest.TestCase):
    def test_small_sample_returns_review(self):
        values = {"field%d" % i: {"2023": 1000.0 + i * 137}
                  for i in range(10)}
        result = run_fabrication(make_table(values))
        item = by_id(result, "benford_first_digit")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("N = 10", item["detail"])
        self.assertIn("20", item["detail"])
        self.assertIn("本福特", item["detail"])

    def test_narrow_magnitude_range_returns_review(self):
        # 样本量够 20 个，但全部集中在同一数量级，本福特不适用
        values = {"field%d" % i: {"2023": 900000.0 + i * 1000}
                  for i in range(25)}
        result = run_fabrication(make_table(values))
        item = by_id(result, "benford_first_digit")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("数量级", item["detail"])

    def test_large_spread_sample_is_evaluated(self):
        result = run_fabrication(make_table(one_period(NORMAL_VALUES)))
        item = by_id(result, "benford_first_digit")
        self.assertIn(item["status"], (CHECK_PASS, CHECK_FAIL))
        self.assertIsNotNone(item["score"])
        self.assertIn("χ²", item["value"])


class TestRatioPerfectonAndVolatility(unittest.TestCase):
    def test_three_identical_margins_fail(self):
        rows = {
            "revenue": {"2021": 1000000.0, "2022": 1000000.0,
                        "2023": 1000000.0},
            "cogs": {"2021": 700000.0, "2022": 700000.0, "2023": 700000.0},
            "selling_expense": {"2021": 50000.0, "2022": 50000.0,
                                "2023": 50000.0},
            "admin_expense": {"2021": 50000.0, "2022": 50000.0,
                              "2023": 50000.0},
            "net_income": {"2021": 80000.0, "2022": 80000.0,
                           "2023": 80000.0},
        }
        result = run_fabrication(make_table(rows))
        item = by_id(result, "ratio_perfection")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertIn("毛利率", item["value"])
        self.assertIn("连续 3 期", item["value"])
        self.assertEqual(item["score"], 1.0)

    def test_fewer_than_three_periods_is_review(self):
        rows = {"revenue": {"2022": 1000000.0, "2023": 1100000.0},
                "cogs": {"2022": 700000.0, "2023": 800000.0}}
        result = run_fabrication(make_table(rows))
        self.assertEqual(by_id(result, "ratio_perfection")["status"],
                         CHECK_REVIEW)

    def test_volatile_margin_passes(self):
        rows = {
            "revenue": {"2020": 1000000.0, "2021": 1000000.0,
                        "2022": 1000000.0, "2023": 1000000.0},
            "net_income": {"2020": 80000.0, "2021": 95000.0,
                           "2022": 70000.0, "2023": 120000.0},
        }
        result = run_fabrication(make_table(rows))
        item = by_id(result, "margin_volatility")
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertTrue(item["value"].startswith("各期净利率"))

    def test_flat_margin_fails(self):
        rows = {
            "revenue": {"2020": 1000000.0, "2021": 1000000.0,
                        "2022": 1000000.0, "2023": 1000000.0},
            "net_income": {"2020": 80000.0, "2021": 80200.0,
                           "2022": 79900.0, "2023": 80100.0},
        }
        result = run_fabrication(make_table(rows))
        item = by_id(result, "margin_volatility")
        self.assertEqual(item["status"], CHECK_FAIL)
        self.assertGreater(item["score"], 0.9)  # 变异系数趋近 0 -> 可疑度拉满


class TestScoresAndNarratives(unittest.TestCase):
    def test_total_score_is_bounded_and_summary_covers_all_items(self):
        result = run_fabrication(make_table(one_period(ROUND_VALUES)))
        self.assertGreaterEqual(result["total_score"], 0.0)
        self.assertLessEqual(result["total_score"], 1.0)
        self.assertEqual([item["id"] for item in result["items"]],
                         list(FABRICATION_IDS))
        self.assertEqual(sum(result["summary"].values()), 5)
        for item in result["items"]:
            self.assertIn(item["status"],
                          (CHECK_PASS, CHECK_FAIL, CHECK_REVIEW))
            self.assertTrue(item["why_suspicious"], item["id"])
            self.assertTrue(item["alternative"], item["id"])
            self.assertGreater(len(item["why_suspicious"]), 30, item["id"])
            self.assertGreater(len(item["how_to_verify"]), 20, item["id"])
            self.assertGreaterEqual(len(item["verify_what"]), 3, item["id"])

    def test_imputed_net_income_excluded_from_volatility(self):
        rows = {
            "revenue": {"2020": 1000000.0, "2021": 1000000.0,
                        "2022": 1000000.0, "2023": 1000000.0},
            "net_income": {"2020": 80000.0, "2021": 85000.0,
                           "2022": 79000.0, "2023": 150000.0},
        }
        statuses = {"net_income": {period: "imputed"
                                   for period in ("2020", "2021",
                                                  "2022", "2023")}}
        result = run_fabrication(make_table(rows, statuses=statuses))
        item = by_id(result, "margin_volatility")
        self.assertEqual(item["status"], CHECK_REVIEW)
        self.assertIn("可计算净利率的期间只有 0 期", item["detail"])

    def test_empty_table_is_all_review_and_score_not_meaningful(self):
        result = run_fabrication(StatementTable())
        self.assertEqual(result["summary"][CHECK_REVIEW], 5)
        self.assertEqual(result["summary"][CHECK_PASS], 0)
        self.assertEqual(result["total_score"], 0.0)
        self.assertIn("note", result)

    def test_imputed_cells_are_excluded_from_statistics(self):
        # 5 个 measured 的非整万科目 + 大量 imputed 的整万科目；
        # 补全值不应被当成「报出来的整万」。
        rows = one_period({
            "revenue": 123457.0, "cogs": 78913.0, "net_income": 12345.0,
            "receivables": 45678.0, "inventory": 34567.0,
        })
        for index in range(10):
            rows["field%d" % index] = {"2023": 100000.0}
        statuses = {"field%d" % index: {"2023": "imputed"}
                    for index in range(10)}
        result = run_fabrication(make_table(rows, statuses=statuses))
        item = by_id(result, "integer_ratio")
        self.assertEqual(item["status"], CHECK_PASS)
        self.assertEqual(item["value"], "0/5 个科目为整万")


if __name__ == "__main__":
    unittest.main()
