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
from typing import Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import InvestmentAgentCoordinator

_LOGGER = logging.getLogger(__name__)


def compute_basic_technicals(series: list[float]) -> dict[str, float | int | None]:
    """Berechnet einfache technische Kennzahlen aus einer EUR-Kursreihe (keine Anlageberatung)."""
    vals = [float(v) for v in series if isinstance(v, (int, float)) and v > 0]
    n = len(vals)
    if n == 0:
        return {"punkte": 0, "ema20": None, "rsi14": None, "tief_20": None, "hoch_20": None}

    window_20 = vals[-20:]
    tief_20 = round(min(window_20), 4)
    hoch_20 = round(max(window_20), 4)

    # EMA20 (nur sinnvoll ab >= 20 Punkten)
    ema20: float | None = None
    if n >= 20:
        k = 2.0 / (20 + 1)
        ema = sum(vals[:20]) / 20.0
        for price in vals[20:]:
            ema = price * k + ema * (1.0 - k)
        ema20 = round(ema, 4)

    # RSI(14) nach Wilder-Glättung (ab >= 15 Punkten)
    rsi14: float | None = None
    if n >= 15:
        deltas = [vals[i] - vals[i - 1] for i in range(1, n)]
        gains = [max(d, 0.0) for d in deltas]
        losses = [max(-d, 0.0) for d in deltas]
        avg_gain = sum(gains[:14]) / 14.0
        avg_loss = sum(losses[:14]) / 14.0
        for g, l in zip(gains[14:], losses[14:]):
            avg_gain = (avg_gain * 13.0 + g) / 14.0
            avg_loss = (avg_loss * 13.0 + l) / 14.0
        if avg_loss == 0:
            rsi14 = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi14 = round(100.0 - (100.0 / (1.0 + rs)), 2)

    return {
        "punkte": n,
        "ema20": ema20,
        "rsi14": rsi14,
        "tief_20": tief_20,
        "hoch_20": hoch_20,
    }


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


