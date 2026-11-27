# -*- coding: utf-8 -*-
"""P0-1: 营业成本 (strict COGS alias) must beat 营业总成本 (broad alias)
regardless of column order, and the broad fallback must warn."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.ratios import compute_ratios


def gross_margin(ratios, period="2023"):
    return next(r for r in ratios if r.key == "gross_margin" and r.period == period)


class TestCogsAliasPriority(unittest.TestCase):
    def test_strict_alias_wins_even_when_broad_column_comes_first(self):
        content = ("报告期,营业收入,营业总成本,营业成本,销售费用,管理费用\n"
                   "2023,1000,900,600,200,100\n")
        table, report = build_table(content)
        self.assertEqual(report.mapped.get("营业成本"), "cogs")
        self.assertEqual(table.get("cogs", "2023"), 600.0)
        self.assertAlmostEqual(table.get("gross_profit", "2023"), 400.0)
        self.assertAlmostEqual(gross_margin(compute_ratios(table)).value, 0.4)
        self.assertIn("营业总成本", report.unmapped)
        # The strict column was found, so the broad-alias warning must not fire.
        self.assertFalse(any("营业总成本" in w for w in report.warnings))

    def test_broad_alias_still_maps_when_no_strict_column_exists(self):
        content = "报告期,营业收入,营业总成本\n2023,1000,900\n"
        table, report = build_table(content)
        self.assertEqual(report.mapped.get("营业总成本"), "cogs")
        self.assertEqual(table.get("cogs", "2023"), 900.0)
        self.assertTrue(any("营业总成本" in w for w in report.warnings))

    def test_strict_alias_first_still_wins(self):
        content = ("报告期,营业收入,营业成本,营业总成本\n"
                   "2023,1000,600,900\n")
        table, report = build_table(content)
        self.assertEqual(table.get("cogs", "2023"), 600.0)
        self.assertIn("营业总成本", report.unmapped)


if __name__ == "__main__":
    unittest.main()
