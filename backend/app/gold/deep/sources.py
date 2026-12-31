"""The outside world for the deep model: rates, positions, each country's gold, world news, gold headlines.

    world news    GDELT, every hour (world.py)                                          table gold_world
    macro         FRED daily series, free CSV, no key                                   table gold_macro
    positions     CFTC Commitments of Traders, COMEX gold, free API, no key             table gold_macro: COT_NET, COT_OI
    reserves      IMF International Liquidity: every country's official gold, monthly   table gold_macro: RES_<country>, tonnes
    headlines     two gold news feeds, GDELT's article search (Reuters, Kitco, CNBC ... in one place) and the
                  articles world.py finds on official gold                              table gold_news

Each number is stored under the date it describes. `known_at` (data.py) says when the public could read it, and the
model sees it only from then on.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote

import feedparser
import httpx
import numpy as np

from app.db import get_pool
from app.gold import calendar as cal
from app.gold import data as gd
from app.gold.deep import features as ft
from app.gold.deep import world

log = logging.getLogger(__name__)
UTC = timezone.utc
COT_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"   # legacy report, futures only
COMEX_GOLD = "088691"
IMF_URL = "https://api.imf.org/external/sdmx/3.0/data/dataflow/IMF.STA/IL/~/*.RGV_REVS.FTO.M"
OZ_PER_TONNE = 32150.7466
FEEDS = {"SCMP": "https://www.scmp.com/rss/522194/feed",   # gold only: prices, central banks, China's demand
         "GoldBroker": "https://goldbroker.com/news.rss"}
EUR_URL = "https://data-api.binance.vision/api/v3/klines"   # Binance's public market data, no key: EUR against a digital dollar
DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"   # GDELT's article search: free, no key, one question per 5 seconds
SEARCHES = ('"gold reserves" (central OR bank OR tonnes) sourcelang:english',
            '"gold prices" (fed OR dollar OR yields OR war OR tariffs) sourcelang:english')


# ------------------------------------------------------------------------------------------------ when it was public
def epoch(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def as_known(series: str, rows: list[tuple[date, float]]) -> ft.Known:
    """(when public, value), in the order they became public; of values released together the newest wins."""
    k = np.array([epoch(gd.known_at(series, d)) for d, _ in rows], np.int64)
    v = np.array([x for _, x in rows], float)
    keep = np.r_[k[1:] > k[:-1], True] if len(k) else np.zeros(0, bool)
    return k[keep], v[keep]


# ------------------------------------------------------------------------------------------------ positions, reserves
def cot(http: httpx.Client, since: date = date(2000, 1, 1)) -> dict[str, list[tuple[date, float]]]:
    r = http.get(COT_URL, params={"cftc_contract_market_code": COMEX_GOLD, "$limit": 10000, "$order": "report_date_as_yyyy_mm_dd",
                                  "$where": f"report_date_as_yyyy_mm_dd >= '{since}T00:00:00.000'",
                                  "$select": "report_date_as_yyyy_mm_dd,open_interest_all,noncomm_positions_long_all,noncomm_positions_short_all"},
                 headers=gd.UA, timeout=60)
    r.raise_for_status()
    net, oi = [], []
    for x in r.json():
        d, total = date.fromisoformat(x["report_date_as_yyyy_mm_dd"][:10]), float(x["open_interest_all"])
        if total > 0:
            net.append((d, (float(x["noncomm_positions_long_all"]) - float(x["noncomm_positions_short_all"])) / total))
            oi.append((d, total))
    return {"COT_NET": net, "COT_OI": oi}


def one_a_week(rows: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """The last report of each week: since December 2026 there are two, and "4 reports ago" must stay 4 weeks ago."""
    return list({d.isocalendar()[:2]: (d, v) for d, v in rows}.values())


NOT_COUNTRIES = {"IMF", "BIS", "ECB", "EZB", "BCE", "BEA", "WLD", "EMU", "EUR", "XDR"}


def reserves(http: httpx.Client, since: str = "2002-M01") -> dict[str, list[tuple[date, float]]]:
    """Tonnes of official gold per country and month (first day of the month it describes)."""
    r = http.get(IMF_URL, params={"c[TIME_PERIOD]": f"ge:{since}"}, headers={**gd.UA, "Accept": "text/csv"}, timeout=180)
    r.raise_for_status()
    out: dict[str, list] = {}
    for x in csv.DictReader(io.StringIO(r.text)):
        c, m = (x.get("COUNTRY") or "").strip(), re.fullmatch(r"(\d{4})-M?(\d{2})", (x.get("TIME_PERIOD") or "").strip())
        if not m or not re.fullmatch(r"[A-Z]{3}", c) or c in NOT_COUNTRIES or not x.get("OBS_VALUE"):
            continue
        out.setdefault(f"RES_{c}", []).append((date(int(m[1]), int(m[2]), 1), float(x["OBS_VALUE"]) / OZ_PER_TONNE))
    return {k: sorted(v) for k, v in out.items()}


def reserve_features(res: dict[str, list[tuple[date, float]]]) -> tuple[np.ndarray, np.ndarray]:
    """World buying over 3 and 12 months and how many more countries buy than sell. A country that has not reported
    yet keeps its last figure: a late report is not a sale."""
    months = sorted({d for v in res.values() for d, _ in v})
    if len(months) < 13:
        return np.zeros(0, np.int64), np.zeros((0, 3))
    at = {m: i for i, m in enumerate(months)}
    T = np.full((len(months), len(res)), np.nan)
    for j, v in enumerate(res.values()):
        for d, x in v:
            T[at[d], j] = x
    for i in range(1, len(months)):
        T[i] = np.where(np.isnan(T[i]), T[i - 1], T[i])
    f = np.zeros((len(months), 3))
    d3, d12 = np.nan_to_num(T[3:] - T[:-3]), np.nan_to_num(T[12:] - T[:-12])
    f[3:, 0] = np.clip(d3.sum(1) / 150, -3, 3)
    f[12:, 1] = np.clip(d12.sum(1) / 600, -3, 3)
    f[3:, 2] = np.clip(((d3 >= 1).sum(1) - (d3 <= -1).sum(1)) / 10, -3, 3)
    return np.array([epoch(gd.known_at("RES_", m)) for m in months], np.int64), f


COUNTRIES = {  # how headlines name a country's gold holder -> IMF code
    "USA": "united states|us treasury|fort knox", "DEU": "germany|german|bundesbank", "ITA": "italy|italian|bank of italy",
    "FRA": "france|french|banque de france", "RUS": "russia|russian|bank of russia|moscow", "CHN": "china|chinese|pboc|people.s bank|beijing",
    "CHE": "switzerland|swiss|snb", "IND": "india|indian|rbi|reserve bank of india", "JPN": "japan|japanese|bank of japan", "TUR": "turkey|turkish|t.rkiye|cbrt",
    "NLD": "netherlands|dutch", "POL": "poland|polish|nbp|glapi.ski", "UZB": "uzbekistan|uzbek", "KAZ": "kazakhstan|kazakh", "GBR": "united kingdom|uk|britain|bank of england",
    "CZE": "czech", "HUN": "hungary|hungarian", "SGP": "singapore", "PHL": "philippines|philippine|bsp", "BRA": "brazil|brazilian", "SRB": "serbia|serbian",
    "EGY": "egypt|egyptian", "QAT": "qatar", "IRQ": "iraq|iraqi", "GHA": "ghana", "VEN": "venezuela|venezuelan", "SAU": "saudi", "ARE": "uae|emirates",
    "AUT": "austria|austrian", "BEL": "belgium|belgian", "ESP": "spain|spanish", "PRT": "portugal|portuguese", "SWE": "sweden|swedish|riksbank", "THA": "thailand|thai",
    "KOR": "south korea|bank of korea", "IDN": "indonesia|indonesian", "MEX": "mexico|mexican|banxico", "ZAF": "south africa", "LBY": "libya|libyan", "BOL": "bolivia|bolivian",
    "BGR": "bulgaria|bulgarian", "ROU": "romania|romanian", "IRN": "iran|iranian", "UKR": "ukraine|ukrainian", "AZE": "azerbaijan|sofaz", "BLR": "belarus"}
NAMES = {"USA": "United States", "DEU": "Germany", "ITA": "Italy", "FRA": "France", "RUS": "Russia", "CHN": "China", "CHE": "Switzerland", "IND": "India",
         "JPN": "Japan", "TUR": "Türkiye", "NLD": "Netherlands", "POL": "Poland", "UZB": "Uzbekistan", "KAZ": "Kazakhstan", "GBR": "United Kingdom", "CZE": "Czechia",
         "HUN": "Hungary", "SGP": "Singapore", "PHL": "Philippines", "BRA": "Brazil", "SRB": "Serbia", "EGY": "Egypt", "QAT": "Qatar", "IRQ": "Iraq",
         "SAU": "Saudi Arabia", "ARE": "UAE", "TWN": "Taiwan", "PRT": "Portugal", "LBN": "Lebanon", "ESP": "Spain", "AUT": "Austria", "BEL": "Belgium",
         "THA": "Thailand", "KOR": "South Korea", "GRC": "Greece", "ROU": "Romania", "BGR": "Bulgaria", "ZAF": "South Africa", "MEX": "Mexico",
         "GEO": "Georgia", "KGZ": "Kyrgyzstan", "MNG": "Mongolia", "KHM": "Cambodia", "GHA": "Ghana", "JOR": "Jordan", "AZE": "Azerbaijan", "ARG": "Argentina", "PER": "Peru",
         "BOL": "Bolivia", "COL": "Colombia", "VEN": "Venezuela", "SVK": "Slovakia", "FIN": "Finland", "SWE": "Sweden", "DNK": "Denmark", "AUS": "Australia", "PAK": "Pakistan",
         "BGD": "Bangladesh", "LKA": "Sri Lanka", "NPL": "Nepal", "MMR": "Myanmar", "MYS": "Malaysia", "IDN": "Indonesia", "KWT": "Kuwait", "LBY": "Libya", "DZA": "Algeria",
         "NGA": "Nigeria", "KEN": "Kenya", "TZA": "Tanzania", "UGA": "Uganda", "ZWE": "Zimbabwe", "BIH": "Bosnia and Herzegovina", "MKD": "North Macedonia", "ALB": "Albania",
         "HRV": "Croatia", "UKR": "Ukraine", "BLR": "Belarus", "LTU": "Lithuania", "LVA": "Latvia", "IRL": "Ireland", "TJK": "Tajikistan", "IRN": "Iran"}


def movers(res: dict[str, list[tuple[date, float]]], n: int = 5) -> dict:
    """Who holds most, who bought and sold most over their last 3 reported months, and who over 12."""
    hold = sorted(((k[4:], v[-1][1], v[-1][0]) for k, v in res.items() if v), key=lambda x: -x[1])
    fresh = max((x[2] for x in hold), default=None)
    out = {"holders": hold[:n], "as_of": fresh}
    for label, back in (("3m", 3), ("12m", 12)):
        ch = [(k[4:], v[-1][1] - v[-1 - back][1]) for k, v in res.items() if len(v) > back and (fresh - v[-1][0]).days < 130]
        ch.sort(key=lambda x: -x[1])
        out[f"buyers_{label}"] = [x for x in ch[:n] if x[1] >= 0.5]
        out[f"sellers_{label}"] = [x for x in reversed(ch[-n:]) if x[1] <= -0.5]
    return out


# ------------------------------------------------------------------------------------------------ headlines
_OFFICIAL = re.compile(r"central banks?|gold reserves?|reserves|reserve bank|national bank|bank of (?:russia|korea|japan|england|italy|ghana|thailand|mexico)|treasury|"
                       r"bundesbank|\bpboc\b|people.s bank|\brbi\b|\bnbp\b|\bcbrt\b|\bimf\b|official (?:sector|gold)|state gold", re.I)
_PRIVATE = re.compile(r"\b(?:imports?|exports?|etfs?|hedge funds?|investors?|consumers?|households?|shoppers|buyers|retail\w*|smuggl\w*|seiz\w*|stolen|theft|thieves|heist|robbery)\b", re.I)
_NOT_STATE = re.compile(r"\b(?:stocks?|shares|medal\w*|min(?:e|es|er|ers|ing)|deposits?|drill\w*|explor\w+|discover\w*|feasibility|resources?|sovereign gold bonds?|"
                        r"barrick|newmont|agnico|kinross|import dut(?:y|ies)|jewell?er\w*|coins?|gold loans?)\b", re.I)
_DENIED = re.compile(r"\b(?:den(?:y|ies|ied)|dismiss\w*|reject\w*|refut\w+|fake|false|rumou?rs?|fact[- ]check|suspends?|suspended|halts?|paus\w+|warn\w*|caution\w*|did|might|could|should|"
                     r"may (?:have|be|sell|buy|start|need)|no gold|not (?:sell|sold|buy)\w*|ban(?:s|ned)?)\b", re.I)
_BUY = re.compile(r"\b(buy|buys|buying|bought|purchas\w+|adds?|added|adding|boosts?|raises?|increas\w+|accumulat\w+|expands?|stockpil\w+)\b", re.I)
_SELL = re.compile(r"\b(sell|sells|selling|sold|sales?|offload\w*|dump\w*|liquidat\w+|reduc\w+|cuts? (?:its |their )?(?:gold|holdings|reserves)|draws? down)\b", re.I)
_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(million|mln|m)?\s*[- ]?(tonnes?|tons?|metric tons?|ounces?|oz|kg|kilograms?|kilos?)\b", re.I)
_PRICE = re.compile(r"\b(gold|bullion|xau\S*)\b.*\b(rise|rises|rose|fall|falls|fell|slips?|slid|slides?|edges?|climbs?|gains?|jumps?|drops?|tumbles?|steady|steadies|hits? (?:an? |new |fresh |record|all[- ]time|\$|\d)|record|rebounds?|"
                    r"retreats?|eases?|surges?|soars?|plunges?|holds?|flat|higher|lower|near|above|below|forecasts?|outlook|price today|rate today)\b", re.I)
_DRIVERS = (  # what usually pushes gold which way
    (re.compile(r"rate cuts?|cuts? (?:interest )?rates|dovish|easing", re.I), 1), (re.compile(r"rate hikes?|hikes? (?:interest )?rates|raises? rates|hawkish|higher for longer", re.I), -1),
    (re.compile(r"dollar (?:falls?|slips?|weak\w*|slides?|drops?)|weak(?:er)? dollar", re.I), 1), (re.compile(r"dollar (?:rises?|gains?|strength\w*|climbs?|jumps?)|strong(?:er)? dollar", re.I), -1),
    (re.compile(r"yields? (?:fall|drop|slip|ease)", re.I), 1), (re.compile(r"yields? (?:rise|climb|jump|surge)", re.I), -1),
    (re.compile(r"\b(?:war|invasion|invades?|missiles?|airstrikes?|attacks?|escalat\w+|sanctions|tariffs?|safe[- ]haven|default|bank (?:failure|run|collapse))\b", re.I), 1),
    (re.compile(r"\b(?:ceasefire|truce|peace (?:deal|talks|plan)|trade deal|de-escalat\w+|risk[- ]on)\b", re.I), -1))


def _of_gold(verb: re.Pattern, text: str) -> bool:
    """Is it gold that is bought or sold here? "sells 62 tonnes of gold", "gold purchases"; not "gold falls as Japan sells dollars"."""
    return any(re.match(r"\W+(?:\w+\W+){0,6}?(?:gold|bullion)\b", text[m.end():], re.I) or re.search(r"\b(?:gold|bullion)\W+(?:\w+\W+){0,2}$", text[:m.start()], re.I)
               for m in verb.finditer(text))


def read_headline(title: str) -> dict:
    """What a gold headline says: kind (official = a state buying or selling; price = it only reports the price, which
    is an effect and not a cause; driver; other), country, side, tonnes, and its usual push on gold in -1..1."""
    text = re.sub(r"\bU\.S\.?|\bUS\b", "United States", title)
    low = text.lower()
    out = {"kind": "other", "country": None, "side": 0, "tonnes": None, "score": 0.0}
    if m := _AMOUNT.search(text):
        x = float(m[1].replace(",", "")) * (1e6 if m[2] else 1)
        unit = m[3].lower()
        out["tonnes"] = round(x / OZ_PER_TONNE if unit.startswith(("ou", "oz")) else x / 1000 if unit.startswith("k") else x, 2)
    named = sorted((m.start(), c) for c, pat in COUNTRIES.items() if (m := re.search(rf"\b(?:{pat})\b", low)))
    country = named[0][1] if named else None
    if "gold" in low and not _NOT_STATE.search(text) and (_OFFICIAL.search(text) or (country and out["tonnes"] and not _PRIVATE.search(text))):
        out["kind"], out["country"] = "official", country
        b, s = _of_gold(_BUY, text), _of_gold(_SELL, text)
        out["side"] = 0 if b == s or _DENIED.search(text) else 1 if b else -1   # "denies selling" is not a sale
        out["score"] = float(out["side"])
        return out
    push = sum(sign for pat, sign in _DRIVERS if pat.search(text))
    if _PRICE.search(text):
        out["kind"] = "price"
    elif push:
        out["kind"] = "driver"
        out["score"] = float(np.clip(push, -1, 1))
    return out


def _item(title: str, url: str, published: datetime | None, source: str) -> dict:
    return {"title": title.strip()[:300], "url": url, "published": published, "source": source, **read_headline(title)}


def feed_items(source: str, raw: bytes) -> list[dict]:
    return [_item(e.get("title") or "", e.get("link", ""), datetime(*e.published_parsed[:6], tzinfo=UTC) if e.get("published_parsed") else None, source)
            for e in feedparser.parse(raw).entries]


def search_items(found: dict) -> list[dict]:
    """The answer of GDELT's article search: {"articles": [{"url", "title", "seendate": "20261230T121500Z", "domain"}]}."""
    out = []
    for a in found.get("articles") or []:
        try:
            when = datetime.strptime(a.get("seendate", ""), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            when = None
        out.append(_item(re.sub(r"\s+([,.%:;?!])", r"\1", a.get("title") or ""), a.get("url", ""), when, a.get("domain", "")))
    return out


def address_title(url: str) -> str:
    """The headline inside an article's address: its part with the most words, without file endings and id numbers."""
    parts = [re.sub(r"\.\w{2,5}$", "", unquote(x)) for x in url.split("://", 1)[-1].split("?")[0].split("/")[1:]]
    words = max(([w for w in re.split(r"[^\w.]+|_", x) if w and not re.fullmatch(r"(?=\w*\d)\w{6,}", w)] for x in parts), key=len, default=[])
    return " ".join(words)


def address_items(golds: list[tuple[int, str]]) -> list[dict]:
    """The articles world.py found on official gold."""
    return [_item(address_title(u), u, datetime.fromtimestamp(t, UTC), u.split("/")[2]) for t, u in golds]


def headlines(http: httpx.Client, now: datetime | None = None, pause: float = 6.0) -> list[dict]:
    """Gold headlines of the last two days from every source that answers."""
    now, got = now or datetime.now(UTC), []
    for name, url in FEEDS.items():
        try:
            got += feed_items(name, http.get(url, headers=gd.UA, timeout=20, follow_redirects=True).raise_for_status().content)
        except httpx.HTTPError as exc:
            log.warning("gold headlines, %s: %r", name, exc)
    for k, q in enumerate(SEARCHES):
        if k:
            time.sleep(pause)
        try:
            got += search_items(http.get(DOC_URL, params={"query": q, "mode": "ArtList", "format": "json", "timespan": "1d", "maxrecords": 100, "sort": "DateDesc"},
                                         headers=gd.UA, timeout=30).raise_for_status().json())
        except (httpx.HTTPError, ValueError) as exc:   # "too many requests" comes as plain text
            log.warning("gold headlines, search: %r", exc)
    return fresh(got, now)


def fresh(items: list[dict], now: datetime) -> list[dict]:
    """About gold, not older than two days, each title once."""
    seen, out = set(), []
    for x in items:
        key = x["title"].lower()
        if key in seen or not re.search(r"\b(gold|bullion|xau)", key) or (x["published"] and x["published"] < now - timedelta(days=2)):
            continue
        seen.add(key)
        out.append(x)
    return out


def save_headlines(items: list[dict]) -> list[dict]:
    """Store the new ones; returns those not seen before."""
    new = []
    with get_pool().connection() as conn:
        for x in items:
            r = conn.execute("""insert into gold_news (title, url, source, published, kind, country, side, tonnes, score)
                                values (%s, %s, %s, %s, %s, %s, %s, %s, %s) on conflict (title) do nothing returning id""",
                             (x["title"], x["url"], x["source"], x["published"], x["kind"], x["country"], x["side"], x["tonnes"], x["score"])).fetchone()
            if r:
                new.append({**x, "id": r["id"]})
    return new


def big_moves(new: list[dict], min_tonnes: float = 5.0) -> list[dict]:
    """New headlines about a state's gold sale, or a purchase of some size, not yet told about that country and side."""
    out = []
    with get_pool().connection() as conn:
        for x in new:
            if x["kind"] != "official" or not x["side"] or not x["country"] or (x["side"] > 0 and (x["tonnes"] or 0) < min_tonnes):
                continue
            told = conn.execute("""select 1 from gold_news where alerted and country = %s and side = %s and seen_at > now() - interval '5 days' limit 1""",
                                (x["country"], x["side"])).fetchone()
            if not told:
                conn.execute("update gold_news set alerted = true where id = %s", (x["id"],))
                out.append(x)
    return out


# ------------------------------------------------------------------------------------------------ the database
def save_series(series: dict[str, list[tuple[date, float]]]) -> int:
    rows = [(s, d, v) for s, x in series.items() for d, v in x]
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.executemany("""insert into gold_macro (series, d, value) values (%s, %s, %s)
                           on conflict (series, d) do update set value = excluded.value""", rows)
    return len(rows)


def load_series(prefix: str) -> dict[str, list[tuple[date, float]]]:
    with get_pool().connection() as conn:
        rows = conn.execute("select series, d, value from gold_macro where series like %s order by series, d", (prefix.replace("_", r"\_") + "%",)).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["series"], []).append((r["d"], r["value"]))
    return out


