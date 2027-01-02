# MLE-Sprint: the learning system (AI/ML track and Management track)

*A description written for outside review. Please evaluate it critically: the pedagogy, the curriculum, the
anti-hallucination design and the honesty of the measurements. Questions for reviewers are at the end.*

> **Update (Phase 0 of docs/REFACTOR_PLAN.md, 2026-12):** parts of this description are now out of date.
> - **Tier names** are relabelled honestly: AI track *Foundational I, Foundational II, Applied, Systems I, Systems II,
>   Production ML Engineer*; management tiers 5-6 are *VP / GM* and *C-Level literacy*. No university equivalence is claimed.
> - **The AI-written market essay is replaced by a learner-written decision memo** (150-250 words, citing 2-4 supplied
>   articles as [n]). Code checks the length and citations; two independent grading passes (a sceptical board persona,
>   the second with the criteria reversed) are combined per criterion by the minimum, and marked *provisional* when they
>   disagree. The grade is advisory: the memo completes the lesson once it passes the code rules. Skill weight 0.25.
> - **Content audit:** every lesson carries a review status (legacy_unreviewed / unreviewed / flagged / reviewed) shown
>   as a badge. An automated pre-screen (three independent solver passes per quiz, rubric structure checks) flags
>   disputed answer keys; a sampled queue goes to a human reviewer (3-5 h/week) at `/audit`.
> - **Reliability:** generation is retried at 07:30 and 10:30, failures alert the owner once, and no new lesson is made
>   while 7 or more are unfinished.
> - Management lessons carry an "educational, not legal/HR/tax/financial advice" notice and can use fictional scenarios.
> - **Code katas (2026-12):** a library of hand-written coding exercises for the AI track at `/katas`
>   (`backend/curriculum/katas`, see its README). Each has a task, a Kotlin/Swift bridge, 3 progressive hints, a starter
>   file, a pytest suite and a solution. The repo's tests prove every solution passes and every starter fails. The
>   learner runs the suite locally and pastes `pytest -v` output; code counts the passes. A first pass (without having
>   opened the solution) moves the level's skill like a hands-on lab. Progress: migration 23 (`kata_progress`).
>   First batch: 9 katas for levels 4-6 (Python/NumPy/pandas/matplotlib, vectors and stats, linear regression).
>   **Debug mode (default where available):** 7 katas also ship a buggy version with one realistic planted bug (wrong
>   axis, aliasing, sign error, data leakage...) and a teammate's bug report. The learner clicks the bug line(s) and writes
>   the fix as a prompt; a "literal editor" model applies only that change (and refuses vague prompts), the kata's tests run
>   in the sandbox, and code decides: right line marked + change applied + at most 8 lines changed + all tests pass.
>   Attempts are kept (migration 25, `kata_debug_attempts`).

## 1. What it is, and who it is for

MLE-Sprint is a private, single-learner web app (self-hosted, used on desktop and phone) that teaches two subjects in
small daily lessons, in the style of Duolingo but aimed at the standard of a top university course:

1. **AI / Machine Learning track**: from "What is AI?" to production ML engineering (21 levels, 84 lessons).
2. **Management track**: from first-time team lead to C-level executive (22 levels, 88 lessons).

The learner is a senior software engineer and founder. The goal is to become a machine-learning engineer and to grow
into director- and C-level leadership. The two tracks run in parallel, one lesson of each per weekday.

