# -*- coding: utf-8 -*-
"""Aurora Logitech HID++ 2.0 Mouse Control UI & Taskbar Quick Flyout.

Fuses a Logitech G HUB-inspired sensitivity & polling rate workspace seamlessly
into AuroraDesktop's dark-glass Settings Center, plus a lightweight Acrylic
quick-control flyout anchored above the taskbar mouse battery badge.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal, QObject
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIntValidator,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from logitech_hidpp import (
    DpiCapabilities,
    LogitechHidppManager,
    LogitechMouseState,
    get_shared_hidpp_manager,
)
from widgets import make_apple_font
from win32_utils import ASFW_ANY, apply_acrylic_and_rounded_corners, user32

# Signature G HUB preset color palette (up to 5 DPI slots)
DPI_SLOT_COLORS: tuple[str, ...] = (
    "#facc15",  # Yellow
    "#f8fafc",  # Crisp White
    "#fb923c",  # Orange
    "#f43f8e",  # Magenta / Pink
    "#a855f7",  # Purple
)

DEFAULT_MOUSE_PRESETS: tuple[int, ...] = (400, 800, 1600, 3200, 6400)
MAX_DPI_PRESETS = 5
MIN_DPI_PRESETS = 1


# ---------------------------------------------------------------------------
# Pure Non-Linear Piece-Wise DPI Track Math (matching G HUB 100..25600 scale)
# ---------------------------------------------------------------------------


def build_dpi_scale_anchors(min_dpi: int, max_dpi: int) -> tuple[int, ...]:
    """Build ergonomic piece-wise scale anchors matching G HUB's 100..4000..25600 layout."""
    lo = max(50, int(min_dpi))
    hi = max(lo + 100, int(max_dpi))
    if hi > 4500 and lo <= 800:
        mid = int(round(((4000 + hi) / 2.0) / 100.0)) * 100
        if mid <= 4000 or mid >= hi:
            mid = (4000 + hi) // 2
        return (lo, 1000, 2000, 3000, 4000, mid, hi)
    # Linear 5-segment fallback for low-max or unusual sensors
    span = hi - lo
    anchors = [lo]
    for i in range(1, 5):
        v = int(round((lo + span * (i / 5.0)) / 50.0)) * 50
        if v > anchors[-1] and v < hi:
            anchors.append(v)
    anchors.append(hi)
    return tuple(anchors)


def dpi_to_norm(dpi: float, anchors: tuple[int, ...]) -> float:
    """Map DPI value into normalized track position [0.0, 1.0]."""
    if len(anchors) < 2:
        return 0.0
    v = float(dpi)
    if v <= anchors[0]:
        return 0.0
    if v >= anchors[-1]:
        return 1.0
    segs = len(anchors) - 1
    for i in range(segs):
        a, b = float(anchors[i]), float(anchors[i + 1])
        if a <= v <= b:
            local = (v - a) / max(1.0, b - a)
            return (i + local) / segs
    return 1.0


def norm_to_dpi(norm: float, anchors: tuple[int, ...], caps: DpiCapabilities) -> int:
    """Map normalized track position [0.0, 1.0] back to a hardware-snapped DPI integer."""
    if len(anchors) < 2:
        return caps.snap(caps.min_dpi)
    t = max(0.0, min(1.0, float(norm)))
    segs = len(anchors) - 1
    scaled = t * segs
    idx = min(segs - 1, int(scaled))
    frac = scaled - idx
    raw = anchors[idx] + frac * (anchors[idx + 1] - anchors[idx])
    return caps.snap(int(round(raw)))


def normalize_mouse_cfg(raw_cfg: dict | None, caps: DpiCapabilities | None = None) -> dict:
    """Sanitize persisted logitech_mouse configuration into a valid dictionary."""
    cfg = dict(raw_cfg or {})
    cap = caps or DpiCapabilities()
    raw_presets = cfg.get("presets")
    presets: list[int] = []
    if isinstance(raw_presets, (list, tuple)):
        for v in raw_presets:
            try:
                snapped = cap.snap(int(v))
                if snapped not in presets:
                    presets.append(snapped)
            except (TypeError, ValueError):
                continue
    if not presets:
        presets = [cap.snap(v) for v in DEFAULT_MOUSE_PRESETS]
        presets = list(dict.fromkeys(presets))
    presets = sorted(presets)[:MAX_DPI_PRESETS]

    active_idx = int(cfg.get("active_index", 1))
    active_idx = max(0, min(len(presets) - 1, active_idx))
    shift_idx = cfg.get("shift_index", 0)
    if shift_idx is not None:
        shift_idx = max(0, min(len(presets) - 1, int(shift_idx)))
    return {
        "presets": presets,
        "active_index": active_idx,
        "shift_index": shift_idx,
        "last_dpi": int(cfg.get("last_dpi") or presets[active_idx]),
        "last_report_rate": int(cfg.get("last_report_rate") or 1000),
        "auto_restore_on_wake": bool(cfg.get("auto_restore_on_wake", True)),
    }


def sync_presets_with_live_dpi(cfg: dict, live_dpi: int | None, caps: DpiCapabilities) -> dict:
    """Align preset list & active_index with the mouse's real hardware DPI without mutating hardware."""
    out = normalize_mouse_cfg(cfg, caps)
    if live_dpi is None or live_dpi <= 0:
        return out
    snapped = caps.snap(live_dpi)
    presets = list(out["presets"])
    if snapped in presets:
        out["active_index"] = presets.index(snapped)
        out["last_dpi"] = snapped
        return out

    # Preserve existing shift DPI value across insertions/resorts
    shift_dpi = presets[out["shift_index"]] if out["shift_index"] is not None else None
    if len(presets) < MAX_DPI_PRESETS:
        presets.append(snapped)
        presets.sort()
    else:
        # Replace the closest non-shift preset (or active slot) so user's real live DPI is shown accurately
        nearest_idx = min(range(len(presets)), key=lambda i: abs(presets[i] - snapped))
        presets[nearest_idx] = snapped
        presets = sorted(dict.fromkeys(presets))

    out["presets"] = presets
    out["active_index"] = presets.index(snapped)
    if shift_dpi is not None and shift_dpi in presets:
        out["shift_index"] = presets.index(shift_dpi)
    else:
        out["shift_index"] = 0
    out["last_dpi"] = snapped
    return out


# ---------------------------------------------------------------------------
# Serialized Async HID++ Worker (Never blocks Qt UI thread)
# ---------------------------------------------------------------------------


class LogitechMouseAsyncBridge(QObject):
    """Background single-thread HID++ command queue with drag-coalescing."""

    stateRefreshed = Signal(object)  # LogitechMouseState
    dpiWritten = Signal(bool, object, str)  # ok, confirmed_dpi, err
    reportRateWritten = Signal(bool, object, str)  # ok, confirmed_hz, err

    def __init__(self, manager: LogitechHidppManager | None = None, parent=None):
        super().__init__(parent)
        self._mgr = manager or get_shared_hidpp_manager()
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._stop_ev = threading.Event()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="AuroraLogiHidppWorker", daemon=True)
        self._thread.start()

    def request_refresh(self, force_rescan: bool = False):
        if not self._closed:
            self._queue.put(("refresh", bool(force_rescan)))

    def request_set_dpi(self, dpi: int):
        if not self._closed:
            self._queue.put(("set_dpi", int(dpi)))

    def request_set_report_rate(self, rate_hz: int):
        if not self._closed:
            self._queue.put(("set_rate", int(rate_hz)))

    def shutdown(self):
        self._closed = True
        self._stop_ev.set()
        self._queue.put(("stop", None))

    def _run(self):
        while not self._stop_ev.is_set():
            try:
                cmd, arg = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if cmd == "stop" or self._stop_ev.is_set():
                break

            # Coalesce consecutive set_dpi / set_rate commands so slider dragging stays snappy
            if cmd in ("set_dpi", "set_rate"):
                while True:
                    try:
                        nxt_cmd, nxt_arg = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if nxt_cmd == "stop":
                        self._stop_ev.set()
                        return
                    if nxt_cmd == cmd:
                        arg = nxt_arg
                    else:
                        self._queue.put((nxt_cmd, nxt_arg))
                        break

            try:
                if cmd == "refresh":
                    st = self._mgr.read_state(force_rescan=bool(arg))
                    if not self._closed:
                        self.stateRefreshed.emit(st)
                elif cmd == "set_dpi":
                    ok, val, err = self._mgr.set_dpi(int(arg))
                    if not self._closed:
                        self.dpiWritten.emit(ok, val, err)
                elif cmd == "set_rate":
                    ok, val, err = self._mgr.set_report_rate(int(arg))
                    if not self._closed:
                        self.reportRateWritten.emit(ok, val, err)
            except RuntimeError:
                break
            except Exception as exc:
                if not self._closed:
                    try:
                        if cmd == "refresh":
                            self.stateRefreshed.emit(LogitechMouseState(connected=False, error=str(exc)))
                        elif cmd == "set_dpi":
                            self.dpiWritten.emit(False, None, str(exc))
                        elif cmd == "set_rate":
                            self.reportRateWritten.emit(False, None, str(exc))
                    except RuntimeError:
                        break


