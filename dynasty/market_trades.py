"""Collects real dynasty trades from Sleeper leagues beyond this one, for studying how trades are
priced and who wins them (dynasty/tradeset.py exports them; see README "Trade model study").

Starting from this league's managers, it walks outward: each user's dynasty leagues, each such
league's members, their leagues, and so on (breadth first, capped). From leagues like this one
(dynasty, 1 QB, 10-14 teams) it reads every week's transactions and keeps the completed trades.
Each run spends at most `budget` API calls and carries on next run; responses aren't cached on
disk (progress lives in the database), so the crawl doesn't bloat the Actions cache.
"""

from __future__ import annotations

import json
import logging

from .sleeper import SleeperClient
from .store import Store

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS crawl_user (user_id TEXT PRIMARY KEY, depth INTEGER, expanded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS crawl_league (
    league_id TEXT PRIMARY KEY, season TEXT, name TEXT, league_type INTEGER, teams INTEGER,
    qb_slots INTEGER, starters INTEGER, roster_size INTEGER, te_prem REAL, ppr REAL, status TEXT,
    depth INTEGER, eligible INTEGER, next_week INTEGER DEFAULT 0, users_done INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS market_trade (
    transaction_id TEXT PRIMARY KEY, league_id TEXT, season TEXT, week INTEGER, ts INTEGER,
    sides TEXT    -- JSON [{roster_id, got: [{k:player,id} | {k:pick,season,round,orig} | {k:faab,amount}]}]
);
"""

MAX_USERS = 4000         # stop discovering once this many users are known
MAX_DEPTH = 3            # hops from this league's managers
# Capped Dec 2, 2026 (owner's call): keep reading the leagues already known, find no new ones.
# Sleeper's terms of use bar automated collection beyond its API's purpose; this keeps the crawl
# to a fixed, already-collected set. Its client also runs slower than the app's own calls.
DISCOVER = False
CRAWL_INTERVAL = 0.25    # seconds between calls: at most 240 a minute (Sleeper's limit is 1,000)
MAX_WEEK = 18


def league_row(lg: dict, depth: int) -> dict:
    rp = lg.get("roster_positions") or []
    sc = lg.get("scoring_settings") or {}
    st = lg.get("settings") or {}
    row = {"league_id": str(lg["league_id"]), "season": str(lg.get("season")), "name": lg.get("name"),
           "league_type": st.get("type"), "teams": lg.get("total_rosters"),
           "qb_slots": sum(1 for p in rp if p in ("QB", "SUPER_FLEX")),
           "starters": sum(1 for p in rp if p not in ("BN", "IR", "TAXI")),
           "roster_size": sum(1 for p in rp if p not in ("IR", "TAXI")),
           "te_prem": sc.get("bonus_rec_te"), "ppr": sc.get("rec"), "status": lg.get("status"), "depth": depth}
    row["eligible"] = int(row["league_type"] == 2 and row["qb_slots"] == 1 and 10 <= (row["teams"] or 0) <= 14)
    return row


def trade_row(t: dict, league_id: str, season: str) -> dict | None:
    if t.get("type") != "trade" or t.get("status") != "complete":
        return None
    rids = t.get("roster_ids") or []
    if len(rids) < 2:
        return None
    sides = {rid: [] for rid in rids}
    for pid, rid in (t.get("adds") or {}).items():
        if rid in sides:
            sides[rid].append({"k": "player", "id": str(pid)})
    for p in t.get("draft_picks") or []:
        if p.get("owner_id") in sides:
            sides[p["owner_id"]].append({"k": "pick", "season": str(p.get("season")), "round": p.get("round"),
                                         "orig": p.get("roster_id")})
    for w in t.get("waiver_budget") or []:
        if w.get("receiver") in sides:
            sides[w["receiver"]].append({"k": "faab", "amount": w.get("amount")})
    return {"transaction_id": str(t["transaction_id"]), "league_id": league_id, "season": season,
            "week": t.get("leg"), "ts": t.get("status_updated") or t.get("created"),
            "sides": json.dumps([{"roster_id": r, "got": g} for r, g in sides.items()])}


def run(store: Store, seeds: list[str], seasons: list[str], state: dict, budget: int = 3000,
        client: SleeperClient | None = None, discover: bool | None = None) -> dict:
    """One run of the crawl: finish known eligible leagues' transactions first, then discover."""
    store.conn.executescript(SCHEMA)
    client = client or SleeperClient(cache_dir=None, min_interval=CRAWL_INTERVAL)
    discover = DISCOVER if discover is None else discover
    start = client.calls
    spent = lambda: client.calls - start  # noqa: E731
    cur_season, cur_week = str(state.get("season")), int(state.get("week") or 0)
    if discover and not store.query("SELECT 1 FROM crawl_user LIMIT 1"):
        store.upsert("crawl_user", [{"user_id": u, "depth": 0, "expanded": 0} for u in seeds])
    trades = 0
    read = set()      # leagues whose transactions this run has read already
    # rounds of: read eligible leagues' trades, find their members, find those users' leagues;
    # until the budget is spent or nothing is left to do
    while spent() < budget:
        before = spent()
        # 1) transactions of eligible leagues, a week at a time (finished weeks are never re-read)
        for lg in store.query("SELECT * FROM crawl_league WHERE eligible=1 ORDER BY season DESC, depth"):
            if spent() >= budget:
                break
            if lg["league_id"] in read:
                continue
            read.add(lg["league_id"])
            finished = lg["status"] == "complete" or lg["season"] < cur_season
            last = MAX_WEEK if finished else max(0, cur_week - 1)
            w = lg["next_week"]
            while w <= last and spent() < budget:
                try:
                    txns = client.transactions(lg["league_id"], w, ttl=None) or []
                except Exception as exc:  # noqa: BLE001 - someone else's league must never block the refresh
                    log.warning("crawl %s week %s failed: %s", lg["league_id"], w, exc)
                    break
                rows = [r for t in txns if (r := trade_row(t, lg["league_id"], lg["season"]))]
                trades += store.upsert("market_trade", rows)
                w += 1
                # the week in progress and the next one can still change: read them again next run
                if finished or w < cur_week - 1:
                    store.conn.execute("UPDATE crawl_league SET next_week=? WHERE league_id=?", (w, lg["league_id"]))
            store.commit()
        if not discover:
            break
        # 2) discovery: members of known leagues, then those users' leagues
        known = store.query("SELECT COUNT(*) c FROM crawl_user")[0]["c"]
        for lg in store.query("SELECT league_id, depth FROM crawl_league WHERE users_done=0 AND league_type=2 "
                              "AND depth < ? ORDER BY depth", (MAX_DEPTH,)):
            if spent() >= budget or known >= MAX_USERS:
                break
            try:
                users = client.league_users(lg["league_id"], ttl=None) or []
            except Exception as exc:  # noqa: BLE001
                log.warning("crawl users %s failed: %s", lg["league_id"], exc)
                continue
            rows = [{"user_id": str(u["user_id"]), "depth": lg["depth"] + 1, "expanded": 0} for u in users if u.get("user_id")]
            store.conn.executemany("INSERT OR IGNORE INTO crawl_user (user_id, depth, expanded) VALUES (?,?,?)",
                                   [(r["user_id"], r["depth"], 0) for r in rows])
            store.conn.execute("UPDATE crawl_league SET users_done=1 WHERE league_id=?", (lg["league_id"],))
            known = store.query("SELECT COUNT(*) c FROM crawl_user")[0]["c"]
            store.commit()
        for u in store.query("SELECT user_id, depth FROM crawl_user WHERE expanded=0 AND depth <= ? ORDER BY depth",
                             (MAX_DEPTH,)):
            if spent() >= budget:
                break
            rows = []
            for season in seasons:
                try:
                    for lg in client.user_leagues(u["user_id"], season) or []:
                        rows.append(league_row(lg, u["depth"]))
                except Exception as exc:  # noqa: BLE001
                    log.warning("crawl leagues of %s failed: %s", u["user_id"], exc)
            for r in rows:   # keep progress on leagues already known
                store.conn.execute(
                    "INSERT INTO crawl_league (league_id, season, name, league_type, teams, qb_slots, starters, "
                    "roster_size, te_prem, ppr, status, depth, eligible) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(league_id) DO UPDATE SET status=excluded.status",
                    tuple(r[c] for c in ("league_id", "season", "name", "league_type", "teams", "qb_slots", "starters",
                                         "roster_size", "te_prem", "ppr", "status", "depth", "eligible")))
            store.conn.execute("UPDATE crawl_user SET expanded=1 WHERE user_id=?", (u["user_id"],))
            store.commit()
        if spent() == before:
            break
    counts = {r["k"]: r["c"] for r in store.query(
        "SELECT 'users' k, COUNT(*) c FROM crawl_user UNION ALL SELECT 'leagues', COUNT(*) FROM crawl_league "
        "UNION ALL SELECT 'eligible', COUNT(*) FROM crawl_league WHERE eligible=1 "
        "UNION ALL SELECT 'trades', COUNT(*) FROM market_trade")}
    return {"calls": spent(), "new_trades": trades, **counts}