The lessons are written by a large language model (Claude, through the owner's own subscription), but **everything
that decides progress is deterministic code**: answer keys, grades, schedules and level-ups are computed by the app,
not by the model. That split is the main design idea and is explained in section 6.

## 2. The daily rhythm

- **Weekdays (Mon-Fri):** one new lesson per track is generated each morning (AI at 06:30, Management at 06:40).
- **Weekends:** rest days. No lessons are generated; the page shows a rest-day screen. (Reviews remain available.)
- **In order, never skipped:** the home page ("Command Center") does not show "today's" lesson. It shows, for each
  track, the **oldest unfinished lesson**, so a missed day is picked up where the learner stopped ("continue" mode),
  and the counter shows how many are still open. Only when everything is done does it show today's lesson.
- **Time budget:** about 20-30 minutes per track per day: a 5-10 minute reading, a quiz, a 5-10 minute hands-on
  exercise, and a short essay. On the AI track there is also an optional ~15 minute math drill.

## 3. Anatomy of one lesson

Every lesson is generated as a chain of validated steps (each step's output must pass a schema and content checks
before the next one runs):

| Part | What the learner gets | How it is checked |
|---|---|---|
| **Reading (chapter)** | A 600-1,100 word chapter on exactly one topic: intuition first, then the precise definition in the field's real terminology, a worked example by hand, a common misconception, and where the idea breaks down. Every term is defined at first use; nothing from a later level is used without explanation. Management lessons always include a **"Terms to know"** section that decodes acronyms (SLA, OKR, P&L, RACI ...). | Validators enforce the outline, word budget and time budget. |
| **From the lecture hall** | The final section of every reading names 1-2 entries from the level's **university canon** (e.g. Stanford CS229, Harvard CS50 AI, MIT 6.S191, Grove's *High Output Management*, HBR articles) and says what each adds to today's topic, then poses one open **seminar question**. | The model may cite **only** what is in the level's vetted canon list; naming any other course, book, paper or author is forbidden by the prompt. |
| **Reading quiz** | 4-5 multiple-choice questions, answerable from the reading. Must be passed (>= 80%) to unlock the exercise. | Options are shuffled and graded by code against a server-side answer key. |
| **Hands-on exercise** | AI track: a small coding task with exact files, commands and expected output. Management track: a short written decision on the learner's own situation (a memo, a RACI chart, a calculation), never code. | Graded against a **rubric fixed when the task was created** (2-4 criteria, some "must pass"). See section 6. |
| **Acceptance tests** (AI track, code tasks) | A pytest suite the learner runs locally. | The model writes the tests *and* a reference solution; the app runs them against each other in a sandbox and only keeps a suite that passes. A task with tests can pass only if **every** test passed in the learner's submitted output. |
| **Primary source** (AI track) | One paper, textbook chapter or course from a curated canon of 104 entries, with what to look for and a guiding question. | Closed-world: the model can only point at an id from the list; titles, authors and URLs are written by a human. |
| **Market essay** | A short essay arguing one thesis about what is happening in the field this week, using real articles. | It must cite supplied articles by id; code (not the model) turns ids into links, so no URL can be invented. |

A lesson counts as **done only when all parts are done**: quiz passed, exercise graded as passed, essay read.

## 4. The path: levels, tiers, exams, placement

- The learner is always on exactly **one level per track**. Each level has 4 topics; each lesson teaches the next
  topic of the current level, at that level's difficulty. After the topics, review lessons repeat until the exam is
  passed.
- **Level exam:** unlocks after the level's lessons. 10 multiple-choice questions, freshly written each attempt, pass
  mark 80%, at most 3 attempts per day. Graded by code. Failing keeps the learner on the level.
- **Placement exam:** a static, human-reviewed exam (18 questions per track, 3 per tier, no AI involved). A tier is
  "known" with 2 of 3 right; the learner starts at the first tier not known. Placement can only move the learner up.
- **XP and streaks:** a separate motivation signal (quiz 10 XP, first try +5, exercise 10 + 2 per score point,
  essay 5, finished lesson +10, passed exam +50). XP is explicitly not treated as a measure of competence.

