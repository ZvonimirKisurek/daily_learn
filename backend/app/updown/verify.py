"""Is a shadow trade's result real? Cross-checks for every 5m/15m window that resolves.

Who decides a window: Polymarket. Its Up/Down markets resolve on Chainlink's BTC/USD data stream: Up when the reading
at the end is >= the reading at the start ("price to beat"), ties go to Up. Once resolved, the market's outcome prices
become 1/0, and that OFFICIAL result is what pays, so shadow trades are always settled by it (app/updown/live.py).

What this module adds is a second and third opinion, recorded per window in updown_settlement_checks:
    meta      Polymarket's own published numbers (eventMetadata finalPrice vs priceToBeat): must agree with the result
    feed      the Chainlink stream our live loop recorded itself, 60-second average before the start and before the end
              (the same reading that matched Polymarket's price to beat within ~$1 when measured)
    coinbase  Coinbase BTC-USD minute closes exactly at the start and end: an independent exchange. It differs from
              Chainlink by tens of dollars, so it can disagree on close calls; that is reported, not "corrected".
A disagreement is logged (and sent to the owner when the loop has a Telegram bot), never silently ignored.
`audit()` re-asks Polymarket for every settled shadow trade and prints the honest numbers (break-even win rate too).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.db import get_pool

log = logging.getLogger(__name__)
CLOSE_CALL_USD = 25.0  # Chainlink vs exchanges differ by about this much: a smaller move is a coin flip between sources


def verdict(start: float | None, end: float | None) -> str | None:
    """Polymarket's rule: Up when end >= start (a tie is Up)."""
    if start is None or end is None:
        return None
    return "up" if end >= start else "down"


def check(official: str, *, price_to_beat: float | None, final_price: float | None, feed_start: float | None = None,
          feed_end: float | None = None, coinbase_start: float | None = None, coinbase_end: float | None = None) -> dict:
    """Compare the official result with every independent reading that is available."""
    c = {"official": official, "price_to_beat": price_to_beat, "final_price": final_price,
         "meta_outcome": verdict(price_to_beat, final_price),
         "feed_start": feed_start, "feed_end": feed_end, "feed_outcome": verdict(feed_start, feed_end),
         "coinbase_start": coinbase_start, "coinbase_end": coinbase_end, "coinbase_outcome": verdict(coinbase_start, coinbase_end)}
    notes = []
    for src in ("meta", "feed", "coinbase"):
        v = c[f"{src}_outcome"]
        if v is not None and v != official:
            notes.append(f"{src} says {v.upper()}")
    move = final_price - price_to_beat if price_to_beat is not None and final_price is not None else None
    if move is not None and abs(move) < CLOSE_CALL_USD:
        notes.append(f"close call: Chainlink moved {move:+.2f} USD")
    c["mismatch"] = any(c[f"{s}_outcome"] not in (None, official) for s in ("meta", "feed", "coinbase"))
    c["note"] = "; ".join(notes) or None
    return c


def record(slug: str, c: dict) -> None:
    """Upsert a window's check; readings that were missing before (a late Coinbase candle) are filled in later."""
    with get_pool().connection() as conn:
        conn.execute(
            """insert into updown_settlement_checks (slug, official, price_to_beat, final_price, meta_outcome, feed_start, feed_end,
                   feed_outcome, coinbase_start, coinbase_end, coinbase_outcome, mismatch, note)
               values (%(slug)s, %(official)s, %(price_to_beat)s, %(final_price)s, %(meta_outcome)s, %(feed_start)s, %(feed_end)s,
                   %(feed_outcome)s, %(coinbase_start)s, %(coinbase_end)s, %(coinbase_outcome)s, %(mismatch)s, %(note)s)
               on conflict (slug) do update set checked_at = now(), official = excluded.official,
                   price_to_beat = coalesce(excluded.price_to_beat, updown_settlement_checks.price_to_beat),
                   final_price = coalesce(excluded.final_price, updown_settlement_checks.final_price),
                   meta_outcome = coalesce(excluded.meta_outcome, updown_settlement_checks.meta_outcome),
                   feed_start = coalesce(excluded.feed_start, updown_settlement_checks.feed_start),
                   feed_end = coalesce(excluded.feed_end, updown_settlement_checks.feed_end),
                   feed_outcome = coalesce(excluded.feed_outcome, updown_settlement_checks.feed_outcome),
                   coinbase_start = coalesce(excluded.coinbase_start, updown_settlement_checks.coinbase_start),
                   coinbase_end = coalesce(excluded.coinbase_end, updown_settlement_checks.coinbase_end),
                   coinbase_outcome = coalesce(excluded.coinbase_outcome, updown_settlement_checks.coinbase_outcome),
                   mismatch = excluded.mismatch, note = excluded.note""",
            c | {"slug": slug})
    if c["mismatch"]:
        log.warning("settlement mismatch %s: official %s, %s", slug, c["official"].upper(), c["note"])


