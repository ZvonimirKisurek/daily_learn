"""The deep gold model (app/gold/deep): no number from the future, a reader that understands gold news, a network that
learns what is there and stays quiet when nothing is, and a live loop that writes its decision before the outcome."""
import io
import zipfile
from datetime import date, datetime, timedelta, timezone

import httpx
import numpy as np
import psycopg
import pytest

from app.gold import data as gd
from app.gold import research
from app.gold.rules import spot_open as gr_open
from app.gold.deep import features as ft
from app.gold.deep import sources as sc
from app.gold.deep import status, world

UTC = timezone.utc
T0 = int(datetime(2025, 1, 6, tzinfo=UTC).timestamp())


# ----------------------------------------------------------------------------------------------- helpers
def hour_bars(mid: np.ndarray, t0: int = T0, spread: float = 0.4) -> gd.Bars:
    """Hour bars on the hours spot gold trades, one per value of mid."""
    t = t0 + ft.HOUR * np.arange(3 * len(mid))
    t = t[gr_open(t)][:len(mid)]
    o = np.r_[mid[0], mid[:-1]]
    hi, lo = np.maximum(o, mid) + 0.3, np.minimum(o, mid) - 0.3
    h = spread / 2
    return gd.Bars(t.astype(np.int64), o - h, hi - h, lo - h, mid - h, o + h, hi + h, lo + h, mid + h)


def raw_of(n: int = 1500, seed: int = 0, drive: float = 0.0) -> ft.Raw:
    """Every kind of input, random. drive: how strongly attention to war moves gold in the hours after it."""
    rng = np.random.default_rng(seed)
    bars = hour_bars(np.full(n, 3000.0))
    first, last = int(bars.t[0]) - 100 * 86400, int(bars.t[-1]) + ft.HOUR
    wt = np.arange(first, last + 1, ft.HOUR)
    heat = np.zeros(len(wt))
    for k in range(1, len(wt)):
        heat[k] = 0.98 * heat[k - 1] + 0.2 * rng.normal()
    W = rng.poisson(20, (len(wt), len(world.NAMES))).astype(float)
    W[:, 0], W[:, world.NAMES.index("articles")] = 4000, 700
    W[:, world.NAMES.index("war")] = rng.poisson(40 * np.exp(0.5 * heat))
    known = np.searchsorted(wt, bars.t + ft.HOUR) - 1
    r = 0.002 * (rng.normal(size=n) + drive * np.r_[0, 0, heat[known][:-2]])
    bars = hour_bars(3000 * np.exp(np.cumsum(r)))
    days = np.arange(first, last, 86400)
    slow = {s: (days, 2 + np.cumsum(rng.normal(0, 0.03, len(days)))) for s in ft.MACRO}
    weeks = days[::7]
    heads = np.sort(rng.integers(first - 200 * 86400, last, 3000))
    return ft.Raw(bars, eur=(wt, 1.1 * np.exp(np.cumsum(rng.normal(0, 0.001, len(wt))))), events=days[::14] + 48600, macro=slow,
                  cot=(weeks, rng.normal(0.3, 0.1, len(weeks)), rng.uniform(4e5, 5e5, len(weeks))), reserves=(days[::30], rng.normal(size=(len(days[::30]), 3))),
                  world=(wt, W), headlines=(heads, rng.choice([-1.0, 0, 1], len(heads))))


def cut(raw: ft.Raw, now: int) -> ft.Raw:
    """What was known at that moment: bars closed, everything else published by then."""
    def before(k, *v):
        m = np.asarray(k) <= now
        return (k[m], *(x[m] for x in v))
    b = raw.gold
    m = b.t + ft.HOUR <= now
    return ft.Raw(gd.Bars(*(getattr(b, f)[m] for f in gd.FIELDS)), eur=before(*raw.eur), events=raw.events, macro={k: before(*v) for k, v in raw.macro.items()},
                  cot=before(*raw.cot), reserves=before(*raw.reserves), world=before(*raw.world), headlines=before(*raw.headlines))


