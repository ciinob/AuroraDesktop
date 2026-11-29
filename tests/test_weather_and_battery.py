# -*- coding: utf-8 -*-
"""Unit & headless Qt smoke tests for AuroraWeatherWidget and MouseBatteryTaskbarWidget."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication

from battery_widget import (
    MouseBatteryInfo,
    MouseBatteryTaskbarWidget,
    read_mouse_battery,
)
from weather_widget import (
    AuroraWeatherWidget,
    HourlyPoint,
    WeatherData,
    cn_text_to_wmo_code,
    fetch_cma_weather,
    load_weather_cache,
    save_weather_cache,
    search_cities_cma,
    wmo_code_to_cn_and_kind,
)


class TestWeatherAndMouseBatteryHelpers(unittest.TestCase):
    def test_wmo_code_mappings(self):
        self.assertEqual(wmo_code_to_cn_and_kind(0, True), ("晴", "sun"))
        self.assertEqual(wmo_code_to_cn_and_kind(0, False), ("晴", "moon"))
        self.assertEqual(wmo_code_to_cn_and_kind(2, True), ("多云", "partly"))
        self.assertEqual(wmo_code_to_cn_and_kind(3, True), ("阴", "cloud"))
        self.assertEqual(wmo_code_to_cn_and_kind(61, True), ("小雨", "rain"))
        self.assertEqual(wmo_code_to_cn_and_kind(73, True), ("雪", "snow"))
        self.assertEqual(wmo_code_to_cn_and_kind(95, True), ("雷阵雨", "storm"))
        self.assertEqual(cn_text_to_wmo_code("雷阵雨"), 95)
        self.assertEqual(cn_text_to_wmo_code("多云"), 1)

    def test_cma_direct_city_search_and_weather(self):
        rows = search_cities_cma("黄石")
        self.assertTrue(len(rows) >= 1)
        self.assertEqual(rows[0]["name"], "黄石")
        self.assertEqual(rows[0]["station_id"], "58407")

        wd = fetch_cma_weather("黄石", station_id="58407")
        self.assertTrue(wd.updated_ok)
        self.assertIsNotNone(wd.temp)
        self.assertEqual(len(wd.hourly), 6)
        self.assertEqual(wd.hourly[0].label, "现在")

    def test_weather_cache_roundtrip_and_expiry(self):
        with tempfile.TemporaryDirectory() as td:
            cache_file = Path(td) / "weather_cache.json"
            sample = WeatherData(
                city="黄石",
                temp=18,
                high=21,
                low=9,
                wmo_code=1,
                is_day=True,
                condition="多云",
                hourly=(HourlyPoint("现在", 18, 1, True),),
                updated_ok=True,
            )
            save_weather_cache(sample, path=cache_file)
            loaded = load_weather_cache("黄石", path=cache_file)
            self.assertIsNotNone(loaded)
            self.assertTrue(loaded.is_cached)
            self.assertEqual(loaded.temp, 18)
            self.assertEqual(loaded.condition, "多云")
            self.assertEqual(len(loaded.hourly), 1)
            self.assertIsNone(load_weather_cache("北京", path=cache_file))
            self.assertIsNone(load_weather_cache("黄石", max_age_sec=-1.0, path=cache_file))

    def test_read_mouse_battery_safe(self):
        info = read_mouse_battery()
        self.assertIsInstance(info, MouseBatteryInfo)
        if info.percent is not None:
            self.assertGreaterEqual(info.percent, 0)
            self.assertLessEqual(info.percent, 100)


class TestWeatherAndTaskbarBatteryQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_weather_widget_headless_render(self):
        w = AuroraWeatherWidget({"city": "北京", "lat": 39.9075, "lon": 116.39723})
        try:
            data = WeatherData(
                city="北京",
                temp=21,
                high=23,
                low=12,
                wmo_code=0,
                is_day=True,
                condition="晴",
                hourly=(
                    HourlyPoint("现在", 21, 0, True),
                    HourlyPoint("14时", 22, 0, True),
                    HourlyPoint("15时", 23, 1, True),
                    HourlyPoint("16时", 21, 2, True),
                    HourlyPoint("17时", 19, 0, True, is_sunset=True),
                    HourlyPoint("18时", 16, 0, False),
                ),
                updated_ok=True,
            )
            w.set_weather_data(data)
            pm = w.grab()
            self.assertFalse(pm.isNull())
            self.assertEqual(pm.size().width(), AuroraWeatherWidget.CARD_WIDTH)
            self.assertEqual(pm.size().height(), AuroraWeatherWidget.CARD_HEIGHT)
        finally:
            w.shutdown()
            w.close()

    def test_weather_widget_offline_retry_schedule(self):
        w = AuroraWeatherWidget({"city": "黄石", "lat": 30.247, "lon": 115.048, "station_id": "58407"})
        try:
            w._retry_timer.stop()
            w._retry_attempt = 0

            w._on_weather_fetched(WeatherData(city="黄石", condition="待联网", updated_ok=False, error="timeout"))
            self.assertTrue(w._retry_timer.isActive())
            self.assertEqual(w._retry_timer.interval(), 10_000)
            self.assertEqual(w._retry_attempt, 1)

            w._on_weather_fetched(WeatherData(city="黄石", condition="待联网", updated_ok=False, error="timeout"))
            self.assertTrue(w._retry_timer.isActive())
            self.assertEqual(w._retry_timer.interval(), 15_000)
            self.assertEqual(w._retry_attempt, 2)

            w._on_weather_fetched(
                WeatherData(
                    city="黄石",
                    temp=19,
                    high=22,
                    low=10,
                    condition="晴",
                    updated_ok=True,
                    is_cached=True,
                )
            )
            self.assertFalse(w._retry_timer.isActive())
            self.assertEqual(w._retry_attempt, 0)
        finally:
            w.shutdown()
            w.close()

    def test_mouse_battery_taskbar_badge_render(self):
        b = MouseBatteryTaskbarWidget()
        try:
            for pct, ch, light in (
                (100, True, True),
                (48, False, True),
                (25, False, False),
                (15, False, True),
                (None, False, False),
            ):
                b.set_battery_info(
                    MouseBatteryInfo(name="Logitech PRO X", percent=pct, charging=ch, source="G HUB"),
                    light_mode=light,
                )
                pm = b.grab()
                self.assertFalse(pm.isNull())
                self.assertEqual(pm.size().width(), MouseBatteryTaskbarWidget.BADGE_W)
                self.assertEqual(pm.size().height(), MouseBatteryTaskbarWidget.BADGE_H)
        finally:
            b.shutdown()


if __name__ == "__main__":
    unittest.main()
