"""The deep gold model at work. PAPER ONLY: it writes shadow trades (rule "deep"), no order is ever sent.

    python -m app.cli gold-deep live          (its own container: docker-compose.gold-deep.yml)

    every 15 min      reads the gold headlines; a state that sells gold, or buys a lot of it, goes to Telegram
    every hour        reads the world news of the hour and decides: what it wants, how sure it is and why, written to
                      gold_deep_log BEFORE the outcome is known; opens and closes its paper trade; older decisions get
                      their outcome, and the trust in each part of the forecast follows
    a closed trade    a lesson on the hours of that trade
    the daily close   a lesson on the last days (17:00 New York)
    the weekend       a new network from scratch on the whole history, with the week's new data

What keeps it from fooling itself: the lessons must prove themselves (while the network that learns every day forecasts
worse than the one from the weekend, the weekend one trades), a network with broken or absurd answers is never used,
old prices mean no decision, and after losing six stops in a month it opens nothing until the next (Elder's 6% rule).
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np
from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.db import get_pool
from app.gold import live
from app.gold import rules as gr
from app.gold.deep import features as ft
from app.gold.deep import net as gn
from app.gold.deep import sources as sc
from app.gold.deep import status, study, world

log = logging.getLogger(__name__)
UTC = timezone.utc
RULE = status.RULE
FIRST = datetime(2004, 1, 1, tzinfo=UTC)
WARMUP = 30 * ft.DAY          # the first hours of the history: volatility and trends are not settled yet
MIN_HOURS = 60 * ft.DAY       # less history than this and it does not train
COMPARE_DAYS = 60             # lessons against no lessons: over this record ...
COMPARE_MIN = 10 * ft.DAY     # ... once it has this many hours
MAX_LOST_STOPS = 6.0
ABSURD = 3.0                  # nobody forecasts a yearly Sharpe ratio of 3 honestly


# ------------------------------------------------------------------------------------------------ models in the database
def save_model(ens: gn.Ensemble, kind: str, metrics: dict, parent: int | None = None, keep: int = 40) -> int:
    with get_pool().connection() as conn:
        conn.execute("update gold_deep_model set live = false where live")
        r = conn.execute("insert into gold_deep_model (kind, live, parent, metrics, weights) values (%s, true, %s, %s, %s) returning id",
                         (kind, parent, Jsonb(metrics), ens.dump())).fetchone()
        conn.execute("""delete from gold_deep_model where kind in ('daily', 'trade') and id not in
                        (select id from gold_deep_model where kind in ('daily', 'trade') order by id desc limit %s)""", (keep,))
    return r["id"]


def load_model(kind: str | None = None) -> tuple[int, gn.Ensemble, dict] | None:
    """The live network, or the newest of a kind."""
    where = "live" if kind is None else "kind = %s"
    with get_pool().connection() as conn:
        r = conn.execute(f"select id, metrics, weights from gold_deep_model where {where} order by id desc limit 1", (kind,) if kind else ()).fetchone()
    if not r:
        return None
    try:
        return r["id"], gn.Ensemble.load(bytes(r["weights"])), r["metrics"]
    except Exception as exc:  # noqa: BLE001  (weights of an older design)
        log.warning("gold deep model %s cannot be read (%r): a new one will be trained", r["id"], exc)
        return None


def sane(f: dict) -> bool:
    return all(np.isfinite(v).all() for v in f.values()) and bool((np.abs(f["net"]) < ABSURD).all())


# ------------------------------------------------------------------------------------------------ the record
def record() -> dict[str, np.ndarray]:
    """Every logged decision in time order."""
    with get_pool().connection() as conn:
        rows = conn.execute("select extract(epoch from t)::bigint as t, book, net, net_daily, net_weekly, drift, week from gold_deep_log order by t").fetchall()
    return {k: np.array([np.nan if r[k] is None else r[k] for r in rows], float) for k in ("t", "book", "net", "net_daily", "net_weekly", "drift", "week")}


def trust_now(rec: dict[str, np.ndarray], start: list[float] | None) -> np.ndarray:
    """The trust in (books, network) from the study's record and every live forecast whose week is over."""
    return gn.trust_after(np.column_stack([rec["book"], rec["net"]]), rec["week"], rec["drift"], start)


