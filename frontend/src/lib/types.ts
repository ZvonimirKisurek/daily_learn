/** Mirrors backend/app/api/schemas.py. */
import type { Track } from "./tracks";

export type TaskKind = "reading" | "hands_on" | "insight";
export type Category = "research" | "industry_news" | "engineering_blog" | "community" | "newsletter" | "researcher";

export interface ArticleRef { article_uuid: string; ref_id?: string | null; title: string; url: string; source: string; category: string }

export interface Task {
  id: string; kind: TaskKind; skill_slug: string; difficulty: number; title: string;
  completed: boolean; completed_at: string | null; points_awarded: number | null;
  attempt_count: number; evaluation_score: number | null; evaluation_passed: boolean | null; has_content: boolean;
  has_quiz: boolean; quiz_attempts: number; quiz_score: number | null; xp_awarded: number | null;
}

export interface RubricCriterion { name: string; description: string; max_points: number; must_pass: boolean }
export interface Rubric { pass_score: number; criteria: RubricCriterion[] }
export interface HandsOnStep { title: string; instructions: string; commands: string[]; expected_output: string }

export interface HandsOnSpec {
  title: string; skill_slug: string; difficulty: number; objective: string; prerequisites: string[]; project_layout: string[];
  steps: HandsOnStep[]; deliverable: string; submission_instructions: string; docs_to_consult: string[];
  estimated_minutes: number; stretch_goal: string | null; rubric: Rubric;
}

/** A human-written primary source from backend/curriculum/canon.yaml, picked by the planner for the day. */
export interface PrimarySource {
  id: string; kind: "paper" | "book" | "course" | "video" | "blog" | "doc"; title: string; authors: string; year: number;
  locator: string; url: string | null; level: number; minutes: number; summary: string; focus: string; guiding_question: string;
}

export interface ReadingMeta {
  chapter_title: string; skill_slug: string; difficulty: number; learning_goals: string[]; estimated_minutes: number;
  word_count: number; section_headings: string[]; inspiration: ArticleRef[]; quiz_questions: number | null;
  /** Absent on briefings generated before the mastery loop existed, and always null on the Project Management track. */
  primary_source?: PrimarySource | null;
}
export interface InsightMeta {
  headline: string; thesis: string; skill_slug: string; body: string | null; word_count: number; evidence: ArticleRef[];
  /** true: the learner writes a 150-250 word memo; headline is the question and thesis the neutral context. */
  memo?: boolean;
}

/** Advisory grade of a memo: two independent passes, combined by code (provisional when they disagree). */
export interface MemoEvaluation {
  score: number; passed: boolean; provisional: boolean; autofail: string[]; pass_scores: number[];
  summary: string; strengths: string[]; problems: string[]; how_to_improve: string[]; feedback_markdown: string;
}
export interface MemoResult { evaluation: MemoEvaluation | null; xp: number; briefing_completed: boolean; words: number }

/** Which learning-path level/topic a lesson taught. Null on briefings made before the learning path (not gated). */
export interface LessonInfo {
  track?: Track; level: number; of: number; tier: number; tier_name: string; title: string; topic: string; review: boolean;
  lesson_number: number; lessons_required: number;
  /** The level's university reading list (courses, books, papers). Absent on lessons made before it existed. */
  canon?: string[];
}

export interface Briefing {
  id: string; day: string; completed_at: string | null; tasks: Task[]; level: number | null; track: Track;
  review_status?: ReviewStatus;
  payload: { lesson: LessonInfo | null; morning_reading: ReadingMeta; hands_on_task: HandsOnSpec; market_insight: InsightMeta };
}

export interface DayPlan {
  day: number; focus: string; skill_slug: string; intensity: "light" | "normal" | "stretch";
  reading_hint: string; build_hint: string;
}
export interface RoadmapInfo { index: number; of: number; title: string; goal: string; deliverable: string; milestones: string[]; quarter?: Quarter | null }

export interface WeeklyTheme {
  id: string; week_start: string;
  theme: {
    title: string; rationale: string; seminar_overview: string; core_questions: string[]; market_signals: string[]; focus_skills: string[];
    learning_objectives: string[]; key_articles: ArticleRef[]; daily_plan: DayPlan[]; roadmap: RoadmapInfo | null;
    math_topics?: string[] | null;
  };
}

