-- Multi-user Telegram assistant: who may use the bot, and per-user bankrolls and bets. Additive only.
-- Rows with chat_id NULL belong to the owner (the website shares them). Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261129000017_bot_users.sql
create table public.bot_users (
  chat_id      text primary key,
  name         text not null default '',
  username     text,
  status       text not null default 'pending' check (status in ('pending', 'active', 'blocked')),
  requested_at timestamptz not null default now(),
  decided_at   timestamptz
);
alter table public.bankroll    add column chat_id text;   -- NULL = the owner
alter table public.bets_placed add column chat_id text;
create index bankroll_chat_idx on public.bankroll (chat_id, created_at desc);
create index bets_placed_chat_idx on public.bets_placed (chat_id) where status = 'open';
