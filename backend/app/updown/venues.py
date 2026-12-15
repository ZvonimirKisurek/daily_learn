"""BTC on the perpetual-futures venues that usually move first: Binance USDT-M perp (Bybit as a fallback).

Price discovery for BTC happens mostly on the big perp books; Coinbase spot (our settlement proxy, plus the measured
Chainlink basis) and the Polymarket crowd follow seconds later. So the perp mid and how it moved in the last half
minute are candidate inputs the market may price slowly (app/updown/edge.py). Funding is the slow "crowded side" gauge.

Never blocks the 10-second loop for long: a short timeout, and after a failure the venue is skipped for a few minutes
(Binance refuses some regions with HTTP 451; then Bybit answers alone). Everything returned is public market data; no keys.
"""
from __future__ import annotations

import logging
import time

import httpx

log = logging.getLogger(__name__)
BINANCE = "https://fapi.binance.com/fapi/v1"
BYBIT = "https://api.bybit.com/v5/market/tickers"
TIMEOUT = 2.5
COOLDOWN_S = 300       # skip a venue this long after it fails
FUNDING_EVERY_S = 60   # funding changes every 8 hours; fetching it once a minute is plenty


class Perp:
    def __init__(self) -> None:
        self._down_until: dict[str, float] = {}
        self._funding: tuple[float, float | None] = (0.0, None)  # (fetched at, rate)

    def _ok(self, venue: str, now: float) -> bool:
        return self._down_until.get(venue, 0.0) <= now

    def _fail(self, venue: str, now: float, exc: Exception) -> None:
        self._down_until[venue] = now + COOLDOWN_S
        log.info("perp venue %s unavailable for %ss: %r", venue, COOLDOWN_S, exc)

    def quote(self, http: httpx.Client, now: float | None = None) -> dict:
        """{"venue", "perp" (mid), "funding"} or {} when no venue answers."""
        now = now or time.time()
        if self._ok("binance", now):
            try:
                r = http.get(f"{BINANCE}/ticker/bookTicker", params={"symbol": "BTCUSDT"}, timeout=TIMEOUT)
                r.raise_for_status()
                b = r.json()
                out = {"venue": "binance", "perp": round((float(b["bidPrice"]) + float(b["askPrice"])) / 2, 2)}
                if now - self._funding[0] >= FUNDING_EVERY_S:
                    try:
                        f = http.get(f"{BINANCE}/premiumIndex", params={"symbol": "BTCUSDT"}, timeout=TIMEOUT)
                        f.raise_for_status()
                        self._funding = (now, float(f.json()["lastFundingRate"]))
                    except (httpx.HTTPError, KeyError, ValueError):
                        self._funding = (now, self._funding[1])
                out["funding"] = self._funding[1]
                return out
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                self._fail("binance", now, exc)
        if self._ok("bybit", now):
            try:
                r = http.get(BYBIT, params={"category": "linear", "symbol": "BTCUSDT"}, timeout=TIMEOUT)
                r.raise_for_status()
                t = r.json()["result"]["list"][0]
                return {"venue": "bybit", "perp": round((float(t["bid1Price"]) + float(t["ask1Price"])) / 2, 2),
                        "funding": float(t["fundingRate"])}
            except (httpx.HTTPError, KeyError, ValueError, IndexError) as exc:
                self._fail("bybit", now, exc)
        return {}
