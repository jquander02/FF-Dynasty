"""How real managers price a trade: would the other side accept it?

Fitted on 619 real two-team trades from Sleeper dynasty leagues like this one (1 QB, 10-14 teams)
made on days we have FantasyCalc values for (Oct 16 - Nov 28, 2026; dynasty/market_trades.py,
dynasty/tradeset.py), and checked by an independent review (README "Trade model study"):

    market value of a side = (sum of (m_i * v_i)^P)^(1/P)

v_i is FantasyCalc's value (a generic pick of that round for picks), m_i a multiplier for what
managers pay more or less for than FantasyCalc says, P = 1.53. Held out by league, this prices
real trades better than anything else tried (mean squared log gap 0.090, vs 0.133 for the app's
own values with P = 1.3); FantasyCalc's values come from real trades, which is why they price
trades best. This is about acceptance, not who wins: the trade verdict judges that, on player values with
the app's packaging, lineup and roster effects.

The verdict bands are where real accepted trades fall: half are within 0.17 in log ratio
(about 19%), 80% within 0.35 (about 42%), and only 10% beyond 0.47 (about 60%).
"""

from __future__ import annotations

import math
import re

from .store import Store

P = 1.53
PICK_MULT = {(0, 1): 1.02, (0, 2): 1.07, (0, 3): 1.04,   # (years after the next rookie draft, round)
             (1, 1): 1.33, (1, 2): 1.14}
POS_MULT = {"QB": 1.10, "RB": 0.92}
EVEN, FAIR, LOPSIDED = 0.17, 0.35, 0.47
NO_FC_FLOOR = 25.0          # a player FantasyCalc doesn't list is worth next to nothing to the market


def next_draft(store: Store) -> int:
    """Season of the next rookie draft in this league."""
    lg = store.query("SELECT league_id, season FROM league_season WHERE is_current=1")[0]
    if not store.query("SELECT 1 FROM sqlite_master WHERE name='draft'"):
        return int(lg["season"])
    done = store.query("SELECT 1 FROM draft WHERE league_id=? AND season=? AND status='complete'",
                       (lg["league_id"], str(lg["season"])))
    return int(lg["season"]) + (1 if done else 0)


def fc_pick_values(store: Store) -> dict:
    """{(season, round): FantasyCalc's value of a generic pick} from the latest pull."""
    if not store.query("SELECT 1 FROM sqlite_master WHERE name='market_value'"):
        return {}
    d = store.query("SELECT MAX(snapshot_date) d FROM market_value WHERE source='fantasycalc'")
    if not d or not d[0]["d"]:
        return {}
    acc = {}
    for r in store.query("SELECT name, value FROM market_value WHERE source='fantasycalc' AND position='PICK' "
                         "AND snapshot_date=?", (d[0]["d"],)):
        m = re.search(r"(20\d\d)\D+(\d)", r["name"] or "")
        if m and r["value"]:
            acc.setdefault((int(m.group(1)), int(m.group(2))), []).append(r["value"])
    return {k: sum(v) / len(v) for k, v in acc.items()}


def pick_value(fc_picks: dict, season: int, rnd: int, first: int) -> float:
    """A generic pick of that season and round, with the fitted multiplier."""
    if not fc_picks:
        return 0.0
    v = fc_picks.get((season, rnd))
    if v is None:   # beyond FantasyCalc's list: its furthest year of that round
        same = sorted((s, x) for (s, r), x in fc_picks.items() if r == rnd)
        v = same[-1][1] if same else 0.0
    return v * PICK_MULT.get((season - first, rnd), 1.0)


def player_value(fc: float | None, pos: str | None) -> float:
    v = fc if fc else NO_FC_FLOOR
    return v * POS_MULT.get(pos, 1.0)


def package(vals: list[float]) -> float:
    vals = [max(0.0, v) for v in vals]
    return sum(v ** P for v in vals) ** (1 / P) if vals else 0.0


def verdict(gets: list[float], gives: list[float]) -> dict:
    """From the side that gets `gets` and gives `gives`: log ratio and a label."""
    a, b = package(gets), package(gives)
    if a <= 0 or b <= 0:
        return {"log_ratio": None, "label": None}
    r = math.log(a / b)
    x = abs(r)
    label = ("even" if x <= EVEN else "fair" if x <= FAIR else "uneven" if x <= LOPSIDED else "lopsided")
    return {"log_ratio": round(r, 3), "label": label, "gets": round(a), "gives": round(b)}


def meta(store: Store) -> dict:
    """What the app needs to price trades the same way (exported in meta.json)."""
    picks = fc_pick_values(store)
    return {"p": P, "pick_mult": {f"{k[0]}-{k[1]}": v for k, v in PICK_MULT.items()}, "pos_mult": POS_MULT,
            "bands": {"even": EVEN, "fair": FAIR, "lopsided": LOPSIDED}, "no_fc": NO_FC_FLOOR,
            "next_draft": next_draft(store), "fc_picks": {f"{s}-{r}": round(v) for (s, r), v in picks.items()}}
