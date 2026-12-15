"""Mastery-loop endpoints: spaced review, the weekly retrospective, the math drill, and the dashboard summary.

The loop, in one picture:

    chapter / week / primary source ──► review cards ──► Review (answer from memory) ──► SM-2 schedule ──► due again later
                                                                                        │
    overdue cards or a missing retrospective ──────────────────────► 423 on new tasks ◄─┘   (the gate)
    retrospective (evidence per milestone + decision) ──► next week's planner prompt     (the feedback)
    math drill (generated + graded by code) ──► math-foundations skill, missed topics resurface
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

import openai
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool

from app.api.deps import Cfg, Conn, Pool, get_llm, require_token
from app.api.schemas import (
    CatchupItem,
    GradeIn,
    GradeOut,
    MasteryOut,
    MathAnswerIn,
    MathAnswerOut,
    MathDrillOut,
    RecallIn,
    RecallOut,
    RetroIn,
    RetroOut,
    ReviewCardOut,
    ReviewQuizAnswerIn,
    ReviewQuizAnswerOut,
    ReviewQuizOut,
    ReviewReferenceOut,
    SuspendIn,
)
from app.curriculum import prompts
from app.curriculum.errors import LLMBudgetExceeded, LLMError
from app.curriculum.schemas import GroundingContext, RecallCheck, RecallQuiz
from app.mastery import queries as mq
from app.mastery import quiz as quizmod
from app.mastery import srs

MIN_ANSWER_CHARS = 3  # same floor as RecallIn

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


def _today(cfg) -> date:
    return datetime.now(ZoneInfo(cfg.timezone)).date()


def _raise(exc: mq.Rejected):
    raise HTTPException(exc.status, exc.detail) from None


@router.get("/mastery", response_model=MasteryOut)
async def mastery(conn: Conn, cfg: Cfg):
    """One round trip for the dashboard: reviews due, the gate (and why), last week's retro, today's math."""
    return await mq.status(conn, cfg, _today(cfg))


@router.get("/catchup", response_model=list[CatchupItem])
async def catchup(conn: Conn, cfg: Cfg):
    """Lessons you did not finish in the last CATCHUP_DAYS days. They stay doable (late) until `expires_on`."""
    return await mq.catchup(conn, _today(cfg), cfg.catchup_days)


# ------------------------------------------------------------------------------------------------ reviews
@router.get("/reviews", response_model=list[ReviewCardOut])
async def reviews_due(conn: Conn, cfg: Cfg, limit: Annotated[int | None, Query(ge=1, le=100)] = None,
                      track: Annotated[str | None, Query(pattern="^(ai|pm)$", description="only this path's cards")] = None):
    """Cards due today or earlier, oldest first, at most REVIEW_DAILY_LIMIT different cards a day. The reference text is
    NOT included: answer first, then compare."""
    return await mq.due_cards(conn, _today(cfg), limit or cfg.review_batch_limit, cfg.review_daily_limit, track)


@router.get("/reviews/{card_id}/reference", response_model=ReviewReferenceOut)
async def review_reference(card_id: UUID, conn: Conn):
    row = await mq.card(conn, card_id, with_context=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    return {"id": row["id"], "context": row["context"]}


@router.post("/reviews/{card_id}/check", response_model=RecallOut)
async def review_check(card_id: UUID, body: RecallIn, pool: Pool, cfg: Cfg, llm: Annotated[object, Depends(get_llm)]):
    """Optional AI check of an answer written from memory, judged against the card's reference. Schedules nothing:
    the learner then grades (and may override the suggestion). The LLM call holds no DB connection."""
    async with pool.connection() as conn:
        row = await mq.card(conn, card_id, with_context=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    try:
        out: RecallCheck = await run_in_threadpool(
            llm.generate, system=prompts.RECALL_SYSTEM, user=prompts.build_recall_prompt(row["prompt"], row["context"], body.answer),
            output_model=RecallCheck, grounding=GroundingContext(frozenset(), frozenset()), temperature=cfg.temp_recall)
    except LLMBudgetExceeded as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"AI budget reached: {exc}. Grade yourself against the reference instead.") from None
    except (LLMError, openai.OpenAIError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"the checker failed ({exc.__class__.__name__}); grade yourself against the reference") from None
    return {**out.model_dump(), "suggested_grade": srs.grade_from_verdict(out.verdict)}


async def _quiz(pool, cfg, llm, card_id: UUID) -> tuple[dict, dict]:
    """(card row, quiz dict): the cached quiz, or a freshly generated one (cached when migration 27 is applied)."""
    async with pool.connection() as conn:
        row = await mq.card(conn, card_id, with_context=True)
        try:
            quiz = await mq.cached_quiz(conn, card_id) if row else None
        except mq.Rejected as exc:
            _raise(exc)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    if quiz is None:
        try:
            out: RecallQuiz = await run_in_threadpool(
                llm.generate, system=prompts.QUIZ_SYSTEM, user=prompts.build_quiz_prompt(row["prompt"], row["context"]),
                output_model=RecallQuiz, grounding=GroundingContext(frozenset(), frozenset()), temperature=cfg.temp_quiz)
        except LLMBudgetExceeded as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"AI budget reached: {exc}. Answer in your own words instead.") from None
        except (LLMError, openai.OpenAIError) as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"could not write the quiz ({exc.__class__.__name__}); answer in your own words") from None
        async with pool.connection() as conn:
            await mq.save_quiz(conn, card_id, quizmod.normalise(out.model_dump()))
            quiz = await mq.cached_quiz(conn, card_id)  # a concurrent request may have saved first: use the stored one
    return row, quiz


@router.get("/reviews/{card_id}/quiz", response_model=ReviewQuizOut)
async def review_quiz(card_id: UUID, pool: Pool, cfg: Cfg, llm: Annotated[object, Depends(get_llm)]):
    """One question for this card: pick one, true/false, select all, match pairs, or write it. The kind rotates with
    every review, so a card you missed comes back as a different question. The answer is not sent."""
    _, quiz = await _quiz(pool, cfg, llm, card_id)
    async with pool.connection() as conn:
        variant = quizmod.variant_for(card_id, await mq.review_count(conn, card_id), len(quiz["items"]))
    return quizmod.public(quiz["items"][variant], card_id, variant)


@router.post("/reviews/{card_id}/quiz", response_model=ReviewQuizAnswerOut)
async def review_quiz_answer(card_id: UUID, body: ReviewQuizAnswerIn, pool: Pool, cfg: Cfg, llm: Annotated[object, Depends(get_llm)]):
    """Mark the answer and schedule the card: perfect = good (3); passed but not perfect = hard (2); else again (1, back
    this round). Select-all passes at 75% of options right. A written answer passes if accepted or close (another form
    of the word, a looser typo); otherwise the AI judges meaning against the source, and "partial" passes too."""
    row, quiz = await _quiz(pool, cfg, llm, card_id)
    if body.variant >= len(quiz["items"]):
        raise HTTPException(422, "no such question")
    item = quiz["items"][body.variant]
    try:
        score, answers, logged = quizmod.mark(item, card_id, body.variant, body.choices, body.text)
    except quizmod.BadAnswer as exc:
        raise HTTPException(422, str(exc)) from None
    feedback = None
    if score is None:  # a written answer that is neither accepted nor close: let the AI judge meaning
        reference = f"{row['context']}\n\nAccepted answers: {', '.join(item['accepted'])}"
        try:
            check: RecallCheck = await run_in_threadpool(
                llm.generate, system=prompts.RECALL_SYSTEM, user=prompts.build_recall_prompt(item["question"], reference, body.text),
                output_model=RecallCheck, grounding=GroundingContext(frozenset(), frozenset()), temperature=cfg.temp_recall)
            score, feedback = {"correct": 1.0, "partial": quizmod.CLOSE, "incorrect": 0.0}[check.verdict], check.feedback
        except (LLMBudgetExceeded, LLMError, openai.OpenAIError):
            score = 0.0  # no judge available: only accepted or close spellings count
    correct, grade = quizmod.passed(item["kind"], score), quizmod.grade_for(item["kind"], score)
    async with pool.connection() as conn:
        out = await mq.grade_card(conn, card_id, grade, f"[quiz {item['kind']}] {logged}",
                                  {"quiz": item, "choices": body.choices, "text": body.text, "score": score, "correct": correct}, _today(cfg),
                                  cfg.review_daily_limit)
    return {"correct": correct, "answers": answers, "accepted": item["accepted"], "explanation": item["explanation"],
            "feedback": feedback, "grade": grade, "next_due": out["next_due"], "remaining_due": out["remaining_due"]}


@router.post("/reviews/{card_id}/grade", response_model=GradeOut)
async def review_grade(card_id: UUID, body: GradeIn, conn: Conn, cfg: Cfg):
    """Record one review and schedule the next (SM-2). Grading the same card twice in a day simply reschedules it.

    Recall is enforced, not optional: anything above "again" needs an answer written from memory, and when the AI checked
    that answer the grade can be at most one step above its verdict (so "partial" can never become "easy")."""
    if body.grade > 1 and len(body.answer.strip()) < MIN_ANSWER_CHARS:
        raise HTTPException(422, "write your answer from memory first; with no answer the only grade is 'again'")
    verdict = (body.feedback or {}).get("verdict")
    if verdict in ("correct", "partial", "incorrect") and body.grade > srs.grade_from_verdict(verdict) + 1:
        raise HTTPException(422, f"the check judged this answer '{verdict}'; that grade is too generous")
    out = await mq.grade_card(conn, card_id, body.grade, body.answer, body.feedback, _today(cfg), cfg.review_daily_limit)
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    return out


@router.post("/reviews/{card_id}/suspend", response_model=ReviewCardOut)
async def review_suspend(card_id: UUID, body: SuspendIn, conn: Conn):
    """For a badly-worded or duplicate card. Suspended cards are never due and never gate anything."""
    row = await mq.suspend_card(conn, card_id, body.suspended)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "card not found")
    return row


# ------------------------------------------------------------------------------------------------ retrospective
def _monday(d: date) -> date:
    if d.weekday() != 0:
        raise HTTPException(422, "week_start must be a Monday (YYYY-MM-DD)")
    return d


@router.get("/retro/{week_start}", response_model=RetroOut)
async def retro_get(week_start: date, conn: Conn, cfg: Cfg):
    return await mq.retro_view(conn, cfg, _monday(week_start), _today(cfg))


@router.put("/retro/{week_start}", response_model=RetroOut)
async def retro_put(week_start: date, body: RetroIn, conn: Conn, cfg: Cfg):
    """Submit the weekly retrospective (once). Requires: the week is over (Sunday or later), every teach-back question
    answered in Review, evidence for every milestone, and on a quarter's last week the public artifact's link."""
    try:
        return await mq.submit_retro(conn, cfg, _monday(week_start), _today(cfg), body.model_dump())
    except mq.Rejected as exc:
        _raise(exc)


# ------------------------------------------------------------------------------------------------ math drill
@router.get("/math/today", response_model=MathDrillOut)
async def math_today(conn: Conn, cfg: Cfg):
    return await mq.math_drill(conn, cfg, _today(cfg))


@router.post("/math/{day}/{idx}/answer", response_model=MathAnswerOut)
async def math_answer(day: date, idx: int, body: MathAnswerIn, conn: Conn, cfg: Cfg):
    """Graded by code against the exact answer. Only today's drill accepts answers; only the first attempt counts."""
    if day != _today(cfg):
        raise HTTPException(status.HTTP_409_CONFLICT, "only today's drill accepts answers")
    try:
        return await mq.answer_math(conn, cfg, day, idx, body.answer)
    except mq.Rejected as exc:
        _raise(exc)
