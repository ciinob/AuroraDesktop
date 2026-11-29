# -*- coding: utf-8 -*-
"""Unit & headless Qt smoke tests for Dynamic Island AuroraMediaCapsule."""
import math
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from media_capsule import AuroraMediaCapsule, MediaState, SystemVolumeController, format_duration


def _make_cover_png_bytes() -> bytes:
    img = QImage(64, 64, QImage.Format_ARGB32)
    img.fill(QColor("#2dd4bf"))
    p = QPainter(img)
    p.fillRect(0, 0, 32, 64, QColor("#a855f7"))
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class TestMediaHelpers(unittest.TestCase):
    def test_format_duration(self):
        self.assertEqual(format_duration(-1.0), "--:--")
        self.assertEqual(format_duration(float("nan")), "--:--")
        self.assertEqual(format_duration(float("inf")), "--:--")
        self.assertEqual(format_duration(0.0), "0:00")
        self.assertEqual(format_duration(59.9), "0:59")
        self.assertEqual(format_duration(60.0), "1:00")
        self.assertEqual(format_duration(84.2), "1:24")
        self.assertEqual(format_duration(3661.0), "1:01:01")

    def test_system_volume_controller_read(self):
        ctrl = SystemVolumeController()
        try:
            vol, muted = ctrl.get_volume_and_mute()
            self.assertIsInstance(vol, float)
            self.assertGreaterEqual(vol, 0.0)
            self.assertLessEqual(vol, 1.0)
            self.assertIsInstance(muted, bool)
        finally:
            ctrl.close()
            ctrl.close()  # idempotent


class TestAuroraMediaCapsuleDynamicIsland(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _new_capsule(self, x: int = 120, y: int = 120) -> AuroraMediaCapsule:
        cap = AuroraMediaCapsule()
        cap.move(x, y)
        return cap

    def test_initial_compact_and_expand_collapse(self):
        cap = self._new_capsule(140, 120)
        try:
            self.assertFalse(cap._expanded)
            self.assertEqual(cap.width(), AuroraMediaCapsule.COMPACT_W)
            self.assertEqual(cap.height(), AuroraMediaCapsule.COMPACT_H)
            self.assertEqual(cap.compact_anchor_pos(), (140, 120))

            cap.expand_island()
            self.assertTrue(cap._expanded)
            self.assertEqual(cap.compact_anchor_pos(), (140, 120))

            # Simulate animation reaching 1.0
            cap._on_expand_val(1.0)
            cap._on_expand_finished()
            self.assertEqual(cap.width(), AuroraMediaCapsule.EXPANDED_W)
            self.assertEqual(cap.height(), AuroraMediaCapsule.EXPANDED_H)
            self.assertEqual(cap.compact_anchor_pos(), (140, 120))

            cap.collapse_island()
            self.assertFalse(cap._expanded)
            cap._on_expand_val(0.0)
            cap._on_expand_finished()
            self.assertEqual(cap.width(), AuroraMediaCapsule.COMPACT_W)
            self.assertEqual(cap.height(), AuroraMediaCapsule.COMPACT_H)
            self.assertEqual(cap.pos(), QPoint(140, 120))
        finally:
            cap.shutdown()
            cap.close()

    def test_expanded_rect_clamps_near_screen_edges(self):
        cap = self._new_capsule(0, 0)
        try:
            screen = self.app.primaryScreen()
            avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)

            # Near bottom-right corner
            anchor_br = QPoint(avail.right() - 200, avail.bottom() - 40)
            rect_br = cap._compute_expanded_rect(anchor_br)
            self.assertEqual(rect_br.width(), AuroraMediaCapsule.EXPANDED_W)
            self.assertEqual(rect_br.height(), AuroraMediaCapsule.EXPANDED_H)
            self.assertLessEqual(rect_br.right(), avail.right())
            self.assertLessEqual(rect_br.bottom(), avail.bottom())
            self.assertGreaterEqual(rect_br.left(), avail.left())
            self.assertGreaterEqual(rect_br.top(), avail.top())

            # Near top-left corner
            anchor_tl = QPoint(avail.left(), avail.top())
            rect_tl = cap._compute_expanded_rect(anchor_tl)
            self.assertGreaterEqual(rect_tl.left(), avail.left() + 8)
            self.assertGreaterEqual(rect_tl.top(), avail.top() + 8)
        finally:
            cap.shutdown()
            cap.close()

    def test_headless_paint_states(self):
        cap = self._new_capsule(120, 120)
        cover_bytes = _make_cover_png_bytes()
        try:
            # 1. Idle compact render
            pm = cap.grab()
            self.assertFalse(pm.isNull())

            # 2. Active session with cover + timeline
            state = MediaState(
                has_session=True,
                is_playing=True,
                title="Midnight City",
                artist="M83",
                album="Hurry Up, We're Dreaming",
                app_id="Spotify.exe",
                app_label="Spotify",
                cover_bytes=cover_bytes,
                cover_key="Spotify.exe|Midnight City|M83",
                progress=0.42,
                start_s=0.0,
                position_s=102.0,
                duration_s=243.0,
                position_ts=time.monotonic(),
                can_seek=True,
                sources=(("Spotify.exe", "Spotify", True), ("msedge.exe", "Edge", False)),
            )
            cap._on_media_updated(state)
            self.assertFalse(cap.grab().isNull())

            # 3. Mid-morph overshoot & full expanded render
            cap._anchor_pos = QPoint(120, 120)
            cap._target_expanded_rect = cap._compute_expanded_rect(cap._anchor_pos)
            cap._expanded = True
            cap._on_expand_val(0.5)
            self.assertFalse(cap.grab().isNull())

            # Overshoot > 1.0 (OutBack spring curve) must not raise alpha errors
            cap._on_expand_val(1.06)
            self.assertFalse(cap.grab().isNull())

            cap._on_expand_val(1.0)
            cap._on_expand_finished()
            pm_exp = cap.grab()
            self.assertFalse(pm_exp.isNull())
            self.assertEqual(pm_exp.size().width(), AuroraMediaCapsule.EXPANDED_W)
            self.assertEqual(pm_exp.size().height(), AuroraMediaCapsule.EXPANDED_H)

            # 4. Active session without timeline (e.g. NetEase Cloud Music -> ambient waveform mode)
            no_tl_state = MediaState(
                has_session=True,
                is_playing=True,
                title="MORE",
                artist="K/DA",
                app_id="cloudmusic.exe",
                app_label="网易云音乐",
                cover_bytes=cover_bytes,
                cover_key="cloudmusic.exe|MORE|K/DA",
                progress=-1.0,
                duration_s=0.0,
            )
            cap._on_media_updated(no_tl_state)
            self.assertFalse(cap.grab().isNull())
        finally:
            cap.shutdown()
            cap.close()


if __name__ == "__main__":
    unittest.main()
