"""API response models.

Pydantic plays two roles in this app, with the same machinery:
  * LLM boundary (curriculum/schemas.py): an untrusted, probabilistic producer must satisfy a contract.
  * HTTP boundary (this file): FastAPI uses `response_model` to (1) serialise, (2) DROP any field not declared
    (nothing leaks accidentally, e.g. raw embeddings), (3) validate what we send, and (4) generate the
    OpenAPI schema the frontend's TypeScript types mirror.
The briefing models below *inherit* the LLM output models, so the shape the model is asked to produce and the
shape the UI receives cannot drift apart - one source of truth, extended with the fields our code added
(real URLs resolved from article ids).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.curriculum.schemas import HandsOnTask, TaskEvaluationSchema, WeeklyThemeOutput
from app.ingestion.models import Category


class ArticleRefOut(BaseModel):
    article_uuid: str
    ref_id: str | None = Field(default=None, description="the [A7] id used in the text's citations")
    title: str
    url: str
    source: str
    category: str


class PrimarySourceOut(BaseModel):
    id: str
    kind: str
    title: str
    authors: str
    year: int
    locator: str = Field(description="what to read: a chapter, sections, a video")
    url: str | None = Field(description="written by a human in canon.yaml, never by the model; null = search the title")
    level: int
    minutes: int
    summary: str
    focus: str = Field(description="what to read today and what to look for (chosen by the planner)")
    guiding_question: str = Field(description="answer it from memory afterwards; it is also a review card")


class ReadingOut(BaseModel):
    chapter_title: str
    skill_slug: str
    difficulty: int
    learning_goals: list[str]
    estimated_minutes: int
    word_count: int
    section_headings: list[str]
    inspiration: list[ArticleRefOut]
    quiz_questions: int | None = Field(default=None, description="number of quiz questions (null on lessons made before quizzes)")
    primary_source: PrimarySourceOut | None = Field(default=None, description="absent on briefings generated before Phase 10")


class InsightOut(BaseModel):
    headline: str
    thesis: str
    skill_slug: str
    body: str | None = Field(default=None, description="the ~500-word essay (older lessons); null when the learner writes a memo")
    word_count: int
    evidence: list[ArticleRefOut]
    memo: bool = Field(default=False, description="true: headline is the question, thesis the neutral context; the learner writes a memo")


class LessonInfo(BaseModel):
    track: str = "ai"
    canon: list[str] = Field(default_factory=list, description="the level's university reading list (courses, books, papers)")
    level: int
    of: int
    tier: int
    tier_name: str
    title: str
    topic: str
    review: bool
    lesson_number: int
    lessons_required: int


class BriefingPayloadOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lesson: LessonInfo | None = Field(default=None, description="the learning-path level/topic this lesson taught (null: legacy briefing)")
    morning_reading: ReadingOut
    hands_on_task: HandsOnTask
    market_insight: InsightOut


class TaskOut(BaseModel):
    id: UUID
    kind: Literal["reading", "hands_on", "insight"]
    skill_slug: str
    difficulty: int
    title: str
    completed: bool
    completed_at: datetime | None
    points_awarded: float | None
    attempt_count: int = 0
    evaluation_score: int | None = None
    evaluation_passed: bool | None = None
    has_content: bool = False
    has_quiz: bool = False
    quiz_attempts: int = 0
    quiz_score: int | None = None
    xp_awarded: int | None = None


class BriefingOut(BaseModel):
    id: UUID
    day: date
    completed_at: datetime | None
    level: int | None = Field(default=None, description="learning-path level; null = a legacy briefing whose tasks are not gated")
    track: str = "ai"
    review_status: str = Field(default="legacy_unreviewed", description="content audit: legacy_unreviewed | unreviewed | flagged | reviewed")
    payload: BriefingPayloadOut
    tasks: list[TaskOut]


class RoadmapInfo(BaseModel):
    index: int
    of: int
    title: str
    goal: str
    deliverable: str
    milestones: list[str]
    quarter: dict | None = Field(default=None, description="the roadmap quarter this week belongs to, with its public deliverable")


class WeeklyThemeBody(WeeklyThemeOutput):
    key_articles: list[ArticleRefOut]
    roadmap: RoadmapInfo | None = None
    math_topics: list[str] | None = Field(default=None, description="this week's math-drill topics (roadmap mode)")


class WeeklyThemeOut(BaseModel):
    id: UUID
    week_start: date
    theme: WeeklyThemeBody


class HistoryPoint(BaseModel):
    at: datetime
    level: float


class SkillOut(BaseModel):
    slug: str
    name: str
    track: str = Field(default="ai", description="which learning track (and so which skill graph) the skill belongs to")
    level: float
    target: float
    percent_to_target: float = Field(description="level / target * 100, capped at 100")
    delta_7d: float = Field(description="points gained in the last 7 days")
    history: list[HistoryPoint]


class TodayOut(BaseModel):
    date: date
    track: str = "ai"
    state: Literal["ready", "pending", "rest"] = Field(description="'pending' = no lesson generated yet for today; 'rest' = a weekend, no lesson is made")
    briefing: BriefingOut | None
    weekly_theme: WeeklyThemeOut | None
    skills: list[SkillOut]


class NextOut(TodayOut):
    """/api/next: the lesson to do next. `date` is that lesson's day; `today` is the real date."""
    today: date
    mode: Literal["today", "continue"] = Field(description="'continue' = an earlier day you have not finished")
    unfinished: int = Field(description="unfinished lessons up to today, this one included")


