"""Looking for a real edge over the Polymarket crowd, judged only where a bet could really have been placed.

The main model (app/updown/model.py) predicts Up from scratch and is trained mostly on backfilled minute TRADE prices,
which lag BTC by up to a minute. On those rows "the market is stale, trust z" is a winning lesson; on live rows the
crowd is not stale, so the lesson does not carry over (live log loss 0.489 vs the market's 0.486, 2026-11-30).

This module asks a narrower, honest question: given the market's own price, is there anything that moves the
probability AWAY from it in a way that holds up on later windows? So it is a residual model:

    logit P(Up) = logit(market mid) + b + w . features        (the market is the starting point, not one input of many)

trained and judged ONLY on live snapshots with real asks (both sides), with walk-forward validation by time: every
prediction comes from a model fitted on earlier windows only. Inputs the market may price slowly:

    calibration   logit(market)              is the crowd over- or under-confident (favourite-longshot bias)?
    fair value    gap = logit(TWAP random walk) - logit(market), and gap x lateness
    flow          market momentum (30 s), lag (fair value moved, market did not), the spread
    vol           realised volatility regime (15 min vs 60 min)
    book          order-book imbalance near the top of both outcome books        (recorded from migration 22 on)
    perp          Binance/Bybit perp vs our BTC price, its 30 s lead, funding    (recorded from migration 22 on)

`research()` compares these feature groups against the market, replays selective betting (bet only where the model
disagrees with the price by at least an edge, filled one tick later and 1 cent worse) and prints a verdict. It never
uses backfill rows, and it says so plainly when nothing beats the market.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from statistics import NormalDist

import numpy as np

from app.config import Settings, get_settings
from app.db import get_pool
from app.updown import features as ft
from app.updown import model as md

log = logging.getLogger(__name__)
_N = NormalDist()

EDGE_FEATURES = ("mkt_logit", "gap", "gap_late", "mkt_mom", "lag", "spread", "vol_regime", "book_imb", "perp_z", "perp_lead", "funding")
GROUPS = {
    "calibration": ("mkt_logit",),
    "fair_value": ("gap", "gap_late"),
    "flow": ("mkt_mom", "lag", "spread"),
    "vol": ("vol_regime",),
    "book": ("book_imb",),
    "perp": ("perp_z", "perp_lead", "funding"),
}
# Feature sets compared in research, each adding to the one before.
SETS = (
    ("market calibration", ("calibration",)),
    ("+ fair value (TWAP gap)", ("calibration", "fair_value")),
    ("+ flow (momentum, lag, spread)", ("calibration", "fair_value", "flow")),
    ("+ volatility regime", ("calibration", "fair_value", "flow", "vol")),
    ("+ order book and perp lead", ("calibration", "fair_value", "flow", "vol", "book", "perp")),
)
LOOKBACK_S = 30      # momentum / lead horizon
L2 = 10.0            # ridge penalty on standardised weights: few hundred windows, so shrink hard toward the market
MIN_WINDOWS = 40     # fewer live windows than this: nothing can be judged
EDGES = (0.03, 0.05, 0.08)
AGENT_EDGE = 0.05    # the shadow agent "edge" bets when P(side) beats the cost by this much (app/updown/agents.py)


def _logit(p: float) -> float:
    return ft.logit(p)


# ----------------------------------------------------------------------------------------------- per-tick features
def tick_row(*, at: float, secs_left: float, p_mkt: float, btc: float, price_to_beat: float, sig: float, sig15: float,
             up_ask: float | None, down_ask: float | None, micro: dict | None) -> dict:
    """What one tick contributes to the history a feature vector is built from (the same in research and live)."""
    tl = ft.twap_seconds_left(secs_left)
    scale = sig * math.sqrt(tl / 60)
    z_twap = min(max(math.log(btc / price_to_beat) / scale, -8.0), 8.0)
    m = micro or {}
    return {"at": at, "secs_left": secs_left, "p_mkt": p_mkt, "p_twap": _N.cdf(z_twap), "btc": btc, "scale": scale,
            "vol_regime": math.log(max(sig15, 1e-6) / max(sig, 1e-6)), "up_ask": up_ask, "down_ask": down_ask,
            "up_bid_sz": m.get("up_bid_sz"), "up_ask_sz": m.get("up_ask_sz"), "down_bid_sz": m.get("down_bid_sz"),
            "down_ask_sz": m.get("down_ask_sz"), "perp": m.get("perp"), "funding": m.get("funding")}


def _before(hist: list[dict], at: float) -> dict | None:
    """The latest earlier tick at least ~LOOKBACK_S old (and not older than twice that)."""
    for h in reversed(hist[:-1]):
        if h["at"] <= at - LOOKBACK_S + 5:
            return h if h["at"] >= at - 2 * LOOKBACK_S else None
    return None


def _imb(bid: float | None, ask: float | None) -> float:
    return 0.0 if not bid or not ask or bid + ask <= 0 else (bid - ask) / (bid + ask)


def features(hist: list[dict]) -> np.ndarray:
    """EDGE_FEATURES for the last tick of one window's history (earlier ticks only feed momentum and lead)."""
    t = hist[-1]
    lm, lt = _logit(t["p_mkt"]), _logit(t["p_twap"])
    gap = min(max(lt - lm, -4.0), 4.0)
    prev = _before(hist, t["at"])
    mom = lag = lead = 0.0
    if prev is not None:
        mom = min(max(lm - _logit(prev["p_mkt"]), -3.0), 3.0)
        lag = min(max((lt - _logit(prev["p_twap"])) - mom, -4.0), 4.0)
        if t["perp"] and prev["perp"]:
            lead = (math.log(t["perp"] / prev["perp"]) - math.log(t["btc"] / prev["btc"])) / t["scale"]
    spread = (t["up_ask"] + t["down_ask"] - 1.0) if t["up_ask"] is not None and t["down_ask"] is not None else 0.0
    book = (_imb(t["up_bid_sz"], t["up_ask_sz"]) - _imb(t["down_bid_sz"], t["down_ask_sz"])) / 2
    perp_z = 0.0
    gaps = [math.log(h["perp"] / h["btc"]) for h in hist[:-1] if h["perp"]]
    if t["perp"] and len(gaps) >= 3:  # the perp premium moves slowly; its jump against this window's own average is the signal
        perp_z = (math.log(t["perp"] / t["btc"]) - float(np.mean(gaps))) / t["scale"]
    fund = (t["funding"] or 0.0) * 1e4
    return np.array([lm, gap, gap * math.exp(-t["secs_left"] / 90), mom, lag, spread, t["vol_regime"], book,
                     min(max(perp_z, -4.0), 4.0), min(max(lead, -4.0), 4.0), min(max(fund, -10.0), 10.0)], dtype=float)


