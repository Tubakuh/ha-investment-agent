"""Binary Sensor für akuten Handlungsbedarf (vorbereitet für spätere Push-Benachrichtigungen)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import InvestmentAgentCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Richtet den Alarm-Binary-Sensor ein."""
    coordinator: InvestmentAgentCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([InvestmentHandlungsbedarfAlarmSensor(coordinator, entry.entry_id)])


class InvestmentHandlungsbedarfAlarmSensor(
    CoordinatorEntity[InvestmentAgentCoordinator], BinarySensorEntity
):
    """Schaltet nur bei freigegebener Kauf-/Verkaufsempfehlung oder kritischer Warnung auf ON."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:bell-alert-outline"

    def __init__(self, coordinator: InvestmentAgentCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_handlungsbedarf_alarm"
        self._attr_name = "Investment-Agent Handlungsbedarf Alarm"

    @property
    def is_on(self) -> bool:
        d = self.coordinator.data or {}
        c = d.get("counts") or {}
        hb = d.get("handlungsbedarf") or {}
        return bool(
            int(c.get("verkaufen", 0)) > 0
            or int(c.get("kaufen", 0)) > 0
            or len(hb.get("limit_alarme") or []) > 0
            or d.get("notify_required", False)
        )
