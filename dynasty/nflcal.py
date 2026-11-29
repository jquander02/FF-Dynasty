"""NFL calendar helpers: kickoff, draft day, and which week a date falls in."""

from __future__ import annotations

from datetime import date, timedelta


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