### 4.1 AI / ML track (tiers Beginner -> Expert)
| # | Tier | Level | Topics (one per lesson) | University canon (examples) |
|---|---|---|---|---|
| 1 | Beginner | What is AI? | AI, machine learning and deep learning: three nested circles; Rules vs learning: why some problems need examples instead of hand-written code; AI in everyday life: recommendations, spam filters, maps and chatbots; What AI cannot do (yet): limits, mistakes and hype | Harvard CS50's Introduction to Artificial Intelligence with Python (CS50 AI), week 0; MIT 6.S191 Introduction to Deep Learning, lecture 1 (the opening survey of what AI can do) |
| 2 | Beginner | Data: the fuel of AI | What data is: rows, columns, examples and features; Labels and supervised learning: learning from answered examples; Training data vs test data: why we hide some examples; Garbage in, garbage out: data quality and bias | Harvard CS109A Introduction to Data Science, the first lectures on data and exploratory analysis; James, Witten, Hastie and Tibshirani, 'An Introduction to Statistical Learning' (ISLR), chapter 2 |
| 3 | Beginner | How machines learn | A model is a function: inputs in, prediction out; Measuring mistakes: the idea of a loss; Learning means turning knobs to make the loss smaller; Memorising vs understanding: overfitting in plain words | Stanford CS229 Machine Learning (Andrew Ng), lecture notes, part I: supervised learning; Caltech 'Learning From Data' (Yaser Abu-Mostafa), lecture 1: The Learning Problem |
| 4 | Beginner | Python for AI | Running a Python script; lists and dictionaries; NumPy arrays: computing on many numbers at once; Loading and exploring a small table with pandas; Plotting data to see patterns with matplotlib | Harvard CS50P: CS50's Introduction to Programming with Python; MIT 6.0001 Introduction to Computer Science and Programming in Python (MIT OpenCourseWare) |
| 5 | Novice | The maths you actually need | Vectors: lists of numbers with a direction; The dot product and what it measures; Averages, spread and the normal distribution; Slopes and derivatives as 'which way is downhill' | MIT 18.06 Linear Algebra (Gilbert Strang, MIT OpenCourseWare), the first lectures on vectors; Harvard Stat 110 Probability (Joe Blitzstein) |
| 6 | Novice | Linear regression | Fitting a line to points; Mean squared error; Gradient descent step by step; Linear regression with scikit-learn | Stanford CS229 (Andrew Ng), lecture notes, part I: linear regression, the LMS rule and gradient descent; ISLR ('An Introduction to Statistical Learning'), chapter 3: Linear Regression |
| 7 | Novice | Classification | From numbers to categories: the classification problem; Logistic regression and probabilities; Accuracy, precision and recall; The confusion matrix | ISLR ('An Introduction to Statistical Learning'), chapter 4: Classification; Stanford CS229 (Andrew Ng), lecture notes, part II: classification and logistic regression |
| 8 | Novice | Trees and ensembles | Decision trees: twenty questions for data; Random forests: the wisdom of crowds; Gradient boosting: learning from the previous model's mistakes; Feature importance: what the model relies on | ISLR ('An Introduction to Statistical Learning'), chapter 8: Tree-Based Methods; Leo Breiman, 'Random Forests' (Machine Learning journal, 2001) |
| 9 | Novice | Evaluating models honestly | Train, validation and test splits; Cross-validation; Bias and variance; Regularisation | ISLR ('An Introduction to Statistical Learning'), chapter 5 (resampling) and chapter 6 (regularisation); Caltech 'Learning From Data' (Yaser Abu-Mostafa), the lecture on the bias-variance trade-off |
| 10 | Intermediate | Neural networks from scratch | The artificial neuron; Layers and activation functions; A forward pass by hand; Why depth helps | MIT 6.S191 Introduction to Deep Learning, lecture 1: the perceptron and feed-forward networks; Stanford CS231n, course notes: 'Neural Networks Part 1: Setting up the Architecture' |
| 11 | Intermediate | Training neural networks | Backpropagation intuition; Tensors and autograd in PyTorch; Optimisers: SGD and Adam; A complete training loop | Rumelhart, Hinton and Williams, 'Learning representations by back-propagating errors' (Nature, 1986); Stanford CS231n, course notes on backpropagation and on optimisation |
| 12 | Intermediate | Deep learning in practice | Images and convolutional networks; Overfitting in deep nets: dropout and early stopping; Batch size, learning rate and other hyperparameters; Transfer learning with pretrained models | Stanford CS231n Deep Learning for Computer Vision, course notes on convolutional networks; Krizhevsky, Sutskever and Hinton, 'ImageNet Classification with Deep Convolutional Neural Networks' (2012) |
| 13 | Advanced | Embeddings and similarity | Turning words and sentences into vectors; Cosine similarity; Semantic search in a few lines of code; Visualising embedding space | Stanford CS224n Natural Language Processing with Deep Learning, lectures 1-2: word vectors; Mikolov et al., 'Efficient Estimation of Word Representations in Vector Space' (word2vec, 2013) |
| 14 | Advanced | Transformers and LLMs | Tokens and tokenisation; Attention: letting words look at each other; How an LLM generates text one token at a time; Pretraining, instruction tuning and chat models | Vaswani et al., 'Attention Is All You Need' (2017); Stanford CS224n, the lectures on self-attention and transformers |
| 15 | Advanced | Building with LLMs | Prompts: instructions, context and examples; Temperature and sampling; Structured output with JSON schemas; Hallucinations and how to reduce them | Brown et al., 'Language Models are Few-Shot Learners' (GPT-3, 2020); Princeton COS 597G Understanding Large Language Models (Danqi Chen) |
| 16 | Advanced | Retrieval-augmented generation | Why LLMs need retrieval; Chunking documents; Retrieve, then generate; Citations and grounding | Lewis et al., 'Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks' (2020); Karpukhin et al., 'Dense Passage Retrieval for Open-Domain Question Answering' (2020) |
| 17 | Proficient | Vector databases | Approximate nearest neighbour search; HNSW and IVF indexes; pgvector in Postgres; Hybrid search: keywords plus vectors | Malkov and Yashunin, 'Efficient and robust approximate nearest neighbor search using Hierarchical Navigable Small World graphs' (HNSW, 2018); Johnson, Douze and Jegou, 'Billion-scale similarity search with GPUs' (FAISS, 2017) |
| 18 | Proficient | Evaluating AI systems | Why evaluation comes first; Retrieval metrics: recall@k and MRR; LLM-as-judge; Building a golden test set | Manning, Raghavan and Schutze, 'Introduction to Information Retrieval', chapter 8: Evaluation in information retrieval; Liang et al., 'Holistic Evaluation of Language Models' (Stanford HELM, 2022) |
| 19 | Proficient | MLOps: shipping models | Experiment tracking; Serving a model behind an API; Monitoring and data drift; CI/CD for models | Sculley et al., 'Hidden Technical Debt in Machine Learning Systems' (NeurIPS, 2015); Stanford CS329S Machine Learning Systems Design (Chip Huyen) |
| 20 | Expert | Fine-tuning LLMs | When to fine-tune vs prompt vs retrieve; LoRA and parameter-efficient fine-tuning; Preparing a fine-tuning dataset; Evaluating a fine-tuned model | Hu et al., 'LoRA: Low-Rank Adaptation of Large Language Models' (2021); Howard and Ruder, 'Universal Language Model Fine-tuning for Text Classification' (ULMFiT, 2018) |
| 21 | Expert | Production AI at scale | Quantisation and efficient inference; Agents and tool use; Safety, red-teaming and guardrails; Reading research papers and staying current | MIT 6.5940 TinyML and Efficient Deep Learning Computing (Song Han); Yao et al., 'ReAct: Synergizing Reasoning and Acting in Language Models' (2022) |

