from typing import Literal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Looks for .env in backend/ first, then the repo root.
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/mlesprint"
    redis_url: str = "redis://localhost:6379/0"

    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    embed_batch_size: int = 64

    user_agent: str = "MLE-Sprint/0.1 (personal research aggregator; contact: you@example.com)"
    http_timeout: float = 20.0
    http_max_retries: int = 4
    host_min_interval: float = 1.0  # seconds between requests to the same host
    slow_hosts: str = "medium.com=6"  # host=seconds,...: hosts that answer 429 at the default pace

    @property
    def host_intervals(self) -> dict[str, float]:
        out = {}
        for part in self.slow_hosts.split(","):
            host, _, sec = part.strip().partition("=")
            if host and sec:
                out[host.strip().lower()] = float(sec)
        return out
    fetch_concurrency: int = 8

    reddit_client_id: str = ""
    reddit_client_secret: str = ""

    # Mailbox that receives newsletters without a feed (sources of kind `imap`). Empty = those sources are skipped.
    newsletter_imap_host: str = "imap.gmail.com"
    newsletter_imap_user: str = ""
    newsletter_imap_password: str = ""  # an app password, never the account's own password

    dedup_threshold: float = 0.92  # cosine similarity => "same story"
    dedup_window_days: int = 14  # only treat as duplicate if the canonical article is this recent
    max_item_age_days: int = 30
    default_max_items: int = 30

    # Circuit breaker: after N consecutive failures only retry the source once per `cooldown` hours.
    breaker_failures: int = 5
    breaker_cooldown_hours: int = 24

    sources_file: str = "sources/sources.yaml"
    extra_sources_files: str = "sources/pm_sources.yaml"  # other tracks' catalogues, comma-separated

    # --- LLM / curriculum engine ---
    # Which backend writes lessons, grades work, summarises and forecasts:
    #   "openai"      pay-per-token API (OPENAI_API_KEY)
    #   "claude_code" your Claude SUBSCRIPTION, through the official Claude Code program (curriculum/claude_code.py).
    #                 Needs CLAUDE_CODE_OAUTH_TOKEN (made once with `claude setup-token`). Embeddings still use OpenAI.
    llm_provider: str = "openai"
    claude_code_bin: str = "claude"
    claude_code_model: str = ""  # empty = your plan's default model. Pin a FULL model id in .env so lessons stay reproducible
    claude_code_solver_model: str = ""  # a DIFFERENT model for blind checks (agent B, quiz solvers); empty = an alias other than the writer
    # Project Management exercises normally use your own team or company. True = every exercise is set in a fictional company
    # instead (nothing about real people or confidential numbers is typed in and sent to the model).
    fictional_scenarios: bool = False
    # The learner writes the lesson's memo (150-250 words) instead of reading an AI-written market essay.
    learner_memo: bool = True
    # No new lesson while this many lessons of a track are unfinished (0 = no cap). Generation resumes on its own.
    lesson_backlog_cap: int = 7
    claude_code_effort: str = ""  # empty = default; "low" answers faster and uses less of your plan
    claude_code_timeout_seconds: float = 600.0
    llm_model: str = "gpt-4o"  # must support Structured Outputs (gpt-4o-2024-08-06 or later). Check your account's model list
    llm_timeout_seconds: float = 120.0  # per OpenAI request (the SDK default of 600 s let one stalled call block a run)
    llm_max_tokens: int = 8000  # max completion tokens per call (gpt-4o allows up to 16k)
    llm_seed: int | None = None  # set for best-effort reproducible outputs
    # Sampling temperature per task (OpenAI chat models accept it; reasoning models such as o-series/gpt-5 do not).
    temp_weekly: float = 0.6  # planning a theme benefits from some variety
    temp_daily: float = 0.3  # stay close to the evidence
    temp_summary: float = 0.2  # near-deterministic restating
    temp_chapter: float = 0.7  # teaching prose: loose enough to elaborate at length (0.5 made GPT-4o summarise)
    temp_eval: float = 0.1  # grading should be as repeatable as possible

    # --- deep learning mode ---
    llm_chapter_max_tokens: int = 12000  # a 2,000+ word chapter with code needs ~4-6k tokens; leave headroom
    chapter_min_words: int = 600  # prose words (outside code fences): a 5-10 minute daily reading...
    chapter_max_words: int = 1250  # ...and no longer
    exam_cooldown_hours: int = 24  # an unanswered level exam is reused (not regenerated) for this long
    essay_min_words: int = 450
    essay_max_words: int = 800
    max_submission_attempts: int = 6  # graded attempts per task (each one is an LLM call)
    max_submission_chars: int = 20000
    llm_max_repairs: int = 3  # re-prompts after a validation failure before giving up
    llm_daily_budget_usd: float = 1.0  # hard cap on estimated LLM spend per rolling 24h (typical use is ~$0.15/day)
    # --- audio versions of lessons (app/curriculum/speech.py) ---
    # The chapter is read by OpenAI text-to-speech (needs OPENAI_API_KEY) the first time you press Listen, then kept in the
    # lesson_audio table. TTS_ENABLED=false (or no key) = the browser's own built-in voice reads it instead, free.
    tts_enabled: bool = True
    tts_model: str = "gpt-4o-mini-tts"  # or "tts-1" (cheaper, flatter) / "tts-1-hd"
    tts_voice: str = "coral"  # alloy, ash, ballad, coral, echo, fable, nova, onyx, sage, shimmer, verse
    tts_instructions: str = "You are a calm, friendly teacher reading a lesson aloud. Speak clearly at a relaxed pace, pause briefly between sections."
    tts_timeout_seconds: float = 120.0
    llm_sdk_retries: int = 5  # SDK-level exponential backoff on 429/5xx/connection errors
    prompt_article_count: int = 50  # articles injected into the prompt
    candidate_window_days: int = 7
    max_per_source: int = 6  # diversity cap so one firehose (arXiv) can't fill the prompt
    # Sources the learner asked to learn from: this many of each one's best stories always reach the lesson writer (which
    # still decides whether one fits the day's topic). JSON in the environment, e.g. {"the-rundown-ai": 4}; {} = off.
    priority_sources: dict[str, int] = {"the-rundown-ai": 4, "taaft": 3}
    min_candidates: int = 10
    weekend_lessons: bool = False  # Saturday and Sunday are rest days: no daily lesson is generated, and they never break a streak
    # --- AI summaries (cheap, high-volume => small model) ---
    summary_model: str = "gpt-4o-mini"
    summary_batch_size: int = 10
    summary_max_per_run: int = 60

    # --- API ---
    api_token: str = ""  # if set, every /api request needs "Authorization: Bearer <token>". Comma-separate to rotate: "new,old"
    enable_docs: bool = True  # /docs, /redoc, /openapi.json. The Docker image turns this off.
    cors_origins: str = "http://localhost:3000"  # comma-separated
    frontend_url: str = ""  # e.g. https://mle-sprint.vercel.app ; added to the CORS allow-list so prod needs one variable, not a list
    db_pool_size: int = 10
    match_strong: float = 0.40  # cosine(article, skill) thresholds for the UI badge; calibrate with `cli feed-stats`
    match_moderate: float = 0.28

    # "celery": enqueue to a worker via Redis. "inline": run in a background thread of the API process
    # (single-user deployments with no Redis; jobs are lost if the process restarts mid-run - just click again).
    task_backend: str = "celery"
    # With TASK_BACKEND=celery: if Redis is unreachable when a button is pressed, run that job inline (in the API process)
    # instead of failing. Scheduled jobs are unaffected. Set false to get a clean 503 instead.
    task_inline_fallback: bool = True

    # --- multi-week roadmap steering (off unless ROADMAP_START is set to the Monday you begin) ---
    roadmap_file: str = "curriculum/roadmap.yaml"
    roadmap_start: str = ""  # YYYY-MM-DD

    # --- mastery loop (spaced review, weekly retro gate, acceptance tests, math drill) ---
    review_gate: bool = True  # tasks cannot be completed while the review backlog is over review_backlog_limit
    review_backlog_limit: int = 50  # the gate locks new work only when MORE than this many cards are overdue (due before today)
    review_daily_limit: int = 5  # at most this many different cards are served for review per day (0 = no cap)
    retro_gate: bool = True  # this week's tasks stay locked until last week's retrospective is submitted
    acceptance_tests: bool = True  # generate an executable pytest suite for every hands-on task
    verify_acceptance_tests: bool = True  # run each suite against its reference solution in a sandbox (see docs/SAFETY.md)
    acceptance_timeout_s: int = 90
    temp_tests: float = 0.2
    temp_recall: float = 0.1
    temp_quiz: float = 0.4  # some variety in distractors
    math_problems_per_day: int = 5
    catchup_days: int = 14  # unfinished lessons from the last N days stay doable (catch-up); older ones are archived
    review_batch_limit: int = 30  # max cards served per review session

    # --- retention (keeps a free-tier database small) ---
    retention_days: int = 60
    duplicate_retention_days: int = 7

    timezone: str = "UTC"  # IANA name; drives "today", the Sunday-night/morning schedules

    # --- Phase 11: Bitcoin intelligence ---
    bitcoin_sources_file: str = "sources/bitcoin_sources.yaml"
    bitcoin_history_days: int = 120  # daily candles for the indicators: MACD needs 35, and ~3x its slow EMA (26) washes out the seed
    bitcoin_news_window_hours: int = 72  # only news this recent reaches the prompt
    bitcoin_prompt_news: int = 15  # max headlines in the prompt (~200 tokens each); 30 days of OHLC now share the budget
    bitcoin_max_per_source: int = 8  # so one prolific feed can't fill the prompt
    bitcoin_max_confidence: int = 95  # validator cap; the 5/5 confluence band tops out here (see bitcoin/confluence.py)
    bitcoin_band_sigmas: float = 4.0  # a forecast must sit within ±k·σ·√h of today's price (see bitcoin/schemas.py)
    bitcoin_regen_cooldown_minutes: int = 10  # the manual "Refresh" can't trigger paid runs faster than this
    bitcoin_news_retention_days: int = 30
    bitcoin_accuracy_window_days: int = 14  # self-correction: score forecasts whose target fell in this window
    bitcoin_accuracy_tolerance_hours: float = 12  # a spot fetch this close to the target instant counts as the actual price
    # --- Bitcoin page live mode (bitcoin/live.py): work happens only while the page is open ---
    bitcoin_live_price_seconds: int = 45  # refetch the spot price when the stored one is older than this
    bitcoin_live_news_minutes: int = 5  # refetch the news feeds at most this often
    bitcoin_live_min_minutes: int = 30  # never start live forecasts closer together than this
    bitcoin_live_max_age_hours: float = 6  # with the page open, refresh a forecast older than this even without news
    # The morning message's best bet on Polymarket's daily "Bitcoin above" ladder (and its stake and balance requests).
    # Off since 2026-12-11: the owner stopped all BTC betting (no proven edge). True turns the daily bet back on.
    bitcoin_daily_bet: bool = False
    bitcoin_background_forecast: bool = False  # true = also run the 09:00 scheduled forecast when nobody is looking
    # --- Bitcoin bet advisor (bitcoin/betting.py): a daily binary bet "BTC above $K at settlement" ---
    bitcoin_bet_min_edge: float = 0.03  # our probability must beat the cost of a side (1 / its multiplier) by this much
    bitcoin_bet_kelly: float = 0.50  # half-Kelly (0.25 = quarter-Kelly: half the stake, a much smoother ride)
    bitcoin_bet_max_fraction: float = 0.30  # hard cap per bet, as a share of the active bankroll
    bitcoin_bet_trust_min: float = 0.25  # how far the forecast may overrule the market's quote: at least this much...
    bitcoin_bet_trust_max: float = 0.75  # ...and at most this much; in between it is learned from settled days
    bitcoin_bet_vault_share: float = 0.50  # share of every new balance peak moved to the vault
    bitcoin_bet_take_profit: float = 0.70
    bitcoin_bet_stop_loss: float = 0.40
    bitcoin_bet_min_trade: float = 1.0  # the platform's minimum order (USD)
    bitcoin_bet_fee: float = 0.0  # round-trip taker fee as a fraction, e.g. 0.02
    bitcoin_bet_settle_hour: int = 18  # the daily cycle settles at this hour...
    bitcoin_bet_timezone: str = "Europe/Berlin"  # ...in this timezone (CET/CEST)
    bitcoin_bet_calibration_days: int = 30  # track-record window used to calibrate the forecast's confidence
    temp_bitcoin: float = 0.4  # the confluence rules are arithmetic now: less sampling noise, fewer repair round-trips

    # --- Gold (XAU/USD) intraday research + shadow book (app/gold). PAPER ONLY: no order is ever sent ---
    gold_tick_seconds: int = 5  # the shadow loop reads Gate's XAU_USDT best bid / ask this often
    gold_qty_oz: float = 1.0  # paper position size in ounces (1 oz ~ one 0.01-lot CFD)
    # The rules the live paper book trades (comma-separated; empty = every active rule of the latest study). Since
    # 2026-12-21 only the three that held up live: Donchian lost $232 on 69 lowcost paper trades after a +$2.21 backtest.
    gold_live_rules: str = "range_breakout,session,trend"
    gold_alerts: bool = True  # Telegram ping (marked PAPER) when the realistic gold agent opens or closes a trade
    fred_api_key: str = ""  # free key from fred.stlouisfed.org: exact NFP / CPI release dates for the study
    # Optional: a broker's real XAU/USD quotes for the "lowcost" agent (an OANDA practice account is free; read-only
    # pricing, no order is ever sent). Empty = the agent keeps pricing on Gate's quotes plus a modelled $0.50 spread.
    oanda_api_token: str = ""
    oanda_account_id: str = ""
    oanda_practice: bool = True  # api-fxpractice.oanda.com (demo); false = api-fxtrade.oanda.com (a live account's prices)
    # --- Short-term Up/Down markets (Polymarket 5m / 15m) and the Telegram assistant (app/updown, app/assistant) ---
    # Off since 2026-12-11: the study on 4,644 windows found no edge over the market. Off = no 5m/15m signals or pings,
    # no shadow trades, no shadow agents, no retraining; the loop still records the markets and settles what is open,
    # and the Telegram assistant (/gold, the morning message) keeps running. UPDOWN_ENABLED=true turns it all back on.
    updown_enabled: bool = False
    updown_tick_seconds: int = 10  # the live loop looks at both markets this often
    updown_alert_prob: float = 0.90  # ping only when the model gives one side at least this...
    updown_min_edge: float = 0.03  # ...and that beats the share price (fee included) by at least this
    updown_alert_min_secs: int = 45  # never ping with less time left than this (you need time to place the bet)
    updown_min_bet: float = 1.0  # the smallest bet you place (USD)
    updown_trust_min_bets: int = 20  # a model is "proven" once its backtest has at least this many bets...
    updown_train_days: int = 30  # ...on a validation slice taken from this much history
    updown_perp_feed: bool = True  # also read the BTC perp (Binance, else Bybit) each tick for the edge study (app/updown/edge.py)
    updown_daily_hour: int = 9  # the morning message, in bitcoin_bet_timezone
    autotrade_mode: Literal["off", "shadow"] = "shadow"  # shadow = record the trades it would place; no money moves
    autotrade_max_bet: float = 2.0  # no single (shadow) trade above this, USD
    shadow_agents: bool = True  # three shadow agents (pessimistic / realistic / optimistic) trade every signal on paper
    autotrade_max_daily_loss: float = 5.0  # stop trading for the day once settled losses reach this, USD
    telegram_bot_token: str = ""  # from @BotFather; empty = no Telegram
    telegram_chat_id: str = ""
    telegram_invite_code: str = ""  # optional: newcomers who send /start <code> are let in without waiting for /approve
    telegram_guest_claude: bool = False  # let other users' free questions use YOUR Claude subscription  # only this chat may talk to the bot (the bot tells you the id the first time you write)
    # --- Guest fees (app/fees.py): a cut of every winning guest bet, owed to you and paid in batches in USDT ---
    fees_enabled: bool = False  # off = fees are only tracked for you; guests are never shown, billed or paused
    fee_rate: float = 0.01  # share of a won bet's profit (payout minus stake)
    fee_wallet_address: str = ""  # YOUR receive-only USDT address (never a private key or seed phrase)
    fee_chain: str = "Polygon"  # the network of that address: Polygon, BSC or TRON (cheap transfers)
    fee_invoice_threshold: float = 5.0  # send an invoice as soon as a guest owes this much...
    fee_weekly_min: float = 1.0  # ...and once a week (fee_invoice_weekday) when they owe at least this
    fee_invoice_weekday: int = 0  # 0 = Monday, at updown_daily_hour in bitcoin_bet_timezone
    fee_grace_days: int = 7  # an invoice unpaid this long is overdue
    fee_pause_unpaid: bool = False  # true = overdue guests get no signals until they pay


    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip().rstrip("/") for o in [*self.cors_origins.split(","), self.frontend_url] if o.strip()]
        return list(dict.fromkeys(origins))  # browsers send Origin without a trailing slash; de-duplicate, keep order


@lru_cache
def get_settings() -> Settings:
    return Settings()
