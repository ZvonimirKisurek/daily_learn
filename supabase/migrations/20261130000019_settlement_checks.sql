-- Settlement cross-checks for the 5m/15m Up/Down windows (app/updown/verify.py).
-- Shadow trades are always paid by Polymarket's OFFICIAL result (the market's outcome prices 1/0). This table records,
-- for every window that resolves, whether independent readings agree with that result:
--   meta_outcome      Polymarket's own published Chainlink numbers (finalPrice >= priceToBeat means Up)
--   feed_outcome      the Chainlink BTC/USD stream our live loop recorded itself, at the same window boundaries
--   coinbase_outcome  Coinbase BTC-USD minute closes at the exact start and end (an exchange, so it can differ on close calls)
-- mismatch = true when any available reading disagrees with the official result.
-- Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261130000019_settlement_checks.sql
create table public.updown_settlement_checks (
  slug              text primary key references public.updown_windows (slug) on delete cascade,
  checked_at        timestamptz not null default now(),
  official          text not null check (official in ('up', 'down')),
  price_to_beat     numeric(18, 6),
  final_price       numeric(18, 6),
  meta_outcome      text check (meta_outcome in ('up', 'down')),
  feed_start        numeric(18, 6),
  feed_end          numeric(18, 6),
  feed_outcome      text check (feed_outcome in ('up', 'down')),
  coinbase_start    numeric(18, 6),
  coinbase_end      numeric(18, 6),
  coinbase_outcome  text check (coinbase_outcome in ('up', 'down')),
  mismatch          boolean not null default false,
  note              text
);
create index updown_settlement_checks_mismatch_idx on public.updown_settlement_checks (checked_at desc) where mismatch;
