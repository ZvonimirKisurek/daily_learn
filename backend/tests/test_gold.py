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


def test_release_days_are_real_ones_where_published():
    assert cal.first_fridays(date(2021, 1, 1), date(2021, 1, 31))[0]["at"].date() == date(2021, 1, 8)     # not on New Year's Day
    assert cal.first_fridays(date(2027, 1, 1), date(2027, 12, 31)) == []
    ev = cal.bls_events()
    assert len(ev) == 24 and date(2027, 1, 8) in {e["at"].date() for e in ev if e["kind"] == "nfp"}
    assert {date.fromisoformat(d).weekday() for d in cal.BLS_DAYS["nfp"]} == {4} and {date.fromisoformat(d).weekday() for d in cal.FOMC_DAYS} <= {2, 3}


def test_gold_is_closed_on_its_holidays():
    from datetime import datetime, timezone

    def is_open(*a):
        return bool(gr.spot_open(np.array([int(datetime(*a, tzinfo=timezone.utc).timestamp())]))[0])
    assert is_open(2026, 12, 31, 21) and not is_open(2026, 12, 31, 23, 30) and not is_open(2027, 1, 1, 15)   # New Year, from 18:00 New York
    assert not is_open(2026, 4, 3, 14) and is_open(2026, 4, 2, 14) and is_open(2026, 4, 5, 23)               # Good Friday 2026
    assert not is_open(2024, 12, 25, 12) and is_open(2024, 12, 25, 23, 30) and is_open(2024, 12, 26, 12)
    easters = {2000: (4, 21), 2008: (3, 21), 2019: (4, 19), 2024: (3, 29), 2027: (3, 26), 2038: (4, 23)}
    assert all((date(y, *d) - date(1970, 1, 1)).days in gr.closed_days(y) for y, d in easters.items())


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


def test_both_halves_must_be_positive():
    def tr(t, net):
        return gr.Trade(t, t, t + 60, 1, 0, 0, "time", net, net, 0, net)
    assert research.halves_positive([tr(1, 1), tr(2, 1), tr(3, 2), tr(4, -1)])
    assert not research.halves_positive([tr(1, -5), tr(2, -1), tr(3, 9), tr(4, 9)])  # all the profit in one stretch
    st = {"n": 60, "net_avg": 1.0, "t_stat": 3.0, "months_positive": 0.7, "mid_t": 3.0}
    assert research.verdict(st, 0.5, True).startswith("CANDIDATE") and not research.verdict(st, 0.5, False).startswith("CANDIDATE")


def _q(t, bid, spread=0.3):
    return gd.Quote(t, bid, bid + spread, 1.0, 1.0)


@pytest.mark.integration
def test_three_agents_fill_the_same_signal_at_their_own_delay_slippage_and_fee(gold_db):
    from app.gold import agents as ag
    from app.gold import live

    t0 = 1_800_000_000  # Friday 03:00 ET: spot gold is open
    a = {"rule": "session", "params": {"session": "ny", "side": 1}, "why": "pre-registered"}
    assert live.add_pending(a, gr.Signal(0, 1, stop=5.0, hold=60), t0, 1.0) == 4
    assert live.add_pending(a, gr.Signal(0, 1, stop=5.0, hold=60), t0, 1.0) == 0  # once per minute and agent
    opened = {e["agent"]: e["price"] for e in live.step_trades(_q(t0 + 1, 3000))}
    assert opened == {"optimistic": 3000.3}                                       # a bot: at once, at the ask
    opened = {e["agent"]: e["price"] for e in live.step_trades(_q(t0 + 16, 3000))}
    assert opened == {"realistic": pytest.approx(3000.4), "lowcost": pytest.approx(3000.65)}  # 15 s late; + half a broker spread
    assert live.step_trades(_q(t0 + 30, 2999)) == []
    opened = {e["agent"]: e["price"] for e in live.step_trades(_q(t0 + 61, 3001))}
    assert opened == {"pessimistic": pytest.approx(3001.6)}                       # 60 s late, $0.30 worse, price moved
    closed = {e["agent"]: e for e in live.step_trades(_q(t0 + 90, 2994))}
    assert {e["event"] for e in closed.values()} == {"stop"} and len(closed) == 4
    with psycopg.connect(gold_db) as conn:
        rows = {r[0]: r[1:] for r in conn.execute("select agent, entry, exit, fees, pnl from gold_trades")}
    for name, (entry, exit_, fees, pnl) in rows.items():
        agent = ag.BY_NAME[name]
        assert exit_ == pytest.approx(2994 - agent.spread_add - agent.slip)
        assert fees == pytest.approx(agent.fee_rate * (entry + exit_) + 2 * agent.commission_oz)
        assert pnl == pytest.approx(exit_ - entry - fees)
    assert rows["optimistic"][3] > rows["realistic"][3] > rows["pessimistic"][3]
    r = live.report(36500)
    assert r["agents"]["realistic"]["closed"] == 1 and r["agents"]["realistic"]["by_rule"]["session"]["n"] == 1
    assert "PAPER" in live.report_text(r) and "PESSIMISTIC" in live.report_text(r)


