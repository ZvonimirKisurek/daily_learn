-- Code katas (backend/curriculum/katas, app/curriculum/katas.py): hand-written coding exercises graded by their tests.
-- The katas themselves live in the repository; this table only keeps the learner's progress on each one.
--   attempts            : submitted pytest outputs
--   passed_at           : first submission in which every test passed
--   solution_revealed_at: when the learner asked to see the solution (a pass after this moves no skill points)
--   last_report         : the parsed pytest report of the latest submission (pytest_report.parse)
-- Additive only; the kata pages still load (without progress) until it is applied. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261207000023_kata_progress.sql
create table if not exists public.kata_progress (
  kata_id              text primary key,
  attempts             integer not null default 0,
  passed_at            timestamptz,
  solution_revealed_at timestamptz,
  points               double precision not null default 0,
  last_report          jsonb,
  updated_at           timestamptz not null default now()
);
alter table public.kata_progress enable row level security;
