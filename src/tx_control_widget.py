# -*- coding: utf-8 -*-
"""Aurora ASUS TX Gaming Hardware Control UI, Taskbar Badge & Quick Flyout.

Fuses TXControl into AuroraDesktop's dark-glass Settings Center with:
- TxControlPanel: Full 2x2 live telemetry matrix, 5-mode dock, battery health limit,
  persistent CPU Boost ("CPU 睿频") segmented pills + cross-mode lock toggle.
- TxManualModeDialog: Frameless dark-glass 8-node EC fan curve editor, GPU TGP/Boost/Temp
  sliders & synchronized CPU Boost controls.
- TxSysInfoDialog: Hardware specs grid + live control audit log + Armoury Crate notice.
- TxPerformanceTaskbarWidget: Native Win11 taskbar badge showing active mode & CPU temp.
- TxControlFlyout: Acrylic quick-control flyout anchored above the taskbar badge.
"""

from __future__ import annotations

import copy
import math
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from battery_widget import (
    _GWL_EXSTYLE,
    _HWND_TOPMOST,
    _MA_NOACTIVATE,
    _SWP_NOACTIVATE,
    _SWP_NOMOVE,
    _SWP_NOSIZE,
    _WM_MOUSEACTIVATE,
    _WS_EX_NOACTIVATE,
    _WS_EX_TOOLWINDOW,
    _get_taskbar_and_notify_rects,
    _is_foreground_fullscreen,
    _u32,
    is_windows_light_taskbar,
)
from tx_hardware import (
    CPU_BOOST_LABELS,
    CPU_BOOST_QUICK_OPTIONS,
    TX_MODE_META,
    TX_MODE_NAMES,
    TX_MODE_SHORT,
    TxHardwareManager,
    get_shared_tx_manager,
    normalize_tx_cfg,
)
from widgets import MENU_QSS, make_apple_font
from win32_utils import (
    ASFW_ANY,
    apply_acrylic_and_rounded_corners,
    is_window_below_hwnd,
    user32,
)

# ---------------------------------------------------------------------------
# Theme Palettes & Shared QSS
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TxModePalette:
    key: str
    label: str
    primary: str
    secondary: str
    glow: str
    bar_start: str
    bar_mid: str
    bar_end: str


TX_MODE_PALETTES: dict[str, TxModePalette] = {
    "windows": TxModePalette("windows", "Windows®", "#60A5FA", "#818CF8", "#3B82F6", "#38BDF8", "#60A5FA", "#818CF8"),
    "silent": TxModePalette("silent", "安静", "#34D399", "#38BDF8", "#10B981", "#2DD4BF", "#34D399", "#60A5FA"),
    "performance": TxModePalette("performance", "性能", "#2DD4BF", "#818CF8", "#14B8A6", "#14B8A6", "#38BDF8", "#818CF8"),
    "turbo": TxModePalette("turbo", "增强", "#C084FC", "#F472B6", "#A855F7", "#6366F1", "#C084FC", "#FB7185"),
    "manual": TxModePalette("manual", "手动", "#38BDF8", "#C084FC", "#818CF8", "#38BDF8", "#818CF8", "#E879F9"),
}


def get_tx_palette(mode_key: str) -> TxModePalette:
    return TX_MODE_PALETTES.get(mode_key, TX_MODE_PALETTES["performance"])


TX_SLIDER_QSS = """
QSlider::groove:horizontal {
    height: 6px;
    border-radius: 3px;
    background: rgba(255, 255, 255, 24);
}
QSlider::sub-page:horizontal {
    height: 6px;
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #14B8A6, stop:0.55 #38BDF8, stop:1 #C084FC);
}
QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #2DD4BF;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}
QSlider::handle:horizontal:hover {
    border-color: #F472B6;
}
QSlider::handle:horizontal:disabled {
    background: #475569;
    border-color: #334155;
}
"""


# ---------------------------------------------------------------------------
# Compact Custom QPainter Controls
# ---------------------------------------------------------------------------


