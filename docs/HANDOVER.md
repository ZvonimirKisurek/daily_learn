# Handover: MLE-Sprint (learning site + BTC betting assistant)

Repo: `github.com/ZvonimirKisurek/daily_learn`. Work on a `claude/...` branch, push it, fast-forward `main`; the owner
pulls `main` on the server. No model names in commits. Never ask for secrets in chat, never print tokens: secrets live
only in the server `.env` (entered with `read -s`). Tests use fake tokens only.

## What it is
1. **Learning site**: Duolingo-style AI/ML and Management tracks, Ivy-League standard lessons (canon reading list
   per level, "From the lecture hall"). Weekdays only (weekends are rest days, `weekend_lessons=false`). Command
   Center shows, for both tracks, the oldest unfinished lesson (`/api/next`). All LLM work runs on the owner's Claude
   subscription (Claude Code CLI inside the worker image, `make_llm`).
2. **Bitcoin bet advisor** (website): user enters balance + payout multipliers (e.g. 1.02x / 8.31x); half-Kelly
   advice (`app/bitcoin/betting.py`, `advisor.py`), or "ask again in N hours".
3. **Polymarket BTC 5m/15m Up/Down** (`app/updown/`): always-on loop, model retrained every 3 h, Telegram pings when
   p >= 0.90 and edge >= 3 pts with >= 45 s left. PAPER until "proven" (beats market log loss AND backtest >= 20 bets
   with profit). Daily "Bitcoin above" plan each morning (09:00 Europe/Berlin). Shadow auto-trading (no real money,
   $2/bet, $5/day loss cap).
4. **Telegram assistant** (`app/assistant.py`): multi-user. Owner = `TELEGRAM_CHAT_ID`; others `/start` and wait
   for `/approve ID` (or invite link `t.me/<bot>?start=<TELEGRAM_INVITE_CODE>`). Per-user bankroll, vault rule
   (save 50% of every gain above the previous best balance), bets, pause. Owner-only: `/users /approve /block
   /shadow /stop /go`. Guests ask Claude only if `TELEGRAM_GUEST_CLAUDE=true`.

## Server
- aaPanel host, repo at `/home/miha/MLearning`, `docker compose -f docker-compose.prod.yml`.
- Containers: api, worker, beat, frontend, caddy (:8090), db (`mlearning-db-1`, user/db `mlesprint`), redis, updown.
  The server's compose file has a local `updown` block (not in the repo file); don't overwrite it.
- Public: `https://learn.serverus.cloud` via Cloudflare tunnel (`/etc/cloudflared/config.yml` -> 127.0.0.1:8090),
  basic auth in Caddy.
- Deploy: `git pull` -> apply new migrations -> `docker compose -f docker-compose.prod.yml up -d --build`.
- Migrations are applied by hand, in order:
  `docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/<file>.sql`
  Applied so far: up to `20261129000017_bot_users.sql`. Next: `20261129000018_guest_fees.sql` (guest fees).
- Don't restart `updown` during a backfill. Logs: `docker compose -f docker-compose.prod.yml logs --tail=50 updown`.

## Key code
- `app/polymarket.py` Gamma/CLOB clients (slugs `btc-updown-{5|15}m-{start}`, `bitcoin-above-on-{month}-{day}-{year}`).
- `app/bitcoin/chainlink.py` live Chainlink feed (RTDS websocket, re-subscribe after 5 s silence); price to beat =
  official eventMetadata, else previous final price, else Chainlink 60 s TWAP.
- `app/updown/{features,model,live,daily,review,autotrade}.py`; CLI `python -m app.cli updown-live|updown-backfill|
  updown-train|updown-daily|telegram-test`.
- `app/bitcoin/bankroll.py` one ledger; `chat_id NULL` = owner (shared with the website).
- `app/logsafe.py` redacts the bot token from logs.
- Frontend: Next.js 16 (`frontend/src/app/page.tsx`, `components/bitcoin/updown-panel.tsx`).
- Tests: `cd backend && python -m pytest -q` (embedded Postgres with all migrations; 361 pass).

## State (2026-11-29)
- Model on ~7 days of data: accuracy 75.3% vs market 73.5%, log loss 0.483 vs market 0.481, backtest 18/20. Not
  proven; estimate ~280 more bets (~3 weeks) of evidence. Keep it on paper/shadow until proven.
- Gate.io: has a full API (spot/futures) but no binary Up/Down markets; the model isn't valid there. Only consider
  after Polymarket is proven, with its own shadow test, trade-only keys (no withdrawals) and caps.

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

## Open ideas
- Let the model train more and watch `/shadow` and the "needs about N bets" line in the reports.
- Real (non-shadow) trading only after proven + explicit owner approval.
