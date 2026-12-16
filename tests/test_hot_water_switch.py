"""Isolated switch logic tests; no Home Assistant installation or cloud required.

Run with python -m unittest discover -s tests -v.
Home Assistant's entity classes and the coordinator are stubbed to exercise the
actual integration's switch and base-entity code without any network I/O.
"""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "climatix_ic"
PACKAGE = "_climatix_switch_test"


class CoordinatorEntity:
    """Minimal stand-in for Home Assistant's generic CoordinatorEntity."""

    def __class_getitem__(cls, item):
        return cls

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return True


class SwitchEntity:
    pass


def load_switch_module():
    """Load real const, entity and switch modules with isolated dependencies."""
    modules = {
        "homeassistant": ModuleType("homeassistant"),
        "homeassistant.components": ModuleType("homeassistant.components"),
        "homeassistant.components.switch": ModuleType("homeassistant.components.switch"),
        "homeassistant.config_entries": ModuleType("homeassistant.config_entries"),
        "homeassistant.core": ModuleType("homeassistant.core"),
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.device_registry": ModuleType("homeassistant.helpers.device_registry"),
        "homeassistant.helpers.entity_platform": ModuleType("homeassistant.helpers.entity_platform"),
        "homeassistant.helpers.update_coordinator": ModuleType("homeassistant.helpers.update_coordinator"),
        PACKAGE: ModuleType(PACKAGE),
        f"{PACKAGE}.coordinator": ModuleType(f"{PACKAGE}.coordinator"),
    }
    modules["homeassistant.components.switch"].SwitchEntity = SwitchEntity
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules[f"{PACKAGE}.coordinator"].ClimatixDataUpdateCoordinator = object
    modules[PACKAGE].__path__ = [str(SOURCE)]
    with patch.dict(sys.modules, modules):
        for name in ("const", "entity", "switch"):
            qualified = f"{PACKAGE}.{name}"
            spec = importlib.util.spec_from_file_location(qualified, SOURCE / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[qualified] = module
            spec.loader.exec_module(module)
        return sys.modules[f"{PACKAGE}.switch"]


SWITCH = load_switch_module()


class HotWaterSwitchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plant = {"id": "plant-test"}
        self.values = {}
        self.coordinator = SimpleNamespace(
            data={self.plant["id"]: self.values},
            plants=[self.plant],
            async_set_value=AsyncMock(),
            async_request_refresh=AsyncMock(),
        )
        self.water = SWITCH.ClimatixHotWaterSwitch(self.coordinator, self.plant)

    def test_effective_on_state(self):
        for value in (2, 2.0, "2", "2.0", " 2 "):
            with self.subTest(value=value):
                self.values["water_switch"] = value
                self.assertIs(self.water.is_on, True)

    def test_effective_off_state(self):
        for value in (1, 1.0, "1", "1.0", " 1 "):
            with self.subTest(value=value):
                self.values["water_switch"] = value
                self.assertIs(self.water.is_on, False)

    def test_unknown_state_is_not_reported_as_off_or_on(self):
        for value in (None, 0, "0", 3, 2.5, True, False, "", "invalid", {}, float("nan"), float("inf")):
            with self.subTest(value=value):
                self.values["water_switch"] = value
                self.assertIsNone(self.water.is_on)
        self.values.pop("water_switch")
        self.assertIsNone(self.water.is_on)

    def test_state_follows_poll_updates(self):
        for raw, expected in ((1, False), ("2", True), (1, False)):
            self.values["water_switch"] = raw
            self.assertIs(self.water.is_on, expected)

    async def test_manual_on_writes_two(self):
        await self.water.async_turn_on()
        self.coordinator.async_set_value.assert_awaited_once_with(
            "plant-test", SWITCH.DP_WATER_SWITCH, 2
        )
        self.coordinator.async_request_refresh.assert_awaited_once()

    async def test_manual_off_writes_one(self):
        await self.water.async_turn_off()
        self.coordinator.async_set_value.assert_awaited_once_with(
            "plant-test", SWITCH.DP_WATER_SWITCH, 1
        )
        self.coordinator.async_request_refresh.assert_awaited_once()

    async def test_failed_write_does_not_refresh_or_change_state(self):
        self.values["water_switch"] = 1
        self.coordinator.async_set_value.side_effect = RuntimeError("write failed")
        with self.assertRaises(RuntimeError):
            await self.water.async_turn_on()
        self.coordinator.async_request_refresh.assert_not_awaited()
        self.assertIs(self.water.is_on, False)

    async def test_setup_preserves_entities_and_unique_ids(self):
        add = Mock()
        hass = SimpleNamespace(data={SWITCH.DOMAIN: {"config": self.coordinator}})
        await SWITCH.async_setup_entry(hass, SimpleNamespace(entry_id="config"), add)
        entities = add.call_args.args[0]
        self.assertEqual(len(entities), 3)
        self.assertIsInstance(entities[1], SWITCH.ClimatixHotWaterSwitch)
        self.assertEqual(
            [entity._attr_unique_id for entity in entities],
            ["plant-test_thermostat_power", "plant-test_water_switch", "plant-test_heating_switch"],
        )
        self.assertEqual(entities[1]._attr_name, "Climatix Hot Water Heater")

    async def test_heating_behaviour_unchanged(self):
        heating = SWITCH.ClimatixZoneSwitch(
            self.coordinator, self.plant, data_key="heating_switch",
            name="Space Heating", dp_suffix=SWITCH.DP_HEATING_SWITCH, icon="mdi:radiator",
        )
        for raw, expected in ((1, True), (0, False), (5, False), (None, False)):
            self.values["heating_switch"] = raw
            self.assertIs(heating.is_on, expected)
        await heating.async_turn_on()
        await heating.async_turn_off()
        self.assertEqual(
            [call.args for call in self.coordinator.async_set_value.await_args_list],
            [("plant-test", SWITCH.DP_HEATING_SWITCH, 1), ("plant-test", SWITCH.DP_HEATING_SWITCH, 0)],
        )
        self.assertEqual(self.coordinator.async_request_refresh.await_count, 2)

    async def test_power_behaviour_unchanged(self):
        power = SWITCH.ClimatixPowerSwitch(self.coordinator, self.plant)
        for raw, expected in ((3, True), (1, False), (None, False)):
            self.values["operating_mode"] = raw
            self.assertIs(power.is_on, expected)
        await power.async_turn_on()
        await power.async_turn_off()
        self.assertEqual(
            [call.args for call in self.coordinator.async_set_value.await_args_list],
            [("plant-test", SWITCH.DP_OPERATING_MODE, 3), ("plant-test", SWITCH.DP_OPERATING_MODE, 1)],
        )
        self.assertEqual(self.coordinator.async_request_refresh.await_count, 2)


if __name__ == "__main__":
    unittest.main()
