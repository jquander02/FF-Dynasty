import json
import shutil
import tempfile
import unittest
from pathlib import Path

from dynasty import export, picks, planner, teams
from dynasty.store import Store

from fake_sleeper import MY_ROSTER
from test_values import ValuePipelineTest

LINEUP = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF", "BN"]


class PiecesTest(unittest.TestCase):
    def test_best_lineup_uses_flex(self):
        players = [("q", "QB", 20), ("r1", "RB", 15), ("r2", "RB", 14), ("r3", "RB", 13),
                   ("w1", "WR", 16), ("w2", "WR", 9), ("w3", "WR", 12.5), ("t", "TE", 8), ("k", "K", 9)]
        total, used = teams.best_lineup(players, LINEUP)
        self.assertEqual(used, {"q", "r1", "r2", "w1", "w3", "t", "r3"})  # r3 (13) wins the flex over w2 (9)
        self.assertEqual(total, 20 + 15 + 14 + 16 + 12.5 + 8 + 13)

    def test_simulation_orders_teams(self):
        t = {1: {"wins": 0, "ties": 0, "pf": 0, "mean": 70},
             2: {"wins": 0, "ties": 0, "pf": 0, "mean": 110},
             3: {"wins": 0, "ties": 0, "pf": 0, "mean": 110},
             4: {"wins": 5, "ties": 0, "pf": 600, "mean": 150}}
        out = teams_out = picks.simulate_season(t, {}, list(range(6, 15)), 20.0, 2, sims=2000)
        self.assertGreater(out[1]["slots"][1] / 2000, 0.9)   # weakest picks first
        self.assertGreater(out[4]["playoffs"] / 2000, 0.99)
        self.assertEqual(sum(teams_out[2]["slots"]), 2000)

    def test_playoff_finish_rule(self):
        import random
        t = {r: {"wins": 0, "ties": 0, "pf": 0, "mean": 100 + 10 * r} for r in range(1, 13)}
        out = picks.simulate_season(t, {}, [1], 1.0, 6, sims=500, rule="playoff_finish")
        # strongest team nearly always champion -> picks last; the 12th slot is a playoff team
        self.assertGreater(out[12]["slots"][12] / 500, 0.9)
        # non-playoff teams only ever pick 1-6
        self.assertEqual(sum(out[1]["slots"][7:]), 0)
        places = picks.playoff_places([1, 2, 3, 4, 5, 6], {i: 200 - i for i in range(1, 7)}, 0.01, random.Random(1))
        self.assertEqual(places[:2], [1, 2])
        self.assertEqual(sorted(places), [1, 2, 3, 4, 5, 6])

    def test_strength_slots(self):
        out = picks.strength_slots({1: 100, 2: 120, 3: 140}, noise=5, sims=2000)
        self.assertGreater(out[1][1], out[3][1])

    def test_tier_interpolation(self):
        tbl = {("2027", 1, "Early"): 3000, ("2027", 1, "Mid"): 2000, ("2027", 1, "Late"): 1000}
        self.assertAlmostEqual(picks.tier_value(tbl, "2027", 1, 2.5, 12), 3000)
        self.assertAlmostEqual(picks.tier_value(tbl, "2027", 1, 6.5, 12), 2000)
        self.assertGreater(picks.tier_value(tbl, "2027", 1, 1, 12), 3000)
        self.assertLessEqual(picks.tier_value(tbl, "2027", 1, 1, 12), 3450)
        self.assertGreater(picks.tier_value(tbl, "2027", 1, 9, 12), 1000)
        self.assertIsNone(picks.tier_value(tbl, "2028", 1, 5, 12))
        self.assertEqual(picks.tier_value({("2028", 2, None): 900}, "2028", 2, 5, 12), 900)
        # a year priced only by round borrows the nearest year's early/mid/late shape, keeping its average
        tbl2 = {("2027", 1, "Early"): 3000, ("2027", 1, "Mid"): 2000, ("2027", 1, "Late"): 1000, ("2028", 1, None): 1800}
        vals = [picks.borrowed_tier_value(tbl2, "2028", 1, k, 12) for k in range(1, 13)]
        self.assertAlmostEqual(sum(vals) / 12, 1800, places=6)
        self.assertGreater(vals[0], vals[5])
        self.assertGreater(vals[5], vals[11])
        self.assertEqual(picks.borrowed_tier_value({("2029", 1, None): 700}, "2029", 1, 3, 12), 700)   # no shape to borrow
        self.assertEqual(picks.FUTURE_NOISE, 2.5)

    def test_name_parsing(self):
        m = picks.FC_PICK.match("2027 1st (Early)")
        self.assertEqual(m.groups(), ("2027", "1", "Early"))
        m = picks.DP_PICK.match("2027 Mid 2nd")
        self.assertEqual(m.groups(), ("2027", "Mid", "2"))
        m = picks.DP_EXACT.match("2026 Pick 1.01")
        self.assertEqual(m.groups(), ("2026", "1", "01"))

    def test_league_pick_curve(self):
        tmp = Path(tempfile.mkdtemp())
        s = Store(tmp / "c.db")
        s.upsert("draft", [{"draft_id": "d", "player_type": 1, "status": "complete", "season": "2026"}])
        s.upsert("draft_pick_made", [{"draft_id": "d", "pick_no": i, "player_id": f"p{i}"} for i in range(1, 25)])
        s.conn.executescript("CREATE TABLE player_value (snapshot_date TEXT, player_id TEXT, value REAL)")
        s.upsert("player_value", [{"snapshot_date": "2026-10-16", "player_id": f"p{i}",
                                   "value": 6000 * 0.85 ** (i - 1)} for i in range(1, 25)])
        curve = picks.league_pick_curve(s)
        self.assertIsNotNone(curve)
        v1, v12 = picks.curve_value(curve, 1), picks.curve_value(curve, 12)
        self.assertGreater(v1, 3 * v12)
        self.assertGreater(v1, 4000)
        s.close()
        shutil.rmtree(tmp)


