# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for Aurora Volume Mixer (EarTrumpet integration)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication

from audio_engine import (
    AudioDeviceInfo,
    AudioServiceWorker,
    AudioSessionInfo,
    AudioSnapshot,
    FORM_DIGITAL_DISPLAY,
    FORM_HEADSET,
    FORM_SPEAKERS,
    SYSTEM_SOUNDS_KEY,
    WindowsAudioEngine,
    build_session_group_key,
    format_policy_endpoint_id,
    parse_device_display_parts,
    resolve_indirect_string,
)
from volume_mixer import (
    AudioIconCache,
    AuroraVolumeMixerFlyout,
    AuroraVolumeMixerManager,
    _AUDIO_TRAY_UID,
    _NOTIFYICONDATAW,
    _NOTIFYICONIDENTIFIER,
    compute_flyout_geometry,
    compute_flyout_slide_offset,
    render_tray_icon,
)


def _make_sample_snapshot() -> AudioSnapshot:
    s_sys = AudioSessionInfo(
        group_key=SYSTEM_SOUNDS_KEY,
        session_ids=("sys",),
        pids=(),
        display_name="系统声音",
        exe_path="",
        icon_path="",
        volume=1.0,
        muted=False,
        peak=0.0,
        is_active=False,
        is_system_sounds=True,
        device_id="dev_1",
    )
    s_app1 = AudioSessionInfo(
        group_key="exe:c:\\app\\cloudmusic.exe",
        session_ids=("s1", "s2"),
        pids=(1001,),
        display_name="网易云音乐",
        exe_path="",
        icon_path="",
        volume=0.68,
        muted=False,
        peak=0.45,
        is_active=True,
        is_system_sounds=False,
        device_id="dev_1",
    )
    s_app2 = AudioSessionInfo(
        group_key="exe:c:\\app\\chrome.exe",
        session_ids=("s3",),
        pids=(2002,),
        display_name="Google Chrome",
        exe_path="",
        icon_path="",
        volume=0.35,
        muted=True,
        peak=0.0,
        is_active=False,
        is_system_sounds=False,
        device_id="dev_1",
    )
    d1 = AudioDeviceInfo(
        device_id="dev_1",
        friendly_name="扬声器 (INZONE H9 II - Game)",
        short_name="INZONE H9 II - Game",
        device_desc="扬声器",
        icon_path="",
        form_factor=FORM_SPEAKERS,
        volume=0.42,
        muted=False,
        peak=0.32,
        is_default=True,
        is_default_comm=False,
        sessions=(s_sys, s_app2, s_app1),
    )
    d2 = AudioDeviceInfo(
        device_id="dev_2",
        friendly_name="头戴式耳机 (INZONE H9 II - Chat)",
        short_name="INZONE H9 II - Chat",
        device_desc="头戴式耳机",
        icon_path="",
        form_factor=FORM_HEADSET,
        volume=0.25,
        muted=True,
        peak=0.0,
        is_default=False,
        is_default_comm=True,
        sessions=(),
    )
    d3 = AudioDeviceInfo(
        device_id="dev_3",
        friendly_name="Q24G41ZE (NVIDIA High Definition Audio)",
        short_name="Q24G41ZE",
        device_desc="NVIDIA High Definition Audio",
        icon_path="",
        form_factor=FORM_DIGITAL_DISPLAY,
        volume=0.15,
        muted=False,
        peak=0.0,
        is_default=False,
        is_default_comm=False,
        sessions=(),
    )
    return AudioSnapshot(
        default_device_id="dev_1",
        default_comm_device_id="dev_2",
        devices=(d1, d2, d3),
        timestamp=1.0,
    )