def save_world(rows: list[tuple[int, np.ndarray, int]]) -> int:
    with get_pool().connection() as conn, conn.cursor() as cur:
        cur.executemany("""insert into gold_world (t, files, counts) values (to_timestamp(%s), %s, %s)
                           on conflict (t) do update set files = excluded.files, counts = excluded.counts where excluded.files >= gold_world.files""",
                        [(t, n, [float(x) for x in c]) for t, c, n in rows])
    return len(rows)


def load_world(since: datetime) -> tuple[np.ndarray, np.ndarray]:
    with get_pool().connection() as conn:
        rows = conn.execute("select extract(epoch from t)::bigint as t, counts from gold_world where t >= %s and files > 0 order by t", (since,)).fetchall()
    rows = [r for r in rows if len(r["counts"]) == len(world.NAMES)]
    return np.array([r["t"] for r in rows], np.int64), np.array([r["counts"] for r in rows], np.float32).reshape(-1, len(world.NAMES))


def backfill_world(first: date, last: date, procs: int = 2, limit: int | None = None) -> int:
    """The missing days of [first, last), newest first, so that an interrupted run leaves the most useful part."""
    with get_pool().connection() as conn:
        have = {r["d"] for r in conn.execute("""select ((t - interval '1 second') at time zone 'UTC')::date as d from gold_world group by 1 having count(*) >= 24""").fetchall()}
    days = [d for k in range((last - first).days) if (d := last - timedelta(days=k + 1)) not in have][:limit]
    n = 0
    for d, rows, _ in world.history(days, procs):
        n += save_world(rows)
        if d.day == 1:
            log.info("world news stored back to %s", d)
    return n