def lessons_help(rec: dict[str, np.ndarray], now: int) -> bool | None:
    """Did the network with daily lessons forecast better than the weekend's? None: too early to say."""
    m = np.isfinite(rec["week"]) & (rec["t"] >= now - COMPARE_DAYS * 86400)
    if m.sum() < COMPARE_MIN:
        return None
    per = np.sqrt(gn.PER_YEAR[1])
    left = rec["week"][m] - rec["drift"][m] * np.sqrt(ft.HORIZONS[1]) - rec["book"][m] / per
    return bool(np.mean((left - rec["net_daily"][m] / per) ** 2) <= np.mean((left - rec["net_weekly"][m] / per) ** 2))


def fill_outcomes(data: ft.Data) -> int:
    with get_pool().connection() as conn, conn.cursor() as cur:
        rows = cur.execute("select extract(epoch from t)::bigint as t from gold_deep_log where week is null").fetchall()
        t = np.array([r["t"] for r in rows], np.int64)
        i = np.minimum(np.searchsorted(data.t, t), len(data) - 1)
        done = [(None if np.isnan(d := data.out[k, 0]) else float(d), None if np.isnan(w := data.out[k, 1]) else float(w), int(x))
                for k, x in zip(i, t) if data.t[k] == x and np.isfinite(data.out[k, 0])]
        cur.executemany("update gold_deep_log set day = %s, week = %s where t = to_timestamp(%s)", done)
    return len(done)


def lost_stops(now: datetime) -> float:
    """This month's result of its paper trades (the realistic agent), counted in stops."""
    with get_pool().connection() as conn:
        r = conn.execute("""select coalesce(sum(pnl / (qty_oz * (params->>'stop_d')::float)), 0) as r from gold_trades
                            where rule = %s and agent = 'realistic' and status = 'closed' and closed_at >= date_trunc('month', %s::timestamptz)""", (RULE, now)).fetchone()
    return float(r["r"])


# ------------------------------------------------------------------------------------------------ the paper trade
def act(p: float, vol: float, price: float, decided: int, qty: float, may_open: bool = True) -> str:
    """Bring the paper trade in line with the wanted position: the same rules as study.to_signals."""
    with get_pool().connection() as conn:
        rows = conn.execute("select side, status from gold_trades where rule = %s and status in ('pending', 'open')", (RULE,)).fetchall()
        for side in {r["side"] for r in rows}:
            if p * side < study.EXIT:
                conn.execute("update gold_trades set close_by = least(close_by, to_timestamp(%s)) where rule = %s and side = %s and status in ('pending', 'open')",
                             (decided, RULE, side))
    if rows:
        return "closing" if any(p * r["side"] < study.EXIT for r in rows) else "holding"
    if abs(p) < study.ENTER or not may_open:
        return "out"
    side = 1 if p > 0 else -1
    s = gr.Signal(0, side, study.stop_usd(vol, price), study.MAX_DAYS * 1440, until=decided + study.MAX_DAYS * 86400, overnight=True)
    live.add_pending({"rule": RULE, "params": {"p": round(p, 3)}, "why": "pre-registered"}, s, decided, qty)
    return "long" if side > 0 else "short"


