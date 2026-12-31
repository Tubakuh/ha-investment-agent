"""Authentifizierter Lese-Endpunkt für KI-Agenten (/api/investment_agent/ai_snapshot).

Ermöglicht jeder KI (Antigravity, ChatGPT Actions, Claude/MCP oder Skript) den
gesicherten Lesezugriff über Nabu Casa / VPN per Home-Assistant Long-Lived Access Token:

  GET https://<NABU-CASA-ID>.ui.nabu.casa/api/investment_agent/ai_snapshot?days=30
  Authorization: Bearer <HA_LONG_LIVED_TOKEN>

Vorteile:
- Ein einziger Aufruf liefert Depot, 10 Watchlist-Slots, aktuelle Signale, Journal
  und die im HA-Recorder geloggten Kursverläufe (inkl. RSI-14, EMA20, 20T-Hoch/Tief).
- Datensparsam & sicher: Es werden ausschließlich Investment-Agent-Daten geliefert,
  keine Smart-Home-Geräte oder andere HA-Entitäten.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import TYPE_CHECKING, Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .technicals import compute_basic_technicals

if TYPE_CHECKING:
    from .coordinator import InvestmentAgentCoordinator

_LOGGER = logging.getLogger(__name__)


def _load_recorder_series(
    hass: HomeAssistant, entity_ids: list[str], days: int
) -> dict[str, list[dict[str, Any]]]:
    """Liest aufgezeichnete Kurs-/Wertpunkte aus dem HA-Recorder (falls aktiv)."""
    if not entity_ids:
        return {}
    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.history import (
            get_significant_states,
        )
    except ImportError:
        return {}

    start = datetime.now(timezone.utc) - timedelta(days=days)
    end = datetime.now(timezone.utc)

    try:
        states_map = get_significant_states(
            hass,
            start,
            end,
            entity_ids,
            include_start_time_state=True,
            significant_changes_only=True,
            minimal_response=True,
            no_attributes=True,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Recorder-Historie nicht verfügbar: %s", err)
        return {}

    result: dict[str, list[dict[str, Any]]] = {}
    for eid, state_list in (states_map or {}).items():
        points: list[dict[str, Any]] = []
        for st in state_list:
            try:
                val = float(st.state)
            except (TypeError, ValueError):
                continue
            ts = st.last_changed.isoformat() if hasattr(st, "last_changed") and st.last_changed else None
            points.append({"t": ts, "v": round(val, 4)})
        # Auf maximal 60 Stützpunkte ausdünnen, damit KI-Context schlank bleibt
        if len(points) > 60:
            step = max(1, len(points) // 60)
            points = points[::step] + [points[-1]]
        result[eid] = points
    return result


class InvestmentAgentAISnapshotView(HomeAssistantView):
    """Geschützter GET-Endpunkt für KI-Agenten (benötigt HA Bearer Token)."""

    url = "/api/investment_agent/ai_snapshot"
    name = "api:investment_agent:ai_snapshot"
    requires_auth = True

    def __init__(self, coordinator: InvestmentAgentCoordinator) -> None:
        self._coordinator = coordinator

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]

        try:
            days = int(request.query.get("days", "14"))
        except ValueError:
            days = 14
        days = max(1, min(days, 90))
        include_history = request.query.get("include_history", "true").lower() != "false"

        data = self._coordinator.data or {}
        positions_map: dict[str, dict[str, Any]] = data.get("positions") or {}
        watchlist_slots: list[dict[str, Any]] = data.get("watchlist_slots") or []

        active_positions = [p for p in positions_map.values() if p.get("aktiv")]
        active_slots = [s for s in watchlist_slots if s.get("aktiv")]

        # Optional HA-Recorder-Verläufe in einem Rutsch auslesen
        recorder_history: dict[str, list[dict[str, Any]]] = {}
        if include_history:
            entity_ids = (
                ["sensor.investment_agent_depot_gesamt"]
                + [f"sensor.inv_kurs_{p['slug']}" for p in active_positions]
                + [f"sensor.inv_watch_{s['slug']}" for s in active_slots if s.get("slug")]
            )
            try:
                from homeassistant.components.recorder import get_instance

                recorder_history = await get_instance(hass).async_add_executor_job(
                    _load_recorder_series, hass, entity_ids, days
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Recorder-Abruf übersprungen: %s", err)

        pos_out: list[dict[str, Any]] = []
        for p in sorted(active_positions, key=lambda x: (x.get("prioritaet", 50), -x.get("wert_eur", 0))):
            kurs_eid = f"sensor.inv_kurs_{p['slug']}"
            ha_hist = recorder_history.get(kurs_eid, [])
            # Für Kennzahlen: 30d-Sparkline als solide Tagesbasis nutzen
            spark = p.get("sparkline_30d") or [pt["v"] for pt in ha_hist]
            pos_out.append(
                {
                    "name": p["name"],
                    "slug": p["slug"],
                    "symbol": p["symbol"],
                    "isin": p["isin"],
                    "plattform": p["plattform"],
                    "anlageklasse": p["anlageklasse"],
                    "menge": p["menge"],
                    "kurs_eur": p["kurs_eur"],
                    "wert_eur": p["wert_eur"],
                    "depot_anteil_prozent": p["depot_anteil_prozent"],
                    "einstand_eur": p["einstand_eur"],
                    "rendite_prozent": p["rendite_prozent"],
                    "tagesaenderung_prozent": p["tagesaenderung_prozent"],
                    "kategorie": p["kategorie"],
                    "aktion_label": p["aktion_label"],
                    "restwertregel": p["restwertregel"],
                    "koenigs_score": p["koenigs_score"],
                    "begruendung": p["begruendung"],
                    "quelle": p["quelle"],
                    "kurszeit": p["kurszeit"],
                    "live": p["live"],
                    "technicals_30d_eur": compute_basic_technicals(spark),
                    "ha_recorder_verlauf": ha_hist,
                }
            )

        wl_out: list[dict[str, Any]] = []
        for s in active_slots:
            watch_eid = f"sensor.inv_watch_{s['slug']}"
            ha_hist = recorder_history.get(watch_eid, [])
            spark = s.get("sparkline_30d") or [pt["v"] for pt in ha_hist]
            wl_out.append(
                {
                    "slot": s["slot"],
                    "name": s["name"],
                    "slug": s["slug"],
                    "symbol": s["symbol"],
                    "isin": s["isin"],
                    "kategorie": s["kategorie"],
                    "kurs_eur": s["kurs_eur"],
                    "tagesaenderung_prozent": s["tagesaenderung_prozent"],
                    "begruendung": s["begruendung"],
                    "bedingung": s["bedingung"],
                    "quelle": s["quelle"],
                    "kurszeit": s["kurszeit"],
                    "live": s["live"],
                    "technicals_30d_eur": compute_basic_technicals(spark),
                    "ha_recorder_verlauf": ha_hist,
                }
            )

        payload = {
            "schema_version": "1.0",
            "agent_version": data.get("agent_version", "V16.38"),
            "quelle": "Home Assistant Local Storage & Recorder",
            "abgerufen_am": datetime.now(timezone.utc).isoformat(),
            "datenstand_coordinator": data.get("updated_at"),
            "recorder_tage": days,
            "depot": data.get("depot", {}),
            "depot_verlauf": recorder_history.get("sensor.investment_agent_depot_gesamt", []),
            "counts": data.get("counts", {}),
            "handlungsbedarf": data.get("handlungsbedarf", {}),
            "schlussuebersicht": data.get("schlussuebersicht", {}),
            "reconciliation": data.get("reconciliation", {}),
            "missing_quotes": data.get("missing_quotes", []),
            "positionen_aktiv": pos_out,
            "watchlist_slots_aktiv": wl_out,
            "hinweis_ki": (
                "Nur aktive Positionen (menge > 0) und belegte Watchlist-Slots enthalten. "
                "Keine automatischen Orders, keine Kaufkraftprüfung. "
                "Neue Empfehlungen per POST an den konfigurierten HA-Webhook zurücksenden."
            ),
        }
        return web.json_response(payload)


class InvestmentAgentImportView(HomeAssistantView):
    """Geschützter POST-Endpunkt für privaten Erstimport / Aktualisierung (erfordert HA Bearer Token)."""

    url = "/api/investment_agent/import"
    name = "api:investment_agent:import"
    requires_auth = True

    def __init__(self, coordinator: InvestmentAgentCoordinator) -> None:
        self._coordinator = coordinator

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            bundle: dict[str, Any] = await request.json()
        except ValueError:
            return web.json_response({"error": "Ungültiges JSON"}, status=400)

        res = await hass.async_add_executor_job(
            self._coordinator.storage.import_bundle, bundle
        )
        await self._coordinator.async_request_refresh()
        return web.json_response({"status": "ok", **res})


class InvestmentAgentChartsView(HomeAssistantView):
    """Liefert EUR-Kursverläufe inkl. Zeitstempeln für 1h, 1d, 1w, 1m oder 1y in einem Aufruf."""

    url = "/api/investment_agent/charts"
    name = "api:investment_agent:charts"
    requires_auth = True

    def __init__(self, coordinator: InvestmentAgentCoordinator) -> None:
        self._coordinator = coordinator

    async def get(self, request: web.Request) -> web.Response:
        import asyncio

        tf = (request.query.get("range") or "1m").lower()
        if tf not in ("1h", "1d", "1w", "1m", "1y"):
            tf = "1m"

        mode = (request.query.get("mode") or "all").lower()
        data = self._coordinator.data or {}

        symbols: list[str] = []
        if mode in ("all", "portfolio"):
            for p in (data.get("positions") or {}).values():
                if p.get("aktiv") and p.get("symbol"):
                    symbols.append(str(p["symbol"]))
        if mode in ("all", "watchlist"):
            for s in data.get("watchlist_slots") or []:
                if s.get("aktiv") and s.get("symbol"):
                    symbols.append(str(s["symbol"]))

        unique_symbols = sorted(set(symbols))

        async def _load(sym: str) -> tuple[str, dict[str, Any]]:
            return sym, await self._coordinator.fetcher.fetch_series(sym, tf)

        pairs = await asyncio.gather(*(_load(sym) for sym in unique_symbols))
        return web.json_response(
            {
                "range": tf,
                "series": {sym: payload for sym, payload in pairs},
            }
        )


