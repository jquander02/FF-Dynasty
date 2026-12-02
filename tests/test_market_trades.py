import json
import os
import tempfile
import unittest

from dynasty import market_trades, tradeset
from dynasty.store import Store


class FakeClient:
    def __init__(self):
        self.calls = 0
        dyn = {"league_id": "D1", "season": "2026", "name": "x", "total_rosters": 12, "status": "in_season",
               "settings": {"type": 2}, "scoring_settings": {"rec": 1},
               "roster_positions": ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "BN", "BN"]}
        sf = dict(dyn, league_id="S1", roster_positions=["QB", "SUPER_FLEX", "RB", "BN"])
        self.leagues = {"u1": [dyn, sf], "u2": [dyn]}
        self.users = {"D1": [{"user_id": "u1"}, {"user_id": "u2"}, {"user_id": "u3"}]}
        self.txns = {("D1", 2): [{"type": "trade", "status": "complete", "transaction_id": "T1", "leg": 2,
                                  "status_updated": 1790000000000, "roster_ids": [1, 2],
                                  "adds": {"p1": 1, "p2": 2, "p3": 2},
                                  "draft_picks": [{"season": "2027", "round": 1, "roster_id": 2, "owner_id": 1,
                                                   "previous_owner_id": 2}]}]}

    def user_leagues(self, uid, season):
        self.calls += 1
        return self.leagues.get(uid, []) if season == "2026" else []

    def league_users(self, lid, ttl=None):
        self.calls += 1
        return self.users.get(lid, [])

    def transactions(self, lid, w, ttl=None):
        self.calls += 1
        return self.txns.get((lid, w), [])


class CrawlTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.s = Store(self.path)

    def tearDown(self):
        self.s.close()
        os.remove(self.path)

    def test_crawl(self):
        c = FakeClient()
        state = {"season": "2026", "week": 12}
        market_trades.run(self.s, ["u1"], ["2025", "2026"], state, client=c, discover=True)    # discover
        lg = {r["league_id"]: r for r in self.s.query("SELECT * FROM crawl_league")}
        self.assertEqual(lg["D1"]["eligible"], 1)
        self.assertEqual(lg["S1"]["eligible"], 0)          # superflex: not crawled
        out = market_trades.run(self.s, ["u1"], ["2025", "2026"], state, client=c, discover=True)   # trades
        self.assertEqual(out["trades"], 1)
        t = self.s.query("SELECT * FROM market_trade")[0]
        sides = {sd["roster_id"]: sd["got"] for sd in json.loads(t["sides"])}
        self.assertEqual(len(sides[2]), 2)
        self.assertEqual(sides[1][1], {"k": "pick", "season": "2027", "round": 1, "orig": 2})
        users = {r["user_id"] for r in self.s.query("SELECT user_id FROM crawl_user")}
        self.assertIn("u3", users)                           # found through the league's members
        # finished weeks aren't read again
        n = c.calls
        market_trades.run(self.s, ["u1"], ["2025", "2026"], state, client=c, budget=5)
        self.assertLessEqual(c.calls - n, 5)

    def test_capped_by_default(self):
        """Since Dec 2, 2026 the crawl is capped: it keeps reading the leagues it already knows and
        finds no new users or leagues. It also runs slower than the app's own calls."""
        self.assertFalse(market_trades.DISCOVER)
        self.assertGreaterEqual(market_trades.CRAWL_INTERVAL, 0.2)      # at most 300 calls a minute
        c = FakeClient()
        state = {"season": "2026", "week": 12}
        market_trades.run(self.s, ["u1"], ["2025", "2026"], state, client=c, discover=True)   # known leagues
        c.user_leagues = c.league_users = lambda *a, **k: self.fail("discovery while capped")
        before = self.s.query("SELECT COUNT(*) n FROM crawl_league")[0]["n"]
        out = market_trades.run(self.s, ["u1"], ["2025", "2026"], state, client=c)
        self.assertEqual(out["trades"], 1)                                  # known leagues still read
        self.assertEqual(self.s.query("SELECT COUNT(*) n FROM crawl_league")[0]["n"], before)


if __name__ == "__main__":
    unittest.main()