### 4.2 Management track (tiers Team Lead -> C-Level)
| # | Tier | Level | Topics (one per lesson) | University canon (examples) |
|---|---|---|---|---|
| 1 | Team Lead | From maker to manager | A manager's output is the output of the team; Maker's schedule vs manager's schedule: where your time now goes; Delegation basics: what to hand over, to whom, and how to check on it; Your first 90 days leading a team | Andrew Grove, 'High Output Management' (1983); Linda Hill (Harvard Business School), 'Becoming the Boss' (Harvard Business Review, 2007) |
| 2 | Team Lead | One-on-ones and feedback | One-on-ones: purpose, agenda and cadence; Giving feedback with the SBI model (Situation, Behaviour, Impact); Coaching vs directing: situational leadership; Difficult conversations without drama | Center for Creative Leadership, the Situation-Behavior-Impact (SBI) feedback model; Stone, Patton and Heen (Harvard Negotiation Project), 'Difficult Conversations' (1999) |
| 3 | Team Lead | The language of management | Goals and measures: KPI, OKR, North Star metric, SMART goals; Service terms: SLA, SLO, SLI, uptime and error budgets; Who does what: RACI, DRI, DACI and escalation paths; Money and product terms: P&L, ROI, ARR and MRR, CAC and LTV, MVP, PMF, GTM | John Doerr, 'Measure What Matters' (2018), on OKRs; Beyer et al., 'Site Reliability Engineering' (Google, 2016), the chapters on service level objectives |
| 4 | Team Lead | Running a team's work | Prioritisation: the Eisenhower matrix, RICE and saying no; Planning and estimation without lying to yourself; Agile rituals that earn their time: stand-up, planning, review, retro; Meetings that work: purpose, agenda, decisions, owners | Frederick Brooks, 'The Mythical Man-Month' (1975); Schwaber and Sutherland, 'The Scrum Guide' |
| 5 | Manager | Hiring and building a team | A hiring process: scorecards and structured interviews; Onboarding: the first 30, 60 and 90 days; Performance management: expectations, reviews, PIPs; Letting someone go: fairly, legally, humanely | Schmidt and Hunter, 'The Validity and Utility of Selection Methods in Personnel Psychology' (Psychological Bulletin, 1998); Peter Cappelli (Wharton), 'Your Approach to Hiring Is All Wrong' (Harvard Business Review, 2019) |
| 6 | Manager | Project and program management | The triple constraint (scope, time, cost) and the critical path; Risk management: risk registers and RAID logs; Stakeholder mapping and communication plans; Status reports, RAG status and when to escalate | Project Management Institute, 'A Guide to the Project Management Body of Knowledge' (PMBOK Guide); Bent Flyvbjerg and Dan Gardner, 'How Big Things Get Done' (2023) |
| 7 | Manager | Goals and metrics | OKRs done right (and the common ways they fail); KPIs and the metric tree under a North Star; Leading vs lagging indicators; Dashboards, Goodhart's law and gaming of metrics | Kaplan and Norton (Harvard Business School), 'The Balanced Scorecard: Measures That Drive Performance' (Harvard Business Review, 1992); Steven Kerr, 'On the Folly of Rewarding A, While Hoping for B' (Academy of Management Journal, 1975) |
| 8 | Manager | Communicating like a leader | Writing for executives: BLUF and the Amazon six-pager; Presenting to senior leaders: answer first; Managing up: making your boss effective; Running a decision: options, recommendation, DACI | Barbara Minto, 'The Pyramid Principle'; Gabarro and Kotter (Harvard Business School), 'Managing Your Boss' (Harvard Business Review, 1980) |
| 9 | Senior Manager | Business finance for managers | Reading a P&L: revenue, COGS, gross margin, OPEX, EBITDA; Balance sheet and cash flow: why profit is not cash; Budgeting and forecasting: plan vs actuals; Unit economics: CAC, LTV, payback period, contribution margin | Wharton, 'Introduction to Financial Accounting' (Brian Bushee); Berman and Knight, 'Financial Intelligence' (Harvard Business Review Press) |
| 10 | Senior Manager | Managing managers | Skip-level meetings and reading the health of an organisation; Delegating outcomes, not tasks; Building a leadership bench and succession plans; Culture is what you tolerate and reward | Edgar Schein (MIT Sloan), 'Organizational Culture and Leadership'; Charan, Drotter and Noel, 'The Leadership Pipeline' |
| 11 | Senior Manager | Operations and service management | Process design and the theory of constraints; SLAs, SLOs and vendor contracts in practice; Incident management and blameless postmortems; Lean and continuous improvement: kaizen, waste, PDCA | Eliyahu Goldratt, 'The Goal' (1984), on the theory of constraints; Wharton, 'Introduction to Operations Management' (Christian Terwiesch) |
| 12 | Senior Manager | Product and customers | Product-market fit: what it is and how to tell; Pricing and packaging; Go-to-market motions: product-led, sales-led, channel; Retention: churn, NPS, customer success | Christensen et al. (Harvard Business School), 'Know Your Customers' Jobs to Be Done' (Harvard Business Review, 2016); Frederick Reichheld, 'The One Number You Need to Grow' (Harvard Business Review, 2003) |
| 13 | Director | Strategy fundamentals | The kernel of good strategy: diagnosis, guiding policy, coherent actions; Competitive advantage and Porter's five forces; Positioning and moats: the 7 Powers; Strategy vs planning vs goals | Michael Porter (Harvard Business School), 'What Is Strategy?' (Harvard Business Review, 1996); Michael Porter, 'The Five Competitive Forces That Shape Strategy' (Harvard Business Review, 2008) |
| 14 | Director | Organisation design and scaling | Org structures: functional, divisional, matrix; Span of control, layers and Conway's law; Scaling process without bureaucracy; Change management: Kotter's eight steps and ADKAR | John Kotter (Harvard Business School), 'Leading Change: Why Transformation Efforts Fail' (Harvard Business Review, 1995); Larry Greiner, 'Evolution and Revolution as Organizations Grow' (Harvard Business Review, 1972) |
| 15 | Director | Negotiation and influence | Negotiation basics: BATNA, ZOPA, interests vs positions; Influence without authority; Cross-functional politics and stakeholder alignment; Executive presence | Fisher and Ury (Harvard Negotiation Project), 'Getting to Yes' (1981); Robert Cialdini, 'Influence: The Psychology of Persuasion' |
| 16 | Director | Decision-making under uncertainty | One-way and two-way doors: reversible vs irreversible decisions; Expected value, base rates and probabilistic thinking; Cognitive biases and the pre-mortem; Data, judgement and when to stop analysing | Daniel Kahneman (Princeton), 'Thinking, Fast and Slow' (2011); Gary Klein, 'Performing a Project Premortem' (Harvard Business Review, 2007) |
| 17 | Vice President | Corporate finance and capital | Valuation basics: DCF and multiples; Fundraising: stages, dilution and term sheets; Capital allocation, ROIC and the cost of capital; Mergers and acquisitions: rationale, diligence, integration | Brealey, Myers and Allen, 'Principles of Corporate Finance'; Koller, Goedhart and Wessels (McKinsey), 'Valuation: Measuring and Managing the Value of Companies' |
| 18 | Vice President | Leading a function | Annual planning and the budgeting cycle; Portfolio management and resource allocation; Your first team is the executive team; Operating cadence: weekly, monthly and quarterly business reviews (QBRs) | Patrick Lencioni, 'The Five Dysfunctions of a Team' (2002), on the first team; Kaplan and Norton, 'Mastering the Management System' (Harvard Business Review, 2008) |
| 19 | Vice President | Sales, marketing and revenue | The revenue engine: funnel, pipeline coverage, win rate; Sales organisation, quotas and compensation; Brand, demand generation and marketing attribution; Partnerships and channels | Mark Roberge (Harvard Business School), 'The Sales Acceleration Formula' (2015); Philip Kotler (Northwestern Kellogg), 'Marketing Management' |
| 20 | C-Level | Governance and the board | What a board does: fiduciary duties and committees; Board meetings and the board deck; Investor relations and reporting; Compliance, risk and audit: what an executive must know | Harvard Law School Forum on Corporate Governance; Charan, Carey and Useem (Wharton), 'Boards That Lead' (2014) |
| 21 | C-Level | The chief executive's job | What only the CEO can do: direction, capital, people; The C-suite roles: CFO, COO, CTO, CPO, CMO, CHRO; Culture and values at scale; Crisis leadership | A.G. Lafley, 'What Only the CEO Can Do' (Harvard Business Review, 2009); Porter and Nohria (Harvard Business School), 'How CEOs Manage Time' (Harvard Business Review, 2018) |
| 22 | C-Level | Technology and AI strategy for executives | Build, buy or partner; AI adoption: use cases, ROI and risk; Why digital transformations fail; Cybersecurity and technology risk as a board topic | Iansiti and Lakhani (Harvard Business School), 'Competing in the Age of AI' (2020); Clayton Christensen (Harvard Business School), 'The Innovator's Dilemma' (1997) |