export interface Skill {
  slug: string; name: string; track: Track; level: number; target: number; percent_to_target: number; delta_7d: number;
  history: { at: string; level: number }[];
}

export interface Today { date: string; track: Track; state: "ready" | "pending" | "rest"; briefing: Briefing | null; weekly_theme: WeeklyTheme | null; skills: Skill[] }
/** /api/next: the lesson to do next. `date` is the lesson's day, `today` the real date; 'continue' = an earlier unfinished day. */
export interface NextLesson extends Today { today: string; mode: "today" | "continue"; unfinished: number }

export interface Completion {
  task: Task; skill: { slug: string; level: number; delta: number }; briefing_completed: boolean; already_completed: boolean; xp: number;
}

export interface CriterionResult { criterion: string; points: number; max_points: number; evidence: string }
/** The acceptance-test result, parsed by code from the learner's `pytest -v` output. */
export interface TestReport {
  expected: number; passed: number; failed: string[]; missing: string[]; all_passed: boolean;
  results: Record<string, string>; summary_line: string | null;
}
export interface Evaluation {
  criteria: CriterionResult[]; score: number; passed: boolean; summary: string; strengths: string[]; problems: string[];
  how_to_improve: string[]; feedback_markdown: string; tests?: TestReport | null;
}
export interface AcceptanceTests {
  path: string; code: string; test_names: string[]; interface: string[];
  status: "verified" | "unverified"; detail: string; run_command: string;
}
export interface SubmissionResult {
  task: Task; evaluation: Evaluation; passed: boolean; skill: { slug: string; level: number; delta: number } | null;
  briefing_completed: boolean; attempts_used: number; attempts_max: number; xp: number;
}

export interface TaskDetail {
  task: Task; day: string; attempts_used: number; attempts_max: number;
  reading: (ReadingMeta & { content: string | null }) | null;
  hands_on: HandsOnSpec | null; insight: InsightMeta | null;
  submission: string | null; evaluation: Evaluation | null;
  /** True when the task belongs to a past day: it stays readable but can no longer be submitted. */
  archived: boolean;
  /** The learner's notebook text for this task ("" if none). */
  notes: string;
  /** The reading quiz, without answers (reading tasks on the learning path). */
  quiz: PublicQuestion[] | null;
  lesson: LessonInfo | null;
  /** Why this task cannot be done yet (lesson order), or null. */
  locked: string | null;
  track: Track;
  acceptance_tests?: AcceptanceTests | null;
  test_output?: string | null;
  /** Revealed once the task is passed or every attempt is used. */
  reference_solution?: { path: string; content: string }[] | null;
}

// ------------------------------------------------------------------------------------------------ learning path
export interface PublicQuestion { question: string; options: string[]; tier: number | null }
export interface ChoiceResult { correct: boolean; chosen: number; answer: number | null; explanation: string | null }
export interface QuizResult { passed: boolean; correct: number; total: number; pass_mark: number; results: ChoiceResult[]; attempts: number; completion: Completion | null }

export type LevelStatus = "completed" | "current" | "locked";
export interface PathLevel {
  index: number; tier: number; tier_name: string; skill: string; title: string; summary: string; topics: string[];
  status: LevelStatus; via: "exam" | "placement" | null; score: number | null; total: number | null;
}
export interface Progress {
  track: Track; track_label: string;
  level: { index: number; tier: number; tier_name: string; skill: string; title: string; summary: string; topics: string[]; lessons_required: number };
  levels_total: number; lessons_done: number; graduated: boolean;
  exam: {
    unlocked: boolean; attempts_today: number; attempts_max: number; pass_percent: number; questions: number;
    last: { correct: number; total: number; passed: boolean | null; submitted_at: string } | null; open_exam_id: string | null;
  };
  xp_total: number; xp_today: number; streak_days: number; knowledge_score: number;
  placement: { taken: boolean; available_today: boolean };
  path: PathLevel[];
}

