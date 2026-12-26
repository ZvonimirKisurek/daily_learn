"""The years the rules have never seen: every gold rule, with its settings fixed today, on 2011-2023 minute data.

Every rule and setting was chosen (published sources, then our own walk-forward study) on data from December 2023
on: gold-research reads 24 test months plus 12 months before them. Dukascopy keeps minute bid/ask for gold back to
2003, so the years before that are a clean holdout: nothing about them went into any choice. The gold EA blogs skip
this test, and their profits sit in the 2025-26 bull market (mql5.com blog posts 785228 and 784967); a pre-registered
opening-range breakout on Nasdaq futures that passed its own development years lost on its held-out years
(quantconnect.com forum discussion 21814). This is the test that says whether a rule is real:

    python -m app.cli gold-backfill --from 2011-01-01 --to 2023-12-01 --symbols XAUUSD   # once, slow (hours)
    python -m app.cli gold-holdout                                                       # the test, minutes

Per rule and setting (each rule's pre-registered setting and the latest study's live picks), on a cheap broker's costs:
trades, gross and net per trade, R, t, months positive, the net of every year, the 2011-15 bear market, and the
holiday weeks (20 Dec - 5 Jan). Judged by the main study's verdict, the luck bar for the number of rows, and at least
60% of the years positive. Nothing here trades; it only reads the stored history. Each year is loaded on its own
(with a few weeks before it, so rules that look back have their history), so memory stays small.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Callable

import numpy as np

from app.gold import calendar as cal
from app.gold import data as gd
from app.gold import research
from app.gold import rules as gr

HOLDOUT_FROM = date(2011, 1, 1)
HOLDOUT_TO = date(2023, 12, 1)   # gold-research reads from December 2023 on (24 test + 12 training months)
TAIL_DAYS = 14                    # a trade entered late in a year may run a week or two into the next
MIN_YEAR_BARS = 100_000           # ~75 trading days of minutes: less means the backfill has not reached that year yet
MIN_YEARS_POSITIVE = 0.6
BEAR = (datetime(2011, 9, 1, tzinfo=timezone.utc), datetime(2016, 1, 1, tzinfo=timezone.utc))


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


def settings_to_test(active: list[dict] | None) -> list[dict]:
    """Each rule's pre-registered setting, then every live pick of the latest study that differs from it."""
    out, seen = [], set()
    for x in research.default_active() + list(active or []):
        key = (x["rule"], tuple(sorted((k, repr(v)) for k, v in x["params"].items())))
        if x["rule"] not in gr.RULES or key in seen:
            continue
        seen.add(key)
        why = x.get("why") or "pre-registered"
        out.append({"rule": x["rule"], "params": dict(x["params"]), "why": why,
                    "label": x["rule"] if why == "pre-registered" else f"{x['rule']}/{why.replace('walk-forward', 'wf').replace(' (', '-').rstrip(')')}"})
    return out


def warmup_days(tests: list[dict]) -> int:
    """Calendar days of history in front of each year: the trend rule looks back `lookback` trading days."""
    lb = max([int(x["params"].get("lookback", 0)) for x in tests if x["rule"] == "trend"] or [0])
    return max(45, int(lb * 1.5) + 10)


def _holiday(ts: int) -> bool:
    d = datetime.fromtimestamp(ts, timezone.utc)
    return (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 5)


