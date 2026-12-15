"""The daily habit: a streak you keep with two minutes of real recall, and a separate daily goal for every active path.

Why it is shaped like this (see the plan in the project files, habit-plan/plan.md):
  * Duolingo separated "keep the streak" from "hit the daily goal": one small lesson keeps the streak. Day-14 retention
    rose 3.3% and new learners on a streak 19%. So the streak minimum is small, but it must be REAL recall: a review card
    answered right, a correct math-drill answer or a finished lesson task. Opening the app is not enough.
  * Breaking a long streak makes people quit (Silverman et al. 2023), and paid repair lowers motivation. So freezes are
    EARNED (one per 7 streak days, hold at most 2), applied automatically, never bought, and there is no repair. A broken
    streak is shown as a fresh start, next to "active days this month", so one missed day is not a cliff.
  * Everything is derived from what you did (review_log, math_attempts, pm_drill_attempts, daily_tasks): no table to keep in sync, and the
    numbers can always be recomputed.
"""
from __future__ import annotations

from datetime import date, timedelta

from psycopg import AsyncConnection
from psycopg.errors import UndefinedTable

from app.config import Settings
from app.curriculum import levels as lv
from app.mastery import queries as mq

FREEZE_EVERY = 7  # streak days per earned freeze
FREEZE_MAX = 2  # freezes you can hold (Duolingo: two at a time)
MILESTONES = (3, 7, 14, 30, 50, 100, 150, 200, 365, 500, 1000)
LOOKBACK_DAYS = 400
STRIP_DAYS = 14


# ----------------------------------------------------------------------------------------------- pure logic
def walk(active: set[date], today: date, weekend_lessons: bool = False) -> dict:
    """Replay every day from the first active one to today.

    active day   -> streak + 1; every 7th streak day earns a freeze (max 2)
    rest day     -> neither needed nor breaking (weekends, unless WEEKEND_LESSONS)
    today, empty -> still in progress: never breaks the streak
    missed day   -> a held freeze covers it (the day is "frozen"); without one the streak resets to 0
    """
    current = best = freezes = previous = 0
    frozen: list[date] = []
    broke_on: date | None = None
    if active:
        d = min(active)
        while d <= today:
            if d in active:
                current += 1
                best = max(best, current)
                if current % FREEZE_EVERY == 0:
                    freezes = min(FREEZE_MAX, freezes + 1)
            elif lv.is_rest_day(d, weekend_lessons) or d == today:
                pass
            elif current > 0 and freezes > 0:
                freezes -= 1
                frozen.append(d)
            elif current > 0:
                previous, broke_on, current = current, d, 0
            d += timedelta(days=1)
    kept_today = today in active
    return {
        "current": current, "best": best, "freezes": freezes, "freezes_max": FREEZE_MAX, "kept_today": kept_today,
        "frozen_days": frozen, "previous": previous, "broke_on": broke_on,
        "milestone": current if kept_today and current in MILESTONES else None,
        "next_milestone": next((m for m in MILESTONES if m > current), None),
        "days_to_next_freeze": None if freezes >= FREEZE_MAX else FREEZE_EVERY - current % FREEZE_EVERY,
    }


def strip(active: set[date], frozen: list[date], today: date, weekend_lessons: bool = False, days: int = STRIP_DAYS) -> list[dict]:
    """The last `days` days, oldest first: active, frozen, rest, missed, or today (not done yet)."""
    fz = set(frozen)
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        state = ("active" if d in active else "frozen" if d in fz else "today" if d == today
                 else "rest" if lv.is_rest_day(d, weekend_lessons) else "missed")
        out.append({"day": d, "state": state})
    return out


def fresh_start(s: dict, today: date) -> dict | None:
    """After a recent break of a streak worth mentioning, say so kindly once, until the new streak is 2 days old."""
    if s["broke_on"] is None or s["previous"] < 2 or s["current"] > 1 or (today - s["broke_on"]).days > 7:
        return None
    return {"previous": s["previous"], "best": s["best"]}


# ----------------------------------------------------------------------------------------------- queries
def _local(col: str) -> str:
    return f"({col} at time zone %(tz)s)::date"


