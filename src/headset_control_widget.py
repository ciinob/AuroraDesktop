# -*- coding: utf-8 -*-
"""Aurora Sony INZONE H9 II Control UI, Taskbar Battery Badge & Quick Flyout.

Fuses a Sony INZONE Hub-inspired workspace (Sound Profiles, 10-band EQ with
Standard/Immersive axis, DRC, Spatial Sound, ANC/Ambient/Voice Focus, Hardware
Volume, Game/Chat Balance, Mic Volume/AGC/Sidetone/Live Peak Test) into
AuroraDesktop's dark-glass Settings Center, plus a native taskbar headset
battery badge and Acrylic quick-control flyout.
"""
from __future__ import annotations

import ctypes
import queue
import threading
import time
from typing import Callable
import uuid

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal, QObject
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QRadioButton,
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
from sony_inzone import (
    ANC_AMBIENT,
    ANC_NOISE_CANCEL,
    ANC_OFF,
    EQ_BAND_LABELS,
    INZONE_EQ_PRESETS,
    InzoneApoStore,
    InzoneHeadsetState,
    SonyInzoneManager,
    get_shared_inzone_manager,
)
from widgets import DIALOG_QSS, MENU_QSS, make_apple_font
from win32_utils import ASFW_ANY, apply_acrylic_and_rounded_corners, is_window_below_hwnd, user32

# Signature Sony INZONE royal-violet accent harmonized with Aurora dark glass
INZONE_ACCENT = "#7c3aed"
INZONE_ACCENT_LIGHT = "#a78bfa"
INZONE_ACCENT_GLOW = "#8b5cf6"

INZONE_SLIDER_QSS = """
QSlider::groove:horizontal {
    height: 4px;
    background: rgba(148, 163, 184, 65);
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6d28d9, stop:1 #a78bfa);
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #f8fafc;
    border: 1.5px solid #8b5cf6;
    width: 10px;
    height: 18px;
    margin: -7px 0px;
    border-radius: 3px;
}
QSlider::handle:horizontal:hover {
    background: #ffffff;
    border-color: #c4b5fd;
}
QSlider::handle:horizontal:disabled {
    background: #475569;
    border-color: #334155;
}
QSlider::sub-page:horizontal:disabled {
    background: #334155;
}
"""

INZONE_RADIO_QSS = """
QRadioButton {
    color: #e2e8f0;
    font-size: 13px;
    spacing: 8px;
    background: transparent;
}
QRadioButton::indicator {
    width: 14px;
    height: 14px;
    border-radius: 9px;
    border: 2px solid #64748b;
    background: #0d1526;
}
QRadioButton::indicator:hover {
    border-color: #a78bfa;
}
QRadioButton::indicator:checked {
    width: 8px;
    height: 8px;
    border-radius: 9px;
    border: 5px solid #7c3aed;
    background: #f8fafc;
}
QRadioButton:disabled {
    color: #64748b;
}
"""


# ---------------------------------------------------------------------------
# Config Normalization & Sync with Sony SoundProfile.json
# ---------------------------------------------------------------------------


def _default_profiles() -> list[dict]:
    return [
        {
            "id": str(uuid.uuid4()),
            "name": "默认",
            "eq_preset": "FLAT",
            "eq_axis": "STANDARD",
            "eq_gains": [0] * 10,
            "surround": False,
            "drc": "OFF",
        },
    ]


def normalize_inzone_cfg(raw_cfg: dict | None, apo_store: InzoneApoStore | None = None) -> dict:
    """Load/merge persisted config with Sony SoundProfile.json & live APO YAML so user presets are never lost."""
    cfg = dict(raw_cfg or {})
    store = apo_store or InzoneApoStore()

    saved_profiles = cfg.get("profiles")
    profiles: list[dict] = []
    if isinstance(saved_profiles, list) and saved_profiles:
        for p in saved_profiles:
            if isinstance(p, dict) and p.get("name"):
                gains = [max(-12, min(12, int(round(float(v))))) for v in list(p.get("eq_gains", [0] * 10))[:10]]
                while len(gains) < 10:
                    gains.append(0)
                profiles.append({
                    "id": str(p.get("id") or uuid.uuid4()),
                    "name": str(p["name"]),
                    "eq_preset": str(p.get("eq_preset") or "CUSTOM").upper(),
                    "eq_axis": str(p.get("eq_axis") or "STANDARD").upper(),
                    "eq_gains": gains,
                    "surround": bool(p.get("surround", False)),
                    "drc": str(p.get("drc") or "OFF").upper(),
                })

    # Import any profiles from Sony's SoundProfile.json not already in our saved list
    sony_profiles = store.load_sound_profiles()
    existing_names = {p["name"] for p in profiles}
    for sp in sony_profiles:
        if sp["name"] not in existing_names:
            profiles.append(sp)
            existing_names.add(sp["name"])

    if not profiles:
        profiles = _default_profiles()

    active_name = str(cfg.get("active_profile") or "")
    if active_name not in {p["name"] for p in profiles}:
        # Auto-match active profile to whatever is currently live in the Game APO YAML!
        live_apo = store.read_active_game_apo_state()
        live_gains = live_apo.get("eq_gains")
        matched = None
        if live_gains:
            for p in profiles:
                if p["eq_gains"] == live_gains:
                    matched = p["name"]
                    break
        active_name = matched or profiles[0]["name"]

    return {
        "active_profile": active_name,
        "profiles": profiles,
        "last_anc_mode": int(cfg.get("last_anc_mode", ANC_NOISE_CANCEL)),
        "last_ambient_level": max(1, min(20, int(cfg.get("last_ambient_level", 20)))),
        "last_voice_focus": bool(cfg.get("last_voice_focus", False)),
        "last_hp_volume": max(0, min(30, int(cfg.get("last_hp_volume", 14)))),
        "last_balance": max(0, min(100, int(cfg.get("last_balance", 50)))),
        "last_sidetone": max(0, min(10, int(cfg.get("last_sidetone", 2)))),
        "last_mic_agc": bool(cfg.get("last_mic_agc", True)),
    }


def format_balance_label(balance: int) -> str:
    """Format 0..100 Game/Chat balance cleanly as 游戏 +N / 居中 / 聊天 +N."""
    diff = int(round((int(balance) - 50) / 10.0))
    if diff == 0:
        return "居中 (0)"
    if diff < 0:
        return f"偏向游戏 ({diff:+d})"
    return f"偏向聊天 ({diff:+d})"


def format_anc_short(mode: int) -> str:
    if mode == ANC_NOISE_CANCEL:
        return "降噪"
    if mode == ANC_AMBIENT:
        return "环境声音"
    return "关闭"


# ---------------------------------------------------------------------------
# Async Serialized Background Worker (Never blocks Qt GUI thread)
# ---------------------------------------------------------------------------


class SonyInzoneAsyncBridge(QObject):
    """Single-thread command queue with slider coalescing for Sony INZONE H9 II."""

    stateRefreshed = Signal(object)       # InzoneHeadsetState
    commandDone = Signal(str, bool, object, str)  # cmd_name, ok, value, err

    def __init__(self, manager: SonyInzoneManager | None = None, parent=None):
        super().__init__(parent)
        self._mgr = manager or get_shared_inzone_manager()
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._stop_ev = threading.Event()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="AuroraSonyInzoneWorker", daemon=True)
        self._thread.start()

    def request_refresh(self, force_rescan: bool = False):
        if not self._closed:
            self._queue.put(("refresh", bool(force_rescan)))

    def request_hp_volume(self, value: int):
        if not self._closed:
            self._queue.put(("hp_vol", int(value)))

    def request_balance(self, value: int):
        if not self._closed:
            self._queue.put(("balance", int(value)))

    def request_sidetone(self, value: int):
        if not self._closed:
            self._queue.put(("sidetone", int(value)))

    def request_anc(self, mode: int, ambient_level: int, voice_focus: bool):
        if not self._closed:
            self._queue.put(("anc", (int(mode), int(ambient_level), bool(voice_focus))))

    def request_mic_volume(self, percent: int):
        if not self._closed:
            self._queue.put(("mic_vol", int(percent)))

    def request_mic_agc(self, enabled: bool):
        if not self._closed:
            self._queue.put(("mic_agc", bool(enabled)))

    def request_apply_profile(self, profile: dict):
        if not self._closed:
            self._queue.put(("profile", dict(profile)))

    def shutdown(self):
        self._closed = True
        self._stop_ev.set()
        self._queue.put(("stop", None))

    def _run(self):
        coalesce_cmds = {"hp_vol", "balance", "sidetone", "anc", "mic_vol", "profile"}
        while not self._stop_ev.is_set():
            try:
                cmd, arg = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if cmd == "stop" or self._stop_ev.is_set():
                break

            if cmd in coalesce_cmds:
                while True:
                    try:
                        nc, na = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if nc == "stop":
                        self._stop_ev.set()
                        return
                    if nc == cmd:
                        arg = na
                    else:
                        self._queue.put((nc, na))
                        break

            try:
                if cmd == "refresh":
                    st = self._mgr.read_state(force_rescan=bool(arg))
                    if not self._closed:
                        self.stateRefreshed.emit(st)
                elif cmd == "hp_vol":
                    ok, val, err = self._mgr.set_hp_volume(int(arg))
                    if not self._closed:
                        self.commandDone.emit("hp_vol", ok, val, err)
                elif cmd == "balance":
                    ok, val, err = self._mgr.set_game_chat_balance(int(arg))
                    if not self._closed:
                        self.commandDone.emit("balance", ok, val, err)
                elif cmd == "sidetone":
                    ok, val, err = self._mgr.set_sidetone(int(arg))
                    if not self._closed:
                        self.commandDone.emit("sidetone", ok, val, err)
                elif cmd == "anc":
                    m, lvl, vf = arg
                    ok, val, err = self._mgr.set_anc_ambient(mode=m, ambient_level=lvl, voice_focus=vf)
                    if not self._closed:
                        self.commandDone.emit("anc", ok, val, err)
                elif cmd == "mic_vol":
                    ok = self._mgr.set_mic_volume(int(arg))
                    if not self._closed:
                        self.commandDone.emit("mic_vol", ok, int(arg), "" if ok else "设置麦克风音量失败")
                elif cmd == "mic_agc":
                    ok = self._mgr.set_mic_agc(bool(arg))
                    if not self._closed:
                        self.commandDone.emit("mic_agc", ok, bool(arg), "" if ok else "未找到 INZONE Mic APO 配置")
                elif cmd == "profile":
                    ok = self._mgr.apply_sound_profile(dict(arg))
                    if not self._closed:
                        self.commandDone.emit("profile", ok, arg, "" if ok else "未找到 INZONE Game APO 配置")
            except RuntimeError:
                break
            except Exception as exc:
                if not self._closed:
                    try:
                        self.commandDone.emit(cmd, False, None, str(exc))
                    except RuntimeError:
                        break