# ----------------------------------------------------------------------------------------------- the residual model
def _cols(groups) -> list[int]:
    names = [f for g in groups for f in GROUPS[g]]
    return [EDGE_FEATURES.index(f) for f in names]


def fit(F: np.ndarray, y: np.ndarray, offset: np.ndarray, names: list[str], l2: float = L2) -> dict:
    """Ridge logistic regression with the market's logit as a fixed offset (Newton steps; no intercept penalty)."""
    scale = np.sqrt(np.mean(F ** 2, axis=0)) if len(F) else np.ones(F.shape[1])
    scale[scale < 1e-9] = 1.0
    Z = np.column_stack([np.ones(len(F)), F / scale])
    w = np.zeros(Z.shape[1])
    pen = np.full(Z.shape[1], l2)
    pen[0] = 1e-6
    for _ in range(50):
        p = 1 / (1 + np.exp(-np.clip(offset + Z @ w, -30, 30)))
        g = Z.T @ (p - y) + pen * w
        H = (Z * (p * (1 - p))[:, None]).T @ Z + np.diag(pen)
        step = np.linalg.solve(H, g)
        w -= step
        if np.max(np.abs(step)) < 1e-7:
            break
    return {"kind": "edge", "features": names, "scale": scale.tolist(), "b": float(w[0]), "w": w[1:].tolist()}


