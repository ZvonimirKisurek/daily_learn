"""The Telegram assistant: your phone's side of the betting system.

It pings you (5m/15m signals, the morning plan), and you answer in plain messages:
    12.40          your balance now: the ledger updates and it tells you how much to set aside (the vault rule)
    in / in 2.50   you placed the bet it just suggested (with its stake, or this amount)
    skip           you did not
    /status /daily /bets /pause /resume /reset 20 /help
Anything else goes to Claude (your subscription), which answers from the same numbers and cannot place bets.
When a window you bet on resolves, it tells you whether you won and asks for your new balance.

Several people can use it. TELEGRAM_CHAT_ID is the owner: always in, and the only one who can approve others, see the
shadow trades and switch auto-trading. Anyone else who opens the bot (Telegram sends /start) waits until the owner sends
/approve <id>; with TELEGRAM_INVITE_CODE set, the link t.me/<bot>?start=<code> lets them straight in. Every user gets the
same signals with stakes from their OWN bankroll, their own vault rule, bets and pause switch. Free questions to Claude
use the owner's subscription, so guests get them only with TELEGRAM_GUEST_CLAUDE=true. Strangers who did not send
/start, and blocked users, get no answer at all. Until TELEGRAM_CHAT_ID is set the bot only tells people their chat id.
The bot token lives only in .env (from @BotFather), never in the code or the chat.
"""
from __future__ import annotations

import hmac
import logging
import re
import threading
from datetime import datetime, timezone

import httpx
import psycopg
from psycopg.types.json import Jsonb

from app import fees
from app.bitcoin import bankroll
from app.config import Settings
from app.db import get_pool

log = logging.getLogger(__name__)
API = "https://api.telegram.org"
NUM = r"\$?\s*(\d+(?:[.,]\d{1,2})?)\s*\$?"
HELP = """I watch Polymarket's BTC 5-minute and 15-minute Up/Down markets and the daily 'Bitcoin above' market, and ping you when the numbers say bet.

Reply with:
- your balance, e.g. 12.40: I update your bankroll and tell you how much to set aside
- in (or in 2.50): you placed the bet I just suggested
- skip: you did not
- /status: bankroll, model, last signals
- /daily: today's daily plan now
- /bets: your open bets
- /pause, /resume: stop or restart pings
- /shadow: how the bot's own (shadow) trades did; /stop and /go switch auto-trading off and on
- /agents: the three shadow agents (pessimistic, realistic, optimistic) side by side
- /gold: the three gold shadow agents (paper day trades on Gate XAU_USDT) and the latest gold study
- /deep: the deep learning gold model (paper): what it wants now and why, its record, and who is buying or selling gold reserves
- /mute, /unmute: stop or restart the BTC signal pings and shadow-trade results (the 9:00 report still comes); /mute gold, /unmute gold for the gold pings
- /reset 20: start the bankroll fresh after a deposit or withdrawal
- /users, /approve ID, /block ID: who else may use me
- /fees: what guests owe you; /paid ID [amount] confirms a payment, /waive ID [amount] clears fees
Anything else: ask me in plain words.

PAPER signals come from a model that has not proven itself yet: practice only, no real money."""
OWNER_ONLY = {"/shadow", "shadow", "/agents", "agents", "/gold", "gold", "/deep", "deep", "/mute", "/unmute", "/mute gold", "/unmute gold", "/stop", "stop trading", "/go", "go", "/users", "users"}
GUEST_FEES = "- /fees, /pay, /paid <tx hash>: your fee ({rate:g}% of the profit on each winning bet) and how to pay it"
DISCLAIMER = ("This is an experimental model, not financial advice. You place every bet yourself, with your own money: only bet "
              "what you can afford to lose. Polymarket is not allowed in every country; check yours.")