class _TxToggleSwitch(QWidget):
    """Smooth pill toggle switch matching AuroraSettingsWindow."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = False) -> None:
        checked = bool(checked)
        if self._checked == checked:
            return
        self._checked = checked
        self._anim.stop()
        if animate:
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if checked else 0.0)
            self._anim.start()
        else:
            self._pos = 1.0 if checked else 0.0
            self.update()

    def _on_anim(self, val) -> None:
        self._pos = float(val)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        off_col = QColor(30, 41, 59, 220)
        on_col = QColor("#14B8A6")
        bg = QColor(
            int(off_col.red() + (on_col.red() - off_col.red()) * self._pos),
            int(off_col.green() + (on_col.green() - off_col.green()) * self._pos),
            int(off_col.blue() + (on_col.blue() - off_col.blue()) * self._pos),
            235,
        )
        p.setPen(QPen(QColor(255, 255, 255, 42) if self._pos < 0.5 else QColor("#2DD4BF"), 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(r, 11.5, 11.5)
        kx = 3.0 + (self.width() - 24.0) * self._pos
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(kx, 3.0, 18.0, 18.0))


class TxProgressBar(QWidget):
    """Animated Aurora gradient capsule bar with optional Base Clock marker."""

    def __init__(self, show_marker: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = 0.0
        self._target = 0.0
        self._marker_ratio = -1.0
        self._marker_text = ""
        self._show_marker = show_marker
        self._palette = get_tx_palette("performance")
        self.setFixedHeight(23 if show_marker else 9)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._anim = QPropertyAnimation(self, b"progressValue", self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get_val(self) -> float:
        return self._value

    def _set_val(self, v: float) -> None:
        self._value = max(0.0, min(1.0, float(v)))
        self.update()

    progressValue = Property(float, _get_val, _set_val)

    def set_ratio(self, ratio: float) -> None:
        target = max(0.0, min(1.0, float(ratio)))
        if abs(target - self._target) < 0.004:
            return
        self._target = target
        self._anim.stop()
        self._anim.setStartValue(self._value)
        self._anim.setEndValue(target)
        self._anim.start()

    def set_palette(self, palette: TxModePalette) -> None:
        self._palette = palette
        self.update()

    def set_marker(self, ratio: float, label: str = "Base Clock") -> None:
        clamped = max(0.14, min(0.86, float(ratio)))
        if abs(clamped - self._marker_ratio) < 0.003 and label == self._marker_text:
            return
        self._marker_ratio = clamped
        self._marker_text = label
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        bar_h = 6.0
        bar_y = 1.5
        track = QRectF(0, bar_y, self.width(), bar_h)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 20))
        p.drawRoundedRect(track, bar_h / 2, bar_h / 2)

        fill_w = max(0.0, track.width() * self._value)
        if fill_w > 1.5:
            fill_rect = QRectF(0, bar_y, max(bar_h, fill_w), bar_h)
            grad = QLinearGradient(0, 0, track.width(), 0)
            grad.setColorAt(0.0, QColor(self._palette.bar_start))
            grad.setColorAt(0.55, QColor(self._palette.bar_mid))
            grad.setColorAt(1.0, QColor(self._palette.bar_end))
            p.setBrush(grad)
            p.drawRoundedRect(fill_rect, bar_h / 2, bar_h / 2)

            p.setBrush(QColor(255, 255, 255, 72))
            p.drawRoundedRect(QRectF(2, bar_y + 0.8, max(0, fill_rect.width() - 4), 1.3), 0.65, 0.65)

        if self._show_marker and self._marker_ratio > 0:
            mx = track.width() * self._marker_ratio
            tri_top = bar_y + bar_h + 2.0
            tri = QPainterPath()
            tri.moveTo(mx, tri_top)
            tri.lineTo(mx - 3.4, tri_top + 4.2)
            tri.lineTo(mx + 3.4, tri_top + 4.2)
            tri.closeSubpath()
            p.setBrush(QColor(self._palette.primary))
            p.drawPath(tri)

            p.setPen(QColor(186, 202, 224, 170))
            p.setFont(make_apple_font(8))
            box_w = 132.0
            tx = max(0.0, min(self.width() - box_w, mx - box_w / 2.0))
            p.drawText(QRectF(tx, tri_top + 3.8, box_w, 12), Qt.AlignHCenter | Qt.AlignTop, self._marker_text)


class TxSparkline(QWidget):
    """32-point live micro-trend sparkline with smooth Bezier curve."""

    def __init__(self, caption: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: deque[float] = deque([0.0] * 32, maxlen=32)
        self._palette = get_tx_palette("performance")
        self._caption = caption
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def push_ratio(self, ratio: float) -> None:
        self._values.append(max(0.02, min(1.0, float(ratio))))
        self.update()

    def set_palette(self, palette: TxModePalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
        p.setBrush(QColor(9, 13, 26, 150))
        p.drawRoundedRect(rect, 8, 8)

        mid_y = rect.center().y()
        p.setPen(QPen(QColor(255, 255, 255, 14), 1.0, Qt.DotLine))
        p.drawLine(QPointF(rect.left() + 6, mid_y), QPointF(rect.right() - 6, mid_y))

        vals = list(self._values)
        n = len(vals)
        if n < 2:
            return
        pad_x, pad_y = 6.0, 5.0
        plot_w = max(10.0, rect.width() - pad_x * 2 - 4.0)
        plot_h = max(8.0, rect.height() - pad_y * 2)
        pts = [
            QPointF(rect.left() + pad_x + (i / (n - 1)) * plot_w, rect.bottom() - pad_y - vals[i] * plot_h)
            for i in range(n)
        ]
        curve = QPainterPath()
        curve.moveTo(pts[0])
        for i in range(1, n):
            prev, cur = pts[i - 1], pts[i]
            curve.quadTo(prev, QPointF((prev.x() + cur.x()) / 2.0, (prev.y() + cur.y()) / 2.0))
        curve.lineTo(pts[-1])

        area = QPainterPath(curve)
        area.lineTo(pts[-1].x(), rect.bottom() - 1.0)
        area.lineTo(pts[0].x(), rect.bottom() - 1.0)
        area.closeSubpath()

        area_grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        c_top = QColor(self._palette.bar_mid)
        c_top.setAlpha(68)
        c_bot = QColor(self._palette.bar_start)
        c_bot.setAlpha(4)
        area_grad.setColorAt(0.0, c_top)
        area_grad.setColorAt(1.0, c_bot)

        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, 8, 8)
        p.setClipPath(clip)
        p.setPen(Qt.NoPen)
        p.setBrush(area_grad)
        p.drawPath(area)

        line_grad = QLinearGradient(rect.left(), 0, rect.right(), 0)
        line_grad.setColorAt(0.0, QColor(self._palette.bar_start))
        line_grad.setColorAt(0.6, QColor(self._palette.bar_mid))
        line_grad.setColorAt(1.0, QColor(self._palette.bar_end))
        p.setPen(QPen(QBrush(line_grad), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(curve)

        last = pts[-1]
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(last, 2.2, 2.2)

        if self._caption:
            p.setPen(QColor(186, 202, 224, 128))
            p.setFont(make_apple_font(8))
            p.drawText(QRectF(rect.left() + 8, rect.top() + 2, 120, 13), Qt.AlignLeft | Qt.AlignTop, self._caption)
        p.restore()


class TxSegmentedPills(QFrame):
    """Compact segmented capsule selector for Battery Limit / CPU Boost / Fan Tabs."""

    selectionChanged = Signal(object)

    def __init__(self, options: list[tuple[object, str]], compact: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._options = options
        self._compact = compact
        self._value = options[0][0] if options else None
        self._buttons: dict[object, QPushButton] = {}
        self.setStyleSheet(
            "TxSegmentedPills { background: #0b1220; "
            "border: 1px solid rgba(255,255,255,22); border-radius: 9px; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)
        for key, text in options:
            btn = QPushButton(text)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, k=key: self.set_value(k, emit=True))
            lay.addWidget(btn)
            self._buttons[key] = btn
        self._refresh_styles()

    def set_label(self, key: object, text: str) -> None:
        if key in self._buttons:
            self._buttons[key].setText(text)

    def set_value(self, key: object, emit: bool = False) -> None:
        if key not in self._buttons:
            return
        self._value = key
        self._refresh_styles()
        if emit:
            self.selectionChanged.emit(key)

    def value(self) -> object:
        return self._value

    def _refresh_styles(self) -> None:
        pad = "3px 10px" if self._compact else "4px 12px"
        fs = "11px" if self._compact else "12px"
        for k, btn in self._buttons.items():
            active = k == self._value
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    "QPushButton { background: rgba(45, 212, 191, 46); color: #5eead4; "
                    "border: 1px solid rgba(45, 212, 191, 145); "
                    f"border-radius: 6px; padding: {pad}; font-size: {fs}; font-weight: 700; }}"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: transparent; color: #94a3b8; "
                    f"border: 1px solid transparent; border-radius: 6px; padding: {pad}; font-size: {fs}; font-weight: 500; }}"
                    "QPushButton:hover { color: #f1f5f9; background: rgba(255,255,255,10); }"
                )


class TxModeDockCard(QPushButton):
    """Mode dock tile with crisp vector icon, subtitle, and double-click hook for Manual."""

    doubleClicked = Signal(str)

    def __init__(self, mode_key: str, label: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode_key = mode_key
        self.label_text = label
        self.subtitle_text = subtitle
        self._selected = False
        self._hovered = False
        self._palette = get_tx_palette(mode_key)
        self.setFixedHeight(68)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)

    def set_selected(self, selected: bool) -> None:
        if self._selected != selected:
            self._selected = selected
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self.doubleClicked.emit(self.mode_key)
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 11, 11)

        if self._selected:
            bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
            c1 = QColor(self._palette.primary)
            c1.setAlpha(86)
            c2 = QColor(self._palette.secondary)
            c2.setAlpha(62)
            bg.setColorAt(0.0, c1)
            bg.setColorAt(1.0, c2)
            p.fillPath(path, bg)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._palette.primary))
            p.drawRoundedRect(QRectF(rect.center().x() - 14, rect.bottom() - 3.6, 28, 2.4), 1.2, 1.2)
            border = QColor(self._palette.primary)
            border.setAlpha(185)
            icon_col = QColor("#FFFFFF")
            text_col = QColor("#FFFFFF")
            sub_col = QColor(226, 232, 240, 210)
        else:
            p.fillPath(path, QColor(255, 255, 255, 16 if self._hovered else 7))
            border = QColor(255, 255, 255, 42 if self._hovered else 16)
            icon_col = QColor("#E2E8F0" if self._hovered else "#94A3B8")
            text_col = QColor("#FFFFFF" if self._hovered else "#CBD5E1")
            sub_col = QColor("#94A3B8" if self._hovered else "#64748B")

        p.setPen(QPen(border, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        cx = rect.center().x()
        cy = rect.top() + 20.5
        p.setPen(QPen(icon_col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        if self.mode_key == "windows":
            s, g = 5.2, 2.2
            p.drawRoundedRect(QRectF(cx - s - g / 2, cy - s - g / 2, s, s), 1.2, 1.2)
            p.drawRoundedRect(QRectF(cx + g / 2, cy - s - g / 2, s, s), 1.2, 1.2)
            p.drawRoundedRect(QRectF(cx - s - g / 2, cy + g / 2, s, s), 1.2, 1.2)
            p.drawRoundedRect(QRectF(cx + g / 2, cy + g / 2, s, s), 1.2, 1.2)
        elif self.mode_key == "silent":
            leaf = QPainterPath()
            leaf.moveTo(cx - 5.5, cy + 5.5)
            leaf.cubicTo(cx - 6.5, cy - 2.8, cx + 1.0, cy - 7.2, cx + 6.5, cy - 5.8)
            leaf.cubicTo(cx + 6.8, cy + 1.0, cx + 2.0, cy + 6.4, cx - 5.5, cy + 5.5)
            p.drawPath(leaf)
            p.drawLine(QPointF(cx - 5.2, cy + 5.2), QPointF(cx + 2.2, cy - 1.8))
        elif self.mode_key == "performance":
            p.drawArc(QRectF(cx - 7.8, cy - 6.2, 15.6, 15.6), 10 * 16, 160 * 16)
            p.drawLine(QPointF(cx, cy + 2.4), QPointF(cx + 4.4, cy - 2.4))
            p.setBrush(icon_col)
            p.drawEllipse(QPointF(cx, cy + 2.4), 1.5, 1.5)
        elif self.mode_key == "turbo":
            rocket = QPainterPath()
            rocket.moveTo(cx + 6.2, cy - 6.2)
            rocket.quadTo(cx + 1.6, cy - 6.2, cx - 2.0, cy - 2.0)
            rocket.lineTo(cx - 4.8, cy + 1.6)
            rocket.lineTo(cx - 1.6, cy + 4.8)
            rocket.lineTo(cx + 2.0, cy + 2.0)
            rocket.quadTo(cx + 6.2, cy - 1.6, cx + 6.2, cy - 6.2)
            p.drawPath(rocket)
            p.drawEllipse(QPointF(cx + 1.8, cy - 1.8), 1.4, 1.4)
            p.drawLine(QPointF(cx - 4.4, cy + 4.4), QPointF(cx - 6.4, cy + 6.4))
        elif self.mode_key == "manual":
            for ry, kx in ((cy - 4.2, cx - 2.2), (cy, cx + 2.8), (cy + 4.2, cx - 0.8)):
                p.drawLine(QPointF(cx - 6.5, ry), QPointF(cx + 6.5, ry))
                p.setBrush(QColor(self._palette.primary) if self._selected else QColor("#0f172a"))
                p.drawEllipse(QPointF(kx, ry), 2.0, 2.0)

        p.setPen(text_col)
        p.setFont(make_apple_font(9.5, QFont.Bold if self._selected else QFont.DemiBold))
        p.drawText(QRectF(rect.left() + 2, rect.top() + 33, rect.width() - 4, 16), Qt.AlignHCenter | Qt.AlignVCenter, self.label_text)
        if self.subtitle_text:
            p.setPen(sub_col)
            p.setFont(make_apple_font(8))
            p.drawText(QRectF(rect.left() + 2, rect.top() + 49, rect.width() - 4, 13), Qt.AlignHCenter | Qt.AlignVCenter, self.subtitle_text)


# ---------------------------------------------------------------------------
# Interactive 8-Node Fan Curve Editor & Manual Mode Modal Dialog
# ---------------------------------------------------------------------------


class TxFanCurveCanvas(QWidget):
    """Interactive 8-node fan curve editor with live hardware temperature marker."""

    curveChanged = Signal(dict)
    TEMP_MIN = 20
    TEMP_MAX = 100

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._temps = [30, 48, 56, 64, 72, 78, 84, 90]
        self._speeds = [5, 14, 24, 34, 46, 60, 74, 88]
        self._live_temp: int | None = None
        self._dragging = -1
        self._hovered = -1
        self.setMinimumSize(440, 240)
        self.setMouseTracking(True)

    def set_curve(self, curve: dict[str, list[int]]) -> None:
        self._temps = [int(x) for x in curve.get("temps", self._temps)[:8]]
        self._speeds = [int(x) for x in curve.get("speeds", self._speeds)[:8]]
        self.update()

    def get_curve(self) -> dict[str, list[int]]:
        return {"temps": list(self._temps), "speeds": list(self._speeds)}

    def set_live_temp(self, temp: int | None) -> None:
        self._live_temp = temp
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(42, 18, max(80, self.width() - 60), max(80, self.height() - 48))

    def _temp_to_x(self, t: float) -> float:
        r = self._plot_rect()
        return r.left() + ((t - self.TEMP_MIN) / (self.TEMP_MAX - self.TEMP_MIN)) * r.width()

    def _speed_to_y(self, s: float) -> float:
        r = self._plot_rect()
        return r.top() + ((100.0 - s) / 100.0) * r.height()

    def _x_to_temp(self, x: float) -> int:
        r = self._plot_rect()
        return int(round(self.TEMP_MIN + ((x - r.left()) / r.width()) * (self.TEMP_MAX - self.TEMP_MIN)))

    def _y_to_speed(self, y: float) -> int:
        r = self._plot_rect()
        return int(round(100.0 - ((y - r.top()) / r.height()) * 100.0))

    def _hit_node(self, pos: QPointF) -> int:
        best_i, best_d = -1, 17.0
        for i in range(8):
            nx, ny = self._temp_to_x(self._temps[i]), self._speed_to_y(self._speeds[i])
            d = math.hypot(pos.x() - nx, pos.y() - ny)
            if d < best_d:
                best_i, best_d = i, d
        return best_i

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            idx = self._hit_node(event.position())
            if idx >= 0:
                self._dragging = idx
                self.setCursor(Qt.ClosedHandCursor)
                self.update()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._dragging >= 0:
            i = self._dragging
            min_t = self.TEMP_MIN if i == 0 else self._temps[i - 1] + 2
            max_t = self.TEMP_MAX if i == 7 else self._temps[i + 1] - 2
            new_t = max(min_t, min(max_t, self._x_to_temp(pos.x())))
            min_s = 0 if i == 0 else self._speeds[i - 1]
            max_s = 100 if i == 7 else self._speeds[i + 1]
            new_s = max(min_s, min(max_s, self._y_to_speed(pos.y())))
            if new_t != self._temps[i] or new_s != self._speeds[i]:
                self._temps[i] = new_t
                self._speeds[i] = new_s
                self.curveChanged.emit(self.get_curve())
                self.update()
        else:
            hit = self._hit_node(pos)
            if hit != self._hovered:
                self._hovered = hit
                self.setCursor(Qt.OpenHandCursor if hit >= 0 else Qt.ArrowCursor)
                self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging >= 0:
            self._dragging = -1
            self.setCursor(Qt.OpenHandCursor if self._hovered >= 0 else Qt.ArrowCursor)
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        p.setBrush(QColor(9, 13, 26, 210))
        p.drawRoundedRect(outer, 12, 12)

        plot = self._plot_rect()
        p.setFont(make_apple_font(8.5))
        for s in range(0, 101, 20):
            y = self._speed_to_y(s)
            p.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(148, 163, 184, 185))
            p.drawText(QRectF(4, y - 8, 32, 16), Qt.AlignRight | Qt.AlignVCenter, f"{s}%")

        for t in range(20, 101, 10):
            x = self._temp_to_x(t)
            p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            p.setPen(QColor(148, 163, 184, 185))
            p.drawText(QRectF(x - 18, plot.bottom() + 6, 36, 16), Qt.AlignHCenter | Qt.AlignTop, f"{t}°")

        if self._live_temp is not None and self.TEMP_MIN <= self._live_temp <= self.TEMP_MAX:
            lx = self._temp_to_x(self._live_temp)
            p.setPen(QPen(QColor("#FBBF24"), 1.4, Qt.DashLine))
            p.drawLine(QPointF(lx, plot.top()), QPointF(lx, plot.bottom()))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#FBBF24"))
            p.drawEllipse(QPointF(lx, plot.top() + 5), 3.4, 3.4)
            p.setPen(QColor("#FDE68A"))
            p.drawText(QRectF(min(lx + 6, plot.right() - 40), plot.top() - 2, 42, 16), Qt.AlignLeft | Qt.AlignVCenter, f"{self._live_temp}°C")

        pts = [QPointF(self._temp_to_x(self._temps[i]), self._speed_to_y(self._speeds[i])) for i in range(8)]
        area = QPainterPath()
        area.moveTo(pts[0].x(), plot.bottom())
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(pts[-1].x(), plot.bottom())
        area.closeSubpath()
        area_grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
        area_grad.setColorAt(0.0, QColor(45, 212, 191, 82))
        area_grad.setColorAt(0.55, QColor(56, 189, 248, 36))
        area_grad.setColorAt(1.0, QColor(99, 102, 241, 4))
        p.setPen(Qt.NoPen)
        p.setBrush(area_grad)
        p.drawPath(area)

        line_path = QPainterPath()
        line_path.moveTo(pts[0])
        for pt in pts[1:]:
            line_path.lineTo(pt)
        line_grad = QLinearGradient(plot.left(), 0, plot.right(), 0)
        line_grad.setColorAt(0.0, QColor("#2DD4BF"))
        line_grad.setColorAt(0.5, QColor("#38BDF8"))
        line_grad.setColorAt(1.0, QColor("#C084FC"))
        p.setPen(QPen(QBrush(line_grad), 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line_path)

        p.setFont(make_apple_font(8, QFont.DemiBold))
        for i, pt in enumerate(pts):
            active = i in (self._dragging, self._hovered)
            r = 7.0 if active else 5.6
            if active:
                glow = QRadialGradient(pt, 15)
                glow.setColorAt(0.0, QColor(45, 212, 191, 145))
                glow.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(pt, 15, 15)
            p.setPen(QPen(QColor("#FFFFFF") if active else QColor("#5EEAD4"), 2.0))
            p.setBrush(QColor("#14B8A6") if active else QColor("#0F172A"))
            p.drawEllipse(pt, r, r)
            p.setPen(QColor("#FFFFFF") if active else QColor(226, 232, 240, 210))
            p.drawText(QRectF(pt.x() - 22, pt.y() - 23, 44, 15), Qt.AlignHCenter | Qt.AlignBottom, f"{self._speeds[i]}%")


class _TxGlassDialogBase(QDialog):
    """Frameless dark-glass modal base matching AuroraDesktop."""

    def __init__(self, width: int, height: int, title_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_pos = None
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedSize(width, height)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        self.body_lay = QVBoxLayout()
        self.body_lay.setContentsMargins(20, 16, 20, 18)
        self.body_lay.setSpacing(12)
        shell = QFrame()
        shell.setLayout(self.body_lay)
        outer.addWidget(shell)

        hdr = QHBoxLayout()
        title = QLabel(title_text)
        title.setStyleSheet("font-size: 15.5px; font-weight: 700; color: #f8fafc;")
        hdr.addWidget(title)
        hdr.addStretch()
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,14); color: #cbd5e1; "
            "border: 1px solid rgba(255,255,255,24); border-radius: 8px; font-size: 13px; }"
            "QPushButton:hover { background: rgba(244,63,94,160); color: #ffffff; }"
        )
        btn_close.clicked.connect(self.reject)
        hdr.addWidget(btn_close)
        self.body_lay.addLayout(hdr)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_acrylic_and_rounded_corners(int(self.winId()), 0xE60B1220)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(11, 18, 34, 246))
        bg.setColorAt(1.0, QColor(15, 23, 42, 246))
        p.fillPath(path, bg)
        p.setPen(QPen(QColor(45, 212, 191, 90), 1.1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and event.position().y() < 52:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None


class TxManualModeDialog(_TxGlassDialogBase):
    """8-node EC fan curves, GPU TGP/Dynamic Boost/Temp wall, and CPU Boost editor."""

    def __init__(
        self,
        manual_cfg: dict[str, Any],
        capabilities: dict[str, Any],
        get_bios_curve_fn: Callable[[str, str], dict[str, list[int]]],
        on_save_fn: Callable[[dict[str, Any], bool], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(940, 560, "🎛️ 手动模式编辑器 · 8 节点风扇曲线与功耗墙", parent)
        self._draft = copy.deepcopy(manual_cfg)
        self._cap = capabilities
        self._get_bios_curve = get_bios_curve_fn
        self._on_save = on_save_fn
        self._active_fan = "cpu"
        self._build_content()
        self._sync_ui()

    def update_live_temps(self, cpu_temp: int | None, gpu_temp: int | None, cpu_rpm: int, gpu_rpm: int) -> None:
        self._fan_tabs.set_label("cpu", f"CPU 风扇 {cpu_temp if cpu_temp is not None else '--'}°C · {cpu_rpm}")
        self._fan_tabs.set_label("gpu", f"GPU 风扇 {gpu_temp if gpu_temp is not None else '--'}°C · {gpu_rpm}")
        self._canvas.set_live_temp(gpu_temp if self._active_fan == "gpu" else cpu_temp)

    def _build_content(self) -> None:
        body = QHBoxLayout()
        body.setSpacing(14)
        self.body_lay.addLayout(body, 1)

        left_card = QFrame()
        left_card.setStyleSheet("QFrame { background: rgba(17, 25, 44, 210); border: 1px solid rgba(255,255,255,20); border-radius: 14px; }")
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(14, 12, 14, 12)
        left_lay.setSpacing(9)

        tb = QHBoxLayout()
        self._fan_tabs = TxSegmentedPills([("cpu", "CPU 风扇"), ("gpu", "GPU 风扇")])
        self._fan_tabs.selectionChanged.connect(self._on_fan_tab_changed)
        tb.addWidget(self._fan_tabs)
        tb.addStretch()
        left_lay.addLayout(tb)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lp = QLabel("BIOS 预设:")
        lp.setStyleSheet("font-size: 11.5px; color: #94a3b8; border: none;")
        preset_row.addWidget(lp)
        for key, text, accent in (
            ("silent", "安静默认", False),
            ("performance", "性能默认", False),
            ("turbo", "增强默认", False),
            ("max", "极限散热", True),
        ):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(244,114,182,36); color: #fbcfe8; border: 1px solid rgba(244,114,182,110); border-radius: 7px; padding: 3px 10px; font-size: 11.5px; }"
                if accent
                else "QPushButton { background: rgba(255,255,255,10); color: #cbd5e1; border: 1px solid rgba(255,255,255,20); border-radius: 7px; padding: 3px 10px; font-size: 11.5px; }"
            )
            b.clicked.connect(lambda _c=False, k=key: self._apply_preset(k))
            preset_row.addWidget(b)
        preset_row.addStretch()
        left_lay.addLayout(preset_row)

        self._canvas = TxFanCurveCanvas()
        self._canvas.curveChanged.connect(self._on_curve_edited)
        left_lay.addWidget(self._canvas, 1)

        pts_row = QHBoxLayout()
        pts_row.setSpacing(5)
        self._pt_labels: list[QLabel] = []
        for _ in range(8):
            chip = QLabel("--")
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(
                "background: rgba(255,255,255,9); border: 1px solid rgba(255,255,255,18); "
                "border-radius: 7px; padding: 3px 2px; font-size: 10.5px; color: #e2e8f0;"
            )
            pts_row.addWidget(chip)
            self._pt_labels.append(chip)
        left_lay.addLayout(pts_row)
        body.addWidget(left_card, 13)

        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        gpu_card = QFrame()
        gpu_card.setStyleSheet("QFrame { background: rgba(17, 25, 44, 210); border: 1px solid rgba(255,255,255,20); border-radius: 14px; }")
        gpu_lay = QVBoxLayout(gpu_card)
        gpu_lay.setContentsMargins(14, 12, 14, 14)
        gpu_lay.setSpacing(10)

        gh = QHBoxLayout()
        gt = QLabel("GPU 功耗与温控")
        gt.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc; border: none;")
        self._lbl_tgp_total = QLabel("总 TGP: 115 W")
        self._lbl_tgp_total.setStyleSheet(
            "background: rgba(45,212,191,34); color: #5eead4; border: 1px solid rgba(45,212,191,90); "
            "border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
        )
        gh.addWidget(gt)
        gh.addStretch()
        gh.addWidget(self._lbl_tgp_total)
        gpu_lay.addLayout(gh)

        base_tgp = int(self._cap.get("gpu_base_tgp", 55))
        max_extra = int(self._cap.get("gpu_max_extra_tgp", 45))
        max_boost = int(self._cap.get("gpu_boost_max", 15))
        self._s_gpu_extra, self._v_gpu_extra = self._make_slider(gpu_lay, f"GPU 额外功耗 (基础 {base_tgp}W+)", 0, max(1, max_extra // 5), 1)
        self._s_gpu_boost, self._v_gpu_boost = self._make_slider(gpu_lay, "Dynamic Boost 动态加速", 5, max_boost, 1)
        self._s_gpu_temp, self._v_gpu_temp = self._make_slider(gpu_lay, "GPU 温度墙目标", 75, 87, 1)
        if not self._cap.get("gpu_power_control", True):
            self._s_gpu_extra.setEnabled(False)
        if not self._cap.get("gpu_boost_control", True):
            self._s_gpu_boost.setEnabled(False)
        if not self._cap.get("gpu_temp_control", True):
            self._s_gpu_temp.setEnabled(False)
        right_col.addWidget(gpu_card)

        cpu_card = QFrame()
        cpu_card.setStyleSheet("QFrame { background: rgba(17, 25, 44, 210); border: 1px solid rgba(255,255,255,20); border-radius: 14px; }")
        cpu_lay = QVBoxLayout(cpu_card)
        cpu_lay.setContentsMargins(14, 12, 14, 14)
        cpu_lay.setSpacing(10)

        ct = QLabel("CPU 睿频与最大处理器状态")
        ct.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc; border: none;")
        cpu_lay.addWidget(ct)
        self._combo_boost = QComboBox()
        for val in (0, 1, 2, 3, 4):
            self._combo_boost.addItem(f"{val} · {CPU_BOOST_LABELS[val]}", val)
        self._combo_boost.setStyleSheet(
            "QComboBox { background: #162138; color: #f8fafc; border: 1px solid rgba(148,163,184,60); border-radius: 8px; padding: 6px 10px; }"
            "QComboBox QAbstractItemView { background: #141e33; color: #f8fafc; selection-background-color: rgba(45,212,191,68); }"
        )
        self._combo_boost.currentIndexChanged.connect(self._on_sliders_changed)
        cpu_lay.addWidget(self._combo_boost)
        self._s_cpu_max, self._v_cpu_max = self._make_slider(cpu_lay, "最大处理器状态", 50, 100, 1)
        right_col.addWidget(cpu_card)
        right_col.addStretch()
        body.addLayout(right_col, 9)

        foot = QHBoxLayout()
        btn_reset = QPushButton("恢复 BIOS 默认曲线")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_both_bios)
        btn_save = QPushButton("仅保存配置")
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.clicked.connect(lambda: self._finish(False))
        btn_apply = QPushButton("保存并立即应用到硬件")
        btn_apply.setCursor(Qt.PointingHandCursor)
        btn_apply.setStyleSheet(
            "QPushButton { background: #14b8a6; color: #04131a; border: none; border-radius: 9px; padding: 7px 18px; font-weight: 700; }"
            "QPushButton:hover { background: #2dd4bf; }"
        )
        btn_apply.clicked.connect(lambda: self._finish(True))
        foot.addWidget(btn_reset)
        foot.addStretch()
        foot.addWidget(btn_save)
        foot.addWidget(btn_apply)
        self.body_lay.addLayout(foot)

    def _make_slider(self, parent_lay: QVBoxLayout, label: str, lo: int, hi: int, step: int):
        top = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setStyleSheet("font-size: 11.5px; color: #cbd5e1; border: none;")
        val_lbl = QLabel("--")
        val_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #f8fafc; border: none;")
        top.addWidget(lbl)
        top.addStretch()
        top.addWidget(val_lbl)
        parent_lay.addLayout(top)
        sl = QSlider(Qt.Horizontal)
        sl.setStyleSheet(TX_SLIDER_QSS)
        sl.setRange(lo, hi)
        sl.setSingleStep(step)
        sl.setPageStep(step)
        sl.valueChanged.connect(self._on_sliders_changed)
        parent_lay.addWidget(sl)
        return sl, val_lbl

    def _sync_ui(self) -> None:
        curve = self._draft["gpu_curve"] if self._active_fan == "gpu" else self._draft["cpu_curve"]
        self._canvas.set_curve(curve)
        self._refresh_pt_chips(curve)
        for w in (self._s_gpu_extra, self._s_gpu_boost, self._s_gpu_temp, self._s_cpu_max, self._combo_boost):
            w.blockSignals(True)
        self._s_gpu_extra.setValue(int(self._draft.get("gpu_extra_tgp", 45)) // 5)
        self._s_gpu_boost.setValue(int(self._draft.get("gpu_dynamic_boost", 15)))
        self._s_gpu_temp.setValue(int(self._draft.get("gpu_temp_target", 87)))
        self._s_cpu_max.setValue(int(self._draft.get("cpu_max_state", 100)))
        idx = self._combo_boost.findData(int(self._draft.get("cpu_boost_mode", 0)))
        self._combo_boost.setCurrentIndex(idx if idx >= 0 else 0)
        for w in (self._s_gpu_extra, self._s_gpu_boost, self._s_gpu_temp, self._s_cpu_max, self._combo_boost):
            w.blockSignals(False)
        self._on_sliders_changed()

    def _refresh_pt_chips(self, curve: dict[str, list[int]]) -> None:
        for i in range(8):
            self._pt_labels[i].setText(f"<span style='color:#94a3b8'>{curve['temps'][i]}°C</span><br><b>{curve['speeds'][i]}%</b>")

    def _on_fan_tab_changed(self, fan: object) -> None:
        self._active_fan = str(fan)
        curve = self._draft["gpu_curve"] if self._active_fan == "gpu" else self._draft["cpu_curve"]
        self._canvas.set_curve(curve)
        self._refresh_pt_chips(curve)

    def _on_curve_edited(self, curve: dict[str, list[int]]) -> None:
        self._draft["gpu_curve" if self._active_fan == "gpu" else "cpu_curve"] = curve
        self._refresh_pt_chips(curve)

    def _on_sliders_changed(self) -> None:
        base_tgp = int(self._cap.get("gpu_base_tgp", 55))
        extra = self._s_gpu_extra.value() * 5
        boost = self._s_gpu_boost.value()
        temp = self._s_gpu_temp.value()
        cpu_max = self._s_cpu_max.value()
        b_data = self._combo_boost.currentData()
        boost_mode = int(b_data) if b_data is not None else 0

        self._v_gpu_extra.setText(f"+{extra} W ({base_tgp + extra} W)")
        self._v_gpu_boost.setText(f"+{boost} W")
        self._v_gpu_temp.setText(f"{temp} °C")
        self._v_cpu_max.setText(f"{cpu_max} %")
        self._lbl_tgp_total.setText(f"总 TGP: {base_tgp + extra + boost} W")

        self._draft["gpu_extra_tgp"] = extra
        self._draft["gpu_dynamic_boost"] = boost
        self._draft["gpu_temp_target"] = temp
        self._draft["cpu_max_state"] = cpu_max
        self._draft["cpu_boost_mode"] = boost_mode

    def _apply_preset(self, preset: str) -> None:
        if preset == "max":
            curve = {"temps": [25, 40, 50, 58, 65, 72, 78, 84], "speeds": [35, 50, 62, 74, 84, 92, 98, 100]}
        else:
            curve = self._get_bios_curve(self._active_fan, preset)
        self._draft["gpu_curve" if self._active_fan == "gpu" else "cpu_curve"] = curve
        self._canvas.set_curve(curve)
        self._refresh_pt_chips(curve)

    def _reset_both_bios(self) -> None:
        self._draft["cpu_curve"] = self._get_bios_curve("cpu", "turbo")
        self._draft["gpu_curve"] = self._get_bios_curve("gpu", "turbo")
        self._sync_ui()

    def _finish(self, apply_now: bool) -> None:
        self._on_sliders_changed()
        self._on_save(self._draft, apply_now)
        self.accept()


class TxSysInfoDialog(_TxGlassDialogBase):
    """Hardware specs & real-time control audit log dialog."""

    def __init__(
        self,
        static_info: dict[str, Any],
        capabilities: dict[str, Any],
        logs: list[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(600, 470, "📋 硬件规格与控制日志", parent)

        card = QFrame()
        card.setStyleSheet("QFrame { background: rgba(17, 25, 44, 210); border: 1px solid rgba(255,255,255,20); border-radius: 14px; }")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(9)

        items = [
            ("机型标识", static_info.get("model_full", "--")),
            ("处理器", static_info.get("cpu_name", "--")),
            ("核心 / 线程", f"{static_info.get('cpu_cores', '--')} 核 / {static_info.get('cpu_threads', '--')} 线程"),
            ("独立显卡", static_info.get("gpu_spec", "--")),
            ("内存速率", f"{static_info.get('ram_speed_mts', 5600)} MT/s"),
            ("ATKACPI 驱动", "已连接（独立控制）" if capabilities.get("connected") else "未连接"),
            (
                "GPU 功耗控制",
                f"支持（{capabilities.get('gpu_base_tgp', 55)}W + {capabilities.get('gpu_max_extra_tgp', 45)}W + {capabilities.get('gpu_boost_max', 15)}W）"
                if capabilities.get("gpu_power_control")
                else "只读",
            ),
            ("8 节点风扇曲线", "支持 EC 原生写入" if capabilities.get("fan_curve") else "不支持"),
        ]
        for idx, (k, v) in enumerate(items):
            box = QVBoxLayout()
            box.setSpacing(1)
            kl = QLabel(k)
            kl.setStyleSheet("font-size: 10.5px; color: #94a3b8; border: none;")
            vl = QLabel(str(v))
            vl.setStyleSheet("font-size: 12px; font-weight: 600; color: #f8fafc; border: none;")
            vl.setWordWrap(True)
            box.addWidget(kl)
            box.addWidget(vl)
            grid.addLayout(box, idx // 2, idx % 2)
        self.body_lay.addWidget(card)

        armoury = bool(static_info.get("armoury_running"))
        notice = QLabel(
            "检测到奥创中心服务仍在运行：Aurora 已直接调用华硕官方驱动 ATKACPI，卸载奥创后保留 ASUS System Control Interface v3 即可继续使用。"
            if armoury
            else "纯净独立运行中：未检测到奥创后台服务，已通过 ATKACPI 驱动独立接管硬件控制。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet(
            "background: rgba(45,212,191,20); border: 1px solid rgba(45,212,191,72); "
            "border-radius: 10px; padding: 8px 12px; font-size: 11px; color: #99f6e4;"
        )
        self.body_lay.addWidget(notice)

        lbl_log = QLabel("最近硬件控制日志")
        lbl_log.setStyleSheet("font-size: 12px; font-weight: 600; color: #cbd5e1;")
        self.body_lay.addWidget(lbl_log)

        log_view = QPlainTextEdit()
        log_view.setReadOnly(True)
        log_view.setPlainText("\n".join(logs) if logs else "暂无操作记录")
        log_view.setStyleSheet(
            "QPlainTextEdit { background: #090f1d; color: #cbd5e1; "
            "border: 1px solid rgba(255,255,255,20); border-radius: 10px; "
            "padding: 8px; font-family: Consolas, monospace; font-size: 11px; }"
        )
        self.body_lay.addWidget(log_view, 1)


# ---------------------------------------------------------------------------
# Async Hardware Worker Bridge
# ---------------------------------------------------------------------------


class _TxAsyncBridge(QObject):
    """Single daemon thread running all ATKACPI / NVML / powrprof work off the UI thread."""

    snapshotReady = Signal(dict)
    commandDone = Signal(str, dict)

    def __init__(self, manager: TxHardwareManager, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mgr = manager
        self._q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="AuroraTxWorker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(("__stop__", None))

    def enqueue(self, cmd: str, payload: Any = None) -> None:
        if not self._stop.is_set():
            self._q.put((cmd, payload))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                cmd, payload = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if cmd == "__stop__" or self._stop.is_set():
                break

            # Coalesce multiple queued polls so UI never falls behind
            if cmd in ("poll_full", "poll_light"):
                pending: list[tuple[str, Any]] = []
                while True:
                    try:
                        nc, np = self._q.get_nowait()
                        if nc == cmd:
                            continue
                        pending.append((nc, np))
                    except queue.Empty:
                        break
                for item in pending:
                    self._q.put(item)

            try:
                if cmd == "poll_full":
                    self.snapshotReady.emit(self._mgr.read_full_snapshot())
                elif cmd == "poll_light":
                    self.snapshotReady.emit(self._mgr.read_light_snapshot())
                elif cmd == "switch_mode":
                    mode_key, cfg = payload
                    self.commandDone.emit(cmd, self._mgr.switch_mode(mode_key, cfg))
                elif cmd == "apply_manual":
                    manual_cfg, cfg, apply_now = payload
                    self.commandDone.emit(cmd, self._mgr.apply_manual_profile(manual_cfg, cfg, apply_now))
                elif cmd == "set_boost":
                    boost_mode, max_state, cfg = payload
                    self.commandDone.emit(cmd, self._mgr.set_cpu_boost(boost_mode, max_state, cfg))
                elif cmd == "set_boost_lock":
                    locked, cfg = payload
                    self.commandDone.emit(cmd, self._mgr.set_boost_lock_all_modes(locked, cfg))
                elif cmd == "set_battery_limit":
                    limit, cfg = payload
                    self.commandDone.emit(cmd, self._mgr.set_battery_limit(limit, cfg))
                elif cmd == "verify_boost":
                    self.commandDone.emit(cmd, self._mgr.verify_and_enforce_boost(payload))
                elif cmd == "startup_restore":
                    self.commandDone.emit(cmd, self._mgr.apply_startup_restore(payload))
            except Exception as exc:
                self.commandDone.emit(cmd, {"ok": False, "message": str(exc)})


# ---------------------------------------------------------------------------
# Settings Center Page: TxControlPanel
# ---------------------------------------------------------------------------


class TxControlPanel(QWidget):
    """Embedded TX Gaming hardware console page inside AuroraSettingsWindow."""

    configChanged = Signal(dict)
    liveSnapshotUpdated = Signal(dict)

    def __init__(
        self,
        tx_cfg: dict[str, Any] | None = None,
        manager: TxHardwareManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._mgr = manager or get_shared_tx_manager()
        self._cfg = normalize_tx_cfg(tx_cfg)
        self._closed = False
        self._last_snap: dict[str, Any] | None = None
        self._manual_dialog: TxManualModeDialog | None = None
        self._current_mode = self._cfg["current_mode"]
        self._palette = get_tx_palette(self._current_mode)

        self._bridge = _TxAsyncBridge(self._mgr, self)
        self._bridge.snapshotReady.connect(self._on_snapshot)
        self._bridge.commandDone.connect(self._on_command_done)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(lambda: self._bridge.enqueue("poll_full"))

        self._verify_timer = QTimer(self)
        self._verify_timer.setSingleShot(True)
        self._verify_timer.setInterval(650)
        self._verify_timer.timeout.connect(lambda: self._bridge.enqueue("verify_boost", dict(self._cfg)))

        self._build_ui()
        self._apply_mode_visuals(self._current_mode)
        self._sync_controls_from_cfg()

    def start_polling(self) -> None:
        if self._closed:
            return
        self._bridge.enqueue("poll_full")
        if not self._poll_timer.isActive():
            self._poll_timer.start()

    def pause_polling(self) -> None:
        self._poll_timer.stop()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._poll_timer.stop()
        self._verify_timer.stop()
        self._bridge.stop()

    def sync_external_cfg(self, cfg: dict[str, Any]) -> None:
        self._cfg = normalize_tx_cfg(cfg)
        self._apply_mode_visuals(self._cfg["current_mode"])
        self._sync_controls_from_cfg()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(13)

        # Header
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        t = QLabel("⚡ 天选硬件控制台")
        t.setProperty("class", "pageTitle")
        s = QLabel("直连华硕 ATKACPI · 实时监控 · 性能模式 · 跨模式锁定 CPU 睿频")
        s.setProperty("class", "pageSub")
        title_col.addWidget(t)
        title_col.addWidget(s)
        hdr.addLayout(title_col, 1)

        self._lbl_acpi_pill = QLabel("● 检测中")
        self._lbl_acpi_pill.setStyleSheet(
            "background: rgba(255,255,255,10); color: #94a3b8; border: 1px solid rgba(255,255,255,20); "
            "border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
        )
        hdr.addWidget(self._lbl_acpi_pill)

        btn_info = QPushButton("📋 硬件日志")
        btn_info.setCursor(Qt.PointingHandCursor)
        btn_info.clicked.connect(self._open_info_dialog)
        hdr.addWidget(btn_info)

        btn_manual = QPushButton("🎛️ 手动曲线编辑器")
        btn_manual.setObjectName("primaryBtn")
        btn_manual.setCursor(Qt.PointingHandCursor)
        btn_manual.clicked.connect(self._open_manual_dialog)
        hdr.addWidget(btn_manual)
        lay.addLayout(hdr)

        # Hero Quick-Control Card (Specs + Battery Health + CPU Boost + Lock Toggle)
        hero = QFrame()
        hero.setProperty("class", "sectionCard")
        hero_lay = QHBoxLayout(hero)
        hero_lay.setContentsMargins(16, 13, 16, 13)
        hero_lay.setSpacing(16)

        left_info = QVBoxLayout()
        left_info.setSpacing(6)
        self._lbl_model = QLabel("TX Gaming")
        self._lbl_model.setStyleSheet("font-size: 16px; font-weight: 700; color: #f8fafc;")
        self._lbl_cpu_spec = QLabel("正在读取处理器规格...")
        self._lbl_cpu_spec.setStyleSheet(
            "background: rgba(255,255,255,9); border: 1px solid rgba(255,255,255,18); "
            "border-radius: 7px; padding: 3px 9px; font-size: 11px; color: #e2e8f0;"
        )
        self._lbl_gpu_spec = QLabel("正在读取显卡规格...")
        self._lbl_gpu_spec.setStyleSheet(
            "background: rgba(45,212,191,18); border: 1px solid rgba(45,212,191,58); "
            "border-radius: 7px; padding: 3px 9px; font-size: 11px; color: #ccfbf1;"
        )
        mini_row = QHBoxLayout()
        mini_row.setSpacing(12)
        self._val_battery = QLabel("电源：--")
        self._val_battery.setStyleSheet("font-size: 11.5px; color: #cbd5e1;")
        self._val_gpu_power = QLabel("GPU 功耗：-- W")
        self._val_gpu_power.setStyleSheet("font-size: 11.5px; font-weight: 700; color: #5eead4;")
        self._val_scheme = QLabel("方案：--")
        self._val_scheme.setStyleSheet("font-size: 11.5px; color: #94a3b8;")
        mini_row.addWidget(self._val_battery)
        mini_row.addWidget(self._val_gpu_power)
        mini_row.addWidget(self._val_scheme)
        mini_row.addStretch()

        left_info.addWidget(self._lbl_model)
        left_info.addWidget(self._lbl_cpu_spec)
        left_info.addWidget(self._lbl_gpu_spec)
        left_info.addLayout(mini_row)
        hero_lay.addLayout(left_info, 11)

        vsep = QFrame()
        vsep.setFixedWidth(1)
        vsep.setStyleSheet("background: rgba(255,255,255,16);")
        hero_lay.addWidget(vsep)

        right_ctrl = QVBoxLayout()
        right_ctrl.setSpacing(8)

        bat_row = QHBoxLayout()
        bl = QLabel("电池养护上限")
        bl.setStyleSheet("font-size: 12px; color: #e2e8f0; font-weight: 500;")
        self._bat_pills = TxSegmentedPills([(60, "60%"), (80, "80%"), (100, "100%")], compact=True)
        self._bat_pills.selectionChanged.connect(self._on_battery_limit_clicked)
        bat_row.addWidget(bl)
        bat_row.addStretch()
        bat_row.addWidget(self._bat_pills)
        right_ctrl.addLayout(bat_row)

        boost_row = QHBoxLayout()
        b_lbl = QLabel("CPU 睿频策略")
        b_lbl.setStyleSheet("font-size: 12px; color: #e2e8f0; font-weight: 600;")
        self._boost_pills = TxSegmentedPills(list(CPU_BOOST_QUICK_OPTIONS), compact=True)
        self._boost_pills.selectionChanged.connect(self._on_quick_boost_clicked)
        boost_row.addWidget(b_lbl)
        boost_row.addStretch()
        boost_row.addWidget(self._boost_pills)
        right_ctrl.addLayout(boost_row)

        lock_row = QHBoxLayout()
        lock_txt = QVBoxLayout()
        lock_txt.setSpacing(1)
        lt = QLabel("跨模式锁定 CPU 睿频")
        lt.setStyleSheet("font-size: 11.5px; color: #cbd5e1; font-weight: 600;")
        ld = QLabel("同步写入全部 Windows 电源方案，切换模式/重启/唤醒永不重置")
        ld.setStyleSheet("font-size: 10px; color: #94a3b8;")
        lock_txt.addWidget(lt)
        lock_txt.addWidget(ld)
        self._sw_boost_lock = _TxToggleSwitch(bool(self._cfg["cpu_boost_lock_all_modes"]))
        self._sw_boost_lock.toggled.connect(self._on_boost_lock_toggled)
        lock_row.addLayout(lock_txt, 1)
        lock_row.addWidget(self._sw_boost_lock)
        right_ctrl.addLayout(lock_row)

        self._lbl_status = QLabel("已就绪 · 睿频策略已持久化保存")
        self._lbl_status.setStyleSheet("font-size: 11px; color: #5eead4;")
        right_ctrl.addWidget(self._lbl_status)
        hero_lay.addLayout(right_ctrl, 10)
        lay.addWidget(hero)

        # 5-Mode Dock
        dock_card = QFrame()
        dock_card.setProperty("class", "sectionCard")
        dock_lay = QHBoxLayout(dock_card)
        dock_lay.setContentsMargins(8, 8, 8, 8)
        dock_lay.setSpacing(8)
        self._mode_buttons: dict[str, TxModeDockCard] = {}
        for mkey, mlabel, msub in TX_MODE_META:
            btn = TxModeDockCard(mkey, mlabel, msub)
            btn.clicked.connect(lambda _c=False, k=mkey: self._on_mode_clicked(k))
            if mkey == "manual":
                btn.setToolTip("单击启用手动配置 · 双击打开 8 节点曲线编辑器")
                btn.doubleClicked.connect(lambda _k: self._open_manual_dialog())
            dock_lay.addWidget(btn)
            self._mode_buttons[mkey] = btn
        lay.addWidget(dock_card)

        # 2x2 Real-Time Telemetry Matrix
        grid = QGridLayout()
        grid.setSpacing(12)

        cpu_card, cpu_lay, self._pill_cpu_temp = self._make_metric_card("CPU", "-- °C")
        self._val_cpu_freq, self._bar_cpu_freq = self._add_bar_row(cpu_lay, "频率")
        self._val_cpu_usage, self._bar_cpu_usage = self._add_bar_row(cpu_lay, "使用率")
        self._val_ram_speed = self._add_kv_row(cpu_lay, "内存频率")
        self._val_cpu_volt = self._add_kv_row(cpu_lay, "电压")
        self._val_cpu_peak = self._add_kv_row(cpu_lay, "单核峰值")
        self._spark_cpu = TxSparkline("CPU 负载趋势")
        cpu_lay.addWidget(self._spark_cpu)
        grid.addWidget(cpu_card, 0, 0)

        gpu_card, gpu_lay, self._pill_gpu_temp = self._make_metric_card("GPU", "-- °C")
        self._val_gpu_freq, self._bar_gpu_freq = self._add_bar_row(gpu_lay, "频率", show_marker=True)
        self._val_gpu_usage, self._bar_gpu_usage = self._add_bar_row(gpu_lay, "使用率")
        self._val_gpu_mem = self._add_kv_row(gpu_lay, "显存频率")
        self._val_gpu_volt = self._add_kv_row(gpu_lay, "电压")
        self._val_gpu_tgp = self._add_kv_row(gpu_lay, "Max TGP")
        self._spark_gpu = TxSparkline("GPU 负载趋势")
        gpu_lay.addWidget(self._spark_gpu)
        grid.addWidget(gpu_card, 0, 1)

        fan_card, fan_lay, self._pill_fan_state = self._make_metric_card("风扇", "散热中")
        self._val_cpu_fan, self._bar_cpu_fan = self._add_bar_row(fan_lay, "CPU 风扇")
        self._val_gpu_fan, self._bar_gpu_fan = self._add_bar_row(fan_lay, "GPU 风扇")
        self._val_fan_noise, self._bar_fan_noise = self._add_bar_row(fan_lay, "风扇音量")
        fan_lay.addStretch()
        grid.addWidget(fan_card, 1, 0)

        mem_card, mem_lay, self._pill_ram_pct = self._make_metric_card("内存与存储", "RAM --%")
        self._val_storage, self._bar_storage = self._add_bar_row(mem_lay, "存储")
        self._val_ram, self._bar_ram = self._add_bar_row(mem_lay, "RAM")
        self._val_vram = self._add_kv_row(mem_lay, "显存 (VRAM)")
        self._val_ram_avail = self._add_kv_row(mem_lay, "可用内存")
        self._lbl_drives_inline = QLabel("")
        self._lbl_drives_inline.setStyleSheet("font-size: 10.5px; color: #94a3b8;")
        mem_lay.addWidget(self._lbl_drives_inline)
        mem_lay.addStretch()
        grid.addWidget(mem_card, 1, 1)

        lay.addLayout(grid, 1)

        self._all_bars = [
            self._bar_cpu_freq, self._bar_cpu_usage, self._bar_gpu_freq, self._bar_gpu_usage,
            self._bar_cpu_fan, self._bar_gpu_fan, self._bar_fan_noise, self._bar_storage, self._bar_ram,
        ]
        self._all_sparks = [self._spark_cpu, self._spark_gpu]

        # Populate static info safely
        QTimer.singleShot(40, self._load_static_info)

    def _load_static_info(self) -> None:
        if self._closed:
            return
        try:
            st = self._mgr.get_static_info()
            self._lbl_model.setText(f"{st.get('brand_title', 'TX Gaming')}  ·  {st.get('model_code', '')}")
            cpu_short = str(st.get("cpu_name", "")).replace("w/ Radeon 780M Graphics", "").strip()
            self._lbl_cpu_spec.setText(f"{cpu_short}  ·  {st.get('cpu_cores', 8)}C/{st.get('cpu_threads', 16)}T")
            gpu_short = str(st.get("gpu_spec", "")).replace("NVIDIA GeForce ", "").replace("Laptop GPU ", "")
            self._lbl_gpu_spec.setText(gpu_short)
            self._update_acpi_pill(bool(self._mgr.acpi.is_connected()))
        except Exception:
            pass

    def _make_metric_card(self, title: str, pill_text: str) -> tuple[QFrame, QVBoxLayout, QLabel]:
        card = QFrame()
        card.setProperty("class", "sectionCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(15, 11, 15, 11)
        lay.setSpacing(5)
        hdr = QHBoxLayout()
        t = QLabel(title)
        t.setStyleSheet("font-size: 14.5px; font-weight: 700; color: #f8fafc;")
        pill = QLabel(pill_text)
        pill.setStyleSheet(
            "background: rgba(255,255,255,10); color: #cbd5e1; "
            "border: 1px solid rgba(255,255,255,22); border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        hdr.addWidget(t)
        hdr.addStretch()
        hdr.addWidget(pill)
        lay.addLayout(hdr)
        return card, lay, pill

    def _add_bar_row(self, parent_lay: QVBoxLayout, label: str, show_marker: bool = False) -> tuple[QLabel, TxProgressBar]:
        top = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        val = QLabel("--")
        val.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #f8fafc;")
        top.addWidget(lbl)
        top.addStretch()
        top.addWidget(val)
        parent_lay.addLayout(top)
        bar = TxProgressBar(show_marker=show_marker)
        parent_lay.addWidget(bar)
        return val, bar

    def _add_kv_row(self, parent_lay: QVBoxLayout, label: str) -> QLabel:
        row = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        val = QLabel("--")
        val.setStyleSheet("font-size: 11.5px; font-weight: 600; color: #e2e8f0;")
        row.addWidget(lbl)
        row.addStretch()
        row.addWidget(val)
        parent_lay.addLayout(row)
        return val

    def _update_acpi_pill(self, connected: bool) -> None:
        if connected:
            self._lbl_acpi_pill.setText("● ATKACPI 已连接")
            self._lbl_acpi_pill.setStyleSheet(
                "background: rgba(52,211,153,24); color: #6ee7b7; border: 1px solid rgba(52,211,153,85); "
                "border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )
        else:
            self._lbl_acpi_pill.setText("● ACPI 离线")
            self._lbl_acpi_pill.setStyleSheet(
                "background: rgba(244,63,94,28); color: #fda4af; border: 1px solid rgba(251,113,133,85); "
                "border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )

    def _apply_temp_pill(self, pill: QLabel, temp: int | None) -> None:
        if temp is None:
            pill.setText("-- °C")
            pill.setStyleSheet(
                "background: rgba(255,255,255,10); color: #94a3b8; border: 1px solid rgba(255,255,255,22); "
                "border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
            )
            return
        pill.setText(f"● {temp} °C")
        if temp >= 85:
            pill.setStyleSheet(
                "background: rgba(244,63,94,38); color: #fda4af; border: 1px solid rgba(251,113,133,110); "
                "border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
            )
        elif temp >= 72:
            pill.setStyleSheet(
                "background: rgba(245,158,11,34); color: #fde68a; border: 1px solid rgba(251,191,36,105); "
                "border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
            )
        else:
            pill.setStyleSheet(
                "background: rgba(52,211,153,24); color: #6ee7b7; border: 1px solid rgba(52,211,153,75); "
                "border-radius: 7px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
            )

    def _apply_mode_visuals(self, mode_key: str) -> None:
        self._current_mode = mode_key
        self._palette = get_tx_palette(mode_key)
        for k, btn in self._mode_buttons.items():
            btn.set_selected(k == mode_key)
        for bar in self._all_bars:
            bar.set_palette(self._palette)
        for sp in self._all_sparks:
            sp.set_palette(self._palette)
        self._val_gpu_power.setStyleSheet(f"font-size: 11.5px; font-weight: 700; color: {self._palette.primary};")

    def _sync_controls_from_cfg(self) -> None:
        self._bat_pills.set_value(int(self._cfg["battery_limit"]), emit=False)
        bm = int(self._cfg["cpu_boost_mode"])
        if bm in (0, 4, 2):
            self._boost_pills.set_value(bm, emit=False)
        self._sw_boost_lock.setChecked(bool(self._cfg["cpu_boost_lock_all_modes"]))

    def _on_mode_clicked(self, mode_key: str) -> None:
        self._lbl_status.setText(f"正在切换至「{TX_MODE_NAMES.get(mode_key, mode_key)}」模式...")
        self._apply_mode_visuals(mode_key)
        self._bridge.enqueue("switch_mode", (mode_key, copy.deepcopy(self._cfg)))

    def _on_battery_limit_clicked(self, limit_obj: object) -> None:
        lim = int(limit_obj)
        self._lbl_status.setText(f"正在设置电池充电上限 {lim}%...")
        self._bridge.enqueue("set_battery_limit", (lim, copy.deepcopy(self._cfg)))

    def _on_quick_boost_clicked(self, boost_obj: object) -> None:
        b_mode = int(boost_obj)
        self._lbl_status.setText(f"正在应用并锁定 CPU 睿频：{CPU_BOOST_LABELS.get(b_mode, b_mode)}...")
        self._bridge.enqueue("set_boost", (b_mode, self._cfg["cpu_max_state"], copy.deepcopy(self._cfg)))

    def _on_boost_lock_toggled(self, locked: bool) -> None:
        self._bridge.enqueue("set_boost_lock", (bool(locked), copy.deepcopy(self._cfg)))

    def _open_manual_dialog(self) -> None:
        dlg = TxManualModeDialog(
            manual_cfg=self._cfg["manual"],
            capabilities=self._mgr.get_capabilities_dict(),
            get_bios_curve_fn=self._mgr.get_default_fan_curve,
            on_save_fn=lambda m_cfg, apply_now: self._bridge.enqueue(
                "apply_manual", (m_cfg, copy.deepcopy(self._cfg), apply_now)
            ),
            parent=self,
        )
        self._manual_dialog = dlg
        if self._last_snap and not self._last_snap.get("light"):
            dlg.update_live_temps(
                self._last_snap["cpu"].get("temp_c"),
                self._last_snap["gpu"].get("temp_c"),
                self._last_snap["fan"]["cpu_rpm"],
                self._last_snap["fan"]["gpu_rpm"],
            )
        dlg.exec()
        self._manual_dialog = None

    def _open_info_dialog(self) -> None:
        dlg = TxSysInfoDialog(
            static_info=self._mgr.get_static_info(),
            capabilities=self._mgr.get_capabilities_dict(),
            logs=self._mgr.get_logs(),
            parent=self,
        )
        dlg.exec()

    def _on_command_done(self, cmd: str, res: dict[str, Any]) -> None:
        if self._closed:
            return
        if "cfg" in res and isinstance(res["cfg"], dict):
            self._cfg = normalize_tx_cfg(res["cfg"])
            self._apply_mode_visuals(self._cfg["current_mode"])
            self._sync_controls_from_cfg()
            self.configChanged.emit(copy.deepcopy(self._cfg))
        if res.get("active_scheme"):
            self._val_scheme.setText(f"方案：{res['active_scheme']}")
        msg = res.get("message")
        if msg:
            self._lbl_status.setText(str(msg))
        elif res.get("drifted"):
            self._lbl_status.setText("检测到系统改写 CPU 睿频，已自动恢复锁定值")
        if cmd in ("switch_mode", "apply_manual"):
            self._verify_timer.start()

    def _on_snapshot(self, snap: dict[str, Any]) -> None:
        if self._closed or snap.get("light"):
            return
        self._last_snap = snap
        self._update_acpi_pill(bool(snap.get("acpi_connected")))
        self.liveSnapshotUpdated.emit(snap)

        cpu = snap["cpu"]
        self._val_cpu_freq.setText(f"{cpu['clock_mhz']} MHz")
        self._bar_cpu_freq.set_ratio(cpu["clock_mhz"] / max(cpu.get("max_mhz", 5100), 3800))
        self._val_cpu_usage.setText(f"{cpu['usage_percent']} %")
        self._bar_cpu_usage.set_ratio(cpu["usage_percent"] / 100.0)
        self._val_ram_speed.setText(f"{cpu['ram_speed_mts']} MT/s")
        self._apply_temp_pill(self._pill_cpu_temp, cpu.get("temp_c"))
        volt_tag = "实时" if cpu.get("voltage_live") else "标称"
        self._val_cpu_volt.setText(f"{cpu['voltage_mv']} mV ({volt_tag})" if cpu.get("voltage_mv") else "-- mV")
        self._val_cpu_peak.setText(f"{cpu['peak_mhz']} MHz")
        self._spark_cpu.push_ratio(cpu["usage_percent"] / 100.0)

        gpu = snap["gpu"]
        if gpu.get("sleeping"):
            self._val_gpu_freq.setText("节能休眠")
            self._bar_gpu_freq.set_ratio(0.0)
            self._val_gpu_usage.setText("0 %")
            self._bar_gpu_usage.set_ratio(0.0)
            self._val_gpu_mem.setText("-- MHz")
            self._apply_temp_pill(self._pill_gpu_temp, None)
            self._val_gpu_volt.setText("-- mV")
            self._val_gpu_tgp.setText(f"{gpu.get('max_tgp_w', 115)} W")
            self._val_gpu_power.setText("GPU：休眠中")
            self._spark_gpu.push_ratio(0.0)
        else:
            max_clk = max(gpu.get("max_clock_mhz", 2800), gpu["clock_mhz"], 2400)
            base_clk = gpu.get("base_clock_mhz", 1440)
            self._val_gpu_freq.setText(f"{gpu['clock_mhz']} MHz")
            self._bar_gpu_freq.set_ratio(gpu["clock_mhz"] / max_clk)
            self._bar_gpu_freq.set_marker(base_clk / max_clk, f"Base Clock · {base_clk} MHz")
            self._val_gpu_usage.setText(f"{gpu['usage_percent']} %")
            self._bar_gpu_usage.set_ratio(gpu["usage_percent"] / 100.0)
            self._val_gpu_mem.setText(f"{gpu['mem_clock_mhz']} MHz")
            self._apply_temp_pill(self._pill_gpu_temp, gpu.get("temp_c"))
            self._val_gpu_volt.setText(f"{gpu['voltage_mv']} mV" if gpu.get("voltage_mv") is not None else "-- mV")
            self._val_gpu_tgp.setText(f"{gpu['max_tgp_w']} W")
            self._val_gpu_power.setText(f"GPU 功耗：{float(gpu.get('power_w', 0.0)):.1f} W")
            self._spark_gpu.push_ratio(gpu["usage_percent"] / 100.0)

        fan = snap["fan"]
        max_rpm = fan.get("max_rpm", 6200)
        avg_rpm = (fan["cpu_rpm"] + fan["gpu_rpm"]) // 2
        if avg_rpm == 0:
            self._pill_fan_state.setText("● 零噪停转")
        elif avg_rpm < 3000:
            self._pill_fan_state.setText("● 轻音运行")
        elif avg_rpm < 4500:
            self._pill_fan_state.setText("● 均衡风道")
        else:
            self._pill_fan_state.setText("● 强效散热")
        self._val_cpu_fan.setText(f"{fan['cpu_rpm']} RPM")
        self._bar_cpu_fan.set_ratio(fan["cpu_rpm"] / max_rpm)
        self._val_gpu_fan.setText(f"{fan['gpu_rpm']} RPM")
        self._bar_gpu_fan.set_ratio(fan["gpu_rpm"] / max_rpm)
        self._val_fan_noise.setText(f"{float(fan['noise_dba']):.1f} dBA")
        self._bar_fan_noise.set_ratio(min(1.0, fan["noise_dba"] / 55.0))

        mem = snap["memory"]
        self._pill_ram_pct.setText(f"RAM {mem['ram_percent']:.0f}%")
        self._val_storage.setText(f"{mem['storage_used_gb']:.1f} / {mem['storage_total_gb']:.1f} GB")
        self._bar_storage.set_ratio(mem["storage_percent"] / 100.0)
        drives = mem.get("drives", [])
        if drives:
            tip = "\n".join(f"本地磁盘 ({d['drive']}) {d['used_gb']:.1f}/{d['total_gb']:.1f} GB ({d['percent']}%)" for d in drives)
            self._bar_storage.setToolTip(tip)
            self._val_storage.setToolTip(tip)
            self._lbl_drives_inline.setText("  ·  ".join(f"{d['drive']} 剩 {d['free_gb']:.0f}GB" for d in drives[:3]))
        self._val_ram.setText(f"{mem['ram_used_gb']:.1f} / {mem['ram_total_gb']:.1f} GB")
        self._bar_ram.set_ratio(mem["ram_percent"] / 100.0)
        self._val_vram.setText(f"{float(gpu.get('vram_used_gb', 0.0)):.1f} / {float(gpu.get('vram_total_gb', 8.0)):.1f} GB")
        self._val_ram_avail.setText(f"{mem['ram_avail_gb']:.1f} GB")

        bat = snap.get("battery", {})
        if bat.get("present"):
            self._val_battery.setText(f"电源：{'AC 接通' if bat.get('plugged') else '电池'} · {bat.get('percent', 100)}%")
        else:
            self._val_battery.setText("电源：AC 接通")
        if snap.get("active_scheme"):
            self._val_scheme.setText(f"方案：{snap['active_scheme']}")

        # Reflect live boost mode ONLY if it matches desired or user disabled lock
        live_bm = (snap.get("boost") or {}).get("cpu_boost_mode")
        if live_bm in (0, 4, 2) and self._boost_pills.value() != live_bm:
            if not self._cfg["cpu_boost_lock_all_modes"]:
                self._boost_pills.set_value(live_bm, emit=False)

        if self._manual_dialog and self._manual_dialog.isVisible():
            self._manual_dialog.update_live_temps(
                cpu.get("temp_c"), gpu.get("temp_c"), fan["cpu_rpm"], fan["gpu_rpm"]
            )


# ---------------------------------------------------------------------------
# Taskbar Indicator Badge: TxPerformanceTaskbarWidget
# ---------------------------------------------------------------------------


class TxPerformanceTaskbarWidget(QWidget):
    """Native Windows 11 taskbar badge showing active TX mode color dot + live CPU temp."""

    openControlFlyoutRequested = Signal(QRect)
    openTxSettingsRequested = Signal()
    modeSelected = Signal(str)
    boostSelected = Signal(int)
    batteryLimitSelected = Signal(int)
    hideRequested = Signal()
    _pollDone = Signal(dict)

    def __init__(
        self,
        tx_cfg_provider: Callable[[], dict[str, Any]],
        is_dark_taskbar_provider: Callable[[], bool] | None = None,
        own_hwnds_provider: Callable[[], set[int]] | None = None,
        peer_left_provider: Callable[[], int | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg_provider = tx_cfg_provider
        self._is_dark_provider = is_dark_taskbar_provider
        self._own_hwnds_provider = own_hwnds_provider
        self._peer_left_provider = peer_left_provider
        self._cpu_temp: int | None = None
        self._gpu_temp: int | None = None
        self._cpu_rpm = 0
        self._gpu_rpm = 0
        self._gpu_power_w = 0.0
        self._gpu_sleeping = True
        self._hovered = False
        self._is_dark = True
        self._polling = False
        self._running = False
        self._last_dock_ts = 0.0

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)
        self.resize(64, 30)

        self._pollDone.connect(self._apply_light_snap)

        self._dock_timer = QTimer(self)
        self._dock_timer.setInterval(450)
        self._dock_timer.timeout.connect(self._sync_position)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(self._trigger_poll)

    def start(self) -> None:
        self._running = True
        self._sync_position()
        self._dock_timer.start()
        self._poll_timer.start()
        QTimer.singleShot(400, self._trigger_poll)

    def shutdown(self) -> None:
        self._running = False
        self._dock_timer.stop()
        self._poll_timer.stop()
        self.hide()

    def update_live_snapshot(self, snap: dict[str, Any]) -> None:
        self._apply_light_snap(snap)

    def _apply_light_snap(self, snap: dict[str, Any]) -> None:
        if not self._running:
            return
        cpu = snap.get("cpu") or {}
        gpu = snap.get("gpu") or {}
        fan = snap.get("fan") or {}
        if "temp_c" in cpu:
            self._cpu_temp = cpu.get("temp_c")
        self._gpu_sleeping = bool(gpu.get("sleeping", True))
        self._gpu_temp = gpu.get("temp_c")
        self._gpu_power_w = float(gpu.get("power_w", 0.0) or 0.0)
        self._cpu_rpm = int(fan.get("cpu_rpm", 0) or 0)
        self._gpu_rpm = int(fan.get("gpu_rpm", 0) or 0)
        cfg = normalize_tx_cfg(self._cfg_provider())
        m_name = TX_MODE_NAMES.get(cfg["current_mode"], cfg["current_mode"])
        b_name = dict(CPU_BOOST_QUICK_OPTIONS).get(cfg["cpu_boost_mode"], str(cfg["cpu_boost_mode"]))
        cpu_str = f"{self._cpu_temp}°C" if self._cpu_temp is not None else "--"
        gpu_str = "休眠" if self._gpu_sleeping else (f"{self._gpu_temp}°C · {self._gpu_power_w:.0f}W" if self._gpu_temp is not None else "--")
        self.setToolTip(
            f"TX 硬件控制台 · {m_name} 模式 (睿频: {b_name})\n"
            f"CPU: {cpu_str} ({self._cpu_rpm} RPM)  |  GPU: {gpu_str} ({self._gpu_rpm} RPM)\n"
            f"左键快捷控制 · 右键切换模式"
        )
        self.update()

    def _collect_own_hwnds(self) -> set[int]:
        own = {int(self.winId())} if self.testAttribute(Qt.WA_WState_Created) else set()
        if self._own_hwnds_provider is not None:
            try:
                own.update(self._own_hwnds_provider())
            except Exception:
                pass
        return own

    def _trigger_poll(self) -> None:
        if not self._running or self._polling:
            return
        if _is_foreground_fullscreen(self._collect_own_hwnds()):
            return
        self._polling = True

        def _work() -> None:
            try:
                snap = get_shared_tx_manager().read_light_snapshot()
                self._pollDone.emit(snap)
            except Exception:
                pass
            finally:
                self._polling = False

        threading.Thread(target=_work, daemon=True).start()

    def _sync_position(self) -> None:
        if not self._running:
            return
        tray_rect, notify_rect, tray_vis, tray_hwnd = _get_taskbar_and_notify_rects()
        own_hwnds = self._collect_own_hwnds()
        if not tray_vis or _is_foreground_fullscreen(own_hwnds):
            if self.isVisible():
                self.hide()
            return

        self._is_dark = (
            (not is_windows_light_taskbar())
            if self._is_dark_provider is None
            else not (is_windows_light_taskbar() and not bool(self._is_dark_provider()))
        )

        screen = QGuiApplication.primaryScreen()
        sg = screen.geometry() if screen else QRect(0, 0, 1920, 1080)
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)

        h = 30
        label = f"{self._cpu_temp}°C" if self._cpu_temp is not None else TX_MODE_SHORT.get(
            normalize_tx_cfg(self._cfg_provider())["current_mode"], "TX"
        )
        fm = QFontMetrics(make_apple_font(12, QFont.DemiBold, 0.0))
        w = max(62, min(78, 28 + fm.horizontalAdvance(label) + 8))
        if tray_rect is not None:
            y = tray_rect.y() + max(0, (tray_rect.height() - h) // 2)
        else:
            bar_h = max(36, sg.bottom() - avail.bottom())
            y = sg.bottom() - bar_h + max(0, (bar_h - h) // 2)

        peer_left = self._peer_left_provider() if self._peer_left_provider is not None else None
        if isinstance(peer_left, int) and peer_left > 0:
            x = peer_left - w - 4
        elif notify_rect is not None:
            x = notify_rect.left() - w - 6
        else:
            x = sg.right() - 416 - w

        x = max(sg.left() + 120, min(sg.right() - w - 8, x))
        if self.width() != w or self.height() != h:
            self.resize(w, h)
        moved = (self.x() != x or self.y() != y)
        if moved:
            self.move(x, y)
        shown_now = not self.isVisible()
        if shown_now:
            self.show()

        hwnd = int(self.winId())
        ex = _u32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE)
        want = ex | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
        if want != ex:
            _u32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, want)
        if hwnd and (moved or shown_now or (tray_hwnd and is_window_below_hwnd(hwnd, tray_hwnd))):
            _u32.SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def nativeEvent(self, eventType, message):
        if eventType in (b"windows_generic_MSG", "windows_generic_MSG"):
            import ctypes.wintypes
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == _WM_MOUSEACTIVATE:
                return True, _MA_NOACTIVATE
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            g_rect = QRect(self.mapToGlobal(self.rect().topLeft()), self.size())
            self.openControlFlyoutRequested.emit(g_rect)
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        cfg = normalize_tx_cfg(self._cfg_provider())
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        for mkey, mlabel in TX_MODE_NAMES.items():
            a = menu.addAction(f"{mlabel} 模式")
            a.setCheckable(True)
            a.setChecked(mkey == cfg["current_mode"])
            a.triggered.connect(lambda _c=False, k=mkey: self.modeSelected.emit(k))
        menu.addSeparator()
        b_menu = menu.addMenu("⚡ CPU 睿频")
        b_menu.setStyleSheet(MENU_QSS)
        for bval, blabel in CPU_BOOST_QUICK_OPTIONS:
            a = b_menu.addAction(blabel)
            a.setCheckable(True)
            a.setChecked(bval == cfg["cpu_boost_mode"])
            a.triggered.connect(lambda _c=False, v=bval: self.boostSelected.emit(v))
        lim_menu = menu.addMenu("🔋 电池充电上限")
        lim_menu.setStyleSheet(MENU_QSS)
        for lval in (60, 80, 100):
            a = lim_menu.addAction(f"{lval}%")
            a.setCheckable(True)
            a.setChecked(lval == cfg["battery_limit"])
            a.triggered.connect(lambda _c=False, v=lval: self.batteryLimitSelected.emit(v))
        menu.addSeparator()
        menu.addAction("⚡ 打开完整硬件控制台...").triggered.connect(self.openTxSettingsRequested.emit)
        menu.addAction("🙈 隐藏任务栏温控角标").triggered.connect(self.hideRequested.emit)
        menu.exec(event.globalPos())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        cfg = normalize_tx_cfg(self._cfg_provider())
        pal = get_tx_palette(cfg["current_mode"])
        light = not self._is_dark
        fg = QColor("#18181b") if light else QColor("#f8fafc")

        if self._hovered:
            bg = QColor(0, 0, 0, 18) if light else QColor(255, 255, 255, 24)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 6.0, 6.0)

        # 1. Crisp 1.35px line-art CPU microchip icon matching mouse/headset badges (x=8..22, centered y=15)
        cx, cy = 14.5, 15.0
        body = QRectF(cx - 5.2, cy - 5.2, 10.4, 10.4)

        p.setPen(QPen(fg, 1.25, Qt.SolidLine, Qt.RoundCap))
        # Two micro-pins on each side
        for off in (-2.4, 2.4):
            p.drawLine(QPointF(cx + off, body.top() - 2.1), QPointF(cx + off, body.top()))
            p.drawLine(QPointF(cx + off, body.bottom()), QPointF(cx + off, body.bottom() + 2.1))
            p.drawLine(QPointF(body.left() - 2.1, cy + off), QPointF(body.left(), cy + off))
            p.drawLine(QPointF(body.right(), cy + off), QPointF(body.right() + 2.1, cy + off))

        # Chip outer frame
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(fg, 1.35))
        p.drawRoundedRect(body, 2.2, 2.2)

        # Inner core fill color: mode accent normally, amber >=72C, red >=85C
        if self._cpu_temp is not None and self._cpu_temp >= 85:
            core_col = QColor("#dc2626") if light else QColor("#f87171")
            text_col = core_col
        elif self._cpu_temp is not None and self._cpu_temp >= 72:
            core_col = QColor("#d97706") if light else QColor("#facc15")
            text_col = core_col if self._cpu_temp >= 75 else fg
        else:
            core_col = QColor(pal.primary)
            text_col = fg

        p.setPen(Qt.NoPen)
        p.setBrush(core_col)
        p.drawRoundedRect(QRectF(cx - 2.4, cy - 2.4, 4.8, 4.8), 1.0, 1.0)

        # 2. Temperature text matching mouse/headset 12px DemiBold weight & vertical centering
        label = f"{self._cpu_temp}°C" if self._cpu_temp is not None else TX_MODE_SHORT.get(cfg["current_mode"], "TX")
        p.setFont(make_apple_font(12, QFont.DemiBold, 0.0))
        p.setPen(text_col)
        p.drawText(QRectF(26.0, 0.0, self.width() - 29.0, float(self.height())), Qt.AlignLeft | Qt.AlignVCenter, label)


# ---------------------------------------------------------------------------
# Acrylic Quick Control Flyout: TxControlFlyout
# ---------------------------------------------------------------------------


class TxControlFlyout(QWidget):
    """Lightweight Acrylic quick-control flyout anchored above the taskbar TX badge."""

    configChanged = Signal(dict)
    liveSnapshotUpdated = Signal(dict)
    openFullSettingsRequested = Signal()

    def __init__(
        self,
        tx_cfg_provider: Callable[[], dict[str, Any]],
        theme_provider: Callable[[], tuple[str, str, str]],
        manager: TxHardwareManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg_provider = tx_cfg_provider
        self._theme_provider = theme_provider
        self._mgr = manager or get_shared_tx_manager()
        self._cfg = normalize_tx_cfg(tx_cfg_provider())
        self._acrylic_applied = False
        self._last_hide_ts = 0.0
        self._closed = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(316)

        self._bridge = _TxAsyncBridge(self._mgr, self)
        self._bridge.snapshotReady.connect(self._on_snapshot)
        self._bridge.commandDone.connect(self._on_cmd_done)

        self._build_ui()
        self._sync_ui()

    def shutdown(self) -> None:
        self._closed = True
        self._bridge.stop()
        self.hide()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(15, 13, 15, 13)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("⚡ 天选硬件快捷控制")
        title.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #f8fafc;")
        self._lbl_lock_badge = QLabel("🔒 睿频锁定")
        self._lbl_lock_badge.setStyleSheet(
            "background: rgba(45,212,191,26); color: #5eead4; border: 1px solid rgba(45,212,191,85); "
            "border-radius: 6px; padding: 1px 6px; font-size: 10px; font-weight: 600;"
        )
        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(self._lbl_lock_badge)
        lay.addLayout(hdr)

        # Mini live telemetry row
        self._lbl_metrics = QLabel("CPU --°C · GPU --°C · 风扇 -- / -- RPM")
        self._lbl_metrics.setStyleSheet(
            "background: rgba(255,255,255,8); border: 1px solid rgba(255,255,255,14); "
            "border-radius: 8px; padding: 6px 9px; font-size: 11px; color: #e2e8f0;"
        )
        lay.addWidget(self._lbl_metrics)

        # 5-mode compact row
        m_row = QHBoxLayout()
        m_row.setSpacing(5)
        self._mode_btns: dict[str, QPushButton] = {}
        for mkey, mlabel in TX_MODE_NAMES.items():
            short = mlabel.replace("®", "")
            b = QPushButton(short)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=mkey: self._on_pick_mode(k))
            m_row.addWidget(b, 1)
            self._mode_btns[mkey] = b
        lay.addLayout(m_row)

        # CPU Boost quick row
        b_row = QHBoxLayout()
        bl = QLabel("CPU 睿频")
        bl.setStyleSheet("font-size: 11.5px; color: #cbd5e1;")
        self._boost_pills = TxSegmentedPills(list(CPU_BOOST_QUICK_OPTIONS), compact=True)
        self._boost_pills.selectionChanged.connect(lambda v: self._on_pick_boost(int(v)))
        b_row.addWidget(bl)
        b_row.addStretch()
        b_row.addWidget(self._boost_pills)
        lay.addLayout(b_row)

        # Battery Limit quick row
        bat_row = QHBoxLayout()
        batl = QLabel("电池养护")
        batl.setStyleSheet("font-size: 11.5px; color: #cbd5e1;")
        self._bat_pills = TxSegmentedPills([(60, "60%"), (80, "80%"), (100, "100%")], compact=True)
        self._bat_pills.selectionChanged.connect(lambda v: self._on_pick_battery(int(v)))
        bat_row.addWidget(batl)
        bat_row.addStretch()
        bat_row.addWidget(self._bat_pills)
        lay.addLayout(bat_row)

        self._lbl_status = QLabel("就绪 · 更改立即保存并跨模式生效")
        self._lbl_status.setStyleSheet("font-size: 10.5px; color: #94a3b8;")
        lay.addWidget(self._lbl_status)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        btn_full = QPushButton("⚡ 打开完整控制台...")
        btn_full.setCursor(Qt.PointingHandCursor)
        btn_full.setStyleSheet(
            "QPushButton { background: rgba(45,212,191,34); color: #5eead4; border: 1px solid rgba(45,212,191,110); "
            "border-radius: 8px; padding: 6px 10px; font-size: 11.5px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(45,212,191,62); color: #ffffff; }"
        )
        btn_full.clicked.connect(self._on_open_full)
        foot.addWidget(btn_full, 1)
        lay.addLayout(foot)

    def _sync_ui(self) -> None:
        self._cfg = normalize_tx_cfg(self._cfg)
        cur = self._cfg["current_mode"]
        for k, b in self._mode_btns.items():
            pal = get_tx_palette(k)
            if k == cur:
                b.setStyleSheet(
                    f"QPushButton {{ background: rgba(45,212,191,42); color: {pal.primary}; "
                    f"border: 1px solid {pal.primary}; border-radius: 7px; padding: 5px 2px; font-size: 11px; font-weight: 700; }}"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background: rgba(255,255,255,7); color: #cbd5e1; "
                    "border: 1px solid rgba(255,255,255,14); border-radius: 7px; padding: 5px 2px; font-size: 11px; }"
                    "QPushButton:hover { color: #ffffff; background: rgba(255,255,255,14); }"
                )
        bm = int(self._cfg["cpu_boost_mode"])
        if bm in (0, 4, 2):
            self._boost_pills.set_value(bm, emit=False)
        self._bat_pills.set_value(int(self._cfg["battery_limit"]), emit=False)
        self._lbl_lock_badge.setVisible(bool(self._cfg["cpu_boost_lock_all_modes"]))
        self.adjustSize()

    def toggle_at_anchor(self, anchor_rect: QRect | None = None) -> None:
        if self.isVisible():
            self.dismiss()
            return
        if time.monotonic() - self._last_hide_ts < 0.22:
            return
        self._cfg = normalize_tx_cfg(self._cfg_provider())
        self._sync_ui()

        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)
        if anchor_rect is not None and not anchor_rect.isNull():
            x = anchor_rect.center().x() - self.width() // 2
            y = anchor_rect.top() - self.height() - 10
        else:
            x = avail.right() - self.width() - 16
            y = avail.bottom() - self.height() - 10
        x = max(avail.left() + 8, min(avail.right() - self.width() - 8, x))
        y = max(avail.top() + 8, min(avail.bottom() - self.height() - 8, y))
        self.move(x, y)

        user32.AllowSetForegroundWindow(ASFW_ANY)
        self.show()
        self.raise_()
        self.activateWindow()
        self._bridge.enqueue("poll_light")

    def dismiss(self) -> None:
        if self.isVisible():
            self._last_hide_ts = time.monotonic()
            self.hide()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._acrylic_applied:
            apply_acrylic_and_rounded_corners(int(self.winId()), 0xDC0B1220)
            self._acrylic_applied = True

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            self.dismiss()
        super().changeEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        c1, _, _ = self._theme_provider()
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        p.setBrush(QColor(11, 18, 34, 236))
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor(45, 212, 191, 145))
        g2 = QColor(c1)
        g2.setAlpha(115)
        grad.setColorAt(1.0, g2)
        p.setPen(QPen(grad, 1.3))
        p.drawRoundedRect(rect, 13.0, 13.0)

    def _on_pick_mode(self, mode_key: str) -> None:
        self._lbl_status.setText(f"正在切换至「{TX_MODE_NAMES.get(mode_key, mode_key)}」...")
        self._bridge.enqueue("switch_mode", (mode_key, copy.deepcopy(self._cfg)))

    def _on_pick_boost(self, boost_mode: int) -> None:
        self._lbl_status.setText(f"正在应用 CPU 睿频：{CPU_BOOST_LABELS.get(boost_mode, boost_mode)}...")
        self._bridge.enqueue("set_boost", (boost_mode, self._cfg["cpu_max_state"], copy.deepcopy(self._cfg)))

    def _on_pick_battery(self, limit: int) -> None:
        self._lbl_status.setText(f"正在设置电池上限 {limit}%...")
        self._bridge.enqueue("set_battery_limit", (limit, copy.deepcopy(self._cfg)))

    def _on_open_full(self) -> None:
        self.dismiss()
        self.openFullSettingsRequested.emit()

    def _on_snapshot(self, snap: dict[str, Any]) -> None:
        if self._closed:
            return
        cpu = snap.get("cpu") or {}
        gpu = snap.get("gpu") or {}
        fan = snap.get("fan") or {}
        ct = f"{cpu.get('temp_c')}°C" if cpu.get("temp_c") is not None else "--"
        if gpu.get("sleeping"):
            gt = "休眠"
        else:
            gt = f"{gpu.get('temp_c')}°C({float(gpu.get('power_w', 0.0)):.0f}W)" if gpu.get("temp_c") is not None else "--"
        self._lbl_metrics.setText(f"CPU {ct}  ·  GPU {gt}  ·  风扇 {fan.get('cpu_rpm', 0)}/{fan.get('gpu_rpm', 0)}")
        self.liveSnapshotUpdated.emit(snap)

    def _on_cmd_done(self, cmd: str, res: dict[str, Any]) -> None:
        if self._closed:
            return
        if "cfg" in res and isinstance(res["cfg"], dict):
            self._cfg = normalize_tx_cfg(res["cfg"])
            self._sync_ui()
            self.configChanged.emit(copy.deepcopy(self._cfg))
        if res.get("message"):
            self._lbl_status.setText(str(res["message"]))
        if cmd in ("switch_mode", "apply_manual"):
            QTimer.singleShot(650, lambda: (not self._closed) and self._bridge.enqueue("verify_boost", copy.deepcopy(self._cfg)))
