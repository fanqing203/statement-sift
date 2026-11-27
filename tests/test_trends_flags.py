# -*- coding: utf-8 -*-
"""Trend/common-size tests and the red-flag scenario matrix, including a full
hand-computed Beneish M-Score check."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from domain.clean import build_table
from domain.redflags import evaluate_flags
from domain.trends import cagr, common_size, trend_block

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def load_table(name):
    content = (FIXTURES / name).read_text(encoding="utf-8")
    table, _ = build_table(content)
    return table


def flag_by_id(flags, flag_id):
    return next(f for f in flags if f.flag_id == flag_id)


class TestTrends(unittest.TestCase):
    def test_cagr_interval_correct(self):
        table = load_table("manufacturer-3yr.csv")
        result = cagr(table, "revenue")
        # 121000/100000 over 2 intervals -> exactly 10%
        self.assertEqual(result["intervals"], 2)
        self.assertAlmostEqual(result["cagr_pct"], 10.0, places=8)

    def test_cagr_sign_change(self):
        table, _ = build_table("科目,2022,2024\n营业收入,-100,200\n"
                               "归母净利润,10,20\n")
        result = cagr(table, "revenue")
        self.assertIsNone(result["cagr_pct"])

    def test_growth_series(self):
        table = load_table("growth-trap.csv")
        block = trend_block(table)
        rev = next(r for r in block["rows"] if r["field"] == "revenue")
        last = rev["growth"][-1]
        self.assertAlmostEqual(last["growth_pct"], 25.0, places=8)

    def test_common_size(self):
        table = load_table("manufacturer-3yr.csv")
        cs = common_size(table)
        cogs = next(r for r in cs["income_vs_revenue"] if r["field"] == "cogs")
        self.assertAlmostEqual(cogs["periods"]["2023"], 60.0, places=8)
        rec = next(r for r in cs["balance_vs_assets"]
                   if r["field"] == "receivables")
        self.assertAlmostEqual(rec["periods"]["2023"], 10.0, places=8)


class TestFlagScenarios(unittest.TestCase):
    def test_growth_trap_triggers(self):
        flags = evaluate_flags(load_table("growth-trap.csv"))
        triggered = {f.flag_id for f in flags if f.triggered}
        self.assertEqual(triggered, {"receivables_vs_revenue", "ocf_below_ni",
                                     "beneish"})

    def test_blue_chip_all_clear(self):
        flags = evaluate_flags(load_table("blue-chip.csv"))
        self.assertFalse(any(f.triggered for f in flags))
        evaluable = [f for f in flags if f.confidence != "not-evaluable"]
        self.assertGreaterEqual(len(evaluable), 6)

    def test_manufacturer_all_clear(self):
        flags = evaluate_flags(load_table("manufacturer-3yr.csv"))
        self.assertFalse(any(f.triggered for f in flags))

    def test_single_period_not_evaluable(self):
        flags = evaluate_flags(load_table("edge-single-period.csv"))
        self.assertEqual(flags[0].flag_id, "insufficient_periods")

    def test_missing_ocf_downgrades(self):
        flags = evaluate_flags(load_table("edge-missing-ocf.csv"))
        ocf_flag = flag_by_id(flags, "ocf_below_ni")
        self.assertEqual(ocf_flag.confidence, "not-evaluable")
        beneish = flag_by_id(flags, "beneish")
        self.assertEqual(beneish.confidence, "not-evaluable")
        self.assertIn("ocf", beneish.evidence.get("missing_inputs", []))

    def test_receivables_gap_evidence(self):
        flags = evaluate_flags(load_table("growth-trap.csv"))
        flag = flag_by_id(flags, "receivables_vs_revenue")
        # receivables 22000->40000 = +81.82%; revenue 120000->150000 = +25%
        self.assertAlmostEqual(flag.evidence["receivables_growth_pct"],
                               81.8181818, places=5)
        self.assertAlmostEqual(flag.evidence["revenue_growth_pct"], 25.0,
                               places=8)
        self.assertTrue(flag.counterfactual["flip_at"].startswith("35.0"))

    def test_negative_ocf_flag(self):
        table, _ = build_table(
            "科目,2023,2024\n营业收入,1000,1200\n归母净利润,100,120\n"
            "经营活动现金流净额,80,-50\n资产总计,2000,2200\n"
            "股东权益合计,1000,1100\n")
        flags = evaluate_flags(table)
        flag = flag_by_id(flags, "negative_ocf_positive_ni")
        self.assertTrue(flag.triggered)


class TestBeneishHandCheck(unittest.TestCase):
    def test_growth_trap_m_score(self):
        """Every component hand-computed from the growth-trap 2023->2024 pair:
        DSRI 1.454545, GMI 1.034483, AQI 0.988372, SGI 1.25, DEPI 0.987179,
        SGAI 1.018182, TATA 0.07, LVGI 1.088415 -> M = -1.5313 (±0.001)."""
        flags = evaluate_flags(load_table("growth-trap.csv"))
        beneish = flag_by_id(flags, "beneish")
        e = beneish.evidence
        self.assertAlmostEqual(e["DSRI"], (40000 / 150000) / (22000 / 120000),
                               places=8)
        self.assertAlmostEqual(e["GMI"], (48000 / 120000) / (58000 / 150000),
                               places=8)
        self.assertAlmostEqual(e["SGI"], 1.25, places=10)
        self.assertAlmostEqual(e["TATA"], (22000 - 8000) / 200000, places=10)
        self.assertAlmostEqual(e["LVGI"],
                               (105000 / 200000) / (82000 / 170000), places=8)
        self.assertAlmostEqual(e["m_score"], -1.5313, places=3)
        self.assertTrue(beneish.triggered)  # -1.53 > -1.78

    def test_counterfactual_tata_flip(self):
        flags = evaluate_flags(load_table("growth-trap.csv"))
        beneish = flag_by_id(flags, "beneish")
        flip = float(beneish.counterfactual["flip_at"])
        # at the flip TATA the score equals the threshold:
        # m - 4.679*(tata - flip) = threshold
        m = beneish.evidence["m_score"]
        tata = beneish.evidence["TATA"]
        self.assertAlmostEqual(m - 4.679 * (tata - flip), -1.78, places=3)


if __name__ == "__main__":
    unittest.main()
