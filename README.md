# MLE-Sprint

Personal AI/ML market-intelligence + curriculum dashboard. Ingests 130 sources every 6h, de-duplicates stories with pgvector, and (Phase 2+) turns the noise into a weekly theme and a daily mission targeted at my skill gaps.

## Architecture

```
sources.yaml ──► Celery beat (every 6h) ──► ingest_all
                                              │ 1. async fetch (robots.txt, UA, per-host throttle, backoff, ETag/304)
                                              │ 2. parse → RawItem (title, summary, url, date)
                                              │ 3. exact dedup: sha256(canonical URL)
                                              │ 4. embed (OpenAI text-embedding-3-small, batched, retried)
                                              │ 5. semantic dedup: pgvector HNSW cosine ≥ 0.92 within 14 days
                                              ▼
                                   Supabase Postgres (+pgvector)
                       sources · articles · ingestion_runs · skills · weekly_themes · daily_briefings
                                              ▲
                       FastAPI (Step 4) ◄──── Next.js dashboard (Step 5)
```

```
supabase/migrations/   SQL migrations (Supabase CLI compatible; also auto-applied by docker-compose)
backend/
  sources/sources.yaml   source catalogue (132 entries, 6 categories)
  app/config.py db.py    settings, psycopg pool (pgvector registered, pooler-safe)
  app/ingestion/         http.py parsers.py fetchers/ embeddings.py repository.py pipeline.py
  app/celery_app.py tasks.py cli.py main.py
  tests/
frontend/                Next.js app (Step 5)
```

## Roadmap
| Step | Scope | Status |
|---|---|---|
| 1 | Repo, schema, Supabase connection | done |
| 2 | Scrapers, parsers, embeddings, dedup, Celery beat | done (untested against live DB/feeds, see below) |
| 3 | Prompt engineering + weekly/daily generators, Pydantic output validation, skill matrix | done (tested with a fake LLM + real Postgres; not yet with a live OpenAI key) |
| 4 | FastAPI endpoints (today, complete task, feed, skills) + AI summaries | done (62 tests incl. real-Postgres API tests) |
| 5 | Next.js dashboard (Command Center + Intelligence Feed) | done (production build + real-browser checks against the real API on demo data) |

## Run locally
```bash
cp .env.example .env            # add OPENAI_API_KEY and a real contact in USER_AGENT
docker compose up -d db redis   # pgvector Postgres + Redis; migrations auto-apply on first boot
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest                                    # unit tests, no network/DB needed
python -m app.cli ingest --dry-run        # fetch+parse all sources, no DB/OpenAI; doubles as a liveness check
python -m app.cli ingest                  # full pipeline once
celery -A app.celery_app worker -l info & celery -A app.celery_app beat -l info
```
**Supabase:** `supabase link && supabase db push`, then set `DATABASE_URL` to the connection string (session pooler works; transaction pooler works too since prepared statements are disabled).

## Operating it
- **Run it locally with real keys, first run, calibration, roadmap mode:** [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- **Deploy (Vercel + Supabase + one container + GitHub Actions cron), Docker, CI:** [`docs/DEPLOY.md`](docs/DEPLOY.md)
- **Day 1, code tour, cost and security checks, weekly retrospective:** [`docs/RUNBOOK.md`](docs/RUNBOOK.md) (5b), [`docs/CODE_TOUR.md`](docs/CODE_TOUR.md), [`docs/SAFETY.md`](docs/SAFETY.md), [`docs/RETROSPECTIVE.md`](docs/RETROSPECTIVE.md)
- **24-week roadmap (two quarters, each ending in public work) that steers the weekly generator and the math drill:** [`backend/curriculum/roadmap.yaml`](backend/curriculum/roadmap.yaml)
- **The mastery loop (spaced review, gates, acceptance tests, primary sources, math drill):** [`docs/RUNBOOK.md`](docs/RUNBOOK.md) section 8

## The mastery loop: from "I ticked it" to "I can still do it next month"

```
chapter "Check Your Understanding" ─┐
primary source guiding question ────┼─► review cards ─► /review: rotating quiz (pick / T-F / select all / match / write) ─► right = good, wrong = again + reshuffled ─► SM-2
week's core questions (teach-back) ─┘                                                                       │
                                                  cards due before today ──► 423 on new tasks ◄─────────────┘   (review gate)
/retro on Sunday: teach-back answered + evidence per milestone + decision ──► unlocks next week                (retro gate)
           └─ decision, most-forgotten cards, missed math topics ──► <learner_signals> in next week's planner prompt
hands-on lab ─► pytest suite + reference solution, RUN in a sandbox at generation ─► learner runs it ─► PASSED counted by code
/math: 5 problems/day generated + graded by code (exact answers) ─► missed topics resurface ─► math-foundations skill
```

The research behind it is old and robust: **retrieval practice** (recalling beats rereading), **spacing** (review at growing intervals,
just before forgetting) and **objective feedback** (a test that fails, an answer that is wrong). Each piece is enforced by code, not by
willpower: overdue reviews and a missing retrospective lock new work; a lab passes only when its tests pass; math answers are exact.

**Primary sources.** Every chapter is an LLM's summary of the field. Next to it, the planner assigns one human-written source (a
paper, a textbook chapter, a course) from `backend/curriculum/canon.yaml`. As with articles, the model can only *point at* an id;
title, authors, locator and link are written by a human, so no reference can be invented.

