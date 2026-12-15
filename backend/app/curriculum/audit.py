"""Phase 0 content audit (docs/REFACTOR_PLAN.md, section 5): inventory, automated pre-screen (R0), the sampled human
review queue, and recording verdicts. Nothing here changes or deletes lesson content, and nothing locks the learner:
content carries a review status (legacy_unreviewed -> unreviewed / flagged -> reviewed) that the app shows as a badge.

Review levels:
  R0  automated: independent solver passes and structure checks, run by `python -m app.cli audit-prescreen`.
  R1  the learner: clarity, scenario realism, their own appeals.
  R2  an outside reviewer (3-5 h/week): correctness, on the sampled queue at /audit.
"""
from __future__ import annotations

import random
from collections import defaultdict

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.config import Settings
from app.curriculum import ops
from app.db import get_pool

QUIZ_SAMPLE, QUIZ_MIN = 0.10, 2      # quiz items per level, besides every flagged one
CODE_SAMPLE = 0.20                   # unfinished code tasks per level, besides flagged ones
EXAM_SAMPLE, EXAM_MIN = 0.20, 3      # past level-exam items per level
CHECKLISTS = {
    "quiz_item": ["exactly one option is correct and unambiguous", "distractors are wrong but plausible",
                  "answerable from the reading at this level", "the explanation is correct", "no idea from a later level is needed"],
    "exam_item": ["exactly one option is correct and unambiguous", "distractors are wrong but plausible",
                  "fits the level's topics", "the explanation is correct"],
    "rubric": ["each criterion is observable in a submission", "must-pass criteria are really essential",
               "a weak answer would fail it, a strong one pass", "nothing important is missing"],
    "reading": ["no false statements (list them in notes)", "worked examples and numbers are correct", "every term is defined",
                "the lecture-hall sentence matches the source", "project management: nothing legal/contractual/financial presented as universal"],
    "code_task": ["the spec is unambiguous", "tests check behaviour, not one implementation", "the reference solution is correct",
                  "it fits in the stated time"],
}


# ----------------------------------------------------------------------------------------------- inventory
def inventory() -> list[dict]:
    """Per track and level: what exists and how much of it is reviewed. Read-only."""
    with get_pool().connection() as conn:
        rows = conn.execute("""
            select b.track, b.level, count(distinct b.id) as lessons,
                   count(distinct b.id) filter (where b.completed_at is null) as unfinished,
                   coalesce(sum(jsonb_array_length(t.quiz)) filter (where t.kind = 'reading' and t.quiz is not null), 0) as quiz_items,
                   count(*) filter (where t.kind = 'hands_on' and t.completed_at is null and t.evaluation_rubric is not null
                                    and t.evaluation_rubric::text like '%%"must_pass": true%%') as open_must_pass_rubrics,
                   count(*) filter (where t.kind = 'hands_on' and t.acceptance_tests is not null) as code_tasks_with_tests,
                   count(*) filter (where t.kind = 'hands_on' and t.acceptance_tests is null) as tasks_rubric_only,
                   count(distinct b.id) filter (where b.review_status = 'reviewed') as reviewed,
                   count(distinct b.id) filter (where b.review_status = 'flagged') as flagged
            from daily_briefings b join daily_tasks t on t.briefing_id = b.id
            where b.level is not null group by b.track, b.level order by b.track, b.level""").fetchall()
        exams = conn.execute("""select level, count(*) as exams, sum(total) as items from exams where kind = 'level' group by level""").fetchall()
    by_level = {e["level"]: e for e in exams}
    out = [dict(r) | {"past_exam_items": int((by_level.get(r["level"]) or {}).get("items") or 0) if r["track"] == "ai" else 0} for r in rows]
    ops.event("audit_inventory", "ok", detail={"levels": len(out), "lessons": sum(r["lessons"] for r in out)})
    return out


# ----------------------------------------------------------------------------------------------- R0 pre-screen
class QuizSolve(BaseModel):
    answers: list[int] = Field(description="For each question in order, the index (0-3) of the option you think is correct")


SOLVER_SYSTEM = """\
You are an expert taking a short multiple-choice quiz about a lesson. Read the lesson, then answer every question with
the index (0-3) of the single best option. If a question is ambiguous or has no correct option, still pick the best one.
Return exactly one answer per question, in order."""


def _solve(llm, settings: Settings, chapter: str, quiz: list[dict], model: str | None) -> list[int] | None:
    qs = "\n".join(f"Q{i + 1}. {q['question']}\n" + "\n".join(f"  {j}) {o}" for j, o in enumerate(q["options"])) for i, q in enumerate(quiz))
    try:
        out = llm.generate(system=SOLVER_SYSTEM, user=f"<lesson>\n{chapter[:12000]}\n</lesson>\n\n<quiz>\n{qs}\n</quiz>",
                           output_model=QuizSolve, grounding=None, model=model or None, temperature=0.0,
                           check=lambda r: [] if len(r.answers) == len(quiz) and all(0 <= a <= 3 for a in r.answers)
                           else [f"give exactly {len(quiz)} answers, each 0-3"])
        return out.answers
    except Exception:  # noqa: BLE001 - one failed solver pass makes the item inconclusive, not wrong
        return None


