# -*- coding: utf-8 -*-
"""证据汇总与排序测试：证据力排序、severity 换算、verdict 三态、
weak 不单独定论、勾稽 review 进 reviewed、核查清单去重、只读路由。"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server
from domain.evidence import (STRENGTH_LABELS, VERDICT_TEXT, build_evidence,
                             _period_rank)
from domain.fabrication import run_fabrication
from domain.model import Period, StatementTable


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


def reason_by_id(result, check_id):
    for reason in result["reasons"]:
        if reason["id"] == check_id:
            return reason
    raise AssertionError("%s not found in reasons" % check_id)


def hard_rows():
    """2023 一期：平衡表差 0.6%（硬证据），应收 2.5 倍（强线索），
    金额全是整万（弱线索）。"""
    return {
        "total_assets": {"2023": 10_000_000.0},
        "total_liabilities": {"2023": 4_000_000.0},
        "equity": {"2023": 5_940_000.0},   # 差 60,000 / 10,000,000 = 0.6%
        "revenue": {"2023": 10_000_000.0},
        "cogs": {"2023": 6_000_000.0},
        "pretax_income": {"2023": 2_000_000.0},
        "tax_expense": {"2023": 500_000.0},
        "net_income": {"2023": 1_500_000.0},
        "ocf": {"2023": 1_800_000.0},
        "inventory": {"2023": 15_000_000.0},
        "receivables": {"2023": 25_000_000.0},
    }


def varied(value, factor):
    return round(value * factor, 2)


def clean_rows():
    """三期、勾稽与合理性全部通过的干净报表。"""
    rows = {}
    plan = [
        # (收入, 成本, 销售, 管理, 财务, 利润总额, 所得税, 净利润, 经营现金流)
        (1000.13, 600.07, 50.03, 80.09, 10.01, 200.19, 50.07, 150.12, 180.11),
        (1100.29, 700.11, 55.13, 100.17, 11.03, 210.31, 30.00, 180.31, 190.19),
        (1200.41, 780.19, 60.07, 96.13, 12.07, 220.17, 70.03, 150.14, 200.23),
    ]
    assets = [2000.11, 2100.17, 2200.23]
    liabilities = [1000.07, 1050.09, 1100.11]
    equity = [1000.04, 1050.08, 1100.12]
    receivable = [300.11, 320.17, 350.19]
    inventory = [200.07, 210.11, 220.13]
    current_assets = [800.11, 840.17, 880.19]
    current_liabilities = [400.07, 420.11, 440.13]
    short_debt = [100.01, 105.03, 110.07]
    long_debt = [50.03, 52.07, 55.01]
    tax_payable = [50.07, 30.00, 70.03]
    labels = ["2021", "2022", "2023"]
    names = ("revenue", "cogs", "selling_expense", "admin_expense",
             "finance_expense", "pretax_income", "tax_expense", "net_income",
             "ocf")
    for index, label in enumerate(labels):
        values = dict(zip(names, plan[index]))
        values.update({
            "total_assets": assets[index],
            "total_liabilities": liabilities[index],
            "equity": equity[index],
            "receivables": receivable[index],
            "inventory": inventory[index],
            "current_assets": current_assets[index],
            "current_liabilities": current_liabilities[index],
            "short_term_debt": short_debt[index],
            "long_term_debt": long_debt[index],
            "tax_payable": tax_payable[index],
        })
        for field, value in values.items():
            rows.setdefault(field, {})[label] = value
    return rows


def l2_two_strong_rows():
    """L2 数据（3 期 + 经营现金流 + 14 个科目），两项合理性 fail。"""
    return {
        "revenue": {p: 1000.0 for p in ("2021", "2022", "2023")},
        "cogs": {p: 600.0 for p in ("2021", "2022", "2023")},
        "gross_profit": {p: 400.0 for p in ("2021", "2022", "2023")},
        "selling_expense": {p: 50.0 for p in ("2021", "2022", "2023")},
        "admin_expense": {p: 80.0 for p in ("2021", "2022", "2023")},
        "finance_expense": {p: 10.0 for p in ("2021", "2022", "2023")},
        "operating_profit": {p: 260.0 for p in ("2021", "2022", "2023")},
        "pretax_income": {p: 250.0 for p in ("2021", "2022", "2023")},
        "tax_expense": {p: 62.5 for p in ("2021", "2022", "2023")},
        "net_income": {p: 187.5 for p in ("2021", "2022", "2023")},
        "receivables": {p: 1200.0 for p in ("2021", "2022", "2023")},
        "inventory": {p: 150.0 for p in ("2021", "2022", "2023")},
        "total_assets": {p: 30000.0 for p in ("2021", "2022", "2023")},
        "total_liabilities": {p: 29500.0 for p in ("2021", "2022", "2023")},
        "equity": {p: 500.0 for p in ("2021", "2022", "2023")},
        "short_term_debt": {p: 100.0 for p in ("2021", "2022", "2023")},
        "long_term_debt": {p: 50.0 for p in ("2021", "2022", "2023")},
        "ocf": {p: 180.0 for p in ("2021", "2022", "2023")},
    }


class TestSorting(unittest.TestCase):
    def test_hard_before_strong_before_weak(self):
        result = build_evidence(make_table(hard_rows()), None)
        strengths = [reason["strength"] for reason in result["reasons"]]
        self.assertEqual(strengths, sorted(
            strengths, key=lambda s: {"hard": 0, "strong": 1, "weak": 2}[s]))
        self.assertEqual(strengths[0], "hard")
        self.assertIn("strong", strengths)
        self.assertIn("weak", strengths)

    def test_severity_descends_within_strength(self):
        result = build_evidence(make_table(hard_rows()), None)
        for strength in ("hard", "strong", "weak"):
            scores = [r["severity_score"] for r in result["reasons"]
                      if r["strength"] == strength]
            self.assertEqual(scores, sorted(scores, reverse=True), strength)

    def test_rank_starts_at_one_and_increments(self):
        result = build_evidence(make_table(hard_rows()), None)
        ranks = [reason["rank"] for reason in result["reasons"]]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))

    def test_period_descending_breaks_ties(self):
        # 同一检查两个期间同分：合并成一条，主体取更近的期间，另一期进 period_note。
        rows = {
            "total_assets": {"2022": 10_000_000.0, "2023": 10_000_000.0},
            "total_liabilities": {"2022": 4_000_000.0, "2023": 4_000_000.0},
            "equity": {"2022": 5_940_000.0, "2023": 5_940_000.0},
        }
        result = build_evidence(make_table(rows), None)
        balance = [r for r in result["reasons"] if r["id"] == "balance_identity"]
        # 多期同源问题合并为一条，不重复列
        self.assertEqual(len(balance), 1)
        self.assertEqual(balance[0]["period"], "2023")          # 主体取更近期间
        self.assertEqual(balance[0]["periods_hit"], 2)
        self.assertIn("2022", balance[0]["period_note"])
        self.assertIn("2023", balance[0]["period_note"])
        self.assertGreater(_period_rank("2023Q1"), _period_rank("2022Q4"))


class TestSeverity(unittest.TestCase):
    def test_hard_severity_formula(self):
        result = build_evidence(make_table(hard_rows()), None)
        reason = reason_by_id(result, "balance_identity")
        # 90 + min(10, 0.006 * 1000) = 96
        self.assertEqual(reason["severity_score"], 96)

    def test_strong_severity_formula(self):
        result = build_evidence(make_table(hard_rows()), None)
        reason = reason_by_id(result, "receivables_vs_revenue")
        # 应收 2.5 倍：60 + min(25, (2.5-1)/1 * 25) = 85
        self.assertEqual(reason["severity_score"], 85)

    def test_weak_severity_formula_matches_module_score(self):
        table = make_table(hard_rows())
        expected = run_fabrication(table)["items"]
        by_id = {item["id"]: item for item in expected}
        result = build_evidence(table, None)
        reason = reason_by_id(result, "integer_ratio")
        self.assertEqual(by_id["integer_ratio"]["status"], "fail")
        self.assertEqual(reason["severity_score"],
                         int(round(30 + by_id["integer_ratio"]["score"] * 25)))

    def test_labels_are_chinese(self):
        result = build_evidence(make_table(hard_rows()), None)
        for reason in result["reasons"]:
            self.assertEqual(reason["strength_label"],
                             STRENGTH_LABELS[reason["strength"]])
            self.assertIn(reason["layer"],
                          ("勾稽层", "合理性层", "编造特征层"))


class TestVerdict(unittest.TestCase):
    def test_hard_fail_is_attention(self):
        result = build_evidence(make_table(hard_rows()), None)
        self.assertEqual(result["verdict"], "attention")
        self.assertEqual(result["verdict_text"], VERDICT_TEXT["attention"])

    def test_two_strong_fails_are_attention_even_at_l1(self):
        result = build_evidence(make_table(l2_two_strong_rows()), None)
        self.assertFalse([r for r in result["reasons"] if r["strength"] == "hard"])
        strong = [r for r in result["reasons"] if r["strength"] == "strong"]
        self.assertGreaterEqual(len(strong), 2)
        self.assertEqual(result["verdict"], "attention")

    def test_missing_data_is_insufficient(self):
        rows = {"revenue": {"2023": 1000.0}, "net_income": {"2023": 100.0}}
        result = build_evidence(make_table(rows), None)
        self.assertEqual(result["verdict"], "insufficient")
        self.assertEqual(result["verdict_text"], VERDICT_TEXT["insufficient"])
        self.assertGreater(len(result["reviewed"]), 0)

    def test_clean_statement_passes(self):
        result = build_evidence(make_table(clean_rows()), None)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["verdict_text"], VERDICT_TEXT["pass"])
        self.assertEqual([r for r in result["reasons"]
                          if r["strength"] in ("hard", "strong")], [])

    def test_weak_fails_alone_never_trigger_attention(self):
        # 全部整万：两条弱线索命中，但没有硬证据或强线索。
        rows = {
            "total_assets": {"2023": 10_000_000.0},
            "total_liabilities": {"2023": 4_000_000.0},
            "equity": {"2023": 6_000_000.0},
            "revenue": {"2023": 12_000_000.0},
            "cogs": {"2023": 7_200_000.0},
            "pretax_income": {"2023": 2_000_000.0},
            "tax_expense": {"2023": 500_000.0},
            "net_income": {"2023": 1_500_000.0},
            "ocf": {"2023": 1_800_000.0},
            "inventory": {"2023": 1_500_000.0},
            "receivables": {"2023": 1_000_000.0},
            "short_term_debt": {"2023": 1_000_000.0},
            "long_term_debt": {"2023": 500_000.0},
            "finance_expense": {"2023": 30_000.0},
        }
        result = build_evidence(make_table(rows), None)
        weak = [r for r in result["reasons"] if r["strength"] == "weak"]
        self.assertTrue(weak)
        self.assertNotEqual(result["verdict"], "attention")


class TestCollectedLists(unittest.TestCase):
    def test_imputed_crosscheck_review_is_not_a_reason(self):
        rows = hard_rows()
        rows["equity"]["2023"] = 5_000_000.0  # 明显不平，但权益是补全值
        statuses = {"equity": {"2023": "imputed"}}
        result = build_evidence(make_table(rows, statuses), None)
        self.assertFalse([r for r in result["reasons"]
                          if r["id"] == "balance_identity"])
        reviewed_ids = {entry["id"] for entry in result["reviewed"]}
        self.assertIn("balance_identity", reviewed_ids)

    def test_reviewed_is_not_marked_as_passed(self):
        rows = hard_rows()
        del rows["ocf"]
        result = build_evidence(make_table(rows), None)
        passed_ids = {entry["id"] for entry in result["passed"]}
        reviewed_ids = {entry["id"] for entry in result["reviewed"]}
        self.assertFalse(passed_ids & reviewed_ids & {"cashflow_bridge"})
        self.assertIn("cashflow_bridge", reviewed_ids)

    def test_checklist_dedupes_material_and_records_both_reasons(self):
        result = build_evidence(make_table(hard_rows()), None)
        matches = [entry for entry in result["verify_checklist"]
                   if entry["material"] == "科目余额表（试算平衡表）"]
        # 「科目余额表（试算平衡表）」与「科目余额表（期初、本期发生额、
        # 期末）」是同一份材料，只出现一次。
        self.assertEqual(len(matches), 1, matches)
        self.assertIn("balance_identity", matches[0]["needed_by"])
        self.assertIn("integer_ratio", matches[0]["needed_by"])
        self.assertTrue(matches[0]["how"])

    def test_reviews_are_not_counted_as_passes(self):
        rows = hard_rows()
        del rows["ocf"]
        result = build_evidence(make_table(rows), None)
        self.assertNotIn("cashflow_bridge",
                         {entry["id"] for entry in result["passed"]})


class EvidenceRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.build_server(port=0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, path, body=None, method="POST"):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        if body is None and method == "GET":
            request = urllib.request.Request(url)
        else:
            request = urllib.request.Request(
                url, data=json.dumps(body or {}).encode(), method=method,
                headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_evidence_route_returns_ranked_chain(self):
        status, ingested = self.call("/api/ingest", {"fixture": "growth-trap"})
        self.assertEqual(status, 200)
        status, data = self.call("/api/evidence?dataset_id=" +
                                 ingested["dataset_id"], method="GET")
        self.assertEqual(status, 200)
        self.assertIn(data["verdict"], ("attention", "insufficient", "pass"))
        self.assertIn("reasons", data)
        self.assertIn("passed", data)
        self.assertIn("reviewed", data)
        self.assertIn("verify_checklist", data)
        for index, reason in enumerate(data["reasons"], start=1):
            self.assertEqual(reason["rank"], index)

    def test_report_route_returns_markdown(self):
        status, ingested = self.call("/api/ingest", {"fixture": "growth-trap"})
        self.assertEqual(status, 200)
        status, data = self.call("/api/report?dataset_id=" +
                                 ingested["dataset_id"], method="GET")
        self.assertEqual(status, 200)
        self.assertIn("# 报表合理性判断报告", data["markdown"])
        self.assertIn("## 四、核查清单", data["markdown"])

    def test_unknown_dataset_route_is_404(self):
        for path in ("/api/evidence", "/api/report"):
            status, data = self.call(path + "?dataset_id=nope", method="GET")
            self.assertEqual(status, 404)
            self.assertEqual(data["error"]["code"], "dataset_gone")


if __name__ == "__main__":
    unittest.main()
