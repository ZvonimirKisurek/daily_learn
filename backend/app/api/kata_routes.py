"""Code kata endpoints: the kata library (app/curriculum/katas.py) plus the learner's progress on each kata.

    GET  /api/katas                 every kata by level, with progress
    GET  /api/katas/{id}            task, why, Kotlin/Swift bridge, hints, starter file, test file (solution after a pass)
    POST /api/katas/{id}/submit     pasted `pytest -v` output -> parsed by code -> passed when every test passed
    POST /api/katas/{id}/reveal     show the solution now (a later pass then moves no skill points)

Grading is by code only: pytest_report.parse counts the tests by name. Nothing here calls a model.
Progress lives in kata_progress (migration 23). Until it is applied every page still works; progress is just not kept.
"""
from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.api.deps import Conn, require_token
from app.api.schemas import KataDetailOut, KataListOut, KataSubmitIn, KataSubmitOut
from app.curriculum import katas, levels
from app.curriculum.skills import apply_delta, compute_delta
from app.mastery import pytest_report

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

_NO_TABLE = "Kata progress is not saved yet: apply migration 20261207000023_kata_progress.sql on the server."


def _kata(kata_id: str) -> katas.Kata:
    k = katas.get(kata_id)
    if k is None:
        raise HTTPException(404, "no such kata")
    return k


async def _progress_rows(conn: AsyncConnection) -> dict[str, dict] | None:
    """kata_id -> row, or None when the table does not exist yet (the savepoint keeps the transaction usable)."""
    try:
        async with conn.transaction():
            rows = await (await conn.execute("select * from kata_progress")).fetchall()
    except psycopg.errors.UndefinedTable:
        return None
    return {r["kata_id"]: r for r in rows}


def _progress(row: dict | None) -> dict:
    if row is None:
        return {"attempts": 0, "passed": False, "passed_at": None, "solution_revealed": False, "last_report": None}
    return {"attempts": row["attempts"], "passed": row["passed_at"] is not None, "passed_at": row["passed_at"],
            "solution_revealed": row["solution_revealed_at"] is not None, "last_report": row["last_report"]}


def _summary(k: katas.Kata, row: dict | None) -> dict:
    return {"id": k.id, "title": k.spec.title, "level": k.spec.level, "topic": katas.topic_label(k), "minutes": k.spec.minutes,
            "difficulty": k.spec.difficulty, "requires": k.spec.requires, "progress": _progress(row)}


def _solution(k: katas.Kata) -> dict:
    return {"path": k.module, "content": k.solution}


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
            "prev_id": order[i - 1] if i > 0 else None, "next_id": order[i + 1] if i + 1 < len(order) else None}


@router.post("/katas/{kata_id}/submit", response_model=KataSubmitOut)
async def submit_kata(kata_id: str, body: KataSubmitIn, conn: Conn):
    k = _kata(kata_id)
    report = pytest_report.parse(body.test_output, k.test_names)
    if report["passed"] == 0 and not report["failed"]:
        raise HTTPException(422, f"No test results found. Run `{k.run_command}` and paste the whole output (it lists each test as PASSED or FAILED).")
    try:
        async with conn.transaction():
            await conn.execute("insert into kata_progress (kata_id) values (%s) on conflict do nothing", (k.id,))
            prev = await (await conn.execute("select * from kata_progress where kata_id = %s for update", (k.id,))).fetchone()
    except psycopg.errors.UndefinedTable:
        raise HTTPException(503, _NO_TABLE) from None
    passed = report["all_passed"]
    first_pass = passed and prev["passed_at"] is None
    skill = None
    points = 0.0
    if first_pass and prev["solution_revealed_at"] is None:  # solving it after reading the solution is practice, not evidence
        slug = katas.skill_of(k)
        lvl = await (await conn.execute("select level from skills where slug = %s for update", (slug,))).fetchone()
        if lvl is not None:
            points = compute_delta("hands_on", k.spec.difficulty, float(lvl["level"]))
            new = apply_delta(float(lvl["level"]), points)
            await conn.execute("update skills set level = %s, updated_at = now() where slug = %s", (new, slug))
            await conn.execute("insert into skill_history (skill_id, level, delta) select id, %s, %s from skills where slug = %s", (new, points, slug))
            skill = {"slug": slug, "level": round(new, 3), "delta": points}
    row = await (await conn.execute(
        "update kata_progress set attempts = attempts + 1, last_report = %s, updated_at = now(), points = points + %s, "
        "passed_at = case when %s then coalesce(passed_at, now()) else passed_at end where kata_id = %s returning *",
        (Jsonb(report), points, passed, k.id))).fetchone()
    prog = _progress(row)
    return {"passed": passed, "first_pass": first_pass, "report": report, "summary": pytest_report.describe(report),
            "progress": prog, "solution": _solution(k) if prog["passed"] or prog["solution_revealed"] else None, "skill": skill}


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
