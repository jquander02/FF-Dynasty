"""Regression tests for the November 2026 audit fixes (pipeline side)."""

import json
import os
import random
import tempfile
import time
import unittest
from pathlib import Path

from dynasty import ingest_sleeper, market, picks, values
from dynasty.sleeper import FOREVER, HOUR, SleeperClient
from dynasty.store import Store

from fake_sleeper import LEAGUE, ME, FakeSleeper, build_routes


class RenewalTest(unittest.TestCase):
    def test_follows_renewed_league(self):
        routes = build_routes()
        new = dict(routes[f"league/{LEAGUE}"], league_id="NEWLG", season="2027", previous_league_id=LEAGUE)
        routes["league/NEWLG"] = new
        routes[f"user/{ME}/leagues/nfl/2027"] = [new]
        fs = FakeSleeper(routes)
        self.assertEqual(ingest_sleeper.follow_renewals(fs, LEAGUE, ME), "NEWLG")
        # no renewal yet: stays put
        self.assertEqual(ingest_sleeper.follow_renewals(FakeSleeper(), LEAGUE, ME), LEAGUE)


class CacheFinalTest(unittest.TestCase):
    def test_permanent_read_refetches_once(self):
        d = tempfile.mkdtemp()
        c = SleeperClient(cache_dir=Path(d))
        c._write_cache("draft/1/picks", [1, 2], HOUR)          # cached while the draft was running
        self.assertIsNotNone(c._read_cache("draft/1/picks", HOUR))
        self.assertIsNone(c._read_cache("draft/1/picks", FOREVER))   # not final: fetch again
        c._write_cache("draft/1/picks", [1, 2, 3], FOREVER)
        self.assertEqual(c._read_cache("draft/1/picks", FOREVER)["body"], [1, 2, 3])


class PlayoffTest(unittest.TestCase):
    def test_fixed_bracket_and_decided_games(self):
        seeds = [1, 2, 3, 4, 5, 6]
        mean = {i: 100.0 for i in seeds}
        # round 1 done: 6 upset 3 and 5 beat 4. Sleeper's bracket is fixed: 1 meets the 4/5 winner
        decided = {(0, frozenset((3, 6))): 6, (0, frozenset((4, 5))): 5,
                   (1, frozenset((1, 5))): 1, (1, frozenset((2, 6))): 6,
                   (2, frozenset((1, 6))): 6}
        places = picks.playoff_places(seeds, mean, 30.0, random.Random(3), decided=decided)
        self.assertEqual(places[:2], [6, 1])       # the champion is known

    def test_finished_season_champion_picks_last(self):
        t = {r: {"wins": 13 - r, "ties": 0, "pf": 0, "mean": 100.0} for r in range(1, 13)}
        decided = {(0, frozenset((3, 6))): 3, (0, frozenset((4, 5))): 4,
                   (1, frozenset((1, 4))): 4, (1, frozenset((2, 3))): 2, (2, frozenset((4, 2))): 4}
        out = picks.simulate_season(t, {}, [], 20.0, 6, sims=300, rule="playoff_finish", decided=decided)
        self.assertEqual(out[4]["titles"], 300)
        self.assertEqual(out[4]["slots"][12], 300)


class MarketTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.s = Store(self.path)

    def tearDown(self):
        self.s.close()
        os.remove(self.path)

    def test_partial_pull_rejected(self):
        self.s.conn.executescript(market.SCHEMA)
        rows = [{"key": f"k{i}", "player_id": str(i), "name": "n", "position": "WR", "value": 100.0, "extra": "{}"}
                for i in range(400)]
        self.s.upsert("market_value", [dict(r, snapshot_date="2026-01-01", source="fantasycalc") for r in rows])
        self.assertEqual(market._store(self.s, "fantasycalc", rows[:100]), -1)
        self.assertGreater(market._store(self.s, "fantasycalc", rows[:390]), 0)


