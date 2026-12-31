"""Is the gold paper book still alive? Runs in the worker every 15 minutes, so it notices when the gold containers do not.

It looks only at what they leave in the database: the last live price, the last decision of the deep model, the last day
of price history. Hours are counted only while gold trades, so nights and weekends raise no alarm. A problem has to be
there on two checks in a row (a restart takes a minute), is told once, and once more when it is over.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg

from app.config import Settings, get_settings
from app.db import get_pool
from app.gold import rules as gr

log = logging.getLogger(__name__)
STATE = "gold_watch"
COMPOSE = "docker compose -f docker-compose.prod.yml"
# what, its query, trading hours without news that are too many, who has to be asked
CHECKS = {
    "prices": ("the live gold prices", "select max(t) as t from gold_quotes", 0.5, f"{COMPOSE} logs --tail 50 gold"),
    "model": ("the deep model's decisions", "select max(t) as t from gold_deep_log", 3.0,
              f"{COMPOSE} -f docker-compose.gold-deep.yml logs --tail 50 gold-deep"),
    "history": ("the daily price history", "select max(t) as t from gold_bars_1m where symbol = 'XAUUSD' and source = 'dukascopy'", 72.0,
                f"{COMPOSE} logs --tail 50 worker"),
}


def open_hours(a: datetime, b: datetime) -> float:
    """Hours between a and b in which gold traded (at most the last 30 days)."""
    a = max(a, b - timedelta(days=30))
    t = np.arange(int(a.timestamp()) + 300, int(b.timestamp()) + 1, 300)
    return float(gr.spot_open(t).sum()) / 12 if len(t) else 0.0


def problems(now: datetime) -> dict[str, tuple[datetime | None, float]]:
    """{check: (last sign of life, trading hours since)} for everything that has been silent for too long."""
    out = {}
    for name, (_, sql, limit, _) in CHECKS.items():
        try:
            with get_pool().connection() as conn:
                last = conn.execute(sql).fetchone()["t"]
        except psycopg.errors.UndefinedTable:      # that part is not set up here
            continue
        hours = open_hours(last, now) if last else float("inf")
        if hours >= limit:
            out[name] = (last, hours)
    with get_pool().connection() as conn:
        last = conn.execute("select max(at) as t from gold_events where kind = 'fomc'").fetchone()["t"]
    if last and last < now + timedelta(days=21):
        out["calendar"] = (last, 0.0)
    return out


def step(state: dict, bad: dict, now: datetime, tz: str) -> tuple[dict, list[str]]:
    """The next state and what to say. state: {check: "seen" | "told"}."""
    new, say = {}, []
    from zoneinfo import ZoneInfo
    for name, (last, hours) in bad.items():
        if not state.get(name):
            new[name] = "seen"
            continue
        new[name] = "told"
        if state[name] == "seen" and name == "calendar":
            say.append(f"Gold: the list of Fed days ends on {last:%d %b %Y}. Ask for next year's Fed, jobs and inflation days to be added (app/gold/calendar.py).")
        elif state[name] == "seen":
            what, _, _, cmd = CHECKS[name]
            since = f"stopped: nothing since {last.astimezone(ZoneInfo(tz)):%a %d %b %H:%M} ({hours:.1f} trading hours)" if last else "have not started yet"
            say.append(f"GOLD ALARM: {what} {since}. Paper trading only, no money is at risk. To see why, on the server in the project folder:\n{cmd}")
    say += [f"Gold: {CHECKS[n][0]} are back." for n, v in state.items() if v == "told" and n not in bad and n in CHECKS]
    return new, say


def run(s: Settings | None = None, now: datetime | None = None) -> dict:
    from app import assistant

    s, now = s or get_settings(), now or datetime.now(timezone.utc)
    if not s.gold_alerts or (bot := assistant.from_settings(s)) is None:
        return {"skipped": "no Telegram"}
    if not gr.spot_open(np.array([int(now.timestamp())]))[0]:
        return {"skipped": "the market is closed"}
    bad, old = problems(now), assistant.get_state(STATE) or {}
    new, say = step(old, bad, now, s.bitcoin_bet_timezone)
    if not (assistant.get_state("gold_muted") or assistant.get_state("paused")):
        for text in say:
            bot.notify(text)
    if new != old:                                 # only after it was sent: a failed message is tried again
        assistant.set_state(STATE, new or None)
    return {"silent": sorted(bad), "told": len(say)}
