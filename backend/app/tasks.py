import logging

import openai
import psycopg

from app.celery_app import app

log = logging.getLogger(__name__)


@app.task(
    bind=True, name="app.tasks.ingest_all",
    autoretry_for=(psycopg.OperationalError,), retry_backoff=True, retry_backoff_max=600, max_retries=3,
)
def ingest_all(self) -> dict:
    from app.ingestion.pipeline import run_ingestion

    return run_ingestion(trigger="beat")

# Transient infrastructure errors are retried with exponential backoff. LLMValidationFailed / LLMRefusal /
# LLMBudgetExceeded (incl. 'insufficient_quota', which StructuredLLM converts) / NotEnoughData are NOT retried here:
# repeating the identical request will not change the outcome.
_TRANSIENT = (openai.APIConnectionError, openai.APITimeoutError, openai.RateLimitError, openai.InternalServerError, psycopg.OperationalError)


@app.task(bind=True, name="app.tasks.generate_weekly_theme", autoretry_for=_TRANSIENT, retry_backoff=True, retry_backoff_max=900, max_retries=4)
def generate_weekly_theme_task(self) -> dict:
    from app.curriculum.generators import generate_weekly_theme

    r = generate_weekly_theme()
    return {"week_start": r["week_start"], "title": r["payload"]["title"], "cached": r["cached"]}


@app.task(bind=True, name="app.tasks.generate_daily_briefing", autoretry_for=_TRANSIENT, retry_backoff=True, retry_backoff_max=900, max_retries=4)
def generate_daily_briefing_task(self, track: str = "ai") -> dict:
    """Runs at 06:30/06:40 and again at 07:30 and 10:30 (a no-op once the lesson exists), so one failed call never costs
    the day's lesson. Every attempt is logged; a failure or a backlog pause is sent to the owner on Telegram, once a day."""
    from app.config import get_settings
    from app.curriculum import ops
    from app.curriculum.generators import BacklogPaused, NotEnoughData, RestDay, generate_daily_briefing, local_now

    from app.curriculum import repository

    s = get_settings()
    day = local_now(s).date()
    if not repository.path_active(track):
        return {"track": track, "skipped": "path switched off by the learner"}
    try:
        r = generate_daily_briefing(track=track)
    except RestDay as exc:
        return {"track": track, "skipped": str(exc)}
    except BacklogPaused as exc:
        ops.event("backlog_pause", "skipped", track=track, day=day, detail={"reason": str(exc)})
        ops.alert(s, f"No new {track} lesson today: {exc}. Finish the oldest ones first; new lessons resume on their own.",
                  once_key=f"backlog:{track}:{day}")
        return {"track": track, "skipped": str(exc)}
    except NotEnoughData as exc:
        if track == "ai":
            ops.event("generate", "fail", track=track, day=day, detail={"error": str(exc)[:500]})
            raise
        log.warning("no %s lesson today: %s", track, exc)  # a new track has no articles until its sources were ingested
        return {"track": track, "skipped": str(exc)}
    except Exception as exc:
        ops.event("generate", "fail", track=track, day=day, detail={"error": repr(exc)[:500], "retry": self.request.retries})
        ops.alert(s, f"Today's {track} lesson could not be made ({exc.__class__.__name__}: {str(exc)[:200]}). "
                     "It is retried at 07:30 and 10:30; your unfinished lessons are still there.", once_key=f"genfail:{track}:{day}")
        raise
    if not r["cached"]:
        ops.event("generate", "ok", track=track, day=day, briefing_id=r["id"], detail={"level": (r["payload"].get("lesson") or {}).get("level")})
    return {"day": r["day"], "track": track, "cached": r["cached"]}


@app.task(bind=True, name="app.tasks.summarize_recent_articles", autoretry_for=_TRANSIENT, retry_backoff=True, max_retries=3)
def summarize_recent_articles_task(self) -> dict:
    from app.curriculum.summaries import summarize_pending

    return summarize_pending()


@app.task(name="app.tasks.prune_old_data")
def prune_old_data_task() -> dict:
    from app.maintenance import prune

    return prune()