def sync_world(http: httpx.Client, now: datetime) -> list[dict]:
    """The hours since the last stored one (at most two days here; backfill_world does the rest). Returns what the
    articles on official gold say."""
    top = now.replace(minute=0, second=0, microsecond=0)
    with get_pool().connection() as conn:
        r = conn.execute("select max(t) as t from gold_world where files = 4").fetchone()
    start = max(r["t"] or top - timedelta(days=2), top - timedelta(days=2))
    if start >= top:
        return []
    rows, golds = world.hours(start, top, http)
    save_world([r for r in rows if r[2]])
    return fresh(address_items(golds), now)


def fetch_slow(http: httpx.Client) -> dict[str, dict[str, list[tuple[date, float]]]]:
    """Rates and fear indexes, futures positions, reserves: {source: {series: rows}}. One source failing never stops the
    others: its inputs are just masked once they are old."""
    out: dict = {}
    for name, get in (("macro", lambda: {s: gd.fred_series(http, s) for s in ft.MACRO}), ("positions", lambda: cot(http)), ("reserves", lambda: reserves(http))):
        try:
            out[name] = get()
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("gold %s: %r", name, exc)
            out[name] = {}
    return out


def sync_slow(http: httpx.Client) -> dict:
    return {name: save_series(series) if series else "failed" for name, series in fetch_slow(http).items()}


