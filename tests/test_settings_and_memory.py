# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for memory optimization utilities and Settings Center redesign."""
from array import array
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from everything_search import NtfsFileIndexEngine, _NTFS_ROOT_FRN, _VolumeIndex, search_volumes
from icon_extractor import ShortcutIconLoader
from settings_dialog import AuroraSettingsWindow, SegmentedPillControl, ThemeSwatchCard
from win32_utils import get_process_memory_mb, trim_process_working_set


class _FakeClockWidget:
    def _set_enabled(self, _v):
        pass

    def _set_style(self, _v):
        pass

    def _set_scale(self, _v):
        pass

    def _set_24h(self, _v):
        pass

    def _set_seconds(self, _v):
        pass

    def _set_locked(self, _v):
        pass

    def _set_click_through(self, _v):
        pass

    def _reset_top_right(self):
        pass


class _FakeTaskbarEngine:
    def _set_mode(self, _v):
        pass

    def _set_max_win_acrylic(self, _v):
        pass

    def _set_show_line(self, _v):
        pass


class _FakeSpotlight:
    def toggle_spotlight(self):
        pass


class _FakeUpdateChecker(QObject):
    checkStarted = Signal()
    checkFinished = Signal()

    def check(self):
        pass


class _FakeController(QObject):
    stateChanged = Signal()

    def __init__(self, tmp_dir: Path):
        super().__init__()
        self.visible_state = True
        self.double_click_hide = True
        self.lock_positions = False
        self.smart_guides_enabled = True
        self.show_media_capsule = True
        self.show_weather_widget = True
        self.show_memo = False
        self.show_mouse_battery_tray = True
        self.theme_key = "aurora"
        self.opacity_key = "standard"
        self.weather_cfg = {"city": "武汉", "lat": 30.58, "lon": 114.27}
        self.clock_cfg = {
            "enabled": True,
            "style": "aurora_calligraphy",
            "scale": 1.15,
            "use_24h": True,
            "show_seconds": False,
            "locked": False,
            "click_through": False,
        }
        self.taskbar_cfg = {"mode": "clear", "max_win_acrylic": True, "show_line": False}
        self.hotkeys_cfg = {
            "double_ctrl_spotlight": True,
            "spotlight": "Alt+S",
            "file_search": "Alt+F",
            "toggle_cards": "Alt+~",
            "toggle_desktop_icons": "Ctrl+1",
            "toggle_memo": "Alt+M",
            "settings": "Alt+,",
        }
        self.hotkey_status = {k: True for k in self.hotkeys_cfg if k != "double_ctrl_spotlight"}
        self.layout_presets = {"测试预设": {}}
        self.partitions = [
            {"key": "AI_CAPSULE", "title": "AI 悬浮胶囊栏", "folder": "01_AI", "kind": "bar", "badge": "AI"},
            {"key": "RESEARCH_DEV", "title": "RESEARCH & DEV", "folder": "02_RD", "kind": "card"},
        ]
        self._sample_file = tmp_dir / "SampleApp.txt"
        self._sample_file.write_text("hi", encoding="utf-8")
        self.icon_loader = ShortcutIconLoader()
        self.clock_widget = _FakeClockWidget()
        self.taskbar_engine = _FakeTaskbarEngine()
        self.spotlight = _FakeSpotlight()
        self.weather_widget = None
        self.update_checker = _FakeUpdateChecker()
        self.closed_notified = False
        self.optimized_called = False

    def are_desktop_icons_hidden(self) -> bool:
        return True

    def is_autorun_enabled(self) -> bool:
        return False

    def get_builtin_layout_presets(self):
        return [("left_golden", "默认")]

    def get_partition_items(self, key: str):
        return [self._sample_file] if key == "RESEARCH_DEV" else []

    def is_partition_pinned(self, _key: str) -> bool:
        return False

    def get_memory_stats_mb(self):
        return (42.5, 28.0)

    def optimize_memory(self):
        self.optimized_called = True
        return (26.0, 18.0)

    def _on_settings_closed(self):
        self.closed_notified = True

    def toggle_file_search(self):
        pass

    def toggle_all_visibility(self):
        self.visible_state = not self.visible_state

    def set_aurora_theme(self, key: str):
        self.theme_key = key

    def set_glass_opacity(self, key: str):
        self.opacity_key = key

    def open_data_root(self):
        pass

    def quit_app(self):
        pass


class TestMemoryOptimizations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_win32_memory_stats_and_trim(self):
        ws, priv = get_process_memory_mb()
        self.assertGreater(ws, 0.0)
        self.assertGreater(priv, 0.0)
        ws2, priv2 = trim_process_working_set(run_gc=True)
        self.assertGreater(ws2, 0.0)
        self.assertGreater(priv2, 0.0)

    def test_volume_index_compact_storage_and_release(self):
        vol = _VolumeIndex(drive_letter="D", root_path="D:\\")
        self.assertIsInstance(vol.parents, array)
        self.assertIsInstance(vol.is_dirs, bytearray)
        vol.names.append("report.pdf")
        vol.names_lower.append("report.pdf")
        vol.parents.append(_NTFS_ROOT_FRN)
        vol.is_dirs.append(False)

        tot, items = search_volumes([vol], "report", max_results=5)
        self.assertEqual(tot, 1)
        self.assertIs(items[0].is_folder, False)

        eng = NtfsFileIndexEngine()
        eng._volumes = [vol]
        eng._started = True
        eng._status = "ready"
        eng.release_index()
        self.assertEqual(eng.status(), "idle")
        self.assertEqual(eng.total_indexed(), 0)
        self.assertEqual(len(vol), 0)

    def test_icon_loader_lru_cache_bound(self):
        loader = ShortcutIconLoader()
        for i in range(ShortcutIconLoader.MAX_MEM_CACHE + 25):
            loader._put_mem_cache(f"k_{i}", QPixmap(4, 4))
        self.assertEqual(len(loader._mem_cache), ShortcutIconLoader.MAX_MEM_CACHE)
        self.assertNotIn("k_0", loader._mem_cache)
        self.assertIn(f"k_{ShortcutIconLoader.MAX_MEM_CACHE + 24}", loader._mem_cache)
        loader.trim_mem_cache()
        self.assertEqual(len(loader._mem_cache), 0)


class TestSettingsCenterRedesign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_six_pages_render_and_close_cleans_up(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = _FakeController(Path(td))
            win = AuroraSettingsWindow(ctrl)
            try:
                self.assertEqual(win.stack.count(), 6)
                self.assertTrue(win._icons_dirty)
                for key in ("general", "widgets", "groups", "icons", "hotkeys", "appearance"):
                    win.navigate_to(key)
                    if key == "icons":
                        self.assertFalse(win._icons_dirty)
                    pm = win.grab()
                    self.assertFalse(pm.isNull())
                self.assertGreater(win.item_list.count(), 0)

                # Exercise SegmentedPillControl & ThemeSwatchCard
                self.assertIsInstance(win.seg_opacity, SegmentedPillControl)
                self.assertIsInstance(win._theme_cards["aurora"], ThemeSwatchCard)
                win._theme_cards["glacier"].click()
                self.assertEqual(ctrl.theme_key, "glacier")

                win._on_optimize_memory()
                self.assertTrue(ctrl.optimized_called)
            finally:
                win.close()
            self.assertTrue(ctrl.closed_notified)


if __name__ == "__main__":
    unittest.main()
