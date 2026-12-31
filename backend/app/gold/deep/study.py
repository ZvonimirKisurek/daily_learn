"""Does the network trade gold well on months it has never seen, after costs? And does learning every day help it?

    python -m app.cli gold-deep study --save               # on the stored history (Dukascopy bid / ask)
    python -m app.cli gold-deep study --source binance     # on a public archive: the PAX Gold token, hourly since 2020

Walk-forward: every half year a new ensemble is trained from scratch on everything before it and trades it.
It is run twice: `frozen` (as trained) and `learning` (a few small steps after every trading day, as in live). Both are
set against simply holding gold and against the books' trend rule alone, all at the same risk (10% a year) and the same
costs, every fill a full hour late. The same positions are then turned into the live book's trades (enter, exit, stop)
and filled by the shadow book's own simulator, so they get the verdict every other gold rule gets.
--save keeps the record: the live loop starts with the trust these forecasts earned, instead of from nothing.
"""
from __future__ import annotations

import io
import os
import zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from multiprocessing import get_context

import httpx
import numpy as np
import psycopg
from psycopg.types.json import Jsonb

from app.db import get_pool
from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr
from app.gold.deep import features as ft
from app.gold.deep import net as gn
from app.gold.deep import sources as sc

# how a position becomes a trade: the same numbers in the study and in the live loop (brain.py)
ENTER, EXIT = 0.25, 0.05    # open when the position is at least this strong, close when it is weaker than that (or turns)
STOP_DAYS = 3.0             # the emergency stop, in days of normal movement
MAX_DAYS = 30               # calendar days; then it closes, and opens again if it still wants the position (14 paid the costs too often)
RISK_YEAR = 0.10            # all positions are scaled to this much movement a year
BAND = 0.15                 # a held position is only changed when the wanted one is this far away
COST = 1.5e-4               # half the spread plus slippage, on every change of the position
HOLD = 2e-4 * 365 / 252 / ft.DAY   # financing per hour held: the CFD swap of rules.VENUES, about 7% a year


# ------------------------------------------------------------------------------------------------ trades and scores
def stop_usd(vol: float, price: float) -> float:
    return STOP_DAYS * vol * np.sqrt(ft.DAY) * price


def to_signals(data: ft.Data, p: np.ndarray, idx: np.ndarray) -> list[gr.Signal]:
    """One signal per hour with a strong enough position (the simulator skips those that come while a trade is open);
    each knows when its own reason to stay ends."""
    side = np.where(p >= ENTER, 1, np.where(p <= -ENTER, -1, 0))
    n, t = len(idx), data.bars.t
    leave = {}
    for s in (1, -1):   # the first later step where a position on side s is no longer wanted
        nxt, out = n - 1, np.empty(n, int)
        for k in range(n - 1, -1, -1):
            out[k] = nxt
            if p[k] * s < EXIT:
                nxt = k
        leave[s] = out
    sig = []
    for k in np.flatnonzero(side):
        s, i = int(side[k]), int(idx[k])
        e = min(idx[leave[s][k]] + ft.LATE, np.searchsorted(t, t[i] + MAX_DAYS * 86400), len(t) - 1)
        sig.append(gr.Signal(i, s, stop_usd(data.vol[i], float(data.bars.mid[i])), MAX_DAYS * ft.DAY, until=int(t[e]) + ft.HOUR, overnight=True))
    return sig


def leverage(data: ft.Data, idx: np.ndarray) -> np.ndarray:
    return np.minimum(RISK_YEAR / np.sqrt(ft.YEAR) / data.vol[idx], 2.0)


