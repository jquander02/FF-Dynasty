"""One dynasty value per player: the market's.

The value is FantasyCalc's (built from real trades). A player FantasyCalc doesn't list gets
DynastyProcess's value, and only when no complete market list exists at all (both sources down or
stale) is an old market value used. DynastyProcess is put on FantasyCalc's scale by rank: the
player ranked Nth by it gets the value FantasyCalc gives its own Nth player. The projection model
that once fed values was retired on Nov 28, 2026 (see dynasty/projections.py).

value_weights in config.yaml can still blend the three (they were model 0.6, FantasyCalc 0.3,
DynastyProcess 0.1 until November 2026, when real trades showed the market beats any blend).
"""

from __future__ import annotations

import logging

import time
from .store import Store

log = logging.getLogger(__name__)
# Values are the market's: FantasyCalc, with DynastyProcess (mapped onto FantasyCalc's scale) for
# players FantasyCalc doesn't list. On real trades the market both priced trades and picked their
# winners better than any blend with the retired model (README "Trade model study").
DEFAULT_WEIGHTS = {"model": 0.0, "fantasycalc": 1.0, "dynastyprocess": 0.0}
STALE_DAYS = 21   # a market source whose data is older than this drops out of the blend
SCHEMA = """
CREATE TABLE IF NOT EXISTS player_value (
    snapshot_date TEXT, player_id TEXT, position TEXT,
    value REAL, overall_rank INTEGER, position_rank INTEGER,
    model_scaled REAL, fc_value REAL, dp_scaled REAL, model_raw REAL,
    PRIMARY KEY (snapshot_date, player_id)
);
"""


def rank_map(scores: dict[str, float], curve: list[float]) -> dict[str, float]:
    """Map positive scores onto a descending value curve by rank; zeros stay zero."""
    if not curve:
        return {}
    pos = sorted(((v, k) for k, v in scores.items() if v and v > 0), reverse=True)
    out = {k: 0.0 for k, v in scores.items() if not v or v <= 0}
    last_score = pos[len(curve) - 1][0] if len(pos) >= len(curve) else None
    for i, (v, k) in enumerate(pos):
        if i < len(curve):
            out[k] = curve[i]
        else:  # below the curve's end: scale the last value down proportionally
            out[k] = curve[-1] * (v / last_score) if last_score else 0.0
    return out


FULL_LIST = 300   # a market source listing this many players counts as complete


