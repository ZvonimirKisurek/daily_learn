"""Gold price data with both sides of the book, so every simulated fill pays the real spread.

Lesson from the BTC Up/Down work: a backtest on minute TRADE prices that lag the market faked a 171/173 win record.
So nothing here uses last-trade prices for fills. History comes as minute BID and ASK candles; the live loop records
the real best bid / ask of the instrument it would trade.

    history   Dukascopy (free, no key): one file per day and side, minute candles of XAUUSD and EURUSD back to 2003.
    live      Gate XAU_USDT perpetual (the venue the owner already uses): best bid / ask from the public order book.
    macro     FRED daily CSV (no key): DFII10 (10y real yield), DTWEXBGS (broad dollar index).
"""
from __future__ import annotations

import csv
import io
import logging
import lzma
import struct
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np

from app.db import get_pool

log = logging.getLogger(__name__)

DUKAS_URL = "https://datafeed.dukascopy.com/datafeed/{sym}/{y}/{m:02d}/{d:02d}/{side}_candles_min_1.bi5"
# Dukascopy stores prices as integers: price = int / POINT.
POINT = {"XAUUSD": 1000.0, "XAGUSD": 1000.0, "EURUSD": 100000.0, "USDJPY": 1000.0}
GATE_URL = "https://api.gateio.ws/api/v4/futures/usdt"
GATE_CONTRACT = "XAU_USDT"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
MACRO_SERIES = ("DFII10", "DTWEXBGS")
UA = {"User-Agent": "mle-sprint-research/1.0"}


# ----------------------------------------------------------------------------------------------- bars
@dataclass
class Bars:
    """Minute bars, oldest first. t = the minute's open time (epoch seconds, UTC). b* = bid OHLC, a* = ask OHLC."""
    t: np.ndarray
    bo: np.ndarray
    bh: np.ndarray
    bl: np.ndarray
    bc: np.ndarray
    ao: np.ndarray
    ah: np.ndarray
    al: np.ndarray
    ac: np.ndarray

    def __len__(self) -> int:
        return len(self.t)

    @property
    def mid(self) -> np.ndarray:  # mid close
        return (self.bc + self.ac) / 2

    @property
    def spread(self) -> np.ndarray:  # close spread
        return self.ac - self.bc

    def index_of(self, ts: float) -> int:
        """Index of the bar that opens exactly at ts, else -1."""
        i = int(np.searchsorted(self.t, ts))
        return i if i < len(self.t) and self.t[i] == ts else -1

    def slice(self, a: int, b: int) -> "Bars":
        return Bars(*(getattr(self, f)[a:b] for f in FIELDS))

    @staticmethod
    def from_rows(rows: list) -> "Bars":
        """rows of (t, bo, bh, bl, bc, ao, ah, al, ac); t epoch seconds or datetime."""
        if not rows:
            return Bars(*(np.zeros(0, dtype=np.int64 if f == "t" else float) for f in FIELDS))
        cols = list(zip(*rows))
        t = np.array([int(x.timestamp()) if isinstance(x, datetime) else int(x) for x in cols[0]], dtype=np.int64)
        order = np.argsort(t, kind="stable")
        return Bars(t[order], *(np.asarray(c, dtype=float)[order] for c in cols[1:]))


FIELDS = ("t", "bo", "bh", "bl", "bc", "ao", "ah", "al", "ac")


# ----------------------------------------------------------------------------------------------- Dukascopy
def parse_candles(raw: bytes, day_start: int, point: float) -> list[tuple]:
    """A Dukascopy day file (LZMA) of minute candles -> [(t, open, high, low, close)]. Each record is big-endian
    5 x int32 + float32: seconds from midnight, open, close, low, high, volume. Minutes without a tick (volume 0)
    are copies of the previous close and are dropped: they are not prices anyone traded at."""
    if not raw:
        return []
    data = lzma.decompress(raw)
    out = []
    for sec, o, c, lo, hi, vol in struct.iter_unpack(">5if", data):
        if vol <= 0:
            continue
        o, c, lo, hi = o / point, c / point, lo / point, hi / point
        if not (lo <= min(o, c) and hi >= max(o, c)):
            continue  # a broken record
        out.append((day_start + sec, o, hi, lo, c))
    return out