def help_text(s: Settings, guest: bool) -> str:
    if not guest:
        return HELP
    lines = [ln for ln in HELP.splitlines() if not ln.startswith(("- /shadow", "- /agents", "- /gold", "- /deep", "- /mute", "- /users", "- /fees"))]
    if s.fees_enabled:
        at = next(i for i, ln in enumerate(lines) if ln.startswith("- /reset"))
        lines.insert(at + 1, GUEST_FEES.format(rate=s.fee_rate * 100))
    if not s.telegram_guest_claude:
        lines = [ln for ln in lines if not ln.startswith("Anything else")]
    return "\n".join(lines) + "\n\n" + DISCLAIMER


def _key(base: str, chat: str | None) -> str:
    """assistant_state key of one user: the owner keeps the plain keys, a guest gets "<base>:<chat id>"."""
    return base if chat is None else f"{base}:{chat}"


# ----------------------------------------------------------------------------------------------- users
def user(chat: str) -> dict | None:
    with get_pool().connection() as conn:
        return conn.execute("select * from bot_users where chat_id = %s", (str(chat),)).fetchone()


def users() -> list[dict]:
    try:
        with get_pool().connection() as conn:
            return conn.execute("select * from bot_users order by requested_at").fetchall()
    except psycopg.errors.UndefinedTable:  # migration 17 not applied yet: owner only
        return []


def set_user(chat: str, status: str, name: str | None = None, username: str | None = None) -> None:
    with get_pool().connection() as conn:
        conn.execute("""insert into bot_users (chat_id, name, username, status, decided_at) values (%s, coalesce(%s, ''), %s, %s,
                               case when %s::text = 'pending' then null else now() end)
                        on conflict (chat_id) do update set status = excluded.status, decided_at = excluded.decided_at,
                               name = coalesce(nullif(%s::text, ''), bot_users.name), username = coalesce(%s, bot_users.username)""",
                     (str(chat), name, username, status, status, name, username))


def recipients(s: Settings, signals: bool = False) -> list[tuple[str, str | None]]:
    """Who gets pings right now: (Telegram chat, ledger key) for the owner and every approved user who has not paused.
    The owner's ledger key is None (the ledger the website shares); a guest's is their chat id. signals=True: a BTC
    signal ping or its follow-up, which the owner can mute with /mute while still getting the morning report."""
    owner_off = get_state("paused") or (signals and get_state("btc_muted"))
    out = [] if not s.telegram_chat_id or owner_off else [(str(s.telegram_chat_id), None)]
    for u in users():
        if (u["status"] == "active" and u["chat_id"] != str(s.telegram_chat_id) and not get_state(_key("paused", u["chat_id"]))
                and not fees.signals_paused(s, u["chat_id"])):
            out.append((u["chat_id"], u["chat_id"]))
    return out


# ----------------------------------------------------------------------------------------------- state
def get_state(key: str):
    with get_pool().connection() as conn:
        r = conn.execute("select value from assistant_state where key = %s", (key,)).fetchone()
    return r["value"] if r else None


def set_state(key: str, value) -> None:
    with get_pool().connection() as conn:
        if value is None:
            conn.execute("delete from assistant_state where key = %s", (key,))
        else:
            conn.execute("""insert into assistant_state (key, value) values (%s, %s)
                            on conflict (key) do update set value = excluded.value, updated_at = now()""", (key, Jsonb(value)))