def build(store: Store, weights: dict | None = None) -> dict:
    w = dict(DEFAULT_WEIGHTS)
    w.update(weights or {})
    cfg_w = dict(w)
    store.conn.executescript(SCHEMA)
    has_market = bool(store.query("SELECT 1 FROM sqlite_master WHERE name='market_value'"))

    def latest(source: str) -> dict[str, float]:
        if not has_market:
            return {}
        rows = store.query(
            """SELECT player_id, value FROM market_value
               WHERE source=? AND player_id IS NOT NULL AND position != 'PICK'
                 AND snapshot_date=(SELECT MAX(snapshot_date) FROM market_value WHERE source=?)""",
            (source, source),
        )
        return {r["player_id"]: r["value"] or 0.0 for r in rows}

    fc = latest("fantasycalc")
    dp = latest("dynastyprocess")
    # freshness: our last successful pull, or for DynastyProcess the date FantasyPros was scraped
    import datetime as _dt
    import json as _json
    stale = {}
    today_d = _dt.datetime.now(_dt.timezone.utc).date()
    for src in ("fantasycalc", "dynastyprocess"):
        if not has_market:
            continue
        r = store.query("SELECT MAX(snapshot_date) d FROM market_value WHERE source=?", (src,))[0]["d"]
        dates = [r] if r else []
        if src == "dynastyprocess" and r:
            for x in store.query("SELECT extra FROM market_value WHERE source=? AND snapshot_date=? LIMIT 50", (src, r)):
                try:
                    sd = _json.loads(x["extra"] or "{}").get("scrape_date")
                except ValueError:
                    sd = None
                if sd:
                    dates.append(sd)
            dates = [min(dates)]
        if dates:
            try:
                age = (today_d - _dt.date.fromisoformat(str(dates[0])[:10])).days
            except ValueError:
                age = 0
            if age > STALE_DAYS:
                stale[src] = age
                w[src] = 0.0
                log.warning("%s data is %d days old: left out of the value blend", src, age)
    # The projection model is retired (dynasty/projections.py): values are the market's alone.
    proj: dict = {}
    if stale and len(stale) == sum(1 for s in ("fantasycalc", "dynastyprocess") if latest(s)):
        # every market source is stale: an old market value beats none at all
        log.warning("all market sources are stale: using them anyway")
        w = dict(DEFAULT_WEIGHTS)
        w.update(weights or {})
        stale = {k: -v for k, v in stale.items()}

    curve = sorted((v for v in fc.values() if v > 0), reverse=True)
    if not curve:  # no FantasyCalc today: fall back to DP's own curve, then a flat 0-10000 scale
        curve = sorted((v for v in dp.values() if v > 0), reverse=True)
    if not curve:
        n = max(1, sum(1 for _, v in proj.values() if v > 0))
        curve = [10000 * (1 - i / n) ** 2 for i in range(n)]

    model_scaled = rank_map({k: v for k, (_, v) in proj.items()}, curve)
    # Rank DynastyProcess on its full list (incl. players we couldn't map) so ranks aren't inflated.
    dp_scaled = {}
    if dp:
        rows = store.query(
            """SELECT key, player_id, value FROM market_value
               WHERE source='dynastyprocess' AND position != 'PICK'
                 AND snapshot_date=(SELECT MAX(snapshot_date) FROM market_value WHERE source='dynastyprocess')"""
        )
        by_key = rank_map({r["key"]: r["value"] or 0.0 for r in rows}, curve)
        dp_scaled = {r["player_id"]: by_key[r["key"]] for r in rows if r["player_id"] and r["key"] in by_key}

    pos_of = {k: p for k, (p, _) in proj.items()}
    need = (set(fc) | set(dp)) - set(pos_of)
    if need:
        for r in store.query("SELECT player_id, position FROM player"):
            if r["player_id"] in need:
                pos_of[r["player_id"]] = r["position"]

    # A market list this long covers every player anyone would roster: being left off it is evidence
    # of near-zero value, so it counts as 0 rather than dropping out (which handed the player's
    # whole value to the model alone and let unsigned backups rank like starters)
    full_fc = len(fc) >= FULL_LIST and w["fantasycalc"] > 0
    full_dp = len(dp_scaled) >= FULL_LIST and w["dynastyprocess"] > 0
    dp_ok = stale.get("dynastyprocess", 0) <= 0
    any_full = (len(fc) >= FULL_LIST and stale.get("fantasycalc", 0) <= 0) or (len(dp_scaled) >= FULL_LIST and dp_ok)
    rows = []
    mix: dict[str, int] = {}
    for pid in set(model_scaled) | set(fc) | set(dp_scaled):
        val, src = combine(fc.get(pid), dp_scaled.get(pid), model_scaled.get(pid), w, full_fc, full_dp,
                           dp_ok, any_full)
        mix[src] = mix.get(src, 0) + 1
        rows.append({
            "player_id": pid,
            "position": pos_of.get(pid),
            "value": round(val, 1),
            "model_scaled": round(model_scaled[pid], 1) if pid in model_scaled else None,
            "fc_value": fc.get(pid),
            "dp_scaled": round(dp_scaled[pid], 1) if pid in dp_scaled else None,
            "model_raw": proj.get(pid, (None, None))[1],
        })
    _rank_and_write(store, rows, time.strftime("%Y-%m-%d", time.gmtime()))
    # Never rebase historical snapshots with staleness-zeroed weights from a temporary outage today
    rebased = rebase_history(store, cfg_w) if not stale else 0
    return {
        "valued": len(rows),
        "with_model": len(model_scaled),
        "stale_sources": stale or None,
        "with_fantasycalc": len(fc),
        "with_dynastyprocess": len(dp_scaled),
        "value_source": mix,
        "history_rebased": rebased or None,
    }