RETRY_WAITS = (2, 5, 15, 30, 60)  # seconds; Dukascopy answers 503 when it is asked too fast


def _get_patiently(http: httpx.Client, url: str, waits=RETRY_WAITS) -> httpx.Response:
    """GET, waiting and retrying while the server says it is busy (429 / 5xx) or the connection drops."""
    for wait in (*waits, None):
        try:
            r = http.get(url, headers=UA, timeout=30)
            if r.status_code not in (429, 500, 502, 503, 504) or wait is None:
                return r
        except httpx.TransportError:
            if wait is None:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def dukascopy_day(http: httpx.Client, symbol: str, day: date) -> list[tuple]:
    """Bid and ask minute candles of one UTC day joined on time -> [(t, bo, bh, bl, bc, ao, ah, al, ac)]."""
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
    sides = {}
    for side in ("BID", "ASK"):
        url = DUKAS_URL.format(sym=symbol, y=day.year, m=day.month - 1, d=day.day, side=side)  # month is 0-based
        r = _get_patiently(http, url)
        if r.status_code == 404:
            return []
        r.raise_for_status()
        sides[side] = {row[0]: row[1:] for row in parse_candles(r.content, start, POINT[symbol])}
    bid, ask = sides["BID"], sides["ASK"]
    rows = []
    for t in sorted(set(bid) & set(ask)):
        b, a = bid[t], ask[t]
        if a[3] < b[3]:  # crossed close: a bad print
            continue
        rows.append((t, *b, *a))
    return rows


def save_bars(symbol: str, source: str, rows: list[tuple]) -> int:
    if not rows:
        return 0
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.executemany(
            """insert into gold_bars_1m (symbol, source, t, bo, bh, bl, bc, ao, ah, al, ac)
               values (%s, %s, to_timestamp(%s), %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (symbol, source, t) do update set bo = excluded.bo, bh = excluded.bh, bl = excluded.bl,
                    bc = excluded.bc, ao = excluded.ao, ah = excluded.ah, al = excluded.al, ac = excluded.ac""",
            [(symbol, source, *r) for r in rows])
    return len(rows)


def stored_days(symbol: str, source: str = "dukascopy") -> set[date]:
    with get_pool().connection() as conn:
        rows = conn.execute("select distinct (t at time zone 'UTC')::date as d from gold_bars_1m where symbol = %s and source = %s",
                            (symbol, source)).fetchall()
    return {r["d"] for r in rows}


def backfill(http: httpx.Client, days: int = 1100, symbols=("XAUUSD", "EURUSD"), pause: float = 0.5,
             give_up_after: int = 8, start: date | None = None, end: date | None = None) -> dict:
    """Download the missing weekdays of the last `days` days (yesterday back), or of [start, end) when given (the older
    years for the holdout test, app/gold/holdout.py), slowly, retrying when Dukascopy is busy. Safe to re-run: it skips
    stored days, so a second run fills whatever the first could not get. After `give_up_after` failed days in a row it
    stops that symbol (the server is throttling us) and says so."""
    today = datetime.now(timezone.utc).date()
    first = start or today - timedelta(days=days)
    stop = min(end or today, today)
    out = {}
    for sym in symbols:
        have = stored_days(sym)
        n_days = n_rows = failed = streak = 0
        stopped = False
        for k in range((stop - first).days):
            d = first + timedelta(days=k)
            if d in have or d.weekday() == 5:  # Saturday: closed all day
                continue
            try:
                rows = dukascopy_day(http, sym, d)
            except httpx.HTTPError as exc:
                log.warning("dukascopy %s %s: %r", sym, d, exc)
                failed += 1
                streak += 1
                if streak >= give_up_after:
                    stopped = True
                    break
                continue
            streak = 0
            n_rows += save_bars(sym, "dukascopy", rows)
            n_days += 1
            time.sleep(pause)
        out[sym] = {"days": n_days, "bars": n_rows, "failed": failed, "stored_days": len(have) + n_days}
        if stopped:
            out[sym]["note"] = "stopped: Dukascopy kept refusing; run gold-backfill again later to fill the rest"
    return out


