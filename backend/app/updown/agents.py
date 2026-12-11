"""Three shadow agents: the same model, three views of how trading it would really go. No money moves.

                  how sure / edge / time left        filled                         what it answers
    optimistic    >= 85%, +2 pts, 30 s               at once, at the best ask        the ceiling: a bot placing it instantly
    realistic     >= 90%, +3 pts, 45 s (the alert)   20 s later, 1 cent worse        you, placing the ping by hand
    pessimistic   >= 93%, +5 pts, 60 s               60 s later, 2 cents worse       a slow fill on only the surest calls

Each agent checks its own rule on every tick of the live loop, so the optimistic one also trades signals that never
reach Telegram. A delayed order is filled at the price of the first tick after its delay (the price really moves while
you open the app); it is "missed" when the window ends first or the price has reached 0.99. Every fill is a flat stake
(AUTOTRADE_MAX_BET) with no daily stop, so the three records are comparable. Results come only from Polymarket's
official outcome, the same as the main shadow book (app/updown/autotrade.py).

Read the records side by side:
    optimistic wins but realistic loses   the edge is in speed: it vanishes in the seconds a person needs
    pessimistic wins, the others lose     only the very confident calls are worth taking
    all three lose                        the model has no edge after costs; do not trade it
The same three rules are also replayed on the newest windows every time the model is retrained (model.backtest), so
there are numbers to compare from day one, before the live records have grown.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.db import get_pool

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Profile:
    name: str
    min_prob: float    # the model must be at least this sure of the side
    min_edge: float    # ...and that must beat the cost of a share (fee included) by this much
    min_secs: int      # ...with at least this many seconds left in the window
    delay_s: int       # seconds from the signal to the fill
    slippage: float    # added to the share price at the fill
    about: str


PROFILES = (
    Profile("pessimistic", 0.93, 0.05, 60, 60, 0.02, "only >= 93% calls, filled 60 s late and 2c worse"),
    Profile("realistic", 0.90, 0.03, 45, 20, 0.01, "the alert rule, filled 20 s late and 1c worse (by hand)"),
    Profile("optimistic", 0.85, 0.02, 30, 0, 0.0, ">= 85% calls, filled instantly at the best ask"),
)
# A fourth agent with its own model (app/updown/edge.py): the market's price corrected by what the crowd may price
# slowly. No confidence threshold: it bets on either side, at any price, only where it disagrees with the price by >= 5
# points after the fee, filled one tick (10 s) later and 1 cent worse. Needs migration 22.
EDGE = Profile("edge", 0.0, 0.05, 30, 10, 0.01, "edge model, bets only where it disagrees with the price by 5+ pts, 10 s late, 1c worse; "
                                                 "trades only while its study beats the market")
ALL = PROFILES + (EDGE,)
BY_NAME = {p.name: p for p in ALL}
MAX_PRICE = 0.99  # at this price a win pays nothing


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def on_tick(s: Settings, *, slug: str, minutes: int, secs_left: float, p_up: float | None, up_cost: float | None,
            down_cost: float | None, now: float, model_version: str | None, seen: set | None = None,
            profiles: tuple[Profile, ...] = PROFILES) -> list[dict]:
    """New signals for each agent, then fills of orders whose delay has passed. Returns what happened (for logs/tests).
    `profiles` = which agents read this `p_up` (the edge agent is called separately with its own model's P(Up))."""
    from app.updown import model as md

    if not s.shadow_agents:
        return []
    events: list[dict] = []
    seen = set() if seen is None else seen
    cost = {"up": up_cost, "down": down_cost}
    with get_pool().connection() as conn:
        if p_up is not None:
            for pr in profiles:
                sig = md.signal(p_up, up_cost, down_cost, secs_left, s, prob=pr.min_prob, edge=pr.min_edge, min_secs=pr.min_secs)
                if not sig or (pr.name, slug, sig[0]) in seen:
                    continue
                seen.add((pr.name, slug, sig[0]))
                side, p_side, c = sig
                now_fill = pr.delay_s == 0
                price = round(c + pr.slippage, 5) if now_fill else None
                status = ("open" if price < MAX_PRICE else "missed") if now_fill else "pending"
                row = conn.execute(
                    """insert into agent_trades (agent, slug, minutes, side, p_model, signal_price, secs_left, model_version,
                                                 fill_due, fill_at, price, stake, status)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (agent, slug, side) do nothing returning id""",
                    (pr.name, slug, minutes, side, round(p_side, 4), round(c, 5), int(secs_left), model_version,
                     _utc(now + pr.delay_s), _utc(now) if now_fill else None, price if status == "open" else None,
                     s.autotrade_max_bet, status)).fetchone()
                if row:
                    events.append({"agent": pr.name, "side": side, "action": "signal" if status == "pending" else status, "price": price})
        due = conn.execute("""select id, agent, side from agent_trades where slug = %s and status = 'pending' and fill_due <= %s""",
                           (slug, _utc(now))).fetchall()
        for r in due:
            c = cost[r["side"]]
            price = None if c is None else round(c + BY_NAME[r["agent"]].slippage, 5)
            ok = price is not None and price < MAX_PRICE and secs_left > 0
            conn.execute("update agent_trades set status = %s, fill_at = %s, price = %s where id = %s",
                         ("open" if ok else "missed", _utc(now), price if ok else None, r["id"]))
            events.append({"agent": r["agent"], "side": r["side"], "action": "open" if ok else "missed", "price": price})
    return events


def settle(slug: str, outcome: str) -> list[dict]:
    """Score a resolved window. Orders still waiting for their fill when it ended were missed."""
    out = []
    with get_pool().connection() as conn:
        conn.execute("update agent_trades set status = 'missed', settled_at = now() where slug = %s and status = 'pending'", (slug,))
        for r in conn.execute("select id, agent, side, stake, price from agent_trades where slug = %s and status = 'open'", (slug,)).fetchall():
            won = r["side"] == outcome
            pnl = round(float(r["stake"]) * (1 / float(r["price"]) - 1), 2) if won else -float(r["stake"])
            conn.execute("update agent_trades set status = %s, pnl = %s, settled_at = now() where id = %s",
                         ("won" if won else "lost", pnl, r["id"]))
            out.append({"agent": r["agent"], "side": r["side"], "won": won, "pnl": pnl})
    return out


# ----------------------------------------------------------------------------------------------- the record
BUCKETS = {
    "price": ("price", ((0, 0.80, "under 0.80"), (0.80, 0.90, "0.80-0.90"), (0.90, 0.95, "0.90-0.95"), (0.95, 1, "0.95+"))),
    "sure": ("p_model", ((0, 0.90, "85-90%"), (0.90, 0.93, "90-93%"), (0.93, 0.96, "93-96%"), (0.96, 1.01, "96%+"))),
    "time": ("secs_left", ((0, 120, "under 2 min left"), (120, 300, "2-5 min left"), (300, 10_000, "5+ min left"))),
    "market": ("minutes", ((5, 6, "5m"), (15, 16, "15m"))),
}


def _stats(rows: list[dict]) -> dict:
    done = [r for r in rows if r["status"] in ("won", "lost")]
    won = sum(r["status"] == "won" for r in done)
    staked = sum(float(r["stake"]) for r in done)
    pnl = sum(float(r["pnl"]) for r in done)
    avg = sum(float(r["price"]) * float(r["stake"]) for r in done) / staked if staked else None
    return {"settled": len(done), "won": won, "win_rate": round(won / len(done), 4) if done else None,
            "avg_price": round(avg, 4) if avg is not None else None, "pnl": round(pnl, 2), "staked": round(staked, 2),
            "roi": round(pnl / staked, 4) if staked else None}


def report(days: float = 7) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with get_pool().connection() as conn:
        rows = conn.execute("""select agent, status, stake, price, pnl, p_model, secs_left, minutes, signal_price from agent_trades
                               where created_at >= %s""", (since,)).fetchall()
    out = {"days": days, "agents": {}}
    for pr in ALL:
        mine = [r for r in rows if r["agent"] == pr.name]
        a = _stats(mine) | {"signals": len(mine), "missed": sum(r["status"] == "missed" for r in mine),
                            "open": sum(r["status"] in ("open", "pending") for r in mine), "about": pr.about}
        filled = [r for r in mine if r["price"] is not None and r["status"] in ("won", "lost")]
        a["slip"] = (round(sum(float(r["price"]) - float(r["signal_price"]) for r in filled) / len(filled), 4) if filled else None)
        a["by"] = {}
        for key, (col, edges) in BUCKETS.items():
            a["by"][key] = {}
            for lo, hi, name in edges:
                part = [r for r in mine if r[col] is not None and lo <= float(r[col]) < hi]
                st = _stats(part)
                if st["settled"]:
                    a["by"][key][name] = st
        out["agents"][pr.name] = a
    return out


def report_text(r: dict, backtest: dict | None = None) -> str:
    """The three records side by side, with the best and worst kinds of signal for the realistic agent."""
    lines = [f"Shadow agents, last {r['days']:g} days (no real money; results are Polymarket's official ones):"]
    for name, a in r["agents"].items():
        if not a["signals"]:
            lines.append(f"- {name.upper()} ({a['about']}): no signals yet.")
            continue
        head = f"- {name.upper()} ({a['about']}): {a['signals']} signals"
        if a["settled"]:
            head += (f", won {a['won']} of {a['settled']} ({a['win_rate'] * 100:.0f}%), needs {a['avg_price'] * 100:.0f}% to break even, "
                     f"{a['pnl']:+.2f} USD ({a['roi'] * 100:+.1f}% of {a['staked']:.2f} staked)")
        if a["missed"]:
            head += f", {a['missed']} missed"
        if a["slip"] is not None and a["slip"] > 0.0005:
            head += f", price moved {a['slip'] * 100:+.1f}c by the fill"
        lines.append(head + (f", {a['open']} open." if a["open"] else "."))
    real = r["agents"].get("realistic", {})
    groups = [(k, n, st) for k, g in real.get("by", {}).items() for n, st in g.items() if st["settled"] >= 5]
    if groups:
        best = max(groups, key=lambda x: x[2]["roi"])
        worst = min(groups, key=lambda x: x[2]["roi"])
        lines.append(f"Realistic agent, best kind of signal: {best[1]} ({best[2]['roi'] * 100:+.1f}% on {best[2]['settled']} trades); "
                     f"worst: {worst[1]} ({worst[2]['roi'] * 100:+.1f}% on {worst[2]['settled']}).")
    if backtest:
        parts = []
        for name in BY_NAME:
            b = backtest.get(name)
            if b and b.get("bets"):
                parts.append(f"{name} {b['wins']}/{b['bets']} won, {b['pnl_per_dollar']:+.2f} per $1 bet each"
                             + (f" ({b['missed']} missed)" if b.get("missed") else ""))
            elif b is not None:
                parts.append(f"{name} no bets")
        if parts:
            lines.append("Replayed on the newest windows at the last training: " + "; ".join(parts) + ".")
    lines.append("A result counts only after about 20 settled trades per agent; fewer than that is mostly luck.")
    return "\n".join(lines)


def summary_line(r: dict) -> str:
    """One line for the morning message."""
    parts = []
    for name, a in r["agents"].items():
        parts.append(f"{name} {a['won']}/{a['settled']} {a['pnl']:+.2f}" if a["settled"] else f"{name} -")
    return f"Shadow agents ({r['days']:g} d, USD): " + ", ".join(parts) + ". /agents for details."
