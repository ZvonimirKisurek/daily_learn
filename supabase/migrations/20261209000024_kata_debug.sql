-- Debug mode for code katas (app/curriculum/kata_debug.py): the learner marks the buggy line(s) and writes the fix as a
-- prompt; an AI applies only what the prompt says and the kata's tests decide. Every attempt is kept, so the learner can
-- look back at how their prompts improved.
--   marked_lines : the lines the learner pointed at (1-based, in the buggy file)
--   located      : at least one marked line is a planted bug line (code-checked)
--   applied      : the editor model found a concrete change in the prompt and applied it
--   changed_lines: size of the patch; large rewrites do not count
--   passed       : located AND applied AND every test passed AND the patch is small
-- A pass also sets kata_progress.passed_at (the kata counts as done in either mode). Needs migration 23 first.
-- Additive only; until it is applied the debug view still shows the bug, but checking a fix answers 503. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261209000024_kata_debug.sql
create table if not exists public.kata_debug_attempts (
  id            uuid primary key default gen_random_uuid(),
  kata_id       text not null,
  created_at    timestamptz not null default now(),
  marked_lines  integer[] not null,
  prompt        text not null,
  located       boolean not null,
  applied       boolean not null,
  note          text,
  patch         text,
  changed_lines integer not null default 0,
  report        jsonb,
  passed        boolean not null
);
create index if not exists kata_debug_attempts_kata_idx on public.kata_debug_attempts (kata_id, created_at desc);
alter table public.kata_debug_attempts enable row level security;