class SkillDelta(BaseModel):
    slug: str
    level: float
    delta: float


class CompletionOut(BaseModel):
    task: TaskOut
    skill: SkillDelta
    briefing_completed: bool
    already_completed: bool
    xp: int = Field(default=0, description="XP earned by this completion (incl. the lesson bonus)")


class SkillMatch(BaseModel):
    skill_slug: str
    skill_name: str
    similarity: float = Field(description="cosine similarity between the article and the skill description, -1..1")
    strength: Literal["strong", "moderate", "weak"]


class FeedItem(BaseModel):
    id: UUID
    title: str
    url: str
    source_slug: str
    source_name: str
    category: Category
    published_at: datetime
    summary: str | None = Field(description="the feed's own excerpt")
    ai_summary: str | None = Field(description="LLM rewrite of title+excerpt; null until the summariser has run")
    engagement: int | None
    skill_match: SkillMatch | None = Field(description="best-matching skill; null if embeddings are missing")
    relevance: float = Field(description="similarity weighted by how big that skill's gap is; used by sort=relevance")
    also_covered_by: list[str] = Field(description="other sources whose near-identical story was collapsed into this one")


class FeedLevel(BaseModel):
    index: int
    title: str
    tier_name: str
    skill: str


class FeedPage(BaseModel):
    items: list[FeedItem]
    next_cursor: str | None
    for_level: FeedLevel | None = Field(default=None, description="sort=for_you: the level the ranking was matched to")


class QueueOut(BaseModel):
    queued: bool
    reason: str | None = None
    run_id: UUID | None = None  # Bitcoin runs: poll /api/bitcoin/latest and watch `run` for this id


class ReadingDetail(ReadingOut):
    content: str | None = Field(description="the full chapter, markdown with LaTeX and fenced code")


class TestReportOut(BaseModel):
    expected: int
    passed: int
    failed: list[str]
    missing: list[str]
    all_passed: bool
    results: dict[str, str]
    summary_line: str | None = None


class EvaluationOut(TaskEvaluationSchema):
    tests: TestReportOut | None = Field(default=None, description="the acceptance-test result folded into the grade (null if the task has no suite)")


class AcceptanceTestsOut(BaseModel):
    path: str
    code: str
    test_names: list[str]
    interface: list[str]
    status: Literal["verified", "unverified"] = Field(description="verified = proven passable against a reference solution in a sandbox")
    detail: str
    run_command: str


class SourceFileOut(BaseModel):
    path: str
    content: str


