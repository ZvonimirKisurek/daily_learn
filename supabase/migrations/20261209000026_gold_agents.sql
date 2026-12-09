-- Gold shadow agents (app/gold/agents.py): every signal is paper-traded by three agents that differ only in how they
-- are filled on Gate's real XAU_USDT quotes. PAPER ONLY: no order is ever sent.
--   pessimistic   60 s late, $0.30 worse ($1.20 after a release), taker fee 0.05%
--   realistic     15 s late, $0.10 worse ($0.60 after a release), taker fee 0.05%   (you, placing the Telegram ping)
--   optimistic    at once at the best bid / ask, no slippage, maker fee 0.02%         (a bot with limit orders)
-- Trades recorded before this migration were all filled the realistic way, so they become the realistic agent's.
-- Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261209000026_gold_agents.sql
alter table public.gold_trades add column if not exists agent text not null default 'realistic';
alter table public.gold_trades drop constraint if exists gold_trades_agent_check;
alter table public.gold_trades add constraint gold_trades_agent_check check (agent in ('pessimistic', 'realistic', 'optimistic'));
alter table public.gold_trades drop constraint if exists gold_trades_rule_signal_at_key;
alter table public.gold_trades drop constraint if exists gold_trades_agent_rule_signal_at_key;
alter table public.gold_trades add constraint gold_trades_agent_rule_signal_at_key unique (agent, rule, signal_at);
