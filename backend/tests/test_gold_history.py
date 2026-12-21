"""Gold, 2026-12-11 second round: 20 years of daily candles, the break-even stop, results in R, the luck bar, one
risk-sized account, and the low-cost agent on a broker's real quotes."""
from datetime import datetime, timezone

import httpx
import numpy as np
import psycopg
import pytest

from app.gold import agents as ag
from app.gold import data as gd
from app.gold import history
from app.gold import research
from app.gold import rules as gr
from tests.test_gold import _bi5, _q, bars_from_mid, flat_venue, gold_db, weekday_minutes  # noqa: F401  (gold_db is a fixture)

DAY = 86400


def _days(n, start=datetime(2003, 1, 1, tzinfo=timezone.utc)):
    """n weekdays of daily timestamps (00:00 UTC)."""
    t = int(start.timestamp()) + DAY * np.arange(int(n * 1.45) + 10)
    return t[((t // DAY) + 3) % 7 < 5][:n]


# ----------------------------------------------------------------------------------------------- daily data
def test_dukascopy_year_reads_the_yearly_day_file_and_joins_bid_ask():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if "2001" in req.url.path:
            return httpx.Response(404)
        ask = "ASK" in req.url.path
        recs = [(0, 1000_000, 1001_000, 999_000, 1002_000, 5.0),          # 1 Jan: sec from the year start
                (DAY, 1001_000, 1003_000, 1000_500, 1004_000, 4.0),
                (2 * DAY, 1003_000, 1003_000, 1003_000, 1003_000, 0.0)]  # no trading: dropped
        if ask:
            recs = [(s, o + 500, c + 500, lo + 500, hi + 500, v) for s, o, c, lo, hi, v in recs]
        return httpx.Response(200, content=_bi5(recs))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        rows = history.dukascopy_year(http, "XAUUSD", 2004)
        assert history.dukascopy_year(http, "XAUUSD", 2001) == []
    y0 = int(datetime(2004, 1, 1, tzinfo=timezone.utc).timestamp())
    assert seen[:2] == ["/datafeed/XAUUSD/2004/BID_candles_day_1.bi5", "/datafeed/XAUUSD/2004/ASK_candles_day_1.bi5"]
    assert [r[0] for r in rows] == [y0, y0 + DAY]
    assert rows[0][1:5] == (1000.0, 1002.0, 999.0, 1001.0) and rows[0][5:] == (1000.5, 1002.5, 999.5, 1001.5)


def test_daily_candles_from_minute_bars():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 3)
    mid = 3000 + np.arange(len(t)) * 0.01
    d = history.from_minutes(bars_from_mid(t, mid, wiggle=0.0))
    assert len(d) == 3 and list(np.diff(d.t)) == [DAY, DAY]
    first = t < t[0] + DAY
    assert d.bc[0] == pytest.approx(mid[first][-1] - 0.1) and d.bh[0] == pytest.approx(mid[first].max() - 0.1)
    assert d.ao[1] == pytest.approx(mid[~first][0] - 0.01 + 0.1)   # the open of day 2 = its first minute's open


def test_trend_rules_on_daily_bars_follow_the_trend_and_respect_long_only():
    t = _days(400)
    up = bars_from_mid(t, 1000 + 2.0 * np.arange(400) + 5 * np.sin(np.arange(400)))
    down = bars_from_mid(t, 2000 - 2.0 * np.arange(400) + 5 * np.sin(np.arange(400)))
    for name, (fn, rule) in history.RULES.items():
        sig = fn(up, None, rule.default)
        assert sig and all(s.side == 1 and s.overnight and s.hold == 20 and s.stop > 0 for s in sig), name
        assert all(s.side == -1 for s in fn(down, None, rule.default)), name
        assert fn(down, None, dict(rule.default, long_only=True)) == [], name
        tr = gr.simulate(up, sig, flat_venue())
        assert tr and all(x.side == 1 for x in tr) and sum(x.net for x in tr) > 0, name
        assert all(x.exit_t - x.entry_t >= 19 * DAY for x in tr[:-1] if x.reason == "time"), name  # 20 trading days, through weekends


def test_the_daily_study_runs_walk_forward_by_era_and_against_holding():
    rng = np.random.default_rng(7)
    t = _days(6200)  # 2003 -> 2026
    mid = 400 * np.exp(np.cumsum(rng.normal(0.0002, 0.011, len(t))))
    d = bars_from_mid(t, mid, spread=0.3, wiggle=0.5)
    r = history.study(d)
    assert r["status"] == "done" and r["test_from"] == 2006
    assert {(x["rule"], x["venue"], x["kind"]) for x in r["rows"]} == {
        (n, v, k) for n in history.RULES for v in ("gate", "cfd", "etf") for k in ("pre-registered", "walk-forward")}
    wf = [x for x in r["rows"] if x["kind"] == "walk-forward" and x.get("n")]
    assert wf and all(set(x["eras"]) == {e[0] for e in history.ERAS} for x in wf)
    assert all(x["n"] == sum(e["n"] for e in x["eras"].values()) for x in wf)   # every out-of-sample trade sits in one era
    assert all("vs_holding" in x for x in r["rows"] if x["venue"] == "etf" and x.get("n"))
    assert r["luck_bar"] >= 2.5 and set(r["portfolio"]) == {"gate", "cfd", "etf"}
    text = history.report_text(dict(r, backfill=None, check={"days_compared": 30, "median_close_gap_usd": 0.4}))
    assert "Luck bar" in text and "2011-15 bear" in text and "buy and hold" in text and "Verdict" in text


def test_vs_holding_compares_total_return_and_worst_drop():
    t = _days(5)
    d = bars_from_mid(t, [100, 120, 60, 90, 110])
    tr = [gr.Trade(int(t[0]), int(t[0]), int(t[1]), 1, 100, 120, "time", 20, 20, 0, 20, 10)]
    h = history.vs_holding(d, tr, int(t[0]))
    assert h["rule_total_pct"] == pytest.approx(20) and h["rule_worst_drop_pct"] == 0
    assert h["hold_total_pct"] == pytest.approx(10, abs=0.5) and h["hold_worst_drop_pct"] == pytest.approx(50, abs=0.5)


# ----------------------------------------------------------------------------------------------- break-even stop
def test_break_even_stop_turns_a_round_trip_into_a_scratch():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 1)[:60]
    mid = np.r_[np.full(5, 3000.0), np.linspace(3000, 3003, 10), np.linspace(3003, 2990, 45)]  # +3 then down through the stop
    b = bars_from_mid(t, mid, spread=0.0, wiggle=0.0)
    plain = gr.simulate(b, [gr.Signal(0, 1, stop=4.0, hold=59, target=10.0)], flat_venue())
    be = gr.simulate(b, [gr.Signal(0, 1, stop=4.0, hold=59, target=10.0, be=2.0)], flat_venue())
    assert plain[0].reason == "stop" and plain[0].net == pytest.approx(-4.0)
    assert be[0].reason == "stop" and be[0].net == pytest.approx(0.0) and be[0].exit_t < plain[0].exit_t
    assert be[0].risk == 4.0 and gr.stats(plain)["r_avg"] == pytest.approx(-1.0)
    never = gr.simulate(b, [gr.Signal(0, 1, stop=4.0, hold=59, be=5.0)], flat_venue())  # +5 never reached: same as plain
    assert never[0].net == pytest.approx(-4.0)
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 1)
    minute, _ = gr.local_clock(t, gr.LDN)
    wave = np.where(minute < 7 * 60, 7.5 * np.sin(np.arange(len(t)) / 40.0), 0.0) + np.where(minute >= 7 * 60 + 30, 30.0, 0.0)
    rb = gr.RULES["range_breakout"][1]
    sig = gr.range_breakout(bars_from_mid(t, 3000 + wave), np.zeros(0), rb.default)
    assert len(sig) == 1 and sig[0].be == pytest.approx(1.5 * sig[0].stop)
    assert gr.range_breakout(bars_from_mid(t, 3000 + wave), np.zeros(0), dict(rb.default, be_r=None))[0].be is None