async def active_days(conn: AsyncConnection, today: date, tz: str) -> set[date]:
    """Days with real recall: a review answered right (grade >= 2), a correct math or PM-drill answer, or a finished lesson task."""
    rows = await (await conn.execute(
        f"""select {_local('reviewed_at')} as d from review_log where grade >= 2 and reviewed_at > %(since)s::date - 1
            union select day from math_attempts where correct and day >= %(since)s
            union select {_local('completed_at')} from daily_tasks where completed_at is not null and completed_at > %(since)s::date - 1""",
        {"tz": tz, "since": today - timedelta(days=LOOKBACK_DAYS)})).fetchall()
    days = {r["d"] for r in rows}
    try:  # the Project Management drill (migration 30); a savepoint so a database without it still works
        async with conn.transaction():
            pm = await (await conn.execute("select distinct day as d from pm_drill_attempts where correct and day >= %s",
                                           (today - timedelta(days=LOOKBACK_DAYS),))).fetchall()
        days |= {r["d"] for r in pm}
    except UndefinedTable:
        pass
    return {d for d in days if d <= today}


async def streak_days(conn: AsyncConnection, today: date, tz: str, weekend_lessons: bool = False) -> int:
    return walk(await active_days(conn, today, tz), today, weekend_lessons)["current"]


async def active_tracks(conn: AsyncConnection) -> list[str]:
    """The paths you are taking: learner_paths (active, in order) when that table exists, else every track in code."""
    try:
        async with conn.transaction():  # a savepoint: a missing table must not poison the caller's transaction
            rows = await (await conn.execute("select track from learner_paths where active order by position, track")).fetchall()
    except UndefinedTable:
        rows = None
    tracks = [r["track"] for r in rows or [] if r["track"] in lv.TRACK_LABEL]
    return tracks or list(lv.TRACKS)


async def _track_lesson(conn: AsyncConnection, track: str, today: date, tz: str, catchup_days: int) -> str:
    """done (a lesson task of this track finished today), open (one is waiting) or none (nothing to do today)."""
    row = await (await conn.execute(
        f"""select bool_or(t.completed_at is not null and {_local('t.completed_at')} = %(d)s) as done,
                   bool_or(t.completed_at is null and b.day <= %(d)s and ((b.payload ? 'lesson') or b.day >= %(since)s)) as open
            from daily_tasks t join daily_briefings b on b.id = t.briefing_id
            where b.track = %(t)s and b.day <= %(d)s""",
        {"tz": tz, "d": today, "t": track, "since": today - timedelta(days=catchup_days)})).fetchone()
    return "done" if row["done"] else "open" if row["open"] else "none"


async def daily_goal(conn: AsyncConnection, cfg: Settings, today: date) -> dict:
    """Today's goal: the day's review cards (up to REVIEW_DAILY_LIMIT) plus one lesson task in EVERY active path.
    A part with nothing to do today (no cards due, no lesson waiting) counts as met."""
    reviewed = await mq.reviewed_today(conn, today)
    left = await mq.quota_left(conn, today, cfg.review_daily_limit)
    due = await mq.overdue_count(conn, today + timedelta(days=1))  # due on or before today
    target = reviewed + (due if left is None else min(due, left))
    if cfg.review_daily_limit > 0:
        target = min(target, max(cfg.review_daily_limit, reviewed))
    tracks = []
    for t in await active_tracks(conn):
        state = await _track_lesson(conn, t, today, cfg.timezone, cfg.catchup_days)
        tracks.append({"track": t, "label": lv.TRACK_LABEL[t], "state": state})
    reviews = {"done": min(reviewed, target), "target": target}
    met = reviews["done"] >= target and all(t["state"] != "open" for t in tracks)
    return {"reviews": reviews, "tracks": tracks, "met": met}


async def habit(conn: AsyncConnection, cfg: Settings, today: date) -> dict:
    active = await active_days(conn, today, cfg.timezone)
    s = walk(active, today, cfg.weekend_lessons)
    first = today.replace(day=1)
    return {
        "today": today,
        "streak": {k: s[k] for k in ("current", "best", "freezes", "freezes_max", "kept_today", "milestone", "next_milestone",
                                     "days_to_next_freeze")},
        "fresh_start": fresh_start(s, today),
        "month": {"active_days": sum(1 for d in active if d >= first), "days_so_far": today.day},
        "recent": strip(active, s["frozen_days"], today, cfg.weekend_lessons),
        "goal": await daily_goal(conn, cfg, today),
    }
