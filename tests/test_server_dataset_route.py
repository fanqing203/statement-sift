# -*- coding: utf-8 -*-
"""P1-12: GET /api/datasets/<id> lets a refreshed page rebuild its state.
An id that fell out of the in-memory LRU (or died with the process) must
answer 404 with code "dataset_gone" so the UI can say so instead of
pretending the walkthrough succeeded."""
import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class DatasetRouteTest(unittest.TestCase):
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

    def ingest_fixture(self, fixture):
        status, data = self.call("/api/ingest", {"fixture": fixture})
        self.assertEqual(status, 200)
        return data

    def test_dataset_can_be_recovered_for_refresh(self):
        ingested = self.ingest_fixture("growth-trap")
        status, data = self.call("/api/datasets/" + ingested["dataset_id"],
                                 method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(data["dataset_id"], ingested["dataset_id"])
        self.assertEqual(data["name"], ingested["name"])
        self.assertEqual(data["table"], ingested["table"])
        self.assertEqual(data["clean_report"], ingested["clean_report"])
        self.assertIn("revenue", data["fields_present"])
        self.assertIn("periods", data["table"])

    def test_unknown_dataset_is_dataset_gone(self):
        status, data = self.call("/api/datasets/doesnotexist", method="GET")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "dataset_gone")

    def test_evicted_dataset_is_dataset_gone(self):
        first = self.ingest_fixture("growth-trap")
        self.assertEqual(
            self.call("/api/datasets/" + first["dataset_id"], method="GET")[0],
            200)
        # DATASETS keeps 10 entries; the next imports push the first one out.
        for _ in range(10):
            self.ingest_fixture("blue-chip")
        status, data = self.call("/api/datasets/" + first["dataset_id"],
                                 method="GET")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "dataset_gone")


if __name__ == "__main__":
    unittest.main()
