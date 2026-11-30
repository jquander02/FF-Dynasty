import tempfile
import unittest
from pathlib import Path

from dynasty import tracker
from dynasty.store import Store

TEAMS = {1: "Alpha", 2: "Bravo", 3: "Charlie"}


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        s = self.store = Store(Path(self.tmp.name) / "t.db")
        s.upsert("league_season", [{"league_id": "L", "season": "2026"}])
        s.upsert("player", [{"player_id": "p1", "full_name": "Pat One", "position": "WR"},
                            {"player_id": "p2", "full_name": "Sam Two", "position": "RB"}])
        txn = lambda i, typ, ts, status="complete", season="2026", week=3: {
            "transaction_id": i, "league_id": "L", "season": season, "week": week, "type": typ,
            "status": status, "created": ts, "status_updated": ts}
        s.upsert("txn", [txn("w1", "waiver", 1000), txn("t1", "trade", 2000), txn("d1", "free_agent", 3000),
                         txn("f1", "waiver", 4000, status="failed")])
        other = txn("x1", "free_agent", 5000); other["league_id"] = "OTHER"
        s.upsert("txn", [other])
        cols = ("transaction_id", "seq", "kind", "roster_id", "from_roster_id", "player_id", "pick_season",
                "pick_round", "pick_original_roster", "amount")
        full = lambda rows: [{c: r.get(c) for c in cols} for r in rows]
        s.upsert("txn_move", full([
            {"transaction_id": "w1", "seq": 0, "kind": "add", "roster_id": 1, "player_id": "p1", "amount": 37},
            {"transaction_id": "t1", "seq": 0, "kind": "add", "roster_id": 2, "from_roster_id": 1, "player_id": "p1"},
            {"transaction_id": "t1", "seq": 1, "kind": "drop", "roster_id": 1, "player_id": "p1"},
            {"transaction_id": "t1", "seq": 2, "kind": "add", "roster_id": 1, "from_roster_id": 2, "player_id": "p2"},
            {"transaction_id": "t1", "seq": 3, "kind": "pick", "roster_id": 1, "from_roster_id": 2,
             "pick_season": "2027", "pick_round": 2, "pick_original_roster": 2},
            {"transaction_id": "t1", "seq": 4, "kind": "faab", "roster_id": 2, "from_roster_id": 1, "amount": 50},
            {"transaction_id": "t1", "seq": 5, "kind": "drop", "roster_id": 2, "player_id": "p3"},
            {"transaction_id": "d1", "seq": 0, "kind": "drop", "roster_id": 2, "player_id": "p1"},
            {"transaction_id": "f1", "seq": 0, "kind": "add", "roster_id": 3, "player_id": "p1", "amount": 80},
            {"transaction_id": "x1", "seq": 0, "kind": "add", "roster_id": 1, "player_id": "p1"}]))
        s.upsert("draft", [{"draft_id": "dr", "league_id": "L", "season": "2025", "type": "linear",
                            "start_time": 500, "rounds": 4}])
        s.upsert("draft_pick_made", [{"draft_id": "dr", "pick_no": 7, "round": 1, "draft_slot": 7,
                                      "roster_id": 3, "player_id": "p1"}])
        s.commit()

    def build(self, failed: bool) -> dict:
        old = tracker.INCLUDE_FAILED_CLAIMS
        tracker.INCLUDE_FAILED_CLAIMS = failed
        try:
            return tracker.build(self.store, TEAMS)
        finally:
            tracker.INCLUDE_FAILED_CLAIMS = old

    def tearDown(self):
        self.store.close() if hasattr(self.store, "close") else None
        self.tmp.cleanup()

    def test_every_move_newest_first(self):
        r = self.build(failed=False)
        self.assertEqual(r["players"]["p1"], ["Pat One", "WR"])
        p1 = r["moves"]["p1"]
        self.assertEqual([m["type"] for m in p1], ["free_agent", "trade", "waiver", "draft"])
        drop, trade, claim, draft = p1
        self.assertEqual((drop["kind"], drop["to"]), ("drop", "Bravo"))
        # a trade is one move (Sleeper also records a drop row for the player who left)
        self.assertEqual((trade["to"], trade["from"]), ("Bravo", "Alpha"))
        self.assertEqual(trade["got"], ["Sam Two", "2027 round 2 pick (Bravo)"])
        self.assertEqual((claim["to"], claim["amount"]), ("Alpha", 37))
        self.assertEqual((draft["to"], draft["pick"]), ("Charlie", "1.07"))
        # the other side of the trade: Sam went to Alpha, who gave Pat and $50 FAAB
        self.assertEqual(r["moves"]["p2"][0]["got"], ["Pat One", "$50 FAAB"])
        # Bravo cut p3 to make room in the same trade: that stays a drop
        self.assertEqual([(m["type"], m["kind"], m["to"]) for m in r["moves"]["p3"]], [("trade", "drop", "Bravo")])

    def test_failed_claims_only_when_asked(self):
        r = self.build(failed=False)
        self.assertFalse(any(m["status"] == "failed" for m in r["moves"]["p1"]))
        r = self.build(failed=True)
        lost = [m for m in r["moves"]["p1"] if m["status"] == "failed"]
        self.assertEqual([(m["to"], m["amount"]) for m in lost], [("Charlie", 80)])

if __name__ == "__main__":
    unittest.main()