# ----------------------------------------------------------------------------------------------- nothing from the future
def test_no_input_changes_when_the_future_is_cut_off():
    raw = raw_of()
    full = ft.build(raw)
    assert full.mask[-1].all() and np.abs(full.X[-1]).sum() > 0
    for i in (900, 1111, 1234, 1499):
        part = ft.build(cut(raw, int(full.t[i])))
        assert int(part.t[-1]) == int(full.t[i])
        np.testing.assert_allclose(part.X[-1], full.X[i], atol=1e-5)
        np.testing.assert_array_equal(part.mask[-1], full.mask[i])
        assert part.vol[-1] == pytest.approx(full.vol[i]) and np.isnan(part.out[-1]).all()


def test_outcomes_start_one_full_hour_after_the_decision():
    raw = raw_of(600)
    d = ft.build(raw)
    c = np.log(raw.gold.mid)
    assert d.fwd[100] == pytest.approx(c[102] - c[101])
    assert d.out[100, 0] == pytest.approx((c[101 + ft.DAY] - c[101]) / (d.vol[100] * np.sqrt(ft.DAY)), rel=1e-4)
    assert np.isnan(d.out[-ft.DAY - 1:, 0]).all() and np.isfinite(d.out[-ft.DAY - 2, 0])


def test_a_missing_source_is_masked_not_guessed():
    raw = raw_of(600)
    raw.macro, raw.world, raw.headlines = {}, None, None
    d = ft.build(raw)
    off = [list(d.groups).index(g) for g in ("macro", "politics", "topics", "headlines")]
    assert not d.mask[:, off].any() and d.mask[-1].sum() == len(d.groups) - 4
    assert d.X.shape == ft.build(raw_of(600)).X.shape


def test_old_dollar_prices_are_masked_but_a_weekend_is_not_old():
    raw = raw_of(900)
    k = [list(ft.build(raw).groups).index("dollar")]
    assert ft.build(raw).mask[600:, k].all()
    t, px = raw.eur
    open_ = gr_open(t - 1)
    assert ft.build(ft.Raw(raw.gold, eur=(t[open_], px[open_]))).mask[600:, k].all()      # no quotes while the market is closed
    end = int(raw.gold.t[-10]) + ft.HOUR
    m = ft.build(ft.Raw(raw.gold, eur=(t[t <= end], px[t <= end]))).mask[:, k[0]]
    assert m[-10:-6].all() and not m[-6:].any()                                            # the feed stopped: three hours, then masked


def test_the_newest_euro_dollar_joins_the_stored_history():
    until = datetime(2026, 12, 30, 15, tzinfo=UTC)
    top = int(until.timestamp())
    rows = [[(top + 3600 * (k - 239)) * 1000, "1.10", "1.12", "1.09", str(1.10 + k / 10000), "5"] for k in range(240)]     # the last one is still running
    new = sc.live_eur(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=rows))), until)
    assert len(new) == 239 and new.t[-1] == top - 3600 and new.mid[-1] == pytest.approx(1.1238)
    old = gd.Bars(*(getattr(new, f)[:150] * (1 if f == "t" else 0.5) for f in gd.FIELDS))                                    # another price level
    both = sc.join(old, new)
    assert list(both.t) == list(new.t) and np.abs(np.diff(np.log(both.mid))).max() < 1e-3                                    # no jump where they meet


def test_published_dates():
    k = gd.known_at
    assert k("DTWEXBGS", date(2026, 3, 2)) == date(2026, 3, 11)         # a Monday's dollar index: published the Monday after
    assert k("DFII10", date(2026, 3, 6)) == date(2026, 3, 10)           # Friday's yield: out on Monday evening
    assert k("COT_NET", date(2026, 3, 3)) == date(2026, 3, 10)
    assert k("COT_NET", date(2025, 10, 7)) == date(2025, 12, 24)        # held back by the shutdown
    assert k("RES_POL", date(2026, 1, 1)) == date(2026, 4, 17)
    t, v = sc.as_known("COT_NET", [(date(2025, 10, 7), 1.0), (date(2025, 10, 14), 2.0), (date(2026, 1, 6), 3.0)])
    assert list(v) == [2.0, 3.0] and (np.diff(t) > 0).all()