@pytest.mark.integration
def test_trades_close_on_time_and_at_the_daily_break_and_miss_while_closed(gold_db):
    from app.gold import live

    t0 = 1_800_000_000
    a = {"rule": "breakout", "params": {}, "why": "walk-forward"}
    live.add_pending(a, gr.Signal(0, -1, stop=50.0, hold=2), t0, 1.0)
    live.step_trades(_q(t0 + 70, 3000))
    ev = live.step_trades(_q(t0 + 121, 2990))
    assert {e["event"] for e in ev} == {"time"} and {e["rule"] for e in ev} == {"breakout/wf"} and all(e["pnl"] > 0 for e in ev)
    brk = int(datetime(2027, 1, 15, 22, 0, tzinfo=timezone.utc).timestamp())  # Friday 17:00 ET: spot gold closes
    live.add_pending({**a, "rule": "news_fade"}, gr.Signal(0, 1, stop=50.0, hold=600), brk - 120, 1.0)
    live.step_trades(_q(brk - 50, 3000))
    ev = live.step_trades(_q(brk + 5, 3001))
    assert {e["event"] for e in ev} == {"market close"} and len(ev) == 4
    live.add_pending({**a, "rule": "session"}, gr.Signal(0, 1, stop=50.0, hold=600), brk + 60, 1.0)
    live.step_trades(_q(brk + 90, 3001))
    with psycopg.connect(gold_db) as conn:
        assert {r[0] for r in conn.execute("select status from gold_trades where rule = 'session/wf'")} == {"missed"}


def test_spot_market_hours():
    def at(*a):
        return int(datetime(*a, tzinfo=timezone.utc).timestamp())
    t = np.array([at(2027, 1, 15, 21, 59), at(2027, 1, 15, 22, 0), at(2027, 1, 16, 12, 0), at(2027, 1, 17, 22, 59),
                  at(2027, 1, 17, 23, 0), at(2027, 1, 18, 22, 30), at(2027, 1, 18, 23, 5)])
    assert list(gr.spot_open(t)) == [True, False, False, False, True, False, True]


def test_volatility_ignores_tick_density_and_gaps():
    t = 60 * np.arange(6)
    b = bars_from_mid(t, [100, 101, 100, 101, 100, 101], wiggle=5.0)  # wild highs/lows do not matter
    assert gr.ranges(b, 5)[-1] == pytest.approx(1.0)
    t2 = np.r_[60 * np.arange(3), 60 * np.arange(3) + 100_000]
    b2 = bars_from_mid(t2, [100, 101, 100, 150, 151, 150])
    assert gr.ranges(b2, 10)[-1] == pytest.approx(1.0)  # the 50-dollar weekend jump is not volatility


def test_paper_ping_text():
    from app.gold import live

    e = {"agent": "realistic", "rule": "breakout", "side": 1, "event": "open", "price": 3700.4, "stop": 3690.0,
         "close_by": datetime(2027, 1, 15, 12, 0, tzinfo=timezone.utc)}
    txt = live.alert_text(e, "Europe/Berlin")
    assert txt.startswith("[PAPER]") and "BUY" in txt and "3690.00" in txt and "13:00" in txt
    txt = live.alert_text({**e, "event": "stop", "entry": 3700.4, "price": 3690.0, "pnl": -14.1})
    assert "closed on stop" in txt and "-14.10 USD" in txt


@pytest.mark.integration
def test_gold_command_in_telegram(gold_db):
    from app import assistant
    from app.config import Settings

    s = Settings(telegram_chat_id="1")
    assert "Gold shadow agents" in assistant.handle(s, "/gold") and "no signals yet" in assistant.handle(s, "/gold")
    assert assistant.handle(s, "/gold", chat="999") == "Only the owner can do that."
    assert "/gold" in assistant.help_text(s, guest=False) and "/gold" not in assistant.help_text(s, guest=True)
    with psycopg.connect(gold_db, autocommit=True) as conn:
        conn.execute("""insert into gold_research (months, report) values (24, %s)""",
                     (psycopg.types.json.Jsonb({"from": "2025-01-01", "to": "2026-12-01", "verdict": "nothing survives costs out of sample",
                                                "agents": {"realistic": {"breakout": {"n": 100, "net_avg": -1.5}}}}),))
    txt = assistant.handle(s, "gold")
    assert "breakout -1.50 (100)" in txt and "nothing survives" in txt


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


def test_fred_key_is_redacted_from_logs():
    from app.logsafe import redact

    url = 'GET https://api.stlouisfed.org/fred/release/dates?release_id=50&api_key=cd1f0a10ffff&file_type=json "HTTP/1.1 200 OK"'
    assert redact(url) == 'GET https://api.stlouisfed.org/fred/release/dates?release_id=50&api_key=<redacted>&file_type=json "HTTP/1.1 200 OK"'


def test_dukascopy_busy_is_retried(monkeypatch):
    monkeypatch.setattr(gd.time, "sleep", lambda s: None)
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) <= 2:
            return httpx.Response(503)
        return httpx.Response(200, content=_bi5([(0, 2650_000, 2650_000, 2650_000, 2650_000, 1.0)]))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert len(gd.dukascopy_day(http, "XAUUSD", date(2026, 3, 5))) == 1
    assert len(calls) == 4  # BID: 503, 503, 200; ASK: 200


