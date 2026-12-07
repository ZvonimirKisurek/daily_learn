-- Gold (XAU/USD) intraday research and shadow trading (app/gold). PAPER ONLY: no money moves, no order is ever sent.
--   gold_bars_1m   minute bars with BOTH sides of the book (bid and ask OHLC), so every fill pays the real spread.
--                  source 'dukascopy' = history (XAUUSD, EURUSD); source 'gate' = built from the live Gate XAU_USDT quotes.
--   gold_events    US macro releases (NFP, CPI, FOMC, other high-impact USD news) with their exact time.
--   gold_macro     daily series from FRED (10y real yield DFII10, broad dollar DTWEXBGS), used one day late.
--   gold_quotes    the live best bid / ask of the Gate XAU_USDT perpetual every tick (the price you could really get).
--   gold_research  each walk-forward study (report + the rules the shadow loop should trade next).
--   gold_trades    shadow trades of every rule, filled at the live ask/bid after a delay, with fees.
-- Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261207000024_gold.sql
create table if not exists public.gold_bars_1m (
  symbol text not null,
  source text not null,
  t timestamptz not null,               -- the minute's open time (UTC)
  bo double precision not null, bh double precision not null, bl double precision not null, bc double precision not null,
  ao double precision not null, ah double precision not null, al double precision not null, ac double precision not null,
  primary key (symbol, source, t)
);

create table if not exists public.gold_events (
  at timestamptz not null,
  kind text not null,                   -- 'nfp' | 'cpi' | 'fomc' | 'other'
  title text not null default '',
  impact text not null default 'high',
  forecast text, previous text, actual text,
  source text not null default '',
  primary key (at, kind)
);

create table if not exists public.gold_macro (
  series text not null,
  d date not null,
  value double precision not null,
  primary key (series, d)
);

create table if not exists public.gold_quotes (
  t timestamptz primary key,
  bid double precision not null,
  ask double precision not null,
  mark double precision,
  funding double precision,
  bid_sz double precision,
  ask_sz double precision
);

create table if not exists public.gold_research (
  id bigserial primary key,
  created_at timestamptz not null default now(),
  months int not null,
  report jsonb not null,
  active jsonb not null default '[]'::jsonb   -- [{rule, params, why}] the shadow loop trades these
);

create table if not exists public.gold_trades (
  id bigserial primary key,
  rule text not null,
  params jsonb not null default '{}'::jsonb,
  side smallint not null check (side in (-1, 1)),
  signal_at timestamptz not null,
  opened_at timestamptz,
  entry double precision,
  stop double precision,
  target double precision,
  close_by timestamptz not null,
  closed_at timestamptz,
  exit double precision,
  exit_reason text,                     -- 'stop' | 'target' | 'time' | 'missed'
  qty_oz double precision not null default 1,
  fees double precision,
  pnl double precision,                 -- USD after fees, for qty_oz ounces
  status text not null default 'pending' check (status in ('pending', 'open', 'closed', 'missed')),
  unique (rule, signal_at)
);
create index if not exists gold_trades_status on public.gold_trades (status);
