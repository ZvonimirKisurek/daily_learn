import ssl

from celery import Celery
from celery.schedules import crontab

from app.config import get_settings

settings = get_settings()
# No result backend: nothing in this app ever reads a task's return value (the API only enqueues; tasks write to Postgres).
# Dropping it removes a Redis write + expiry per task, which matters on pay-per-command Redis such as Upstash.
app = Celery("mle_sprint", broker=settings.redis_url, include=["app.tasks"])
app.conf.update(
    task_ignore_result=True,
    # Managed Redis (Upstash, Render Key Value, ElastiCache...) is TLS-only: the URL scheme is rediss://. Celery refuses a
    # rediss:// URL without an explicit certificate policy, so supply one here instead of making you hand-edit the URL.
    **({"broker_use_ssl": {"ssl_cert_reqs": ssl.CERT_REQUIRED}} if settings.redis_url.startswith("rediss://") else {}),
    broker_connection_retry_on_startup=True,  # keep retrying if Redis is briefly unreachable while the container boots
    broker_transport_options={"visibility_timeout": 3600, "socket_keepalive": True, "socket_timeout": 30,
                              "socket_connect_timeout": 10, "retry_on_timeout": True},
    worker_enable_remote_control=False,  # no pidbox/inspect broadcast channel: fewer idle Redis commands, nothing here uses it
    worker_send_task_events=False,
    broker_heartbeat=0,
    timezone=settings.timezone,  # beat schedules below are interpreted in the learner's timezone
    task_acks_late=True,  # re-deliver if a worker dies mid-run (ingestion is idempotent via url_hash)
    worker_prefetch_multiplier=1,
    task_time_limit=60 * 60,
    beat_schedule={
        "ingest-every-6h": {"task": "app.tasks.ingest_all", "schedule": crontab(minute=0, hour="*/6")},
        # 20 minutes after each ingestion run, summarise whatever it brought in.
        "summarize-after-ingest": {"task": "app.tasks.summarize_recent_articles", "schedule": crontab(minute=20, hour="*/6")},
        "prune-weekly": {"task": "app.tasks.prune_old_data", "schedule": crontab(minute=15, hour=3, day_of_week="mon")},
        "weekly-theme-sunday-night": {"task": "app.tasks.generate_weekly_theme", "schedule": crontab(minute=0, hour=22, day_of_week="sun")},
        # Every day (reviews have no weekend): today's review quizzes, written before the learner opens Review.
        "review-quizzes": {"task": "app.tasks.prewrite_review_quizzes", "schedule": crontab(minute=10, hour=5)},
        # 06:30 so the 06:00 ingestion run (which feeds the candidate pool) has finished.
        # Monday to Friday only: weekends are rest days (the task also refuses them, see generators.RestDay).
        "daily-briefing-morning": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=30, hour=6, day_of_week="mon-fri")},
        # The Project Management path's lesson, ten minutes later so the two never compete for the same LLM budget window.
        # A path the learner has switched off (learner_paths.active = false) is skipped by the task itself.
        "daily-pm-lesson": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=40, hour=6, day_of_week="mon-fri"),
                            "kwargs": {"track": "pm"}},
        # Catch-up runs: a no-op when the lesson exists, a second and third chance when the morning call failed.
        "daily-briefing-retry-1": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=30, hour=7, day_of_week="mon-fri")},
        "daily-pm-retry-1": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=40, hour=7, day_of_week="mon-fri"),
                             "kwargs": {"track": "pm"}},
        "daily-briefing-retry-2": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=30, hour=10, day_of_week="mon-fri")},
        "daily-pm-retry-2": {"task": "app.tasks.generate_daily_briefing", "schedule": crontab(minute=40, hour=10, day_of_week="mon-fri"),
                             "kwargs": {"track": "pm"}},
        # Phase 11: BTC price + news + AI forecast at 09:00 in `timezone` above (the TIMEZONE env var, default UTC).
        # The 06:00 general ingestion has finished by then; the Bitcoin task fetches its own feeds anyway.
        # The price at every full hour, so yesterday's bet advice can be scored against the price at settlement.
        "bitcoin-hourly-price": {"task": "app.tasks.record_bitcoin_price", "schedule": crontab(minute=0)},
        # The short-term model keeps learning: new windows resolve every 5 minutes, so retrain every 3 hours.
        "updown-train": {"task": "app.tasks.updown_train", "schedule": crontab(minute=25, hour="*/3")},
        # Gold: yesterday's bars + calendar + macro at 05:40 UTC; the walk-forward study re-runs on Sundays.
        "gold-daily": {"task": "app.tasks.gold_daily", "schedule": crontab(minute=40, hour=5)},
        # Tells the owner on Telegram when the gold containers have gone silent (app/gold/watch.py).
        "gold-watch": {"task": "app.tasks.gold_watch", "schedule": crontab(minute="7,22,37,52")},
        "bitcoin-daily-insight": {"task": "app.tasks.generate_bitcoin_daily_insight", "schedule": crontab(minute=0, hour=9)},
    },
)
