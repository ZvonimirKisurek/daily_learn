"""Code kata endpoints: the kata library (app/curriculum/katas.py) plus the learner's progress on each kata.

    GET  /api/katas                 every kata by level, with progress
    GET  /api/katas/{id}            task, why, Kotlin/Swift bridge, hints, starter, tests; the bug hunt (buggy file, bug
                                    report, failing test output); the solution after a pass
    POST /api/katas/{id}/submit     write mode: pasted `pytest -v` output -> parsed by code -> passed when every test passed
    POST /api/katas/{id}/debug      debug mode: marked line(s) + a fix prompt -> an AI applies only that -> tests decide
    POST /api/katas/{id}/reveal     show the solution now (a later pass then moves no skill points)

Write mode never calls a model. Debug mode calls one, as a literal editor only; the pass is decided by code (marked line,
patch size, the kata's tests in the sandbox). See app/curriculum/kata_debug.py.
Progress lives in kata_progress (migration 23) and kata_debug_attempts (migration 25). Until they are applied every page
still works; progress is just not kept.
"""
from __future__ import annotations

from typing import Annotated

import openai
import psycopg
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.api.deps import Cfg, Conn, Pool, get_llm, require_token
from app.api.schemas import (
    KataDebugIn,
    KataDebugResultOut,
    KataDetailOut,
    KataListOut,
    KataSubmitIn,
    KataSubmitOut,
)
from app.curriculum import kata_debug, katas, levels
from app.curriculum.errors import LLMBudgetExceeded, LLMError
from app.curriculum.skills import apply_delta, compute_delta
from app.mastery import pytest_report

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

_NO_TABLE = "Kata progress is not saved yet: apply migration 20261207000023_kata_progress.sql on the server."
_NO_DEBUG_TABLE = "Debug attempts are not saved yet: apply migration 20261209000025_kata_debug.sql on the server."


def _kata(kata_id: str) -> katas.Kata:
    k = katas.get(kata_id)
    if k is None:
        raise HTTPException(404, "no such kata")
    return k


async def _rows(conn: AsyncConnection, sql: str, args: tuple = ()) -> list[dict] | None:
    """The rows, or None when the table does not exist yet (the savepoint keeps the transaction usable)."""
    try:
        async with conn.transaction():
            return await (await conn.execute(sql, args)).fetchall()
    except psycopg.errors.UndefinedTable:
        return None


async def _progress_rows(conn: AsyncConnection) -> dict[str, dict] | None:
    rows = await _rows(conn, "select * from kata_progress")
    return None if rows is None else {r["kata_id"]: r for r in rows}


def _progress(row: dict | None) -> dict:
    if row is None:
        return {"attempts": 0, "passed": False, "passed_at": None, "solution_revealed": False, "last_report": None}
    return {"attempts": row["attempts"], "passed": row["passed_at"] is not None, "passed_at": row["passed_at"],
            "solution_revealed": row["solution_revealed_at"] is not None, "last_report": row["last_report"]}


def _summary(k: katas.Kata, row: dict | None) -> dict:
    return {"id": k.id, "title": k.spec.title, "debug_title": k.debug.spec.title if k.debug else None, "level": k.spec.level,
            "topic": katas.topic_label(k), "minutes": k.spec.minutes, "difficulty": k.spec.difficulty, "requires": k.spec.requires,
            "progress": _progress(row)}


def _solution(k: katas.Kata) -> dict:
    return {"path": k.module, "content": k.solution}


async def _lock_progress(conn: AsyncConnection, k: katas.Kata) -> dict:
    try:
        async with conn.transaction():
            await conn.execute("insert into kata_progress (kata_id) values (%s) on conflict do nothing", (k.id,))
            return await (await conn.execute("select * from kata_progress where kata_id = %s for update", (k.id,))).fetchone()
    except psycopg.errors.UndefinedTable:
        raise HTTPException(503, _NO_TABLE) from None


async def _award(conn: AsyncConnection, k: katas.Kata, prev: dict) -> tuple[float, dict | None]:
    """Skill points for the FIRST pass of a kata (either mode), unless the solution was opened before it."""
    if prev["passed_at"] is not None or prev["solution_revealed_at"] is not None:
        return 0.0, None
    slug = katas.skill_of(k)
    lvl = await (await conn.execute("select level from skills where slug = %s for update", (slug,))).fetchone()
    if lvl is None:
        return 0.0, None
    points = compute_delta("hands_on", k.spec.difficulty, float(lvl["level"]))
    new = apply_delta(float(lvl["level"]), points)
    await conn.execute("update skills set level = %s, updated_at = now() where slug = %s", (new, slug))
    await conn.execute("insert into skill_history (skill_id, level, delta) select id, %s, %s from skills where slug = %s", (new, points, slug))
    return points, {"slug": slug, "level": round(new, 3), "delta": points}


