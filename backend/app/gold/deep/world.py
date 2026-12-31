"""World news and politics by the hour, from GDELT 2.0 (free, no key): the same files for history and for the live loop.

Every 15 minutes GDELT publishes one file with the events it read in the world's news: who did what to whom, how
hostile it was, and the address of the article. A file is online before the time in its name (checked on files from
2020, 2023 and 2026), so everything stamped up to 12:00 is known at 12:00. Each hour becomes one row of counts:

    politics   how many events are material / verbal conflict, military force, threats, sanctions, conflict between the
               big powers; the average hostility (Goldstein scale) and tone
    topics     how many different articles have a topic's words in their address ("fed-cuts-rates-as-inflation-cools"):
               the attention the world's press gives to rates, inflation, tariffs, war, central-bank gold...

Counts are stored raw. The network sees surprises: attention now against the weeks before it (features.py).
"""
from __future__ import annotations

import io
import logging
import re
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from multiprocessing import get_context

import httpx
import numpy as np

log = logging.getLogger(__name__)
BASE = "https://storage.googleapis.com/data.gdeltproject.org/gdeltv2"  # GDELT's own bucket, with a valid certificate
FIRST_DAY = date(2015, 2, 19)

# ------------------------------------------------------------------------------------------------ what is counted
POLITICS = ("events", "verbal_conflict", "material_conflict", "force", "threat", "sanction", "big_power", "goldstein", "tone")
TOPICS: dict[str, str] = {  # words and two-word phrases as they stand in article addresses
    "fed": "fed fomc powell warsh hassett federal-reserve interest-rate interest-rates",
    "rate_cut": "rate-cut rate-cuts cuts-rates cut-rates cuts-interest lower-rates easing dovish",
    "rate_hike": "rate-hike rate-hikes hikes-rates raises-rates raise-rates higher-rates tightening hawkish",
    "inflation": "inflation cpi consumer-prices inflationary stagflation",
    "jobs": "payrolls jobs-report jobless unemployment",
    "recession": "recession downturn slowdown",
    "bank_crisis": "bank-failure bank-run bank-collapse bailout contagion insolvency credit-crunch banking-crisis financial-crisis",
    "debt": "debt-ceiling deficit shutdown downgrade treasuries bond-yields treasury-yields debt-crisis sovereign-debt",
    "dollar": "dollar greenback forex dollar-index",
    "dedollar": "brics yuan renminbi de-dollarization dedollarization reserve-currency",
    "tariffs": "tariff tariffs trade-war trade-deal trade-talks duties",
    "sanctions": "sanctions sanctioned embargo frozen-assets",
    "war": "war invasion airstrike airstrikes missile missiles troops bombing shelling offensive drone-strike drone-attack",
    "nuclear": "nuclear uranium enrichment icbm warhead warheads",
    "mideast": "iran israel gaza hezbollah houthi houthis hormuz tehran",
    "russia": "ukraine russia putin kremlin zelensky nato kyiv",
    "taiwan": "taiwan taipei south-china",
    "peace": "ceasefire cease-fire truce peace-talks peace-deal peace-plan peace-agreement",
    "terror": "terror terrorist terrorism hostage hostages bombing-kills",
    "oil": "oil crude opec brent oil-prices",
    "stocks_down": "sell-off selloff stocks-fall stocks-tumble stocks-plunge stocks-drop market-crash stocks-slide wall-street",
    "crypto": "bitcoin crypto cryptocurrency",
    "politics": "election impeachment coup martial-law resigns snap-election no-confidence",
    "china_economy": "pboc stimulus china-economy chinese-economy evergrande",
    "pandemic": "covid coronavirus pandemic lockdown outbreak",
    "safe_haven": "safe-haven haven",
}
GOLD_TOPICS = ("gold", "gold_official", "gold_buy", "gold_sell")
NAMES = POLITICS + ("articles",) + tuple(TOPICS) + GOLD_TOPICS
_WORDS: dict[str, list[int]] = {}
for _k, _ws in enumerate(TOPICS.values()):
    for _w in _ws.split():
        _WORDS.setdefault(_w, []).append(len(POLITICS) + 1 + _k)
_G0 = len(NAMES) - len(GOLD_TOPICS)

GOLD_CONTEXT = set("price prices bullion ounce spot futures reserve reserves etf etfs comex xau investors rally rallies record "
                   "miners metal metals silver central bank banks tonnes tons vault vaults demand holdings haven dollar fed".split())
NOT_THE_METAL = set("medal medals medalist olympic olympics coast cup trophy globe globes award awards goldman card visa cards "
                    "star rush jewelry necklace chain robbery smuggling smuggled heist thief stolen seized theft".split())
