# -*- coding: utf-8 -*-
"""数据丰富度分层测试：L0/L1/L2/L3 判定、升级提示、结论强度上限。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.level import CONFIDENCE_CEILING, LEVEL_LABELS, assess_level
from domain.model import Period, StatementTable


def make_table(rows, labels=None):
    """rows: {field: {period: value}}；缺省期间取所有出现过的期间。"""
    table = StatementTable()
    labels = labels or sorted({p for per in rows.values() for p in per})
    table.periods = [Period(raw=label, year=int(label[:4]), quarter=0)
                     for label in labels]
    for field, by_period in rows.items():
        for period, value in by_period.items():
            table.set(field, period, value)
    return table


def repeat(fields, labels):
    """每个科目在所有期间取同一个值，够分层用即可。"""
    return {field: {label: value for label in labels}
            for field, value in fields.items()}


L3_FIELDS = {
    "revenue": 1000.0, "cogs": 600.0, "gross_profit": 400.0,
    "selling_expense": 50.0, "admin_expense": 80.0, "finance_expense": 10.0,
    "operating_profit": 260.0, "pretax_income": 250.0, "tax_expense": 62.5,
    "net_income": 187.5, "cash": 100.0, "receivables": 200.0,
    "inventory": 150.0, "current_assets": 500.0, "ppe": 300.0,
    "total_assets": 800.0, "short_term_debt": 100.0,
    "current_liabilities": 200.0, "long_term_debt": 50.0,
    "total_liabilities": 300.0, "equity": 500.0, "ocf": 180.0,
}

L2_FIELDS = {
    "revenue": 1000.0, "cogs": 600.0, "gross_profit": 400.0,
    "selling_expense": 50.0, "admin_expense": 80.0, "finance_expense": 10.0,
    "operating_profit": 260.0, "pretax_income": 250.0, "tax_expense": 62.5,
    "net_income": 187.5, "receivables": 200.0, "inventory": 150.0,
    "total_assets": 800.0, "ocf": 180.0,
}

L1_FIELDS = {
    "revenue": 1000.0, "cogs": 600.0, "net_income": 187.5,
    "total_assets": 800.0, "total_liabilities": 300.0, "equity": 500.0,
    "receivables": 200.0, "inventory": 150.0,
}


class TestLevels(unittest.TestCase):
    def test_l3_five_periods_full_data(self):
        result = assess_level(make_table(repeat(L3_FIELDS,
                                                ["2020", "2021", "2022",
                                                 "2023", "2024"])))
        self.assertEqual(result["level"], "L3")
        self.assertEqual(result["label"], "完整")
        self.assertEqual(result["periods"], 5)
        self.assertGreaterEqual(result["field_count"], 18)
        self.assertTrue(result["has_cashflow"])
        self.assertTrue(result["has_balance_detail"])
        self.assertEqual(result["missing_key_fields"], [])
        self.assertIn("无需升级", result["upgrade_hint"])

    def test_l2_three_periods_with_cashflow(self):
        result = assess_level(make_table(repeat(L2_FIELDS,
                                                ["2022", "2023", "2024"])))
        self.assertEqual(result["level"], "L2")
        self.assertEqual(result["label"], "标准")
        self.assertEqual(result["periods"], 3)
        self.assertTrue(result["has_cashflow"])
        self.assertFalse(result["has_balance_detail"])

    def test_l1_one_period_eight_fields(self):
        result = assess_level(make_table(repeat(L1_FIELDS, ["2024"])))
        self.assertEqual(result["level"], "L1")
        self.assertEqual(result["label"], "基础")
        self.assertEqual(result["field_count"], 8)
        self.assertFalse(result["has_cashflow"])

    def test_l0_sparse_table(self):
        rows = {"revenue": {"2024": 1000.0}, "cogs": {"2024": 600.0}}
        result = assess_level(make_table(rows))
        self.assertEqual(result["level"], "L0")
        self.assertEqual(result["label"], "极简")
        self.assertEqual(result["field_count"], 2)
        self.assertIn("total_assets", result["missing_key_fields"])
        self.assertIn("net_income", result["missing_key_fields"])

    def test_l1_requires_revenue_net_income_and_assets(self):
        # 科目数够 8 个，但缺营业收入 -> 只能停在 L0
        rows = {}
        for field in ("cogs", "net_income", "total_assets", "equity",
                      "receivables", "inventory", "cash", "ppe"):
            rows[field] = {"2024": 100.0}
        result = assess_level(make_table(rows))
        self.assertEqual(result["level"], "L0")
        self.assertIn("revenue", result["missing_key_fields"])


class TestHintsAndCeilings(unittest.TestCase):
    def test_l0_hint_lists_missing_core_fields(self):
        # 已有 8 个非核心科目，只缺 资产总计/营业收入/净利润
        rows = {"cogs": {"2024": 600.0}, "inventory": {"2024": 150.0},
                "receivables": {"2024": 200.0}, "equity": {"2024": 500.0},
                "cash": {"2024": 100.0}, "ppe": {"2024": 300.0},
                "selling_expense": {"2024": 50.0},
                "admin_expense": {"2024": 80.0}}
        result = assess_level(make_table(rows))
        self.assertEqual(result["level"], "L0")
        self.assertEqual(result["upgrade_hint"],
                         "补充资产总计、营业收入、净利润即可升到 L1")

    def test_l2_hint_mentions_periods_and_balance_detail(self):
        result = assess_level(make_table(repeat(L2_FIELDS,
                                                ["2022", "2023", "2024"])))
        self.assertIn("5 期以上数据", result["upgrade_hint"])
        self.assertIn("资产负债明细", result["upgrade_hint"])
        self.assertIn("L3", result["upgrade_hint"])

    def test_l1_hint_mentions_cashflow(self):
        result = assess_level(make_table(repeat(L1_FIELDS, ["2024"])))
        self.assertIn("现金流量表", result["upgrade_hint"])
        self.assertIn("L2", result["upgrade_hint"])

    def test_confidence_ceiling_is_fixed_per_level(self):
        tables = {
            "L0": make_table({"revenue": {"2024": 1.0}}),
            "L1": make_table(repeat(L1_FIELDS, ["2024"])),
            "L2": make_table(repeat(L2_FIELDS, ["2022", "2023", "2024"])),
            "L3": make_table(repeat(L3_FIELDS,
                                    ["2020", "2021", "2022", "2023",
                                     "2024"])),
        }
        for level, table in tables.items():
            result = assess_level(table)
            self.assertEqual(result["level"], level)
            self.assertEqual(result["confidence_ceiling"],
                             CONFIDENCE_CEILING[level])
            self.assertEqual(result["label"], LEVEL_LABELS[level])

    def test_empty_table_is_l0_without_crash(self):
        result = assess_level(StatementTable())
        self.assertEqual(result["level"], "L0")
        self.assertEqual(result["periods"], 0)
        self.assertEqual(result["field_count"], 0)
        self.assertIn("导入至少 1 期", result["upgrade_hint"])

    def test_auxiliary_fields_do_not_inflate_field_count(self):
        # tax_payable 等不在 FIELDS 里的辅助科目不计入「已映射科目数」
        rows = {"revenue": {"2024": 1000.0}, "cogs": {"2024": 600.0}}
        table = make_table(rows)
        for field in ("tax_payable", "icf", "cff"):
            table.set(field, "2024", 10.0)
        result = assess_level(table)
        self.assertEqual(result["field_count"], 2)


if __name__ == "__main__":
    unittest.main()