class TaskDetailOut(BaseModel):
    task: TaskOut
    day: date
    reading: ReadingDetail | None
    hands_on: HandsOnTask | None
    insight: InsightOut | None
    submission: str | None = Field(description="the learner's latest submission")
    evaluation: EvaluationOut | None = Field(description="the latest graded result")
    attempts_used: int
    attempts_max: int
    acceptance_tests: AcceptanceTestsOut | None = Field(default=None, description="the executable suite for a hands-on task")
    test_output: str | None = Field(default=None, description="the pytest output from the latest submission")
    reference_solution: list[SourceFileOut] | None = Field(default=None, description="revealed once the task is passed or every attempt is used")
    notes: str = Field(default="", description="the learner's notebook for this task")
    archived: bool = Field(default=False, description="the task belongs to a past day (in the learner's timezone)")
    quiz: list["PublicQuestion"] | None = Field(default=None, description="the reading quiz, WITHOUT answers")
    lesson: LessonInfo | None = None
    locked: str | None = Field(default=None, description="why this task cannot be done yet (lesson order), or null")
    track: str = "ai"


class NotesIn(BaseModel):
    notes: str = Field(max_length=50000)


class NotesOut(BaseModel):
    notes: str
    updated_at: datetime | None


class SubmissionIn(BaseModel):
    submission: str = Field(min_length=20, max_length=20000, description="your code AND the terminal output of running it")
    test_output: str | None = Field(default=None, max_length=30000, description="the output of `python -m pytest -v <acceptance file>` (required when the task has acceptance tests)")


class MemoIn(BaseModel):
    memo: str = Field(min_length=20, max_length=4000, description="your 150-250 word memo, citing the lesson's articles as [1], [2]...")


class MemoOut(BaseModel):
    evaluation: dict | None = Field(description="advisory grade from two passes (null if feedback was unavailable)")
    xp: int
    briefing_completed: bool
    words: int


class SubmissionOut(BaseModel):
    task: TaskOut
    evaluation: EvaluationOut
    passed: bool
    skill: SkillDelta | None = Field(description="set only when the submission passed and moved a skill")
    briefing_completed: bool
    attempts_used: int
    attempts_max: int
    xp: int = 0


# ----------------------------------------------------------------------------------------------- learning path
class PublicQuestion(BaseModel):
    question: str
    options: list[str]
    tier: int | None = None


class AnswersIn(BaseModel):
    answers: list[int] = Field(max_length=40, description="the chosen option index for each question, in order")


class ChoiceResult(BaseModel):
    correct: bool
    chosen: int
    answer: int | None = Field(default=None, description="the right option; withheld on a failed reading quiz")
    explanation: str | None = None


class QuizOut(BaseModel):
    passed: bool
    correct: int
    total: int
    pass_mark: int
    results: list[ChoiceResult]
    attempts: int
    completion: CompletionOut | None


class PathLevel(BaseModel):
    index: int
    tier: int
    tier_name: str
    skill: str
    title: str
    summary: str
    topics: list[str]
    status: Literal["completed", "current", "locked"]
    via: Literal["exam", "placement"] | None
    score: int | None
    total: int | None


class CurrentLevel(BaseModel):
    index: int
    tier: int
    tier_name: str
    skill: str
    title: str
    summary: str
    topics: list[str]
    lessons_required: int


class LastExam(BaseModel):
    correct: int
    total: int
    passed: bool | None
    submitted_at: datetime


class ExamStatus(BaseModel):
    unlocked: bool
    attempts_today: int
    attempts_max: int
    pass_percent: int
    questions: int
    last: LastExam | None
    open_exam_id: UUID | None


class PlacementStatus(BaseModel):
    taken: bool
    available_today: bool


class ProgressOut(BaseModel):
    track: str = "ai"
    track_label: str = ""
    level: CurrentLevel
    levels_total: int
    lessons_done: int = Field(description="lessons fully finished on the current level")
    graduated: bool
    exam: ExamStatus
    xp_total: int
    xp_today: int
    streak_days: int
    knowledge_score: int = Field(description="0-100: share of the path proven by exams or placement")
    placement: PlacementStatus
    path: list[PathLevel]


class ExamStartIn(BaseModel):
    kind: Literal["placement", "level"]
    track: Literal["ai", "pm"] = "ai"