## 5. The mastery loop (what makes learning stick)

Completing a task is treated as a *behaviour*, not proof of learning. The app enforces the three practices the
learning-science literature agrees on: retrieval practice, spacing, and objective feedback.

- **Spaced repetition:** every quiz question, the week's core questions and each primary source's guiding question
  become review cards, scheduled with a variant of SM-2 (the algorithm behind Anki): intervals grow after a successful
  recall (1 day, ~3 days, ~a week, ~3 weeks...) and reset after a lapse. The learner answers first from memory, then
  an AI recall check compares the answer with the stored reference, and the learner grades themselves
  (again / hard / good / easy).
- **Five reviews a day, no lock:** a lesson adds one review card, and Review serves five cards a day: one new, the rest
  repeats, the most recently due first so they return on their 1-3-7 day steps. What does not fit waits; it never
  locks lessons.
- **Weekly retrospective (Sunday) and retro gate:** the learner reviews the week's numbers (completion, share of
  hands-on vs reading, a click-through detector that flags lessons ticked off in bursts), gives evidence (a commit,
  plot, table) for each milestone, answers "teach-back" questions from memory, and records a decision for next week.
  Until it is submitted, next week's lessons are locked. The decision and the weakest cards feed the next week's plan.
- **Math drill (AI track):** five problems a day (dot products, norms, matrix shapes, derivatives and the chain rule,
  Bayes, entropy, softmax, cross-entropy, precision/recall, attention scores, parameter counts). Generated **by code
  with exact answers**, no AI involved, so the answer key is always right. Missed topics resurface.
