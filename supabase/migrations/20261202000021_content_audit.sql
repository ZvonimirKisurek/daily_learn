-- Phase 0 of the refactor (docs/REFACTOR_PLAN.md): an audit log for lesson generation, human reviews of content, and a
-- review status per lesson. Additive only; existing lessons start as 'legacy_unreviewed'. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261202000021_content_audit.sql

-- One row per generation stage attempt (Phase 1 adds the verification stages). What happened, when, with which model.
create table public.pipeline_events (
  id          bigserial primary key,
  briefing_id uuid references public.daily_briefings (id) on delete cascade,
  track       text not null default 'ai',
  day         date,
  stage       text not null,                -- 'generate', 'backlog_pause', 'prescreen', ...
  status      text not null check (status in ('ok', 'repair', 'fail', 'skipped')),
  detail      jsonb not null default '{}',
  model       text,
  created_at  timestamptz not null default now()
);
create index pipeline_events_day_idx on public.pipeline_events (track, day desc);

-- A human (or automated pre-screen) verdict on one piece of content: a quiz item, a rubric, a reading, a code task.
create table public.content_reviews (
  id            bigserial primary key,
  artifact_type text not null check (artifact_type in ('quiz_item', 'exam_item', 'rubric', 'reading', 'code_task', 'memo_grade')),
  artifact_id   text not null,              -- task id, or '<task id>#<question index>', or '<exam id>#<index>'
  reviewer      text not null,              -- 'r0-prescreen', or the reviewer's name
  reviewer_role text not null check (reviewer_role in ('R0', 'R1', 'R2')),
  verdict       text not null check (verdict in ('approve', 'fix', 'reject', 'flag')),
  checklist     jsonb not null default '{}',
  notes         text,
  minutes       int,
  created_at    timestamptz not null default now()
);
create index content_reviews_artifact_idx on public.content_reviews (artifact_type, artifact_id);

alter table public.daily_briefings add column review_status text not null default 'legacy_unreviewed'
  check (review_status in ('legacy_unreviewed', 'unreviewed', 'flagged', 'reviewed'));
alter table public.daily_tasks add column reviewed_by text;
alter table public.daily_tasks add column reviewed_at timestamptz;