def predict(params: dict, F: np.ndarray, p_mkt: np.ndarray) -> np.ndarray:
    """P(Up). `F` holds all EDGE_FEATURES; the params pick the ones they were fitted on."""
    idx = [EDGE_FEATURES.index(f) for f in params["features"]]
    F = np.atleast_2d(F)[:, idx]
    off = np.array([_logit(float(p)) for p in np.atleast_1d(p_mkt)])
    eta = off + params["b"] + (F / np.array(params["scale"])) @ np.array(params["w"])
    return 1 / (1 + np.exp(-np.clip(eta, -30, 30)))


def usable(params: dict | None) -> bool:
    return bool(params) and params.get("kind") == "edge" and all(f in EDGE_FEATURES for f in params.get("features", []))


# ----------------------------------------------------------------------------------------------- data
def load_live(days: float, until: datetime | None = None) -> list[dict]:
    """Live snapshots with real asks on both sides, of resolved windows. `micro` is NULL before migration 22 (and
    `to_jsonb(s)->'micro'` also works where the column does not exist yet)."""
    until = until or datetime.now(timezone.utc)
    with get_pool().connection() as conn:
        return conn.execute(
            """select s.slug, extract(epoch from s.at) as at, s.btc, s.up_price, s.up_ask, s.down_ask, s.p_model,
                      to_jsonb(s) -> 'micro' as micro, w.minutes, extract(epoch from w.start_at) as start,
                      extract(epoch from w.end_at) as end_, w.price_to_beat, w.outcome, w.fee_rate, w.fee_exponent
               from updown_snapshots s join updown_windows w using (slug)
               where s.source = 'live' and s.up_ask is not null and s.down_ask is not null
                 and w.outcome is not null and w.price_to_beat is not null and w.start_at >= %s and w.end_at <= %s
                 and s.at >= w.start_at and s.at < w.end_at - interval '2 seconds'
               order by w.start_at, w.minutes, s.at""", (until - timedelta(days=days), until)).fetchall()


def dataset(rows: list[dict], candles) -> dict:
    """Every live row -> EDGE_FEATURES (from that window's earlier rows only), label, costs, and a 20 s thinning mask."""
    F, y, pm_, pt, win, at, left, upc, dnc, thin, pmod, micro_n = [], [], [], [], [], [], [], [], [], [], [], 0
    hist: dict[str, list[dict]] = {}
    last: dict[str, float] = {}
    sigmas: dict[int, tuple[float, float]] = {}  # both volatilities only change when a new candle closes
    for r in rows:
        a, end = float(r["at"]), float(r["end_"])
        ci = candles.last_closed(a)
        if ci not in sigmas:
            sigmas[ci] = (ft.sigma_1m(candles, a), ft.sigma_1m(candles, a, n=15))
        sig, sig15 = sigmas[ci]
        t = tick_row(at=a, secs_left=end - a, p_mkt=float(r["up_price"]), btc=float(r["btc"]), price_to_beat=float(r["price_to_beat"]),
                     sig=sig, sig15=sig15, up_ask=float(r["up_ask"]), down_ask=float(r["down_ask"]),
                     micro=r["micro"])
        h = hist.setdefault(r["slug"], [])
        h.append(t)
        micro_n += bool(r["micro"])
        F.append(features(h)); y.append(1 if r["outcome"] == "up" else 0); pm_.append(t["p_mkt"]); pt.append(t["p_twap"])
        win.append(float(r["start"]) + int(r["minutes"]) / 100); at.append(a); left.append(end - a)
        rate, expo = float(r["fee_rate"]), float(r["fee_exponent"])
        upc.append(md.side_cost(float(r["up_ask"]), rate, expo)); dnc.append(md.side_cost(float(r["down_ask"]), rate, expo))
        keep = a - last.get(r["slug"], -1e9) >= md.ROW_SPACING_S
        if keep:
            last[r["slug"]] = a
        thin.append(keep)
        pmod.append(float(r["p_model"]) if r["p_model"] is not None else np.nan)
    return {"F": np.array(F).reshape(-1, len(EDGE_FEATURES)), "y": np.array(y), "p_market": np.array(pm_), "p_twap": np.array(pt),
            "window": np.array(win), "at": np.array(at), "secs_left": np.array(left), "up_cost": upc, "down_cost": dnc,
            "thin": np.array(thin, dtype=bool), "p_logged": np.array(pmod), "micro_rows": micro_n}