# ---------------------------------------------------------------------------
# Custom Widgets: Native Battery Pill, Polling Rate Dots, Multi-Node DPI Slider
# ---------------------------------------------------------------------------


class _DiamondGlyphWidget(QWidget):
    """Crisp vector diamond matching the DPI Shift node on the slider."""

    def __init__(self, size: int = 14, color: str = "#f8fafc", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = min(cx, cy) - 1.5
        poly = QPolygonF([
            QPointF(cx, cy - r),
            QPointF(cx + r, cy),
            QPointF(cx, cy + r),
            QPointF(cx - r, cy),
        ])
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        painter.drawPolygon(poly)


class _DiamondToggleButton(QPushButton):
    """Clickable vector diamond toggle button matching G HUB's DPI Shift button."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(32, 28)

    def set_active(self, active: bool):
        self._active = bool(active)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        if self._active:
            bg = QColor(45, 212, 191, 48)
            bd = QColor("#2dd4bf")
            fg = QColor("#5eead4")
        elif self.underMouse():
            bg = QColor("#243350")
            bd = QColor(45, 212, 191, 120)
            fg = QColor("#ffffff")
        else:
            bg = QColor("#19243b")
            bd = QColor(255, 255, 255, 36)
            fg = QColor("#f8fafc")
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.1))
        painter.drawRoundedRect(rect, 7.0, 7.0)

        cx, cy, r = self.width() / 2.0, self.height() / 2.0, 6.2
        poly = QPolygonF([
            QPointF(cx, cy - r),
            QPointF(cx + r, cy),
            QPointF(cx, cy + r),
            QPointF(cx - r, cy),
        ])
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawPolygon(poly)


class NativeBatteryPill(QWidget):
    """Crisp native HID++ 2.0 battery indicator with dynamic green/yellow/red fill & charging bolt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._percent: int | None = None
        self._charging = False
        self._connected = False
        self._source_text = "HID++ 2.0"
        self.setFixedHeight(30)
        self.setMinimumWidth(160)

    def set_battery(self, connected: bool, percent: int | None, charging: bool = False, source_text: str = "HID++ 2.0"):
        self._connected = bool(connected)
        self._percent = None if percent is None else max(0, min(100, int(percent)))
        self._charging = bool(charging)
        self._source_text = source_text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        if self._connected:
            bg = QColor(17, 29, 50, 230)
            bd = QColor(45, 212, 191, 95)
        else:
            bg = QColor(20, 26, 40, 210)
            bd = QColor(148, 163, 184, 55)
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.0))
        painter.drawRoundedRect(rect, 9.0, 9.0)

        # Battery icon
        bx, by, bw, bh = 11.0, 9.5, 22.0, 11.0
        pct = self._percent
        if pct is not None:
            if pct >= 40:
                fill_col = QColor("#22c55e")
            elif pct >= 20:
                fill_col = QColor("#facc15")
            else:
                fill_col = QColor("#f87171")
            inner_w = max(2.0, (bw - 4.0) * (pct / 100.0)) if pct > 0 else 0.0
            if inner_w > 0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill_col)
                painter.drawRoundedRect(QRectF(bx + 2.0, by + 2.0, inner_w, bh - 4.0), 1.4, 1.4)

        fg = QColor("#f1f5f9") if self._connected else QColor("#64748b")
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(fg, 1.3))
        painter.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(bx + bw + 0.8, by + 3.2, 2.0, 4.6), 0.9, 0.9)

        if self._charging and self._connected:
            cx, cy = bx + bw / 2.0, by + bh / 2.0
            bolt = QPolygonF([
                QPointF(cx + 0.6, cy - 3.8),
                QPointF(cx - 2.1, cy + 0.4),
                QPointF(cx - 0.1, cy + 0.4),
                QPointF(cx - 0.9, cy + 3.8),
                QPointF(cx + 2.1, cy - 0.4),
                QPointF(cx + 0.2, cy - 0.4),
            ])
            painter.setPen(QPen(QColor("#090f1d"), 0.7))
            painter.setBrush(QColor("#fef08a"))
            painter.drawPolygon(bolt)

        # Percentage & source label
        painter.setFont(make_apple_font(12, QFont.DemiBold))
        if self._connected and pct is not None:
            ch_txt = "⚡" if self._charging else ""
            txt = f"{pct}%{ch_txt} · {self._source_text}"
            painter.setPen(QColor("#e2e8f0"))
        else:
            txt = "未连接鼠标"
            painter.setPen(QColor("#94a3b8"))
        painter.drawText(QRectF(40.0, 0.0, self.width() - 46.0, float(self.height())), Qt.AlignLeft | Qt.AlignVCenter, txt)


class PollingRateDotSelector(QWidget):
    """G HUB-style polling rate radio dot selector (1000 / 500 / 250 / 125 Hz, dynamic)."""

    rateSelected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rates: tuple[int, ...] = (1000, 500, 250, 125)
        self._current: int = 1000
        self._hover_idx: int = -1
        self._enabled_hw: bool = True
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(58)

    def set_rates(self, rates: tuple[int, ...], current: int | None):
        clean = tuple(sorted(set(int(r) for r in rates if r > 0), reverse=True))
        if clean:
            self._rates = clean
        if current is not None and current > 0:
            self._current = int(current)
        self.update()

    def set_current_rate(self, rate_hz: int):
        self._current = int(rate_hz)
        self.update()

    def set_hw_enabled(self, enabled: bool):
        self._enabled_hw = bool(enabled)
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
        self.update()

    def _slot_centers(self) -> list[float]:
        n = max(1, len(self._rates))
        pad = 22.0
        usable = max(40.0, self.width() - pad * 2.0)
        if n == 1:
            return [self.width() / 2.0]
        step = usable / (n - 1)
        return [pad + i * step for i in range(n)]

    def _hit_index(self, pos: QPointF) -> int:
        centers = self._slot_centers()
        best_i = -1
        best_d = 30.0
        for i, cx in enumerate(centers):
            d = abs(pos.x() - cx)
            if d < best_d:
                best_d = d
                best_i = i
        return best_i

    def mouseMoveEvent(self, event):
        idx = self._hit_index(event.position()) if self._enabled_hw else -1
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._enabled_hw:
            idx = self._hit_index(event.position())
            if 0 <= idx < len(self._rates):
                chosen = self._rates[idx]
                self._current = chosen
                self.update()
                self.rateSelected.emit(chosen)
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        centers = self._slot_centers()
        for i, (cx, hz) in enumerate(zip(centers, self._rates)):
            selected = (hz == self._current)
            hovered = (i == self._hover_idx)

            # Label above dot
            painter.setFont(make_apple_font(12, QFont.DemiBold if selected else QFont.Medium))
            if not self._enabled_hw:
                txt_col = QColor("#475569")
            elif selected:
                txt_col = QColor("#f8fafc")
            elif hovered:
                txt_col = QColor("#cbd5e1")
            else:
                txt_col = QColor("#94a3b8")
            painter.setPen(txt_col)
            painter.drawText(QRectF(cx - 26.0, 2.0, 52.0, 20.0), Qt.AlignCenter, str(hz))

            # Radio dot
            cy = 38.0
            if selected:
                glow = QColor(45, 212, 191, 65 if self._enabled_hw else 25)
                painter.setPen(Qt.NoPen)
                painter.setBrush(glow)
                painter.drawEllipse(QPointF(cx, cy), 9.5, 9.5)

                painter.setBrush(QColor("#f8fafc") if self._enabled_hw else QColor("#64748b"))
                painter.setPen(QPen(QColor("#2dd4bf") if self._enabled_hw else QColor("#475569"), 1.6))
                painter.drawEllipse(QPointF(cx, cy), 5.2, 5.2)
            else:
                painter.setBrush(QColor(255, 255, 255, 14) if hovered else Qt.NoBrush)
                painter.setPen(QPen(QColor("#94a3b8") if hovered else QColor("#64748b"), 1.5))
                painter.drawEllipse(QPointF(cx, cy), 4.8, 4.8)


