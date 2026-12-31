"""Kostenloser Live-News-, Großaktionärs-, Whale- & Makro-Abruf (0,00 EUR).

Kein API-Key, kein Billing, keine Bezahl-Abos:
1. Titel-News (DE + EN kombiniert): Yahoo Finance RSS + Google News DE für Depot & Watchlist.
2. Globale & deutsche Börsen-News: Tagesschau Wirtschaft, Google News Börse DE, CNBC, MarketWatch, CoinDesk.
3. Großaktionäre, Insider & Krypto-Whales:
   - Offizielle US-SEC-EDGAR Schedule 13D / 13D-A (>5 %-Großaktionäre / Aktivisten)
   - DE/EU Stimmrechtsmitteilungen, Großaktionäre & Directors' Dealings (Insiderkäufe)
   - US 13D/13F / Activist / Insider Buying News
   - Krypto-Whales & Bitcoin/ETH-ETF-Zu-/Abflüsse
4. Makro-, Angst- & Rohstoff-Barometer:
   - Yahoo Finance: VIX, US 10J-Zins, EUR/USD, Kupfer (HG=F), Gold (GC=F), Öl (CL=F)
   - Alternative.me: Crypto Fear & Greed Index
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import re
import time
from typing import Any
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import aiohttp

_LOGGER = logging.getLogger(__name__)

YAHOO_RSS_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US"
GOOGLE_NEWS_DE_URL = "https://news.google.com/rss/search?q={query}&hl=de&gl=DE&ceid=DE:de"
GOOGLE_NEWS_US_URL = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"

# Globale & deutsche Qualitäts-Börsenfeeds (alle 0,00 EUR, öffentlich)
MARKET_NEWS_FEEDS: list[tuple[str, str, str, int]] = [
    ("Tagesschau Wirtschaft", "Markt DE", "https://www.tagesschau.de/wirtschaft/index~rss2.xml", 3),
    (
        "Google News Börse DE",
        "Markt DE",
        GOOGLE_NEWS_DE_URL.format(query=quote_plus("(DAX OR Börse OR Ad-hoc OR Aktie OR EZB) when:2d")),
        3,
    ),
    (
        "CNBC Markets",
        "Markt US",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
        3,
    ),
    (
        "MarketWatch",
        "Markt US",
        "https://feeds.content.dowjones.io/public/rss/mw_topstories",
        2,
    ),
    (
        "CoinDesk",
        "Krypto",
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
        2,
    ),
]

# Großaktionäre, Insiderkäufe & Krypto-Whales (alle 0,00 EUR, öffentlich)
WHALE_RSS_FEEDS: list[tuple[str, str, str, int]] = [
    (
        "DE Stimmrechte/Insider",
        "Großaktionäre DE",
        GOOGLE_NEWS_DE_URL.format(
            query=quote_plus(
                '("Stimmrechtsmitteilung" OR "Großaktionär" OR "Directors\' Dealings" OR "Insiderkauf" OR "Aktienpaket") when:7d'
            )
        ),
        4,
    ),
    (
        "US 13D/13F & Insider",
        "Großaktionäre US",
        GOOGLE_NEWS_US_URL.format(
            query=quote_plus(
                '("13D" OR "13F" OR "activist investor" OR "insider buying" OR "major stake" OR "whale") stock when:5d'
            )
        ),
        3,
    ),
    (
        "Krypto-Whales & ETFs",
        "Krypto-Whales",
        GOOGLE_NEWS_US_URL.format(
            query=quote_plus(
                '("bitcoin whale" OR "crypto whale" OR "whale buys" OR "whale sells" OR "ETF inflows" OR "ETF outflows") when:3d'
            )
        ),
        4,
    ),
]

SEC_EFTS_13D_URL = "https://efts.sec.gov/LATEST/search-index?forms=SC%2013D,SC%2013D/A&from=0&size=6"
CRYPTO_FNG_URL = "https://api.alternative.me/fng/?limit=1"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"

MACRO_SYMBOLS: list[tuple[str, str, str, str]] = [
    ("dax", "^GDAXI", "DAX", ""),
    ("sp500", "^GSPC", "S&P 500", ""),
    ("vix", "^VIX", "VIX", ""),
    ("us10y", "^TNX", "US 10J", "%"),
    ("eurusd", "EURUSD=X", "EUR/USD", ""),
    ("kupfer", "HG=F", "Kupfer", "USD/lb"),
    ("gold", "GC=F", "Gold", "USD"),
    ("oel", "CL=F", "Öl WTI", "USD"),
]

EU_TICKER_SUFFIXES = (".DE", ".F", ".MI", ".PA", ".AS", ".VI", ".SW", ".L", ".MC", ".ST")

FNG_DE_LABELS = {
    "Extreme Fear": "Extreme Angst",
    "Fear": "Angst",
    "Neutral": "Neutral",
    "Greed": "Gier",
    "Extreme Greed": "Extreme Gier",
}

NEWS_HEADERS = {
    "User-Agent": "HomeAssistantInvestmentAgent/1.7 contact@example.com",
    "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.8",
}


def _clean_title(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    return cleaned[:130]


def _title_fingerprint(title: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", "", title.lower())[:48]


def _parse_rss_items(
    xml_text: str,
    max_items: int = 3,
    *,
    default_source: str = "",
    category: str = "",
) -> list[dict[str, str]]:
    """Extrahiert Titel, Datum, Quelle, Link und Kategorie aus RSS-2.0-Feeds."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in root.findall(".//item"):
        title = _clean_title(item.findtext("title") or "")
        if not title:
            continue
        fp = _title_fingerprint(title)
        if fp in seen:
            continue
        seen.add(fp)

        pub_raw = (item.findtext("pubDate") or "").strip()
        date_short = ""
        if pub_raw:
            try:
                dt = parsedate_to_datetime(pub_raw)
                date_short = dt.strftime("%d.%m.")
            except (TypeError, ValueError):
                date_short = pub_raw[:12]

        source = (item.findtext("source") or default_source or "").strip()[:36]
        link = (item.findtext("link") or "").strip()[:260]

        entry: dict[str, str] = {
            "titel": title,
            "datum": date_short,
        }
        if source:
            entry["quelle"] = source
        if category:
            entry["kategorie"] = category
        if link.startswith(("http://", "https://")):
            entry["link"] = link
        items.append(entry)
        if len(items) >= max_items:
            break
    return items