class ExamOut(BaseModel):
    id: UUID
    kind: Literal["placement", "level"]
    track: str = "ai"
    level: int | None
    level_title: str | None
    questions: list[PublicQuestion]
    total: int
    pass_mark: int | None


class ExamQuestionResult(ChoiceResult):
    question: str
    options: list[str]


class PlacementTier(BaseModel):
    tier: int
    name: str
    correct: int
    total: int


class PlacementOut(BaseModel):
    known_tier: int
    start_level: int
    tiers: list[PlacementTier]


class ExamResultOut(BaseModel):
    id: UUID
    kind: Literal["placement", "level"]
    track: str = "ai"
    level: int | None
    correct: int
    total: int
    passed: bool | None = Field(description="level exams only")
    pass_mark: int | None
    results: list[ExamQuestionResult]
    previous_level: int
    new_level: int
    new_level_title: str
    xp: int
    placement: PlacementOut | None


# ----------------------------------------------------------------------------------------------- Phase 11: Bitcoin
BITCOIN_DISCLAIMER = ("AI-generated, experimental forecast for learning purposes. Not financial advice. Crypto prices are highly "
                      "volatile and short-horizon forecasts are frequently wrong.")


class BitcoinPriceOut(BaseModel):
    price_usd: float
    source: str
    fetched_at: datetime


class BitcoinNewsOut(BaseModel):
    id: UUID
    source_name: str
    title: str
    url: str
    summary: str
    btc_relevant: bool
    published_at: datetime


class BitcoinHorizonOut(BaseModel):
    key: Literal["1d", "3d", "7d", "14d"]
    label: str
    days: int
    target_date: date
    predicted_price: float
    change_pct: float = Field(description="forecast vs the price at prediction time, in percent")
    confidence: int = Field(description="probability (0-100) that the forecast DIRECTION is right; 50 = coin flip")
    reasoning: str = Field(description="cites headlines as [N#] (see cited_news) and indicators as [T]")
    one_sigma_usd: float | None = Field(default=None, description="typical random-walk move over this horizon, for scale")


class BitcoinCitedNewsOut(BaseModel):
    ref: str
    title: str
    url: str
    source: str


class BitcoinHistoryPointOut(BaseModel):
    date: date
    close: float


class BitcoinPredictionOut(BaseModel):
    id: UUID
    created_at: datetime
    current_price: float
    model: str
    trigger: str
    sentiment_score: int
    sentiment_summary: str
    technical_summary: str
    horizons: list[BitcoinHorizonOut]
    technicals: dict = Field(description="exactly the indicator values the model was given")
    history: list[BitcoinHistoryPointOut]
    cited_news: list[BitcoinCitedNewsOut]


class BitcoinRunOut(BaseModel):
    id: UUID
    trigger: str
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    stalled: bool = Field(description="queued for over 2 minutes: nothing is consuming the task queue (is the Celery worker running?)")


class BitcoinLatestOut(BaseModel):
    run: BitcoinRunOut | None = Field(default=None, description="the most recent forecast run (any status)")
    price: BitcoinPriceOut | None
    prediction: BitcoinPredictionOut | None
    news: list[BitcoinNewsOut]
    disclaimer: str = BITCOIN_DISCLAIMER


class BitcoinPulseOut(BaseModel):
    price_updated: bool
    news_added: int
    forecast: Literal["current", "started", "running", "cooldown", "busy", "error"]
    reason: str | None
    run_id: UUID | None


# ----------------------------------------------------------------------------------------------- Bitcoin bet advisor
class BetIn(BaseModel):
    balance: float = Field(ge=0, le=1e9, description="total balance on the prediction platform right now (USD)")
    up_x: float = Field(gt=1, le=1000, description="the site's payout multiplier for UP, e.g. 1.02 (a $1 bet returns $1.02)")
    down_x: float = Field(gt=1, le=1000, description="the site's payout multiplier for DOWN, e.g. 8.31")
    strike: float | None = Field(default=None, gt=0, le=1e8, description="the price to beat: UP wins if BTC settles above it; default: the current price")
    min_bet: float | None = Field(default=None, gt=0, le=1e6, description="the smallest bet the site allows (USD); default: BITCOIN_BET_MIN_TRADE")
    hours_to_settle: float | None = Field(default=None, gt=0, le=72, description="default: until the next daily settlement")
    reset: bool = Field(default=False, description="start a fresh bankroll (after a deposit or withdrawal): vault 0, peak = balance")