def _rank_and_write(store: Store, rows: list[dict], d: str):
    rows.sort(key=lambda r: -r["value"])
    pos_counter: dict[str, int] = {}
    for i, r in enumerate(rows, 1):
        r["overall_rank"] = i
        pos_counter[r["position"]] = pos_counter.get(r["position"], 0) + 1
        r["position_rank"] = pos_counter[r["position"]]
        r["snapshot_date"] = d
    store.delete("player_value", "snapshot_date=?", (d,))
    store.upsert("player_value", rows)
    store.commit()


def rebase_history(store: Store, w: dict) -> int:
    """Recompute past snapshots' values under today's rule from the parts each one stored
    (FantasyCalc, DynastyProcess, model), so trends and past-trade grades aren't a mix of rules.
    Returns how many snapshot days changed."""
    changed = 0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    for (d,) in [(r["d"],) for r in store.query("SELECT DISTINCT snapshot_date d FROM player_value WHERE snapshot_date<?",
                                               (today,))]:
        old = store.query("SELECT * FROM player_value WHERE snapshot_date=?", (d,))
        n_fc = sum(1 for r in old if r["fc_value"] is not None)
        n_dp = sum(1 for r in old if r["dp_scaled"] is not None)
        full_fc = n_fc >= FULL_LIST and w["fantasycalc"] > 0
        full_dp = n_dp >= FULL_LIST and w["dynastyprocess"] > 0
        any_full = n_fc >= FULL_LIST or n_dp >= FULL_LIST
        rows, diff = [], False
        for r in old:
            v, _ = combine(r["fc_value"], r["dp_scaled"], r["model_scaled"], w, full_fc, full_dp, True, any_full)
            v = round(v, 1)
            diff = diff or abs(v - (r["value"] or 0.0)) > 0.05
            rows.append({k: r[k] for k in r.keys()} | {"value": v})
        if diff:
            _rank_and_write(store, rows, d)
            changed += 1
    return changed


def combine(fc_v, dp_v, model_v, w: dict, full_fc: bool, full_dp: bool, dp_ok: bool = True,
            any_full: bool = True) -> tuple[float, str]:
    """One player's value and where it came from.

    The weighted sources that list the player are blended (with a 0 for being left off a complete
    weighted list: a list that long covers everyone anyone would roster). A player none of them
    list falls back to DynastyProcess, then, only when there's no complete market list at all, to
    the model; otherwise he's worth nothing to the market."""
    parts = []
    if model_v is not None and w["model"] > 0:
        parts.append((w["model"], model_v))
    if fc_v is not None and w["fantasycalc"] > 0:
        parts.append((w["fantasycalc"], fc_v))
    if dp_v is not None and w["dynastyprocess"] > 0:
        parts.append((w["dynastyprocess"], dp_v))
    if parts:
        names = [n for n, v in (("model", model_v), ("fantasycalc", fc_v), ("dynastyprocess", dp_v))
                 if v is not None and w[n] > 0]
        src = names[0] if len(names) == 1 else "blend"
        if fc_v is None and full_fc:
            parts.append((w["fantasycalc"], 0.0))
        if dp_v is None and full_dp:
            parts.append((w["dynastyprocess"], 0.0))
        tw = sum(a for a, _ in parts)
        return (sum(a * b for a, b in parts) / tw if tw else 0.0), src
    if dp_v is not None and dp_ok:
        return dp_v, "dynastyprocess"
    if model_v is not None and not any_full:
        return model_v, "model"
    return 0.0, "none"
