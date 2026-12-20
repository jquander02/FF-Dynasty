"""Team planner: where each team stands, from numbers that were tested (audit of Dec 2, 2026).

Outlook
  This season's playoff and title odds come from the season simulation. The future is next season's
  best-lineup rank (market-implied points per game for the roster as it stands), with how often teams
  at that rank finished in the top half and top third of their league the next season and two
  seasons later, in public Sleeper dynasty leagues (dynasty/data/outlook_odds.json). Lineup rank
  beat the standings at this, held out on 2024 -> 2025.

  The two-seasons-out rank isn't used: in those leagues it added little over next season's rank,
  and the projected change between the two seasons was right only about half the time. So there's
  no "target season" beyond next season.

Call
  Contend  this season's playoff odds are 50% or more (in the offseason: a top-third lineup for
           the coming season)
  Build    otherwise, next season's lineup ranks in the top 7 of 12
  Long build  otherwise
  "Close" when the team is within 2 points per game of a rank boundary, or within 15 points of 50%
  playoff odds.

Seasons
  Two season cards (this or the coming season, and the next): lineup rank, weak spots and strengths
  against the league's median starter at each slot (tested: a spot flagged weak for next season was
  below the median 69-85% of the time), draft picks. The season after shows picks only.

Age risk
  For starter-level players: how often starters at his position and age were still starter-level
  two seasons later, NFL 2014-25 (dynasty/data/age_risk.json). Age only counts where it beat a flat
  rate on held-out seasons (RB and WR); QB and TE show their position's rate.

Seasons are labelled by the league's year: from the end of the fantasy season until the league
renews, "this season" is the coming one, as the projections are.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from .nflcal import league_phase
from .projections import FLEX_ELIGIBLE, POSITIONS
from .store import Store
from .teams import OUT_STATUSES

KEYS = ("ppg_ros", "ppg_y1", "ppg_y2")
YEARS = 2
DATA = Path(__file__).parent / "data"
CLOSE_PPG = 2.0
CLOSE_P = 0.15
HIGH_RISK = 0.35          # under this share of starters still starting two seasons later

CALL = {"contend": "Contend in {season}", "build": "Build for {next}", "long": "Long build"}
SUMMARY = {
    "contend": "In the race this season. The lineup's rank next season says how long the window stays open.",
    "build": "Out of this season's race, with a lineup that ranks in the top seven for next season as it stands.",
    "long": "Out of this season's race, and next season's lineup ranks in the bottom five as it stands. "
            "Teams there rarely turn it around within a season.",
}


def _load(name: str) -> dict:
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return {}


ODDS = _load("outlook_odds.json")
RISK = _load("age_risk.json")


def scale_rank(rank: int, n: int, to: int = 12) -> int:
    """A rank in an n-team league on a `to`-team scale."""
    return rank if n == to or n < 2 else max(1, min(to, round(1 + (rank - 1) * (to - 1) / (n - 1))))


def outlook(rank_next: int, n: int) -> dict:
    """Odds for a team whose lineup ranks `rank_next` for next season."""
    if not ODDS.get("half_next"):
        return {}
    i = scale_rank(rank_next, n, ODDS.get("rank_scale", 12)) - 1
    return {"rank12": i + 1, "half_next": ODDS["half_next"][i], "third_next": ODDS["third_next"][i],
            "half_two": ODDS["half_two"][i], "third_two": ODDS["third_two"][i],
            "n": ODDS["n_next"][i], "n_two": ODDS["n_two"][i]}


def age_risk(pos: str | None, age: float | None) -> dict | None:
    """Share of starter-level players at this position and age still starter-level two seasons later."""
    P = (RISK.get("positions") or {}).get(pos)
    if not P or age is None:
        return None
    a = str(max(21, min(37, int(age))))
    return {"two": P["two"].get(a), "age_matters": bool(P.get("age_curve_two")), "n": P.get("n_two", {}).get(a, 0)}


def lineup_slots(players: list[tuple], roster_positions: list[str]) -> list[dict]:
    """players: (player_id, pos, ppg). Best lineup with a label per slot (QB1, RB1, RB2, FLEX...).
    Same fill order as teams.best_lineup: fixed slots first, then flex slots take the best left."""
    by_pos = defaultdict(list)
    for pid, pos, ppg in players:
        if pos in POSITIONS and ppg is not None:
            by_pos[pos].append((ppg, pid))
    for lst in by_pos.values():
        lst.sort(reverse=True)
    used, out, count = set(), [], Counter()
    for s in roster_positions:
        if s not in POSITIONS:
            continue
        count[s] += 1
        hit = next(((ppg, pid) for ppg, pid in by_pos[s] if pid not in used), None)
        if hit:
            used.add(hit[1])
        out.append({"label": f"{s}{count[s]}", "type": s, "pid": hit[1] if hit else None,
                    "ppg": hit[0] if hit else 0.0, "pos": s})
    nflex = 0
    for s in roster_positions:
        if s not in FLEX_ELIGIBLE:
            continue
        nflex += 1
        best = None
        for pos in FLEX_ELIGIBLE[s]:
            for ppg, pid in by_pos[pos]:
                if pid not in used:
                    if best is None or ppg > best[0]:
                        best = (ppg, pid, pos)
                    break
        if best:
            used.add(best[1])
        label = ("SFLEX" if s == "SUPER_FLEX" else "FLEX") + ("" if nflex == 1 else str(nflex))
        out.append({"label": label, "type": s, "pid": best[1] if best else None,
                    "ppg": best[0] if best else 0.0, "pos": best[2] if best else None})
    return out


def _eligible(slot: dict, pos: str) -> bool:
    return slot["type"] == pos or pos in FLEX_ELIGIBLE.get(slot["type"], ())


def base_season(league_season: int, status: str | None, state: dict,
                playoff_week_start: int | None = None, playoff_teams: int | None = None) -> tuple[int, bool]:
    """(the season the projections' "this season" refers to, whether it's being played now).
    From the end of the fantasy season until the league renews, projections are for the coming season."""
    lp = league_phase({"season": league_season, "status": status,
                       "playoff_week_start": playoff_week_start, "playoff_teams": playoff_teams}, state)
    if lp["in_season"]:
        return league_season, True
    return league_season + (1 if lp["season_over"] else 0), False


class League:
    """Everything the planner needs, loaded once for all teams."""

    def __init__(self, store: Store, today: date | None = None):
        from .trade import trades_count_now
        self.trades_now = trades_count_now(store)
        lg = store.query("SELECT * FROM league_season WHERE is_current=1")[0]
        self.lid = lid = lg["league_id"]
        self.league_season = int(lg["season"])
        self.positions = json.loads(lg["roster_positions"] or "[]")
        self.deadline = lg["trade_deadline"]
        st = store.query("SELECT body FROM raw_snapshot WHERE endpoint='state/nfl'")
        state = json.loads(st[0]["body"]) if st and st[0]["body"] else {}
        self.season, self.in_season = base_season(
            self.league_season, lg["status"], state, lg["playoff_week_start"], lg["playoff_teams"]
        )
        self.week = (state.get("week") or 0) if self.in_season else 0
        self.weeks_to_deadline = (max(0, (self.deadline or 0) - self.week + 1)
                                  if self.deadline and self.in_season else None)
        self.today = today or date.today()

        self.tw = {r["roster_id"]: dict(r) for r in store.query("SELECT * FROM team_window")}
        self.sim = {r["roster_id"]: dict(r) for r in store.query("SELECT * FROM season_sim")} if self.in_season else {}
        self.names = {
            r["roster_id"]: (r["n"] or "").strip() for r in store.query(
                """SELECT r.roster_id, COALESCE(m.team_name, o.display_name) n FROM roster r
                   LEFT JOIN owner o ON o.user_id=r.owner_id
                   LEFT JOIN league_member m ON m.league_id=r.league_id AND m.user_id=r.owner_id
                   WHERE r.league_id=?""", (lid,))
        }
        self.record = {r["roster_id"]: dict(r) for r in store.query(
            "SELECT roster_id, wins, losses, ties FROM roster WHERE league_id=?", (lid,))}
        vd = store.query("SELECT MAX(snapshot_date) d FROM player_value")[0]["d"]
        self.val = {r["player_id"]: dict(r) for r in store.query("SELECT * FROM player_value WHERE snapshot_date=?", (vd,))}
        self.proj = {r["player_id"]: dict(r) for r in store.query("SELECT * FROM player_projection")}
        self.info = {r["player_id"]: dict(r) for r in store.query(
            "SELECT player_id, full_name, team, injury_status FROM player")}
        snap = store.query("SELECT MAX(snapshot_date) d FROM roster_snapshot WHERE league_id=?", (lid,))[0]["d"]
        self.rosters, self.owner_of, self.hurt = defaultdict(list), {}, set()
        for r in store.query("SELECT roster_id, player_id, slot FROM roster_snapshot WHERE league_id=? AND snapshot_date=?",
                             (lid, snap)):
            self.rosters[r["roster_id"]].append(r["player_id"])
            self.owner_of[r["player_id"]] = r["roster_id"]
            if r["slot"] == "reserve" or (self.info.get(r["player_id"], {}).get("injury_status") in OUT_STATUSES):
                self.hurt.add(r["player_id"])
        self.picks = [dict(r) for r in store.query("SELECT * FROM pick_value ORDER BY season, round, exp_slot")]
        self.rids = sorted(self.rosters)
        self.n = len(self.rids) or 12
        self.top = max(1, round(self.n / 3))
        self.build_cut = max(self.top + 1, round(self.n * 7 / 12))

        self.lineups = {rid: [self._lineup(rid, y) for y in range(YEARS)] for rid in self.rids}
        self.strength = {rid: [round(sum(s["ppg"] for s in lu), 1) for lu in self.lineups[rid]] for rid in self.rids}
        self.rank = {rid: [0] * YEARS for rid in self.rids}
        self.order = []
        for y in range(YEARS):
            order = sorted(self.rids, key=lambda r: -self.strength[r][y])
            self.order.append([self.strength[r][y] for r in order])
            for i, rid in enumerate(order, 1):
                self.rank[rid][y] = i
        self.median = []
        for y in range(YEARS):
            by_label = defaultdict(list)
            for rid in self.rids:
                for s in self.lineups[rid][y]:
                    by_label[s["label"]].append(s["ppg"])
            self.median.append({k: statistics.median(v) for k, v in by_label.items()})
        self.median_strength = [statistics.median([self.strength[r][y] for r in self.rids]) for y in range(YEARS)]
        assets = {rid: (self.tw.get(rid, {}).get("total_assets") or 0) for rid in self.rids}
        self.asset_rank = {rid: i for i, rid in enumerate(sorted(self.rids, key=lambda r: -assets[r]), 1)}
        self.strategy = {rid: self._strategy(rid) for rid in self.rids}

    # -- players --------------------------------------------------------------------
    def ppg(self, pid: str, y: int):
        p = self.proj.get(pid)
        return p.get(KEYS[y]) if p else None

    def age(self, pid: str, y: int = 0):
        p = self.proj.get(pid)
        return p["age"] + y if p and p.get("age") is not None else None

    def kickoff_age(self, pid: str, y: int = 0):
        """Age at the start (Sep 1) of season `self.season + y`."""
        a = self.age(pid)
        if a is None:
            return None
        return a + (date(self.season + y, 9, 1) - self.today).days / 365.25

    def pos(self, pid: str):
        p = self.proj.get(pid)
        return p["position"] if p else None

    def value(self, pid: str) -> float:
        return (self.val.get(pid) or {}).get("value") or 0.0

    def starter_level(self, pid: str) -> bool:
        """Among the top 12 QB / 24 RB / 36 WR / 12 TE by market value (the age-risk population)."""
        p = self.proj.get(pid) or {}
        cut = (RISK.get("starter_cut") or {}).get(p.get("position"))
        return bool(cut and p.get("market_rank") and p["market_rank"] <= cut)

    def risk(self, pid: str) -> dict | None:
        if not self.starter_level(pid):
            return None
        return age_risk(self.pos(pid), self.kickoff_age(pid, 0))

    def card(self, pid: str) -> dict:
        p, v, i = self.proj.get(pid, {}), self.val.get(pid, {}), self.info.get(pid, {})
        mkt = v.get("fc_value") if v.get("fc_value") is not None else v.get("dp_scaled")
        return {
            "id": pid, "name": i.get("full_name") or p.get("name") or pid, "pos": p.get("position"),
            "nfl": i.get("team"), "age": p.get("age"), "val": round(v.get("value") or 0),
            "market": round(mkt) if mkt is not None else None,
            "ppg_now": p.get("ppg_ros"), "ppg_next": p.get("ppg_y1"),
        }

    # -- lineups --------------------------------------------------------------------
    def _lineup(self, rid: int, y: int) -> list[dict]:
        rows = []
        for pid in self.rosters[rid]:
            if y == 0 and self.in_season and pid in self.hurt:
                continue
            ppg = self.ppg(pid, y)
            if ppg is not None:
                rows.append((pid, self.pos(pid), ppg))
        return lineup_slots(rows, self.positions)

    def starts(self, rid: int, y: int, pid: str) -> dict | None:
        return next((s for s in self.lineups[rid][y] if s["pid"] == pid), None)

    def upgrade(self, rid: int, y: int, pid: str) -> tuple[float, dict | None]:
        """PPG added if `pid` replaced the weakest starter he's eligible to replace on `rid` in season y."""
        pos, ppg = self.pos(pid), self.ppg(pid, y)
        if pos is None or ppg is None or (y == 0 and self.in_season and pid in self.hurt):
            return 0.0, None
        slots = [s for s in self.lineups[rid][y] if _eligible(s, pos)]
        if not slots:
            return 0.0, None
        weakest = min(slots, key=lambda s: s["ppg"])
        return ppg - weakest["ppg"], weakest

    # -- call -----------------------------------------------------------------------
    def next_y(self) -> int:
        """Index of "next season" in the lineups: 1 in season, 0 (the coming season) in the offseason."""
        return 1 if self.in_season else 0

    def _boundary(self, rid: int, y: int, k: int) -> float | None:
        """Points per game from the line between rank k and k+1 in season y (positive = above it)."""
        o = self.order[y]
        if k >= len(o):
            return None
        return self.strength[rid][y] - (o[k - 1] + o[k]) / 2

    def _strategy(self, rid: int) -> dict:
        ny = self.next_y()
        rn = self.rank[rid][ny]
        sim = self.sim.get(rid, {})
        p, pt = sim.get("p_playoffs"), sim.get("p_title")

        def by_rank(r):
            return "contend" if (not self.in_season and r <= self.top) else "build" if r <= self.build_cut else "long"

        if self.in_season and (p or 0) >= 0.5:
            key = "contend"
        else:
            key = by_rank(rn)
        close = None
        if self.in_season and p is not None and abs(p - 0.5) < CLOSE_P:
            alt = by_rank(rn) if key == "contend" else "contend"
            close = alt if alt != key else None
        if close is None and (key != "contend" or not self.in_season):
            for k in ((self.top, self.build_cut) if not self.in_season else (self.build_cut,)):
                d = self._boundary(rid, ny, k)
                if d is not None and abs(d) < CLOSE_PPG:
                    other = by_rank(k + 1 if d > 0 else k)
                    if other != key:
                        close = other
                        break
        return {"key": key, "p": p or 0.0, "pt": pt or 0.0, "close": close, "rank_next": rn}