def run(start: date = HOLDOUT_FROM, end: date = HOLDOUT_TO, venue: str = "cfd", active: list[dict] | None = None,
        load: Callable = gd.load_bars, load_events: Callable = cal.load) -> dict:
    tests = settings_to_test(research.latest_active() if active is None else active)
    v = gr.VENUES[venue]
    warm = timedelta(days=warmup_days(tests))
    trades: list[list[gr.Trade]] = [[] for _ in tests]
    years: dict[int, dict] = {}
    first_mid = last_mid = None
    t_first = t_last = None
    for y in range(start.year, end.year + 1):
        a, z = max(_utc(date(y, 1, 1)), _utc(start)), min(_utc(date(y + 1, 1, 1)), _utc(end))
        if a >= z:
            continue
        b = load("XAUUSD", a - warm, z + timedelta(days=TAIL_DAYS))
        ta, tz_ = int(a.timestamp()), int(z.timestamp())
        j0, j1 = int(np.searchsorted(b.t, ta)), int(np.searchsorted(b.t, tz_)) - 1
        inside = max(0, j1 - j0 + 1)
        if inside < MIN_YEAR_BARS * (z - a).days / 365:
            years[y] = {"bars": inside, "missing": True}
            continue
        ev = np.array([int(e["at"].timestamp()) for e in load_events(a - warm, z + timedelta(days=TAIL_DAYS))], dtype=np.int64)
        for i, x in enumerate(tests):
            try:
                sigs = gr.signals(x["rule"], b, ev, x["params"])
            except (KeyError, ValueError, IndexError):
                continue
            trades[i] += [t for t in gr.simulate(b, sigs, v) if ta <= t.entry_t < tz_]
        years[y] = {"bars": inside, "days": int(len(np.unique(b.t[j0:j1 + 1] // 86400))), "events": int(((ev >= ta) & (ev < tz_)).sum()),
                    "hold": round(float(b.mid[j1] - b.mid[j0]), 1), "spread": round(float(np.median(b.spread[j0:j1 + 1])), 3)}
        if first_mid is None:
            first_mid, t_first = float(b.mid[j0]), int(b.t[j0])
        last_mid, t_last = float(b.mid[j1]), int(b.t[j1])
    done = [y for y, s in years.items() if not s.get("missing")]
    if not done:
        return {"status": "no data", "years": years,
                "note": f"no stored minute history between {start} and {end}: run gold-backfill --from {start} --to {end} --symbols XAUUSD"}
    drift_s = (last_mid - first_mid) / max(1, t_last - t_first)
    rows = []
    for x, tr in zip(tests, trades):
        st = gr.stats(tr)
        row = {"rule": x["rule"], "label": x["label"], "why": x["why"], "params": x["params"], **st}
        if st.get("n"):
            stressed = research.cost_stress(tr)
            dr = research.drift_avg(tr, drift_s)
            by_year = {y: round(sum(t.net for t in tr if datetime.fromtimestamp(t.entry_t, timezone.utc).year == y), 1) for y in done}
            pos = sum(v_ > 0 for v_ in by_year.values()) / len(by_year)
            hol = [t.net for t in tr if _holiday(t.entry_t)]
            row.update({"drift_avg": round(dr, 3), "net_cost_x1.5": round(stressed, 3), "years": by_year, "years_positive": round(pos, 2),
                        "bear": round(sum(t.net for t in tr if BEAR[0].timestamp() <= t.entry_t < BEAR[1].timestamp()), 1),
                        "holidays": {"n": len(hol), "net_avg": round(float(np.mean(hol)), 2) if hol else None},
                        "verdict": research.verdict(st, stressed, research.halves_positive(tr), dr)})
        else:
            row["verdict"] = "no trades"
        rows.append(row)
    bar = research.apply_luck_bar(rows)
    for r in rows:
        if r["verdict"].startswith("CANDIDATE") and r["years_positive"] < MIN_YEARS_POSITIVE:
            r["verdict"] = (f"positive overall, but only {sum(v_ > 0 for v_ in r['years'].values())} of {len(r['years'])} years: "
                            "the profit sits in a few years")
    cands = [r["label"] for r in rows if r["verdict"].startswith("CANDIDATE")]
    return {"status": "done", "from": start.isoformat(), "to": end.isoformat(), "venue": venue, "years": years, "rows": rows,
            "luck_bar": bar, "tests": sum(r.get("n", 0) >= research.GATE["min_n"] for r in rows), "candidates": cands,
            "buy_hold": round(last_mid - first_mid, 1), "missing_years": [y for y, s in years.items() if s.get("missing")]}


def report_text(r: dict) -> str:
    if r.get("status") != "done":
        return r.get("note", str(r))
    done = [y for y, s in r["years"].items() if not s.get("missing")]
    lines = [f"Gold holdout test: {r['from']} -> {r['to']}, years no rule or setting was chosen on. Venue {r['venue']} "
             f"(a cheap broker: the history's own bid/ask + $0.10 slippage, $0.035/oz commission per side, swap overnight). "
             "USD per 1 oz per trade.",
             "Data per year (days with minutes, releases, buy-and-hold USD/oz, median spread): "
             + ", ".join(f"{y} {r['years'][y]['days']}d {r['years'][y]['events']}ev {r['years'][y]['hold']:+.0f} ${r['years'][y]['spread']}" for y in done)]
    if r["missing_years"]:
        lines.append(f"Not stored yet (skipped): {', '.join(map(str, r['missing_years']))}. Re-run gold-backfill --from ... to fill them.")
    lines.append(f"Buy-and-hold over the whole holdout: {r['buy_hold']:+.0f} USD/oz. FOMC dates are only known from 2021, so the"
                 " news rules see NFP and CPI only (with FRED_API_KEY).")
    lines += ["", f"{'rule':<30}{'n':>6}{'win%':>6}{'mid':>8}{'cost':>7}{'net':>8}{'hold':>7}{'R':>7}{'t':>6}{'mo+':>5}{'yr+':>5}"
                  f"{'bear':>8}  verdict"]
    for x in r["rows"]:
        if not x.get("n"):
            lines.append(f"{x['label']:<30}{0:>6}  no trades")
            continue
        lines.append(f"{x['label']:<30}{x['n']:>6}{x['win_rate'] * 100:>6.0f}{x['mid_avg']:>8.2f}{x['cost_avg']:>7.2f}{x['net_avg']:>8.2f}"
                     f"{x['drift_avg']:>7.2f}{(x.get('r_avg') or 0.0):>7.3f}{x['t_stat']:>6.1f}{x['months_positive'] * 100:>5.0f}"
                     f"{x['years_positive'] * 100:>5.0f}{x['bear']:>8.0f}  {x['verdict']}")
        h = x["holidays"]
        lines.append(f"{'':<4}by year: " + " ".join(f"{str(y)[2:]}:{v:+.0f}" for y, v in x["years"].items())
                     + (f"  | holiday weeks {h['n']} trades, {h['net_avg']:+.2f}/trade" if h["n"] else ""))
    lines += ["", f"Luck bar: {r['tests']} rows could be judged, so a real edge needs t >= {r['luck_bar']}; a candidate also needs"
                  f" {MIN_YEARS_POSITIVE:.0%} of its years positive.",
              "Verdict: " + ("held up on years it never saw: " + ", ".join(r["candidates"]) + ". Still paper only until the live record agrees."
                             if r["candidates"] else "no rule holds up on the years it never saw, so its recent results are best explained"
                             " by luck or the 2024-26 bull market, not an edge.")]
    return "\n".join(lines)
