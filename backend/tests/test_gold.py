"""Gold intraday research + shadow book (app/gold): data parsing, honest fills, rules, walk-forward, live paper trades."""
import lzma
import struct
from datetime import date, datetime, timezone

import httpx
import numpy as np
import psycopg
import pytest

from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr


# ----------------------------------------------------------------------------------------------- helpers
def bars_from_mid(t, mid, spread=0.2, wiggle=0.05):
    """Bid/ask bars around a mid path: bid = mid - spread/2, high/low = close +- wiggle."""
    mid = np.asarray(mid, float)
    o = np.r_[mid[0], mid[:-1]]
    b = mid - spread / 2
    bo = o - spread / 2
    a = mid + spread / 2
    ao = o + spread / 2
    return gd.Bars(np.asarray(t, np.int64), bo, np.maximum(bo, b) + wiggle, np.minimum(bo, b) - wiggle, b,
                   ao, np.maximum(ao, a) + wiggle, np.minimum(ao, a) - wiggle, a)


def weekday_minutes(start: datetime, days: int) -> np.ndarray:
    t0 = int(start.timestamp())
    t = t0 + 60 * np.arange(days * 1440)
    wd = ((t // 86400) + 3) % 7  # 1970-01-01 was a Thursday: 0 = Monday
    return t[wd < 5]


def flat_venue(**kw):
    return gr.Venue(**{"name": "test", "fee_rate": 0.0, "commission_oz": 0.0, "slip": 0.0, "news_slip": 0.0, **kw})


# ----------------------------------------------------------------------------------------------- data
def _bi5(records):
    return lzma.compress(b"".join(struct.pack(">5if", *r) for r in records), format=lzma.FORMAT_ALONE)


def test_parse_candles_scales_prices_and_drops_empty_minutes():
    raw = _bi5([(0, 2650_100, 2650_300, 2649_900, 2650_500, 3.0),   # sec, open, close, low, high, volume
                (60, 2650_300, 2650_300, 2650_300, 2650_300, 0.0),   # no ticks: dropped
                (120, 2650_300, 2651_000, 2650_200, 2651_200, 1.5)])
    rows = gd.parse_candles(raw, 1_000_000, 1000.0)
    assert rows == [(1_000_000, 2650.1, 2650.5, 2649.9, 2650.3), (1_000_120, 2650.3, 2651.2, 2650.2, 2651.0)]
    assert gd.parse_candles(b"", 0, 1000.0) == []


def test_dukascopy_day_uses_zero_based_month_and_joins_bid_ask():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        px = 2650_000 if "BID" in req.url.path else 2650_250
        return httpx.Response(200, content=_bi5([(0, px, px, px, px, 1.0), (60, px, px, px, px, 1.0)]))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    rows = gd.dukascopy_day(http, "XAUUSD", date(2026, 3, 5))
    assert seen[0] == "/datafeed/XAUUSD/2026/02/05/BID_candles_min_1.bi5"
    t0 = int(datetime(2026, 3, 5, tzinfo=timezone.utc).timestamp())
    assert rows[0] == (t0, 2650.0, 2650.0, 2650.0, 2650.0, 2650.25, 2650.25, 2650.25, 2650.25)
    assert len(rows) == 2


def test_quotes_to_bars_builds_bid_and_ask_ohlc_per_minute():
    t = np.array([60.0, 70, 100, 125, 130])
    bid = np.array([10.0, 11, 9, 20, 21])
    b = gd.quotes_to_bars(t, bid, bid + 0.5)
    assert list(b.t) == [60, 120]
    assert (b.bo[0], b.bh[0], b.bl[0], b.bc[0]) == (10.0, 11.0, 9.0, 9.0)
    assert b.ac[1] == 21.5


# ----------------------------------------------------------------------------------------------- fills
def test_long_pays_the_ask_and_exits_at_the_bid_with_fees():
    t = 60 * np.arange(10)
    b = bars_from_mid(t, np.full(10, 3000.0), spread=0.4, wiggle=0.0)
    v = flat_venue(fee_rate=0.0005, slip=0.1)
    [tr] = gr.simulate(b, [gr.Signal(0, 1, stop=50, hold=3)], v)
    assert tr.entry == pytest.approx(3000.2 + 0.1)      # next bar's ask open + slippage
    assert tr.exit == pytest.approx(3000 - 0.2 - 0.1)   # time exit at the bid close - slippage
    assert tr.reason == "time" and tr.exit_t == t[3] + 60
    assert tr.gross == pytest.approx(-0.6)
    assert tr.costs == pytest.approx(0.0005 * (3000.3 + 2999.7))
    assert tr.mid == pytest.approx(0.0)                 # flat market: the chart shows nothing, the account pays
    assert tr.net == pytest.approx(-0.6 - 3.0)


def test_stop_is_filled_at_the_gap_price_and_beats_a_target_in_the_same_bar():
    t = 60 * np.arange(6)
    mid = np.array([3000, 3000, 3000, 2990, 3000, 3000.0])
    b = bars_from_mid(t, mid, spread=0.0, wiggle=0.0)
    b.bo[3] = b.ao[3] = 2990  # gap: opens below the stop
    [tr] = gr.simulate(b, [gr.Signal(0, 1, stop=5, hold=5)], flat_venue())
    assert tr.reason == "stop" and tr.exit == pytest.approx(2990)  # not at the 2995 stop: the price gapped through
    b2 = bars_from_mid(t, np.full(6, 3000.0), spread=0.0, wiggle=0.0)
    b2.bh[2], b2.bl[2] = 3010, 2990  # one wild bar touches both
    [tr2] = gr.simulate(b2, [gr.Signal(0, 1, stop=5, hold=5, target=5)], flat_venue())
    assert tr2.reason == "stop"


def test_short_exits_at_the_ask_and_one_position_at_a_time():
    t = 60 * np.arange(20)
    mid = 3000 - np.arange(20.0)
    b = bars_from_mid(t, mid, spread=0.2, wiggle=0.0)
    trades = gr.simulate(b, [gr.Signal(0, -1, stop=50, hold=5), gr.Signal(2, -1, stop=50, hold=5), gr.Signal(8, -1, 50, 5)], flat_venue())
    assert len(trades) == 2  # the second signal came while the first trade was open
    assert trades[0].entry == pytest.approx(b.bo[1]) and trades[0].exit == pytest.approx(b.ac[5])


def test_trade_is_closed_before_a_gap_in_the_data():
    t = np.r_[60 * np.arange(5), 60 * np.arange(5) + 10_000]
    b = bars_from_mid(t, np.full(10, 3000.0))
    [tr] = gr.simulate(b, [gr.Signal(0, 1, stop=50, hold=8)], flat_venue())
    assert tr.exit_t == t[4] + 60


# ----------------------------------------------------------------------------------------------- rules
def test_local_clock_follows_daylight_saving():
    winter = int(datetime(2026, 1, 15, 13, 30, tzinfo=timezone.utc).timestamp())
    summer = int(datetime(2026, 7, 15, 12, 30, tzinfo=timezone.utc).timestamp())
    m, _ = gr.local_clock(np.array([winter, summer]), gr.NY)
    assert list(m) == [8 * 60 + 30, 8 * 60 + 30]


def _event_market(seed=0, days=40, drift=12.0, jump=5.0):
    """A random walk where, at 13:30 UTC every weekday, price jumps and then keeps drifting the same way for an hour."""
    rng = np.random.default_rng(seed)
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), days)
    steps = rng.normal(0, 0.3, len(t))
    events = t[(t % 86400) == 13 * 3600 + 1800]
    for e in events:
        i = int(np.searchsorted(t, e))
        sgn = rng.choice([-1, 1])
        steps[i] += sgn * jump
        steps[i + 1:i + 61] += sgn * drift / 60
    return t, 3000 + np.cumsum(steps), events