WINDOW = {"contend": "Contend", "build": "Build", "long": "Long build"}


def label_windows(store: Store) -> dict:
    """Team window labels = the Plan's call (run after the season simulation)."""
    lg = League(store)
    for rid in lg.rids:
        store.conn.execute("UPDATE team_window SET window=? WHERE roster_id=?", (WINDOW[lg.strategy[rid]["key"]], rid))
    store.commit()
    return {WINDOW[lg.strategy[r]["key"]]: sum(1 for x in lg.rids if lg.strategy[x]["key"] == lg.strategy[r]["key"])
            for r in lg.rids}


def build_all(store: Store, extend=None) -> dict:
    """A plan for every team, keyed by roster id. `extend(league, roster_id, plan)` may add to each."""
    lg = League(store)
    out = {}
    for rid in lg.rids:
        out[rid] = _plan(lg, rid)
        if extend:
            extend(lg, rid, out[rid])
    return out


def build(store: Store, roster_id: int | None = None, extend=None) -> dict:
    """Plan for one team (defaults to the configured user's team)."""
    lg = League(store)
    rid = roster_id
    if rid is None:
        me = store.query("SELECT user_id FROM owner WHERE is_me=1")
        if me:
            r = store.query("SELECT roster_id FROM roster WHERE league_id=? AND (owner_id=? OR co_owners LIKE ?)",
                            (lg.lid, me[0]["user_id"], f'%"{me[0]["user_id"]}"%'))
            rid = r[0]["roster_id"] if r else None
    if rid is None or rid not in lg.rosters:
        return {}
    plan = _plan(lg, rid)
    if extend:
        extend(lg, rid, plan)
    return plan


