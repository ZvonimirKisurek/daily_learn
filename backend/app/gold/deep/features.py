"""What the network sees at the close of every trading hour, and nothing it could not have known then.

The classic way a trading model fools its owner is a number from the future: a report used before it was published, a
revised figure, a price from inside the bar. So every input carries the moment it became public (`known`), joins take
the last value known at the decision, and a test cuts the history at random hours and checks that nothing changes.

Inputs come in groups. A group with no data (a source that is down, a country file not yet published) is masked, and
the network is trained with whole groups missing at random, so it keeps working without them.

    price      returns over 1 hour to 1 year in units of volatility, trend strength, place in the 20 / 120-day range,
               where the hour and the day closed inside their range (wicks), volatility now against its norm
    clock      hour and weekday, distance to the last and next NFP / CPI / Fed decision
    dollar     EUR/USD returns
    macro      10-year real yield, 2-year yield, expected inflation, stock and gold volatility indexes (FRED)
    positions  speculators' net position in COMEX gold (CFTC): how extreme, how fast it changes
    reserves   official gold of all countries (IMF): tonnes bought or sold over 3 and 12 months, how many countries buy
    politics   conflict, force, threats, sanctions, big-power tension in the world's news (GDELT), against the last weeks
    topics     attention to rates, inflation, tariffs, war, central-bank gold ... against the last weeks
    headlines  our own gold headline reader (from the day it starts; masked until it has 120 days)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.gold import data as gd
from app.gold import rules as gr
from app.gold.deep import world

HOUR = 3600
DAY = 23                       # trading hours in a gold day
YEAR = 252 * DAY
LATE = 1                       # the training target and every test fill come one full hour after the decision
HORIZONS = (DAY, 5 * DAY)      # what the network forecasts: the next day and the next week
HEADLINE_DAYS = 120
Known = tuple[np.ndarray, np.ndarray]  # (when public, epoch seconds ascending; values)


# ------------------------------------------------------------------------------------------------ small tools
def ewma(x: np.ndarray, halflife: float) -> np.ndarray:
    a = 1 - 0.5 ** (1 / halflife)
    out, s, w = np.empty(len(x)), 0.0, 0.0
    for i, v in enumerate(x):
        s, w = s * (1 - a) + v * a, w * (1 - a) + a
        out[i] = s / w
    return out


def rolling(x: np.ndarray, n: int, fn) -> np.ndarray:
    """fn over the last n values at each step (over what there is at the start)."""
    out = np.empty(len(x))
    k = min(n, len(x))
    for i in range(k - 1):
        out[i] = fn(x[:i + 1])
    if len(x) >= n:
        out[n - 1:] = fn(np.lib.stride_tricks.sliding_window_view(x, n), axis=1)
    elif k:
        out[k - 1] = fn(x)
    return out


def lagged(c: np.ndarray, n: int) -> np.ndarray:
    """c now minus c n steps ago; 0 while there is no value that old."""
    out = np.zeros(len(c))
    out[n:] = c[n:] - c[:-n]
    return out


def asof(known: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Index of the last value already public at each moment (-1: none yet)."""
    return np.searchsorted(known, at, side="right") - 1


def take(k: Known, feats: np.ndarray, at: np.ndarray, max_age: float) -> tuple[np.ndarray, np.ndarray]:
    """Rows of feats (one per known value) as of each moment, and whether one exists that is not too old."""
    if not len(k[0]):
        return np.zeros((len(at), feats.shape[1])), np.zeros(len(at), bool)
    j = asof(k[0], at)
    ok = (j >= 0) & (at - k[0][np.maximum(j, 0)] <= max_age)
    return np.where(ok[:, None], feats[np.maximum(j, 0)], 0.0), ok


def hourly(b: gd.Bars, min_bars: int = 10) -> gd.Bars:
    """Hour bars from minute bars; an hour with almost no quotes is dropped."""
    if not len(b):
        return b
    h = b.t // HOUR
    a = np.flatnonzero(np.r_[True, h[1:] != h[:-1]])
    z = np.r_[a[1:], len(h)] - 1
    keep = z - a + 1 >= min_bars
    out = gd.Bars(h[a] * HOUR, b.bo[a], np.maximum.reduceat(b.bh, a), np.minimum.reduceat(b.bl, a), b.bc[z],
                  b.ao[a], np.maximum.reduceat(b.ah, a), np.minimum.reduceat(b.al, a), b.ac[z])
    return gd.Bars(*(getattr(out, f)[keep] for f in gd.FIELDS))


