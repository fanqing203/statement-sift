# -*- coding: utf-8 -*-
"""P0-3: a sign-flipping equity balance collapses average equity to ~0.
DuPont and ROE must report the period as not meaningful — never divide by
zero or emit astronomically large values."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.dupont import decompose
from domain.ratios import compute_ratios


def build(equity_2023):
    content = ("科目,2022,2023\n营业收入,1000,1000\n净利润,100,110\n"
               "资产总计,2000,2000\n股东权益合计,500,%s\n" % equity_2023)
    return build_table(content)


def roe_for(ratios, period):
    return next(r for r in ratios if r.key == "roe" and r.period == period)


class TestDupontDegenerateEquity(unittest.TestCase):
    def test_equity_sign_flip_does_not_raise(self):
        table, _ = build(-500)
        result = decompose(table)                 # must not raise
        self.assertNotIn("2023", [p["period"] for p in result["periods"]])
        note = next(s for s in result["skipped"] if s["period"] == "2023")
        self.assertIn("equity near zero", note["note"])

    def test_equity_sign_flip_roe_is_unavailable(self):
        table, _ = build(-500)
        roe = roe_for(compute_ratios(table), "2023")
        self.assertIsNone(roe.value)
        self.assertEqual(roe.status, "unavailable")
        self.assertIn("near zero", roe.note)

    def test_near_zero_average_equity_is_not_a_huge_ratio(self):
        table, _ = build(-499.998)               # average equity = 0.001
        result = decompose(table)
        self.assertNotIn("2023", [p["period"] for p in result["periods"]])
        roe = roe_for(compute_ratios(table), "2023")
        self.assertIsNone(roe.value)
        self.assertEqual(roe.status, "unavailable")
        self.assertIn("near zero", roe.note)


if __name__ == "__main__":
    unittest.main()
