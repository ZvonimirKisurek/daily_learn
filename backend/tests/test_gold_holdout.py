"""Gold holdout test (app/gold/holdout.py): the rules, fixed today, on years no choice was made on."""
from datetime import date, datetime, timezone

import numpy as np
import pytest

from app.gold import data as gd
from app.gold import holdout
from app.gold import rules as gr
from tests.test_gold import bars_from_mid, weekday_minutes


def test_backfill_can_walk_an_older_date_range(monkeypatch):
    asked = []
    monkeypatch.setattr(gd, "stored_days", lambda sym, source="dukascopy": {date(2015, 1, 6)})
    monkeypatch.setattr(gd, "dukascopy_day", lambda http, sym, d: asked.append((sym, d)) or [(0, 1, 1, 1, 1, 1, 1, 1, 1)])
    monkeypatch.setattr(gd, "save_bars", lambda sym, source, rows: len(rows))
    out = gd.backfill(None, symbols=("XAUUSD",), start=date(2015, 1, 1), end=date(2015, 1, 8), pause=0)
    # Thu, Fri, (Sat skipped), Sun, Mon, (Tue stored), Wed; the end day itself is not included
    assert [d for _, d in asked] == [date(2015, 1, 1), date(2015, 1, 2), date(2015, 1, 4), date(2015, 1, 5), date(2015, 1, 7)]
    assert out["XAUUSD"]["days"] == 5 and {s for s, _ in asked} == {"XAUUSD"}


def test_settings_to_test_are_each_rules_pre_registered_setting_plus_the_live_picks():
    rb = gr.RULES["range_breakout"][1].default
    active = [{"rule": "range_breakout", "params": dict(rb), "why": "pre-registered"},             # the same: not twice
              {"rule": "range_breakout", "params": dict(rb, to=480), "why": "walk-forward (cfd)"},
              {"rule": "trend", "params": dict(gr.RULES["trend"][1].default, lookback=250), "why": "walk-forward"},
              {"rule": "gone", "params": {}, "why": "walk-forward"}]                                  # a rule that no longer exists
    tests = holdout.settings_to_test(active)
    labels = [x["label"] for x in tests]
    assert labels[:len(gr.RULES)] == list(gr.RULES) and labels[len(gr.RULES):] == ["range_breakout/wf-cfd", "trend/wf"]
    assert holdout.warmup_days(tests) == 385 and holdout.warmup_days(tests[:1]) == 45   # a 250-day lookback needs its year


def _market():
    rng = np.random.default_rng(3)
    t = weekday_minutes(datetime(2014, 11, 17, tzinfo=timezone.utc), 92)
    t = t[t < int(datetime(2015, 2, 16, tzinfo=timezone.utc).timestamp())]
    return bars_from_mid(t, 1200 + np.cumsum(rng.normal(0, 0.12, len(t))), spread=0.3, wiggle=0.08)


def _loader(b):
    def load(symbol, a, z, source="dukascopy"):
        i, j = np.searchsorted(b.t, int(a.timestamp())), np.searchsorted(b.t, int(z.timestamp()))
        return b.slice(int(i), int(j))
    return load


def test_the_holdout_runs_every_rule_year_by_year_and_counts_only_trades_inside_it():
    b = _market()
    r = holdout.run(start=date(2014, 12, 1), end=date(2015, 2, 1), active=[], load=_loader(b), load_events=lambda a, z: [])
    assert r["status"] == "done" and set(r["years"]) == {2014, 2015} and not r["missing_years"]
    assert [x["label"] for x in r["rows"]] == list(gr.RULES)
    traded = [x for x in r["rows"] if x.get("n")]
    assert traded
    for x in traded:
        assert set(x["years"]) == {2014, 2015}
        assert sum(x["years"].values()) == pytest.approx(x["net_avg"] * x["n"], abs=0.2 * len(x["years"]) + 0.01 * x["n"])
    assert r["buy_hold"] == pytest.approx(float(b.mid[np.searchsorted(b.t, int(datetime(2015, 1, 31, 23, 59, tzinfo=timezone.utc).timestamp())) - 1]
                                                - b.mid[np.searchsorted(b.t, int(datetime(2014, 12, 1, tzinfo=timezone.utc).timestamp()))]), abs=0.1)
    text = holdout.report_text(r)
    assert "holdout" in text and "Luck bar" in text and "by year: 14:" in text and "Verdict" in text


def test_years_not_backfilled_yet_are_named_not_guessed():
    b = _market()
    r = holdout.run(start=date(2013, 1, 1), end=date(2014, 12, 1), active=[], load=_loader(b), load_events=lambda a, z: [])
    assert r["status"] == "no data" and "gold-backfill --from 2013-01-01" in r["note"]
    r = holdout.run(start=date(2013, 6, 1), end=date(2015, 2, 1), active=[], load=_loader(b), load_events=lambda a, z: [])
    assert r["status"] == "done" and r["missing_years"] == [2013, 2014] and "Not stored yet" in holdout.report_text(r)
