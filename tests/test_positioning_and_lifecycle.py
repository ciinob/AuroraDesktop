# -*- coding: utf-8 -*-
"""Regression tests for high-DPI window reflow, screen rescue, animation cleanup, and memo flush."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect
from PySide6.QtWidgets import QApplication

import animator
import main as main_mod
import memo_card as memo_mod


class _FakeScreen:
    def __init__(self, avail: QRect, dpr: float = 1.5):
        self._avail = avail
        self._dpr = dpr

    def availableGeometry(self) -> QRect:
        return self._avail

    def devicePixelRatio(self) -> float:
        return self._dpr


class _FakeWindow:
    def __init__(
        self,
        group_key: str,
        hwnd: int,
        x: int = 1096,
        y: int = 565,
        w: int = 368,
        h: int = 66,
        desired_h: int | None = None,
        visible: bool = False,
        screen=None,
    ):
        self.group_key = group_key
        self._hwnd = hwnd
        self._x = x
        self._y = y
        self._w = w
        self._h = h
        self._desired_h = h if desired_h is None else desired_h
        self._visible = visible
        self._screen = screen
        self.moved_to: list[tuple[int, int]] = []
        self.resized_to: list[tuple[int, int]] = []

    def winId(self) -> int:
        return self._hwnd

    def x(self) -> int:
        return self._x

    def y(self) -> int:
        return self._y

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h

    def frameGeometry(self) -> QRect:
        return QRect(self._x, self._y, self._w, self._h)

    def desired_stack_height(self) -> int:
        return self._desired_h

    def isVisible(self) -> bool:
        return self._visible

    def screen(self):
        return self._screen

    def move(self, x: int, y: int):
        self._x = int(x)
        self._y = int(y)
        self.moved_to.append((self._x, self._y))

    def resize(self, w: int, h: int):
        self._w = int(w)
        self._h = int(h)
        self.resized_to.append((self._w, self._h))


class TestHighDpiReflowAndRescue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_stub_controller(self, windows, dragged_keys=None, positions=None):
        ctrl = main_mod.AuroraController.__new__(main_mod.AuroraController)
        ctrl.windows = list(windows)
        ctrl.memo_card = None
        ctrl.media_capsule = None
        ctrl.weather_widget = None
        ctrl.show_memo = False
        ctrl.show_media_capsule = False
        ctrl.show_weather_widget = False
        ctrl.dragged_keys = set(dragged_keys or ())
        ctrl.config = {"positions": dict(positions or {})}
        return ctrl

    def test_reflow_unshown_windows_uses_qt_move_not_defer(self):
        screen = _FakeScreen(QRect(0, 0, 1707, 1020), dpr=1.5)
        w1 = _FakeWindow("AI_CAPSULE", 101, h=66, visible=False, screen=screen)
        w2 = _FakeWindow("GAME", 102, h=38, visible=False, screen=screen)
        w3 = _FakeWindow("NET", 103, h=38, visible=False, screen=screen)
        ctrl = self._make_stub_controller([w1, w2, w3])

        with (
            mock.patch.object(main_mod.QGuiApplication, "primaryScreen", return_value=screen),
            mock.patch.object(main_mod, "batch_defer_window_rects") as mock_defer,
        ):
            ctrl.reflow_vertical_stack()

        mock_defer.assert_not_called()
        self.assertEqual((w1.x(), w1.y()), (24, 24))
        # w2 = 24 + 66 + 10 + 2 = 102
        self.assertEqual((w2.x(), w2.y()), (24, 102))
        # w3 = 102 + 38 + 10 = 150
        self.assertEqual((w3.x(), w3.y()), (24, 150))

    def test_reflow_visible_windows_scales_logical_to_physical_for_defer(self):
        screen = _FakeScreen(QRect(0, 0, 1707, 1020), dpr=1.5)
        w1 = _FakeWindow("AI_CAPSULE", 201, x=0, y=0, h=66, visible=True, screen=screen)
        w2 = _FakeWindow("GAME", 202, x=0, y=0, h=38, visible=True, screen=screen)
        ctrl = self._make_stub_controller([w1, w2])

        captured = []
        with (
            mock.patch.object(main_mod.QGuiApplication, "primaryScreen", return_value=screen),
            mock.patch.object(main_mod, "batch_defer_window_rects", side_effect=lambda u: captured.extend(u)),
        ):
            ctrl.reflow_vertical_stack()

        self.assertEqual(len(captured), 2)
        # Logical (24, 24) * 1.5 -> Physical (36, 36)
        self.assertEqual(captured[0][:3], (201, 36, 36))
        # Logical (24, 102) * 1.5 -> Physical (36, 153)
        self.assertEqual(captured[1][:3], (202, 36, 153))

    def test_reflow_dragged_window_resizes_directly_and_never_drifts(self):
        screen = _FakeScreen(QRect(0, 0, 1707, 1020), dpr=1.5)
        w_drag = _FakeWindow("CUSTOM", 301, x=800, y=300, h=180, desired_h=38, visible=True, screen=screen)
        ctrl = self._make_stub_controller([w_drag], dragged_keys={"CUSTOM"})

        with (
            mock.patch.object(main_mod.QGuiApplication, "primaryScreen", return_value=screen),
            mock.patch.object(main_mod, "batch_defer_window_rects") as mock_defer,
        ):
            ctrl.reflow_vertical_stack()

        mock_defer.assert_not_called()
        self.assertEqual((w_drag.x(), w_drag.y()), (800, 300))
        self.assertEqual(w_drag.resized_to, [(368, 38)])

    def test_initial_positions_rescues_offscreen_dragged_widget(self):
        screen = _FakeScreen(QRect(0, 0, 1707, 1020), dpr=1.5)
        w_drag = _FakeWindow("WEATHER", 401, x=0, y=0, w=368, h=166, visible=False, screen=screen)
        ctrl = self._make_stub_controller(
            [w_drag],
            dragged_keys={"WEATHER"},
            positions={"WEATHER": [3200, 200]},  # Stranded on disconnected secondary monitor
        )

        with (
            mock.patch.object(main_mod.QGuiApplication, "primaryScreen", return_value=screen),
            mock.patch.object(main_mod.QGuiApplication, "screenAt", return_value=None),
        ):
            ctrl._apply_initial_positions()

        # Rescued back onto visible primary screen bounds
        self.assertGreaterEqual(w_drag.x(), 24)
        self.assertLessEqual(w_drag.x() + w_drag.width(), 1707)
        self.assertGreaterEqual(w_drag.y(), 24)


class TestAnimatorAndMemoLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_high_refresh_animation_unregisters_on_destroy(self):
        parent = QObject()
        anim = animator.HighRefreshAnimation(parent)
        anim.setDuration(500)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start()

        ticker = animator._get_ticker()
        self.assertIn(anim, ticker._active)

        parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

        self.assertNotIn(anim, ticker._active)
        self.assertFalse(ticker._timer.isActive())

    def test_memo_flush_save_persists_before_debounce_expires(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_memo = Path(td) / "memo.txt"
            with mock.patch.object(memo_mod, "MEMO_FILE", tmp_memo):
                card = memo_mod.AuroraMemoCard(pinned=True)
                try:
                    card.editor.setPlainText("hello aurora flush test")
                    self.assertTrue(card._save_timer.isActive())
                    card.flush_save()
                    self.assertFalse(card._save_timer.isActive())
                    self.assertEqual(tmp_memo.read_text(encoding="utf-8"), "hello aurora flush test")
                finally:
                    card.close()
                    card.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
