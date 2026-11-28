"""Does each piece of the trade grading earn its keep? Run against the real database.

    python -m dynasty.ablation trades DB     # how much each grading component changes verdicts
    python -m dynasty.ablation dayscale DB   # 'on the day' estimates vs real value snapshots
    python -m dynasty.ablation reliability DB  # signal vs noise in banked points, by baseline

Trade grades have no ground truth, so `trades` reports sensitivity: how many verdicts and how
much value each component moves (a component that changes nothing is complexity for no gain;
one that changes a lot needs a reason). `dayscale` is a real accuracy test: for days that have
true value snapshots, it estimates values the way old trades are estimated and compares.
"""

from __future__ import annotations

import json
import statistics
import sys

from .store import Store


def _spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None

    def ranks(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        r = [0.0] * len(x)
        for k, i in enumerate(order):
            r[i] = k
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return round(num / den, 3) if den else None


def _summary(log: list[dict]) -> tuple[dict, dict]:
    """(trade id -> (winner side or None, [side nets])), (owner -> total once-net)."""
    trades, totals = {}, {}
    for tr in log:
        if tr.get("faab_only"):
            continue
        trades[tr["id"]] = (None if tr["even"] else tr["winner"], [sd["net"] for sd in tr["sides"]])
        for sd in tr["sides"]:
            if sd["user_id"]:
                totals[sd["user_id"]] = totals.get(sd["user_id"], 0) + sd["net_once"]
    return trades, totals


def trades(store: Store) -> dict:
    from . import owners
    base_opts = dict(owners.OPTS)
    base_consts = (owners.BANK_SHRINK, owners.PLAYOFF_WEIGHT, owners.TITLE_WEIGHT)
    variants = [
        ("baseline", {}, None),
        ("vs replacement, not the displaced bench player", {"displaced": False}, None),
        ("no playoff / title weights", {}, ("PLAYOFF_WEIGHT", 1.0, "TITLE_WEIGHT", 1.0)),
        ("no title x3 (playoffs x2 only)", {}, ("TITLE_WEIGHT", 2.0)),
        ("no shrink of banked points", {}, ("BANK_SHRINK", 0)),
        ("no trade trees (value when he left)", {"trees": False}, None),
        ("pieces floored at 0 (unsigned)", {"signed": False}, None),
        ("plain sum (no package discount)", {"p": 1.0}, None),
    ]
    out = {}
    base = None
    for name, opts, consts in variants:
        owners.OPTS.update(base_opts, **opts)
        if consts:
            for k in range(0, len(consts), 2):
                setattr(owners, consts[k], consts[k + 1])
        try:
            tr, tot = _summary(owners.trade_log(store))
        finally:
            owners.OPTS.update(base_opts)
            owners.BANK_SHRINK, owners.PLAYOFF_WEIGHT, owners.TITLE_WEIGHT = base_consts
        if base is None:
            base = (tr, tot)
            out[name] = {"trades": len(tr), "mean_abs_net": round(statistics.mean(
                abs(x) for _, nets in tr.values() for x in nets), 0)}
            continue
        btr, btot = base
        same = [t for t in tr if t in btr]
        flips = sum(1 for t in same if tr[t][0] != btr[t][0])
        dnet = [abs(a - b) for t in same for a, b in zip(tr[t][1], btr[t][1])]
        owners_ = sorted(set(tot) & set(btot))
        out[name] = {"verdicts_changed": f"{flips}/{len(same)}",
                     "mean_abs_net_change": round(statistics.mean(dnet), 0) if dnet else 0,
                     "manager_totals_rank_corr": _spearman([tot[o] for o in owners_], [btot[o] for o in owners_]),
                     "biggest_manager_change": round(max((abs(tot[o] - btot[o]) for o in owners_), default=0))}
    return out


def reliability(store: Store) -> dict:
    """Is the bench-player adjustment in banked points signal or noise? The adjustment is the
    difference between the two baselines (replacement level minus the displaced bench player's
    points). For each player's stint with a team (8+ starts) it's averaged over his odd-numbered
    and even-numbered starts and the halves rank correlated across stints: near 0 means the
    adjustment is week-to-week noise; clearly above 0 means it measures something persistent
    (how good the team's bench really was). The plain per-start gain is shown for scale."""
    from . import owners
    caps = {}
    for key, disp in (("displaced", True), ("replacement", False)):
        cap = {}
        owners.OPTS.update(displaced=disp, capture=cap)
        try:
            owners.trade_log(store)
        finally:
            owners.OPTS.update(displaced=True, capture=None)
        caps[key] = cap["starts"]
    out = {}
    for name, f in (("bench adjustment", lambda d, r: d - r), ("gain vs displaced", lambda d, r: d),
                    ("gain vs replacement", lambda d, r: r)):
        odd, even = [], []
        for k, st in caps["displaced"].items():
            rs = {(x[0], x[1]): x[2] for x in caps["replacement"].get(k, [])}
            g = [f(x[2], rs.get((x[0], x[1]), x[2])) for x in sorted(st, key=lambda x: (x[0], x[1]))]
            if len(g) < 8:
                continue
            odd.append(statistics.mean(g[0::2]))
            even.append(statistics.mean(g[1::2]))
        out[name] = {"stints": len(odd), "split_half_rank_corr": _spearman(odd, even),
                     "mean_per_start": round(statistics.mean(odd + even), 2) if odd else None}
    return out


def dayscale(store: Store) -> dict:
    """Estimate values for days that have real snapshots, as old trades are estimated, and
    compare with the snapshot (rostered QB/RB/WR/TE), plus the verdicts of the trades made on
    such days under both."""
    from . import dayvalues, owners
    from .backtest import add_late_ppg, add_parts, make_bundle
    from . import learned
    hist = owners._History(store)
    if len(hist.dates) < 2:
        return {"error": "need two or more snapshot days"}
    b = make_bundle(store)
    add_late_ppg(b)
    add_parts(b)
    d = learned.Data(b)
    sleeper = {}
    for r in store.query("SELECT player_id, gsis_id FROM player_xref WHERE gsis_id IS NOT NULL"):
        sleeper.setdefault(r["gsis_id"], r["player_id"])
    info = {r["player_id"]: r for r in store.query("SELECT player_id, position FROM player")}
    rostered = {r["player_id"] for r in store.query("SELECT DISTINCT player_id FROM roster_snapshot")}
    first = hist.dates[0]
    curve = sorted((v for p, v in hist.players[first].items()
                    if info.get(p) and info[p]["position"] in ("QB", "RB", "WR", "TE")), reverse=True)
    out = {"curve_from": first, "days": {}}
    cuts = {}
    for day in hist.dates[1:]:
        c = dayvalues.cut_for(day)
        if c not in cuts:
            mv = dayvalues.model_values(d, *c)
            order = sorted(((sleeper[g], v) for g, v in mv.items() if g in sleeper), key=lambda x: -x[1])
            cuts[c] = {p: (curve[i] if i < len(curve) and v > 0 else 0.0) for i, (p, v) in enumerate(order)}
        est = cuts[c]
        real = hist.players[day]
        pids = [p for p in real if p in rostered and p in est and info.get(p)
                and info[p]["position"] in ("QB", "RB", "WR", "TE") and real[p] > 0]
        errs = [abs(est[p] - real[p]) / real[p] for p in pids]
        top = sorted(pids, key=lambda p: -real[p])[:150]
        out["days"][day] = {"cut": dayvalues.cut_key(c), "players": len(pids),
                            "rank_corr": _spearman([est[p] for p in pids], [real[p] for p in pids]),
                            "rank_corr_top150": _spearman([est[p] for p in top], [real[p] for p in top]),
                            "median_rel_error": round(statistics.median(errs), 3) if errs else None}
    # trade verdicts on snapshot days: real values vs estimates (would the estimate have agreed?)
    agree, n = {}, 0
    for tr in owners.trade_log(store):
        if not tr.get("day") or tr["day"].get("est") or len(tr["sides"]) != 2:
            continue
        c = dayvalues.cut_for(tr["day"]["date"])
        est = cuts.get(c)
        if not est:
            continue
        vals = []
        for i, sd in enumerate(tr["sides"]):
            got = [est.get(a["id"]) if a["k"] == "player" else a.get("day") for a in sd["got"] if a["k"] != "faab"]
            vals.append(None if any(v is None for v in got) else owners._package(got, 1.3))
        if None in vals:
            continue
        net = vals[0] - vals[1]
        big = max(vals + [1])
        v_real = tr["day"]["winner"] if not tr["day"]["even"] else None
        n += 1
        for band, key in ((owners.FAIR_EST, "agree_band_25"), (owners.FAIR, "agree_band_10")):
            v_est = None if abs(net) <= band * big else (0 if net > 0 else 1)
            agree[key] = agree.get(key, 0) + (v_est == v_real)
    out["snapshot_trades"] = {"judged": n, **agree}
    return out


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2 or argv[0] not in ("trades", "dayscale", "reliability"):
        print(__doc__)
        return 2
    store = Store(argv[1])
    try:
        res = {"trades": trades, "dayscale": dayscale, "reliability": reliability}[argv[0]](store)
    finally:
        store.close()
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
