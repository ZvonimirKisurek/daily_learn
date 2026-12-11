"""Gold rules added 2026-12-11 (Asian-range breakout, Donchian, daily trend), longer holds, the low-cost agent."""
from datetime import datetime, timezone

import numpy as np
import psycopg
import pytest

from app.gold import agents as ag
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr
from tests.test_gold import _q, bars_from_mid, flat_venue, gold_db, weekday_minutes  # noqa: F401  (gold_db is a fixture)

RB = gr.RULES["range_breakout"][1].default


def test_range_breakout_trades_the_first_break_of_a_reasonable_asian_range():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 3)
    minute, _ = gr.local_clock(t, gr.LDN)
    # a $15 range (0.5%) from 01:00 to 07:00 London, a break up at 07:30
    wave = np.where(minute < 7 * 60, np.sin(np.arange(len(t)) / 40.0), 0.0)
    mid = 3000 + 7.5 * wave + np.where(minute >= 7 * 60 + 30, 30.0, 0.0)
    sig = gr.range_breakout(bars_from_mid(t, mid), np.zeros(0), RB)
    assert len(sig) == 3 and all(s.side == 1 for s in sig)
    for s in sig:
        assert minute[s.i] >= 7 * 60 and s.target == pytest.approx(2.5 * s.stop) and s.stop <= 0.006 * 3030
        assert minute[s.i] + s.hold == 20 * 60                                   # flat by 20:00 London
    tiny = 3000 + 0.5 * wave + np.where(minute >= 7 * 60 + 30, 30.0, 0.0)
    assert gr.range_breakout(bars_from_mid(t, tiny), np.zeros(0), RB) == []    # a range under 0.30%: skipped
    assert len(gr.range_breakout(bars_from_mid(t, tiny), np.zeros(0), dict(RB, min_w=0.0))) == 3


def test_donchian_signals_fresh_breaks_at_15_minute_closes_only():
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), 2)
    mid = 3000 + np.where(np.arange(len(t)) > 600, 0.02 * (np.arange(len(t)) - 600), 0.0)   # flat, then a steady rise
    sig = gr.donchian(bars_from_mid(t, mid), np.zeros(0), {"n": 20, "hold": 240})
    assert len(sig) == 1 and (t[sig[0].i] + 60) % 900 == 0 and sig[0].side == 1  # one signal per fresh break, not every bar


def _daily_market(days=80, slope=0.0, seed=1):
    rng = np.random.default_rng(seed)
    t = weekday_minutes(datetime(2026, 1, 5, tzinfo=timezone.utc), days)
    return t, 3000 + slope * np.arange(len(t)) + np.cumsum(rng.normal(0, 0.05, len(t)))


def test_trend_holds_for_days_through_breaks_and_weekends_and_pays_swap():
    t, mid = _daily_market(slope=0.01)
    b = bars_from_mid(t, mid)
    p = dict(gr.RULES["trend"][1].default)
    sig = gr.trend(b, np.zeros(0), p)
    minute, _ = gr.local_clock(t, gr.NY)
    assert sig and all(minute[s.i] == 15 * 60 + 55 and s.overnight and s.until for s in sig)
    assert sum(s.side > 0 for s in sig) > 0.9 * len(sig)                    # a rising market: mostly long
    s0 = sig[0]
    assert datetime.fromtimestamp(s0.until, gr.NY).weekday() < 5 and s0.until - t[s0.i] >= 5 * 86400
    v = flat_venue(swap_day=0.001)
    tr = gr.simulate(b, sig, v)
    assert tr and all(x.reason in ("time", "stop") for x in tr)
    held = [x for x in tr[:-1] if x.reason == "time"]  # the last one is cut by the end of the data
    assert held and all(x.exit_t - x.entry_t > 4 * 86400 for x in held)      # not cut at the daily break or the weekend
    x = held[0]
    assert x.costs == pytest.approx(0.001 * x.entry * gr.rollovers(x.entry_t, x.exit_t)) and gr.rollovers(x.entry_t, x.exit_t) >= 5


def test_an_etf_only_takes_longs():
    t, mid = _daily_market(slope=-0.01)
    b = bars_from_mid(t, mid)
    sig = gr.trend(b, np.zeros(0), dict(gr.RULES["trend"][1].default))
    assert sig and all(s.side < 0 for s in sig[5:])
    assert gr.simulate(b, sig, gr.VENUES["etf"]) == [] and gr.simulate(b, sig, gr.VENUES["cfd"])
    assert all(s.side > 0 for s in gr.trend(b, np.zeros(0), dict(gr.RULES["trend"][1].default, long_only=True)))


