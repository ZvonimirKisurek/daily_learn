-- Newsletters read from a mailbox (kind 'imap'): for publishers with no feed, whose terms forbid scraping their site.
-- Apply on the server BEFORE rebuilding the app (the new source cannot be saved without it):
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261231000033_email_newsletters.sql
set search_path = public, extensions;

alter table public.sources drop constraint if exists sources_kind_check;
alter table public.sources add constraint sources_kind_check
  check (kind in ('rss','hackernews','reddit','github_trending','hf_daily_papers','imap'));
