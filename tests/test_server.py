# -*- coding: utf-8 -*-
"""API integration tests over a live in-process server (mock provider only)."""
import json
import sys
import threading
import time
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.build_server(port=0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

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

    def ingest_fixture(self, fixture="growth-trap"):
        status, data = self.call("/api/ingest", {"fixture": fixture})
        self.assertEqual(status, 200)
        return data

    def test_health(self):
        status, data = self.call("/api/health", method="GET")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_fixtures_listed_without_paths(self):
        status, data = self.call("/api/fixtures", method="GET")
        self.assertEqual(status, 200)
        ids = [f["id"] for f in data["fixtures"]]
        self.assertIn("growth-trap", ids)
        self.assertNotIn("file", data["fixtures"][0])

    def test_full_pipeline(self):
        data = self.ingest_fixture()
        did = data["dataset_id"]
        self.assertTrue(data["synthetic"])
        self.assertEqual([p["label"] for p in data["table"]["periods"]],
                         ["2021", "2022", "2023", "2024"])
        self.assertIn("revenue", data["fields_present"])

        status, ratios = self.call("/api/ratios", {"dataset_id": did})
        self.assertEqual(status, 200)
        self.assertIn("profitability", ratios["families"])

        status, dupont = self.call("/api/dupont", {"dataset_id": did})
        self.assertEqual(status, 200)
        self.assertTrue(dupont["available"])

        status, trends = self.call("/api/trends", {"dataset_id": did})
        self.assertEqual(status, 200)
        self.assertTrue(trends["trends"]["available"])

        status, flags = self.call("/api/flags", {"dataset_id": did})
        self.assertEqual(status, 200)
        self.assertEqual(flags["triggered"], 3)

        status, record = self.call("/api/export/record", {"dataset_id": did})
        self.assertEqual(status, 200)
        self.assertIn("财报分析决策简报", record["markdown"])
        self.assertIn("演示用合成数据", record["markdown"])
        self.assertIn("<html", record["html"])

    def test_paste_content(self):
        status, data = self.call("/api/ingest", {
            "content": "科目,2023,2024\n营业收入,100,120\n归母净利润,10,12\n"
                       "资产总计,200,220\n股东权益合计,100,110\n",
            "name": "pasted"})
        self.assertEqual(status, 200)
        self.assertEqual(len(data["table"]["periods"]), 2)

    def test_remap_reingests(self):
        data = self.ingest_fixture("manufacturer")
        status, remapped = self.call("/api/remap", {
            "dataset_id": data["dataset_id"], "user_map": {}})
        self.assertEqual(status, 200)
        self.assertNotEqual(remapped["dataset_id"], data["dataset_id"])

    def test_mock_interpret(self):
        data = self.ingest_fixture("blue-chip")
        status, result = self.call("/api/ai/interpret", {
            "dataset_id": data["dataset_id"],
            "provider_config": {"provider": "mock"}})
        self.assertEqual(status, 200)
        self.assertEqual(result["mode"], "mock")
        self.assertIn("No red-flag rule triggered", result["text"])

    def test_mock_flags_job(self):
        data = self.ingest_fixture()
        status, job = self.call("/api/ai/flags", {
            "dataset_id": data["dataset_id"],
            "provider_config": {"provider": "mock"}})
        self.assertEqual(status, 200)
        for _ in range(60):
            status, info = self.call("/api/jobs/%s" % job["job_id"], method="GET")
            if info["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        self.assertEqual(info["status"], "done")
        self.assertTrue(info["results"])

    def test_validate_missing_key(self):
        status, data = self.call("/api/provider/validate",
                                 {"provider_config": {"provider": "glm"}})
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "missing_key")

    def test_empty_input_rejected(self):
        status, data = self.call("/api/ingest", {"content": ""})
        self.assertEqual(status, 422)

    def test_no_period_rejected(self):
        status, data = self.call("/api/ingest",
                                 {"content": "a,b\nfoo,bar\n"})
        self.assertEqual(status, 422)

    def test_dataset_missing(self):
        status, data = self.call("/api/ratios", {"dataset_id": "nope"})
        self.assertEqual(status, 404)

    def test_bad_json(self):
        url = "http://127.0.0.1:%d/api/ingest" % self.port
        request = urllib.request.Request(url, data=b"not json",
                                         headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(request)
            self.fail("expected 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)

    def test_static_index(self):
        url = "http://127.0.0.1:%d/" % self.port
        with urllib.request.urlopen(url) as response:
            self.assertIn("Statement Sift", response.read().decode())

    def test_path_traversal_blocked(self):
        url = "http://127.0.0.1:%d/../server.py" % self.port
        try:
            with urllib.request.urlopen(url) as response:
                self.assertNotIn("BaseHTTPRequestHandler",
                                 response.read().decode())
        except urllib.error.HTTPError as exc:
            self.assertIn(exc.code, (403, 404))


if __name__ == "__main__":
    unittest.main()