# ----------------------------------------------------------------------------------------------- judging
def walk_forward(d: dict, groups, folds: int = 5, first: float = 0.4) -> np.ndarray:
    """Out-of-sample P(Up) for the newest (1 - first) of the windows: each block predicted by a model fitted on all
    earlier windows only. NaN where no prediction was made (the first block is training-only)."""
    cols = _cols(groups)
    names = [EDGE_FEATURES[i] for i in cols]
    uw = np.unique(d["window"])
    edges = np.linspace(int(len(uw) * first), len(uw), folds + 1).astype(int)
    p = np.full(len(d["y"]), np.nan)
    off = np.array([_logit(float(v)) for v in d["p_market"]])
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        tr = (d["window"] < uw[a]) & d["thin"]
        te = (d["window"] >= uw[a]) & (d["window"] <= uw[b - 1])
        if tr.sum() < 20 or len(np.unique(d["y"][tr])) < 2:
            continue
        params = fit(d["F"][tr][:, cols], d["y"][tr], off[tr], names)
        p[te] = predict(params, d["F"][te], d["p_market"][te])
    return p


def _ll(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def compare(p: np.ndarray, d: dict, mask: np.ndarray) -> dict:
    """Log loss of `p` vs the market on the same rows, and how sure the difference is: rows in one window are not
    independent, so the test averages per window first (t over windows; > 1.645 = better than the market at 95%)."""
    if not mask.any():
        return {"rows": 0, "windows": 0, "log_loss": None, "market": None, "gain": None, "t": None}
    y, w = d["y"][mask], d["window"][mask]
    diff = _ll(d["p_market"][mask], y) - _ll(p[mask], y)
    _, inv = np.unique(w, return_inverse=True)
    per = np.bincount(inv, weights=diff) / np.bincount(inv)
    t = float(per.mean() / (per.std(ddof=1) / np.sqrt(len(per)))) if len(per) > 1 and per.std(ddof=1) > 0 else None
    return {"rows": int(mask.sum()), "windows": int(len(per)), "log_loss": round(float(_ll(p[mask], y).mean()), 5),
            "market": round(float(_ll(d["p_market"][mask], y).mean()), 5), "gain": round(float(per.mean()), 5),
            "t": None if t is None else round(t, 2)}


def _subset(d: dict, mask: np.ndarray) -> dict:
    return {k: (v[mask] if isinstance(v, np.ndarray) else [x for x, m in zip(v, mask) if m] if isinstance(v, list) else v)
            for k, v in d.items()}


def replay(p: np.ndarray, d: dict, mask: np.ndarray, s: Settings, edge: float, delay_s: int = 10, slippage: float = 0.01) -> dict:
    """Selective betting: the first moment in a window where P(side) beats that side's cost (ask + fee) by `edge`, with
    >= 30 s left; filled at the first tick `delay_s` later, `slippage` worse. Every row, not just the thinned ones."""
    from app.updown.agents import Profile

    pr = Profile("replay", 0.0, edge, 30, delay_s, slippage, "")
    return md.backtest(p[mask], _subset(d, mask), s, pr)


def favourites(d: dict, mask: np.ndarray, bands=((0.80, 0.90), (0.90, 0.95), (0.95, 0.99))) -> list[dict]:
    """No model at all: buy the market favourite the first time its cost (ask + fee) enters a price band with >= 30 s
    left. Says whether the crowd's own prices are mis-calibrated at the asks (the favourite-longshot question)."""
    out = []
    idx = np.where(mask)[0]
    for lo, hi in bands:
        seen: set = set()
        res = []
        paid = 0.0
        for i in idx:
            if d["secs_left"][i] < 30 or d["window"][i] in seen:
                continue
            for side, c in (("up", d["up_cost"][i]), ("down", d["down_cost"][i])):
                if c is not None and lo <= c < hi:
                    seen.add(d["window"][i])
                    won = (side == "up") == (d["y"][i] == 1)
                    res.append(1 / c - 1 if won else -1.0)
                    paid += c
                    break
        n = len(res)
        out.append({"band": f"{lo:.2f}-{hi:.2f}", "bets": n, "win_rate": round(sum(r > 0 for r in res) / n, 4) if n else None,
                    "avg_cost": round(paid / n, 4) if n else None, "roi": round(float(np.mean(res)), 4) if n else None,
                    **md.evidence(res)})
    return out


# ----------------------------------------------------------------------------------------------- the whole study
def research(settings: Settings | None = None, *, days: float = 30, save: bool = False) -> dict:
    from app.bitcoin import candles as cdl

    s = settings or get_settings()
    rows = load_live(days)
    if not rows:
        return {"status": "no_data", "note": "No live snapshots with real asks on resolved windows yet."}
    first, last = min(float(r["start"]) for r in rows), max(float(r["end_"]) for r in rows)
    series = cdl.load(datetime.fromtimestamp(first - 7200, timezone.utc), datetime.fromtimestamp(last, timezone.utc))
    d = dataset(rows, series)
    n_win = len(np.unique(d["window"]))
    if n_win < MIN_WINDOWS:
        return {"status": "too_little_data", "windows": n_win, "note": f"Need at least {MIN_WINDOWS} live windows with real asks."}

    out: dict = {"status": "ok", "days": days, "windows": n_win, "rows": int(len(d["y"])), "micro_rows": d["micro_rows"],
                 "sets": [], "baselines": {}, "favourites": favourites(d, np.ones(len(d["y"]), dtype=bool))}
    ref = walk_forward(d, ("calibration",))
    oos = ~np.isnan(ref)
    judge = oos & d["thin"]
    out["baselines"]["twap random walk (no fitting)"] = compare(d["p_twap"], d, judge)
    logged = judge & ~np.isnan(d["p_logged"])
    if logged.any():
        out["baselines"]["champion as logged live"] = compare(np.nan_to_num(d["p_logged"], nan=0.5), d, logged)
    out["baselines"]["twap rule bets (edge 0.05)"] = replay(d["p_twap"], d, oos, s, 0.05)
    best = None
    for name, groups in SETS:
        p = ref if groups == ("calibration",) else walk_forward(d, groups)
        c = compare(p, d, judge)
        bets = {f"{e:.2f}": replay(p, d, oos, s, e) for e in EDGES}
        out["sets"].append({"name": name, "groups": list(groups), **c, "bets": bets})
        if c["gain"] is not None and (best is None or c["gain"] > best[1]["gain"]):
            best = (groups, c)
    groups, c = best
    beats = bool(c["gain"] > 0 and c["t"] is not None and c["t"] > 1.645)
    chosen = next(x for x in out["sets"] if x["groups"] == list(groups))
    bt = chosen["bets"][f"{AGENT_EDGE:.2f}"]
    out["verdict"] = {"best_set": chosen["name"], "beats_market": beats,
                      "proven": bool(beats and bt["bets"] >= s.updown_trust_min_bets and bt["pnl_per_dollar"] > 0 and (bt["t_stat"] or 0) > 1.645)}
    if save:
        off = np.array([_logit(float(v)) for v in d["p_market"]])
        cols = _cols(groups)
        params = fit(d["F"][d["thin"]][:, cols], d["y"][d["thin"]], off[d["thin"]], [EDGE_FEATURES[i] for i in cols])
        params["groups"] = list(groups)
        version = f"edge-{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}"
        with get_pool().connection() as conn:
            conn.execute("insert into updown_models (version, kind, params, metrics, is_champion) values (%s, 'edge', %s, %s, false)",
                         (version, md._json(params), md._json(out)))
            conn.execute("""delete from updown_models where kind = 'edge' and version not in
                            (select version from updown_models where kind = 'edge' order by created_at desc limit 10)""")
        out["saved"] = version
        out["weights"] = dict(zip(params["features"], [round(w / sc, 4) for w, sc in zip(params["w"], params["scale"])]))
    return out


def latest() -> dict | None:
    """The newest saved edge model (what the shadow agent "edge" uses)."""
    with get_pool().connection() as conn:
        return conn.execute("select version, params, metrics, created_at from updown_models where kind = 'edge' order by created_at desc limit 1").fetchone()


def report_text(r: dict) -> str:
    if r["status"] != "ok":
        return f"Edge research: {r.get('note', r['status'])}"
    lines = [f"Edge research on LIVE rows with real asks only: {r['windows']} windows, {r['rows']} ticks, last {r['days']:g} days"
             f" ({r['micro_rows']} ticks with order-book and perp data). Walk-forward: each prediction from earlier windows only.",
             "", "Log loss vs the market on the same rows (gain > 0 and t > 1.65 = really better):"]
    for name, b in r["baselines"].items():
        if "gain" in b:
            lines.append(f"  {name}: {b['log_loss']} vs {b['market']}, gain {b['gain']:+.4f}, t {b['t']}")
    for x in r["sets"]:
        lines.append(f"  {x['name']}: {x['log_loss']} vs {x['market']}, gain {x['gain']:+.4f}, t {x['t']}")
    lines += ["", "Selective betting (P(side) - cost >= edge, filled 10 s later 1c worse, $1 each):"]
    tw = r["baselines"]["twap rule bets (edge 0.05)"]
    lines.append(f"  twap rule, no fitting, edge 0.05: {tw['wins']}/{tw['bets']} won, avg price {tw['avg_price']}, ROI {tw['roi']}, t {tw['t_stat']}")
    for x in r["sets"]:
        parts = [f"edge {e}: {b['wins']}/{b['bets']}, ROI {b['roi']}, t {b['t_stat']}" for e, b in x["bets"].items()]
        lines.append(f"  {x['name']}: " + "; ".join(parts))
    lines += ["", "Buying the favourite (no model) the first time its cost enters a band, >= 30 s left:"]
    for f in r["favourites"]:
        lines.append(f"  {f['band']}: {f['bets']} bets, won {f['win_rate']}, avg cost {f['avg_cost']}, ROI {f['roi']}, t {f['t_stat']}")
    v = r["verdict"]
    lines += ["", f"Best set: {v['best_set']}. " + (
        "It beats the market's log loss with t > 1.65." if v["beats_market"] else
        "Nothing beats the market convincingly yet: the crowd's own price is as good as anything here.")
        + (" Its selective bets are profitable beyond luck: PROVEN (still paper until the owner approves)." if v["proven"] else
           " Not proven: keep it in shadow.")]
    if r.get("saved"):
        lines.append(f"Saved as {r['saved']} for the shadow agent 'edge'. Weights per unit: {r['weights']}")
    return "\n".join(lines)