# ----------------------------------------------------------------------------------------------- luck bar, one account
def test_the_luck_bar_rises_with_the_number_of_tests():
    assert research.luck_bar(1) == 2.0 and research.luck_bar(10) < research.luck_bar(35) < research.luck_bar(200)
    assert 2.9 < research.luck_bar(35) < 3.1
    base = {"n": 80, "t_stat": 2.5, "verdict": "CANDIDATE: ..."}
    rows = [dict(base) for _ in range(35)]
    bar = research.apply_luck_bar(rows)
    assert bar == research.luck_bar(35) and all(r["verdict"].startswith("promising") for r in rows)
    rows = [dict(base, t_stat=3.5)] + [{"n": 80, "t_stat": 0.1, "verdict": "no"} for _ in range(5)]
    research.apply_luck_bar(rows)
    assert rows[0]["verdict"].startswith("CANDIDATE")


def _tr(day, hour, net, risk=2.0):
    t = int(datetime(2026, 3, day, hour, tzinfo=timezone.utc).timestamp())
    return gr.Trade(t, t, t + 1800, 1, 3000, 3000 + net, "time", net, net, 0.0, net, risk)


def test_one_account_sizes_each_trade_to_its_stop_and_stops_for_the_day():
    # each trade risks 0.5% of $10,000 = $50 at its stop: a -2 R trade loses $100; after -$200 in a day no new trades
    day1 = [_tr(2, h, -4.0) for h in (1, 2, 3)]            # -100, -100, then the day stop: skipped
    day2 = [_tr(3, 1, 3.0, risk=1.0), _tr(3, 2, 3.0, risk=6.0)]  # +3 R = +150, +0.5 R = +25
    pf = research.portfolio(day1 + day2)
    assert pf["n"] == 4 and pf["skipped_by_day_stop"] == 1
    assert pf["max_drawdown_pct"] == pytest.approx(2.0)
    assert research.portfolio([]) == {"n": 0}


