-- Guest fees: 1% of every winning guest bet's profit, owed to the owner and settled in batches (app/fees.py).
-- One row per event: a fee accrued on a won bet, a payment the owner confirmed, or a fee the owner waived.
-- charged = false marks fees accrued while FEES_ENABLED was off: tracked for the owner, never billed to the guest.
-- Additive only. Apply with:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261129000018_guest_fees.sql
create table public.guest_fees (
  id          bigserial primary key,
  created_at  timestamptz not null default now(),
  chat_id     text not null,
  kind        text not null check (kind in ('fee', 'payment', 'waive')),
  amount      numeric(18, 4) not null check (amount > 0),   -- always positive; payments and waivers reduce what is owed
  charged     boolean not null default true,
  bet_id      bigint references public.bets_placed (id) on delete set null,
  tx_ref      text,                                         -- a payment's transaction hash, when known
  note        text
);
create index guest_fees_chat_idx on public.guest_fees (chat_id, created_at);
create unique index guest_fees_one_per_bet on public.guest_fees (bet_id) where kind = 'fee';
