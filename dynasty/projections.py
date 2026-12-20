"""Projections without a projection model: Sleeper for this season, the market for later ones.

Retired Nov 28, 2026: the hand-built projection model. Tested head to head on 2021-25 (README
"Projection sources"), it was no better than Sleeper or the market at any horizon, and a blend
without it did as well as any blend with it. What replaces it here:

- Rest of this season (ppg_ros): the average of Sleeper's weekly projections for the weeks left,
  counting only weeks he's projected to play; else his points per game so far this season.
- Later seasons (ppg_y1, ppg_y2): market-implied production. A player's rank at his position by
  market value, mapped to the points per game players at that rank (and age band) went on to
  score, from DynastyProcess's value history 2020-25 (dynasty/data/implied_ppg.json, made by
  tools/fit_implied_ppg.py). In the offseason, the coming season takes ppg_ros.

The table keeps its old columns so everything downstream (team strength, plans, trade lab
lineup gains, waivers) works unchanged. model_value and value_future are points above
replacement from these projections, not a separate value model; player values are the market's.
"""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from .nflcal import league_phase
from .store import Store

log = logging.getLogger(__name__)

POSITIONS = ("QB", "RB", "WR", "TE")
FLEX_ELIGIBLE = {
    "FLEX": ("RB", "WR", "TE"),
    "SUPER_FLEX": ("QB", "RB", "WR", "TE"),
    "REC_FLEX": ("WR", "TE"),
    "WRRB_FLEX": ("WR", "RB"),
}
SEASON_GAMES = 17
AVAILABILITY = 0.8         # share of a season's games a starter typically plays
FUTURE_DISCOUNT = 0.85     # per season ahead
REPLACEMENT_DEPTH = 1.5    # replacement = starters x this
TEAMS = 12
CURVES = Path(__file__).parent / "data" / "implied_ppg.json"


def replacement_levels(proj: dict[str, tuple[str, float]], roster_positions: list[str],
                       teams: int, depth: float | dict) -> tuple[dict, dict]:
    """proj: player -> (pos, ppg). Returns ({pos: replacement ppg}, {pos: starters})."""
    slots = defaultdict(int)
    flex = []
    for s in roster_positions:
        if s in POSITIONS:
            slots[s] += 1
        elif s in FLEX_ELIGIBLE:
            flex.append(FLEX_ELIGIBLE[s])
    ranked = {pos: sorted((v for p, (ps, v) in proj.items() if ps == pos), reverse=True) for pos in POSITIONS}
    starters = {pos: slots[pos] * teams for pos in POSITIONS}
    used = dict(starters)
    for elig in flex:
        for _ in range(teams):
            best = max((pos for pos in elig if used[pos] < len(ranked[pos])),
                       key=lambda pos: ranked[pos][used[pos]], default=None)
            if best:
                used[best] += 1
    repl = {}
    for pos in POSITIONS:
        d = depth.get(pos, 1.5) if isinstance(depth, dict) else depth
        idx = int(round(used[pos] * d))
        lst = ranked[pos]
        repl[pos] = lst[idx] if idx < len(lst) else (lst[-1] if lst else 0.0)
    return repl, used


def age_band(age: float | None) -> str:
    if age is None:
        return "25-28"
    return "<=24" if age <= 24.5 else "25-28" if age <= 28.5 else "29+"


class Implied:
    """Market rank at a position -> points per game h seasons ahead."""

    def __init__(self, path: Path = CURVES):
        data = json.loads(path.read_text())
        self.curves = data["curves"]

    def ppg(self, phase: str, h: int, pos: str, band: str, rank: int | None) -> float:
        if rank is None:
            return 0.0
        c = self.curves.get(phase, {})
        while h > 0 and str(h) not in c:
            h -= 1
        cur = c.get(str(h), {}).get(pos, {})
        ys = cur.get(band) or cur.get("25-28") or next(iter(cur.values()), None)
        if not ys:
            return 0.0
        if rank <= len(ys):
            return ys[rank - 1]
        # past the curve's end: tail off toward zero over the next stretch of ranks
        return max(0.0, ys[-1] * (1 - (rank - len(ys)) / len(ys)))


def _age(row, today: date) -> float | None:
    if row["birth_date"]:
        try:
            b = date.fromisoformat(str(row["birth_date"])[:10])
            return round((today - b).days / 365.25, 1)
        except ValueError:
            pass
    return row["age"]


