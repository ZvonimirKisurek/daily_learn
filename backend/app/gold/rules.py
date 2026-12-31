"""Intraday gold trading rules and an honest fill simulator.

Each rule turns minute bars into signals: at the close of bar i, go long (+1) or short (-1) with a stop distance,
an optional target and a maximum holding time. The simulator then fills them the way a person or bot really would:

    entry    at the OPEN of bar i + 1 + delay, at the ASK when buying and the BID when selling, plus slippage
             (more slippage in the first minutes after a macro release, when the book is thin)
    stop     a stop-market order: hit when the bid (long) / ask (short) touches it; filled at the stop or worse if the
             price gapped through it, plus slippage
    target   a resting limit order: filled at the target, no slippage
    both     if the stop and the target are both inside one minute bar, the STOP is assumed first (pessimistic)
    time     closed at the bar close (bid for a long, ask for a short) when the holding time runs out, or before a
             gap in the data (weekend, daily break)
    costs    the venue's fee on both sides, plus funding on a perpetual when a funding time is crossed

The rules come from what the literature documents for intraday gold, each with ONE pre-registered setting (fixed
before looking at results) and a small grid the walk-forward study may choose from:

    news_momentum   after NFP / CPI / FOMC, trade WITH the first minutes' move (prices take time to absorb news)
    news_fade       the same, AGAINST it (the first move overshoots)
    breakout        the first break of the overnight (Asian) range after the London or New York open
    intraday_mom    the day's return so far (since 18:00 ET) predicts the move into the COMEX close
                    (Gao, Han, Li & Zhou 2018, "Market intraday momentum", for equities; tested here for gold)
    session         simply holding gold through one session (the "gold rises in Asia, falls in New York" pattern)

Added 2026-12-11 from what traders publish and what research documents (sources in the rule docstrings):

    range_breakout  the Asian-range breakout as retail EAs trade it: range 01:00-07:00 London, one OCO break per day,
                    stop at the other side (capped 0.6%), target 2.5R, flat by 20:00 London, skip too narrow/wide ranges
    donchian        a 15-minute Donchian channel breakout (trend following inside the day)
    trend           daily time-series momentum (Moskowitz, Ooi & Pedersen 2012; Hurst, Ooi & Pedersen, "A century of
                    evidence on trend-following"): long when gold is up over the last N trading days, short (or flat,
                    long_only) when down, held for days. The only family here whose moves are large next to costs.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

from app.gold.data import Bars

NY = ZoneInfo("America/New_York")
LDN = ZoneInfo("Europe/London")
GAP_S = 20 * 60  # a jump of more than this between bars = market closed (daily break, weekend)


# ----------------------------------------------------------------------------------------------- venues
@dataclass(frozen=True)
class Venue:
    name: str
    fee_rate: float          # per side, on notional (a perpetual's taker fee)
    commission_oz: float     # per side, USD per ounce (a CFD / futures commission)
    slip: float              # USD per ounce on a market order, normal times
    news_slip: float         # ...within NEWS_SLIP_MIN minutes after a release
    funding_8h: float = 0.0  # mean |funding| per 8 hours (perpetuals), charged when 00/08/16 UTC is crossed
    min_oz: float = 1.0
    about: str = ""
    swap_day: float = 0.0    # overnight financing per 17:00 ET rollover, on notional (CFD swap, ETF expense ratio)
    long_only: bool = False  # short signals cannot be traded here (an ETF / ETC)


VENUES = {
    "gate": Venue("gate", 0.0005, 0.0, 0.10, 0.60, 0.0001, 0.01,
                  "Gate XAU_USDT perpetual, taker 0.05% per side (VIP 0, TradFi schedule from 2026-09-01), 24/7"),
    "cfd": Venue("cfd", 0.0, 0.035, 0.10, 0.60, 0.0, 1.0,
                 "Raw-spread CFD (IC Markets / Pepperstone type): about $3.50 per 100 oz per side, 0.01 lot = 1 oz, "
                 "overnight swap ~7% a year", swap_day=0.0002),
    "etf": Venue("etf", 0.0003, 0.0, 0.05, 0.30, 0.0, 1.0,
                 "Gold ETF / ETC (IAU, GLD, Xetra-Gold type): long only, ~0.03% per side, ~0.25% a year fee",
                 swap_day=0.00001, long_only=True),
    "mgc": Venue("mgc", 0.0, 0.12, 0.10, 0.60, 0.0, 10.0,
                 "COMEX Micro Gold futures (10 oz) at a low-cost futures broker, about $1.20 per contract per side"),
}
NEWS_SLIP_MIN = 5


# ----------------------------------------------------------------------------------------------- local time
def local_clock(t: np.ndarray, tz: ZoneInfo) -> tuple[np.ndarray, np.ndarray]:
    """(local minute of day, local day number) for each epoch second, DST-aware (offset taken per UTC day)."""
    if len(t) == 0:
        return np.zeros(0, int), np.zeros(0, int)
    uniq, inv = np.unique(t // 86400, return_inverse=True)
    off = np.array([int(datetime.fromtimestamp(int(d) * 86400 + 43200, tz=timezone.utc).astimezone(tz).utcoffset().total_seconds())
                    for d in uniq], dtype=np.int64)
    o = off[inv]
    lt = t + o
    return (lt % 86400) // 60, lt // 86400


def ranges(b: Bars, n: int = 60) -> np.ndarray:
    """Mean absolute minute-to-minute change of the mid over the last n bars, up to and including bar i: the per-minute
    volatility used to size thresholds and stops. Close-to-close on purpose: a minute's high-low depends on how many
    ticks you saw (every tick in the history, one quote every few seconds live), its close does not. Jumps across a gap
    in the data (daily break, weekend) are left out."""
    mid = b.mid
    d = np.zeros(len(mid))
    ok = np.zeros(len(mid))
    if len(mid) > 1:
        same = np.diff(b.t) <= GAP_S
        d[1:] = np.where(same, np.abs(np.diff(mid)), 0.0)
        ok[1:] = same
    cd, co = np.cumsum(np.r_[0.0, d]), np.cumsum(np.r_[0.0, ok])
    i = np.arange(len(mid))
    lo = np.maximum(0, i + 1 - n)
    return (cd[i + 1] - cd[lo]) / np.maximum(1.0, co[i + 1] - co[lo])


def closed_days(year: int) -> set[int]:
    """The days (since 1970) on which gold does not trade at all: New Year, Good Friday, Christmas."""
    a, b, c = year % 19, year // 100, year % 100          # Easter Sunday, the anonymous Gregorian algorithm
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    easter = date(year, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)
    return {(d - date(1970, 1, 1)).days for d in (date(year, 1, 1), easter - timedelta(days=2), date(year, 12, 25))}


def spot_open(t: np.ndarray) -> np.ndarray:
    """True where spot gold trades: Sunday 18:00 ET to Friday 17:00 ET, with a daily break 17:00-18:00 ET, and not on
    New Year's Day, Good Friday and Christmas (from 18:00 ET the evening before to 18:00 ET). Gate's perpetual trades
    24/7, but its price then has no real market behind it, and the history has no such minutes."""
    minute, day = local_clock(np.asarray(t, dtype=np.int64), NY)
    wd = (day + 3) % 7  # 1970-01-01 was a Thursday; 0 = Monday
    brk = (minute >= 17 * 60) & (minute < 18 * 60)
    closed = brk | (wd == 5) | ((wd == 4) & (minute >= 17 * 60)) | ((wd == 6) & (minute < 18 * 60))
    trade_day = day + (minute >= 18 * 60)
    if len(day):
        first, last = (int(np.datetime64(int(d), "D").astype("datetime64[Y]").astype(int)) + 1970 for d in (trade_day.min(), trade_day.max()))
        closed |= np.isin(trade_day, sorted(set().union(*(closed_days(y) for y in range(first, last + 1)))))
    return ~closed


# ----------------------------------------------------------------------------------------------- signals
@dataclass(frozen=True)
class Signal:
    i: int                 # decided at the close of this bar
    side: int              # +1 long, -1 short
    stop: float            # USD distance from entry
    hold: int              # maximum minutes in the trade
    target: float | None = None
    news: bool = False     # entry falls in the thin minutes after a release (more slippage)
    until: int | None = None   # close at this time instead of after `hold` bars (multi-day rules)
    overnight: bool = False    # held through the daily break and weekends (not closed at a gap in the data)
    be: float | None = None    # once the trade is this many USD in profit, the stop moves to the entry (break-even)


@dataclass(frozen=True)
class Rule:
    name: str
    default: dict                    # the pre-registered setting
    grid: dict = field(default_factory=dict)

    def settings(self) -> list[dict]:
        keys = list(self.grid)
        return [dict(self.default, **dict(zip(keys, vals))) for vals in itertools.product(*(self.grid[k] for k in keys))] or [self.default]


def _news(b: Bars, events: np.ndarray, p: dict, fade: bool) -> list[Signal]:
    rng = ranges(b)
    out = []
    for at in events:
        j0 = b.index_of(int(at) - 60)                       # the last minute before the release
        j = b.index_of(int(at) + (p["wait"] - 1) * 60)      # the minute that ends `wait` minutes after it
        if j0 < 0 or j < 0:
            continue
        move = b.mid[j] - b.mid[j0]
        vol = rng[j0]
        if vol <= 0 or abs(move) < p["k"] * vol * 10:         # k x (about 5 minutes of normal movement)
            continue
        side = int(np.sign(move)) * (-1 if fade else 1)
        out.append(Signal(j, side, p["stop_k"] * abs(move), p["hold"], news=p["wait"] <= NEWS_SLIP_MIN))
    return out


def news_momentum(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    return _news(b, events, p, fade=False)


def news_fade(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    return _news(b, events, p, fade=True)


OPENS = {"london": (LDN, 8 * 60), "ny": (NY, 8 * 60 + 20)}  # LBMA/London open; COMEX day-session open


def _days(day: np.ndarray):
    """Index ranges of each local day (bars are in time order, so a day is one contiguous run)."""
    if not len(day):
        return
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    ends = np.r_[starts[1:], len(day)]
    for a, z in zip(starts, ends):
        yield np.arange(a, z)


def breakout(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    tz, open_min = OPENS[p["session"]]
    minute, day = local_clock(b.t, tz)
    rng = ranges(b)
    mid = b.mid
    out = []
    for idx in _days(day):
        pre = idx[(minute[idx] >= open_min - p["range_h"] * 60) & (minute[idx] < open_min)]
        after = idx[(minute[idx] >= open_min) & (minute[idx] < open_min + p["window"])]
        if len(pre) < p["range_h"] * 60 * 0.6 or not len(after):
            continue
        hi, lo = mid[pre].max(), mid[pre].min()
        buf = p["buf_k"] * rng[pre[-1]]
        for i in after:
            if mid[i] > hi + buf or mid[i] < lo - buf:
                side = 1 if mid[i] > hi + buf else -1
                stop = min(hi - lo, 60 * rng[i]) if hi > lo else 60 * rng[i]
                out.append(Signal(int(i), side, max(stop, 1e-6), p["hold"]))
                break
    return out


def intraday_mom(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    minute, day = local_clock(b.t, NY)
    # the gold trading day starts at 18:00 ET: shift so one "day" runs 18:00 -> 17:00
    gday = day + (minute >= 18 * 60)
    rng = ranges(b)
    mid = b.mid
    out = []
    for idx in _days(gday):
        sig = idx[minute[idx] == p["at"]]
        if not len(sig) or minute[idx[0]] < 18 * 60:  # the day's first bar must be its 18:00 ET open
            continue
        ret = mid[sig[0]] - mid[idx[0]]
        if abs(ret) < p["k"] * rng[sig[0]] * 60:
            continue
        enter = idx[minute[idx] == p["enter"] - 1]  # decided at the close of the minute before the entry time
        if not len(enter) or enter[0] < sig[0]:
            continue
        out.append(Signal(int(enter[0]), int(np.sign(ret)), 80 * rng[enter[0]], p["hold"]))
    return out


SESSIONS = {"asia": (18 * 60, 3 * 60), "london": (3 * 60, 8 * 60 + 20), "ny": (8 * 60 + 20, 13 * 60 + 30), "late": (13 * 60 + 30, 17 * 60)}


def session(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    start, end = SESSIONS[p["session"]]
    minute, _ = local_clock(b.t, NY)
    hold = (end - start) % (24 * 60)
    rng = ranges(b)
    out = []
    for i in np.flatnonzero(minute == start):  # decided on the session's first bar, entered on the next
        out.append(Signal(int(i), p["side"], 120 * rng[i], hold))
    return out


def range_breakout(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    """The Asian-range breakout published for gold EAs (mql5.com blog 777540, "London Breakout on Gold: 3.7 years of
    backtests"; and blog 782288, which found the Asian-range and London 30-minute breakouts held up out of sample
    2025-26 while bounce/RSI systems failed). Their exact rules, translated from broker time to London time, including
    moving the stop to break-even at 1.5R (be_r)."""
    minute, day = local_clock(b.t, LDN)
    mid = b.mid
    out = []
    for idx in _days(day):
        pre = idx[(minute[idx] >= p["from"]) & (minute[idx] < p["to"])]
        if len(pre) < (p["to"] - p["from"]) * 0.6:
            continue
        hi, lo = mid[pre].max(), mid[pre].min()
        width, px = hi - lo, mid[pre[-1]]
        if width <= 0 or not p["min_w"] <= width / px * 100 <= p["max_w"]:
            continue
        for i in idx[(minute[idx] >= p["to"]) & (minute[idx] < p["last_entry"])]:
            if mid[i] > hi or mid[i] < lo:
                stop = min(width, 0.006 * px)
                be = p["be_r"] * stop if p.get("be_r") else None
                out.append(Signal(int(i), 1 if mid[i] > hi else -1, stop, max(1, int(p["close"] - minute[i])), target=p["r"] * stop, be=be))
                break
    return out


def donchian(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    """15-minute Donchian breakout: a 15-minute close above the highest (below the lowest) of the previous n closes,
    the first bar of a fresh break only. Stop = the channel width; out after `hold` minutes. The best family out of
    sample in the 1,321-variant gold test (mql5.com blog 782288: +72R chosen on 2022-24, +38R on 2025-26)."""
    ends = np.flatnonzero((b.t + 60) % 900 == 0)  # the minute that closes each 15-minute bar (:14, :29, :44, :59)
    n = p["n"]
    if len(ends) <= n:
        return []
    c = b.mid[ends]
    tt = b.t[ends]
    rng = ranges(b)
    out, state = [], 0
    for k in range(n, len(c)):
        if tt[k] - tt[k - n] > (n + 4) * 900:  # the channel would span a gap (daily break, weekend): start afresh
            state = 0
            continue
        hi, lo = c[k - n:k].max(), c[k - n:k].min()
        now = 1 if c[k] > hi else -1 if c[k] < lo else 0
        if now and now != state:
            out.append(Signal(int(ends[k]), now, float(max(hi - lo, 15 * rng[ends[k]], 1e-6)), p["hold"]))
        state = now
    return out


def trading_days_later(ts: int, days: int) -> int:
    """The same New York clock time `days` weekdays later (holidays are not skipped)."""
    d = datetime.fromtimestamp(ts, tz=NY)
    n = 0
    while n < days:
        d = (d + timedelta(days=1)).replace(tzinfo=None)
        d = d.replace(tzinfo=NY)
        n += d.weekday() < 5
    return int(d.timestamp())


def trend(b: Bars, events: np.ndarray, p: dict) -> list[Signal]:
    """Daily time-series momentum. Decided once a day at `at` (15:55 ET: COMEX and US ETFs still trade), long when
    the price is above its level `lookback` trading days ago, short when below (nothing, when long_only), held for
    `days` trading days. Stop: `stop_sd` daily standard deviations x sqrt(days), wide on purpose (a trend rule's
    losers are cut by the next signal, not by noise)."""
    minute, _ = local_clock(b.t, NY)
    dec = np.flatnonzero(minute == p["at"])
    L = p["lookback"]
    if len(dec) <= max(L, 21):
        return []
    c = b.mid[dec]
    out = []
    for k in range(max(L, 21), len(dec)):
        side = int(np.sign(c[k] - c[k - L]))
        if side == 0 or (p["long_only"] and side < 0):
            continue
        sd = float(np.std(np.diff(c[k - 20:k + 1]), ddof=1))
        i = int(dec[k])
        until = trading_days_later(int(b.t[i]), p["days"])
        out.append(Signal(i, side, max(p["stop_sd"] * sd * np.sqrt(p["days"]), 1e-6), p["days"] * 1440, until=until, overnight=True))
    return out


RULES = {
    "news_momentum": (news_momentum, Rule("news_momentum", {"wait": 5, "k": 1.0, "hold": 60, "stop_k": 1.0},
                                          {"wait": [2, 5, 15], "k": [1.0, 2.0], "hold": [30, 120]})),
    "news_fade": (news_fade, Rule("news_fade", {"wait": 5, "k": 1.0, "hold": 60, "stop_k": 1.0},
                                  {"wait": [2, 5, 15], "k": [1.0, 2.0], "hold": [30, 120]})),
    "breakout": (breakout, Rule("breakout", {"session": "london", "range_h": 6, "window": 120, "buf_k": 0.0, "hold": 240},
                                {"session": ["london", "ny"], "range_h": [3, 6], "buf_k": [0.0, 2.0], "hold": [120, 240]})),
    "intraday_mom": (intraday_mom, Rule("intraday_mom", {"at": 10 * 60, "enter": 13 * 60, "hold": 30, "k": 0.0},
                                        {"at": [9 * 60 + 30, 10 * 60, 12 * 60], "enter": [12 * 60, 13 * 60], "hold": [30, 60]})),
    "session": (session, Rule("session", {"session": "asia", "side": 1},
                              {"session": list(SESSIONS), "side": [1, -1]})),
    "range_breakout": (range_breakout, Rule("range_breakout", {"from": 60, "to": 7 * 60, "last_entry": 15 * 60, "close": 20 * 60,
                                                               "min_w": 0.30, "max_w": 1.60, "r": 2.5, "be_r": 1.5},
                                            {"to": [7 * 60, 8 * 60], "min_w": [0.0, 0.30], "r": [1.5, 2.5], "be_r": [None, 1.5]})),
    "donchian": (donchian, Rule("donchian", {"n": 20, "hold": 240}, {"n": [20, 55], "hold": [120, 240, 480]})),
    "trend": (trend, Rule("trend", {"at": 15 * 60 + 55, "lookback": 20, "days": 5, "stop_sd": 3.0, "long_only": False},
                          {"lookback": [10, 20, 60, 120, 250], "days": [1, 5, 10, 20], "long_only": [False, True]})),
}
DAILY_RULES = {"trend"}  # rules that read weeks of history: the live book feeds them daily bars (app/gold/live.py)


def signals(name: str, b: Bars, events: np.ndarray, params: dict) -> list[Signal]:
    return RULES[name][0](b, events, params)


# ----------------------------------------------------------------------------------------------- simulator
@dataclass(frozen=True)
class Trade:
    signal_t: int
    entry_t: int
    exit_t: int
    side: int
    entry: float
    exit: float
    reason: str
    gross: float   # USD per ounce, at the prices you get (spread and slippage included)
    mid: float     # USD per ounce at mid prices, no costs at all: what a chart "shows"
    costs: float   # fees + funding per ounce
    net: float     # gross - costs
    risk: float = 0.0  # the stop distance at entry (USD per ounce): net / risk = the result in "R", risk units


def _funding_crossings(t0: int, t1: int) -> int:
    return int(t1 // 28800 - t0 // 28800)


def rollovers(t0: int, t1: int) -> int:
    """How many 17:00 ET rollovers (when a CFD charges swap) lie between t0 and t1; a weekend counts as 3 nights."""
    def gday(ts: int) -> int:
        d = datetime.fromtimestamp(ts, tz=NY)
        return (d.date() - datetime(1970, 1, 1).date()).days + (d.hour >= 17)
    return max(0, gday(t1) - gday(t0))


def simulate(b: Bars, sigs: list[Signal], venue: Venue, delay: int = 0) -> list[Trade]:
    """Fill the signals one at a time (one position per rule; a signal during an open trade is skipped)."""
    n = len(b)
    if n == 0:
        return []
    gaps = np.flatnonzero(np.diff(b.t) > GAP_S)  # bar k is the last before a gap
    bar_s = int(np.median(np.diff(b.t[:500]))) if n > 1 else 60  # 60 for minute bars, 86400 for daily candles
    out: list[Trade] = []
    busy_until = -1
    for s in sorted(sigs, key=lambda x: x.i):
        e = s.i + 1 + delay
        if e >= n or e <= busy_until or (not s.overnight and b.t[e] - b.t[s.i] > GAP_S):
            continue
        if venue.long_only and s.side < 0:
            continue
        slip = venue.news_slip if s.news else venue.slip
        last = min(n - 1, e + s.hold - 1) if s.until is None else min(n - 1, int(np.searchsorted(b.t, s.until)) - 1)
        if last < e:
            continue
        g = gaps[np.searchsorted(gaps, e):]
        if not s.overnight and len(g) and g[0] < last:
            last = int(g[0])
        w = slice(e, last + 1)
        if s.side > 0:
            entry = b.ao[e] + slip
            stop_lv = entry - s.stop
            hit_stop = np.flatnonzero(b.bl[w] <= stop_lv)
            hit_tgt = np.flatnonzero(b.bh[w] >= entry + s.target) if s.target else np.zeros(0, int)
        else:
            entry = b.bo[e] - slip
            stop_lv = entry + s.stop
            hit_stop = np.flatnonzero(b.ah[w] >= stop_lv)
            hit_tgt = np.flatnonzero(b.al[w] <= entry - s.target) if s.target else np.zeros(0, int)
        ks = hit_stop[0] if len(hit_stop) else None
        kt = hit_tgt[0] if len(hit_tgt) else None
        if s.be is not None:
            hit_be = np.flatnonzero(b.bh[w] >= entry + s.be) if s.side > 0 else np.flatnonzero(b.al[w] <= entry - s.be)
            kb = int(hit_be[0]) if len(hit_be) else None
            if kb is not None and (ks is None or kb < ks) and (kt is None or kb < kt):
                # from the NEXT bar on the stop sits at the entry (pessimistic: not within the bar that reached it)
                w2 = slice(e + kb + 1, last + 1)
                h2 = np.flatnonzero(b.bl[w2] <= entry) if s.side > 0 else np.flatnonzero(b.ah[w2] >= entry)
                ks = kb + 1 + int(h2[0]) if len(h2) else None
                stop_lv = entry
        if ks is not None and (kt is None or ks <= kt):
            k = e + ks
            if s.side > 0:
                px = min(stop_lv, b.bo[k]) - venue.slip
            else:
                px = max(stop_lv, b.ao[k]) + venue.slip
            reason = "stop"
        elif kt is not None:
            k = e + kt
            px = entry + s.side * s.target
            reason = "target"
        else:
            k = last
            px = (b.bc[k] - venue.slip) if s.side > 0 else (b.ac[k] + venue.slip)
            reason = "time"
        gross = s.side * (px - entry)
        # the same trade at mid prices with no slippage: add back the half spreads and the slippage paid
        mid_pnl = gross + (b.ao[e] - b.bo[e]) / 2 + (b.ac[k] - b.bc[k]) / 2 + slip + (venue.slip if reason != "target" else 0.0)
        exit_t = int(b.t[k]) + min(bar_s, 86400)
        costs = (venue.fee_rate * (entry + px) + 2 * venue.commission_oz + venue.funding_8h * entry * _funding_crossings(int(b.t[e]), exit_t)
                 + venue.swap_day * entry * rollovers(int(b.t[e]), exit_t))
        out.append(Trade(int(b.t[s.i]), int(b.t[e]), exit_t, s.side, float(entry), float(px), reason,
                         float(gross), float(mid_pnl), float(costs), float(gross - costs), float(s.stop)))
        busy_until = k
    return out


# ----------------------------------------------------------------------------------------------- statistics
def stats(trades: list[Trade]) -> dict:
    if not trades:
        return {"n": 0}
    net = np.array([t.net for t in trades])
    gross = np.array([t.gross for t in trades])
    mid = np.array([t.mid for t in trades])
    costs = np.array([t.costs for t in trades])
    eq = np.cumsum(net)
    dd = float((np.maximum.accumulate(np.r_[0.0, eq]) - np.r_[0.0, eq]).max())
    months: dict[str, float] = {}
    for t in trades:
        m = datetime.fromtimestamp(t.entry_t, tz=timezone.utc).strftime("%Y-%m")
        months[m] = months.get(m, 0.0) + t.net
    sd = float(net.std(ddof=1)) if len(net) > 1 else 0.0
    wins, losses = net[net > 0].sum(), -net[net < 0].sum()
    return {
        "n": len(trades),
        "win_rate": round(float((net > 0).mean()), 3),
        "net_avg": round(float(net.mean()), 3),            # USD per ounce per trade, after everything
        "net_total": round(float(net.sum()), 2),
        "gross_avg": round(float(gross.mean()), 3),        # after spread and slippage, before fees
        "mid_avg": round(float(mid.mean()), 3),            # what the rule "earns" on a chart, with no costs at all
        "cost_avg": round(float(mid.mean() - net.mean()), 3),  # everything the market and the venue take per trade
        "fees_avg": round(float(costs.mean()), 3),
        "t_stat": round(float(net.mean() / sd * np.sqrt(len(net))), 2) if sd > 0 else 0.0,
        "mid_t": round(float(mid.mean() / mid.std(ddof=1) * np.sqrt(len(mid))), 2) if len(mid) > 1 and mid.std() > 0 else 0.0,
        "profit_factor": round(float(wins / losses), 2) if losses > 0 else None,
        "r_avg": round(float(np.mean([t.net / t.risk for t in trades if t.risk > 0])), 3) if any(t.risk > 0 for t in trades) else None,
        "max_drawdown": round(dd, 2),
        "months": len(months),
        "months_positive": round(sum(v > 0 for v in months.values()) / len(months), 2),
    }
