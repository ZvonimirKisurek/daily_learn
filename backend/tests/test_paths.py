"""Selectable learning paths: the learner takes AI and Project Management; the retired management track is hidden,
review serves only active paths (taking turns between them), and the PM drill is generated and graded by code."""
from datetime import date, timedelta

import psycopg
import pytest

from app.mastery import pmdrill
from tests.test_api import TODAY, client  # noqa: F401

pytestmark = pytest.mark.integration


def _sql(db, q, *args):
    with psycopg.connect(db, autocommit=True) as c:
        cur = c.execute(q, args)
        return cur.fetchall() if cur.description else None


def _cards(db, n, due, skill, tag):
    _sql(db, "insert into review_cards (source, dedupe_key, skill_slug, prompt, context, due_on) "
             "select 'chapter', 'p-' || %s || g, %s, 'Question ' || g, 'ctx', %s from generate_series(1, %s) g", tag, skill, due, n)


async def test_both_paths_are_active_and_at_least_one_must_stay(client, db):
    paths = (await client.get("/api/paths")).json()
    assert [(p["track"], p["active"]) for p in paths] == [("ai", True), ("pm", True)]
    pm = paths[1]
    assert pm["label"] == "Project Management" and pm["level"] == 1 and pm["tier_name"] == "Project Coordinator" and pm["levels_total"] == 23

    out = (await client.put("/api/paths/pm", json={"active": False})).json()
    assert [p["active"] for p in out] == [True, False]
    assert (await client.put("/api/paths/ai", json={"active": False})).status_code == 409   # the last active path
    assert (await client.put("/api/paths/management", json={"active": True})).status_code == 422  # retired
    assert [p["active"] for p in (await client.put("/api/paths/pm", json={"active": True})).json()] == [True, True]


async def test_review_serves_only_active_paths_and_takes_turns(client, db):
    past = TODAY - timedelta(days=2)
    _cards(db, 4, past - timedelta(days=5), "rag", "ai")             # older AI cards
    _cards(db, 4, past, "pm-planning", "pm")
    _cards(db, 30, past, "mgmt-people", "legacy")                      # the retired track: never served, never counted
    due = (await client.get("/api/reviews?limit=6")).json()
    assert [c["track"] for c in due] == ["ai", "pm"] * 3               # the paths take turns despite the older AI cards
    assert {c["track"] for c in (await client.get("/api/reviews?track=pm&limit=10")).json()} == {"pm"}
    stats = (await client.get("/api/mastery")).json()["reviews"]
    assert stats["overdue"] == 8 and stats["due"] == 8

    await client.put("/api/paths/pm", json={"active": False})        # a dropped path's cards wait
    assert {c["track"] for c in (await client.get("/api/reviews?limit=10")).json()} == {"ai"}
    assert (await client.get("/api/mastery")).json()["reviews"]["overdue"] == 4


async def test_pm_drill_is_graded_by_code_and_moves_the_topic_skill(client, db):
    drill = (await client.get("/api/pm-drill/today")).json()
    assert drill["total"] == 5 and drill["attempted"] == 0 and all(p["topic"] in pmdrill.GENERATORS for p in drill["problems"])
    assert all(p["expected"] is None and p["solution"] is None for p in drill["problems"])   # nothing revealed before an answer

    day, first = drill["day"], drill["problems"][0]
    answer = pmdrill.problem(date.fromisoformat(day), 0, first["topic"]).answer
    out = (await client.post(f"/api/pm-drill/{day}/0/answer", json={"answer": str(answer)})).json()
    slug = pmdrill.GENERATORS[first["topic"]][1]
    assert out["correct"] and out["first_attempt"] and out["skill"]["slug"] == slug and out["skill"]["delta"] > 0
    again = (await client.post(f"/api/pm-drill/{day}/0/answer", json={"answer": "-1"})).json()
    assert not again["correct"] and again["counted_correct"] and again["skill"] is None      # only the first try counts
    assert (await client.post(f"/api/pm-drill/{day}/1/answer", json={"answer": "abc"})).status_code == 422
    assert (await client.post(f"/api/pm-drill/{day}/9/answer", json={"answer": "1"})).status_code == 404
    assert (await client.get("/api/pm-drill/today")).json()["attempted"] == 1


def test_pm_drill_answer_keys_are_self_consistent():
    for topic in pmdrill.TOPICS:
        for i in range(60):
            p = pmdrill.problem(date(2026, 1, 1) + timedelta(days=i), i % 5, topic)
            assert pmdrill.is_correct(p, p.answer) and p.prompt and p.solution and "$" not in p.prompt
    assert pmdrill.unlocked_topics(1) == ["comm-channels", "roi", "critical-path", "total-float"]   # level 1 previews scheduling
    assert "npv" in pmdrill.unlocked_topics(19) and "wsjf" not in pmdrill.unlocked_topics(8)
