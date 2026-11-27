# -*- coding: utf-8 -*-
"""P1-11: the localhost exemption for plain HTTP must be decided on the parsed
hostname, not a string prefix. 'http://localhost.evil.com' is a remote host."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import provider


class IsLocalTest(unittest.TestCase):
    def test_loopback_hosts_are_local(self):
        for url in ("http://127.0.0.1", "http://127.0.0.1:8162",
                    "http://localhost", "http://localhost:8162",
                    "http://[::1]", "http://[::1]:8162"):
            self.assertTrue(provider._is_local(url), url)

    def test_prefix_lookalikes_are_not_local(self):
        for url in ("http://localhost.evil.com/v1",
                    "http://localhostevil.com/v1",
                    "http://127.0.0.1.attacker.net/v1",
                    "http://127.0.0.1.attacker.net",
                    "http://evil.com/http://localhost"):
            self.assertFalse(provider._is_local(url), url)

    def test_https_is_not_local(self):
        self.assertFalse(provider._is_local("https://localhost:8162"))

    def test_non_http_scheme_is_not_local(self):
        self.assertFalse(provider._is_local("file://127.0.0.1/etc/passwd"))


class ResolveConfigTest(unittest.TestCase):
    def test_lookalike_base_url_rejected(self):
        config = {"provider": "custom", "api_key": "sk-test", "model": "m",
                  "base_url": "http://localhost.evil.com/v1"}
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config(config)
        self.assertEqual(ctx.exception.code, "insecure_base_url")

    def test_lookalike_ip_base_url_rejected(self):
        config = {"provider": "custom", "api_key": "sk-test", "model": "m",
                  "base_url": "http://127.0.0.1.attacker.net/v1"}
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config(config)
        self.assertEqual(ctx.exception.code, "insecure_base_url")

    def test_real_loopback_base_url_accepted(self):
        config = {"provider": "custom", "api_key": "sk-test", "model": "m",
                  "base_url": "http://127.0.0.1:8162/v1"}
        resolved = provider.resolve_config(config)
        self.assertEqual(resolved["url"],
                         "http://127.0.0.1:8162/v1/chat/completions")

    def test_ipv6_loopback_base_url_accepted(self):
        config = {"provider": "custom", "api_key": "sk-test", "model": "m",
                  "base_url": "http://[::1]:8162/v1"}
        resolved = provider.resolve_config(config)
        self.assertEqual(resolved["url"],
                         "http://[::1]:8162/v1/chat/completions")


if __name__ == "__main__":
    unittest.main()
