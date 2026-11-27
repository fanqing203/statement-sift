# -*- coding: utf-8 -*-
"""Ratio + DuPont tests with hand-computed numbers on the manufacturer
fixture (all lines grow 10%/yr, so ratios are stable and checkable)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.dupont import decompose
from domain.ratios import by_family, compute_ratios

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def ratio_value(ratios, key, period):
    for r in ratios:
        if r.key == key and r.period == period:
            return r
    return None


class TestHandComputedRatios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        content = (FIXTURES / "manufacturer-3yr.csv").read_text(encoding="utf-8")
        cls.table, _ = build_table(content)
        cls.ratios = compute_ratios(cls.table)

    def test_gross_margin(self):
        # (110000-66000)/110000 = 0.4 exactly
        r = ratio_value(self.ratios, "gross_margin", "2023")
        self.assertAlmostEqual(r.value, 0.4, places=10)

    def test_net_margin(self):
        # 21560/110000 = 0.196
        r = ratio_value(self.ratios, "net_margin", "2023")
        self.assertAlmostEqual(r.value, 0.196, places=10)

    def test_roe_average_equity(self):
        # 21560 / avg(80000, 88000) = 21560/84000
        r = ratio_value(self.ratios, "roe", "2023")
        self.assertAlmostEqual(r.value, 21560.0 / 84000.0, places=10)
        self.assertEqual(r.status, "estimated")  # averaged balance

    def test_roe_first_period_endpoint(self):
        # first period has no prior: uses period-end equity 80000
        r = ratio_value(self.ratios, "roe", "2022")
        self.assertAlmostEqual(r.value, 19600.0 / 80000.0, places=10)

    def test_current_ratio(self):
        r = ratio_value(self.ratios, "current_ratio", "2023")
        self.assertAlmostEqual(r.value, 66000.0 / 44000.0, places=10)

    def test_quick_ratio(self):
        # (66000-13200)/44000 = 1.2
        r = ratio_value(self.ratios, "quick_ratio", "2023")
        self.assertAlmostEqual(r.value, 1.2, places=10)

    def test_debt_to_assets(self):
        r = ratio_value(self.ratios, "debt_to_assets", "2023")
        self.assertAlmostEqual(r.value, 77000.0 / 165000.0, places=10)

    def test_interest_coverage(self):
        # operating_profit / interest_expense = 27500/990
        r = ratio_value(self.ratios, "interest_coverage", "2023")
        self.assertAlmostEqual(r.value, 27500.0 / 990.0, places=8)

    def test_receivable_turnover_and_days(self):
        # 110000 / avg(15000, 16500) = 110000/15750
        turnover = ratio_value(self.ratios, "receivable_turnover", "2023")
        self.assertAlmostEqual(turnover.value, 110000.0 / 15750.0, places=8)
        days = ratio_value(self.ratios, "receivable_days", "2023")
        self.assertAlmostEqual(days.value, 365.0 / turnover.value, places=8)

    def test_ocf_to_ni(self):
        r = ratio_value(self.ratios, "ocf_to_ni", "2023")
        self.assertAlmostEqual(r.value, 23100.0 / 21560.0, places=10)

    def test_fcf(self):
        r = ratio_value(self.ratios, "fcf", "2023")
        # scaled by the 万元 banner: (23100-8800)万 = 1.43e8
        self.assertAlmostEqual(r.value, (23100.0 - 8800.0) * 10000, places=4)

    def test_unavailable_when_input_missing(self):
        content = (FIXTURES / "edge-missing-ocf.csv").read_text(encoding="utf-8")
        table, _ = build_table(content)
        ratios = compute_ratios(table)
        r = ratio_value(ratios, "ocf_to_ni", "2024")
        self.assertIsNone(r.value)
        self.assertEqual(r.status, "unavailable")

    def test_family_grouping(self):
        families = by_family(self.ratios)
        self.assertEqual(sorted(families.keys()),
                         ["cash", "efficiency", "leverage", "liquidity",
                          "profitability"])
        roe_entry = [row for row in families["profitability"]
                     if row["key"] == "roe"][0]
        self.assertIn("2023", roe_entry["periods"])


class TestDuPont(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        content = (FIXTURES / "manufacturer-3yr.csv").read_text(encoding="utf-8")
        cls.table, _ = build_table(content)
        cls.result = decompose(cls.table)

    def test_three_factor_identity(self):
        # NM × AT × EM must equal ROE for every period
        for period in self.result["periods"]:
            three = period["three"]
            product = (three["net_margin"] * three["asset_turnover"]
                       * three["equity_multiplier"])
            self.assertAlmostEqual(product, period["three_roe"], places=12)

    def test_2023_factors_hand_check(self):
        period = [p for p in self.result["periods"] if p["period"] == "2023"][0]
        self.assertAlmostEqual(period["three"]["net_margin"], 0.196, places=10)
        self.assertAlmostEqual(period["three"]["asset_turnover"],
                               110000.0 / 157500.0, places=10)
        self.assertAlmostEqual(period["three"]["equity_multiplier"],
                               157500.0 / 84000.0, places=10)

    def test_five_step_present(self):
        period = [p for p in self.result["periods"] if p["period"] == "2023"][0]
        self.assertIsNotNone(period["five"])
        self.assertAlmostEqual(period["five"]["tax_burden"],
                               21560.0 / 26950.0, places=10)

    def test_attribution_sums_to_delta(self):
        for att in self.result["attributions"]:
            if att["rows"] is None:
                continue
            total = sum(row["contribution_pp"] for row in att["rows"])
            self.assertAlmostEqual(total, att["delta_pp"], places=6)

    def test_attribution_none_on_sign_flip(self):
        content = ("科目,2023,2024\n营业收入,1000,1000\n归母净利润,100,-50\n"
                   "资产总计,2000,2000\n股东权益合计,1000,1000\n")
        table, _ = build_table(content)
        result = decompose(table)
        self.assertTrue(result["attributions"])
        self.assertIsNone(result["attributions"][0]["rows"])


if __name__ == "__main__":
    unittest.main()
