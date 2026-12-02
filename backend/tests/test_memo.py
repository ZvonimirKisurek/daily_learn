"""The learner-written memo that replaced the AI essay: code rules, two-pass advisory grading, and the lesson flow."""
import psycopg
import pytest

from app.config import Settings
from app.curriculum import generators, memo
from app.curriculum.schemas import Rubric
from app.api.deps import get_llm
from tests.factories import evaluation_dict
from tests.test_api import GOOD_SUBMISSION, PYTEST_PASS, TODAY, answer_key, client, task_ids  # noqa: F401 - fixture
from tests.test_integration_db import FakeEmbedder, FakeLLM, seed_articles

WORDS = ("We should call a hosted API for the first year instead of fine-tuning our own model, because our ticket volume is "
         "small and changing fast [1]. Fine-tuning would cost about two engineer-months plus GPU time, and the article shows "
         "most teams only beat a strong prompted model after thousands of labelled examples [2]. The trade-off is vendor "
         "lock-in and a per-call price that grows with volume: at roughly ten times today's tickets the API bill would pass the "
         "cost of hosting our own model, so we will revisit when monthly volume crosses that line or when latency becomes a "
         "complaint. Risk: data leaves our servers, so we will strip personal data before every call and sign the provider's "
         "data agreement. Until then we put the saved engineering time into an evaluation set of two hundred real tickets, "
         "which we need either way, and which tells us exactly when a smaller fine-tuned model would start to win for us.")


def test_code_rules_decide_whether_a_memo_is_accepted():
    assert 150 <= memo.words(WORDS) <= 250 and memo.check(WORDS, 2) == []
    assert "words" in memo.check("Too short [1].", 2)[0]
    assert any("no article [3]" in p for p in memo.check(WORDS + " [3]", 2))
    assert any("cite at least one" in p for p in memo.check(WORDS.replace("[1]", "").replace("[2]", ""), 2))


def _pass(points: dict) -> dict:
    d = evaluation_dict(memo.RUBRIC)
    for c in d["criteria"]:
        c["points"] = points[c["criterion"]]
    from app.curriculum.schemas import CriterionResult, compute_grade
    d["score"], d["passed"] = compute_grade(Rubric.model_validate(memo.RUBRIC), [CriterionResult.model_validate(c) for c in d["criteria"]])
    return d


def test_two_passes_combine_strictly_and_flag_disagreement():
    full = {"Clear position": 3, "Uses the evidence": 3, "Trade-off and risk": 4}
    weak = {"Clear position": 3, "Uses the evidence": 1, "Trade-off and risk": 1}
    agree = memo.combine([_pass(full), _pass(full)])
    assert agree["score"] == 10 and agree["passed"] and agree["agreed"] and not agree["provisional"] and agree["autofail"] == []
    split = memo.combine([_pass(full), _pass(weak)])
    assert split["provisional"] and not split["passed"]                               # each criterion takes the LOWER reading
    assert split["autofail"] == ["no trade-off, cost or risk named"]
    assert split["pass_scores"] == [10, 5]


class SplitGrader(FakeLLM):
    """First grading pass full marks, second pass weak: the passes disagree."""
    calls = 0

    def generate(self, *, system, user, output_model, grounding, **kw):
        if output_model.__name__ != "TaskEvaluationSchema":
            return super().generate(system=system, user=user, output_model=output_model, grounding=grounding, **kw)
        SplitGrader.calls += 1
        d = evaluation_dict(memo.RUBRIC, full=SplitGrader.calls % 2 == 1)
        return output_model.model_validate(d, context=grounding)


class DownGrader(FakeLLM):
    def generate(self, *, output_model, **kw):
        if output_model.__name__ == "TaskEvaluationSchema":
            from app.curriculum.errors import LLMError
            raise LLMError("grader down")
        return super().generate(output_model=output_model, **kw)


def make_memo_lesson():
    from app.db import get_pool
    with get_pool().connection() as conn:
        conn.execute("update learner_progress set current_level = 1")
    s = Settings(timezone="UTC", min_candidates=10, prompt_article_count=20, learner_memo=True)
    generators.generate_daily_briefing(day=TODAY, llm=FakeLLM(), embedder=FakeEmbedder(), settings=s)


async def _finish_quiz_and_lab(client, db, ids):  # noqa: F811
    assert (await client.post(f"/api/tasks/{ids['reading']}/quiz", json={"answers": answer_key(db)})).json()["passed"]
    assert (await client.post(f"/api/tasks/{ids['hands_on']}/submit", json={"submission": GOOD_SUBMISSION, "test_output": PYTEST_PASS})).json()["passed"]


@pytest.mark.integration
async def test_the_memo_completes_the_lesson_and_its_grade_is_advisory(client, db):  # noqa: F811
    seed_articles()
    make_memo_lesson()
    ids = task_ids(db)
    brief = (await client.get("/api/today")).json()["briefing"]["payload"]["market_insight"]
    assert brief["memo"] and brief["body"] is None and len(brief["evidence"]) >= 1
    with psycopg.connect(db) as conn:
        assert conn.execute("select evaluation_rubric from daily_tasks where kind='insight'").fetchone()[0] == memo.RUBRIC
    r = await client.post(f"/api/tasks/{ids['insight']}/complete")
    assert r.status_code == 409 and "memo" in r.json()["detail"]                        # no ticking it off
    r = await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": WORDS})
    assert r.status_code == 409 and "quiz" in r.json()["detail"]                        # order inside the lesson
    await _finish_quiz_and_lab(client, db, ids)
    n = len(brief["evidence"])
    r = await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": "We should do it [1] because it is good."})
    assert r.status_code == 422 and "words" in r.json()["detail"]
    r = await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": WORDS + f" [{n + 1}]"})
    assert r.status_code == 422 and f"no article [{n + 1}]" in r.json()["detail"]
    text = WORDS if n >= 2 else WORDS.replace("[2]", "[1]")
    client.app.dependency_overrides[get_llm] = lambda: SplitGrader()
    out = (await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": text})).json()
    assert out["briefing_completed"] and out["evaluation"]["provisional"] and not out["evaluation"]["passed"]
    assert out["xp"] == 5 + out["evaluation"]["score"] + 10                                # memo XP + the lesson bonus, even if not passed
    with psycopg.connect(db) as conn:
        row = conn.execute("select user_submission, points_awarded, evaluation_result->>'provisional' from daily_tasks where kind='insight'").fetchone()
    assert row[0] == text and row[1] > 0.1 and row[2] == "true"                         # memo weight 0.25, not the old 0.05
    r = await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": text})
    assert r.status_code == 409


@pytest.mark.integration
async def test_a_memo_still_counts_when_the_grader_is_down(client, db):  # noqa: F811
    seed_articles()
    make_memo_lesson()
    ids = task_ids(db)
    await _finish_quiz_and_lab(client, db, ids)
    n = len((await client.get("/api/today")).json()["briefing"]["payload"]["market_insight"]["evidence"])
    client.app.dependency_overrides[get_llm] = lambda: DownGrader()
    out = (await client.post(f"/api/tasks/{ids['insight']}/memo", json={"memo": WORDS if n >= 2 else WORDS.replace("[2]", "[1]")})).json()
    assert out["evaluation"] is None and out["briefing_completed"] and out["xp"] == 5 + 10