def load_bars(symbol: str, start: datetime, end: datetime, source: str = "dukascopy") -> Bars:
    with get_pool().connection() as conn:
        rows = conn.execute(
            """select t, bo, bh, bl, bc, ao, ah, al, ac from gold_bars_1m
               where symbol = %s and source = %s and t >= %s and t < %s order by t""", (symbol, source, start, end)).fetchall()
    return Bars.from_rows([tuple(r.values()) for r in rows])


def load_bars_at(symbol: str, start: datetime, end: datetime, ny_minutes: list[int], source: str = "dukascopy") -> Bars:
    """Only the bars that open at the given New York minutes of the day (one bar per day per minute): what a daily rule
    needs from weeks of history, without loading every minute."""
    if not ny_minutes:
        return Bars.from_rows([])
    with get_pool().connection() as conn:
        rows = conn.execute(
            """select t, bo, bh, bl, bc, ao, ah, al, ac from gold_bars_1m
               where symbol = %s and source = %s and t >= %s and t < %s
                 and (extract(hour from t at time zone 'America/New_York') * 60
                      + extract(minute from t at time zone 'America/New_York'))::int = any(%s)
               order by t""", (symbol, source, start, end, list(ny_minutes))).fetchall()
    return Bars.from_rows([tuple(r.values()) for r in rows])


# ----------------------------------------------------------------------------------------------- Gate (live)
@dataclass(frozen=True)
class Quote:
    t: float
    bid: float
    ask: float
    bid_sz: float
    ask_sz: float
    mark: float | None = None
    funding: float | None = None


def gate_quote(http: httpx.Client, contract: str = GATE_CONTRACT) -> Quote:
    """Best bid / ask of the Gate perpetual (public endpoints, no key)."""
    r = http.get(f"{GATE_URL}/order_book", params={"contract": contract, "limit": 5}, headers=UA, timeout=10)
    r.raise_for_status()
    b = r.json()
    bid, ask = b["bids"][0], b["asks"][0]
    mark = funding = None
    try:
        c = http.get(f"{GATE_URL}/contracts/{contract}", headers=UA, timeout=10).json()
        mark, funding = float(c.get("mark_price") or 0) or None, float(c.get("funding_rate") or 0)
    except (httpx.HTTPError, ValueError):
        pass
    return Quote(time.time(), float(bid["p"]), float(ask["p"]), float(bid["s"]), float(ask["s"]), mark, funding)


def gate_contract(http: httpx.Client, contract: str = GATE_CONTRACT) -> dict:
    """Fees and size rules as Gate publishes them (maker_fee_rate, taker_fee_rate, quanto_multiplier, order_size_min)."""
    r = http.get(f"{GATE_URL}/contracts/{contract}", headers=UA, timeout=10)
    r.raise_for_status()
    return r.json()


OANDA_HOSTS = {True: "https://api-fxpractice.oanda.com", False: "https://api-fxtrade.oanda.com"}


def oanda_quote(http: httpx.Client, token: str, account: str, practice: bool = True, instrument: str = "XAU_USD") -> Quote | None:
    """A broker's best bid / ask for spot gold (OANDA v20 pricing, read-only). None when not configured, not tradeable
    (market closed) or unreachable: the caller then falls back to Gate's quote. The token never leaves this call."""
    if not token or not account:
        return None
    try:
        r = http.get(f"{OANDA_HOSTS[bool(practice)]}/v3/accounts/{account}/pricing", params={"instruments": instrument},
                     headers={"Authorization": f"Bearer {token}", **UA}, timeout=10)
        r.raise_for_status()
        p = (r.json().get("prices") or [None])[0]
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("oanda pricing failed: %s", type(exc).__name__)  # never the URL or headers (they hold the account / token)
        return None
    if not p or not p.get("bids") or not p.get("asks") or p.get("tradeable") is False or p.get("status", "tradeable") != "tradeable":
        return None
    bid, ask = float(p["bids"][0]["price"]), float(p["asks"][0]["price"])
    if bid <= 0 or ask < bid:
        return None
    return Quote(time.time(), bid, ask, float(p["bids"][0].get("liquidity") or 0), float(p["asks"][0].get("liquidity") or 0))