# ----------------------------------------------------------------------------------------------- Telegram
class Bot:
    def __init__(self, s: Settings, http: httpx.Client | None = None) -> None:
        self.s = s
        self.base = f"{API}/bot{s.telegram_bot_token}"
        self.http = http or httpx.Client(timeout=40)

    def send(self, chat_id: str | int, text: str) -> None:
        r = self.http.post(f"{self.base}/sendMessage", json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True})
        r.raise_for_status()

    def notify(self, text: str, chat: str | None = None) -> None:
        """A message to one user (default: the owner)."""
        to = chat or self.s.telegram_chat_id
        if to:
            self.send(to, text)

    def _each(self, make, signals: bool = False) -> int:
        """Send make(chat, ledger) to every current recipient; one user who blocked the bot must not stop the others."""
        n = 0
        for chat, ledger in recipients(self.s, signals):
            try:
                text = make(chat, ledger)
                if text:
                    self.send(chat, text)
                    n += 1
            except Exception:  # noqa: BLE001
                log.warning("could not message chat %s", chat, exc_info=True)
        return n

    def broadcast(self, make) -> int:
        """make(ledger) -> text, per user (the morning plan with their own bankroll)."""
        return self._each(lambda chat, ledger: make(ledger))

    def notify_signal(self, text: str, payload: dict) -> int:
        """A 5m/15m signal to everyone: the owner gets the payload as computed (their bankroll, the shadow trade), every
        guest a stake sized from their own active bankroll. Proven signals become each user's pending bet for "in"."""
        from app.updown import live

        def make(chat: str, ledger: str | None) -> str:
            p = payload if ledger is None else guest_payload(self.s, payload, ledger)
            if p.get("proven"):
                set_state(_key("pending", ledger), {k: p[k] for k in ("id", "slug", "side", "cost", "stake", "end", "label")} | {"kind": "updown"})
            return text if ledger is None else live.signal_text(p)
        return self._each(make, signals=True)

    def updates(self, offset: int | None, timeout: int = 25) -> list[dict]:
        r = self.http.get(f"{self.base}/getUpdates", params={"timeout": timeout, **({"offset": offset} if offset else {})}, timeout=timeout + 10)
        r.raise_for_status()
        return r.json().get("result", [])


def from_settings(s: Settings, http: httpx.Client | None = None) -> Bot | None:
    return Bot(s) if s.telegram_bot_token else None


def guest_payload(s: Settings, payload: dict, ledger: str) -> dict:
    from app.updown import live

    st = bankroll.latest(ledger)
    active = st["active"] if st else 0.0
    if "p_up" in payload:
        stake, advice = live.stake_for(s, payload["p_up"], payload.get("up_cost"), payload.get("down_cost"), active)
    else:
        stake, advice = 0.0, "no balance yet"
    if not st:
        advice = "send me your balance first (just the number, e.g. 12.40)"
    return payload | {"stake": stake, "active": active, "advice": advice, "shadow": None}


def poll_forever(s: Settings, bot: Bot, stop: threading.Event) -> None:
    offset = get_state("offset")
    while not stop.is_set():
        try:
            for u in bot.updates(offset):
                offset = u["update_id"] + 1
                set_state("offset", offset)
                msg = u.get("message") or u.get("edited_message")
                if not msg or "text" not in msg:
                    continue
                chat = str(msg["chat"]["id"])
                if not s.telegram_chat_id:
                    bot.send(chat, f"Hi! Your chat id is {chat}. Put TELEGRAM_CHAT_ID={chat} in the server's .env and restart the "
                                   "updown service; after that I only talk to this chat.")
                    continue
                try:
                    if chat == str(s.telegram_chat_id):
                        reply = handle(s, msg["text"], bot=bot)
                    else:
                        reply = gate(s, bot, chat, msg)
                except Exception:  # noqa: BLE001
                    log.exception("assistant could not handle a message from %s", chat)
                    reply = "Something went wrong on my side. Try again, or send /help."
                if reply:
                    bot.send(chat, reply)
        except httpx.HTTPError as exc:
            log.warning("telegram polling: %r", exc)
            stop.wait(5)