- **Skill matrix:** a per-skill score moved by a published formula (reading 0.15, hands-on 0.60, essay 0.05, times
  difficulty, times diminishing returns as the score rises). It measures consistency, not mastery, and the app says so.

## 6. Trust model: the AI writes, code decides

The design assumes a language model can hallucinate, be inconsistent, be manipulated by text it reads, and get
arithmetic wrong. So:

1. **Structured output + validation + repair.** Every generation must match a strict schema (Pydantic). Validators
   check meaning against the app's own data: the skill matches the learner's current level, cited article and canon
   ids exist, no URLs are written by the model, word and time budgets hold, quiz options are distinct. On failure the
   model gets the exact error list and tries again; nothing is stored unless it passes.
2. **Closed worlds for references.** Articles, the 104-entry canon and the per-level university canon are fixed
   lists. The model can only point at entries; humans wrote the titles and links.
3. **Grading by code.** Quizzes, exams and placement are graded by code against server-side keys. For hands-on work,
   the AI grader returns points per rubric criterion; the app recomputes the score and pass/fail itself and rejects any
   grader answer that disagrees. Submissions are treated as untrusted input (fenced and escaped) so they cannot talk
   the grader into a pass.
4. **Executable tests.** For code tasks, model-written tests are first proven passable against a model-written
   reference solution in a resource-limited sandbox with an empty environment.
