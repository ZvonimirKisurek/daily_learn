"""CLI:  python -m app.cli sync-sources | ingest [--dry-run] [--source SLUG ...]"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.config import get_settings
from app.ingestion.models import SourceState
from app.ingestion.sources import load_all_sources


def _regenerate_lessons(args) -> int:
    import json
    from datetime import date

    from app.curriculum import generators, repository
    from app.db import get_pool

    settings = get_settings()
    today = generators.local_now(settings).date()
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end) if args.end else today
    if start > end or end > today:
        print(f"bad range {start}..{end}: it must be in order and end no later than today ({today})")
        return 2
    with get_pool().connection() as conn:
        if conn.execute("select to_regclass('public.learner_progress') is not null as ok").fetchone()["ok"] is False:
            print("the learning-path tables are missing: apply supabase/migrations/20261109000010_learning_path.sql first")
            return 2
    old = repository.briefings_between(start, end, args.track)
    n_days = (end - start).days + 1
    done = sum(1 for b in old for t in b["tasks"] if t["completed_at"])
    print(f"{n_days} day(s) {start}..{end}: {len(old)} existing lesson(s) will be replaced ({done} completed task(s); "
          f"submissions and notes are saved to {args.backup}). XP and skill points already earned are kept. "
          f"About $0.05-0.10 of LLM spend per day (daily cap LLM_DAILY_BUDGET_USD={settings.llm_daily_budget_usd}).")
    if not args.yes:
        print("Re-run with --yes to confirm.")
        return 2
    r = generators.regenerate_lessons(start, end, settings=settings, backup_path=args.backup, track=args.track)
    print(json.dumps(r, indent=2, default=str))
    return 1 if r["failed"] else 0


def _updown(args) -> int:
    import json

    from app import assistant, polymarket as pm
    from app.updown import daily, live, model

    s = get_settings()
    if args.cmd == "updown-live":
        if args.once:
            with pm.client(s) as http:
                print(json.dumps(live.Live(s, http).tick(), indent=2, default=str))
            return 0
        live.run_forever(s)
        return 0
    if args.cmd == "updown-backfill":
        print(live.backfill(s, hours=args.days * 24))
        return 0
    if args.cmd == "updown-train":
        r = model.train(s)
        print(json.dumps(r, indent=2, default=str))
        if r.get("status") == "trained":
            print("\n" + model.describe(r))
        return 0
    if args.cmd == "audit-inventory":
        from app.curriculum import audit
        rows = audit.inventory()
        cols = list(rows[0]) if rows else []
        print("  ".join(cols))
        for r in rows:
            print("  ".join(str(r[c]) for c in cols))
        return 0
    if args.cmd == "audit-prescreen":
        from app.curriculum import audit
        from app.curriculum.llm import make_llm
        print(audit.prescreen(make_llm(s), s, limit=args.limit))
        return 0
    if args.cmd == "audit-queue":
        import json as _json
        from app.curriculum import audit
        q = audit.queue(seed=args.seed)
        with open(args.out, "w") as f:
            for it in q:
                f.write(f"## {it['type']} {it['id']}\n_{it['why']}_\n\n```json\n"
                        f"{_json.dumps(audit.item_content(it['type'], it['id']), indent=1, default=str)[:6000]}\n```\n\n"
                        + "".join(f"- [ ] {c}\n" for c in it["checklist"]) + "\nverdict: approve / fix / reject   minutes:   notes:\n\n")
        print(f"{len(q)} item(s) written to {args.out} (or review them in the app at /audit)")
        return 0
    if args.cmd == "updown-audit":
        from app.updown import verify
        with pm.client(s) as http:
            r = verify.audit(http, days=args.days)
        print(verify.audit_text(r))
        return 1 if r["disagreements"] else 0
    if args.cmd == "updown-agents":
        from app.updown import agents
        ch = model.champion()
        r = agents.report(args.days)
        print(agents.report_text(r, ch["metrics"].get("profiles") if ch else None))
        if args.json:
            print(json.dumps(r, indent=2, default=str))
        return 0
    if args.cmd == "updown-research":
        from app.updown import edge
        r = edge.research(s, days=args.days, save=args.save)
        print(edge.report_text(r))
        if args.json:
            print(json.dumps(r, indent=2, default=str))
        return 0
    if args.cmd == "updown-daily":
        with pm.client(s) as http:
            print(daily.text(s, daily.refresh(s, http)))
        return 0
    bot = assistant.from_settings(s)
    if not bot or not s.telegram_chat_id:
        print("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env first (the bot tells you the chat id when you message it).")
        return 1
    bot.notify(args.text)
    print("sent")
    return 0


def _gold(args) -> int:
    import json
    from datetime import date

    import httpx

    from app.gold import calendar as cal
    from app.gold import data as gd
    from app.gold import live, research

    s = get_settings()
    if args.cmd == "gold-backfill":
        with httpx.Client(timeout=30) as http:
            print("calendar:", cal.sync(http, s.fred_api_key))
            print("macro:", gd.sync_macro(http))
            if args.start:
                print("calendar since", args.start, ":", cal.sync(http, s.fred_api_key, since=date.fromisoformat(args.start), weekly=False))
            print("bars:", gd.backfill(http, days=args.days, symbols=tuple(args.symbols.split(",")),
                                       start=date.fromisoformat(args.start) if args.start else None,
                                       end=date.fromisoformat(args.end) if args.end else None))
        return 0
    if args.cmd == "gold-research":
        r = research.run(months=args.months, save=args.save, with_ml=not args.no_ml)
        print(research.report_text(r))
        if args.json:
            print(json.dumps(research._jsonable(r), indent=2, default=str))
        return 0
    if args.cmd == "gold-history":
        from app.gold import history
        with httpx.Client(timeout=60) as http:
            r = history.run(http, do_backfill=args.backfill)
        print(history.report_text(r))
        if args.json:
            print(json.dumps(research._jsonable(r), indent=2, default=str))
        return 0
    if args.cmd == "gold-holdout":
        from app.gold import holdout
        r = holdout.run(start=date.fromisoformat(args.start), end=date.fromisoformat(args.end), venue=args.venue)
        print(holdout.report_text(r))
        if args.json:
            print(json.dumps(research._jsonable(r), indent=2, default=str))
        return 0
    if args.cmd == "gold-live":
        if args.once:
            with httpx.Client(timeout=15) as http:
                print(json.dumps(live.Live(s, http).tick(), indent=2, default=str))
            return 0
        live.run_forever(s)
        return 0
    print(live.report_text(live.report(args.days)))
    return 0


def _gold_deep(args) -> int:
    """The deep gold model. Everything but "status" and "backfill" needs PyTorch: run it in the gold-deep container."""
    from datetime import date, datetime, timezone

    def day(x: str | None) -> datetime | None:
        return datetime.combine(date.fromisoformat(x), datetime.min.time(), timezone.utc) if x else None

    if args.what == "status":
        from app.gold.deep import status
        print(status.report(tz=get_settings().bitcoin_bet_timezone))
    elif args.what == "backfill":
        from app.gold.deep import sources, world
        print("days of world news stored:", sources.backfill_world(day(args.start).date() if args.start else world.FIRST_DAY, date.today(), procs=args.procs or 2) // 24)
    elif args.what == "releases":
        from app.gold import calendar as cal
        from app.gold.deep import features, sources, study
        a, b = datetime(2004, 1, 1, tzinfo=timezone.utc), datetime.now(timezone.utc)
        data = features.build(sources.load_raw(a, b))
        ev = cal.load(a, b)
        have = min((e["at"].date() for e in ev if e["kind"] == "nfp"), default=b.date())
        for r in study.follow_through(data, ev + cal.first_fridays(a.date(), have)):
            print(f"{r['release']}: {r['n']} releases, first 3 hours against the next day {r['next_day']:+.2f} (t {r['next_day_t']}), next week {r['next_week']:+.2f} (t {r['next_week_t']})")
        print("t 2.6 or more, up or down, would be more than luck for these six tries.")
    elif args.what == "study":
        from app.gold.deep import study
        r = study.run(args.source, day(args.start), day(args.end), args.months, args.save, not args.no_lessons, procs=args.procs)
        print(study.report_text(r) if r["status"] == "done" else r["note"])
    else:
        from app.gold.deep import brain
        brain.run_forever()
    return 0


def _dry_run(only: list[str] | None, track: str | None = None) -> int:
    """Fetch + parse every source without touching the DB or OpenAI. Doubles as a source-liveness check."""
    from app.ingestion.pipeline import fetch_all

    settings = get_settings()
    for noisy in ("httpx", "app.ingestion.http"):  # one OK/FAIL line per source is the report; per-request logs drown it
        logging.getLogger(noisy).setLevel(logging.ERROR)
    specs = [s for s in load_all_sources(settings) if (not only or s.slug in only) and (not track or s.track == track)]
    outcomes = asyncio.run(fetch_all(specs, {s.slug: SourceState() for s in specs}, settings))
    ok = failed = skipped = 0
    kinds: dict[str, int] = {}
    for o in outcomes:
        if o.skipped:
            skipped += 1
            print(f"SKIP  {o.spec.slug:24} {o.skipped}")
        elif o.error:
            failed += 1
            kinds[o.error_kind or "other"] = kinds.get(o.error_kind or "other", 0) + 1
            print(f"FAIL[{o.error_kind}] {o.spec.slug:24} {o.error[:120]}")
        else:
            ok += 1
            items = o.result.items
            print(f"OK    {o.spec.slug:24} {len(items):3} items  e.g. {items[0].title[:60] if items else '-'}")
    print(f"\n{ok} ok, {failed} failed, {skipped} skipped of {len(outcomes)}")
    if kinds:
        print("failures by kind:", ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="mle-sprint")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync-sources", help="upsert sources.yaml into the DB")
    ing = sub.add_parser("ingest", help="run the ingestion pipeline once")
    ing.add_argument("--dry-run", action="store_true", help="fetch+parse only; no DB, no embeddings")
    ing.add_argument("--source", action="append", help="limit to slug (repeatable)")
    ing.add_argument("--track", choices=("ai", "pm"), help="limit to one track's sources (handy with --dry-run to check a catalogue)")
    lim = sub.add_parser("summarize", help="write AI summaries for recent articles that lack one")
    lim.add_argument("--limit", type=int)
    sub.add_parser("usage", help="LLM spend ledger (last 7 days) and the daily cap")
    sub.add_parser("retro", help="weekly retrospective: completion, click-through signals, skill movement")
    exp = sub.add_parser("export-progress", help="dump skills/history/briefings/tasks to JSON (backup)")
    exp.add_argument("--out", default="progress_export.json")
    rst = sub.add_parser("reset-progress", help="set every skill to 0 and clear skill history (destructive)")
    rst.add_argument("--yes", action="store_true", help="required: confirm the reset")
    sub.add_parser("prune", help="delete old articles/duplicates (retention)")
    emb = sub.add_parser("embed-skills", help="(re)compute skill embeddings after editing skills.description")
    emb.add_argument("--force", action="store_true", help="recompute all, not just missing")
    cal = sub.add_parser("calibrate", help="label sample articles, then compute precision/recall per threshold")
    cal.add_argument("--n", type=int, default=60, help="target number of labels")
    cal.add_argument("--labels", default="calibration_labels.json")
    cal.add_argument("--analyze", action="store_true", help="skip labeling; just analyze the labels file")
    bf = sub.add_parser("backfill-mastery", help="add review cards, primary sources and acceptance tests to recent lessons (non-destructive)")
    bf.add_argument("--days", type=int, default=14, help="how far back (default 14, the catch-up window)")
    bf.add_argument("--no-llm", action="store_true", help="only create review cards; skip primary sources and acceptance tests")
    bf.add_argument("--dry-run", action="store_true", help="count what would change; write nothing, call no LLM")
    sub.add_parser("feed-stats", help="distribution of article-vs-skill similarity (calibrate MATCH_STRONG/MODERATE)")
    for name, help_ in (("generate-weekly", "generate next week's theme"), ("generate-daily", "generate today's briefing")):
        g = sub.add_parser(name, help=help_)
        g.add_argument("--force", action="store_true", help="regenerate even if one exists")
        g.add_argument("--dry-run", action="store_true", help="print the exact prompt; no LLM call, nothing stored")
        g.add_argument("--date", help="YYYY-MM-DD (default: auto)")
        if name == "generate-daily":
            g.add_argument("--track", choices=("ai", "pm"), default="ai", help="which learning track's lesson")
    rg = sub.add_parser("regenerate-lessons", help="remake the daily lessons of a date range in the learning-path format (destructive, backed up first)")
    rg.add_argument("--from", dest="start", required=True, help="first day, YYYY-MM-DD")
    rg.add_argument("--to", dest="end", help="last day, YYYY-MM-DD (default: today)")
    rg.add_argument("--backup", default="/tmp/lessons_backup.json", help="where the old lessons (tasks, submissions, notes) are saved first")
    rg.add_argument("--yes", action="store_true", help="required: confirm replacing the lessons in that range")
    rg.add_argument("--track", choices=("ai", "pm"), default="ai", help="which learning track's lessons")
    btc = sub.add_parser("bitcoin", help="Phase 11: fetch BTC price + news and generate the AI forecast")
    btc.add_argument("--ingest-only", action="store_true", help="fetch price + news only; no LLM call")
    btc.add_argument("--dry-run", action="store_true", help="fetch data and print the exact prompt; no LLM call, nothing stored")
    ud = sub.add_parser("updown-live", help="the always-on 5m/15m Up/Down loop + Telegram assistant + morning plan (its own container)")
    ud.add_argument("--once", action="store_true", help="one tick, printed, then exit (a quick check)")
    bf = sub.add_parser("updown-backfill", help="download finished 5m/15m windows (result + minute prices) for training")
    bf.add_argument("--days", type=float, default=7, help="how far back (default 7 days, ~10 minutes to download)")
    sub.add_parser("updown-train", help="train the 5m/15m model now and print its validation report")
    sub.add_parser("audit-inventory", help="content audit: lessons, quiz items, rubrics and review status per level")
    ap = sub.add_parser("audit-prescreen", help="content audit R0: independent solver passes on quizzes + rubric structure checks")
    ap.add_argument("--limit", type=int, default=20, help="lessons to pre-screen this run (default 20)")
    aq = sub.add_parser("audit-queue", help="content audit: write the sampled human review queue to a markdown file")
    aq.add_argument("--out", default="audit_queue.md")
    aq.add_argument("--seed", type=int, default=0)
    au = sub.add_parser("updown-audit", help="re-check every settled shadow trade against Polymarket's official result + Coinbase")
    au.add_argument("--days", type=float, default=7, help="how far back (default 7 days)")
    ag = sub.add_parser("updown-agents", help="the three shadow agents (pessimistic / realistic / optimistic) side by side")
    ag.add_argument("--days", type=float, default=7, help="how far back (default 7 days)")
    ag.add_argument("--json", action="store_true", help="also print every bucket as JSON")
    rs = sub.add_parser("updown-research", help="look for an edge over the market on live real-ask rows only (walk-forward, selective bets)")
    rs.add_argument("--days", type=float, default=30, help="how far back (default 30 days)")
    rs.add_argument("--save", action="store_true", help="also save the best residual model for the shadow agent 'edge'")
    rs.add_argument("--json", action="store_true", help="also print the full report as JSON")
    sub.add_parser("updown-daily", help="print today's daily plan (the morning message) without sending it")
    gb = sub.add_parser("gold-backfill", help="gold: download minute bid/ask history (Dukascopy), release calendar, FRED macro")
    gb.add_argument("--days", type=int, default=1100, help="how far back (default 1100 days, ~3 years; skips stored days)")
    gb.add_argument("--from", dest="start", help="instead of --days: first day YYYY-MM-DD (e.g. 2011-01-01 for the holdout test)")
    gb.add_argument("--to", dest="end", help="with --from: stop before this day YYYY-MM-DD")
    gb.add_argument("--symbols", default="XAUUSD,EURUSD", help="comma-separated (the holdout test needs XAUUSD only)")
    gr_ = sub.add_parser("gold-research", help="gold: walk-forward study of the intraday rules after real costs (out of sample only)")
    gr_.add_argument("--months", type=int, default=24, help="test months (default 24; 12 more before them are used to choose)")
    gr_.add_argument("--save", action="store_true", help="save the report and the rules the shadow book should trade")
    gr_.add_argument("--no-ml", action="store_true", help="skip the logistic model (faster)")
    gr_.add_argument("--json", action="store_true")
    gh = sub.add_parser("gold-history", help="gold: 20 years of daily candles, trend rules through bull and bear markets (out of sample)")
    gh.add_argument("--backfill", action="store_true", help="first download the yearly daily candles from Dukascopy (2003 on)")
    gh.add_argument("--json", action="store_true")
    gho = sub.add_parser("gold-holdout", help="gold: every rule, settings fixed today, on 2011-2023 minute data no choice was made on")
    gho.add_argument("--from", dest="start", default="2011-01-01", help="first day (needs gold-backfill --from first)")
    gho.add_argument("--to", dest="end", default="2023-12-01", help="stop before this day (gold-research reads from Dec 2023 on)")
    gho.add_argument("--venue", default="cfd", choices=["cfd", "gate", "etf"], help="cost model (default: a cheap broker)")
    gho.add_argument("--json", action="store_true")
    gl = sub.add_parser("gold-live", help="gold: the shadow book on Gate XAU_USDT quotes (PAPER ONLY; its own container)")
    gl.add_argument("--once", action="store_true", help="one tick, printed, then exit")
    gd_ = sub.add_parser("gold-deep", help="gold: the deep learning model (PAPER ONLY; its own container, see docs/GOLD_DEEP.md)")
    gd_.add_argument("what", choices=["live", "study", "status", "backfill", "releases"],
                     help="live: decide and learn for ever; study: test on unseen history; status: what it wants and why; backfill: the world news since 2015; "
                          "releases: does gold go on in the direction of its first hours after a big US number? (a minute)")
    gd_.add_argument("--source", choices=["db", "binance"], default="db", help="study: the stored history, or a public archive (no backfill needed)")
    gd_.add_argument("--from", dest="start", default=None, help="study: first unseen day (default two years into the history); backfill: first day")
    gd_.add_argument("--to", dest="end", default=None, help="study: stop before this day")
    gd_.add_argument("--months", type=int, default=6, help="study: train a new network every so many months")
    gd_.add_argument("--no-lessons", action="store_true", help="study: skip the version that learns every day (much faster)")
    gd_.add_argument("--procs", type=int, default=None, help="how many processor cores to use")
    gd_.add_argument("--save", action="store_true", help="study: keep the record; the live model starts with the trust it earned")
    gt = sub.add_parser("gold-trades", help="gold: the three shadow agents' paper results per rule (same as /gold in Telegram)")
    gt.add_argument("--days", type=float, default=30)
    tg = sub.add_parser("telegram-test", help="send a test message to your Telegram chat")
    tg.add_argument("--text", default="Test from MLE-Sprint: the assistant can reach you.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from app.logsafe import install as _hide_secrets

    _hide_secrets()  # the Telegram bot token travels in request URLs, which the HTTP client logs

    if args.cmd == "sync-sources":
        from app.ingestion import repository

        specs = load_all_sources(get_settings())
        print(f"synced {repository.upsert_sources(specs)} sources")
        return 0
    if args.cmd == "usage":
        from app.curriculum.usage import usage_report

        print(usage_report())
        print(f"daily cap: ${get_settings().llm_daily_budget_usd:.2f} (LLM_DAILY_BUDGET_USD)")
        return 0
    if args.cmd == "retro":
        from app import retro

        print(retro.render(retro.analyze(retro.fetch_rows()), retro.latest_milestones()))
        return 0
    if args.cmd == "export-progress":
        from app import retro

        print(retro.export_progress(args.out), "->", args.out)
        return 0
    if args.cmd == "reset-progress":
        if not args.yes:
            print("this sets every skill level to 0, deletes skill_history and restarts the learning path at level 1 "
                  "(XP, exams and level completions are cleared). Re-run with --yes to confirm.")
            return 2
        from app.db import get_pool

        with get_pool().connection() as conn:
            n = conn.execute("update skills set level = 0, updated_at = now()").rowcount
            h = conn.execute("delete from skill_history").rowcount
            conn.execute("delete from xp_events")
            conn.execute("delete from level_completions")
            conn.execute("delete from exams")
            conn.execute("update learner_progress set current_level = 1, placement_taken_at = null, updated_at = now()")
        print(f"{n} skills reset to 0; {h} history rows deleted; learning path restarted at level 1")
        return 0
    if args.cmd == "bitcoin":
        from app.bitcoin import ingest

        if args.dry_run:
            from app.bitcoin import technicals
            from app.curriculum.prompts import BITCOIN_PREDICTION_SYSTEM, build_bitcoin_prompt

            s = get_settings()
            price, src = ingest.fetch_spot_price(s)
            hist = ingest.fetch_daily_ohlc(s.bitcoin_history_days, s)
            rows, errors = ingest.asyncio.run(ingest._fetch_all(ingest.load_sources(s), s))
            rows.sort(key=lambda r: (not r["btc_relevant"], -r["published_at"].timestamp()))
            news = [{**r, "ref": f"N{i}"} for i, r in enumerate(rows[: s.bitcoin_prompt_news], 1)]
            print(f"# price {price:,.2f} from {src}; {len(hist)} daily candles; {len(rows)} headlines; failed sources: {errors or 'none'}\n")
            print(BITCOIN_PREDICTION_SYSTEM, "\n\n----- user -----\n")
            try:
                from app.bitcoin.accuracy import get_past_accuracy

                track = get_past_accuracy({c.day: c.close for c in hist}, window_days=s.bitcoin_accuracy_window_days,
                                          tolerance_hours=s.bitcoin_accuracy_tolerance_hours)
            except Exception as exc:  # noqa: BLE001 - a dry run must work without a database
                print(f"# track record unavailable: {exc.__class__.__name__}")
                track = None
            print(build_bitcoin_prompt(technicals.compute(hist, price).as_dict(), technicals.candles_with_spot(hist, price)[-30:], news,
                                       accuracy=track, band_sigmas=s.bitcoin_band_sigmas))
            return 0
        if args.ingest_only:
            print(ingest.ingest_price(), ingest.ingest_news(), sep="\n")
            return 0
        from app.bitcoin.predictor import generate_prediction

        print(generate_prediction(trigger="cli"))
        return 0
    if args.cmd == "prune":
        from app.maintenance import prune

        print(prune())
        return 0
    if args.cmd == "embed-skills":
        from app.curriculum import generators, repository

        if args.force:
            from app.db import get_pool

            with get_pool().connection() as conn:
                conn.execute("update skills set embedding = null")
        skills = generators.ensure_skill_embeddings(repository.load_skills(), None, repository, get_settings())
        print(f"{len(skills)} skills embedded")
        return 0
    if args.cmd == "calibrate":
        import json
        from pathlib import Path

        from app.curriculum import calibration

        path = Path(args.labels)
        labeled = json.loads(path.read_text()) if args.analyze and path.exists() else calibration.label_interactively(args.n, path)
        print("\n" + calibration.report(labeled) if labeled else "no labels yet")
        return 0
    if args.cmd == "summarize":
        from app.curriculum.summaries import summarize_pending

        print(summarize_pending(limit=args.limit))
        return 0
    if args.cmd == "backfill-mastery":
        from app.mastery.backfill import backfill

        print(backfill(days=args.days, use_llm=not args.no_llm, dry_run=args.dry_run))
        return 0
    if args.cmd == "feed-stats":
        from app.curriculum import calibration

        print(calibration.stats_report([r["sim"] for r in calibration.fetch_candidates()], get_settings()))
        return 0
    if args.cmd == "regenerate-lessons":
        return _regenerate_lessons(args)
    if args.cmd == "gold-deep":
        return _gold_deep(args)
    if args.cmd.startswith("gold-"):
        return _gold(args)
    if args.cmd.startswith(("updown-", "audit-")) or args.cmd == "telegram-test":
        return _updown(args)
    if args.cmd in ("generate-weekly", "generate-daily"):
        import json
        from datetime import date

        from app.curriculum import generators

        d = date.fromisoformat(args.date) if args.date else None
        if args.cmd == "generate-weekly":
            r = generators.generate_weekly_theme(week_start=d, force=args.force, dry_run=args.dry_run)
        else:
            try:
                r = generators.generate_daily_briefing(day=d, force=args.force, dry_run=args.dry_run, track=args.track)
            except generators.RestDay as exc:
                print(exc)
                return 0
        if args.dry_run:
            print(f"=== SYSTEM ===\n{r['system']}\n\n=== USER ({r['articles']} articles) ===\n{r['user']}")
        else:
            print(json.dumps(r, indent=2, default=str))
        return 0
    if args.dry_run:
        return _dry_run(args.source, args.track)
    from app.ingestion.pipeline import run_ingestion

    print(run_ingestion(trigger="manual", only=args.source, track=args.track))
    return 0


if __name__ == "__main__":
    from app.db import close_pool

    try:
        code = main()
    finally:
        close_pool()
    sys.exit(code)