def gate(s: Settings, bot: Bot, chat: str, msg: dict) -> str | None:
    """Anyone who is not the owner: approved users are served, /start asks the owner (or uses the invite code), everyone
    else gets silence."""
    text = msg["text"].strip()
    try:
        u = user(chat)
    except psycopg.errors.UndefinedTable:
        return None  # migration 17 not applied yet: owner only, as before
    if u and u["status"] == "active":
        return handle(s, text, chat=chat, bot=bot)
    if (u and u["status"] == "blocked") or not text.lower().startswith("/start"):
        return None if not u or u["status"] == "blocked" else "Still waiting for the owner to let you in."
    who = msg.get("from") or {}
    name = " ".join(x for x in (who.get("first_name"), who.get("last_name")) if x)[:60] or "Someone"
    tag = f"{name}{' @' + who['username'] if who.get('username') else ''} (id {chat})"
    code = text[6:].strip()
    if s.telegram_invite_code and code and hmac.compare_digest(code.encode(), s.telegram_invite_code.encode()):
        set_user(chat, "active", name, who.get("username"))
        bot.notify(f"{tag} joined with your invite code. /block {chat} removes them.")
        return "Welcome! You are in.\n\n" + help_text(s, guest=True)
    if u:
        return "Still waiting for the owner to let you in."
    set_user(chat, "pending", name, who.get("username"))
    bot.notify(f"{tag} wants to use the bot. Send /approve {chat} to let them in, or /block {chat}.")
    return "Hi! I asked the owner to let you in. You will get a message here as soon as they do."


def users_text(s: Settings) -> str:
    rows = users()
    act = [u for u in rows if u["status"] == "active"]
    pend = [u for u in rows if u["status"] == "pending"]
    lines = [f"Users besides you: {len(act)} active, {len(pend)} waiting, {len(rows) - len(act) - len(pend)} blocked."]
    for u in act:
        st = bankroll.latest(u["chat_id"])
        lines.append(f"- {u['name'] or '?'} (id {u['chat_id']}): " + (f"${st['balance']:.2f}, vault ${st['vault']:.2f}" if st else "no balance yet")
                     + (", paused" if get_state(_key("paused", u["chat_id"])) else ""))
    lines += [f"- waiting: {u['name'] or '?'} (id {u['chat_id']}): /approve {u['chat_id']}" for u in pend]
    lines.append("Invite link: t.me/<your bot>?start=<TELEGRAM_INVITE_CODE> lets people straight in." if s.telegram_invite_code
                 else "New people: they open the bot and you get an /approve message. (Or set TELEGRAM_INVITE_CODE for an invite link.)")
    lines.append(f"Guests {'can' if s.telegram_guest_claude else 'cannot'} ask Claude free questions (TELEGRAM_GUEST_CLAUDE).")
    return "\n".join(lines)


def decide(s: Settings, action: str, target: str, bot: Bot | None) -> str:
    if target == str(s.telegram_chat_id):
        return "That is you."
    u = user(target)
    if not u:
        return f"No one with id {target} has asked to join."
    set_user(target, "active" if action == "approve" else "blocked")
    note = ("You are in! The owner approved you.\n\n" + help_text(s, guest=True) if action == "approve"
            else "The owner switched off your access to this bot.")
    if bot and (action == "approve" or u["status"] == "active"):
        try:
            bot.send(target, note)
        except Exception:  # noqa: BLE001
            log.warning("could not tell %s", target, exc_info=True)
    if action == "approve":
        return f"{u['name'] or target} is in: same pings as you, stakes from their own bankroll."
    set_state(_key("pending", target), None)
    return f"{u['name'] or target} is blocked: no more pings or answers."


# ----------------------------------------------------------------------------------------------- conversation
def _num(v: str) -> float:
    return float(v.replace(",", "."))