@router.get("/katas", response_model=KataListOut)
async def list_katas(conn: Conn):
    rows = await _progress_rows(conn)
    p = await (await conn.execute("select current_level from learner_progress where track = 'ai'")).fetchone()
    lad = levels.ladder("ai")
    by_level: dict[int, list] = {}
    for k in katas.all_katas():
        by_level.setdefault(k.spec.level, []).append(_summary(k, (rows or {}).get(k.id)))
    return {"current_level": p["current_level"] if p else None, "tracking": rows is not None,
            "levels": [{"level": i, "title": lad.level(i).title, "skill": lad.level(i).skill, "katas": ks} for i, ks in sorted(by_level.items())]}


async def _debug_view(conn: AsyncConnection, k: katas.Kata, prog: dict) -> dict | None:
    if k.debug is None:
        return None
    attempts = await _rows(conn, "select * from kata_debug_attempts where kata_id = %s order by created_at desc limit 5", (k.id,))
    done = prog["passed"] or prog["solution_revealed"]
    d = k.debug.spec
    return {"title": d.title, "symptom": d.symptom, "code": k.debug.code, "hints": d.hints, "max_marked_lines": kata_debug.MAX_MARKED_LINES,
            "failing_output": await run_in_threadpool(kata_debug.bug_output, k),
            "bug_lines": d.bug_lines if done else None, "explanation": d.explanation if done else None,
            "attempts": [{key: a[key] for key in ("created_at", "marked_lines", "prompt", "located", "applied", "note", "patch",
                                                  "changed_lines", "report", "passed")} for a in attempts or []]}


@router.get("/katas/{kata_id}", response_model=KataDetailOut)
async def kata_detail(kata_id: str, conn: Conn):
    k = _kata(kata_id)
    rows = await _progress_rows(conn)
    row = (rows or {}).get(k.id)
    prog = _progress(row)
    order = [x.id for x in katas.all_katas()]
    i = order.index(k.id)
    lv = levels.ladder("ai").level(k.spec.level)
    return {**_summary(k, row), "level_title": lv.title, "skill": lv.skill, "why": k.spec.why, "bridge": k.spec.bridge,
            "task": k.spec.task, "hints": k.spec.hints, "starter": {"path": k.module, "content": k.starter},
            "tests": {"path": k.test_path, "content": k.test_code}, "test_names": k.test_names,
            "install_command": k.install_command, "run_command": k.run_command,
            "solution": _solution(k) if prog["passed"] or prog["solution_revealed"] else None, "tracking": rows is not None,
            "prev_id": order[i - 1] if i > 0 else None, "next_id": order[i + 1] if i + 1 < len(order) else None,
            "debug": await _debug_view(conn, k, prog)}


@router.post("/katas/{kata_id}/submit", response_model=KataSubmitOut)
async def submit_kata(kata_id: str, body: KataSubmitIn, conn: Conn):
    k = _kata(kata_id)
    report = pytest_report.parse(body.test_output, k.test_names)
    if report["passed"] == 0 and not report["failed"]:
        raise HTTPException(422, f"No test results found. Run `{k.run_command}` and paste the whole output (it lists each test as PASSED or FAILED).")
    prev = await _lock_progress(conn, k)
    passed = report["all_passed"]
    first_pass = passed and prev["passed_at"] is None
    points, skill = await _award(conn, k, prev) if first_pass else (0.0, None)
    row = await (await conn.execute(
        "update kata_progress set attempts = attempts + 1, last_report = %s, updated_at = now(), points = points + %s, "
        "passed_at = case when %s then coalesce(passed_at, now()) else passed_at end where kata_id = %s returning *",
        (Jsonb(report), points, passed, k.id))).fetchone()
    prog = _progress(row)
    return {"passed": passed, "first_pass": first_pass, "report": report, "summary": pytest_report.describe(report),
            "progress": prog, "solution": _solution(k) if prog["passed"] or prog["solution_revealed"] else None, "skill": skill}


