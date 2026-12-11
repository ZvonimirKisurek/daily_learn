"""The always-on loop for the 5m / 15m BTC Up/Down markets (run by `python -m app.cli updown-live`, its own container).

Every UPDOWN_TICK_SECONDS:
    BTC spot (Coinbase) + both markets' order books (Polymarket CLOB)
        ──► features ──► champion model ──► P(Up) ──► snapshot row (the live record, and tomorrow's training data)
        ──► the alert rule (>= 90% on a side, edge over price + fee, time left) ──► Telegram ping (PAPER until proven)
Every minute: new 1-minute candles, and the results of windows that just ended (which settles bets you placed).
Every morning: the daily message (app/updown/daily.py).

`backfill` downloads finished windows (result + minute prices) so the model can be trained before the loop has run.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from statistics import median

import httpx
import numpy as np
from psycopg.errors import UndefinedColumn
from psycopg.types.json import Jsonb

from app import polymarket as pm
from app.bitcoin import advisor, bankroll, betting
from app.bitcoin import candles as cdl
from app.config import Settings, get_settings
from app.db import get_pool
from app.updown import features as ft
from app.updown import model as md
from app.updown import verify

log = logging.getLogger(__name__)
ET = "America/New_York"
# Price to beat from the live feed: the 60-second average BEFORE the start (the TWAP-60 stream the market names). Measured:
# $1.21 from the official number, against $24.74 for the price at the start itself.
K_FROM_TWAP = True


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def label(w: dict | pm.UpDown) -> str:
    """'BTC 15m, 8:15-8:30 AM ET'."""
    from zoneinfo import ZoneInfo
    start = w.start if isinstance(w, pm.UpDown) else w["start_at"]
    end = w.end if isinstance(w, pm.UpDown) else w["end_at"]
    minutes = w.minutes if isinstance(w, pm.UpDown) else w["minutes"]
    a, b = start.astimezone(ZoneInfo(ET)), end.astimezone(ZoneInfo(ET))
    return f"BTC {minutes}m, {a:%-I:%M}-{b:%-I:%M %p} ET"


# ----------------------------------------------------------------------------------------------- windows
def upsert_window(w: pm.UpDown, price_to_beat: float | None = None, basis: float | None = None) -> None:
    with get_pool().connection() as conn:
        conn.execute(
            """insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token, fee_rate, fee_exponent, min_order_size,
                                           price_to_beat, final_price, basis, outcome, resolved_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, case when %s::text is null then null else now() end)
               on conflict (slug) do update set price_to_beat = coalesce(excluded.price_to_beat, updown_windows.price_to_beat),
                    final_price = coalesce(excluded.final_price, updown_windows.final_price),
                    basis = coalesce(updown_windows.basis, excluded.basis),
                    outcome = coalesce(updown_windows.outcome, excluded.outcome),
                    resolved_at = coalesce(updown_windows.resolved_at, excluded.resolved_at)""",
            (w.slug, w.minutes, w.start, w.end, w.up_token, w.down_token, w.fee_rate, w.fee_exponent, w.min_order_size,
             price_to_beat or w.price_to_beat, w.final_price, basis, w.outcome, w.outcome))


def coinbase_at(series: cdl.Series, ts: float) -> float | None:
    """Coinbase BTC at exactly `ts` (a minute boundary): the close of the minute that ends there."""
    i = series.last_closed(ts)
    return float(series.close[i]) if i >= 0 and series.t[i] == int(ts) - 60 else None


def basis_for(series: cdl.Series, start: float, price_to_beat: float | None) -> float | None:
    """Chainlink minus Coinbase at the window start. Adding it to the live Coinbase price estimates the Chainlink price
    the market settles on; without it a $30 gap between exchanges would decide 5-minute windows for the wrong reason."""
    c = coinbase_at(series, start)
    return round(price_to_beat - c, 2) if price_to_beat and c else None


# ----------------------------------------------------------------------------------------------- backfill
def backfill(settings: Settings | None = None, *, hours: float = 24, http: httpx.Client | None = None, pause: float = 0.12) -> dict:
    """Download finished windows of the last `hours`: each window's result and its minute-by-minute Up price."""
    s = settings or get_settings()
    own = http is None
    http = http or pm.client(s)
    try:
        end = pm.window_start(time.time(), 15)
        start = end - int(hours * 3600)
        cdl.sync(http, start - 1441 * 60, end)
        series = cdl.load(_utc(start - 1441 * 60), _utc(end))
        with get_pool().connection() as conn:
            have = {r["slug"] for r in conn.execute("select slug from updown_windows where outcome is not null and start_at >= %s", (_utc(start),))}
        slugs = [pm.updown_slug(m, t) for m in pm.DURATIONS for t in range(pm.window_start(start, m), end, m * 60)]
        todo = [x for x in slugs if x not in have]
        stats = {"windows_seen": 0, "windows_saved": 0, "rows": 0, "skipped_unresolved": 0}
        for i in range(0, len(todo), 20):
            for ev in pm.get_events(http, todo[i:i + 20]):
                stats["windows_seen"] += 1
                try:
                    w = pm.parse_updown(ev)
                except (ValueError, KeyError, IndexError) as exc:
                    log.warning("skipping %s: %r", ev.get("slug"), exc)
                    continue
                if w.outcome is None:
                    stats["skipped_unresolved"] += 1
                    continue
                if w.price_to_beat is None:
                    stats["skipped_unresolved"] += 1
                    continue
                basis = basis_for(series, w.start.timestamp(), w.price_to_beat)
                upsert_window(w, basis=basis)
                hist = pm.price_history(http, w.up_token, int(w.start.timestamp()), int(w.end.timestamp()))
                rows = []
                for t, p in hist:
                    btc = series.close_at(t)
                    if btc and basis is not None and w.start.timestamp() <= t < w.end.timestamp() and 0 <= p <= 1:
                        rows.append((w.slug, _utc(t), round(btc + basis, 2), p))  # Coinbase + gap ~ Chainlink
                with get_pool().connection() as conn, conn.cursor() as cur:
                    cur.executemany("""insert into updown_snapshots (slug, at, btc, up_price, source) values (%s,%s,%s,%s,'backfill')
                                       on conflict (slug, at) do nothing""", rows)
                stats["windows_saved"] += 1
                stats["rows"] += len(rows)
                time.sleep(pause)
        log.info("updown backfill (%sh): %s", hours, stats)
        return stats
    finally:
        if own:
            http.close()


