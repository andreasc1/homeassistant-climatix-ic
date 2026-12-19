"""Offline tests for the optional Siemens air quality datapoints."""

from types import SimpleNamespace
import unittest

from custom_components.climatix_ic.const import DATAPOINTS, DOMAIN
from custom_components.climatix_ic.sensor import async_setup_entry


class AirQualityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = {"room_air_quality": 499.8, "room_air_quality_indication": 4}
        coordinator = SimpleNamespace(
            plants=[{"id": key} for key in ("both", "none", "rating")],
            data={
                "both": self.data,
                "none": {},
                "rating": {"room_air_quality_indication": 2},
            },
        )
        hass = SimpleNamespace(data={DOMAIN: {"test": coordinator}})
        entities = []
        await async_setup_entry(hass, SimpleNamespace(entry_id="test"), entities.extend)
        self.sensors = {entity.unique_id: entity for entity in entities}

    def test_optional_per_device(self):
        self.assertEqual(len(self.sensors), 5 * 3 + 3)
        self.assertIn("none_room_temperature", self.sensors)
        self.assertNotIn("none_room_air_quality_indication", self.sensors)
        self.assertNotIn("rating_room_air_quality", self.sensors)
        rating = self.sensors["rating_room_air_quality_indication"]
        self.assertEqual(rating.native_value, "poor")

    def test_measurement(self):
        self.assertEqual(DATAPOINTS["room_air_quality"], "1!0020000CD000055")
        sensor = self.sensors["both_room_air_quality"]
        self.assertEqual(sensor.native_value, 499.8)
        self.assertEqual(sensor.native_unit_of_measurement, "ppm")
        self.assertIsNone(sensor.device_class)
        self.data["room_air_quality"] = 0
        self.assertEqual(sensor.native_value, 0)
        del self.data["room_air_quality"]
        self.assertIsNone(sensor.native_value)

    def test_indication(self):
        self.assertEqual(DATAPOINTS["room_air_quality_indication"], "1!013000074000055")
        sensor = self.sensors["both_room_air_quality_indication"]
        for code, expected in [(2, "poor"), (3, "okay"), (4, "good")]:
            self.data["room_air_quality_indication"] = code
            self.assertEqual(sensor.native_value, expected)
        for code in (None, 0, 1, 5, -1):
            self.data["room_air_quality_indication"] = code
            self.assertIsNone(sensor.native_value)
