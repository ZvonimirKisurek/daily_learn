/** Mirrors backend/app/api/schemas.py. */
import type { Track } from "./tracks";

export type TaskKind = "reading" | "hands_on" | "insight";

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

/** Hands-free lessons (GET /api/tasks/{id}/audio/script). */
export interface AudioScript { kind: "reading" | "insight"; title: string; text: string; chars: number; server_audio: boolean; ready: boolean }
