"""A dataset of real, completed trades with every side's assets valued on the day, for studying
how trades are priced (python -m dynasty.tradeset DB OUT.json.gz).

Trades come from this league and from league-mates' other Sleeper leagues (two-team trades
only; other leagues' trades show just the league-mate's side, which is the whole trade when there
are two teams). Each asset carries what we know about it on the trade day: the blended value and
its parts (model, FantasyCalc, DynastyProcess) from that day's snapshot, position, age and NFL
years; picks carry season and round (and this league's pick value when we have it) plus the
FantasyCalc value of a generic pick of that round. Days before the snapshots began carry only the
DynastyProcess value that day (dynasty/data/dp_on_day.json.gz) for players. Other leagues' settings are included so a study
can keep to leagues like this one (1 QB, PPR, 12 teams) or model the differences.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

from .store import Store


def _day(ms) -> str | None:
    return time.strftime("%Y-%m-%d", time.gmtime(ms / 1000)) if ms else None


def build(store: Store) -> dict:
    from . import owners
    snaps = defaultdict(dict)   # day -> pid -> (value, model, fc, dp)
    for r in store.query("SELECT snapshot_date d, player_id, value, model_scaled, fc_value, dp_scaled FROM player_value"):
        snaps[r["d"]][r["player_id"]] = [r["value"], r["model_scaled"], r["fc_value"], r["dp_scaled"]]
    days = sorted(snaps)
    fc_picks = defaultdict(dict)  # day -> (season, round) -> mean FC value of that round's picks
    acc = defaultdict(list)
    for r in store.query("SELECT snapshot_date d, name, value FROM market_value WHERE source='fantasycalc' "
                         "AND position='PICK'"):
        m = re.search(r"(20\d\d)\D+(\d)", r["name"] or "")
        if m and r["value"]:
            acc[(r["d"], m.group(1), int(m.group(2)))].append(r["value"])
    for (d, s, rnd), v in acc.items():
        fc_picks[d][(s, rnd)] = sum(v) / len(v)
    hist = owners._History(store)

    def on(day):
        best = None
        for d in days:
            if d <= day:
                best = d
        return best if best and owners._days(best, day) <= owners.DAY_LOOKBACK else None

    info = {r["player_id"]: r for r in store.query("SELECT player_id, position, birth_date, years_exp FROM player")}
    # older trades: DynastyProcess's value that day (the projection model that estimated these is retired)
    import gzip as _gz
    from pathlib import Path as _P
    try:
        with _gz.open(_P(__file__).parent / "data" / "dp_on_day.json.gz", "rt") as f:
            _dp = json.load(f)
    except (OSError, ValueError):
        _dp = {"days": {}, "snapshots": {}}

    def player(pid, day, snap):
        i = info.get(pid)
        a = {"k": "player", "id": pid, "pos": i["position"] if i else None}
        if i and i["birth_date"]:
            try:
                b = datetime.fromisoformat(str(i["birth_date"])[:10])
                a["age"] = round((datetime.fromisoformat(day) - b).days / 365.25, 1)
            except ValueError:
                pass
        if i and i["years_exp"] is not None:
            a["years_exp_now"] = i["years_exp"]
        if snap and pid in snaps[snap]:
            a["value"], a["model"], a["fc"], a["dp"] = snaps[snap][pid]
        else:
            sd = _dp["days"].get(day) or max((d for d in _dp["snapshots"] if d <= day), default=None)
            mv = _dp["snapshots"].get(sd, {}).get(pid) if sd else None
            if mv is not None:
                a["dp_raw_est"] = mv
        return a

    def pick(season, rnd, day, snap, key=None):
        a = {"k": "pick", "season": str(season), "round": rnd}
        if snap:
            fv = fc_picks.get(snap, {}).get((str(season), rnd))
            if fv:
                a["fc"] = fv
            if key and key in hist.picks.get(snap, {}):
                a["value"] = hist.picks[snap][key]
        return a

    out = {"built": _day(time.time() * 1000), "snapshot_days": [days[0], days[-1]] if days else None,
           "this_league": {}, "trades": []}
    lg = store.query("SELECT * FROM league_season WHERE is_current=1")[0]
    rp = json.loads(lg["roster_positions"] or "[]")
    out["this_league"] = {"teams": lg["total_rosters"], "qb_slots": sum(p in ("QB", "SUPER_FLEX") for p in rp),
                          "starters": sum(p not in ("BN", "IR", "TAXI") for p in rp)}
    # this league's trades (two teams), as graded elsewhere
    leagues = {r["league_id"] for r in store.query("SELECT league_id FROM league_season")}
    undone = owners._reversed_trades(store)
    for t in store.query("SELECT * FROM txn WHERE status='complete' AND type='trade'"):
        if t["transaction_id"] in undone or t["league_id"] not in leagues:
            continue
        rids = json.loads(t["roster_ids"] or "[]")
        if len(rids) != 2:
            continue
        day = _day(t["status_updated"] or t["created"])
        snap = on(day)
        sides = {rid: [] for rid in rids}
        for m in store.query("SELECT * FROM txn_move WHERE transaction_id=? AND kind IN ('add','pick')",
                             (t["transaction_id"],)):
            if m["roster_id"] not in sides:
                continue
            if m["kind"] == "add":
                sides[m["roster_id"]].append(player(m["player_id"], day, snap))
            else:
                sides[m["roster_id"]].append(pick(m["pick_season"], m["pick_round"], day, snap,
                                                  (str(m["pick_season"]), m["pick_round"], m["pick_original_roster"])))
        if all(sides.values()):
            out["trades"].append({"id": t["transaction_id"], "source": "league", "league": t["league_id"],
                                  "day": day, "snapshot": snap, "league_type": 2,
                                  "teams": lg["total_rosters"], "qb_slots": out["this_league"]["qb_slots"],
                                  "ppr": 1.0, "te_prem": None, "managers": [], "sides": list(sides.values())})
    # league-mates' other leagues (two-team trades only)
    meta = {r["league_id"]: r for r in store.query("SELECT * FROM owner_league")}
    for r in store.query("SELECT * FROM ext_trade WHERE partners=1"):
        got, gave = json.loads(r["got"] or "[]"), json.loads(r["gave"] or "[]")
        if not got or not gave:
            continue
        day = _day(r["ts"])
        if not day:
            continue
        snap = on(day)
        m = meta.get(r["league_id"]) or {}

        def side(items):
            return [player(x["id"], day, snap) if x["k"] == "player" else pick(x["season"], x["round"], day, snap)
                    for x in items]
        out["trades"].append({"id": r["transaction_id"], "source": "other", "league": r["league_id"], "day": day,
                              "snapshot": snap, "league_type": r["league_type"], "teams": r["teams"],
                              "qb_slots": m["qb_slots"] if "qb_slots" in m.keys() else None,
                              "ppr": m["ppr"] if m else None,
                              "te_prem": m["te_prem"] if "te_prem" in m.keys() else None,
                              "managers": [r["user_id"]], "sides": [side(got), side(gave)]})
    # trades from the wider crawl (dynasty, 1 QB, 10-14 teams; dynasty.market_trades)
    if store.query("SELECT 1 FROM sqlite_master WHERE name='market_trade'"):
        cl = {r["league_id"]: r for r in store.query("SELECT * FROM crawl_league")}
        for r in store.query("SELECT * FROM market_trade"):
            if r["league_id"] in leagues:
                continue                       # this league's own trades are already in, as "league"
            sides = json.loads(r["sides"] or "[]")
            if len(sides) != 2:
                continue
            day = _day(r["ts"])
            if not day:
                continue
            snap = on(day)
            m = cl.get(r["league_id"]) or {}

            def side2(items):
                return [player(x["id"], day, snap) if x["k"] == "player" else
                        pick(x["season"], x["round"], day, snap) if x["k"] == "pick" else dict(x) for x in items]
            got = [side2(sd["got"]) for sd in sides]
            if not all(any(a["k"] != "faab" for a in g) for g in got):
                continue
            out["trades"].append({"id": r["transaction_id"], "source": "market", "league": r["league_id"], "day": day,
                                  "snapshot": snap, "league_type": 2, "teams": m["teams"] if m else None,
                                  "qb_slots": m["qb_slots"] if m else None, "ppr": m["ppr"] if m else None,
                                  "te_prem": m["te_prem"] if m else None,
                                  "roster_size": m["roster_size"] if m else None, "managers": [], "sides": got})
    # outcomes and keys: today's values for every player in the set, and id cross-references
    pids = {a["id"] for t in out["trades"] for sd in t["sides"] for a in sd if a["k"] == "player"}
    last = days[-1] if days else None
    out["today"] = {"day": last, "players": {p: snaps[last][p] for p in pids if last and p in snaps[last]},
                    "fc_picks": {f"{s} {r}": v for (s, r), v in fc_picks.get(last, {}).items()}}
    ids = {}
    if store.query("SELECT 1 FROM sqlite_master WHERE name='nfl_ff_playerids'"):
        cols = {c["name"] for c in store.query("PRAGMA table_info(nfl_ff_playerids)")}
        if {"sleeper_id", "fantasypros_id", "gsis_id"} <= cols:
            for r in store.query("SELECT sleeper_id, fantasypros_id, gsis_id, name FROM nfl_ff_playerids "
                                 "WHERE sleeper_id IS NOT NULL"):
                sid = str(r["sleeper_id"]).split(".")[0]
                if sid in pids:
                    ids[sid] = {"fp": str(r["fantasypros_id"]).split(".")[0] if r["fantasypros_id"] else None,
                                "gsis": r["gsis_id"], "name": r["name"]}
    out["ids"] = ids
    return out


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2:
        print(__doc__)
        return 2
    store = Store(argv[0])
    try:
        data = build(store)
    finally:
        store.close()
    with gzip.open(argv[1], "wt") as f:
        json.dump(data, f)
    n = len(data["trades"])
    valued = sum(1 for t in data["trades"] if t["snapshot"])
    print(f"tradeset: {n} trades, {valued} on days with value snapshots "
          f"({sum(1 for t in data['trades'] if t['snapshot'] and t['source'] == 'other')} from other leagues)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
