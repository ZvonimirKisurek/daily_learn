-- Selectable learning PATHS, and the Project Management path that replaces the Management & Leadership track.
--   * New track key 'pm' (Project Management: project -> program -> portfolio manager -> PMO lead) with its own skills,
--     learning path position, exams, lessons and feed.
--   * 'management' becomes a LEGACY track: nothing is deleted. Its lessons, exams, skills and review cards stay in the
--     database; the app simply no longer shows or schedules them (review counts only cards of active paths).
--   * learner_paths: which paths the learner takes. Both 'ai' and 'pm' start active.
-- Apply on the server:
--   docker exec -i mlearning-db-1 psql -U mlesprint -d mlesprint -1 -v ON_ERROR_STOP=1 < supabase/migrations/20261215000030_learning_paths.sql
set search_path = public, extensions;

-- 1. Allow the new track key everywhere a track is stored.
alter table public.skills            drop constraint if exists skills_track_check;
alter table public.skills            add  constraint skills_track_check            check (track in ('ai', 'management', 'pm'));
alter table public.sources           drop constraint if exists sources_track_check;
alter table public.sources           add  constraint sources_track_check           check (track in ('ai', 'management', 'pm'));
alter table public.exams             drop constraint if exists exams_track_check;
alter table public.exams             add  constraint exams_track_check             check (track in ('ai', 'management', 'pm'));
alter table public.daily_briefings   drop constraint if exists daily_briefings_track_check;
alter table public.daily_briefings   add  constraint daily_briefings_track_check   check (track in ('ai', 'management', 'pm'));
alter table public.learner_progress  drop constraint if exists learner_progress_track_check;
alter table public.learner_progress  add  constraint learner_progress_track_check  check (track in ('ai', 'management', 'pm'));
alter table public.level_completions drop constraint if exists level_completions_track_check;
alter table public.level_completions add  constraint level_completions_track_check check (track in ('ai', 'management', 'pm'));
alter table public.level_embeddings  drop constraint if exists level_embeddings_track_check;
alter table public.level_embeddings  add  constraint level_embeddings_track_check  check (track in ('ai', 'management', 'pm'));

-- 2. The learner's paths.
create table if not exists public.learner_paths (
  track      text primary key check (track in ('ai', 'management', 'pm')),
  active     boolean not null default true,
  position   int not null default 0,
  updated_at timestamptz not null default now()
);
insert into public.learner_paths (track, active, position) values ('ai', true, 1), ('pm', true, 2), ('management', false, 9)
on conflict (track) do nothing;
alter table public.learner_paths enable row level security;

-- 3. A fresh position on the Project Management path (start with the placement exam).
insert into public.learner_progress (id, track) values ((select coalesce(max(id), 0) + 1 from public.learner_progress), 'pm')
on conflict do nothing;

-- 4. The PM skill graph.
insert into public.skills (slug, name, level, target, track, description) values
  ('pm-foundations', 'Project Foundations', 0, 85, 'pm',
   'Project management foundations: what a project is, project lifecycles predictive agile hybrid, PMBOK principles, PRINCE2, business case, project charter, initiating a project, the project manager role, RACI, RAID log, status reporting'),
  ('pm-planning', 'Scope, Schedule & Estimating', 0, 85, 'pm',
   'Project planning: requirements, scope statement, work breakdown structure WBS, activities and dependencies, network diagrams, critical path method CPM, float, Gantt charts, estimating, three-point and PERT estimates, planning fallacy, reference class forecasting, crashing and fast-tracking, cost baseline, contingency and management reserve'),
  ('pm-control', 'Monitoring & Control', 0, 85, 'pm',
   'Project monitoring and control: earned value management EVM, planned value, earned value, actual cost, CPI, SPI, EAC, ETC, VAC, TCPI, S-curves, integrated change control, change control board, quality management QA and QC, cost of quality, project closure and lessons learned'),
  ('pm-risk', 'Risk & Procurement', 0, 80, 'pm',
   'Project risk and procurement: risk register, probability-impact matrix, expected monetary value EMV, decision trees, Monte Carlo schedule risk, risk responses for threats and opportunities, contingency, contract types fixed price time and materials cost-reimbursable, procurement, vendor management, claims'),
  ('pm-agile', 'Agile & Hybrid Delivery', 0, 80, 'pm',
   'Agile and hybrid delivery: Scrum roles events and artifacts, Kanban, flow, WIP limits, cycle time, velocity, burn-down and burn-up charts, release planning, user stories, hybrid lifecycles, scaling agile, SAFe, choosing a delivery approach'),
  ('pm-people', 'Stakeholders & Team Leadership', 0, 80, 'pm',
   'Leading projects through people: stakeholder analysis and engagement, power interest grid, communication management plan, communication channels, team development, conflict resolution, negotiation, servant leadership, motivation, virtual teams, sponsor management'),
  ('pm-program', 'Program Management', 0, 80, 'pm',
   'Program management: program vs project vs portfolio, PMI Standard for Program Management, Managing Successful Programmes MSP, benefits realisation management, benefits maps and register, program governance, interdependencies, integrated roadmap, tranches, program business case and finances, PgMP'),
  ('pm-portfolio', 'Portfolio Management & PMO', 0, 80, 'pm',
   'Portfolio management and the PMO: strategic alignment, project selection and prioritisation, scoring models, NPV IRR payback, cost of delay and WSJF, capacity and resource planning, portfolio balancing, efficient frontier, stopping projects, portfolio governance and reviews, value management, lean portfolio management, PMO types, P3M3 maturity, PfMP')
on conflict (slug) do nothing;

-- 5. The PM drill: small calculations (earned value, critical path, PERT, NPV, EMV...) generated and graded by code.
create table if not exists public.pm_drill_attempts (
  id          uuid primary key default gen_random_uuid(),
  day         date not null,
  idx         int  not null check (idx between 0 and 9),
  topic       text not null,
  answer      text not null,
  correct     boolean not null,            -- the FIRST attempt; later attempts are practice and never change it
  tries       int not null default 1,
  points      real not null default 0,
  created_at  timestamptz not null default now(),
  unique (day, idx)
);
create index if not exists pm_drill_attempts_topic_idx on public.pm_drill_attempts (topic, day);
alter table public.pm_drill_attempts enable row level security;
