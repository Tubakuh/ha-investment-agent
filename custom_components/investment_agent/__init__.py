"""Einstiegspunkt der Home-Assistant-Integration Investment-Agent V16.38."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .api import (
    InvestmentAgentAISnapshotView,
    InvestmentAgentChartsView,
    InvestmentAgentImportView,
)
from .const import (
    AI_SCHEDULE_DAILY,
    AI_SCHEDULE_EVERY_4H,
    AI_SCHEDULE_MANUAL,
    AI_SCHEDULE_MARKET_HOURLY,
    AI_SCHEDULE_TWICE_DAILY,
    CONF_AI_GOOGLE_SEARCH,
    CONF_AI_SCHEDULE,
    CONF_CHAT_URL,
    CONF_FREE_NEWS,
    CONF_GEMINI_API_KEY,
    CONF_GEMINI_MODEL,
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_LOCAL_ONLY,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    FRONTEND_CARD_URL,
    MAX_WATCHLIST_SLOTS,
    PLATFORMS,
)
from .coordinator import InvestmentAgentCoordinator
from .storage import LocalInvestmentStorage

_LOGGER = logging.getLogger(__name__)

SERVICE_SET_POSITION = "set_position"
SERVICE_SET_WATCHLIST_SLOT = "set_watchlist_slot"
SERVICE_REFRESH_NOW = "refresh_now"
SERVICE_UPDATE_SIGNALS = "update_signals"
SERVICE_RUN_AI_REVIEW = "run_ai_review"
SERVICE_RECORD_REALIZED_TRADE = "record_realized_trade"

SET_POSITION_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Required("menge"): vol.Coerce(float),
        vol.Optional("symbol"): cv.string,
        vol.Optional("isin"): cv.string,
        vol.Optional("plattform", default="ING"): vol.In(["ING", "BISON"]),
        vol.Optional("anlageklasse", default="Aktie"): vol.In(["Aktie", "ETF", "Krypto"]),
        vol.Optional("einstand_eur"): vol.Coerce(float),
        vol.Optional("kategorie"): vol.In(
            [
                "VERKAUFEN",
                "TEILVERKAUFEN",
                "KAUFEN",
                "NACHKAUFEN",
                "VERKAUF_PRUEFEN",
                "RISIKO_HALTEN",
                "RESTWERT_HALTEN",
                "HALTEN",
            ]
        ),
        vol.Optional("aktion_label"): cv.string,
        vol.Optional("restwertregel"): cv.boolean,
        vol.Optional("begruendung"): cv.string,
    }
)

SET_WATCHLIST_SCHEMA = vol.Schema(
    {
        vol.Required("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_WATCHLIST_SLOTS)),
        vol.Optional("name", default=""): cv.string,
        vol.Optional("symbol", default=""): cv.string,
        vol.Optional("isin", default="ISIN nicht bestätigt"): cv.string,
        vol.Optional("kategorie", default="BEOBACHTEN"): vol.In(
            ["KAUFEN", "LIMIT_KAUF", "KAUF_PRUEFEN", "ABWARTEN", "BEOBACHTEN", "FREI"]
        ),
        vol.Optional("begruendung", default=""): cv.string,
        vol.Optional("bedingung", default=""): cv.string,
    }
)

UPDATE_SIGNALS_SCHEMA = vol.Schema(
    {
        vol.Optional("run_id"): cv.string,
        vol.Optional("notify_required", default=False): cv.boolean,
        vol.Optional("verkaufen"): list,
        vol.Optional("kaufen"): list,
        vol.Optional("schlussuebersicht"): dict,
        vol.Optional("position_updates"): dict,
        vol.Optional("watchlist_updates"): dict,
    },
    extra=vol.ALLOW_EXTRA,
)

RUN_AI_REVIEW_SCHEMA = vol.Schema(
    {
        vol.Optional("mode", default="full"): vol.In(["slim", "full"]),
    }
)

RECORD_REALIZED_TRADE_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("plattform", default="ING"): vol.In(["ING", "BISON"]),
        vol.Optional("anlageklasse", default="Aktie"): vol.In(["Aktie", "ETF", "Krypto"]),
        vol.Optional("menge"): vol.Coerce(float),
        vol.Optional("verkauf_datum"): cv.string,
        vol.Optional("einstand_eur"): vol.Coerce(float),
        vol.Optional("erloes_eur"): vol.Coerce(float),
        vol.Optional("gebuehren_eur", default=0.0): vol.Coerce(float),
        vol.Optional("gewinn_verlust_eur"): vol.Coerce(float),
        vol.Optional("notiz", default=""): cv.string,
    }
)


def should_run_scheduled_review(schedule: str, local_now: datetime) -> bool:
    """Prüft zur Minute :15, ob laut gewähltem Takt jetzt ein automatischer Gemini-Lauf fällig ist."""
    hour = local_now.hour
    weekday = local_now.weekday()  # 0=Mo .. 6=So

    if schedule == AI_SCHEDULE_MANUAL:
        return False
    if schedule == AI_SCHEDULE_MARKET_HOURLY:
        if weekday < 5:
            return 8 <= hour <= 22
        return hour in (10, 18, 21)
    if schedule == AI_SCHEDULE_EVERY_4H:
        return hour % 4 == 0
    if schedule == AI_SCHEDULE_TWICE_DAILY:
        return hour in (9, 16) or (weekday == 6 and hour == 21)
    if schedule == AI_SCHEDULE_DAILY:
        return hour == 16 or (weekday == 6 and hour == 21)
    return False


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Lädt die Integration sofort neu, wenn Gemini-Key oder Zeitplan geändert wurden."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Initialisiert lokalen Speicher, Live-Coordinator, Gemini-Zeitplan, Webhook & Dienste."""
    hass.data.setdefault(DOMAIN, {})
    cfg = {**entry.data, **entry.options}

    seed_dir = Path(__file__).parent / "seed_data"
    storage = LocalInvestmentStorage(Path(hass.config.config_dir), seed_dir)
    await hass.async_add_executor_job(storage.ensure_initialized)

    scan_interval = int(cfg.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES))
    gemini_key = str(cfg.get(CONF_GEMINI_API_KEY, "")).strip()
    gemini_model = str(cfg.get(CONF_GEMINI_MODEL, DEFAULT_GEMINI_MODEL)).strip()
    ai_schedule = str(cfg.get(CONF_AI_SCHEDULE, AI_SCHEDULE_MARKET_HOURLY))
    ai_google_search = bool(cfg.get(CONF_AI_GOOGLE_SEARCH, False))
    ai_free_news = bool(cfg.get(CONF_FREE_NEWS, True))
    chat_url = str(cfg.get(CONF_CHAT_URL, "")).strip()

    coordinator = InvestmentAgentCoordinator(
        hass,
        storage,
        scan_interval,
        gemini_api_key=gemini_key,
        gemini_model=gemini_model,
        ai_schedule=ai_schedule,
        ai_google_search=ai_google_search,
        ai_free_news=ai_free_news,
        chat_url=chat_url,
    )
    await coordinator.async_config_entry_first_refresh()
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Optionen-Änderungen live übernehmen
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    # Automatischer Gemini-Zeitplan zur Minute :15 (lokale HA-Zeitzone)
    # inkl. Sonntagabend-Vorabcheck (21:15 full) & Eilmeldungs-Krisentrigger (3h Cooldown)
    async def _scheduled_ai_tick(_now: datetime) -> None:
        if not gemini_key:
            return
        local_now = dt_util.now()
        due_regular = should_run_scheduled_review(ai_schedule, local_now)
        due_crisis = False
        if not due_regular and ai_schedule != AI_SCHEDULE_MANUAL:
            intel = (coordinator.data or {}).get("market_intel") or {}
            if intel.get("geopolitik_alarm") == "HOCH":
                last_run_raw = (coordinator.ai_status or {}).get("last_run")
                hours_since = 999.0
                if last_run_raw:
                    try:
                        last_dt = datetime.fromisoformat(str(last_run_raw))
                        hours_since = (dt_util.utcnow() - last_dt).total_seconds() / 3600.0
                    except ValueError:
                        hours_since = 999.0
                if hours_since >= 3.0:
                    due_crisis = True

        if due_regular or due_crisis:
            run_mode = "full" if (local_now.weekday() == 6 and local_now.hour == 21) else "slim"
            _LOGGER.info(
                "Starte automatischen Gemini-Prüflauf (Takt=%s, Modus=%s, Krisentrigger=%s, Stunde=%02d:15)",
                ai_schedule,
                run_mode,
                due_crisis,
                local_now.hour,
            )
            hass.async_create_task(coordinator.async_run_ai_review(mode=run_mode))

    entry.async_on_unload(
        async_track_time_change(hass, _scheduled_ai_tick, minute=15, second=0)
    )

    # Statische Lovelace-Card registrieren (Zero-HACS)
    card_path = Path(__file__).parent / "www" / "investment-agent-card.js"
    if card_path.exists():
        try:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(FRONTEND_CARD_URL, str(card_path), cache_headers=False)]
            )
        except RuntimeError:
            pass

    # Authentifizierte KI- & Chart-Endpunkte registrieren
    hass.http.register_view(InvestmentAgentAISnapshotView(coordinator))
    hass.http.register_view(InvestmentAgentImportView(coordinator))
    hass.http.register_view(InvestmentAgentChartsView(coordinator))

    # Nabu-Casa-fähigen Webhook registrieren
    webhook_id: str | None = entry.data.get(CONF_WEBHOOK_ID)
    local_only: bool = bool(entry.data.get(CONF_WEBHOOK_LOCAL_ONLY, False))

    async def _handle_webhook(
        _hass: HomeAssistant, _webhook_id: str, request: web.Request
    ) -> web.Response:
        try:
            payload: dict[str, Any] = await request.json()
        except ValueError:
            return web.json_response({"error": "Ungültiges JSON"}, status=400)

        await hass.async_add_executor_job(storage.update_signals, payload)
        await coordinator.async_request_refresh()
        return web.json_response(
            {"status": "ok", "run_id": payload.get("run_id", "WEBHOOK")}
        )

    if webhook_id:
        webhook.async_register(
            hass,
            DOMAIN,
            "Investment-Agent V16.38 Signale",
            webhook_id,
            _handle_webhook,
            local_only=local_only,
        )

    # Home-Assistant-Dienste registrieren
    async def _svc_set_position(call: ServiceCall) -> None:
        await hass.async_add_executor_job(
            lambda: storage.upsert_position(**dict(call.data))
        )
        await coordinator.async_request_refresh()

    async def _svc_set_watchlist_slot(call: ServiceCall) -> None:
        await hass.async_add_executor_job(
            lambda: storage.set_watchlist_slot(**dict(call.data))
        )
        await coordinator.async_request_refresh()

    async def _svc_refresh_now(_call: ServiceCall) -> None:
        await coordinator.async_request_refresh()

    async def _svc_update_signals(call: ServiceCall) -> None:
        await hass.async_add_executor_job(storage.update_signals, dict(call.data))
        await coordinator.async_request_refresh()

    async def _svc_run_ai_review(call: ServiceCall) -> None:
        mode = str(call.data.get("mode", "full"))
        hass.async_create_task(coordinator.async_run_ai_review(mode=mode))

    async def _svc_record_realized_trade(call: ServiceCall) -> None:
        await hass.async_add_executor_job(
            lambda: storage.record_realized_trade(**dict(call.data))
        )
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN, SERVICE_SET_POSITION, _svc_set_position, schema=SET_POSITION_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_WATCHLIST_SLOT, _svc_set_watchlist_slot, schema=SET_WATCHLIST_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_REFRESH_NOW, _svc_refresh_now)
    hass.services.async_register(
        DOMAIN, SERVICE_UPDATE_SIGNALS, _svc_update_signals, schema=UPDATE_SIGNALS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RUN_AI_REVIEW, _svc_run_ai_review, schema=RUN_AI_REVIEW_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RECORD_REALIZED_TRADE,
        _svc_record_realized_trade,
        schema=RECORD_REALIZED_TRADE_SCHEMA,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Entlädt Plattformen und Webhook sauber."""
    webhook_id: str | None = entry.data.get(CONF_WEBHOOK_ID)
    if webhook_id:
        webhook.async_unregister(hass, webhook_id)

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