def handle(s: Settings, text: str, now: datetime | None = None, chat: str | None = None, bot: Bot | None = None) -> str:
    """One message from the owner (chat None) or from an approved user (their chat id, which is also their ledger key)."""
    now = now or datetime.now(timezone.utc)
    chat = None if chat is None or str(chat) == str(s.telegram_chat_id) else str(chat)
    guest = chat is not None
    t = text.strip().lower()
    if t.startswith("/start") or t in ("/help", "help", "?"):
        return help_text(s, guest)
    if guest and (t in OWNER_ONLY or t.startswith(("/approve", "/block", "/waive"))):
        return "Only the owner can do that."
    if t in ("/fees", "fees"):
        return fees.guest_text(s, chat) if guest else fees.owner_text(s)
    if guest and t in ("/pay", "pay"):
        return fees.guest_pay(s, chat)
    if guest and (m := re.fullmatch(r"/?paid\s+(\S+)", text.strip(), re.I)):
        return fees.guest_paid(s, chat, m.group(1), bot)
    if not guest and (m := re.fullmatch(rf"/(paid|waive)\s+(-?\d+)(?:\s+{NUM})?", t)):
        return fees.owner_settle(s, m.group(1), m.group(2), m.group(3), bot)
    if t in ("/status", "status"):
        return status_text(s, chat)
    if t in ("/daily", "daily", "plan", "/plan"):
        from app import polymarket as pm
        from app.updown import daily
        p = daily._state("daily_picks") if guest else None  # guests read the hourly plan: they cannot make the server fetch
        if not p:
            with pm.client(s) as http:
                p = daily.refresh(s, http)
        return daily.text(s, p, chat)
    if t in ("/pause", "pause", "stop"):
        set_state(_key("paused", chat), True)
        return "Paused: no pings until you send /resume. Your bankroll and bets are kept."
    if t in ("/resume", "resume"):
        set_state(_key("paused", chat), None)
        return "Pings are back on."
    if t in ("/bets", "bets"):
        return bets_text(chat)
    if t in ("/users", "users"):
        return users_text(s)
    if m := re.fullmatch(r"/(approve|block)\s+(-?\d+)", t):
        return decide(s, m.group(1), m.group(2), bot)
    if t in ("/stop", "stop trading"):
        set_state("autotrade_stopped", True)
        return "Auto-trading STOPPED: no more (shadow) trades until you send /go. Pings continue."
    if t in ("/go", "go"):
        set_state("autotrade_stopped", None)
        return "Auto-trading is back on (shadow mode: no real money moves)."
    if t in ("/shadow", "shadow"):
        from app.updown import autotrade
        return autotrade.summary_text(s)
    if t in ("/agents", "agents"):
        from app.updown import agents, model
        ch = model.champion()
        return agents.report_text(agents.report(7), (ch["metrics"].get("profiles") if ch else None))
    if t in ("/mute", "/unmute", "/mute gold", "/unmute gold"):
        on = t.startswith("/mute")
        if t.endswith("gold"):
            set_state("gold_muted", True if on else None)
            return ("Gold pings muted. The agents keep trading on paper; see /gold and the 9:00 report." if on
                    else "Gold pings are back on.")
        set_state("btc_muted", True if on else None)
        return ("BTC signal pings and shadow-trade results muted. The agents keep trading on paper, and the 9:00 report "
                "still comes. /unmute turns the pings back on." if on else "BTC signal pings are back on.")
    if t in ("/gold", "gold"):
        from app.gold import agents as gold_agents
        try:
            return gold_agents.report_text(gold_agents.report(7), gold_agents.latest_study())
        except psycopg.errors.UndefinedTable:
            return "The gold agents are not set up yet: apply migrations 24 and 26 and start the gold container."
        except psycopg.errors.UndefinedColumn:
            return "The gold agents need migration 26 (gold_agents) applied."
    if t in ("/deep", "deep"):
        from app.gold.deep import status as gold_deep
        try:
            return gold_deep.report(tz=s.bitcoin_bet_timezone)
        except psycopg.errors.UndefinedTable:
            return "The deep gold model is not set up yet: apply migration 32 and start its container (docs/GOLD_DEEP.md)."
    if m := re.fullmatch(rf"/?reset\s+{NUM}", t):
        st = bankroll.record(_num(m.group(1)), s, source="telegram", reset=True, note="reset from Telegram", chat=chat)
        return f"Fresh start: ${st['balance']:.2f}, all of it active, vault at $0. Your best is now ${st['peak']:.2f}."
    if m := re.fullmatch(rf"(?:/?balance|/?bal|i have|balance is|now)?\s*{NUM}", t):
        st = bankroll.record(_num(m.group(1)), s, source="telegram", note="reported in Telegram", chat=chat)
        if st["is_reset"]:
            return f"Got it: starting your bankroll at ${st['balance']:.2f}. That is also your best so far; half of every gain above it will be set aside."
        return bankroll.explain(st, s.bitcoin_bet_vault_share)
    if m := re.fullmatch(rf"(?:in|placed|done|bet|ok|yes)(?:\s+{NUM})?", t):
        return place(s, m.group(1), now, chat)
    if t in ("skip", "no", "pass", "/skip"):
        set_state(_key("pending", chat), None)
        return "Skipped. I will keep watching."
    if guest and not s.telegram_guest_claude:
        return "I only understand the commands in /help."
    return ask_claude(s, text, chat)


