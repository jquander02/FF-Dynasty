"""DynastyProcess player values on each past trade date of this league (before daily snapshots).
Writes dynasty/data/dp_on_day.json.gz.

Usage: python tools/dp_on_day.py DP_REPO TRADES_JSON OUT FIRST_SNAPSHOT_DATE
- DP_REPO: a clone of https://github.com/dynastyprocess/data (a blobless clone is enough).
- TRADES_JSON: the app's exported trades.json (site/data or the site-data branch).
Only needed again if trades from before the first daily snapshot are ever added."""
import csv, gzip, io, json, subprocess, sys
DP, TRADES, OUT, FIRST = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
git = lambda *a: subprocess.run(["git", "-C", DP] + list(a), capture_output=True, text=True, check=True).stdout
commits = []
for line in git("log", "--format=%H %ad", "--date=short", "--", "files/values-players.csv").splitlines():
    h, d = line.split()
    commits.append((d, h))
commits.sort()
ids = {}
for r in csv.DictReader(io.StringIO(git("show", "HEAD:files/db_playerids.csv"))):
    if r.get("fantasypros_id") not in (None, "", "NA") and r.get("sleeper_id") not in (None, "", "NA"):
        ids[r["fantasypros_id"]] = r["sleeper_id"]
import time
days = sorted({d for t in json.load(open(TRADES)) if t.get("ts") for d in [time.strftime("%Y-%m-%d", time.gmtime(t["ts"] / 1000))] if d < FIRST})
need = {}
for day in days:
    c = [x for x in commits if x[0] <= day]
    if c:
        need.setdefault(c[-1], []).append(day)
out = {"source": "DynastyProcess values-players.csv (value_1qb) at the latest commit on or before each day",
       "days": {}, "snapshots": {}}
for (d, h), ds in sorted(need.items()):
    vals = {}
    for r in csv.DictReader(io.StringIO(git("show", f"{h}:files/values-players.csv"))):
        sid = ids.get(r.get("fp_id") or "")
        v = r.get("value_1qb")
        if sid and v not in (None, "", "NA"):
            vals[sid] = float(v)
    if len(vals) < 200:
        continue
    out["snapshots"][d] = vals
    for day in ds:
        out["days"][day] = d
json.dump(out, gzip.open(OUT, "wt"))
print(len(days), "trade days;", len(out["snapshots"]), "snapshots;", sum(len(v) for v in out["snapshots"].values()), "values")
