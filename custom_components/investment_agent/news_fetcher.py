"""Kostenloser Live-News-Abruf über öffentliche RSS-Feeds (Yahoo Finance + Google News).

Kein API-Key, kein Billing, 0,00 EUR Kosten.
Liefert pro Titel die 2–3 aktuellsten Schlagzeilen mit Datum für die Gemini-V16.38-Prüfung.
"""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import logging
import time
from typing import Any
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

import aiohttp

_LOGGER = logging.getLogger(__name__)

YAHOO_RSS_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US"
GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search?q={query}&hl=de&gl=DE&ceid=DE:de"

NEWS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HomeAssistant-InvestmentAgent/1.4",
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}


def _parse_rss_items(xml_text: str, max_items: int = 3) -> list[dict[str, str]]:
    """Extrahiert Titel, Datum und Quelle aus einem RSS-2.0-Feed."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    items: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        pub_raw = (item.findtext("pubDate") or "").strip()
        date_short = ""
        if pub_raw:
            try:
                dt = parsedate_to_datetime(pub_raw)
                date_short = dt.strftime("%d.%m.")
            except (TypeError, ValueError):
                date_short = pub_raw[:16]
        source = (item.findtext("source") or "").strip()
        entry = {
            "titel": title[:130],
            "datum": date_short,
        }
        if source:
            entry["quelle"] = source[:40]
        items.append(entry)
        if len(items) >= max_items:
            break
    return items


class FreeNewsFetcher:
    """Ruft kostenlos aktuelle Finanz-Schlagzeilen mit 30-Minuten-Cache ab."""

    def __init__(self, session: aiohttp.ClientSession, concurrency: int = 6) -> None:
        self._session = session
        self._semaphore = asyncio.Semaphore(concurrency)
        self._cache: dict[str, tuple[float, list[dict[str, str]]]] = {}
        self._ttl_seconds = 1800  # 30 Minuten Cache

    async def _fetch_rss(self, url: str) -> str:
        async with self._semaphore:
            try:
                async with self._session.get(
                    url,
                    headers=NEWS_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=7),
                ) as resp:
                    if resp.status != 200:
                        return ""
                    return await resp.text(errors="replace")
            except (aiohttp.ClientError, asyncio.TimeoutError):
                return ""

    async def fetch_for_instrument(
        self, name: str, symbol: str, max_items: int = 2
    ) -> list[dict[str, str]]:
        """Lädt bis zu `max_items` aktuelle Schlagzeilen (erst Yahoo RSS, dann Google News RSS)."""
        cache_key = f"{symbol}|{name}".lower()
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached and (now - cached[0]) < self._ttl_seconds:
            return cached[1][:max_items]

        items: list[dict[str, str]] = []
        if symbol:
            yahoo_xml = await self._fetch_rss(YAHOO_RSS_URL.format(symbol=quote_plus(symbol)))
            items = _parse_rss_items(yahoo_xml, max_items=max_items)

        if not items and name:
            query = quote_plus(f'"{name}" (Aktie OR stock OR earnings OR finance)')
            gnews_xml = await self._fetch_rss(GOOGLE_NEWS_RSS_URL.format(query=query))
            items = _parse_rss_items(gnews_xml, max_items=max_items)

        self._cache[cache_key] = (now, items)
        return items

    async def fetch_batch(
        self, instruments: list[tuple[str, str]], max_per_item: int = 2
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
