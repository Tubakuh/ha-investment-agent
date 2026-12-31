"""DataUpdateCoordinator für Investment-Agent V16.38."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Callable

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    AI_SCHEDULE_MANUAL,
    DEFAULT_GEMINI_MODEL,
    DOMAIN,
)
from .gemini_agent import GeminiInvestmentReviewer
from .market_data import MarketDataFetcher
from .news_fetcher import FreeNewsFetcher
from .storage import LocalInvestmentStorage

_LOGGER = logging.getLogger(__name__)


class InvestmentAgentCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Kombiniert lokale Bestands-/Signaldaten mit Live-Marktdaten in EUR, Free-News und Gemini-KI."""

    def __init__(
        self,
        hass: HomeAssistant,
        storage: LocalInvestmentStorage,
        scan_interval_minutes: int,
        *,
        gemini_api_key: str = "",
        gemini_model: str = DEFAULT_GEMINI_MODEL,
        ai_schedule: str = AI_SCHEDULE_MANUAL,
        ai_google_search: bool = False,
        ai_free_news: bool = True,
        chat_url: str = "",
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=scan_interval_minutes),
        )
        session = async_get_clientsession(hass)
        self.storage = storage
        self.fetcher = MarketDataFetcher(session)
        self._fetcher = self.fetcher
        self._news_fetcher = FreeNewsFetcher(session)
        self._reviewer = GeminiInvestmentReviewer(session)
        self._ai_lock = asyncio.Lock()
        self._gemini_api_key = (gemini_api_key or "").strip()
        self._gemini_model = (gemini_model or DEFAULT_GEMINI_MODEL).strip()
        self._ai_schedule = ai_schedule or AI_SCHEDULE_MANUAL
        self._ai_google_search = bool(ai_google_search)
        self._ai_free_news = bool(ai_free_news)
        self.chat_url = (chat_url or "").strip()
        self.ai_status: dict[str, Any] = {
            "state": "Bereit" if self._gemini_api_key else "API-Key fehlt",
            "running": False,
            "api_key_configured": bool(self._gemini_api_key),
            "model": self._gemini_model,
            "schedule": self._ai_schedule,
            "google_search": self._ai_google_search,
            "free_news_enabled": self._ai_free_news,
            "chat_url": self.chat_url,
            "last_run": None,
            "last_mode": None,
            "summary": None,
            "sources_count": 0,
            "news_count": 0,
            "last_error": None,
        }
        self._dynamic_entity_callbacks: list[Callable[[dict[str, Any]], None]] = []
        self._last_quotes: dict[str, dict[str, Any]] = {}

    async def async_run_ai_review(self, mode: str = "slim") -> dict[str, Any]:
        """Führt einen V16.37/V16.38-Prüflauf inkl. kostenloser Live-News über Gemini aus."""
        if not self._gemini_api_key:
            self.ai_status.update(
                {
                    "state": "API-Key fehlt",
                    "running": False,
                    "last_error": "Bitte Gemini API-Key unter Einstellungen -> Geräte & Dienste -> Investment-Agent -> Zahnrad eintragen.",
                }
            )
            self.async_update_listeners()
            return self.ai_status

        if self._ai_lock.locked():
            return self.ai_status

        async with self._ai_lock:
            self.ai_status.update(
                {
                    "state": "Lädt Live-News & prüft mit Gemini …" if self._ai_free_news else "Prüft mit Gemini …",
                    "running": True,
                    "last_mode": mode,
                    "last_error": None,
                }
            )
            self.async_update_listeners()
            try:
                if not self.data:
                    await self.async_refresh()

                coord_data = self.data or {}
                news_map: dict[str, list[dict[str, str]]] = {}
                news_count = 0
                if self._ai_free_news:
                    # Kostenlose Live-News für alle aktiven Positionen & Watchlist-Kandidaten
                    instruments: list[tuple[str, str]] = [
                        (p["name"], p.get("symbol") or "")
                        for p in (coord_data.get("positions") or {}).values()
                        if p.get("aktiv")
                    ] + [
                        (w["name"], w.get("symbol") or "")
                        for w in (coord_data.get("watchlist_slots") or [])
                        if w.get("aktiv")
                    ]
                    news_map, news_count = await self._news_fetcher.fetch_batch(
                        instruments, max_per_item=2
                    )

                self.ai_status.update(
                    {
                        "state": f"Gemini prüft ({news_count} Live-News) …" if news_count else "Prüft mit Gemini …",
                        "news_count": news_count,
                    }
                )
                self.async_update_listeners()

                result, sources_count = await self._reviewer.run_review(
                    api_key=self._gemini_api_key,
                    model=self._gemini_model,
                    use_google_search=self._ai_google_search,
                    coord_data=coord_data,
                    mode=mode,
                    news_map=news_map,
                )
                await self.hass.async_add_executor_job(self.storage.update_signals, result)
                self.ai_status.update(
                    {
                        "state": "OK",
                        "running": False,
                        "last_run": datetime.now(timezone.utc).isoformat(),
                        "last_mode": mode,
                        "summary": result.get("run_summary"),
                        "sources_count": sources_count,
                        "news_count": news_count,
                        "last_error": None,
                    }
                )
                await self.async_request_refresh()
            except asyncio.TimeoutError:
                _LOGGER.warning("Gemini-Prüflauf Zeitüberschreitung (>180s)")
                self.ai_status.update(
                    {
                        "state": "Fehler",
                        "running": False,
                        "last_run": datetime.now(timezone.utc).isoformat(),
                        "last_error": "Zeitüberschreitung (>180s). Tipp: Modell gemini-3.8-flash testen.",
                    }
                )
                self.async_update_listeners()
            except Exception as err:  # noqa: BLE001
                err_msg = str(err).strip() or f"{type(err).__name__}"
                _LOGGER.warning("Gemini-Prüflauf fehlgeschlagen: %s", err_msg)
                self.ai_status.update(
                    {
                        "state": "Fehler",
                        "running": False,
                        "last_run": datetime.now(timezone.utc).isoformat(),
                        "last_error": err_msg[:240],
                    }
                )
                self.async_update_listeners()
            return self.ai_status

    def register_entity_sync_callback(
        self, callback: Callable[[dict[str, Any]], None]
    ) -> None:
        """Registriert Callback für dynamisch neu hinzukommende Positionen/Watchlist-Titel."""
        self._dynamic_entity_callbacks.append(callback)

    async def _async_update_data(self) -> dict[str, Any]:
        """Lädt lokale JSONs und aktualisiert alle aktiven Symbole in EUR."""
        portfolio_raw = await self.hass.async_add_executor_job(self.storage.load_portfolio)
        watchlist_raw = await self.hass.async_add_executor_job(self.storage.load_watchlist)
        signals_raw = await self.hass.async_add_executor_job(self.storage.load_signals)

        all_positions: list[dict[str, Any]] = portfolio_raw.get("positionen", [])
        active_positions = [
            p for p in all_positions if p.get("aktiv", True) and float(p.get("menge") or 0) > 0
        ]
        all_slots: list[dict[str, Any]] = watchlist_raw.get("slots", [])
        active_slots = [s for s in all_slots if s.get("aktiv") and s.get("symbol")]

        symbols_to_fetch = [
            p["symbol"] for p in active_positions if p.get("symbol")
        ] + [s["symbol"] for s in active_slots if s.get("symbol")]

        quotes: dict[str, dict[str, Any]] = {}
        fx_rates: dict[str, float] = {}
        if symbols_to_fetch:
            try:
                quotes, fx_rates = await self._fetcher.fetch_quotes(symbols_to_fetch)
                self._last_quotes.update(quotes)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Marktdatenabruf teilweise fehlgeschlagen: %s", err)

        enriched_positions: dict[str, dict[str, Any]] = {}
        total_eur = 0.0
        ing_eur = 0.0
        bison_eur = 0.0
        live_hits = 0
        missing_quotes: list[str] = []

        # 1. Alle Positionen (auch verkaufte mit aktiv=False, damit Sensoren sauber deaktivieren)
        for pos in all_positions:
            slug = pos["slug"]
            menge = float(pos.get("menge") or 0.0)
            aktiv = bool(pos.get("aktiv", True)) and menge > 0
            symbol = (pos.get("symbol") or "").strip()

            quote = quotes.get(symbol) or self._last_quotes.get(symbol)
            is_live = bool(quotes.get(symbol))

            if aktiv and is_live:
                live_hits += 1
            elif aktiv and symbol:
                missing_quotes.append(f"{pos['name']} ({symbol})")

            fallback_kurs = pos.get("kurs_eur_snapshot")
            if quote and quote.get("kurs_eur"):
                kurs_eur = float(quote["kurs_eur"])
                kurs_original = quote.get("kurs_original")
                waehrung = quote.get("waehrung", "EUR")
                tages_pct = quote.get("tagesaenderung_prozent")
                quelle = quote.get("quelle", "Yahoo Finance")
                kurszeit = quote.get("kurszeit")
                sparkline = quote.get("sparkline_30d", [])
                spark_start = quote.get("sparkline_30d_start")
                spark_end = quote.get("sparkline_30d_end")
            elif fallback_kurs is not None:
                kurs_eur = float(fallback_kurs)
                kurs_original = kurs_eur
                waehrung = "EUR"
                tages_pct = None
                quelle = "Lokaler Snapshot (Fallback)"
                kurszeit = pos.get("wert_stand")
                sparkline = []
                spark_start = None
                spark_end = None
            else:
                kurs_eur = 0.0
                kurs_original = None
                waehrung = "EUR"
                tages_pct = None
                quelle = "Keine Kursquelle"
                kurszeit = None
                sparkline = []
                spark_start = None
                spark_end = None

            wert_eur = round(menge * kurs_eur, 2) if aktiv else 0.0

            einstand = pos.get("einstand_eur")
            gewinn_eur = None
            rendite_pct = pos.get("rendite_prozent_anzeige")
            if aktiv and isinstance(einstand, (int, float)) and einstand > 0 and wert_eur > 0:
                gewinn_eur = round(wert_eur - float(einstand), 2)
                rendite_pct = round(((wert_eur - float(einstand)) / float(einstand)) * 100.0, 2)

            if aktiv:
                total_eur += wert_eur
                if pos.get("plattform") == "BISON":
                    bison_eur += wert_eur
                else:
                    ing_eur += wert_eur

            enriched_positions[slug] = {
                "slug": slug,
                "name": pos["name"],
                "symbol": symbol,
                "isin": pos.get("isin", "ISIN nicht bestätigt"),
                "isin_status": pos.get("isin_status", ""),
                "plattform": pos.get("plattform", "ING"),
                "anlageklasse": pos.get("anlageklasse", "Aktie"),
                "menge": menge,
                "aktiv": aktiv,
                "kurs_eur": round(kurs_eur, 4),
                "kurs_original": kurs_original,
                "waehrung": waehrung,
                "wert_eur": wert_eur,
                "einstand_eur": einstand,
                "gewinn_verlust_eur": gewinn_eur,
                "rendite_prozent": rendite_pct,
                "tagesaenderung_prozent": tages_pct,
                "depot_anteil_prozent": 0.0,  # wird unten berechnet
                "kategorie": pos.get("kategorie", "HALTEN"),
                "prioritaet": int(pos.get("prioritaet", 50)),
                "wichtigkeit_prozent": pos.get("wichtigkeit_prozent"),
                "aktion_label": pos.get("aktion_label", "Halten"),
                "restwertregel": bool(pos.get("restwertregel", False)),
                "koenigs_score": pos.get("koenigs_score"),
                "begruendung": pos.get("begruendung", ""),
                "quelle": quelle,
                "kurszeit": kurszeit,
                "live": is_live,
                "sparkline_30d": sparkline,
                "sparkline_30d_start": spark_start,
                "sparkline_30d_end": spark_end,
            }

        total_eur = round(total_eur, 2)
        ing_eur = round(ing_eur, 2)
        bison_eur = round(bison_eur, 2)

        for item in enriched_positions.values():
            if item["aktiv"] and total_eur > 0:
                item["depot_anteil_prozent"] = round((item["wert_eur"] / total_eur) * 100.0, 2)

        # 2. 10 rotierende Watchlist-Slots anreichern
        enriched_slots: list[dict[str, Any]] = []
        watchlist_by_slug: dict[str, dict[str, Any]] = {}
        for slot in all_slots:
            aktiv = bool(slot.get("aktiv")) and bool(slot.get("symbol"))
            symbol = (slot.get("symbol") or "").strip()
            slug = slot.get("slug") or ""
            quote = quotes.get(symbol) or self._last_quotes.get(symbol) if aktiv else None
            entry = {
                "slot": int(slot.get("slot", 0)),
                "aktiv": aktiv,
                "slug": slug,
                "name": slot.get("name", ""),
                "symbol": symbol,
                "isin": slot.get("isin", "ISIN nicht bestätigt"),
                "kategorie": slot.get("kategorie", "FREI" if not aktiv else "BEOBACHTEN"),
                "wichtigkeit_prozent": slot.get("wichtigkeit_prozent"),
                "begruendung": slot.get("begruendung", ""),
                "bedingung": slot.get("bedingung", ""),
                "kurs_eur": round(float(quote["kurs_eur"]), 4) if quote and quote.get("kurs_eur") else slot.get("kurs_eur_referenz"),
                "kurs_original": quote.get("kurs_original") if quote else None,
                "waehrung": quote.get("waehrung", "EUR") if quote else "EUR",
                "tagesaenderung_prozent": quote.get("tagesaenderung_prozent") if quote else None,
                "quelle": quote.get("quelle", "Referenz") if quote else "Slot frei",
                "kurszeit": quote.get("kurszeit") if quote else None,
                "live": bool(quotes.get(symbol)) if aktiv else False,
                "sparkline_30d": quote.get("sparkline_30d", []) if quote else [],
                "sparkline_30d_start": quote.get("sparkline_30d_start") if quote else None,
                "sparkline_30d_end": quote.get("sparkline_30d_end") if quote else None,
            }
            enriched_slots.append(entry)
            if aktiv and slug:
                watchlist_by_slug[slug] = entry

        # 3. Handlungsbedarf V16.38 + Wichtigkeits-Score (%) berechnen
        def _calc_sell_review_importance(p: dict[str, Any]) -> int:
            if isinstance(p.get("wichtigkeit_prozent"), (int, float)):
                return max(1, min(100, int(round(p["wichtigkeit_prozent"]))))
            anteil = float(p.get("depot_anteil_prozent") or 0.0)
            restwert = bool(p.get("restwertregel"))
            day = abs(float(p.get("tagesaenderung_prozent") or 0.0))
            if not restwert:
                # Substanzielle Position / Klumpenrisiko
                base = 64 + min(18, int(anteil * 1.6)) + (4 if day >= 5 else 0)
                return min(88, base)
            # Restwert-Mikrocap (geringeres absolutes Portfoliorisiko nach V16.37 Restwertregel)
            return min(62, max(38, 44 + int(anteil * 8) + (5 if day >= 10 else 0)))

        def _calc_buy_review_importance(s: dict[str, Any], idx: int) -> int:
            if isinstance(s.get("wichtigkeit_prozent"), (int, float)):
                return max(1, min(100, int(round(s["wichtigkeit_prozent"]))))
            return max(52, 74 - idx * 6)

        verkaufen = signals_raw.get("verkaufen") or []
        kaufen = signals_raw.get("kaufen") or []
        verkauf_pruefen = sorted(
            [
                {
                    "name": p["name"],
                    "isin": p["isin"],
                    "wert_eur": p["wert_eur"],
                    "depot_anteil_prozent": p["depot_anteil_prozent"],
                    "aktion_label": p["aktion_label"],
                    "restwertregel": p["restwertregel"],
                    "wichtigkeit_prozent": _calc_sell_review_importance(p),
                    "begruendung": p["begruendung"],
                }
                for p in enriched_positions.values()
                if p["aktiv"] and p["kategorie"] == "VERKAUF_PRUEFEN"
            ],
            key=lambda x: (-x["wichtigkeit_prozent"], -x["wert_eur"]),
        )
        kauf_pruefen_raw = [
            s for s in enriched_slots if s["aktiv"] and s["kategorie"] == "KAUF_PRUEFEN"
        ]
        kauf_pruefen = sorted(
            [
                {
                    "name": s["name"],
                    "isin": s["isin"],
                    "symbol": s["symbol"],
                    "kurs_eur": s["kurs_eur"],
                    "wichtigkeit_prozent": _calc_buy_review_importance(s, idx),
                    "begruendung": s["begruendung"],
                    "bedingung": s["bedingung"],
                }
                for idx, s in enumerate(kauf_pruefen_raw)
            ],
            key=lambda x: -x["wichtigkeit_prozent"],
        )
        warnungen = sorted(
            [
                {
                    "name": p["name"],
                    "isin": p["isin"],
                    "wert_eur": p["wert_eur"],
                    "aktion_label": p["aktion_label"],
                    "wichtigkeit_prozent": int(
                        p.get("wichtigkeit_prozent")
                        or (56 if p["kategorie"] == "RISIKO_HALTEN" else (38 if p["wert_eur"] >= 50 else 28))
                    ),
                    "begruendung": p["begruendung"],
                }
                for p in enriched_positions.values()
                if p["aktiv"] and p["kategorie"] in ("RISIKO_HALTEN", "RESTWERT_HALTEN")
            ],
            key=lambda x: -x["wichtigkeit_prozent"],
        )
        halten_count = sum(
            1 for p in enriched_positions.values() if p["aktiv"] and p["kategorie"] == "HALTEN"
        )

        if len(verkaufen) > 0 or len(kaufen) > 0:
            status_kurz = f"AKTION: {len(verkaufen)} Verkaufen / {len(kaufen)} Kaufen"
        elif len(verkauf_pruefen) > 0 or len(kauf_pruefen) > 0:
            status_kurz = f"Prüfbedarf: {len(verkauf_pruefen)} Verkauf / {len(kauf_pruefen)} Kauf prüfen"
        else:
            status_kurz = "Unauffällig (Halten)"

        result = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "agent_version": signals_raw.get("agent_version", "V16.38"),
            "run_id": signals_raw.get("run_id", "LOCAL-HA"),
            "notify_required": bool(signals_raw.get("notify_required", False)),
            "status_kurz": status_kurz,
            "fx_rates": fx_rates,
            "live_hits": live_hits,
            "active_position_count": len(active_positions),
            "active_watchlist_count": len(active_slots),
            "missing_quotes": missing_quotes,
            "depot": {
                "gesamt_eur": total_eur,
                "ing_eur": ing_eur,
                "bison_eur": bison_eur,
                "halten_anzahl": halten_count,
            },
            "counts": {
                "verkaufen": len(verkaufen),
                "kaufen": len(kaufen),
                "verkauf_pruefen": len(verkauf_pruefen),
                "kauf_pruefen": len(kauf_pruefen),
                "warnungen": len(warnungen),
                "halten": halten_count,
            },
            "handlungsbedarf": {
                "verkaufen": verkaufen,
                "kaufen": kaufen,
                "verkauf_pruefen": verkauf_pruefen,
                "kauf_pruefen": kauf_pruefen,
                "warnungen": warnungen,
            },
            "schlussuebersicht": signals_raw.get(
                "schlussuebersicht",
                {
                    "verkaufen_text": "Keine freigegebene Verkaufsorder.",
                    "kaufen_text": "Keine freigegebene Kauforder.",
                },
            ),
            "reconciliation": signals_raw.get("reconciliation", {}),
            "positions": enriched_positions,
            "watchlist_slots": enriched_slots,
            "watchlist_by_slug": watchlist_by_slug,
        }

        for cb in self._dynamic_entity_callbacks:
            cb(result)

        return result
