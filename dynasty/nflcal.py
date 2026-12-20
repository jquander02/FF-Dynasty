"""NFL calendar helpers: kickoff, draft day, league season phase, and which week a date falls in."""

from __future__ import annotations

import math
from datetime import date, timedelta


def league_phase(lg, state: dict | None) -> dict:
    """Fantasy-season state from Sleeper's league_season row and /state/nfl.

    Sleeper sets season_type='post' and resets week to 1..4 during the NFL playoffs (January),
    after the fantasy season has already ended. Fantasy play is only in-season during the NFL
    regular season up through the league's final playoff week (and before the league is complete).
    """
    state = state or {}
    d = dict(lg) if not isinstance(lg, dict) else lg
    season = int(d["season"])
    status = d.get("status")
    po_start = int(d.get("playoff_week_start") or 15)
    po_teams = int(d.get("playoff_teams") or 6)
    rounds = max(1, math.ceil(math.log2(max(2, po_teams))))
    last_week = po_start + rounds - 1

    same_season = str(state.get("season") or "") == str(season)
    stype = state.get("season_type")
    week = int(state.get("week") or 0)
    past_final = week > last_week
    in_season = bool(same_season and stype == "regular" and status != "complete" and not past_final)
    season_over = bool(
        status == "complete"
        or (same_season and stype == "post")
        or (same_season and stype == "regular" and past_final)
    )
    return {
        "season": season,
        "in_season": in_season,
        "season_over": season_over,
        "week": week if in_season else 0,
        "playoff_week_start": po_start,
        "last_playoff_week": last_week,
    }


def kickoff(season: int) -> date:
    """NFL kickoff: the Thursday after Labor Day (first Monday of September)."""
    d = date(season, 9, 1)
    labor = d + timedelta(days=(0 - d.weekday()) % 7)
    return labor + timedelta(days=3)


def nfl_draft(season: int) -> date:
    """First day of the NFL draft: the last Thursday of April."""
    d = date(season, 4, 30)
    return d - timedelta(days=(d.weekday() - 3) % 7)


def cut_for(day: str) -> tuple[int, int]:
    """(season, weeks played) as of a date (YYYY-MM-DD).

    Before kickoff (and January/February, after the last season) it's the coming season with no
    weeks played; during the season, the weeks finished by then (a week ends the Monday after its
    Thursday game). Weeks -1 means the offseason before that year's NFL draft (no rookies yet)."""
    d = date.fromisoformat(day)
    y = d.year
    if d < nfl_draft(y):
        return y, -1
    k0 = kickoff(y)
    if d < k0:
        return y, 0
    done = (d - k0).days
    weeks = 0 if done < 5 else (done - 5) // 7 + 1
    return y, min(weeks, 18)


def cut_key(cut: tuple[int, int]) -> str:
    return f"{cut[0]}w{cut[1]}"
