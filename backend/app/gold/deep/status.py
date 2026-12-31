"""What the deep gold model wants, why, and how it has done: the text of /deep in Telegram. No PyTorch here."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db import get_pool
from app.gold.deep import sources as sc

RULE = "deep"
MIN_TRADES = 30


def loudest(data, i: int, n: int = 3) -> dict[str, float]:
    """The news topics that are most out of the ordinary in the last day (in units of their usual swing)."""
    out = {}
    for k, g in enumerate(data.groups):
        if g in ("politics", "topics") and data.mask[i, k] > 0:
            a, b = data.groups[g]
            out |= {data.names[j][:-3]: round(float(data.X[i, j]), 1) for j in range(a, b) if data.names[j].endswith("_1d")}
    return dict(sorted(((k, v) for k, v in out.items() if abs(v) >= 1.5), key=lambda x: -abs(x[1]))[:n])


def move_text(x: dict) -> str:
    who, amount = sc.NAMES.get(x["country"], x["country"]), f" ({x['tonnes']:g} tonnes)" if x["tonnes"] else ""
    return f"Gold reserves in the news: {who} {'buys' if x['side'] > 0 else 'SELLS'}{amount}. \"{x['title'][:200]}\" {x['url']}"


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _parts(d: dict) -> str:
    big = sorted(((k, v) for k, v in d.items() if abs(v) >= 0.005), key=lambda x: -abs(x[1]))[:4]
    return ", ".join(f"{k} {v:+.2f}" for k, v in big) or "nothing in particular"


def report(now: datetime | None = None, tz: str = "Europe/Berlin") -> str:
    now, z = now or datetime.now(timezone.utc), ZoneInfo(tz)

    def at(t: datetime) -> str:
        return t.astimezone(z).strftime("%a %d %b %H:%M")

    with get_pool().connection() as conn:
        d = conn.execute("select * from gold_deep_log order by t desc limit 1").fetchone()
        models = {r["kind"]: r for r in conn.execute("select distinct on (kind) kind, created_at, metrics from gold_deep_model order by kind, id desc").fetchall()}
        rec = conn.execute("""select count(*) as n, avg(((up > 0.5) = (day > 0))::int) as hit from gold_deep_log where day is not null and extract(hour from t) = 12""").fetchone()
        trades = conn.execute("select agent, status, side, opened_at, entry, pnl from gold_trades where rule = %s order by id", (RULE,)).fetchall()
        news = conn.execute("""select title, url, coalesce(published, seen_at) as at from gold_news where kind = 'official' and seen_at > %s
                               order by side <> 0 desc, tonnes desc nulls last, seen_at desc limit 3""", (now - timedelta(days=7),)).fetchall()
    lines = ["Gold deep model (PAPER ONLY, no real money):"]
    if not d:
        lines.append("No decision yet. It starts deciding every hour once its container runs and its first training is done.")
    else:
        p = d["p"]
        want = "stay out" if abs(p) < 0.05 else f"{'LONG' if p > 0 else 'SHORT'} at {_pct(abs(p))} of full size"
        old = " (OLD: check the gold-deep container)" if now - d["t"] > timedelta(hours=80) or (now - d["t"] > timedelta(hours=3) and now.weekday() < 4) else ""
        lines.append(f"{at(d['t'])}{old}, gold {d['price']:.2f}: wants to {want}. Chance that gold is higher a day later: {_pct(d['up'])}.")
        lines.append(f"Why: the books' trend rule says {d['book']:+.2f} (trust {_pct(d['trust_book'])}), the network adds {d['net']:+.2f} (trust {_pct(d['trust_net'])}), "
                     f"mostly from {_parts(d['why'].get('inputs', {}))}. Its five networks differ by {d['doubt']:.2f}. It trades from 0.25 on.")
        if d["why"].get("news"):
            lines.append("Unusual in the news: " + ", ".join(f"{k.replace('_', ' ')} ({v:+.1f})" for k, v in d["why"]["news"].items()) + ".")
        if d["why"].get("missing"):
            lines.append("No data yet for: " + ", ".join(d["why"]["missing"]) + ".")
        if d["why"].get("paused"):
            lines.append("Paused: it lost six stops this month and opens nothing until the next.")
    for r in trades:
        if r["agent"] == "realistic" and r["status"] == "open":
            lines.append(f"Paper trade open: {'LONG' if r['side'] > 0 else 'SHORT'} 1 oz since {at(r['opened_at'])} at {r['entry']:.2f}.")
    done = {a: [float(r["pnl"]) for r in trades if r["agent"] == a and r["status"] == "closed"] for a in ("realistic", "lowcost")}
    n = len(done["realistic"])
    lines.append((f"Paper trades closed: {n}. On Gate {sum(done['realistic']):+.2f} USD, at a low-cost broker {sum(done['lowcost']):+.2f} USD, after costs."
                  if n else "No paper trade closed yet.") + (f" Fewer than {MIN_TRADES} are mostly luck." if n < MIN_TRADES else ""))
    if rec["n"]:
        lines.append(f"Next-day direction right on {_pct(float(rec['hit']))} of {rec['n']} days (50% is a coin).")
    learned = [f"{name} {at(models[k]['created_at'])}" for k, name in (("weekly", "full training"), ("daily", "daily lesson"), ("trade", "lesson from a trade")) if k in models]
    if learned:
        lines.append("Last learned: " + ", ".join(learned) + ".")
    if "study" in models and models["study"]["metrics"].get("summary"):
        lines.append("Test on unseen history: " + models["study"]["metrics"]["summary"])
    lines += reserves_lines(sc.load_series("RES_"))
    if news:
        lines.append("Official gold in the news this week:")
        lines += [f"  {at(x['at'])[4:10]} {x['title'][:140]} {x['url']}" for x in news]
    return "\n".join(lines)


def reserves_lines(res: dict) -> list[str]:
    if not res:
        return ["Country gold reserves: not loaded yet."]
    m = sc.movers(res)

    def names(rows, f):
        return ", ".join(f"{sc.NAMES.get(r[0], r[0])} {f(r[1])}" for r in rows) or "nobody"
    return [f"Gold held by states (IMF, up to {m['as_of']:%b %Y}, tonnes): " + names(m["holders"], lambda v: f"{v:,.0f}") + ".",
            "  Bought in their last 3 reported months: " + names(m["buyers_3m"], lambda v: f"{v:+,.0f}") + ". Sold: " + names(m["sellers_3m"], lambda v: f"{v:+,.0f}") + "."]
