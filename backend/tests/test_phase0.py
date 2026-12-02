"""Phase 0 reliability: the backlog circuit breaker, the generation audit log and the owner alert."""
from datetime import timedelta

import psycopg
import pytest

from app.config import Settings
from app.curriculum import generators, ops
from tests.test_api import TODAY
from tests.test_integration_db import FakeEmbedder, FakeLLM, seed_articles

pytestmark = pytest.mark.integration


def test_no_new_lesson_while_the_backlog_is_at_the_cap(db):
    seed_articles()
    with psycopg.connect(db, autocommit=True) as conn:
        for d in range(1, 4):
            conn.execute("insert into daily_briefings (day, payload, level) values (%s, '{}', 1)", (TODAY - timedelta(days=d),))
    s = Settings(timezone="UTC", min_candidates=10, prompt_article_count=20, lesson_backlog_cap=3)
    with pytest.raises(generators.BacklogPaused, match="3 unfinished ai lessons"):
        generators.generate_daily_briefing(day=TODAY, llm=FakeLLM(), embedder=FakeEmbedder(), settings=s)
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("update daily_briefings set completed_at = now() where day = %s", (TODAY - timedelta(days=1),))
    out = generators.generate_daily_briefing(day=TODAY, llm=FakeLLM(), embedder=FakeEmbedder(), settings=s)   # 2 < 3: resumes
    assert not out["cached"]


def test_events_are_logged_and_alerts_go_out_once(db, monkeypatch):
    sent = []

    class R:
        def raise_for_status(self):
            return None
    monkeypatch.setattr(ops.httpx, "post", lambda url, json, timeout: sent.append(json) or R())
    ops.event("generate", "fail", track="ai", day=TODAY, detail={"error": "boom"})
    s = Settings(telegram_bot_token="x", telegram_chat_id="42")
    assert ops.alert(s, "lesson failed", once_key="genfail:ai:test") and not ops.alert(s, "again", once_key="genfail:ai:test")
    assert len(sent) == 1 and sent[0]["chat_id"] == "42"
    assert not ops.alert(Settings(telegram_bot_token="", telegram_chat_id=""), "x", once_key="other")   # no bot: nothing
    with psycopg.connect(db) as conn:
        assert conn.execute("select stage, status, detail->>'error' from pipeline_events").fetchone() == ("generate", "fail", "boom")
