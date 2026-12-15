-- One-off reset of the spaced-review backlog (data only, no schema change). Every active card that is due today or
-- earlier is rescheduled into the future, 5 a day starting tomorrow, oldest first, so "due now" drops to 0 and the
-- backlog comes back at the new daily pace (REVIEW_DAILY_LIMIT=5). Nothing is deleted: cards, their intervals/ease and
-- the whole review_log history are kept. Running it again only re-spreads whatever is due at that moment.
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261215000029_review_backlog_reset.sql
update public.review_cards r
   set due_on = current_date + 1 + ((s.rn - 1) / 5)::int
  from (select id, row_number() over (order by due_on, created_at) as rn
          from public.review_cards
         where not suspended and due_on <= current_date) s
 where r.id = s.id;
