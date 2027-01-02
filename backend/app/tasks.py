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


@app.task(name="app.tasks.record_bitcoin_price")
def record_bitcoin_price() -> dict:
    """Store the spot price once an hour (one small HTTP request, no LLM). The bet advisor scores its past calls against
    the price at settlement, so that price has to exist even when nobody had the Bitcoin page open at that moment."""
    from app.bitcoin import ingest

    try:
        row = ingest.ingest_price()
        return {"price_usd": float(row["price_usd"])}
    except Exception as exc:  # noqa: BLE001 - an exchange hiccup is not worth a retry storm; the next hour tries again
        log.warning("hourly btc price not stored: %r", exc)
        return {"skipped": repr(exc)[:200]}


@app.task(
    bind=True, name="app.tasks.generate_bitcoin_daily_insight",
    autoretry_for=_TRANSIENT, retry_backoff=True, retry_backoff_max=900, max_retries=3,
)
def generate_bitcoin_daily_insight(self, trigger: str = "beat", run_id: str | None = None) -> dict:
    """09:00 daily (see celery_app.py) and the dashboard's Refresh button: price, news, indicators, then the AI forecast.
    PriceUnavailable is not retried by Celery (CoinGecko and Coinbase already retried and both failed). The next
    day's run, or a manual refresh, tries again."""
    from app.bitcoin.predictor import generate_prediction
    from app.config import get_settings

    if trigger == "beat" and not get_settings().bitcoin_background_forecast:
        # Forecasts are made on demand while the Bitcoin page is open (bitcoin/live.py), not on a timer.
        return {"skipped": "background forecast is off (BITCOIN_BACKGROUND_FORECAST=false)"}
    return generate_prediction(trigger=trigger, run_id=run_id)


@app.task(name="app.tasks.updown_train", soft_time_limit=1800)
def updown_train_task() -> dict:
    """Every few hours: fetch any finished windows the live loop missed, retrain, and promote the model only if it beats
    the current one on the newest windows. Once a day, Claude writes a short review of the champion."""
    from app.config import get_settings
    from app.updown import live, model, review

    if not get_settings().updown_enabled:
        return {"status": "skipped", "note": "BTC 5m/15m is switched off (UPDOWN_ENABLED=false)", "pruned": live.prune()}
    try:
        live.backfill(hours=12)
    except Exception as exc:  # noqa: BLE001 - training on what we have is still useful
        log.warning("updown gap backfill failed: %r", exc)
    r = model.train()
    if r.get("status") == "trained":
        review.maybe_review()
    try:  # the edge study: residual model on live real-ask rows only, used by the shadow agent "edge" (app/updown/edge.py)
        from app.updown import edge
        e = edge.research(days=get_settings().updown_train_days, save=True)
        log.info("updown edge study: %s", e.get("verdict") or e.get("note"))
    except Exception:  # noqa: BLE001 - optional; never blocks the main training
        log.exception("updown edge study failed")
    live.prune()
    return {k: r.get(k) for k in ("status", "version", "kind", "promoted", "proven", "note")}


@app.task(name="app.tasks.gold_daily", soft_time_limit=3600)
def gold_daily_task() -> dict:
    """Gold (app/gold): yesterday's minute bid/ask bars, the release calendar and FRED macro every morning; on Sundays
    the walk-forward study is re-run and saved, which updates the rules the shadow book trades. PAPER ONLY."""
    from datetime import datetime, timezone

    import httpx

    from app.config import get_settings
    from app.gold import calendar as cal
    from app.gold import data as gd
    from app.gold import research

    s = get_settings()
    out: dict = {}
    with httpx.Client(timeout=30) as http:
        out["bars"] = gd.backfill(http, days=7)
        out["calendar"] = cal.sync(http, s.fred_api_key, weekly=False)
        out["macro"] = gd.sync_macro(http)
    if datetime.now(timezone.utc).weekday() == 6:
        r = research.run(save=True)
        out["research"] = r.get("status")
    return out


@app.task(name="app.tasks.gold_watch", soft_time_limit=120)
def gold_watch_task() -> dict:
    """Telegram alarm when the live gold prices, the deep model or the price history stop. See app/gold/watch.py."""
    from app.gold import watch

    return watch.run()


@app.task(name="app.tasks.prewrite_review_quizzes")
def prewrite_review_quizzes_task() -> dict:
    """Early every morning: the quizzes of today's review cards, so the Review page never waits for the LLM."""
    from app.mastery.prewrite import prewrite_today

    return prewrite_today()


@app.task(name="app.tasks.prune_old_data")
def prune_old_data_task() -> dict:
    from app.maintenance import prune

    return prune()