@router.post("/katas/{kata_id}/debug", response_model=KataDebugResultOut)
async def debug_kata(kata_id: str, body: KataDebugIn, pool: Pool, cfg: Cfg, llm: Annotated[object, Depends(get_llm)]):
    """Mark the bug, prompt the fix. The model call (10-40 s) runs with no database connection held."""
    k = _kata(kata_id)
    if k.debug is None:
        raise HTTPException(404, "this kata has no debug version yet")
    n_lines = len(k.debug.code.splitlines())
    marked = sorted(set(body.marked_lines))
    if any(not 1 <= n <= n_lines for n in marked):
        raise HTTPException(422, f"marked lines must be between 1 and {n_lines}")
    prompt = body.prompt.strip()
    if len(prompt) < kata_debug.MIN_PROMPT_CHARS:
        raise HTTPException(422, "Write the fix prompt: where the bug is, why it is wrong and what to change.")
    async with pool.connection() as conn:  # fail fast, before spending a model call, if the migrations are missing
        if await _rows(conn, "select 1 from kata_debug_attempts limit 0") is None:
            raise HTTPException(503, _NO_DEBUG_TABLE)
        if await _progress_rows(conn) is None:
            raise HTTPException(503, _NO_TABLE)

    try:
        fix = await run_in_threadpool(kata_debug.apply_fix, llm, cfg, k, prompt)
    except LLMBudgetExceeded as exc:
        raise HTTPException(503, f"AI budget reached: {exc}") from None
    except (LLMError, openai.OpenAIError) as exc:
        raise HTTPException(502, f"the AI editor failed ({exc.__class__.__name__}); nothing was saved. Try again") from None
    patch, changed = kata_debug.diff(k.debug.code, fix.code, k.module)
    applied = fix.applied and changed > 0
    too_big = changed > kata_debug.MAX_CHANGED_LINES
    report = None
    if applied:
        report, _ = await run_in_threadpool(kata_debug.run_tests, k, fix.code)
    located = kata_debug.located(k, marked)
    passed = bool(located and applied and not too_big and report and report["all_passed"])

    async with pool.connection() as conn:
        await conn.execute("insert into kata_debug_attempts (kata_id, marked_lines, prompt, located, applied, note, patch, changed_lines, report, passed) "
                           "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                           (k.id, marked, prompt, located, applied, fix.note, patch, changed, Jsonb(report) if report else None, passed))
        prev = await _lock_progress(conn, k)
        first_pass = passed and prev["passed_at"] is None
        points, skill = await _award(conn, k, prev) if first_pass else (0.0, None)
        row = await (await conn.execute(
            "update kata_progress set attempts = attempts + 1, updated_at = now(), points = points + %s, "
            "passed_at = case when %s then coalesce(passed_at, now()) else passed_at end where kata_id = %s returning *",
            (points, passed, k.id))).fetchone()
    prog = _progress(row)
    if not applied:
        summary = "Nothing was changed: " + fix.note
    elif too_big:
        summary = f"The change touched {changed} lines; a fix for this bug needs at most {kata_debug.MAX_CHANGED_LINES}. Be more specific."
    else:
        summary = pytest_report.describe(report)
    if applied and not located:
        summary += " The line(s) you marked are not where the bug is."
    done = prog["passed"] or prog["solution_revealed"]
    return {"passed": passed, "first_pass": first_pass, "located": located, "applied": applied, "note": fix.note, "patch": patch,
            "changed_lines": changed, "too_big": too_big, "report": report, "summary": summary, "progress": prog, "skill": skill,
            "explanation": k.debug.spec.explanation if done else None, "bug_lines": k.debug.spec.bug_lines if done else None,
            "solution": _solution(k) if done else None}


@router.post("/katas/{kata_id}/reveal", response_model=KataDetailOut)
async def reveal_solution(kata_id: str, conn: Conn):
    k = _kata(kata_id)
    try:
        async with conn.transaction():
            await conn.execute("insert into kata_progress (kata_id, solution_revealed_at) values (%s, now()) "
                               "on conflict (kata_id) do update set solution_revealed_at = coalesce(kata_progress.solution_revealed_at, now()), "
                               "updated_at = now()", (k.id,))
    except psycopg.errors.UndefinedTable:
        raise HTTPException(503, _NO_TABLE) from None
    return await kata_detail(kata_id, conn)
