-- Spaced review as a quiz: each card caches a few generated quick questions (multiple choice and true/false) so a review
-- is a click, not a self-rating. Generated once per card on first review by an LLM, then reused; the variant shown rotates
-- with reps + lapses so a card answered wrong comes back as a different question.
--   quiz: {"items": [{"kind": "mcq"|"true_false", "question", "options", "answer", "explanation"}, ...]}
-- Additive only; until it is applied the quiz still works but is regenerated on every review (slower, costs more). Apply with:
--   psql "$DATABASE_URL" -1 -v ON_ERROR_STOP=1 -f supabase/migrations/20261210000027_review_quiz.sql
alter table public.review_cards add column if not exists quiz jsonb;