# ----------------------------------------------------------------------------------------------- broker quotes
def test_oanda_quote_reads_the_best_bid_ask_and_falls_back_quietly():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.path.endswith("/bad/pricing"):
            return httpx.Response(401, json={"errorMessage": "Insufficient authorization"})
        status = "non-tradeable" if req.url.path.endswith("/closed/pricing") else "tradeable"
        return httpx.Response(200, json={"prices": [{"instrument": "XAU_USD", "status": status, "tradeable": status == "tradeable",
                                                     "bids": [{"price": "3000.12", "liquidity": 100}],
                                                     "asks": [{"price": "3000.52", "liquidity": 100}]}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        q = gd.oanda_quote(http, "tok", "acct")
        assert q is not None and (q.bid, q.ask) == (3000.12, 3000.52)
        assert gd.oanda_quote(http, "tok", "closed") is None and gd.oanda_quote(http, "tok", "bad") is None
        assert gd.oanda_quote(http, "", "acct") is None and len(calls) == 3
    assert calls[0].url.host == "api-fxpractice.oanda.com" and calls[0].url.params["instruments"] == "XAU_USD"
    assert calls[0].headers["authorization"] == "Bearer tok"


def test_lowcost_agent_prices_on_the_broker_when_it_can_and_replays_like_the_cfd_venue():
    lc, real = ag.BY_NAME["lowcost"], ag.BY_NAME["realistic"]
    from app.gold import live
    gate = _q(1_800_000_000, 3000.0, spread=0.02)
    assert live.agent_quote(lc, gate, None) == (pytest.approx(2999.75), pytest.approx(3000.27), "gate")
    broker = gd.Quote(1_800_000_005, 2999.8, 3000.3, 1, 1)
    assert live.agent_quote(lc, gate, broker) == (2999.8, 3000.3, "broker")
    assert live.agent_quote(lc, gate, gd.Quote(1_799_999_000, 1, 2, 1, 1))[2] == "gate"   # stale: not used
    assert live.agent_quote(real, gate, broker) == (3000.0, 3000.02, "gate")             # Gate agents stay on Gate
    v, cfd = lc.venue, gr.VENUES["cfd"]
    assert (v.fee_rate, v.commission_oz, v.slip, v.news_slip, v.swap_day) == (cfd.fee_rate, cfd.commission_oz, cfd.slip, cfd.news_slip, cfd.swap_day)


@pytest.mark.integration
def test_live_break_even_and_broker_fills(gold_db):  # noqa: F811
    from app.gold import live

    t0 = 1_800_000_000  # Friday 03:00 ET: spot gold is open
    a = {"rule": "range_breakout", "params": {"be_r": 1.5}, "why": "pre-registered"}
    assert live.add_pending(a, gr.Signal(0, 1, stop=4.0, hold=600, target=10.0, be=6.0), t0, 1.0) == 4
    broker = gd.Quote(t0 + 20, 2999.9, 3000.4, 1, 1)
    live.step_trades(_q(t0 + 20, 3000, spread=0.02), broker)
    live.step_trades(_q(t0 + 61, 3000, spread=0.02), gd.Quote(t0 + 61, 2999.9, 3000.4, 1, 1))
    with psycopg.connect(gold_db) as conn:
        rows = {r[0]: r[1:] for r in conn.execute("select agent, entry, stop, params->>'px', params->>'be_d' from gold_trades")}
    assert rows["lowcost"][0] == pytest.approx(3000.5) and rows["lowcost"][2] == "broker"   # the broker's ask + $0.10
    assert rows["realistic"][0] == pytest.approx(3000.12) and rows["realistic"][2] == "gate"
    assert all(float(r[3]) == 6.0 for r in rows.values())
    ev = live.step_trades(_q(t0 + 120, 3006.6, spread=0.02))   # +6 or more for the Gate agents; the broker agent (+5.85) not
    assert {e["event"] for e in ev} == {"break-even"} and {e["agent"] for e in ev} == {"optimistic", "realistic", "pessimistic"}
    ev = live.step_trades(_q(t0 + 180, 2999, spread=0.02))     # back down: out at the entry, not at -4
    assert {e["event"] for e in ev} == {"stop"} and len(ev) == 3
    with psycopg.connect(gold_db) as conn:
        out = {r[0]: r[1:] for r in conn.execute("select agent, status, exit, pnl from gold_trades")}
    for name in ("optimistic", "realistic", "pessimistic"):
        assert out[name][0] == "closed" and out[name][1] == pytest.approx(2999 - ag.BY_NAME[name].slip)
        assert out[name][1] - rows[name][0] > -2                       # about the entry (less the slippage), not the -4 stop
    assert out["lowcost"][0] == "open"   # its stop is still 2996.50, and it never moved to break-even


def test_the_live_book_trades_only_the_named_rules():
    from app.gold import live
    act = [{"rule": "donchian"}, {"rule": "range_breakout"}, {"rule": "session"}, {"rule": "trend"}]
    assert [a["rule"] for a in live.live_rules(act, "range_breakout, session,trend")] == ["range_breakout", "session", "trend"]
    assert live.live_rules(act, "") == act
