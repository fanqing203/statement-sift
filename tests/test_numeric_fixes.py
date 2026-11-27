# -*- coding: utf-8 -*-
"""第 2A 批数值修复的验收测试：累计口径警告、capex 符号、单位、时间戳、
Beneish 零分母、ROIC 短债与税率。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table, parse_cell
from domain.ingest import extract_unit_hint
from domain.model import CleanReport, parse_period
from domain.ratios import compute_ratios
from domain.redflags import evaluate_flags


def ratio_value(ratios, key, period="2024"):
    return next(r for r in ratios if r.key == key and r.period == period)


class TestCumulativeQuarterWarning(unittest.TestCase):
    """P1-1：Q2/Q3 期间必须显式提示累计口径。"""

    def test_cumulative_periods_warn(self):
        content = ("科目,2023-06-30,2023-09-30\n"
                   "营业收入,500,800\n归母净利润,50,80\n资产总计,1000,1100\n")
        _, report = build_table(content)
        self.assertTrue(any("累计" in w for w in report.warnings),
                        report.warnings)

    def test_annual_periods_do_not_warn(self):
        content = (Path(__file__).resolve().parents[1] / "fixtures"
                   / "manufacturer-3yr.csv").read_text(encoding="utf-8")
        _, report = build_table(content)
        self.assertFalse(any("累计" in w for w in report.warnings))


class TestCapexSign(unittest.TestCase):
    """P1-2：capex 负号统一取绝对值，FCF 与 capex_intensity 一致。"""

    def _ratios(self, capex_cell):
        content = ("科目,2024\n营业收入,1000\n经营活动现金流净额,150\n"
                   "资本开支,%s\n" % capex_cell)
        table, _ = build_table(content)
        return compute_ratios(table)

    def test_negative_capex_matches_positive(self):
        for cell in ("-80", "80"):
            ratios = self._ratios(cell)
            self.assertAlmostEqual(ratio_value(ratios, "fcf").value, 70.0)
            self.assertAlmostEqual(
                ratio_value(ratios, "capex_intensity").value, 0.08)

    def test_negative_capex_note_and_raw_input(self):
        ratios = self._ratios("-80")
        fcf = ratio_value(ratios, "fcf")
        self.assertTrue(fcf.value >= 0)
        self.assertIn("normalized", fcf.note)
        self.assertEqual(fcf.inputs["capex_raw"], -80.0)
        intensity = ratio_value(ratios, "capex_intensity")
        self.assertTrue(intensity.value >= 0)
        self.assertIn("normalized", intensity.note)


class TestUnits(unittest.TestCase):
    """P1-3：人民币前缀、万元/亿元单元格后缀、表头括号单位。"""

    def test_parse_cell_suffix_with_yuan(self):
        report = CleanReport()
        self.assertEqual(parse_cell("1.2亿元", report, "revenue", "2024", 1.0),
                         120000000.0)
        self.assertEqual(parse_cell("1,234万元", report, "revenue", "2024", 1.0),
                         12340000.0)
        self.assertEqual(parse_cell("3百万", report, "revenue", "2024", 1.0),
                         3000000.0)

    def test_renminbi_unit_banner(self):
        content = "单位：人民币万元\n科目,2024\n营业收入,1100\n归母净利润,10\n"
        table, report = build_table(content)
        self.assertEqual(report.unit_multiplier, 10000.0)
        self.assertEqual(table.get("revenue", "2024"), 11000000.0)

    def test_header_parenthetical_unit(self):
        _, _, multiplier = extract_unit_hint(
            [["科目（万元）", "2024"], ["营业收入", "1100"]])
        self.assertEqual(multiplier, 10000.0)

    def test_header_parenthetical_unit_in_table(self):
        content = "科目（万元）,2024\n营业收入,1100\n归母净利润,10\n"
        table, report = build_table(content)
        self.assertEqual(report.unit_multiplier, 10000.0)
        self.assertEqual(table.get("revenue", "2024"), 11000000.0)


class TestPeriodLabels(unittest.TestCase):
    """P1-4：带时间的日期、H1/H2、1-9月累计。"""

    def test_timestamp_periods(self):
        for raw in ("2023-12-31 00:00:00", "2023/12/31 0:00",
                    "2023-12-31T00:00:00"):
            period = parse_period(raw)
            self.assertIsNotNone(period, raw)
            self.assertEqual((period.year, period.quarter), (2023, 0), raw)

    def test_half_and_cumulative_labels(self):
        half = parse_period("2023H1")
        self.assertEqual((half.year, half.quarter), (2023, 2))
        nine = parse_period("2023年1-9月")
        self.assertEqual((nine.year, nine.quarter), (2023, 3))

    def test_timestamp_csv_keeps_both_periods(self):
        content = ("科目,2023-06-30 00:00:00,2023-09-30 00:00:00\n"
                   "营业收入,500,800\n归母净利润,50,80\n")
        table, _ = build_table(content)
        self.assertEqual(table.period_labels, ["2023Q2", "2023Q3"])

    def test_unrecognized_date_like_label_warns(self):
        content = ("科目,2023-12-31(未审计),2024\n"
                   "营业收入,100,120\n归母净利润,10,12\n")
        _, report = build_table(content)
        self.assertTrue(any("looks like a date" in w for w in report.warnings),
                        report.warnings)


ZERO_REVENUE_CSV = (
    "科目,2023,2024\n"
    "营业收入,0,0\n营业成本,0,0\n应收账款,100,120\n"
    "流动资产合计,500,520\n固定资产,400,420\n资产总计,1000,1100\n"
    "负债合计,300,330\n股东权益合计,700,770\n折旧与摊销,50,55\n"
    "销售及管理费用,100,110\n归母净利润,10,12\n"
    "经营活动现金流净额,8,9\n")


class TestBeneishZeroRevenue(unittest.TestCase):
    """P1-5：零收入不能静默返回 1.0 并给出 high confidence。"""

    def test_zero_revenue_not_evaluable(self):
        table, _ = build_table(ZERO_REVENUE_CSV)
        flag = next(f for f in evaluate_flags(table) if f.flag_id == "beneish")
        self.assertEqual(flag.confidence, "not-evaluable")
        self.assertFalse(flag.triggered)
        evidence = str(flag.evidence)
        self.assertIn("revenue=0", evidence)


class TestRoic(unittest.TestCase):
    """P1-6：短债缺失降级、税率夹逼、亏损期不可用。"""

    def test_missing_short_term_debt_downgrades(self):
        content = ("科目,2024\n营业收入,1000\n营业利润,200\n利润总额,160\n"
                   "所得税费用,40\n归母净利润,120\n资产总计,1000\n"
                   "流动负债合计,400\n股东权益合计,600\n")
        table, _ = build_table(content)
        roic = ratio_value(compute_ratios(table), "roic")
        self.assertNotEqual(roic.status, "measured")
        self.assertIn("short_term_debt missing", roic.note)

    def test_out_of_range_tax_rate_falls_back(self):
        content = ("科目,2024\n营业收入,1000\n营业利润,200\n利润总额,100\n"
                   "所得税费用,150\n归母净利润,-50\n资产总计,1000\n"
                   "流动负债合计,400\n短期借款,100\n股东权益合计,600\n")
        table, _ = build_table(content)
        roic = ratio_value(compute_ratios(table), "roic")
        self.assertIsNotNone(roic.value)
        self.assertGreaterEqual(roic.value, 0.0)
        self.assertIn("fell back", roic.note)

    def test_loss_period_roic_unavailable(self):
        content = ("科目,2024\n营业收入,1000\n营业利润,200\n利润总额,-100\n"
                   "所得税费用,0\n归母净利润,-100\n资产总计,1000\n"
                   "流动负债合计,400\n短期借款,100\n股东权益合计,600\n")
        table, _ = build_table(content)
        roic = ratio_value(compute_ratios(table), "roic")
        self.assertIsNone(roic.value)
        self.assertEqual(roic.status, "unavailable")
        self.assertIn("loss-making", roic.note)


if __name__ == "__main__":
    unittest.main()
