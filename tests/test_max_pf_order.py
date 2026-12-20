"""League rule (Dec 13, 2026): from the 2028 rookie draft, teams that miss the playoffs pick in order
of lowest regular-season max PF (Sleeper's potential points); playoff teams as before."""

import random
import tempfile
import unittest
from pathlib import Path

from dynasty import picks
from dynasty.store import Store


class MaxPfRuleTest(unittest.TestCase):
    def test_which_drafts(self):
        self.assertEqual(picks.MAX_PF_FROM, 2028)
        self.assertEqual(picks.rule_for(2027, "playoff_finish"), "playoff_finish")
        self.assertEqual(picks.rule_for(2028, "playoff_finish"), "max_pf")
        self.assertEqual(picks.rule_for("2029", "reverse_standings"), "max_pf")

    def test_season_sim_orders_non_playoff_teams_by_max_pf(self):
        # season over (no weeks left), 2 playoff teams: 1 and 2. Of the rest, 3 has the worse record
        # but the higher max PF, so under max PF team 4 picks first.
        teams = {1: {"wins": 9, "ties": 0, "pf": 1500, "max_pf": 1700, "mean": 120},
                 2: {"wins": 8, "ties": 0, "pf": 1450, "max_pf": 1650, "mean": 115},
                 3: {"wins": 2, "ties": 0, "pf": 1300, "max_pf": 1600, "mean": 100},
                 4: {"wins": 5, "ties": 0, "pf": 1200, "max_pf": 1400, "mean": 95}}
        old = picks.simulate_season(teams, {}, [], 10.0, 2, sims=200, rule="playoff_finish")
        new = picks.simulate_season(teams, {}, [], 10.0, 2, sims=200, rule="max_pf")
        self.assertEqual(old[3]["slots"][1], 200)
        self.assertEqual(new[4]["slots"][1], 200)
        self.assertEqual(new[3]["slots"][2], 200)
        self.assertEqual(sum(new[1]["slots"][3:]), 200)      # playoff teams still pick 3-4

    def test_future_odds(self):
        strength = {r: 100 + 3 * r for r in range(1, 13)}
        out = picks.strength_slots(strength, noise=5.0, sims=4000, rule="max_pf", playoff_teams=6)
        tot = sum(out[1])
        self.assertAlmostEqual(tot, 4000)
        self.assertGreater(out[1][1], out[12][1])          # the weakest is likelier to get the 1.01
        self.assertEqual(sum(out[1]), sum(out[12]))
        self.assertEqual(sum(out[r][1] for r in out), 4000)

    def test_order_once_the_season_is_over(self):
        tmp = tempfile.TemporaryDirectory()
        s = Store(Path(tmp.name) / "t.db")
        s.upsert("league_season", [{"league_id": "L27", "season": "2027", "status": "complete", "playoff_teams": 2}])
        s.upsert("roster", [{"league_id": "L27", "roster_id": r, "wins": w, "ties": 0, "fpts": f, "max_pf": m}
                            for r, w, f, m in ((1, 9, 1500, 1700), (2, 8, 1450, 1650), (3, 2, 1300, 1600), (4, 5, 1200, 1400))])
        # regular-season max PF recorded before the playoffs (Sleeper's total grows through them)
        s.conn.execute(picks.MAX_PF_REG_SCHEMA)
        s.upsert("max_pf_reg", [{"league_id": "L27", "roster_id": r, "max_pf": m}
                                for r, m in ((1, 1600), (2, 1550), (3, 1500), (4, 1350))])
        s.upsert("bracket", [{"league_id": "L27", "bracket": "winners", "round": 1, "matchup": 1, "t1": 1, "t2": 2,
                              "winner": 2, "loser": 1, "place": 1}])
        s.commit()
        got = picks.draft_order_now(s, "L28", "2028", 4, "max_pf")
        self.assertEqual(got, {4: 1, 3: 2, 1: 3, 2: 4})
        s.close()
        tmp.cleanup()

    def test_week15_does_not_overwrite_max_pf_reg(self):
        # During Week 15 playoff games, last_scored_leg is still 14 (< playoff_week_start 15),
        # while Sleeper's live max_pf is already growing: max_pf_reg must stay frozen at Week 14.
        tmp = tempfile.TemporaryDirectory()
        s = Store(Path(tmp.name) / "t.db")
        try:
            s.upsert("league_season", [{"league_id": "L27", "season": "2027", "status": "in_season", "is_current": 1,
                                        "total_rosters": 4, "playoff_teams": 2, "playoff_week_start": 15, "last_scored_leg": 14}])
            s.upsert("roster", [{"league_id": "L27", "roster_id": r, "wins": 5, "losses": 9, "ties": 0, "fpts": 1200, "max_pf": 1999}
                                for r in (1, 2, 3, 4)])
            s.write_frame("team_window", [{"roster_id": r, "strength_now": 100.0, "strength_next": 100.0, "strength_later": 100.0,
                                           "player_value": 1000} for r in (1, 2, 3, 4)])
            s.conn.execute(picks.MAX_PF_REG_SCHEMA)
            s.upsert("max_pf_reg", [{"league_id": "L27", "roster_id": r, "max_pf": 1400 + r * 10} for r in (1, 2, 3, 4)])
            s.snapshot("state/nfl", {"season": "2027", "season_type": "regular", "week": 15})
            s.commit()
            picks.build(s)
            saved = {r["roster_id"]: r["max_pf"] for r in s.query("SELECT roster_id, max_pf FROM max_pf_reg WHERE league_id='L27'")}
            self.assertEqual(saved, {1: 1410, 2: 1420, 3: 1430, 4: 1440})
        finally:
            s.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
