# -*- coding: utf-8 -*-
"""Gateway and AI-layer tests: config taxonomy, mock interpretation, flag
explanations. No network calls."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import provider
from domain import ai as ai_module
from domain.clean import build_table
from domain.redflags import evaluate_flags

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class TestResolveConfig(unittest.TestCase):
    def test_mock_needs_nothing(self):
        self.assertEqual(provider.resolve_config({"provider": "mock"})["format"],
                         "mock")

    def test_default_is_mock(self):
        self.assertEqual(provider.resolve_config({})["format"], "mock")

    def test_preset_fills_default_model(self):
        resolved = provider.resolve_config({"provider": "kimi",
                                            "api_key": "sk-test-not-real"})
        self.assertTrue(resolved["model"])
        self.assertIn("moonshot", resolved["url"])

    def test_missing_key_rejected(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config({"provider": "gemini"})
        self.assertEqual(ctx.exception.code, "missing_key")

    def test_unknown_provider_rejected(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config({"provider": "nope",
                                     "api_key": "sk-test-not-real"})
        self.assertEqual(ctx.exception.code, "unknown_provider")

    def test_custom_requires_base_url(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config({"provider": "custom",
                                     "api_key": "sk-test-not-real", "model": "m"})
        self.assertEqual(ctx.exception.code, "missing_base_url")

    def test_custom_rejects_plain_http(self):
        with self.assertRaises(provider.ProviderError) as ctx:
            provider.resolve_config({"provider": "custom",
                                     "api_key": "sk-test-not-real", "model": "m",
                                     "base_url": "http://relay.example.com/v1"})
        self.assertEqual(ctx.exception.code, "insecure_base_url")

    def test_custom_allows_localhost_http(self):
        resolved = provider.resolve_config({"provider": "custom",
                                            "api_key": "sk-test-not-real",
                                            "model": "local",
                                            "base_url": "http://127.0.0.1:11434/v1"})
        self.assertTrue(resolved["url"].endswith("/chat/completions"))

    def test_anthropic_native_format(self):
        resolved = provider.resolve_config({"provider": "anthropic",
                                            "api_key": "sk-test-not-real"})
        self.assertEqual(resolved["format"], "anthropic")

    def test_validate_key_never_raises(self):
        result = provider.validate_key({"provider": "openai"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "missing_key")


class TestAiLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        content = (FIXTURES / "growth-trap.csv").read_text(encoding="utf-8")
        cls.table, cls.report = build_table(content)
        cls.flags = [f.to_dict() for f in evaluate_flags(cls.table)]
        cls.bundle = {"name": "growth-trap", "quality": cls.report.to_dict(),
                      "ratios": {}, "dupont": {}, "flags": cls.flags}

    def test_summary_input_carries_flags(self):
        text = ai_module.build_summary_input(self.bundle)
        self.assertIn("beneish", text)
        self.assertIn("TRIGGERED", text)

    def test_system_prompt_forbids_invention(self):
        self.assertIn("never invent", ai_module.SUMMARY_SYSTEM)
        self.assertIn("Never invent", ai_module.FLAG_SYSTEM)

    def test_mock_interpret(self):
        result = ai_module.interpret({"provider": "mock"}, self.bundle)
        self.assertEqual(result["mode"], "mock")
        self.assertIn("mock mode", result["text"])
        self.assertIn("Triggered flags", result["text"])

    def test_mock_flag_explanation(self):
        beneish = next(f for f in self.flags if f["id"] == "beneish")
        row = ai_module.explain_flag({"provider": "mock"}, beneish)
        self.assertEqual(row["mode"], "mock")
        self.assertIn("beneish", row["text"])
        self.assertIn("TATA", row["text"])

    def test_flag_input_serializes_evidence(self):
        beneish = next(f for f in self.flags if f["id"] == "beneish")
        text = ai_module.flag_input(beneish)
        self.assertIn("m_score", text)
        self.assertIn("Counterfactual", text)

    def test_token_estimate(self):
        self.assertGreater(ai_module.estimate_tokens("x" * 300), 50)


if __name__ == "__main__":
    unittest.main()
