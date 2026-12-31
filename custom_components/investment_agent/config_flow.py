"""Config Flow & Options Flow für Investment-Agent V16.38 in Home Assistant."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    AI_SCHEDULE_MARKET_HOURLY,
    AI_SCHEDULES,
    CONF_AI_GOOGLE_SEARCH,
    CONF_AI_SCHEDULE,
    CONF_GEMINI_API_KEY,
    CONF_GEMINI_MODEL,
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_LOCAL_ONLY,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    GEMINI_MODELS,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)


class InvestmentAgentConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Ermöglicht die Einrichtung über Einstellungen -> Geräte & Dienste."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> InvestmentAgentOptionsFlow:
        return InvestmentAgentOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            return self.async_create_entry(
                title="Investment-Agent V16.38",
                data=user_input,
            )

        default_webhook = f"inv_v1638_{secrets.token_hex(12)}"
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL_MINUTES
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL_MINUTES, max=MAX_SCAN_INTERVAL_MINUTES),
                ),
                vol.Required(CONF_WEBHOOK_ID, default=default_webhook): str,
                vol.Required(CONF_WEBHOOK_LOCAL_ONLY, default=False): bool,
                vol.Optional(CONF_GEMINI_API_KEY, default=""): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(CONF_GEMINI_MODEL, default=DEFAULT_GEMINI_MODEL): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=GEMINI_MODELS, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional(CONF_AI_SCHEDULE, default=AI_SCHEDULE_MARKET_HOURLY): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=AI_SCHEDULES, translation_key="ai_schedule")
                ),
                vol.Optional(CONF_AI_GOOGLE_SEARCH, default=True): bool,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)


class InvestmentAgentOptionsFlow(config_entries.OptionsFlow):
    """Konfigurieren-Dialog direkt in Home Assistant (für Gemini API-Key, Modell & Takt)."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = {**self._entry.data, **self._entry.options}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=int(current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES)),
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL_MINUTES, max=MAX_SCAN_INTERVAL_MINUTES),
                ),
                vol.Optional(
                    CONF_GEMINI_API_KEY,
                    default=str(current.get(CONF_GEMINI_API_KEY, "")),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_GEMINI_MODEL,
                    default=str(current.get(CONF_GEMINI_MODEL, DEFAULT_GEMINI_MODEL)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=GEMINI_MODELS,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                        custom_value=True,
                    )
                ),
                vol.Required(
                    CONF_AI_SCHEDULE,
                    default=str(current.get(CONF_AI_SCHEDULE, AI_SCHEDULE_MARKET_HOURLY)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=AI_SCHEDULES,
                        translation_key="ai_schedule",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_AI_GOOGLE_SEARCH,
                    default=bool(current.get(CONF_AI_GOOGLE_SEARCH, True)),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
