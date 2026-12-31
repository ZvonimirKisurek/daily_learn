"""The gold study: does any intraday rule make money AFTER spread, slippage and fees, on months it has not seen?

    python -m app.cli gold-research --months 24 [--save]

For every rule (app/gold/rules.py) and every venue:
    pre-registered   the one setting fixed before any result was seen, on all test months
    walk-forward     each test month trades the setting that earned most over the 12 months BEFORE it (and nothing when
                     none earned anything); the months it is judged on are never the ones it was chosen on
    ml               a logistic model (gold-only inputs, + dollar, + real yields) refit every month on the 12 months
                     before it, trading the next 60 minutes only when it is at least 55% sure
Every number is out of sample. "mid" is what a rule shows on a chart; "net" is what an account would keep.

A rule is a CANDIDATE only with all of: >= 50 test trades, net > 0 per trade with t >= 2, >= 55% of months positive,
still net > 0 with costs 1.5x, and net > 0 in BOTH halves of the test period (with ~30 rule/venue rows tested, one
can pass t >= 2 by luck; an edge that is real should not live in one lucky stretch). A candidate then has to repeat it in the live shadow book (>= 30 trades on Gate's
real quotes) before real money is even discussed, and real money needs the owner's explicit yes.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

import numpy as np
from psycopg.types.json import Jsonb

from app.db import get_pool
from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import rules as gr

log = logging.getLogger(__name__)
TRAIN_MONTHS = 12
MIN_TRAIN_TRADES = 8
ML_HOLD = 60
ML_THRESHOLD = 0.05
GATE = {"min_n": 50, "min_t": 2.0, "min_months_pos": 0.55}


def month_starts(first: datetime, last: datetime) -> list[int]:
    out, d = [], date(first.year, first.month, 1)
    while datetime(d.year, d.month, 1, tzinfo=timezone.utc) <= last:
        out.append(int(datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp()))
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def walk_forward(by_setting: list[tuple[dict, list[gr.Trade]]], test_months: list[int], train_s: int) -> tuple[list[gr.Trade], list[dict]]:
    """Per test month, the setting with the best net total over the train window before it (>= MIN_TRAIN_TRADES)."""
    chosen, picks = [], []
    for k, m0 in enumerate(test_months):
        m1 = test_months[k + 1] if k + 1 < len(test_months) else 2**62
        best, best_net = None, 0.0
        for params, trades in by_setting:
            tr = [t for t in trades if m0 - train_s <= t.entry_t and t.exit_t <= m0]
            if len(tr) < MIN_TRAIN_TRADES:
                continue
            net = sum(t.net for t in tr)
            if net > best_net:
                best, best_net = (params, trades), net
        picks.append({"month": datetime.fromtimestamp(m0, tz=timezone.utc).strftime("%Y-%m"),
                      "params": best[0] if best else None, "train_net": round(best_net, 2)})
        if best:
            chosen += [t for t in best[1] if m0 <= t.entry_t < m1]
    return chosen, picks


def cost_stress(trades: list[gr.Trade], factor: float = 1.5) -> float:
    """Net per trade if every cost (spread, slippage, fees) were `factor` times larger."""
    if not trades:
        return 0.0
    return float(np.mean([t.mid - factor * (t.mid - t.net) for t in trades]))


def halves_positive(trades: list[gr.Trade]) -> bool:
    """Net > 0 in the first half of the trades AND in the second half (by time)."""
    if len(trades) < 2:
        return False
    ts = sorted(trades, key=lambda t: t.entry_t)
    h = len(ts) // 2
    return sum(t.net for t in ts[:h]) > 0 and sum(t.net for t in ts[h:]) > 0


def drift_avg(trades: list[gr.Trade], drift_s: float) -> float:
    """What the trades would have made per trade from the test period's overall trend alone: side x (USD per second of
    buy-and-hold) x seconds held. Gold rose strongly in the test years, so a rule that is mostly long looks good
    without any timing skill; a CANDIDATE must beat this too."""
    return float(np.mean([t.side * drift_s * (t.exit_t - t.entry_t) for t in trades])) if trades else 0.0


def luck_bar(n_tests: int, alpha: float = 0.05) -> float:
    """The t a result needs when n_tests rows were tried: one-sided Bonferroni at 5% (never below GATE's 2.0). With
    ~35 rule/venue rows the bar is ~3.0: one row in twenty passes t >= 2 by luck alone, so 35 tries would 'find' about two."""
    from statistics import NormalDist
    return round(max(GATE["min_t"], NormalDist().inv_cdf(1 - alpha / max(1, n_tests))), 2)


def apply_luck_bar(rows: list[dict]) -> float:
    """Re-judge every row against the bar for the number of rows that could be judged (>= min_n trades)."""
    bar = luck_bar(sum(r.get("n", 0) >= GATE["min_n"] for r in rows))
    for r in rows:
        if r.get("n", 0) >= GATE["min_n"] and r["verdict"].startswith("CANDIDATE") and r["t_stat"] < bar:
            r["verdict"] = f"promising (t {r['t_stat']} >= 2) but under the luck bar t >= {bar} for this many tests"
    return bar


def portfolio(trades: list[gr.Trade], account: float = 10_000.0, risk_pct: float = 0.5, day_stop_pct: float = 2.0) -> dict:
    """Run trades as one account: each trade sized to lose `risk_pct` of the starting account at its stop (ounces =
    risk / stop distance), and no new trade on a UTC day once that day's closed trades lost `day_stop_pct`. No
    compounding, so years are comparable. Returns % a year, worst drawdown %, monthly Sharpe and months positive."""
    if not trades:
        return {"n": 0}
    risk = account * risk_pct / 100
    taken: list[tuple[int, int, float]] = []  # (entry_t, exit_t, pnl USD)
    for tr in sorted(trades, key=lambda x: x.entry_t):
        if tr.risk <= 0:
            continue
        day = tr.entry_t // 86400
        lost = sum(p for e, x, p in taken if e // 86400 == day and x <= tr.entry_t)
        if lost <= -account * day_stop_pct / 100:
            continue
        taken.append((tr.entry_t, tr.exit_t, tr.net * risk / tr.risk))
    if not taken:
        return {"n": 0}
    by_exit = sorted(taken, key=lambda x: x[1])
    eq = np.cumsum([p for _, _, p in by_exit])
    dd = float((np.maximum.accumulate(np.r_[0.0, eq]) - np.r_[0.0, eq]).max())
    months: dict[str, float] = {}
    for _, x, p in by_exit:
        m = datetime.fromtimestamp(x, tz=timezone.utc).strftime("%Y-%m")
        months[m] = months.get(m, 0.0) + p
    mv = np.array(list(months.values()))
    years = max((by_exit[-1][1] - min(e for e, _, _ in taken)) / (365.25 * 86400), 1 / 12)
    return {"n": len(taken), "skipped_by_day_stop": len(trades) - len(taken), "pct_per_year": round(float(eq[-1]) / account * 100 / years, 2),
            "max_drawdown_pct": round(dd / account * 100, 2), "sharpe": round(float(mv.mean() / mv.std(ddof=1) * np.sqrt(12)), 2) if len(mv) > 1 and mv.std() > 0 else None,
            "months_positive": round(float((mv > 0).mean()), 2)}


def verdict(st: dict, stressed: float, stable: bool = True, drift: float = 0.0) -> str:
    if st.get("n", 0) < GATE["min_n"]:
        return "too few trades to judge"
    ok = (st["net_avg"] > 0 and st["t_stat"] >= GATE["min_t"] and st["months_positive"] >= GATE["min_months_pos"]
          and stressed > 0 and stable)
    if ok and st["net_avg"] <= drift:
        return "profitable, but no better than holding gold for the same time (the bull market, not the rule)"
    if ok:
        return "CANDIDATE: profitable out of sample; must now repeat in the live shadow book"
    if st["mid_t"] >= 2 and st["net_avg"] <= 0:
        return "real signal, but costs eat it"
    return "no edge"


# ----------------------------------------------------------------------------------------------- ML
def _norm_ret(mid: np.ndarray, rng: np.ndarray, n: int) -> np.ndarray:
    r = np.zeros_like(mid)
    r[n:] = (mid[n:] - mid[:-n]) / np.maximum(rng[n:] * np.sqrt(n), 1e-9)
    return np.clip(r, -6, 6)


def ml_features(b: gd.Bars, events: np.ndarray, fx: gd.Bars | None = None, macro: dict | None = None) -> tuple[np.ndarray, dict]:
    """Feature matrix for every bar, by group. Every input is known at the bar's close."""
    mid, rng = b.mid, gr.ranges(b, 60)
    rng_day = gr.ranges(b, 1440)
    minute, _ = gr.local_clock(b.t, gr.NY)
    ev = np.sort(events.astype(np.int64)) if len(events) else np.zeros(0, np.int64)
    close_t = b.t + 60
    if len(ev):
        k = np.searchsorted(ev, close_t, side="right")
        since = np.where(k > 0, (close_t - ev[np.maximum(k - 1, 0)]) / 60.0, 1e9)
        until = np.where(k < len(ev), (ev[np.minimum(k, len(ev) - 1)] - close_t) / 60.0, 1e9)
    else:
        since = until = np.full(len(b), 1e9)
    cols = {
        "r15": _norm_ret(mid, rng, 15), "r60": _norm_ret(mid, rng, 60), "r240": _norm_ret(mid, rng, 240),
        "vol_ratio": np.clip(rng / np.maximum(rng_day, 1e-9), 0, 5),
        "hour_sin": np.sin(2 * np.pi * minute / 1440), "hour_cos": np.cos(2 * np.pi * minute / 1440),
        "after_news": (since <= 120).astype(float), "before_news": (until <= 60).astype(float),
    }
    groups = {"gold": list(cols)}
    if fx is not None and len(fx):
        j = np.searchsorted(fx.t, b.t, side="right") - 1
        fmid = np.where(j >= 0, fx.mid[np.maximum(j, 0)], np.nan)
        fmid = np.where(np.abs(fx.t[np.maximum(j, 0)] - b.t) <= 300, fmid, np.nan)
        for n in (15, 60):
            r = np.zeros(len(b))
            r[n:] = np.log(fmid[n:] / fmid[:-n]) * 1e4
            cols[f"eur{n}"] = np.clip(np.nan_to_num(r), -50, 50) / 10
        groups["dollar"] = ["eur15", "eur60"]
    if macro:
        day = (b.t // 86400).astype(np.int64)
        for s, name in (("DFII10", "real_yield_5d"), ("DTWEXBGS", "dollar_5d")):
            rows = macro.get(s) or []
            if len(rows) < 6:
                continue
            ds = np.array([(gd.known_at(s, d) - date(1970, 1, 1)).days for d, _ in rows])  # when it was published, not the day it is about
            vs = np.array([v for _, v in rows])
            chg = np.r_[np.zeros(5), vs[5:] - vs[:-5]] if s == "DFII10" else np.r_[np.zeros(5), (vs[5:] / vs[:-5] - 1) * 100]
            j = np.searchsorted(ds, day, side="right") - 1
            cols[name] = np.where(j >= 0, chg[np.maximum(j, 0)], 0.0)
        groups["macro"] = [c for c in ("real_yield_5d", "dollar_5d") if c in cols]
    names = list(cols)
    return np.column_stack([cols[c] for c in names]), {g: [names.index(c) for c in cs] for g, cs in groups.items()}


def ml_trades(b: gd.Bars, X: np.ndarray, cols: list[int], test_months: list[int], venues: dict, threshold: float = ML_THRESHOLD) -> dict:
    """Monthly refit logistic model; decisions every 15 minutes; one 60-minute trade at a time."""
    from sklearn.linear_model import LogisticRegression

    minute, _ = gr.local_clock(b.t, gr.NY)
    n = len(b)
    rng = gr.ranges(b, 60)
    dec = np.flatnonzero((b.t // 60) % 15 == 14)
    dec = dec[(dec > 240) & (dec + 1 + ML_HOLD < n)]
    dec = dec[(b.t[dec + ML_HOLD] - b.t[dec]) <= (ML_HOLD + 5) * 60]  # no gap inside the horizon
    dec = dec[(minute[dec] < 16 * 60 + 30) | (minute[dec] >= 18 * 60 + 15)]  # not into the daily break
    fwd = (b.ao[dec + 1 + ML_HOLD] + b.bo[dec + 1 + ML_HOLD]) / 2 - (b.ao[dec + 1] + b.bo[dec + 1]) / 2
    y = (fwd > 0).astype(int)
    Xd = X[dec][:, cols]
    sigs: list[gr.Signal] = []
    ll_model, ll_base = [], []
    for k, m0 in enumerate(test_months):
        m1 = test_months[k + 1] if k + 1 < len(test_months) else 2**62
        tr = (b.t[dec] >= m0 - TRAIN_MONTHS * 30 * 86400) & (b.t[dec + 1 + ML_HOLD] < m0)
        te = (b.t[dec] >= m0) & (b.t[dec] < m1)
        if tr.sum() < 500 or te.sum() == 0 or len(set(y[tr])) < 2:
            continue
        mu, sd = Xd[tr].mean(0), Xd[tr].std(0) + 1e-9
        m = LogisticRegression(C=0.1, max_iter=500).fit((Xd[tr] - mu) / sd, y[tr])
        p = m.predict_proba((Xd[te] - mu) / sd)[:, 1]
        base = y[tr].mean()
        yt = y[te]
        ll_model += list(-(yt * np.log(np.clip(p, 1e-6, 1)) + (1 - yt) * np.log(np.clip(1 - p, 1e-6, 1))))
        ll_base += list(-(yt * np.log(base) + (1 - yt) * np.log(1 - base)))
        for i, pi in zip(dec[te], p):
            if abs(pi - 0.5) >= threshold:
                sigs.append(gr.Signal(int(i), 1 if pi > 0.5 else -1, 80 * rng[i], ML_HOLD))
    out = {"logloss": round(float(np.mean(ll_model)), 5) if ll_model else None,
           "logloss_base": round(float(np.mean(ll_base)), 5) if ll_base else None}
    for vname, v in venues.items():
        out[vname] = gr.simulate(b, sigs, v)
    return out


# ----------------------------------------------------------------------------------------------- the study
def study(b: gd.Bars, events: np.ndarray, test_months: list[int], *, venues: dict | None = None,
          fx: gd.Bars | None = None, macro: dict | None = None, with_ml: bool = True) -> dict:
    venues = venues or {k: gr.VENUES[k] for k in ("gate", "cfd", "etf")}
    t_first = test_months[0]
    j0 = int(np.searchsorted(b.t, t_first))
    hold_gain = float(b.mid[-1] - b.mid[j0]) if j0 < len(b) else 0.0
    drift_s = hold_gain / max(1, int(b.t[-1]) - int(b.t[min(j0, len(b) - 1)])) if len(b) else 0.0
    train_s = TRAIN_MONTHS * 30 * 86400
    rows = []
    wf_trades: dict[str, list[gr.Trade]] = {}
    for name, (_, rule) in gr.RULES.items():
        settings = rule.settings()
        sig_by = [(p, gr.signals(name, b, events, p)) for p in settings]
        default_sigs = gr.signals(name, b, events, rule.default)
        for vname, v in venues.items():
            by_setting = [(p, gr.simulate(b, s, v)) for p, s in sig_by]
            pre = [t for t in gr.simulate(b, default_sigs, v) if t.entry_t >= t_first]
            wf, picks = walk_forward(by_setting, test_months, train_s)
            wf_trades.setdefault(vname, []).extend(wf)
            for kind, trades in (("pre-registered", pre), ("walk-forward", wf)):
                st = gr.stats(trades)
                stressed = cost_stress(trades)
                dr = drift_avg(trades, drift_s)
                rows.append({"rule": name, "venue": vname, "kind": kind, **st, "net_cost_x1.5": round(stressed, 3), "drift_avg": round(dr, 3),
                             "verdict": verdict(st, stressed, halves_positive(trades), dr),
                             "params": rule.default if kind == "pre-registered" else (picks[-1]["params"] if picks else None),
                             "picks": picks if kind == "walk-forward" else None})
    ml = []
    if with_ml:
        X, groups = ml_features(b, events, fx, macro)
        sets = [("gold only", ["gold"])]
        if "dollar" in groups:
            sets.append(("+ dollar (EURUSD)", ["gold", "dollar"]))
        if "macro" in groups:
            sets.append(("+ real yields, dollar index", [g for g in ("gold", "dollar", "macro") if g in groups]))
        for label, gs in sets:
            cols = [c for g in gs for c in groups[g]]
            r = ml_trades(b, X, cols, test_months, venues)
            for vname in venues:
                st = gr.stats(r[vname])
                stressed = cost_stress(r[vname])
                dr = drift_avg(r[vname], drift_s)
                ml.append({"rule": f"ml {label}", "venue": vname, "kind": "walk-forward", **st, "net_cost_x1.5": round(stressed, 3),
                           "drift_avg": round(dr, 3), "verdict": verdict(st, stressed, halves_positive(r[vname]), dr), "logloss": r["logloss"], "logloss_base": r["logloss_base"]})
    bar = apply_luck_bar(rows + ml)
    from app.gold import agents as ag
    pre = [{"rule": n, "params": rule.default} for n, (_, rule) in gr.RULES.items()]
    test = b.slice(int(np.searchsorted(b.t, t_first - 2 * 86400)), len(b))  # the rules look back at most ~1 day
    replay = {name: {rule: st for rule, st in by.items()} for name, by in ag.replay(test, events, pre, since=t_first).items()}
    cands = [x for x in rows + ml if x["verdict"].startswith("CANDIDATE")]
    summary = (f"{len(cands)} candidate(s): " + ", ".join(f"{c['rule']} on {c['venue']} ({c['kind']})" for c in cands)
               if cands else "nothing survives costs out of sample")
    return {"rules": rows, "ml": ml, "agents": replay, "verdict": summary, "luck_bar": bar, "tests": sum(r.get("n", 0) >= GATE["min_n"] for r in rows + ml),
            "portfolio": {v: portfolio(tr) for v, tr in wf_trades.items()},
            "buy_hold": {"usd_per_oz": round(hold_gain, 2), "pct": round(hold_gain / float(b.mid[j0]) * 100, 1) if j0 < len(b) else None}}


def spreads(b: gd.Bars) -> dict:
    out = {"dukascopy_median": round(float(np.median(b.spread)), 3) if len(b) else None}
    with get_pool().connection() as conn:
        r = conn.execute("""select percentile_cont(0.5) within group (order by ask - bid) as med, count(*) as n
                            from gold_quotes where t > now() - interval '7 days'""").fetchone()
    if r and r["n"]:
        out["gate_median_7d"] = round(float(r["med"]), 3)
        out["gate_quotes_7d"] = r["n"]
    return out


def run(months: int = 24, save: bool = False, with_ml: bool = True) -> dict:
    now = datetime.now(timezone.utc)
    first_test = datetime(now.year, now.month, 1, tzinfo=timezone.utc) - timedelta(days=months * 30.4)
    first_test = datetime(first_test.year, first_test.month, 1, tzinfo=timezone.utc)
    start = first_test - timedelta(days=TRAIN_MONTHS * 31 + 3)
    b = gd.load_bars("XAUUSD", start, now)
    if len(b) < 10_000:
        return {"status": "no data", "note": f"only {len(b)} gold bars stored: run gold-backfill first"}
    fx = gd.load_bars("EURUSD", start, now)
    events = np.array([int(e["at"].timestamp()) for e in cal.load(start, now)], dtype=np.int64)
    test_months = month_starts(first_test, now)
    r = study(b, events, test_months, fx=fx if len(fx) else None, macro=gd.load_macro(), with_ml=with_ml)
    r.update({"status": "done", "months": months, "bars": len(b), "events": int(len(events)),
              "from": first_test.date().isoformat(), "to": now.date().isoformat(), "spreads": spreads(b)})
    r["active"] = active_rules(r)
    if save:
        with get_pool().connection() as conn:
            conn.execute("insert into gold_research (months, report, active) values (%s, %s, %s)",
                         (months, Jsonb(_jsonable(r)), Jsonb(r["active"])))
    return r


def active_rules(r: dict) -> list[dict]:
    """What the live shadow book trades: every pre-registered rule (a clean forward test, fixed today), plus the
    walk-forward pick of the latest month where it differs, chosen on Gate's costs or on a cheap broker's (the
    "lowcost" agent's venue: since 2026-12-11 a setting that only pays at low costs is forward-tested too)."""
    out, seen = [], set()
    for row in r["rules"]:
        if row["venue"] not in ("gate", "cfd") or not row.get("params"):
            continue
        key = (row["rule"], tuple(sorted(row["params"].items())))
        if key in seen:
            continue
        seen.add(key)
        out.append({"rule": row["rule"], "params": row["params"], "why": row["kind"] + ("" if row["venue"] == "gate" else f" ({row['venue']})")})
    return out


def default_active() -> list[dict]:
    return [{"rule": n, "params": rule.default, "why": "pre-registered"} for n, (_, rule) in gr.RULES.items()]


def latest_active() -> list[dict]:
    with get_pool().connection() as conn:
        r = conn.execute("select active from gold_research order by id desc limit 1").fetchone()
    return (r["active"] if r and r["active"] else None) or default_active()


def _jsonable(v):
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (np.floating, np.integer)):
        return v.item()
    return v


def report_text(r: dict) -> str:
    if r.get("status") != "done":
        return r.get("note", str(r))
    lines = [f"Gold intraday study, test months {r['from']} -> {r['to']} ({r['bars']:,} minute bars, {r['events']} macro releases)",
             f"spread: {r['spreads']}",
             "All numbers out of sample, USD per 1 oz per trade. mid = on a chart, no costs; net = after spread, slippage, fees,",
             "financing; hold = what the same time in the market made from the test period's trend alone (buy-and-hold"
             + (f": {r['buy_hold']['usd_per_oz']:+.0f} USD/oz, {r['buy_hold']['pct']:+.0f}% over the test months)." if r.get("buy_hold") else ")."),
             "",
             f"{'rule':<34}{'venue':<6}{'kind':<16}{'n':>5}{'win%':>6}{'mid':>8}{'cost':>7}{'net':>8}{'hold':>7}{'R':>6}{'t':>6}{'mo+':>5}  verdict"]
    for row in r["rules"] + r.get("ml", []):
        if not row.get("n"):
            lines.append(f"{row['rule']:<34}{row['venue']:<6}{row['kind']:<16}{0:>5}  no trades")
            continue
        lines.append(f"{row['rule']:<34}{row['venue']:<6}{row['kind']:<16}{row['n']:>5}{row['win_rate'] * 100:>6.0f}"
                     f"{row['mid_avg']:>8.2f}{row['cost_avg']:>7.2f}{row['net_avg']:>8.2f}{row.get('drift_avg', 0.0):>7.2f}"
                     f"{row['r_avg'] if row.get('r_avg') is not None else 0.0:>6.2f}{row['t_stat']:>6.1f}"
                     f"{row['months_positive'] * 100:>5.0f}  {row['verdict']}")
    for row in r.get("ml", []):
        if row["venue"] == "gate" and row.get("logloss"):
            lines.append(f"  {row['rule']}: log loss {row['logloss']} vs coin-flip base {row['logloss_base']}"
                         f" ({'better' if row['logloss'] < row['logloss_base'] else 'no better'})")
    if r.get("agents"):
        lines += ["", "The three shadow agents replayed on the pre-registered rules (Gate, USD per oz per trade, net):"]
        for name, by in r["agents"].items():
            lines.append(f"  {name:<12}" + "  ".join(f"{k} {v['net_avg']:+.2f} ({v['n']})" if v.get("n") else f"{k} -" for k, v in by.items()))
    if r.get("luck_bar"):
        lines += ["", f"Luck bar: {r['tests']} rows could be judged, so a real edge needs t >= {r['luck_bar']} (at t >= 2 about one row in"
                      " twenty passes by chance)."]
    if r.get("portfolio"):
        lines += ["", "All walk-forward picks run as ONE account per venue ($10,000, each trade risks 0.5% at its stop, no new trade"
                      " after -2% in a day):"]
        for v, pf in r["portfolio"].items():
            lines.append(f"  {v:<5} " + (f"{pf['n']} trades, {pf['pct_per_year']:+.1f}% a year, worst drawdown {pf['max_drawdown_pct']:.1f}%,"
                                         f" Sharpe {pf['sharpe']}, {pf['months_positive'] * 100:.0f}% of months positive" if pf.get("n") else "no trades"))
    cands = [x for x in r["rules"] + r.get("ml", []) if x["verdict"].startswith("CANDIDATE")]
    lines += ["", "Verdict: " + (r.get("verdict", "") + ". Next: the live shadow agents on Gate quotes must confirm them (>= 30 trades)."
                                 if cands else "nothing survives costs out of sample. Do not trade real money; keep the shadow agents running.")]
    return "\n".join(lines)
