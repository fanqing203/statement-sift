# -*- coding: utf-8 -*-
"""概率模型配置测试：权重集中配置、版本可追溯、覆盖不影响全局。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from domain.probability import compute_probability
from domain.scoring_model import (DEFAULT_MODEL, get_model, model_path,
                                  model_version, reset_model_cache)


def ev(industry=0, strong=0):
    reasons = [{"strength": "strong", "source": "industry"}] * industry
    reasons += [{"strength": "strong"}] * strong
    return {"verdict": "pass", "data_level": {"level": "L1"},
            "reasons": reasons, "passed": [1] * 10, "reviewed": []}


class TestScoringModel(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("STATEMENT_SIFT_MODEL", None)
        reset_model_cache()

    def test_config_file_loaded(self):
        model = get_model()
        self.assertTrue(model_path().exists())
        with model_path().open(encoding="utf-8") as fh:
            disk = json.load(fh)
        self.assertEqual(model["version"], disk["version"])
        self.assertEqual(model["industry_prior"]["points"], 12)

    def test_industry_weight_is_twelve(self):
        result = compute_probability(ev(industry=1))
        self.assertEqual(result["score_breakdown"]["industry_points"], 12)
        self.assertEqual(result["concern_probability"], 20)

    def test_version_in_report(self):
        self.assertEqual(compute_probability(ev())["model_version"], model_version())

    def test_config_override_without_code_change(self):
        custom = json.loads(json.dumps(DEFAULT_MODEL))
        custom["industry_prior"]["points"] = 20
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.json"
            path.write_text(json.dumps(custom, ensure_ascii=False), encoding="utf-8")
            os.environ["STATEMENT_SIFT_MODEL"] = str(path)
            reset_model_cache()
            result = compute_probability(ev(industry=1))
            self.assertEqual(result["score_breakdown"]["industry_points"], 20)

    def test_returned_copy_does_not_leak(self):
        model = get_model()
        model["industry_prior"]["points"] = -1
        self.assertEqual(get_model()["industry_prior"]["points"], 12)


if __name__ == "__main__":
    unittest.main()