def place(s: Settings, amount: str | None, now: datetime, chat: str | None = None) -> str:
    key = _key("pending", chat)
    p = get_state(key)
    if not p:
        return "There is no open signal to place. I will ping you when there is one."
    if p["end"] < now.timestamp():
        set_state(key, None)
        return "That window has already closed, so I did not record the bet."
    stake = _num(amount) if amount else (p["stake"] or s.updown_min_bet)
    with get_pool().connection() as conn:
        conn.execute("insert into bets_placed (market, side, stake, price, signal_id, chat_id) values (%s,%s,%s,%s,%s,%s)",
                     (p["slug"], p["side"], stake, p["cost"], p.get("id"), chat))
    set_state(key, None)
    return (f"Noted: ${stake:.2f} on {p['side'].upper()} ({p['label']}) at {p['cost']:.2f}. If it wins you get about "
            f"${stake / p['cost']:.2f} back. I will tell you the result when the window closes.")


def on_resolved(s: Settings, slug: str, outcome: str, label: str, notify) -> None:
    """A window ended: settle everyone's bets on it (each user hears about their own), and tell the others who got the
    ping how the signal did. notify(text, chat=None) sends to one user (None = the owner)."""
    with get_pool().connection() as conn:
        bets = conn.execute("select id, side, stake, price, chat_id from bets_placed where market = %s and status = 'open'", (slug,)).fetchall()
        sigs = conn.execute("select side, price, proven, notified from updown_signals where slug = %s", (slug,)).fetchall()
        for b in bets:
            won = b["side"] == outcome
            conn.execute("update bets_placed set status = %s, payout = %s, settled_at = now() where id = %s",
                         ("won" if won else "lost", round(float(b["stake"]) / float(b["price"]), 2) if won else 0, b["id"]))
    by_chat: dict[str | None, list] = {}
    for b in bets:
        by_chat.setdefault(b["chat_id"], []).append(b)
    new_fees = fees.accrue(s, bets, outcome)
    for ledger, bs in by_chat.items():
        profit = sum((float(b["stake"]) / float(b["price"]) - float(b["stake"])) if b["side"] == outcome else -float(b["stake"]) for b in bs)
        st = bankroll.latest(ledger)
        guess = f" Your balance should now be about ${st['balance'] + profit:.2f}." if st else ""
        fee = ""
        if s.fees_enabled and new_fees.get(ledger):
            fee = (f" Fee ({s.fee_rate * 100:g}% of the profit): {fees.money(new_fees[ledger])}; you owe "
                   f"{fees.money(fees.owed(ledger))} in total (/fees).")
        notify(f"{label}: {outcome.upper()} won. You {'won' if profit >= 0 else 'lost'} ${abs(profit):.2f}.{guess} "
               f"Reply with your exact balance and I will update the savings.{fee}", chat=ledger)
    g = next((g for g in sigs if g["notified"]), None)
    if g:
        won = g["side"] == outcome
        kind = "Signal" if g["proven"] else "Paper signal"
        text = (f"{kind} {g['side'].upper()} for {label}: {'right' if won else 'wrong'} "
                f"({'+' + format(1 / float(g['price']) - 1, '.2f') if won else '-1.00'} per $1).")
        for chat, ledger in recipients(s, signals=True):
            if ledger not in by_chat:
                notify(text, chat=chat)