# ------------------------------------------------------------------------------------------------ the inputs
@dataclass
class Raw:
    """Everything the features are built from. Only the gold bars are required."""
    gold: gd.Bars                                          # hour bars, bid and ask
    eur: tuple[np.ndarray, np.ndarray] | None = None       # hour closing times, EUR/USD
    events: np.ndarray | None = None                       # NFP / CPI / Fed times (scheduled long before)
    macro: dict[str, Known] = field(default_factory=dict)
    cot: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None   # known, net speculative share of open interest, open interest
    reserves: tuple[np.ndarray, np.ndarray] | None = None  # known, [change 3 months, change 12 months, breadth]
    world: tuple[np.ndarray, np.ndarray] | None = None     # hour, counts (world.NAMES)
    headlines: tuple[np.ndarray, np.ndarray] | None = None  # when seen, direction for gold in -1..1


@dataclass
class Data:
    t: np.ndarray            # the decision time: the close of each hour bar
    X: np.ndarray            # steps x inputs
    mask: np.ndarray         # steps x groups: 1 where the group has data
    groups: dict[str, tuple[int, int]]
    names: list[str]
    vol: np.ndarray          # expected size of one hour's return
    fwd: np.ndarray          # the return of the hour that starts LATE hours after the decision (nan: not known yet)
    out: np.ndarray          # steps x HORIZONS: the return from then on, in units of volatility (nan: not known yet)
    bars: gd.Bars

    def __len__(self) -> int:
        return len(self.t)


def price_block(b: gd.Bars) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    c = np.log(b.mid)
    r = np.r_[0.0, np.diff(c)]
    raw_vol = np.sqrt(ewma(r * r, 5 * DAY))
    lim = 6 * np.r_[raw_vol[0], raw_vol[:-1]]
    r2 = np.where(np.arange(len(r)) < DAY, r, np.clip(r, -lim, lim))  # one bad print must not freeze the volatility
    vol = np.maximum(np.sqrt(ewma(r2 * r2, 5 * DAY)), 2e-4)
    f = {}
    for name, n in (("1h", 1), ("4h", 4), ("1d", DAY), ("5d", 5 * DAY), ("20d", 20 * DAY), ("60d", 60 * DAY),
                    ("120d", 120 * DAY), ("250d", 250 * DAY)):
        f[f"ret_{name}"] = np.clip(lagged(c, n) / (vol * np.sqrt(n)), -4, 4)
    for s, l in ((8, 24), (32, 96)):
        m = ewma(c, s * DAY) - ewma(c, l * DAY)
        f[f"trend_{s}_{l}"] = np.clip(m / (vol * np.sqrt(DAY * (l - s))), -4, 4)
    hi, lo = np.log((b.bh + b.ah) / 2), np.log((b.bl + b.al) / 2)
    for name, n in (("20d", 20 * DAY), ("120d", 120 * DAY)):
        top, bot = rolling(hi, n, np.max), rolling(lo, n, np.min)
        f[f"range_{name}"] = 2 * (c - bot) / np.maximum(top - bot, 1e-6) - 1
    for name, n in (("1h", 1), ("1d", DAY)):
        top, bot = (rolling(hi, n, np.max), rolling(lo, n, np.min)) if n > 1 else (hi, lo)
        f[f"wick_{name}"] = np.clip(2 * (c - bot) / np.maximum(top - bot, 1e-6) - 1, -1, 1)
    slow = np.sqrt(ewma(r2 * r2, 60 * DAY))
    f["vol_fast"] = np.clip(np.log(np.maximum(np.sqrt(ewma(r2 * r2, DAY)), 1e-5) / vol), -2, 2)
    f["vol_slow"] = np.clip(np.log(vol / np.maximum(slow, 1e-5)), -2, 2)
    return f, c, vol


def clock_block(close: np.ndarray, events: np.ndarray | None) -> dict[str, np.ndarray]:
    minute, day = gr.local_clock(close, gr.NY)
    wd = (day + 3) % 7
    f = {"hour_sin": np.sin(2 * np.pi * minute / 1440), "hour_cos": np.cos(2 * np.pi * minute / 1440),
         "week_sin": np.sin(2 * np.pi * wd / 7), "week_cos": np.cos(2 * np.pi * wd / 7)}
    ev = np.sort(np.asarray(events, dtype=np.int64)) if events is not None and len(events) else np.zeros(0, np.int64)
    before, after = np.full(len(close), 1e9), np.full(len(close), 1e9)
    if len(ev):
        j = np.searchsorted(ev, close, side="right")
        after = np.where(j > 0, close - ev[np.maximum(j - 1, 0)], 1e9)
        before = np.where(j < len(ev), ev[np.minimum(j, len(ev) - 1)] - close, 1e9)
    for name, h in (("near", 3), ("day", 24)):
        f[f"news_in_{name}"] = np.exp(-before / (h * HOUR))
        f[f"news_since_{name}"] = np.exp(-after / (h * HOUR))
    return f