class Phase3PipelineTest(ValuePipelineTest):
    def setUp(self):
        super().setUp()
        self.tw = teams.build(self.store)
        self.pk = picks.build(self.store)

    def test_schedule_and_sim(self):
        self.assertEqual(self.pk["simulated_weeks"], 9)      # weeks 6-14
        self.assertEqual(self.pk["schedule_weeks"], 9)
        sim = {r["roster_id"]: r for r in self.q("SELECT * FROM season_sim")}
        self.assertEqual(len(sim), 12)
        self.assertAlmostEqual(sum(r["p_playoffs"] for r in sim.values()), 6.0, places=1)
        self.assertAlmostEqual(sum(r["p_first_pick"] for r in sim.values()), 1.0, places=2)

    def test_windows(self):
        t = {r["roster_id"]: r for r in self.q("SELECT * FROM team_window")}
        self.assertEqual(len(t), 12)
        mine = t[MY_ROSTER]
        self.assertGreater(mine["strength_now"], 0)
        self.assertEqual(mine["rank_now"], 1)  # only roster with projected players in the fixture
        self.assertEqual(mine["window"], "Contend")
        self.assertGreaterEqual(mine["total_assets"], mine["player_value"])

    def test_windows_follow_the_plan(self):
        """Window labels are the Plan's call once the season simulation has run."""
        counts = planner.label_windows(self.store)
        self.assertEqual(sum(counts.values()), 12)
        t = {r["roster_id"]: r["window"] for r in self.q("SELECT roster_id, window FROM team_window")}
        plans = planner.build_all(self.store)
        for rid, p in plans.items():
            self.assertEqual(t[rid], planner.WINDOW[p["strategy"]["key"]])

    def test_pick_values(self):
        rows = self.q("SELECT * FROM pick_value")
        self.assertEqual(len(rows), 108)
        p = [r for r in rows if r["season"] == "2027" and r["round"] == 1 and r["original_roster_id"] == 4][0]
        self.assertEqual(p["owner_roster_id"], 7)
        self.assertGreater(p["value"], 0)  # market values for 2027 1sts exist in the fixture
        odds = json.loads(p["slot_odds"])
        self.assertEqual(len(odds), 12)
        self.assertAlmostEqual(sum(odds), 1.0, places=2)
        # no market value for 2028 in the fixture and no league curve (only 2 rookie picks) -> 0
        later = [r for r in rows if r["season"] == "2028"]
        self.assertTrue(all(r["value"] == 0 for r in later))
        self.assertEqual(self.pk["draft_rule"]["slots"], 12)
        self.assertIn(self.pk["draft_rule"]["rule"], ("reverse_standings", "playoff_finish"))

    def test_plan_and_export(self):
        plan = planner.build(self.store)
        self.assertEqual(plan["roster_id"], MY_ROSTER)
        # the only roster with projected players has the best lineup in both seasons
        self.assertEqual(plan["ranks"], {"rank_now": 1, "rank_next": 1})
        st = plan["strategy"]
        self.assertIn(st["key"], ("contend", "build", "long"))
        self.assertTrue(st["title"] and st["summary"] and len(st["why"]) >= 3)
        seasons = [y["season"] for y in plan["years"]]
        self.assertEqual(len(seasons), 2)
        self.assertEqual(plan["later"]["season"], seasons[-1] + 1)
        for y in plan["years"]:
            self.assertTrue(y["goal"])
            self.assertEqual(y["rank"], 1)
            self.assertIsInstance(y["moves"], list)
        drafts = plan["years"][1]["draft"] + plan["later"]["draft"]
        self.assertTrue(any(d["round"] == 2 for d in drafts))  # 2028 2nd via roster 9
        self.assertTrue(any(p["season"] == "2028" and p["round"] == 2 for p in plan["my_picks"]))
        self.assertTrue(plan["outlook"]["half_next"] > 0.5)    # best lineup -> good odds
        from dynasty.export import public_plan
        pub = public_plan(plan)
        for k in ("buy", "sell", "chips", "sell_kind"):
            self.assertNotIn(k, pub)
        site = self.tmp / "site"
        export.run(self.store, site)
        d = site / "data"
        plans = json.loads((d / "plan.json").read_text())
        self.assertEqual(len(plans), 12)   # every team gets a plan
        self.assertEqual(plans[str(MY_ROSTER)]["roster_id"], MY_ROSTER)
        teams_json = json.loads((d / "teams.json").read_text())
        self.assertTrue(all("window" in t for t in teams_json))
        pj = json.loads((d / "picks.json").read_text())
        self.assertIn("p_top3", pj[0])