class BetCheckIn(BaseModel):
    sell_price: float = Field(gt=0, lt=1, description="what the market pays right now for one share you hold (0-1)")
    paid_price: float | None = Field(default=None, gt=0, lt=1, description="what you paid per share; default: the recommendation's highest acceptable price")


class BetAdviceOut(BaseModel):
    """The recommendation plus every number behind it (see bitcoin/betting.py). Deterministic arithmetic, not LLM text."""
    model_config = ConfigDict(extra="allow")
    id: UUID
    created_at: datetime
    action: Literal["BUY_YES", "BUY_NO", "HOLD_CASH", "HALT"]
    reason: str
    shares: int
    cost: float
    entry_price: float | None
    prob_win: float | None
    edge_yes: float | None = None  # only on check-ins made before the share price stopped being an input
    edge_no: float | None = None
    kelly_full: float | None
    fraction: float
    take_profit: float | None
    stop_loss: float | None
    max_profit: float
    expected_profit: float
    inputs: dict
    market: dict
    model: dict
    bankroll: dict
    warnings: list[str]


class BetCheckOut(BaseModel):
    action: Literal["SELL", "HOLD"]
    rule: Literal["exit", "take_profit", "stop_loss", "hold"]
    reason: str
    side: Literal["BUY_YES", "BUY_NO"]
    sell_price: float
    entry_price: float
    prob_win_now: float
    unrealized: float
    shares: int
    spot: float
    strike: float
    hours_left: float


class BetStateOut(BaseModel):
    balance: float
    active: float
    vault: float
    peak: float
    updated_at: datetime


class BetHistoryRow(BaseModel):
    id: UUID
    created_at: datetime
    balance: float
    vault: float
    pnl: float | None
    action: str
    shares: int
    entry_price: float | None
    cost: float
    strike: float
    is_reset: bool


class BetLiveOut(BaseModel):
    """The last check-in re-evaluated at the current price."""
    spot: float
    p_yes: float
    action: Literal["BUY_YES", "BUY_NO", "HOLD_CASH", "HALT"]
    changed: bool = Field(description="the rules would now say something different from the stored recommendation")
    hours_left: float


class BetOverviewOut(BaseModel):
    live: BetLiveOut | None = None
    state: BetStateOut | None
    last: BetAdviceOut | None
    open_position: bool
    history: list[BetHistoryRow]
    record: dict | None = Field(default=None, description="what the advisor learned from settled days: n, model_closer, bets, wins, trust, note")
    defaults: dict
    params: dict
    disclaimer: str = BITCOIN_DISCLAIMER


TaskDetailOut.model_rebuild()  # it references PublicQuestion, declared further down


# ------------------------------------------------------------------------------------------- mastery loop
class ReviewCardOut(BaseModel):
    id: UUID
    source: Literal["chapter", "teachback", "primary_source"]
    skill_slug: str
    prompt: str
    due_on: date
    reps: int
    lapses: int
    interval_days: float
    ease: float
    task_id: UUID | None
    week_start: date | None
    last_reviewed_at: datetime | None
    has_reference: bool
    track: str | None = None  # the learning path of the card's skill


class ReviewReferenceOut(BaseModel):
    id: UUID
    context: str = Field(description="the text the question was written from")


class RecallIn(BaseModel):
    answer: str = Field(min_length=3, max_length=4000, description="your answer, written from memory")


class RecallOut(BaseModel):
    verdict: Literal["correct", "partial", "incorrect"]
    missing_points: list[str]
    model_answer: str
    feedback: str
    suggested_grade: int = Field(ge=1, le=4)