def _ord(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _pct(x) -> str:
    return f"{round(100 * x)}%" if x is not None else "–"


def _plan(lg: League, rid: int) -> dict:
    st = lg.strategy[rid]
    key, ny = st["key"], lg.next_y()
    season = lg.season
    next_season = season + 1 if lg.in_season else season
    r = lg.rank[rid]
    tw, sim = lg.tw.get(rid, {}), lg.sim.get(rid, {})
    young_val = tw.get("value_young") or 0
    pval = tw.get("player_value") or 0
    odds = outlook(r[ny], lg.n)

    title = CALL[key].format(season=season, next=next_season)
    why = []
    if lg.in_season:
        why.append(f"{_pct(st['p'])} playoff odds and {_pct(st['pt'])} title odds this season")
        why.append(f"Best lineup ranks {_ord(r[0])} now and {_ord(r[1])} for {season + 1} of {lg.n}, as the roster stands")
    else:
        why.append(f"Best lineup ranks {_ord(r[0])} for {season} and {_ord(r[1])} for {season + 1} of {lg.n}, as the roster stands")
    if odds:
        why.append(f"Teams whose lineup ranked {_ord(odds['rank12'])} of 12 for next season: {_pct(odds['half_next'])} "
                   f"finished in the top half that season and {_pct(odds['half_two'])} the season after "
                   f"({odds['n']:,} teams in other dynasty leagues)")
    why.append(f"Total value ranks {_ord(lg.asset_rank[rid])}"
               + (f", {round(100 * young_val / pval)}% of player value in players under 25" if pval else ""))
    close_text = None
    if st["close"]:
        why_close = ("the playoff odds are near 50%" if lg.in_season and "contend" in (key, st["close"])
                     else "the lineup is within 2 points per game of the next rank band")
        close_text = f"Close call: {why_close}, so this could as easily be \"{CALL[st['close']].format(season=season, next=next_season)}\"."

    # ---- age risk: starter-level players on this roster ---------------------------------------
    risk = []
    for pid in lg.rosters[rid]:
        rk = lg.risk(pid)
        if rk and rk["two"] is not None:
            c = lg.card(pid)
            c.update(kickoff_age=round(lg.kickoff_age(pid, 0), 1), still_two=rk["two"], age_matters=rk["age_matters"],
                     high=rk["two"] < HIGH_RISK)
            risk.append(c)
    risk.sort(key=lambda c: (c["still_two"], -c["val"]))

    # ---- build around: starters next season and young players ---------------------------------
    keep = []
    for pid in lg.rosters[rid]:
        s_n = lg.starts(rid, ny, pid)
        age = lg.age(pid)
        young = age is not None and age < 25 and lg.value(pid) >= 800
        if not s_n and not young:
            continue
        c = lg.card(pid)
        c["reason"] = (f"Starts at {s_n['label']} in {next_season} ({s_n['ppg']:.1f} ppg)" if s_n
                       else f"Young, projected {lg.ppg(pid, 1) or 0:.1f} ppg in {season + 1}")
        keep.append(c)
    keep.sort(key=lambda c: -c["val"])
    keep = keep[:8]

    # ---- season cards -------------------------------------------------------------------------
    picks_owned = [p for p in lg.picks if p["owner_roster_id"] == rid]

    def draft_of(sy):
        return [{"round": p["round"], "from": lg.names.get(p["original_roster_id"]),
                 "own": p["original_roster_id"] == rid, "exp_slot": p["exp_slot"], "value": round(p["value"] or 0)}
                for p in picks_owned if int(p["season"]) == sy]

    years = []
    for y in range(YEARS):
        sy = season + y
        lu = lg.lineups[rid][y]
        holes, strong = [], []
        for s in lu:
            med = lg.median[y].get(s["label"], 0.0)
            item = {"slot": s["label"], "id": s["pid"], "name": lg.card(s["pid"])["name"] if s["pid"] else None,
                    "ppg": round(s["ppg"], 1), "median": round(med, 1), "gap": round(s["ppg"] - med, 1)}
            if s["ppg"] < med - 1.0:
                holes.append(item)
            elif s["ppg"] > med + 2.0:
                strong.append(item)
        holes.sort(key=lambda h: h["gap"])
        strong.sort(key=lambda h: -h["gap"])
        draft = draft_of(sy)
        goal = _goal(key, y, r[y], st["pt"], lg)
        years.append({
            "season": sy, "goal": goal, "rank": r[y], "strength": lg.strength[rid][y],
            "median_strength": round(lg.median_strength[y], 1), "now": lg.in_season and y == 0,
            "holes": holes[:3], "strong": strong[:3], "draft": draft,
            "moves": _moves(lg, rid, y, holes[:3], draft, risk),
        })
    later = {"season": season + YEARS, "draft": draft_of(season + YEARS),
             "high_risk": [{"id": c["id"], "name": c["name"], "pos": c["pos"], "still_two": c["still_two"]}
                           for c in risk if c["high"]]}

    my_picks = [
        {"season": p["season"], "round": p["round"], "from": lg.names.get(p["original_roster_id"]),
         "own": p["original_roster_id"] == rid, "exp_slot": p["exp_slot"], "p_top3": p["p_top3"],
         "p_slot1": p["p_slot1"], "value": p["value"]}
        for p in picks_owned
    ]
    rk = lg.record.get(rid, {})
    return {
        "roster_id": rid,
        "window": tw.get("window"),
        "season": season, "in_season": lg.in_season,
        "strategy": {"key": key, "title": title, "summary": SUMMARY[key], "target_season": next_season,
                     "why": why, "close": st["close"], "close_text": close_text},
        "outlook": {**odds, "next_season": next_season} if odds else {},
        "ranks": {"rank_now": r[0], "rank_next": r[1]},
        "record": f"{rk.get('wins') or 0}-{rk.get('losses') or 0}" + (f"-{rk['ties']}" if rk.get("ties") else ""),
        "exp_wins": sim.get("exp_wins"),
        "p_playoffs": sim.get("p_playoffs"),
        "p_title": sim.get("p_title"),
        "p_first_pick": sim.get("p_first_pick"),
        "p_top3": sim.get("p_top3"),
        "exp_slot": sim.get("exp_slot"),
        "trade_deadline_week": lg.deadline,
        "weeks_to_deadline": lg.weeks_to_deadline,
        "assets": {"players": tw.get("player_value"), "picks": tw.get("pick_value"), "total": tw.get("total_assets"),
                   "rank": lg.asset_rank[rid]},
        "years": years,
        "later": later,
        "risk": risk,
        "keep": keep,
        "my_picks": my_picks,
    }


def _goal(key: str, y: int, rank: int, p_title: float, lg: League) -> str:
    if key == "contend":
        if y == 0:
            return "Win the title" if p_title >= 0.10 else "Contend"
        return "Contend" if rank <= lg.top + 1 else "Retool"
    if key == "build":
        if y == 0 and lg.in_season:
            return "Sell and reload"
        return "Push for the playoffs" if y == lg.next_y() else "Reassess"
    if y == 0 and lg.in_season:
        return "Sell and collect"
    return "Develop"


def _names(items: list[dict], k: int = 2) -> str:
    names = [i["name"] for i in items[:k] if i.get("name")]
    return " and ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " and " + names[-1]


def _moves(lg: League, rid: int, y: int, holes, draft, risk) -> list[str]:
    """Plain facts for a season card. One projection source per comparison (no now-vs-later ppg)."""
    out = []
    sy = lg.season + y
    if y == 0 and lg.in_season:
        if lg.weeks_to_deadline and lg.trades_now:
            out.append(f"Trade deadline: week {lg.deadline}.")
        else:
            out.append("The trade deadline has passed; trading reopens with the new league year.")
    if draft:
        firsts = [d for d in draft if d["round"] == 1]
        line = f"Draft: {len(draft)} pick{'s' if len(draft) != 1 else ''}"
        if firsts:
            slots = ", ".join(f"1.{round(d['exp_slot']):02d}" if d.get("exp_slot") else "1st" for d in firsts)
            line += f", including {'a first' if len(firsts) == 1 else f'{len(firsts)} firsts'} (about {slots})"
        out.append(line + ". Rookies aren't in the lineup rank (untested).")
    if y == YEARS - 1:
        high = [c for c in risk if c["high"]]
        if high:
            out.append(f"Age risk: {_names(high, 3)} (under {round(100 * HIGH_RISK)}% of starters like "
                       f"{'them' if len(high) > 1 else 'him'} were still starting two seasons later).")
    return out