class DpiMultiSliderWidget(QWidget):
    """Interactive G HUB-style multi-preset non-linear DPI slider track.

    Features:
      - Piece-wise non-linear scale (100 - 1000 - 2000 - 3000 - 4000 - 14800 - 25600)
      - Colored circular nodes + diamond node for DPI Shift preset
      - Smart anti-overlap vertical label staggering with colored active underline
      - Click node to activate; click label to edit DPI inline; drag node horizontally
        to smoothly tune DPI; drag node vertically (>44px) off track to delete preset;
        double-click empty track to add a new preset (up to 5).
    """

    presetsChanged = Signal(list, int, object, bool)  # presets, active_idx, shift_idx, commit_to_hw

    TRACK_Y_RATIO = 0.62
    PAD_LEFT = 28.0
    PAD_RIGHT = 28.0
    DRAG_DELETE_DY = 44.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._caps = DpiCapabilities()
        self._anchors = build_dpi_scale_anchors(self._caps.min_dpi, self._caps.max_dpi)
        self._presets: list[int] = [400, 800, 1600, 3200, 6400]
        self._active_idx: int = 1
        self._shift_idx: int | None = 0

        self._hover_idx: int = -1
        self._drag_idx: int = -1
        self._drag_started: bool = False
        self._drag_press_pos: QPointF = QPointF()
        self._drag_deleting: bool = False
        self._drag_cursor_pos: QPointF = QPointF()
        self._label_rects: list[QRectF] = []
        self._last_drag_emit_ts: float = 0.0

        self._inline_edit: QLineEdit | None = None
        self._inline_edit_idx: int = -1

        self.setMouseTracking(True)
        self.setMinimumHeight(186)
        self.setMaximumHeight(220)

    def set_capabilities(self, caps: DpiCapabilities):
        self._caps = caps
        self._anchors = build_dpi_scale_anchors(caps.min_dpi, caps.max_dpi)
        self.update()

    def set_state(self, presets: list[int], active_idx: int, shift_idx: int | None):
        clean = [self._caps.snap(v) for v in presets][:MAX_DPI_PRESETS]
        if not clean:
            clean = [self._caps.snap(800)]
        self._presets = clean
        self._active_idx = max(0, min(len(clean) - 1, int(active_idx)))
        self._shift_idx = None if shift_idx is None else max(0, min(len(clean) - 1, int(shift_idx)))
        self.update()

    def presets(self) -> list[int]:
        return list(self._presets)

    def active_index(self) -> int:
        return self._active_idx

    def shift_index(self) -> int | None:
        return self._shift_idx

    def _track_y(self) -> float:
        return float(self.height()) * self.TRACK_Y_RATIO

    def _track_left(self) -> float:
        return self.PAD_LEFT

    def _track_right(self) -> float:
        return max(self.PAD_LEFT + 40.0, float(self.width()) - self.PAD_RIGHT)

    def _dpi_to_x(self, dpi: int) -> float:
        norm = dpi_to_norm(dpi, self._anchors)
        return self._track_left() + norm * (self._track_right() - self._track_left())

    def _x_to_dpi(self, x: float) -> int:
        norm = (x - self._track_left()) / max(1.0, self._track_right() - self._track_left())
        return norm_to_dpi(norm, self._anchors, self._caps)

    def _slot_color(self, idx: int) -> QColor:
        return QColor(DPI_SLOT_COLORS[idx % len(DPI_SLOT_COLORS)])

    def _compute_label_rects(self) -> list[QRectF]:
        """Compute non-overlapping label rectangles above each node."""
        ty = self._track_y()
        fm = QFontMetrics(make_apple_font(13, QFont.Bold))
        order = sorted(range(len(self._presets)), key=lambda i: self._presets[i])
        rects: list[QRectF] = [QRectF() for _ in self._presets]
        placed_high: list[QRectF] = []
        for idx in order:
            dpi = self._presets[idx]
            cx = self._dpi_to_x(dpi)
            txt_w = max(36.0, float(fm.horizontalAdvance(str(dpi))) + 10.0)
            y_low = ty - 34.0
            y_high = ty - 58.0
            cand_low = QRectF(cx - txt_w / 2.0, y_low, txt_w, 22.0)
            # Check horizontal overlap with previous labels at low row
            overlaps_low = any(
                (r.left() - 4.0) < cand_low.right() and (r.right() + 4.0) > cand_low.left()
                for r in placed_high
            )
            if overlaps_low:
                rect = QRectF(cx - txt_w / 2.0, y_high, txt_w, 22.0)
            else:
                rect = cand_low
                placed_high.append(rect)
            # Keep inside widget horizontal bounds
            if rect.left() < 4.0:
                rect.moveLeft(4.0)
            elif rect.right() > self.width() - 4.0:
                rect.moveRight(self.width() - 4.0)
            rects[idx] = rect
        return rects

    def _hit_node(self, pos: QPointF) -> int:
        ty = self._track_y()
        best_i = -1
        best_d = 16.0
        for i, dpi in enumerate(self._presets):
            nx = self._dpi_to_x(dpi)
            d = ((pos.x() - nx) ** 2 + (pos.y() - ty) ** 2) ** 0.5
            if d < best_d:
                best_d = d
                best_i = i
        return best_i

    def _hit_label(self, pos: QPointF) -> int:
        for i, r in enumerate(self._label_rects):
            if r.adjusted(-3, -3, 3, 4).contains(pos):
                return i
        return -1

    def _close_inline_editor(self, commit: bool):
        ed = self._inline_edit
        idx = self._inline_edit_idx
        self._inline_edit = None
        self._inline_edit_idx = -1
        if ed is None:
            return
        txt = ed.text().strip()
        ed.hide()
        ed.deleteLater()
        if commit and 0 <= idx < len(self._presets) and txt.isdigit():
            new_dpi = self._caps.snap(int(txt))
            self._presets[idx] = new_dpi
            self._active_idx = idx
            self._sort_preserving_indices()
            self.update()
            self.presetsChanged.emit(list(self._presets), self._active_idx, self._shift_idx, True)

    def open_inline_editor(self, idx: int):
        if not (0 <= idx < len(self._presets)):
            return
        self._close_inline_editor(commit=False)
        self._label_rects = self._compute_label_rects()
        r = self._label_rects[idx]
        ed = QLineEdit(str(self._presets[idx]), self)
        ed.setValidator(QIntValidator(self._caps.min_dpi, self._caps.max_dpi, ed))
        ed.setAlignment(Qt.AlignCenter)
        col = self._slot_color(idx).name()
        ed.setStyleSheet(
            f"background-color: #0b1326; color: {col}; border: 1.5px solid {col}; "
            "border-radius: 6px; padding: 1px 4px; font-weight: 700; font-size: 13px;"
        )
        w = max(62, int(r.width()) + 16)
        x = max(4, min(self.width() - w - 4, int(r.center().x() - w / 2)))
        y = max(4, int(r.top() - 3))
        ed.setGeometry(x, y, w, 26)
        ed.selectAll()
        ed.show()
        ed.setFocus(Qt.MouseFocusReason)
        ed.installEventFilter(self)
        ed.returnPressed.connect(lambda: self._close_inline_editor(commit=True))
        self._inline_edit = ed
        self._inline_edit_idx = idx

    def eventFilter(self, obj, event):
        if obj is self._inline_edit:
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self._close_inline_editor(commit=False)
                return True
            if event.type() == QEvent.FocusOut:
                self._close_inline_editor(commit=True)
                return False
        return super().eventFilter(obj, event)

    def _sort_preserving_indices(self):
        """Keep presets sorted ascending while tracking active & shift indices accurately."""
        tagged = [
            (dpi, i == self._active_idx, i == self._shift_idx)
            for i, dpi in enumerate(self._presets)
        ]
        tagged.sort(key=lambda t: t[0])
        # Deduplicate exact equal values if dragged onto another preset
        merged: list[tuple[int, bool, bool]] = []
        for dpi, is_act, is_shf in tagged:
            if merged and merged[-1][0] == dpi:
                prev_dpi, prev_act, prev_shf = merged[-1]
                merged[-1] = (prev_dpi, prev_act or is_act, prev_shf or is_shf)
            else:
                merged.append((dpi, is_act, is_shf))
        self._presets = [t[0] for t in merged]
        self._active_idx = next((i for i, t in enumerate(merged) if t[1]), 0)
        self._shift_idx = next((i for i, t in enumerate(merged) if t[2]), None)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._inline_edit is not None:
                self._close_inline_editor(commit=True)
            pos = event.position()
            node_idx = self._hit_node(pos)
            if node_idx >= 0:
                self._drag_idx = node_idx
                self._drag_started = False
                self._drag_deleting = False
                self._drag_press_pos = pos
                self._drag_cursor_pos = pos
                self._active_idx = node_idx
                self.update()
                event.accept()
                return
            lbl_idx = self._hit_label(pos)
            if lbl_idx >= 0:
                self._active_idx = lbl_idx
                self.update()
                self.presetsChanged.emit(list(self._presets), self._active_idx, self._shift_idx, True)
                self.open_inline_editor(lbl_idx)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position()
            if self._hit_node(pos) < 0 and self._hit_label(pos) < 0:
                if abs(pos.y() - self._track_y()) <= 20.0 and len(self._presets) < MAX_DPI_PRESETS:
                    new_dpi = self._x_to_dpi(pos.x())
                    if new_dpi not in self._presets:
                        self._presets.append(new_dpi)
                        self._active_idx = len(self._presets) - 1
                        self._sort_preserving_indices()
                        self.update()
                        self.presetsChanged.emit(list(self._presets), self._active_idx, self._shift_idx, True)
                        event.accept()
                        return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_idx >= 0:
            self._drag_cursor_pos = pos
            if not self._drag_started and (pos - self._drag_press_pos).manhattanLength() >= 4.0:
                self._drag_started = True
            if self._drag_started:
                dy = abs(pos.y() - self._track_y())
                can_delete = len(self._presets) > MIN_DPI_PRESETS
                self._drag_deleting = bool(can_delete and dy >= self.DRAG_DELETE_DY)
                if not self._drag_deleting:
                    new_dpi = self._x_to_dpi(pos.x())
                    if self._presets[self._drag_idx] != new_dpi:
                        self._presets[self._drag_idx] = new_dpi
                        now = time.monotonic()
                        if now - self._last_drag_emit_ts >= 0.08:
                            self._last_drag_emit_ts = now
                            self.presetsChanged.emit(list(self._presets), self._drag_idx, self._shift_idx, True)
                self.update()
            return

        hit = self._hit_node(pos)
        if hit < 0:
            hit = self._hit_label(pos)
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.setCursor(Qt.PointingHandCursor if hit >= 0 else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_idx >= 0:
            idx = self._drag_idx
            deleting = self._drag_deleting
            self._drag_idx = -1
            self._drag_started = False
            self._drag_deleting = False

            if deleting and len(self._presets) > MIN_DPI_PRESETS:
                self._presets.pop(idx)
                if self._shift_idx is not None:
                    if self._shift_idx == idx:
                        self._shift_idx = 0
                    elif self._shift_idx > idx:
                        self._shift_idx -= 1
                self._active_idx = max(0, min(len(self._presets) - 1, idx if idx < len(self._presets) else len(self._presets) - 1))
            else:
                self._sort_preserving_indices()

            self.update()
            self.presetsChanged.emit(list(self._presets), self._active_idx, self._shift_idx, True)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        left_x = self._track_left()
        right_x = self._track_right()
        ty = self._track_y()
        segs = max(1, len(self._anchors) - 1)
        seg_w = (right_x - left_x) / segs

        # 1. Rail base line
        rail_grad = QLinearGradient(left_x, ty, right_x, ty)
        rail_grad.setColorAt(0.0, QColor(148, 163, 184, 110))
        rail_grad.setColorAt(0.65, QColor(148, 163, 184, 150))
        rail_grad.setColorAt(1.0, QColor(45, 212, 191, 140))
        painter.setPen(QPen(rail_grad, 3.0, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(left_x, ty), QPointF(right_x, ty))

        # 2. Major & minor tick marks + bottom scale labels
        painter.setFont(make_apple_font(11, QFont.Medium))
        for i, anchor_dpi in enumerate(self._anchors):
            ax = left_x + i * seg_w
            painter.setPen(QPen(QColor(148, 163, 184, 160), 1.3))
            painter.drawLine(QPointF(ax, ty - 5.5), QPointF(ax, ty + 5.5))

            # Fine ticks in high-DPI segments (above 4000), matching G HUB's ruler aesthetic
            if i < segs and self._anchors[i] >= 4000:
                sub_ticks = 8
                painter.setPen(QPen(QColor(148, 163, 184, 95), 1.0))
                for st in range(1, sub_ticks):
                    sx = ax + (seg_w * st / sub_ticks)
                    painter.drawLine(QPointF(sx, ty - 4.0), QPointF(sx, ty + 4.0))

            painter.setPen(QColor("#94a3b8"))
            painter.drawText(QRectF(ax - 28.0, ty + 15.0, 56.0, 20.0), Qt.AlignCenter, str(anchor_dpi))

        # 3. Compute & draw non-overlapping DPI value labels above nodes
        self._label_rects = self._compute_label_rects()
        for i, dpi in enumerate(self._presets):
            is_act = (i == self._active_idx)
            is_del = (i == self._drag_idx and self._drag_deleting)
            col = QColor("#f87171") if is_del else self._slot_color(i)
            r = self._label_rects[i]

            painter.setFont(make_apple_font(13, QFont.Bold if is_act else QFont.DemiBold))
            painter.setPen(col)
            painter.drawText(r, Qt.AlignCenter, str(dpi))

            if is_act and not is_del:
                fm = QFontMetrics(painter.font())
                tw = float(fm.horizontalAdvance(str(dpi)))
                ux1 = r.center().x() - tw / 2.0 - 2.0
                ux2 = r.center().x() + tw / 2.0 + 2.0
                uy = r.bottom() + 1.0
                painter.setPen(QPen(col, 2.0, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(ux1, uy), QPointF(ux2, uy))

        # 4. Draw preset nodes (circles, and diamond for DPI shift)
        for i, dpi in enumerate(self._presets):
            is_act = (i == self._active_idx)
            is_hov = (i == self._hover_idx)
            is_shf = (i == self._shift_idx)
            is_del = (i == self._drag_idx and self._drag_deleting)

            nx = self._dpi_to_x(dpi)
            ny = self._drag_cursor_pos.y() if is_del else ty
            col = QColor("#ef4444") if is_del else self._slot_color(i)

            if is_act or is_hov:
                glow = QColor(col)
                glow.setAlpha(75 if is_act else 45)
                painter.setPen(Qt.NoPen)
                painter.setBrush(glow)
                painter.drawEllipse(QPointF(nx, ny), 12.5, 12.5)

            if is_shf:
                rad = 7.8 if (is_act or is_hov) else 6.8
                diamond = QPolygonF([
                    QPointF(nx, ny - rad),
                    QPointF(nx + rad, ny),
                    QPointF(nx, ny + rad),
                    QPointF(nx - rad, ny),
                ])
                painter.setBrush(col)
                painter.setPen(QPen(QColor("#090f1d"), 1.6))
                painter.drawPolygon(diamond)
            else:
                rad = 7.0 if (is_act or is_hov) else 6.0
                painter.setBrush(col)
                painter.setPen(QPen(QColor("#090f1d"), 1.6))
                painter.drawEllipse(QPointF(nx, ny), rad, rad)

        # 5. Drag-to-delete cue banner
        if self._drag_deleting:
            pill = QRectF(self.width() / 2.0 - 76.0, 6.0, 152.0, 24.0)
            painter.setBrush(QColor(239, 68, 68, 45))
            painter.setPen(QPen(QColor(248, 113, 113, 180), 1.0))
            painter.drawRoundedRect(pill, 12.0, 12.0)
            painter.setFont(make_apple_font(11, QFont.DemiBold))
            painter.setPen(QColor("#fecaca"))
            painter.drawText(pill, Qt.AlignCenter, "松手删除此 DPI 档位")


# ---------------------------------------------------------------------------
# Full Logitech Mouse Control Panel (Embedded in AuroraSettingsWindow)
# ---------------------------------------------------------------------------


class LogitechMouseControlPanel(QWidget):
    """Full G HUB-inspired Logitech HID++ 2.0 DPI / Polling Rate / Battery panel."""

    configChanged = Signal(dict)  # persisted logitech_mouse config dict
    liveMetricsUpdated = Signal(object)  # LogitechMouseState

    def __init__(
        self,
        mouse_cfg: dict | None = None,
        manager: LogitechHidppManager | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._cfg = normalize_mouse_cfg(mouse_cfg)
        self._state = LogitechMouseState()
        self._bridge = LogitechMouseAsyncBridge(manager=manager, parent=self)
        self._bridge.stateRefreshed.connect(self._on_state_refreshed)
        self._bridge.dpiWritten.connect(self._on_dpi_written)
        self._bridge.reportRateWritten.connect(self._on_rate_written)
        self._preset_chips: list[QPushButton] = []

        # Auto-wake retry timer: gently retries every 2.5s ONLY while visible & disconnected
        self._wake_timer = QTimer(self)
        self._wake_timer.setInterval(2500)
        self._wake_timer.timeout.connect(self._on_wake_tick)

        self._build_ui()
        self._rebuild_preset_chips()
        self._sync_ui_from_cfg()

    def shutdown(self):
        self._wake_timer.stop()
        self._bridge.shutdown()

    def hideEvent(self, event):
        self._wake_timer.stop()
        super().hideEvent(event)

    def _on_wake_tick(self):
        if self.isVisible() and not self._state.connected:
            self._bridge.request_refresh(force_rescan=False)
        else:
            self._wake_timer.stop()

    def refresh_hardware(self, force_rescan: bool = False):
        self.btn_rescan.setEnabled(False)
        self.btn_rescan.setText("⏳ 扫描中...")
        self._bridge.request_refresh(force_rescan=force_rescan)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(14)

        # Top Device Banner (Device Title + Native Battery Pill + Refresh)
        top_bar = QHBoxLayout()
        top_bar.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_device_name = QLabel("LOGITECH HID++ 2.0")
        self.lbl_device_name.setFont(make_apple_font(21, QFont.Bold))
        self.lbl_device_name.setStyleSheet("color: #f8fafc; letter-spacing: 0.6px;")
        self.lbl_device_sub = QLabel("原生 HID++ 2.0 直连控制 · 无需开启 G HUB 即可调 DPI、回报率与实时电量")
        self.lbl_device_sub.setProperty("class", "pageSub")
        title_col.addWidget(self.lbl_device_name)
        title_col.addWidget(self.lbl_device_sub)
        top_bar.addLayout(title_col, 1)

        self.bat_pill = NativeBatteryPill()
        top_bar.addWidget(self.bat_pill, 0, Qt.AlignVCenter)

        self.btn_rescan = QPushButton("🔄 重新检测")
        self.btn_rescan.setCursor(Qt.PointingHandCursor)
        self.btn_rescan.clicked.connect(lambda: self.refresh_hardware(force_rescan=True))
        top_bar.addWidget(self.btn_rescan, 0, Qt.AlignVCenter)
        root.addLayout(top_bar)

        # Status notice banner (shown when offline / writing error)
        self.lbl_status_banner = QLabel("")
        self.lbl_status_banner.setWordWrap(True)
        self.lbl_status_banner.setStyleSheet(
            "background-color: rgba(251, 191, 36, 22); color: #fde68a; "
            "border: 1px solid rgba(251, 191, 36, 75); border-radius: 10px; "
            "padding: 8px 12px; font-size: 12px;"
        )
        self.lbl_status_banner.hide()
        root.addWidget(self.lbl_status_banner)

        # Main Two-Column G HUB-inspired Split
        split = QHBoxLayout()
        split.setSpacing(16)

        # --- LEFT CARD: 灵敏度 (DPI) & 回报率 (次/秒) ---
        left_card = QFrame()
        left_card.setProperty("class", "sectionCard")
        left_card.setFixedWidth(286)
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(18, 18, 18, 18)
        ll.setSpacing(12)

        lbl_sens = QLabel("灵敏度 (DPI)")
        lbl_sens.setFont(make_apple_font(16, QFont.Bold))
        lbl_sens.setStyleSheet("color: #f8fafc;")
        ll.addWidget(lbl_sens)

        lbl_sens_desc = QLabel("DPI 指鼠标在屏幕上的移动速度。点击下方档位或拖动右侧节点即可实时写入鼠标传感器。")
        lbl_sens_desc.setProperty("class", "rowDesc")
        lbl_sens_desc.setWordWrap(True)
        ll.addWidget(lbl_sens_desc)

        lbl_spd_hdr = QLabel("DPI 速度")
        lbl_spd_hdr.setStyleSheet("color: #94a3b8; font-size: 12px; font-weight: 600;")
        ll.addWidget(lbl_spd_hdr)

        self.chips_row_wrap = QWidget()
        self.chips_row = QHBoxLayout(self.chips_row_wrap)
        self.chips_row.setContentsMargins(0, 2, 0, 2)
        self.chips_row.setSpacing(6)
        ll.addWidget(self.chips_row_wrap)

        lbl_active_hint = QLabel("当前 DPI 速度已加下划线标注，点击数值可直接激活，双击数值可精确编辑。")
        lbl_active_hint.setProperty("class", "rowDesc")
        lbl_active_hint.setWordWrap(True)
        ll.addWidget(lbl_active_hint)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.btn_add_preset = QPushButton("＋ 添加 DPI 档位")
        self.btn_add_preset.setCursor(Qt.PointingHandCursor)
        self.btn_add_preset.clicked.connect(self._on_add_preset)
        add_row.addWidget(self.btn_add_preset)
        add_row.addStretch(1)
        ll.addLayout(add_row)

        div = QFrame()
        div.setStyleSheet("background-color: rgba(255, 255, 255, 18); border: none; max-height: 1px; min-height: 1px;")
        ll.addWidget(div)

        lbl_rr = QLabel("回报率 (次/秒)")
        lbl_rr.setFont(make_apple_font(14, QFont.DemiBold))
        lbl_rr.setStyleSheet("color: #f8fafc;")
        ll.addWidget(lbl_rr)

        lbl_rr_desc = QLabel("选择鼠标向计算机报告数据的频率 (Hz)。")
        lbl_rr_desc.setProperty("class", "rowDesc")
        ll.addWidget(lbl_rr_desc)

        self.rate_selector = PollingRateDotSelector()
        self.rate_selector.rateSelected.connect(self._on_rate_selected)
        ll.addWidget(self.rate_selector)

        ll.addStretch(1)

        self.btn_auto_restore = QPushButton("⚡ 休眠唤醒自动恢复 DPI：已开启")
        self.btn_auto_restore.setCheckable(True)
        self.btn_auto_restore.setCursor(Qt.PointingHandCursor)
        self.btn_auto_restore.setToolTip("鼠标深度休眠唤醒后固件会重置回 800 DPI，开启后 AuroraDesktop 会在约 0.1 秒内自动恢复你设定的 DPI 与回报率")
        self.btn_auto_restore.clicked.connect(self._on_toggle_auto_restore)
        ll.addWidget(self.btn_auto_restore)

        self.btn_reset_defaults = QPushButton("恢复默认设置")
        self.btn_reset_defaults.setCursor(Qt.PointingHandCursor)
        self.btn_reset_defaults.setFixedHeight(36)
        self.btn_reset_defaults.clicked.connect(self._on_reset_defaults)
        ll.addWidget(self.btn_reset_defaults)

        split.addWidget(left_card, 0)

        # --- RIGHT CARD: Interactive DPI Speed Track ---
        right_card = QFrame()
        right_card.setProperty("class", "sectionCard")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(20, 20, 20, 18)
        rl.setSpacing(10)

        lbl_r_title = QLabel("DPI 速度")
        lbl_r_title.setAlignment(Qt.AlignCenter)
        lbl_r_title.setFont(make_apple_font(18, QFont.Bold))
        lbl_r_title.setStyleSheet("color: #f8fafc;")
        rl.addWidget(lbl_r_title)

        legend_row = QHBoxLayout()
        legend_row.setSpacing(6)
        legend_row.addStretch(1)
        lbl_diamond = _DiamondGlyphWidget(14, "#f8fafc")
        lbl_leg_txt = QLabel("DPI 切换速度")
        lbl_leg_txt.setStyleSheet("color: #e2e8f0; font-size: 12px; font-weight: 600;")
        legend_row.addWidget(lbl_diamond, 0, Qt.AlignVCenter)
        legend_row.addWidget(lbl_leg_txt, 0, Qt.AlignVCenter)
        legend_row.addStretch(1)
        rl.addLayout(legend_row)

        lbl_edit_hint = QLabel("点击 DPI 速度数值可手动修改，双击滑块空白处可新增档位。")
        lbl_edit_hint.setAlignment(Qt.AlignCenter)
        lbl_edit_hint.setProperty("class", "rowDesc")
        rl.addWidget(lbl_edit_hint)

        rl.addStretch(1)

        self.dpi_slider = DpiMultiSliderWidget()
        self.dpi_slider.presetsChanged.connect(self._on_slider_presets_changed)
        rl.addWidget(self.dpi_slider)

        rl.addStretch(1)

        # Bottom G HUB-style helper notes + DPI Shift diamond toggle
        lbl_del_hint = QLabel("如需删除 DPI 速度，将其垂直拖出滑块即可。")
        lbl_del_hint.setAlignment(Qt.AlignCenter)
        lbl_del_hint.setProperty("class", "rowDesc")
        rl.addWidget(lbl_del_hint)

        shift_row = QHBoxLayout()
        shift_row.setSpacing(6)
        shift_row.addStretch(1)
        lbl_shift_prompt = QLabel("如需将当前速度切换为 DPI 切换速度，请点击此按钮：")
        lbl_shift_prompt.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        self.btn_toggle_shift = _DiamondToggleButton()
        self.btn_toggle_shift.setToolTip("将当前激活的 DPI 档位标记为 DPI 切换速度 (◆)")
        self.btn_toggle_shift.clicked.connect(self._on_set_current_as_shift)
        shift_row.addWidget(lbl_shift_prompt)
        shift_row.addWidget(self.btn_toggle_shift)
        shift_row.addStretch(1)
        rl.addLayout(shift_row)

        # Footer live hardware telemetry readout
        self.lbl_hw_footer = QLabel("等待读取 HID++ 2.0 硬件状态...")
        self.lbl_hw_footer.setAlignment(Qt.AlignCenter)
        self.lbl_hw_footer.setStyleSheet("color: #64748b; font-size: 11px; padding-top: 4px;")
        rl.addWidget(self.lbl_hw_footer)

        split.addWidget(right_card, 1)
        root.addLayout(split, 1)

    def _rebuild_preset_chips(self):
        while self.chips_row.count():
            item = self.chips_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._preset_chips.clear()

        presets = self._cfg["presets"]
        active_idx = self._cfg["active_index"]
        for i, dpi in enumerate(presets):
            col = DPI_SLOT_COLORS[i % len(DPI_SLOT_COLORS)]
            is_act = (i == active_idx)
            btn = QPushButton(str(dpi))
            btn.setCursor(Qt.PointingHandCursor)
            border_bot = f"border-bottom: 2px solid {col};" if is_act else "border-bottom: 2px solid transparent;"
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; {border_bot} "
                f"color: {col}; font-size: 13px; font-weight: {'700' if is_act else '600'}; "
                "padding: 3px 4px; border-radius: 0px; }}"
                "QPushButton:hover { background: rgba(255, 255, 255, 14); border-radius: 5px; }"
            )
            btn.clicked.connect(lambda _=False, idx=i: self._on_chip_clicked(idx))
            btn.installEventFilter(self)
            btn.setProperty("dpi_idx", i)
            self.chips_row.addWidget(btn)
            self._preset_chips.append(btn)
        self.chips_row.addStretch(1)
        self.btn_add_preset.setEnabled(len(presets) < MAX_DPI_PRESETS)

    def eventFilter(self, obj, event):
        if isinstance(obj, QPushButton) and event.type() == QEvent.MouseButtonDblClick:
            idx = obj.property("dpi_idx")
            if isinstance(idx, int):
                self.dpi_slider.open_inline_editor(idx)
                return True
        return super().eventFilter(obj, event)

    def _sync_ui_from_cfg(self):
        self.dpi_slider.set_state(
            self._cfg["presets"],
            self._cfg["active_index"],
            self._cfg["shift_index"],
        )
        self._rebuild_preset_chips()
        self.btn_toggle_shift.set_active(self._cfg["active_index"] == self._cfg["shift_index"])
        ar_on = bool(self._cfg.get("auto_restore_on_wake", True))
        self.btn_auto_restore.blockSignals(True)
        self.btn_auto_restore.setChecked(ar_on)
        self.btn_auto_restore.blockSignals(False)
        self.btn_auto_restore.setText("⚡ 休眠唤醒自动恢复：已开启" if ar_on else "休眠唤醒自动恢复：已关闭")
        self.btn_auto_restore.setStyleSheet(
            "background-color: rgba(45, 212, 191, 28); color: #5eead4; border: 1px solid rgba(45, 212, 191, 95); "
            "border-radius: 8px; padding: 6px 10px; font-size: 11px; font-weight: 600;"
            if ar_on
            else "background-color: #141d31; color: #94a3b8; border: 1px solid rgba(255,255,255,18); "
            "border-radius: 8px; padding: 6px 10px; font-size: 11px; font-weight: 500;"
        )

    def _emit_config(self):
        self.configChanged.emit(dict(self._cfg))

    def _on_chip_clicked(self, idx: int):
        if 0 <= idx < len(self._cfg["presets"]):
            self._cfg["active_index"] = idx
            dpi = self._cfg["presets"][idx]
            self._cfg["last_dpi"] = dpi
            self._sync_ui_from_cfg()
            self._emit_config()
            self._bridge.request_set_dpi(dpi)

    def _on_slider_presets_changed(self, presets: list, active_idx: int, shift_idx, commit_to_hw: bool):
        self._cfg["presets"] = list(presets)
        self._cfg["active_index"] = int(active_idx)
        self._cfg["shift_index"] = shift_idx
        dpi = self._cfg["presets"][self._cfg["active_index"]]
        self._cfg["last_dpi"] = dpi
        self._rebuild_preset_chips()
        self.btn_toggle_shift.set_active(self._cfg["active_index"] == self._cfg["shift_index"])
        ar_on = bool(self._cfg.get("auto_restore_on_wake", True))
        self.btn_auto_restore.blockSignals(True)
        self.btn_auto_restore.setChecked(ar_on)
        self.btn_auto_restore.blockSignals(False)
        self.btn_auto_restore.setText("⚡ 休眠唤醒自动恢复：已开启" if ar_on else "休眠唤醒自动恢复：已关闭")
        self.btn_auto_restore.setStyleSheet(
            "background-color: rgba(45, 212, 191, 28); color: #5eead4; border: 1px solid rgba(45, 212, 191, 95); "
            "border-radius: 8px; padding: 6px 10px; font-size: 11px; font-weight: 600;"
            if ar_on
            else "background-color: #141d31; color: #94a3b8; border: 1px solid rgba(255,255,255,18); "
            "border-radius: 8px; padding: 6px 10px; font-size: 11px; font-weight: 500;"
        )
        self._emit_config()
        if commit_to_hw:
            self._bridge.request_set_dpi(dpi)

    def _on_add_preset(self):
        presets = list(self._cfg["presets"])
        if len(presets) >= MAX_DPI_PRESETS:
            return
        caps = self._state.dpi_caps if self._state.connected else DpiCapabilities()
        # Pick a clean midpoint or next ergonomic DPI value not already in presets
        candidates = [400, 800, 1200, 1600, 2400, 3200, 4000, 6400]
        new_dpi = next((caps.snap(c) for c in candidates if caps.snap(c) not in presets), None)
        if new_dpi is None:
            new_dpi = caps.snap(min(caps.max_dpi, presets[-1] + max(200, caps.step)))
        presets.append(new_dpi)
        presets.sort()
        self._cfg["presets"] = presets
        self._cfg["active_index"] = presets.index(new_dpi)
        self._cfg["last_dpi"] = new_dpi
        self._sync_ui_from_cfg()
        self._emit_config()
        self._bridge.request_set_dpi(new_dpi)

    def _on_set_current_as_shift(self):
        self._cfg["shift_index"] = self._cfg["active_index"]
        self._sync_ui_from_cfg()
        self._emit_config()

    def _on_toggle_auto_restore(self):
        self._cfg["auto_restore_on_wake"] = bool(self.btn_auto_restore.isChecked())
        self._sync_ui_from_cfg()
        self._emit_config()

    def _on_rate_selected(self, rate_hz: int):
        self._cfg["last_report_rate"] = int(rate_hz)
        self._emit_config()
        self._bridge.request_set_report_rate(rate_hz)

    def _on_reset_defaults(self):
        caps = self._state.dpi_caps if self._state.connected else DpiCapabilities()
        def_dpi = caps.snap(self._state.default_dpi or 800)
        defaults = sorted(dict.fromkeys([caps.snap(v) for v in (400, def_dpi, 1600, 3200)]))
        self._cfg["presets"] = defaults
        self._cfg["active_index"] = defaults.index(def_dpi)
        self._cfg["shift_index"] = 0
        self._cfg["last_dpi"] = def_dpi
        self._cfg["last_report_rate"] = 1000 if 1000 in self._state.supported_report_rates else self._state.supported_report_rates[0]
        self._sync_ui_from_cfg()
        self.rate_selector.set_current_rate(self._cfg["last_report_rate"])
        self._emit_config()
        self._bridge.request_set_dpi(def_dpi)
        self._bridge.request_set_report_rate(self._cfg["last_report_rate"])

    def _on_state_refreshed(self, state: LogitechMouseState):
        self._state = state
        self.btn_rescan.setEnabled(True)
        self.btn_rescan.setText("🔄 重新检测")

        if not state.connected:
            self.lbl_device_name.setText("LOGITECH HID++ 2.0")
            self.bat_pill.set_battery(False, None, False, "未连接")
            self.lbl_status_banner.setText(f"⚠️ {state.error or '未检测到罗技 HID++ 2.0 鼠标，请晃动鼠标唤醒后点击重新检测。'}")
            self.lbl_status_banner.show()
            self.rate_selector.set_hw_enabled(False)
            self.lbl_hw_footer.setText("当前处于离线预览状态 · 晃动唤醒鼠标后将自动直连 HID++ 2.0")
            if self.isVisible() and not self._wake_timer.isActive():
                self._wake_timer.start()
            return

        self._wake_timer.stop()

        self.lbl_status_banner.hide()
        self.lbl_device_name.setText(state.name.upper())
        self.bat_pill.set_battery(True, state.battery_percent, state.charging, "HID++ 2.0")
        self.dpi_slider.set_capabilities(state.dpi_caps)
        self.rate_selector.set_hw_enabled(state.supports_report_rate)
        self.rate_selector.set_rates(state.supported_report_rates, state.current_report_rate)

        # Guard: if mouse just woke up at firmware default (e.g. 800) while user's saved DPI differs,
        # restore user's saved DPI immediately instead of clobbering config!
        saved_dpi = self._cfg.get("last_dpi")
        if (
            self._cfg.get("auto_restore_on_wake", True)
            and state.supports_dpi
            and saved_dpi
            and state.default_dpi
            and state.current_dpi == state.default_dpi
            and state.dpi_caps.snap(int(saved_dpi)) != state.default_dpi
        ):
            self._bridge.request_set_dpi(int(saved_dpi))
        else:
            self._cfg = sync_presets_with_live_dpi(self._cfg, state.current_dpi, state.dpi_caps)
        if state.current_report_rate:
            self._cfg["last_report_rate"] = state.current_report_rate
        self._sync_ui_from_cfg()
        self._emit_config()

        mode_txt = "主机模式" if state.onboard_mode == 2 else ("板载内存" if state.onboard_mode == 1 else "标准模式")
        self.lbl_hw_footer.setText(
            f"HID++ {state.protocol} 直连 · PID 0x{state.pid:04X} · 传感器 {state.dpi_caps.min_dpi}–{state.dpi_caps.max_dpi} DPI "
            f"(步进 {state.dpi_caps.step}) · {mode_txt}"
        )
        self.liveMetricsUpdated.emit(state)

    def _on_dpi_written(self, ok: bool, confirmed_dpi, err: str):
        if ok and confirmed_dpi is not None:
            self.lbl_status_banner.hide()
            self._state = LogitechMouseState(**{**self._state.__dict__, "current_dpi": int(confirmed_dpi)})
            self.liveMetricsUpdated.emit(self._state)
        elif err:
            self.lbl_status_banner.setText(f"⚠️ {err}")
            self.lbl_status_banner.show()

    def _on_rate_written(self, ok: bool, confirmed_hz, err: str):
        if ok and confirmed_hz is not None:
            self.lbl_status_banner.hide()
            self.rate_selector.set_current_rate(int(confirmed_hz))
            self._state = LogitechMouseState(**{**self._state.__dict__, "current_report_rate": int(confirmed_hz)})
            self.liveMetricsUpdated.emit(self._state)
        elif err:
            self.lbl_status_banner.setText(f"⚠️ {err}")
            self.lbl_status_banner.show()


# ---------------------------------------------------------------------------
# Compact Acrylic Taskbar Quick Control Flyout (Left-click taskbar battery!)
# ---------------------------------------------------------------------------


class MouseControlFlyout(QWidget):
    """Sleek dark-glass quick DPI & polling rate popover anchored above the taskbar battery badge."""

    configChanged = Signal(dict)
    liveMetricsUpdated = Signal(object)
    openFullSettingsRequested = Signal()

    FLYOUT_W = 348

    def __init__(
        self,
        mouse_cfg_provider: Callable[[], dict],
        theme_provider: Callable[[], tuple[QColor, QColor, QColor]],
        manager: LogitechHidppManager | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._mouse_cfg_provider = mouse_cfg_provider
        self._theme_provider = theme_provider
        self._cfg = normalize_mouse_cfg(mouse_cfg_provider())
        self._state = LogitechMouseState()
        self._closed = False
        self._acrylic_applied = False
        self._last_hide_ts = 0.0

        self._bridge = LogitechMouseAsyncBridge(manager=manager, parent=self)
        self._bridge.stateRefreshed.connect(self._on_state_refreshed)
        self._bridge.dpiWritten.connect(self._on_dpi_written)
        self._bridge.reportRateWritten.connect(self._on_rate_written)

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(self.FLYOUT_W)
        self._build_ui()

    def shutdown(self):
        self._closed = True
        self._bridge.shutdown()
        self.hide()
        self.close()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # Header row: Name + Native Battery Pill
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.lbl_name = QLabel("PRO X SUPERLIGHT")
        self.lbl_name.setFont(make_apple_font(14, QFont.Bold))
        self.lbl_name.setStyleSheet("color: #f8fafc;")
        self.bat_pill = NativeBatteryPill()
        self.bat_pill.setFixedHeight(26)
        self.bat_pill.setMinimumWidth(142)
        hdr.addWidget(self.lbl_name, 1)
        hdr.addWidget(self.bat_pill, 0)
        lay.addLayout(hdr)

        # DPI Preset Pills
        lbl_dpi = QLabel("DPI 档位（点击实时切换）")
        lbl_dpi.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        lay.addWidget(lbl_dpi)

        self._dpi_row_wrap = QWidget()
        self._dpi_row = QHBoxLayout(self._dpi_row_wrap)
        self._dpi_row.setContentsMargins(0, 0, 0, 0)
        self._dpi_row.setSpacing(6)
        lay.addWidget(self._dpi_row_wrap)

        # Polling Rate Pills
        lbl_rr = QLabel("回报率 (Hz)")
        lbl_rr.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        lay.addWidget(lbl_rr)

        self._rr_row_wrap = QWidget()
        self._rr_row = QHBoxLayout(self._rr_row_wrap)
        self._rr_row.setContentsMargins(0, 0, 0, 0)
        self._rr_row.setSpacing(6)
        lay.addWidget(self._rr_row_wrap)

        # Status line
        self.lbl_status = QLabel("正在读取 HID++ 2.0 状态...")
        self.lbl_status.setStyleSheet("color: #64748b; font-size: 11px;")
        lay.addWidget(self.lbl_status)

        # Footer action row
        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_refresh = QPushButton("🔄 刷新")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,12); color: #e2e8f0; "
            "border: 1px solid rgba(255,255,255,22); border-radius: 7px; padding: 5px 10px; font-size: 12px; }"
            "QPushButton:hover { background: rgba(255,255,255,22); }"
        )
        btn_refresh.clicked.connect(lambda: self._bridge.request_refresh(force_rescan=True))

        btn_full = QPushButton("⚙️ 打开完整调参面板 →")
        btn_full.setCursor(Qt.PointingHandCursor)
        btn_full.setStyleSheet(
            "QPushButton { background: rgba(20, 184, 166, 48); color: #5eead4; "
            "border: 1px solid rgba(45, 212, 191, 130); border-radius: 7px; padding: 5px 12px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(20, 184, 166, 80); color: #ffffff; }"
        )
        btn_full.clicked.connect(self._on_open_full)

        foot.addWidget(btn_refresh)
        foot.addWidget(btn_full, 1)
        lay.addLayout(foot)

        self._rebuild_pills()

    def _rebuild_pills(self):
        for layout in (self._dpi_row, self._rr_row):
            while layout.count():
                item = layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()

        presets = self._cfg["presets"]
        active_idx = self._cfg["active_index"]
        for i, dpi in enumerate(presets):
            col = DPI_SLOT_COLORS[i % len(DPI_SLOT_COLORS)]
            is_act = (i == active_idx)
            btn = QPushButton(str(dpi))
            btn.setCursor(Qt.PointingHandCursor)
            bg = "rgba(255, 255, 255, 22)" if is_act else "rgba(255, 255, 255, 8)"
            bd = col if is_act else "rgba(255, 255, 255, 18)"
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {col}; border: 1.5px solid {bd}; "
                "border-radius: 8px; padding: 6px 4px; font-size: 12px; font-weight: 700; }"
                f"QPushButton:hover {{ border-color: {col}; background: rgba(255,255,255,28); }}"
            )
            btn.clicked.connect(lambda _=False, idx=i: self._on_pick_dpi(idx))
            self._dpi_row.addWidget(btn, 1)

        rates = self._state.supported_report_rates or (1000, 500, 250, 125)
        cur_rr = self._state.current_report_rate or self._cfg.get("last_report_rate", 1000)
        for hz in rates:
            is_act = (hz == cur_rr)
            btn = QPushButton(f"{hz}")
            btn.setCursor(Qt.PointingHandCursor)
            if is_act:
                qss = (
                    "QPushButton { background: rgba(45, 212, 191, 45); color: #5eead4; "
                    "border: 1.5px solid #2dd4bf; border-radius: 8px; padding: 5px 4px; font-size: 12px; font-weight: 700; }"
                )
            else:
                qss = (
                    "QPushButton { background: rgba(255, 255, 255, 8); color: #cbd5e1; "
                    "border: 1px solid rgba(255, 255, 255, 18); border-radius: 8px; padding: 5px 4px; font-size: 12px; font-weight: 500; }"
                    "QPushButton:hover { border-color: rgba(45, 212, 191, 120); color: #ffffff; }"
                )
            btn.setStyleSheet(qss)
            btn.clicked.connect(lambda _=False, r=hz: self._on_pick_rate(r))
            self._rr_row.addWidget(btn, 1)

        self.adjustSize()

    def toggle_at_anchor(self, anchor_rect: QRect | None = None):
        if self.isVisible():
            self.dismiss()
            return
        # Prevent instant reopen if the click that dismissed via WindowDeactivate was on the badge itself
        if time.monotonic() - self._last_hide_ts < 0.22:
            return
        self._cfg = normalize_mouse_cfg(self._mouse_cfg_provider(), self._state.dpi_caps if self._state.connected else None)
        self._rebuild_pills()
        self.adjustSize()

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
        self._bridge.request_refresh(force_rescan=False)

    def dismiss(self):
        if self.isVisible():
            self._last_hide_ts = time.monotonic()
            self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._acrylic_applied:
            apply_acrylic_and_rounded_corners(int(self.winId()), 0xD80B1221)
            self._acrylic_applied = True

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            self.dismiss()
        super().changeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        c1, _, c2 = self._theme_provider()
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        painter.setBrush(QColor(11, 18, 33, 232))
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        g1 = QColor(c1)
        g1.setAlpha(135)
        g2 = QColor(c2)
        g2.setAlpha(95)
        grad.setColorAt(0.0, g1)
        grad.setColorAt(1.0, g2)
        painter.setPen(QPen(grad, 1.3))
        painter.drawRoundedRect(rect, 13.0, 13.0)

    def _on_pick_dpi(self, idx: int):
        if 0 <= idx < len(self._cfg["presets"]):
            self._cfg["active_index"] = idx
            dpi = self._cfg["presets"][idx]
            self._cfg["last_dpi"] = dpi
            self._rebuild_pills()
            self.configChanged.emit(dict(self._cfg))
            self.lbl_status.setText(f"正在写入 {dpi} DPI...")
            self._bridge.request_set_dpi(dpi)

    def _on_pick_rate(self, rate_hz: int):
        self._cfg["last_report_rate"] = int(rate_hz)
        self._state = LogitechMouseState(**{**self._state.__dict__, "current_report_rate": int(rate_hz)})
        self._rebuild_pills()
        self.configChanged.emit(dict(self._cfg))
        self.lbl_status.setText(f"正在切换回报率至 {rate_hz} Hz...")
        self._bridge.request_set_report_rate(rate_hz)

    def _on_open_full(self):
        self.dismiss()
        self.openFullSettingsRequested.emit()

    def _on_state_refreshed(self, state: LogitechMouseState):
        if self._closed:
            return
        self._state = state
        if state.connected:
            self.lbl_name.setText(state.name)
            self.bat_pill.set_battery(True, state.battery_percent, state.charging, "HID++ 2.0")
            saved_dpi = self._cfg.get("last_dpi")
            if (
                self._cfg.get("auto_restore_on_wake", True)
                and state.supports_dpi
                and saved_dpi
                and state.default_dpi
                and state.current_dpi == state.default_dpi
                and state.dpi_caps.snap(int(saved_dpi)) != state.default_dpi
            ):
                self._bridge.request_set_dpi(int(saved_dpi))
            else:
                self._cfg = sync_presets_with_live_dpi(self._cfg, state.current_dpi, state.dpi_caps)
            if state.current_report_rate:
                self._cfg["last_report_rate"] = state.current_report_rate
            self._rebuild_pills()
            self.configChanged.emit(dict(self._cfg))
            self.lbl_status.setText(
                f"HID++ {state.protocol} 直连 · 当前 {state.current_dpi or '--'} DPI / {state.current_report_rate or '--'} Hz"
            )
            self.liveMetricsUpdated.emit(state)
        else:
            self.lbl_name.setText("罗技鼠标未连接")
            self.bat_pill.set_battery(False, None, False, "离线")
            self.lbl_status.setText("未检测到已唤醒的罗技鼠标，晃动鼠标后点击刷新")

    def _on_dpi_written(self, ok: bool, confirmed_dpi, err: str):
        if self._closed:
            return
        if ok and confirmed_dpi is not None:
            self._state = LogitechMouseState(**{**self._state.__dict__, "current_dpi": int(confirmed_dpi)})
            self.lbl_status.setText(f"✓ 已生效：{confirmed_dpi} DPI / {self._state.current_report_rate or '--'} Hz")
            self.liveMetricsUpdated.emit(self._state)
        elif err:
            self.lbl_status.setText(f"⚠️ {err}")

    def _on_rate_written(self, ok: bool, confirmed_hz, err: str):
        if self._closed:
            return
        if ok and confirmed_hz is not None:
            self._state = LogitechMouseState(**{**self._state.__dict__, "current_report_rate": int(confirmed_hz)})
            self._rebuild_pills()
            self.lbl_status.setText(f"✓ 已生效：{self._state.current_dpi or '--'} DPI / {confirmed_hz} Hz")
            self.liveMetricsUpdated.emit(self._state)
        elif err:
            self.lbl_status.setText(f"⚠️ {err}")