class MarketValueTest(unittest.TestCase):
    W = values.DEFAULT_WEIGHTS

    def test_fallback_chain(self):
        c = values.combine
        self.assertEqual(c(5000.0, 4000.0, 9000.0, self.W, True, False), (5000.0, "fantasycalc"))
        self.assertEqual(c(None, 300.0, 9000.0, self.W, True, False), (300.0, "dynastyprocess"))
        # on neither complete list: worth nothing, whatever the model says
        self.assertEqual(c(None, None, 9000.0, self.W, True, False), (0.0, "none"))
        # no complete market list at all (both down): the model stands in
        self.assertEqual(c(None, None, 9000.0, self.W, False, False, True, False), (9000.0, "model"))
        # a stale DynastyProcess isn't a fallback
        self.assertEqual(c(None, 300.0, 9000.0, self.W, True, False, False, True), (0.0, "none"))
        # the old blend still works when asked for
        old = {"model": 0.6, "fantasycalc": 0.3, "dynastyprocess": 0.1}
        v, src = c(5000.0, 4000.0, 6000.0, old, True, True)
        self.assertEqual(src, "blend")
        self.assertAlmostEqual(v, 0.6 * 6000 + 0.3 * 5000 + 0.1 * 4000)

    def test_history_rebased(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        s = Store(path)
        try:
            s.conn.executescript(values.SCHEMA)
            s.upsert("player_value", [
                {"snapshot_date": "2026-10-01", "player_id": "a", "position": "WR", "value": 7000.0,
                 "overall_rank": 1, "position_rank": 1, "model_scaled": 9000.0, "fc_value": 6000.0,
                 "dp_scaled": 5000.0, "model_raw": 50.0},
                {"snapshot_date": "2026-10-01", "player_id": "b", "position": "WR", "value": 6500.0,
                 "overall_rank": 2, "position_rank": 2, "model_scaled": 6000.0, "fc_value": 6500.0,
                 "dp_scaled": 6200.0, "model_raw": 40.0}])
            s.commit()
            self.assertEqual(values.rebase_history(s, self.W), 1)
            v = {r["player_id"]: r for r in s.query("SELECT * FROM player_value WHERE snapshot_date='2026-10-01'")}
            self.assertEqual((v["a"]["value"], v["b"]["value"]), (6000.0, 6500.0))
            self.assertEqual((v["b"]["overall_rank"], v["a"]["overall_rank"]), (1, 2))
            self.assertEqual(values.rebase_history(s, self.W), 0)   # nothing left to change
        finally:
            s.close()
            os.remove(path)


class TradeMathTest(unittest.TestCase):
    def test_three_team_trade_nets_to_zero(self):
        from dynasty import owners
        sides = [{"got": [{"k": "player", "from": 1, "value": 3000}, {"k": "player", "from": 2, "value": 500}]},
                 {"got": [{"k": "player", "from": 2, "value": 2000}, {"k": "player", "from": 0, "value": 900}]},
                 {"got": [{"k": "player", "from": 0, "value": 1500}, {"k": "player", "from": 0, "value": 700}]}]
        nets = owners._sides_net(sides, lambda a: a["value"], 1.3)
        self.assertAlmostEqual(sum(g - v for g, v in nets), 0.0, places=6)

class SecondAuditTest(unittest.TestCase):
    def test_bracket_seeds(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        s = Store(path)
        try:
            s.upsert("bracket", [
                {"league_id": "L", "bracket": "winners", "round": 1, "matchup": 1, "t1": 5, "t2": 9, "place": None},
                {"league_id": "L", "bracket": "winners", "round": 1, "matchup": 2, "t1": 7, "t2": 3, "place": None},
                {"league_id": "L", "bracket": "winners", "round": 2, "matchup": 3, "t1": 1, "t2": None, "place": None},
                {"league_id": "L", "bracket": "winners", "round": 2, "matchup": 4, "t1": 2, "t2": None, "place": None}])
            s.commit()
            teams = {r: {"wins": w, "pf": 0} for r, w in {1: 11, 2: 10, 5: 9, 7: 8, 3: 7, 9: 6}.items()}
            self.assertEqual(picks.bracket_seeds(s, "L", 6, teams), [1, 2, 5, 7, 3, 9])
        finally:
            s.close()
            os.remove(path)


class ThirdAuditTest(unittest.TestCase):
    def test_league_phase_and_postseason(self):
        from dynasty import nflcal, planner
        lg = {"season": "2026", "status": "in_season", "playoff_week_start": 15, "playoff_teams": 6}
        # In-season regular week 15
        p = nflcal.league_phase(lg, {"season": "2026", "season_type": "regular", "week": 15})
        self.assertTrue(p["in_season"])
        self.assertFalse(p["season_over"])
        # NFL Wild Card round (season_type='post', week=1): fantasy season is over
        p = nflcal.league_phase(lg, {"season": "2026", "season_type": "post", "week": 1})
        self.assertFalse(p["in_season"])
        self.assertTrue(p["season_over"])
        self.assertEqual(planner.base_season(2026, "in_season", {"season": "2026", "season_type": "post", "week": 1}), (2027, False))
        # Week 18 (after Week 17 fantasy final): fantasy season is over
        p = nflcal.league_phase(lg, {"season": "2026", "season_type": "regular", "week": 18})
        self.assertFalse(p["in_season"])
        self.assertTrue(p["season_over"])

    def test_stale_fc_does_not_rewrite_history(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        s = Store(path)
        try:
            s.conn.executescript(market.SCHEMA)
            s.conn.executescript(values.SCHEMA)
            # Stale FantasyCalc (>21 days old) + fresh DynastyProcess
            today = time.strftime("%Y-%m-%d", time.gmtime())
            s.upsert("market_value", [
                {"snapshot_date": "2025-01-01", "source": "fantasycalc", "key": "a", "player_id": "a",
                 "name": "A", "position": "WR", "value": 8000.0, "overall_rank": 1, "position_rank": 1, "extra": "{}"},
                {"snapshot_date": today, "source": "dynastyprocess", "key": "a", "player_id": "a",
                 "name": "A", "position": "WR", "value": 4000.0, "overall_rank": 1, "position_rank": 1,
                 "extra": json.dumps({"scrape_date": today})},
            ])
            s.upsert("player_value", [
                {"snapshot_date": "2025-01-01", "player_id": "a", "position": "WR", "value": 8000.0,
                 "overall_rank": 1, "position_rank": 1, "model_scaled": None, "fc_value": 8000.0,
                 "dp_scaled": 4000.0, "model_raw": None},
            ])
            s.commit()
            out = values.build(s)
            self.assertIn("fantasycalc", out["stale_sources"])
            self.assertIsNone(out["history_rebased"])
            hist = s.query("SELECT value FROM player_value WHERE snapshot_date='2025-01-01' AND player_id='a'")[0]["value"]
            self.assertEqual(hist, 8000.0)
        finally:
            s.close()
            os.remove(path)

    def test_teams_multiple_injured_same_slot_no_overcount(self):
        from dynasty import teams
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        s = Store(path)
        try:
            s.upsert("league_season", [{"league_id": "L", "season": "2026", "is_current": 1,
                                        "roster_positions": json.dumps(["RB", "BN", "BN"])}])
            s.upsert("player", [
                {"player_id": "rb1", "position": "RB", "injury_status": "Out"},
                {"player_id": "rb2", "position": "RB", "injury_status": "Out"},
                {"player_id": "rb3", "position": "RB", "injury_status": None},
            ])
            s.write_frame("player_projection", [
                {"player_id": "rb1", "position": "RB", "age": 24, "ppg_ros": 18.0, "ppg_y1": 18.0, "ppg_y2": 17.0},
                {"player_id": "rb2", "position": "RB", "age": 25, "ppg_ros": 17.0, "ppg_y1": 17.0, "ppg_y2": 16.0},
                {"player_id": "rb3", "position": "RB", "age": 26, "ppg_ros": 8.0, "ppg_y1": 8.0, "ppg_y2": 7.0},
            ])
            s.upsert("roster_snapshot", [
                {"snapshot_date": "2026-10-01", "league_id": "L", "roster_id": 1, "player_id": p, "slot": "bench"}
                for p in ("rb1", "rb2", "rb3")
            ])
            s.commit()
            out = teams.build(s)
            # With 1 RB slot, expected PPG can never exceed the best RB (18.0); exact = 15.73 -> 15.7
            self.assertLessEqual(out[0]["strength_now"], 18.0)
            self.assertAlmostEqual(out[0]["strength_now"], 15.7, places=1)
        finally:
            s.close()
            os.remove(path)

    def test_market_checks_http_status(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        s = Store(path)
        try:
            class BadResp:
                text = "<html>503</html>"
                def raise_for_status(self):
                    raise RuntimeError("503 Service Unavailable")
                def json(self):
                    return []
            res = market.run(s, fetch=lambda url, params=None: BadResp())
            self.assertEqual(res, {"fantasycalc": -1, "dynastyprocess": -1})
        finally:
            s.close()
            os.remove(path)

    def test_sleeper_retries_invalid_json(self):
        class FakeResp:
            def __init__(self, ok):
                self.status_code = 200
                self.content = b"{}" if ok else b"<html>bad</html>"
                self._ok = ok
            def json(self):
                if not self._ok:
                    raise ValueError("bad json")
                return {"ok": True}
        calls = {"n": 0}
        class FakeSess:
            headers = {}
            def get(self, url, timeout=30):
                calls["n"] += 1
                return FakeResp(calls["n"] >= 2)
        c = SleeperClient(session=FakeSess(), min_interval=0.0, retries=2)
        self.assertEqual(c.get("state/nfl", ttl=0), {"ok": True})
        self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