def rubric_problems(rubric: dict | None) -> list[str]:
    if not rubric:
        return ["no rubric"]
    crit = rubric.get("criteria") or []
    problems = []
    if not 2 <= len(crit) <= 4:
        problems.append(f"{len(crit)} criteria (want 2-4)")
    if not any(c.get("must_pass") for c in crit):
        problems.append("no must-pass criterion")
    if sum(c.get("max_points", 0) for c in crit) < 6:
        problems.append("max points sum below 6")
    if any(len((c.get("description") or "").split()) < 5 for c in crit):
        problems.append("a criterion description is too vague to observe")
    return problems


def _review(conn, artifact_type: str, artifact_id: str, verdict: str, checklist: dict, notes: str | None = None) -> None:
    conn.execute("""insert into content_reviews (artifact_type, artifact_id, reviewer, reviewer_role, verdict, checklist, notes)
                    values (%s,%s,'r0-prescreen','R0',%s,%s,%s)""", (artifact_type, artifact_id, verdict, Jsonb(checklist), notes))


def prescreen(llm, settings: Settings, *, limit: int = 20, solvers: int = 3) -> dict:
    """R0 on unfinished lessons not yet pre-screened: each quiz is answered by `solvers` independent passes (alternating
    the writer's and the solver model); an item is FLAGGED when any pass disagrees with the stored key. Rubrics get a
    structure check. The lesson's review_status becomes 'flagged' or 'unreviewed' (R0-clean, no human yet)."""
    with get_pool().connection() as conn:
        lessons = conn.execute("""
            select b.id, b.track, b.level from daily_briefings b
            where b.level is not null and b.completed_at is null and b.review_status = 'legacy_unreviewed'
            order by b.day limit %s""", (limit,)).fetchall()
    models = [settings.claude_code_solver_model or None, settings.claude_code_model or None]
    summary = {"lessons": 0, "quiz_items": 0, "quiz_flagged": 0, "rubrics_flagged": 0}
    for b in lessons:
        with get_pool().connection() as conn:
            tasks = conn.execute("select id, kind, quiz, reading_content, evaluation_rubric from daily_tasks where briefing_id = %s",
                                 (b["id"],)).fetchall()
        flagged = False
        results = []
        for t in tasks:
            if t["kind"] == "reading" and t["quiz"]:
                runs = [_solve(llm, settings, t["reading_content"] or "", t["quiz"], models[i % 2]) for i in range(solvers)]
                for i, q in enumerate(t["quiz"]):
                    picks = [r[i] for r in runs if r is not None]
                    bad = len(picks) < solvers or any(p != q["answer"] for p in picks)
                    results.append(("quiz_item", f"{t['id']}#{i}", "flag" if bad else "approve",
                                    {"key": q["answer"], "solver_answers": picks, "solvers": solvers}))
                    summary["quiz_items"] += 1
                    summary["quiz_flagged"] += bad
                    flagged |= bad
            if t["kind"] == "hands_on":
                probs = rubric_problems(t["evaluation_rubric"])
                results.append(("rubric", str(t["id"]), "flag" if probs else "approve", {"problems": probs}))
                summary["rubrics_flagged"] += bool(probs)
                flagged |= bool(probs)
        with get_pool().connection() as conn:
            for r in results:
                _review(conn, *r)
            conn.execute("update daily_briefings set review_status = %s where id = %s", ("flagged" if flagged else "unreviewed", b["id"]))
        summary["lessons"] += 1
    ops.event("audit_prescreen", "ok", detail=summary)
    return summary