def test_a_bull_market_does_not_make_an_always_long_rule_a_candidate():
    t, mid = _daily_market(days=200, slope=0.004, seed=4)
    b = bars_from_mid(t, mid, spread=0.01, wiggle=0.0)
    trades = gr.simulate(b, gr.trend(b, np.zeros(0), dict(gr.RULES["trend"][1].default, long_only=True)), flat_venue())
    drift_s = (mid[-1] - mid[0]) / (t[-1] - t[0])
    st = gr.stats(trades)
    assert st["net_avg"] > 0
    assert research.verdict(dict(st, t_stat=5.0, months_positive=1.0, n=60), 1.0, True, research.drift_avg(trades, drift_s)).startswith(
        "profitable, but no better than holding gold")


def test_lowcost_agent_charges_commission_and_swap_not_gates_fee():
    lc = ag.BY_NAME["lowcost"]
    t0 = int(datetime(2027, 1, 13, 20, 0, tzinfo=timezone.utc).timestamp())  # Wednesday 15:00 ET
    assert lc.costs(3000, 3010, t0, t0 + 3600) == pytest.approx(0.07)            # same day: commission only
    assert lc.costs(3000, 3010, t0, t0 + 86400) == pytest.approx(0.07 + 0.0002 * 3000)  # one rollover at 17:00 ET
    assert ag.BY_NAME["realistic"].costs(3000, 3010, t0, t0 + 3600) == pytest.approx(0.0005 * 6010 + gr.VENUES["gate"].funding_8h * 3000 * gr._funding_crossings(t0, t0 + 3600))


@pytest.mark.integration
def test_a_multi_day_trade_waits_through_the_break_and_closes_on_its_day(gold_db):  # noqa: F811
    from app.gold import live

    t0 = int(datetime(2027, 1, 13, 20, 55, tzinfo=timezone.utc).timestamp())  # Wednesday 15:55 ET
    a = {"rule": "trend", "params": {"lookback": 20}, "why": "pre-registered"}
    until = gr.trading_days_later(t0, 2)
    assert live.add_pending(a, gr.Signal(0, 1, stop=200.0, hold=2 * 1440, until=until, overnight=True), t0, 1.0) == 4
    live.step_trades(_q(t0 + 61, 3000))
    brk = int(datetime(2027, 1, 13, 22, 5, tzinfo=timezone.utc).timestamp())  # 17:05 ET: the daily break
    assert live.step_trades(_q(brk, 2900)) == []                              # no stop, no "market close" while spot is shut
    assert live.step_trades(_q(brk + 3600, 3005)) == []                       # the next session: still open
    ev = live.step_trades(_q(until + 1, 3020))
    assert {e["event"] for e in ev} == {"time"} and len(ev) == 4
    with psycopg.connect(gold_db) as conn:
        fees = dict(conn.execute("select agent, fees from gold_trades").fetchall())
    assert float(fees["lowcost"]) == pytest.approx(0.07 + 0.0002 * 3000.65 * 2, abs=0.01)


@pytest.mark.integration
def test_daily_history_bars_feed_the_trend_rule_live(gold_db):  # noqa: F811
    from app.config import Settings
    from app.gold import live

    t, mid = _daily_market(days=60, slope=0.01)
    b = bars_from_mid(t, mid)
    gd.save_bars("XAUUSD", "dukascopy", [tuple([int(b.t[i])] + [float(getattr(b, f)[i]) for f in gd.FIELDS[1:]]) for i in range(len(b))])
    at = gd.load_bars_at("XAUUSD", datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 6, 1, tzinfo=timezone.utc), [15 * 60 + 55])
    minute, _ = gr.local_clock(at.t, gr.NY)
    assert len(at) >= 40 and set(minute) == {15 * 60 + 55}
    lp = live.Live(Settings(gold_alerts=False), http=None)
    lp.active = [{"rule": "trend", "params": gr.RULES["trend"][1].default, "why": "pre-registered"}]
    recent = b.slice(len(b) - 600, len(b))
    now = float(recent.t[-1] + 60)
    combined = lp.with_history(recent, now)
    assert len(combined) == len(recent) + int((at.t < recent.t[0]).sum()) and np.all(np.diff(combined.t) > 0)


def test_active_rules_include_a_setting_chosen_on_cheap_broker_costs():
    rows = [{"rule": "donchian", "venue": "gate", "kind": "pre-registered", "params": {"n": 20, "hold": 240}},
            {"rule": "donchian", "venue": "gate", "kind": "walk-forward", "params": None},
            {"rule": "donchian", "venue": "cfd", "kind": "pre-registered", "params": {"n": 20, "hold": 240}},
            {"rule": "donchian", "venue": "cfd", "kind": "walk-forward", "params": {"n": 55, "hold": 480}},
            {"rule": "trend", "venue": "etf", "kind": "walk-forward", "params": {"lookback": 60}}]
    act = research.active_rules({"rules": rows})
    assert act == [{"rule": "donchian", "params": {"n": 20, "hold": 240}, "why": "pre-registered"},
                   {"rule": "donchian", "params": {"n": 55, "hold": 480}, "why": "walk-forward (cfd)"}]