def test_news_momentum_trades_with_the_first_move_and_fade_against_it():
    t, mid, events = _event_market(days=10)
    b = bars_from_mid(t, mid)
    p = {"wait": 5, "k": 1.0, "hold": 60, "stop_k": 1.0}
    mom, fade = gr.news_momentum(b, events, p), gr.news_fade(b, events, p)
    assert len(mom) == len(events) and [s.side for s in mom] == [-s.side for s in fade]
    j0 = b.index_of(int(events[0]) - 60)
    assert mom[0].side == np.sign(mid[mom[0].i] - mid[j0]) and mom[0].news
    net = np.mean([x.net for x in gr.simulate(b, mom, gr.VENUES["cfd"])])
    assert net > 3  # the planted drift is found and survives costs


def test_breakout_takes_the_first_break_of_the_overnight_range_once_a_day():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 3)
    minute, _ = gr.local_clock(t, gr.LDN)
    mid = 3000 + np.where(minute >= 8 * 60 + 10, 10.0, 0.0) + 0.1 * np.sin(np.arange(len(t)))
    b = bars_from_mid(t, mid)
    sig = gr.breakout(b, np.zeros(0), {"session": "london", "range_h": 6, "window": 120, "buf_k": 0.0, "hold": 240})
    assert len(sig) == 3 and all(s.side == 1 for s in sig)
    assert all(minute[s.i] == 8 * 60 + 10 for s in sig)


