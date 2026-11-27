# -*- coding: utf-8 -*-
"""第 3C 批（简报后端）验收：未加引号千分位、共同比、列映射、状态标记、
总额/归母口径提示、AI digest 期间排序。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain import brief
from domain.ai import build_summary_input
from domain.clean import build_table
from domain.dupont import decompose
from domain.ingest import orient_and_map
from domain.ratios import by_family, compute_ratios
from domain.redflags import evaluate_flags
from domain.trends import common_size, trend_block


def record_for(content, name="t"):
    table, report = build_table(content)
    result = brief.build_record(
        name=name, quality=report.to_dict(),
        ratio_families=by_family(compute_ratios(table)),
        dupont=decompose(table), trends=trend_block(table),
        common=common_size(table),
        flags=[record.to_dict() for record in evaluate_flags(table)])
    return table, report, result


class TestUnquotedThousands(unittest.TestCase):
    """P2-15：未加引号的千分位不得把数值切错。"""

    def test_thousands_merged_not_truncated(self):
        table, report, _ = record_for(
            "报告期,营业收入,营业成本\n2023,1,200,600\n")
        self.assertEqual(table.get("revenue", "2023"), 1200.0)
        self.assertEqual(table.get("cogs", "2023"), 600.0)
        self.assertNotEqual(table.get("revenue", "2023"), 1.0)
        self.assertIn("comma-strip", [action.kind for action in report.actions])

    def test_three_fragments_merge_as_one_number(self):
        table, _, _ = record_for(
            "报告期,营业收入,营业成本\n2023,12,345,678,900\n")
        self.assertEqual(table.get("revenue", "2023"), 12345678.0)
        self.assertEqual(table.get("cogs", "2023"), 900.0)

    def test_unrepairable_row_is_malformed_not_wrong(self):
        table, report, _ = record_for(
            "报告期,营业收入,营业成本\n2023,1,2,3,4\n")
        self.assertIsNone(table.get("revenue", "2023"))
        self.assertTrue(any(action.kind == "malformed"
                            for action in report.actions))
        self.assertFalse(any(action.kind == "comma-strip"
                             for action in report.actions))

    def test_trailing_delimiter_is_not_a_surplus_column(self):
        table, _, _ = record_for(
            "报告期,营业收入,营业成本\n2023,100,50,\n")
        self.assertEqual(table.get("revenue", "2023"), 100.0)
        self.assertEqual(table.get("cogs", "2023"), 50.0)


class TestCommonSizeSection(unittest.TestCase):
    """P2-16：简报必须引用 common_size，给出实际共同比百分比。"""

    CONTENT = ("科目,2022,2023\n营业收入,1000,1100\n营业成本,600,660\n"
               "净利润,100,110\n资产总计,2000,2000\n"
               "负债合计,800,700\n股东权益合计,1200,1200\n")

    def test_brief_contains_common_size_percentages(self):
        _, _, record = record_for(self.CONTENT)
        markdown = record["markdown"]
        self.assertIn("结构分析（共同比）", markdown)
        self.assertIn("各科目占营业收入", markdown)
        self.assertIn("各科目占总资产", markdown)
        self.assertIn("60.0%", markdown)   # cogs / revenue
        self.assertIn("40.0%", markdown)   # liabilities / total assets

    def test_unavailable_common_size_says_skip(self):
        _, _, record = record_for("报告期,某项\n2023,5\n")
        self.assertIn("结构分析（共同比）", record["markdown"])
        self.assertIn("数据不足，跳过", record["markdown"])


class TestColumnMappingPrinted(unittest.TestCase):
    """P2-17：第 1 节真的打印列映射表，且与 clean_report.mapped 一致。"""

    def test_mapping_table_matches_clean_report(self):
        content = "报告期,营业收入,营业成本,备注\n2023,100,50,x\n"
        _, report, record = record_for(content)
        section_one = record["markdown"].split("## 2 ·", 1)[0]
        self.assertIn("原表头", section_one)
        for raw, canonical in report.mapped.items():
            self.assertIn("| %s | %s |" % (raw, canonical), section_one)
        self.assertIn("Unmapped columns (ignored): 备注", section_one)


class TestStatusLabels(unittest.TestCase):
    """P2-18：状态标记与 RatioValue.status 一致。"""

    IMPUTED_EQUITY = ("科目,2022,2023\n营业收入,1000,1000\n净利润,100,110\n"
                      "资产总计,2000,2000\n负债合计,800,700\n股东权益合计,1200,\n")

    def test_imputed_equity_marks_roe_estimated(self):
        table, _, record = record_for(self.IMPUTED_EQUITY)
        self.assertEqual(table.cell_status("equity", "2023"), "imputed")
        roe_lines = [line for line in record["markdown"].splitlines()
                     if line.startswith("| Return on equity |")]
        self.assertEqual(len(roe_lines), 1)
        self.assertIn("[measured]", roe_lines[0])
        self.assertIn("[estimated]", roe_lines[0])

    def test_measured_ratio_keeps_measured_tag(self):
        _, _, record = record_for(
            "科目,2023\n营业收入,1000\n净利润,100\n资产总计,2000\n"
            "负债合计,800\n股东权益合计,1200\n")
        roe_lines = [line for line in record["markdown"].splitlines()
                     if line.startswith("| Return on equity |")]
        self.assertEqual(len(roe_lines), 1)
        self.assertIn("[measured]", roe_lines[0])
        self.assertNotIn("[estimated]", roe_lines[0])

    def test_dupont_attribution_carries_period_status(self):
        _, _, record = record_for(self.IMPUTED_EQUITY)
        attribution = [line for line in record["markdown"].splitlines()
                       if "ROE" in line and "→" in line]
        self.assertEqual(len(attribution), 1)
        self.assertIn("[estimated]", attribution[0])


class TestCaliberWarning(unittest.TestCase):
    """P2-6：总额与归母口径同时出现时必须提示实际使用的口径。"""

    FOUR_COLUMNS = ("报告期,净利润,归母净利润,所有者权益合计,"
                    "归属于母公司股东权益\n2023,120,100,1200,1100\n")

    def test_ingest_detects_both_conflicts(self):
        front = orient_and_map(self.FOUR_COLUMNS)
        self.assertEqual(front["mapping"][1], "net_income")
        self.assertEqual(front["mapping"][3], "equity")
        self.assertIn("归母净利润", front["unmapped"])
        joined = " ".join(front["caliber_warnings"])
        self.assertIn("同时检测到净利润与归母净利润", joined)
        self.assertIn("已选用总额口径", joined)
        self.assertIn("同时检测到所有者权益合计与归属于母公司股东权益", joined)

    def test_brief_surfaces_caliber_warning(self):
        _, report, record = record_for(self.FOUR_COLUMNS)
        self.assertEqual(report.mapped.get("净利润"), "net_income")
        self.assertIn("同时检测到净利润与归母净利润", record["markdown"])
        self.assertIn("归属于母公司股东权益", record["markdown"])
        self.assertIn("已选用总额口径", record["markdown"])


class TestDigestLatestPeriod(unittest.TestCase):
    """P3-5：AI digest 按期间时间序取最新，而不是字符串序。"""

    def _bundle(self, periods):
        return {"name": "X", "quality": {},
                "ratios": {"profitability": [
                    {"label": "ROE", "percent": True, "periods": periods}]},
                "flags": []}

    def test_fy_beats_same_year_quarter(self):
        text = build_summary_input(self._bundle({
            "2024Q1": {"value": 0.15, "status": "estimated"},
            "2024": {"value": 0.20, "status": "measured"},
        }))
        self.assertIn("[2024] ROE = 20.0%", text)
        self.assertNotIn("[2024Q1]", text)

    def test_later_quarter_beats_earlier_year(self):
        text = build_summary_input(self._bundle({
            "2023Q4": {"value": 0.10, "status": "measured"},
            "2024Q1": {"value": 0.12, "status": "measured"},
        }))
        self.assertIn("[2024Q1] ROE = 12.0%", text)


if __name__ == "__main__":
    unittest.main()