5. **Prompt-injection defence.** Scraped article text is marked as data, never instructions, and escaped so it
   cannot break out of its block.

## 7. Where the material comes from

- **News and research feed:** 132 AI sources (research feeds such as Hugging Face Daily Papers and arXiv, lab and
  engineering blogs, community forums) and 546 management sources (business schools, management publications,
  operator blogs). Ingested every 6 hours, summarised in batches, de-duplicated by embedding similarity (0.92
  threshold), and ranked for each lesson by relevance to the day's skill, freshness, engagement and source quality.
  The top 50 are offered to the lesson writer as real-world examples and essay evidence.
- **Curated canon:** 104 primary sources (textbook chapters such as *Mathematics for Machine Learning*, papers,
  courses, explainers), each tagged with skills, depth level and reading time.
- **Per-level university canon:** 2-3 vetted references per level (examples in the tables above).
- **Optional 24-week MLE roadmap:** a stricter weekly plan (e.g. week 1: build and measure a retrieval pipeline on
  pgvector) with weekly deliverables and two public quarter-end artifacts (a measured write-up, then a paper
  reproduction plus an open-source contribution). When active, a validator forces each week's plan to the roadmap's
  skills.

## 8. The app (what the learner sees)

- **Command Center:** for both tracks, the next lesson in order, the current level card (level, tier, progress to the
  exam), XP and streak, and due reviews.