# ---------------------------------------------------------------------------
# Custom Interactive 10-Band EQ Graph & Purple Toggle Switch
# ---------------------------------------------------------------------------


class _VioletToggleSwitch(QWidget):
    """Smooth OFF/ON toggle switch in Sony INZONE royal-violet theme."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(62, 24)
        self.setCursor(Qt.PointingHandCursor)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = False):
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

    def _on_anim(self, val):
        self._pos = float(val)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.isEnabled() and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        enabled = self.isEnabled()

        painter.setBrush(QColor("#1a2234") if enabled else QColor("#121826"))
        painter.setPen(QPen(QColor(139, 92, 246, 130 if (self._checked and enabled) else 35), 1.0))
        painter.drawRoundedRect(r, 6.0, 6.0)

        half_w = (self.width() - 4.0) / 2.0
        kx = 2.0 + self._pos * half_w
        knob_rect = QRectF(kx, 2.0, half_w, self.height() - 4.0)
        knob_col = QColor("#7c3aed") if (self._checked and enabled) else (QColor("#334155") if enabled else QColor("#1e293b"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(knob_col)
        painter.drawRoundedRect(knob_rect, 4.5, 4.5)

        painter.setFont(make_apple_font(10, QFont.Bold))
        painter.setPen(QColor("#f8fafc") if (not self._checked and enabled) else QColor("#64748b"))
        painter.drawText(QRectF(2.0, 0.0, half_w, float(self.height())), Qt.AlignCenter, "OFF")
        painter.setPen(QColor("#ffffff") if (self._checked and enabled) else QColor("#64748b"))
        painter.drawText(QRectF(2.0 + half_w, 0.0, half_w, float(self.height())), Qt.AlignCenter, "ON")


class InzoneEqGraphWidget(QWidget):
    """Interactive 10-band EQ matching Sony INZONE Hub (31.5 Hz - 16 kHz, -12..+12 dB)."""

    gainsChanged = Signal(list, bool)  # gains_10, committed

    PAD_LEFT = 42.0
    PAD_RIGHT = 14.0
    PAD_TOP = 16.0
    PAD_BOTTOM = 28.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gains: list[int] = [0] * 10
        self._hover_band: int = -1
        self._drag_band: int = -1
        self._last_emit_ts: float = 0.0
        self.setMouseTracking(True)
        self.setFixedHeight(196)

    def set_gains(self, gains: list[int] | tuple[int, ...]):
        clean = [max(-12, min(12, int(round(g)))) for g in list(gains)[:10]]
        while len(clean) < 10:
            clean.append(0)
        self._gains = clean
        self.update()

    def gains(self) -> list[int]:
        return list(self._gains)

    def _plot_rect(self) -> QRectF:
        return QRectF(
            self.PAD_LEFT,
            self.PAD_TOP,
            max(60.0, self.width() - self.PAD_LEFT - self.PAD_RIGHT),
            max(60.0, self.height() - self.PAD_TOP - self.PAD_BOTTOM),
        )

    def _band_x(self, idx: int) -> float:
        pr = self._plot_rect()
        step = pr.width() / 10.0
        return pr.left() + step * (idx + 0.5)

    def _db_to_y(self, db: float) -> float:
        pr = self._plot_rect()
        ratio = (12.0 - float(db)) / 24.0
        return pr.top() + max(0.0, min(1.0, ratio)) * pr.height()

    def _y_to_db(self, y: float) -> int:
        pr = self._plot_rect()
        ratio = (y - pr.top()) / max(1.0, pr.height())
        db = 12.0 - max(0.0, min(1.0, ratio)) * 24.0
        return max(-12, min(12, int(round(db))))

    def _hit_band(self, pos: QPointF) -> int:
        pr = self._plot_rect()
        if not pr.adjusted(-8, -10, 8, 12).contains(pos):
            return -1
        rel_x = pos.x() - pr.left()
        idx = int(rel_x / max(1.0, pr.width() / 10.0))
        return max(0, min(9, idx))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            idx = self._hit_band(event.position())
            if idx >= 0:
                self._drag_band = idx
                new_db = self._y_to_db(event.position().y())
                self._gains[idx] = new_db
                self.update()
                self.gainsChanged.emit(list(self._gains), False)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            idx = self._hit_band(event.position())
            if idx >= 0:
                self._gains[idx] = 0
                self.update()
                self.gainsChanged.emit(list(self._gains), True)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_band >= 0:
            new_db = self._y_to_db(pos.y())
            if self._gains[self._drag_band] != new_db:
                self._gains[self._drag_band] = new_db
                self.update()
                now = time.monotonic()
                if now - self._last_emit_ts >= 0.10:
                    self._last_emit_ts = now
                    self.gainsChanged.emit(list(self._gains), True)
            return
        hit = self._hit_band(pos)
        if hit != self._hover_band:
            self._hover_band = hit
            self.setCursor(Qt.PointingHandCursor if hit >= 0 else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_band >= 0:
            self._drag_band = -1
            self.update()
            self.gainsChanged.emit(list(self._gains), True)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self._hover_band != -1:
            self._hover_band = -1
            self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        idx = self._hit_band(event.position())
        if idx >= 0:
            delta = 1 if event.angleDelta().y() > 0 else -1
            nv = max(-12, min(12, self._gains[idx] + delta))
            if nv != self._gains[idx]:
                self._gains[idx] = nv
                self.update()
                self.gainsChanged.emit(list(self._gains), True)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        pr = self._plot_rect()

        # Background subtle grid panel
        painter.setBrush(QColor(11, 17, 30, 195))
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        painter.drawRoundedRect(pr.adjusted(-2, -4, 2, 4), 8.0, 8.0)

        # Horizontal dB grid lines (-12, -6, 0, +6, +12)
        painter.setFont(make_apple_font(10, QFont.Medium))
        for db in (12, 6, 0, -6, -12):
            y = self._db_to_y(db)
            is_zero = (db == 0)
            pen = QPen(
                QColor(148, 163, 184, 95) if is_zero else QColor(148, 163, 184, 34),
                1.2 if is_zero else 0.9,
                Qt.SolidLine if is_zero else Qt.DashLine,
            )
            painter.setPen(pen)
            painter.drawLine(QPointF(pr.left(), y), QPointF(pr.right(), y))

            lbl = f"{db:+d} dB" if db != 0 else "0"
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(QRectF(2.0, y - 9.0, self.PAD_LEFT - 7.0, 18.0), Qt.AlignRight | Qt.AlignVCenter, lbl)

        zero_y = self._db_to_y(0)
        col_w = pr.width() / 10.0
        cap_w = min(28.0, max(16.0, col_w * 0.66))

        # Vertical band tracks, purple bars, crisp white caps & frequency labels
        for i, (freq_lbl, db) in enumerate(zip(EQ_BAND_LABELS, self._gains)):
            cx = self._band_x(i)
            is_act = (i == self._drag_band or i == self._hover_band)

            # Vertical guide rail
            painter.setPen(QPen(QColor(167, 139, 250, 55 if is_act else 20), 1.0))
            painter.drawLine(QPointF(cx, pr.top()), QPointF(cx, pr.bottom()))

            y = self._db_to_y(db)

            # Glowing violet bar from 0 dB centerline to cap
            if db != 0:
                top_y = min(y, zero_y)
                bot_y = max(y, zero_y)
                bar_r = QRectF(cx - cap_w * 0.34, top_y, cap_w * 0.68, max(2.0, bot_y - top_y))
                grad = QLinearGradient(bar_r.topLeft(), bar_r.bottomLeft())
                grad.setColorAt(0.0, QColor(167, 139, 250, 155 if is_act else 110))
                grad.setColorAt(1.0, QColor(109, 40, 217, 120 if is_act else 75))
                painter.setPen(Qt.NoPen)
                painter.setBrush(grad)
                painter.drawRoundedRect(bar_r, 3.0, 3.0)

            # Crisp white INZONE-style handle cap with royal-violet rim
            cap_r = QRectF(cx - cap_w / 2.0, y - 3.8, cap_w, 7.6)
            if is_act:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(139, 92, 246, 95))
                painter.drawRoundedRect(cap_r.adjusted(-2.5, -2.5, 2.5, 2.5), 4.0, 4.0)
            painter.setBrush(QColor("#ffffff"))
            painter.setPen(QPen(QColor("#7c3aed"), 1.5))
            painter.drawRoundedRect(cap_r, 2.2, 2.2)

            # Frequency label on X axis
            painter.setFont(make_apple_font(10, QFont.DemiBold if is_act else QFont.Medium))
            painter.setPen(QColor("#e2e8f0") if is_act else QColor("#94a3b8"))
            painter.drawText(QRectF(cx - col_w / 2.0, pr.bottom() + 6.0, col_w, 18.0), Qt.AlignCenter, freq_lbl)

        # Floating dB value badge on hovered/dragged band (just like INZONE Hub!)
        focus_idx = self._drag_band if self._drag_band >= 0 else self._hover_band
        if 0 <= focus_idx < 10:
            db = self._gains[focus_idx]
            cx = self._band_x(focus_idx)
            y = self._db_to_y(db)
            txt = f"{db:+d} dB" if db != 0 else "0 dB"
            bw, bh = 48.0, 20.0
            bx = max(pr.left(), min(pr.right() - bw, cx - bw / 2.0))
            by = y - 28.0 if (y - 28.0) >= pr.top() else y + 10.0
            pill = QRectF(bx, by, bw, bh)
            painter.setBrush(QColor(15, 23, 42, 240))
            painter.setPen(QPen(QColor("#a78bfa"), 1.1))
            painter.drawRoundedRect(pill, 5.0, 5.0)
            painter.setFont(make_apple_font(10, QFont.Bold))
            painter.setPen(QColor("#f8fafc"))
            painter.drawText(pill, Qt.AlignCenter, txt)


class _MicPeakMeterBar(QWidget):
    """Smooth real-time microphone peak VU bar for 麦克风测试."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._level = 0.0
        self._active = False
        self.setFixedHeight(10)

    def set_level(self, level: float, active: bool):
        self._active = bool(active)
        self._level = max(0.0, min(1.0, float(level)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setBrush(QColor("#0d1526"))
        painter.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
        painter.drawRoundedRect(r, 4.5, 4.5)
        if self._active and self._level > 0.005:
            fw = max(6.0, (self.width() - 2.0) * self._level)
            grad = QLinearGradient(0.0, 0.0, float(self.width()), 0.0)
            grad.setColorAt(0.0, QColor("#22c55e"))
            grad.setColorAt(0.65, QColor("#a78bfa"))
            grad.setColorAt(1.0, QColor("#f43f8e"))
            painter.setPen(Qt.NoPen)
            painter.setBrush(grad)
            painter.drawRoundedRect(QRectF(1.0, 1.0, fw, self.height() - 2.0), 4.0, 4.0)


class _HeadsetBatteryPill(QWidget):
    """Native Sony INZONE HID battery badge pill for header & flyout."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._connected = False
        self._percent: int | None = None
        self.setFixedHeight(30)
        self.setMinimumWidth(148)

    def set_battery(self, connected: bool, percent: int | None):
        self._connected = bool(connected)
        self._percent = None if percent is None else max(0, min(100, int(percent)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        bg = QColor(24, 22, 48, 232) if self._connected else QColor(20, 26, 40, 210)
        bd = QColor(139, 92, 246, 130) if self._connected else QColor(148, 163, 184, 55)
        painter.setBrush(bg)
        painter.setPen(QPen(bd, 1.0))
        painter.drawRoundedRect(rect, 9.0, 9.0)

        bx, by, bw, bh = 11.0, (self.height() - 11.0) / 2.0, 22.0, 11.0
        pct = self._percent
        if self._connected and pct is not None:
            fill_col = QColor("#22c55e") if pct >= 40 else (QColor("#facc15") if pct >= 20 else QColor("#f87171"))
            iw = max(2.0, (bw - 4.0) * (pct / 100.0)) if pct > 0 else 0.0
            if iw > 0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill_col)
                painter.drawRoundedRect(QRectF(bx + 2.0, by + 2.0, iw, bh - 4.0), 1.4, 1.4)

        fg = QColor("#f1f5f9") if self._connected else QColor("#64748b")
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(fg, 1.3))
        painter.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(bx + bw + 0.8, by + 3.2, 2.0, 4.6), 0.9, 0.9)

        painter.setFont(make_apple_font(12, QFont.DemiBold))
        txt = f"{pct}% · USB HID" if (self._connected and pct is not None) else "未连接耳机"
        painter.setPen(QColor("#f1f5f9") if self._connected else QColor("#94a3b8"))
        painter.drawText(QRectF(40.0, 0.0, self.width() - 46.0, float(self.height())), Qt.AlignLeft | Qt.AlignVCenter, txt)


# ---------------------------------------------------------------------------
# Full Sony INZONE H9 II Control Panel (Embedded in AuroraSettingsWindow)
# ---------------------------------------------------------------------------


class SonyInzoneControlPanel(QWidget):
    """Full INZONE Hub-inspired sound & hardware control center for INZONE H9 II."""

    configChanged = Signal(dict)
    liveStateUpdated = Signal(object)  # InzoneHeadsetState

    def __init__(
        self,
        inzone_cfg: dict | None = None,
        manager: SonyInzoneManager | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._mgr = manager or get_shared_inzone_manager()
        self._cfg = normalize_inzone_cfg(inzone_cfg, self._mgr.apo_store)
        self._state = InzoneHeadsetState()
        self._syncing = False
        self._mic_testing = False

        self._bridge = SonyInzoneAsyncBridge(manager=self._mgr, parent=self)
        self._bridge.stateRefreshed.connect(self._on_state_refreshed)
        self._bridge.commandDone.connect(self._on_cmd_done)

        self._mic_meter_timer = QTimer(self)
        self._mic_meter_timer.setInterval(45)
        self._mic_meter_timer.timeout.connect(self._on_mic_meter_tick)

        self._build_ui()
        self._load_profile_into_ui()

    def shutdown(self):
        self._mic_meter_timer.stop()
        self._mic_testing = False
        self._bridge.shutdown()

    def hideEvent(self, event):
        if self._mic_testing:
            self._stop_mic_test()
        super().hideEvent(event)

    def refresh_hardware(self, force_rescan: bool = False):
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("⏳ 扫描中...")
        self._bridge.request_refresh(force_rescan=force_rescan)

    def _active_profile(self) -> dict:
        name = self._cfg["active_profile"]
        for p in self._cfg["profiles"]:
            if p["name"] == name:
                return p
        return self._cfg["profiles"][0]

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 20)
        root.setSpacing(12)

        # Header banner (compact so everything fits cleanly inside 740px width!)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_name = QLabel("INZONE H9 II")
        self.lbl_name.setFont(make_apple_font(20, QFont.Bold))
        self.lbl_name.setStyleSheet("color: #f8fafc; letter-spacing: 0.4px;")
        top.addWidget(self.lbl_name, 1)

        self.lbl_mic_badge = QLabel("🎙️ 麦克风开启")
        self.lbl_mic_badge.setStyleSheet(
            "background: rgba(148,163,184,22); color: #cbd5e1; border: 1px solid rgba(255,255,255,20); "
            "border-radius: 8px; padding: 4px 8px; font-size: 11px; font-weight: 600;"
        )
        top.addWidget(self.lbl_mic_badge, 0, Qt.AlignVCenter)

        self.bat_pill = _HeadsetBatteryPill()
        self.bat_pill.setMinimumWidth(134)
        top.addWidget(self.bat_pill, 0, Qt.AlignVCenter)

        self.btn_refresh = QPushButton("🔄 刷新")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setStyleSheet("padding: 5px 10px;")
        self.btn_refresh.clicked.connect(lambda: self.refresh_hardware(force_rescan=True))
        top.addWidget(self.btn_refresh, 0, Qt.AlignVCenter)
        root.addLayout(top)

        self.lbl_sub = QLabel("原生 USB HID 直连 + INZONE APO 驱动直控 · 无需后台运行 INZONE Hub")
        self.lbl_sub.setProperty("class", "pageSub")
        self.lbl_sub.setWordWrap(True)
        root.addWidget(self.lbl_sub)

        self.lbl_notice = QLabel("")
        self.lbl_notice.setWordWrap(True)
        self.lbl_notice.setStyleSheet(
            "background-color: rgba(251, 191, 36, 22); color: #fde68a; "
            "border: 1px solid rgba(251, 191, 36, 75); border-radius: 10px; "
            "padding: 7px 12px; font-size: 12px;"
        )
        self.lbl_notice.hide()
        root.addWidget(self.lbl_notice)

        # Two-column layout faithfully mirroring Sony INZONE Hub screenshots
        cols = QHBoxLayout()
        cols.setSpacing(12)

        # ==================== LEFT COLUMN ====================
        left_col = QVBoxLayout()
        left_col.setSpacing(12)

        # Card 1: 声音配置文件 + 均衡器 + 动态范围控制
        c_eq = QFrame()
        c_eq.setProperty("class", "sectionCard")
        l_eq = QVBoxLayout(c_eq)
        l_eq.setContentsMargins(16, 15, 16, 15)
        l_eq.setSpacing(10)

        hdr_prof = QLabel("声音配置文件")
        hdr_prof.setFont(make_apple_font(15, QFont.Bold))
        hdr_prof.setStyleSheet("color: #f8fafc;")
        l_eq.addWidget(hdr_prof)

        prof_row = QHBoxLayout()
        prof_row.setSpacing(8)
        self.combo_profile = QComboBox()
        self.combo_profile.currentIndexChanged.connect(self._on_profile_selected)
        btn_save_prof = QPushButton("＋ 新建配置")
        btn_save_prof.setCursor(Qt.PointingHandCursor)
        btn_save_prof.clicked.connect(self._on_new_profile)
        self.btn_del_prof = QPushButton("删除")
        self.btn_del_prof.setObjectName("dangerBtn")
        self.btn_del_prof.setCursor(Qt.PointingHandCursor)
        self.btn_del_prof.clicked.connect(self._on_delete_profile)
        prof_row.addWidget(self.combo_profile, 1)
        prof_row.addWidget(btn_save_prof)
        prof_row.addWidget(self.btn_del_prof)
        l_eq.addLayout(prof_row)

        # EQ Preset cards strip
        lbl_eq = QLabel("均衡器 (10 段 EQ)")
        lbl_eq.setStyleSheet("color: #a78bfa; font-size: 12px; font-weight: 700; padding-top: 2px;")
        l_eq.addWidget(lbl_eq)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        self._preset_btns: dict[str, QPushButton] = {}
        for pkey, (plbl, pdesc, _) in INZONE_EQ_PRESETS.items():
            b = QPushButton(plbl)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(pdesc)
            b.setStyleSheet(
                "QPushButton { background: #141d31; color: #cbd5e1; border: 1px solid rgba(255,255,255,18); "
                "border-radius: 7px; padding: 5px 3px; min-width: 0px; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { border-color: #a78bfa; color: #ffffff; }"
                "QPushButton:checked { background: #6d28d9; border: 1px solid #a78bfa; color: #ffffff; }"
            )
            b.clicked.connect(lambda _=False, k=pkey: self._on_eq_preset_clicked(k))
            preset_row.addWidget(b, 1)
            self._preset_btns[pkey] = b
        l_eq.addLayout(preset_row)

        # Standard / Immersive Axis toggle bar
        axis_wrap = QFrame()
        axis_wrap.setStyleSheet("background: #0b1220; border: 1px solid rgba(255,255,255,22); border-radius: 7px;")
        ax_lay = QHBoxLayout(axis_wrap)
        ax_lay.setContentsMargins(3, 3, 3, 3)
        ax_lay.setSpacing(3)
        self.btn_axis_std = QPushButton("Standard")
        self.btn_axis_imm = QPushButton("Immersive")
        for b, mode_key in ((self.btn_axis_std, "STANDARD"), (self.btn_axis_imm, "IMMERSIVE")):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: transparent; color: #94a3b8; border: none; border-radius: 5px; "
                "padding: 4px 10px; font-size: 12px; font-weight: 700; }"
                "QPushButton:checked { background: #f8fafc; color: #090f1d; }"
            )
            b.clicked.connect(lambda _=False, mk=mode_key: self._on_axis_clicked(mk))
            ax_lay.addWidget(b, 1)
        l_eq.addWidget(axis_wrap)

        # 10-band interactive EQ graph
        self.eq_graph = InzoneEqGraphWidget()
        self.eq_graph.gainsChanged.connect(self._on_eq_graph_changed)
        l_eq.addWidget(self.eq_graph)

        # 动态范围控制 (DRC)
        drc_row = QHBoxLayout()
        drc_row.setSpacing(14)
        lbl_drc = QLabel("动态范围控制 (DRC)")
        lbl_drc.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: 600;")
        drc_row.addWidget(lbl_drc)
        self._drc_group = QButtonGroup(self)
        self._drc_radios: dict[str, QRadioButton] = {}
        for dkey, dlbl in (("HIGH", "高"), ("LOW", "低"), ("OFF", "关闭")):
            rb = QRadioButton(dlbl)
            rb.setStyleSheet(INZONE_RADIO_QSS)
            rb.setCursor(Qt.PointingHandCursor)
            self._drc_group.addButton(rb)
            self._drc_radios[dkey] = rb
            rb.clicked.connect(lambda _=False, dk=dkey: self._on_drc_changed(dk))
            drc_row.addWidget(rb)
        drc_row.addStretch(1)
        l_eq.addLayout(drc_row)
        left_col.addWidget(c_eq)

        # Card 2: 音量 (主音量 + 游戏/聊天平衡)
        c_vol = QFrame()
        c_vol.setProperty("class", "sectionCard")
        l_vol = QVBoxLayout(c_vol)
        l_vol.setContentsMargins(16, 14, 16, 14)
        l_vol.setSpacing(8)

        lbl_vol_hdr = QLabel("音量（耳机硬件直控）")
        lbl_vol_hdr.setFont(make_apple_font(14, QFont.Bold))
        lbl_vol_hdr.setStyleSheet("color: #f8fafc;")
        l_vol.addWidget(lbl_vol_hdr)

        mv_hdr = QHBoxLayout()
        mv_hdr.addWidget(QLabel("主音量"))
        mv_hdr.addStretch(1)
        self.lbl_hp_vol_val = QLabel("14 / 30")
        self.lbl_hp_vol_val.setStyleSheet("color: #c4b5fd; font-weight: 700; font-size: 12px;")
        mv_hdr.addWidget(self.lbl_hp_vol_val)
        l_vol.addLayout(mv_hdr)

        self.slider_hp_vol = QSlider(Qt.Horizontal)
        self.slider_hp_vol.setRange(0, 30)
        self.slider_hp_vol.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_hp_vol.valueChanged.connect(self._on_hp_vol_changed)
        l_vol.addWidget(self.slider_hp_vol)

        bal_hdr = QHBoxLayout()
        bal_hdr.addWidget(QLabel("游戏 / 聊天平衡"))
        bal_hdr.addStretch(1)
        self.lbl_bal_val = QLabel("居中 (0)")
        self.lbl_bal_val.setStyleSheet("color: #c4b5fd; font-weight: 700; font-size: 12px;")
        bal_hdr.addWidget(self.lbl_bal_val)
        l_vol.addLayout(bal_hdr)

        bal_row = QHBoxLayout()
        bal_row.setSpacing(8)
        lbl_game = QLabel("🎮 游戏")
        lbl_game.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self.slider_balance = QSlider(Qt.Horizontal)
        self.slider_balance.setRange(0, 10)  # 0..10 -> 0..100 step 10
        self.slider_balance.setTickPosition(QSlider.TicksBelow)
        self.slider_balance.setTickInterval(5)
        self.slider_balance.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_balance.valueChanged.connect(self._on_balance_changed)
        lbl_chat = QLabel("💬 聊天")
        lbl_chat.setStyleSheet("color: #94a3b8; font-size: 11px;")
        bal_row.addWidget(lbl_game)
        bal_row.addWidget(self.slider_balance, 1)
        bal_row.addWidget(lbl_chat)
        l_vol.addLayout(bal_row)

        left_col.addWidget(c_vol)
        cols.addLayout(left_col, 12)

        # ==================== RIGHT COLUMN ====================
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        # Card 3: 空间音效
        c_sp = QFrame()
        c_sp.setProperty("class", "sectionCard")
        l_sp = QVBoxLayout(c_sp)
        l_sp.setContentsMargins(16, 14, 16, 14)
        l_sp.setSpacing(8)

        sp_top = QHBoxLayout()
        lbl_sp = QLabel("空间音效 (360 Spatial)")
        lbl_sp.setFont(make_apple_font(14, QFont.Bold))
        lbl_sp.setStyleSheet("color: #f8fafc;")
        self.sw_spatial = _VioletToggleSwitch()
        self.sw_spatial.toggled.connect(self._on_spatial_toggled)
        sp_top.addWidget(lbl_sp)
        sp_top.addStretch(1)
        sp_top.addWidget(self.sw_spatial)
        l_sp.addLayout(sp_top)

        self.lbl_spatial_desc = QLabel("直控 INZONE APO 本地声场文件 (WH-G910N_standard.ba / HRTF)，开启后自动生效")
        self.lbl_spatial_desc.setProperty("class", "rowDesc")
        self.lbl_spatial_desc.setWordWrap(True)
        l_sp.addWidget(self.lbl_spatial_desc)
        right_col.addWidget(c_sp)

        # Card 4: 降噪 (ANC / 环境声音 / 关闭 + 等级 + 关注语音)
        c_anc = QFrame()
        c_anc.setProperty("class", "sectionCard")
        l_anc = QVBoxLayout(c_anc)
        l_anc.setContentsMargins(16, 14, 16, 14)
        l_anc.setSpacing(9)

        lbl_anc = QLabel("降噪与环境声音")
        lbl_anc.setFont(make_apple_font(14, QFont.Bold))
        lbl_anc.setStyleSheet("color: #f8fafc;")
        l_anc.addWidget(lbl_anc)

        self._anc_group = QButtonGroup(self)
        self._anc_radios: dict[int, QRadioButton] = {}
        for mode_id, mlbl in ((ANC_NOISE_CANCEL, "降噪 (ANC)"), (ANC_AMBIENT, "环境声音"), (ANC_OFF, "关闭")):
            rb = QRadioButton(mlbl)
            rb.setStyleSheet(INZONE_RADIO_QSS)
            rb.setCursor(Qt.PointingHandCursor)
            self._anc_group.addButton(rb, mode_id)
            self._anc_radios[mode_id] = rb
            rb.clicked.connect(lambda _=False, mid=mode_id: self._on_anc_mode_clicked(mid))
            l_anc.addWidget(rb)

        amb_hdr = QHBoxLayout()
        amb_hdr.addWidget(QLabel("环境声音等级"))
        amb_hdr.addStretch(1)
        self.lbl_amb_val = QLabel("20 / 20")
        self.lbl_amb_val.setStyleSheet("color: #c4b5fd; font-weight: 700; font-size: 12px;")
        amb_hdr.addWidget(self.lbl_amb_val)
        l_anc.addLayout(amb_hdr)

        self.slider_ambient = QSlider(Qt.Horizontal)
        self.slider_ambient.setRange(1, 20)
        self.slider_ambient.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_ambient.valueChanged.connect(self._on_ambient_level_changed)
        l_anc.addWidget(self.slider_ambient)

        vf_row = QHBoxLayout()
        vf_row.addWidget(QLabel("关注语音 (Focus on Voice)"))
        vf_row.addStretch(1)
        self.sw_voice_focus = _VioletToggleSwitch()
        self.sw_voice_focus.toggled.connect(self._on_voice_focus_toggled)
        vf_row.addWidget(self.sw_voice_focus)
        l_anc.addLayout(vf_row)
        right_col.addWidget(c_anc)

        # Card 5: 麦克风 (音量 + AGC + 侧音 + 实时测试)
        c_mic = QFrame()
        c_mic.setProperty("class", "sectionCard")
        l_mic = QVBoxLayout(c_mic)
        l_mic.setContentsMargins(16, 14, 16, 14)
        l_mic.setSpacing(9)

        lbl_mic = QLabel("麦克风")
        lbl_mic.setFont(make_apple_font(14, QFont.Bold))
        lbl_mic.setStyleSheet("color: #f8fafc;")
        l_mic.addWidget(lbl_mic)

        mv_row = QHBoxLayout()
        mv_row.addWidget(QLabel("麦克风音量"))
        mv_row.addStretch(1)
        self.lbl_mic_vol_val = QLabel("100%")
        self.lbl_mic_vol_val.setStyleSheet("color: #c4b5fd; font-weight: 700; font-size: 12px;")
        mv_row.addWidget(self.lbl_mic_vol_val)
        l_mic.addLayout(mv_row)

        self.slider_mic_vol = QSlider(Qt.Horizontal)
        self.slider_mic_vol.setRange(0, 100)
        self.slider_mic_vol.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_mic_vol.valueChanged.connect(self._on_mic_vol_changed)
        l_mic.addWidget(self.slider_mic_vol)

        agc_row = QHBoxLayout()
        agc_row.addWidget(QLabel("自动增益控制 (AGC)"))
        agc_row.addStretch(1)
        self.sw_mic_agc = _VioletToggleSwitch()
        self.sw_mic_agc.toggled.connect(self._on_mic_agc_toggled)
        agc_row.addWidget(self.sw_mic_agc)
        l_mic.addLayout(agc_row)

        st_hdr = QHBoxLayout()
        st_hdr.addWidget(QLabel("侧音 (Sidetone)"))
        st_hdr.addStretch(1)
        self.lbl_sidetone_val = QLabel("2 / 10")
        self.lbl_sidetone_val.setStyleSheet("color: #c4b5fd; font-weight: 700; font-size: 12px;")
        st_hdr.addWidget(self.lbl_sidetone_val)
        l_mic.addLayout(st_hdr)

        self.slider_sidetone = QSlider(Qt.Horizontal)
        self.slider_sidetone.setRange(0, 10)
        self.slider_sidetone.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_sidetone.valueChanged.connect(self._on_sidetone_changed)
        l_mic.addWidget(self.slider_sidetone)

        test_row = QHBoxLayout()
        test_row.setSpacing(10)
        self.btn_mic_test = QPushButton("🎙️ 麦克风测试")
        self.btn_mic_test.setCursor(Qt.PointingHandCursor)
        self.btn_mic_test.setStyleSheet(
            "QPushButton { background: #6d28d9; color: #ffffff; border: 1px solid #a78bfa; "
            "border-radius: 7px; padding: 5px 10px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: #7c3aed; }"
        )
        self.btn_mic_test.clicked.connect(self._on_toggle_mic_test)
        self.mic_meter = _MicPeakMeterBar()
        test_row.addWidget(self.btn_mic_test)
        test_row.addWidget(self.mic_meter, 1)
        l_mic.addLayout(test_row)

        right_col.addWidget(c_mic)
        right_col.addStretch(1)
        cols.addLayout(right_col, 9)

        root.addLayout(cols, 1)

    # ------------------------------------------------------------- UI sync
    def _refresh_profile_combo(self):
        self.combo_profile.blockSignals(True)
        self.combo_profile.clear()
        act_name = self._cfg["active_profile"]
        act_idx = 0
        for i, p in enumerate(self._cfg["profiles"]):
            self.combo_profile.addItem(p["name"], p["name"])
            if p["name"] == act_name:
                act_idx = i
        self.combo_profile.setCurrentIndex(act_idx)
        self.combo_profile.blockSignals(False)
        self.btn_del_prof.setEnabled(len(self._cfg["profiles"]) > 1)

    def _load_profile_into_ui(self):
        self._syncing = True
        try:
            self._refresh_profile_combo()
            prof = self._active_profile()
            gains = list(prof.get("eq_gains", [0] * 10))
            preset = str(prof.get("eq_preset", "CUSTOM")).upper()
            axis = str(prof.get("eq_axis", "STANDARD")).upper()
            drc = str(prof.get("drc", "OFF")).upper()
            surround = bool(prof.get("surround", False))

            self.eq_graph.set_gains(gains)
            for k, btn in self._preset_btns.items():
                btn.setChecked(k == preset)
            self.btn_axis_std.setChecked(axis != "IMMERSIVE")
            self.btn_axis_imm.setChecked(axis == "IMMERSIVE")
            for k, rb in self._drc_radios.items():
                rb.setChecked(k == drc)
            self.sw_spatial.setChecked(surround)

            # Hardware controls from cached/live state
            anc_mode = self._state.anc_mode if self._state.connected else self._cfg["last_anc_mode"]
            amb_lvl = self._state.ambient_level if self._state.connected else self._cfg["last_ambient_level"]
            vf = self._state.voice_focus if self._state.connected else self._cfg["last_voice_focus"]
            hp_vol = self._state.hp_volume if self._state.connected else self._cfg["last_hp_volume"]
            bal = self._state.game_chat_balance if self._state.connected else self._cfg["last_balance"]
            st_val = self._state.sidetone if self._state.connected else self._cfg["last_sidetone"]
            mic_vol = self._state.mic_volume if self._state.connected else 100
            mic_agc = self._state.mic_agc if self._state.connected else self._cfg["last_mic_agc"]

            if anc_mode in self._anc_radios:
                self._anc_radios[anc_mode].setChecked(True)
            is_amb = (anc_mode == ANC_AMBIENT)
            self.slider_ambient.setEnabled(is_amb)
            self.sw_voice_focus.setEnabled(is_amb)
            self.slider_ambient.setValue(amb_lvl)
            self.lbl_amb_val.setText(f"{amb_lvl} / 20")
            self.sw_voice_focus.setChecked(vf)

            self.slider_hp_vol.setValue(hp_vol)
            self.lbl_hp_vol_val.setText(f"{hp_vol} / 30")
            self.slider_balance.setValue(int(round(bal / 10.0)))
            self.lbl_bal_val.setText(format_balance_label(bal))
            self.slider_sidetone.setValue(st_val)
            self.lbl_sidetone_val.setText(f"{st_val} / 10")
            self.slider_mic_vol.setValue(mic_vol)
            self.lbl_mic_vol_val.setText(f"{mic_vol}%")
            self.sw_mic_agc.setChecked(mic_agc)
        finally:
            self._syncing = False

    def _persist_and_apply_profile(self, apply_apo: bool = True):
        self._mgr.apo_store.save_sound_profiles(self._cfg["profiles"])
        self.configChanged.emit(dict(self._cfg))
        if apply_apo:
            self._bridge.request_apply_profile(self._active_profile())

    # ------------------------------------------------------------- handlers
    def _on_profile_selected(self, idx: int):
        if self._syncing or idx < 0:
            return
        name = str(self.combo_profile.itemData(idx) or "")
        if not name:
            return
        self._cfg["active_profile"] = name
        self._load_profile_into_ui()
        self._persist_and_apply_profile(apply_apo=True)

    def _on_new_profile(self):
        dlg = QInputDialog(self)
        dlg.setStyleSheet(DIALOG_QSS)
        dlg.setWindowTitle("新建声音配置文件")
        dlg.setLabelText("请输入新的配置文件名称（例如：CS2 / 影音）：")
        if dlg.exec() != QInputDialog.Accepted:
            return
        name = dlg.textValue().strip()
        if not name:
            return
        cur = self._active_profile()
        existing = next((p for p in self._cfg["profiles"] if p["name"] == name), None)
        if existing is not None:
            existing.update({
                "eq_preset": cur["eq_preset"],
                "eq_axis": cur["eq_axis"],
                "eq_gains": list(cur["eq_gains"]),
                "surround": cur["surround"],
                "drc": cur["drc"],
            })
        else:
            self._cfg["profiles"].append({
                "id": str(uuid.uuid4()),
                "name": name,
                "eq_preset": cur["eq_preset"],
                "eq_axis": cur["eq_axis"],
                "eq_gains": list(cur["eq_gains"]),
                "surround": cur["surround"],
                "drc": cur["drc"],
            })
        self._cfg["active_profile"] = name
        self._load_profile_into_ui()
        self._persist_and_apply_profile(apply_apo=True)

    def _on_delete_profile(self):
        if len(self._cfg["profiles"]) <= 1:
            return
        cur_name = self._cfg["active_profile"]
        self._cfg["profiles"] = [p for p in self._cfg["profiles"] if p["name"] != cur_name]
        self._cfg["active_profile"] = self._cfg["profiles"][0]["name"]
        self._load_profile_into_ui()
        self._persist_and_apply_profile(apply_apo=True)

    def _on_eq_preset_clicked(self, key: str):
        if self._syncing:
            return
        prof = self._active_profile()
        prof["eq_preset"] = key
        if key != "CUSTOM" and key in INZONE_EQ_PRESETS:
            prof["eq_gains"] = list(INZONE_EQ_PRESETS[key][2])
        self._load_profile_into_ui()
        self._persist_and_apply_profile(apply_apo=True)

    def _on_axis_clicked(self, axis: str):
        if self._syncing:
            return
        prof = self._active_profile()
        prof["eq_axis"] = axis
        self._load_profile_into_ui()
        self._persist_and_apply_profile(apply_apo=True)

    def _on_eq_graph_changed(self, gains: list, committed: bool):
        if self._syncing:
            return
        prof = self._active_profile()
        prof["eq_gains"] = list(gains)
        prof["eq_preset"] = "CUSTOM"
        for k, btn in self._preset_btns.items():
            btn.setChecked(k == "CUSTOM")
        if committed:
            self._persist_and_apply_profile(apply_apo=True)

    def _on_drc_changed(self, drc_key: str):
        if self._syncing:
            return
        self._active_profile()["drc"] = drc_key
        self._persist_and_apply_profile(apply_apo=True)

    def _on_spatial_toggled(self, on: bool):
        if self._syncing:
            return
        self._active_profile()["surround"] = bool(on)
        self._persist_and_apply_profile(apply_apo=True)

    def _on_hp_vol_changed(self, val: int):
        self.lbl_hp_vol_val.setText(f"{val} / 30")
        if self._syncing:
            return
        self._cfg["last_hp_volume"] = int(val)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_hp_volume(val)

    def _on_balance_changed(self, step_val: int):
        bal = max(0, min(100, int(step_val) * 10))
        self.lbl_bal_val.setText(format_balance_label(bal))
        if self._syncing:
            return
        self._cfg["last_balance"] = bal
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_balance(bal)

    def _on_anc_mode_clicked(self, mode_id: int):
        if self._syncing:
            return
        is_amb = (mode_id == ANC_AMBIENT)
        self.slider_ambient.setEnabled(is_amb)
        self.sw_voice_focus.setEnabled(is_amb)
        lvl = self.slider_ambient.value()
        vf = self.sw_voice_focus.isChecked()
        self._cfg["last_anc_mode"] = mode_id
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_anc(mode_id, lvl, vf)

    def _on_ambient_level_changed(self, val: int):
        self.lbl_amb_val.setText(f"{val} / 20")
        if self._syncing:
            return
        self._cfg["last_ambient_level"] = int(val)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_anc(ANC_AMBIENT, int(val), self.sw_voice_focus.isChecked())

    def _on_voice_focus_toggled(self, on: bool):
        if self._syncing:
            return
        self._cfg["last_voice_focus"] = bool(on)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_anc(ANC_AMBIENT, self.slider_ambient.value(), bool(on))

    def _on_mic_vol_changed(self, val: int):
        self.lbl_mic_vol_val.setText(f"{val}%")
        if self._syncing:
            return
        self._bridge.request_mic_volume(val)

    def _on_mic_agc_toggled(self, on: bool):
        if self._syncing:
            return
        self._cfg["last_mic_agc"] = bool(on)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_mic_agc(bool(on))

    def _on_sidetone_changed(self, val: int):
        self.lbl_sidetone_val.setText(f"{val} / 10")
        if self._syncing:
            return
        self._cfg["last_sidetone"] = int(val)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_sidetone(val)

    def _on_toggle_mic_test(self):
        if self._mic_testing:
            self._stop_mic_test()
        else:
            self._mic_testing = True
            self.btn_mic_test.setText("⏹ 停止测试")
            self._mic_meter_timer.start()

    def _stop_mic_test(self):
        self._mic_testing = False
        self._mic_meter_timer.stop()
        self.btn_mic_test.setText("🎙️ 麦克风测试")
        self.mic_meter.set_level(0.0, False)

    def _on_mic_meter_tick(self):
        if not self._mic_testing:
            return
        peak = self._mgr.read_mic_peak()
        self.mic_meter.set_level(peak, True)

    def _on_state_refreshed(self, st: InzoneHeadsetState):
        self._state = st
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("🔄 刷新")
        if not st.connected:
            self.bat_pill.set_battery(False, None)
            self.lbl_notice.setText(f"⚠️ {st.error or '未检测到已开机的 INZONE 耳机，开机后点击刷新即可直连。'}")
            self.lbl_notice.show()
            return

        self.lbl_notice.hide()
        self.lbl_name.setText(st.name)
        self.bat_pill.set_battery(True, st.battery_percent)
        if st.mic_muted:
            self.lbl_mic_badge.setText("🔇 麦克风已静音")
            self.lbl_mic_badge.setStyleSheet(
                "background: rgba(239,68,68,28); color: #fca5a5; border: 1px solid rgba(239,68,68,85); "
                "border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )
        else:
            self.lbl_mic_badge.setText("🎙️ 麦克风开启")
            self.lbl_mic_badge.setStyleSheet(
                "background: rgba(34,197,94,25); color: #86efac; border: 1px solid rgba(34,197,94,80); "
                "border-radius: 8px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
            )

        self._cfg["last_anc_mode"] = st.anc_mode
        self._cfg["last_ambient_level"] = st.ambient_level
        self._cfg["last_voice_focus"] = st.voice_focus
        self._cfg["last_hp_volume"] = st.hp_volume
        self._cfg["last_balance"] = st.game_chat_balance
        self._cfg["last_sidetone"] = st.sidetone
        self._cfg["last_mic_agc"] = st.mic_agc
        self._load_profile_into_ui()
        self.liveStateUpdated.emit(st)

    def _on_cmd_done(self, cmd: str, ok: bool, val, err: str):
        if ok:
            self.lbl_notice.hide()
            if cmd == "anc" and isinstance(val, tuple):
                m, lvl, vf = val
                self._state = InzoneHeadsetState(
                    **{**self._state.__dict__, "anc_mode": m, "ambient_level": lvl, "voice_focus": vf}
                )
                self.liveStateUpdated.emit(self._state)
        elif err:
            self.lbl_notice.setText(f"⚠️ {err}")
            self.lbl_notice.show()


# ---------------------------------------------------------------------------
# Taskbar Headset Battery Badge (Docks cleanly left of Mouse Battery Badge!)
# ---------------------------------------------------------------------------


class HeadsetBatteryTaskbarWidget(QWidget):
    """Native Windows 11-style taskbar headset battery badge for Sony INZONE H9 II."""

    hideRequested = Signal()
    openControlFlyoutRequested = Signal(object)
    openHeadsetSettingsRequested = Signal()
    _polled = Signal(object)

    BADGE_W = 86
    BADGE_H = 30

    def __init__(
        self,
        is_dark_taskbar_provider=None,
        own_hwnds_provider=None,
        peer_left_provider=None,
        parent=None,
    ):
        super().__init__(parent)
        self._is_dark_taskbar_provider = is_dark_taskbar_provider or (lambda: False)
        self._own_hwnds_provider = own_hwnds_provider or (lambda: set())
        self._peer_left_provider = peer_left_provider or (lambda: None)
        self._closed = False
        self._active = False
        self._polling = False
        self._hovered = False
        self._light_mode = is_windows_light_taskbar()
        self._state = InzoneHeadsetState(name="INZONE H9 II", battery_percent=None)

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFixedSize(self.BADGE_W, self.BADGE_H)
        self.setToolTip("索尼耳机电量：正在读取...")

        self._polled.connect(self._on_polled)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(30_000)
        self._poll_timer.timeout.connect(self.refresh)

        self._pos_tick = 0
        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(500)
        self._pos_timer.timeout.connect(self._sync_position_and_visibility)

    def start(self):
        self._closed = False
        self._active = True
        self._sync_position_and_visibility()
        self._poll_timer.start()
        self._pos_timer.start()
        self.refresh()

    def shutdown(self):
        self._closed = True
        self._active = False
        self._poll_timer.stop()
        self._pos_timer.stop()
        self.hide()
        self.close()

    def update_live_state(self, st: InzoneHeadsetState, light_mode: bool | None = None):
        self._state = st
        if light_mode is not None:
            self._light_mode = light_mode
        self._update_tooltip()
        self.update()

    def _update_tooltip(self):
        st = self._state
        if st.connected and st.battery_percent is not None:
            anc = format_anc_short(st.anc_mode)
            self.setToolTip(f"{st.name} (USB HID)：{st.battery_percent}% · {anc}\n左键快捷调音 · 右键菜单")
        else:
            self.setToolTip(f"{st.name}：未连接或未开机\n左键打开耳机控制 · 右键菜单")

    def refresh(self):
        if self._closed or self._polling:
            return
        self._polling = True

        def _worker():
            try:
                st = get_shared_inzone_manager().read_battery_fast()
            except Exception:
                st = InzoneHeadsetState(connected=False)
            if not self._closed:
                try:
                    self._polled.emit(st)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="AuroraHeadsetBatteryPoll", daemon=True).start()

    def _on_polled(self, st: InzoneHeadsetState):
        self._polling = False
        if self._closed:
            return
        self._state = st
        self._update_tooltip()
        self.update()

    def _collect_own_hwnds(self) -> set[int]:
        own = set(self._own_hwnds_provider() or ())
        if self.testAttribute(Qt.WA_WState_Created):
            own.add(int(self.winId()))
        return own

    def _sync_position_and_visibility(self):
        if self._closed or not self._active:
            return
        tick = self._pos_tick
        self._pos_tick += 1
        if tick % 30 == 0:
            new_light = is_windows_light_taskbar() and not bool(self._is_dark_taskbar_provider())
            if new_light != self._light_mode:
                self._light_mode = new_light
                self.update()

        tray_rect, notify_rect, tray_vis, tray_hwnd = _get_taskbar_and_notify_rects()
        own_hwnds = self._collect_own_hwnds()
        if not tray_vis or _is_foreground_fullscreen(own_hwnds):
            if self.isVisible():
                self.hide()
            return

        screen = QGuiApplication.primaryScreen()
        sg = screen.geometry() if screen else QRect(0, 0, 1920, 1080)
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)

        if tray_rect is not None:
            y = tray_rect.y() + max(0, (tray_rect.height() - self.height()) // 2)
        else:
            bar_h = max(36, sg.bottom() - avail.bottom())
            y = sg.bottom() - bar_h + max(0, (bar_h - self.height()) // 2)

        peer_left = self._peer_left_provider()
        if isinstance(peer_left, int) and peer_left > 0:
            x = peer_left - self.width() - 4
        elif notify_rect is not None:
            x = notify_rect.left() - self.width() - 6
        else:
            x = sg.right() - 416 - self.width()

        x = max(sg.left() + 120, min(sg.right() - self.width() - 8, x))
        moved = (self.x() != x or self.y() != y)
        if moved:
            self.move(x, y)

        shown_now = not self.isVisible()
        if shown_now:
            self.show()

        hwnd = int(self.winId())
        if hwnd and (moved or shown_now or (tray_hwnd and is_window_below_hwnd(hwnd, tray_hwnd))):
            _u32.SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def showEvent(self, event):
        super().showEvent(event)
        hwnd = int(self.winId())
        if hwnd:
            ex = _u32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE)
            _u32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, ex | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
            if not _is_foreground_fullscreen(self._collect_own_hwnds()):
                _u32.SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def nativeEvent(self, eventType, message):
        if eventType == b"windows_generic_MSG" or eventType == "windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == _WM_MOUSEACTIVATE:
                return True, _MA_NOACTIVATE
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event):
        self._hovered = True
        self.setCursor(Qt.PointingHandCursor)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.setCursor(Qt.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.openControlFlyoutRequested.emit(self.frameGeometry())
            self.refresh()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        st = self._state
        if st.connected and st.battery_percent is not None:
            status = f"🎧 {st.name} · {st.battery_percent}% · {format_anc_short(st.anc_mode)}"
        else:
            status = f"🎧 {st.name} · 未连接"
        a0 = menu.addAction(status)
        a0.setEnabled(False)
        menu.addSeparator()
        a_open = menu.addAction("🎚️ 打开索尼耳机控制面板 (EQ / 降噪)...")
        a_ref = menu.addAction("🔄 立即刷新耳机电量")
        menu.addSeparator()
        a_hide = menu.addAction("隐藏任务栏耳机电量")

        chosen = menu.exec(event.globalPos())
        if chosen == a_open:
            self.openHeadsetSettingsRequested.emit()
        elif chosen == a_ref:
            self.refresh()
        elif chosen == a_hide:
            self.hideRequested.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        light = self._light_mode
        fg = QColor("#18181b") if light else QColor("#f8fafc")

        if self._hovered:
            bg = QColor(0, 0, 0, 18) if light else QColor(255, 255, 255, 24)
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 6.0, 6.0)

        # 1. Crisp vector headset silhouette on left (x=7..20)
        painter.save()
        painter.setPen(QPen(fg, 1.35, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        # Headband arc
        painter.drawArc(QRectF(8.0, 8.8, 11.0, 11.0), 0, 180 * 16)
        # Left & right earcups
        painter.setBrush(fg)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(7.2, 14.0, 2.8, 6.2), 1.3, 1.3)
        painter.drawRoundedRect(QRectF(17.0, 14.0, 2.8, 6.2), 1.3, 1.3)
        painter.restore()

        # 2. Horizontal battery icon (x=23..43.5)
        bx, by, bw, bh = 23.0, 9.5, 20.5, 11.0
        pct = self._state.battery_percent if self._state.connected else None
        if pct is not None:
            pct_c = max(0, min(100, int(pct)))
            if pct_c >= 40:
                fill_col = QColor("#16a34a") if light else QColor("#22c55e")
            elif pct_c >= 20:
                fill_col = QColor("#d97706") if light else QColor("#facc15")
            else:
                fill_col = QColor("#dc2626") if light else QColor("#f87171")
            iw = max(2.0, (bw - 4.0) * (pct_c / 100.0)) if pct_c > 0 else 0.0
            if iw > 0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill_col)
                painter.drawRoundedRect(QRectF(bx + 2.0, by + 2.0, iw, bh - 4.0), 1.4, 1.4)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(fg, 1.35))
        painter.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(bx + bw + 0.6, by + 3.2, 2.0, 4.6), 0.9, 0.9)

        # 3. Percentage text
        txt = f"{pct}%" if pct is not None else "--%"
        painter.setFont(make_apple_font(12, QFont.DemiBold, 0.0))
        painter.setPen(fg)
        painter.drawText(QRectF(47.0, 0.0, self.width() - 50.0, float(self.height())), Qt.AlignLeft | Qt.AlignVCenter, txt)


# ---------------------------------------------------------------------------
# Compact Acrylic Taskbar Quick Control Flyout (Left-click headset battery!)
# ---------------------------------------------------------------------------


class HeadsetControlFlyout(QWidget):
    """Dark-glass quick ANC / Sound Profile / Volume / Balance / Sidetone popover."""

    configChanged = Signal(dict)
    liveStateUpdated = Signal(object)
    openFullSettingsRequested = Signal()

    FLYOUT_W = 356

    def __init__(
        self,
        inzone_cfg_provider: Callable[[], dict],
        theme_provider: Callable[[], tuple[QColor, QColor, QColor]],
        manager: SonyInzoneManager | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._cfg_provider = inzone_cfg_provider
        self._theme_provider = theme_provider
        self._mgr = manager or get_shared_inzone_manager()
        self._cfg = normalize_inzone_cfg(inzone_cfg_provider(), self._mgr.apo_store)
        self._state = InzoneHeadsetState()
        self._closed = False
        self._syncing = False
        self._acrylic_applied = False
        self._last_hide_ts = 0.0

        self._bridge = SonyInzoneAsyncBridge(manager=self._mgr, parent=self)
        self._bridge.stateRefreshed.connect(self._on_state_refreshed)
        self._bridge.commandDone.connect(self._on_cmd_done)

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

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.lbl_name = QLabel("INZONE H9 II")
        self.lbl_name.setFont(make_apple_font(14, QFont.Bold))
        self.lbl_name.setStyleSheet("color: #f8fafc;")
        self.bat_pill = _HeadsetBatteryPill()
        self.bat_pill.setFixedHeight(26)
        self.bat_pill.setMinimumWidth(134)
        hdr.addWidget(self.lbl_name, 1)
        hdr.addWidget(self.bat_pill, 0)
        lay.addLayout(hdr)

        # ANC mode quick pills
        lbl_anc = QLabel("降噪模式")
        lbl_anc.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        lay.addWidget(lbl_anc)

        anc_row = QHBoxLayout()
        anc_row.setSpacing(6)
        self._anc_pills: dict[int, QPushButton] = {}
        for mid, mlbl in ((ANC_NOISE_CANCEL, "🛡️ 降噪"), (ANC_AMBIENT, "👂 环境音"), (ANC_OFF, "关闭")):
            b = QPushButton(mlbl)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, m=mid: self._on_pick_anc(m))
            anc_row.addWidget(b, 1)
            self._anc_pills[mid] = b
        lay.addLayout(anc_row)

        # Sound Profiles quick pills
        lbl_pr = QLabel("声音配置文件 (EQ)")
        lbl_pr.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        lay.addWidget(lbl_pr)

        self._prof_row_wrap = QWidget()
        self._prof_row = QHBoxLayout(self._prof_row_wrap)
        self._prof_row.setContentsMargins(0, 0, 0, 0)
        self._prof_row.setSpacing(6)
        lay.addWidget(self._prof_row_wrap)

        # Quick Sliders: Volume & Game/Chat Balance
        vh = QHBoxLayout()
        lbl_v = QLabel("主音量")
        lbl_v.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        self.lbl_vol_v = QLabel("14/30")
        self.lbl_vol_v.setStyleSheet("color: #c4b5fd; font-size: 11px; font-weight: 700;")
        vh.addWidget(lbl_v)
        vh.addStretch(1)
        vh.addWidget(self.lbl_vol_v)
        lay.addLayout(vh)

        self.slider_vol = QSlider(Qt.Horizontal)
        self.slider_vol.setRange(0, 30)
        self.slider_vol.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_vol.valueChanged.connect(self._on_vol_changed)
        lay.addWidget(self.slider_vol)

        bh = QHBoxLayout()
        lbl_b = QLabel("🎮 游戏 / 聊天 💬")
        lbl_b.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        self.lbl_bal_v = QLabel("居中")
        self.lbl_bal_v.setStyleSheet("color: #c4b5fd; font-size: 11px; font-weight: 700;")
        bh.addWidget(lbl_b)
        bh.addStretch(1)
        bh.addWidget(self.lbl_bal_v)
        lay.addLayout(bh)

        self.slider_bal = QSlider(Qt.Horizontal)
        self.slider_bal.setRange(0, 10)
        self.slider_bal.setStyleSheet(INZONE_SLIDER_QSS)
        self.slider_bal.valueChanged.connect(self._on_bal_changed)
        lay.addWidget(self.slider_bal)

        self.lbl_status = QLabel("正在读取 INZONE H9 II 状态...")
        self.lbl_status.setStyleSheet("color: #64748b; font-size: 11px;")
        lay.addWidget(self.lbl_status)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_ref = QPushButton("🔄 刷新")
        btn_ref.setCursor(Qt.PointingHandCursor)
        btn_ref.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,12); color: #e2e8f0; "
            "border: 1px solid rgba(255,255,255,22); border-radius: 7px; padding: 5px 10px; font-size: 12px; }"
            "QPushButton:hover { background: rgba(255,255,255,22); }"
        )
        btn_ref.clicked.connect(lambda: self._bridge.request_refresh(force_rescan=True))

        btn_full = QPushButton("🎚️ 完整 EQ / 降噪面板 →")
        btn_full.setCursor(Qt.PointingHandCursor)
        btn_full.setStyleSheet(
            "QPushButton { background: rgba(124, 58, 237, 80); color: #ede9fe; "
            "border: 1px solid rgba(167, 139, 250, 155); border-radius: 7px; padding: 5px 12px; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(124, 58, 237, 125); color: #ffffff; }"
        )
        btn_full.clicked.connect(self._on_open_full)
        foot.addWidget(btn_ref)
        foot.addWidget(btn_full, 1)
        lay.addLayout(foot)

        self._sync_pills()

    def _sync_pills(self):
        cur_anc = self._state.anc_mode if self._state.connected else self._cfg["last_anc_mode"]
        for mid, btn in self._anc_pills.items():
            act = (mid == cur_anc)
            btn.setStyleSheet(
                "QPushButton { background: rgba(124, 58, 237, 90); color: #ffffff; "
                "border: 1.5px solid #a78bfa; border-radius: 8px; padding: 6px 4px; font-size: 12px; font-weight: 700; }"
                if act
                else "QPushButton { background: rgba(255,255,255,8); color: #cbd5e1; "
                "border: 1px solid rgba(255,255,255,18); border-radius: 8px; padding: 6px 4px; font-size: 12px; font-weight: 500; }"
                "QPushButton:hover { border-color: #a78bfa; color: #ffffff; }"
            )

        while self._prof_row.count():
            it = self._prof_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        act_prof = self._cfg["active_profile"]
        for p in self._cfg["profiles"][:4]:
            pname = p["name"]
            act = (pname == act_prof)
            b = QPushButton(pname)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: rgba(45, 212, 191, 42); color: #5eead4; "
                "border: 1.5px solid #2dd4bf; border-radius: 8px; padding: 5px 6px; font-size: 12px; font-weight: 700; }"
                if act
                else "QPushButton { background: rgba(255,255,255,8); color: #cbd5e1; "
                "border: 1px solid rgba(255,255,255,18); border-radius: 8px; padding: 5px 6px; font-size: 12px; font-weight: 500; }"
                "QPushButton:hover { border-color: rgba(45,212,191,130); color: #ffffff; }"
            )
            b.clicked.connect(lambda _=False, n=pname: self._on_pick_profile(n))
            self._prof_row.addWidget(b, 1)

        self._syncing = True
        try:
            vol = self._state.hp_volume if self._state.connected else self._cfg["last_hp_volume"]
            bal = self._state.game_chat_balance if self._state.connected else self._cfg["last_balance"]
            self.slider_vol.setValue(vol)
            self.lbl_vol_v.setText(f"{vol} / 30")
            self.slider_bal.setValue(int(round(bal / 10.0)))
            self.lbl_bal_v.setText(format_balance_label(bal))
        finally:
            self._syncing = False
        self.adjustSize()

    def toggle_at_anchor(self, anchor_rect: QRect | None = None):
        if self.isVisible():
            self.dismiss()
            return
        if time.monotonic() - self._last_hide_ts < 0.22:
            return
        self._cfg = normalize_inzone_cfg(self._cfg_provider(), self._mgr.apo_store)
        self._sync_pills()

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
            apply_acrylic_and_rounded_corners(int(self.winId()), 0xD80D1122)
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
        painter.setBrush(QColor(13, 17, 34, 234))
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QColor(139, 92, 246, 155))
        g2 = QColor(c1)
        g2.setAlpha(115)
        grad.setColorAt(1.0, g2)
        painter.setPen(QPen(grad, 1.3))
        painter.drawRoundedRect(rect, 13.0, 13.0)

    def _on_pick_anc(self, mode_id: int):
        self._cfg["last_anc_mode"] = mode_id
        self._state = InzoneHeadsetState(**{**self._state.__dict__, "anc_mode": mode_id})
        self._sync_pills()
        self.configChanged.emit(dict(self._cfg))
        self.lbl_status.setText(f"正在切换至「{format_anc_short(mode_id)}」...")
        self._bridge.request_anc(mode_id, self._cfg["last_ambient_level"], self._cfg["last_voice_focus"])

    def _on_pick_profile(self, name: str):
        self._cfg["active_profile"] = name
        prof = next((p for p in self._cfg["profiles"] if p["name"] == name), None)
        if prof is not None:
            self._sync_pills()
            self.configChanged.emit(dict(self._cfg))
            self.lbl_status.setText(f"已切换声音配置：{name}")
            self._bridge.request_apply_profile(prof)

    def _on_vol_changed(self, val: int):
        self.lbl_vol_v.setText(f"{val} / 30")
        if self._syncing:
            return
        self._cfg["last_hp_volume"] = int(val)
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_hp_volume(val)

    def _on_bal_changed(self, step_v: int):
        bal = max(0, min(100, int(step_v) * 10))
        self.lbl_bal_v.setText(format_balance_label(bal))
        if self._syncing:
            return
        self._cfg["last_balance"] = bal
        self.configChanged.emit(dict(self._cfg))
        self._bridge.request_balance(bal)

    def _on_open_full(self):
        self.dismiss()
        self.openFullSettingsRequested.emit()

    def _on_state_refreshed(self, st: InzoneHeadsetState):
        if self._closed:
            return
        self._state = st
        if st.connected:
            self.lbl_name.setText(st.name)
            self.bat_pill.set_battery(True, st.battery_percent)
            self._cfg["last_anc_mode"] = st.anc_mode
            self._cfg["last_ambient_level"] = st.ambient_level
            self._cfg["last_voice_focus"] = st.voice_focus
            self._cfg["last_hp_volume"] = st.hp_volume
            self._cfg["last_balance"] = st.game_chat_balance
            self._sync_pills()
            self.lbl_status.setText(
                f"USB HID 直连 · {format_anc_short(st.anc_mode)} · 侧音 {st.sidetone}/10"
            )
            self.liveStateUpdated.emit(st)
        else:
            self.lbl_name.setText("INZONE H9 II")
            self.bat_pill.set_battery(False, None)
            self.lbl_status.setText(st.error or "耳机未连接或未开机")

    def _on_cmd_done(self, cmd: str, ok: bool, val, err: str):
        if self._closed:
            return
        if ok:
            if cmd == "anc" and isinstance(val, tuple):
                m, lvl, vf = val
                self._state = InzoneHeadsetState(
                    **{**self._state.__dict__, "anc_mode": m, "ambient_level": lvl, "voice_focus": vf}
                )
                self.lbl_status.setText(f"✓ 已切换：{format_anc_short(m)}")
                self.liveStateUpdated.emit(self._state)
            elif cmd == "profile" and isinstance(val, dict):
                self.lbl_status.setText(f"✓ 已应用配置：{val.get('name', '')}")
        elif err:
            self.lbl_status.setText(f"⚠️ {err}")
