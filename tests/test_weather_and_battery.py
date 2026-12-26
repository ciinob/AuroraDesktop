# -*- coding: utf-8 -*-
"""Unit & headless Qt smoke tests for AuroraWeatherWidget and MouseBatteryTaskbarWidget."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication

import battery_widget
import taskbar_engine
from battery_widget import (
    MouseBatteryInfo,
    MouseBatteryTaskbarWidget,
    read_mouse_battery,
)
from win32_utils import (
    is_rect_covering_monitor,
    is_taskbar_autohide_work_area,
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

    def test_fullscreen_geometry_and_autohide_helpers(self):
        primary = (0, 0, 2560, 1440)
        self.assertTrue(is_rect_covering_monitor((0, 0, 2560, 1440), primary))
        self.assertTrue(is_rect_covering_monitor((1, 2, 2559, 1439), primary, tolerance=2))
        # Normal maximized window leaves 48px taskbar at bottom
        self.assertFalse(is_rect_covering_monitor((0, 0, 2560, 1392), primary))
        # Secondary monitor does not cover primary monitor
        self.assertFalse(is_rect_covering_monitor((2560, -160, 5120, 1440), primary))

        self.assertFalse(is_taskbar_autohide_work_area(primary, (0, 0, 2560, 1392)))
        self.assertTrue(is_taskbar_autohide_work_area(primary, (0, 0, 2560, 1440)))

    def test_mouse_battery_hides_on_fullscreen(self):
        b = MouseBatteryTaskbarWidget()
        try:
            b._active = True
            with mock.patch.object(
                battery_widget, "_get_taskbar_and_notify_rects", return_value=(None, None, True, 0)
            ), mock.patch.object(battery_widget, "_is_foreground_fullscreen", return_value=False):
                b._sync_position_and_visibility()
                self.assertTrue(b.isVisible())

            with mock.patch.object(
                battery_widget, "_get_taskbar_and_notify_rects", return_value=(None, None, True, 0)
            ), mock.patch.object(battery_widget, "_is_foreground_fullscreen", return_value=True):
                b._sync_position_and_visibility()
                self.assertFalse(b.isVisible())
        finally:
            b.shutdown()

    def test_tap_dll_updates_on_same_size_content_change(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            assets = root / "assets"
            assets.mkdir()
            bundled = assets / "AuroraTaskbarTAP.dll"
            persistent = root / "cache" / "AuroraTaskbarTAP_v4.dll"
            persistent.parent.mkdir()
            stale = persistent.parent / "AuroraTaskbarTAP_v3.dll"

            bundled.write_bytes(b"AAAA_NEW_BUILD_01")
            persistent.write_bytes(b"BBBB_OLD_BUILD_01")
            stale.write_bytes(b"LEGACY_DLL")
            self.assertEqual(bundled.stat().st_size, persistent.stat().st_size)

            dummy = taskbar_engine.TaskbarTransparencyEngine.__new__(taskbar_engine.TaskbarTransparencyEngine)
            with mock.patch.object(taskbar_engine, "ASSETS_DIR", assets), mock.patch.object(
                taskbar_engine, "PERSISTENT_TAP_DLL", persistent
            ), mock.patch.object(taskbar_engine.subprocess, "run"):
                dummy._ensure_persistent_tap_dll()

            self.assertEqual(persistent.read_bytes(), b"AAAA_NEW_BUILD_01")
            self.assertFalse(stale.exists())

    def test_per_monitor_taskbar_modes_and_shared_memory_v2(self):
        import io
        import struct

        class _FakeShm:
            def __init__(self, size: int):
                self.buf = io.BytesIO(b"\x00" * size)

            def seek(self, pos: int):
                self.buf.seek(pos)

            def write(self, data: bytes):
                return self.buf.write(data)

            def flush(self):
                pass

            def raw(self) -> bytes:
                return self.buf.getvalue()

        eng = taskbar_engine.TaskbarTransparencyEngine.__new__(taskbar_engine.TaskbarTransparencyEngine)
        eng.cfg = {
            "enabled": True,
            "mode": "clear",
            "show_line": False,
            "max_win_acrylic": True,
            "per_monitor_max": True,
        }
        eng._own_hwnds_provider = lambda: set()
        eng._version = 10
        eng._shm = _FakeShm(taskbar_engine.SHARED_MEM_SIZE)
        eng._last_shared_modes = None
        eng._last_win32_modes = {}
        eng._maximized_monitors = set()
        eng._maximized_active = False

        tray_windows = (
            (0x1016C, 0x200A5, True),   # Primary taskbar
            (0x10188, 0x200BB, False),  # Secondary taskbar
        )

        # 1. Primary maximized, secondary idle -> ONLY primary opaque, secondary stays clear
        modes = eng._compute_tray_modes(tray_windows, {0x200A5})
        self.assertEqual(modes, ((0x1016C, "max_frosted"), (0x10188, "clear")))

        # 2. Secondary maximized, primary idle -> ONLY secondary opaque, primary stays clear
        modes_sec = eng._compute_tray_modes(tray_windows, {0x200BB})
        self.assertEqual(modes_sec, ((0x1016C, "clear"), (0x10188, "max_frosted")))

        # 3. Both idle -> both clear
        self.assertEqual(
            eng._compute_tray_modes(tray_windows, set()),
            ((0x1016C, "clear"), (0x10188, "clear")),
        )

        # 4. Both maximized -> both max_frosted
        self.assertEqual(
            eng._compute_tray_modes(tray_windows, {0x200A5, 0x200BB}),
            ((0x1016C, "max_frosted"), (0x10188, "max_frosted")),
        )

        # 5. Legacy synced mode (per_monitor_max=False): primary drives both
        eng.cfg["per_monitor_max"] = False
        self.assertEqual(
            eng._compute_tray_modes(tray_windows, {0x200A5}),
            ((0x1016C, "max_frosted"), (0x10188, "max_frosted")),
        )
        self.assertEqual(
            eng._compute_tray_modes(tray_windows, {0x200BB}),
            ((0x1016C, "clear"), (0x10188, "clear")),
        )

        # 6. Verify v2 shared memory binary layout for primary=opaque, secondary=clear
        eng.cfg["per_monitor_max"] = True
        eng._write_shared_state(modes)
        raw = eng._shm.raw()
        self.assertEqual(len(raw), taskbar_engine.SHARED_MEM_SIZE)
        ver, default_mode, show_line, entry_count = struct.unpack_from("<IIII", raw, 0)
        self.assertEqual(ver, 11)
        self.assertEqual(default_mode, 0)  # Clear fallback
        self.assertEqual(show_line, 0)
        self.assertEqual(entry_count, 2)
        h0, m0, _ = struct.unpack_from("<QII", raw, 16)
        h1, m1, _ = struct.unpack_from("<QII", raw, 32)
        self.assertEqual((h0, m0), (0x1016C, 3))  # Primary opaque (System Default)
        self.assertEqual((h1, m1), (0x10188, 0))  # Secondary clear

        # 7. Verify _sync_taskbars skips primary Win32 backdrop while primary is fullscreen,
        #    but still updates secondary Win32 backdrop and writes shared state
        applied_batches = []
        with mock.patch.object(taskbar_engine, "_collect_tray_windows", return_value=tray_windows), mock.patch.object(
            taskbar_engine, "get_maximized_app_monitors", return_value={0x200A5}
        ), mock.patch.object(
            taskbar_engine, "is_fullscreen_app_on_primary_monitor", return_value=True
        ), mock.patch.object(
            taskbar_engine, "apply_win32_taskbar_backdrops", side_effect=lambda b, force_reset_blur=False: applied_batches.append(list(b))
        ):
            eng._sync_taskbars(force_all=False, force_reset_blur=False)

        self.assertEqual(applied_batches, [[(0x10188, "clear")]])
        self.assertTrue(eng._maximized_active)
        self.assertEqual(eng._effective_mode_key(), "max_frosted")


if __name__ == "__main__":
    unittest.main()