def text(slug_label: str, c: dict) -> str:
    """One line for Telegram: the numbers behind a result, so it can be compared with what another venue showed."""
    parts = []
    if c["price_to_beat"] is not None and c["final_price"] is not None:
        parts.append(f"Chainlink (official) ${c['price_to_beat']:,.2f} -> ${c['final_price']:,.2f}")
    if c["coinbase_start"] is not None and c["coinbase_end"] is not None:
        parts.append(f"Coinbase ${c['coinbase_start']:,.2f} -> ${c['coinbase_end']:,.2f}")
    head = f"{slug_label}: {c['official'].upper()} (Polymarket official result)"
    tail = f" CHECK: {c['note']}." if c["mismatch"] else (f" {c['note']}." if c["note"] else "")
    return head + (". " + ", ".join(parts) + "." if parts else ".") + tail


# ----------------------------------------------------------------------------------------------- audit
def audit(http, days: float = 7, *, series=None) -> dict:
    """Re-ask Polymarket for every settled shadow trade of the last `days` and compare with what was booked.

    Returns the corrected record and every disagreement. Nothing is changed in the database except the check rows."""
    from app import polymarket as pm
    from app.bitcoin import candles as cdl
    from app.updown.live import coinbase_at

    since = datetime.now(timezone.utc) - timedelta(days=days)
    with get_pool().connection() as conn:
        trades = conn.execute(
            """select t.id, t.slug, t.side, t.stake, t.price, t.status, t.pnl, w.start_at, w.end_at
               from auto_trades t join updown_windows w using (slug)
               where t.mode = 'shadow' and t.status <> 'open' and t.created_at >= %s order by w.start_at""", (since,)).fetchall()
    if not trades:
        return {"trades": 0, "rows": [], "disagreements": []}
    if series is None:
        lo, hi = min(t["start_at"] for t in trades), max(t["end_at"] for t in trades)
        cdl.sync(http, int(lo.timestamp()) - 120, int(hi.timestamp()) + 120)
        series = cdl.load(lo - timedelta(minutes=2), hi + timedelta(minutes=2))
    events = {e["slug"]: e for e in pm.get_events(http, sorted({t["slug"] for t in trades}))}
    rows, bad = [], []
    for t in trades:
        ev = events.get(t["slug"])
        u = pm.parse_updown(ev) if ev else None
        official = u.outcome if u else None
        row = {"id": t["id"], "slug": t["slug"], "side": t["side"], "price": float(t["price"]), "stake": float(t["stake"]),
               "booked": t["status"], "official": official}
        if official:
            c = check(official, price_to_beat=u.price_to_beat, final_price=u.final_price,
                      coinbase_start=coinbase_at(series, t["start_at"].timestamp()), coinbase_end=coinbase_at(series, t["end_at"].timestamp()))
            record(t["slug"], c)
            row |= {"check": c, "should_be": "won" if t["side"] == official else "lost"}
            if row["should_be"] != t["status"] or c["mismatch"]:
                bad.append(row)
        else:
            bad.append(row | {"should_be": None})
        rows.append(row)
    scored = [r for r in rows if r.get("should_be")]
    won = sum(r["should_be"] == "won" for r in scored)
    pnl = sum(r["stake"] * (1 / r["price"] - 1) if r["should_be"] == "won" else -r["stake"] for r in scored)
    staked = sum(r["stake"] for r in scored)
    avg_price = sum(r["price"] * r["stake"] for r in scored) / staked if staked else None
    return {"trades": len(rows), "settled": len(scored), "won": won, "win_rate": won / len(scored) if scored else None,
            "avg_price": avg_price, "break_even_win_rate": avg_price, "pnl": round(pnl, 2), "staked": round(staked, 2),
            "rows": rows, "disagreements": bad}


def audit_text(r: dict) -> str:
    if not r["trades"]:
        return "No settled shadow trades in that period."
    lines = [f"Shadow trades re-checked against Polymarket's official results: {r['trades']} trades, {r['settled']} with an official result.",
             f"Won {r['won']} of {r['settled']} ({r['win_rate'] * 100:.1f}%). Average price paid {r['avg_price']:.3f} per $1 share, "
             f"so the break-even win rate is {r['break_even_win_rate'] * 100:.1f}%. P&L {r['pnl']:+.2f} USD on {r['staked']:.2f} staked.",
             "A win at price p pays only (1/p - 1) of the stake; one loss wipes out about p/(1-p) wins."]
    if not r["disagreements"]:
        lines.append("Every booked result matches the official result, and no independent reading disagreed.")
    for d in r["disagreements"]:
        c = d.get("check") or {}
        if d["official"] is None:
            lines.append(f"  {d['slug']}: Polymarket has no final result yet (booked {d['booked']}).")
        else:
            lines.append(f"  {d['slug']} {d['side'].upper()} @ {d['price']:.3f}: booked {d['booked']}, official says {d['should_be']}"
                         + (f"; {c['note']}" if c.get("note") else ""))
    return "\n".join(lines)