def dollar_block(close: np.ndarray, eur: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    t, px = eur
    c = np.log(px)
    vol = np.maximum(np.sqrt(ewma(np.r_[0.0, np.diff(c)] ** 2, 5 * 24)), 1e-4)
    fe = np.column_stack([np.clip(lagged(c, n) / (vol * np.sqrt(n)), -4, 4) for n in (4, 24, 120, 480)])
    X, ok = take((t, c), fe, close, 4 * 86400)
    ok &= np.arange(len(close)) - np.searchsorted(close, t[np.maximum(asof(t, close), 0)]) <= 3   # at most 3 trading hours old
    return np.where(ok[:, None], X, 0.0), ok


MACRO = ("DFII10", "DGS2", "T10YIE", "VIXCLS", "GVZCLS")


def macro_block(close: np.ndarray, macro: dict[str, Known]) -> tuple[dict[str, np.ndarray], np.ndarray]:
    f, ok = {}, np.zeros(len(close), bool)
    for s in MACRO:
        k, v = macro.get(s, (np.zeros(0), np.zeros(0)))
        cols, lab = [], []
        x = np.log(np.maximum(v, 1e-6)) if s in ("VIXCLS", "GVZCLS") else np.asarray(v, float)
        for n in (5, 20):
            d = lagged(x, n)
            sd = np.maximum(np.sqrt(ewma(d * d, 250)), 1e-4) if len(d) else d
            cols.append(np.clip(d / sd, -4, 4) if len(d) else d)
            lab.append(f"{s}_{n}d")
        fe, have = take((k, v), np.column_stack(cols) if len(v) else np.zeros((0, 2)), close, 10 * 86400)
        for i, n in enumerate(lab):
            f[n] = fe[:, i]
        ok |= have
    return f, ok


def cot_block(close: np.ndarray, cot) -> tuple[np.ndarray, np.ndarray]:
    known, net, oi = cot
    n = len(net)
    rank = np.array([(net[max(0, i - 155):i + 1] <= net[i]).mean() * 2 - 1 if i >= 25 else 0.0 for i in range(n)])
    chg, loi = lagged(net, 4), np.log(np.maximum(oi, 1.0))
    fe = np.column_stack([rank, np.clip(chg / 0.08, -3, 3), np.clip(lagged(loi, 4) / 0.12, -3, 3)])
    return take((known, net), fe, close, 45 * 86400)


def world_blocks(close: np.ndarray, wt: np.ndarray, W: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[str], list[str], np.ndarray]:
    """Surprise in each count: the last day against the 30 days before it, and the last 5 days against 90."""
    hours = np.arange(int(wt[0]), int(wt[-1]) + HOUR, HOUR)
    G = np.zeros((len(hours), W.shape[1]))
    G[(np.asarray(wt, np.int64) - hours[0]) // HOUR] = W
    cs = np.vstack([np.zeros(W.shape[1]), np.cumsum(G, axis=0)])
    n_pol = len(world.POLITICS)

    def total(n: int, end: np.ndarray) -> np.ndarray:
        return cs[end] - cs[np.maximum(end - n, 0)]

    end = np.arange(1, len(hours) + 1)
    pol, top = [], []
    for short, long in ((24, 24 * 30), (24 * 5, 24 * 90)):
        a, base = total(short, end), total(long, np.maximum(end - short, 0))
        ev_a, ev_b = np.maximum(a[:, :1], 1.0), np.maximum(base[:, :1], 1.0)
        art_a, art_b = np.maximum(a[:, n_pol:n_pol + 1], 1.0), np.maximum(base[:, n_pol:n_pol + 1], 1.0)
        # counts: twice the difference of square roots has unit spread for pure chance; then scale by its own usual spread
        z_pol = 2 * (np.sqrt(a[:, 1:7] + 0.4) - np.sqrt(ev_a * base[:, 1:7] / ev_b + 0.4))
        lvl = a[:, 7:9] / ev_a - base[:, 7:9] / ev_b
        z_top = 2 * (np.sqrt(a[:, n_pol + 1:] + 0.4) - np.sqrt(art_a * base[:, n_pol + 1:] / art_b + 0.4))
        for z, into in ((np.hstack([z_pol, lvl]), pol), (z_top, top)):
            csq = np.vstack([np.zeros(z.shape[1]), np.cumsum(z * z, axis=0)])
            m = 24 * 60
            sd = np.sqrt((csq[end] - csq[np.maximum(end - m, 0)]) / np.minimum(end, m)[:, None])
            into.append(np.clip(z / np.maximum(sd, 1e-3), -4, 4))
    j = asof(hours, close)
    arts = total(24, end)[:, n_pol]
    ok = (j >= 24 * 35) & (close - hours[np.maximum(j, 0)] <= 6 * HOUR)
    ok &= arts[np.maximum(j, 0)] >= 2000                    # GDELT was down (June 2025): a day with almost no articles
    P, T = np.hstack(pol)[np.maximum(j, 0)], np.hstack(top)[np.maximum(j, 0)]
    lab_p = [f"{n}_{w}" for w in ("1d", "5d") for n in world.POLITICS[1:]]
    lab_t = [f"{n}_{w}" for w in ("1d", "5d") for n in world.NAMES[n_pol + 1:]]
    return np.where(ok[:, None], P, 0), np.where(ok[:, None], T, 0), lab_p, lab_t, ok


def headline_block(close: np.ndarray, seen: np.ndarray, score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    cs, cn = np.r_[0.0, np.cumsum(score)], np.arange(len(score) + 1)
    out = []
    for h in (6, 24, 120):
        j, i = np.searchsorted(seen, close, side="right"), np.searchsorted(seen, close - h * HOUR, side="right")
        out.append((cs[j] - cs[i]) / np.sqrt(np.maximum(cn[j] - cn[i], 1)))
    ok = close - (seen[0] if len(seen) else 1e18) >= HEADLINE_DAYS * 86400
    return np.where(ok[:, None], np.clip(np.column_stack(out), -4, 4), 0.0), ok


def build(raw: Raw) -> Data:
    b = raw.gold
    keep = gr.spot_open(b.t)
    b = gd.Bars(*(getattr(b, f)[keep] for f in gd.FIELDS))
    close = b.t + HOUR
    n = len(b)
    price, c, vol = price_block(b)
    blocks: list[tuple[str, list[str], np.ndarray, np.ndarray]] = []

    def add(name, cols, ok=None):
        labels = list(cols) if isinstance(cols, dict) else cols[0]
        X = np.column_stack(list(cols.values())) if isinstance(cols, dict) else cols[1]
        blocks.append((name, labels, X, np.ones(n, bool) if ok is None else ok))

    add("price", price)
    add("clock", clock_block(close, raw.events))
    none = np.zeros(n, bool)
    X, ok = dollar_block(close, raw.eur) if raw.eur is not None and len(raw.eur[0]) > 480 else (np.zeros((n, 4)), none)
    add("dollar", (["eur_4h", "eur_1d", "eur_5d", "eur_20d"], X), ok)
    f, ok = macro_block(close, raw.macro)
    add("macro", f, ok)
    X, ok = cot_block(close, raw.cot) if raw.cot is not None and len(raw.cot[0]) else (np.zeros((n, 3)), none)
    add("positions", (["spec_rank_3y", "spec_change_4w", "open_interest_4w"], X), ok)
    X, ok = take(raw.reserves, raw.reserves[1], close, 120 * 86400) if raw.reserves is not None and len(raw.reserves[0]) else (np.zeros((n, 3)), none)
    add("reserves", (["official_3m", "official_12m", "buyers_minus_sellers"], X), ok)
    if raw.world is not None and len(raw.world[0]) > 24 * 40:
        P, T, lp, lt, ok = world_blocks(close, *raw.world)
    else:
        lp = [f"{x}_{w}" for w in ("1d", "5d") for x in world.POLITICS[1:]]
        lt = [f"{x}_{w}" for w in ("1d", "5d") for x in world.NAMES[len(world.POLITICS) + 1:]]
        P, T, ok = np.zeros((n, len(lp))), np.zeros((n, len(lt))), none
    add("politics", (lp, P), ok)
    add("topics", (lt, T), ok)
    X, ok = headline_block(close, *raw.headlines) if raw.headlines is not None and len(raw.headlines[0]) else (np.zeros((n, 3)), none)
    add("headlines", (["head_6h", "head_1d", "head_5d"], X), ok)

    groups, names, at = {}, [], 0
    for name, labels, X, _ in blocks:
        groups[name] = (at, at + X.shape[1])
        names += labels
        at += X.shape[1]
    X = np.nan_to_num(np.hstack([x[2] for x in blocks]), nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
    mask = np.column_stack([x[3] for x in blocks]).astype(np.float32)
    fwd, out = np.full(n, np.nan), np.full((n, len(HORIZONS)), np.nan)
    fwd[:-1 - LATE] = c[1 + LATE:] - c[LATE:-1]
    for k, h in enumerate(HORIZONS):
        m = LATE + h
        if n > m:
            out[:-m, k] = np.clip((c[m:] - c[LATE:-h]) / (vol[:-m] * np.sqrt(h)), -5, 5)
    return Data(close, X, mask, groups, names, vol, np.clip(fwd, -8 * vol, 8 * vol), out, b)