# ----------------------------------------------------------------------------------------------- the human queue
def queue(seed: int = 0) -> list[dict]:
    """What the outside reviewer (R2) should look at, by the sampling rules: every R0 flag, every open must-pass rubric,
    a sample of quiz items, one reading per level, a sample of code tasks and of past exam items. Items that already
    have an R1/R2 verdict are left out. Deterministic for a given seed, so the list does not reshuffle between visits."""
    rng = random.Random(seed)
    with get_pool().connection() as conn:
        done = {(r["artifact_type"], r["artifact_id"]) for r in conn.execute(
            "select artifact_type, artifact_id from content_reviews where reviewer_role in ('R1','R2')").fetchall()}
        flags = conn.execute("""select distinct on (artifact_type, artifact_id) artifact_type, artifact_id, checklist
                                from content_reviews where reviewer_role = 'R0' and verdict = 'flag'""").fetchall()
        tasks = conn.execute("""
            select t.id, t.kind, t.quiz, t.evaluation_rubric, t.acceptance_tests is not null as has_tests, t.completed_at,
                   b.track, b.level, b.day from daily_tasks t join daily_briefings b on b.id = t.briefing_id
            where b.level is not null order by b.day, t.kind""").fetchall()
        exams = conn.execute("select id, level, questions from exams where kind = 'level' order by created_at").fetchall()
    items: list[dict] = [{"type": f["artifact_type"], "id": f["artifact_id"], "why": "flagged by the automated pre-screen",
                          "r0": f["checklist"]} for f in flags]
    per_level: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for t in tasks:
        key = (t["track"], t["level"])
        if t["kind"] == "reading":
            per_level[key]["reading"].append(str(t["id"]))
            for i in range(len(t["quiz"] or [])):
                per_level[key]["quiz_item"].append(f"{t['id']}#{i}")
        elif t["kind"] == "hands_on" and t["completed_at"] is None:
            if any(c.get("must_pass") for c in (t["evaluation_rubric"] or {}).get("criteria", [])):
                items.append({"type": "rubric", "id": str(t["id"]), "why": "open task with a must-pass criterion (100% rule)"})
            if t["has_tests"]:
                per_level[key]["code_task"].append(str(t["id"]))
    for e in exams:
        for i in range(len(e["questions"] or [])):
            per_level[("ai", e["level"])]["exam_item"].append(f"{e['id']}#{i}")
    for key, kinds in sorted(per_level.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
        for kind, ids, frac, minimum in (("quiz_item", kinds["quiz_item"], QUIZ_SAMPLE, QUIZ_MIN), ("code_task", kinds["code_task"], CODE_SAMPLE, 1),
                                         ("exam_item", kinds["exam_item"], EXAM_SAMPLE, EXAM_MIN), ("reading", kinds["reading"], 0, 1)):
            if ids:
                n = min(len(ids), max(minimum, round(frac * len(ids))))
                items += [{"type": kind, "id": i, "why": f"sample, {key[0]} level {key[1]}"} for i in rng.sample(ids, n)]
    seen, out = set(), []
    for it in items:
        k = (it["type"], it["id"])
        if k not in seen and k not in done:
            seen.add(k)
            out.append(it | {"checklist": CHECKLISTS[it["type"]]})
    return out


def item_content(artifact_type: str, artifact_id: str) -> dict:
    """What the reviewer needs to see for one queue item (the answer key included: reviewers check it)."""
    base, _, idx = artifact_id.partition("#")
    with get_pool().connection() as conn:
        if artifact_type == "exam_item":
            e = conn.execute("select level, questions from exams where id = %s", (base,)).fetchone()
            return {"level": e["level"], "question": e["questions"][int(idx)]} if e else {}
        t = conn.execute("""select t.kind, t.title, t.quiz, t.reading_content, t.evaluation_rubric, t.acceptance_tests, t.reference_solution,
                                   b.payload->'hands_on_task' as spec, b.track, b.level from daily_tasks t
                            join daily_briefings b on b.id = t.briefing_id where t.id = %s""", (base,)).fetchone()
    if not t:
        return {}
    head = {"track": t["track"], "level": t["level"], "title": t["title"]}
    if artifact_type == "quiz_item":
        return head | {"question": t["quiz"][int(idx)], "reading": t["reading_content"]}
    if artifact_type == "reading":
        return head | {"reading": t["reading_content"]}
    if artifact_type == "rubric":
        return head | {"rubric": t["evaluation_rubric"], "spec": t["spec"]}
    return head | {"spec": t["spec"], "tests": t["acceptance_tests"], "reference_solution": t["reference_solution"]}


def record(artifact_type: str, artifact_id: str, *, reviewer: str, role: str, verdict: str, checklist: dict, notes: str | None,
           minutes: int | None) -> dict:
    """Store a human verdict. A lesson becomes 'reviewed' once none of its R0 flags is left without a human verdict."""
    base = artifact_id.partition("#")[0]
    with get_pool().connection() as conn:
        conn.execute("""insert into content_reviews (artifact_type, artifact_id, reviewer, reviewer_role, verdict, checklist, notes, minutes)
                        values (%s,%s,%s,%s,%s,%s,%s,%s)""", (artifact_type, artifact_id, reviewer, role, verdict, Jsonb(checklist), notes, minutes))
        if artifact_type != "exam_item":
            b = conn.execute("select briefing_id from daily_tasks where id = %s", (base,)).fetchone()
            if b:
                if verdict == "approve":
                    conn.execute("update daily_tasks set reviewed_by = %s, reviewed_at = now() where id = %s", (reviewer, base))
                open_flags = conn.execute("""
                    select count(*) as n from content_reviews r
                    where r.reviewer_role = 'R0' and r.verdict = 'flag'
                      and split_part(r.artifact_id, '#', 1) in (select id::text from daily_tasks where briefing_id = %s)
                      and not exists (select 1 from content_reviews h where h.artifact_type = r.artifact_type and h.artifact_id = r.artifact_id
                                      and h.reviewer_role in ('R1','R2') and h.verdict = 'approve')""", (b["briefing_id"],)).fetchone()["n"]
                rejected = verdict in ("reject", "fix")
                conn.execute("update daily_briefings set review_status = %s where id = %s",
                             ("flagged" if rejected or open_flags else "reviewed", b["briefing_id"]))
    return {"recorded": True}
