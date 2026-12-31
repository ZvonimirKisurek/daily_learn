"""Five review cards a day; new work locks only once more than 50 cards are overdue."""
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest

from app.config import get_settings
from tests.test_api import TODAY, client, generate_today, task_ids  # noqa: F401
from tests.test_integration_db import seed_articles

pytestmark = pytest.mark.integration
RESET = Path(__file__).parents[2] / "supabase" / "migrations" / "20261215000029_review_backlog_reset.sql"


def _sql(db, q, *args):
    with psycopg.connect(db, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


def _cards(db, n, due, tag="a"):
    _sql(db, "insert into review_cards (source, dedupe_key, skill_slug, prompt, context, due_on) "
             "select 'chapter', 'cap-' || %s || g, 'rag', 'Question ' || g, 'ctx', %s from generate_series(1, %s) g", tag, due, n)


@pytest.fixture
def capped(monkeypatch):
    monkeypatch.setenv("REVIEW_DAILY_LIMIT", "5")
    monkeypatch.setenv("REVIEW_BACKLOG_LIMIT", "50")
    get_settings.cache_clear()


async def test_five_cards_a_day_and_the_gate_waits_for_a_backlog_over_50(capped, client, db):
    seed_articles()
    generate_today()
    _sql(db, "update review_cards set due_on = %s", TODAY + timedelta(days=30))  # only the cards below are in play
    _cards(db, 50, TODAY - timedelta(days=3))
    due = (await client.get("/api/reviews?limit=15")).json()
    assert len(due) == 5
    assert not (await client.get("/api/mastery")).json()["gate"]["locked"]  # 50 overdue is not "over 50"

    out = (await client.post(f"/api/reviews/{due[0]['id']}/grade", json={"grade": 3, "answer": "my answer"})).json()
    assert out["remaining_due"] == 4  # what is left of today's five, not the 49-card backlog
    assert len((await client.get("/api/reviews")).json()) == 4
    for c in due[1:]:
        await client.post(f"/api/reviews/{c['id']}/grade", json={"grade": 3, "answer": "my answer"})
    assert (await client.get("/api/reviews")).json() == []  # today's five are done

    _cards(db, 6, TODAY - timedelta(days=1), "b")  # 45 + 6 = 51 overdue
    status = (await client.get("/api/mastery")).json()
    assert status["gate"]["locked"] and "51 review cards are overdue" in status["gate"]["reasons"][0]
    r = await client.post(f"/api/tasks/{task_ids(db)['reading']}/complete")
    assert r.status_code == 423


async def test_a_locked_gate_serves_overdue_cards_past_the_daily_five_until_it_opens(capped, client, db):
    seed_articles()
    generate_today()
    _sql(db, "update review_cards set due_on = %s", TODAY + timedelta(days=30))
    _cards(db, 62, TODAY - timedelta(days=2))
    _cards(db, 3, TODAY, "today")  # due today, so answering them would not open the gate
    remaining = []
    while cards := (await client.get("/api/reviews?limit=5")).json():
        for c in cards:
            out = (await client.post(f"/api/reviews/{c['id']}/grade", json={"grade": 1 if len(remaining) % 2 else 3, "answer": "my answer"})).json()
            remaining.append(out["remaining_due"])
        assert len(remaining) <= 62
    assert remaining == list(range(11, -1, -1))  # 62 overdue -> 50, right or wrong answers alike
    status = (await client.get("/api/mastery")).json()
    assert status["reviews"]["overdue"] == 50 and not status["gate"]["locked"]
    assert (await client.post(f"/api/tasks/{task_ids(db)['reading']}/complete")).status_code == 200


def test_the_reset_clears_the_backlog_five_a_day_without_deleting_anything(db):
    _cards(db, 12, TODAY - timedelta(days=2))
    _sql(db, "update review_cards set suspended = true where dedupe_key = 'cap-a12'")
    _sql(db, RESET.read_text())
    assert _sql(db, "select count(*) from review_cards where not suspended and due_on <= current_date")[0][0] == 0
    per_day = _sql(db, "select due_on - current_date, count(*) from review_cards where not suspended group by 1 order by 1")
    assert per_day == [(1, 5), (2, 5), (3, 1)]
    assert _sql(db, "select count(*) from review_cards")[0][0] == 12