def test_the_older_study_reads_the_dollar_index_only_once_it_is_published():
    t = int(datetime(2026, 3, 2, tzinfo=UTC).timestamp()) + 60 * np.arange(14 * 1440)
    p = np.full(len(t), 2650.0)
    b = gd.Bars(t, p, p + 1, p - 1, p, p, p + 1, p - 1, p)
    days = [date(2026, 2, 9) + timedelta(days=k) for k in range(35) if (date(2026, 2, 9) + timedelta(days=k)).weekday() < 5]
    macro = {"DTWEXBGS": [(d, 100.0 if d < date(2026, 3, 2) else 110.0) for d in days]}   # the dollar jumps on Monday 2 March
    X, groups = research.ml_features(b, np.zeros(0, np.int64), macro=macro)
    moved = np.flatnonzero(X[:, groups["macro"][0]] > 1)
    assert datetime.fromtimestamp(int(t[moved[0]]), UTC) == datetime(2026, 3, 11, tzinfo=UTC)


# ----------------------------------------------------------------------------------------------- world news
def _event(url: str, root="19", code="190", quad="4", a="RUS", b="UKR", goldstein="-10", tone="-5") -> str:
    c = [""] * 61
    c[7], c[17], c[26], c[28], c[29], c[30], c[34], c[60] = a, b, code, root, quad, goldstein, tone, url
    return "\t".join(c)


def _zip(*lines: str) -> bytes:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("x.CSV", "\n".join(lines))
    return f.getvalue()


def test_world_news_becomes_counts():
    war = "https://a.com/news/2026/russia-launches-missile-attack-on-ukraine-12345"
    gold = "https://b.com/markets/russia-sells-62-tonnes-gold-in-september-central-bank-reserves-fall"
    raw = _zip(_event(war), _event(war), _event(gold, root="04", code="040", quad="1", a="USA", b="", goldstein="1", tone="1"),
               _event("https://c.com/sport/gold-medal-record-for-kenya", root="04", code="040", quad="1", a="", b=""), "broken line")
    row, urls = np.zeros(len(world.NAMES), np.float32), []
    world.count_file(raw, row, set(), urls)
    got = dict(zip(world.NAMES, row.tolist()))
    assert (got["events"], got["articles"], got["force"], got["big_power"]) == (4, 3, 2, 2)     # an article counts once, its events all
    assert (got["war"], got["russia"], got["gold"], got["gold_official"], got["gold_sell"], got["gold_buy"]) == (1, 2, 1, 1, 1, 0)
    assert urls == [gold]


def test_an_hour_reads_its_four_files_and_survives_missing_ones():
    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path.rsplit("/", 1)[1][:14])
        return httpx.Response(404) if asked[-1].endswith("4500") else httpx.Response(200, content=_zip(_event("https://a.com/x/oil-prices-jump")))

    t = datetime(2026, 5, 4, 12, tzinfo=UTC)
    rows, _ = world.hours(t, t + timedelta(hours=1), httpx.Client(transport=httpx.MockTransport(handler)), threads=1)
    assert sorted(asked) == ["20260504121500", "20260504123000", "20260504124500", "20260504130000"]
    assert len(rows) == 1 and rows[0][0] == int(t.timestamp()) + 3600 and rows[0][2] == 3 and rows[0][1][0] == 3


# ----------------------------------------------------------------------------------------------- headlines, countries
@pytest.mark.parametrize("title, kind, country, side, tonnes", [
    ("Russia sells 62 tonnes of gold in September, bullion reserves fall to lowest level", "official", "RUS", -1, 62),
    ("Turkey's central bank sold 8 tonnes of gold in June", "official", "TUR", -1, 8),
    ("Poland adds 1.2 million ounces of gold to its reserves", "official", "POL", 1, 37.32),
    ("China central bank buys gold for 25th month", "official", "CHN", 1, None),
    ("RBI denies selling gold reserves", "official", "IND", 0, None),
    ("China, Poland central banks lead gold purchases as some nations offload reserves", "official", "CHN", 1, None),
    ("U.S. to revalue Fort Knox gold reserves", "official", "USA", 0, None),
    ("Newmont reports gold reserves of 134 million ounces", "other", None, 0, None),
    ("China confirms 27.4-tonne gold discovery in Xinjiang", "other", None, 0, 27.4),
    ("Gold slips as dollar firms ahead of Fed decision", "price", None, 0, None),
    ("Gold drops as Bank of Japan sells dollars", "official", "JPN", 0, None),           # not gold that is sold
    ("Indian buyers purchase 40 tonnes of gold for Diwali", "other", None, 0, 40),       # not the state that buys
    ("Turkish central bank adds 15 tonnes of gold in May", "official", "TUR", 1, 15),
    ("Investors turn to gold as missiles hit Kyiv", "driver", None, 0, None)])