export type ExamKind = "placement" | "level";
export interface Exam { id: string; kind: ExamKind; track: Track; level: number | null; level_title: string | null; questions: PublicQuestion[]; total: number; pass_mark: number | null }
export interface ExamResult {
  id: string; kind: ExamKind; track: Track; level: number | null; correct: number; total: number; passed: boolean | null; pass_mark: number | null;
  results: (ChoiceResult & { question: string; options: string[] })[];
  previous_level: number; new_level: number; new_level_title: string; xp: number;
  placement: { known_tier: number; start_level: number; tiers: { tier: number; name: string; correct: number; total: number }[] } | null;
}

export interface SkillMatch { skill_slug: string; skill_name: string; similarity: number; strength: "strong" | "moderate" | "weak" }

export interface FeedItem {
  id: string; title: string; url: string; source_slug: string; source_name: string; category: Category;
  published_at: string; summary: string | null; ai_summary: string | null; engagement: number | null;
  skill_match: SkillMatch | null; relevance: number; also_covered_by: string[];
}

export interface FeedPage { items: FeedItem[]; next_cursor: string | null; for_level: { index: number; title: string; tier_name: string; skill: string } | null }
export interface FeedQuery { track?: Track; category?: Category; skill?: string; sort?: "recent" | "relevance" | "for_you"; min_strength?: "moderate" | "strong"; cursor?: string; limit?: number }

// ------------------------------------------------------------------------------------------------ Phase 11: Bitcoin
export type BitcoinHorizonKey = "1d" | "3d" | "7d" | "14d";
export interface BitcoinPrice { price_usd: number; source: string; fetched_at: string }
export interface BitcoinNews {
  id: string; source_name: string; title: string; url: string; summary: string; btc_relevant: boolean; published_at: string;
}
export interface BitcoinHorizon {
  key: BitcoinHorizonKey; label: string; days: number; target_date: string; predicted_price: number;
  /** Forecast vs the price at prediction time, in percent. */
  change_pct: number;
  /** Probability (0-100) that the forecast DIRECTION is right. 50 = coin flip. */
  confidence: number;
  /** Cites headlines as [N#] (resolve via cited_news) and indicators as [T]. */
  reasoning: string;
  one_sigma_usd: number | null;
}
export interface BitcoinTechnicals {
  current_price: number; change_1d_pct: number | null; change_7d_pct: number | null; change_30d_pct: number | null;
  sma_7: number | null; sma_30: number | null; price_vs_sma7_pct: number | null; price_vs_sma30_pct: number | null;
  rsi_14: number | null; daily_sigma: number; annualised_vol_pct: number; high_30d: number | null; low_30d: number | null;
  one_sigma_move: Record<BitcoinHorizonKey, number>; days_of_history: number;
  macd: number | null; macd_signal: number | null; macd_hist: number | null; macd_hist_prev: number | null;
  bb_upper: number | null; bb_middle: number | null; bb_lower: number | null; bb_percent_b: number | null;
  bb_bandwidth_pct: number | null; bb_bandwidth_pctl: number | null;
  atr_14: number | null; atr_pct: number | null; ohlc_real: boolean;
}
export interface BitcoinPrediction {
  id: string; created_at: string; current_price: number; model: string; trigger: string;
  sentiment_score: number; sentiment_summary: string; technical_summary: string;
  horizons: BitcoinHorizon[];
  technicals: Partial<BitcoinTechnicals>;
  history: { date: string; close: number }[];
  cited_news: { ref: string; title: string; url: string; source: string }[];
}
export interface BitcoinRun {
  id: string; trigger: string; status: "queued" | "running" | "succeeded" | "failed"; error: string | null;
  created_at: string; started_at: string | null; finished_at: string | null;
  /** Queued for over 2 minutes: nothing is consuming the task queue. */
  stalled: boolean;
}
export interface BitcoinLatest { run: BitcoinRun | null; price: BitcoinPrice | null; prediction: BitcoinPrediction | null; news: BitcoinNews[]; disclaimer: string }