**Acceptance tests that are proven passable.** A test suite written by a model is untested code. So the model also writes a minimal
reference solution, and the worker runs the suite against it in a sandbox (empty environment, resource limits, timeout) before
storing it; failures go back through the repair loop. Learners run the suite on their own machine (`tools/mle_check.py` automates
it); the parsed result is a code-scored, must-pass rubric criterion. Learner code is never executed on the server.

## Learning path (Duolingo-style levels, XP, quizzes, exams)
Daily lessons follow a **21-level path from "What is AI?" to expert** ([`backend/curriculum/levels.yaml`](backend/curriculum/levels.yaml)), in six tiers: Beginner, Novice, Intermediate, Advanced, Proficient, Expert. The weekly theme is unchanged.

- **One short lesson a day** on the next topic of your current level: a 5-10 minute reading, a 4-5 question **quiz you must pass** (80%) to unlock a 5-10 minute **hands-on exercise** (graded), then the market essay, written for your level. Steps unlock in that order.
- A lesson counts only when all three are done. Missed a day? Its lesson stays on the calendar and can still be finished (catch-up).
- Remake past lessons in this format (old ones are backed up to JSON first): `python -m app.cli regenerate-lessons --from 2026-11-03 --yes`, or run the "Scheduled jobs" workflow manually with that command (the backup is uploaded as the `lessons-backup` artifact).
- After a level's lessons, its **level exam** unlocks: 10 fresh LLM-written questions, pass with 80% to move up (3 attempts/day, every retry is a new exam). Fail and you keep getting review lessons on that level.
- **Placement exam** (18 fixed questions, 3 per tier, [`placement.yaml`](backend/curriculum/placement.yaml)): skips the tiers you already know. It can only move you up.
- **XP** (quiz 10, +5 first try; exercise 10 + 2 x score; essay 5; finished lesson +10; level exam +50), a **day streak**, and an **AI knowledge score** (0-100 = share of the path proven).
- **Intelligence Feed "For you"** (the default sort) ranks stories by embedding similarity to your current level, not just your skill gaps.
- All grading is deterministic code against answer keys stored server-side ([`app/curriculum/levels.py`](backend/app/curriculum/levels.py)); the LLM writes questions, never grades them. Apply migration `20261109000010_learning_path.sql`; regenerate today's lesson with `python -m app.cli generate-daily --force` to get the new format.

## Two learning tracks
The site teaches two subjects side by side, each with its own path, skills (one skill graph each), sources, daily lesson, exams and feed. Switch with the tabs (the track lives in the URL: `?track=management`).

| Track | Path | Sources |
|---|---|---|
| `ai` AI & Machine Learning | 21 levels, "What is AI?" to Expert ([`levels.yaml`](backend/curriculum/levels.yaml)) | [`sources/sources.yaml`](backend/sources/sources.yaml) (132) |
| `pm` Project Management | 23 levels, Project Coordinator to Program, Portfolio Manager and PMO Lead ([`pm_levels.yaml`](backend/curriculum/pm_levels.yaml)) | [`sources/pm_sources.yaml`](backend/sources/pm_sources.yaml) (44) |

