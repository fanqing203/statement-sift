# -*- coding: utf-8 -*-
"""简易报告测试：结构、四段文案、编号、通过/无法判定分列、清单去重、
免责声明，以及全空证据下的兜底。"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.evidence import build_evidence
from domain.model import Period, StatementTable
from domain.report import DISCLAIMER, build_report

STAMP = "2026-11-27 23:45"

DEMO_CONTENT = """单位：万元
科目,2021,2022,2023
营业收入,7000,8000,9000
营业成本,5000,5600,6460
销售费用,350,400,450
管理费用,450,500,550
财务费用,25,30,40
营业利润,1175,1470,1500
利润总额,1200,1450,1500
所得税费用,300,360,450
归母净利润,900,1090,1050
货币资金,1000,1200,900
应收账款,2500,3000,16000
存货,2000,2500,20000
流动资产合计,5500,6700,36900
固定资产,6000,6000,5800
资产总计,11500,12700,42700
短期借款,3000,3000,3000
流动负债合计,4500,5000,12000
长期借款,1500,2000,1500
负债合计,6000,7000,24000
股东权益合计,5500,5700,16500
经营活动现金流净额,900,1000,500
资本开支,350,400,300
"""


def demo():
    table, clean = build_table(DEMO_CONTENT)
    evidence = build_evidence(table, clean)
    return table, clean, evidence


def empty_evidence():
    return {
        "verdict": "insufficient",
        "verdict_text": "证据不足",
        "data_level": {"level": "L0", "label": "极简",
                       "confidence_ceiling": "仅线索：数据不足，不能下结论"},
        "reason_count": 0,
        "reasons": [],
        "passed": [],
        "reviewed": [],
        "verify_checklist": [],
    }


class TestReportStructure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table, cls.clean, cls.evidence = demo()
        cls.report = build_report(cls.evidence, cls.table, cls.clean,
                                  generated_at=STAMP)

    def test_header_and_verdict(self):
        self.assertTrue(self.report.startswith("# 报表合理性判断报告"))
        self.assertIn("**筛查结论：%s**" % self.evidence["verdict_text"],
                      self.report)
        self.assertIn("- 命中理由：%d 项" % self.evidence["reason_count"],
                      self.report)
        self.assertIn(STAMP, self.report)

    def test_reason_numbering_starts_at_one_and_increments(self):
        numbering = [int(value) for value in
                     re.findall(r"^### (\d+)\. ", self.report, re.M)]
        self.assertEqual(numbering, list(range(1, len(self.evidence["reasons"])
                                              + 1)))

    def test_each_reason_has_four_sections(self):
        blocks = re.split(r"^### \d+\. ", self.report, flags=re.M)[1:]
        self.assertEqual(len(blocks), len(self.evidence["reasons"]))
        for block in blocks:
            self.assertIn("**现象**：", block)
            self.assertIn("**为什么可疑**：", block)
            self.assertIn("**需要核实**：", block)
            self.assertIn("**怎么核实**：", block)

    def test_reason_order_matches_evidence_chain(self):
        titles = re.findall(r"^### \d+\. 【[^】]+】(.*)$", self.report, re.M)
        self.assertEqual(titles,
                         [reason["title"]
                          for reason in self.evidence["reasons"]])

    def test_strength_labels_are_chinese(self):
        for reason in self.evidence["reasons"]:
            self.assertIn("【%s】" % reason["strength_label"], self.report)

    def test_passed_and_reviewed_sections_are_separate(self):
        self.assertIn("## 二、已通过校验", self.report)
        self.assertIn('## 三、无法判定（缺数据，不是"通过"）', self.report)
        self.assertIn("✅ 通过", self.report)
        # 通过项不得混进「无法判定」表
        passed_part = self.report.split("## 三、")[0]
        reviewed_part = self.report.split("## 三、")[1].split("## 四、")[0]
        for entry in self.evidence["passed"]:
            self.assertIn("| %s |" % entry["title"], passed_part)
            self.assertNotIn("| %s |" % entry["title"], reviewed_part)

    def test_checklist_dedupes_and_lists_materials_once(self):
        checklist = self.report.split("## 四、")[1]
        rows = [line for line in checklist.splitlines()
                if line.startswith("| ") and not line.startswith("| # ")]
        material_cells = [line.split("|")[2].strip() for line in rows]
        self.assertEqual(len(material_cells), len(set(material_cells)))
        # 同一份「科目余额表（试算平衡表）」只允许一行，即便多个理由都要它
        self.assertEqual(
            material_cells.count("科目余额表（试算平衡表）"), 1)

    def test_how_to_verify_is_not_generic_placeholder(self):
        self.assertNotIn("该指标超出阈值", self.report)
        for reason in self.evidence["reasons"]:
            self.assertGreater(len(reason["how_to_verify"]), 10)

    def test_footer_disclaimer(self):
        self.assertTrue(self.report.rstrip().endswith(DISCLAIMER))


class TestEmptyEvidence(unittest.TestCase):
    def test_empty_evidence_renders_honest_placeholders(self):
        table = StatementTable()
        report = build_report(empty_evidence(), table, None,
                              generated_at=STAMP)
        self.assertIn("**筛查结论：证据不足**", report)
        self.assertIn("本次没有命中任何需要核实的理由。", report)
        self.assertIn("本次没有可判定为通过的校验项。", report)
        self.assertIn("本次没有无法判定的校验项。", report)
        self.assertTrue(report.rstrip().endswith(DISCLAIMER))


class TestReportTextQuality(unittest.TestCase):
    def test_no_english_field_names_in_report(self):
        table, clean, evidence = demo()
        report = build_report(evidence, table, clean, generated_at=STAMP)
        for name in ("balance_identity", "receivables_vs_revenue",
                     "integer_ratio", "cashflow_bridge", "severity_score"):
            self.assertNotIn(name, report)

    def test_checklist_used_for_reason_title_not_id(self):
        table, clean, evidence = demo()
        report = build_report(evidence, table, clean, generated_at=STAMP)
        checklist = report.split("## 四、")[1]
        self.assertIn("资产负债表不平衡", checklist)
        self.assertNotIn("balance_identity", checklist)


if __name__ == "__main__":
    unittest.main()
