"""Offline regression tests. Run with Home Assistant installed."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.climatix_ic.const import HEATING_SETPOINTS
from custom_components.climatix_ic.coordinator import (
    ClimatixApiError,
    ClimatixDataUpdateCoordinator,
)
from custom_components.climatix_ic.number import HeatingSetpoint


class HeatingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = {
            "comfort": 21,
            "economy": 19,
            "unoccupied": 15,
            "protection": 10,
            "maximum": 30,
            "_bounds": {key: (0, 50) for key in HEATING_SETPOINTS},
        }
        self.co = SimpleNamespace(
            data={"one": self.data},
            last_update_success=True,
            async_refresh=AsyncMock(),
            async_set_value=AsyncMock(),
        )
        self.entities = {
            key: HeatingSetpoint(self.co, {"id": "one"}, key, asyncio.Lock())
            for key in HEATING_SETPOINTS
        }

    def test_dynamic_limits(self):
        for key in ("comfort", "economy", "unoccupied"):
            self.assertEqual(self.entities[key].native_min_value, 10.5)
            self.assertEqual(self.entities[key].native_max_value, 30)
        self.assertEqual(self.entities["maximum"].native_min_value, 21)
        self.assertEqual(self.entities["protection"].native_max_value, 14.5)
        self.data["comfort"] = 22
        self.assertEqual(self.entities["maximum"].native_min_value, 22)

    async def test_invalid_values_never_written(self):
        for key, value in [
            ("comfort", 10), ("economy", 30.5), ("unoccupied", 12.25),
            ("maximum", 20), ("protection", 15), ("comfort", float("nan")),
        ]:
            with self.assertRaises(ServiceValidationError):
                await self.entities[key].async_set_native_value(value)
        self.co.async_set_value.assert_not_awaited()

    async def test_missing_dependency(self):
        del self.data["maximum"]
        with self.assertRaises(HomeAssistantError):
            await self.entities["comfort"].async_set_native_value(20)
        self.co.async_set_value.assert_not_awaited()

    @patch("custom_components.climatix_ic.number.asyncio.sleep", new_callable=AsyncMock)
    async def test_each_write_and_readback(self, sleep):
        for key, value in [
            ("comfort", 22), ("economy", 18), ("unoccupied", 14),
            ("maximum", 31), ("protection", 11),
        ]:
            async def write(plant, suffix, target):
                self.data[key] = target

            self.co.async_set_value.side_effect = write
            await self.entities[key].async_set_native_value(value)
            self.co.async_set_value.assert_awaited_with("one", HEATING_SETPOINTS[key], value)
        self.assertEqual(self.co.async_refresh.await_count, 10)

    @patch("custom_components.climatix_ic.number.asyncio.sleep", new_callable=AsyncMock)
    async def test_unconfirmed_write(self, sleep):
        with self.assertRaises(HomeAssistantError):
            await self.entities["comfort"].async_set_native_value(22)
        self.co.async_set_value.assert_awaited_once()
        self.assertEqual(self.entities["comfort"].native_value, 21)

    async def test_optional_discovery(self):
        point = f"one;{HEATING_SETPOINTS['comfort']}"
        co = SimpleNamespace(
            plants=[{"id": "one", "model": "RDS110"}, {"id": "two", "model": "RDS120"}],
            heating_settings={},
            _api_get=AsyncMock(side_effect=[
                {"values": {point: {"write": True, "resolution": 0.5}}},
                ClimatixApiError(), {}, {}, {},
            ]),
        )
        await ClimatixDataUpdateCoordinator._discover_heating_settings(co)
        self.assertEqual(co.heating_settings, {"one": {"comfort"}})

    async def test_stale_data(self):
        self.co.last_update_success = False
        with self.assertRaises(HomeAssistantError):
            await self.entities["maximum"].async_set_native_value(32)
        self.co.async_set_value.assert_not_awaited()

    async def test_noop_preserves_existing_priority(self):
        await self.entities["comfort"].async_set_native_value(21)
        self.co.async_set_value.assert_not_awaited()
