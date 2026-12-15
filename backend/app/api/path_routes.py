"""Learning-path endpoints: which paths the learner takes, and the Project Management path's daily drill."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.api.deps import Cfg, Conn, require_token
from app.api.schemas import MathAnswerIn, MathAnswerOut, MathDrillOut
from app.mastery import paths
from app.mastery.queries import Rejected

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


class PathOut(BaseModel):
    track: Literal["ai", "pm"]
    label: str
    short: str
    blurb: str
    active: bool
    position: int
    level: int
    level_title: str
    tier_name: str
    levels_total: int
    placement_taken: bool


class PathIn(BaseModel):
    active: bool


def _today(cfg) -> date:
    return datetime.now(ZoneInfo(cfg.timezone)).date()


@router.get("/paths", response_model=list[PathOut])
async def list_paths(conn: Conn):
    """Every learning path the app offers, in the learner's order, with whether they take it and their current level."""
    return await paths.list_paths(conn)


@router.put("/paths/{track}", response_model=list[PathOut])
async def set_path(track: Literal["ai", "pm"], body: PathIn, conn: Conn):
    """Take or drop a path. A dropped path keeps all its progress; its lessons stop being generated and its review cards
    wait. At least one path stays active."""
    try:
        return await paths.set_path(conn, track, body.active)
    except Rejected as exc:
        raise HTTPException(exc.status, exc.detail) from None


@router.get("/pm-drill/today", response_model=MathDrillOut)
async def pm_drill_today(conn: Conn, cfg: Cfg):
    """Five project-management calculations for today (earned value, critical path, PERT, NPV...), from the topics the
    learner's PM level has reached. Generated and graded by code."""
    return await paths.pm_drill(conn, _today(cfg))


@router.post("/pm-drill/{day}/{idx}/answer", response_model=MathAnswerOut)
async def pm_drill_answer(day: date, idx: int, body: MathAnswerIn, conn: Conn, cfg: Cfg):
    if day != _today(cfg):
        raise HTTPException(status.HTTP_409_CONFLICT, "only today's drill accepts answers")
    try:
        return await paths.answer_pm(conn, day, idx, body.answer)
    except Rejected as exc:
        raise HTTPException(exc.status, exc.detail) from None