class StrategyTest(unittest.TestCase):
    """The call on synthetic leagues: playoff odds and next season's lineup strengths."""

    def pick(self, p, strengths, in_season=True, me=1):
        lg = planner.League.__new__(planner.League)
        rids = list(range(1, len(strengths) + 1))
        lg.n, lg.rids, lg.in_season = len(rids), rids, in_season
        lg.top, lg.build_cut = max(1, round(lg.n / 3)), max(round(lg.n / 3) + 1, round(lg.n * 7 / 12))
        y = 1 if in_season else 0
        lg.strength = {r: [0.0, 0.0] for r in rids}
        for r, s in zip(rids, strengths):
            lg.strength[r][y] = s
        order = sorted(rids, key=lambda r: -lg.strength[r][y])
        lg.order = [[], []]
        lg.order[y] = [lg.strength[r][y] for r in order]
        lg.rank = {r: [0, 0] for r in rids}
        for i, r in enumerate(order, 1):
            lg.rank[r][y] = i
        lg.sim = {me: {"p_playoffs": p, "p_title": 0.1}} if in_season else {}
        return lg._strategy(me)

    def test_calls(self):
        even = [130 - 5 * i for i in range(12)]          # 5 ppg apart: nothing is close
        self.assertEqual(self.pick(0.9, even)["key"], "contend")
        mid = even[:]; mid[0], mid[5] = mid[5], mid[0]   # me 6th next season
        self.assertEqual(self.pick(0.1, mid)["key"], "build")
        low = even[:]; low[0], low[9] = low[9], low[0]   # me 10th
        self.assertEqual(self.pick(0.1, low)["key"], "long")
        self.assertIsNone(self.pick(0.1, low)["close"])
        # offseason: a top-third lineup for the coming season contends
        self.assertEqual(self.pick(None, even, in_season=False)["key"], "contend")

    def test_close_calls(self):
        s = [130 - 5 * i for i in range(12)]
        s[0] = (s[6] + s[7]) / 2 + 0.6     # me 0.6 ppg above the line between 7th and 8th
        got = self.pick(0.05, s)
        self.assertEqual((got["key"], got["close"]), ("build", "long"))
        got = self.pick(0.55, [130 - 5 * i for i in range(12)])
        self.assertEqual(got["key"], "contend")
        self.assertEqual(got["close"], "build" if got["rank_next"] <= 7 else "long")

    def test_rollover_labels(self):
        """From the end of the fantasy season until the league renews, "this season" is the coming one,
        so the season labels don't move when the league renews."""
        reg = {"season": "2026", "season_type": "regular"}
        off = {"season": "2026", "season_type": "off"}
        off_new = {"season": "2027", "season_type": "off"}
        self.assertEqual(planner.base_season(2026, "in_season", reg), (2026, True))
        self.assertEqual(planner.base_season(2026, "complete", off), (2027, False))
        self.assertEqual(planner.base_season(2026, "complete", off_new), (2027, False))
        self.assertEqual(planner.base_season(2027, "pre_draft", off_new), (2027, False))

    def test_lineup_slots(self):
        players = [("q", "QB", 20), ("r1", "RB", 15), ("r2", "RB", 10), ("r3", "RB", 9),
                   ("w1", "WR", 14), ("w2", "WR", 8), ("t", "TE", 7)]
        slots = planner.lineup_slots(players, ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "BN"])
        self.assertEqual([s["label"] for s in slots], ["QB1", "RB1", "RB2", "WR1", "WR2", "TE1", "FLEX"])
        self.assertEqual(slots[-1]["pid"], "r3")
        self.assertAlmostEqual(sum(s["ppg"] for s in slots), teams.best_lineup(players, ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX"])[0])


if __name__ == "__main__":
    unittest.main()
