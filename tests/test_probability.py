# -*- coding: utf-8 -*-
"""疑似编造概率口径测试：确保 0–95、证据力映射、层级上限与一致性地板。"""
import unittest

from domain.probability import compute_probability


def ev(reasons=(), verdict="pass", level="L1", passed=None, reviewed=None):
    return {
        "verdict": verdict,
        "reasons": [{"strength": s} for s in reasons],
        "data_level": {"level": level},
        "passed": passed or [],
        "reviewed": reviewed or [],
    }


class TestProbability(unittest.TestCase):
    def test_base_only(self):
        r = compute_probability(ev())
        self.assertEqual(r["concern_probability"], 8)
        self.assertEqual(r["level"], "低度关注")

    def test_weak_only_caps_low(self):
        r = compute_probability(ev(["weak", "weak"], passed=[1] * 10))
        self.assertLess(r["concern_probability"], 30)

    def test_strong_weight(self):
        r = compute_probability(ev(["strong", "strong"], passed=[1] * 10))
        self.assertEqual(r["score_breakdown"]["strong_points"], 30)

    def test_hard_floor_85(self):
        r = compute_probability(ev(["hard"], verdict="attention", passed=[1] * 5))
        self.assertGreaterEqual(r["concern_probability"], 85)

    def test_attention_floor_40(self):
        r = compute_probability(ev(["strong", "strong"], verdict="attention", level="L1"))
        self.assertGreaterEqual(r["concern_probability"], 40)

    def test_level_ceiling(self):
        r = compute_probability(ev(["hard"] * 5 + ["strong"] * 5,
                                   verdict="attention", level="L1"))
        self.assertLessEqual(r["concern_probability"], 85)

    def test_cap_95(self):
        r = compute_probability(ev(["hard"] * 10 + ["strong"] * 20,
                                   verdict="attention", level="L3"))
        self.assertLessEqual(r["concern_probability"], 95)

    def test_missing_data_penalty(self):
        r = compute_probability(ev(["strong"], passed=[1] * 3, reviewed=[1] * 7))
        self.assertEqual(r["score_breakdown"]["confidence_factor"], 0.9)

    def test_levels_and_actions(self):
        self.assertEqual(compute_probability(ev())["level"], "低度关注")
        self.assertEqual(compute_probability(ev(["strong", "strong"],
                                                passed=[1] * 10))["level"], "需核实")


if __name__ == "__main__":
    unittest.main()