def test_reading_a_headline(title, kind, country, side, tonnes):
    x = sc.read_headline(title)
    assert (x["kind"], x["country"], x["side"]) == (kind, country, side)
    if tonnes:
        assert x["tonnes"] == pytest.approx(tonnes)


def test_headline_sources_are_read_and_old_news_is_dropped():
    now = datetime(2026, 12, 30, 12, tzinfo=UTC)
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>g</title>
      <item><title>Poland buys 12 tonnes of gold for its reserves</title><link>https://x.com/1</link><pubDate>Wed, 30 Dec 2026 08:00:00 +0000</pubDate></item>
      <item><title>Gold steady</title><link>https://x.com/2</link><pubDate>Mon, 14 Dec 2026 08:00:00 +0000</pubDate></item></channel></rss>"""

    def handler(req: httpx.Request) -> httpx.Response:
        if "scmp" in req.url.host:
            return httpx.Response(503)
        if "goldbroker" in req.url.host:
            return httpx.Response(200, content=rss)
        if "reserves" in req.url.params["query"]:
            return httpx.Response(200, json={"articles": [{"url": "https://y.com/a", "title": "Ghana sells gold reserves , bank says", "seendate": "20261230T101500Z", "domain": "y.com"}]})
        return httpx.Response(200, text="Please limit requests to one every 5 seconds")

    got = sc.headlines(httpx.Client(transport=httpx.MockTransport(handler)), now, pause=0)
    assert [(x["country"], x["side"], x["tonnes"], x["source"]) for x in got] == [("POL", 1, 12.0, "GoldBroker"), ("GHA", -1, None, "y.com")]
    assert sc.address_title("https://z.com/news/98765/russia-sells-62-tonnes-gold-abc123456.html?x=1") == "russia sells 62 tonnes gold"


def test_positions_and_reserves_are_parsed():
    def handler(req: httpx.Request) -> httpx.Response:
        if "cftc" in req.url.host:
            assert req.url.params["cftc_contract_market_code"] == "088691"
            return httpx.Response(200, json=[{"report_date_as_yyyy_mm_dd": "2026-03-03T00:00:00.000", "open_interest_all": "400000",
                                              "noncomm_positions_long_all": "250000", "noncomm_positions_short_all": "50000"}])
        rows = [f"IMF.STA:IL(1.0),{c},RGV_REVS,FTO,M,{m},{oz}" for c, m, oz in
                (("POL", "2026-M01", 16075373.3), ("POL", "2026-M02", 17682910.6), ("G163", "2026-M01", 5), ("RUS", "2026-M01", ""))]
        return httpx.Response(200, text="DATAFLOW,COUNTRY,INDICATOR,TYPE,FREQUENCY,TIME_PERIOD,OBS_VALUE\n" + "\n".join(rows))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert sc.cot(http) == {"COT_NET": [(date(2026, 3, 3), 0.5)], "COT_OI": [(date(2026, 3, 3), 400000.0)]}
    res = sc.reserves(http)
    assert list(res) == ["RES_POL"] and [round(v) for _, v in res["RES_POL"]] == [500, 550]
    assert sc.one_a_week([(date(2026, 12, 21), 1.0), (date(2026, 12, 23), 2.0), (date(2026, 12, 28), 3.0)]) == [(date(2026, 12, 23), 2.0), (date(2026, 12, 28), 3.0)]


def test_one_failing_source_does_not_stop_the_others(monkeypatch):
    days = [date(2026, 1, 5) + timedelta(days=7 * k) for k in range(30)]
    monkeypatch.setattr(sc, "cot", lambda http: {"COT_NET": [(d, 0.4) for d in days], "COT_OI": [(d, 4e5) for d in days]})
    monkeypatch.setattr(gd, "fred_series", lambda http, s: [(d, 2.0) for d in days])

    def down(http):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(sc, "reserves", down)
    got = sc.fetch_slow(httpx.Client())
    assert got["reserves"] == {} and set(got["macro"]) == set(ft.MACRO)
    x = sc.slow_inputs({k: v for series in got.values() for k, v in series.items()})
    assert set(x) == {"macro", "cot"} and len(x["cot"][0]) == len(x["cot"][1]) == len(x["cot"][2]) == 30
    assert sc.slow_inputs({}) == {"macro": {}}