You choose which paths you take on `/paths` (table `learner_paths`, migration `20261215000030_learning_paths.sql`); a paused path keeps its progress, gets no new lessons and its review cards wait. Project Management lessons are written by a veteran PM/PgMP/PfMP prompt ([`prompts_pm.py`](backend/app/curriculum/prompts_pm.py)): every reading has a "Terms to know" section (WBS, CPM, EVM, CPI...), calculations are shown step by step, and the exercise is a short written decision or calculation on a concrete case. `/pm-drill` is the path's kata: five calculations a day (earned value, critical path, PERT, EMV, NPV, WSJF...) generated and graded by code ([`pmdrill.py`](backend/app/mastery/pmdrill.py)). CLI: `--track pm` on `ingest`, `generate-daily` and `regenerate-lessons`. The former `management` track (team lead to C-level) is retired: its rows stay in the database as history but are no longer shown, scheduled or reviewed.

## Running the AI on a Claude subscription instead of an API key
`LLM_PROVIDER=claude_code` makes lessons, grading, exams, summaries and the Bitcoin forecast run through the official Claude Code program in headless mode ([`claude_code.py`](backend/app/curriculum/claude_code.py)), signed in with your own Claude account, so usage counts against your plan instead of a per-token bill.

1. On your own computer run `claude setup-token` (opens the browser, prints a one-year token).
2. Put `LLM_PROVIDER=claude_code` and `CLAUDE_CODE_OAUTH_TOKEN=<token>` in `.env`, rebuild the containers (the backend image installs Claude Code).
3. Check: `docker compose -f docker-compose.prod.yml exec api claude -p "say ok"`.

Limits: this is for a single-owner site (your own subscription, your own use). Embeddings (de-duplication, ranking, the feed) are not offered by Claude and still use `OPENAI_API_KEY`, which costs cents per month. When the plan's usage limit is hit, generation pauses until it resets.

## Bitcoin page: live while open
While the Bitcoin page is open and visible it sends a heartbeat about once a minute ([`live.py`](backend/app/bitcoin/live.py)): the price is refreshed, the news feeds are re-read every 5 minutes, and a new forecast starts only when fresh Bitcoin headlines arrived (at most every 30 minutes) or the forecast is over 6 hours old. A closed tab sends nothing, so nothing runs; the 09:00 scheduled forecast is off unless `BITCOIN_BACKGROUND_FORECAST=true`. The bet advisor re-evaluates your last check-in at the live price and flags when the verdict would change. Apply migration `20261111000012_bitcoin_live.sql`.

## Bitcoin bet advisor (daily binary up/down)
On the Bitcoin page: enter your balance on the prediction site, the target price ("BTC above $K at settlement") and the YES share price. [`backend/app/bitcoin/betting.py`](backend/app/bitcoin/betting.py) answers with plain arithmetic, no LLM: bet UP (buy YES), bet DOWN (buy NO) or no bet, the number of shares, and take-profit / stop-loss prices.

