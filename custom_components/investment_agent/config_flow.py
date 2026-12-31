"""Config Flow für die UI-Einrichtung von Investment-Agent V16.38 in Home Assistant."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol

from homeassistant import config_entries

from .const import (
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_ID,
    CONF_WEBHOOK_LOCAL_ONLY,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)


class InvestmentAgentConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Ermöglicht die Einrichtung über Einstellungen -> Geräte & Dienste."""

    VERSION = 1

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
                # Nabu Casa / externer Zugriff -> Standardmäßig false
                vol.Required(CONF_WEBHOOK_LOCAL_ONLY, default=False): bool,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
