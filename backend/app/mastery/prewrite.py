"""Writing a card's quiz with the LLM, and doing it ahead of time.

The first view of a card used to wait for the LLM (often half a minute, up to 90 s). A scheduled task now writes the
quizzes of today's cards before the learner is up; the Review page still writes one on demand if the card has none."""
from __future__ import annotations

import logging
from datetime import date

from psycopg.types.json import Jsonb

from app.config import Settings, get_settings
from app.curriculum import prompts
from app.curriculum.errors import LLMBudgetExceeded
from app.curriculum.schemas import QUIZ_VERSION, GroundingContext, RecallQuiz
from app.db import get_pool
from app.mastery import queries as mq
from app.mastery import quiz as quizmod

log = logging.getLogger(__name__)


def write_quiz(llm, cfg: Settings, prompt: str, context: str) -> dict:
    out: RecallQuiz = llm.generate(system=prompts.QUIZ_SYSTEM, user=prompts.build_quiz_prompt(prompt, context), output_model=RecallQuiz,
                                   grounding=GroundingContext(frozenset(), frozenset()), temperature=cfg.temp_quiz)
    return quizmod.normalise(out.model_dump())


def prewrite_today(*, llm=None, settings: Settings | None = None, today: date | None = None) -> dict:
    """Write the missing quizzes of the cards Review will serve today. Holds no connection during an LLM call."""
    from app.curriculum.generators import local_now

    cfg = settings or get_settings()
    today = today or local_now(cfg).date()
    stats = {"cards": 0, "written": 0, "errors": 0}
    with get_pool().connection() as conn:
        ids = [r["id"] for r in conn.execute(mq.DUE_SQL, mq.due_params(today, cfg.review_daily_limit or cfg.review_batch_limit)).fetchall()]
        rows = conn.execute("select id, prompt, context, quiz from review_cards where id = any(%s)", (ids,)).fetchall()
    stats["cards"] = len(rows)
    for r in rows:
        if r["quiz"] and r["quiz"].get("v") == QUIZ_VERSION:
            continue
        if llm is None:
            from app.curriculum.llm import make_llm
            llm = make_llm(cfg)
        try:
            quiz = write_quiz(llm, cfg, r["prompt"], r["context"])
        except LLMBudgetExceeded as exc:
            log.warning("review quizzes: %s", exc)
            stats["errors"] += 1
            break  # the next call would be refused too
        except Exception as exc:  # one bad card must not cost the others; Review retries it on demand
            log.warning("review quiz for card %s failed: %s", r["id"], exc)
            stats["errors"] += 1
            continue
        with get_pool().connection() as conn:
            conn.execute(mq.SAVE_QUIZ_SQL, (Jsonb(quiz), r["id"], QUIZ_VERSION))
        stats["written"] += 1
    return stats
