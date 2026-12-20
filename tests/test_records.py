"""All-time records and head-to-head history (dynasty/records.py)."""

import json
import tempfile
import unittest
from pathlib import Path

from dynasty import records
from dynasty.store import Store


def setup(s: Store):
    s.upsert("league_season", [
        {"league_id": "L25", "season": "2025", "status": "complete", "playoff_week_start": 4, "is_current": 0},
        {"league_id": "L26", "season": "2026", "status": "in_season", "playoff_week_start": 4, "is_current": 1}])
    # four managers; in 2026 user "c" has a different roster id (rosters can be reshuffled)
    rosters = {"L25": {1: "a", 2: "b", 3: "c", 4: "d"}, "L26": {1: "a", 2: "b", 3: "d", 4: "c"}}
    s.upsert("roster", [{"league_id": l, "roster_id": r, "owner_id": u} for l, m in rosters.items() for r, u in m.items()])
    s.upsert("owner", [{"user_id": u, "display_name": u.upper()} for u in "abcd"])
    s.upsert("league_member", [{"league_id": "L26", "user_id": "a", "team_name": "Team A"}])
    m = []

    def game(lid, week, mid, r1, p1, r2, p2):
        m.extend([{"league_id": lid, "week": week, "roster_id": r1, "matchup_id": mid, "points": p1},
                  {"league_id": lid, "week": week, "roster_id": r2, "matchup_id": mid, "points": p2}])
    # 2025: weeks 1-3 regular, week 4-5 playoffs (top 2 play a title game in week 5 after byes)
    game("L25", 1, 1, 1, 100, 2, 90); game("L25", 1, 2, 3, 80, 4, 80)          # a beats b; c-d tie
    game("L25", 2, 1, 1, 110, 3, 120); game("L25", 2, 2, 2, 95, 4, 70)         # c beats a; b beats d
    game("L25", 3, 1, 1, 130, 4, 60); game("L25", 3, 2, 2, 100, 3, 99)         # a beats d; b beats c
    m.extend([{"league_id": "L25", "week": 4, "roster_id": r, "matchup_id": None, "points": p}
              for r, p in ((1, 120), (2, 110), (3, 90), (4, 95))])
    m.extend([{"league_id": "L25", "week": 5, "roster_id": r, "matchup_id": None, "points": p}
              for r, p in ((1, 140), (2, 141), (3, 100), (4, 90))])
    # 2026: weeks 1-2 played, week 3 under way (the current week): not counted
    game("L26", 1, 1, 1, 105, 2, 100)                    # a beats b again
    game("L26", 1, 2, 3, 90, 4, 110)                     # roster 4 is user c: c beats d
    game("L26", 2, 1, 1, 80, 4, 95)                      # c beats a
    game("L26", 2, 2, 2, 100, 3, 100)                    # b-d tie
    game("L26", 3, 1, 1, 50, 2, 10)                      # current week: not over
    s.upsert("matchup", m)
    s.upsert("bracket", [
        {"league_id": "L25", "bracket": "winners", "round": 1, "matchup": 1, "t1": 1, "t2": 3, "winner": 1, "loser": 3, "place": None},
        {"league_id": "L25", "bracket": "winners", "round": 2, "matchup": 2, "t1": 1, "t2": 2, "winner": 2, "loser": 1, "place": 1},
        {"league_id": "L25", "bracket": "winners", "round": 2, "matchup": 3, "t1": 3, "t2": 4, "winner": 3, "loser": 4, "place": 3}])
    s.upsert("raw_snapshot", [{"endpoint": "state/nfl", "body": json.dumps({"season": "2026", "week": 3, "season_type": "regular"})}])
    s.commit()


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / "t.db")
        setup(self.s)
        self.r = records.build(self.s)
        self.m = {x["user_id"]: x for x in self.r["managers"]}

    def tearDown(self):
        self.s.close()
        self.tmp.cleanup()

    def test_games(self):
        g = records.games(self.s)
        self.assertEqual(sum(x["kind"] == "regular" for x in g), 10)     # 6 in 2025, 4 in 2026 (week 3 not over)
        self.assertEqual(sum(x["kind"] == "playoff" for x in g), 2)      # 3rd-place game left out

    def test_all_time_and_seasons(self):
        a = self.m["a"]
        # 2025: W b, L c, W d; playoffs W c, L b (title). 2026: W b, L c
        self.assertEqual((a["regular"]["w"], a["regular"]["l"], a["regular"]["t"]), (3, 2, 0))
        self.assertEqual((a["playoff"]["w"], a["playoff"]["l"]), (1, 1))
        self.assertEqual(a["seasons"]["2026"]["w"], 1)
        self.assertEqual(a["team"], "Team A")
        self.assertEqual(self.m["b"]["titles"], ["2025"])
        self.assertEqual(self.m["a"]["titles"], [])
        c = self.m["c"]           # followed across a roster-id change
        self.assertEqual((c["all"]["w"], c["all"]["l"], c["all"]["t"]), (3, 2, 1))
        self.assertEqual(c["roster_id"], 4)

    def test_head_to_head(self):
        h = self.r["h2h"]
        self.assertEqual((h["a"]["b"]["rec"]["w"], h["a"]["b"]["rec"]["l"]), (2, 1))   # 2 regular wins, title-game loss
        self.assertEqual((h["b"]["a"]["rec"]["w"], h["b"]["a"]["rec"]["l"]), (1, 2))
        self.assertEqual([g["kind"] for g in h["a"]["b"]["games"]], ["regular", "playoff", "regular"])
        self.assertEqual(h["c"]["d"]["rec"]["t"], 1)
        self.assertEqual(h["c"]["d"]["rec"]["w"], 1)

    def test_parts_of_the_season(self):
        self.assertEqual([(p["from"], p["to"]) for p in self.r["parts"]], [(1, 1), (2, 2), (3, 3)])
        self.assertEqual(records._parts(14), [("early", 1, 5), ("middle", 6, 10), ("late", 11, 14)])
        a = self.m["a"]["parts"]
        self.assertEqual((a["early"]["w"], a["middle"]["l"], a["late"]["w"]), (2, 2, 1))

    def test_notable(self):
        n = self.r["notable"]
        self.assertEqual(n["high"][0]["pts"], 141)
        self.assertEqual(n["blowouts"][0]["margin"], 70)
        self.assertEqual(n["closest"][0]["margin"], 0)

    def test_nfl_postseason_keeps_full_season(self):
        # During NFL Wild Card week (season_type='post', week=1), the entire 2026 season counts
        self.s.upsert("raw_snapshot", [{"endpoint": "state/nfl", "body": json.dumps({"season": "2026", "week": 1, "season_type": "post"})}])
        self.s.commit()
        g = records.games(self.s)
        self.assertEqual(sum(x["season"] == "2026" for x in g), 5)

    def test_playoff_tiebreak_does_not_inflate_points(self):
        # Playoff game tied in points decided by Sleeper's tiebreak must not add 0.01 to pf/pa
        self.s.upsert("matchup", [{"league_id": "L25", "week": 4, "roster_id": 1, "matchup_id": None, "points": 100.0},
                                  {"league_id": "L25", "week": 4, "roster_id": 3, "matchup_id": None, "points": 100.0}])
        self.s.commit()
        r = records.build(self.s)
        a = {x["user_id"]: x for x in r["managers"]}["a"]
        self.assertEqual(a["playoff"]["w"], 1)
        self.assertEqual(a["playoff"]["pf"], 240.0)
        self.assertEqual(a["playoff"]["pa"], 241.0)


if __name__ == "__main__":
    unittest.main()