// ------------------------------------------------------------------------------------------------ Bitcoin bet advisor
export type BetAction = "BUY_YES" | "BUY_NO" | "HOLD_CASH" | "HALT";
export interface BetAdvice {
  id: string; created_at: string; action: BetAction; reason: string; shares: number; cost: number;
  /** `cost` is the stake in dollars; `multiplier` is the site's payout for the chosen side; `entry_price` = 1 / multiplier. */
  entry_price: number | null; prob_win: number | null; multiplier?: number | null; long_shot?: boolean; expected_return?: number | null;
  /** On a "no bet": the payout each side would need before it becomes a bet, and when to ask again. */
  need_up_x?: number | null; need_down_x?: number | null; next_check?: { hours: number; at: string; label: string } | null;
  record?: BetRecord; kelly_full: number | null; fraction: number;
  take_profit: number | null; stop_loss: number | null; max_profit: number; expected_profit: number;
  inputs: { balance: number; strike: number; up_x?: number; down_x?: number; min_bet?: number; hours_to_settle: number; settle_at: string };
  /** p_market: the quotes as a probability of UP; p_used: that probability moved toward the model's by `trust`. */
  market: { spot: number; spot_at: string; up_x?: number; down_x?: number; p_market?: number; margin?: number; p_used?: number; trust?: number };
  model: {
    forecast_at: string; forecast_age_hours: number; sigma_daily: number; stated_up_1d: number; shrink: number;
    calibrated_up_1d: number; calibration_note: string; p_yes: number;
  };
  bankroll: { balance: number; active: number; vault: number; peak: number; swept: number; pnl: number | null };
  warnings: string[];
}
/** What the advisor learned from settled days: how often the model beat the market, and the weight that earns it. */
export interface BetRecord { n: number; model_closer: number; bets: number; wins: number; trust: number; note: string }
export interface BetCheck {
  action: "SELL" | "HOLD"; rule: "exit" | "take_profit" | "stop_loss" | "hold"; reason: string; side: "BUY_YES" | "BUY_NO";
  sell_price: number; entry_price: number; prob_win_now: number; unrealized: number; shares: number; spot: number; strike: number; hours_left: number;
}
export interface BetOverview {
  /** The last check-in re-evaluated at the current BTC price. */
  live: { spot: number; p_yes: number; action: BetAction; changed: boolean; hours_left: number } | null;
  state: { balance: number; active: number; vault: number; peak: number; updated_at: string } | null;
  last: BetAdvice | null; open_position: boolean;
  history: { id: string; created_at: string; balance: number; vault: number; pnl: number | null; action: BetAction; shares: number;
             entry_price: number | null; cost: number; strike: number; is_reset: boolean }[];
  record?: BetRecord | null;
  defaults: { hours_to_settle: number; settle_at: string; settle_label: string; min_bet?: number };
  params: { min_edge: number; kelly: number; max_fraction: number; vault_share: number; take_profit: number; stop_loss: number; min_trade: number; fee: number };
  disclaimer: string;
}
export interface BitcoinPulse {
  price_updated: boolean; news_added: number; forecast: "current" | "started" | "running" | "cooldown" | "busy" | "error";
  reason: string | null; run_id: string | null;
}
export interface BetInput { balance: number; up_x: number; down_x: number; strike?: number; min_bet?: number; hours_to_settle?: number; reset?: boolean }

// ------------------------------------------------------------------------------------------------ 5m / 15m Up/Down
export interface UpDownWindow {
  slug: string; minutes: number; label: string; start_at: string; end_at: string; price_to_beat: number | null; at: string;
  btc: number; up_price: number; up_ask: number | null; down_ask: number | null; p_model: number | null;
  /** Coinbase + the measured gap to Chainlink at the window start: comparable with price_to_beat. */
  btc_index: number; basis: number | null;
}
export interface UpDownSignal {
  id: number; created_at: string; slug: string; side: "up" | "down"; p_model: number; price: number; stake: number; proven: boolean;
  outcome: "up" | "down" | null; minutes: number; detail: { label?: string };
}
export interface DailyPick {
  date: string; error?: string; settle_at?: string; spot?: number; hours?: number; updated_at?: string;
  forecast?: { stated_up_1d: number; calibrated_up_1d: number; note: string };
  best?: { strike: number; side: "yes" | "no"; edge: number; cost: number; p_win: number; stake: number; multiplier: number; advice: string } | null;
}
export interface UpDownStatus {
  running: boolean; last_tick: string | null; telegram: boolean; telegram_users?: number; windows: UpDownWindow[];
  model: { version: string; kind: string; created_at: string; proven: boolean; summary: string; review: string | null } | null;
  data: { windows_resolved: number; windows_total: number };
  signals: UpDownSignal[]; record: { settled: number; wins: number; pnl_per_dollar: number };
  daily: DailyPick | null; rule: { prob: number; min_edge: number; min_secs: number };
  /** Shadow auto-trading: the trades the bot would have placed on its own (no money moved). */
  shadow?: { text: string; mode: string; stopped: boolean; settled: number; won: number; pnl: number } | null;
}

