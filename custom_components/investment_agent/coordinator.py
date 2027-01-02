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
    AGENT_VERSION,
    AI_SCHEDULE_MANUAL,
    DEFAULT_GEMINI_MODEL,
    DOMAIN,
)
from .gemini_agent import GeminiInvestmentReviewer
from .market_data import MarketDataFetcher
from .news_fetcher import FreeNewsFetcher
from .risk_engine import compute_portfolio_limits, estimate_net_sell_eur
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
        self._last_market_intel: dict[str, Any] = {}

    async def async_run_ai_review(self, mode: str = "slim") -> dict[str, Any]:
        """Führt einen V16.40-Prüflauf inkl. kostenloser Live-News, Großaktionärs-/Whale- & Makrodaten aus."""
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
                    "state": "Lädt Live-News, Whales & Makro …" if self._ai_free_news else "Prüft mit Gemini …",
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
                market_intel: dict[str, Any] = dict(self._last_market_intel)
                news_count = 0
                if self._ai_free_news:
                    # Kostenlose Live-News (DE+EN) für alle aktiven Positionen & Watchlist-Kandidaten
                    # plus globale Börsen-News, Großaktionäre/Krypto-Whales & Makro-Barometer
                    instruments: list[tuple[str, str]] = [
                        (p["name"], p.get("symbol") or "")
                        for p in (coord_data.get("positions") or {}).values()
                        if p.get("aktiv")
                    ] + [
                        (w["name"], w.get("symbol") or "")
                        for w in (coord_data.get("watchlist_slots") or [])
                        if w.get("aktiv")
                    ]
                    (news_map, title_news_count), fetched_intel = await asyncio.gather(
                        self._news_fetcher.fetch_batch(instruments, max_per_item=3),
                        self._news_fetcher.fetch_market_intel(force=False),
                    )
                    if fetched_intel:
                        market_intel = fetched_intel
                        self._last_market_intel = fetched_intel
                    news_count = (
                        title_news_count
                        + len(market_intel.get("geopolitik_eilmeldungen") or [])
                        + len(market_intel.get("markt_news") or [])
                        + len(market_intel.get("grossaktionaere_whales") or [])
                    )

                self.ai_status.update(
                    {
                        "state": f"Gemini prüft ({news_count} News/Whales) …" if news_count else "Prüft mit Gemini …",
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
                    market_intel=market_intel,
                )
                rot_added, rot_removed = await self._async_apply_watchlist_rotations(
                    result.get("watchlist_rotations") or {},
                    coord_data,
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
                        "watchlist_added": rot_added,
                        "watchlist_removed": rot_removed,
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

    async def _async_apply_watchlist_rotations(
        self,
        rotations: dict[str, Any],
        coord_data: dict[str, Any],
    ) -> tuple[list[str], list[str]]:
        """Wendet KI-Watchlist-Rotationen sicher an (Entfernen schwacher Titel + Live-Verifikation neuer Ticker)."""
        if not isinstance(rotations, dict):
            return [], []

        to_remove = rotations.get("entfernen") or []
        to_add = rotations.get("hinzufuegen") or []
        if not to_remove and not to_add:
            return [], []

        added_names: list[str] = []
        removed_names: list[str] = []

        wl_raw = await self.hass.async_add_executor_job(self.storage.load_watchlist)
        slots: list[dict[str, Any]] = list(wl_raw.get("slots") or [])
        while len(slots) < 10:
            slots.append({"slot": len(slots) + 1, "aktiv": False, "name": "", "symbol": ""})

        # Aktive Depot-Namen/-Symbole sammeln (keine Duplikate zur Watchlist hinzufügen)
        active_pos_names = {
            str(p.get("name") or "").strip().lower()
            for p in (coord_data.get("positions") or {}).values()
            if p.get("aktiv")
        }
        active_pos_syms = {
            str(p.get("symbol") or "").strip().upper()
            for p in (coord_data.get("positions") or {}).values()
            if p.get("aktiv") and p.get("symbol")
        }

        # 1. Schwache / überholte Watchlist-Kandidaten automatisch entfernen (max. 2 pro Lauf)
        for rem in to_remove[:2]:
            rem_name = str(rem.get("name") or "").strip().lower()
            if not rem_name:
                continue
            for s in slots:
                if not s.get("aktiv"):
                    continue
                s_name = str(s.get("name") or "").strip().lower()
                s_slug = str(s.get("slug") or "").strip().lower()
                if rem_name in (s_name, s_slug):
                    # Aktive Sofort-Kaufsignale schützen
                    if str(s.get("kategorie") or "").upper() == "KAUFEN":
                        continue
                    slot_num = int(s["slot"])
                    orig_name = str(s.get("name") or "")
                    await self.hass.async_add_executor_job(
                        lambda sn=slot_num: self.storage.set_watchlist_slot(
                            slot=sn, name="", symbol=""
                        )
                    )
                    s["aktiv"] = False
                    s["name"] = ""
                    s["symbol"] = ""
                    removed_names.append(orig_name)
                    _LOGGER.info("Watchlist Auto-Entfernt: %s (Slot %s) – %s", orig_name, slot_num, rem.get("grund"))
                    break

        # 2. Neue Chancen-Kandidaten live auf Yahoo Finance verifizieren und in freie Slots eintragen (max. 3)
        existing_wl_names = {str(s.get("name") or "").strip().lower() for s in slots if s.get("aktiv")}
        existing_wl_syms = {str(s.get("symbol") or "").strip().upper() for s in slots if s.get("aktiv")}

        candidates: list[dict[str, Any]] = []
        for add in to_add[:3]:
            cname = str(add.get("name") or "").strip()
            csym = str(add.get("symbol") or "").strip().upper()
            if not cname or not csym:
                continue
            if cname.lower() in existing_wl_names or csym in existing_wl_syms:
                continue
            if cname.lower() in active_pos_names or csym in active_pos_syms:
                continue
            candidates.append(add)

        free_slot_nums = [int(s["slot"]) for s in slots if not s.get("aktiv")]
        if candidates and free_slot_nums:
            cand_syms = [str(c["symbol"]).strip().upper() for c in candidates]
            try:
                live_quotes, _ = await self._fetcher.fetch_quotes(cand_syms)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Live-Verifikation neuer Watchlist-Ticker fehlgeschlagen: %s", err)
                live_quotes = {}

            for cand in candidates:
                if not free_slot_nums:
                    break
                csym = str(cand["symbol"]).strip().upper()
                q = live_quotes.get(csym)
                if not q or not q.get("kurs_eur") or float(q["kurs_eur"]) <= 0:
                    _LOGGER.info("Watchlist Auto-Hinzufügen übersprungen (Ticker %s nicht live verifiziert)", csym)
                    continue
                self._last_quotes[csym] = q
                slot_num = free_slot_nums.pop(0)
                cname = str(cand["name"]).strip()
                cisin = str(cand.get("isin") or "").strip() or "ISIN nicht bestätigt"
                ccat = str(cand.get("kategorie") or "BEOBACHTEN").upper().strip()
                cbegr = str(cand.get("begruendung") or "").strip()
                cbed = str(cand.get("bedingung") or "").strip()
                await self.hass.async_add_executor_job(
                    lambda sn=slot_num, nm=cname, sy=csym, isin=cisin, cat=ccat, bg=cbegr, bd=cbed: self.storage.set_watchlist_slot(
                        slot=sn,
                        name=nm,
                        symbol=sy,
                        isin=isin,
                        kategorie=cat,
                        begruendung=bg,
                        bedingung=bd,
                    )
                )
                added_names.append(f"{cname} ({csym})")
                existing_wl_names.add(cname.lower())
                existing_wl_syms.add(csym)
                _LOGGER.info("Watchlist Auto-Hinzugefügt: %s (%s) in Slot %s", cname, csym, slot_num)

        return added_names, removed_names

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

        market_intel: dict[str, Any] = dict(self._last_market_intel)
        if self._ai_free_news:
            try:
                fetched_intel = await self._news_fetcher.fetch_market_intel(force=False)
                if fetched_intel:
                    market_intel = fetched_intel
                    self._last_market_intel = fetched_intel
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Makro-/News-/Whale-Abruf teilweise fehlgeschlagen: %s", err)

        enriched_positions: dict[str, dict[str, Any]] = {}
        total_eur = 0.0
        ing_eur = 0.0
        bison_eur = 0.0
        live_hits = 0
        open_markets_count = 0
        missing_quotes: list[str] = []

        # Offene Gewinn-/Verlust-Summen (nur Positionen mit bekanntem Einstand > 0)
        einstand_gesamt = 0.0
        wert_mit_einstand_gesamt = 0.0
        einstand_bekannt_anzahl = 0
        ing_einstand = 0.0
        ing_wert_mit_einstand = 0.0
        bison_einstand = 0.0
        bison_wert_mit_einstand = 0.0

        # Zeitraum-Performance Gesamtdepot (Heute 1T · Woche 1W · Monat 1M)
        heute_gv_acc = 0.0
        heute_basis_acc = 0.0
        woche_gv_acc = 0.0
        woche_basis_acc = 0.0
        monat_gv_acc = 0.0
        monat_basis_acc = 0.0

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
                monats_pct = quote.get("monatsaenderung_prozent")
                quelle = quote.get("quelle", "Yahoo Finance")
                exchange = quote.get("exchange") or quote.get("boerse") or ""
                boerse_offen = bool(quote.get("boerse_offen", False))
                markt_status = quote.get("markt_status") or ("Börse offen" if boerse_offen else "Schlusskurs")
                kurszeit = quote.get("kurszeit")
                sparkline = quote.get("sparkline_30d", [])
                spark_start = quote.get("sparkline_30d_start")
                spark_end = quote.get("sparkline_30d_end")
            elif fallback_kurs is not None:
                kurs_eur = float(fallback_kurs)
                kurs_original = kurs_eur
                waehrung = "EUR"
                tages_pct = None
                monats_pct = None
                quelle = "Lokaler Snapshot (Fallback)"
                exchange = ""
                boerse_offen = False
                markt_status = "Snapshot"
                kurszeit = pos.get("wert_stand")
                sparkline = []
                spark_start = None
                spark_end = None
            else:
                kurs_eur = 0.0
                kurs_original = None
                waehrung = "EUR"
                tages_pct = None
                monats_pct = None
                quelle = "Keine Kursquelle"
                exchange = ""
                boerse_offen = False
                markt_status = "Unbekannt"
                kurszeit = None
                sparkline = []
                spark_start = None
                spark_end = None

            if aktiv and boerse_offen:
                open_markets_count += 1

            wert_eur = round(menge * kurs_eur, 2) if aktiv else 0.0
            plattform = pos.get("plattform", "ING")
            verkauf_gebuehr_eur, netto_verkauf_eur = (
                estimate_net_sell_eur(wert_eur, plattform, symbol) if aktiv else (0.0, 0.0)
            )

            einstand = pos.get("einstand_eur")
            gewinn_eur = None
            rendite_pct = pos.get("rendite_prozent_anzeige")
            if aktiv and isinstance(einstand, (int, float)) and einstand > 0 and wert_eur > 0:
                einstand_f = float(einstand)
                gewinn_eur = round(wert_eur - einstand_f, 2)
                rendite_pct = round(((wert_eur - einstand_f) / einstand_f) * 100.0, 2)
                einstand_gesamt += einstand_f
                wert_mit_einstand_gesamt += wert_eur
                einstand_bekannt_anzahl += 1
                if plattform == "BISON":
                    bison_einstand += einstand_f
                    bison_wert_mit_einstand += wert_eur
                else:
                    ing_einstand += einstand_f
                    ing_wert_mit_einstand += wert_eur

            if aktiv:
                total_eur += wert_eur
                if plattform == "BISON":
                    bison_eur += wert_eur
                else:
                    ing_eur += wert_eur

                # Heute (1T) aus tagesaenderung_prozent
                if tages_pct is not None and (1.0 + float(tages_pct) / 100.0) > 0.05:
                    prev_1d = wert_eur / (1.0 + float(tages_pct) / 100.0)
                    heute_gv_acc += wert_eur - prev_1d
                    heute_basis_acc += prev_1d

                # Woche (1W) aus 30T-Sparkline (~5 Handelstage Aktien, ~7 Tage Krypto)
                if sparkline and len(sparkline) >= 3 and sparkline[-1] and float(sparkline[-1]) > 0:
                    step_back = 7 if pos.get("anlageklasse") == "Krypto" else 5
                    ref_idx = max(0, len(sparkline) - 1 - step_back)
                    ref_px = float(sparkline[ref_idx] or 0.0)
                    cur_px = float(sparkline[-1])
                    if ref_px > 0:
                        prev_1w = wert_eur * (ref_px / cur_px)
                        woche_gv_acc += wert_eur - prev_1w
                        woche_basis_acc += prev_1w

                # Monat (1M) aus monatsaenderung_prozent (oder Fallback Sparkline[0])
                if monats_pct is not None and (1.0 + float(monats_pct) / 100.0) > 0.05:
                    prev_1m = wert_eur / (1.0 + float(monats_pct) / 100.0)
                    monat_gv_acc += wert_eur - prev_1m
                    monat_basis_acc += prev_1m
                elif sparkline and len(sparkline) >= 2 and sparkline[0] and sparkline[-1] and float(sparkline[0]) > 0 and float(sparkline[-1]) > 0:
                    prev_1m = wert_eur * (float(sparkline[0]) / float(sparkline[-1]))
                    monat_gv_acc += wert_eur - prev_1m
                    monat_basis_acc += prev_1m

            enriched_positions[slug] = {
                "slug": slug,
                "name": pos["name"],
                "symbol": symbol,
                "isin": pos.get("isin", "ISIN nicht bestätigt"),
                "isin_status": pos.get("isin_status", ""),
                "plattform": plattform,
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
                "monatsaenderung_prozent": monats_pct,
                "verkauf_gebuehr_eur": verkauf_gebuehr_eur,
                "netto_verkauf_eur": netto_verkauf_eur,
                "exchange": exchange,
                "boerse_offen": boerse_offen,
                "markt_status": markt_status,
                "depot_anteil_prozent": 0.0,  # wird unten berechnet
                "kategorie": pos.get("kategorie", "HALTEN"),
                "handlung": pos.get("handlung"),
                "prioritaet": int(pos.get("prioritaet", 50)),
                "wichtigkeit_prozent": pos.get("wichtigkeit_prozent"),
                "aktion_label": pos.get("aktion_label", "Halten"),
                "restwertregel": bool(pos.get("restwertregel", False)),
                "koenigs_score": pos.get("koenigs_score"),
                "kernscore_80": pos.get("kernscore_80"),
                "kernscore_100": pos.get("kernscore_100"),
                "datenabdeckung_prozent": pos.get("datenabdeckung_prozent"),
                "smart_money_hinweis": pos.get("smart_money_hinweis"),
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

        heute_gv_eur = round(heute_gv_acc, 2) if heute_basis_acc > 0 else None
        heute_rendite_pct = round((heute_gv_acc / heute_basis_acc) * 100.0, 2) if heute_basis_acc > 0 else None
        woche_gv_eur = round(woche_gv_acc, 2) if woche_basis_acc > 0 else None
        woche_rendite_pct = round((woche_gv_acc / woche_basis_acc) * 100.0, 2) if woche_basis_acc > 0 else None
        monat_gv_eur = round(monat_gv_acc, 2) if monat_basis_acc > 0 else None
        monat_rendite_pct = round((monat_gv_acc / monat_basis_acc) * 100.0, 2) if monat_basis_acc > 0 else None

        offen_gv_eur = round(wert_mit_einstand_gesamt - einstand_gesamt, 2) if einstand_gesamt > 0 else None
        offen_rendite_pct = round(((wert_mit_einstand_gesamt - einstand_gesamt) / einstand_gesamt) * 100.0, 2) if einstand_gesamt > 0 else None
        ing_offen_gv_eur = round(ing_wert_mit_einstand - ing_einstand, 2) if ing_einstand > 0 else None
        ing_offen_rendite_pct = round(((ing_wert_mit_einstand - ing_einstand) / ing_einstand) * 100.0, 2) if ing_einstand > 0 else None
        bison_offen_gv_eur = round(bison_wert_mit_einstand - bison_einstand, 2) if bison_einstand > 0 else None
        bison_offen_rendite_pct = round(((bison_wert_mit_einstand - bison_einstand) / bison_einstand) * 100.0, 2) if bison_einstand > 0 else None

        # Realisierte Gewinne/Verluste aus verkauften Positionen
        realized_raw: list[dict[str, Any]] = portfolio_raw.get("realisierte_trades") or []
        realisiert_gv_eur = round(
            sum(float(t.get("gewinn_verlust_eur") or 0.0) for t in realized_raw if isinstance(t, dict)),
            2,
        )
        ing_realisiert_gv_eur = round(
            sum(
                float(t.get("gewinn_verlust_eur") or 0.0)
                for t in realized_raw
                if isinstance(t, dict) and t.get("plattform", "ING") != "BISON"
            ),
            2,
        )
        bison_realisiert_gv_eur = round(
            sum(
                float(t.get("gewinn_verlust_eur") or 0.0)
                for t in realized_raw
                if isinstance(t, dict) and t.get("plattform") == "BISON"
            ),
            2,
        )
        gesamt_bilanz_eur = (
            round(offen_gv_eur + realisiert_gv_eur, 2)
            if offen_gv_eur is not None
            else (realisiert_gv_eur if realized_raw else None)
        )
        compact_realized = [
            {
                "name": t.get("name"),
                "plattform": t.get("plattform", "ING"),
                "verkauf_datum": t.get("verkauf_datum"),
                "gewinn_verlust_eur": t.get("gewinn_verlust_eur"),
            }
            for t in realized_raw[-12:]
            if isinstance(t, dict)
        ]

        for item in enriched_positions.values():
            if item["aktiv"] and total_eur > 0:
                item["depot_anteil_prozent"] = round((item["wert_eur"] / total_eur) * 100.0, 2)

        portfolio_limits = compute_portfolio_limits(enriched_positions, total_eur, bison_eur)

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
                "handlung": slot.get("handlung"),
                "strategie": slot.get("strategie"),
                "wichtigkeit_prozent": slot.get("wichtigkeit_prozent"),
                "koenigs_score": slot.get("koenigs_score"),
                "kernscore_80": slot.get("kernscore_80"),
                "kernscore_100": slot.get("kernscore_100"),
                "datenabdeckung_prozent": slot.get("datenabdeckung_prozent"),
                "smart_money_hinweis": slot.get("smart_money_hinweis"),
                "einstieg_eur": slot.get("einstieg_eur"),
                "stop_eur": slot.get("stop_eur"),
                "ziel_konservativ_eur": slot.get("ziel_konservativ_eur"),
                "ziel_realistisch_eur": slot.get("ziel_realistisch_eur"),
                "ziel_optimistisch_eur": slot.get("ziel_optimistisch_eur"),
                "crv_konservativ": slot.get("crv_konservativ"),
                "crv_realistisch": slot.get("crv_realistisch"),
                "crv_optimistisch": slot.get("crv_optimistisch"),
                "sizing": slot.get("sizing"),
                "gueltig_bis": slot.get("gueltig_bis"),
                "begruendung": slot.get("begruendung", ""),
                "bedingung": slot.get("bedingung", ""),
                "kurs_eur": round(float(quote["kurs_eur"]), 4) if quote and quote.get("kurs_eur") else slot.get("kurs_eur_referenz"),
                "kurs_original": quote.get("kurs_original") if quote else None,
                "waehrung": quote.get("waehrung", "EUR") if quote else "EUR",
                "tagesaenderung_prozent": quote.get("tagesaenderung_prozent") if quote else None,
                "monatsaenderung_prozent": quote.get("monatsaenderung_prozent") if quote else None,
                "exchange": (quote.get("exchange") or quote.get("boerse") or "") if quote else "",
                "boerse_offen": bool(quote.get("boerse_offen", False)) if quote else False,
                "markt_status": quote.get("markt_status", "Schlusskurs") if quote else "Slot frei",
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

        # 3. Handlungsbedarf V16.40 + Prioritäts-Score (%) berechnen
        def _calc_sell_review_importance(p: dict[str, Any]) -> int:
            if isinstance(p.get("wichtigkeit_prozent"), (int, float)):
                return max(1, min(100, int(round(p["wichtigkeit_prozent"]))))
            anteil = float(p.get("depot_anteil_prozent") or 0.0)
            restwert = bool(p.get("restwertregel"))
            day = abs(float(p.get("tagesaenderung_prozent") or 0.0))
            if not restwert:
                base = 64 + min(18, int(anteil * 1.6)) + (4 if day >= 5 else 0)
                return min(88, base)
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
                    "handlung": p.get("handlung"),
                    "aktion_label": p["aktion_label"],
                    "restwertregel": p["restwertregel"],
                    "koenigs_score": p.get("koenigs_score"),
                    "kernscore_80": p.get("kernscore_80"),
                    "datenabdeckung_prozent": p.get("datenabdeckung_prozent"),
                    "wichtigkeit_prozent": _calc_sell_review_importance(p),
                    "begruendung": p["begruendung"],
                }
                for p in enriched_positions.values()
                if p["aktiv"] and p["kategorie"] in ("VERKAUF_PRUEFEN", "TEILVERKAUFEN")
            ],
            key=lambda x: (-x["wichtigkeit_prozent"], -x["wert_eur"]),
        )
        kaufen_names_lower = {str(x.get("name") or "").strip().lower() for x in kaufen if isinstance(x, dict)}
        kauf_pruefen_raw = [
            s
            for s in enriched_slots
            if s["aktiv"]
            and s["kategorie"] in ("KAUF_PRUEFEN", "LIMIT_KAUF", "KAUFEN")
            and str(s.get("name") or "").strip().lower() not in kaufen_names_lower
        ]
        kauf_pruefen = sorted(
            [
                {
                    "name": s["name"],
                    "isin": s["isin"],
                    "symbol": s["symbol"],
                    "kurs_eur": s["kurs_eur"],
                    "kategorie": s["kategorie"],
                    "handlung": s.get("handlung"),
                    "strategie": s.get("strategie"),
                    "koenigs_score": s.get("koenigs_score"),
                    "kernscore_80": s.get("kernscore_80"),
                    "kernscore_100": s.get("kernscore_100"),
                    "datenabdeckung_prozent": s.get("datenabdeckung_prozent"),
                    "smart_money_hinweis": s.get("smart_money_hinweis"),
                    "einstieg_eur": s.get("einstieg_eur"),
                    "stop_eur": s.get("stop_eur"),
                    "ziel_realistisch_eur": s.get("ziel_realistisch_eur"),
                    "crv_konservativ": s.get("crv_konservativ"),
                    "crv_realistisch": s.get("crv_realistisch"),
                    "crv_optimistisch": s.get("crv_optimistisch"),
                    "sizing": s.get("sizing"),
                    "gueltig_bis": s.get("gueltig_bis"),
                    "wichtigkeit_prozent": _calc_buy_review_importance(s, idx),
                    "begruendung": s["begruendung"],
                    "bedingung": s["bedingung"],
                }
                for idx, s in enumerate(kauf_pruefen_raw)
            ],
            key=lambda x: -x["wichtigkeit_prozent"],
        )

        # Echtzeit-Limit- & Stopp-Wächter (prüft bei jedem 5-Minuten-Kursabruf)
        limit_alarme: list[dict[str, Any]] = []
        live_price_by_name: dict[str, tuple[float, str]] = {}
        for p in enriched_positions.values():
            if p["aktiv"] and p.get("kurs_eur"):
                live_price_by_name[str(p["name"]).strip().lower()] = (float(p["kurs_eur"]), p.get("symbol") or "")
        for s in enriched_slots:
            if s["aktiv"] and s.get("kurs_eur"):
                live_price_by_name[str(s["name"]).strip().lower()] = (float(s["kurs_eur"]), s.get("symbol") or "")

        seen_alarm: set[str] = set()
        watch_targets = list(kaufen) + [
            s for s in enriched_slots if s["aktiv"] and s["kategorie"] in ("KAUFEN", "LIMIT_KAUF")
        ]
        for item in watch_targets:
            nm = str(item.get("name") or "").strip()
            if not nm:
                continue
            lp = live_price_by_name.get(nm.lower())
            if not lp or lp[0] <= 0:
                continue
            cur_eur, sym = lp
            einstieg = item.get("einstieg_eur") or item.get("limit_eur")
            stop = item.get("stop_eur")
            if isinstance(stop, (int, float)) and stop > 0 and cur_eur <= float(stop):
                key = f"STOP:{nm.lower()}"
                if key not in seen_alarm:
                    seen_alarm.add(key)
                    limit_alarme.append(
                        {
                            "typ": "STOPP_UNTERSCHRITTEN",
                            "name": nm,
                            "symbol": sym,
                            "kurs_eur": round(cur_eur, 2),
                            "ziel_eur": round(float(stop), 2),
                        }
                    )
            elif isinstance(einstieg, (int, float)) and einstieg > 0 and cur_eur <= float(einstieg) * 1.002:
                key = f"LIM:{nm.lower()}"
                if key not in seen_alarm:
                    seen_alarm.add(key)
                    limit_alarme.append(
                        {
                            "typ": "LIMIT_ERREICHT",
                            "name": nm,
                            "symbol": sym,
                            "kurs_eur": round(cur_eur, 2),
                            "ziel_eur": round(float(einstieg), 2),
                        }
                    )

        warnungen = sorted(
            [
                {
                    "name": p["name"],
                    "isin": p["isin"],
                    "wert_eur": p["wert_eur"],
                    "handlung": p.get("handlung"),
                    "aktion_label": p["aktion_label"],
                    "koenigs_score": p.get("koenigs_score"),
                    "datenabdeckung_prozent": p.get("datenabdeckung_prozent"),
                    "wichtigkeit_prozent": int(
                        p.get("wichtigkeit_prozent")
                        or (56 if p["kategorie"] == "RISIKO_HALTEN" else (38 if p["wert_eur"] >= 50 else 28))
                    ),
                    "begruendung": p["begruendung"],
                }
                for p in enriched_positions.values()
                if p["aktiv"]
                and p["kategorie"] in ("RISIKO_HALTEN", "RESTWERT_HALTEN", "NACHKAUFEN")
                and str(p.get("name") or "").strip().lower() not in kaufen_names_lower
            ],
            key=lambda x: -x["wichtigkeit_prozent"],
        )
        halten_count = sum(
            1 for p in enriched_positions.values() if p["aktiv"] and p["kategorie"] == "HALTEN"
        )

        if len(verkaufen) > 0 or len(kaufen) > 0:
            status_kurz = f"AKTION: {len(verkaufen)} Verkaufen / {len(kaufen)} Kaufen"
        elif len(limit_alarme) > 0:
            status_kurz = f"PREISALARM: {len(limit_alarme)} Limit/Stopp erreicht"
        elif len(verkauf_pruefen) > 0 or len(kauf_pruefen) > 0:
            status_kurz = f"Prüfbedarf: {len(verkauf_pruefen)} Verkauf / {len(kauf_pruefen)} Kauf prüfen"
        else:
            status_kurz = "Unauffällig (Halten)"

        result = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "agent_version": signals_raw.get("agent_version", AGENT_VERSION),
            "run_id": signals_raw.get("run_id", "LOCAL-HA"),
            "notify_required": bool(signals_raw.get("notify_required", False)) or len(limit_alarme) > 0,
            "status_kurz": status_kurz,
            "fx_rates": fx_rates,
            "live_hits": live_hits,
            "open_markets_count": open_markets_count,
            "active_position_count": len(active_positions),
            "active_watchlist_count": len(active_slots),
            "missing_quotes": missing_quotes,
            "portfolio_limits": portfolio_limits,
            "depot": {
                "gesamt_eur": total_eur,
                "ing_eur": ing_eur,
                "bison_eur": bison_eur,
                "halten_anzahl": halten_count,
                "heute_gv_eur": heute_gv_eur,
                "heute_rendite_prozent": heute_rendite_pct,
                "woche_gv_eur": woche_gv_eur,
                "woche_rendite_prozent": woche_rendite_pct,
                "monat_gv_eur": monat_gv_eur,
                "monat_rendite_prozent": monat_rendite_pct,
                "einstand_gesamt_eur": round(einstand_gesamt, 2) if einstand_gesamt > 0 else None,
                "einstand_bekannt_anzahl": einstand_bekannt_anzahl,
                "offen_gv_eur": offen_gv_eur,
                "offen_rendite_prozent": offen_rendite_pct,
                "ing_einstand_eur": round(ing_einstand, 2) if ing_einstand > 0 else None,
                "ing_offen_gv_eur": ing_offen_gv_eur,
                "ing_offen_rendite_prozent": ing_offen_rendite_pct,
                "bison_einstand_eur": round(bison_einstand, 2) if bison_einstand > 0 else None,
                "bison_offen_gv_eur": bison_offen_gv_eur,
                "bison_offen_rendite_prozent": bison_offen_rendite_pct,
                "realisiert_gv_eur": realisiert_gv_eur,
                "ing_realisiert_gv_eur": ing_realisiert_gv_eur,
                "bison_realisiert_gv_eur": bison_realisiert_gv_eur,
                "realisierte_trades_anzahl": len(realized_raw),
                "realisierte_trades": compact_realized,
                "gesamt_bilanz_eur": gesamt_bilanz_eur,
            },
            "counts": {
                "verkaufen": len(verkaufen),
                "kaufen": len(kaufen),
                "verkauf_pruefen": len(verkauf_pruefen),
                "kauf_pruefen": len(kauf_pruefen),
                "warnungen": len(warnungen),
                "limit_alarme": len(limit_alarme),
                "halten": halten_count,
            },
            "handlungsbedarf": {
                "verkaufen": verkaufen,
                "kaufen": kaufen,
                "verkauf_pruefen": verkauf_pruefen,
                "kauf_pruefen": kauf_pruefen,
                "warnungen": warnungen,
                "limit_alarme": limit_alarme,
            },
            "schlussuebersicht": signals_raw.get(
                "schlussuebersicht",
                {
                    "verkaufen_text": "Keine freigegebene Verkaufsorder.",
                    "kaufen_text": "Keine freigegebene Kauforder.",
                },
            ),
            "reconciliation": signals_raw.get("reconciliation", {}),
            "market_intel": market_intel,
            "ki_geopolitik_einschaetzung": signals_raw.get("geopolitik_einschaetzung", ""),
            "ki_markt_whale_hinweise": signals_raw.get("markt_und_whale_hinweise", []),
            "ki_neue_chancen": signals_raw.get("neue_chancen", []),
            "positions": enriched_positions,
            "watchlist_slots": enriched_slots,
            "watchlist_by_slug": watchlist_by_slug,
        }

        for cb in self._dynamic_entity_callbacks:
            cb(result)

        return result
