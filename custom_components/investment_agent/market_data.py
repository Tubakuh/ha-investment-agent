"""Asynchroner Marktdaten-Abruf (Yahoo Finance Chart API + CoinGecko Fallback).

Kein API-Key erforderlich. Rechnet Fremdwährungen automatisch in EUR um
(inklusive GBp/GBX Pence-Korrektur für Londoner Titel) und unterstützt
mehrere Zeiträume (1h, 1d, 1w, 1m, 1y) inklusive Zeitstempeln für die Chart-Achse.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import time
from typing import Any

import aiohttp

from .const import COINGECKO_ID_MAP, FALLBACK_FX_RATES_PER_EUR

_LOGGER = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
COINGECKO_SIMPLE_URL = "https://api.coingecko.com/api/v3/simple/price"
COINGECKO_CHART_URL = "https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HomeAssistant-InvestmentAgent/1.2",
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

# Zeitraum-Mapping für das Dashboard (1h, 1d, 1w, 1m, 1y)
TIMEFRAME_CONFIG: dict[str, tuple[str, str, int, int]] = {
    # key: (yahoo_range, yahoo_interval, coingecko_days, cache_ttl_seconds)
    "1h": ("1d", "5m", 1, 120),
    "1d": ("1d", "15m", 1, 180),
    "1w": ("5d", "60m", 7, 300),
    "1m": ("1mo", "1d", 30, 600),
    "1y": ("1y", "1wk", 365, 1800),
}


class MarketDataFetcher:
    """Ruft aktuelle Kurse, Tagesänderungen und Zeitreihen (1h..1y) in EUR ab."""

    def __init__(self, session: aiohttp.ClientSession, concurrency: int = 4) -> None:
        self._session = session
        self._semaphore = asyncio.Semaphore(concurrency)
        self._fx_rates: dict[str, float] = dict(FALLBACK_FX_RATES_PER_EUR)
        self._fx_updated_ts: float = 0.0
        self._series_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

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
                        _LOGGER.debug("Yahoo HTTP %s für %s (%s)", resp.status, symbol, chart_range)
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
        self._fx_rates = rates
        self._fx_updated_ts = time.monotonic()
        return rates, live_ok

    async def _ensure_fx_rates(self) -> dict[str, float]:
        if time.monotonic() - self._fx_updated_ts > 900:
            await self.fetch_fx_rates()
        return self._fx_rates

    async def fetch_coingecko_chart(
        self, symbol: str, days: int
    ) -> list[dict[str, Any]]:
        """Lädt EUR-Kurshistorie für Krypto über CoinGecko (Fallback z. B. für POL)."""
        cg_id = COINGECKO_ID_MAP.get(symbol)
        if not cg_id:
            return []
        url = COINGECKO_CHART_URL.format(coin_id=cg_id)
        params = {"vs_currency": "eur", "days": str(days)}
        async with self._semaphore:
            try:
                async with self._session.get(
                    url,
                    params=params,
                    headers=DEFAULT_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as resp:
                    if resp.status != 200:
                        return []
                    raw = await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                return []

        prices = raw.get("prices") or []
        pts: list[dict[str, Any]] = []
        for row in prices:
            if isinstance(row, list) and len(row) >= 2 and isinstance(row[1], (int, float)):
                ts_sec = int(row[0] / 1000)
                pts.append({"t": ts_sec, "v": round(float(row[1]), 6)})
        return pts

    async def fetch_coingecko_eur(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Fallback für Kryptowährungen (BISON) über CoinGecko in EUR inkl. 30T-Chart."""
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
                cg_pts = await self.fetch_coingecko_chart(symbol, 30)
                spark = [round(p["v"], 4) for p in self._downsample(cg_pts, 30)]
                month_pct = None
                if cg_pts and cg_pts[0]["v"] > 0:
                    month_pct = round(((float(eur_price) - cg_pts[0]["v"]) / cg_pts[0]["v"]) * 100.0, 2)
                out[symbol] = {
                    "symbol": symbol,
                    "kurs_eur": round(float(eur_price), 6),
                    "kurs_original": round(float(eur_price), 6),
                    "waehrung": "EUR",
                    "tagesaenderung_prozent": round(float(entry.get("eur_24h_change") or 0.0), 2),
                    "monatsaenderung_prozent": month_pct,
                    "kurszeit": iso_ts,
                    "quelle": "CoinGecko",
                    "exchange": "CoinGecko",
                    "boerse_offen": True,
                    "markt_status": "24/7",
                    "sparkline_30d": spark,
                    "sparkline_30d_start": cg_pts[0]["t"] if cg_pts else None,
                    "sparkline_30d_end": cg_pts[-1]["t"] if cg_pts else None,
                    "live": True,
                }
        return out

    @staticmethod
    def _downsample(pts: list[dict[str, Any]], max_points: int = 48) -> list[dict[str, Any]]:
        if len(pts) <= max_points:
            return pts
        step = (len(pts) - 1) / (max_points - 1)
        return [pts[round(i * step)] for i in range(max_points)]

    @staticmethod
    def _convert_to_eur(
        price: float, currency: str, fx_rates: dict[str, float]
    ) -> tuple[float, str]:
        """Rechnet Originalwährung sauber in EUR um (inkl. GBp/GBX Pence)."""
        cur = (currency or "EUR").strip()
        if cur in ("GBp", "GBX", "GBx"):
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

    async def fetch_series(self, symbol: str, timeframe: str) -> dict[str, Any]:
        """Lädt EUR-Verlauf inkl. Zeitstempeln für 1h, 1d, 1w, 1m oder 1y (mit Cache)."""
        tf = timeframe.lower() if timeframe else "1m"
        if tf not in TIMEFRAME_CONFIG:
            tf = "1m"

        y_range, y_interval, cg_days, ttl = TIMEFRAME_CONFIG[tf]
        cache_key = (symbol, tf)
        now = time.monotonic()
        cached = self._series_cache.get(cache_key)
        if cached and (now - cached[0]) < ttl:
            return cached[1]

        fx_rates = await self._ensure_fx_rates()
        pts: list[dict[str, Any]] = []
        source = "Yahoo Finance"

        res = await self._fetch_yahoo_chart(symbol, chart_range=y_range, interval=y_interval)
        if res:
            meta = res.get("meta") or {}
            currency = str(meta.get("currency") or "EUR")
            timestamps = res.get("timestamp") or []
            closes = (
                ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            )
            for ts, c in zip(timestamps, closes):
                if isinstance(ts, (int, float)) and isinstance(c, (int, float)) and c > 0:
                    c_eur, _ = self._convert_to_eur(float(c), currency, fx_rates)
                    pts.append({"t": int(ts), "v": round(c_eur, 6)})

        # Für 1h auf die letzten 60–90 Minuten der letzten Handelssitzung eingrenzen
        if tf == "1h" and len(pts) > 13:
            cutoff = pts[-1]["t"] - 3900
            recent = [p for p in pts if p["t"] >= cutoff]
            pts = recent if len(recent) >= 2 else pts[-12:]

        # CoinGecko-Fallback für Krypto, wenn Yahoo keine Punkte liefert
        if len(pts) < 2 and symbol in COINGECKO_ID_MAP:
            cg_pts = await self.fetch_coingecko_chart(symbol, cg_days)
            if tf == "1h" and len(cg_pts) > 2:
                cutoff = cg_pts[-1]["t"] - 3900
                recent = [p for p in cg_pts if p["t"] >= cutoff]
                cg_pts = recent if len(recent) >= 2 else cg_pts[-12:]
            if len(cg_pts) >= 2:
                pts = cg_pts
                source = "CoinGecko"

        pts = self._downsample(pts, 48)
        change_pct = None
        if len(pts) >= 2 and pts[0]["v"] > 0:
            change_pct = round(((pts[-1]["v"] - pts[0]["v"]) / pts[0]["v"]) * 100.0, 2)

        payload = {
            "symbol": symbol,
            "timeframe": tf,
            "source": source,
            "points": pts,
            "start_ts": pts[0]["t"] if pts else None,
            "end_ts": pts[-1]["t"] if pts else None,
            "change_pct": change_pct,
        }
        self._series_cache[cache_key] = (now, payload)
        return payload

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
            eur_price, norm_cur = self._convert_to_eur(float(price), currency, fx_rates)

            timestamps = res.get("timestamp") or []
            closes_raw = (
                ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            )
            valid_pairs: list[tuple[int, float]] = []
            sparkline: list[float] = []
            valid_ts: list[int] = []
            for ts, c in zip(timestamps, closes_raw):
                if isinstance(c, (int, float)) and c > 0:
                    if isinstance(ts, (int, float)):
                        valid_pairs.append((int(ts), float(c)))
                        valid_ts.append(int(ts))
                    c_eur, _ = self._convert_to_eur(float(c), currency, fx_rates)
                    sparkline.append(round(c_eur, 4))

            mkt_time = meta.get("regularMarketTime")

            # 1. Echte 1-Tages-Veränderung vs. Vortagesschluss (NICHT chartPreviousClose bei range=1mo!)
            prev_day_close: float | None = None
            if len(valid_pairs) >= 2:
                last_bar_ts, last_bar_c = valid_pairs[-1]
                # Wenn letzter Tagesbalken älter als 12 Std. vor regularMarketTime ist, ist er der Vortagesschluss;
                # sonst gehört er bereits zur aktuellen/letzten Handelssitzung -> vorletzter Balken ist Vortagesschluss.
                if isinstance(mkt_time, (int, float)) and (int(mkt_time) - last_bar_ts) > 43200:
                    prev_day_close = last_bar_c
                else:
                    prev_day_close = valid_pairs[-2][1]
            elif isinstance(meta.get("regularMarketPreviousClose"), (int, float)):
                prev_day_close = float(meta["regularMarketPreviousClose"])
            elif isinstance(meta.get("previousClose"), (int, float)):
                prev_day_close = float(meta["previousClose"])

            change_pct = None
            if isinstance(prev_day_close, (int, float)) and prev_day_close > 0:
                change_pct = round(((float(price) - prev_day_close) / prev_day_close) * 100.0, 2)

            # 2. Echte 1-Monats-Veränderung sauber getrennt
            month_base = meta.get("chartPreviousClose") or (valid_pairs[0][1] if valid_pairs else None)
            month_pct = None
            if isinstance(month_base, (int, float)) and month_base > 0:
                month_pct = round(((float(price) - float(month_base)) / float(month_base)) * 100.0, 2)

            # 3. Ehrlicher Börsenstatus (offen / Vorbörse / Nachbörse / Schlusskurs / 24/7)
            inst_type = str(meta.get("instrumentType") or "").upper()
            exchange_name = str(meta.get("fullExchangeName") or meta.get("exchangeName") or "")
            now_epoch = int(time.time())
            if inst_type == "CRYPTOCURRENCY" or exchange_name.upper() == "CCC":
                boerse_offen = True
                markt_status = "24/7"
            else:
                tp = meta.get("currentTradingPeriod") or {}
                reg = tp.get("regular") or {}
                pre = tp.get("pre") or {}
                post = tp.get("post") or {}
                if reg.get("start") and reg.get("end") and int(reg["start"]) <= now_epoch <= int(reg["end"]):
                    boerse_offen = True
                    markt_status = "Börse offen"
                elif pre.get("start") and pre.get("end") and int(pre["start"]) <= now_epoch <= int(pre["end"]):
                    boerse_offen = False
                    markt_status = "Vorbörse"
                elif post.get("start") and post.get("end") and int(post["start"]) <= now_epoch <= int(post["end"]):
                    boerse_offen = False
                    markt_status = "Nachbörse"
                else:
                    boerse_offen = False
                    markt_status = "Schlusskurs"

            if not sparkline or abs(sparkline[-1] - eur_price) > 1e-6:
                sparkline.append(round(eur_price, 4))
                if isinstance(mkt_time, (int, float)):
                    valid_ts.append(int(mkt_time))

            sparkline = sparkline[-30:]
            valid_ts = valid_ts[-30:]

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
                "monatsaenderung_prozent": month_pct,
                "kurszeit": iso_ts,
                "exchange": exchange_name,
                "boerse": exchange_name,
                "boerse_offen": boerse_offen,
                "markt_status": markt_status,
                "quelle": "Yahoo Finance",
                "sparkline_30d": sparkline,
                "sparkline_30d_start": valid_ts[0] if valid_ts else None,
                "sparkline_30d_end": valid_ts[-1] if valid_ts else None,
                "live": True,
            }

        await asyncio.gather(*(_load_symbol(sym) for sym in unique_symbols))

        missing_crypto = [
            s for s in unique_symbols if s in COINGECKO_ID_MAP and s not in quotes
        ]
        if missing_crypto:
            cg_quotes = await self.fetch_coingecko_eur(missing_crypto)
            quotes.update(cg_quotes)

        return quotes, fx_rates
