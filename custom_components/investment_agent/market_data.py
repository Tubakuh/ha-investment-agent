"""Asynchroner Marktdaten-Abruf (Yahoo Finance Chart API + CoinGecko Fallback).

Kein API-Key erforderlich. Rechnet Fremdwährungen automatisch in EUR um
(inklusive GBp/GBX Pence-Korrektur für Londoner Titel) und liefert
kompakte 30-Tage-Sparklines für sofortige Charts im Dashboard.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

import aiohttp

from .const import COINGECKO_ID_MAP, FALLBACK_FX_RATES_PER_EUR

_LOGGER = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
COINGECKO_SIMPLE_URL = "https://api.coingecko.com/api/v3/simple/price"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HomeAssistant-InvestmentAgent/1.0",
    "Accept": "application/json",
}

FX_SYMBOLS: dict[str, str] = {
    "USD": "EURUSD=X",
    "CAD": "EURCAD=X",
    "AUD": "EURAUD=X",
    "GBP": "EURGBP=X",
    "DKK": "EURDKK=X",
    "HKD": "EURHKD=X",
    "CHF": "EURCHF=X",
}


class MarketDataFetcher:
    """Ruft aktuelle Kurse, Tagesänderungen und 30-Tage-Verläufe ab."""

    def __init__(self, session: aiohttp.ClientSession, concurrency: int = 4) -> None:
        self._session = session
        self._semaphore = asyncio.Semaphore(concurrency)

    async def _fetch_yahoo_chart(
        self, symbol: str, chart_range: str = "1mo", interval: str = "1d"
    ) -> dict[str, Any] | None:
        """Fragt die öffentliche Yahoo Finance v8 Chart-API ab."""
        url = YAHOO_CHART_URL.format(symbol=symbol)
        params = {"range": chart_range, "interval": interval, "includePrePost": "false"}
        async with self._semaphore:
            try:
                async with self._session.get(
                    url,
                    params=params,
                    headers=DEFAULT_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as resp:
                    if resp.status != 200:
                        _LOGGER.debug("Yahoo HTTP %s für %s", resp.status, symbol)
                        return None
                    data = await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                _LOGGER.debug("Yahoo-Abruffehler für %s: %s", symbol, err)
                return None

        results = (data.get("chart") or {}).get("result") or []
        if not results:
            return None
        return results[0]

    async def fetch_fx_rates(self) -> tuple[dict[str, float], bool]:
        """Lädt aktuelle EUR-Wechselkurse; bei Ausfall greift EZB-Fallback."""
        rates = dict(FALLBACK_FX_RATES_PER_EUR)
        live_ok = False

        async def _load(cur: str, sym: str) -> None:
            nonlocal live_ok
            res = await self._fetch_yahoo_chart(sym, chart_range="5d", interval="1d")
            if not res:
                return
            meta = res.get("meta") or {}
            price = meta.get("regularMarketPrice")
            if isinstance(price, (int, float)) and price > 0:
                rates[cur] = float(price)
                live_ok = True

        await asyncio.gather(*(_load(cur, sym) for cur, sym in FX_SYMBOLS.items()))
        return rates, live_ok

    async def fetch_coingecko_eur(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Fallback für Kryptowährungen (BISON) über CoinGecko in EUR."""
        coin_ids = {
            COINGECKO_ID_MAP[s]: s for s in symbols if s in COINGECKO_ID_MAP
        }
        if not coin_ids:
            return {}

        params = {
            "ids": ",".join(coin_ids.keys()),
            "vs_currencies": "eur",
            "include_24hr_change": "true",
            "include_last_updated_at": "true",
        }
        try:
            async with self._session.get(
                COINGECKO_SIMPLE_URL,
                params=params,
                headers=DEFAULT_HEADERS,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                if resp.status != 200:
                    return {}
                raw = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return {}

        out: dict[str, dict[str, Any]] = {}
        for cg_id, symbol in coin_ids.items():
            entry = raw.get(cg_id) or {}
            eur_price = entry.get("eur")
            if isinstance(eur_price, (int, float)) and eur_price > 0:
                ts = entry.get("last_updated_at")
                iso_ts = (
                    datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                    if isinstance(ts, (int, float))
                    else datetime.now(timezone.utc).isoformat()
                )
                out[symbol] = {
                    "symbol": symbol,
                    "kurs_eur": round(float(eur_price), 6),
                    "kurs_original": round(float(eur_price), 6),
                    "waehrung": "EUR",
                    "tagesaenderung_prozent": round(float(entry.get("eur_24h_change") or 0.0), 2),
                    "kurszeit": iso_ts,
                    "quelle": "CoinGecko",
                    "live": True,
                }
        return out

    @staticmethod
    def _convert_to_eur(
        price: float, currency: str, fx_rates: dict[str, float]
    ) -> tuple[float, str]:
        """Rechnet Originalwährung sauber in EUR um (inkl. GBp/GBX Pence)."""
        cur = (currency or "EUR").strip()
        if cur in ("GBp", "GBX", "GBx"):
            # Londoner Kurse in Pence -> erst GBP, dann EUR
            gbp_price = price / 100.0
            rate = fx_rates.get("GBP", FALLBACK_FX_RATES_PER_EUR["GBP"])
            return gbp_price / rate, "GBX"
        cur_upper = cur.upper()
        if cur_upper == "EUR":
            return price, "EUR"
        rate = fx_rates.get(cur_upper)
        if rate and rate > 0:
            return price / rate, cur_upper
        return price, cur_upper

    async def fetch_quotes(
        self, symbols: list[str]
    ) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
        """Ruft alle eindeutigen Symbole gebündelt ab und normiert auf EUR."""
        unique_symbols = sorted({s.strip() for s in symbols if s and s.strip()})
        fx_rates, _ = await self.fetch_fx_rates()
        quotes: dict[str, dict[str, Any]] = {}

        async def _load_symbol(symbol: str) -> None:
            res = await self._fetch_yahoo_chart(symbol, chart_range="1mo", interval="1d")
            if not res:
                return
            meta = res.get("meta") or {}
            price = meta.get("regularMarketPrice")
            if not isinstance(price, (int, float)) or price <= 0:
                return

            currency = str(meta.get("currency") or "EUR")
            prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
            change_pct = None
            if isinstance(prev_close, (int, float)) and prev_close > 0:
                change_pct = round(((float(price) - float(prev_close)) / float(prev_close)) * 100.0, 2)

            eur_price, norm_cur = self._convert_to_eur(float(price), currency, fx_rates)

            # 30-Tage-Schlusskurse in EUR für sofortige Sparkline-Charts
            closes_raw = (
                ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            )
            sparkline: list[float] = []
            for c in closes_raw:
                if isinstance(c, (int, float)) and c > 0:
                    c_eur, _ = self._convert_to_eur(float(c), currency, fx_rates)
                    sparkline.append(round(c_eur, 4))
            # Letzten aktuellen Kurs anhängen, falls abweichend
            if not sparkline or abs(sparkline[-1] - eur_price) > 1e-6:
                sparkline.append(round(eur_price, 4))
            sparkline = sparkline[-30:]

            mkt_time = meta.get("regularMarketTime")
            iso_ts = (
                datetime.fromtimestamp(mkt_time, tz=timezone.utc).isoformat()
                if isinstance(mkt_time, (int, float))
                else datetime.now(timezone.utc).isoformat()
            )

            quotes[symbol] = {
                "symbol": symbol,
                "kurs_eur": round(eur_price, 6),
                "kurs_original": round(float(price), 6),
                "waehrung": norm_cur,
                "tagesaenderung_prozent": change_pct,
                "kurszeit": iso_ts,
                "boerse": meta.get("fullExchangeName") or meta.get("exchangeName"),
                "quelle": "Yahoo Finance",
                "sparkline_30d": sparkline,
                "live": True,
            }

        await asyncio.gather(*(_load_symbol(sym) for sym in unique_symbols))

        # CoinGecko-Fallback für Krypto-Symbole, die Yahoo nicht liefern konnte
        missing_crypto = [
            s for s in unique_symbols if s in COINGECKO_ID_MAP and s not in quotes
        ]
        if missing_crypto:
            cg_quotes = await self.fetch_coingecko_eur(missing_crypto)
            quotes.update(cg_quotes)

        return quotes, fx_rates