def slow_inputs(series: dict[str, list[tuple[date, float]]]) -> dict:
    """The parts of ft.Raw that come from dated series, each value from the day it was public."""
    out: dict = {"macro": {s: as_known(s, series[s]) for s in ft.MACRO if series.get(s)}}
    if series.get("COT_NET"):
        k, net = as_known("COT_NET", one_a_week(series["COT_NET"]))
        out["cot"] = (k, net, as_known("COT_OI", one_a_week(series["COT_OI"]))[1])
    k, f = reserve_features({s: v for s, v in series.items() if s.startswith("RES_")})
    if len(k):
        out["reserves"] = (k, f)
    return out


_HOUR_SQL = """select extract(epoch from date_trunc('hour', t))::bigint as h, (array_agg({bo} order by t))[1] as bo, max({bh}) as bh, min({bl}) as bl,
  (array_agg({bc} order by t desc))[1] as bc, (array_agg({ao} order by t))[1] as ao, max({ah}) as ah, min({al}) as al, (array_agg({ac} order by t desc))[1] as ac
  from {table} where {where} group by 1 having count(distinct date_trunc('minute', t)) >= 10 order by 1"""


def hour_bars(symbol: str, since: datetime, until: datetime) -> gd.Bars:
    """Hour bars straight from the stored minutes, a year at a time (the database does the work)."""
    q = _HOUR_SQL.format(table="gold_bars_1m", where="symbol = %s and source = 'dukascopy' and t >= %s and t < %s", **{k: k for k in gd.FIELDS[1:]})
    rows = []
    with get_pool().connection() as conn:
        for y in range(since.year, until.year + 1):
            a, b = max(since, datetime(y, 1, 1, tzinfo=UTC)), min(until, datetime(y + 1, 1, 1, tzinfo=UTC))
            rows += [tuple(r.values()) for r in conn.execute(q, (symbol, a, b)).fetchall()]
    return gd.Bars.from_rows(rows)


