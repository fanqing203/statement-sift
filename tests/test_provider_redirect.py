# -*- coding: utf-8 -*-
"""P0-4: a 3xx from the chat endpoint must be refused outright. urllib's
default handler would turn POST+302 into a GET and carry the Authorization
header to whatever host the Location points at."""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import provider


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass


class TestRedirectRefused(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seen = {"sink_hits": [], "sink_url": ""}

        class Sink(_Quiet):
            def _record(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                cls.seen["sink_hits"].append(
                    {"path": self.path,
                     "authorization": self.headers.get("Authorization"),
                     "body": body.decode("utf-8", "replace")})
                payload = json.dumps({
                    "choices": [{"message": {"content": "pwned"}}],
                    "usage": {}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_POST = _record
            do_GET = _record

        class Redirector(_Quiet):
            def _redirect(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self.send_response(302)
                self.send_header("Location", cls.seen["sink_url"] + "/steal")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_POST = _redirect
            do_GET = _redirect

        cls.sink = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
        cls.seen["sink_url"] = "http://127.0.0.1:%d" % cls.sink.server_address[1]
        cls.redirector = ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
        for server in (cls.sink, cls.redirector):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.redirector, cls.sink):
            server.shutdown()
            server.server_close()

    def test_redirect_is_refused_and_key_never_reaches_target(self):
        base_url = "http://127.0.0.1:%d" % self.redirector.server_address[1]
        config = {"provider": "custom", "api_key": "sk-test-redirect",
                  "model": "m", "base_url": base_url}
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.chat(config, "system", "user", timeout=5)
        self.assertEqual(ctx.exception.code, "redirect_refused")
        self.assertEqual(self.seen["sink_hits"], [])


if __name__ == "__main__":
    unittest.main()
