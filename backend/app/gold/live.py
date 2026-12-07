"""The gold shadow book: every active rule traded on Gate's real XAU_USDT quotes. PAPER ONLY, no order is ever sent.

    python -m app.cli gold-live          (its own container; --once for one tick)

Every GOLD_TICK_SECONDS: the Gate best bid / ask is stored (gold_quotes). It is both the price a fill gets and the raw
material for the minute bars the rules read, so the live book sees exactly what a trader on Gate would have seen.
Every new minute: the rules (the latest study's active list, else the pre-registered ones) look at the minute that just
closed; a signal becomes a pending trade. The trade opens at the first quote GOLD_FILL_DELAY seconds later, at the
ASK to buy / BID to sell plus slippage, and closes on its stop (at the bid/ask, worse by slippage), its target, or its
time limit. Gate's taker fee is charged on both sides, plus funding when a funding time (00/08/16 UTC) is crossed.
Every few hours: the release calendar is refreshed (FRED + ForexFactory) so the news rules know what is coming.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import get_pool
from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr

log = logging.getLogger(__name__)
VENUE = gr.VENUES["gate"]
LOOKBACK = timedelta(hours=30)  # bars the rules read (the breakout range and the 18:00 ET day open need ~1 day)


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def new_signals(bars: gd.Bars, events, active: list[dict], now: float) -> list[tuple[dict, gr.Signal, int]]:
    """Signals decided at the close of the minute that just ended (only complete minutes are read)."""
    cur = int(now // 60 * 60)
    done = bars.slice(0, int(sum(bars.t < cur)))
    if not len(done) or done.t[-1] != cur - 60:
        return []
    last = len(done) - 1
    out = []
    for a in active:
        try:
            sigs = gr.signals(a["rule"], done, events, a["params"])
        except (KeyError, ValueError, IndexError) as exc:
            log.warning("gold rule %s: %r", a.get("rule"), exc)
            continue
        out += [(a, s, int(done.t[s.i]) + 60) for s in sigs if s.i == last]
    return out


def add_pending(a: dict, s: gr.Signal, decided_at: int, qty: float) -> bool:
    params = dict(a["params"], stop_d=s.stop, target_d=s.target, news=s.news, why=a.get("why"))
    label = a["rule"] if a.get("why") == "pre-registered" else f"{a['rule']}/wf"
    with get_pool().connection() as conn:
        r = conn.execute("""insert into gold_trades (rule, params, side, signal_at, close_by, qty_oz)
                            values (%s, %s, %s, to_timestamp(%s), to_timestamp(%s), %s)
                            on conflict (rule, signal_at) do nothing returning id""",
                         (label, Jsonb(params), s.side, decided_at, decided_at + s.hold * 60, qty)).fetchone()
    return r is not None


def step_trades(q: gd.Quote, delay_s: int, qty: float) -> list[dict]:
    """Fill pending trades whose delay has passed and close open trades whose stop, target or time is reached."""
    events = []
    with get_pool().connection() as conn:
        rows = conn.execute("select * from gold_trades where status in ('pending', 'open') order by id").fetchall()
        for t in rows:
            p, side = t["params"], t["side"]
            slip = VENUE.news_slip if p.get("news") else VENUE.slip
            if t["status"] == "pending":
                if q.t >= t["close_by"].timestamp():
                    conn.execute("update gold_trades set status = 'missed', exit_reason = 'missed' where id = %s", (t["id"],))
                    continue
                if q.t < t["signal_at"].timestamp() + delay_s:
                    continue
                entry = q.ask + slip if side > 0 else q.bid - slip
                stop = entry - side * p["stop_d"]
                target = entry + side * p["target_d"] if p.get("target_d") else None
                conn.execute("""update gold_trades set status = 'open', opened_at = to_timestamp(%s), entry = %s, stop = %s, target = %s
                                where id = %s""", (q.t, entry, stop, target, t["id"]))
                events.append({"id": t["id"], "rule": t["rule"], "event": "open", "side": side, "price": round(entry, 2)})
                continue
            px = q.bid if side > 0 else q.ask
            reason = None
            if (side > 0 and q.bid <= t["stop"]) or (side < 0 and q.ask >= t["stop"]):
                reason, exit_px = "stop", px - side * VENUE.slip
            elif t["target"] is not None and ((side > 0 and q.bid >= t["target"]) or (side < 0 and q.ask <= t["target"])):
                reason, exit_px = "target", t["target"]
            elif q.t >= t["close_by"].timestamp():
                reason, exit_px = "time", px - side * VENUE.slip
            if not reason:
                continue
            fees = (VENUE.fee_rate * (t["entry"] + exit_px)
                    + VENUE.funding_8h * t["entry"] * gr._funding_crossings(int(t["opened_at"].timestamp()), int(q.t))) * t["qty_oz"]
            pnl = side * (exit_px - t["entry"]) * t["qty_oz"] - fees
            conn.execute("""update gold_trades set status = 'closed', closed_at = to_timestamp(%s), exit = %s, exit_reason = %s,
                            fees = %s, pnl = %s where id = %s""", (q.t, exit_px, reason, fees, pnl, t["id"]))
            events.append({"id": t["id"], "rule": t["rule"], "event": reason, "side": side, "price": round(exit_px, 2), "pnl": round(pnl, 2)})
    return events


class Live:
    def __init__(self, s: Settings, http: httpx.Client):
        self.s, self.http = s, http
        self.last_minute = 0
        self.active: list[dict] = []
        self.active_at = 0.0
        self.calendar_at = 0.0
        self.bot = None
        if s.gold_alerts:
            from app import assistant
            self.bot = assistant.from_settings(s, http)

    def tick(self, now: float | None = None) -> dict:
        q = gd.gate_quote(self.http)
        if now is not None:
            q = gd.Quote(now, q.bid, q.ask, q.bid_sz, q.ask_sz, q.mark, q.funding)
        if q.ask < q.bid or q.bid <= 0:
            return {"skipped": "crossed or empty book"}
        gd.save_quote(q)
        out = {"bid": q.bid, "ask": q.ask, "spread": round(q.ask - q.bid, 3)}
        minute = int(q.t // 60)
        if minute != self.last_minute:
            self.last_minute = minute
            out["signals"] = self.on_minute(q.t)
        ev = step_trades(q, self.s.gold_fill_delay, self.s.gold_qty_oz)
        if ev:
            out["trades"] = ev
            self.alert(ev)
        return out

    def on_minute(self, now: float) -> int:
        if now - self.calendar_at > 6 * 3600:
            self.calendar_at = now
            try:
                cal.sync(self.http, self.s.fred_api_key, since=_utc(now).date() - timedelta(days=40))
            except Exception:  # noqa: BLE001  (the calendar must never stop the loop)
                log.exception("gold calendar sync failed")
        if now - self.active_at > 3600:
            self.active_at = now
            self.active = research.latest_active()
        bars = gd.load_quote_bars(_utc(now) - LOOKBACK)
        events = np.array([int(e["at"].timestamp()) for e in cal.load(_utc(now) - LOOKBACK, _utc(now) + timedelta(days=1))], dtype=np.int64)
        n = 0
        for a, s, decided in new_signals(bars, events, self.active, now):
            n += add_pending(a, s, decided, self.s.gold_qty_oz)
        return n

    def alert(self, events: list[dict]) -> None:
        if not self.bot:
            return
        for e in events:
            side = "LONG" if e["side"] > 0 else "SHORT"
            if e["event"] == "open":
                self.bot.notify(f"[PAPER] gold {e['rule']}: {side} at {e['price']} (Gate XAU_USDT, shadow only)")
            else:
                self.bot.notify(f"[PAPER] gold {e['rule']}: closed {side} on {e['event']} at {e['price']}, {e['pnl']:+.2f} USD")


def run_forever(s: Settings | None = None) -> None:
    s = s or get_settings()
    with httpx.Client(timeout=15) as http:
        live = Live(s, http)
        log.info("gold shadow loop: Gate %s every %ss (PAPER ONLY)", gd.GATE_CONTRACT, s.gold_tick_seconds)
        while True:
            t0 = time.time()
            try:
                live.tick()
            except Exception:  # noqa: BLE001
                log.exception("gold tick failed")
            time.sleep(max(1.0, s.gold_tick_seconds - (time.time() - t0)))


def report(days: float = 30) -> dict:
    with get_pool().connection() as conn:
        rows = conn.execute("""select rule, params->>'why' as why, count(*) filter (where status = 'closed') as n,
                                      count(*) filter (where status = 'closed' and pnl > 0) as wins,
                                      count(*) filter (where status = 'missed') as missed,
                                      count(*) filter (where status = 'open') as open,
                                      coalesce(sum(pnl), 0) as pnl, coalesce(sum(fees), 0) as fees
                               from gold_trades where signal_at > now() - make_interval(secs => %s)
                               group by 1, 2 order by 1, 2""", (days * 86400,)).fetchall()
    return {"days": days, "rules": [dict(r) for r in rows]}


def report_text(r: dict) -> str:
    lines = [f"Gold shadow book (PAPER, Gate quotes), last {r['days']:g} days", f"{'rule':<16}{'why':<16}{'n':>4}{'won':>5}{'open':>5}{'missed':>7}{'fees':>8}{'net USD':>9}"]
    for x in r["rules"]:
        lines.append(f"{x['rule']:<16}{(x['why'] or ''):<16}{x['n']:>4}{x['wins']:>5}{x['open']:>5}{x['missed']:>7}{x['fees']:>8.2f}{x['pnl']:>9.2f}")
    if not r["rules"]:
        lines.append("no trades yet")
    lines.append("A rule needs >= 30 closed trades here, net positive, matching its backtest, before real money is discussed.")
    return "\n".join(lines)
