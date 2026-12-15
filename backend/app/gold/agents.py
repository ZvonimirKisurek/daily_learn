"""Gold shadow agents: the same signals, four ways of getting filled. No money moves. Three on Gate, and since
2026-12-11 a fourth, "lowcost", that pays what a cheap broker charges instead of Gate's 0.05% fee.

                  filled                                  slippage (after a release)   fee per side
    pessimistic   60 s after the signal                   $0.30 ($1.20)                0.05% taker
    realistic     15 s after (you, placing the ping)      $0.10 ($0.60)                0.05% taker
    optimistic    at once, at the best bid / ask          none                         0.02% maker (a bot with limit orders)

Every agent trades every active rule (app/gold/research.py: the pre-registered settings, plus the walk-forward pick),
1 oz per trade, on the live Gate XAU_USDT quotes, so the records compare like for like. Read them side by side:

    optimistic wins, realistic loses     the edge is in fees and speed: only a bot with maker orders could keep it
    pessimistic wins                     the rule survives bad fills: the strongest evidence a shadow book can give
    all three lose                       the rule has no edge after costs; do not trade it

The Telegram pings follow the realistic agent (the one a person could copy). The same three fills are also replayed
on the history at every study (research.study -> "agents"), so there are numbers to compare from day one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.db import get_pool
from app.gold import rules as gr


@dataclass(frozen=True)
class Agent:
    name: str
    delay_s: int        # seconds from the signal to the fill
    slip: float         # USD per ounce worse on every market order
    news_slip: float    # ...in the first minutes after a macro release
    fee_rate: float     # per side, on notional
    about: str
    commission_oz: float = 0.0                         # per side, USD per ounce
    funding_8h: float = gr.VENUES["gate"].funding_8h   # perpetual funding when 00/08/16 UTC is crossed
    swap_day: float = 0.0                              # financing per 17:00 ET rollover
    spread_add: float = 0.0  # live, priced on Gate's ~1-cent spread: half a broker's spread added on each side
    broker: bool = False     # live: use the broker's own quotes (OANDA, optional) instead, when they are configured

    @property
    def venue(self) -> gr.Venue:
        return gr.Venue(self.name, self.fee_rate, self.commission_oz, self.slip, self.news_slip, self.funding_8h, 0.01, self.about,
                        swap_day=self.swap_day)

    def costs(self, entry: float, exit_: float, t0: int, t1: int) -> float:
        """Fees, commission and financing per ounce for a trade held from t0 to t1 (the same sum the replay charges)."""
        return (self.fee_rate * (entry + exit_) + 2 * self.commission_oz + self.funding_8h * entry * gr._funding_crossings(t0, t1)
                + self.swap_day * entry * gr.rollovers(t0, t1))

    @property
    def delay_bars(self) -> int:
        """The same delay in the minute-bar replay (a fill in the first minute after the signal = the next bar's open)."""
        return self.delay_s // 60


AGENTS = (
    Agent("pessimistic", 60, 0.30, 1.20, 0.0005, "60 s late, $0.30 worse, taker fee"),
    Agent("realistic", 15, 0.10, 0.60, 0.0005, "you placing the ping: 15 s late, $0.10 worse, taker fee"),
    Agent("optimistic", 0, 0.0, 0.0, 0.0002, "a bot: at once, no slippage, maker fee 0.02%"),
    # Not Gate: a low-cost broker (raw-spread CFD type): $0.035/oz commission per side, overnight swap ~7% a year. Live it
    # reads the broker's own quotes when an OANDA practice account is configured; otherwise Gate's quotes, whose spread is
    # ~1 cent, widened by half a $0.50 broker spread on each side. In the replay the history's bid / ask already has a
    # real ~$0.50 spread, so only the $0.10 slippage is added there (the same costs as the study's "cfd" venue).
    Agent("lowcost", 15, 0.10, 0.60, 0.0, "a low-cost broker, not Gate: 15 s late, broker spread + $0.10 worse, "
          "$0.035/oz commission, swap overnight", commission_oz=0.035, funding_8h=0.0, swap_day=0.0002, spread_add=0.25, broker=True),
)
BY_NAME = {a.name: a for a in AGENTS}
PINGS = "realistic"
MIN_TRADES = 30


def replay(b, events, active: list[dict], since: int = 0) -> dict:
    """The three agents on the history: per agent and rule, stats of the given settings on trades from `since` on."""
    out = {}
    for a in AGENTS:
        out[a.name] = {}
        for x in active:
            trades = gr.simulate(b, gr.signals(x["rule"], b, events, x["params"]), a.venue, delay=a.delay_bars)
            out[a.name][x["rule"]] = gr.stats([t for t in trades if t.entry_t >= since])
    return out


def report(days: float = 7) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with get_pool().connection() as conn:
        rows = conn.execute("""select agent, rule, status, pnl, fees, params->>'px' as px from gold_trades where signal_at >= %s""",
                            (since,)).fetchall()
    out = {"days": days, "agents": {}}
    for a in AGENTS:
        mine = [r for r in rows if r["agent"] == a.name]
        done = [r for r in mine if r["status"] == "closed"]
        by_rule = {}
        for r in done:
            x = by_rule.setdefault(r["rule"], {"n": 0, "won": 0, "pnl": 0.0})
            x["n"] += 1
            x["won"] += float(r["pnl"]) > 0
            x["pnl"] += float(r["pnl"])
        out["agents"][a.name] = {
            "about": a.about, "signals": len(mine), "closed": len(done), "won": sum(float(r["pnl"]) > 0 for r in done),
            "pnl": round(sum(float(r["pnl"]) for r in done), 2), "fees": round(sum(float(r["fees"] or 0) for r in done), 2),
            "open": sum(r["status"] in ("open", "pending") for r in mine), "missed": sum(r["status"] == "missed" for r in mine),
            "by_rule": {k: {**v, "pnl": round(v["pnl"], 2)} for k, v in sorted(by_rule.items())},
            "on_broker_quotes": sum(r.get("px") == "broker" for r in done) if a.broker else None,
        }
    return out


def latest_study() -> dict | None:
    with get_pool().connection() as conn:
        r = conn.execute("select created_at, report from gold_research order by id desc limit 1").fetchone()
    return {"at": r["created_at"], **r["report"]} if r else None


def report_text(r: dict, study: dict | None = None) -> str:
    lines = [f"Gold shadow agents, last {r['days']:g} days (PAPER: Gate XAU_USDT quotes, 1 oz per trade, no real money):"]
    for name, a in r["agents"].items():
        if not a["signals"]:
            lines.append(f"- {name.upper()} ({a['about']}): no signals yet.")
            continue
        head = (f"- {name.upper()} ({a['about']}): {a['closed']} closed, won {a['won']}, {a['pnl']:+.2f} USD after {a['fees']:.2f} fees"
                f" ({a['pnl'] + a['fees']:+.2f} before fees: the signal itself, on any venue)")
        if a["open"]:
            head += f", {a['open']} open"
        if a["missed"]:
            head += f", {a['missed']} missed"
        if a.get("on_broker_quotes"):
            head += f", {a['on_broker_quotes']} on the broker's real quotes"
        lines.append(head + ".")
        ranked = sorted(a["by_rule"].items(), key=lambda kv: kv[1]["pnl"], reverse=True)
        if ranked:
            lines.append("    " + "; ".join(f"{k} {v['pnl']:+.2f} on {v['n']}" for k, v in ranked))
    if study and study.get("agents"):
        lines.append(f"Replayed on {study.get('from', '?')} -> {study.get('to', '?')} history (out of sample, USD per oz per trade):")
        for name, by_rule in study["agents"].items():
            parts = [f"{k} {v['net_avg']:+.2f} ({v['n']})" for k, v in by_rule.items() if v.get("n")]
            lines.append(f"    {name}: " + ("; ".join(parts) if parts else "no trades"))
    if study and study.get("verdict"):
        lines.append("Study verdict: " + study["verdict"])
    lines.append(f"A record counts only after about {MIN_TRADES} closed trades per agent; fewer is mostly luck.")
    return "\n".join(lines)


def summary_line(r: dict) -> str:
    """One line for the morning message."""
    parts = [f"{n} {a['won']}/{a['closed']} {a['pnl']:+.2f} ({a['pnl'] + a['fees']:+.2f} before fees)" if a["closed"] else f"{n} -"
             for n, a in r["agents"].items()]
    return "Gold agents (7 d, USD, paper): " + ", ".join(parts) + ". /gold for details."
