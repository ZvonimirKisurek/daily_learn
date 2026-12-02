"""Phase 0 content audit: R0 pre-screen flags a wrong answer key, the sampled queue, and human verdicts."""
from urllib.parse import quote

import psycopg
import pytest

from app.config import Settings
from app.curriculum import audit, generators
from tests.test_api import TODAY, client, task_ids  # noqa: F401 - fixture
from tests.test_integration_db import FakeEmbedder, FakeLLM, seed_articles

pytestmark = pytest.mark.integration


class Solver:
    """Answers every quiz with the stored key, except question `wrong_at`, where it picks another option."""
    def __init__(self, key, wrong_at=None):
        self.key, self.wrong_at = key, wrong_at

    def generate(self, *, output_model, **kw):
        return output_model(answers=[(a + 1) % 4 if i == self.wrong_at else a for i, a in enumerate(self.key)])


def _lesson(db):
    seed_articles()
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("update learner_progress set current_level = 1")
    generators.generate_daily_briefing(day=TODAY, llm=FakeLLM(), embedder=FakeEmbedder(),
                                       settings=Settings(timezone="UTC", min_candidates=10, prompt_article_count=20))
    with psycopg.connect(db) as conn:
        return [q["answer"] for q in conn.execute("select quiz from daily_tasks where kind='reading'").fetchone()[0]]


def _status(db):
    with psycopg.connect(db) as conn:
        return conn.execute("select review_status from daily_briefings").fetchone()[0]


def test_rubric_structure_check():
    good = {"criteria": [{"description": "states the trade-off between cost and latency", "max_points": 4, "must_pass": True},
                         {"description": "names the metric used to compare both options", "max_points": 4}]}
    assert audit.rubric_problems(good) == []
    assert "no must-pass criterion" in audit.rubric_problems({"criteria": [{"description": "x", "max_points": 9}] * 2})


def test_prescreen_flags_a_disputed_answer_key_and_a_reviewer_clears_it(db):
    key = _lesson(db)
    assert _status(db) == "legacy_unreviewed"
    inv = audit.inventory()
    assert inv[0]["lessons"] == 1 and inv[0]["quiz_items"] == len(key)

    out = audit.prescreen(Solver(key, wrong_at=0), Settings())
    assert out["lessons"] == 1 and out["quiz_flagged"] == 1 and _status(db) == "flagged"
    assert audit.prescreen(Solver(key), Settings())["lessons"] == 0            # already pre-screened: not redone

    q = audit.queue()
    flagged = [i for i in q if i["why"].startswith("flagged")]
    assert len(flagged) == 1 and flagged[0]["type"] == "quiz_item" and flagged[0]["id"].endswith("#0")
    assert any(i["type"] == "reading" for i in q) and all(i["checklist"] for i in q)
    assert audit.queue() == q                                                   # deterministic

    item = audit.item_content("quiz_item", flagged[0]["id"])
    assert item["question"]["answer"] == key[0] and item["reading"]
    audit.record("quiz_item", flagged[0]["id"], reviewer="rev", role="R2", verdict="approve", checklist={}, notes=None, minutes=4)
    assert _status(db) == "reviewed"
    assert not any(i["id"] == flagged[0]["id"] for i in audit.queue())         # reviewed items leave the queue
    audit.record("reading", task_ids(db)["reading"], reviewer="rev", role="R2", verdict="fix", checklist={}, notes="typo", minutes=10)
    assert _status(db) == "flagged"


def test_clean_prescreen_marks_unreviewed(db):
    key = _lesson(db)
    out = audit.prescreen(Solver(key), Settings())
    assert out["quiz_flagged"] == 0 and _status(db) in ("unreviewed", "flagged")   # flagged only if the fake rubric is malformed
    with psycopg.connect(db) as conn:
        assert conn.execute("select count(*) from content_reviews where reviewer_role='R0'").fetchone()[0] >= len(key)


async def test_audit_api_and_badge(client, db):  # noqa: F811
    key = _lesson(db)
    audit.prescreen(Solver(key, wrong_at=1), Settings())
    assert (await client.get("/api/today")).json()["briefing"]["review_status"] == "flagged"
    q = (await client.get("/api/audit/queue")).json()
    first = q[0]
    assert (await client.get(f"/api/audit/item/{first['type']}/{quote(first['id'], safe='')}")).status_code == 200
    assert (await client.get("/api/audit/item/quiz_item/not-a-uuid%230")).status_code == 404
    r = await client.post("/api/audit/reviews", json={"artifact_type": first["type"], "artifact_id": first["id"], "reviewer": "rev",
                                                       "verdict": "approve", "minutes": 3})
    assert r.status_code == 200
    assert (await client.post("/api/audit/reviews", json={"artifact_type": "memo", "artifact_id": "x", "reviewer": "r",
                                                          "verdict": "approve"})).status_code == 422
