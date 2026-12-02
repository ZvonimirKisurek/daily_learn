"""Keeping the daily lesson reliable: an audit log of every generation attempt, and a Telegram alert to the owner when a
lesson could not be made or generation paused. Everything here is best effort: logging or alerting must never be the
reason a lesson fails."""
from __future__ import annotations

import logging
from datetime import date

import httpx
from psycopg.types.json import Jsonb

from app.config import Settings
from app.db import get_pool

log = logging.getLogger(__name__)


def event(stage: str, status: str, *, track: str = "ai", day: date | None = None, briefing_id: str | None = None,
          detail: dict | None = None, model: str | None = None) -> None:
    try:
        with get_pool().connection() as conn:
            conn.execute("""insert into pipeline_events (briefing_id, track, day, stage, status, detail, model)
                            values (%s,%s,%s,%s,%s,%s,%s)""", (briefing_id, track, day, stage, status, Jsonb(detail or {}), model))
    except Exception:  # noqa: BLE001 - migration 21 not applied yet, or the DB blinked: the lesson matters more
        log.warning("could not log pipeline event %s/%s", stage, status, exc_info=True)


def alert(s: Settings, text: str, *, once_key: str) -> bool:
    """Message the owner on Telegram, at most once per `once_key` (e.g. 'genfail:ai:2026-12-02')."""
    if not (s.telegram_bot_token and s.telegram_chat_id):
        return False
    try:
        with get_pool().connection() as conn:
            if conn.execute("select 1 from assistant_state where key = %s", (f"alert:{once_key}",)).fetchone():
                return False
            conn.execute("insert into assistant_state (key, value) values (%s, 'true') on conflict do nothing", (f"alert:{once_key}",))
        httpx.post(f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage",
                   json={"chat_id": s.telegram_chat_id, "text": text[:3500]}, timeout=15).raise_for_status()
        return True
    except Exception:  # noqa: BLE001
        log.warning("could not send the alert %s", once_key, exc_info=True)
        return False
