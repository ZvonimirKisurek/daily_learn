-- Audio versions of lessons: the chapter read aloud by a natural voice (OpenAI text-to-speech), made the first time you press
-- Listen and kept here so replays cost nothing. text_hash ties the audio to the exact text it was made from: if a chapter
-- is regenerated, the old audio is ignored and replaced.
-- Apply on the server:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261220000031_lesson_audio.sql
set search_path = public, extensions;

create table if not exists public.lesson_audio (
  task_id    uuid primary key references public.daily_tasks(id) on delete cascade,
  text_hash  text not null,
  model      text not null,
  voice      text not null,
  chars      integer not null,
  mp3        bytea not null,
  created_at timestamptz not null default now()
);

alter table public.lesson_audio enable row level security;  -- like every table: only the server's own role reads it
