"""Native RDS110 heating settings, separate from the current room target."""

from __future__ import annotations

import asyncio
import math
from typing import Any

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, HEATING_SETPOINTS
from .coordinator import ClimatixApiError, ClimatixDataUpdateCoordinator
from .entity import ClimatixEntity

_PROFILES = ("comfort", "economy", "unoccupied")
_STEP = 0.5


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Expose only confirmed writable settings on each thermostat."""
    coordinator: ClimatixDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    for plant in coordinator.plants:
        lock = asyncio.Lock()
        async_add_entities(
            HeatingSetpoint(coordinator, plant, key, lock)
            for key in HEATING_SETPOINTS
            if key in coordinator.heating_settings.get(plant["id"], ())
        )


class HeatingSetpoint(ClimatixEntity, NumberEntity):
    """Edit a persistent heating setpoint without switching operating modes."""

    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_step = _STEP
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: ClimatixDataUpdateCoordinator,
        plant: dict[str, Any],
        key: str,
        lock: asyncio.Lock,
    ) -> None:
        super().__init__(coordinator, plant)
        self._key = key
        self._lock = lock
        self._attr_unique_id = f"{self._plant_id}_heating_{key}"
        self._attr_name = f"Climatix {key.title()} Heating Setpoint"

    @property
    def native_value(self) -> float | None:
        return self._plant_data.get(self._key)

    def _limits(self) -> tuple[float, float] | None:
        """Keep all profiles above protection and at or below the maximum."""
        data = self._plant_data
        bounds = data.get("_bounds", {}).get(self._key)
        if not bounds or self.native_value is None:
            return None
        low, high = bounds
        if self._key in _PROFILES:
            if data.get("protection") is None or data.get("maximum") is None:
                return None
            low = max(low, data["protection"] + _STEP)
            high = min(high, data["maximum"])
        else:
            if any(data.get(key) is None for key in _PROFILES):
                return None
            profiles = [data[key] for key in _PROFILES]
            if self._key == "maximum":
                low = max(low, max(profiles))
            else:
                high = min(high, min(profiles) - _STEP)
        return (low, high) if low <= high else None

    @property
    def available(self) -> bool:
        return super().available and self._limits() is not None

    @property
    def native_min_value(self) -> float:
        return (self._limits() or (0, 0))[0]

    @property
    def native_max_value(self) -> float:
        return (self._limits() or (0, 0))[1]

    async def async_set_native_value(self, value: float) -> None:
        """Serialize dependent changes and confirm the cloud's actual value."""
        async with self._lock:
            await self.coordinator.async_refresh()
            limits = self._limits()
            if not self.coordinator.last_update_success or limits is None:
                raise HomeAssistantError("Heating settings are unavailable")
            if (
                not math.isfinite(value)
                or not limits[0] <= value <= limits[1]
                or value % _STEP
            ):
                raise ServiceValidationError(
                    f"Expected {limits[0]} to {limits[1]} °C in {_STEP} °C steps"
                )
            if self.native_value == value:
                return
            try:
                await self.coordinator.async_set_value(
                    self._plant_id, HEATING_SETPOINTS[self._key], value
                )
            except ClimatixApiError as err:
                raise HomeAssistantError("Could not update heating setpoint") from err
            for delay in (1, 2, 4):
                await asyncio.sleep(delay)
                await self.coordinator.async_refresh()
                if self.coordinator.last_update_success and self.native_value == value:
                    return
            raise HomeAssistantError("Siemens did not confirm the requested setpoint")
