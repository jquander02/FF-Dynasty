"""Fit age risk: for a starter-level season (top 12 QB, 24 RB, 36 WR, 12 TE by fantasy points, 6+
games), the chance the player is still starter-level the next season and two seasons later, by
position and age at kickoff. Writes dynasty/data/age_risk.json.

Usage: python tools/fit_age_risk.py DB OUT
- DB: the app's database (player_season in league scoring, nfl_rosters for birth dates).

Model: logistic regression on age and age squared, one per position and horizon. Pre-registered
check (Dec 2, 2026): fit on seasons 2014-20, test on 2021-23; a position's age curve is used only
if it beats that position's flat rate on held-out log loss. Otherwise the flat rate is shown.
The final table is refit on every finished season. Refit once a year, after the season."""
import json, math, sqlite3, sys
from collections import defaultdict
from datetime import date
import numpy as np

DB, OUT = sys.argv[1], sys.argv[2]
START = {"QB": 12, "RB": 24, "WR": 36, "TE": 12}
AGES = range(21, 38)
con = sqlite3.connect(DB)
bd = {}
for g, b in con.execute("SELECT gsis_id, birth_date FROM nfl_rosters WHERE birth_date IS NOT NULL ORDER BY season"):
    bd[g] = b
seasons = defaultdict(dict)
for g, s, pos, games, pts in con.execute("SELECT gsis_id, season, position, games, pts FROM player_season"):
    if g and pos in START:
        seasons[int(s)][g] = (pos, games or 0, pts or 0)
last_full = max(seasons) - 1        # the newest season is still being played


def starters(s):
    out = set()
    for P, k in START.items():
        xs = sorted(((v[2], g) for g, v in seasons[s].items() if v[0] == P and v[1] >= 6), reverse=True)
        out |= {g for _, g in xs[:k]}
    return out


TOP = {s: starters(s) for s in seasons}
rows = []     # (pos, season, age, still next, still two out or None)
for s in sorted(seasons):
    if s + 1 > last_full:
        continue
    for g in TOP[s]:
        if g not in bd:
            continue
        try:
            age = (date(s, 9, 1) - date.fromisoformat(bd[g][:10])).days / 365.25
        except ValueError:
            continue
        two = (g in TOP[s + 2]) if s + 2 <= last_full else None
        rows.append((seasons[s][g][0], s, age, g in TOP[s + 1], two))


def fit(xs, ys, ridge=1.0):
    X = np.column_stack([np.ones(len(xs)), (np.array(xs) - 26) / 4, ((np.array(xs) - 26) / 4) ** 2])
    y = np.array(ys, float)
    w = np.zeros(3)
    for _ in range(50):
        p = 1 / (1 + np.exp(-X @ w))
        H = X.T @ (X * (p * (1 - p))[:, None]) + ridge * np.diag([0, 1, 1])
        w = w + np.linalg.solve(H, X.T @ (y - p) - ridge * np.diag([0, 1, 1]) @ w)
    return w


def pred(w, a):
    z = w[0] + w[1] * (a - 26) / 4 + w[2] * ((a - 26) / 4) ** 2
    return 1 / (1 + math.exp(-z))


def ll(ps, ys):
    return -sum(math.log(min(max(p, 1e-4), 1 - 1e-4)) if y else math.log(min(max(1 - p, 1e-4), 1 - 1e-4))
                for p, y in zip(ps, ys)) / len(ys)


out = {"starter_cut": START, "seasons": [min(seasons), last_full], "check": {}, "positions": {}}
for P in START:
    pos_out = {}
    for hz, idx in (("next", 3), ("two", 4)):
        data = [(r[2], r[idx], r[1]) for r in rows if r[0] == P and r[idx] is not None]
        tr = [(a, y) for a, y, s in data if s <= 2020]
        te = [(a, y) for a, y, s in data if 2021 <= s <= 2023]
        w = fit([a for a, _ in tr], [y for _, y in tr])
        flat = sum(y for _, y in tr) / len(tr)
        ll_age = ll([pred(w, a) for a, _ in te], [y for _, y in te])
        ll_flat = ll([flat] * len(te), [y for _, y in te])
        use_age = ll_age < ll_flat
        out["check"][f"{P}_{hz}"] = {"n_fit": len(tr), "n_test": len(te), "logloss_age": round(ll_age, 4),
                                     "logloss_flat": round(ll_flat, 4), "age_curve_used": use_age}
        allw = fit([a for a, _, _ in data], [y for _, y, _ in data])
        allflat = sum(y for _, y, _ in data) / len(data)
        n_by_age = defaultdict(int)
        for a, _, _ in data:
            n_by_age[int(a)] += 1
        pos_out[hz] = {str(a): round(pred(allw, a + 0.5) if use_age else allflat, 3) for a in AGES}
        pos_out[f"n_{hz}"] = {str(a): n_by_age.get(a, 0) for a in AGES}
        pos_out[f"age_curve_{hz}"] = use_age
    out["positions"][P] = pos_out
json.dump(out, open(OUT, "w"), indent=1)
for k, v in out["check"].items():
    print(k, v)
for P in START:
    print(P, "next:", {a: out["positions"][P]["next"][str(a)] for a in range(22, 35, 2)})
    print(P, "two: ", {a: out["positions"][P]["two"][str(a)] for a in range(22, 35, 2)})
