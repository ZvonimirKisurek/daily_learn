"""US macro release times: the moments gold moves most (Elder, Miao & Ramchander 2012: employment, CPI, GDP and the Fed
dominate COMEX gold volatility). Strategy code only needs WHEN each release lands; the direction comes from the price.

    history   FOMC: the Fed's published meeting calendar (list below, statement at 14:00 ET).
              NFP and CPI: FRED release dates (needs FRED_API_KEY, free), both at 08:30 ET. These follow the real
              calendar, including releases moved by the 2025 government shutdown.
              Without a key, NFP falls back to the first-Friday rule (wrong in some months; the report says so).
    upcoming  ForexFactory's weekly feed (high-impact USD events with forecast / previous), refreshed a few times a day.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from app.db import get_pool

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
FRED_DATES = "https://api.stlouisfed.org/fred/release/dates"
FRED_RELEASES = {"nfp": 50, "cpi": 10}  # Employment Situation, Consumer Price Index
FF_WEEK = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

# Scheduled FOMC statement days (federalreserve.gov/monetarypolicy/fomccalendars.htm), 14:00 ET.
FOMC_DAYS = (
    "2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15 "
    "2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14 "
    "2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13 "
    "2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18 "
    "2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 "
    "2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09 "
    "2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-11-17"   # October 2027: strategy only, no decision
).split()
# The published release days, 08:30 ET (bls.gov/schedule/news_release/empsit.htm and cpi.htm). Add each new year here and
# above: app/gold/watch.py sends a Telegram message when the list runs out.
BLS_DAYS = {
    "nfp": "2027-01-08 2027-02-05 2027-03-05 2027-04-02 2027-05-07 2027-06-04 2027-07-02 2027-08-06 2027-09-03 2027-10-08 2027-11-05 2027-12-03".split(),
    "cpi": "2027-01-13 2027-02-11 2027-03-10 2027-04-13 2027-05-12 2027-06-10 2027-07-14 2027-08-11 2027-09-14 2027-10-14 2027-11-10 2027-12-10".split(),
}


def at_et(d: date, hh: int, mm: int) -> datetime:
    return datetime.combine(d, dtime(hh, mm), tzinfo=ET).astimezone(timezone.utc)


def fomc_events() -> list[dict]:
    return [{"at": at_et(date.fromisoformat(d), 14, 0), "kind": "fomc", "title": "FOMC statement", "source": "fed-calendar"}
            for d in FOMC_DAYS]


def bls_events() -> list[dict]:
    return [{"at": at_et(date.fromisoformat(d), 8, 30), "kind": k, "title": {"nfp": "Employment Situation", "cpi": "Consumer Price Index"}[k], "source": "bls-calendar"}
            for k, days in BLS_DAYS.items() for d in days]


def first_fridays(start: date, end: date) -> list[dict]:
    """The usual day of the jobs report, for the years without a published list. Never on New Year's Day."""
    known = {d[:4] for d in BLS_DAYS["nfp"]}
    out = []
    d = date(start.year, start.month, 1)
    while d <= end:
        f = d + timedelta(days=(4 - d.weekday()) % 7)
        if (f.month, f.day) == (1, 1):
            f += timedelta(days=7)
        if start <= f <= end and str(f.year) not in known:
            out.append({"at": at_et(f, 8, 30), "kind": "nfp", "title": "Nonfarm payrolls (first-Friday guess)", "source": "rule"})
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


def fred_events(http: httpx.Client, api_key: str, kind: str, since: date) -> list[dict]:
    r = http.get(FRED_DATES, params={"release_id": FRED_RELEASES[kind], "api_key": api_key, "file_type": "json",
                                     "realtime_start": since.isoformat(), "include_release_dates_with_no_data": "true",
                                     "limit": 10000}, timeout=30)
    r.raise_for_status()
    title = {"nfp": "Nonfarm payrolls", "cpi": "CPI"}[kind]
    return [{"at": at_et(date.fromisoformat(x["date"]), 8, 30), "kind": kind, "title": title, "source": "fred"}
            for x in r.json().get("release_dates", [])]


def ff_kind(title: str) -> str:
    t = title.lower()
    if "non-farm employment" in t or "nonfarm" in t:
        return "nfp"
    if "cpi" in t:
        return "cpi"
    if "fomc statement" in t or "federal funds rate" in t:
        return "fomc"
    return "other"


def ff_events(http: httpx.Client) -> list[dict]:
    """This week's high-impact USD releases from ForexFactory's public feed (it rate-limits: call it rarely)."""
    r = http.get(FF_WEEK, headers={"User-Agent": "mle-sprint-research/1.0"}, timeout=20)
    r.raise_for_status()
    out = []
    for e in r.json():
        if e.get("country") != "USD" or e.get("impact") != "High":
            continue
        try:
            local = datetime.fromisoformat(e["date"])
        except (KeyError, ValueError):
            continue
        if (local.hour, local.minute) == (0, 0) or local.minute % 5:  # "All Day" / holiday / tentative: no real time
            continue
        at = local.astimezone(timezone.utc)
        out.append({"at": at, "kind": ff_kind(e.get("title", "")), "title": e.get("title", ""), "source": "forexfactory",
                    "forecast": e.get("forecast") or None, "previous": e.get("previous") or None})
    return out


def save(events: list[dict]) -> int:
    if not events:
        return 0
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.executemany(
            """insert into gold_events (at, kind, title, source, forecast, previous) values (%s, %s, %s, %s, %s, %s)
               on conflict (at, kind) do update set title = excluded.title,
                    forecast = coalesce(excluded.forecast, gold_events.forecast),
                    previous = coalesce(excluded.previous, gold_events.previous),
                    source = case when gold_events.source = 'rule' then excluded.source else gold_events.source end""",
            [(e["at"], e["kind"], e.get("title", ""), e.get("source", ""), e.get("forecast"), e.get("previous")) for e in events])
    return len(events)


def sync(http: httpx.Client, api_key: str = "", since: date | None = None, weekly: bool = True) -> dict:
    """Store every known release time. Returns counts and a warning when NFP/CPI history is guessed or missing."""
    since = since or date(2021, 1, 1)
    bls = bls_events()
    with get_pool().connection() as conn:      # guesses of earlier versions, where the real days are known now
        conn.execute("delete from gold_events where kind = 'nfp' and source = 'rule' and extract(year from at) = any(%s)", (sorted({e["at"].year for e in bls}),))
    out = {"fomc": save(fomc_events()), "bls": save(bls)}
    if api_key:
        for kind in FRED_RELEASES:
            try:
                out[kind] = save(fred_events(http, api_key, kind, since))
            except httpx.HTTPError as exc:
                log.warning("FRED release dates %s: %r", kind, exc)
    else:
        out["nfp"] = save(first_fridays(since, datetime.now(timezone.utc).date() + timedelta(days=60)))
        out["warning"] = "no FRED_API_KEY: NFP times are a first-Friday guess and CPI history is missing"
    if weekly:
        try:
            out["forexfactory"] = save(ff_events(http))
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("forexfactory: %r", exc)
    return out


def load(start: datetime, end: datetime, kinds=("nfp", "cpi", "fomc")) -> list[dict]:
    with get_pool().connection() as conn:
        rows = conn.execute("""select at, kind, title from gold_events where at >= %s and at < %s and kind = any(%s)
                               order by at""", (start, end, list(kinds))).fetchall()
    # FRED and ForexFactory can both list one release; keep one per minute
    seen, out = set(), []
    for r in rows:
        key = int(r["at"].timestamp()) // 60
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out
