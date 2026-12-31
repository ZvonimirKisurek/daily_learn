-- The deep gold model (app/gold/deep): PAPER ONLY, no order is ever sent.
--   gold_world       one row per hour: counts of world events and news topics (GDELT), raw, in the order of world.NAMES
--   gold_news        gold headlines as our reader saw them, with what it understood (who buys or sells how much)
--   gold_deep_model  every version of the network: trained weekly, taught daily and after each trade; one is live
--   gold_deep_log    one row per hour: what the model wanted and why, written BEFORE the outcome is known
-- Rates, positions and each country's gold go into the existing gold_macro (series COT_*, RES_<country>); its trades go
-- into the existing gold_trades as rule 'deep'. Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261231000032_gold_deep.sql
create table if not exists public.gold_world (
  t timestamptz primary key,            -- the hour's closing time
  files smallint not null,              -- how many of its four 15-minute files existed
  counts real[] not null
);

create table if not exists public.gold_news (
  id bigserial primary key,
  seen_at timestamptz not null default now(),
  published timestamptz,
  title text not null unique,
  url text not null default '',
  source text not null default '',
  kind text not null,                   -- 'official' | 'driver' | 'price' | 'other'
  country text,
  side smallint not null default 0,     -- +1 buys, -1 sells
  tonnes double precision,
  score double precision not null default 0,
  alerted boolean not null default false
);
create index if not exists gold_news_seen on public.gold_news (seen_at);

create table if not exists public.gold_deep_model (
  id bigserial primary key,
  created_at timestamptz not null default now(),
  kind text not null check (kind in ('study', 'weekly', 'daily', 'trade')),   -- study: a test on unseen history, no weights
  live boolean not null default false,
  parent bigint,                        -- the weekly model it grew from
  metrics jsonb not null default '{}'::jsonb,
  weights bytea not null
);
create unique index if not exists gold_deep_model_live on public.gold_deep_model (live) where live;

create table if not exists public.gold_deep_log (
  t timestamptz primary key,            -- the hour's closing time = when it decided
  model bigint not null,
  price double precision not null,
  p double precision not null,          -- the position it wants, -1..1
  book double precision not null,       -- the books' part of the forecast (a yearly Sharpe ratio)
  net double precision not null,        -- the network's part, as used
  net_daily double precision not null,  -- ... from the network that learns every day
  net_weekly double precision not null, -- ... from the weekend's, which has not learned since
  trust_book double precision not null,
  trust_net double precision not null,
  drift double precision not null,      -- the average gain of holding gold, taken out of the forecasts
  up double precision not null,         -- its chance that gold is higher a day later
  doubt double precision not null,
  why jsonb not null default '{}'::jsonb,
  day double precision,                 -- filled in later: what gold did the next day and week, in units of volatility
  week double precision
);

alter table public.gold_world enable row level security;
alter table public.gold_news enable row level security;
alter table public.gold_deep_model enable row level security;
alter table public.gold_deep_log enable row level security;
