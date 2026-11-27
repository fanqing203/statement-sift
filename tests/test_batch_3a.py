# -*- coding: utf-8 -*-
"""第 3A 批验收：ratio/DuPont 口径一致、平均余额置信度、平盘归因、
期间相邻性与 CAGR、利息保障、周转率 note。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain import ratios as ratios_module
from domain.clean import build_table
from domain.dupont import decompose
from domain.ratios import compute_ratios
from domain.trends import cagr, growth_series

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def ratio_value(ratios, key, period):
    return next(r for r in ratios if r.key == key and r.period == period)


def dupont_period(result, period):
    return next(p for p in result["periods"] if p["period"] == period)


TWO_YEARS = ("科目,2023,2024\n营业收入,1000,1100\n归母净利润,100,121\n"
             "资产总计,1000,1210\n股东权益合计,500,605\n")


class TestRatioDupontConsistency(unittest.TestCase):
    """P2-1：同一期间 ratio ROE 与 DuPont ROE 必须同值同置信度。"""

    def test_identical_when_averages_disabled(self):
        table, _ = build_table(TWO_YEARS)
        config = {"avg_balances": False}
        ratios = compute_ratios(table, config)
        result = decompose(table, config)
        for period in ("2023", "2024"):
            ratio = ratio_value(ratios, "roe", period)
            dupont = dupont_period(result, period)
            self.assertEqual(ratio.value, dupont["three_roe"], period)
            self.assertEqual(ratio.status, dupont["status"], period)

    def test_same_status_with_default_config(self):
        content = (FIXTURES / "manufacturer-3yr.csv").read_text(encoding="utf-8")
        table, _ = build_table(content)
        ratios = compute_ratios(table)
        result = decompose(table)
        for label in table.period_labels:
            ratio = ratio_value(ratios, "roe", label)
            dupont = dupont_period(result, label)
            self.assertEqual(ratio.status, dupont["status"], label)

    def test_dead_status_helper_removed(self):
        self.assertFalse(hasattr(ratios_module, "_status_for"))


class TestAveragePriorConfidence(unittest.TestCase):
    """P2-2：平均余额的上一期是 imputed 时，DuPont 降级为 estimated。"""

    def test_imputed_prior_equity_downgrades(self):
        content = ("科目,2022,2023\n营业收入,1000,1000\n净利润,100,110\n"
                   "资产总计,2000,2000\n负债合计,800,700\n"
                   "股东权益合计,1200,\n")
        table, _ = build_table(content)
        self.assertEqual(table.cell_status("equity", "2023"), "imputed")
        # 2023 的平均权益 = (1200 + 1300补全值)/2
        period = dupont_period(decompose(table), "2023")
        self.assertEqual(period["status"], "estimated")

    def test_imputed_pretax_downgrades(self):
        content = ("科目,2024\n营业收入,1000\n营业利润,200\n归母净利润,120\n"
                   "所得税费用,40\n资产总计,1000\n股东权益合计,600\n")
        table, _ = build_table(content)
        self.assertEqual(table.cell_status("pretax_income", "2024"), "imputed")
        period = dupont_period(decompose(table), "2024")
        self.assertEqual(period["status"], "estimated")


class TestFlatRoeAttribution(unittest.TestCase):
    """P2-3：ROE 几乎不变时不再输出巨大的抵消贡献。"""

    def test_flat_roe_has_no_rows(self):
        # 净利率 +10%、周转率 -9.09%，ROE 恰好持平
        table, _ = build_table(TWO_YEARS)
        result = decompose(table, {"avg_balances": False})
        self.assertEqual(len(result["attributions"]), 1)
        attribution = result["attributions"][0]
        self.assertIsNone(attribution["rows"])
        self.assertIn("ROE essentially flat", attribution["note"])


class TestAdjacentPeriods(unittest.TestCase):
    """P2-4：FY 与同年季度不相邻，环比与 CAGR 均不得把它们当连续期。"""

    def test_q4_to_fy_pair_skipped(self):
        table, _ = build_table("科目,2023Q4,2023\n营业收入,300,900\n")
        self.assertEqual(table.period_labels, ["2023Q4", "2023"])
        self.assertEqual(growth_series(table, "revenue"), [])
        self.assertIsNone(cagr(table, "revenue")["cagr_pct"])

    def test_adjacent_fy_pairs_kept(self):
        table, _ = build_table("科目,2021,2022,2023\n营业收入,100,110,121\n")
        growth = growth_series(table, "revenue")
        self.assertEqual([(g["from"], g["to"]) for g in growth],
                         [("2021", "2022"), ("2022", "2023")])

    def test_same_quarter_next_year_is_adjacent(self):
        table, _ = build_table("科目,2023Q1,2024Q1\n营业收入,100,110\n")
        self.assertEqual(len(growth_series(table, "revenue")), 1)


class TestCagrRealYears(unittest.TestCase):
    """P2-5：CAGR 使用真实时间跨度，不再用 max(1, 年份差) 硬凑。"""

    def test_intra_year_quarters_annualized(self):
        table, _ = build_table("科目,2023Q1,2023Q4\n营业收入,100,121\n")
        result = cagr(table, "revenue")
        self.assertAlmostEqual(result["cagr_pct"], 28.9378706, places=6)
        self.assertAlmostEqual(result["intervals"], 0.75, places=12)

    def test_fy_to_fy_is_one_year(self):
        table, _ = build_table("科目,2023,2024\n营业收入,100,121\n")
        result = cagr(table, "revenue")
        self.assertAlmostEqual(result["intervals"], 1.0, places=12)

    def test_mixed_granularity_returns_none(self):
        table, _ = build_table("科目,2023,2024Q2\n营业收入,100,121\n")
        result = cagr(table, "revenue")
        self.assertIsNone(result["cagr_pct"])
        self.assertIn("mix annual and quarterly", result["note"])


class TestInterestCoverage(unittest.TestCase):
    """P3-1：财务费用为净利息收入时不报负覆盖倍数。"""

    def test_net_interest_income_not_meaningful(self):
        content = ("科目,2023,2024\n营业收入,1000,1100\n营业利润,200,200\n"
                   "财务费用,-30,-30\n归母净利润,120,130\n"
                   "资产总计,1000,1100\n股东权益合计,600,650\n")
        table, _ = build_table(content)
        coverage = ratio_value(compute_ratios(table), "interest_coverage", "2024")
        self.assertIsNone(coverage.value)
        self.assertIn("net interest income", coverage.note)
        self.assertEqual(coverage.inputs["interest_source"], "finance_expense")

    def test_zero_interest_expense_does_not_fall_back(self):
        content = ("科目,2024\n营业收入,1000\n营业利润,200\n"
                   "利息费用,0\n财务费用,-30\n")
        table, _ = build_table(content)
        coverage = ratio_value(compute_ratios(table), "interest_coverage", "2024")
        self.assertIsNone(coverage.value)
        self.assertEqual(coverage.inputs["interest_source"], "interest_expense")


class TestTurnoverNotes(unittest.TestCase):
    """P3-2：平均余额回退到期末时，周转率/DSO/DIO 必须写 note。"""

    def test_period_end_fallback_note(self):
        content = ("科目,2023,2024\n营业收入,1000,1100\n营业成本,700,726\n"
                   "存货,,120\n资产总计,1000,1100\n")
        table, _ = build_table(content)
        ratios = compute_ratios(table)
        for key in ("inventory_turnover", "inventory_days"):
            ratio = ratio_value(ratios, key, "2024")
            self.assertIn("period-end balance", ratio.note, key)

    def test_average_balance_note(self):
        content = ("科目,2023,2024\n营业收入,1000,1100\n营业成本,700,726\n"
                   "存货,100,120\n资产总计,1000,1100\n")
        table, _ = build_table(content)
        ratio = ratio_value(compute_ratios(table), "inventory_turnover", "2024")
        self.assertIn("average balance", ratio.note)


if __name__ == "__main__":
    unittest.main()
