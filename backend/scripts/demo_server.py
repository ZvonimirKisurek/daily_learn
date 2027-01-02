"""Run the real FastAPI app against a throwaway embedded Postgres+pgvector seeded with DEMO data.

    python scripts/demo_server.py [--port 8000]

No API keys, Docker or network needed - handy for building/looking at the UI. The articles are made up and their
"embeddings" are synthetic (random vectors nudged toward a skill vector), so relevance badges are illustrative only.
"""
import argparse
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

# (title, source, category, skill, closeness 0.15 weak / 0.27 moderate / 0.38 strong, engagement, hours_ago, excerpt, ai_summary)
ARTICLES = [
    ("Chunking strategies for production RAG", "LlamaIndex Blog", "engineering_blog", "rag", 0.38, None, 5,
     "We compare fixed-size, recursive and semantic chunking across three corpora.",
     "Compares fixed-size, recursive and semantic chunking on three corpora; recursive splitting with overlap gave the best recall per token."),
    ("pgvector 0.8: iterative index scans and better filtered search", "pgvector Releases", "engineering_blog", "vector-db", 0.38, 212, 9,
     "Release notes for pgvector 0.8.", "Release notes: iterative HNSW scans fix under-filled results when a WHERE clause is selective."),
    ("Writing a training loop from scratch in PyTorch", "Sebastian Raschka", "researcher", "pytorch", 0.38, None, 14,
     "A walkthrough of autograd, optimizers and mixed precision.",
     "Walks through autograd, optimizers, gradient accumulation and mixed precision by building a loop without a trainer abstraction."),
    ("Hybrid search: when BM25 still beats embeddings", "Qdrant Articles", "engineering_blog", "rag", 0.27, 88, 20,
     "Lexical and dense retrieval complement each other.", "Argues that fusing BM25 with dense retrieval (RRF) fixes exact-term queries that embeddings miss."),
    ("Show HN: A tiny vector database in 500 lines of Rust", "Show HN - AI", "community", "vector-db", 0.27, 341, 26,
     "HN discussion (57 comments)", "Show HN project implementing HNSW in ~500 lines of Rust; discussion focuses on memory layout and recall."),
    ("LoRA vs full fine-tuning: what the new evidence says", "Hugging Face Blog", "engineering_blog", "llm-finetuning", 0.38, None, 30,
     "New experiments on rank, alpha and target modules.", "Experiments suggest LoRA matches full fine-tuning on most tasks if rank and target modules are chosen carefully."),
    ("Serving LLMs with vLLM: continuous batching explained", "NVIDIA Technical Blog", "engineering_blog", "mlops", 0.38, None, 33,
     "How continuous batching raises GPU utilisation.", "Explains continuous batching and paged attention, and why they raise throughput for variable-length requests."),
    ("Evaluating RAG: retrieval metrics are not enough", "Hamel Husain", "researcher", "llm-evals", 0.38, None, 40,
     "Why recall@k can look great while answers are wrong.", "Shows why recall@k can hide bad answers and proposes grading groundedness and answer relevance separately."),
    ("Attention Is Still All You Need: a 2026 retrospective", "arXiv cs.LG", "research", "classical-ml", 0.15, 54, 44,
     "A retrospective on transformer scaling.", "Retrospective on transformer scaling laws and what changed since 2017; mostly historical context."),
    ("OpenAI ships new embedding models with 3x cheaper pricing", "TechCrunch AI", "industry_news", "vector-db", 0.27, None, 47,
     "The company announced updated embedding models.", "OpenAI released cheaper embedding models; the post lists pricing and dimension options but no benchmark details."),
    ("OpenAI ships new embedding models", "The Verge AI", "industry_news", "vector-db", 0.27, None, 46, "Pricing and availability.", None),
    ("How Netflix serves personalised rows with a hybrid retrieval stack", "Netflix TechBlog", "engineering_blog", "rag", 0.27, 160, 52,
     "Candidate generation and re-ranking at scale.", "Describes candidate generation with embeddings followed by learned re-ranking, and the latency budget for each stage."),
    ("A gentle introduction to gradient boosting", "Machine Learning Mastery", "research", "classical-ml", 0.38, None, 60,
     "Trees, residuals and shrinkage.", "Beginner-friendly tour of boosting: fit trees to residuals, shrink each step, and tune depth and learning rate."),
    ("MLflow 3: tracing and evaluation for GenAI apps", "MLflow Blog", "engineering_blog", "mlops", 0.27, None, 66,
     "Tracing, prompt versioning and evals in one place.", "Adds tracing and evaluation primitives for LLM apps next to the classic experiment-tracking API."),
    ("Ask HN: how are you evaluating LLM features in production?", "Hacker News - LLM", "community", "llm-evals", 0.27, 420, 70,
     "HN discussion (212 comments)", "Thread collecting practices: golden sets, LLM-as-judge with spot checks, and shadow deployments."),
    ("Why your fine-tune forgot everything: catastrophic forgetting", "Interconnects", "newsletter", "llm-finetuning", 0.27, None, 75,
     "Mixing replay data and lowering the learning rate.", "Practical tips against catastrophic forgetting: replay data, lower learning rates and freezing early layers."),
    ("The Batch: agents, open weights and a quiet week for chips", "The Batch", "newsletter", "rag", 0.15, None, 80, "This week in AI.", None),
    ("Quantization 101: int8, int4 and what you lose", "Philipp Schmid", "researcher", "mlops", 0.27, None, 90,
     "A practical look at quantised inference.", "Practical overview of int8/int4 quantisation: memory savings, typical accuracy loss and when to use each."),
    ("A weekend project: semantic search over my notes with pgvector", "DEV - rag", "community", "vector-db", 0.38, 36, 96,
     "Embedding markdown files and querying them.", "Hands-on post embedding markdown notes with OpenAI embeddings and querying them through pgvector and SQL."),
]
# Filler so the feed spans more than one page (default page size is 20) and "Load more" can be tried.
_TOPICS = [("rag", "retrieval"), ("pytorch", "PyTorch"), ("mlops", "model serving"), ("llm-evals", "LLM evals"), ("vector-db", "vector search"), ("llm-finetuning", "fine-tuning")]
ARTICLES += [
    (f"Weekly roundup #{n}: {t}", "Latent Space", "newsletter", sk, 0.15 + 0.06 * (n % 3), None, 100 + n * 5,
     f"Links and commentary on {t}.", f"Collection of links and short commentary about {t}, with no single deep dive.")
    for n, (sk, t) in enumerate(_TOPICS * 3, start=1)
]