def test_session_rule_holds_through_the_session():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 5)
    b = bars_from_mid(t, np.full(len(t), 3000.0))
    sig = gr.session(b, np.zeros(0), {"session": "ny", "side": -1})
    minute, _ = gr.local_clock(t, gr.NY)
    assert sig and all(minute[s.i] == 8 * 60 + 20 and s.hold == 310 and s.side == -1 for s in sig)


def test_every_rule_setting_runs_on_random_data():
    rng = np.random.default_rng(3)
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 15)
    b = bars_from_mid(t, 3000 + np.cumsum(rng.normal(0, 0.3, len(t))))
    events = t[(t % 86400) == 13 * 3600 + 1800]
    for name, (_, rule) in gr.RULES.items():
        for p in rule.settings():
            for s in gr.signals(name, b, events, p):
                assert s.side in (-1, 1) and s.stop > 0 and s.hold > 0 and 0 <= s.i < len(b)


# ----------------------------------------------------------------------------------------------- walk-forward
def test_walk_forward_finds_a_planted_edge_and_rejects_noise(monkeypatch):
    monkeypatch.setattr(research, "TRAIN_MONTHS", 1)
    t, mid, events = _event_market(days=120, seed=5)
    b = bars_from_mid(t, mid)
    months = research.month_starts(datetime(2026, 2, 1, tzinfo=timezone.utc), datetime(2026, 4, 28, tzinfo=timezone.utc))
    r = research.study(b, events, months, with_ml=False)
    row = {(x["rule"], x["venue"], x["kind"]): x for x in r["rules"]}
    mom = row[("news_momentum", "cfd", "pre-registered")]
    assert mom["n"] >= 50 and mom["verdict"].startswith("CANDIDATE")
    assert not row[("news_fade", "cfd", "pre-registered")]["verdict"].startswith("CANDIDATE")
    assert row[("news_momentum", "gate", "walk-forward")]["net_avg"] > 0
    assert not row[("session", "cfd", "pre-registered")]["verdict"].startswith("CANDIDATE")  # a random walk has no session edge
    for x in r["rules"]:
        assert x["n"] == 0 or x["cost_avg"] > 0  # every trade pays something


def test_ml_model_trades_only_out_of_sample(monkeypatch):
    monkeypatch.setattr(research, "TRAIN_MONTHS", 1)
    rng = np.random.default_rng(1)
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 75)
    b = bars_from_mid(t, 3000 + np.cumsum(rng.normal(0, 0.3, len(t))))
    X, groups = research.ml_features(b, np.zeros(0, np.int64))
    months = research.month_starts(datetime(2026, 3, 1, tzinfo=timezone.utc), datetime(2026, 3, 20, tzinfo=timezone.utc))
    r = research.ml_trades(b, X, groups["gold"], months, {"cfd": gr.VENUES["cfd"]})
    assert all(x.entry_t >= months[0] for x in r["cfd"])
    assert r["logloss"] is not None and r["logloss"] > 0.6  # noise: no better than a coin
    assert research.verdict(gr.stats(r["cfd"]), research.cost_stress(r["cfd"])) != "CANDIDATE"