- **Probability**: the 1-day forecast's direction and confidence become a drift on a random walk with the measured daily volatility, giving P(price > K at settlement) for any strike and time left. The stated confidence is first scaled toward 50% by how often past 1-day forecasts were right (no proven edge = no directional view), and the result is clamped to 2-98%.
- **Edge and size**: bet only if the probability beats the price by 5 points; size = quarter-Kelly on the active bankroll, capped at 10%, floored at the $1 minimum order.
- **Vault**: each time the balance sets a new high, half of the gain is locked in a vault that is never bet again. Losses never pull from it; an active bankroll below the minimum order means stop.
- **During the day**: "Sell or hold?" applies the exit rules (market pays more than the model's value, 70% of the upside captured, 40% of the cost lost).
- Settings: `BITCOIN_BET_*` in `app/config.py` (edge, Kelly share, cap, fee, settlement hour and timezone). Apply migration `20261110000011_bitcoin_bets.sql`. Experimental and not financial advice: it never places a bet.

## How the intelligence layer works (read this to learn the ML concepts)

```
skills ──embed──► query vectors ─┐
articles (already embedded) ─────┴─► cosine similarity ─► rank ─► top 50 ─► PROMPT ─► OpenAI (strict JSON Schema) ─► JSON ─► validate ─► DB
                                                                              ▲                         │ errors
                                                                              └──── repair loop ◄───────┘
weekly theme (JSON) ──────────────────────────────► daily prompt  (prompt chaining)
```

**Embeddings.** A model turns text into a point in 1536-d space so that *meaning* becomes *geometry*: similar texts land close together. Closeness is measured by cosine similarity (the angle between vectors; 1 = same direction, ~0 = unrelated). We use it twice: Phase 1 dedup (two headlines about one event are ~0.9+ similar) and Phase 2 retrieval (an article vs. a skill description such as "PyTorch: autograd, training loops...").

**RAG (retrieval-augmented generation).** An LLM only knows its training data and has a finite, expensive context window. RAG = *retrieve* the few documents relevant to the question, then *augment* the prompt with them so the model generates from evidence instead of memory. Here the "question" is "what should I learn this week/today", the knowledge base is this week's ~1000 ingested articles, and `curriculum/ranking.py` is the retriever (a matrix multiply of article vectors by skill vectors, blended with source quality, recency and engagement). Retrieval is also our best hallucination control: the model picks among 50 real articles rather than recalling "a good paper on RAG", which is where invented citations come from.

**Prompt chaining.** Two small calls instead of one giant one. The weekly call outputs a validated plan; the daily call takes that plan plus recent results as input. Each step has a narrow job, the intermediate result is stored and inspectable, and a bad step can be retried alone.

**Structured output + Pydantic.** The JSON Schema generated from the Pydantic classes in `curriculum/schemas.py` is sent to the API, which uses *constrained decoding* (invalid tokens are masked at each step), so the output always parses and has every field. It cannot enforce *values*, so Pydantic validates what the schema cannot express (ranges, list sizes, "this article id was one we showed you", "no URLs in free text"). On failure the exact error locations are sent back and the model repairs its answer (`curriculum/llm.py`).

**Anti-hallucination, in layers:** (1) the model cites articles by short id `A1..A50`, and code resolves ids to URLs; (2) validators reject unknown ids/skills and any URL; (3) retrieval supplies the evidence; (4) prompt rules require claims to trace to supplied text and API signatures to be checked in docs; (5) scraped text is XML-escaped and declared untrusted (prompt-injection defence).

**Temperature.** It rescales token probabilities before sampling (low = near-deterministic, high = varied). This app sets it per task (`TEMP_WEEKLY` 0.6, `TEMP_DAILY` 0.3, `TEMP_SUMMARY` 0.2), but it is only one lever: constrained decoding, a closed evidence set, validation + repair and an optional `LLM_SEED` matter as much. See the docstring in `curriculum/prompts.py`.

**Skill matrix.** Deterministic, auditable code (`curriculum/skills.py`), not an LLM opinion: `delta = base[kind] * difficulty * headroom(level)`, with diminishing returns near 100. It is a motivation heuristic, not a measurement of competence. Completion is atomic and idempotent (a conditional `UPDATE ... WHERE completed_at IS NULL`), so double-clicks can't double-award.

```bash
python -m app.cli generate-weekly --dry-run   # prints the exact system + user prompt; no API call, nothing stored
python -m app.cli generate-weekly             # needs OPENAI_API_KEY and ingested articles
python -m app.cli generate-daily [--force]
pytest                                        # includes real-Postgres integration tests (embedded pgvector via pixeltable-pgserver)
```

## API + frontend: how data flows

```
Browser ──HTML/RSC stream──► Next.js server ──Bearer token──► FastAPI ──async psycopg──► Postgres/pgvector
   │  ▲                         │  (server components, server actions, /api/feed proxy)
   │  └─ optimistic UI          └─ the browser never sees API_TOKEN and never calls FastAPI -> no CORS on this path
   └─ Server Action: tick a task ─► POST /api/tasks/{id}/complete ─► refresh() re-renders every consumer
```

**Why async FastAPI.** One event loop serves many requests; awaiting a query yields the thread to other requests instead of blocking it. One pool per process, one borrowed connection per request, and that connection is also the transaction (commit on success, rollback on exception). Anything blocking (e.g. enqueuing a Celery task) is pushed to a threadpool. Celery/CLI keep the simple sync pool.

**Why Pydantic at both boundaries.** At the LLM boundary it turns an unreliable producer into typed, validated data (with repair). At the HTTP boundary `response_model` serialises, hides undeclared fields and generates the OpenAPI schema. The briefing API models *inherit* the LLM output models, so the contract the model is asked to satisfy and the one the UI consumes cannot drift.

**Consuming the feed (dedup + relevance).** Ingestion collapses near-identical stories (`duplicate_of`); the API hides the copies and reports `also_covered_by`, so "also on 2" means two other sources carried the same story. `skill_match.similarity` is the cosine similarity between the article's embedding and your skill's description embedding. It is *not* a percentage (typical values 0.15-0.5), so the API also returns a `strength` bucket; calibrate the thresholds on your own data with `python -m app.cli feed-stats`. `sort=relevance` ranks by `similarity * (0.5 + 0.5 * gap)`: matches to skills you are furthest from target on float up. Pagination is keyset (cursor = last sort value + id), which stays correct while new articles arrive; `OFFSET` would skip or repeat rows.

**Server vs Client Components.** Default to Server Components: they fetch on the server (token stays secret, no client waterfall) and ship no JS. Client Components only where the browser is needed: `MissionBoard` (optimistic checkboxes), `PendingBriefing` (polling), `SkillProgress` (Recharts), `FeedList` ("Load more"), `NavLinks` (active route). With Cache Components, anything per-request (API data, `searchParams`) sits inside `<Suspense>`, so the shell prerenders instantly and the data streams in (both routes build as "Partial Prerender"). **Not generated yet?** `/api/today` returns `state: "pending"` with a 200 (an expected state, not an error); the UI shows an empty state whose button enqueues the Celery job (202) and polls until ready, or says Redis/Celery is down (503). API down or wrong token renders an explanatory panel; unexpected failures hit `error.tsx` with a retry.

**Security notes.** Server Actions and the `/api/feed` proxy validate their inputs. Article/AI text is rendered as plain text (React escapes it) and links come only from the database. The Next app itself has no login: if you deploy it publicly, put it behind your host's access control (Vercel password protection, Cloudflare Access, basic auth).

```bash
# terminal 1-3: backend (API + worker + scheduler)
cd backend && uvicorn app.main:app --reload
celery -A app.celery_app worker -l info          # and: celery -A app.celery_app beat -l info
# terminal 4: frontend
cd frontend && cp .env.example .env.local && npm install && npm run dev
```

## Design notes
- **Politeness:** every request carries `USER_AGENT`; robots.txt is fetched per host and enforced (fails closed if unreachable/5xx, per RFC 9309); 1s min interval per host; 429/5xx → exponential backoff with jitter, honouring `Retry-After`; conditional GET (ETag/Last-Modified) → cheap 304s.
- **Official APIs only where robots blocks crawlers:** Reddit goes through OAuth (skipped without credentials); HN via Algolia; HF Daily Papers via its JSON API. X/Twitter has no free API, so researchers are tracked via blogs/Substacks.
- **Failure isolation:** one broken source never fails the run; per-source health + circuit breaker (5 failures → retry once per 24h).
- **Dedup:** URL hash first (free), embeddings second. Duplicates are stored with `duplicate_of` so they are never re-embedded and dedup quality is auditable. Tune `DEDUP_THRESHOLD` by inspecting `articles.duplicate_sim`.
- **Security:** RLS enabled with no policies on all tables; the browser never talks to Postgres directly, only the FastAPI backend does.

## Known caveats
- Feed URLs were written from memory and **not yet verified live** (my sandbox blocked egress). Run `ingest --dry-run`, then disable/fix dead entries in `sources.yaml`. The Anthropic feed is community-generated; The Batch and several newsletter URLs are the likeliest to need fixing.
- No scheduler lock: run a single `beat` instance. Ingestion is idempotent (`url_hash` unique), so overlapping runs are safe but wasteful.