class FreeNewsFetcher:
    """Ruft kostenlos Titel-News, globale Börsen-News, Großaktionärs-/Whale-Signale & Makrodaten ab."""

    def __init__(self, session: aiohttp.ClientSession, concurrency: int = 6) -> None:
        self._session = session
        self._semaphore = asyncio.Semaphore(concurrency)
        self._cache: dict[str, tuple[float, list[dict[str, str]]]] = {}
        self._intel_cache: tuple[float, dict[str, Any]] | None = None
        self._ttl_seconds = 1800  # 30 Minuten Cache

    async def _fetch_text(self, url: str, timeout_s: float = 7.0) -> str:
        async with self._semaphore:
            try:
                async with self._session.get(
                    url,
                    headers=NEWS_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=timeout_s),
                ) as resp:
                    if resp.status != 200:
                        return ""
                    return await resp.text(errors="replace")
            except (aiohttp.ClientError, asyncio.TimeoutError):
                return ""

    async def fetch_for_instrument(
        self, name: str, symbol: str, max_items: int = 3
    ) -> list[dict[str, str]]:
        """Lädt bis zu `max_items` aktuelle Schlagzeilen (DE + EN kombiniert)."""
        cache_key = f"{symbol}|{name}".lower()
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached and (now - cached[0]) < self._ttl_seconds:
            return cached[1][:max_items]

        sym_upper = (symbol or "").upper()
        is_eu_ticker = sym_upper.endswith(EU_TICKER_SUFFIXES)

        yahoo_items: list[dict[str, str]] = []
        gnews_items: list[dict[str, str]] = []

        if symbol:
            yahoo_xml = await self._fetch_text(YAHOO_RSS_URL.format(symbol=quote_plus(symbol)))
            yahoo_items = _parse_rss_items(
                yahoo_xml,
                max_items=max_items,
                default_source="Yahoo Finance",
            )

        # Bei europäischen/deutschen Titeln IMMER zusätzlich Google News DE abrufen,
        # sonst ergänzen wenn Yahoo weniger als max_items liefert.
        need_de_news = bool(name) and (is_eu_ticker or len(yahoo_items) < max_items)
        if need_de_news:
            query = quote_plus(f'"{name}" (Aktie OR Ad-hoc OR Quartalszahlen OR stock OR earnings) when:14d')
            gnews_xml = await self._fetch_text(GOOGLE_NEWS_DE_URL.format(query=query))
            gnews_items = _parse_rss_items(
                gnews_xml,
                max_items=max_items,
                default_source="Google News DE",
            )

        merged: list[dict[str, str]] = []
        seen: set[str] = set()
        # Bei EU-Titeln DE-News priorisiert mit US-News mischen (abwechselnd)
        sources_order = (gnews_items, yahoo_items) if is_eu_ticker else (yahoo_items, gnews_items)
        for idx in range(max_items):
            for bucket in sources_order:
                if idx < len(bucket):
                    it = bucket[idx]
                    fp = _title_fingerprint(it["titel"])
                    if fp not in seen:
                        seen.add(fp)
                        merged.append(it)
                    if len(merged) >= max_items:
                        break
            if len(merged) >= max_items:
                break

        self._cache[cache_key] = (now, merged)
        return merged

    async def fetch_batch(
        self, instruments: list[tuple[str, str]], max_per_item: int = 3
    ) -> tuple[dict[str, list[dict[str, str]]], int]:
        """Ruft Schlagzeilen für eine Liste von (name, symbol) parallel ab."""
        async def _one(name: str, symbol: str) -> tuple[str, list[dict[str, str]]]:
            news = await self.fetch_for_instrument(name, symbol, max_items=max_per_item)
            return name, news

        results = await asyncio.gather(*(_one(n, s) for n, s in instruments))
        news_map: dict[str, list[dict[str, str]]] = {}
        total_headlines = 0
        for name, headlines in results:
            if headlines:
                news_map[name] = headlines
                total_headlines += len(headlines)
        return news_map, total_headlines

    async def _fetch_sec_13d(self, max_items: int = 4) -> list[dict[str, str]]:
        """Ruft aktuelle US-SEC Schedule 13D / 13D-A (>5 % Großaktionäre / Aktivisten) ab."""
        raw = await self._fetch_text(SEC_EFTS_13D_URL, timeout_s=7.0)
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []

        hits = (data.get("hits") or {}).get("hits") or []
        items: list[dict[str, str]] = []
        seen: set[str] = set()
        for hit in hits:
            src = hit.get("_source") or {}
            names = src.get("display_names") or []
            if not names:
                continue
            target = str(names[0]).split("(CIK")[0].strip()
            filer = str(names[1]).split("(CIK")[0].strip() if len(names) > 1 else ""
            form = str(src.get("form") or "SC 13D").strip()
            fdate = str(src.get("file_date") or "").strip()
            date_short = f"{fdate[8:10]}.{fdate[5:7]}." if len(fdate) >= 10 else fdate
            adsh = str(src.get("adsh") or "").strip()
            ciks = src.get("ciks") or []
            link = ""
            if adsh and ciks:
                cik_num = str(ciks[0]).lstrip("0") or str(ciks[0])
                adsh_clean = adsh.replace("-", "")
                link = f"https://www.sec.gov/Archives/edgar/data/{cik_num}/{adsh_clean}/{adsh}-index.htm"

            title = _clean_title(
                f"{form}: {target}" + (f" – Großaktionär {filer}" if filer else " (>5 % Beteiligung)")
            )
            fp = _title_fingerprint(title)
            if fp in seen:
                continue
            seen.add(fp)
            entry: dict[str, str] = {
                "titel": title,
                "datum": date_short,
                "quelle": "SEC EDGAR",
                "kategorie": "SEC 13D (>5%)",
            }
            if link:
                entry["link"] = link
            items.append(entry)
            if len(items) >= max_items:
                break
        return items

    async def _fetch_macro_symbol(
        self, key: str, symbol: str, label: str, unit: str
    ) -> tuple[str, dict[str, Any] | None]:
        raw = await self._fetch_text(YAHOO_CHART_URL.format(symbol=quote_plus(symbol)), timeout_s=6.0)
        if not raw:
            return key, None
        try:
            payload = json.loads(raw)
            res = (payload.get("chart") or {}).get("result") or []
            if not res:
                return key, None
            meta = res[0].get("meta") or {}
            closes = (((res[0].get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
            valid = [float(c) for c in closes if c is not None]
            price = meta.get("regularMarketPrice")
            if price is None and valid:
                price = valid[-1]
            if price is None:
                return key, None
            price = float(price)

            prev = None
            if len(valid) >= 2:
                prev = valid[-2]
            elif meta.get("chartPreviousClose"):
                prev = float(meta["chartPreviousClose"])

            diff_pct = round(((price - prev) / prev) * 100.0, 2) if prev and prev > 0 else None
            digits = 4 if key == "eurusd" else 2
            return key, {
                "label": label,
                "symbol": symbol,
                "wert": round(price, digits),
                "einheit": unit,
                "diff_pct": diff_pct,
            }
        except (ValueError, KeyError, TypeError, IndexError):
            return key, None

    async def _fetch_crypto_fng(self) -> dict[str, Any] | None:
        raw = await self._fetch_text(CRYPTO_FNG_URL, timeout_s=6.0)
        if not raw:
            return None
        try:
            payload = json.loads(raw)
            entry = (payload.get("data") or [{}])[0]
            val = int(entry.get("value"))
            cls_en = str(entry.get("value_classification") or "Neutral")
            return {
                "label": "Crypto F&G",
                "wert": val,
                "status": FNG_DE_LABELS.get(cls_en, cls_en),
            }
        except (ValueError, TypeError, KeyError, IndexError):
            return None

    async def fetch_market_intel(self, *, force: bool = False) -> dict[str, Any]:
        """Lädt Makro-Barometer, globale Börsen-News und Großaktionärs-/Krypto-Whale-Signale (30-Min-Cache)."""
        now = time.monotonic()
        if not force and self._intel_cache and (now - self._intel_cache[0]) < self._ttl_seconds:
            return self._intel_cache[1]

        async def _load_feed(
            source: str, category: str, url: str, limit: int
        ) -> list[dict[str, str]]:
            xml_text = await self._fetch_text(url, timeout_s=7.0)
            return _parse_rss_items(
                xml_text, max_items=limit, default_source=source, category=category
            )

        market_tasks = [_load_feed(s, c, u, lim) for s, c, u, lim in MARKET_NEWS_FEEDS]
        whale_tasks = [_load_feed(s, c, u, lim) for s, c, u, lim in WHALE_RSS_FEEDS]
        macro_tasks = [self._fetch_macro_symbol(k, sym, lbl, u) for k, sym, lbl, u in MACRO_SYMBOLS]

        market_res, whale_res, sec_13d, macro_res, crypto_fng = await asyncio.gather(
            asyncio.gather(*market_tasks),
            asyncio.gather(*whale_tasks),
            self._fetch_sec_13d(max_items=4),
            asyncio.gather(*macro_tasks),
            self._fetch_crypto_fng(),
        )

        # Globale Börsen-News zusammenführen & deduplizieren (max. 12)
        markt_news: list[dict[str, str]] = []
        seen_m: set[str] = set()
        for bucket in market_res:
            for item in bucket:
                fp = _title_fingerprint(item["titel"])
                if fp not in seen_m:
                    seen_m.add(fp)
                    markt_news.append(item)
                if len(markt_news) >= 12:
                    break
            if len(markt_news) >= 12:
                break

        # Großaktionäre, Insider & Krypto-Whales zusammenführen (max. 12, ausgewogen gemischt)
        whale_buckets: list[list[dict[str, str]]] = [sec_13d, *whale_res]
        whales: list[dict[str, str]] = []
        seen_w: set[str] = set()
        for idx in range(5):
            for bucket in whale_buckets:
                if idx < len(bucket):
                    item = bucket[idx]
                    fp = _title_fingerprint(item["titel"])
                    if fp not in seen_w:
                        seen_w.add(fp)
                        whales.append(item)
                if len(whales) >= 12:
                    break
            if len(whales) >= 12:
                break

        makro: dict[str, Any] = {}
        for key, data in macro_res:
            if data is not None:
                makro[key] = data
        if crypto_fng is not None:
            makro["crypto_fg"] = crypto_fng

        intel = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "makro": makro,
            "markt_news": markt_news,
            "grossaktionaere_whales": whales,
        }
        self._intel_cache = (now, intel)
        return intel