# ----------------------------------------------------------------------------------------------- the live loop
class Live:
    def __init__(self, settings: Settings, http: httpx.Client, notify=None, say=None, feed=None) -> None:
        self.s, self.http = settings, http
        self.feed = feed      # app.bitcoin.chainlink.Feed: the live Chainlink price (None = Coinbase + basis only)
        self.notify = notify  # callable(text, signal_payload): a signal ping (the assistant remembers it for "in")
        self.say = say        # callable(text): any other message (results of windows you bet on)
        self.windows: dict[str, dict] = {}
        self.series: cdl.Series | None = None
        self.regime: ft.Regime | None = None
        self.champ: dict | None = None
        self._t_candles = self._t_model = self._t_resolve = self._t_regime = 0.0
        self._agent_seen: set = set()  # (agent, slug, side) already signalled: spares the database a write per tick
        self._db_basis: list[float] = []
        self._t_db_basis = self._t_warn_feed = self._t_warn_price = 0.0
        # the edge study (app/updown/edge.py): perp quotes, each window's recent ticks, the newest edge model
        from app.updown import venues
        self.perp = venues.Perp()
        self._perp_now: dict = {}
        self.ticks: dict[str, list[dict]] = {}
        self.edge: dict | None = None
        self._t_edge = 0.0
        self._micro_col = True  # False once we know migration 22 (snapshots.micro) is not applied yet

    # -- slow-changing inputs
    def refresh(self, now: float) -> None:
        if now - self._t_candles >= 60:
            latest = cdl.latest_time()
            since = max(latest.timestamp() - 120, now - 2 * 86400) if latest else now - 2 * 86400
            cdl.sync(self.http, int(since), int(now))
            self.series = cdl.load(_utc(now - 1441 * 60 - 120), _utc(now + 60))
            self._t_candles = now
        if now - self._t_model >= 300:
            ch = md.champion()
            if ch is not None and not md.usable(ch):
                log.warning("updown: champion %s was trained on other features; no predictions until the next training", ch["version"])
                ch = None
            self.champ = ch
            self._t_model = now
        if now - self._t_edge >= 300:
            self._t_edge = now
            try:
                from app.updown import edge
                e = edge.latest()
                self.edge = e if e is not None and edge.usable(e["params"]) else None
            except Exception:  # noqa: BLE001 - the edge model is optional
                log.exception("updown: could not load the edge model")
                self.edge = None
        if now - self._t_regime >= 3600:
            self.regime = md.load_regime()
            self._t_regime = now

    def window(self, minutes: int, now: float) -> dict | None:
        start = pm.window_start(now, minutes)
        slug = pm.updown_slug(minutes, start)
        w = self.windows.get(slug)
        if w is None:
            u = pm.get_updown(self.http, minutes, start)
            if u is None:
                return None
            upsert_window(u, None)
            w = {"slug": slug, "minutes": minutes, "start": start, "end": u.end.timestamp(), "u": u, "k": None, "k_source": None,
                 "basis": None, "tried": 0.0}
            self.windows = {k: v for k, v in self.windows.items() if v["end"] > now - 3600} | {slug: w}
            self._agent_seen = {k for k in self._agent_seen if k[1] in self.windows}
        if w["k_source"] != "official" and now - w["tried"] >= 15 and self.series is not None:
            # Official numbers first (the previous window's final price; Polymarket can take minutes to publish it),
            # then the live Chainlink feed's reading of the window start (what the market's page shows as "Price To
            # Beat"), then Coinbase at the start corrected by the recent Chainlink-Coinbase gap. An estimate is replaced
            # by the official number as soon as it appears. Without the last fallback a dead feed meant no price to
            # beat for minutes, so no prediction and no signal for most of every 5-minute window (2026-11-30).
            w["tried"] = now
            prev = pm.get_updown(self.http, minutes, start - minutes * 60)
            official = w["u"].price_to_beat or (prev.final_price if prev and prev.final_price else None)
            if official:
                k, source, basis = official, "official", basis_for(self.series, start, official)
            elif w["k"] is None and (k := self.feed_price_to_beat(start)):
                source, basis = "chainlink", basis_for(self.series, start, k)
            elif w["k"] is None and (c := coinbase_at(self.series, start)) is not None and (b := self.recent_basis(now)) is not None:
                k, source, basis = c + b, "coinbase+basis", b
            else:
                k = None
            if k:
                w["k"], w["k_source"], w["basis"] = round(k, 2), source, basis if basis is not None else w["basis"]
                with get_pool().connection() as conn:
                    conn.execute("update updown_windows set price_to_beat = %s, basis = coalesce(%s, basis) where slug = %s",
                                 (k, w["basis"] if source != "coinbase+basis" else None, slug))
        if w["k"] is not None and w["basis"] is None and self.series is not None:
            w["basis"] = basis_for(self.series, start, w["k"])  # the start candle can arrive a minute late
        return w

    def recent_basis(self, now: float) -> float | None:
        """The Chainlink-Coinbase gap measured in the last windows (median of up to 5). It moves slowly, so it is a fair
        stand-in for a window whose own gap is not measured yet."""
        vals = [w["basis"] for w in sorted(self.windows.values(), key=lambda w: -w["start"])
                if w["basis"] is not None and w["k_source"] != "coinbase+basis"][:5]
        if not vals:
            if now - self._t_db_basis >= 60 and self.series is not None:
                self._t_db_basis = now
                with get_pool().connection() as conn:   # finished windows carry the official start price
                    rows = conn.execute("""select extract(epoch from start_at) as s, price_to_beat, basis from updown_windows
                                           where outcome is not null and price_to_beat is not null and start_at > %s
                                           order by start_at desc limit 10""", (_utc(now - 6 * 3600),)).fetchall()
                gaps = [float(r["basis"]) if r["basis"] is not None else basis_for(self.series, float(r["s"]), float(r["price_to_beat"]))
                        for r in rows]
                self._db_basis = [g for g in gaps if g is not None][:5]
            vals = self._db_basis
        return round(float(median(vals)), 2) if vals else None

    def feed_price_to_beat(self, start: float) -> float | None:
        if not self.feed:
            return None
        return self.feed.twap(start, 60) if K_FROM_TWAP else self.feed.at(start)

    def tick(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        self.refresh(now)
        live = self.feed.latest(now) if self.feed else None
        spot = live if live is not None else cdl.spot(self.http)
        out = []
        self._perp_now = self.perp.quote(self.http, now) if self.http is not None and self.s.updown_perp_feed else {}
        if self.feed and live is None and now - self._t_warn_feed >= 300:
            self._t_warn_feed = now
            log.warning("updown: the Chainlink feed has no fresh price (connected=%s); using Coinbase + the measured gap", self.feed.connected)
        for minutes in pm.DURATIONS:
            try:
                w = self.window(minutes, now)
                if w:
                    # Chainlink when the feed is live; otherwise Coinbase corrected by this window's measured gap (or the
                    # recent gap, until this window's own is known)
                    basis = w["basis"] if w["basis"] is not None else self.recent_basis(now) if w["k"] is not None else None
                    price = spot if live is not None else (spot + basis if basis is not None else None)
                    if price is None and now - self._t_warn_price >= 300:
                        self._t_warn_price = now
                        log.warning("updown %sm: no price to beat or no BTC price on its basis yet (k=%s): no prediction", minutes, w["k"])
                    out.append(self.observe(w, price, now, "chainlink" if live is not None else "coinbase+basis"))
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                log.warning("updown %sm tick failed: %r", minutes, exc)
        if now - self._t_resolve >= 60:
            self.resolve_due(now)
            self._t_resolve = now
        return out

    def observe(self, w: dict, price: float | None, now: float, price_source: str = "chainlink") -> dict:
        """`price`: BTC on the settlement basis (Chainlink, or Coinbase + basis); None until the price to beat is known."""
        u: pm.UpDown = w["u"]
        ub, db = pm.get_book_depth(self.http, u.up_token), pm.get_book_depth(self.http, u.down_token)
        up_bid, up_ask, down_bid, down_ask = ub["bid"], ub["ask"], db["bid"], db["ask"]
        micro = {"up_bid": up_bid, "down_bid": down_bid, "up_bid_sz": ub["bid_sz"], "up_ask_sz": ub["ask_sz"],
                 "down_bid_sz": db["bid_sz"], "down_ask_sz": db["ask_sz"], **self._perp_now}
        up_price = (up_bid + up_ask) / 2 if up_bid is not None and up_ask is not None else (u.up_price or 0.5)
        snap = {"slug": w["slug"], "minutes": w["minutes"], "btc": price and round(price, 2), "price_source": price_source,
                "price_to_beat": w["k"], "k_source": w["k_source"], "up_price": round(up_price, 4), "up_ask": up_ask, "down_ask": down_ask,
                "secs_left": round(w["end"] - now), "p_model": None, "signal": None}
        if price is None:
            return snap  # nothing comparable to the price to beat yet: no snapshot, no prediction
        snap["btc_index"] = snap["btc"]
        if self.champ and w["k"] and self.series is not None and self.regime is not None:
            x, _ = ft.build(at=now, start=w["start"], end=w["end"], minutes=w["minutes"], price=price, price_to_beat=w["k"],
                            p_market=up_price, candles=self.series, regime=self.regime)
            snap["p_model"] = round(float(md.predict(self.champ["params"], x)[0]), 4)
        snap["p_edge"] = self.edge_tick(w, price, now, up_price, up_ask, down_ask, micro)
        if snap["p_edge"] is not None:
            micro["p_edge"] = snap["p_edge"]
        self.save_snapshot(w["slug"], now, snap["btc"], up_price, up_ask, down_ask, snap["p_model"], micro)
        if not self.s.updown_enabled:
            return snap  # switched off (no edge): record the market only; no agents, no shadow trades, no signal pings
        up_cost = md.side_cost(up_ask, u.fee_rate, u.fee_exponent)
        down_cost = md.side_cost(down_ask, u.fee_rate, u.fee_exponent)
        try:
            from app.updown import agents
            snap["agents"] = agents.on_tick(self.s, slug=w["slug"], minutes=w["minutes"], secs_left=w["end"] - now, p_up=snap["p_model"],
                                            up_cost=up_cost, down_cost=down_cost, now=now,
                                            model_version=self.champ["version"] if self.champ else None, seen=self._agent_seen)
        except Exception:  # noqa: BLE001 - migration 20 not applied yet; the agents must never stop the loop
            log.exception("shadow agents failed")
        if snap["p_edge"] is not None and edge_may_trade(self.edge):
            try:
                from app.updown import agents
                snap["agents"] = (snap.get("agents") or []) + agents.on_tick(
                    self.s, slug=w["slug"], minutes=w["minutes"], secs_left=w["end"] - now, p_up=snap["p_edge"], up_cost=up_cost,
                    down_cost=down_cost, now=now, model_version=self.edge["version"], seen=self._agent_seen, profiles=(agents.EDGE,))
            except Exception:  # noqa: BLE001 - migration 22 not applied yet (agent 'edge' not allowed); never stop the loop
                log.exception("edge shadow agent failed")
        if snap["p_model"] is not None:
            sig = md.signal(snap["p_model"], up_cost, down_cost, w["end"] - now, self.s)
            if sig:
                snap["signal"] = self.fire(w, snap, sig, up_cost, down_cost)
        return snap

    def edge_tick(self, w: dict, price: float, now: float, up_price: float, up_ask, down_ask, micro: dict) -> float | None:
        """Add this tick to the window's short history and, if an edge model is loaded, its P(Up)."""
        if self.series is None or not w["k"]:
            return None
        from app.updown import edge
        t = edge.tick_row(at=now, secs_left=w["end"] - now, p_mkt=up_price, btc=price, price_to_beat=w["k"], sig=ft.sigma_1m(self.series, now),
                          sig15=ft.sigma_1m(self.series, now, n=15), up_ask=up_ask, down_ask=down_ask, micro=micro)
        h = self.ticks.setdefault(w["slug"], [])
        h.append(t)
        del h[:-40]  # ~7 minutes at 10 s: enough for the 30 s lookback and the perp premium average
        self.ticks = {k: v for k, v in self.ticks.items() if k in self.windows}
        if not self.edge or up_ask is None or down_ask is None:
            return None
        return round(float(edge.predict(self.edge["params"], edge.features(h), np.array([up_price]))[0]), 4)

    def save_snapshot(self, slug: str, now: float, btc, up_price, up_ask, down_ask, p_model, micro: dict) -> None:
        version = self.champ["version"] if self.champ else None
        if self._micro_col:
            try:
                with get_pool().connection() as conn:
                    conn.execute("""insert into updown_snapshots (slug, at, btc, up_price, up_ask, down_ask, source, p_model, model_version, micro)
                                    values (%s,%s,%s,%s,%s,%s,'live',%s,%s,%s) on conflict (slug, at) do nothing""",
                                 (slug, _utc(now), btc, up_price, up_ask, down_ask, p_model, version, Jsonb(micro)))
                return
            except UndefinedColumn:
                self._micro_col = False
                log.warning("updown: snapshots.micro is missing (apply migration 22); order-book and perp data are not recorded")
        with get_pool().connection() as conn:
            conn.execute("""insert into updown_snapshots (slug, at, btc, up_price, up_ask, down_ask, source, p_model, model_version)
                            values (%s,%s,%s,%s,%s,%s,'live',%s,%s) on conflict (slug, at) do nothing""",
                         (slug, _utc(now), btc, up_price, up_ask, down_ask, p_model, version))

    def fire(self, w: dict, snap: dict, sig: tuple[str, float, float], up_cost: float | None, down_cost: float | None) -> dict | None:
        side, p_side, cost = sig
        proven = bool(self.champ["metrics"].get("proven"))
        st = bankroll.latest()  # the owner's; every other Telegram user gets a stake from their own (assistant.guest_payload)
        active = st["active"] if st else 0.0
        stake, advice = stake_for(self.s, snap["p_model"], up_cost, down_cost, active)
        detail = {"label": label(w["u"]), "btc": snap.get("btc_index", snap["btc"]), "price_to_beat": snap["price_to_beat"], "secs_left": snap["secs_left"],
                  "multiplier": round(1 / cost, 3), "edge": round(p_side - cost, 4), "active": active, "advice": advice,
                  "min_order_usd": round(w["u"].min_order_size * cost, 2), "model": self.champ["version"]}
        with get_pool().connection() as conn:
            row = conn.execute("""insert into updown_signals (slug, side, p_model, price, stake, proven, detail) values (%s,%s,%s,%s,%s,%s,%s)
                                  on conflict (slug, side) do nothing returning id""",
                               (w["slug"], side, round(p_side, 4), round(cost, 4), stake, proven, Jsonb(detail))).fetchone()
        if row is None:
            return None  # already signalled this window and side
        from app.updown import autotrade

        try:
            shadow = autotrade.on_signal(self.s, signal_id=row["id"], slug=w["slug"], side=side, price=cost, stake=stake, proven=proven)
        except Exception:  # noqa: BLE001 - the shadow book must never stop the ping
            log.exception("shadow trade failed")
            shadow = {"action": "error"}
        payload = {"id": row["id"], "slug": w["slug"], "side": side, "p": p_side, "cost": cost, "stake": stake, "proven": proven,
                   "end": w["end"], "shadow": shadow,
                   "p_up": snap["p_model"], "up_cost": up_cost, "down_cost": down_cost, **detail}
        if self.notify:
            try:
                if self.notify(signal_text(payload), payload) != 0:  # 0: everyone paused, nobody was pinged
                    with get_pool().connection() as conn:
                        conn.execute("update updown_signals set notified = true where id = %s", (row["id"],))
            except Exception:  # noqa: BLE001 - a failed ping must never stop the loop
                log.exception("could not send the signal")
        return payload

    def resolve_due(self, now: float) -> list[dict]:
        with get_pool().connection() as conn:
            due = conn.execute("""select slug from updown_windows where outcome is null and end_at < %s and end_at > %s
                                  order by end_at limit 40""", (_utc(now - 20), _utc(now - 3 * 86400))).fetchall()
        done = []
        if not due:
            return done
        for ev in pm.get_events(self.http, [r["slug"] for r in due]):
            try:
                u = pm.parse_updown(ev)
            except (ValueError, KeyError, IndexError):
                continue
            if u.outcome:
                # The official start price against Coinbase at the start: the gap the next windows fall back on while
                # the Chainlink feed is silent (recent_basis).
                gap = basis_for(self.series, u.start.timestamp(), u.price_to_beat) if self.series is not None else None
                with get_pool().connection() as conn:
                    conn.execute("""update updown_windows set outcome = %s, resolved_at = now(), final_price = %s,
                                           price_to_beat = coalesce(%s, price_to_beat), basis = coalesce(basis, %s)
                                    where slug = %s and outcome is null""",
                                 (u.outcome, u.final_price, u.price_to_beat, gap, u.slug))
                done.append({"slug": u.slug, "outcome": u.outcome, "label": label(u)})
                c = self.cross_check(u)
                try:
                    from app.updown import autotrade
                    from app.assistant import get_state
                    muted = get_state("btc_muted")
                    for t in autotrade.settle(u.slug, u.outcome):
                        if self.say and not muted:
                            self.say(f"Shadow trade {t['side'].upper()} on {label(u)}: {'won' if t['won'] else 'lost'} "
                                     f"{'+' if t['pnl'] >= 0 else '-'}${abs(t['pnl']):.2f} (no real money)."
                                     + (f"\n{verify.text(label(u), c)}" if c else ""))
                except Exception:  # noqa: BLE001
                    log.exception("could not settle shadow trades for %s", u.slug)
                try:
                    from app.updown import agents
                    agents.settle(u.slug, u.outcome)
                except Exception:  # noqa: BLE001 - migration 20 not applied yet
                    log.exception("could not settle shadow agents for %s", u.slug)
                if self.say:
                    try:
                        from app import assistant
                        assistant.on_resolved(self.s, u.slug, u.outcome, label(u), self.say)
                    except Exception:  # noqa: BLE001
                        log.exception("could not settle bets for %s", u.slug)
        return done

    def cross_check(self, u: pm.UpDown) -> dict | None:
        """Second opinions on an official result (app/updown/verify.py); a failure here never blocks settlement."""
        try:
            start, end = u.start.timestamp(), u.end.timestamp()
            feed = self.feed
            c = verify.check(u.outcome, price_to_beat=u.price_to_beat, final_price=u.final_price,
                             feed_start=feed.twap(start, 60) if feed else None, feed_end=feed.twap(end, 60) if feed else None,
                             coinbase_start=coinbase_at(self.series, start) if self.series is not None else None,
                             coinbase_end=coinbase_at(self.series, end) if self.series is not None else None)
            verify.record(u.slug, c)
            return c
        except Exception:  # noqa: BLE001 - migration 19 not applied yet, or a reading failed
            log.exception("settlement cross-check failed for %s", u.slug)
            return None


def edge_may_trade(e: dict | None) -> bool:
    """The edge agent trades only a PROVEN model: its walk-forward study beat the market's log loss (t > 1.65) AND its
    replayed bets made money beyond luck. Its P(Up) is still logged on every tick, so the study can judge it.
    2026-12-11: a model that lost to the market won 18 of 52 at ~0.42 (-35%); and a log-loss win alone is not enough,
    "market calibration" beat the market by 0.0007 (t 1.86, the best of five sets tried) while its bets lost 10-27%."""
    return bool(e) and bool(((e.get("metrics") or {}).get("verdict") or {}).get("proven"))


def _guests() -> int:
    from app import assistant
    try:
        return sum(u["status"] == "active" for u in assistant.users())
    except Exception:  # noqa: BLE001
        return 0


def stake_for(s: Settings, p_up: float, up_cost: float | None, down_cost: float | None, active: float) -> tuple[float, str]:
    """Half-Kelly stake (capped) for one user's active bankroll on a 5m/15m signal, and the reason behind it."""
    params = replace(advisor.params(s), min_trade=s.updown_min_bet, min_edge=s.updown_min_edge)
    rec = betting.advise(p_up, 1 / up_cost if up_cost else 1.0001, 1 / down_cost if down_cost else 1.0001, active, params)
    return (rec["cost"] if rec["action"] in ("BUY_YES", "BUY_NO") else 0.0), rec["reason"]


def _shadow(s: Settings) -> dict | None:
    from app.updown import autotrade
    try:
        return autotrade.summary() | {"mode": s.autotrade_mode, "stopped": autotrade.stopped(), "text": autotrade.summary_text(s)}
    except Exception:  # noqa: BLE001 - migration 16 not applied yet
        return None


def signal_text(p: dict) -> str:
    side = p["side"].upper()
    head = f"BET {side}" if p["proven"] else f"PAPER SIGNAL {side} (model not proven yet: practice only, no real money)"
    gap = p["btc"] - p["price_to_beat"]
    mins, secs = divmod(int(p["secs_left"]), 60)
    lines = [f"{head}: {p['label']}",
             f"Model: {p['p'] * 100:.0f}% {side}. Price {p['cost']:.2f} incl. fee, pays {p['multiplier']:.2f}x, edge +{p['edge'] * 100:.0f} pts.",
             f"BTC ${p['btc']:,.0f} vs price to beat ${p['price_to_beat']:,.0f} ({gap:+,.0f}). {mins}:{secs:02d} left."]
    if p["proven"]:
        lines.append(f"Stake: ${p['stake']:.2f} of your ${p['active']:.2f} active." if p["stake"] else f"No stake: {p['advice']}")
        if p["stake"] and p["min_order_usd"] > p["stake"]:
            lines.append(f"Use a market order of ${p['stake']:.2f} (a limit order needs at least ${p['min_order_usd']:.2f}).")
        lines.append('Reply "in" when placed (or "in 2.50" for another amount), or "skip".')
    sh = p.get("shadow") or {}
    if sh.get("action") == "traded":
        lines.append(f"Shadow auto-trade: ${sh['stake']:.2f} on {side} recorded (no real money).")
    elif sh.get("action") == "skipped":
        lines.append(f"Shadow auto-trade skipped: {sh['reason']}.")
    return "\n".join(lines)


def run_forever(settings: Settings | None = None, stop: threading.Event | None = None) -> None:
    """The service: the tick loop here, the Telegram assistant (if configured) in a second thread, the morning message."""
    from app import assistant
    from app.updown import daily

    s = settings or get_settings()
    stop = stop or threading.Event()
    http = pm.client(s, timeout=8)  # a stuck request must not freeze a 10-second loop for long
    bot = assistant.from_settings(s, http)
    if bot:
        threading.Thread(target=assistant.poll_forever, args=(s, bot, stop), name="telegram", daemon=True).start()
        bot.notify("MLE-Sprint assistant is online. " + ("I will ping you about BTC 5m/15m signals and send the daily plan."
                   if s.updown_enabled else "BTC 5m/15m signals are switched off (no edge over the market); I send the daily plan.")
                   + " Send /help.")
    from app.bitcoin.chainlink import Feed

    live = Live(s, http, notify=bot.notify_signal if bot else None, say=bot.notify if bot else None, feed=Feed().start())
    log.info("updown live loop started (tick %ss, telegram %s)", s.updown_tick_seconds, "on" if bot else "off")
    while not stop.is_set():
        t0 = time.time()
        try:
            live.tick(t0)
            daily.maybe_send(s, bot, t0)
            if s.fees_enabled:
                from app import fees
                fees.maybe_invoice(s, bot, t0)
        except Exception:  # noqa: BLE001 - keep running through network blips and exchange hiccups
            log.exception("updown tick failed")
        stop.wait(max(1.0, s.updown_tick_seconds - (time.time() - t0)))


def prune(days: int = 60) -> int:
    with get_pool().connection() as conn:
        return conn.execute("delete from updown_windows where end_at < now() - make_interval(days => %s)", (days,)).rowcount


def status(settings: Settings | None = None) -> dict:
    """What the website shows: the current windows, the model, recent signals and the paper/real track record."""
    s = settings or get_settings()
    with get_pool().connection() as conn:
        windows = conn.execute(
            """select distinct on (w.minutes) w.slug, w.minutes, w.start_at, w.end_at, w.price_to_beat, w.basis, s.at, s.btc,
                      s.btc as btc_index, s.up_price, s.up_ask,
                      s.down_ask, s.p_model
               from updown_windows w join updown_snapshots s using (slug)
               where s.source = 'live' and w.end_at > now() - interval '1 minute' order by w.minutes, s.at desc""").fetchall()
        signals = conn.execute(
            """select g.id, g.created_at, g.slug, g.side, g.p_model, g.price, g.stake, g.proven, g.detail, w.outcome, w.minutes
               from updown_signals g join updown_windows w using (slug) order by g.created_at desc limit 20""").fetchall()
        rec = conn.execute(
            """select count(*) filter (where w.outcome is not null) as settled,
                      count(*) filter (where w.outcome = g.side) as wins,
                      coalesce(sum(case when w.outcome is null then 0 when w.outcome = g.side then 1 / g.price - 1 else -1 end), 0) as pnl
               from updown_signals g join updown_windows w using (slug) where g.created_at > now() - interval '30 days'""").fetchone()
        counts = conn.execute("""select count(*) filter (where outcome is not null) as resolved, count(*) as total,
                                        max(created_at) as newest from updown_windows""").fetchone()
        last_live = conn.execute("select max(at) as at from updown_snapshots where source = 'live'").fetchone()["at"]
        picks = conn.execute("select value, updated_at from assistant_state where key = 'daily_picks'").fetchone()
    ch = md.champion()
    return {
        "running": bool(last_live and last_live > datetime.now(timezone.utc) - timedelta(seconds=max(60, 4 * s.updown_tick_seconds))),
        "last_tick": last_live, "telegram": bool(s.telegram_bot_token and s.telegram_chat_id), "telegram_users": _guests(),
        "windows": [dict(w) | {"label": label(w)} for w in windows],
        "model": None if ch is None else {"version": ch["version"], "kind": ch["kind"], "created_at": ch["created_at"],
                                           "proven": bool(ch["metrics"].get("proven")), "summary": md.describe(ch["metrics"]),
                                           "metrics": ch["metrics"], "review": ch["review"]},
        "data": {"windows_resolved": counts["resolved"], "windows_total": counts["total"]},
        "signals": [dict(r) for r in signals],
        "record": {"settled": rec["settled"], "wins": rec["wins"], "pnl_per_dollar": round(float(rec["pnl"]), 3)},
        "daily": None if picks is None else picks["value"] | {"updated_at": picks["updated_at"]},
        "rule": {"prob": s.updown_alert_prob, "min_edge": s.updown_min_edge, "min_secs": s.updown_alert_min_secs},
        "shadow": _shadow(s),
    }
