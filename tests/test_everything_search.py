# -*- coding: utf-8 -*-
"""Unit, live NTFS MFT, & headless Qt tests for built-in file search."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication

from everything_search import (
    AuroraFileSearchOverlay,
    EverythingItem,
    _NTFS_ROOT_FRN,
    _VolumeIndex,
    _enum_ntfs_volume,
    list_fixed_ntfs_drives,
    search_volumes,
)
from icon_extractor import ShortcutIconLoader
from widgets import make_apple_font


def _build_synthetic_volume() -> _VolumeIndex:
    vol = _VolumeIndex(
        drive_letter="D",
        root_path="D:\\",
        is_ntfs=True,
        dirs={
            10: (_NTFS_ROOT_FRN, "Desktop"),
            11: (10, "Reports"),
            12: (_NTFS_ROOT_FRN, "Windows"),
            13: (12, "WinSxS"),
        },
    )
    entries = [
        ("Desktop", _NTFS_ROOT_FRN, True),
        ("Reports", 10, True),
        ("Quarterly Report 2026.pdf", 11, False),
        ("AuroraDesktop.exe", _NTFS_ROOT_FRN, False),
        ("quarterly_notes.txt", 11, False),
        ("quarterly_cache.tmp", 13, False),
    ]
    for name, parent_frn, is_dir in entries:
        vol.names.append(name)
        vol.names_lower.append(name.lower())
        vol.parents.append(parent_frn)
        vol.is_dirs.append(is_dir)
    return vol


class TestNtfsSearchEngine(unittest.TestCase):
    def test_resolve_dir_and_cycle_guard(self):
        vol = _build_synthetic_volume()
        self.assertEqual(vol.resolve_dir(_NTFS_ROOT_FRN), "D:\\")
        self.assertEqual(vol.resolve_dir(11), r"D:\Desktop\Reports")

        # Cycle guard: 90 -> 91 -> 90 must terminate cleanly
        vol.dirs[90] = (91, "loopA")
        vol.dirs[91] = (90, "loopB")
        resolved = vol.resolve_dir(90)
        self.assertTrue(resolved.startswith("D:\\"))

    def test_multi_term_wildcard_and_ranking(self):
        vol = _build_synthetic_volume()

        tot, items = search_volumes([vol], "quarterly *.pdf", max_results=10)
        self.assertEqual(tot, 1)
        self.assertEqual(items[0].name, "Quarterly Report 2026.pdf")
        self.assertEqual(items[0].folder, r"D:\Desktop\Reports")

        # Exact match ranks first
        tot_exe, items_exe = search_volumes([vol], "auroradesktop.exe", max_results=10)
        self.assertEqual(tot_exe, 1)
        self.assertEqual(items_exe[0].name, "AuroraDesktop.exe")

        # User/Desktop file ranks above Windows\WinSxS noise
        tot_q, items_q = search_volumes([vol], "quarterly", max_results=10)
        self.assertEqual(tot_q, 3)
        self.assertNotEqual(items_q[0].name, "quarterly_cache.tmp")

        # Path token query
        tot_p, items_p = search_volumes([vol], r"desktop\reports .pdf", max_results=10)
        self.assertEqual(tot_p, 1)
        self.assertEqual(items_p[0].name, "Quarterly Report 2026.pdf")

    def test_live_ntfs_mft_enumeration_and_fast_search(self):
        drives = list_fixed_ntfs_drives()
        if "D" not in drives:
            self.skipTest("No fixed D: NTFS volume in environment")
        t0 = time.perf_counter()
        vol = _enum_ntfs_volume("D")
        elapsed_idx = time.perf_counter() - t0
        if vol is None:
            self.skipTest("Raw NTFS volume handle requires elevated privileges")
        self.assertGreater(len(vol), 1000)
        self.assertLess(elapsed_idx, 3.0)

        t1 = time.perf_counter()
        tot, items = search_volumes([vol], "AuroraDesktop", max_results=10)
        elapsed_search = time.perf_counter() - t1
        self.assertGreater(tot, 0)
        self.assertLess(elapsed_search, 0.15)
        self.assertTrue(any("aurora" in it.name.lower() for it in items))


class TestAuroraFileSearchOverlayQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_headless_render_empty_and_results(self):
        from widgets import AURORA_THEMES

        loader = ShortcutIconLoader()
        ov = AuroraFileSearchOverlay(
            icon_loader=loader,
            launch_callback=lambda *_args: None,
            open_loc_callback=lambda *_args: None,
            font_maker=make_apple_font,
            theme_provider=lambda: AURORA_THEMES["aurora"][:3],
            switch_to_apps_callback=lambda: None,
        )
        try:
            pm_empty = ov.grab()
            self.assertFalse(pm_empty.isNull())

            ov._last_query = "Aurora"
            ov._on_results_ready(
                "Aurora",
                2,
                [
                    EverythingItem("AuroraDesktop-src", r"D:", Path(r"D:\AuroraDesktop-src"), True),
                    EverythingItem("AuroraDesktop.exe", r"D:\AuroraDesktop", Path(r"D:\AuroraDesktop\AuroraDesktop.exe"), False),
                ],
            )
            pm_res = ov.grab()
            self.assertFalse(pm_res.isNull())
            self.assertGreater(pm_res.size().height(), pm_empty.size().height())
        finally:
            ov.shutdown()
            ov.close()


if __name__ == "__main__":
    unittest.main()
