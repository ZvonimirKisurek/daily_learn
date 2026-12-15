"""The edge study (app/updown/edge.py): new inputs, the residual model, walk-forward judging on live rows only."""
import json
import math
from datetime import datetime, timezone
from statistics import NormalDist

import httpx
import numpy as np
import psycopg
import pytest

from app import polymarket as pm
from app.bitcoin.candles import Series
from app.updown import edge
from app.updown import features as ft
from tests.test_updown import S, book, load, ud_db  # noqa: F401  (ud_db is a fixture)

_N = NormalDist()


def test_book_depth_counts_size_near_the_best_prices():
    b = {"bids": [{"price": "0.55", "size": "100"}, {"price": "0.53", "size": "50"}, {"price": "0.40", "size": "999"}],
         "asks": [{"price": "0.57", "size": "20"}, {"price": "0.60", "size": "30"}, {"price": "0.70", "size": "999"}]}
    assert pm.book_depth(b) == {"bid": 0.55, "ask": 0.57, "bid_sz": 150.0, "ask_sz": 50.0}
    assert pm.book_depth({"bids": [], "asks": []}) == {"bid": None, "ask": None, "bid_sz": 0.0, "ask_sz": 0.0}


def test_perp_quote_falls_back_to_bybit_and_rests_a_failed_venue():
    from app.updown import venues

    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.host)
        if req.url.host == "fapi.binance.com":
            return httpx.Response(451, json={"msg": "restricted location"})
        return httpx.Response(200, json={"result": {"list": [{"bid1Price": "60000", "ask1Price": "60001", "fundingRate": "0.0001"}]}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    p = venues.Perp()
    assert p.quote(http, now=1000.0) == {"venue": "bybit", "perp": 60000.5, "funding": 0.0001}
    assert p.quote(http, now=1010.0)["venue"] == "bybit" and calls.count("fapi.binance.com") == 1   # Binance rests 5 minutes
    p.quote(http, now=1000.0 + venues.COOLDOWN_S + 1)
    assert calls.count("fapi.binance.com") == 2


def _tick(at, p_mkt, btc, perp=None, k=60_000.0, end=1300.0, sizes=(100, 100, 100, 100)):
    micro = {"up_bid_sz": sizes[0], "up_ask_sz": sizes[1], "down_bid_sz": sizes[2], "down_ask_sz": sizes[3], "perp": perp, "funding": 0.0001}
    return edge.tick_row(at=at, secs_left=end - at, p_mkt=p_mkt, btc=btc, price_to_beat=k, sig=0.0008, sig15=0.0008,
                         up_ask=p_mkt + 0.01, down_ask=1 - p_mkt + 0.01, micro=micro)


def test_features_see_lag_momentum_book_pressure_and_the_perp_lead():
    f = dict(zip(edge.EDGE_FEATURES, edge.features([_tick(1000, 0.5, 60_000)])))
    assert f["gap"] == pytest.approx(0.0, abs=1e-6) and f["mkt_mom"] == 0 and f["perp_lead"] == 0 and f["spread"] == pytest.approx(0.02)
    # BTC jumped $60 in 30 s, the market moved only a little, the perp moved more than our price, and buyers stack up on Up
    h = [_tick(1000 + 10 * i, 0.5, 60_000, perp=60_030) for i in range(4)]
    h.append(_tick(1040, 0.55, 60_060, perp=60_120, sizes=(300, 100, 100, 100)))
    f = dict(zip(edge.EDGE_FEATURES, edge.features(h)))
    assert f["gap"] > 0.5 and f["lag"] > 0.5 and f["mkt_mom"] == pytest.approx(ft.logit(0.55))
    assert f["perp_lead"] > 0 and f["perp_z"] > 0 and f["book_imb"] == pytest.approx(0.25) and f["funding"] == pytest.approx(1.0)


def test_residual_fit_finds_a_real_correction_and_nothing_where_there_is_none():
    rng = np.random.default_rng(3)
    n = 6000
    m = rng.uniform(0.1, 0.9, n)
    x = rng.normal(0, 1, n)
    off = np.log(m / (1 - m))
    y = (rng.random(n) < 1 / (1 + np.exp(-(off + 0.8 * x)))).astype(int)
    F = np.zeros((n, len(edge.EDGE_FEATURES)))
    F[:, edge.EDGE_FEATURES.index("gap")] = x
    F[:, edge.EDGE_FEATURES.index("mkt_logit")] = off
    p = edge.fit(F[:, [0, 1]], y, off, ["mkt_logit", "gap"], l2=1.0)
    w = dict(zip(p["features"], np.array(p["w"]) / np.array(p["scale"])))
    assert w["gap"] == pytest.approx(0.8, abs=0.12) and abs(w["mkt_logit"]) < 0.12
    y0 = (rng.random(n) < m).astype(int)                                     # the market is exactly right
    p0 = edge.fit(F[:, [0, 1]], y0, off, ["mkt_logit", "gap"], l2=1.0)
    assert np.max(np.abs(edge.predict(p0, F, m) - m)) < 0.04


def synthetic_live(conn, *, windows: int, lag_s: int, seed: int = 7):
    """5-minute windows with live ticks every 10 s and real asks. The crowd prices each window with the TWAP random walk,
    but sees BTC `lag_s` seconds late (0 = an efficient market)."""
    rng = np.random.default_rng(seed)
    end_all = int(datetime.now(timezone.utc).timestamp()) // 300 * 300 - 300
    t0 = end_all - windows * 300
    steps = (windows * 300 + 3 * 3600) // 10
    times = t0 - 3 * 3600 + 10 * np.arange(steps)
    px = 60_000 * np.exp(np.cumsum(rng.normal(0, 0.0008 / math.sqrt(6), steps)))
    at = {int(t): float(p) for t, p in zip(times, px)}
    mins = times[times % 60 == 0]
    with conn.cursor() as cur:
        cur.executemany("insert into btc_candles_1m (t, open, high, low, close) values (to_timestamp(%s), %s, %s, %s, %s)",
                        [(int(t), at[int(t)], at[int(t)], at[int(t)], at[int(t)]) for t in mins])
    rows = []
    for k in range(windows):
        start, end = t0 + 300 * k, t0 + 300 * (k + 1)
        K = at[start]
        twap = float(np.mean([at[t] for t in range(end - 60, end, 10)]))
        slug = f"btc-updown-5m-{start}"
        conn.execute("""insert into updown_windows (slug, minutes, start_at, end_at, up_token, down_token, fee_rate, price_to_beat, basis, outcome)
                        values (%s, 5, to_timestamp(%s), to_timestamp(%s), 'u', 'd', 0.0, %s, 0, %s)""",
                     (slug, start, end, K, "up" if twap >= K else "down"))
        for t in range(start + 10, end - 10, 10):
            seen = at[t - lag_s]
            z = math.log(seen / K) / (0.0008 * math.sqrt(ft.twap_seconds_left(end - t) / 60))
            p = min(max(_N.cdf(z), 0.02), 0.98)
            rows.append((slug, t, at[t], round(p, 4), round(min(p + 0.01, 0.99), 4), round(min(1 - p + 0.01, 0.99), 4),
                         json.dumps({"perp": at[t] + 30, "up_bid_sz": 100, "up_ask_sz": 100, "down_bid_sz": 100, "down_ask_sz": 100})))
    with conn.cursor() as cur:
        cur.executemany("""insert into updown_snapshots (slug, at, btc, up_price, up_ask, down_ask, source, micro)
                           values (%s, to_timestamp(%s), %s, %s, %s, %s, 'live', %s)""", rows)
        # backfill rows must never be judged: a wildly wrong one would show up in the numbers if they were
        cur.execute("insert into updown_snapshots (slug, at, btc, up_price, source) select slug, at + interval '5 seconds', btc, 0.5, 'backfill' from updown_snapshots")


@pytest.mark.integration
def test_research_says_so_when_nothing_beats_an_efficient_market(ud_db):  # noqa: F811
    with psycopg.connect(ud_db, autocommit=True) as conn:
        synthetic_live(conn, windows=120, lag_s=0)
    r = edge.research(S, days=2)
    assert r["status"] == "ok" and r["windows"] == 120 and r["micro_rows"] == r["rows"]
    assert not r["verdict"]["beats_market"] and not r["verdict"]["proven"]
    assert "Nothing beats the market convincingly" in edge.report_text(r)


@pytest.mark.integration
def test_research_finds_a_lagging_market_saves_the_model_and_the_live_loop_uses_it(ud_db, monkeypatch):  # noqa: F811
    from app.bitcoin import candles as cdl
    from app.updown import agents, live

    with psycopg.connect(ud_db, autocommit=True) as conn:
        synthetic_live(conn, windows=120, lag_s=30)
    r = edge.research(S, days=2, save=True)
    best = next(x for x in r["sets"] if x["name"] == r["verdict"]["best_set"])
    assert r["verdict"]["beats_market"] and best["gain"] > 0.01 and best["t"] > 1.645
    assert "fair_value" in best["groups"] or "flow" in best["groups"]
    assert r["sets"][0]["gain"] < best["gain"]                                # calibration alone cannot see the lag
    saved = edge.latest()
    assert saved["version"] == r["saved"] and edge.usable(saved["params"]) and "Saved as edge-" in edge.report_text(r)

    # the live loop: records the book and perp, predicts with the edge model, and the edge agent can trade
    now = float(int(datetime.now(timezone.utc).timestamp()) // 300 * 300 + 120)

    def event(sl):
        e = load("updown_15m_open.json")[0]
        m = e["markets"][0]
        minutes, st = int(sl.split("-")[2][:-1]), int(sl.split("-")[3])
        e["slug"], m["cryptoMarketConfig"], m["closed"] = sl, {"duration": f"{minutes}m"}, False
        m["eventStartTime"] = datetime.fromtimestamp(st, timezone.utc).isoformat()
        m["endDate"] = datetime.fromtimestamp(st + minutes * 60, timezone.utc).isoformat()
        m["outcomePrices"] = json.dumps(["0.5", "0.5"])
        m["clobTokenIds"] = json.dumps([f"up{minutes}", f"down{minutes}"])
        e["eventMetadata"] = {"priceToBeat": 59_000.0}                       # BTC far above it: the fair value is ~100% Up
        return e

    monkeypatch.setattr(pm, "get_events", lambda http, slugs: [event(sl) for sl in slugs])
    monkeypatch.setattr(pm, "get_book_depth", lambda http, token: book(0.49, 0.51, 400, 100) if token.startswith("up") else book(0.49, 0.51))
    monkeypatch.setattr(cdl, "spot", lambda http: 60_000.0)
    monkeypatch.setattr(cdl, "sync", lambda http, a, b: 0)
    monkeypatch.setattr(live, "basis_for", lambda series, start, k: 0.0)     # our BTC price is on the settlement basis already
    lp = live.Live(S.model_copy(update={"shadow_agents": True}), http=None, feed=None)
    lp.refresh(now)
    lp.series = cdl.load(datetime.fromtimestamp(now - 7200, timezone.utc), datetime.fromtimestamp(now, timezone.utc))
    assert lp.edge and lp.edge["version"] == r["saved"]
    snaps = {x["minutes"]: x for x in lp.tick(now)}
    assert snaps[5]["p_edge"] is not None and snaps[5]["p_edge"] > 0.56     # the crowd says 50/50; the edge model leans Up
    with psycopg.connect(ud_db) as conn:
        micro = conn.execute("select micro from updown_snapshots where slug = %s and source = 'live'", (snaps[5]["slug"],)).fetchone()[0]
        assert micro["up_bid_sz"] == 400 and micro["p_edge"] == snaps[5]["p_edge"]
    assert {"agent": "edge", "side": "up", "action": "signal", "price": None} in snaps[5]["agents"]   # filled one tick later
    with psycopg.connect(ud_db) as conn:
        assert conn.execute("select agent, side, status from agent_trades where slug = %s", (snaps[5]["slug"],)).fetchall() == [("edge", "up", "pending")]
    assert "EDGE" in agents.report_text(agents.report(1))


def test_a_market_that_is_right_gives_no_bets_and_twap_baseline_matches_features():
    # the selective rule never fires when the model agrees with the price (the costs sum to more than 1)
    d = {"window": np.array([1.0, 1.0]), "at": np.array([0.0, 10.0]), "secs_left": np.array([200.0, 190.0]), "y": np.array([1, 1]),
         "up_cost": [0.61, 0.61], "down_cost": [0.41, 0.41], "p_market": np.array([0.6, 0.6])}
    assert edge.replay(np.array([0.6, 0.6]), d, np.ones(2, dtype=bool), S, 0.03)["bets"] == 0
    assert edge.replay(np.array([0.7, 0.7]), d, np.ones(2, dtype=bool), S, 0.05)["bets"] == 1
    s = Series(np.array([0, 60], dtype=np.int64), np.array([60_000.0, 60_000.0]))
    assert ft.sigma_1m(s, 60) == ft.DEFAULT_SIGMA


def test_the_edge_agent_trades_only_a_model_that_beat_the_market():
    from app.updown.live import edge_may_trade

    assert edge_may_trade({"metrics": {"verdict": {"beats_market": True, "proven": True}}})
    assert not edge_may_trade({"metrics": {"verdict": {"beats_market": True, "proven": False}}})
    assert not edge_may_trade({"metrics": {}}) and not edge_may_trade(None)