@pytest.mark.integration
def test_mute_btc_pings_keeps_the_morning_report(gold_db):
    from app import assistant
    from app.config import Settings

    with psycopg.connect(gold_db, autocommit=True) as conn:
        conn.execute("truncate assistant_state, bot_users")
    s = Settings(telegram_chat_id="42")
    assert "muted" in assistant.handle(s, "/mute")
    assert assistant.recipients(s, signals=True) == [] and [c for c, _ in assistant.recipients(s)] == ["42"]
    assert assistant.handle(s, "/mute", chat="555") == "Only the owner can do that."
    assert "back on" in assistant.handle(s, "/unmute")
    assert [c for c, _ in assistant.recipients(s, signals=True)] == ["42"]
    assert "Gold pings muted" in assistant.handle(s, "/mute gold") and assistant.get_state("gold_muted") is True


@pytest.mark.integration
def test_gold_pings_respect_mute(gold_db):
    from app import assistant
    from app.config import Settings
    from app.gold import live

    sent = []

    class Bot:
        def notify(self, text, chat=None):
            sent.append(text)

    lv = live.Live.__new__(live.Live)
    lv.s, lv.bot = Settings(), Bot()
    ev = [{"agent": "realistic", "rule": "session", "side": 1, "event": "time", "entry": 1.0, "price": 2.0, "pnl": 1.0},
          {"agent": "optimistic", "rule": "session", "side": 1, "event": "time", "entry": 1.0, "price": 2.0, "pnl": 1.0}]
    assistant.set_state("gold_muted", None)
    lv.alert(ev)
    assert len(sent) == 1  # realistic agent only
    assistant.set_state("gold_muted", True)
    lv.alert(ev)
    assert len(sent) == 1
    assistant.set_state("gold_muted", None)


@pytest.mark.integration
def test_morning_report_has_every_btc_and_gold_agent(gold_db):
    from app.updown import daily

    parts = daily.agents_report()
    text = "\n".join(parts)
    assert "Shadow agents" in text and "Gold shadow agents" in text
    assert "PESSIMISTIC" in text and "OPTIMISTIC" in text


# ----------------------------------------------------------------------------------------------- the alarm
@pytest.mark.integration
def test_the_alarm_tells_once_and_says_when_it_is_over(gold_db, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app import assistant
    from app.config import Settings
    from app.gold import watch

    sent = []

    class Bot:
        def notify(self, text, chat=None):
            sent.append(text)
    monkeypatch.setattr(assistant, "from_settings", lambda s, http=None: Bot())
    s, now = Settings(), datetime(2027, 1, 6, 15, 7, tzinfo=timezone.utc)

    def alive(quotes=None, model=None):
        with psycopg.connect(gold_db, autocommit=True) as conn:
            if quotes:
                conn.execute("insert into gold_quotes (t, bid, ask) values (%s, 1, 2)", (quotes,))
            if model:
                conn.execute("insert into gold_deep_log (t, model, price, p, book, net, net_daily, net_weekly, trust_book, trust_net, drift, up, doubt) values (%s, 1, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0.5, 0)", (model,))
    with psycopg.connect(gold_db, autocommit=True) as conn:
        conn.execute("truncate gold_deep_log")
        conn.execute("""insert into gold_bars_1m (symbol, source, t, bo, bh, bl, bc, ao, ah, al, ac) values ('XAUUSD', 'dukascopy', %s, 1, 1, 1, 1, 1, 1, 1, 1)""", (now - timedelta(days=1),))
    cal.save(cal.fomc_events())
    for k in (watch.STATE, "gold_muted", "paused"):
        assistant.set_state(k, None)
    alive(now - timedelta(minutes=1), now - timedelta(hours=1))
    assert watch.run(s, now) == {"silent": [], "told": 0}
    later = now + timedelta(hours=3)                                   # both stop
    assert watch.run(s, later)["silent"] == ["model", "prices"] and sent == []          # maybe only a restart
    assert watch.run(s, later)["told"] == 2 and "no money is at risk" in sent[0] and "gold-deep" in "".join(sent)
    assert watch.run(s, later)["told"] == 0
    alive(later, later)
    assert watch.run(s, later)["told"] == 2 and all("back" in x for x in sent[2:]) and assistant.get_state(watch.STATE) is None
    assert "skipped" in watch.run(s, datetime(2027, 1, 9, 12, tzinfo=timezone.utc))     # Saturday
    end = datetime(2027, 11, 3, 15, tzinfo=timezone.utc)
    alive(end, end)
    assert watch.problems(end).keys() >= {"calendar"}


def test_quiet_hours_do_not_count():
    from datetime import datetime, timezone

    from app.gold import watch
    fri, sun = datetime(2027, 1, 8, 21, 0, tzinfo=timezone.utc), datetime(2027, 1, 10, 23, 30, tzinfo=timezone.utc)
    assert watch.open_hours(fri, sun) == pytest.approx(1.5, abs=0.1)
