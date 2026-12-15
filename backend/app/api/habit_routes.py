"""The daily habit: streak, earned freezes, active days this month and today's goal for every active path (app/mastery/habit.py)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import Cfg, Conn, require_token
from app.mastery import habit as hb

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


class StreakOut(BaseModel):
    current: int
    best: int
    freezes: int
    freezes_max: int
    kept_today: bool
    milestone: int | None
    next_milestone: int | None
    days_to_next_freeze: int | None


class FreshStartOut(BaseModel):
    previous: int
    best: int


class MonthOut(BaseModel):
    active_days: int
    days_so_far: int


class DayOut(BaseModel):
    day: date
    state: Literal["active", "frozen", "rest", "missed", "today"]


class GoalReviewsOut(BaseModel):
    done: int
    target: int


class GoalTrackOut(BaseModel):
    track: str
    label: str
    state: Literal["done", "open", "none"]


class GoalOut(BaseModel):
    reviews: GoalReviewsOut
    tracks: list[GoalTrackOut]
    met: bool


class HabitOut(BaseModel):
    today: date
    streak: StreakOut
    fresh_start: FreshStartOut | None
    month: MonthOut
    recent: list[DayOut]
    goal: GoalOut


@router.get("/habit", response_model=HabitOut)
async def habit(conn: Conn, cfg: Cfg):
    return await hb.habit(conn, cfg, datetime.now(ZoneInfo(cfg.timezone)).date())
