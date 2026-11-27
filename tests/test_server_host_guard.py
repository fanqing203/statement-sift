# -*- coding: utf-8 -*-
"""P1-7: a request whose Host is not this machine must be refused, so a
DNS-rebinding page cannot read jobs, datasets, or exported briefs. A browser
request carrying a foreign Origin must be refused too."""
import json
import sys
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class HostGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.build_server(port=0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, method, path, host, origin=None, body=None):
        """Send a request with an explicit Host header and no redirects."""
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = None
        headers = {}
        if origin is not None:
            headers["Origin"] = origin
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload))
        conn.putrequest(method, path, skip_host=True,
                        skip_accept_encoding=True)
        conn.putheader("Host", host)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders(payload)
        try:
            response = conn.getresponse()
            return response.status, json.loads(response.read().decode())
        finally:
            conn.close()

    def test_malicious_host_blocked_on_get(self):
        status, data = self.request("GET", "/api/jobs", "evil.example.com")
        self.assertEqual(status, 403)
        self.assertEqual(data["error"]["code"], "forbidden_host")

    def test_malicious_host_blocked_on_post(self):
        status, data = self.request("POST", "/api/ingest",
                                    "evil.example.com", body={"fixture": "growth-trap"})
        self.assertEqual(status, 403)
        self.assertEqual(data["error"]["code"], "forbidden_host")

    def test_rebinding_style_host_blocked(self):
        status, data = self.request("GET", "/api/jobs",
                                    "localhost.evil.com:%d" % self.port)
        self.assertEqual(status, 403)
        self.assertEqual(data["error"]["code"], "forbidden_host")

    def test_loopback_hosts_allowed(self):
        for host in ("127.0.0.1:%d" % self.port,
                     "localhost:%d" % self.port):
            status, data = self.request("GET", "/api/health", host)
            self.assertEqual(status, 200, host)
            self.assertTrue(data["ok"])

    def test_missing_host_allowed(self):
        status, data = self.request("GET", "/api/health", "")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_foreign_origin_blocked(self):
        status, data = self.request("GET", "/api/jobs",
                                    "127.0.0.1:%d" % self.port,
                                    origin="http://evil.example.com")
        self.assertEqual(status, 403)
        self.assertEqual(data["error"]["code"], "forbidden_origin")

    def test_matching_origin_allowed(self):
        status, data = self.request("GET", "/api/jobs",
                                    "127.0.0.1:%d" % self.port,
                                    origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(status, 200)
        self.assertIn("jobs", data)


if __name__ == "__main__":
    unittest.main()