OFFICIAL = set("reserve reserves central treasury repatriate repatriates repatriation pboc rbi nbp cbr vault vaults sovereign".split())
BUY = set("buy buys buying bought purchase purchases purchased adds added add increases boosts boost raises accumulates hoard stockpile".split())
SELL = set("sell sells selling sold sale sales sells-off reduces reduced cuts offload offloads offloaded dumps dumped liquidates".split())
POWERS = set("USA CHN RUS IRN ISR UKR PRK TWN GBR DEU FRA IND PAK SAU TUR JPN KOR EUR".split())
_SPLIT = re.compile(r"[^a-z0-9]+")


def slug_words(url: str) -> list[str]:
    """The words of an article's address, without the site's name."""
    path = url.lower().split("://", 1)[-1].partition("/")[2]
    return [w for w in _SPLIT.split(path) if w and not (w.isdigit() and len(w) != 4)]


def gold_kind(words: list[str]) -> tuple[bool, bool, int]:
    """(is it about the metal, about official reserves, +1 buying / -1 selling / 0)."""
    s = set(words)
    if not ("gold" in s or "bullion" in s) or s & NOT_THE_METAL or not (("bullion" in s) or (s & GOLD_CONTEXT)):
        return False, False, 0
    official = bool(s & OFFICIAL)
    side = (1 if s & BUY else 0) - (1 if s & SELL else 0)
    return True, official, side


def count_file(raw: bytes, row: np.ndarray, seen: set[str], gold_urls: list[str]) -> None:
    """Add one 15-minute file (zipped, tab separated, 61 columns) to an hour's row of counts."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    for line in text.split("\n"):
        c = line.split("\t")
        if len(c) < 61:
            continue
        root, code, quad = c[28], c[26], c[29]
        row[0] += 1
        row[1] += quad == "3"
        row[2] += quad == "4"
        row[3] += root in ("18", "19", "20")
        row[4] += root == "13"
        row[5] += code.startswith("163") or code.startswith("172")
        a, b = c[7], c[17]
        row[6] += quad in ("3", "4") and a != b and a in POWERS and b in POWERS
        try:
            row[7] += float(c[30])
            row[8] += float(c[34])
        except ValueError:
            pass
        url = c[60].strip()
        if url in seen:
            continue
        seen.add(url)
        row[9] += 1
        words = slug_words(url)
        hit = set()
        for i, w in enumerate(words):
            hit.update(_WORDS.get(w, ()))
            if i:
                hit.update(_WORDS.get(words[i - 1] + "-" + w, ()))
        for j in hit:
            row[j] += 1
        metal, official, side = gold_kind(words)
        if metal:
            row[_G0] += 1
            row[_G0 + 1] += official
            row[_G0 + 2] += side > 0
            row[_G0 + 3] += side < 0
            if official:
                gold_urls.append(url)


def _get(http: httpx.Client, stamp: datetime) -> bytes | None:
    """One 15-minute file; None when GDELT never made it (its outages) or it cannot be read."""
    url = f"{BASE}/{stamp:%Y%m%d%H%M%S}.export.CSV.zip"
    for wait in (1, 4, None):
        try:
            r = http.get(url, timeout=30)
            if r.status_code == 200:
                return r.content
            if r.status_code in (403, 404):
                return None
        except httpx.TransportError:
            pass
        if wait:
            time.sleep(wait)
    return None


def hours(start: datetime, end: datetime, http: httpx.Client | None = None, threads: int = 24) -> tuple[list[tuple[int, np.ndarray, int]], list[tuple[int, str]]]:
    """Every full hour in (start, end]: (the hour's closing time, counts, how many of its four files existed), and the
    articles about official gold with the time they were seen."""
    own = http is None
    http = http or httpx.Client(limits=httpx.Limits(max_connections=threads))
    ends = [start + timedelta(hours=k + 1) for k in range(int((end - start).total_seconds() // 3600))]
    stamps = [h - timedelta(minutes=m) for h in ends for m in (45, 30, 15, 0)]
    out, golds = [], []
    try:
        with ThreadPoolExecutor(threads) as ex:
            files = list(ex.map(lambda s: _get(http, s), stamps))
    finally:
        if own:
            http.close()
    for k, h in enumerate(ends):
        row, seen, urls, n = np.zeros(len(NAMES), np.float32), set(), [], 0
        for raw in files[4 * k:4 * k + 4]:
            if raw:
                try:
                    count_file(raw, row, seen, urls)
                    n += 1
                except zipfile.BadZipFile:
                    pass
        t = int(h.timestamp())
        out.append((t, row, n))
        golds += [(t, u) for u in urls]
    return out, golds


def _day(d: date) -> tuple[list, list]:
    a = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    return hours(a, a + timedelta(days=1))


def history(days: list[date], procs: int = 2):
    """Whole days in parallel, in order: yields (day, rows, official-gold articles)."""
    with ProcessPoolExecutor(procs, mp_context=get_context("spawn")) as ex:   # a fork of a process with threads can hang
        for d, r in zip(days, ex.map(_day, days, chunksize=4)):
            yield d, *r
