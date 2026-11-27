# -*- coding: utf-8 -*-
"""Cleaner tests: units, formats, imputation, orientation, outliers, audit."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.ingest import IngestError
from domain.model import parse_period

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def load(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestPeriods(unittest.TestCase):
    def test_period_formats(self):
        for raw, label in (("2023", "2023"), ("2023年报", "2023"),
                           ("FY2023", "2023"), ("2023-12-31", "2023"),
                           ("2023Q3", "2023Q3"), ("2023三季报", "2023Q3"),
                           ("2023中报", "2023Q2"), ("2023-06-30", "2023Q2")):
            period = parse_period(raw)
            self.assertIsNotNone(period, raw)
            self.assertEqual(period.label, label, raw)

    def test_bad_period(self):
        self.assertIsNone(parse_period("not a period"))
        self.assertIsNone(parse_period(""))


class TestCells(unittest.TestCase):
    def test_unit_banner_multiplies(self):
        table, report = build_table(load("manufacturer-3yr.csv"))
        # 100000万元 = 1e9
        self.assertEqual(table.get("revenue", "2022"), 1_000_000_000.0)
        self.assertEqual(report.unit_multiplier, 10000.0)

    def test_yi_suffix_not_double_multiplied(self):
        table, _ = build_table("单位：万元\n科目,2024\n营业收入,1.2亿\n"
                               "归母净利润,1000\n")
        # cell suffix overrides the banner: 1.2亿 = 120,000,000 exactly
        self.assertEqual(table.get("revenue", "2024"), 120_000_000.0)
        self.assertEqual(table.get("net_income", "2024"), 10_000_000.0)

    def test_parens_negative(self):
        table, report = build_table("科目,2024\n归母净利润,(1200)\n营业收入,5000\n")
        self.assertEqual(table.get("net_income", "2024"), -1200.0)
        self.assertIn("parens-negative", report.counts)

    def test_comma_and_fullwidth(self):
        table, report = build_table("Item,2024\nRevenue,\"1,234,567\"\n"
                                    "Net income,１２３\n")
        self.assertEqual(table.get("revenue", "2024"), 1234567.0)
        self.assertEqual(table.get("net_income", "2024"), 123.0)
        self.assertIn("fullwidth", report.counts)

    def test_malformed_cell_logged_not_fatal(self):
        table, report = build_table(load("edge-malformed.csv"))
        self.assertIsNone(table.get("revenue", "2023"))
        self.assertIsNone(table.get("cogs", "2024"))
        self.assertEqual(table.get("net_income", "2024"), 22000.0)
        self.assertIn("malformed", report.counts)

    def test_missing_cells_marked(self):
        table, _ = build_table(load("edge-missing-ocf.csv"))
        self.assertEqual(table.cell_status("ocf", "2024"), "missing")


class TestImputation(unittest.TestCase):
    def test_gross_profit_derived(self):
        table, report = build_table(load("growth-trap.csv"))
        self.assertEqual(table.get("gross_profit", "2024"), 150000.0 - 92000.0)
        self.assertEqual(table.cell_status("gross_profit", "2024"), "imputed")
        self.assertIn("imputed", report.counts)

    def test_sga_derived_from_selling_admin(self):
        table, _ = build_table(load("growth-trap.csv"))
        self.assertEqual(table.get("sga_expense", "2024"), 12000.0 + 9000.0)

    def test_equity_identity_not_overwritten(self):
        table, _ = build_table(load("manufacturer-3yr.csv"))
        self.assertEqual(table.cell_status("equity", "2024"), "measured")


class TestOrientation(unittest.TestCase):
    def test_periods_as_rows_layout(self):
        # 报告期 down the side, fields across: already row-per-period,
        # no transpose needed
        table, report = build_table(load("edge-transposed.csv"))
        self.assertEqual(table.period_labels, ["2022", "2023", "2024"])
        self.assertEqual(table.get("revenue", "2024"), 112000.0)
        self.assertFalse(report.transposed)

    def test_fields_as_rows_layout_transposes(self):
        # 科目 down the side, periods across (the common broker export):
        # the grid must be auto-transposed
        _, report = build_table(load("manufacturer-3yr.csv"))
        self.assertTrue(report.transposed)
        self.assertEqual(report.periods_kept, 3)


class TestEdges(unittest.TestCase):
    def test_empty_raises(self):
        with self.assertRaises(IngestError):
            build_table(load("edge-empty.csv"))

    def test_single_period_warns(self):
        table, report = build_table(load("edge-single-period.csv"))
        self.assertEqual(len(table.periods), 1)
        self.assertTrue(any("Single period" in w for w in report.warnings))

    def test_missing_ocf_warns(self):
        _, report = build_table(load("edge-missing-ocf.csv"))
        self.assertTrue(any("cash flow" in w for w in report.warnings))

    def test_duplicate_period_dropped(self):
        table, report = build_table(
            "科目,2023,2023\n营业收入,100,200\n归母净利润,10,20\n")
        self.assertEqual(table.period_labels, ["2023"])
        self.assertIn("duplicate-dropped", report.counts)

    def test_outlier_flagged(self):
        _, report = build_table(
            "科目,2020,2021,2022,2023,2024\n"
            "营业收入,100,110,120,130,9000\n归母净利润,10,11,12,13,14\n")
        self.assertIn("outlier-flag", report.counts)

    def test_balance_identity_warning(self):
        _, report = build_table(
            "科目,2024\n资产总计,100000\n负债合计,30000\n股东权益合计,50000\n"
            "营业收入,1000\n归母净利润,100\n")
        self.assertTrue(any("Balance identity" in w for w in report.warnings))


if __name__ == "__main__":
    unittest.main()
