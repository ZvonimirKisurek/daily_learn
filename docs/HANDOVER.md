# Handover: MLE-Sprint (learning site)

Repo: `github.com/ZvonimirKisurek/daily_learn`. Work on a `claude/...` branch, push it, fast-forward `main`; the owner
pulls `main` on the server. No model names in commits. Never ask for secrets in chat, never print tokens: secrets live
only in the server `.env` (entered with `read -s`). Tests use fake tokens only.

## What it is
1. **Learning site**: Duolingo-style AI/ML and Management tracks, Ivy-League standard lessons (canon reading list
   per level, "From the lecture hall"). Weekdays only (weekends are rest days, `weekend_lessons=false`). Command
   Center shows, for both tracks, the oldest unfinished lesson (`/api/next`). All LLM work runs on the owner's Claude
   subscription (Claude Code CLI inside the worker image, `make_llm`).
2. **Removed 2026-12-15**: the Bitcoin page and bet advisor, the Polymarket BTC Up/Down loop, the gold shadow
   book, the Telegram betting assistant and the Intelligence Feed page. Their database tables are left in place
   (no destructive migration); the code is in git history. Telegram is now only used for the owner alert when a
   daily lesson fails to generate (`app/curriculum/ops.py`).

## Server
- aaPanel host, repo at `/home/miha/MLearning`, `docker compose -f docker-compose.prod.yml`.
- Containers: api, worker, beat, frontend, caddy (:8090), db (`mlearning-db-1`, user/db `mlesprint`), redis.
  The server's compose file had a local `updown` block (not in the repo file): it must be removed, its command no
  longer exists.
- Public: `https://learn.serverus.cloud` via Cloudflare tunnel (`/etc/cloudflared/config.yml` -> 127.0.0.1:8090),
  basic auth in Caddy.
- Deploy: `git pull` -> apply new migrations -> `docker compose -f docker-compose.prod.yml up -d --build`.
- Migrations are applied by hand, in order:
  `docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/<file>.sql`
  Applied so far: up to `20261129000017_bot_users.sql`. Next: `20261129000018_guest_fees.sql` (guest fees).

## Key code
- `app/logsafe.py` redacts the bot token from logs.
- Frontend: Next.js 16 (`frontend/src/app/page.tsx`).
- Tests: `cd backend && python -m pytest -q` (embedded Postgres with all migrations; 361 pass).

## Learning refactor, Phase 0 (2026-12, see docs/REFACTOR_PLAN.md)
- Done: honest tier labels, advice disclaimers, model pin (`CLAUDE_CODE_MODEL`, `CLAUDE_CODE_SOLVER_MODEL` in server
  `.env`), learner memo (`LEARNER_MEMO`, `app/curriculum/memo.py`), backlog cap (`LESSON_BACKLOG_CAP`=7), retries +
  Telegram alerts (`app/curriculum/ops.py`, table `pipeline_events`), content audit (`app/curriculum/audit.py`,
  table `content_reviews`, page `/audit`).
- Migration `20261202000021_content_audit.sql` (needs 18-20 from the other session applied first).
- Audit CLI (in the api container): `python -m app.cli audit-inventory`, `audit-prescreen --limit 20`,
  `audit-queue --out /tmp/q.md`.
- Owner's decisions: reviewer 3-5 h/week; solvers on the subscription with a different model; thresholds K=1,
  mutation kill 70%, backlog 7, warm-up 10 min; memo graded by two passes.
- Not yet: look-ahead buffer (retries used instead), provisional exam passes on unreviewed levels, Phases 1-4.