def test_cost_stress_scales_every_cost():
    tr = gr.Trade(0, 0, 60, 1, 100, 101, "time", gross=0.6, mid=1.0, costs=0.2, net=0.4)
    assert research.cost_stress([tr], 1.5) == pytest.approx(1.0 - 1.5 * 0.6)


# ----------------------------------------------------------------------------------------------- calendar
def test_first_fridays_and_forexfactory_titles():
    ev = cal.first_fridays(date(2026, 1, 1), date(2026, 3, 31))
    assert [e["at"].date() for e in ev] == [date(2026, 1, 2), date(2026, 2, 6), date(2026, 3, 6)]
    assert ev[0]["at"].hour == 13 and ev[0]["at"].minute == 30  # 08:30 ET in winter
    assert cal.ff_kind("Non-Farm Employment Change") == "nfp" and cal.ff_kind("Core CPI m/m") == "cpi"
    assert cal.ff_kind("FOMC Statement") == "fomc" and cal.ff_kind("ISM Services PMI") == "other"


def test_forexfactory_feed_keeps_timed_high_impact_usd_only():
    feed = [{"title": "Non-Farm Employment Change", "country": "USD", "date": "2026-12-04T08:30:00-05:00", "impact": "High", "forecast": "50K"},
            {"title": "Bank Holiday", "country": "USD", "date": "2026-12-25T00:00:00-05:00", "impact": "High"},
            {"title": "CPI", "country": "EUR", "date": "2026-12-04T05:00:00-05:00", "impact": "High"},
            {"title": "Retail Sales", "country": "USD", "date": "2026-12-04T08:30:00-05:00", "impact": "Medium"}]
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=feed)))
    ev = cal.ff_events(http)
    assert len(ev) == 1 and ev[0]["kind"] == "nfp" and ev[0]["forecast"] == "50K"
    assert ev[0]["at"] == datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)


