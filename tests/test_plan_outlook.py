"""The Plan's tested inputs: outlook odds and age risk (audit of Dec 2, 2026)."""

import json
import unittest
from pathlib import Path

from dynasty import planner

DATA = Path(__file__).resolve().parent.parent / "dynasty" / "data"


class OutlookOddsTest(unittest.TestCase):
    def setUp(self):
        self.o = json.loads((DATA / "outlook_odds.json").read_text())

    def test_passed_its_check(self):
        c = self.o["check"]
        # pre-registered: next season's lineup rank beats this season's finish rank on held-out seasons
        self.assertTrue(c["passed"])
        self.assertLess(c["brier_lineup_rank"], c["brier_finish_rank"])
        self.assertLess(c["brier_lineup_rank"], c["brier_league_average"])
        self.assertGreater(c["n_test"], 1000)

    def test_shape(self):
        for k in ("half_next", "third_next", "half_two", "third_two"):
            xs = self.o[k]
            self.assertEqual(len(xs), 12)
            self.assertTrue(all(0 < x < 1 for x in xs))
            self.assertTrue(all(a >= b for a, b in zip(xs, xs[1:])), k)   # a worse rank never has better odds
        self.assertTrue(all(n >= 100 for n in self.o["n_next"]))

    def test_lookup_scales_league_size(self):
        self.assertEqual(planner.outlook(1, 12)["rank12"], 1)
        self.assertEqual(planner.outlook(10, 10)["rank12"], 12)
        self.assertEqual(planner.outlook(7, 12)["half_next"], self.o["half_next"][6])


class AgeRiskTest(unittest.TestCase):
    def setUp(self):
        self.r = json.loads((DATA / "age_risk.json").read_text())

    def test_age_used_only_where_it_beat_a_flat_rate(self):
        for k, c in self.r["check"].items():
            self.assertEqual(c["age_curve_used"], c["logloss_age"] < c["logloss_flat"], k)
            pos, hz = k.split("_")
            vals = list(self.r["positions"][pos][hz].values())
            if not c["age_curve_used"]:
                self.assertEqual(len(set(vals)), 1, k)     # flat rate shown

    def test_older_starters_last_less(self):
        rb = self.r["positions"]["RB"]["two"]
        if self.r["check"]["RB_two"]["age_curve_used"]:
            self.assertGreater(rb["23"], rb["28"])
        for pos in ("QB", "RB", "WR", "TE"):
            self.assertTrue(all(0 < v < 1 for v in self.r["positions"][pos]["two"].values()))

    def test_lookup(self):
        r = planner.age_risk("RB", 27.4)
        self.assertEqual(r["two"], self.r["positions"]["RB"]["two"]["27"])
        self.assertIsNone(planner.age_risk("K", 30))
        self.assertIsNone(planner.age_risk("RB", None))


class PlanTextTest(unittest.TestCase):
    def test_no_mixed_source_lines(self):
        """'Stepping up' and 'projected to fall' compared this week's Sleeper projection with next season's
        market projection; the planner no longer makes those comparisons."""
        src = (Path(planner.__file__)).read_text()
        for s in ("Stepping up", "Projected to fall", "CLIFF", "past_cliff"):
            self.assertNotIn(s, src)


if __name__ == "__main__":
    unittest.main()