class TestAudioEngineHelpers(unittest.TestCase):
    def test_parse_device_display_parts(self):
        self.assertEqual(
            parse_device_display_parts("扬声器 (INZONE H9 II - Game)"),
            ("INZONE H9 II - Game", "扬声器"),
        )
        self.assertEqual(
            parse_device_display_parts("头戴式耳机 (Sony WH-1000XM5)"),
            ("Sony WH-1000XM5", "头戴式耳机"),
        )
        self.assertEqual(
            parse_device_display_parts("Q24G41ZE (NVIDIA High Definition Audio)"),
            ("Q24G41ZE", "NVIDIA High Definition Audio"),
        )
        self.assertEqual(
            parse_device_display_parts("Speakers (Realtek Audio)"),
            ("Realtek Audio", "Speakers"),
        )
        self.assertEqual(parse_device_display_parts(""), ("音频输出设备", ""))

    def test_build_session_group_key_and_aliases(self):
        self.assertEqual(
            build_session_group_key(True, "", "", 0, "x"),
            SYSTEM_SOUNDS_KEY,
        )
        k_steam = build_session_group_key(False, r"D:\Steam\steamwebhelper.exe", "", 123, "a")
        self.assertEqual(k_steam, "alias:steam.exe")
        k_chrome1 = build_session_group_key(False, r"C:\Program Files\Chrome\chrome.exe", "", 10, "a")
        k_chrome2 = build_session_group_key(False, r"c:/program files/chrome/chrome.exe", "", 20, "b")
        self.assertEqual(k_chrome1, k_chrome2)

    def test_format_policy_endpoint_id(self):
        self.assertIsNone(format_policy_endpoint_id(None))
        self.assertIsNone(format_policy_endpoint_id("   "))
        did = "{0.0.0.00000000}.{1aaf1aaf-34e1-428a-8616-6de1cbe92dd1}"
        fmt = format_policy_endpoint_id(did)
        self.assertTrue(fmt.startswith("\\\\?\\SWD#MMDEVAPI#"))
        self.assertIn(did, fmt)
        # Idempotent if already formatted
        self.assertEqual(format_policy_endpoint_id(fmt), fmt)

    def test_resolve_indirect_string_system_sounds(self):
        val = resolve_indirect_string(r"@%SystemRoot%\System32\AudioSrv.Dll,-202")
        self.assertTrue(len(val) > 0)

    def test_worker_command_coalescing(self):
        app = QApplication.instance() or QApplication([])
        worker = AudioServiceWorker()
        worker._cmd_q.put(("set_dev_vol", "d1", 0.2))
        worker._cmd_q.put(("set_dev_vol", "d1", 0.4))
        worker._cmd_q.put(("set_sess_vol", "d1", "g1", 0.5))
        worker._cmd_q.put(("set_dev_mute", "d1", True))
        worker._cmd_q.put(("set_sess_vol", "d1", "g1", 0.9))
        worker._cmd_q.put(("set_dev_vol", "d1", 0.8))

        first = worker._cmd_q.get_nowait()
        coalesced = worker._drain_and_coalesce_commands(first)
        self.assertEqual(
            coalesced,
            [
                ("set_dev_mute", "d1", True),
                ("set_sess_vol", "d1", "g1", 0.9),
                ("set_dev_vol", "d1", 0.8),
            ],
        )

    def test_live_core_audio_readonly_enumeration(self):
        eng = WindowsAudioEngine()
        try:
            snap = eng.snapshot(include_all_sessions=True, cache_meters=True)
            self.assertIsInstance(snap, AudioSnapshot)
            dev_peaks, sess_peaks = eng.sample_cached_peaks()
            self.assertIsInstance(dev_peaks, dict)
            self.assertIsInstance(sess_peaks, dict)
            eng.release_peak_meters()
            self.assertEqual(len(eng._device_meters), 0)
            self.assertEqual(len(eng._session_meters), 0)
        finally:
            eng.close()


class TestVolumeMixerQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tray_icon_rendering_all_variants(self):
        for style in ("horn", "speaker"):
            for muted in (False, True):
                for light in (False, True):
                    for vol in (0.0, 0.25, 0.55, 0.9):
                        icon = render_tray_icon(style=style, volume=vol, muted=muted, light_taskbar=light)
                        self.assertFalse(icon.isNull())
                        pm = icon.pixmap(32, 32)
                        self.assertFalse(pm.isNull())
                        self.assertGreater(pm.width(), 0)

    def test_flyout_geometry_positioning_all_edges(self):
        sg = QRect(0, 0, 2560, 1440)
        # Bottom taskbar
        ag_bottom = QRect(0, 0, 2560, 1392)
        p = compute_flyout_geometry(QRect(2300, 1392, 32, 48), sg, ag_bottom, 376, 400)
        self.assertGreaterEqual(p.x(), 10)
        self.assertLessEqual(p.x() + 376, 2550)
        self.assertEqual(p.y(), 1392 - 400 - 10)

        # Top taskbar
        ag_top = QRect(0, 48, 2560, 1392)
        p_top = compute_flyout_geometry(QRect(2300, 0, 32, 48), sg, ag_top, 376, 400)
        self.assertEqual(p_top.y(), 48 + 10)

        # Secondary monitor with negative X offset
        sg_left = QRect(-1920, 0, 1920, 1080)
        ag_left = QRect(-1920, 0, 1920, 1032)
        p_neg = compute_flyout_geometry(QRect(-100, 1032, 32, 48), sg_left, ag_left, 376, 360)
        self.assertGreaterEqual(p_neg.x(), -1910)
        self.assertLessEqual(p_neg.x() + 376, -10)

        # Slide vector points away from taskbar edge (bottom -> +Y slide up; top -> -Y slide down)
        self.assertEqual(compute_flyout_slide_offset(sg, ag_bottom, 34), QPoint(0, 34))
        self.assertEqual(compute_flyout_slide_offset(sg, ag_top, 34), QPoint(0, -34))
        self.assertEqual(compute_flyout_slide_offset(sg, QRect(48, 0, 2512, 1440), 34), QPoint(-34, 0))
        self.assertEqual(compute_flyout_slide_offset(sg, QRect(0, 0, 2512, 1440), 34), QPoint(34, 0))

    def test_flyout_render_reconcile_drag_guard_and_peaks(self):
        cache = AudioIconCache()
        fly = AuroraVolumeMixerFlyout(lambda: ("#2dd4bf", "#38bdf8", "#818cf8"), cache)
        try:
            snap = _make_sample_snapshot()
            fly.apply_snapshot(snap)
            self.assertEqual(len(fly._device_blocks), 1)
            self.assertIn("dev_1", fly._device_blocks)
            blk = fly._device_blocks["dev_1"]
            self.assertEqual(len(blk._rows), 3)

            # Grab compact render
            fly.resize(fly.FLYOUT_W, fly._compute_desired_height())
            pm_compact = fly.grab()
            self.assertFalse(pm_compact.isNull())

            # In-place reconciliation preserves exact row instances (no flicker)
            orig_row = blk._rows["exe:c:\\app\\cloudmusic.exe"]
            orig_row.slider._dragging = True
            orig_row.slider._value = 0.90

            fly.apply_snapshot(snap)
            self.assertIs(blk._rows["exe:c:\\app\\cloudmusic.exe"], orig_row)
            # Drag guard protects user's live slider value from background overwrite
            self.assertAlmostEqual(orig_row.slider.value(), 0.90, places=2)
            orig_row.slider._dragging = False

            # Expand to all devices
            fly.set_expanded_mode(True)
            self.assertEqual(len(fly._device_blocks), 3)
            pm_exp = fly.grab()
            self.assertFalse(pm_exp.isNull())

            # Peak meter updates smoothly
            fly.apply_peaks({"dev_1": 0.72}, {("dev_1", "exe:c:\\app\\cloudmusic.exe"): 0.85})
            # Directly verify peak setter without needing visible top-level window in offscreen QPA
            blk.update_peaks(0.72, {("dev_1", "exe:c:\\app\\cloudmusic.exe"): 0.85})
            self.assertGreater(blk.master_slider._peak, 0.5)
            self.assertGreater(orig_row.slider._peak, 0.5)

            # Dismiss debounce window
            fly.show()
            fly.dismiss()
            self.assertTrue(fly.recently_dismissed)
        finally:
            fly.close()
            fly.deleteLater()
            cache.clear()

    def test_native_tray_struct_layout_and_distinct_uid(self):
        import ctypes
        # 64-bit Windows NOTIFYICONDATAW == 976 bytes, NOTIFYICONIDENTIFIER == 40 bytes
        self.assertEqual(ctypes.sizeof(_NOTIFYICONDATAW), 976)
        self.assertEqual(ctypes.sizeof(_NOTIFYICONIDENTIFIER), 40)
        # Must differ from Qt QSystemTrayIcon's hardcoded uID=0 so Win11 manages pin state independently
        self.assertNotEqual(_AUDIO_TRAY_UID, 0)

    def test_manager_lifecycle_clean_shutdown(self):
        mgr = AuroraVolumeMixerManager(
            enabled=True,
            icon_style="horn",
            theme_provider=lambda: ("#2dd4bf", "#38bdf8", "#818cf8"),
            is_dark_taskbar_provider=lambda: True,
        )
        try:
            self.assertTrue(mgr._enabled)
            mgr.set_icon_style("speaker")
            self.assertEqual(mgr._icon_style, "speaker")
            mgr.on_theme_changed()
            mgr.on_display_topology_changed()
            mgr.set_enabled(False)
            self.assertFalse(mgr._enabled)
            self.assertIsNone(mgr.worker._thread)
        finally:
            mgr.shutdown()
        self.assertTrue(mgr._closed)


if __name__ == "__main__":
    unittest.main()