def live_bars(since: datetime, until: datetime) -> gd.Bars:
    """Hour bars from the live Gate quotes, complete hours only."""
    q = _HOUR_SQL.format(table="gold_quotes", where="t >= %s and t < %s", bo="bid", bh="bid", bl="bid", bc="bid", ao="ask", ah="ask", al="ask", ac="ask")
    with get_pool().connection() as conn:
        rows = conn.execute(q, (since, until)).fetchall()
    return gd.Bars.from_rows([tuple(r.values()) for r in rows])


def candle_bars(k: np.ndarray, spread: float) -> gd.Bars:
    """Trade candles [open time, open, high, low, close] turned into bid / ask with a usual spread."""
    b, a = 1 - spread / 2, 1 + spread / 2
    return gd.Bars(k[:, 0].astype(np.int64), k[:, 1] * b, k[:, 2] * b, k[:, 3] * b, k[:, 4] * b, k[:, 1] * a, k[:, 2] * a, k[:, 3] * a, k[:, 4] * a)


def live_eur(http: httpx.Client, until: datetime) -> gd.Bars:
    """The last ten days of EUR/USD by the hour: the stored history ends yesterday."""
    r = http.get(EUR_URL, params={"symbol": "EURUSDT", "interval": "1h", "limit": 240}, headers=gd.UA, timeout=15)
    r.raise_for_status()
    k = np.array([[int(c[0]) // 1000, *map(float, c[1:5])] for c in r.json()], float).reshape(-1, 5)
    return candle_bars(k[k[:, 0] + ft.HOUR <= until.timestamp()], 1e-4)


def join(old: gd.Bars, new: gd.Bars) -> gd.Bars:
    """History and live prices in one series. The live market's level differs a little (a contract, a digital dollar):
    the history is scaled to it where both exist, so the join is not a fake move."""
    if not len(old) or not len(new):
        return new if len(new) else old
    both, i, j = np.intersect1d(old.t, new.t, return_indices=True)
    k = float(np.median(new.mid[j[-24:]] / old.mid[i[-24:]])) if len(both) else float((new.bo[0] + new.ao[0]) / 2 / old.mid[-1])
    keep = old.t < new.t[0] if not len(both) else old.t <= both[-1]
    add = new.t > (both[-1] if len(both) else -1)
    return gd.Bars(np.r_[old.t[keep], new.t[add]], *(np.r_[getattr(old, f)[keep] * k, getattr(new, f)[add]] for f in gd.FIELDS[1:]))


def load_raw(since: datetime, now: datetime, bars: tuple[gd.Bars, gd.Bars] | None = None, http: httpx.Client | None = None,
             news: tuple[np.ndarray, np.ndarray] | None = None) -> ft.Raw:
    """Everything stored, as the network reads it. bars = the stored (gold, EUR/USD) hour bars and news = the world news,
    if already loaded; http = also ask for the newest EUR/USD."""
    top = now.replace(minute=0, second=0, microsecond=0)
    gold, eur = bars or (hour_bars("XAUUSD", since, top), hour_bars("EURUSD", since, top))
    gold = join(gold, live_bars(top - timedelta(days=10), top))
    if http is not None:
        try:
            eur = join(eur, live_eur(http, top))
        except (httpx.HTTPError, ValueError, IndexError) as exc:   # the dollar inputs are masked until it is back
            log.warning("EUR/USD now: %r", exc)
    slow = {k: v for prefix in (*ft.MACRO, "COT_", "RES_") for k, v in load_series(prefix).items()}
    with get_pool().connection() as conn:
        h = conn.execute("select extract(epoch from seen_at)::bigint as t, score from gold_news where kind in ('official', 'driver') and seen_at < %s order by seen_at", (top,)).fetchall()
    ev = np.array([int(e["at"].timestamp()) for e in cal.load(since, now + timedelta(days=40))], np.int64)
    return ft.Raw(gold, eur=(eur.t + ft.HOUR, eur.mid) if len(eur) else None, events=ev, **slow_inputs(slow),
                  world=news or load_world(since - timedelta(days=100)), headlines=(np.array([r["t"] for r in h], np.int64), np.array([r["score"] for r in h], float)))
