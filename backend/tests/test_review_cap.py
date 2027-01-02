"""Five review cards a day is the total: the rest waits, in a sensible order, and never locks lessons."""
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
    get_settings.cache_clear()


def _seen(db, tag):
    """These cards were reviewed before (a month ago): repeats, not new cards."""
    _sql(db, "update review_cards set last_reviewed_at = now() - interval '30 days', reps = 1, interval_days = 1 where dedupe_key like %s", f"cap-{tag}%")


async def _answer(client, card, grade=3):
    return (await client.post(f"/api/reviews/{card['id']}/grade", json={"grade": grade, "answer": "my answer"})).json()


async def test_five_a_day_is_the_total_and_a_pile_of_200_locks_nothing(capped, client, db):
    seed_articles()
    generate_today()
    _cards(db, 200, TODAY - timedelta(days=20))
    _seen(db, "a")
    stats = (await client.get("/api/mastery")).json()
    assert stats["reviews"]["due"] == 5 and not stats["gate"]["locked"]
    due = (await client.get("/api/reviews?limit=30")).json()
    assert len(due) == 5
    left = [(await _answer(client, c, 1 if i % 2 else 3))["remaining_due"] for i, c in enumerate(due)]
    assert left == [4, 3, 2, 1, 0]  # right or wrong, five different cards and the day is done
    assert (await client.get("/api/reviews")).json() == [] and (await client.get("/api/mastery")).json()["reviews"]["due"] == 0
    assert (await client.post(f"/api/tasks/{task_ids(db)['reading']}/complete")).status_code == 200


async def test_one_new_card_a_day_then_the_repeats_due_most_recently(capped, client, db):
    _cards(db, 20, TODAY - timedelta(days=25), "old")
    _cards(db, 6, TODAY - timedelta(days=1), "step")
    _seen(db, "old")
    _seen(db, "step")
    _cards(db, 8, TODAY - timedelta(days=2), "new")
    key = {str(i): k for i, k in _sql(db, "select id, dedupe_key from review_cards")}
    due = (await client.get("/api/reviews")).json()
    kinds = [key[c["id"]].split("-")[1].rstrip("0123456789") for c in due]
    assert kinds == ["new", "step", "step", "step", "step"]
    await _answer(client, due[0])
    again = (await client.get("/api/reviews")).json()  # reloading must not hand out a second new card
    assert [c["id"] for c in again] == [c["id"] for c in due[1:]]


async def test_teach_back_questions_the_retrospective_needs_come_first(capped, client, db):
    _cards(db, 30, TODAY - timedelta(days=1))
    week = TODAY - timedelta(days=TODAY.weekday() + 7)
    for n, w in ((1, week), (2, week), (3, week - timedelta(days=28))):
        _sql(db, "insert into review_cards (source, dedupe_key, week_start, skill_slug, prompt, due_on) values ('teachback', %s, %s, 'rag', 'Teach back?', %s)",
             f"tb-{n}", w, TODAY - timedelta(days=9))
    key = {str(i): k for i, k in _sql(db, "select id, dedupe_key from review_cards")}
    assert {key[c["id"]] for c in (await client.get("/api/reviews")).json()[:2]} == {"tb-1", "tb-2"}


def test_a_lesson_adds_one_card_by_default(db, monkeypatch):
    monkeypatch.delenv("REVIEW_CARDS_PER_LESSON")
    get_settings.cache_clear()
    assert get_settings().review_cards_per_lesson == 1
    seed_articles()
    generate_today(legacy=False)
    assert _sql(db, "select count(*) from review_cards where source <> 'teachback'")[0][0] == 1


def test_todays_quizzes_are_written_ahead_and_only_once(capped, db):
    from app.mastery.prewrite import prewrite_today
    from tests.test_integration_db import FakeLLM

    _cards(db, 9, TODAY)
    assert prewrite_today(llm=FakeLLM(), today=TODAY) == {"cards": 5, "written": 5, "errors": 0}
    assert _sql(db, "select count(*) from review_cards where quiz is not null")[0][0] == 5
    assert prewrite_today(llm=FakeLLM(), today=TODAY)["written"] == 0


def test_the_reset_clears_the_backlog_five_a_day_without_deleting_anything(db):
    _cards(db, 12, TODAY - timedelta(days=2))
    _sql(db, "update review_cards set suspended = true where dedupe_key = 'cap-a12'")
    _sql(db, RESET.read_text())
    assert _sql(db, "select count(*) from review_cards where not suspended and due_on <= current_date")[0][0] == 0
    per_day = _sql(db, "select due_on - current_date, count(*) from review_cards where not suspended group by 1 order by 1")
    assert per_day == [(1, 5), (2, 5), (3, 1)]
    assert _sql(db, "select count(*) from review_cards")[0][0] == 12
