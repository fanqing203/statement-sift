# -*- coding: utf-8 -*-
"""P1-8: Content-Length must be a non-negative number within MAX_BODY.
A negative value used to reach rfile.read(-1), which blocks until EOF and
holds the request thread open indefinitely."""
import json
import sys
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class BodyLengthGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.build_server(port=0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request_with_length(self, raw_length):
        """Send POST /api/ingest with a hand-written Content-Length and no
        body. Returns (status, elapsed seconds, parsed payload)."""
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        started = time.monotonic()
        try:
            conn.putrequest("POST", "/api/ingest", skip_host=True,
                            skip_accept_encoding=True)
            conn.putheader("Host", "127.0.0.1:%d" % self.port)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", raw_length)
            conn.endheaders()
            response = conn.getresponse()
            payload = json.loads(response.read().decode())
            return response.status, time.monotonic() - started, payload
        finally:
            conn.close()

    def test_negative_length_rejected_immediately(self):
        status, elapsed, data = self.request_with_length("-1")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_length")
        self.assertLess(elapsed, 2.0, "negative Content-Length hung the request")

    def test_non_numeric_length_rejected(self):
        status, elapsed, data = self.request_with_length("abc")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_length")
        self.assertLess(elapsed, 2.0)

    def test_oversized_length_rejected(self):
        status, elapsed, data = self.request_with_length(str(server.MAX_BODY + 1))
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_length")

    def test_handler_socket_timeout_set(self):
        self.assertEqual(server.Handler.timeout, 30)


if __name__ == "__main__":
    unittest.main()
