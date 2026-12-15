"""Twenty years of daily gold: does trend following survive bull AND bear markets, after costs?

The minute study (app/gold/research.py) has three years of data, all of them in a gold bull market (+38% over the
test months), so a rule that is mostly long looks clever without being clever. Here the same honest machinery runs on
daily bid/ask candles from 2003 (Dukascopy, free, no key), which include the 2011-2015 bear market (gold -45%):

    python -m app.cli gold-history --backfill     # once: ~25 yearly files per side, then the study
    python -m app.cli gold-history                # the study only

Rules (each with one pre-registered setting, the classic one, and a grid the walk-forward may choose from):
    tsmom      time-series momentum (Moskowitz, Ooi & Pedersen 2012): long if gold is above its level `lookback` trading
               days ago, short if below (or flat, long_only); held `days` days. Pre-registered: 12 months, 1 month.
    ma_cross   moving-average crossover: long while the fast average is above the slow one. Pre-registered: 50/200.
Walk-forward with 3 years of training before each test month; trades from 2006 on are out of sample. Every row is
also broken down by era, next to what buy-and-hold made in that era, and long-only rows are compared with simply
holding gold (total return and worst drop): for an ETF investor that is the real question.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import httpx
import numpy as np

from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr

log = logging.getLogger(__name__)
DAY_URL = "https://datafeed.dukascopy.com/datafeed/{sym}/{y}/{side}_candles_day_1.bi5"
SOURCE = "dukascopy-d1"
FIRST_YEAR = 2003
TRAIN_YEARS = 3
ERAS = (("2006-11 bull", "2006-01-01", "2011-09-01"), ("2011-15 bear", "2011-09-01", "2016-01-01"),
        ("2016-22 flat/up", "2016-01-01", "2023-01-01"), ("2023- bull", "2023-01-01", "2100-01-01"))


def _ts(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


# ----------------------------------------------------------------------------------------------- data
def dukascopy_year(http: httpx.Client, symbol: str, year: int) -> list[tuple]:
    """Daily bid and ask candles of one year joined on time -> [(t, bo, bh, bl, bc, ao, ah, al, ac)]. Same record
    format as the minute files, with seconds counted from the start of the year."""
    start = int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp())
    sides = {}
    for side in ("BID", "ASK"):
        r = gd._get_patiently(http, DAY_URL.format(sym=symbol, y=year, side=side))
        if r.status_code == 404:
            return []
        r.raise_for_status()
        sides[side] = {row[0]: row[1:] for row in gd.parse_candles(r.content, start, gd.POINT[symbol])}
    bid, ask = sides["BID"], sides["ASK"]
    return [(t, *bid[t], *ask[t]) for t in sorted(set(bid) & set(ask)) if ask[t][3] >= bid[t][3]]


def stored_years(symbol: str = "XAUUSD") -> dict[int, int]:
    from app.db import get_pool
    with get_pool().connection() as conn:
        rows = conn.execute("""select extract(year from t at time zone 'UTC')::int as y, count(*) as n from gold_bars_1m
                               where symbol = %s and source = %s group by 1""", (symbol, SOURCE)).fetchall()
    return {r["y"]: r["n"] for r in rows}


def backfill(http: httpx.Client, symbol: str = "XAUUSD", first_year: int = FIRST_YEAR, pause: float = 1.0) -> dict:
    """Every past year not stored yet (a complete year has ~250 days), and the current year again (it grows). The
    daily rows share the minute table under their own source name, so nothing else changes."""
    have = stored_years(symbol)
    this_year = datetime.now(timezone.utc).year
    out = {"years": 0, "days": 0, "missing": []}
    for y in range(first_year, this_year + 1):
        if y < this_year and have.get(y, 0) >= 200:
            continue
        try:
            rows = dukascopy_year(http, symbol, y)
        except httpx.HTTPError as exc:
            log.warning("dukascopy daily %s %s: %r", symbol, y, exc)
            out["missing"].append(y)
            continue
        if not rows:
            out["missing"].append(y)
            continue
        out["days"] += gd.save_bars(symbol, SOURCE, rows)
        out["years"] += 1
        time.sleep(pause)
    return out


def from_minutes(b: gd.Bars) -> gd.Bars:
    """Daily candles (UTC days) built from minute bars: the first open, highest high, lowest low, last close."""
    if not len(b):
        return b
    day = b.t // 86400
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    ends = np.r_[starts[1:], len(day)] - 1
    return gd.Bars(day[starts] * 86400, b.bo[starts], np.maximum.reduceat(b.bh, starts), np.minimum.reduceat(b.bl, starts), b.bc[ends],
                   b.ao[starts], np.maximum.reduceat(b.ah, starts), np.minimum.reduceat(b.al, starts), b.ac[ends])


def load(symbol: str = "XAUUSD") -> tuple[gd.Bars, dict]:
    """The stored daily candles, extended with days built from the minute history where the yearly file stops
    (Dukascopy publishes the current year's file late). Also how well the two sources agree where both exist."""
    now = datetime.now(timezone.utc)
    d = gd.load_bars(symbol, datetime(FIRST_YEAR - 1, 1, 1, tzinfo=timezone.utc), now, source=SOURCE)
    since = datetime.fromtimestamp(int(d.t[-1]) - 40 * 86400, timezone.utc) if len(d) else datetime(FIRST_YEAR, 1, 1, tzinfo=timezone.utc)
    m = from_minutes(gd.load_bars(symbol, since, now))
    check = {}
    if len(d) and len(m):
        both = np.intersect1d(d.t, m.t)
        if len(both):
            dc = d.mid[np.searchsorted(d.t, both)]
            mc = m.mid[np.searchsorted(m.t, both)]
            check = {"days_compared": int(len(both)), "median_close_gap_usd": round(float(np.median(np.abs(dc - mc))), 2)}
    if len(m):
        newer = m.t > (d.t[-1] if len(d) else -1)
        d = gd.Bars(*(np.r_[getattr(d, f), getattr(m, f)[newer]] for f in gd.FIELDS)) if len(d) else m
    return d, check


# ----------------------------------------------------------------------------------------------- rules on daily bars
def _vol(c: np.ndarray, k: int, n: int = 20) -> float:
    return float(np.std(np.diff(c[max(0, k - n):k + 1]), ddof=1)) if k >= 3 else 0.0


def tsmom(d: gd.Bars, events, p: dict) -> list[gr.Signal]:
    c, L = d.mid, p["lookback"]
    out = []
    for k in range(max(L, 21), len(c)):
        side = int(np.sign(c[k] - c[k - L]))
        if side == 0 or (p["long_only"] and side < 0):
            continue
        out.append(gr.Signal(k, side, max(p["stop_sd"] * _vol(c, k) * np.sqrt(p["days"]), 1e-6), p["days"], overnight=True))
    return out


def ma_cross(d: gd.Bars, events, p: dict) -> list[gr.Signal]:
    c = d.mid
    cs = np.r_[0.0, np.cumsum(c)]
    out = []
    for k in range(max(p["slow"], 21), len(c)):
        fast = (cs[k + 1] - cs[k + 1 - p["fast"]]) / p["fast"]
        slow = (cs[k + 1] - cs[k + 1 - p["slow"]]) / p["slow"]
        side = 1 if fast > slow else -1
        if p["long_only"] and side < 0:
            continue
        out.append(gr.Signal(k, side, max(p["stop_sd"] * _vol(c, k) * np.sqrt(p["days"]), 1e-6), p["days"], overnight=True))
    return out


RULES = {
    "tsmom": (tsmom, gr.Rule("tsmom", {"lookback": 250, "days": 20, "stop_sd": 3.0, "long_only": False},
                             {"lookback": [20, 60, 120, 250], "days": [5, 20], "long_only": [False, True]})),
    "ma_cross": (ma_cross, gr.Rule("ma_cross", {"fast": 50, "slow": 200, "days": 20, "stop_sd": 3.0, "long_only": False},
                                   {"fast": [20, 50], "slow": [100, 200], "days": [5, 20], "long_only": [False, True]})),
}


# ----------------------------------------------------------------------------------------------- judging
def eras(trades: list[gr.Trade]) -> dict:
    out = {}
    for name, a, z in ERAS:
        part = [t for t in trades if _ts(a) <= t.entry_t < _ts(z)]
        out[name] = {"n": len(part), "net": round(sum(t.net for t in part), 1)}
    return out


def vs_holding(d: gd.Bars, trades: list[gr.Trade], t_first: int) -> dict:
    """Fully invested while the rule is long, in cash otherwise, against holding gold from the first test day."""
    j0 = int(np.searchsorted(d.t, t_first))
    hold = d.mid[j0:]
    h_dd = float(np.max(1 - hold / np.maximum.accumulate(hold))) if len(hold) else 0.0
    eq = np.cumprod([1 + t.net / t.entry for t in sorted(trades, key=lambda x: x.entry_t)]) if trades else np.array([1.0])
    s_dd = float(np.max(1 - eq / np.maximum.accumulate(np.r_[1.0, eq])[1:])) if len(eq) else 0.0
    return {"rule_total_pct": round(float(eq[-1] - 1) * 100, 1), "rule_worst_drop_pct": round(s_dd * 100, 1),
            "hold_total_pct": round(float(hold[-1] / hold[0] - 1) * 100, 1) if len(hold) else None, "hold_worst_drop_pct": round(h_dd * 100, 1)}


def study(d: gd.Bars, *, first_test_year: int = 2006, venues: dict | None = None) -> dict:
    venues = venues or {k: gr.VENUES[k] for k in ("gate", "cfd", "etf")}
    t_first = int(datetime(first_test_year, 1, 1, tzinfo=timezone.utc).timestamp())
    test_months = research.month_starts(datetime.fromtimestamp(t_first, timezone.utc), datetime.fromtimestamp(int(d.t[-1]), timezone.utc))
    j0 = int(np.searchsorted(d.t, t_first))
    drift_s = float(d.mid[-1] - d.mid[j0]) / max(1, int(d.t[-1] - d.t[j0]))
    rows, wf_by_venue = [], {}
    for name, (fn, rule) in RULES.items():
        sig_by = [(p, fn(d, None, p)) for p in rule.settings()]
        default_sigs = fn(d, None, rule.default)
        for vname, v in venues.items():
            by_setting = [(p, gr.simulate(d, s, v)) for p, s in sig_by]
            pre = [t for t in gr.simulate(d, default_sigs, v) if t.entry_t >= t_first]
            wf, picks = research.walk_forward(by_setting, test_months, TRAIN_YEARS * 365 * 86400)
            wf_by_venue.setdefault(vname, []).extend(wf)
            for kind, trades in (("pre-registered", pre), ("walk-forward", wf)):
                st = gr.stats(trades)
                dr = research.drift_avg(trades, drift_s)
                stressed = research.cost_stress(trades)
                row = {"rule": name, "venue": vname, "kind": kind, **st, "drift_avg": round(dr, 3), "net_cost_x1.5": round(stressed, 3),
                       "verdict": research.verdict(st, stressed, research.halves_positive(trades), dr), "eras": eras(trades),
                       "params": rule.default if kind == "pre-registered" else (picks[-1]["params"] if picks else None)}
                if vname == "etf" and trades:
                    row["vs_holding"] = vs_holding(d, trades, t_first)
                rows.append(row)
    bar = research.apply_luck_bar(rows)
    hold_eras = {}
    for name, a, z in ERAS:
        i, k = int(np.searchsorted(d.t, _ts(a))), min(int(np.searchsorted(d.t, _ts(z))), len(d)) - 1
        hold_eras[name] = round(float(d.mid[k] - d.mid[i]), 1) if 0 <= i < k else None
    return {"status": "done", "days": len(d), "from": datetime.fromtimestamp(int(d.t[0]), timezone.utc).date().isoformat(),
            "to": datetime.fromtimestamp(int(d.t[-1]), timezone.utc).date().isoformat(), "test_from": first_test_year,
            "rows": rows, "luck_bar": bar, "hold_eras": hold_eras, "portfolio": {v: research.portfolio(t) for v, t in wf_by_venue.items()},
            "candidates": [f"{r['rule']} on {r['venue']} ({r['kind']})" for r in rows if r["verdict"].startswith("CANDIDATE")]}


def run(http: httpx.Client | None = None, do_backfill: bool = False) -> dict:
    got = backfill(http) if do_backfill and http is not None else None
    d, check = load()
    if len(d) < 1500:
        return {"status": "no data", "note": f"only {len(d)} daily candles stored: run gold-history --backfill", "backfill": got}
    r = study(d)
    r.update({"backfill": got, "check": check})
    return r


def report_text(r: dict) -> str:
    if r.get("status") != "done":
        return r.get("note", str(r))
    lines = [f"Gold daily history {r['from']} -> {r['to']} ({r['days']} days). Out of sample from {r['test_from']}: "
             f"walk-forward with {TRAIN_YEARS} years of training before each month. USD per oz per trade."]
    if r.get("backfill"):
        lines.append(f"Downloaded: {r['backfill']}")
    if r.get("check"):
        lines.append(f"Daily files vs minute history on {r['check']['days_compared']} common days: median close gap "
                     f"${r['check']['median_close_gap_usd']} (should be well under $2).")
    lines.append("Buy-and-hold by era (USD/oz): " + ", ".join(f"{k} {v:+.0f}" for k, v in r["hold_eras"].items() if v is not None))
    lines += ["", f"{'rule':<10}{'venue':<6}{'kind':<16}{'n':>5}{'win%':>6}{'mid':>8}{'cost':>7}{'net':>8}{'hold':>8}{'R':>6}{'t':>6}{'mo+':>5}"
                  "  net by era  /  verdict"]
    for x in r["rows"]:
        if not x.get("n"):
            lines.append(f"{x['rule']:<10}{x['venue']:<6}{x['kind']:<16}{0:>5}  no trades")
            continue
        era = " ".join(f"{v['net']:+.0f}" for v in x["eras"].values())
        lines.append(f"{x['rule']:<10}{x['venue']:<6}{x['kind']:<16}{x['n']:>5}{x['win_rate'] * 100:>6.0f}{x['mid_avg']:>8.2f}"
                     f"{x['cost_avg']:>7.2f}{x['net_avg']:>8.2f}{x['drift_avg']:>8.2f}{(x.get('r_avg') or 0.0):>6.2f}{x['t_stat']:>6.1f}"
                     f"{x['months_positive'] * 100:>5.0f}  [{era}]  {x['verdict']}")
        if x.get("vs_holding"):
            h = x["vs_holding"]
            lines.append(f"{'':<32}in gold only while long: {h['rule_total_pct']:+.0f}% total, worst drop {h['rule_worst_drop_pct']:.0f}%"
                         f"  |  buy and hold: {h['hold_total_pct']:+.0f}%, worst drop {h['hold_worst_drop_pct']:.0f}%")
    lines += ["", f"Luck bar: a real edge needs t >= {r['luck_bar']} for this many tests.",
              "All walk-forward picks as ONE account per venue ($10,000, 0.5% risk per trade at its stop, -2% daily stop):"]
    for v, pf in r["portfolio"].items():
        lines.append(f"  {v:<5} " + (f"{pf['n']} trades, {pf['pct_per_year']:+.1f}% a year, worst drawdown {pf['max_drawdown_pct']:.1f}%, "
                                     f"Sharpe {pf['sharpe']}, {pf['months_positive'] * 100:.0f}% of months positive" if pf.get("n") else "no trades"))
    lines += ["", "Verdict: " + ("candidates: " + "; ".join(r["candidates"]) + ". They must still repeat in the live shadow book."
                                 if r["candidates"] else "no daily rule beats costs AND buy-and-hold convincingly over 20 years.")]
    return "\n".join(lines)