def build(store: Store, implied: Implied | None = None) -> dict:
    implied = implied or Implied()
    lg = store.query("SELECT season, status, total_rosters, roster_positions, last_scored_leg, "
                     "playoff_week_start, playoff_teams FROM league_season WHERE is_current=1")[0]
    season = int(lg["season"])
    n_teams = int(lg["total_rosters"] or TEAMS)
    roster_positions = json.loads(lg["roster_positions"] or "[]")
    st = store.query("SELECT body FROM raw_snapshot WHERE endpoint='state/nfl'")
    state = json.loads(st[0]["body"]) if st else {}
    lp = league_phase(lg, state)
    in_season = lp["in_season"]
    today = date.today()
    phase = "in" if today.month in (9, 10, 11, 12, 1) else "off"
    week = lp["week"]
    last_week = lp["last_playoff_week"]
    remaining = max(0, last_week - max(week, (lg["last_scored_leg"] or 0) + 1) + 1) if in_season else 0

    vd = store.query("SELECT MAX(snapshot_date) d FROM player_value")[0]["d"] \
        if store.query("SELECT 1 FROM sqlite_master WHERE name='player_value'") else None
    value = {r["player_id"]: r["value"] or 0.0 for r in store.query(
        "SELECT player_id, value FROM player_value WHERE snapshot_date=?", (vd,))} if vd else {}

    players = [r for r in store.query(
        """SELECT p.player_id, p.full_name, p.position, p.years_exp, p.status, p.team, p.age, p.birth_date,
                  x.gsis_id, EXISTS(SELECT 1 FROM roster_snapshot rs WHERE rs.player_id=p.player_id) rostered
           FROM player p LEFT JOIN player_xref x ON x.player_id=p.player_id
           WHERE p.position IN ('QB','RB','WR','TE')""")
        if r["status"] == "Active" or r["team"] or r["rostered"] or value.get(r["player_id"], 0) > 0]

    # market rank at each position (players with a market value only)
    rank = {}
    for pos in POSITIONS:
        ordered = sorted((p for p in players if p["position"] == pos and value.get(p["player_id"], 0) > 0),
                         key=lambda p: -value[p["player_id"]])
        for i, p in enumerate(ordered, 1):
            rank[p["player_id"]] = i

    # Sleeper's projections for the weeks left this season
    sl = defaultdict(list)
    if in_season and store.query("SELECT 1 FROM sqlite_master WHERE name='sleeper_projection'"):
        for r in store.query("SELECT player_id, week, pts FROM sleeper_projection WHERE season=? AND week>=? AND week<=?",
                             (str(season), max(week, 1), last_week)):
            if r["pts"] and r["pts"] > 0:
                sl[r["player_id"]].append(r["pts"])
    so_far = {}
    if store.query("SELECT 1 FROM sqlite_master WHERE name='player_season'"):
        for r in store.query("SELECT player_id, ppg, games FROM player_season WHERE season=?", (season,)):
            if r["player_id"] and r["games"]:
                so_far[r["player_id"]] = r["ppg"]

    rows = []
    for p in players:
        pid, pos = p["player_id"], p["position"]
        age = _age(p, today)
        band = age_band(age)
        rk = rank.get(pid)
        if in_season:
            if sl.get(pid):
                ros, src = sum(sl[pid]) / len(sl[pid]), "sleeper"
            elif pid in so_far:
                ros, src = so_far[pid], "season so far"
            else:
                ros, src = 0.0, None
            y1 = implied.ppg(phase, 1, pos, band, rk)
            y2 = implied.ppg(phase, 2, pos, band, rk)
        else:   # offseason: "rest of season" is the coming season
            ros, src = implied.ppg(phase, 1, pos, band, rk), "market"
            y1 = implied.ppg(phase, 2, pos, band, rk)
            y2 = implied.ppg(phase, 3, pos, band, rk)
        rows.append({"player_id": pid, "gsis_id": p["gsis_id"], "position": pos, "name": p["full_name"],
                     "age": age, "years_exp": p["years_exp"], "market_rank": rk,
                     "ppg_ros": round(ros, 2), "ppg_y1": round(y1, 2), "ppg_y2": round(y2, 2),
                     "talent_ppg": round(y1, 2), "ros_source": src})

    repl, _ = replacement_levels({r["player_id"]: (r["position"], r["ppg_y1"]) for r in rows},
                                 roster_positions, n_teams, REPLACEMENT_DEPTH)
    now_games = remaining if in_season else SEASON_GAMES
    for r in rows:
        rp = repl.get(r["position"], 0.0)
        now = now_games * AVAILABILITY * max(0.0, r["ppg_ros"] - rp)
        fut = sum(SEASON_GAMES * AVAILABILITY * max(0.0, r[k] - rp) * FUTURE_DISCOUNT ** i
                  for i, k in enumerate(("ppg_y1", "ppg_y2"), 1))
        r["repl_ppg"] = round(rp, 2)
        r["model_value_now"] = round(now, 1)     # points above replacement, this season
        r["value_future"] = round(fut, 1)        # and the next two
        r["model_value"] = round(now + fut, 1)
    store.write_frame("player_projection", rows)
    # today's values carry these points for the value-per-point rate past trades use
    if vd:
        store.conn.executemany("UPDATE player_value SET model_raw=? WHERE snapshot_date=? AND player_id=?",
                               [(r["model_value"], vd, r["player_id"]) for r in rows])
    store.commit()
    return {"projected": len(rows), "with_market_rank": len(rank),
            "rest_of_season": {k: sum(1 for r in rows if r["ros_source"] == k) for k in ("sleeper", "season so far", "market")},
            "replacement_ppg": {k: round(v, 1) for k, v in repl.items()}, "weeks_left": remaining,
            "built": time.strftime("%Y-%m-%d")}