def save_quote(q: Quote) -> None:
    with get_pool().connection() as conn:
        conn.execute("""insert into gold_quotes (t, bid, ask, mark, funding, bid_sz, ask_sz)
                        values (to_timestamp(%s), %s, %s, %s, %s, %s, %s) on conflict (t) do nothing""",
                     (q.t, q.bid, q.ask, q.mark, q.funding, q.bid_sz, q.ask_sz))


def quotes_to_bars(t: np.ndarray, bid: np.ndarray, ask: np.ndarray) -> Bars:
    """Ticks (every few seconds) -> minute bars of bid and ask. A minute is built only from its own ticks."""
    if len(t) == 0:
        return Bars.from_rows([])
    m = (np.asarray(t, dtype=float) // 60 * 60).astype(np.int64)
    rows = []
    starts = np.flatnonzero(np.r_[True, m[1:] != m[:-1]])
    ends = np.r_[starts[1:], len(m)]
    for a, b in zip(starts, ends):
        bb, aa = bid[a:b], ask[a:b]
        rows.append((int(m[a]), bb[0], bb.max(), bb.min(), bb[-1], aa[0], aa.max(), aa.min(), aa[-1]))
    return Bars.from_rows(rows)


def load_quote_bars(since: datetime) -> Bars:
    with get_pool().connection() as conn:
        rows = conn.execute("select extract(epoch from t) as t, bid, ask from gold_quotes where t >= %s order by t", (since,)).fetchall()
    if not rows:
        return Bars.from_rows([])
    return quotes_to_bars(np.array([float(r["t"]) for r in rows]), np.array([r["bid"] for r in rows]), np.array([r["ask"] for r in rows]))


# ----------------------------------------------------------------------------------------------- FRED (daily macro)
COT_LATE = (  # US government shutdowns: these reports came out weeks late (cftc.gov announcements)
    (date(2013, 10, 1), date(2013, 10, 29), date(2013, 11, 9)),
    (date(2018, 12, 24), date(2019, 2, 26), date(2019, 3, 9)),
    (date(2025, 9, 30), date(2025, 12, 16), date(2025, 12, 24)))


def known_at(series: str, d: date) -> date:
    """The first UTC day a value dated `d` may be used: when the public could read it. It leans late on purpose: a day too
    late costs little, a day too early is cheating."""
    if series.startswith("COT_"):
        for a, b, out in COT_LATE:
            if a <= d <= b:
                return out
        return d + timedelta(days=5 if d >= date(2026, 12, 14) else 7)   # out 2-3 days later; more with a holiday
    if series.startswith("RES_"):
        return (d.replace(day=1) + timedelta(days=32)).replace(day=1) + timedelta(days=75)  # two months in arrears
    if series == "DTWEXBGS":                      # the Fed's H.10: every Monday for the week before (Tuesday after a holiday)
        return d + timedelta(days=7 - d.weekday() + 2)
    n = d + timedelta(days=1)                     # H.15 and the volatility indexes: the next business day, in the evening
    while n.weekday() >= 5:
        n += timedelta(days=1)
    return n + timedelta(days=1)


def fred_series(http: httpx.Client, series: str) -> list[tuple[date, float]]:
    r = http.get(FRED_CSV.format(series=series), headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for row in csv.reader(io.StringIO(r.text)):
        if len(row) < 2 or not row[0][:1].isdigit():
            continue
        try:
            out.append((date.fromisoformat(row[0]), float(row[1])))
        except ValueError:
            continue  # "." = no value that day
    return out


def sync_macro(http: httpx.Client) -> dict:
    out = {}
    for s in MACRO_SERIES:
        try:
            rows = fred_series(http, s)
        except httpx.HTTPError as exc:
            log.warning("FRED %s: %r", s, exc)
            continue
        with get_pool().connection() as conn, conn.cursor() as cur:
            cur.executemany("""insert into gold_macro (series, d, value) values (%s, %s, %s)
                               on conflict (series, d) do update set value = excluded.value""", [(s, d, v) for d, v in rows])
        out[s] = len(rows)
    return out


def load_macro() -> dict[str, list[tuple[date, float]]]:
    with get_pool().connection() as conn:
        rows = conn.execute("select series, d, value from gold_macro order by series, d").fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["series"], []).append((r["d"], r["value"]))
    return out