def test_fred_release_dates_become_0830_et():
    def handler(req):
        assert req.url.params["release_id"] == "10"
        return httpx.Response(200, json={"release_dates": [{"release_id": 10, "date": "2026-07-14"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    [e] = cal.fred_events(http, "fake-key", "cpi", date(2026, 1, 1))
    assert e["at"] == datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc) and e["kind"] == "cpi"


# ----------------------------------------------------------------------------------------------- DB: calendar, bars, shadow book
@pytest.fixture
def gold_db(db):
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("truncate gold_bars_1m, gold_events, gold_macro, gold_quotes, gold_research, gold_trades")
    return db


@pytest.mark.integration
def test_calendar_and_bars_round_trip(gold_db):
    cal.save(cal.fomc_events())
    cal.save([{"at": datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc), "kind": "fomc", "title": "FOMC Statement", "source": "forexfactory"}])
    ev = cal.load(datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert len(ev) == 1 and ev[0]["at"] == datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)
    gd.save_bars("XAUUSD", "dukascopy", [(1_800_000_000, 1, 2, 0.5, 1.5, 1.2, 2.2, 0.7, 1.7)])
    b = gd.load_bars("XAUUSD", datetime(2027, 1, 1, tzinfo=timezone.utc), datetime(2028, 1, 1, tzinfo=timezone.utc))
    assert list(b.t) == [1_800_000_000] and b.spread[0] == pytest.approx(0.2)
    assert date(2027, 1, 15) in gd.stored_days("XAUUSD")


@pytest.mark.integration
def test_research_without_data_says_so(gold_db):
    r = research.run(months=3)
    assert r["status"] == "no data" and "gold-backfill" in r["note"]
    assert {a["rule"] for a in research.latest_active()} == set(gr.RULES)


def _q(t, bid, spread=0.3):
    return gd.Quote(t, bid, bid + spread, 1.0, 1.0)


@pytest.mark.integration
def test_shadow_trade_fills_after_the_delay_at_the_ask_and_stops_at_the_bid(gold_db):
    from app.gold import live

    t0 = 1_800_000_000
    a = {"rule": "session", "params": {"session": "ny", "side": 1}, "why": "pre-registered"}
    assert live.add_pending(a, gr.Signal(0, 1, stop=5.0, hold=60), t0, 1.0)
    assert not live.add_pending(a, gr.Signal(0, 1, stop=5.0, hold=60), t0, 1.0)  # once per minute
    assert live.step_trades(_q(t0 + 5, 3000), delay_s=15, qty=1.0) == []        # not yet
    [ev] = live.step_trades(_q(t0 + 16, 3000), delay_s=15, qty=1.0)
    assert ev["event"] == "open" and ev["price"] == pytest.approx(3000.3 + live.VENUE.slip)
    assert live.step_trades(_q(t0 + 30, 2996), 15, 1.0) == []
    [ev] = live.step_trades(_q(t0 + 45, 2994), 15, 1.0)
    assert ev["event"] == "stop"
    with psycopg.connect(gold_db) as conn:
        entry, exit_, fees, pnl = conn.execute("select entry, exit, fees, pnl from gold_trades").fetchone()
    assert exit_ == pytest.approx(2994 - live.VENUE.slip)
    assert fees == pytest.approx(live.VENUE.fee_rate * (entry + exit_))
    assert pnl == pytest.approx(exit_ - entry - fees)
    r = live.report(36500)
    assert r["rules"][0]["n"] == 1 and "PAPER" in live.report_text(r)


@pytest.mark.integration
def test_shadow_trade_closes_on_time_and_misses_without_quotes(gold_db):
    from app.gold import live

    t0 = 1_800_000_000
    a = {"rule": "breakout", "params": {}, "why": "walk-forward"}
    live.add_pending(a, gr.Signal(0, -1, stop=50.0, hold=2), t0, 1.0)
    live.add_pending({**a, "rule": "news_fade"}, gr.Signal(0, 1, stop=50.0, hold=1), t0 + 600, 1.0)
    live.step_trades(_q(t0 + 20, 3000), 15, 1.0)
    [ev] = live.step_trades(_q(t0 + 121, 2990), 15, 1.0)
    assert ev["event"] == "time" and ev["rule"] == "breakout/wf" and ev["pnl"] > 0
    live.step_trades(_q(t0 + 700, 2990), 15, 1.0)  # the news_fade trade's minute has passed with no quote after its delay
    with psycopg.connect(gold_db) as conn:
        assert conn.execute("select status from gold_trades where rule = 'news_fade/wf'").fetchone()[0] == "missed"


@pytest.mark.integration
def test_live_minute_turns_a_closed_bar_into_a_pending_trade(gold_db):
    from app.gold import live

    # quotes every 10 s for two hours ending right after 08:20 ET (13:20 UTC in winter)
    start = int(datetime(2027, 1, 12, 11, 20, tzinfo=timezone.utc).timestamp())
    for k in range(0, 2 * 3600 + 20, 10):
        gd.save_quote(_q(start + k, 3000 + 0.01 * k))
    now = start + 2 * 3600 + 61  # 13:21:01 UTC: the 13:20 bar (08:20 ET) has closed
    bars = gd.load_quote_bars(datetime.fromtimestamp(start, tz=timezone.utc))
    active = [{"rule": "session", "params": {"session": "ny", "side": 1}, "why": "pre-registered"}]
    got = live.new_signals(bars, np.zeros(0, np.int64), active, now)
    assert len(got) == 1 and got[0][2] == start + 2 * 3600 + 60
    assert live.new_signals(bars, np.zeros(0, np.int64), active, now + 60) == []  # only the minute that just closed