export interface Quarter { index: number; title: string; weeks: [number, number]; public_deliverable: string; success_criteria: string[] }
// ------------------------------------------------------------------------------------- mastery loop
export type CardSource = "chapter" | "teachback" | "primary_source";
export interface ReviewCard {
  id: string; source: CardSource; skill_slug: string; prompt: string; due_on: string; reps: number; lapses: number;
  interval_days: number; ease: number; task_id: string | null; week_start: string | null; last_reviewed_at: string | null; has_reference: boolean;
}
export type ReviewQuizKind = "mcq" | "true_false" | "multi" | "match" | "write";
/** match: `options` is the left column, `right` the shuffled right column. */
export interface ReviewQuiz { variant: number; kind: ReviewQuizKind; question: string; options: string[]; right: string[] }
/** choices: mcq/true_false [i]; multi: every picked i; match: for each left item, the position of its right item. */
export interface ReviewQuizAnswer { choices: number[]; text: string }
export interface ReviewQuizResult {
  correct: boolean; answers: number[]; accepted: string[]; explanation: string; feedback: string | null; grade: number; next_due: string; remaining_due: number;
}
export interface RecallCheck { verdict: "correct" | "partial" | "incorrect"; missing_points: string[]; model_answer: string; feedback: string; suggested_grade: number }
export interface GradeResult { card: ReviewCard; next_due: string; remaining_due: number }

export interface Mastery {
  date: string;
  reviews: { due: number; overdue: number; active: number; next_7_days: number; reviewed_today: number; reviews_30d: number; retention_30d: number | null };
  gate: { locked: boolean; reasons: string[] };
  retro: { week_start: string; required: boolean; submitted: boolean };
  math: { attempted: number; correct: number; total: number; accuracy_30d: number | null };
  /** Unfinished lessons from recent past days that can still be done (late). */
  catchup?: CatchupItem[];
}
export interface CatchupItem {
  id: string; kind: TaskKind; title: string; skill_slug: string; attempt_count: number; day: string; has_tests: boolean; track?: string; expires_on: string | null;
}

export interface MilestoneEvidence { milestone: string; evidence: string }
export interface Retro {
  week_start: string; week_end: string; required: boolean; submitted: boolean; can_submit: boolean; blockers: string[];
  theme_title: string | null; milestones: string[]; deliverable: string | null; quarter: Quarter | null; roadmap_week: number | null;
  numbers: {
    tasks_done: number; tasks_total: number; by_kind: Record<string, { done: number; total: number }>; click_bursts: number;
    hands_on_passed: number; tests_all_passed: number; math_attempted: number; math_correct: number; reviews: number; review_retention: number | null;
  };
  teachback: { id: string; prompt: string; due_on: string; answered: boolean }[];
  retro: { submitted_at: string; milestone_evidence: MilestoneEvidence[]; reflection: string; decision: string; public_artifact_url: string | null } | null;
}
export interface RetroInput { milestone_evidence: MilestoneEvidence[]; reflection: string; decision: string; public_artifact_url: string | null }