# ------------------------------------------------------------------------------------------------ the loop
class Brain:
    def __init__(self, s: Settings, http: httpx.Client, cfg: gn.Config = gn.Config()):
        self.s, self.http, self.cfg = s, http, cfg
        self.at: dict[str, float] = {}             # when each job last ran
        self.hour_done = 0
        self.bars = self.news = None               # the stored history: hour bars and world news, refreshed once a day
        self.now_id, self.now_net, self.week_id, self.week_net, self.start = None, None, None, None, None

    # ---------------------------------------------------------------- data
    def data(self, now: datetime) -> ft.Data:
        if self.bars is None or now.timestamp() - self.at.get("bars", 0) > 20 * 3600:
            self.bars = (sc.hour_bars("XAUUSD", FIRST, now), sc.hour_bars("EURUSD", FIRST, now))
            self.news = sc.load_world(FIRST)
            self.at["bars"] = now.timestamp()
        t, w = sc.load_world(now - timedelta(days=3))
        if len(t):
            old = self.news[0] < t[0]
            self.news = np.r_[self.news[0][old], t], np.vstack([self.news[1][old], w])
        return ft.build(sc.load_raw(FIRST, now, self.bars, self.http, self.news))

    def read_news(self, items: list[dict]) -> None:
        for x in sc.big_moves(sc.save_headlines(items)):
            self.tell(status.move_text(x))

    def tell(self, text: str) -> None:
        if not self.s.gold_alerts:
            return
        from app import assistant
        bot = assistant.from_settings(self.s, self.http)
        if bot is None or assistant.get_state("gold_muted") or assistant.get_state("paused"):
            return
        try:
            bot.notify(text)
        except Exception:  # noqa: BLE001  (a failed ping must not stop the loop)
            log.exception("gold deep ping failed")

    # ---------------------------------------------------------------- learning
    def load(self, data: ft.Data) -> bool:
        """The live network and the weekend network it grew from; False when there is none that fits this code."""
        now, week, first = load_model(), load_model("weekly"), load_model_metrics("study")
        self.start = (first or {}).get("record")
        if not week or not week[1].fits(data):
            return False
        self.week_id, self.week_net, _ = week
        self.now_id, self.now_net = (now[0], now[1]) if now and now[1].fits(data) else (self.week_id, self.week_net)
        return True

    def train(self, data: ft.Data) -> bool:
        """A new network from scratch. It must answer sanely on the last month before it may replace the old one."""
        if len(data) < MIN_HOURS:
            log.warning("gold deep: only %d hours of history, %d needed (gold-backfill first)", len(data), MIN_HOURS)
            return False
        t0 = time.time()
        ens = gn.fit(data, len(data), self.cfg, start=WARMUP, seed0=int(data.t[-1] // 86400))
        if not sane(gn.predict(ens, data, np.arange(len(data) - 20 * ft.DAY, len(data)))):
            log.error("gold deep: the new network gives absurd answers, the old one stays")
            return False
        years = ens.meta["hours"] / ft.YEAR
        self.week_id = self.now_id = save_model(ens, "weekly", {"years": round(years, 1), "seconds": round(time.time() - t0), "groups": [g for k, g in enumerate(data.groups) if data.mask[-1, k] > 0]})
        self.week_net = self.now_net = ens
        log.info("gold deep: trained on %.1f years in %.0f s", years, time.time() - t0)
        return True

    def lesson(self, data: ft.Data, kind: str, focus: tuple[int, int] | None = None, note: dict | None = None) -> None:
        new = gn.learn(self.now_net, self.week_net, data, len(data), seed=int(data.t[-1]) % 2 ** 31, focus=focus, start=WARMUP)
        if new is self.now_net or not sane(gn.predict(new, data, np.arange(len(data) - ft.DAY, len(data)))):
            log.warning("gold deep: the %s lesson was thrown away", kind)
            return
        self.now_id, self.now_net = save_model(new, kind, note or {}, parent=self.week_id), new

    def learn_from_trades(self, data: ft.Data) -> int:
        with get_pool().connection() as conn:
            rows = conn.execute("""select id, side, pnl, extract(epoch from opened_at)::bigint as a, extract(epoch from closed_at)::bigint as b from gold_trades
                                   where rule = %s and agent = 'realistic' and status = 'closed' and not coalesce((params->>'learned')::bool, false) order by id""", (RULE,)).fetchall()
            for r in rows:
                i, j = np.searchsorted(data.t, [r["a"], r["b"]])
                self.lesson(data, "trade", (int(i), int(max(i, min(j, len(data) - 1)))), {"trade": r["id"], "side": r["side"], "pnl": round(r["pnl"], 2)})
                conn.execute("update gold_trades set params = params || '{\"learned\": true}' where id = %s", (r["id"],))
        return len(rows)

    # ---------------------------------------------------------------- deciding
    def decide(self, data: ft.Data, now: datetime) -> dict:
        i = len(data) - 1
        both = [gn.predict(m, data, np.array([i])) for m in (self.now_net, self.week_net)]
        if not sane(both[0]):
            log.error("gold deep: the learning network is broken, back to the weekend's")
            self.now_id, self.now_net, both[0] = self.week_id, self.week_net, both[1]
        if not sane(both[1]):
            return {"skipped": "broken network"}
        fill_outcomes(data)
        rec = record()
        helps = lessons_help(rec, int(data.t[i]))
        f, m = (both[1], self.week_net) if helps is False else (both[0], self.now_net)
        trust = trust_now(rec, self.start)
        p = float(gn.stance(np.array([f["book"][0], f["net"][0]]), trust))
        lost = lost_stops(now)
        price, vol = float(data.bars.mid[i]), float(data.vol[i])
        why = {"inputs": gn.reasons(m, data, i), "missing": [g for k, g in enumerate(data.groups) if data.mask[i, k] == 0],
               "lessons_help": helps, "paused": lost <= -MAX_LOST_STOPS, "news": status.loudest(data, i)}
        with get_pool().connection() as conn:
            conn.execute("""insert into gold_deep_log (t, model, price, p, book, net, net_daily, net_weekly, trust_book, trust_net, drift, up, doubt, why)
                            values (to_timestamp(%s), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict (t) do nothing""",
                         (int(data.t[i]), self.week_id if helps is False else self.now_id, price, p, f["book"][0], f["net"][0], both[0]["net"][0], both[1]["net"][0],
                          float(trust[0]), float(trust[1]), m.meta["drift"], f["up"][0], f["doubt"][0], Jsonb(why)))
        return {"p": round(p, 2), "trade": act(p, vol, price, int(data.t[i]), self.s.gold_qty_oz, lost > -MAX_LOST_STOPS)}

    # ---------------------------------------------------------------- one round
    def due(self, job: str, now: float, every: float) -> bool:
        if now - self.at.get(job, 0) < every:
            return False
        self.at[job] = now
        return True

    def tick(self, now: datetime) -> dict:
        ts, out = now.timestamp(), {}
        if self.due("slow", ts, 6 * 3600):
            out["sources"] = sc.sync_slow(self.http)
        if self.due("headlines", ts, 900):
            self.read_news(sc.headlines(self.http, now))
        top = int(ts // 3600 * 3600)
        if top == self.hour_done or ts - top < 60:      # a minute for the last quotes of the hour to be stored
            return out
        self.hour_done = top
        try:
            self.read_news(sc.sync_world(self.http, now))
        except Exception:  # noqa: BLE001  (the decision goes on without the news: those inputs are masked when old)
            log.exception("gold world news failed")
        data = self.data(now)
        if not len(data):
            return out | {"skipped": "no price history: run gold-backfill first"}
        if self.week_net is None and not self.load(data) and not self.train(data):
            return out | {"skipped": "no network yet"}
        if gr.spot_open(np.array([top - 60]))[0] and int(data.t[-1]) == top:
            out["trade_lessons"] = self.learn_from_trades(data)
            minute, _ = gr.local_clock(np.array([top]), gr.NY)
            if minute[0] == 17 * 60:
                self.lesson(data, "daily")
                out["lesson"] = "daily"
            if gr.spot_open(np.array([top + 60]))[0]:
                out |= self.decide(data, now)
        elif now.weekday() == 5 and self.due("weekly", ts, 3 * 86400):
            self.at.pop("bars", None)
            out["trained"] = self.train(self.data(now))
        else:
            out["skipped"] = "the market is closed" if not gr.spot_open(np.array([top - 60]))[0] else "no fresh prices for the last hour"
        if world_gap := self.older_news(now):
            out["older_news"] = world_gap
        return out

    def older_news(self, now: datetime, days: int = 30) -> int:
        """While the news history is not complete back to 2015: another month of it after every hour's work."""
        if self.at.get("news_complete"):
            return 0
        n = sc.backfill_world(world.FIRST_DAY, now.date(), procs=2, limit=days)
        if not n:
            self.at["news_complete"] = 1
        return n


def load_model_metrics(kind: str) -> dict | None:
    with get_pool().connection() as conn:
        r = conn.execute("select metrics from gold_deep_model where kind = %s order by id desc limit 1", (kind,)).fetchone()
    return r["metrics"] if r else None


def run_forever(s: Settings | None = None) -> None:
    s = s or get_settings()
    with httpx.Client(timeout=30) as http:
        sc.backfill_world(date.today() - timedelta(days=400), date.today())
        brain = Brain(s, http)
        log.info("gold deep model: deciding every hour (PAPER ONLY)")
        while True:
            t0 = time.time()
            try:
                if out := brain.tick(datetime.now(UTC)):
                    log.info("gold deep: %s", out)
            except Exception:  # noqa: BLE001
                log.exception("gold deep tick failed")
            time.sleep(max(5.0, 30 - (time.time() - t0)))
