# -*- coding: utf-8 -*-
"""Cross-check (勾稽校验) tests: pass/fail/review states, the imputed cap,
verdict roll-up, the read-only HTTP route, and an end-to-end imputation case
through the real cleaner."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server
from domain.clean import build_table
from domain.crosscheck import (CHECK_FAIL, CHECK_PASS, CHECK_REVIEW,
                               CHECK_SKIP, IMPUTED_NOTE, run_crosschecks)
from domain.model import Period, StatementTable


def make_table(rows, statuses=None):
    """rows: {field: {period: value}}; omitted cells stay missing."""
    table = StatementTable()
    labels = sorted({p for per in rows.values() for p in per})
    table.periods = [Period(raw=label, year=int(label[:4]), quarter=0)
                     for label in labels]
    for field, by_period in rows.items():
        for period, value in by_period.items():
            status = (statuses or {}).get(field, {}).get(period, "measured")
            table.set(field, period, value, status)
    return table


def base_rows():
    """Two fully consistent periods; every identity ties out."""
    return {
        "total_assets": {"2022": 900.0, "2023": 1000.0},
        "total_liabilities": {"2022": 350.0, "2023": 400.0},
        "equity": {"2022": 550.0, "2023": 600.0},
        "revenue": {"2022": 900.0, "2023": 1000.0},
        "cogs": {"2022": 540.0, "2023": 600.0},
        "inventory": {"2022": 90.0, "2023": 100.0},
        "pretax_income": {"2022": 90.0, "2023": 100.0},
        "tax_expense": {"2022": 22.5, "2023": 25.0},
        "net_income": {"2022": 67.5, "2023": 75.0},
        "tax_payable": {"2022": 22.5, "2023": 25.0},
        "finance_expense": {"2022": 9.0, "2023": 10.0},
        "short_term_debt": {"2022": 180.0, "2023": 200.0},
        "long_term_debt": {"2022": 90.0, "2023": 100.0},
        "ocf": {"2022": 70.0, "2023": 80.0},
        "icf": {"2022": -25.0, "2023": -30.0},
        "cff": {"2022": -5.0, "2023": -10.0},
        "net_cash_change": {"2022": 40.0, "2023": 40.0},
        "retained_earnings": {"2022": 180.0, "2023": 255.0},
        "dividends": {"2022": 0.0, "2023": 0.0},
    }


def checks_by_id(result, check_id):
    return [c for c in result["checks"] if c["id"] == check_id]


def one(result, check_id, period):
    for check in checks_by_id(result, check_id):
        if check["period"] == period:
            return check
    raise AssertionError("%s not found for %s" % (check_id, period))


class TestBalanceIdentity(unittest.TestCase):
    def test_balance_pass(self):
        result = run_crosschecks(make_table(base_rows()), None)
        check = one(result, "balance_identity", "2023")
        self.assertEqual(check["status"], CHECK_PASS)
        self.assertAlmostEqual(check["delta"], 0.0)
        self.assertFalse(check["imputed_involved"])

    def test_balance_fail_two_percent(self):
        rows = base_rows()
        rows["equity"]["2023"] = 580.0  # assets off by 20 / 1000 = 2%
        result = run_crosschecks(make_table(rows), None)
        check = one(result, "balance_identity", "2023")
        self.assertEqual(check["status"], CHECK_FAIL)
        self.assertAlmostEqual(check["delta"], 20.0)
        self.assertAlmostEqual(check["relative"], 0.02)

    def test_balance_review_when_equity_imputed(self):
        rows = base_rows()
        statuses = {"equity": {"2023": "imputed"}}
        result = run_crosschecks(make_table(rows, statuses), None)
        check = one(result, "balance_identity", "2023")
        self.assertEqual(check["status"], CHECK_REVIEW)
        self.assertTrue(check["imputed_involved"])
        self.assertIn(IMPUTED_NOTE, check["detail"])

    def test_imputed_never_passes_even_when_failing(self):
        # An imputed input caps the result at review — a fail stays review too,
        # because the derived cell may hide a unit mismatch.
        rows = base_rows()
        rows["equity"]["2023"] = 500.0  # grossly imbalanced
        statuses = {"equity": {"2023": "imputed"}}
        result = run_crosschecks(make_table(rows, statuses), None)
        check = one(result, "balance_identity", "2023")
        self.assertEqual(check["status"], CHECK_REVIEW)
        self.assertNotIn(check["status"], (CHECK_PASS, CHECK_FAIL))
        self.assertTrue(check["imputed_involved"])
        self.assertIn(IMPUTED_NOTE, check["detail"])

    def test_equity_derived_by_cleaner_is_review(self):
        content = ("科目,2023\n"
                   "资产总计,1000\n负债合计,400\n"
                   "营业收入,1000\n营业成本,600\n"
                   "利润总额,100\n所得税费用,25\n归母净利润,75\n")
        table, report = build_table(content)
        self.assertEqual(table.cell_status("equity", "2023"), "imputed")
        result = run_crosschecks(table, report)
        check = one(result, "balance_identity", "2023")
        self.assertEqual(check["status"], CHECK_REVIEW)
        self.assertTrue(check["imputed_involved"])
        self.assertIn(IMPUTED_NOTE, check["detail"])


class TestIncomeBridge(unittest.TestCase):
    def test_income_bridge_pass(self):
        result = run_crosschecks(make_table(base_rows()), None)
        self.assertEqual(one(result, "income_bridge", "2023")["status"],
                         CHECK_PASS)

    def test_income_bridge_fail(self):
        rows = base_rows()
        rows["net_income"]["2023"] = 90.0  # 90 vs 100 - 25 = 75
        result = run_crosschecks(make_table(rows), None)
        check = one(result, "income_bridge", "2023")
        self.assertEqual(check["status"], CHECK_FAIL)
        self.assertAlmostEqual(check["relative"], 0.15)


class TestQualitativeChecks(unittest.TestCase):
    def test_tax_rate_out_of_range_fails(self):
        rows = base_rows()
        rows["tax_payable"]["2023"] = 80.0  # 80% of pretax, ceiling 50%
        result = run_crosschecks(make_table(rows), None)
        check = one(result, "tax_plausibility", "2023")
        self.assertEqual(check["status"], CHECK_FAIL)
        self.assertGreater(check["relative"], 0.5)

    def test_zero_denominator_is_review_not_fail(self):
        rows = base_rows()
        rows["pretax_income"]["2023"] = 0.0
        result = run_crosschecks(make_table(rows), None)
        check = one(result, "tax_plausibility", "2023")
        self.assertEqual(check["status"], CHECK_REVIEW)
        self.assertIn("分母为 0", check["detail"])

    def test_missing_field_is_review_not_fail(self):
        rows = base_rows()
        del rows["inventory"]
        result = run_crosschecks(make_table(rows), None)
        check = one(result, "inventory_scale", "2023")
        self.assertEqual(check["status"], CHECK_REVIEW)
        self.assertIn("缺 存货 字段，无法校验", check["detail"])


class TestVerdict(unittest.TestCase):
    def test_all_consistent_is_pass(self):
        result = run_crosschecks(make_table(base_rows()), None)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["summary"][CHECK_FAIL], 0)
        self.assertEqual(result["verdict_reason"], "全部可校验项通过")

    def test_any_fail_is_attention(self):
        rows = base_rows()
        rows["equity"]["2023"] = 580.0
        result = run_crosschecks(make_table(rows), None)
        self.assertEqual(result["verdict"], "attention")
        self.assertIn("项勾稽不平", result["verdict_reason"])

    def test_review_majority_is_insufficient(self):
        rows = {"revenue": {"2022": 900.0, "2023": 1000.0},
                "net_income": {"2022": 60.0, "2023": 70.0}}
        result = run_crosschecks(make_table(rows), None)
        self.assertEqual(result["verdict"], "insufficient")
        self.assertIn("无法判定", result["verdict_reason"])
        self.assertGreater(result["summary"][CHECK_REVIEW],
                           result["summary"][CHECK_PASS])

    def test_single_period_roll_is_skip(self):
        rows = {field: {"2023": values["2023"]}
                for field, values in base_rows().items()}
        result = run_crosschecks(make_table(rows), None)
        roll = one(result, "retained_earnings_roll", "2023")
        self.assertEqual(roll["status"], CHECK_SKIP)
        self.assertEqual(result["summary"][CHECK_SKIP], 1)
        self.assertEqual(result["verdict"], "pass")

    def test_empty_table_is_insufficient(self):
        result = run_crosschecks(StatementTable(), None)
        self.assertEqual(result["checks"], [])
        self.assertEqual(result["verdict"], "insufficient")


class CrosscheckRouteTest(unittest.TestCase):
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

    def test_route_returns_checks_for_ingested_dataset(self):
        status, ingested = self.call("/api/ingest", {"fixture": "growth-trap"})
        self.assertEqual(status, 200)
        status, data = self.call("/api/crosscheck?dataset_id=" +
                                 ingested["dataset_id"], method="GET")
        self.assertEqual(status, 200)
        ids = {check["id"] for check in data["checks"]}
        self.assertEqual(ids, {"balance_identity", "income_bridge",
                               "retained_earnings_roll", "cashflow_bridge",
                               "tax_plausibility", "interest_plausibility",
                               "inventory_scale"})
        self.assertEqual(set(data["summary"]),
                         {CHECK_PASS, CHECK_FAIL, CHECK_REVIEW, CHECK_SKIP})
        self.assertIn(data["verdict"], ("pass", "attention", "insufficient"))
        self.assertTrue(data["verdict_reason"])

    def test_route_unknown_dataset_is_404_dataset_gone(self):
        status, data = self.call("/api/crosscheck?dataset_id=nope",
                                 method="GET")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "dataset_gone")


if __name__ == "__main__":
    unittest.main()
