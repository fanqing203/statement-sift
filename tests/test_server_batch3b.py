# -*- coding: utf-8 -*-
"""3B: object-field type guards (P2-8), GET exception fallback (P2-9),
remap config carry-over (P2-11), one job per dataset (P2-7) and the global
job concurrency/history limits (P2-10)."""
import io
import json
import re
import sys
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server

PASTE = ("科目,2023,2024\n营业收入,100,120\n归母净利润,10,12\n"
         "资产总计,200,220\n股东权益合计,100,110\n")


class _ServerCase(unittest.TestCase):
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

    def ingest_paste(self, name="batch3b"):
        status, data = self.call("/api/ingest",
                                 {"content": PASTE, "name": name})
        self.assertEqual(status, 200)
        return data


class BadTypeTest(_ServerCase):
    """P2-8: a truthy non-object must be a 400, never a 500."""

    def test_validate_string_provider_config(self):
        status, data = self.call("/api/provider/validate",
                                 {"provider_config": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")

    def test_ingest_string_config(self):
        status, data = self.call("/api/ingest",
                                 {"content": PASTE, "config": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")

    def test_interpret_string_provider_config(self):
        ingested = self.ingest_paste("badtype-interpret")
        status, data = self.call("/api/ai/interpret", {
            "dataset_id": ingested["dataset_id"], "provider_config": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")

    def test_flags_string_provider_config(self):
        ingested = self.ingest_paste("badtype-flags")
        status, data = self.call("/api/ai/flags", {
            "dataset_id": ingested["dataset_id"], "provider_config": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")

    def test_list_provider_config_rejected(self):
        status, data = self.call("/api/provider/validate",
                                 {"provider_config": ["x"]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")

    def test_absent_provider_config_still_defaults(self):
        status, data = self.call("/api/provider/validate", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])


class GetFallbackTest(_ServerCase):
    """P2-9 / P3-3: an unexpected GET failure answers 500 JSON with a ref and
    keeps the exception text (and stack) server-side."""

    def test_fixture_manifest_exception_returns_json_internal(self):
        stderr = io.StringIO()
        with mock.patch.object(server, "fixture_manifest",
                               side_effect=ValueError("secret-path-/tmp/x")), \
                redirect_stderr(stderr):
            status, data = self.call("/api/fixtures", method="GET")
        self.assertEqual(status, 500)
        self.assertEqual(data["error"]["code"], "internal")
        self.assertRegex(data["error"]["message"],
                         r"^internal error \(ref: [0-9a-f]{8}\)$")
        self.assertNotIn("secret-path", json.dumps(data))
        self.assertNotIn("ValueError", json.dumps(data))
        self.assertIn("ValueError", stderr.getvalue())

    def test_invalid_manifest_file_maps_to_fixture_manifest_broken(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "index.json").write_text("{not json", encoding="utf-8")
            saved = server.FIXTURES
            server.FIXTURES = Path(tmp)
            try:
                with self.assertRaises(server.ApiError) as ctx:
                    server.fixture_manifest()
            finally:
                server.FIXTURES = saved
        self.assertEqual(ctx.exception.status, 500)
        self.assertEqual(ctx.exception.code, "fixture_manifest_broken")


class RemapConfigTest(_ServerCase):
    """P2-11: remap without a config keeps the dataset's cleaning settings."""

    def test_remap_inherits_original_config(self):
        status, ingested = self.call("/api/ingest", {
            "content": PASTE, "name": "remap-cfg",
            "config": {"avg_balances": False, "iqr_k": 2.5}})
        self.assertEqual(status, 200)
        status, remapped = self.call("/api/remap", {
            "dataset_id": ingested["dataset_id"], "user_map": {}})
        self.assertEqual(status, 200)
        self.assertFalse(remapped["config"]["avg_balances"])
        self.assertEqual(remapped["config"]["iqr_k"], 2.5)

    def test_remap_explicit_config_overrides(self):
        ingested = self.ingest_paste("remap-override")
        status, remapped = self.call("/api/remap", {
            "dataset_id": ingested["dataset_id"], "user_map": {},
            "config": {"avg_balances": False}})
        self.assertEqual(status, 200)
        self.assertFalse(remapped["config"]["avg_balances"])

    def test_remap_string_config_rejected(self):
        ingested = self.ingest_paste("remap-badcfg")
        status, data = self.call("/api/remap", {
            "dataset_id": ingested["dataset_id"], "config": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_type")


class JobConcurrencyTest(_ServerCase):
    """P2-7 one live job per dataset; P2-10 two live jobs globally."""

    def wait_until(self, predicate, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.05)
        return False

    def active_jobs(self):
        status, data = self.call("/api/jobs", method="GET")
        self.assertEqual(status, 200)
        return [j for j in data["jobs"] if j["status"] in ("running", "queued")]

    def wait_idle(self):
        return self.wait_until(lambda: not self.active_jobs())

    def _blocking_explain(self, release):
        original = server.ai_module.explain_flag

        def blocking(config, flag):
            release.wait(10)
            return original(config, flag)

        return blocking

    def test_second_job_same_dataset_is_409(self):
        self.assertTrue(self.wait_idle(), "a prior job never finished")
        ingested = self.ingest_paste("one-job")
        dataset_id = ingested["dataset_id"]
        release = threading.Event()
        try:
            with mock.patch.object(server.ai_module, "explain_flag",
                                   side_effect=self._blocking_explain(release)):
                status, first = self.call("/api/ai/flags", {
                    "dataset_id": dataset_id,
                    "provider_config": {"provider": "mock"}})
                self.assertEqual(status, 200)
                status, data = self.call("/api/ai/flags", {
                    "dataset_id": dataset_id,
                    "provider_config": {"provider": "mock"}})
                self.assertEqual(status, 409)
                self.assertEqual(data["error"]["code"], "job_in_progress")
                status, listing = self.call("/api/jobs", method="GET")
                mine = [j for j in listing["jobs"]
                        if j["dataset_id"] == dataset_id]
                self.assertEqual(len(mine), 1)
        finally:
            release.set()
        self.assertTrue(self.wait_until(
            lambda: self.call("/api/jobs/" + first["job_id"], method="GET")[1]
            ["status"] in ("done", "error", "cancelled")))

        status, detail = self.call("/api/jobs/" + first["job_id"],
                                   method="GET")
        self.assertEqual(detail["status"], "done")
        status, recovered = self.call("/api/datasets/" + dataset_id,
                                      method="GET")
        self.assertEqual(len(recovered["flag_explanations"]),
                         len(detail["results"]))
        self.assertEqual([r["id"] for r in recovered["flag_explanations"]],
                         [r["id"] for r in detail["results"]])

        status, record = self.call("/api/export/record",
                                   {"dataset_id": dataset_id})
        self.assertEqual(status, 200)
        section = record["markdown"].split("## 6 · AI flag walkthrough", 1)[1]
        section = section.split("\n## ", 1)[0]
        exported_ids = re.findall(r"^\*\*(.+?)\*\*$", section, re.MULTILINE)
        self.assertEqual(exported_ids, [r["id"] for r in detail["results"]])

    def test_third_live_job_is_429(self):
        self.assertTrue(self.wait_idle(), "a prior job never finished")
        datasets = [self.ingest_paste("limit-%d" % i)["dataset_id"]
                    for i in range(3)]
        release = threading.Event()
        started = []
        try:
            with mock.patch.object(server.ai_module, "explain_flag",
                                   side_effect=self._blocking_explain(release)):
                for dataset_id in datasets[:2]:
                    status, job = self.call("/api/ai/flags", {
                        "dataset_id": dataset_id,
                        "provider_config": {"provider": "mock"}})
                    self.assertEqual(status, 200)
                    started.append(job["job_id"])
                status, data = self.call("/api/ai/flags", {
                    "dataset_id": datasets[2],
                    "provider_config": {"provider": "mock"}})
                self.assertEqual(status, 429)
                self.assertEqual(data["error"]["code"], "too_many_jobs")
                self.assertLessEqual(len(self.active_jobs()), 2)
        finally:
            release.set()
        for job_id in started:
            self.assertTrue(self.wait_until(
                lambda jid=job_id: self.call("/api/jobs/" + jid, method="GET")[1]
                ["status"] in ("done", "error", "cancelled")), job_id)


class JobTrimTest(unittest.TestCase):
    """P2-10: trim by `updated`; a still-live job is cancelled, not deleted."""

    def test_oldest_updated_go_first_and_live_jobs_cancelled(self):
        def job(job_id, status, stamp):
            return {"id": job_id, "status": status, "created": stamp,
                    "updated": stamp, "cancel": False}

        fake = {}
        for i in range(33):
            fake["done%02d" % i] = job("done%02d" % i, "done",
                                       "2026-01-01 00:00:%02d" % i)
        fake["run_a"] = job("run_a", "running", "2025-12-31 23:59:50")
        fake["run_b"] = job("run_b", "queued", "2025-12-31 23:59:51")
        saved = server.JOBS
        server.JOBS = fake
        try:
            server._trim_jobs_locked()
            self.assertEqual(len(fake), 32)
            self.assertIn("run_a", fake)
            self.assertIn("run_b", fake)
            self.assertEqual(fake["run_a"]["status"], "cancelled")
            self.assertTrue(fake["run_a"]["cancel"])
            self.assertEqual(fake["run_b"]["status"], "cancelled")
            self.assertNotIn("done00", fake)
            self.assertNotIn("done02", fake)
            server._trim_jobs_locked()
            self.assertEqual(len(fake), server.MAX_JOBS_KEPT)
        finally:
            server.JOBS = saved


if __name__ == "__main__":
    unittest.main()
