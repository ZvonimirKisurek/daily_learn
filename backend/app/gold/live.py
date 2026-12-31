"""The gold shadow book: every active rule traded on Gate's real XAU_USDT quotes. PAPER ONLY, no order is ever sent.

    python -m app.cli gold-live          (its own container; --once for one tick)

Every GOLD_TICK_SECONDS: the Gate best bid / ask is stored (gold_quotes). It is both the price a fill gets and the raw
material for the minute bars the rules read, so the live book sees exactly what a trader on Gate would have seen.
Every new minute: the rules (the latest study's active list, else the pre-registered ones) look at the minute that just
closed; a signal becomes one pending trade per shadow agent (app/gold/agents.py). Each agent's trade opens at the
first quote after its own delay, at the ASK to buy / BID to sell plus its slippage, and closes on its stop (at the
bid/ask, worse by its slippage), its target, its time limit, or when spot gold closes (daily break 17:00 ET, weekend):
the history the rules were tested on has no such minutes, so the live book does not trade them either. Each agent's
fee is charged on both sides, plus funding when a funding time (00/08/16 UTC) is crossed. The "lowcost" agent trades a
broker's own XAU/USD quotes when OANDA_API_TOKEN / OANDA_ACCOUNT_ID are set (a free practice account; prices only),
else Gate's widened by a modelled broker spread. A rule with a break-even level moves its stop to the entry once the
trade is that far in profit. Telegram pings (GOLD_ALERTS) follow the realistic agent only. Every few hours: the release calendar is refreshed (FRED + ForexFactory).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import numpy as np
from psycopg.errors import CheckViolation
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import get_pool
from app.gold import agents as ag
from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr

log = logging.getLogger(__name__)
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


def live_rules(active: list[dict], keep: str) -> list[dict]:
    """Only the rules named in GOLD_LIVE_RULES (all of them when it is empty)."""
    names = {x.strip() for x in (keep or "").split(",") if x.strip()}
    return [a for a in active if not names or a["rule"] in names]


def add_pending(a: dict, s: gr.Signal, decided_at: int, qty: float) -> int:
    """One pending trade per agent; a rule trades a given minute once. Returns how many agents took it."""
    params = dict(a["params"], stop_d=s.stop, target_d=s.target, news=s.news, why=a.get("why"), overnight=s.overnight, be_d=s.be)
    why = a.get("why") or ""
    label = a["rule"] if why == "pre-registered" else f"{a['rule']}/wf" + ("-cfd" if why.endswith("(cfd)") else "")
    close_by = s.until if s.until else decided_at + s.hold * 60
    n = 0
    with get_pool().connection() as conn:
        for agent in ag.AGENTS:
            try:
                with conn.transaction():
                    r = conn.execute("""insert into gold_trades (agent, rule, params, side, signal_at, close_by, qty_oz)
                                        values (%s, %s, %s, %s, to_timestamp(%s), to_timestamp(%s), %s)
                                        on conflict (agent, rule, signal_at) do nothing returning id""",
                                     (agent.name, label, Jsonb(params), s.side, decided_at, close_by, qty)).fetchone()
            except CheckViolation:  # an agent added in code before its migration (28 for "lowcost") was applied
                log.warning("gold agent %s is not allowed in gold_trades yet: apply the latest migration", agent.name)
                continue
            n += r is not None
    return n


BROKER_FRESH_S = 30  # a broker quote older than this is not used


def agent_quote(agent: ag.Agent, q: gd.Quote, broker_q: gd.Quote | None) -> tuple[float, float, str]:
    """The bid / ask this agent trades at: the broker's own quote for a broker agent when there is a fresh one, else
    Gate's, widened by the agent's modelled broker spread."""
    if agent.broker and broker_q is not None and abs(broker_q.t - q.t) <= BROKER_FRESH_S:
        return broker_q.bid, broker_q.ask, "broker"
    return q.bid - agent.spread_add, q.ask + agent.spread_add, "gate"


def step_trades(q: gd.Quote, broker_q: gd.Quote | None = None) -> list[dict]:
    """Fill pending trades whose agent's delay has passed; close open trades on stop, target, time or market close.
    A rule with a break-even level (params be_d) has its stop moved to the entry once the trade is that far in profit
    (from the next quote on, as in the replay)."""
    events = []
    is_open = bool(gr.spot_open(np.array([int(q.t)]))[0])
    with get_pool().connection() as conn:
        rows = conn.execute("select * from gold_trades where status in ('pending', 'open') order by id").fetchall()
        for t in rows:
            p, side = t["params"], t["side"]
            agent = ag.BY_NAME.get(t["agent"], ag.BY_NAME["realistic"])
            bid, ask, src = agent_quote(agent, q, broker_q)
            base = {"id": t["id"], "agent": agent.name, "rule": t["rule"], "side": side}
            if t["status"] == "pending":
                if q.t >= t["close_by"].timestamp() or not is_open:
                    conn.execute("update gold_trades set status = 'missed', exit_reason = 'missed' where id = %s", (t["id"],))
                    continue
                if q.t < t["signal_at"].timestamp() + agent.delay_s:
                    continue
                slip = agent.news_slip if p.get("news") else agent.slip
                entry = ask + slip if side > 0 else bid - slip
                stop = entry - side * p["stop_d"]
                target = entry + side * p["target_d"] if p.get("target_d") else None
                conn.execute("""update gold_trades set status = 'open', opened_at = to_timestamp(%s), entry = %s, stop = %s, target = %s,
                                params = params || %s where id = %s""", (q.t, entry, stop, target, Jsonb({"px": src}), t["id"]))
                events.append({**base, "event": "open", "price": round(entry, 2), "stop": round(stop, 2),
                               "close_by": t["close_by"]})
                continue
            px = bid if side > 0 else ask
            reason = None
            overnight = bool(p.get("overnight"))
            if overnight and not is_open and q.t < t["close_by"].timestamp():
                continue  # a multi-day trade waits through the break and the weekend: Gate's weekend quotes have no market behind them
            if (side > 0 and bid <= t["stop"]) or (side < 0 and ask >= t["stop"]):
                reason, exit_px = "stop", px - side * agent.slip
            elif t["target"] is not None and ((side > 0 and bid >= t["target"]) or (side < 0 and ask <= t["target"])):
                reason, exit_px = "target", t["target"]
            elif q.t >= t["close_by"].timestamp():
                reason, exit_px = "time", px - side * agent.slip
            elif not is_open and not overnight:
                reason, exit_px = "market close", px - side * agent.slip
            if not reason:
                be = p.get("be_d")
                if be and side * (t["stop"] - t["entry"]) < 0 and side * (px - t["entry"]) >= be:
                    conn.execute("update gold_trades set stop = entry where id = %s", (t["id"],))
                    events.append({**base, "event": "break-even", "price": round(px, 2), "stop": round(t["entry"], 2)})
                continue
            fees = agent.costs(t["entry"], exit_px, int(t["opened_at"].timestamp()), int(q.t)) * t["qty_oz"]
            pnl = side * (exit_px - t["entry"]) * t["qty_oz"] - fees
            conn.execute("""update gold_trades set status = 'closed', closed_at = to_timestamp(%s), exit = %s, exit_reason = %s,
                            fees = %s, pnl = %s where id = %s""", (q.t, exit_px, reason, fees, pnl, t["id"]))
            events.append({**base, "event": reason, "entry": round(t["entry"], 2), "price": round(exit_px, 2), "pnl": round(pnl, 2)})
    return events


def _keep(b: gd.Bars, mask: np.ndarray) -> gd.Bars:
    return gd.Bars(*(getattr(b, f)[mask] for f in gd.FIELDS))


class Live:
    def __init__(self, s: Settings, http: httpx.Client):
        self.s, self.http = s, http
        self.last_minute = 0
        self.active: list[dict] = []
        self.active_at = 0.0
        self.calendar_at = 0.0
        self.history: gd.Bars | None = None
        self.history_at = 0.0
        self.broker_retry_at = 0.0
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
        bq = self.broker_quote(q.t)
        if bq is not None:
            out["broker"] = {"bid": bq.bid, "ask": bq.ask, "spread": round(bq.ask - bq.bid, 3)}
        ev = step_trades(q, bq)
        if ev:
            out["trades"] = ev
            self.alert(ev)
        return out

    def broker_quote(self, now: float) -> gd.Quote | None:
        """The broker's XAU/USD quote for the lowcost agent, when OANDA is configured. After a failure (or while the
        market is closed) it is asked again a minute later, not every tick."""
        if not self.s.oanda_api_token or not self.s.oanda_account_id or now < self.broker_retry_at:
            return None
        bq = gd.oanda_quote(self.http, self.s.oanda_api_token, self.s.oanda_account_id, self.s.oanda_practice)
        if bq is None:
            self.broker_retry_at = now + 60
            return None
        return gd.Quote(now, bq.bid, bq.ask, bq.bid_sz, bq.ask_sz)

    def on_minute(self, now: float) -> int:
        if now - self.calendar_at > 6 * 3600:
            self.calendar_at = now
            try:
                cal.sync(self.http, self.s.fred_api_key, since=_utc(now).date() - timedelta(days=40))
            except Exception:  # noqa: BLE001  (the calendar must never stop the loop)
                log.exception("gold calendar sync failed")
        if now - self.active_at > 3600:
            self.active_at = now
            self.active = live_rules(research.latest_active(), self.s.gold_live_rules)
        if not gr.spot_open(np.array([int(now)]))[0]:
            return 0  # spot gold is closed (daily break or weekend): Gate still quotes, but no new trades
        bars = gd.load_quote_bars(_utc(now) - LOOKBACK)
        if len(bars):
            bars = _keep(bars, gr.spot_open(bars.t))  # the same minutes the history has
        events = np.array([int(e["at"].timestamp()) for e in cal.load(_utc(now) - LOOKBACK, _utc(now) + timedelta(days=1))], dtype=np.int64)
        intraday = [a for a in self.active if a["rule"] not in gr.DAILY_RULES]
        daily = [a for a in self.active if a["rule"] in gr.DAILY_RULES]
        found = new_signals(bars, events, intraday, now)
        if daily and len(bars):
            found += new_signals(self.with_history(bars, now), events, daily, now)
        n = 0
        for a, s, decided in found:
            n += add_pending(a, s, decided, self.s.gold_qty_oz)
        return n

    def with_history(self, bars: gd.Bars, now: float) -> gd.Bars:
        """The live bars with one bar per past day in front (the stored history's bar at each daily rule's decision
        minute), so a rule that compares today with weeks ago can run on ~30 hours of Gate quotes. Refreshed every 6 h."""
        if now - self.history_at > 6 * 3600 or self.history is None:
            self.history_at = now
            minutes = sorted({a["params"].get("at", 15 * 60 + 55) for a in self.active if a["rule"] in gr.DAILY_RULES})
            self.history = gd.load_bars_at("XAUUSD", _utc(now) - timedelta(days=400), _utc(now), minutes)  # 250 trading days back
        h = self.history
        keep = h.t < bars.t[0]
        return gd.Bars(*(np.r_[getattr(h, f)[keep], getattr(bars, f)] for f in gd.FIELDS))

    def alert(self, events: list[dict]) -> None:
        if not self.bot:
            return
        from app.assistant import get_state
        if get_state("gold_muted") or get_state("paused"):
            return
        for e in events:
            if e["agent"] != ag.PINGS or e["event"] == "break-even":  # fewer messages: only opens and closes
                continue
            try:
                self.bot.notify(alert_text(e, self.s.bitcoin_bet_timezone))
            except Exception:  # noqa: BLE001  (a failed ping must not stop the loop)
                log.exception("gold ping failed")


def alert_text(e: dict, tz: str = "Europe/Berlin") -> str:
    side = "BUY (long)" if e["side"] > 0 else "SELL (short)"
    if e["event"] == "open":
        far = e.get("close_by") and e["close_by"] - datetime.now(timezone.utc) > timedelta(hours=20)   # a trade of days needs the day
        until = e["close_by"].astimezone(ZoneInfo(tz)).strftime("%a %d %b %H:%M" if far else "%H:%M") if e.get("close_by") else "?"
        return (f"[PAPER] Gold {e['rule']}: {side} 1 oz at {e['price']:.2f} on Gate XAU_USDT. Stop {e['stop']:.2f}, "
                f"out by {until} at the latest. Shadow trade only; /gold for the three agents.")
    return (f"[PAPER] Gold {e['rule']}: {side} closed on {e['event']} at {e['price']:.2f} "
            f"(in at {e['entry']:.2f}), {e['pnl']:+.2f} USD after fees.")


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
    return ag.report(days)


def report_text(r: dict) -> str:
    return ag.report_text(r, ag.latest_study())
