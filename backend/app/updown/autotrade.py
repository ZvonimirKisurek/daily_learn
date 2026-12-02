"""Auto-trading, SHADOW mode: the bot decides and records trades on its own, exactly as it would place them, but no money
moves. A week of this answers "would letting it trade alone have made or lost money?" before any real key is involved.

The limits are the ones a live mode would use:
    AUTOTRADE_MAX_BET          no single trade above this (USD)
    AUTOTRADE_MAX_DAILY_LOSS   once settled losses today reach this, no more trades until tomorrow (UTC)
    /stop and /go in Telegram  the off switch, checked before every trade
Every signal is traded in shadow, proven or not, each row flagged, so the record also shows how PAPER signals would
have done. Live trading (a real wallet) is deliberately not built yet.
"""
from __future__ import annotations

import logging

from app.config import Settings
from app.db import get_pool

log = logging.getLogger(__name__)


def stopped() -> bool:
    from app.assistant import get_state
    return bool(get_state("autotrade_stopped"))


def lost_today() -> float:
    with get_pool().connection() as conn:
        r = conn.execute("""select coalesce(-sum(pnl), 0) as lost from auto_trades
                            where mode = 'shadow' and pnl < 0 and settled_at >= date_trunc('day', now() at time zone 'utc') at time zone 'utc'""").fetchone()
    return float(r["lost"])


def on_signal(s: Settings, *, signal_id: int, slug: str, side: str, price: float, stake: float, proven: bool) -> dict:
    """Decide and record the shadow trade for one signal. Returns what happened, for the ping text."""
    if s.autotrade_mode != "shadow":
        return {"action": "off"}
    if stopped():
        return {"action": "skipped", "reason": "auto-trading is stopped (/go to restart)"}
    lost = lost_today()
    if lost >= s.autotrade_max_daily_loss:
        return {"action": "skipped", "reason": f"daily loss limit reached (${lost:.2f} of ${s.autotrade_max_daily_loss:.2f})"}
    amount = round(min(stake if stake > 0 else s.updown_min_bet, s.autotrade_max_bet, s.autotrade_max_daily_loss - lost), 2)
    if amount <= 0:
        return {"action": "skipped", "reason": "no stake left under the limits"}
    with get_pool().connection() as conn:
        row = conn.execute("""insert into auto_trades (mode, signal_id, slug, side, stake, price, proven)
                              values ('shadow', %s, %s, %s, %s, %s, %s) on conflict (slug, side, mode) do nothing returning id""",
                           (signal_id, slug, side, amount, round(price, 5), proven)).fetchone()
    return {"action": "traded", "stake": amount, "id": row["id"]} if row else {"action": "duplicate"}


def settle(slug: str, outcome: str) -> list[dict]:
    """Score the shadow trades of a window that just resolved."""
    with get_pool().connection() as conn:
        rows = conn.execute("select id, side, stake, price from auto_trades where slug = %s and status = 'open'", (slug,)).fetchall()
        out = []
        for r in rows:
            won = r["side"] == outcome
            pnl = round(float(r["stake"]) * (1 / float(r["price"]) - 1), 2) if won else -float(r["stake"])
            conn.execute("update auto_trades set status = %s, pnl = %s, settled_at = now() where id = %s", ("won" if won else "lost", pnl, r["id"]))
            out.append({"id": r["id"], "side": r["side"], "won": won, "pnl": pnl})
    return out


def summary(days: int = 7) -> dict:
    with get_pool().connection() as conn:
        r = conn.execute(
            """select count(*) filter (where status <> 'open') as settled, count(*) filter (where status = 'won') as won,
                      count(*) filter (where status = 'open') as open, coalesce(sum(pnl), 0) as pnl, coalesce(sum(stake) filter (where status <> 'open'), 0) as staked,
                      count(*) filter (where proven and status <> 'open') as proven_settled, coalesce(sum(pnl) filter (where proven), 0) as proven_pnl,
                      coalesce(sum(price * stake) filter (where status <> 'open') / nullif(sum(stake) filter (where status <> 'open'), 0), 0) as avg_price
               from auto_trades where mode = 'shadow' and created_at > now() - make_interval(days => %s)""", (days,)).fetchone()
    return {k: (float(v) if k in ("pnl", "staked", "proven_pnl", "avg_price") else int(v)) for k, v in r.items()} | {"days": days}


def summary_text(s: Settings, days: int = 7) -> str:
    m = summary(days)
    state = "OFF" if s.autotrade_mode != "shadow" else "STOPPED" if stopped() else "on"
    if not m["settled"] and not m["open"]:
        return f"Shadow auto-trading ({state}): no trades in the last {days} days yet."
    roi = f", {m['pnl'] / m['staked'] * 100:+.0f}% on ${m['staked']:.2f} staked" if m["staked"] else ""
    return (f"Shadow auto-trading ({state}), last {days} days: {m['won']} won of {m['settled']} settled, "
            f"{'+' if m['pnl'] >= 0 else '-'}${abs(m['pnl']):.2f}{roi}; {m['open']} open. "
            + (f"Average price {m['avg_price']:.2f}, so it needs {m['avg_price'] * 100:.0f}% wins just to break even. " if m["avg_price"] else "")
            + f"Of these, {m['proven_settled']} were made while the model was proven ({m['proven_pnl']:+.2f}). No real money moved.")
