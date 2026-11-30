"""Player tracker: every move a player has been part of in this league, all seasons.

Trades (with what went the other way), waiver claims (with the winning bid), free-agent adds,
drops, commissioner moves, and draft picks, from Sleeper's transaction and draft history.

INCLUDE_FAILED_CLAIMS adds waiver claims that didn't go through (Sleeper's record of losing bids).
"""

from __future__ import annotations

from collections import defaultdict

from .store import Store

INCLUDE_FAILED_CLAIMS = False


def _has(store: Store, t: str) -> bool:
    return bool(store.query("SELECT 1 FROM sqlite_master WHERE name=?", (t,)))


def build(store: Store, name_of: dict) -> dict:
    """{"players": {pid: [name, pos]}, "moves": {pid: [move, ...]}}, newest move first.

    A move: ts (ms), season, week, type (trade | waiver | free_agent | commissioner | draft),
    kind (add | drop | draft), to / from (team names), amount (FAAB bid), status
    (complete | failed), and for trades "got": what the player's old team received.
    """
    team = lambda rid: name_of.get(rid) if rid is not None else None
    # this league's seasons only
    mine = " AND league_id IN (SELECT league_id FROM league_season)" if _has(store, "league_season") else ""
    statuses = ("complete", "failed") if INCLUDE_FAILED_CLAIMS else ("complete",)
    txns = store.query(
        f"""SELECT transaction_id, season, week, type, status, COALESCE(status_updated, created) ts
            FROM txn WHERE status IN ({",".join("?" * len(statuses))}){mine}""", statuses)
    txns = [t for t in txns if t["status"] == "complete" or t["type"] == "waiver"]
    moves_of = defaultdict(list)
    for m in store.query("SELECT * FROM txn_move ORDER BY transaction_id, seq"):
        moves_of[m["transaction_id"]].append(m)

    players = {r["player_id"]: [r["full_name"], r["position"]] for r in store.query(
        "SELECT player_id, full_name, position FROM player")}

    def label(m) -> str:
        if m["kind"] == "pick":
            return f"{m['pick_season']} round {m['pick_round']} pick ({team(m['pick_original_roster']) or '?'})"
        if m["kind"] == "faab":
            return f"${m['amount']} FAAB"
        return (players.get(m["player_id"]) or [f"Player {m['player_id']}"])[0]

    out = defaultdict(list)
    for t in txns:
        ms = moves_of.get(t["transaction_id"], [])
        added = {m["player_id"] for m in ms if m["kind"] == "add"}
        for m in ms:
            if not m["player_id"] or m["kind"] not in ("add", "drop"):
                continue
            # a player who moves team to team has a drop row and an add row: one move, the add.
            # A cut made to clear a roster spot in the same deal stays a drop.
            if m["kind"] == "drop" and m["player_id"] in added:
                continue
            mv = {"ts": t["ts"], "season": t["season"], "week": t["week"], "type": t["type"],
                  "kind": m["kind"], "to": team(m["roster_id"]), "from": team(m["from_roster_id"]),
                  "amount": m["amount"] if m["amount"] else None, "status": t["status"]}
            if t["type"] == "trade" and m["kind"] == "add":
                got = [label(x) for x in ms if x["kind"] in ("add", "pick", "faab")
                       and x["roster_id"] == m["from_roster_id"]]
                mv["got"] = got
            out[m["player_id"]].append(mv)

    if _has(store, "draft_pick_made") and _has(store, "draft"):
        for r in store.query(
                """SELECT p.player_id, p.roster_id, p.round, p.draft_slot, p.pick_no, d.season, d.type,
                          d.start_time, d.rounds FROM draft_pick_made p JOIN draft d ON d.draft_id=p.draft_id
                   WHERE p.player_id IS NOT NULL""" + mine.replace("league_id", "d.league_id", 1)):
            out[r["player_id"]].append({
                "ts": r["start_time"], "season": r["season"], "week": None, "type": "draft",
                "kind": "draft", "to": team(r["roster_id"]), "from": None, "amount": None,
                "status": "complete", "pick": f"{r['round']}.{(r['draft_slot'] or 0):02d}",
                "pick_no": r["pick_no"]})

    for pid in out:
        out[pid].sort(key=lambda mv: (mv["ts"] or 0, mv.get("pick_no") or 0), reverse=True)
    return {"players": {pid: players.get(pid) or [f"Player {pid}", None] for pid in out},
            "moves": dict(out)}