def positions(data: ft.Data, f: dict, net: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Forecasts (in time order, each made before its outcome) to wanted positions, and the trust behind them.
    net=False: the books' trend rule alone."""
    parts = np.column_stack([f["book"], f["net"] * net])
    trust = gn.trust_path(parts, data.out[f["idx"], 1], f["drift"])
    return gn.stance(parts, trust), trust


def banded(p: np.ndarray, band: float = BAND) -> np.ndarray:
    out, cur = np.empty(len(p)), 0.0
    for i, v in enumerate(p):
        if abs(v - cur) > band:
            cur = v
        out[i] = cur
    return out


def score(data: ft.Data, idx: np.ndarray, p: np.ndarray) -> dict:
    """Return, risk and Sharpe of holding `p` (scaled to equal risk) after costs, by day."""
    w = p * leverage(data, idx)
    r = np.nan_to_num(data.fwd[idx])
    pnl = w * r - COST * np.abs(np.diff(p, prepend=0.0)) * leverage(data, idx) - HOLD * np.abs(w)
    _, day = gr.local_clock(data.t[idx] + 6 * ft.HOUR, gr.NY)   # a gold day starts at 18:00 New York time
    cut = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    d = np.add.reduceat(pnl, cut)
    eq = np.cumsum(d)
    sd = d.std(ddof=1) if len(d) > 2 else 0.0
    sr = float(d.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0
    years = {}
    for y in np.unique(data.t[idx].astype("datetime64[s]").astype("datetime64[Y]")):
        m = data.t[idx].astype("datetime64[s]").astype("datetime64[Y]") == y
        years[str(y)] = round(float(pnl[m].sum()) * 100, 1)
    return {"sharpe": round(sr, 2), "t": round(sr * np.sqrt(len(d) / 252), 2), "pct_year": round(float(d.mean()) * 25200, 1),
            "worst_drop_pct": round(float((np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max()) * 100, 1),
            "turnover_day": round(float(np.abs(np.diff(p)).sum() / max(1, len(d))), 2), "avg_position": round(float(p.mean()), 2),
            "years": years, "daily": d}


# ------------------------------------------------------------------------------------------------ walk forward
_W: dict = {}


def _init(data, cfg):
    import torch
    torch.set_num_threads(1)
    _W.update(data=data, cfg=cfg)


def _fold(job: tuple[int, int, int, int, bool]) -> dict:
    k, start, lo, hi, daily = job
    data, cfg = _W["data"], _W["cfg"]
    idx = np.arange(lo, hi)
    base = gn.fit(data, lo, cfg, start=start, seed0=k)
    more = {"idx": idx, "drift": np.full(len(idx), base.meta["drift"])}
    out = {"frozen": gn.predict(base, data, idx) | more}
    if daily:
        d = gn.tensors(data, base.meta["drift"])
        _, day = gr.local_clock(data.t[idx] + 6 * ft.HOUR, gr.NY)
        cur, parts = base, []
        for n, x in enumerate(np.split(idx, np.flatnonzero(np.diff(day)) + 1)):
            parts.append(gn.predict(cur, data, x))                                  # first the exam ...
            cur = gn.learn(cur, base, data, int(x[-1]) + 1, 10_000 * k + n, d, start=start)   # ... then the lesson
        out["learning"] = {f: np.concatenate([q[f] for q in parts]) for f in parts[0]} | more
    return out


def walk_forward(data: ft.Data, cfg: gn.Config, first: datetime, last: datetime, months: int = 3, daily: bool = True,
                 start: int = 30 * ft.DAY, procs: int = 2) -> dict:
    edges, d = [], first
    while d < last:
        edges.append(int(np.searchsorted(data.t, d.timestamp())))
        d = datetime(d.year + (d.month + months - 1) // 12, (d.month + months - 1) % 12 + 1, 1, tzinfo=timezone.utc)
    edges.append(int(np.searchsorted(data.t, last.timestamp())))
    jobs = [(k, start, a, b, daily) for k, (a, b) in enumerate(zip(edges, edges[1:])) if b > a]
    with ProcessPoolExecutor(procs, mp_context=get_context("spawn"), initializer=_init, initargs=(data, cfg)) as ex:
        got = list(ex.map(_fold, jobs))
    return {"folds": len(jobs), **{k: {f: np.concatenate([g[k][f] for g in got]) for f in got[0][k]} for k in got[0]}}


def skill(data: ft.Data, f: dict) -> dict:
    """How well the network's part matches what the books missed in the next week (correlation), and how good its
    chance of 'gold is higher tomorrow' is (log loss)."""
    idx, h = f["idx"], ft.HORIZONS[1]
    y = data.out[idx, 1] - f["drift"] * np.sqrt(h) - f["book"] / np.sqrt(gn.PER_YEAR[1])
    ok = np.isfinite(y)
    r = float(np.corrcoef(f["net"][ok], y[ok])[0, 1]) if ok.sum() > 2 and f["net"][ok].std() > 0 else 0.0
    d = data.out[idx, 0]
    ok1 = np.isfinite(d)
    up, hit = np.clip(f["up"][ok1], 1e-3, 1 - 1e-3), d[ok1] > 0
    q = float(hit.mean())
    return {"week_corr": round(r, 3), "week_t": round(r * np.sqrt(ok.sum() / h), 1),
            "logloss": round(float(-np.mean(np.where(hit, np.log(up), np.log(1 - up)))), 4),
            "always_average": round(float(-(q * np.log(q) + (1 - q) * np.log(1 - q))), 4)}


def judge(data: ft.Data, wf: dict, venues: tuple[str, ...] = ("cfd", "gate")) -> dict:
    kinds = [k for k in ("frozen", "learning") if k in wf]
    idx = wf[kinds[0]]["idx"]
    drift_s = float(data.bars.mid[idx[-1]] - data.bars.mid[idx[0]]) / max(1, int(data.t[idx[-1]] - data.t[idx[0]]))
    want = {k: positions(data, wf[k]) for k in kinds} | {"books only": positions(data, wf[kinds[0]], net=False)}
    rows, trades = {}, []
    for k, (p, trust) in want.items():
        rows[k] = score(data, idx, banded(p)) | {"trust": [round(float(x), 2) for x in trust[-1]]}
        sig = to_signals(data, p, idx)
        for v in venues:
            tr = gr.simulate(data.bars, sig, gr.VENUES[v], delay=ft.LATE)
            st, stress, dr = gr.stats(tr), research.cost_stress(tr), research.drift_avg(tr, drift_s)
            trades.append({"kind": k, "venue": v, **st, "net_cost_x1.5": round(stress, 2), "drift_avg": round(dr, 2),
                           "verdict": research.verdict(st, stress, research.halves_positive(tr), dr) if tr else "no trades"})
    rows["hold gold"] = score(data, idx, np.ones(len(idx)))
    bar = research.apply_luck_bar([t for t in trades if t.get("n")]) if trades else 0
    return {"rows": rows, "trades": trades, "luck_bar": bar, "skill": {k: skill(data, wf[k]) for k in kinds}, "folds": wf["folds"],
            "from": datetime.fromtimestamp(int(data.t[idx[0]]), timezone.utc).date().isoformat(),
            "to": datetime.fromtimestamp(int(data.t[idx[-1]]), timezone.utc).date().isoformat()}


def effects(data: ft.Data, lo: int = 0, hi: int | None = None) -> list[dict]:
    """What each news input does to gold: its link with the same day's move and with the NEXT day's, one reading a day.
    The first is what people see ("war, so gold rose"); only the second can be traded."""
    hi = hi or len(data)
    minute, _ = gr.local_clock(data.t, gr.NY)
    i = np.flatnonzero((minute == 16 * 60) & (np.arange(len(data)) >= max(lo, ft.DAY)) & (np.arange(len(data)) < hi) & np.isfinite(data.out[:, 0]))
    c = np.log(data.bars.mid)
    same = np.clip((c[i] - c[i - ft.DAY]) / (data.vol[i] * np.sqrt(ft.DAY)), -5, 5)
    out = []
    for g in ("politics", "topics"):
        a, b = data.groups[g]
        have = data.mask[i, list(data.groups).index(g)] > 0
        for f in range(a, b):
            x = data.X[i[have], f]
            if not data.names[f].endswith("_1d") or len(x) < 100 or x.std() == 0:
                continue
            r0, r1 = np.corrcoef(x, same[have])[0, 1], np.corrcoef(x, data.out[i[have], 0])[0, 1]
            out.append({"input": data.names[f][:-3], "same_day_t": round(float(r0 * np.sqrt(len(x))), 1), "next_day_t": round(float(r1 * np.sqrt(len(x))), 1), "n": int(len(x))})
    return sorted(out, key=lambda r: -abs(r["same_day_t"]))


def follow_through(data: ft.Data, events: list[dict], first: int = 3) -> list[dict]:
    """After a big US number: does gold go on in the direction of its first hours? One reading per release: the move of
    the first `first` hours (in normal moves) against the next day's and the next week's."""
    c, out = np.log(data.bars.mid), []
    for kind in ("nfp", "cpi", "fomc"):
        rows = []
        for e in events:
            ts = e["at"].timestamp()
            i = int(np.searchsorted(data.t, ts, "right")) - 1      # the last hour closed before the release
            j = i + 1 + first
            if e["kind"] != kind or i < 30 * ft.DAY or j >= len(c) or data.t[j] - ts > (first + 3) * ft.HOUR or not np.isfinite(data.out[j]).all():
                continue
            rows.append((np.clip((c[j] - c[i]) / (data.vol[i] * np.sqrt(j - i)), -6, 6), *data.out[j]))
        if len(rows) > 20:
            x = np.array(rows)
            r = [float(np.corrcoef(x[:, 0], x[:, k])[0, 1]) for k in (1, 2)]
            out.append({"release": kind, "n": len(x), "next_day": round(r[0], 2), "next_day_t": round(r[0] * np.sqrt(len(x)), 1),
                        "next_week": round(r[1], 2), "next_week_t": round(r[1] * np.sqrt(len(x)), 1)})
    return out


# ------------------------------------------------------------------------------------------------ data without a database
ARCHIVE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/data/spot"   # Binance's public archive


def token_hours(http: httpx.Client, symbol: str, first: date, last: date) -> np.ndarray:
    """Hourly candles [open time, open, high, low, close] of a token since `first`, from the public archive."""
    urls, d = [], first.replace(day=1)
    while d <= last:
        nxt = (d + timedelta(days=32)).replace(day=1)
        if nxt <= last:
            urls.append(f"{ARCHIVE}/monthly/klines/{symbol}/1h/{symbol}-1h-{d:%Y-%m}.zip")
        else:
            urls += [f"{ARCHIVE}/daily/klines/{symbol}/1h/{symbol}-1h-{d + timedelta(days=k):%Y-%m-%d}.zip" for k in range((last - d).days + 1)]
        d = nxt

    def get(u):
        r = http.get(u, timeout=60)
        if r.status_code != 200:
            return []
        z = zipfile.ZipFile(io.BytesIO(r.content))
        rows = [ln.split(",") for ln in z.read(z.namelist()[0]).decode().splitlines()]
        return [(int(c[0]) // (1_000_000 if len(c[0]) > 14 else 1000), *map(float, c[1:5])) for c in rows if c[0].isdigit()]

    with ThreadPoolExecutor(12) as ex:
        return np.array(sorted({r[0]: r for rows in ex.map(get, urls) for r in rows}.values()))


def archive_raw(gold: np.ndarray, eur: np.ndarray, world: tuple[np.ndarray, np.ndarray] | None, slow: dict | None = None) -> ft.Raw:
    """Gold candles with a broker's usual spread (about $0.50 at $3,700)."""
    ev = [e["at"].timestamp() for e in cal.fomc_events() + cal.bls_events() + cal.first_fridays(date(2020, 1, 1), date.today() + timedelta(days=60))]
    return ft.Raw(sc.candle_bars(gold, 1.4e-4), eur=(eur[:, 0].astype(np.int64) + ft.HOUR, eur[:, 4]), events=np.array(ev, np.int64), world=world, **sc.slow_inputs(slow or {}))


def archive_history(now: datetime) -> ft.Raw:
    try:
        w = sc.load_world(datetime(2020, 1, 1, tzinfo=timezone.utc))
    except psycopg.Error:
        w = None
    with httpx.Client() as http:
        gold, eur = (token_hours(http, x, date(2020, 8, 1), now.date() - timedelta(days=1)) for x in ("PAXGUSDT", "EURUSDT"))
        slow = {k: v for series in sc.fetch_slow(http).values() for k, v in series.items()}
    return archive_raw(gold, eur, w if w is not None and len(w[0]) else None, slow)


# ------------------------------------------------------------------------------------------------ the whole study
def run(source: str = "db", first: datetime | None = None, last: datetime | None = None, months: int = 6, save: bool = False,
        daily: bool = True, cfg: gn.Config = gn.Config(), procs: int | None = None) -> dict:
    now = datetime.now(timezone.utc)
    data = ft.build(archive_history(now) if source == "binance" else sc.load_raw(datetime(2004, 1, 1, tzinfo=timezone.utc), now))
    if len(data) < 2 * ft.YEAR:
        return {"status": "no data", "note": f"Only {len(data)} hours of gold history, two years needed: run gold-backfill --from 2011-01-01 first."}
    begin = datetime.fromtimestamp(int(data.t[0]), timezone.utc)
    first = first or datetime(begin.year + 2, begin.month, 1, tzinfo=timezone.utc)
    if min(int(data.t[-1]), (last or now).timestamp()) <= first.timestamp():
        return {"status": "no data", "note": f"The gold history ends {datetime.fromtimestamp(int(data.t[-1]), timezone.utc):%Y-%m-%d}: there is nothing to test after {first:%Y-%m-%d}."}
    wf = walk_forward(data, cfg, first, last or now, months, daily, procs=procs or min(4, max(1, (os.cpu_count() or 2) // 2)))
    r = judge(data, wf) | {"status": "done", "source": source}
    f = wf["learning" if daily else "frozen"]
    week = data.out[f["idx"], 1]
    r["record"] = gn.record_of(np.column_stack([f["book"], f["net"]]), week, f["drift"])
    r["until"] = int(data.t[f["idx"][np.isfinite(week)]].max(initial=0))     # the live record goes on from the first week not judged here
    if save:
        with get_pool().connection() as conn:
            conn.execute("insert into gold_deep_model (kind, metrics, weights) values ('study', %s, '')",
                         (Jsonb({"record": r["record"], "until": r["until"], "summary": summary(r), "report": report_text(r)}),))
    return r


def summary(r: dict) -> str:
    k = "learning" if "learning" in r["rows"] else "frozen"
    best = [t["verdict"] for t in r["trades"] if t["kind"] == k]
    sr = {n: r["rows"][n]["sharpe"] for n in (k, "books only", "hold gold")}
    return (f"{r['from'][:7]} to {r['to'][:7]}, return per unit of risk (Sharpe) {sr[k]:.2f}, books alone {sr['books only']:.2f}, holding gold {sr['hold gold']:.2f}. "
            f"What the network adds: t {r['skill'][k]['week_t']} (2 or more would be skill). Verdict on its trades: {best[0] if best else 'none'}.")


# ------------------------------------------------------------------------------------------------ report
def report_text(r: dict) -> str:
    lines = [f"Gold deep network, {r['from']} to {r['to']}, {r['folds']} unseen periods, each traded by a network trained only on what came before.",
             "All at the same risk (10% a year), after spread, slippage and financing, every fill one hour late.", "",
             f"{'':<12}{'Sharpe':>7}{'t':>6}{'%/year':>8}{'worst drop':>12}{'avg pos':>9}  by year"]
    for k, x in r["rows"].items():
        lines.append(f"{k:<12}{x['sharpe']:>7.2f}{x['t']:>6.1f}{x['pct_year']:>8.1f}{x['worst_drop_pct']:>11.1f}%{x['avg_position']:>9.2f}  "
                     + " ".join(f"{y[2:]}:{v:+.0f}%" for y, v in x["years"].items()))
    lines.append("")
    for k, f in r["skill"].items():
        lines.append(f"{k}: what the network adds against what the books missed the next week: correlation {f['week_corr']:+.3f} (t {f['week_t']}; "
                     f"2 or more would be skill). Next day up or down: log loss {f['logloss']} against {f['always_average']} for always saying the average "
                     f"({'better' if f['logloss'] < f['always_average'] else 'no better'}). Trust at the end: books {r['rows'][k]['trust'][0]:.0%}, network {r['rows'][k]['trust'][1]:.0%}.")
    lines += ["", "As trades of the shadow book (1 oz, USD per trade):"]
    for t in r["trades"]:
        lines.append(f"  {t['kind']:<11}{t['venue']:<5}" + (f"{t['n']:>4} trades, {t['win_rate'] * 100:.0f}% won, net {t['net_avg']:+.2f} (costs {t['cost_avg']:.2f}), "
                     f"t {t['t_stat']}, {t['months_positive'] * 100:.0f}% of months up: {t['verdict']}" if t.get("n") else "no trades"))
    if r["trades"]:
        lines.append(f"Luck bar: t >= {r['luck_bar']}.")
    return "\n".join(lines)
