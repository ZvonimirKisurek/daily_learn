-- A fourth gold shadow agent, "lowcost" (app/gold/agents.py): the same signals filled the way a cheap broker would
-- (raw-spread CFD type: ~$0.50 spread, $0.035/oz commission per side, overnight swap) instead of Gate's 0.05% fee.
-- Paper only, no money moves. Additive. Apply BEFORE restarting the gold container with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261211000028_gold_lowcost_agent.sql
alter table public.gold_trades drop constraint if exists gold_trades_agent_check;
alter table public.gold_trades add constraint gold_trades_agent_check
  check (agent in ('pessimistic', 'realistic', 'optimistic', 'lowcost'));
