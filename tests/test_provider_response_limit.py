# -*- coding: utf-8 -*-
"""P2-12: a custom endpoint must not be able to exhaust memory with a huge
response body. Content-Length is checked before reading and unknown-length
bodies are cut off once the running total passes the ceiling."""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import provider


class _Quiet(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _drain(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)

    def do_POST(self):
        self._drain()
        if "/huge-declared" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(5 * 1024 * 1024))
            self.end_headers()
            return
        if "/huge-stream" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            block = b"a" * 65536
            try:
                for _ in range(48):  # 3MB with no Content-Length
                    self.wfile.write(block)
            except OSError:
                pass
            return
        payload = json.dumps({
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class ResponseSizeLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stub = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
        cls.base_url = "http://127.0.0.1:%d/v1" % cls.stub.server_address[1]
        threading.Thread(target=cls.stub.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.stub.shutdown()
        cls.stub.server_close()

    def config(self, path):
        return {"provider": "custom", "api_key": "sk-test", "model": "m",
                "base_url": self.base_url + path}

    def test_declared_oversize_aborts_before_reading(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.chat(self.config("/huge-declared"), "s", "u", timeout=5)
        self.assertEqual(ctx.exception.code, "response_too_large")

    def test_streaming_oversize_aborts_mid_read(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.chat(self.config("/huge-stream"), "s", "u", timeout=10)
        self.assertEqual(ctx.exception.code, "response_too_large")

    def test_normal_response_still_parsed(self):
        result = provider.chat(self.config("/normal"), "s", "u", timeout=5)
        self.assertEqual(result["text"], "ok")


if __name__ == "__main__":
    unittest.main()
