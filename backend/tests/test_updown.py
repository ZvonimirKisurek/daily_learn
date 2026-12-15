"""The short-term Up/Down system: Polymarket parsing (against real responses), features, training, the alert rule, the
live loop, the Telegram assistant's conversation, and the vault rule on the shared bankroll."""
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import NormalDist

import numpy as np
import psycopg
import pytest

from app import polymarket as pm
from app.bitcoin.candles import Series
from app.config import Settings
from app.updown import features as ft
from app.updown import model as md
from tests.test_bitcoin import btc_db  # noqa: F401  (a fixture: fake price, news and candles for the forecast)

DATA = Path(__file__).parent / "data" / "polymarket"
S = Settings(updown_enabled=True, updown_alert_prob=0.9, updown_min_edge=0.03, updown_alert_min_secs=45, updown_trust_min_bets=3)


def load(name):
    return json.loads((DATA / name).read_text())


def book(bid, ask, bid_sz=100.0, ask_sz=100.0):
    return {"bid": bid, "ask": ask, "bid_sz": bid_sz, "ask_sz": ask_sz}


# ------------------------------------------------------------------ Polymarket, against real (trimmed) responses
def test_updown_markets_parse_including_fees_and_results():
    open15 = pm.parse_updown(load("updown_15m_open.json")[0])
    assert open15.minutes == 15 and open15.slug == "btc-updown-15m-1795785300" and not open15.closed and open15.outcome is None
    assert open15.start == datetime(2026, 11, 27, 13, 15, tzinfo=timezone.utc) and (open15.end - open15.start).seconds == 900
    assert len(open15.up_token) > 40 and open15.up_token != open15.down_token
    assert open15.fee_rate == 0.05 and open15.fee_exponent == 1 and open15.min_order_size == 5
    done = pm.parse_updown(load("updown_15m_resolved.json")[0])
    assert done.closed and done.outcome == "down"                       # outcomePrices ["0", "1"]
    assert done.price_to_beat == pytest.approx(61573.50, abs=0.01) and done.final_price < done.price_to_beat   # Chainlink, official
    assert open15.price_to_beat is None                                 # published only with the result
    assert pm.parse_updown(load("updown_5m_open.json")[0]).minutes == 5
    assert pm.outcome_of(["1", "0"], True) == "up" and pm.outcome_of(["0.6", "0.4"], True) is None and pm.outcome_of(["1", "0"], False) is None


def test_slugs_windows_books_history_and_fees():
    assert pm.window_start(1795785872, 15) == 1795785300 and pm.window_start(1795785872, 5) == 1795785600
    assert pm.updown_slug(5, 1795785600) == "btc-updown-5m-1795785600"
    assert pm.daily_slug(date(2026, 11, 27)) == "bitcoin-above-on-november-27-2026"
    bid, ask = pm.best_prices(load("book.json"))                       # bids ascending, asks descending in the raw book
    assert bid == 0.18 and ask == 0.19
    assert pm.best_prices({"bids": [], "asks": []}) == (None, None)
    assert pm.fee_per_share(0.5, 0.05, 1) == pytest.approx(0.0125) and pm.fee_per_share(0.95, 0.05, 1) == pytest.approx(0.002375)
    hist = load("prices_history.json")["history"]
    assert len(hist) > 10 and {"t", "p"} <= set(hist[0])


def test_daily_ladder_parses_strikes_prices_and_settlement():
    d = pm.parse_daily(load("daily_above.json")[0])
    assert d["settle_at"] == datetime(2026, 11, 27, 17, 0, tzinfo=timezone.utc)      # noon ET
    strikes = [r["strike"] for r in d["rows"]]
    assert strikes == sorted(strikes) and 60_000 in strikes
    r = next(r for r in d["rows"] if r["strike"] == 60_000)
    assert 0 < r["yes_bid"] <= r["yes_ask"] < 1 and r["fee_rate"] == 0.01


# ------------------------------------------------------------------ features
def series(start: int, closes) -> Series:
    return Series(np.arange(start, start + 60 * len(closes), 60, dtype=np.int64), np.array(closes, dtype=float))


def test_candles_never_peek_at_an_unfinished_minute():
    s = series(1000 * 60, [100.0, 101.0, 102.0])
    assert s.close_at(1000 * 60 + 59) is None                  # the first minute is not over yet
    assert s.close_at(1001 * 60) == 100.0 and s.close_at(1002 * 60 + 30) == 101.0


def test_z_grows_as_time_runs_out_and_the_analytic_probability_follows():
    s = series(0, 60_000 * np.exp(np.cumsum(np.full(200, 0.0))) + np.tile([0, 30], 100))
    reg = ft.Regime([], [], [])
    kw = dict(start=150 * 60, end=165 * 60, minutes=15, price=60_100, price_to_beat=60_000, p_market=0.6, candles=s, regime=reg)
    early, p_early = ft.build(at=151 * 60, **kw)
    late, p_late = ft.build(at=165 * 60 - 20, **kw)
    assert early.shape == (len(ft.FEATURES),) and late[0] > early[0] > 0 and 0.5 < p_early < p_late
    assert late[ft.FEATURES.index("is5m")] == 0 and late[ft.FEATURES.index("market_logit")] == pytest.approx(math.log(0.6 / 0.4))
    lean = ft.regime_from_rows([{"created_at": datetime(2026, 11, 1, tzinfo=timezone.utc), "current_price": 100, "predicted_price_1d": 90,
                                 "confidence_1d": 70, "sentiment_score": -40}])
    assert lean.at(datetime(2026, 11, 2, tzinfo=timezone.utc).timestamp()) == (pytest.approx(-0.2), -0.4) and lean.at(0) == (0.0, 0.0)


# ------------------------------------------------------------------ the alert rule and the scorecard
def test_signal_needs_confidence_edge_and_time():
    assert md.signal(0.95, 0.90, 0.12, 120, S) == ("up", 0.95, 0.90)
    assert md.signal(0.95, 0.93, 0.12, 120, S) is None          # 2 points of edge is not enough
    assert md.signal(0.95, 0.90, 0.12, 30, S) is None           # too late to place it
    assert md.signal(0.04, 0.10, 0.92, 120, S) == ("down", pytest.approx(0.96), 0.92)
    assert md.signal(0.85, 0.50, 0.50, 300, S) is None          # big edge, but not 90% sure
    assert md.side_cost(0.9, 0.05, 1) == pytest.approx(0.9045) and md.side_cost(None, 0.05, 1) is None


