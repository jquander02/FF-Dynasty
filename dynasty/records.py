"""All-time records and matchup history, for League > Records.

Every game this league has played, across all its seasons (followed through Sleeper's
previous_league_id): the regular season and the winners bracket of the playoffs. Placement
games (3rd and 5th place) and the losers bracket are left out of the playoff record. Managers are
followed by their Sleeper user, so a team that changes its name keeps its history. A game counts
once both teams have scored and the week is over.

Output (records.json):
  managers  each manager's all-time and per-season record, points for and against, playoff
            record, titles, and record in each part of the regular season (three blocks of weeks)
  h2h       record against every other manager, with every game
  parts     the week ranges of the three parts
  notable   league-wide: highest and lowest scores, biggest wins, closest games
"""

from __future__ import annotations

import json
from collections import defaultdict

from .store import Store


def _parts(reg_weeks: int) -> list[tuple[str, int, int]]:
    """The regular season in three blocks of weeks, e.g. 14 weeks -> 1-5, 6-10, 11-14."""
    a = -(-reg_weeks // 3)
    b = a + -(-(reg_weeks - a) // 2)
    return [("early", 1, a), ("middle", a + 1, b), ("late", b + 1, reg_weeks)]


def _rec() -> dict:
    return {"w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0, "g": 0}


def _add(r: dict, pf: float, pa: float, won: bool | None = None) -> None:
    r["g"] += 1
    r["pf"] += pf
    r["pa"] += pa
    if won is True:
        r["w"] += 1
    elif won is False:
        r["l"] += 1
    elif pf > pa:
        r["w"] += 1
    elif pf < pa:
        r["l"] += 1
    else:
        r["t"] += 1


def _round(r: dict) -> dict:
    return {**r, "pf": round(r["pf"], 2), "pa": round(r["pa"], 2)}


def games(store: Store) -> list[dict]:
    """Every finished game: season, week, kind (regular / playoff), both sides' users and points."""
    st = store.query("SELECT body FROM raw_snapshot WHERE endpoint='state/nfl'")
    state = json.loads(st[0]["body"]) if st and st[0]["body"] else {}
    out = []
    for lg in store.query("SELECT league_id, season, status, playoff_week_start FROM league_season ORDER BY season"):
        lid, season = lg["league_id"], str(lg["season"])
        pws = lg["playoff_week_start"] or 15
        user = {r["roster_id"]: r["owner_id"] for r in store.query(
            "SELECT roster_id, owner_id FROM roster WHERE league_id=?", (lid,))}
        if lg["status"] == "complete":
            last = 99
        elif str(state.get("season")) == season and state.get("season_type") == "post":
            last = 99
        elif str(state.get("season")) == season and state.get("season_type") == "regular":
            last = (state.get("week") or 1) - 1        # weeks before the current one are over
        elif state.get("season") and str(state.get("season")) > season:
            last = 99
        else:
            last = 0
        pts = defaultdict(dict)
        by_match = defaultdict(list)
        for m in store.query("SELECT week, roster_id, matchup_id, points FROM matchup WHERE league_id=?", (lid,)):
            pts[m["week"]][m["roster_id"]] = m["points"] or 0.0
            if m["matchup_id"] is not None and m["week"] < pws:
                by_match[(m["week"], m["matchup_id"])].append(m["roster_id"])
        for (week, _), rids in sorted(by_match.items()):
            if len(rids) != 2 or week > last:
                continue
            a, b = rids
            pa, pb = pts[week][a], pts[week][b]
            if not pa and not pb:
                continue
            out.append({"season": season, "week": week, "kind": "regular", "a": user.get(a), "b": user.get(b),
                        "pa": round(pa, 2), "pb": round(pb, 2)})
        for g in store.query("SELECT round, t1, t2, winner, place FROM bracket WHERE league_id=? AND bracket='winners'", (lid,)):
            if g["place"] in (3, 5) or not g["t1"] or not g["t2"] or not g["winner"]:
                continue        # placement games aren't playoff games; unplayed ones have no winner
            week = pws + g["round"] - 1
            if week > last:
                continue
            a, b = g["t1"], g["t2"]
            pa, pb = pts[week].get(a, 0.0), pts[week].get(b, 0.0)
            out.append({"season": season, "week": week, "kind": "playoff", "a": user.get(a), "b": user.get(b),
                        "pa": round(pa, 2), "pb": round(pb, 2), "title_game": g["place"] == 1,
                        "winner": user.get(g["winner"])})
    return [g for g in out if g["a"] and g["b"]]


def build(store: Store) -> dict:
    gs = games(store)
    cur = store.query("SELECT league_id, playoff_week_start FROM league_season WHERE is_current=1")
    pws = (cur[0]["playoff_week_start"] if cur else None) or 15
    parts = _parts(pws - 1)
    names = {}
    for r in store.query(
            """SELECT r.owner_id u, COALESCE(m.team_name, o.display_name) n, o.display_name d, l.season FROM roster r
               JOIN league_season l ON l.league_id=r.league_id
               LEFT JOIN owner o ON o.user_id=r.owner_id
               LEFT JOIN league_member m ON m.league_id=r.league_id AND m.user_id=r.owner_id
               ORDER BY l.season"""):
        if r["u"]:
            names[r["u"]] = {"team": (r["n"] or "").strip() or r["d"], "owner": r["d"]}   # newest season wins
    rid_now = {r["owner_id"]: r["roster_id"] for r in store.query(
        "SELECT roster_id, owner_id FROM roster WHERE league_id=?", (cur[0]["league_id"],))} if cur else {}

    M = defaultdict(lambda: {"all": _rec(), "regular": _rec(), "playoff": _rec(), "titles": [], "seasons": defaultdict(_rec),
                             "parts": {p[0]: _rec() for p in parts}, "best": None, "worst": None, "playoff_seasons": set()})
    H = defaultdict(lambda: defaultdict(lambda: {"rec": _rec(), "games": []}))
    for g in gs:
        for me, opp, pf, pa in ((g["a"], g["b"], g["pa"], g["pb"]), (g["b"], g["a"], g["pb"], g["pa"])):
            m = M[me]
            if g["kind"] == "playoff" and g.get("winner"):
                # a bracket game decided by Sleeper's tiebreak still counts the way Sleeper decided it
                won = g["winner"] == me
            else:
                won = None
            _add(m["all"], pf, pa, won)
            _add(m[g["kind"]], pf, pa, won)
            _add(m["seasons"][g["season"]], pf, pa, won)
            if g["kind"] == "regular":
                for name, lo, hi in parts:
                    if lo <= g["week"] <= hi:
                        _add(m["parts"][name], pf, pa)
            else:
                m["playoff_seasons"].add(g["season"])
                if g.get("title_game") and g["winner"] == me:
                    m["titles"].append(g["season"])
            game = {"season": g["season"], "week": g["week"], "kind": g["kind"], "pf": pf, "pa": pa}
            if m["best"] is None or pf > m["best"]["pf"]:
                m["best"] = {**game, "opp": opp}
            if m["worst"] is None or pf < m["worst"]["pf"]:
                m["worst"] = {**game, "opp": opp}
            h = H[me][opp]
            _add(h["rec"], pf, pa, won)
            h["games"].append(game)

    managers = []
    for u, m in M.items():
        a = m["all"]
        managers.append({
            "user_id": u, "roster_id": rid_now.get(u), **names.get(u, {"team": u, "owner": None}),
            "all": _round(a), "regular": _round(m["regular"]), "playoff": _round(m["playoff"]),
            "win_pct": round((a["w"] + 0.5 * a["t"]) / a["g"], 3) if a["g"] else None,
            "titles": sorted(m["titles"]), "playoff_seasons": sorted(m["playoff_seasons"]),
            "seasons": {s: _round(r) for s, r in sorted(m["seasons"].items())},
            "parts": {k: _round(r) for k, r in m["parts"].items()},
            "best": m["best"], "worst": m["worst"],
        })
    managers.sort(key=lambda x: (-(x["win_pct"] or 0), -x["all"]["pf"]))
    h2h = {u: {o: {"rec": _round(v["rec"]), "games": sorted(v["games"], key=lambda g: (g["season"], g["week"]))}
               for o, v in opps.items()} for u, opps in H.items()}

    def side(g, which):
        return {"user": g[which], "pts": g["p" + which]}
    notable = {
        "high": sorted(({"season": g["season"], "week": g["week"], "kind": g["kind"], "user": u, "pts": p, "opp": o}
                        for g in gs for u, p, o in ((g["a"], g["pa"], g["b"]), (g["b"], g["pb"], g["a"]))),
                       key=lambda x: -x["pts"])[:5],
        "low": sorted(({"season": g["season"], "week": g["week"], "kind": g["kind"], "user": u, "pts": p, "opp": o}
                       for g in gs for u, p, o in ((g["a"], g["pa"], g["b"]), (g["b"], g["pb"], g["a"])) if p > 0),
                      key=lambda x: x["pts"])[:5],
        "blowouts": sorted(({"season": g["season"], "week": g["week"], "kind": g["kind"], "margin": round(abs(g["pa"] - g["pb"]), 2),
                             "winner": side(g, "a" if g["pa"] > g["pb"] else "b"), "loser": side(g, "b" if g["pa"] > g["pb"] else "a")}
                            for g in gs), key=lambda x: -x["margin"])[:5],
        "closest": sorted(({"season": g["season"], "week": g["week"], "kind": g["kind"], "margin": round(abs(g["pa"] - g["pb"]), 2),
                            "winner": side(g, "a" if g["pa"] >= g["pb"] else "b"), "loser": side(g, "b" if g["pa"] >= g["pb"] else "a")}
                           for g in gs), key=lambda x: x["margin"])[:5],
    }
    return {"managers": managers, "h2h": h2h, "names": names,
            "parts": [{"key": k, "from": lo, "to": hi} for k, lo, hi in parts],
            "seasons": sorted({g["season"] for g in gs}), "games": len(gs), "notable": notable}