def bets_text(chat: str | None = None) -> str:
    with get_pool().connection() as conn:
        rows = conn.execute("""select market, side, stake, price, created_at from bets_placed where status = 'open'
                               and chat_id is not distinct from %s order by created_at""", (chat,)).fetchall()
    if not rows:
        return "No open bets."
    return "Open bets:\n" + "\n".join(f"- ${float(r['stake']):.2f} on {r['side'].upper()} at {float(r['price']):.2f} ({r['market']})" for r in rows)


def status_text(s: Settings, chat: str | None = None) -> str:
    from app.updown import live
    st = bankroll.latest(chat)
    info = live.status(s)
    lines = [bankroll.explain(st | {"swept": 0, "pnl": None}, s.bitcoin_bet_vault_share) if st else "No balance yet: reply with your balance, e.g. 12.40."]
    lines.append("Live loop: running." if info["running"] else "Live loop: NOT running (check the updown container).")
    lines.append("Model: " + (info["model"]["summary"] if info["model"] else "not trained yet."))
    r = info["record"]
    if r["settled"]:
        lines.append(f"Signals in the last 30 days: {r['wins']} right of {r['settled']}, {r['pnl_per_dollar']:+.2f} per $1.")
    if get_state(_key("paused", chat)):
        lines.append("Pings are PAUSED (send /resume).")
    if chat is not None:
        return "\n".join(lines)
    try:
        from app.updown import autotrade
        lines.append(autotrade.summary_text(s))
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines)


def ask_claude(s: Settings, question: str, chat: str | None = None) -> str:
    """Free questions go to Claude with the current numbers. It explains; it never places bets or promises profit."""
    from app.curriculum.llm import make_llm
    from app.updown import live

    try:
        info = live.status(s)
        st = bankroll.latest(chat)
        context = {"bankroll": st and {k: st[k] for k in ("balance", "active", "vault", "peak")}, "pending": get_state(_key("pending", chat)),
                   "model": info["model"] and {"summary": info["model"]["summary"], "proven": info["model"]["proven"]},
                   "recent_signals": [{k: str(v) for k, v in g.items() if k in ("created_at", "side", "p_model", "price", "proven", "outcome")}
                                      for g in info["signals"][:5]],
                   "daily": info["daily"] and {k: info["daily"].get(k) for k in ("date", "best", "forecast", "error")}, "rule": info["rule"]}
        system = ("You are the betting assistant inside the user's MLE-Sprint app, answering in Telegram. You see their bankroll, the "
                  "short-term BTC model's validation report, recent signals and today's daily plan (JSON below). Answer briefly and "
                  "concretely in plain words (no markdown tables). You cannot place bets. Never promise profit; say plainly when the "
                  "model is not proven. The savings rule: half of every gain above the previous best balance goes to the vault.")
        out = make_llm(s).generate_text(system=system, user=f"<context>{context}</context>\n\nQuestion: {question[:800]}",
                                        check=lambda t: [] if 0 < len(t) <= 2500 else ["answer in under 2,500 characters"],
                                        purpose="Assistant", temperature=0.3, max_tokens=800)
        return out.strip()
    except Exception:  # noqa: BLE001
        log.exception("assistant: Claude answer failed")
        return "I did not understand that, and could not reach Claude just now. Send /help for what I can do."