# Management track demo articles: (title, source, category, skill, closeness, engagement, hours_ago, excerpt, ai_summary)
MGMT_ARTICLES = [
    ("Why your OKRs read like a to-do list", "Harvard Business Review", "research", "mgmt-execution", 0.38, None, 4,
     "Most teams write tasks and call them key results.", "Argues that key results must be measurable outcomes, not activities, with before/after examples."),
    ("The first 90 days as a new manager", "First Round Review", "engineering_blog", "mgmt-people", 0.38, None, 8,
     "A field guide for first-time managers.", "A week-by-week plan for new managers: listen first, then set expectations, then change one thing."),
    ("An SLA without an SLO is a penalty waiting to happen", "LeadDev", "engineering_blog", "mgmt-operations", 0.38, 120, 12,
     "Contract promises need internal targets.", "Explains SLA, SLO and SLI and why the internal target must be stricter than the contractual one."),
    ("Reading a P&L when you are not a finance person", "MIT Sloan Management Review", "research", "mgmt-finance", 0.38, None, 20,
     "Revenue, gross margin and operating costs in plain words.", "Walks through a simple profit and loss statement line by line for non-finance managers."),
    ("Strategy is not a plan", "Roger Martin", "researcher", "mgmt-strategy", 0.38, None, 26,
     "Plans are comfortable; strategy is a bet.", "Distinguishes strategy (a set of choices about where to play and how to win) from planning."),
    ("How to write a memo executives actually read", "Lenny's Newsletter", "newsletter", "mgmt-communication", 0.38, None, 30,
     "Bottom line up front.", "Shows the BLUF structure: recommendation first, then the three facts that support it."),
    ("What boards really ask about AI", "McKinsey Insights", "research", "mgmt-governance", 0.27, None, 36,
     "Directors want risk and return, not demos.", "Summarises the questions boards ask about AI spending: use cases, measurable return and risk controls."),
    ("Pricing is the lever nobody pulls", "a16z", "engineering_blog", "mgmt-product-gtm", 0.27, None, 40,
     "Small price changes move profit more than growth does.", "Argues that pricing experiments are under-used compared with acquisition spending."),
    ("Ask HN: how do you run one-on-ones?", "Hacker News - management", "community", "mgmt-people", 0.27, 310, 44,
     "HN discussion (188 comments)", "Managers share agendas for one-on-ones: the report owns the agenda, the manager owns follow-up."),
    ("Layoffs, reorgs and what they teach about org design", "The Pragmatic Engineer", "newsletter", "mgmt-operations", 0.27, None, 50,
     "Span of control is back in fashion.", "Looks at recent reorganisations and the trend toward fewer management layers."),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-briefing", action="store_true", help="skip today's briefing to see the empty state")
    ap.add_argument("--no-bitcoin", action="store_true", help="skip the Bitcoin forecast (otherwise: LIVE price + news, demo LLM)")
    ap.add_argument("--seed-skills", action="store_true", help="fake skill levels/history (default: everything starts at 0, as after the Phase 7 reset)")
    ap.add_argument("--locked", action="store_true", help="let review cards wait since yesterday and owe last week's retro, to see the gate")
    args = ap.parse_args()

    import pixeltable_pgserver as pgs

    server = pgs.get_server(tempfile.mkdtemp(prefix="mle-demo-pg-"), cleanup_mode="stop")
    uri = server.get_uri()
    with psycopg.connect(uri, autocommit=True) as c:
        for m in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
            c.execute(m.read_text())
    os.environ["DATABASE_URL"] = uri
    os.environ.setdefault("TIMEZONE", "UTC")
    # Demo the roadmap: week 1 starts on this week's Monday.
    monday = datetime.now(timezone.utc).date() - timedelta(days=datetime.now(timezone.utc).weekday())
    os.environ.setdefault("ROADMAP_START", monday.isoformat())
    os.environ.setdefault("ROADMAP_FILE", str(ROOT / "backend" / "curriculum" / "roadmap.yaml"))

    from app.config import Settings, get_settings
    from app.curriculum import generators
    from app.db import get_pool
    from app.ingestion import repository as irepo
    from app.ingestion.models import RawItem, SourceSpec

    get_settings.cache_clear()
    rng = np.random.default_rng(42)
    unit = lambda v: (v / np.linalg.norm(v)).astype(np.float32)  # noqa: E731

    skill_vecs = {}
    with get_pool().connection() as conn:
        for r in conn.execute("select slug from skills").fetchall():
            skill_vecs[r["slug"]] = unit(rng.normal(size=1536))
            conn.execute("update skills set embedding=%s where slug=%s", (skill_vecs[r["slug"]], r["slug"]))
        from app.curriculum import levels as lv  # the feed's "For you" query vector per level (offline: the level's skill vector)
        for track in lv.TRACKS:
            for level in lv.ladder(track).levels:
                conn.execute("insert into level_embeddings (level, track, embedding) values (%s, %s, %s) on conflict do nothing",
                             (level.index, track, skill_vecs[level.skill]))

    specs = {}
    all_articles = ARTICLES + MGMT_ARTICLES
    for a in all_articles:
        specs.setdefault(a[2:3] + (a[1],), SourceSpec(slug=re.sub(r"[^a-z0-9]+", "-", a[1].lower()).strip("-"), name=a[1], category=a[2],
                                                      url="https://example.test/feed", track="management" if a in MGMT_ARTICLES else "ai"))
    irepo.upsert_sources(specs.values())
    states = irepo.load_source_states()
    now = datetime.now(timezone.utc)
    ids = {}
    for i, (title, src, cat, skill, close, eng, hrs, excerpt, ai) in enumerate(all_articles):
        slug = re.sub(r"[^a-z0-9]+", "-", src.lower()).strip("-")
        is_dup = title == "OpenAI ships new embedding models"
        base = skill_vecs[skill] if not is_dup else None
        vec = unit(close * skill_vecs[skill] + (1 - close) * unit(rng.normal(size=1536))) if not is_dup else ids["emb"]
        item = RawItem(title=title, url=f"https://example.test/{i}", summary=excerpt, published_at=now - timedelta(hours=hrs), engagement=eng)
        dup_of = ids["openai"] if is_dup else None
        new_id = irepo.insert_article(states[slug].id, item, item.url, f"demo{i}", vec.tolist(), dup_of, 0.97 if is_dup else None)
        if title.startswith("OpenAI ships new embedding models with"):
            ids["openai"], ids["emb"] = new_id, vec
        if ai:
            with get_pool().connection() as conn:
                conn.execute("update articles set ai_summary=%s, ai_summary_at=now() where id=%s", (ai, new_id))

    sys.path.insert(0, str(ROOT / "backend"))  # tests.factories builds schema-valid payloads (prose, chapters, rubrics)
    from tests import factories as F

    class DemoLLM:
        """Stands in for the LLM: returns schema-valid content shaped like the real thing (offline, deterministic).

        The grader is deliberately naive: it passes a submission iff it divides by the vector norms, so the
        fail -> fix -> pass loop of the Hands-On workspace can be tried without an API key.
        """
        def generate(self, *, system, user, output_model, grounding, **_):
            name = output_model.__name__
            if name == "BitcoinPredictionOutput":  # the test suite's fake plays by the confluence rules the validator enforces
                from tests.test_bitcoin import FakeBtcLLM
                return FakeBtcLLM().generate(system=system, user=user, output_model=output_model, grounding=grounding)
            ids = sorted(grounding.article_ids, key=lambda x: (len(x), x))
            if name == "WeeklyThemeOutput":
                d = F.weekly_dict(ids, skills=tuple(sorted(grounding.required_focus or {"rag", "vector-db"})))
            elif name == "DailyPlanOutput":
                skill = grounding.required_skill or "rag"
                d = F.daily_dict(ids[0], skill=skill, evidence=ids[1:3] or [ids[0]],
                                 insight_skill="vector-db" if "vector-db" in grounding.skill_slugs else skill,
                                 source_id=sorted(grounding.source_ids)[0] if grounding.source_ids else None)
            elif name == "LevelExamOutput":
                d = {"questions": [{**q, "question": f"DEMO exam question {i + 1}: which statement is true?"} for i, q in enumerate(F.quiz_dict(10))]}
            elif name == "TaskEvaluationSchema":
                good = "np.linalg.norm" in user or "norm(" in user
                d = F.evaluation_dict(grounding.rubric.model_dump(), full=good)
            elif name == "AcceptanceSuite":
                d = F.acceptance_dict()
            elif name == "RecallCheck":
                good = "norm" in user.split("<answer>")[-1]
                d = {"verdict": "correct" if good else "partial", "missing_points": [] if good else ["Dividing by the norms removes the effect of vector length."],
                     "model_answer": "Cosine similarity divides the dot product by both norms, so it measures only the angle between the vectors.",
                     "feedback": "Right idea." if good else "You have the dot product but not why the norms matter."}
            else:
                raise NotImplementedError(name)
            out = output_model.model_validate(d, context=grounding)
            if _.get("check"):
                assert not _["check"](out)  # runs the real sandbox verification for the acceptance suite
            return out

        def generate_text(self, *, system, user, check, purpose, **_):
            found = sorted(set(re.findall(r"\bA\d+\b", user)), key=lambda x: (len(x), x))[:2] or ["A1"]
            text = F.chapter_text(800, cites=found) if purpose == "Chapter" else F.essay_text(560, cites=found)
            problems = check(text)
            assert not problems, problems
            return text

    s = Settings(timezone="UTC", min_candidates=5)
    if not args.no_bitcoin:
        try:  # live CoinGecko/Coinbase + RSS; a network failure just leaves the Bitcoin page in its empty state
            from app.bitcoin.predictor import generate_prediction

            print("bitcoin:", generate_prediction(trigger="cli", llm=DemoLLM(), settings=s), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"live bitcoin data unavailable ({exc!r}); using a synthetic price series", flush=True)
            from app.bitcoin import ingest as btc_ingest, technicals as btc_tech

            walk = 75_000 * np.exp(np.cumsum(rng.normal(0, 0.02, 120)))  # offline: a seeded random walk, clearly not real prices
            start = datetime.now(timezone.utc).date() - timedelta(days=len(walk))
            btc_ingest.fetch_spot_price = lambda s=None: (float(walk[-1]), "demo")
            btc_ingest.fetch_daily_ohlc = lambda days, s=None: btc_tech.as_candles([(start + timedelta(days=i), float(v)) for i, v in enumerate(walk)])
            btc_ingest.ingest_news = lambda s=None: {"inserted": 0}
            with get_pool().connection() as conn:  # the fake forecast cites [N1]..[N3], so three headlines must exist
                for i, title in enumerate(("DEMO: Bitcoin ETFs see outflows", "DEMO: Miners expand capacity", "DEMO: Macro data due this week")):
                    conn.execute("insert into bitcoin_news (source_name, title, url, url_hash, summary, btc_relevant, published_at) "
                                 "values ('Demo Wire', %s, %s, %s, 'Made-up headline for the offline demo.', true, now() - %s * interval '1 hour')",
                                 (title, f"https://example.test/btc/{i}", f"demo-btc-{i}", i + 1))
            print("bitcoin:", generate_prediction(trigger="cli", llm=DemoLLM(), settings=s), flush=True)
    if not args.no_briefing:
        generators.generate_daily_briefing(llm=DemoLLM(), embedder=None, settings=s)
        generators.generate_daily_briefing(llm=DemoLLM(), embedder=None, settings=s, track="management")
    # optional fake history; by default skills start at 0 like a fresh learner
    with get_pool().connection() as conn:
        for slug, lvl in ({} if not args.seed_skills else {"pytorch": 24.5, "classical-ml": 31, "rag": 33.2, "vector-db": 41.8, "llm-finetuning": 12.4, "mlops": 33, "llm-evals": 19.1}).items():
            conn.execute("update skills set level=%s where slug=%s", (lvl, slug))
            for d in (6, 4, 2):
                conn.execute("insert into skill_history (skill_id, level, delta, recorded_at) select id, %s, 0.6, now() - %s * interval '1 day' from skills where slug=%s", (lvl - d * 0.3, d, slug))

    # Mastery demo: today's chapter questions are due now (normally they are first due tomorrow).
    with get_pool().connection() as conn:
        today = datetime.now(timezone.utc).date()
        conn.execute("update review_cards set due_on=%s where source in ('chapter', 'primary_source')", (today - timedelta(days=1) if args.locked else today,))
        if args.locked:
            conn.execute("insert into daily_briefings (day, payload) values (%s, '{}'::jsonb)", (monday - timedelta(days=5),))

    import uvicorn
    from app.api import deps
    from app.main import create_app

    print(f"\nDEMO API ready on http://localhost:{args.port}  (docs at /docs)  - Ctrl+C to stop\n", flush=True)
    try:
        app = create_app()
        app.dependency_overrides[deps.get_llm] = lambda: DemoLLM()  # demo grading, no OpenAI
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        server.cleanup()


if __name__ == "__main__":
    main()
