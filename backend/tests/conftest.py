"""Integration fixtures: a throwaway embedded Postgres 16 + pgvector with the real migrations applied.
Skipped automatically if `pixeltable-pgserver` is not installed (it is in the dev extras)."""
import os
import time
from pathlib import Path

import psycopg
import pytest

# Lessons are not generated on weekends by default (settings.weekend_lessons). The suite builds lessons for "today", so it
# must not depend on the day it runs: switch the rule off here; the tests of the rule itself pass weekend_lessons=False.
os.environ.setdefault("WEEKEND_LESSONS", "true")
os.environ.setdefault("REVIEW_DAILY_LIMIT", "0")  # most tests predate the daily cap; test_review_cap.py covers it
os.environ.setdefault("REVIEW_CARDS_PER_LESSON", "0")  # ...and lessons that turn every quiz question into a card
os.environ.setdefault("LEARNER_MEMO", "false")  # legacy tests cover the essay path; test_memo.py covers the memo

MIGRATIONS = sorted((Path(__file__).parents[2] / "supabase" / "migrations").glob("*.sql"))


def _diagnose(pgdata) -> str:
    """What the CI log needs to explain a dead server: the postmaster's own log (after a pause, so its crash report has
    been written) and the runner's CPU, since pgvector's compiled code depends on CPU features."""
    time.sleep(3)
    log = pgdata / "log"
    out = log.read_text()[-4000:] if log.exists() else "(no log file)"
    try:
        info = Path("/proc/cpuinfo").read_text().split("\n\n")[0].splitlines()
        model = next((ln for ln in info if ln.startswith("model name")), "model name: ?")
        flags = next((ln for ln in info if ln.startswith("flags")), "").split()
        out += f"\nCPU {model.split(':', 1)[1].strip()}; avx2={'avx2' in flags} avx512f={'avx512f' in flags}"
    except OSError:
        pass
    return out


@pytest.fixture(scope="session")
def pg_uri(tmp_path_factory):
    """On the GitHub runner the embedded server sometimes drops the connection while the FIRST migration runs ("server
    closed the connection unexpectedly"; main on 2026-12-11, 12-14 and 12-15, independent of the schema) and then
    refuses to stop; a fresh data directory on the same runner fails the same way. Cause: "terminated by signal 4:
    Illegal instruction" on AMD EPYC runners without AVX-512 - the bundled build needs CPU features they lack. So CI
    sets TEST_DATABASE_URL to a real pgvector Postgres; locally the embedded server is used and diagnosed on a crash."""
    external = os.environ.get("TEST_DATABASE_URL")
    if external:  # CI: a pgvector/pgvector:pg16 service container (pgserver's bundled build crashes on some runner CPUs)
        with psycopg.connect(external, autocommit=True) as conn:
            for m in MIGRATIONS:
                conn.execute(m.read_text())
        yield external
        return
    pgserver = pytest.importorskip("pixeltable_pgserver")
    pgdata = tmp_path_factory.mktemp("pgdata")
    server = pgserver.get_server(pgdata, cleanup_mode="stop")
    uri = server.get_uri()
    try:
        with psycopg.connect(uri, autocommit=True) as conn:
            for m in MIGRATIONS:
                conn.execute(m.read_text())
    except psycopg.OperationalError as exc:
        print(f"\nembedded Postgres failed while applying {m.name} ({exc}); diagnosis:\n{_diagnose(pgdata)}")
        raise
    yield uri
    server.cleanup()


@pytest.fixture
def db(pg_uri):
    """Fresh data per test, pool pointed at the embedded server."""
    import app.db as appdb
    from app.config import get_settings

    os.environ["DATABASE_URL"] = pg_uri
    get_settings.cache_clear()
    if appdb._pool is not None:
        appdb._pool.close()
        appdb._pool = None
    with psycopg.connect(pg_uri, autocommit=True) as conn:
        conn.execute("truncate articles, sources, ingestion_runs, weekly_themes, daily_briefings, skill_history, llm_usage, review_cards, weekly_retros, math_attempts cascade")
        conn.execute("truncate exams, xp_events, level_completions, level_embeddings, pipeline_events, content_reviews, assistant_state, kata_progress, kata_debug_attempts cascade")
        conn.execute("truncate pm_drill_attempts")
        conn.execute("update learner_paths set active = (track <> 'management')")  # both offered paths on, as after migration 30
        conn.execute("update learner_progress set current_level = 1, placement_taken_at = null")
        conn.execute("update sources set track = 'ai'")
        conn.execute("update skills set level = 20, embedding = null")
    yield pg_uri
    if appdb._pool is not None:
        appdb._pool.close()
        appdb._pool = None
