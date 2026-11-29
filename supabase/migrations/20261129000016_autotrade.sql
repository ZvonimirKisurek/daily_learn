-- Auto-trading, shadow mode first: every trade the bot WOULD place, with the limits that applied, scored on the result.
-- No money moves in shadow mode. Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261129000016_autotrade.sql
create table public.auto_trades (
  id          bigserial primary key,
  created_at  timestamptz not null default now(),
  mode        text not null check (mode in ('shadow', 'live')),
  signal_id   bigint references public.updown_signals (id) on delete set null,
  slug        text not null references public.updown_windows (slug) on delete cascade,
  side        text not null check (side in ('up', 'down')),
  stake       numeric(18, 2) not null check (stake > 0),
  price       numeric(7, 5) not null check (price > 0 and price < 1),   -- per share, fee included
  proven      boolean not null,                                         -- was the model proven when it traded?
  status      text not null default 'open' check (status in ('open', 'won', 'lost')),
  pnl         numeric(18, 2),
  settled_at  timestamptz,
  unique (slug, side, mode)
);
create index auto_trades_created_idx on public.auto_trades (created_at desc);
