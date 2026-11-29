"""Guest fees: the owner's cut of what other Telegram users win with the bot's signals.

Every winning guest bet (a bet they reported with "in") adds FEE_RATE (default 1%) of its PROFIT (payout minus stake)
to what they owe. Transfers cost more than a 1% cut of a small win, so nothing moves per bet: fees add up in the
guest_fees ledger and are settled in batches. Once a guest owes FEE_INVOICE_THRESHOLD (default $5), or once a week
when they owe at least FEE_WEEKLY_MIN, the bot sends them an invoice with the owner's receive-only USDT address on a
cheap network (FEE_CHAIN). The guest pays from their own wallet and replies /paid <tx hash>; the owner checks the
transfer and confirms it with /paid <id> <amount> (or waives fees with /waive <id>). Optionally (FEE_PAUSE_UNPAID)
a guest whose invoice is unpaid after FEE_GRACE_DAYS gets no signals until they pay.

The bot never holds guest money and never touches a private key: FEE_WALLET_ADDRESS is a receive-only address.

FEES_ENABLED=false (the default) keeps all of this invisible to guests: fees are still recorded, but as charged=false
("what you would have earned"), they are never billed, never invoiced and never pause anyone. Switching it on later
bills only wins from then on. On-chain payment matching is not built yet (verify_onchain is a stub): the owner confirms.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from app.config import Settings
from app.db import get_pool

log = logging.getLogger(__name__)
TOKEN = "USDT"
CHAINS = {  # network -> (address pattern, transaction explorer)
    "polygon": (r"0x[0-9a-fA-F]{40}", "https://polygonscan.com/tx/"),
    "bsc": (r"0x[0-9a-fA-F]{40}", "https://bscscan.com/tx/"),
    "tron": (r"T[1-9A-HJ-NP-Za-km-z]{33}", "https://tronscan.org/#/transaction/"),
}
TX = r"(?:0x)?[0-9a-fA-F]{64}"
EPS = 0.005


def money(x: float) -> str:
    """Dollars; fees of a small win are fractions of a cent, so those keep four decimals."""
    x = round(x, 4) or 0.0  # no "$-0.00"
    return f"${x:.4f}" if 0 < abs(x) < 0.01 else f"${x:.2f}"


# ----------------------------------------------------------------------------------------------- state
def _state(key: str):
    with get_pool().connection() as conn:
        r = conn.execute("select value from assistant_state where key = %s", (key,)).fetchone()
    return r["value"] if r else None


def _set(key: str, value) -> None:
    with get_pool().connection() as conn:
        if value is None:
            conn.execute("delete from assistant_state where key = %s", (key,))
        else:
            conn.execute("""insert into assistant_state (key, value) values (%s, %s)
                            on conflict (key) do update set value = excluded.value, updated_at = now()""", (key, Jsonb(value)))


# ----------------------------------------------------------------------------------------------- the ledger
def fee_for(s: Settings, stake: float, price: float) -> float:
    """The fee on one won bet: FEE_RATE of the profit."""
    return round(max(0.0, stake / price - stake) * s.fee_rate, 4)


def accrue(s: Settings, bets: list[dict], outcome: str) -> dict[str, float]:
    """Record the fee on each won guest bet (the owner's bets, chat_id NULL, pay nothing). Idempotent per bet.
    Returns the new fees per guest chat."""
    out: dict[str, float] = {}
    won = [b for b in bets if b["chat_id"] is not None and b["side"] == outcome]
    if not won or s.fee_rate <= 0:
        return out
    try:
        with get_pool().connection() as conn:
            for b in won:
                fee = fee_for(s, float(b["stake"]), float(b["price"]))
                if fee <= 0:
                    continue
                r = conn.execute("""insert into guest_fees (chat_id, kind, amount, charged, bet_id, note) values (%s, 'fee', %s, %s, %s, %s)
                                    on conflict (bet_id) where kind = 'fee' do nothing returning id""",
                                 (b["chat_id"], fee, s.fees_enabled, b["id"], f"{s.fee_rate * 100:g}% of a won bet")).fetchone()
                if r:
                    out[b["chat_id"]] = out.get(b["chat_id"], 0.0) + fee
    except psycopg.errors.UndefinedTable:  # migration 18 not applied yet: no fees
        return {}
    return out


def balance(chat: str) -> dict:
    """What one guest owes: charged fees minus payments and waivers (negative = credit). preview = fees accrued while
    fees were off (never billed)."""
    with get_pool().connection() as conn:
        r = conn.execute("""select coalesce(sum(amount) filter (where kind = 'fee' and charged), 0) as fees,
                                   coalesce(sum(amount) filter (where kind = 'fee' and not charged), 0) as preview,
                                   coalesce(sum(amount) filter (where kind = 'payment'), 0) as paid,
                                   coalesce(sum(amount) filter (where kind = 'waive'), 0) as waived,
                                   count(*) filter (where kind = 'fee') as wins
                            from guest_fees where chat_id = %s""", (str(chat),)).fetchone()
    b = {k: float(r[k]) for k in ("fees", "preview", "paid", "waived")}
    return b | {"owed": round(b["fees"] - b["paid"] - b["waived"], 4), "wins": r["wins"]}


def owed(chat: str) -> float:
    return balance(chat)["owed"]


def history(chat: str, limit: int = 5) -> list[dict]:
    with get_pool().connection() as conn:
        return conn.execute("select created_at, kind, amount, charged, tx_ref from guest_fees where chat_id = %s "
                            "order by created_at desc, id desc limit %s", (str(chat), limit)).fetchall()


def settle_payment(chat: str, amount: float, kind: str = "payment", tx_ref: str | None = None, note: str | None = None) -> float:
    """The owner confirms a payment (or waives fees). Returns what the guest still owes."""
    if amount <= 0:
        return owed(chat)
    with get_pool().connection() as conn:
        conn.execute("insert into guest_fees (chat_id, kind, amount, tx_ref, note) values (%s, %s, %s, %s, %s)",
                     (str(chat), kind, round(amount, 4), tx_ref, note))
    _set(f"fee_claim:{chat}", None)
    open_invoice(chat)  # clears the invoice once it is covered
    return owed(chat)


# ----------------------------------------------------------------------------------------------- invoices
def wallet_problem(s: Settings) -> str | None:
    """Why invoices cannot go out yet, or None. A wrong network loses the guest's money, so the address is checked."""
    chain = CHAINS.get(s.fee_chain.strip().lower())
    if chain is None:
        return f"FEE_CHAIN must be Polygon, BSC or TRON (it is {s.fee_chain!r})."
    if not s.fee_wallet_address:
        return "FEE_WALLET_ADDRESS is not set in .env."
    if not re.fullmatch(chain[0], s.fee_wallet_address.strip()):
        return f"FEE_WALLET_ADDRESS does not look like a {s.fee_chain} address."
    return None


def explorer(s: Settings, tx: str) -> str:
    chain = CHAINS.get(s.fee_chain.strip().lower())
    return (chain[1] if chain else "") + tx


def open_invoice(chat: str) -> dict | None:
    """The guest's unpaid invoice, if any. It is paid once payments and waivers since it reach its amount."""
    inv = _state(f"fee_invoice:{chat}")
    if not inv:
        return None
    with get_pool().connection() as conn:
        paid = float(conn.execute("""select coalesce(sum(amount), 0) as s from guest_fees where chat_id = %s
                                     and kind in ('payment', 'waive') and created_at >= %s::timestamptz""", (str(chat), inv["at"])).fetchone()["s"])
    if paid >= inv["amount"] - EPS or owed(chat) <= EPS:
        _set(f"fee_invoice:{chat}", None)
        return None
    return inv | {"paid": paid}


def overdue(s: Settings, chat: str, now: datetime | None = None) -> bool:
    inv = open_invoice(chat)
    now = now or datetime.now(timezone.utc)
    return bool(inv) and datetime.fromisoformat(inv["at"]) < now - timedelta(days=s.fee_grace_days)


def signals_paused(s: Settings, chat: str, now: datetime | None = None) -> bool:
    """True when this guest should get no signals: fees on, the pause switch on, and an overdue invoice."""
    if not (s.fees_enabled and s.fee_pause_unpaid):
        return False
    try:
        return overdue(s, chat, now)
    except psycopg.errors.UndefinedTable:
        return False


def pay_text(s: Settings, amount: float) -> str:
    return (f"Please send {amount:.2f} {TOKEN} on the {s.fee_chain} network to:\n{s.fee_wallet_address}\n\n"
            f"Only {TOKEN} on {s.fee_chain}: a different token or network loses the money. Then reply /paid <transaction hash> "
            "and the owner will confirm it.")


def invoice(s: Settings, chat: str, now: datetime | None = None) -> str | None:
    """Open an invoice for everything the guest owes now and return the message, or None if nothing is due."""
    amount = round(owed(chat), 2)
    if amount < 0.01:
        return None
    now = now or datetime.now(timezone.utc)
    _set(f"fee_invoice:{chat}", {"amount": amount, "at": now.isoformat(), "reminded": False})
    due = (now + timedelta(days=s.fee_grace_days)).date().isoformat()
    return (f"Fee invoice: you owe {money(amount)} ({s.fee_rate * 100:g}% of the profit on your winning bets). Due by {due}.\n\n"
            + pay_text(s, amount))


def maybe_invoice(s: Settings, bot, ts: float) -> int:
    """Called every tick; runs once a day at the morning hour. Invoices guests over the threshold (any day) or over the
    weekly minimum (on the invoice weekday), and reminds once when an invoice becomes overdue. Returns messages sent."""
    if not s.fees_enabled or bot is None:
        return 0
    now = datetime.fromtimestamp(ts, timezone.utc)
    local = now.astimezone(ZoneInfo(s.bitcoin_bet_timezone))
    if local.hour < s.updown_daily_hour or _state("fee_invoice_day") == local.date().isoformat():
        return 0
    _set("fee_invoice_day", local.date().isoformat())
    problem = wallet_problem(s)
    if problem:
        bot.notify(f"Fee invoices were not sent: {problem}")
        return 0
    from app import assistant

    sent, n, total = 0, 0, 0.0
    for u in assistant.users():
        chat = u["chat_id"]
        if u["status"] != "active" or chat == str(s.telegram_chat_id):
            continue
        try:
            inv = open_invoice(chat)
            if inv:
                if not inv.get("reminded") and overdue(s, chat, now):
                    _set(f"fee_invoice:{chat}", inv | {"reminded": True})
                    left = inv["amount"] - inv["paid"]
                    bot.send(chat, f"Reminder: your fee invoice of {money(left)} is overdue."
                             + (" Signals are paused until it is paid." if s.fee_pause_unpaid else "") + "\n\n" + pay_text(s, left))
                    n += 1
                continue
            o = owed(chat)
            if o >= s.fee_invoice_threshold or (local.weekday() == s.fee_invoice_weekday and o >= s.fee_weekly_min):
                text = invoice(s, chat, now)
                if text:
                    bot.send(chat, text)
                    n += 1
                    sent += 1
                    total += o
        except Exception:  # noqa: BLE001 - one guest who blocked the bot must not stop the others
            log.warning("could not invoice chat %s", chat, exc_info=True)
    if sent:
        bot.notify(f"Sent {sent} fee invoice(s), {money(total)} in total. /fees shows who owes what.")
    return n


def verify_onchain(s: Settings, tx_ref: str) -> dict | None:
    """Placeholder for automatic matching: look the transaction up on FEE_CHAIN and return {"amount", "to", "from"} for a
    USDT transfer to FEE_WALLET_ADDRESS. Not built yet; the owner confirms payments by hand with /paid."""
    return None


# ----------------------------------------------------------------------------------------------- Telegram texts
def guest_text(s: Settings, chat: str) -> str:
    if not s.fees_enabled:
        return "No fees are charged right now."
    b = balance(chat)
    lines = [f"Fee: {s.fee_rate * 100:g}% of the profit on each winning bet you take from my signals.",
             f"You owe {money(b['owed'])}." if b["owed"] > EPS else
             (f"You have a credit of {money(-b['owed'])}." if b["owed"] < -EPS else "You owe nothing.")]
    inv = open_invoice(chat)
    if inv:
        lines.append(f"Open invoice: {money(inv['amount'] - inv['paid'])}, sent {inv['at'][:10]}. Send /pay for the payment details.")
    else:
        lines.append(f"I send an invoice once you owe {money(s.fee_invoice_threshold)}, or weekly from {money(s.fee_weekly_min)}.")
    if signals_paused(s, chat):
        lines.append("Signals are PAUSED until the overdue invoice is paid.")
    rows = [r for r in history(chat) if r["kind"] != "fee" or r["charged"]]
    if rows:
        lines.append("Recent:")
        lines += [f"- {r['created_at']:%Y-%m-%d} {r['kind']}: {money(float(r['amount']))}" for r in rows]
    return "\n".join(lines)


def guest_pay(s: Settings, chat: str) -> str:
    if not s.fees_enabled:
        return "No fees are charged right now."
    o = owed(chat)
    if o < 0.01:
        return "You owe nothing right now."
    if wallet_problem(s):
        return f"You owe {money(o)}. The owner has not set up payments yet; I will send the details when they have."
    inv = open_invoice(chat)
    return pay_text(s, inv["amount"] - inv["paid"] if inv else o)


def guest_paid(s: Settings, chat: str, tx: str, bot=None) -> str:
    """The guest says they paid: keep the hash and ask the owner to check it. Nothing is cleared until the owner confirms."""
    if not s.fees_enabled:
        return "No fees are charged right now."
    if not re.fullmatch(TX, tx):
        return "That does not look like a transaction hash. Copy it from your wallet (a long string of letters and digits)."
    o = owed(chat)
    _set(f"fee_claim:{chat}", {"tx": tx, "at": datetime.now(timezone.utc).isoformat(), "owed": o})
    if bot:
        bot.notify(f"Guest {chat} says they paid their fees ({money(o)} owed): {explorer(s, tx)}\n"
                   f"Check it, then confirm with /paid {chat} {o:.2f}")
    return "Thanks! I asked the owner to check the transfer. You will get a message when it is confirmed."


def owner_text(s: Settings) -> str:
    from app import assistant

    try:
        rows = [u for u in assistant.users() if u["chat_id"] != str(s.telegram_chat_id)]
        per = [(u, balance(u["chat_id"])) for u in rows]
    except psycopg.errors.UndefinedTable:
        return "Fees need migration 20261129000018_guest_fees.sql."
    lines = [f"Guest fees are {'ON' if s.fees_enabled else 'OFF (FEES_ENABLED=false): tracking only, guests see nothing'}; "
             f"{s.fee_rate * 100:g}% of each winning guest bet's profit."]
    owed_total = sum(b["owed"] for _, b in per)
    lines.append(f"Owed to you: {money(owed_total)}. Paid so far: {money(sum(b['paid'] for _, b in per))}.")
    preview = sum(b["preview"] for _, b in per)
    if preview:
        lines.append(f"While fees were off, guests would have owed {money(preview)} (never billed).")
    for u, b in per:
        if b["fees"] or b["preview"] or b["paid"]:
            inv = open_invoice(u["chat_id"])
            claim = _state(f"fee_claim:{u['chat_id']}")
            lines.append(f"- {u['name'] or '?'} (id {u['chat_id']}): owes {money(b['owed'])}"
                         + (f", invoice {inv['at'][:10]}" + (" OVERDUE" if overdue(s, u["chat_id"]) else "") if inv else "")
                         + (f", says paid: {explorer(s, claim['tx'])}" if claim else ""))
    if s.fees_enabled:
        problem = wallet_problem(s)
        lines.append(f"Payments go to {s.fee_wallet_address} ({TOKEN} on {s.fee_chain})." if not problem else f"Not ready: {problem}")
    lines.append("/paid ID [amount] confirms a payment (default: all they owe), /waive ID [amount] clears fees.")
    return "\n".join(lines)


def owner_settle(s: Settings, kind: str, chat: str, amount: str | None, bot=None) -> str:
    try:
        o = owed(chat)
    except psycopg.errors.UndefinedTable:
        return "Fees need migration 20261129000018_guest_fees.sql."
    amt = float(amount.replace(",", ".")) if amount else o
    if amt < 0.0001:
        return f"Guest {chat} owes nothing."
    claim = _state(f"fee_claim:{chat}")
    left = settle_payment(chat, amt, "payment" if kind == "paid" else "waive",
                          tx_ref=claim["tx"] if claim and kind == "paid" else None, note="confirmed by the owner in Telegram")
    if bot:
        note = (f"The owner confirmed your payment of {money(amt)}. Thank you!" if kind == "paid"
                else f"The owner waived {money(amt)} of your fees.")
        try:
            bot.send(chat, note + (f" You still owe {money(left)}." if left > EPS else ""))
        except Exception:  # noqa: BLE001
            log.warning("could not tell %s", chat, exc_info=True)
    return f"{'Payment' if kind == 'paid' else 'Waiver'} of {money(amt)} recorded for {chat}. They now owe {money(left)}."