class ReviewQuizOut(BaseModel):
    """One quick question for a due card. The answer stays on the server until you answer."""
    variant: int
    kind: Literal["mcq", "true_false", "multi", "match", "write"]
    question: str
    options: list[str]  # match: the left column
    right: list[str]  # match only: the right column, shuffled


class ReviewQuizAnswerIn(BaseModel):
    variant: int = Field(ge=0, le=9)
    choices: list[int] = Field(default_factory=list, max_length=5, description="mcq/true_false: [i]; multi: every picked i; match: for each left item, the shown position of its right item")
    text: str = Field(default="", max_length=300, description="write: your answer")


class ReviewQuizAnswerOut(BaseModel):
    correct: bool
    answers: list[int]  # mcq/true_false/multi: right option indices; match: each left item's right position
    accepted: list[str]  # write: accepted answers
    explanation: str
    feedback: str | None = None  # write, when the AI judged it
    grade: int
    next_due: date
    remaining_due: int


class GradeIn(BaseModel):
    grade: int = Field(ge=1, le=4, description="1 again, 2 hard, 3 good, 4 easy")
    answer: str = Field(default="", max_length=4000)
    feedback: dict | None = None


class GradeOut(BaseModel):
    card: ReviewCardOut
    next_due: date
    remaining_due: int


class SuspendIn(BaseModel):
    suspended: bool


class ReviewStatsOut(BaseModel):
    due: int
    overdue: int
    active: int
    next_7_days: int
    reviewed_today: int
    reviews_30d: int
    retention_30d: float | None = Field(description="share of reviews graded good/easy in the last 30 days")


class GateOut(BaseModel):
    locked: bool
    reasons: list[str]


class RetroStatusOut(BaseModel):
    week_start: date
    required: bool
    submitted: bool


class MathStatusOut(BaseModel):
    attempted: int
    correct: int
    total: int
    accuracy_30d: float | None


class CatchupItem(BaseModel):
    id: UUID
    kind: Literal["reading", "hands_on", "insight"]
    title: str
    skill_slug: str
    attempt_count: int
    day: date
    has_tests: bool
    track: str = "ai"
    expires_on: date | None = Field(description="after this day the lesson is archived (read-only); null = never (learning-path lessons)")


class MasteryOut(BaseModel):
    date: date
    reviews: ReviewStatsOut
    gate: GateOut
    retro: RetroStatusOut
    math: MathStatusOut
    catchup: list[CatchupItem] = Field(default_factory=list, description="unfinished lessons from recent past days that can still be done")
    generated_at: datetime


class MilestoneEvidence(BaseModel):
    milestone: str = Field(min_length=1, max_length=500)
    evidence: str = Field(min_length=3, max_length=1000, description="a link, a commit, a number - or 'not done: <why>'")


class RetroIn(BaseModel):
    milestone_evidence: list[MilestoneEvidence] = Field(max_length=12)
    reflection: str = Field(min_length=50, max_length=4000, description="what worked, what did not, what you still cannot explain")
    decision: str = Field(min_length=10, max_length=1000, description="what changes next week; the planner reads it")
    public_artifact_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://\S+$")


class TeachbackItem(BaseModel):
    id: UUID
    prompt: str
    due_on: date
    answered: bool


class KindCount(BaseModel):
    done: int
    total: int


class RetroNumbers(BaseModel):
    tasks_done: int
    tasks_total: int
    by_kind: dict[str, KindCount]
    click_bursts: int = Field(description="windows of 3+ completions within 10 minutes (possible click-through)")
    hands_on_passed: int
    tests_all_passed: int
    math_attempted: int
    math_correct: int
    reviews: int
    review_retention: float | None


class RetroSubmitted(BaseModel):
    submitted_at: datetime
    milestone_evidence: list[MilestoneEvidence]
    reflection: str
    decision: str
    public_artifact_url: str | None


class RetroOut(BaseModel):
    week_start: date
    week_end: date
    required: bool
    submitted: bool
    can_submit: bool
    blockers: list[str]
    theme_title: str | None
    milestones: list[str]
    deliverable: str | None
    quarter: dict | None
    roadmap_week: int | None
    numbers: RetroNumbers
    teachback: list[TeachbackItem]
    retro: RetroSubmitted | None