def test_who_holds_buys_and_sells():
    months = [date(2025 + (m // 12), m % 12 + 1, 1) for m in range(15)]
    res = {"RES_USA": [(m, 8133.0) for m in months], "RES_POL": [(m, 400.0 + 10 * k) for k, m in enumerate(months)],
           "RES_RUS": [(m, 2330.0 - 5 * k) for k, m in enumerate(months)], "RES_LBN": [(m, 286.0) for m in months[:3]]}
    m = sc.movers(res)
    assert [h[0] for h in m["holders"][:2]] == ["USA", "RUS"] and m["buyers_3m"] == [("POL", 30.0)] and m["sellers_3m"] == [("RUS", -15.0)]
    known, f = sc.reserve_features(res)
    assert f[-1, 0] == pytest.approx(15 / 150) and f[-1, 1] == pytest.approx(60 / 600)      # net tonnes over 3 and 12 months
    text = "\n".join(status.reserves_lines(res))
    assert "United States 8,133" in text and "Poland +30" in text and "Russia -15" in text


# ----------------------------------------------------------------------------------------------- the network
def _trained(drive: float, seed: int = 1, n: int = 5200):
    pytest.importorskip("torch")
    from app.gold.deep import net as gn
    d = ft.build(raw_of(n, seed, drive))
    split = int(0.75 * n)
    return gn, d, split, gn.fit(d, split, gn.Config(seeds=2), start=700)


def test_it_finds_a_pattern_that_is_there():
    gn, d, split, ens = _trained(drive=0.35)
    idx = np.arange(split, len(d) - 130, 5)
    f = gn.predict(ens, d, idx)
    assert np.corrcoef(f["net"], d.out[idx, 0])[0, 1] > 0.15
    r = gn.reasons(ens, d, len(d) - 1)
    assert set(r) == set(d.groups)
    # and its trust grows, from forecasts that came true
    parts = np.column_stack([np.zeros(len(idx)), f["net"]])
    assert gn.trust_after(parts, d.out[idx, 1])[1] > 0.5


def test_saved_networks_answer_the_same_and_lessons_never_break_them():
    gn, d, split, ens = _trained(drive=0.0, n=2000)
    at = np.array([len(d) - 1])
    back = gn.Ensemble.load(ens.dump())
    assert back.fits(d) and gn.predict(back, d, at)["net"][0] == pytest.approx(gn.predict(ens, d, at)["net"][0])
    taught = gn.learn(ens, ens, d, len(d), seed=1)
    assert taught is not ens and gn.predict(taught, d, at)["net"][0] != gn.predict(ens, d, at)["net"][0]
    assert abs(gn.predict(taught, d, at)["net"][0] - gn.predict(ens, d, at)["net"][0]) < 0.5       # a lesson is a small step
    broken = ens.copy()
    broken.nets[0].mid.weight.data[:] = float("nan")
    assert gn.learn(broken, ens, d, len(d), seed=1) is broken    # a broken result is not kept: the caller sees nothing changed


def test_lessons_only_use_outcomes_that_are_known():
    gn, d, split, ens = _trained(drive=0.0, n=2000)
    now = 1500
    a = gn.learn(ens, ens, d, now, seed=3)
    later = ft.build(raw_of(2000, 1))
    later.out[now - ft.LATE - ft.DAY:, 0], later.out[now - ft.LATE - 5 * ft.DAY:, 1] = 4.0, -4.0     # another future
    b = gn.learn(ens, ens, later, now, seed=3)
    assert gn.predict(a, d, np.array([now]))["net"][0] == gn.predict(b, d, np.array([now]))["net"][0]


def test_trust_follows_the_record_and_never_looks_ahead():
    pytest.importorskip("torch")
    from app.gold.deep import net as gn
    rng = np.random.default_rng(0)
    n, per = 6000, np.sqrt(gn.PER_YEAR[1])
    f = np.repeat(rng.normal(0, 3, n // 115 + 1), 115)[:n]
    parts = np.column_stack([np.zeros(n), f])
    good, bad = f / per + 0.1 * rng.normal(size=n), -f / per + 0.1 * rng.normal(size=n)
    up, down = gn.trust_path(parts, good), gn.trust_path(parts, bad)
    assert up[0, 1] == down[0, 1] == 0.5 and up[-1, 1] > 0.8 and down[-1, 1] == 0
    assert up[-1, 0] == 1.0                                        # the part that said nothing keeps its trust
    late = ft.LATE + ft.HORIZONS[1]
    other = np.r_[good[:3000], bad[3000:]]
    np.testing.assert_array_equal(gn.trust_path(parts, other)[:3000 + late], up[:3000 + late])
    seen = np.where(np.arange(n) <= n - 1 - late, good, np.nan)    # live: the last week has no outcome yet
    np.testing.assert_allclose(gn.trust_after(parts, seen), up[-1])
    half = gn.record_of(parts[:2000], good[:2000])
    np.testing.assert_allclose(gn.trust_after(parts[2000:], seen[2000:], start=half), up[-1])


def test_positions_become_the_same_trades_as_live():
    pytest.importorskip("torch")
    from app.gold.deep import study
    d = ft.build(raw_of(600))
    idx, p = np.arange(300, 400), np.zeros(100)
    p[10:30], p[30:40], p[40:60] = 0.4, 0.1, -0.5
    sig = study.to_signals(d, p, idx)
    assert (sig[0].i, sig[0].side, sig[0].overnight) == (310, 1, True)
    assert sig[0].until == d.bars.t[340 + ft.LATE] + ft.HOUR                 # held through the weaker hours, out when it turns
    assert sig[0].stop == pytest.approx(3 * d.vol[310] * np.sqrt(ft.DAY) * d.bars.mid[310])
    assert {s.side for s in sig if s.i >= 340} == {-1}
    assert list(study.banded(np.array([0.1, 0.2, 0.25, 0.5, 0.4]))) == [0, 0.2, 0.2, 0.5, 0.5]


# ----------------------------------------------------------------------------------------------- the database and the loop
@pytest.fixture
def deep_db(db):
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("truncate gold_bars_1m, gold_events, gold_macro, gold_quotes, gold_research, gold_trades, gold_world, gold_news, gold_deep_model, gold_deep_log")
    return db


@pytest.mark.integration
def test_big_official_moves_are_told_once(deep_db):
    def item(title):
        return sc._item(title, "https://x.com", None, "x")
    new = sc.save_headlines([item("Russia sells 62 tonnes of gold"), item("Poland buys 2 tonnes of gold for its reserves"), item("China central bank adds 15 tonnes of gold"), item("Gold slips")])
    assert len(new) == 4 and [(x["country"], x["side"]) for x in sc.big_moves(new)] == [("RUS", -1), ("CHN", 1)]
    again = sc.save_headlines([item("Russia sells 62 tonnes of gold"), item("Bank of Russia sold 62 tonnes of gold in September")])
    assert len(again) == 1 and sc.big_moves(again) == []
    assert status.move_text(new[0]).startswith("Gold reserves in the news: Russia SELLS (62 tonnes).")


@pytest.mark.integration
def test_world_news_and_series_round_trip(deep_db):
    row = np.arange(len(world.NAMES), dtype=np.float32)
    sc.save_world([(T0, row, 4), (T0 + 3600, row, 0)])
    sc.save_world([(T0, row * 0, 2)])                       # a worse reading of the same hour does not replace a full one
    t, W = sc.load_world(datetime(2025, 1, 1, tzinfo=UTC))
    assert list(t) == [T0] and W[0, 5] == 5
    sc.save_series({"RES_POL": [(date(2026, 1, 1), 550.0)], "RESX": [(date(2026, 1, 1), 1.0)]})
    assert sc.load_series("RES_") == {"RES_POL": [(date(2026, 1, 1), 550.0)]}


def _minutes(conn, bars: gd.Bars, every: int = 5) -> None:
    rows = [("XAUUSD", "dukascopy", int(t) + 60 * m, *(float(getattr(bars, f)[k]) for f in gd.FIELDS[1:])) for k, t in enumerate(bars.t) for m in range(0, 60, every)]
    with conn.cursor() as cur:
        cur.executemany("insert into gold_bars_1m (symbol, source, t, bo, bh, bl, bc, ao, ah, al, ac) values (%s, %s, to_timestamp(%s), %s, %s, %s, %s, %s, %s, %s, %s)", rows)


@pytest.mark.integration
def test_the_loop_decides_trades_learns_and_reports(deep_db, monkeypatch):
    pytest.importorskip("torch")
    from app.config import get_settings
    from app.gold import live
    from app.gold.deep import brain, study
    from app.gold.deep import net as gn
    rng = np.random.default_rng(4)
    bars = hour_bars(3000 * np.exp(np.cumsum(rng.normal(0, 0.002, 1500))))
    with psycopg.connect(deep_db, autocommit=True) as conn:
        _minutes(conn, bars)
    monkeypatch.setattr(brain, "WARMUP", 100)
    monkeypatch.setattr(brain, "MIN_HOURS", 900)
    monkeypatch.setattr(sc, "sync_slow", lambda http: {})
    monkeypatch.setattr(sc, "headlines", lambda http, now: [sc._item("Russia sells 62 tonnes of gold", "https://x.com", now, "x")])
    monkeypatch.setattr(sc, "sync_world", lambda http, now: [])
    monkeypatch.setattr(sc, "backfill_world", lambda *a, **k: 0)
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))      # no EUR/USD feed: that input is masked
    b = brain.Brain(get_settings(), http, gn.Config(seeds=2, steps=15))
    told = []
    monkeypatch.setattr(b, "tell", told.append)
    now = datetime.fromtimestamp(int(bars.t[-1]) + 3600 + 90, UTC)

    monkeypatch.setattr(gn, "stance", lambda parts, trust: np.array(0.6))
    out = b.tick(now)
    assert out["trade"] == "long" and told == ["Gold reserves in the news: Russia SELLS (62 tonnes). \"Russia sells 62 tonnes of gold\" https://x.com"]
    assert b.tick(now) == {}                                                    # once an hour
    with psycopg.connect(deep_db, autocommit=True, row_factory=psycopg.rows.dict_row) as conn:
        d = conn.execute("select * from gold_deep_log").fetchall()
        assert len(d) == 1 and d[0]["week"] is None and d[0]["p"] == 0.6 and d[0]["t"].timestamp() == int(bars.t[-1]) + 3600
        assert "headlines" in d[0]["why"]["missing"] and "price" in d[0]["why"]["inputs"]
        tr = conn.execute("select * from gold_trades").fetchall()
        assert len(tr) == 4 and {(x["rule"], x["side"], x["status"]) for x in tr} == {("deep", 1, "pending")}
        assert tr[0]["params"]["stop_d"] == pytest.approx(study.stop_usd(b.data(now).vol[-1], bars.mid[-1]), rel=0.01)
        assert conn.execute("select kind, live from gold_deep_model").fetchall() == [{"kind": "weekly", "live": True}]

        # the shadow book fills it; an hour later the model has turned: it closes, and the closed trade is a lesson
        px, ts = float(bars.mid[-1]), now.timestamp()
        live.step_trades(gd.Quote(ts + 90, px - 0.1, px + 0.1, 1, 1))
        assert brain.act(0.1, 0.002, px, int(ts), 1.0) == "holding" and brain.act(-0.5, 0.002, px, int(ts), 1.0) == "closing"
        assert len(live.step_trades(gd.Quote(ts + 200, px - 0.1, px + 0.1, 1, 1))) == 4
        assert b.learn_from_trades(b.data(now)) == 1 and b.learn_from_trades(b.data(now)) == 0
        assert conn.execute("select kind from gold_deep_model where live").fetchone()["kind"] == "trade"
        assert b.now_net is not b.week_net and brain.act(0.5, 0.002, px, int(ts), 1.0, may_open=False) == "out"

        # a new process finds both networks again; older decisions get their outcome
        c = brain.Brain(get_settings(), http, b.cfg)
        assert c.load(b.data(now)) and (c.now_id, c.week_id) == (b.now_id, b.week_id)
        conn.execute("update gold_deep_log set t = t - interval '14 days'")
        assert brain.fill_outcomes(b.data(now)) == 1 and conn.execute("select week from gold_deep_log").fetchone()["week"] is not None

    text = status.report(now)
    assert "LONG at 60% of full size" in text and "Paper trades closed: 1." in text and "lesson from a trade" in text and "Russia sells 62 tonnes" in text


@pytest.mark.integration
def test_the_live_trust_goes_on_where_the_saved_study_stopped(deep_db, monkeypatch):
    pytest.importorskip("torch")
    from app.gold.deep import brain, net as gn, study
    raw = raw_of(2 * ft.YEAR + 900)
    monkeypatch.setattr(sc, "load_raw", lambda first, last: raw)
    first, last = datetime(2026, 9, 1, tzinfo=timezone.utc), datetime(2027, 3, 1, tzinfo=timezone.utc)
    assert study.run(first=last)["status"] == "no data"
    r = study.run(first=first, last=last, save=True, daily=False, cfg=gn.Config(steps=3, seeds=1), procs=1)
    exam, d = brain.load_model_metrics("study"), ft.build(raw)
    assert r["status"] == "done" and exam["record"] == pytest.approx(r["record"]) and exam["record"][0] > 0
    assert exam["until"] == d.t[np.isfinite(d.out[:, 1])][-1]
    assert "Test on unseen history" in status.report()


@pytest.mark.integration
def test_learning_has_to_prove_itself_and_losses_pause_it(deep_db):
    pytest.importorskip("torch")
    from app.gold.deep import brain
    from app.gold.deep import net as gn
    n, now = 600, T0 + 600 * 3600
    y = np.random.default_rng(0).normal(size=n)
    rec = {"t": T0 + 3600.0 * np.arange(n), "book": np.zeros(n), "drift": np.zeros(n), "week": y, "net": y, "net_daily": y, "net_weekly": -y}
    assert brain.lessons_help(rec, now) is True
    alone, mid = brain.trust_now({**rec, "net": 5 * y}, None), {"record": [0.0] * 5, "until": rec["t"][299]}
    half = brain.trust_now({**rec, "net": 5 * y, "week": np.where(np.arange(n) < 300, -y, y)}, mid)     # what the study covered is not counted twice
    assert alone[1] > half[1] > 0.5
    assert brain.lessons_help({**rec, "net_daily": -y, "net_weekly": y}, now) is False
    assert brain.lessons_help({**rec, "week": np.full(n, np.nan)}, now) is None
    assert not brain.sane({"net": np.array([9.0])}) and not brain.sane({"net": np.array([np.nan])}) and brain.sane({"net": np.array([0.3])})
    at = datetime(2026, 5, 20, tzinfo=UTC)
    with psycopg.connect(deep_db, autocommit=True) as conn:
        for k, pnl in enumerate((-70.0, -60.0, 10.0)):
            conn.execute("""insert into gold_trades (agent, rule, params, side, signal_at, close_by, closed_at, qty_oz, pnl, status)
                            values ('realistic', 'deep', '{"stop_d": 20}', 1, %s, %s, %s, 1, %s, 'closed')""", (at - timedelta(days=k + 1), at, at - timedelta(days=k), pnl))
    assert brain.lost_stops(at) == pytest.approx(-6.0) and brain.lost_stops(at + timedelta(days=30)) == 0
    assert gn.stance(np.array([0.4, 0.2]), np.array([1.0, 0.5])) == pytest.approx(0.5)


@pytest.mark.integration
def test_deep_in_telegram(deep_db):
    from app import assistant
    from app.config import Settings
    s = Settings(telegram_bot_token="x", telegram_chat_id="1")
    assert "No decision yet" in assistant.handle(s, "/deep")
    assert assistant.handle(s, "/deep", chat="999") == "Only the owner can do that."
    assert "/deep" in assistant.help_text(s, guest=False) and "/deep" not in assistant.help_text(s, guest=True)


def test_follow_through_after_a_release():
    pytest.importorskip("torch")
    from app.gold.deep import study
    n, rng = 9000, np.random.default_rng(3)
    base = hour_bars(np.full(n, 3000.0))
    k = np.arange(900, n - 200, 100)
    r = 0.0005 * rng.normal(size=n)
    push = 0.004 * rng.choice([-1, 1], len(k))
    for a, x in zip(k, push):
        r[a + 1:a + 4] += x / 3                       # the first hours after the release ...
        r[a + 5:a + 28] += 0.5 * x / 23               # ... and gold goes on that way
    d = ft.build(ft.Raw(hour_bars(3000 * np.exp(np.cumsum(r)))))
    ev = [{"kind": "nfp", "at": datetime.fromtimestamp(int(base.t[a + 1]) + 60, timezone.utc)} for a in k]
    got = study.follow_through(d, ev)
    assert [x["release"] for x in got] == ["nfp"] and got[0]["n"] > 60 and got[0]["next_day_t"] > 4
    assert study.follow_through(d, []) == []