def test_weights_stored_as_json_reproduce_sklearn_exactly():
    from sklearn.linear_model import LogisticRegression
    from sklearn.neural_network import MLPClassifier

    rng = np.random.default_rng(0)
    X = rng.normal(size=(3000, len(ft.FEATURES)))
    y = (X[:, 0] + 0.3 * rng.normal(size=3000) > 0).astype(int)
    for kind in ("logistic", "mlp"):
        params = md.fit(kind, X, y)
        json.dumps(params)                                       # plain numbers only
        Z = (X - np.array(params["mean"])) / np.array(params["std"])
        ref = (LogisticRegression(C=0.5, max_iter=2000) if kind == "logistic" else
               MLPClassifier(hidden_layer_sizes=(32, 16), activation="relu", alpha=1e-3, learning_rate_init=1e-3, early_stopping=True,
                             validation_fraction=0.15, n_iter_no_change=10, max_iter=300, random_state=0)).fit(Z, y)
        assert np.allclose(md.predict(params, X), ref.predict_proba(Z)[:, 1], atol=1e-6)
        assert md.scores(md.predict(params, X), y)["accuracy"] > 0.85


def test_backtest_counts_one_bet_per_window_and_side():
    d = {"y": np.array([1, 1, 0]), "window": np.array([1.0, 1.0, 2.0]), "up_cost": [0.8, 0.8, 0.8], "down_cost": [0.2, 0.2, 0.2],
         "secs_left": np.array([300, 200, 300])}
    bt = md.backtest(np.array([0.95, 0.96, 0.95]), d, S)
    assert bt["bets"] == 2 and bt["wins"] == 1 and bt["pnl_per_dollar"] == pytest.approx(0.25 - 1, abs=1e-3)


# ------------------------------------------------------------------ on a real Postgres
@pytest.fixture
def ud_db(db):
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("truncate updown_windows, updown_models, btc_candles_1m, bankroll, bets_placed, assistant_state, auto_trades, bot_users, guest_fees, bitcoin_bets, bitcoin_predictions cascade")
    return db