- **Pages:** the lesson (reading, quiz, exercise, essay), Path (all levels), Exam, Review (spaced repetition), Retro
  (weekly retrospective), Math (drill), Practice, Calendar (catch-up of past days), Feed (ranked articles), a
  per-lesson notebook that auto-saves.
- Mobile-friendly layout with a bottom tab bar. Hosted privately behind a password.
- **Stack:** FastAPI + PostgreSQL with pgvector, Celery for scheduled generation, Next.js front end, Docker on a
  private server. Around 340 automated tests, many of them testing what the AI is *not* allowed to do.

## 9. Known limitations (stated honestly)

- **Single learner, self-reported evidence.** The learner pastes their own test output and could fake it. The aim is
  honest feedback, not proctoring.
- **AI-graded written work.** Management exercises and code without tests are graded by an AI against a rubric. The
  arithmetic is checked by code, but the per-criterion judgement can be wrong in either direction.
- **Generated exams.** Level exams are written fresh by the model each attempt (validated for structure and distinct
  options, graded by code), so exam difficulty can vary between attempts. Only the placement exam is human-written.
- **"Ivy-League standard" is an aspiration enforced by prompts and canon lists, not by expert review of each
  lesson.** No human instructor reviews lessons before the learner sees them.
- **Short lessons.** 5-10 minute readings trade depth for consistency; depth is meant to come from the canon,
  the hands-on work and the optional roadmap projects.
- **Embeddings for ranking/dedup** need a separate embeddings API (Claude has none).

## 10. Questions for reviewers

1. Is the level sequence (both tracks) well ordered? What is missing, redundant or mis-tiered?
2. Is 4 topics per level and 5-10 minutes of reading enough to reach real competence, especially at tiers 5-6?
3. Are the university canon choices appropriate for each level? What would you add or replace?
4. Is the mix of gates (quiz -> exercise, review gate, retro gate, 80% exams) motivating, or too punitive for one
   self-directed adult?
5. How would you measure actual learning outcomes beyond the current signals (XP, skill matrix, exam passes)?
6. Where is the trust model weakest? Which failure of the AI would still reach the learner?
7. For the Management track: written-decision exercises graded by an AI. How would you make that feedback more
   reliable (e.g. calibrated example answers, peer or mentor review)?
8. What would you change first if you had one week to improve the learning value?
