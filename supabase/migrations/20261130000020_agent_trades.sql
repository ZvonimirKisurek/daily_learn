-- Three shadow agents for the 5m/15m Up/Down markets (app/updown/agents.py): pessimistic, realistic, optimistic.
-- Each one watches every tick with its own rule (how sure, how much edge, how much time left) and its own execution
-- (how many seconds until the order is filled, how many cents worse). No money moves. Flat stake per trade, no daily
-- stop, so the three records stay comparable: they answer "which signals can we call" and "how must we trade".
-- status: pending (signal seen, waiting for its fill time) -> open (filled) -> won / lost; or missed (no fill possible).
-- Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261130000020_agent_trades.sql
create table public.agent_trades (
  id            bigserial primary key,
  created_at    timestamptz not null default now(),                  -- when the agent's rule fired
  agent         text not null check (agent in ('pessimistic', 'realistic', 'optimistic')),
  slug          text not null references public.updown_windows (slug) on delete cascade,
  minutes       int not null,
  side          text not null check (side in ('up', 'down')),
  p_model       numeric(6, 4) not null,                              -- the model's probability of this side at the signal
  signal_price  numeric(7, 5) not null,                              -- cost per share at the signal, fee included
  secs_left     int not null,                                        -- seconds left in the window at the signal
  model_version text,
  fill_due      timestamptz not null,
  fill_at       timestamptz,
  price         numeric(7, 5),                                       -- what it paid per share: fee and slippage included
  stake         numeric(18, 2) not null check (stake > 0),
  status        text not null default 'pending' check (status in ('pending', 'open', 'missed', 'won', 'lost')),
  pnl           numeric(18, 2),
  settled_at    timestamptz,
  unique (agent, slug, side)
);
create index agent_trades_created_idx on public.agent_trades (created_at desc);
create index agent_trades_pending_idx on public.agent_trades (slug) where status = 'pending';