def synthetic_history(conn, days: float = 1.5, seed: int = 1):
    """A random-walk BTC, 15-minute windows resolved by it, and a market that prices them with the random-walk formula."""
    rng = np.random.default_rng(seed)
    t0 = (int(datetime.now(timezone.utc).timestamp()) // 900 - int(days * 96) - 2) * 900
    n = int(days * 1440) + 1500
    closes = 60_000 * np.exp(np.cumsum(rng.normal(0, 0.0008, n)))
    times = t0 - 1440 * 60 + 60 * np.arange(n)
    with conn.cursor() as cur:
        cur.executemany("insert into btc_candles_1m (t, open, high, low, close) values (to_timestamp(%s), %s, %s, %s, %s)",
                        [(int(t), c, c, c, c) for t, c in zip(times, closes)])
    s = Series(times.astype(np.int64), closes)
    rows = []
    for k in range(int(days * 96)):
        start, end = t0 + k * 900, t0 + (k + 1) * 900
        K, final = s.close_at(start), s.close_at(end)
        slug = f"btc-updown-15m-{start}"
        conn.execute("""insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token, fee_rate, price_to_beat, basis, outcome)
                        values (%s, 15, to_timestamp(%s), to_timestamp(%s), 'u', 'd', 0.05, %s, 0, %s)""",
                     (slug, start, end, K, "up" if final >= K else "down"))
        for t in range(start + 30, end - 5, 60):
            price = s.close_at(t)
            z = math.log(price / K) / (0.0008 * math.sqrt((end - t) / 60))
            rows.append((slug, t, price, min(max(NormalDist().cdf(z), 0.01), 0.99)))
    with conn.cursor() as cur:
        cur.executemany("insert into updown_snapshots (slug, at, btc, up_price, source) values (%s, to_timestamp(%s), %s, %s, 'backfill')", rows)
    return s


@pytest.mark.integration
def test_training_reports_honestly_and_promotes_a_champion(ud_db):
    with psycopg.connect(ud_db, autocommit=True) as conn:
        synthetic_history(conn)
    r = md.train(S, min_windows=40)
    assert r["status"] == "trained" and r["promoted"] and r["kind"] in ("logistic", "mlp")
    assert r["windows_train"] > r["windows_validation"] > 0 and r["model"]["n"] == r["rows_validation"]
    # the market here IS the random-walk formula, so the model cannot be much better than it: no free money
    assert r["model"]["log_loss"] >= r["baselines"]["market"]["log_loss"] - 0.05
    ch = md.champion()
    assert ch["version"] == r["version"] and "Trained on" in md.describe(ch["metrics"])
    assert set(r["profiles"]) == {"pessimistic", "realistic", "optimistic"} and r["baselines"]["analytic_twap"]["n"] == r["model"]["n"]
    assert all("missed" in b and "avg_price" in b for b in r["profiles"].values())
    assert r["news"]["log_loss_without"] is not None                       # the news on/off comparison ran
    # history has trade prices, not real asks: it trains the model but never judges its bets or makes it "proven"
    assert r["live"]["rows"] == 0 and r["backtest"]["bets"] == 0 and not r["proven"]
    assert "None of them has real order-book prices" in md.describe(r)
    with psycopg.connect(ud_db, autocommit=True) as conn:
        conn.execute("""update updown_snapshots set source = 'live', up_ask = least(up_price + 0.01, 0.99), down_ask = least(1.01 - up_price, 0.99)
                        where at > now() - interval '6 hours'""")
    r2 = md.train(S, min_windows=40)
    assert r2["live"]["rows"] > 0 and r2["live"]["market"]["log_loss"] is not None and "with real order-book prices" in md.describe(r2)
    again = md.train(S, min_windows=40)
    assert again["champion_log_loss_before"] is not None                    # judged against the current champion


@pytest.mark.integration
def test_live_tick_signal_placed_bet_resolution_and_the_vault(ud_db, monkeypatch):
    from app import assistant
    from app.bitcoin import bankroll
    from app.bitcoin import candles as cdl
    from app.updown import live

    now = float(int(datetime.now(timezone.utc).timestamp()) // 900 * 900 + 600)   # 5 minutes left in the 15m window
    with psycopg.connect(ud_db, autocommit=True) as conn:
        synthetic_history(conn, days=0.5)
        # a champion that is always 97% sure of Up, already proven by its backtest
        params = md.to_params("logistic", np.zeros(len(ft.FEATURES)), np.ones(len(ft.FEATURES)), [(np.zeros((len(ft.FEATURES), 1)), np.array([3.5]))])
        conn.execute("insert into updown_models (version, kind, params, metrics, is_champion) values ('t1', 'logistic', %s, %s, true)",
                     (json.dumps(params), json.dumps({"proven": True})))
        conn.execute("insert into bankroll (balance, active, vault, peak) values (10, 10, 0, 10)")

    def event(minutes, start, closed=False, outcome=None):
        e = load("updown_15m_open.json")[0]
        m = e["markets"][0]
        e["slug"] = pm.updown_slug(minutes, start)
        m["cryptoMarketConfig"] = {"duration": f"{minutes}m"}
        m["eventStartTime"] = datetime.fromtimestamp(start, timezone.utc).isoformat()
        m["endDate"] = datetime.fromtimestamp(start + minutes * 60, timezone.utc).isoformat()
        m["closed"] = closed
        m["outcomePrices"] = json.dumps({"up": ["1", "0"], "down": ["0", "1"]}.get(outcome, ["0.9", "0.1"]))
        m["clobTokenIds"] = json.dumps([f"up{minutes}", f"down{minutes}"])
        if start < now - minutes * 60 + 1:                                        # a finished window: official numbers published
            e["eventMetadata"] = {"priceToBeat": 59_950.0, "finalPrice": 59_900.0}
        return e

    resolved: set[str] = set()
    monkeypatch.setattr(pm, "get_events", lambda http, slugs: [event(int(sl.split("-")[2][:-1]), int(sl.split("-")[3]),
                                                                      closed=sl in resolved, outcome="up" if sl in resolved else None) for sl in slugs])
    monkeypatch.setattr(pm, "get_book_depth", lambda http, token: book(0.88, 0.89) if token.startswith("up") else book(0.10, 0.11))
    monkeypatch.setattr(cdl, "spot", lambda http: 60_000.0)
    monkeypatch.setattr(cdl, "sync", lambda http, a, b: 0)
    sent = []
    monkeypatch.setattr(assistant, "get_state", assistant.get_state)
    bot = assistant.Bot(S.model_copy(update={"telegram_bot_token": "x", "telegram_chat_id": "42"}))
    monkeypatch.setattr(bot, "send", lambda chat, text: sent.append(text))

    off = live.Live(S.model_copy(update={"updown_enabled": False}), http=None, notify=bot.notify_signal, say=bot.notify)
    quiet = off.tick(now - 5)                       # switched off (the default since 2026-12-11): records, never trades or pings
    assert quiet and all(x["p_model"] is not None and x["signal"] is None and "agents" not in x for x in quiet) and not sent
    lp = live.Live(S, http=None, notify=bot.notify_signal, say=bot.notify)
    snaps = lp.tick(now)
    by_min = {x["minutes"]: x for x in snaps}
    assert set(by_min) == {5, 15} and by_min[15]["p_model"] == pytest.approx(0.9707, abs=1e-3) and by_min[15]["secs_left"] == 300
    assert by_min[15]["price_to_beat"] == 59_900.0
    acts = {(e["agent"], e["action"]) for e in by_min[15]["agents"]}
    assert acts == {("optimistic", "open"), ("realistic", "signal"), ("pessimistic", "signal")}          # instant vs delayed fills                                      # the previous window's official final price
    assert by_min[15]["btc_index"] == pytest.approx(60_000 + lp.windows[by_min[15]["slug"]]["basis"])   # Coinbase + basis
    sig = by_min[15]["signal"]
    assert sig and sig["side"] == "up" and sig["proven"] and sig["cost"] == pytest.approx(0.89 + 0.05 * 0.89 * 0.11, abs=1e-4)
    assert 0 < sig["stake"] <= 3.0 and sent and sent[0].startswith("BET UP")             # stake capped at 30% of $10
    assert lp.tick(now + 10)[1]["signal"] is None                                        # one ping per window and side

    reply = assistant.handle(S, "in 2", now=datetime.fromtimestamp(now, timezone.utc))
    assert "Noted: $2.00 on UP" in reply and assistant.get_state("pending") is None
    resolved.add(sig["slug"])
    lp.resolve_due(now + 400)
    with psycopg.connect(ud_db) as conn:
        bet = conn.execute("select status, payout from bets_placed").fetchone()
    assert bet[0] == "won" and float(bet[1]) == pytest.approx(2 / sig["cost"], abs=0.01)
    assert "UP won. You won $" in sent[-1] and "Reply with your exact balance" in sent[-1]
    with psycopg.connect(ud_db) as conn:   # every resolved window gets a cross-check row; the shadow message names the source
        chk = conn.execute("select official, mismatch from updown_settlement_checks where slug = %s", (sig["slug"],)).fetchone()
    assert chk == ("up", False) and any("UP (Polymarket official result)" in t for t in sent)

    # the vault rule: best was $10; reporting $14 sets aside half of the $4 above it
    reply = assistant.handle(S, "14")
    assert "Set aside $2.00 now" in reply and bankroll.latest()["vault"] == 2.0
    assert "nothing to set aside" in assistant.handle(S, "12") and "$0.00" not in assistant.handle(S, "/reset 20")
    assert assistant.handle(S, "skip") == "Skipped. I will keep watching." and "BTC 5-minute" in assistant.handle(S, "/help")

    st = live.status(S)
    assert {w["minutes"] for w in st["windows"]} == {5, 15} and st["model"]["proven"] and st["signals"][0]["outcome"] == "up"
    assert st["record"] == {"settled": 1, "wins": 1, "pnl_per_dollar": pytest.approx(1 / sig["cost"] - 1, abs=1e-3)}


@pytest.mark.integration
def test_paper_signals_never_ask_you_to_bet(ud_db, monkeypatch):
    from app import assistant
    from app.updown import live

    payload = {"id": 1, "slug": "s", "side": "down", "p": 0.93, "cost": 0.85, "stake": 1.0, "proven": False, "end": 0, "label": "BTC 5m",
               "btc": 60_000, "price_to_beat": 60_100, "secs_left": 125, "multiplier": 1.18, "edge": 0.08, "active": 5, "advice": "",
               "min_order_usd": 4.25}
    text = live.signal_text(payload)
    assert text.startswith("PAPER SIGNAL DOWN") and "no real money" in text and '"in"' not in text
    sent = []
    bot = assistant.Bot(S.model_copy(update={"telegram_bot_token": "x", "telegram_chat_id": "42"}))
    monkeypatch.setattr(bot, "send", lambda chat, t: sent.append(t))
    bot.notify_signal(text, payload)
    assert sent and assistant.get_state("pending") is None                       # nothing to "place"
    assert "no open signal" in assistant.handle(S, "in")
    assistant.handle(S, "/pause")
    bot.notify_signal(text, payload)
    assert len(sent) == 1                                                        # paused: no ping


@pytest.mark.integration
def test_strangers_get_nothing_and_an_unconfigured_bot_only_tells_you_your_chat_id(ud_db, monkeypatch):
    import threading

    from app import assistant

    def run(chat_id_setting, from_chat):
        s = S.model_copy(update={"telegram_bot_token": "x", "telegram_chat_id": chat_id_setting})
        bot = assistant.Bot(s)
        sent, stop = [], threading.Event()
        calls = iter([[{"update_id": 7, "message": {"chat": {"id": from_chat}, "text": "12.40"}}]])

        def updates(offset, timeout=25):
            try:
                return next(calls)
            except StopIteration:
                stop.set()
                return []
        monkeypatch.setattr(bot, "updates", updates)
        monkeypatch.setattr(bot, "send", lambda chat, t: sent.append((chat, t)))
        assistant.poll_forever(s, bot, stop)
        return sent

    first = run("", 555)
    assert first == [("555", first[0][1])] and "TELEGRAM_CHAT_ID=555" in first[0][1]
    assert run("42", 999) == []                                                  # a stranger: no reply, no balance recorded
    from app.bitcoin import bankroll
    assert bankroll.latest() is None
    assert run("42", 42)[0][1].startswith("Got it: starting your bankroll at $12.40")


@pytest.mark.integration
def test_daily_plan_prices_every_target_against_the_forecast(btc_db, monkeypatch):  # noqa: F811
    from app.bitcoin import bankroll
    from app.bitcoin import candles as cdl
    from app.bitcoin.predictor import generate_prediction
    from app.updown import daily
    from tests.test_bitcoin import FakeBtcLLM

    with psycopg.connect(btc_db, autocommit=True) as conn:
        conn.execute("truncate bankroll, assistant_state cascade")
    generate_prediction(trigger="cli", llm=FakeBtcLLM())                         # spot 75,123.45, a mild Up lean
    bankroll.record(20, Settings())
    ev = load("daily_above.json")[0]
    for m in ev["markets"]:                                                       # re-centre the ladder on the fake spot
        m["groupItemTitle"] = f"{float(m['groupItemTitle'].replace(',', '')) + 15_000:,.0f}"
    monkeypatch.setattr(pm, "get_events", lambda http, slugs: [ev])
    monkeypatch.setattr(cdl, "spot", lambda http: 75_123.45)
    now = datetime(2026, 11, 27, 13, 0, tzinfo=timezone.utc)                       # 4 hours before noon ET
    p = daily.picks(Settings(), http=None, now=now)
    assert p["date"] == "2026-11-27" and p["hours"] == pytest.approx(4.0) and len(p["rows"]) >= 5
    probs = [r["p_yes"] for r in p["rows"]]
    assert probs == sorted(probs, reverse=True) and probs[0] > 0.95 and probs[-1] < 0.05    # higher targets are less likely
    if p["best"]:
        assert p["best"]["edge"] >= 0.05 and p["best"]["stake"] <= 20 * 0.30 + 1e-9
    text = daily.text(Settings(bitcoin_daily_bet=True), p)
    assert "Daily plan for 2026-11-27" in text and "noon ET" in text and "Balance $20.00" in text
    assert "BTC 5m/15m: switched off" in text and "5m/15m model:" not in text                  # off by default since 2026-12-11
    assert "5m/15m model:" in daily.text(Settings(updown_enabled=True), p) and "Daily BTC bet: switched off" in daily.text(Settings(updown_enabled=True), p)
    off = daily.text(Settings(), p)                                               # all BTC betting off (the default since 2026-12-11)
    assert "BTC betting is switched off" in off and "noon ET" not in off and "balance" not in off.lower()
    assert daily.text(Settings(), p, chat="777").startswith("BTC betting is switched off")
    assert daily.target_date(datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)).isoformat() == "2026-11-28"   # after noon ET: tomorrow


# ------------------------------------------------------------------ the live Chainlink feed
def test_chainlink_feed_parses_snapshots_and_updates_and_answers_by_time():
    from app.bitcoin.chainlink import Feed

    f = Feed(keep_s=600)
    snap = {"topic": "crypto_prices_chainlink", "type": "update", "timestamp": 0,         # the shape the socket really sends
            "payload": {"symbol": "btc/usd", "data": [{"timestamp": (1_000 + i) * 1000, "value": 60_000.0 + i} for i in range(60)]}}
    assert f.ingest(snap) == 60 and f.ingest(snap) == 0                                   # duplicates are not double-counted
    assert f.ingest({"payload": {"symbol": "btc/usd", "timestamp": 1_060_000, "value": 61_000.0}}) == 1
    assert f.ingest({"payload": {"symbol": "eth/usd", "timestamp": 1_061_000, "value": 1.0}}) == 0
    assert f.at(1_030) == 60_030.0 and f.at(1_062) == 61_000.0 and f.at(1_064) is None    # older than 3 s: unknown
    assert f.twap(1_060, 60) == pytest.approx(60_029.5) and f.twap(2_000, 60) is None      # [1000, 1060): a gap in the data: no average
    assert f.latest(now=1_065) == 61_000.0 and f.latest(now=1_100) is None                 # stale after 15 s
    f.ingest({"payload": {"symbol": "btc/usd", "timestamp": 2_000_000, "value": 1.0}})
    assert f.at(1_030) is None                                                             # older than keep_s is dropped


@pytest.mark.integration
def test_live_loop_prefers_the_chainlink_feed(ud_db, monkeypatch):
    from app.bitcoin import candles as cdl
    from app.bitcoin.chainlink import Feed
    from app.updown import live

    now = float(int(datetime.now(timezone.utc).timestamp()) // 900 * 900 + 300)
    with psycopg.connect(ud_db, autocommit=True) as conn:
        synthetic_history(conn, days=0.3)
    feed = Feed()
    start15 = now - 300  # the 15m window started 5 minutes ago
    feed.ingest({"payload": {"symbol": "btc/usd", "data": [{"timestamp": int(t) * 1000, "value": 60_100.0 if t >= start15 - 60 else 59_000.0}
                                                              for t in range(int(start15) - 120, int(now) + 1)]}})
    e = load("updown_15m_open.json")[0]

    def events(http, slugs):
        out = []
        for sl in slugs:
            minutes, start = int(sl.split("-")[2][:-1]), int(sl.split("-")[3])
            ev = json.loads(json.dumps(e))
            ev["slug"], m = sl, ev["markets"][0]
            m["cryptoMarketConfig"] = {"duration": f"{minutes}m"}
            m["eventStartTime"] = datetime.fromtimestamp(start, timezone.utc).isoformat()
            m["endDate"] = datetime.fromtimestamp(start + minutes * 60, timezone.utc).isoformat()
            out.append(ev)
        return out
    monkeypatch.setattr(pm, "get_events", events)
    monkeypatch.setattr(pm, "get_book_depth", lambda http, token: book(0.5, 0.51))
    monkeypatch.setattr(cdl, "sync", lambda http, a, b: 0)
    monkeypatch.setattr(cdl, "spot", lambda http: pytest.fail("Coinbase must not be needed while the feed is live"))
    snaps = {x["minutes"]: x for x in live.Live(S, http=None, feed=feed).tick(now)}
    assert snaps[15]["k_source"] == "chainlink" and snaps[15]["price_to_beat"] == pytest.approx(60_100.0)   # the 60 s before the start
    assert snaps[15]["btc"] == 60_100.0 and snaps[15]["price_source"] == "chainlink"


def test_the_telegram_bot_token_never_reaches_the_logs(caplog):
    import logging

    from app.logsafe import Redact, redact

    fake = "123456:" + "x" * 35                       # a made-up token
    url = f"GET https://api.telegram.org/bot{fake}/getUpdates?timeout=25"
    assert redact(url) == "GET https://api.telegram.org/bot<redacted>/getUpdates?timeout=25"
    caplog.handler.addFilter(Redact())
    logging.getLogger("httpx").warning("HTTP Request: %s", url)
    assert fake not in caplog.text and "bot<redacted>/getUpdates" in caplog.text


def test_evidence_says_how_many_bets_prove_a_profit():
    win_small = [0.148] * 18 + [-1.0] * 2                       # the first real backtest: 18 of 20, +0.66 per $1
    e = md.evidence(win_small)
    assert e["t_stat"] == pytest.approx(0.42, abs=0.01) and 250 < e["bets_needed"] < 350
    assert md.evidence([0.1] * 5 + [-1.0] * 5)["bets_needed"] is None   # a losing rule: no amount of data proves it
    assert md.evidence([0.5])["bets_needed"] is None


@pytest.mark.integration
def test_shadow_trades_respect_the_limits_the_off_switch_and_settle(ud_db):
    from app import assistant
    from app.updown import autotrade

    s = S.model_copy(update={"autotrade_max_bet": 2.0, "autotrade_max_daily_loss": 3.0})
    with psycopg.connect(ud_db, autocommit=True) as conn:
        for i in range(4):
            conn.execute("""insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token)
                            values (%s, 5, now(), now() + interval '5 minutes', 'u', 'd')""", (f"w{i}",))
    t = autotrade.on_signal(s, signal_id=None, slug="w0", side="up", price=0.8, stake=5.0, proven=False)
    assert t["action"] == "traded" and t["stake"] == 2.0                              # capped at the max bet
    assert autotrade.on_signal(s, signal_id=None, slug="w0", side="up", price=0.8, stake=1.0, proven=False)["action"] == "duplicate"
    assert autotrade.settle("w0", "down") == [{"id": t["id"], "side": "up", "won": False, "pnl": -2.0}]
    t2 = autotrade.on_signal(s, signal_id=None, slug="w1", side="down", price=0.5, stake=2.0, proven=True)
    assert t2["stake"] == 1.0                                                         # only $1 left before the $3 daily limit
    assert autotrade.settle("w1", "down")[0]["pnl"] == 1.0
    assert "Auto-trading STOPPED" in assistant.handle(s, "/stop")
    assert autotrade.on_signal(s, signal_id=None, slug="w2", side="up", price=0.8, stake=1.0, proven=True)["action"] == "skipped"
    assistant.handle(s, "/go")
    t3 = autotrade.on_signal(s, signal_id=None, slug="w2", side="up", price=0.8, stake=1.0, proven=True)
    assert t3["action"] == "traded" and autotrade.settle("w2", "down")[0]["pnl"] == -1.0
    assert "daily loss limit" in autotrade.on_signal(s, signal_id=None, slug="w3", side="up", price=0.8, stake=1.0, proven=True)["reason"]
    m = autotrade.summary()
    assert m["settled"] == 3 and m["won"] == 1 and m["pnl"] == -2.0 and m["proven_settled"] == 2
    assert "1 won of 3 settled" in assistant.handle(s, "/shadow") and "No real money moved" in assistant.handle(s, "/shadow")
    assert autotrade.on_signal(s.model_copy(update={"autotrade_mode": "off"}), signal_id=None, slug="w3", side="up", price=0.8, stake=1.0,
                               proven=True)["action"] == "off"


@pytest.mark.integration
def test_other_users_ask_get_approved_and_bet_from_their_own_bankroll(ud_db):
    from app import assistant
    from app.bitcoin import bankroll

    s = S.model_copy(update={"telegram_bot_token": "x", "telegram_chat_id": "42", "telegram_invite_code": "letmein"})
    bot = assistant.Bot(s)
    sent = []
    bot.send = lambda chat, t: sent.append((str(chat), t))
    to = lambda chat: [t for c, t in sent if c == chat]  # noqa: E731
    msg = lambda text, name="Ana": {"text": text, "from": {"first_name": name}}  # noqa: E731

    assert assistant.gate(s, bot, "555", msg("hello")) is None and assistant.users() == []      # no /start: silence
    assert "asked the owner" in assistant.gate(s, bot, "555", msg("/start"))
    assert "/approve 555" in to("42")[-1] and "Ana" in to("42")[-1]
    assert "Still waiting" in assistant.gate(s, bot, "555", msg("12"))
    assert "asked the owner" in assistant.gate(s, bot, "556", msg("/start wrongcode", "Bo"))     # a wrong code just asks
    assert "Welcome" in assistant.gate(s, bot, "777", msg("/start letmein", "Cy"))               # the invite code lets them in
    assert "joined with your invite code" in to("42")[-1]
    assert "is in" in assistant.handle(s, "/approve 555", bot=bot) and "You are in" in to("555")[-1]
    assert "not financial advice" in to("555")[-1] and "/shadow" not in to("555")[-1]

    assert "starting your bankroll at $20.00" in assistant.gate(s, bot, "555", msg("20"))
    assert bankroll.latest() is None and bankroll.latest("555")["balance"] == 20.0               # the owner's ledger is untouched
    assistant.handle(s, "10")
    assert "Only the owner" in assistant.gate(s, bot, "555", msg("/shadow"))
    assert "Only the owner" in assistant.gate(s, bot, "555", msg("/approve 556"))
    assert "only understand" in assistant.gate(s, bot, "555", msg("what is bitcoin"))             # Claude is the owner's: off for guests
    assert [c for c, _ in assistant.recipients(s)] == ["42", "555", "777"]

    with psycopg.connect(ud_db, autocommit=True) as conn:
        conn.execute("insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token) values ('w', 5, now(), now(), 'u', 'd')")
        sid = conn.execute("insert into updown_signals (slug, side, p_model, price, stake, proven, notified) values ('w', 'up', 0.97, 0.9, 1, true, true) returning id").fetchone()[0]
    end = datetime.now(timezone.utc).timestamp() + 200
    payload = {"id": sid, "slug": "w", "side": "up", "p": 0.97, "cost": 0.9, "stake": 1.0, "proven": True, "end": end, "label": "BTC 5m",
               "btc": 60_100, "price_to_beat": 60_000, "secs_left": 200, "multiplier": 1.11, "edge": 0.07, "active": 10, "advice": "",
               "min_order_usd": 4.5, "shadow": {"action": "traded", "stake": 2.0}, "p_up": 0.97, "up_cost": 0.9, "down_cost": 0.12}
    sent.clear()
    assert bot.notify_signal("OWNER TEXT", payload) == 3
    assert to("42") == ["OWNER TEXT"] and "Shadow" not in to("555")[0]
    guest = assistant.get_state("pending:555")
    assert 0 < guest["stake"] <= 6.0 and guest["stake"] != 1.0                                   # sized from Ana's $20, not the owner's $10
    assert "send me your balance first" in to("777")[0] and assistant.get_state("pending:777")["stake"] == 0
    assert "Noted: $3.00 on UP" in assistant.gate(s, bot, "555", msg("in 3"))
    assistant.handle(s, "skip")
    assert "$3.00 on UP" in assistant.bets_text("555") and assistant.bets_text() == "No open bets."

    sent.clear()
    assistant.on_resolved(s, "w", "up", "BTC 5m", bot.notify)
    assert "You won $0.33" in to("555")[0] and "about $20.33" in to("555")[0]
    assert to("42")[0].startswith("Signal UP for BTC 5m: right") and to("777")[0].startswith("Signal UP")

    assistant.gate(s, bot, "777", msg("/pause"))
    assert [c for c, _ in assistant.recipients(s)] == ["42", "555"]
    assert "1 active, 1 waiting" not in assistant.handle(s, "/users") and "2 active, 1 waiting" in assistant.handle(s, "/users")
    assert "blocked" in assistant.handle(s, "/block 555", bot=bot) and "switched off" in to("555")[-1]
    assert assistant.gate(s, bot, "555", msg("/status")) is None and [c for c, _ in assistant.recipients(s)] == ["42"]


def test_guest_fee_is_one_percent_of_profit():
    from app import fees
    assert fees.fee_for(S, 3.0, 0.9) == pytest.approx(0.0033) and fees.fee_for(S, 2.0, 0.5) == 0.02
    assert fees.money(0.0033) == "$0.0033" and fees.money(5) == "$5.00"
    ok = S.model_copy(update={"fee_wallet_address": "0x" + "ab" * 20, "fee_chain": "Polygon"})
    assert fees.wallet_problem(ok) is None
    assert "not set" in fees.wallet_problem(S)
    assert "does not look like" in fees.wallet_problem(ok.model_copy(update={"fee_chain": "TRON"}))
    assert "must be Polygon" in fees.wallet_problem(ok.model_copy(update={"fee_chain": "Ethereum"}))
    assert fees.wallet_problem(ok.model_copy(update={"fee_chain": "tron", "fee_wallet_address": "T" + "A" * 33})) is None


@pytest.mark.integration
def test_guest_fees_tracked_off_then_billed_invoiced_paused_and_paid(ud_db):
    from datetime import timedelta

    from app import assistant, fees

    base = {"telegram_bot_token": "x", "telegram_chat_id": "42", "fee_invoice_threshold": 0.01, "fee_grace_days": 7}
    off = S.model_copy(update=base)
    on = off.model_copy(update={"fees_enabled": True, "fee_pause_unpaid": True})
    bot = assistant.Bot(on)
    sent = []
    bot.send = lambda chat, t: sent.append((str(chat), t))
    to = lambda chat: [t for c, t in sent if c == chat]  # noqa: E731
    assistant.set_user("555", "active", "Ana")

    def bet(slug, stake=3.0, chat="555"):
        with psycopg.connect(ud_db, autocommit=True) as conn:
            conn.execute("insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token) values (%s, 5, now(), now(), 'u', 'd') on conflict do nothing", (slug,))
            conn.execute("insert into bets_placed (market, side, stake, price, chat_id) values (%s, 'up', %s, 0.9, %s)", (slug, stake, chat))

    # fees OFF: tracked for the owner only, never billed, guests see nothing
    bet("w1")
    bet("w1", 5.0, None)                                                                  # the owner's own bet pays no fee
    assistant.on_resolved(off, "w1", "up", "BTC 5m", bot.notify)
    assert "Fee" not in to("555")[0] and fees.owed("555") == 0
    assert fees.balance("555")["preview"] == pytest.approx(0.0033) and fees.balance("42")["wins"] == 0
    assert assistant.handle(off, "/fees", chat="555") == "No fees are charged right now."
    assert "/fees" not in assistant.help_text(off, guest=True)
    assert "OFF" in assistant.handle(off, "/fees") and "would have owed $0.0033" in assistant.handle(off, "/fees")
    assert fees.maybe_invoice(off, bot, datetime.now(timezone.utc).timestamp()) == 0

    # fees ON: a win accrues 1% of its profit, once
    sent.clear()
    bet("w2", 30.0)
    assistant.on_resolved(on, "w2", "up", "BTC 5m", bot.notify)
    assert "Fee (1% of the profit): $0.03" in to("555")[0] and fees.owed("555") == pytest.approx(0.0333)
    with psycopg.connect(ud_db, autocommit=True) as conn:
        bets = conn.execute("select id, side, stake, price, chat_id from bets_placed where market = 'w2'").fetchall()
    assert fees.accrue(on, [dict(zip(("id", "side", "stake", "price", "chat_id"), b)) for b in bets], "up") == {}
    assert "/pay" in assistant.help_text(on, guest=True) and "You owe $0.03" in assistant.handle(on, "/fees", chat="555")
    assert "Only the owner" in assistant.handle(on, "/waive 555", chat="555")

    # no wallet yet: no invoices, the owner hears why; with one, the guest gets an invoice
    noon = datetime.now(timezone.utc).replace(hour=12).timestamp()
    sent.clear()
    assert fees.maybe_invoice(on, bot, noon) == 0 and "FEE_WALLET_ADDRESS is not set" in to("42")[0]
    assert "has not set up payments" in assistant.handle(on, "/pay", chat="555")
    wallet = "0x" + "ab" * 20
    on = on.model_copy(update={"fee_wallet_address": wallet})
    assistant.set_state("fee_invoice_day", None)
    sent.clear()
    assert fees.maybe_invoice(on, bot, noon) == 1
    assert "Fee invoice: you owe $0.03" in to("555")[0] and wallet in to("555")[0] and "Sent 1 fee invoice" in to("42")[0]
    assert fees.maybe_invoice(on, bot, noon) == 0                                         # once a day
    assert wallet in assistant.handle(on, "/pay", chat="555")
    assert "does not look like" in assistant.handle(on, "/paid hello", chat="555")
    sent.clear()
    tx = "0x" + "c" * 64
    assert "asked the owner" in assistant.handle(on, f"/paid {tx}", chat="555", bot=bot)
    assert f"polygonscan.com/tx/{tx}" in to("42")[0] and "/paid 555 0.03" in to("42")[0]

    # overdue after the grace days: signals pause (only with the switch on)
    assert [c for c, _ in assistant.recipients(on)] == ["42", "555"]
    inv = assistant.get_state("fee_invoice:555")
    assistant.set_state("fee_invoice:555", inv | {"at": (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()})
    assert [c for c, _ in assistant.recipients(on)] == ["42"]
    assert [c for c, _ in assistant.recipients(on.model_copy(update={"fee_pause_unpaid": False}))] == ["42", "555"]
    assert "PAUSED" in assistant.handle(on, "/fees", chat="555") and "OVERDUE" in assistant.handle(on, "/fees")

    # the owner confirms: paid up, invoice closed, signals back
    sent.clear()
    assert "now owe $0.00" in assistant.handle(on, "/paid 555", bot=bot)
    assert "confirmed your payment" in to("555")[0] and fees.owed("555") == pytest.approx(0)
    assert assistant.get_state("fee_invoice:555") is None and [c for c, _ in assistant.recipients(on)] == ["42", "555"]
    assert fees.history("555")[0]["tx_ref"] == tx
    bet("w3", 9.0)
    assistant.on_resolved(on, "w3", "up", "BTC 5m", bot.notify)
    assert "now owe $0.00" in assistant.handle(on, "/waive 555", bot=bot) and "waived" in to("555")[-1]
    assert "owes nothing" in assistant.handle(on, "/waive 555")


def test_settlement_check_follows_polymarkets_rule_and_flags_disagreements():
    from app.updown import verify

    ok = verify.check("up", price_to_beat=90_000.0, final_price=90_100.0, feed_start=90_001.0, feed_end=90_099.0,
                      coinbase_start=90_030.0, coinbase_end=90_150.0)
    assert ok["mismatch"] is False and ok["note"] is None and ok["meta_outcome"] == ok["feed_outcome"] == ok["coinbase_outcome"] == "up"
    assert verify.verdict(90_000.0, 90_000.0) == "up"                                    # a tie is Up
    close = verify.check("down", price_to_beat=90_000.0, final_price=89_990.0, coinbase_start=90_020.0, coinbase_end=90_025.0)
    assert close["mismatch"] and "coinbase says UP" in close["note"] and "close call" in close["note"]
    assert verify.check("up", price_to_beat=None, final_price=None)["mismatch"] is False   # nothing to compare: no false alarm
    line = verify.text("BTC 5m, 8:00-8:05 AM ET", close)
    assert "DOWN (Polymarket official result)" in line and "$90,000.00 -> $89,990.00" in line and "CHECK:" in line


def test_audit_recomputes_booked_shadow_results_from_the_official_outcome(ud_db, monkeypatch):
    from app.updown import verify

    t0 = (int(datetime.now(timezone.utc).timestamp()) // 300 - 4) * 300
    slugs = [pm.updown_slug(5, t0 + i * 300) for i in range(3)]
    with psycopg.connect(ud_db, autocommit=True) as conn:
        for i, sl in enumerate(slugs):
            conn.execute("""insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token)
                            values (%s, 5, to_timestamp(%s), to_timestamp(%s), 'u', 'd')""", (sl, t0 + i * 300, t0 + i * 300 + 300))
        # booked: won, won, won. Officially the last one went DOWN, so it was booked wrong.
        for sl in slugs:
            conn.execute("insert into auto_trades (mode, slug, side, stake, price, proven, status, pnl) values ('shadow', %s, 'up', 2, 0.9, false, 'won', 0.22)", (sl,))

    def event(sl, outcome, ptb, final):
        e = load("updown_15m_open.json")[0]
        m = e["markets"][0]
        start = int(sl.split("-")[3])
        e["slug"], m["cryptoMarketConfig"], m["closed"] = sl, {"duration": "5m"}, True
        m["eventStartTime"] = datetime.fromtimestamp(start, timezone.utc).isoformat()
        m["endDate"] = datetime.fromtimestamp(start + 300, timezone.utc).isoformat()
        m["outcomePrices"] = json.dumps(["1", "0"] if outcome == "up" else ["0", "1"])
        e["eventMetadata"] = {"priceToBeat": ptb, "finalPrice": final}
        return e

    evs = [event(slugs[0], "up", 90_000, 90_200), event(slugs[1], "up", 90_200, 90_210), event(slugs[2], "down", 90_210, 90_100)]
    monkeypatch.setattr(pm, "get_events", lambda http, s: [e for e in evs if e["slug"] in s])
    times = np.arange(t0 - 120, t0 + 1200, 60, dtype=np.int64)
    series = Series(times, np.full(len(times), 90_000.0) + (times - t0) * 0.1)   # Coinbase drifting up all the time
    r = verify.audit(None, days=1, series=series)
    assert r["settled"] == 3 and r["won"] == 2 and r["avg_price"] == pytest.approx(0.9)
    assert r["pnl"] == pytest.approx(2 * 2 * (1 / 0.9 - 1) - 2, abs=0.01)
    bad = {d["slug"]: d for d in r["disagreements"]}
    assert bad[slugs[2]]["booked"] == "won" and bad[slugs[2]]["should_be"] == "lost" and "coinbase says UP" in bad[slugs[2]]["check"]["note"]
    assert slugs[0] not in bad
    out = verify.audit_text(r)
    assert "Won 2 of 3" in out and "break-even win rate is 90.0%" in out and "official says lost" in out


def test_twap_settlement_leaves_less_uncertainty_than_the_spot_price():
    assert ft.twap_seconds_left(120) == pytest.approx(80)                     # 2 min left: 80 s of random walk, not 120
    assert ft.twap_seconds_left(60) == pytest.approx(20) == ft.twap_seconds_left(60 - 1e-9)   # continuous at the average's start
    assert ft.twap_seconds_left(30) == pytest.approx(30 ** 3 / (3 * 60 ** 2))  # half of the average already fixed
    n = 200
    s = Series(np.arange(n, dtype=np.int64) * 60, 60_000 * np.exp(np.cumsum(np.full(n, 1e-5))))
    x, _ = ft.build(at=150 * 60, start=148 * 60, end=152 * 60, minutes=5, price=60_050.0, price_to_beat=60_000.0, p_market=0.7,
                    candles=s, regime=ft.Regime([], [], []))
    assert x[ft.FEATURES.index("z_twap")] > x[ft.FEATURES.index("z")] > 0


def test_agent_backtest_fills_late_at_the_later_price_or_misses():
    from app.updown.agents import BY_NAME

    d = {"y": np.array([1, 1, 1, 0]), "window": np.array([1.0, 1.0, 1.0, 2.0]), "at": np.array([0.0, 10.0, 30.0, 0.0]),
         "up_cost": [0.80, 0.82, 0.86, 0.80], "down_cost": [0.2, 0.2, 0.2, 0.2], "secs_left": np.array([300, 290, 270, 300])}
    p = np.array([0.97, 0.97, 0.97, 0.97])
    opt = md.backtest(p, d, S, BY_NAME["optimistic"])
    assert opt["bets"] == 2 and opt["avg_price"] == pytest.approx(0.80)          # instant, at the signal's price
    real = md.backtest(p, d, S, BY_NAME["realistic"])                              # 20 s later: the row at 30 s, +1c
    assert real["bets"] == 1 and real["missed"] == 1 and real["avg_price"] == pytest.approx(0.87)
    assert real["pnl_per_dollar"] == pytest.approx(1 / 0.87 - 1, abs=1e-3)
    pess = md.backtest(p, d, S, BY_NAME["pessimistic"])                            # 60 s later: no row left in either window
    assert pess["bets"] == 0 and pess["missed"] == 2


def test_three_shadow_agents_signal_fill_miss_settle_and_report(ud_db):
    from app.updown import agents

    t0 = (int(datetime.now(timezone.utc).timestamp()) // 300 - 2) * 300
    slug = pm.updown_slug(5, t0)
    with psycopg.connect(ud_db, autocommit=True) as conn:
        conn.execute("""insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token)
                        values (%s, 5, to_timestamp(%s), to_timestamp(%s), 'u', 'd')""", (slug, t0, t0 + 300))
    s = S.model_copy(update={"autotrade_max_bet": 2.0})
    seen: set = set()
    tick = lambda at, p, up: agents.on_tick(s, slug=slug, minutes=5, secs_left=t0 + 300 - at, p_up=p, up_cost=up, down_cost=0.2,  # noqa: E731
                                            now=at, model_version="m1", seen=seen)
    ev = tick(t0 + 200, 0.95, 0.91)          # 95% sure, cost 0.91: optimistic and realistic, not pessimistic (needs 5 pts edge)
    assert {(e["agent"], e["action"]) for e in ev} == {("optimistic", "open"), ("realistic", "signal")}
    assert tick(t0 + 210, 0.95, 0.91) == []                                      # same window and side: nothing new, no fill yet
    ev = tick(t0 + 225, 0.98, 0.92)          # now sure enough for pessimistic (fills 60 s later); realistic's 20 s have passed
    assert ev == [{"agent": "pessimistic", "side": "up", "action": "signal", "price": None},
                  {"agent": "realistic", "side": "up", "action": "open", "price": 0.93}]
    out = agents.settle(slug, "up")                                              # pessimistic's 60 s never came: missed
    assert {(o["agent"], o["won"]) for o in out} == {("optimistic", True), ("realistic", True)}
    with psycopg.connect(ud_db) as conn:
        st = dict(conn.execute("select agent, status from agent_trades").fetchall())
        price = dict(conn.execute("select agent, price from agent_trades").fetchall())
    assert st == {"optimistic": "won", "realistic": "won", "pessimistic": "missed"}
    assert float(price["optimistic"]) == pytest.approx(0.91) and float(price["realistic"]) == pytest.approx(0.93)   # 20 s later, +1c
    r = agents.report(1)
    real = r["agents"]["realistic"]
    assert real["won"] == 1 and real["avg_price"] == pytest.approx(0.93) and real["slip"] == pytest.approx(0.02)
    assert r["agents"]["pessimistic"]["missed"] == 1 and "0.90-0.95" in r["agents"]["optimistic"]["by"]["price"]
    text = agents.report_text(r, {"realistic": {"bets": 10, "wins": 9, "pnl_per_dollar": -0.2, "missed": 1}})
    assert "REALISTIC" in text and "needs 93% to break even" in text and "realistic 9/10 won" in text
    assert "optimistic 1/1" in agents.summary_line(r)
    assert agents.on_tick(s.model_copy(update={"shadow_agents": False}), slug=slug, minutes=5, secs_left=10, p_up=0.99,
                          up_cost=0.5, down_cost=0.5, now=t0 + 290, model_version=None) == []


def test_a_champion_trained_on_other_features_is_not_used():
    old = {"version": "old", "params": {"features": list(ft.FEATURES[:-1])}}
    assert not md.usable(old) and md.usable({"params": {"features": list(ft.FEATURES)}}) and not md.usable(None)


@pytest.mark.integration
def test_a_dead_feed_and_a_late_official_number_still_give_predictions(ud_db, monkeypatch):
    from app.bitcoin import candles as cdl
    from app.updown import live

    now = float(int(datetime.now(timezone.utc).timestamp()) // 900 * 900 + 120)   # 2 minutes into both windows
    start = int(now) // 900 * 900
    with psycopg.connect(ud_db, autocommit=True) as conn:
        series = synthetic_history(conn, days=0.5)
        params = md.to_params("logistic", np.zeros(len(ft.FEATURES)), np.ones(len(ft.FEATURES)), [(np.zeros((len(ft.FEATURES), 1)), np.array([0.0]))])
        conn.execute("insert into updown_models (version, kind, params, metrics, is_champion) values ('t1', 'logistic', %s, %s, true)",
                     (json.dumps(params), json.dumps({"proven": False})))
        conn.execute("update updown_windows set basis = 12.5 where start_at < to_timestamp(%s)", (start,))      # the gap measured lately
    official: dict[str, float] = {}

    def event(sl):
        e = load("updown_15m_open.json")[0]
        m = e["markets"][0]
        minutes, st = int(sl.split("-")[2][:-1]), int(sl.split("-")[3])
        e["slug"], m["cryptoMarketConfig"], m["closed"] = sl, {"duration": f"{minutes}m"}, False
        m["eventStartTime"] = datetime.fromtimestamp(st, timezone.utc).isoformat()
        m["endDate"] = datetime.fromtimestamp(st + minutes * 60, timezone.utc).isoformat()
        m["outcomePrices"] = json.dumps(["0.5", "0.5"])
        m["clobTokenIds"] = json.dumps([f"up{minutes}", f"down{minutes}"])
        if sl in official:
            e["eventMetadata"] = {"priceToBeat": 1.0, "finalPrice": official[sl]}
        return e

    monkeypatch.setattr(pm, "get_events", lambda http, slugs: [event(sl) for sl in slugs])
    monkeypatch.setattr(pm, "get_book_depth", lambda http, token: book(0.49, 0.51))
    monkeypatch.setattr(cdl, "spot", lambda http: 60_000.0)
    monkeypatch.setattr(cdl, "sync", lambda http, a, b: 0)
    lp = live.Live(S, http=None, feed=None)                                  # no Chainlink feed at all
    snaps = {x["minutes"]: x for x in lp.tick(now)}
    c0 = live.coinbase_at(series, start)
    for m in (5, 15):                                                         # official number not out yet: Coinbase + recent gap
        assert snaps[m]["k_source"] == "coinbase+basis" and snaps[m]["price_to_beat"] == pytest.approx(c0 + 12.5, abs=0.01)
        assert snaps[m]["p_model"] is not None and snaps[m]["btc"] == pytest.approx(60_012.5)
    official[pm.updown_slug(15, start - 900)] = 61_000.0                      # now Polymarket publishes the previous final price
    snaps = {x["minutes"]: x for x in lp.tick(now + 20)}
    assert snaps[15]["k_source"] == "official" and snaps[15]["price_to_beat"] == 61_000.0
    assert snaps[5]["k_source"] == "coinbase+basis"                          # its own previous window is still unpublished
    with psycopg.connect(ud_db) as conn:
        assert conn.execute("select count(*) from updown_snapshots where source = 'live' and p_model is not null").fetchone()[0] == 4
    with psycopg.connect(ud_db, autocommit=True) as conn:                     # no stored gaps: measured from finished windows
        conn.execute("update updown_windows set basis = null where outcome is not null")
    fresh = live.Live(S, http=None, feed=None)
    fresh.series = series
    assert fresh.recent_basis(now) == pytest.approx(0.0, abs=0.01)           # synthetic price to beat = Coinbase at the start