export interface MathProblem {
  idx: number; topic: string; area: string; prompt: string; hint: string; attempted: boolean; correct: boolean | null;
  answer_given: string | null; expected: number | null; solution: string | null;
}
/** A learning path the app offers, whether the learner takes it, and where they are on it (/api/paths). */
export interface LearningPath {
  track: Track; label: string; short: string; blurb: string; active: boolean; position: number;
  level: number; level_title: string; tier_name: string; levels_total: number; placement_taken: boolean;
}
export interface MathDrill { day: string; problems: MathProblem[]; attempted: number; correct: number; total: number }
export interface MathAnswer {
  idx: number; correct: boolean; first_attempt: boolean; counted_correct: boolean; expected: number; solution: string;
  skill: { slug: string; level: number; delta: number } | null;
}

/** Content audit (Phase 0): how far a lesson's content has been checked. */
export type ReviewStatus = "legacy_unreviewed" | "unreviewed" | "flagged" | "reviewed";
export type AuditType = "quiz_item" | "exam_item" | "rubric" | "reading" | "code_task";
export interface AuditItem { type: AuditType; id: string; why: string; checklist: string[]; r0?: Record<string, unknown> | null }
export interface AuditReviewInput {
  artifact_type: AuditType; artifact_id: string; reviewer: string; role: "R1" | "R2";
  verdict: "approve" | "fix" | "reject" | "flag"; checklist: Record<string, boolean>; notes: string | null; minutes: number | null;
}

/** Code katas: hand-written coding exercises graded only by their pytest suite (backend/curriculum/katas). */
export interface KataProgress { attempts: number; passed: boolean; passed_at: string | null; solution_revealed: boolean; last_report: TestReport | null }
export interface TestReport { expected: number; passed: number; failed: string[]; missing: string[]; all_passed: boolean; results: Record<string, string>; summary_line: string | null }
export interface KataSummary { id: string; title: string; debug_title: string | null; level: number; topic: string; minutes: number; difficulty: number; requires: string[]; progress: KataProgress }
export interface KataLevel { level: number; title: string; skill: string; katas: KataSummary[] }
export interface KataList { current_level: number | null; tracking: boolean; levels: KataLevel[] }
export interface KataFile { path: string; content: string }
export interface KataDetail extends KataSummary {
  level_title: string; skill: string; why: string; bridge: string; task: string; hints: string[]; starter: KataFile; tests: KataFile;
  test_names: string[]; install_command: string; run_command: string; solution: KataFile | null; tracking: boolean;
  prev_id: string | null; next_id: string | null; debug: KataDebug | null;
}
export interface KataSubmitResult {
  passed: boolean; first_pass: boolean; report: TestReport; summary: string; progress: KataProgress; solution: KataFile | null;
  skill: { slug: string; level: number; delta: number } | null;
}
export interface KataDebugAttempt {
  created_at: string; marked_lines: number[]; prompt: string; located: boolean; applied: boolean; note: string | null; patch: string | null;
  changed_lines: number; report: TestReport | null; passed: boolean;
}
export interface KataDebug {
  title: string; symptom: string; code: string; hints: string[]; failing_output: string; max_marked_lines: number;
  bug_lines: number[] | null; explanation: string | null; attempts: KataDebugAttempt[];
}
export interface KataDebugResult {
  passed: boolean; first_pass: boolean; located: boolean; applied: boolean; note: string; patch: string; changed_lines: number; too_big: boolean;
  report: TestReport | null; summary: string; progress: KataProgress; skill: { slug: string; level: number; delta: number } | null;
  explanation: string | null; bug_lines: number[] | null; solution: KataFile | null;
}

/** The daily habit (/api/habit): a streak kept by real recall, earned freezes, and today's goal for every active path. */
export type HabitDayState = "active" | "frozen" | "rest" | "missed" | "today";
export interface Habit {
  today: string;
  streak: {
    current: number; best: number; freezes: number; freezes_max: number; kept_today: boolean;
    milestone: number | null; next_milestone: number | null; days_to_next_freeze: number | null;
  };
  fresh_start: { previous: number; best: number } | null;
  month: { active_days: number; days_so_far: number };
  recent: { day: string; state: HabitDayState }[];
  goal: {
    reviews: { done: number; target: number };
    tracks: { track: string; label: string; state: "done" | "open" | "none" }[];
    met: boolean;
  };
}
