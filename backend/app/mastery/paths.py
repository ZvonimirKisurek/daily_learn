"""Learning paths the learner takes (table learner_paths), and the Project Management path's daily drill.

    learner_paths (track, active, position) ──► which lessons are generated (tasks.py), which paths the home page shows,
                                               which review cards are served and counted (queries.ACTIVE_CARD)
    PM drill (pmdrill.py, generated + graded by code) ──► the PM skill of the problem's topic; missed topics resurface
"""
from __future__ import annotations

from datetime import date, timedelta

from psycopg import AsyncConnection

from app.curriculum import levels as lv
from app.curriculum.skills import apply_delta, compute_delta
from app.mastery import pmdrill
from app.mastery.queries import Rejected


async def list_paths(conn: AsyncConnection) -> list[dict]:
    """Every path the app offers (levels.TRACKS), with whether the learner takes it and where they are on it."""
    rows = {r["track"]: r for r in await (await conn.execute("select track, active, position from learner_paths")).fetchall()}
    prog = {r["track"]: r for r in await (await conn.execute(
        "select track, current_level, placement_taken_at from learner_progress")).fetchall()}
    out = []
    for i, t in enumerate(lv.TRACKS):
        lad = lv.ladder(t)
        level = lad.level(prog[t]["current_level"] if t in prog else 1)
        row = rows.get(t)
        out.append({"track": t, "label": lv.TRACK_LABEL[t], "short": lv.TRACK_SHORT[t], "blurb": lv.TRACK_BLURB[t],
                    "active": True if row is None else row["active"], "position": row["position"] if row else i + 1,
                    "level": level.index, "level_title": level.title, "tier_name": lad.tier_name(level.tier),
                    "levels_total": len(lad.levels), "placement_taken": bool(t in prog and prog[t]["placement_taken_at"])})
    return sorted(out, key=lambda p: (p["position"], p["track"]))


async def set_path(conn: AsyncConnection, track: str, active: bool) -> list[dict]:
    lv.check_track(track)
    if not active:
        others = (await (await conn.execute(
            "select count(*) as n from learner_paths where active and track <> %s and track = any(%s)", (track, list(lv.TRACKS)))).fetchone())["n"]
        if others == 0:
            raise Rejected(409, "keep at least one path active")
    await conn.execute(
        """insert into learner_paths (track, active, position) values (%s, %s, %s)
           on conflict (track) do update set active = excluded.active, updated_at = now()""",
        (track, active, lv.TRACKS.index(track) + 1))
    return await list_paths(conn)


# ----------------------------------------------------------------------------------------------- the PM drill
async def _pm_level(conn: AsyncConnection) -> int:
    row = await (await conn.execute("select current_level from learner_progress where track = 'pm'")).fetchone()
    return row["current_level"] if row else 1


async def _pm_review_topics(conn: AsyncConnection, day: date) -> list[str]:
    rows = await (await conn.execute(
        """select topic from pm_drill_attempts where day < %s and day >= %s
           group by topic having bool_or(not correct) order by max(day) desc limit 2""", (day, day - timedelta(days=21)))).fetchall()
    return [r["topic"] for r in rows]


async def _topics(conn: AsyncConnection, day: date, n: int) -> list[str]:
    return pmdrill.drill_topics(day, await _pm_level(conn), await _pm_review_topics(conn, day), n)


async def pm_drill(conn: AsyncConnection, day: date, n: int = 5) -> dict:
    topics = await _topics(conn, day, n)
    attempts = {r["idx"]: r for r in await (await conn.execute("select * from pm_drill_attempts where day=%s", (day,))).fetchall()}
    problems = []
    for i, topic in enumerate(topics):
        p = pmdrill.problem(day, i, topic)
        a = attempts.get(i)
        problems.append({"idx": i, "topic": topic, "area": pmdrill.GENERATORS[topic][0], "prompt": p.prompt, "hint": p.hint,
                         "attempted": a is not None, "correct": a["correct"] if a else None, "answer_given": a["answer"] if a else None,
                         "expected": p.answer if a else None, "solution": p.solution if a else None})
    done = [p for p in problems if p["attempted"]]
    return {"day": day, "problems": problems, "attempted": len(done), "correct": sum(1 for p in done if p["correct"]), "total": len(problems)}


async def answer_pm(conn: AsyncConnection, day: date, idx: int, answer: str, n: int = 5) -> dict:
    topics = await _topics(conn, day, n)
    if not 0 <= idx < len(topics):
        raise Rejected(404, "no such problem today")
    given = pmdrill.parse_answer(answer)
    if given is None:
        raise Rejected(422, "enter a number, e.g. 0.85, -12000, 3/4 or 25%")
    topic = topics[idx]
    p = pmdrill.problem(day, idx, topic)
    correct = pmdrill.is_correct(p, given)
    prev = await (await conn.execute("select * from pm_drill_attempts where day=%s and idx=%s for update", (day, idx))).fetchone()
    skill = None
    if prev is None:
        points = 0.0
        slug = pmdrill.GENERATORS[topic][1]
        if correct:  # only a FIRST-try correct answer moves the skill: retries after seeing the solution are practice
            lvl = await (await conn.execute("select level from skills where slug=%s for update", (slug,))).fetchone()
            if lvl is not None:
                points = compute_delta("math", 1, float(lvl["level"]))
                new = apply_delta(float(lvl["level"]), points)
                await conn.execute("update skills set level=%s, updated_at=now() where slug=%s", (new, slug))
                await conn.execute("insert into skill_history (skill_id, level, delta) select id, %s, %s from skills where slug=%s",
                                   (new, points, slug))
                skill = {"slug": slug, "level": round(new, 3), "delta": points}
        await conn.execute("insert into pm_drill_attempts (day, idx, topic, answer, correct, points) values (%s,%s,%s,%s,%s,%s)",
                           (day, idx, topic, answer.strip()[:60], correct, points))
    else:
        await conn.execute("update pm_drill_attempts set tries = tries + 1 where id=%s", (prev["id"],))
    return {"idx": idx, "correct": correct, "first_attempt": prev is None, "counted_correct": prev["correct"] if prev else correct,
            "expected": p.answer, "solution": p.solution, "skill": skill}
