"""Fit market-implied points per game: positional market rank -> PPG h seasons ahead, by
position x age band x phase (in season Sep-Jan / offseason Feb-Aug). Writes dynasty/data/implied_ppg.json.

Usage: python tools/fit_implied_ppg.py SEASONS_BUNDLE PANEL OUT
- SEASONS_BUNDLE: gzipped JSON with "seasons": [{gsis_id, season, ppg, games}, ...] in league scoring
  (the Nov 2026 fit used the retired backtest bundle; player_season from the app's database has
  the same fields).
- PANEL: pickled DataFrame of monthly DynastyProcess snapshots (from its git history, values-players.csv)
  with columns pos, value_1qb, gsis, age2 (age at the snapshot), asof (date) and tgt (the first season
  kicking off after the snapshot).
Refit once a year, after the season, so the newest season's outcomes count."""
import json, gzip, pickle, sys
import numpy as np, pandas as pd
from sklearn.isotonic import IsotonicRegression
SD = sys.argv[1]; PANEL = sys.argv[2]; OUT = sys.argv[3]
b = json.load(gzip.open(SD))
ppg = {(r['gsis_id'], int(r['season'])): (r['ppg'], r['games']) for r in b['seasons'] if r.get('ppg') is not None}
last_full = max(int(r['season']) for r in b['seasons']) - 1   # current season incomplete
p = pickle.load(open(PANEL, 'rb'))
p = p[p['pos'].isin(['QB', 'RB', 'WR', 'TE']) & p['value_1qb'].notna() & p['gsis'].notna()].copy()
p['asof'] = pd.to_datetime(p['asof'])
p['prank'] = p.groupby(['asof', 'pos'])['value_1qb'].rank(ascending=False, method='first')
p['phase'] = np.where(p['asof'].dt.month.isin([9, 10, 11, 12, 1]), 'in', 'off')
p['band'] = np.select([p['age2'] <= 24.5, p['age2'] <= 28.5], ['<=24', '25-28'], '29+')
SHRINK = 300
MAXR = {'QB': 40, 'RB': 80, 'WR': 110, 'TE': 40}
out = {"rank_max": MAXR, "curves": {}, "n": {}}
for h in (1, 2, 3):
    rows = []
    for r in p.itertuples():
        T = int(r.tgt) + h - 1
        if T > last_full:
            continue
        v = ppg.get((r.gsis, T))
        if v and v[1] >= 4:
            rows.append((r.phase, r.pos, r.band, r.prank, v[0]))
    d = pd.DataFrame(rows, columns=['phase', 'pos', 'band', 'prank', 'ppg'])

    def curve(g, pos):
        iso = IsotonicRegression(increasing=False, out_of_bounds='clip').fit(g.prank, g.ppg)
        xs = np.arange(1, MAXR[pos] + 1)
        ys = iso.predict(xs)
        k = max(3, MAXR[pos] // 12)   # smooth the isotonic steps, staying non-increasing
        ys = pd.Series(ys).rolling(k, center=True, min_periods=1).mean().values
        return np.minimum.accumulate(ys)

    for (ph, pos), gp in d.groupby(['phase', 'pos']):
        gp = gp[gp.prank <= MAXR[pos]]
        pooled = curve(gp, pos)
        for band in ('<=24', '25-28', '29+'):
            g = gp[gp.band == band]
            n = len(g)
            ys = pooled if n < 20 else (n / (n + SHRINK)) * curve(g, pos) + (SHRINK / (n + SHRINK)) * pooled
            ys = np.minimum.accumulate(ys)
            out["curves"].setdefault(ph, {}).setdefault(str(h), {}).setdefault(pos, {})[band] = [round(float(y), 2) for y in ys]
            out["n"][f"{ph}|{h}|{pos}|{band}"] = int(n)
json.dump(out, open(OUT, 'w'))
for k, v in sorted(out["n"].items()):
    print(k, v)
c = out["curves"]
for ph in c:
    for pos in ('QB', 'RB', 'WR', 'TE'):
        print(ph, pos, {h: {b: (c[ph][h][pos][b][0], c[ph][h][pos][b][len(c[ph][h][pos][b])//2]) for b in c[ph][h].get(pos, {})} for h in c[ph]})