class MathProblemOut(BaseModel):
    idx: int
    topic: str
    area: str
    prompt: str
    hint: str
    attempted: bool
    correct: bool | None
    answer_given: str | None
    expected: float | None = Field(description="revealed after the first attempt")
    solution: str | None = Field(description="revealed after the first attempt")


class MathDrillOut(BaseModel):
    day: date
    problems: list[MathProblemOut]
    attempted: int
    correct: int
    total: int


class MathAnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=60)


class MathAnswerOut(BaseModel):
    idx: int
    correct: bool
    first_attempt: bool
    counted_correct: bool = Field(description="only the first attempt counts")
    expected: float
    solution: str
    skill: SkillDelta | None


class AuditItemOut(BaseModel):
    type: str
    id: str
    why: str
    checklist: list[str]
    r0: dict | None = None


class AuditReviewIn(BaseModel):
    artifact_type: Literal["quiz_item", "exam_item", "rubric", "reading", "code_task"]
    artifact_id: str = Field(min_length=1, max_length=80)
    reviewer: str = Field(min_length=1, max_length=80)
    role: Literal["R1", "R2"] = "R2"
    verdict: Literal["approve", "fix", "reject", "flag"]
    checklist: dict[str, bool] = {}
    notes: str | None = Field(default=None, max_length=4000)
    minutes: int | None = Field(default=None, ge=0, le=600)


# ------------------------------------------------------------------------------------------------ code katas
class KataProgressOut(BaseModel):
    attempts: int = 0
    passed: bool = False
    passed_at: datetime | None = None
    solution_revealed: bool = False
    last_report: dict | None = None


class KataSummaryOut(BaseModel):
    id: str
    title: str
    debug_title: str | None = None
    level: int
    topic: str
    minutes: int
    difficulty: int
    requires: list[str]
    progress: KataProgressOut


class KataLevelOut(BaseModel):
    level: int
    title: str
    skill: str
    katas: list[KataSummaryOut]


class KataListOut(BaseModel):
    current_level: int | None
    tracking: bool  # False until migration 23 (kata_progress) is applied: progress is not saved
    levels: list[KataLevelOut]


class KataFileOut(BaseModel):
    path: str
    content: str


class KataDebugAttemptOut(BaseModel):
    created_at: datetime
    marked_lines: list[int]
    prompt: str
    located: bool
    applied: bool
    note: str | None
    patch: str | None
    changed_lines: int
    report: dict | None
    passed: bool


class KataDebugOut(BaseModel):
    title: str
    symptom: str
    code: str
    hints: list[str]
    failing_output: str
    max_marked_lines: int
    bug_lines: list[int] | None  # only after a pass or a reveal
    explanation: str | None      # only after a pass or a reveal
    attempts: list[KataDebugAttemptOut]


class KataDetailOut(KataSummaryOut):
    level_title: str
    skill: str
    why: str
    bridge: str
    task: str
    hints: list[str]
    starter: KataFileOut
    tests: KataFileOut
    test_names: list[str]
    install_command: str
    run_command: str
    solution: KataFileOut | None  # only after a pass or an explicit reveal
    tracking: bool
    prev_id: str | None
    next_id: str | None
    debug: KataDebugOut | None  # the bug-hunt version, when the kata has one


class KataSubmitIn(BaseModel):
    test_output: str = Field(min_length=1, max_length=30_000)


class KataSubmitOut(BaseModel):
    passed: bool
    first_pass: bool
    report: dict
    summary: str
    progress: KataProgressOut
    solution: KataFileOut | None
    skill: dict | None


class KataDebugIn(BaseModel):
    marked_lines: list[int] = Field(min_length=1, max_length=3)
    prompt: str = Field(min_length=15, max_length=2000)


class KataDebugResultOut(BaseModel):
    passed: bool
    first_pass: bool
    located: bool
    applied: bool
    note: str
    patch: str
    changed_lines: int
    too_big: bool
    report: dict | None
    summary: str
    progress: KataProgressOut
    skill: dict | None
    explanation: str | None
    bug_lines: list[int] | None
    solution: KataFileOut | None
