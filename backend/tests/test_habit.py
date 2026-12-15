"""The daily habit: a streak kept by real recall, earned freezes, a kind fresh start, and a daily goal for every path."""
from datetime import date, datetime, time, timedelta, timezone

import psycopg
import pytest

from app.config import get_settings
from app.mastery.habit import FREEZE_MAX, fresh_start, strip, walk
from tests.test_api import TODAY, client  # noqa: F401

MON = date(2026, 12, 7)  # a Monday


def days(start: date, n: int, skip: tuple[int, ...] = ()) -> set[date]:
    return {start + timedelta(days=i) for i in range(n) if i not in skip}


# ----------------------------------------------------------------------------------------------- pure logic
def test_seven_days_earn_a_freeze_and_a_milestone():
    s = walk(days(MON, 7), MON + timedelta(days=6), weekend_lessons=True)
    assert (s["current"], s["best"], s["freezes"], s["milestone"], s["kept_today"]) == (7, 7, 1, 7, True)
    assert s["next_milestone"] == 14 and s["days_to_next_freeze"] == 7


def test_a_freeze_covers_a_missed_day_and_the_streak_goes_on():
    active = days(MON, 10, skip=(7,))  # 7 days, a miss, 2 more
    s = walk(active, MON + timedelta(days=9), weekend_lessons=True)
    assert s["current"] == 9 and s["freezes"] == 0 and s["frozen_days"] == [MON + timedelta(days=7)]
    assert s["milestone"] is None  # 9 is not a milestone


def test_without_a_freeze_a_miss_resets_and_the_fresh_start_is_kind():
    active = days(MON, 5) | {MON + timedelta(days=6)}  # 5 days, a miss, then today
    today = MON + timedelta(days=6)
    s = walk(active, today, weekend_lessons=True)
    assert (s["current"], s["best"], s["previous"], s["broke_on"]) == (1, 5, 5, MON + timedelta(days=5))
    assert fresh_start(s, today) == {"previous": 5, "best": 5}
    later = walk(active | {today + timedelta(days=1)}, today + timedelta(days=1), weekend_lessons=True)
    assert fresh_start(later, today + timedelta(days=1)) is None  # a 2-day streak: the new one has started


def test_today_not_done_yet_never_breaks_and_weekends_are_rest_days():
    s = walk(days(MON, 3), MON + timedelta(days=3), weekend_lessons=True)
    assert s["current"] == 3 and not s["kept_today"]
    fri, mon = MON + timedelta(days=4), MON + timedelta(days=7)
    assert walk({fri, mon}, mon)["current"] == 2  # Saturday and Sunday are neither needed nor breaking
    assert walk({fri, mon}, mon, weekend_lessons=True)["current"] == 1


def test_freezes_are_capped_and_no_activity_means_zero():
    assert walk(days(MON, 21), MON + timedelta(days=20), weekend_lessons=True)["freezes"] == FREEZE_MAX
    assert walk(set(), MON)["current"] == 0


def test_the_strip_shows_each_day():
    active = {MON, MON + timedelta(days=2)}
    out = strip(active, [MON + timedelta(days=1)], MON + timedelta(days=7), days=8)
    assert [d["state"] for d in out] == ["active", "frozen", "active", "missed", "missed", "rest", "rest", "today"]


# ----------------------------------------------------------------------------------------------- API
def _sql(db, q, *args):
    with psycopg.connect(db, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


@pytest.mark.integration
async def test_habit_api_counts_real_recall_and_the_goal(client, db, monkeypatch):
    monkeypatch.setenv("WEEKEND_LESSONS", "true")
    monkeypatch.setenv("REVIEW_DAILY_LIMIT", "5")
    get_settings.cache_clear()
    _sql(db, "insert into review_cards (source, dedupe_key, skill_slug, prompt, context, due_on) "
             "select 'chapter', 'habit-' || g, 'rag', 'Question ' || g, 'ctx', %s from generate_series(1, 3) g", TODAY)
    card = _sql(db, "select id from review_cards where dedupe_key = 'habit-1'")[0][0]
    noon = lambda d: datetime.combine(d, time(12), tzinfo=timezone.utc)  # noqa: E731
    for back, grade in ((1, 3), (2, 2), (3, 1)):  # yesterday right, the day before "hard" (still recalled), then a miss only
        _sql(db, "insert into review_log (card_id, grade, answer, interval_days, reviewed_at) values (%s, %s, 'x', 1, %s)",
             card, grade, noon(TODAY - timedelta(days=back)))

    h = (await client.get("/api/habit")).json()
    assert h["streak"]["current"] == 2 and not h["streak"]["kept_today"]
    assert h["recent"][-1]["state"] == "today" and h["recent"][-4]["state"] == "missed"
    assert h["goal"]["reviews"] == {"done": 0, "target": 3} and not h["goal"]["met"]
    assert [t["track"] for t in h["goal"]["tracks"]] and all(t["state"] == "none" for t in h["goal"]["tracks"])

    r = await client.post(f"/api/reviews/{card}/grade", json={"grade": 3, "answer": "my answer"})
    assert r.status_code == 200
    h = (await client.get("/api/habit")).json()
    assert h["streak"]["current"] == 3 and h["streak"]["kept_today"] and h["streak"]["milestone"] == 3
    assert h["goal"]["reviews"]["done"] == 1
    assert (await client.get("/api/progress")).json()["streak_days"] == 3  # one streak everywhere


@pytest.mark.integration
async def test_a_correct_pm_drill_answer_keeps_the_streak_and_the_goal_lists_active_paths(client, db):
    _sql(db, "insert into pm_drill_attempts (day, idx, topic, answer, correct) values (%s, 0, 'raci', 'x', true)", TODAY)
    h = (await client.get("/api/habit")).json()
    assert h["streak"]["kept_today"] and h["streak"]["current"] == 1
    assert [t["track"] for t in h["goal"]["tracks"]] == [r[0] for r in _sql(db, "select track from learner_paths where active order by position, track")]
