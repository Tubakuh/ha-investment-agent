"""Sensoren für Investment-Agent V16.38 (Depot, Positionen, 10 Watchlist-Slots).

Alle Kurs- und Wert-Sensoren nutzen `SensorStateClass.MEASUREMENT`, sodass
Home Assistant automatisch Verläufe (History) und Langzeitstatistiken (LTS)
mitschreibt – das liefert Echtzeit-Charts und erspart spätere Online-Abfragen.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MAX_WATCHLIST_SLOTS
from .coordinator import InvestmentAgentCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Richtet feste Übersichts-Sensoren sowie dynamische Positions-/Watchlist-Sensoren ein."""
    coordinator: InvestmentAgentCoordinator = hass.data[DOMAIN][entry.entry_id]

    known_position_slugs: set[str] = set()
    known_watchlist_slugs: set[str] = set()

    # 1. Feste Übersichts- & Verlaufs-Sensoren
    static_entities: list[SensorEntity] = [
        InvestmentHandlungsbedarfSensor(coordinator, entry.entry_id),
        InvestmentCountSensor(coordinator, entry.entry_id, "verkaufen", "Verkaufen Anzahl", "mdi:trending-down"),
        InvestmentCountSensor(coordinator, entry.entry_id, "kaufen", "Kaufen Anzahl", "mdi:trending-up"),
        InvestmentPruefenCountSensor(coordinator, entry.entry_id),
        InvestmentDepotTotalSensor(coordinator, entry.entry_id, "gesamt_eur", "Depot Gesamt", "mdi:wallet"),
        InvestmentDepotTotalSensor(coordinator, entry.entry_id, "ing_eur", "Depot ING", "mdi:bank"),
        InvestmentDepotTotalSensor(coordinator, entry.entry_id, "bison_eur", "Depot BISON", "mdi:bitcoin"),
        InvestmentWatchlistOverviewSensor(coordinator, entry.entry_id),
        InvestmentAIStatusSensor(coordinator, entry.entry_id),
        InvestmentMarketIntelSensor(coordinator, entry.entry_id),
    ]
    async_add_entities(static_entities)

    def _sync_dynamic_entities(data: dict[str, Any]) -> None:
        """Legt für neue Positionen oder neu belegte Watchlist-Ticker sofort Sensoren an."""
        new_entities: list[SensorEntity] = []

        for slug, pos in (data.get("positions") or {}).items():
            if slug not in known_position_slugs and pos.get("aktiv"):
                known_position_slugs.add(slug)
                new_entities.append(InvestmentPositionValueSensor(coordinator, entry.entry_id, slug))
                new_entities.append(InvestmentPositionPriceSensor(coordinator, entry.entry_id, slug))

        for slug in (data.get("watchlist_by_slug") or {}):
            if slug not in known_watchlist_slugs:
                known_watchlist_slugs.add(slug)
                new_entities.append(InvestmentWatchlistPriceSensor(coordinator, entry.entry_id, slug))

        if new_entities:
            async_add_entities(new_entities)

    coordinator.register_entity_sync_callback(_sync_dynamic_entities)
    if coordinator.data:
        _sync_dynamic_entities(coordinator.data)


class InvestmentHandlungsbedarfSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Zentraler V16.38-Handlungsbedarf-Sensor (schlank unter dem 16-KB-Recorder-Limit)."""

    _attr_icon = "mdi:finance"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_handlungsbedarf"
        self._attr_name = "Investment-Agent Handlungsbedarf"

    @property
    def native_value(self) -> str:
        return (self.coordinator.data or {}).get("status_kurz", "Initialisiere...")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        hb = d.get("handlungsbedarf") or {}
        return {
            "agent_version": d.get("agent_version", "V16.40"),
            "run_id": d.get("run_id"),
            "updated_at": d.get("updated_at"),
            "notify_required": d.get("notify_required", False),
            "live_hits": d.get("live_hits", 0),
            "active_position_count": d.get("active_position_count", 0),
            "active_watchlist_count": d.get("active_watchlist_count", 0),
            "open_markets_count": d.get("open_markets_count", 0),
            "portfolio_limits": d.get("portfolio_limits", {}),
            "verkaufen": hb.get("verkaufen", []),
            "kaufen": hb.get("kaufen", []),
            "verkauf_pruefen": hb.get("verkauf_pruefen", []),
            "kauf_pruefen": hb.get("kauf_pruefen", []),
            "warnungen": hb.get("warnungen", []),
            "limit_alarme": hb.get("limit_alarme", []),
            "schlussuebersicht": d.get("schlussuebersicht", {}),
            "reconciliation": d.get("reconciliation", {}),
            "missing_quotes": d.get("missing_quotes", []),
        }


class InvestmentCountSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Zähl-Sensor für freigegebene Verkaufs- oder Kaufempfehlungen."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: InvestmentAgentCoordinator,
        entry_id: str,
        key: str,
        label: str,
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{entry_id}_count_{key}"
        self._attr_name = f"Investment-Agent {label}"
        self._attr_icon = icon

    @property
    def native_value(self) -> int:
        return int(((self.coordinator.data or {}).get("counts") or {}).get(self._key, 0))


class InvestmentPruefenCountSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Gesamtzahl der Kauf- und Verkaufsprüfungen."""

    _attr_icon = "mdi:magnify"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_count_pruefen"
        self._attr_name = "Investment-Agent Prüfen Anzahl"

    @property
    def native_value(self) -> int:
        c = (self.coordinator.data or {}).get("counts") or {}
        return int(c.get("verkauf_pruefen", 0)) + int(c.get("kauf_pruefen", 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = (self.coordinator.data or {}).get("counts") or {}
        return {
            "verkauf_pruefen": int(c.get("verkauf_pruefen", 0)),
            "kauf_pruefen": int(c.get("kauf_pruefen", 0)),
            "warnungen": int(c.get("warnungen", 0)),
        }


class InvestmentDepotTotalSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Echtzeit-Verlaufssensor für Gesamtdepot, ING oder BISON in EUR inkl. Gesamtbilanz."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "EUR"

    def __init__(
        self,
        coordinator: InvestmentAgentCoordinator,
        entry_id: str,
        depot_key: str,
        label: str,
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._depot_key = depot_key
        self._attr_unique_id = f"{entry_id}_{depot_key}"
        self._attr_name = f"Investment-Agent {label}"
        self._attr_icon = icon

    @property
    def native_value(self) -> float:
        return float(((self.coordinator.data or {}).get("depot") or {}).get(self._depot_key, 0.0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        depot = d.get("depot") or {}
        attrs: dict[str, Any] = {
            "active_positions": d.get("active_position_count", 0),
            "halten_anzahl": depot.get("halten_anzahl", 0),
            "live_hits": d.get("live_hits", 0),
            "open_markets_count": d.get("open_markets_count", 0),
            "updated_at": d.get("updated_at"),
        }
        if self._depot_key == "gesamt_eur":
            attrs.update(
                {
                    "einstand_eur": depot.get("einstand_gesamt_eur"),
                    "einstand_bekannt_anzahl": depot.get("einstand_bekannt_anzahl", 0),
                    "offen_gv_eur": depot.get("offen_gv_eur"),
                    "offen_rendite_prozent": depot.get("offen_rendite_prozent"),
                    "heute_gv_eur": depot.get("heute_gv_eur"),
                    "heute_rendite_prozent": depot.get("heute_rendite_prozent"),
                    "woche_gv_eur": depot.get("woche_gv_eur"),
                    "woche_rendite_prozent": depot.get("woche_rendite_prozent"),
                    "monat_gv_eur": depot.get("monat_gv_eur"),
                    "monat_rendite_prozent": depot.get("monat_rendite_prozent"),
                    "realisiert_gv_eur": depot.get("realisiert_gv_eur", 0.0),
                    "realisierte_trades_anzahl": depot.get("realisierte_trades_anzahl", 0),
                    "realisierte_trades": depot.get("realisierte_trades", []),
                    "gesamt_bilanz_eur": depot.get("gesamt_bilanz_eur"),
                }
            )
        elif self._depot_key == "ing_eur":
            attrs.update(
                {
                    "einstand_eur": depot.get("ing_einstand_eur"),
                    "offen_gv_eur": depot.get("ing_offen_gv_eur"),
                    "offen_rendite_prozent": depot.get("ing_offen_rendite_prozent"),
                    "realisiert_gv_eur": depot.get("ing_realisiert_gv_eur", 0.0),
                }
            )
        elif self._depot_key == "bison_eur":
            attrs.update(
                {
                    "einstand_eur": depot.get("bison_einstand_eur"),
                    "offen_gv_eur": depot.get("bison_offen_gv_eur"),
                    "offen_rendite_prozent": depot.get("bison_offen_rendite_prozent"),
                    "realisiert_gv_eur": depot.get("bison_realisiert_gv_eur", 0.0),
                }
            )
        return attrs


class InvestmentWatchlistOverviewSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Übersicht der 10 rotierenden Watchlist-Slots (belegte Anzahl + Slot-Belegung)."""

    _attr_icon = "mdi:binoculars"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_watchlist_overview"
        self._attr_name = "Investment-Agent Watchlist"

    @property
    def native_value(self) -> str:
        active = (self.coordinator.data or {}).get("active_watchlist_count", 0)
        return f"{active}/{MAX_WATCHLIST_SLOTS} Slots belegt"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        slots = (self.coordinator.data or {}).get("watchlist_slots") or []
        # Ohne Sparklines speichern (die liegen auf den einzelnen Ticker-Sensoren)
        compact_slots = [
            {
                "slot": s["slot"],
                "aktiv": s["aktiv"],
                "slug": s["slug"],
                "name": s["name"],
                "symbol": s["symbol"],
                "isin": s["isin"],
                "kategorie": s["kategorie"],
                "kurs_eur": s["kurs_eur"],
                "tagesaenderung_prozent": s["tagesaenderung_prozent"],
            }
            for s in slots
        ]
        return {"max_slots": MAX_WATCHLIST_SLOTS, "slots": compact_slots}


class InvestmentPositionValueSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Positionswert in EUR (= Menge × Kurs) einer eigenen Position.

    Wird die Aktie komplett verkauft (`menge == 0`), wird `aktiv = False`
    und `available = False`, sodass sie automatisch aus dem Dashboard verschwindet.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "EUR"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str, slug: str) -> None:
        super().__init__(coordinator)
        self._slug = slug
        self._attr_unique_id = f"{entry_id}_pos_wert_{slug}"
        self.entity_id = f"sensor.inv_wert_{slug}"

    def _pos(self) -> dict[str, Any] | None:
        return ((self.coordinator.data or {}).get("positions") or {}).get(self._slug)

    @property
    def name(self) -> str:
        pos = self._pos()
        return f"Depot {pos['name']} Wert" if pos else f"Depot {self._slug} Wert"

    @property
    def icon(self) -> str:
        pos = self._pos()
        if pos and pos.get("anlageklasse") == "Krypto":
            return "mdi:bitcoin"
        if pos and pos.get("anlageklasse") == "ETF":
            return "mdi:chart-pie"
        return "mdi:chart-line"

    @property
    def available(self) -> bool:
        pos = self._pos()
        return bool(super().available and pos and pos.get("aktiv") and float(pos.get("menge") or 0) > 0)

    @property
    def native_value(self) -> float | None:
        pos = self._pos()
        if not pos or not pos.get("aktiv"):
            return None
        return float(pos.get("wert_eur", 0.0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pos = self._pos()
        if not pos:
            return {"aktiv": False, "role": "position"}
        return {
            "role": "position",
            "slug": pos["slug"],
            "name": pos["name"],
            "symbol": pos["symbol"],
            "isin": pos["isin"],
            "plattform": pos["plattform"],
            "anlageklasse": pos["anlageklasse"],
            "aktiv": pos["aktiv"],
            "menge": pos["menge"],
            "kurs_eur": pos["kurs_eur"],
            "kurs_original": pos["kurs_original"],
            "waehrung": pos["waehrung"],
            "einstand_eur": pos["einstand_eur"],
            "gewinn_verlust_eur": pos["gewinn_verlust_eur"],
            "rendite_prozent": pos["rendite_prozent"],
            "tagesaenderung_prozent": pos["tagesaenderung_prozent"],
            "monatsaenderung_prozent": pos.get("monatsaenderung_prozent"),
            "verkauf_gebuehr_eur": pos.get("verkauf_gebuehr_eur"),
            "netto_verkauf_eur": pos.get("netto_verkauf_eur"),
            "exchange": pos.get("exchange"),
            "boerse_offen": pos.get("boerse_offen"),
            "markt_status": pos.get("markt_status"),
            "depot_anteil_prozent": pos["depot_anteil_prozent"],
            "kategorie": pos["kategorie"],
            "handlung": pos.get("handlung"),
            "prioritaet": pos["prioritaet"],
            "aktion_label": pos["aktion_label"],
            "restwertregel": pos["restwertregel"],
            "koenigs_score": pos["koenigs_score"],
            "kernscore_80": pos.get("kernscore_80"),
            "kernscore_100": pos.get("kernscore_100"),
            "datenabdeckung_prozent": pos.get("datenabdeckung_prozent"),
            "smart_money_hinweis": pos.get("smart_money_hinweis"),
            "begruendung": pos["begruendung"],
            "quelle": pos["quelle"],
            "kurszeit": pos["kurszeit"],
            "live": pos["live"],
            "kurs_entity_id": f"sensor.inv_kurs_{self._slug}",
            "sparkline_30d": pos["sparkline_30d"],
            "sparkline_30d_start": pos.get("sparkline_30d_start"),
            "sparkline_30d_end": pos.get("sparkline_30d_end"),
        }


class InvestmentPositionPriceSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Reiner Stückkurs in EUR für saubere Kursverläufe im HA-Recorder."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "EUR"
    _attr_icon = "mdi:currency-eur"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str, slug: str) -> None:
        super().__init__(coordinator)
        self._slug = slug
        self._attr_unique_id = f"{entry_id}_pos_kurs_{slug}"
        self.entity_id = f"sensor.inv_kurs_{slug}"

    def _pos(self) -> dict[str, Any] | None:
        return ((self.coordinator.data or {}).get("positions") or {}).get(self._slug)

    @property
    def name(self) -> str:
        pos = self._pos()
        return f"Kurs {pos['name']}" if pos else f"Kurs {self._slug}"

    @property
    def available(self) -> bool:
        pos = self._pos()
        return bool(super().available and pos and pos.get("aktiv"))

    @property
    def native_value(self) -> float | None:
        pos = self._pos()
        if not pos or not pos.get("aktiv"):
            return None
        return float(pos.get("kurs_eur", 0.0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        pos = self._pos()
        if not pos:
            return {"aktiv": False}
        return {
            "symbol": pos["symbol"],
            "isin": pos["isin"],
            "kurs_original": pos["kurs_original"],
            "waehrung": pos["waehrung"],
            "tagesaenderung_prozent": pos["tagesaenderung_prozent"],
            "monatsaenderung_prozent": pos.get("monatsaenderung_prozent"),
            "exchange": pos.get("exchange"),
            "markt_status": pos.get("markt_status"),
            "quelle": pos["quelle"],
            "kurszeit": pos["kurszeit"],
        }


class InvestmentWatchlistPriceSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Eigene Kurs-Entität je Watchlist-Kandidat (saubere Historie trotz 10-Slot-Rotation)."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "EUR"
    _attr_icon = "mdi:eye-outline"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str, slug: str) -> None:
        super().__init__(coordinator)
        self._slug = slug
        self._attr_unique_id = f"{entry_id}_watch_{slug}"
        self.entity_id = f"sensor.inv_watch_{slug}"

    def _slot(self) -> dict[str, Any] | None:
        return ((self.coordinator.data or {}).get("watchlist_by_slug") or {}).get(self._slug)

    @property
    def name(self) -> str:
        s = self._slot()
        return f"Watchlist {s['name']}" if s else f"Watchlist {self._slug}"

    @property
    def available(self) -> bool:
        s = self._slot()
        return bool(super().available and s and s.get("aktiv"))

    @property
    def native_value(self) -> float | None:
        s = self._slot()
        if not s or not s.get("aktiv") or s.get("kurs_eur") is None:
            return None
        return float(s["kurs_eur"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._slot()
        if not s:
            return {"aktiv": False, "role": "watchlist"}
        return {
            "role": "watchlist",
            "slot": s["slot"],
            "slug": s["slug"],
            "name": s["name"],
            "symbol": s["symbol"],
            "isin": s["isin"],
            "aktiv": s["aktiv"],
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
            "kurs_original": s["kurs_original"],
            "waehrung": s["waehrung"],
            "tagesaenderung_prozent": s["tagesaenderung_prozent"],
            "monatsaenderung_prozent": s.get("monatsaenderung_prozent"),
            "exchange": s.get("exchange"),
            "boerse_offen": s.get("boerse_offen"),
            "markt_status": s.get("markt_status"),
            "begruendung": s["begruendung"],
            "bedingung": s["bedingung"],
            "quelle": s["quelle"],
            "kurszeit": s["kurszeit"],
            "live": s["live"],
            "sparkline_30d": s["sparkline_30d"],
            "sparkline_30d_start": s.get("sparkline_30d_start"),
            "sparkline_30d_end": s.get("sparkline_30d_end"),
        }


class InvestmentAIStatusSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Zeigt Status, Zeitplan, letztes Ergebnis und Quellenanzahl des Gemini-KI-Prüflaufs."""

    _attr_icon = "mdi:robot-outline"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_ki_status"
        self._attr_name = "Investment-Agent KI Status"
        self.entity_id = "sensor.investment_agent_ki_status"

    @property
    def native_value(self) -> str:
        return str((self.coordinator.ai_status or {}).get("state") or "Bereit")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict(self.coordinator.ai_status or {})


class InvestmentMarketIntelSensor(CoordinatorEntity[InvestmentAgentCoordinator], SensorEntity):
    """Liefert Makro-Barometer, globale Börsen-News, Großaktionärs-/Krypto-Whale-Signale & KI-Ideen."""

    _attr_icon = "mdi:newspaper-variant-outline"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_markt_news"
        self._attr_name = "Investment-Agent Markt & News"
        self.entity_id = "sensor.investment_agent_markt_news"

    @property
    def native_value(self) -> str:
        d = self.coordinator.data or {}
        intel = d.get("market_intel") or {}
        alarm = intel.get("geopolitik_alarm") or "NORMAL"
        n_geo = len(intel.get("geopolitik_eilmeldungen") or [])
        n_news = len(intel.get("markt_news") or [])
        n_whales = len(intel.get("grossaktionaere_whales") or [])
        vix = ((intel.get("makro") or {}).get("vix") or {}).get("wert")
        vix_txt = f" · VIX {vix}" if vix is not None else ""
        prefix = "🌍 Alarm · " if alarm == "HOCH" else ""
        return f"{prefix}{n_geo} Geo · {n_news} News · {n_whales} Whales{vix_txt}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        intel = d.get("market_intel") or {}
        return {
            "updated_at": intel.get("updated_at") or d.get("updated_at"),
            "makro": intel.get("makro") or {},
            "geopolitik_alarm": intel.get("geopolitik_alarm") or "NORMAL",
            "geopolitik_grund": intel.get("geopolitik_grund") or "",
            "geopolitik_eilmeldungen": (intel.get("geopolitik_eilmeldungen") or [])[:6],
            "markt_news": (intel.get("markt_news") or [])[:10],
            "grossaktionaere_whales": (intel.get("grossaktionaere_whales") or [])[:10],
            "ki_geopolitik_einschaetzung": d.get("ki_geopolitik_einschaetzung") or "",
            "ki_markt_whale_hinweise": (d.get("ki_markt_whale_hinweise") or [])[:5],
            "ki_neue_chancen": (d.get("ki_neue_chancen") or [])[:3],
        }


