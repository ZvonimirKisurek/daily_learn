-- The edge study for the 5m/15m Up/Down markets (app/updown/edge.py): record what the crowd may price slowly, and let a
-- fourth shadow agent ("edge") trade the residual model. No money moves.
--   updown_snapshots.micro: per live tick, the order book near the top of both outcome tokens (best bids, resting size
--     within 3 cents of the best bid / ask), the BTC perp mid and funding (Binance, else Bybit), and the edge model's P(Up).
--   agent_trades.agent: allow 'edge'.
-- Additive only; the live loop keeps working (without these extras) until it is applied. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261203000022_updown_micro.sql
alter table public.updown_snapshots add column if not exists micro jsonb;

alter table public.agent_trades drop constraint if exists agent_trades_agent_check;
alter table public.agent_trades add constraint agent_trades_agent_check
  check (agent in ('pessimistic', 'realistic', 'optimistic', 'edge'));
