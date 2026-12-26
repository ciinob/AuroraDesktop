# -*- coding: utf-8 -*-
"""Aurora Volume Mixer — Native EarTrumpet Integration for AuroraDesktop.

Provides the full EarTrumpet experience natively inside AuroraDesktop:
  - Crisp Windows taskbar notification-area icon (classic EarTrumpet horn or dynamic speaker)
    that adapts automatically to Windows dark/light taskbar themes and displays live volume/mute.
  - Left-click opens an Acrylic dark-glass per-app volume mixer flyout anchored right above
    the taskbar tray icon with live real-time VU peak meters and smooth mouse-wheel control.
  - Expandable multi-device view showing every active playback device with 1-click default
    switching and EarTrumpet-style per-app output device routing ("移至输出设备").
  - Middle-click toggles master mute; right-click offers quick playback device switching and
    Windows sound settings shortcuts.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
from ctypes import byref, sizeof, wintypes
import os
from pathlib import Path
import subprocess
import time
import xml.etree.ElementTree as ET

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from animator import HighRefreshAnimation
from audio_engine import (
    AudioDeviceInfo,
    AudioServiceWorker,
    AudioSessionInfo,
    AudioSnapshot,
    FORM_DIGITAL_DISPLAY,
    FORM_HEADPHONES,
    FORM_HEADSET,
    FORM_SPEAKERS,
)
from battery_widget import is_windows_light_taskbar
from icon_extractor import _extract_hicon_to_pixmap, _shgetfileinfo_pixmap
from widgets import MENU_QSS, make_apple_font
from win32_utils import (
    ASFW_ANY,
    apply_acrylic_and_rounded_corners,
    user32,
)

VOLUME_MIXER_ICON_STYLES: dict[str, str] = {
    "horn": "🎺 经典号角 (EarTrumpet)",
    "speaker": "🔊 动态音量喇叭",
}

# ---------------------------------------------------------------------------
# Independent Native Win32 Tray Icon (Distinct uID so Win11 treats it
# separately from AuroraDesktop's main QSystemTrayIcon uID=0!)
# ---------------------------------------------------------------------------

_AUDIO_TRAY_UID = 2001
_WM_AUDIO_TRAY = 0x8101          # WM_APP + 0x101
_WM_TASKBAR_CREATED = user32.RegisterWindowMessageW("TaskbarCreated")
_WM_NULL = 0x0000
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_WM_MBUTTONUP = 0x0208
_WM_CONTEXTMENU = 0x007B
_SM_CXSMICON = 49
_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004


class _WIN32_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _WIN32_GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _NOTIFYICONIDENTIFIER(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("guidItem", _WIN32_GUID),
    ]


_shell32_tray = ctypes.WinDLL("shell32", use_last_error=False)
_shell32_tray.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
_shell32_tray.Shell_NotifyIconW.restype = wintypes.BOOL
_shell32_tray.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(_NOTIFYICONIDENTIFIER), ctypes.POINTER(wintypes.RECT)]
_shell32_tray.Shell_NotifyIconGetRect.restype = ctypes.c_long

_user32_tray = ctypes.WinDLL("user32", use_last_error=False)
_user32_tray.DestroyIcon.argtypes = [wintypes.HICON]
_user32_tray.DestroyIcon.restype = wintypes.BOOL
_user32_tray.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32_tray.SetForegroundWindow.restype = wintypes.BOOL
_user32_tray.BringWindowToTop.argtypes = [wintypes.HWND]
_user32_tray.BringWindowToTop.restype = wintypes.BOOL
_user32_tray.GetForegroundWindow.argtypes = []
_user32_tray.GetForegroundWindow.restype = wintypes.HWND
_user32_tray.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32_tray.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32_tray.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32_tray.AttachThreadInput.restype = wintypes.BOOL
_user32_tray.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32_tray.GetAsyncKeyState.restype = ctypes.c_short

_kernel32_tray = ctypes.WinDLL("kernel32", use_last_error=False)
_kernel32_tray.GetCurrentThreadId.argtypes = []
_kernel32_tray.GetCurrentThreadId.restype = wintypes.DWORD

_VK_MOUSE_BUTTONS = (0x01, 0x02, 0x04)  # VK_LBUTTON, VK_RBUTTON, VK_MBUTTON


def _force_foreground_window(hwnd: int):
    """Reliably activate a tray flyout window even when Explorer currently owns foreground."""
    if not hwnd:
        return
    try:
        user32.AllowSetForegroundWindow(ASFW_ANY)
        fg = _user32_tray.GetForegroundWindow()
        if fg and int(fg) == int(hwnd):
            return
        cur_tid = _kernel32_tray.GetCurrentThreadId()
        fg_tid = _user32_tray.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(_user32_tray.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            _user32_tray.BringWindowToTop(hwnd)
            _user32_tray.SetForegroundWindow(hwnd)
        finally:
            if attached:
                _user32_tray.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass


def _read_mouse_button_mask() -> int:
    mask = 0
    for idx, vk in enumerate(_VK_MOUSE_BUTTONS):
        if _user32_tray.GetAsyncKeyState(vk) & 0x8000:
            mask |= (1 << idx)
    return mask


class _NativeWin32TrayIcon(QWidget):
    """Independent Win32 Shell_NotifyIconW host with distinct uID=2001.

    Qt's QSystemTrayIcon hardcodes uID=0 without NIF_GUID, causing Windows 11's
    NotifyIconSettings to merge multiple tray icons from the same executable into
    one shared taskbar visibility switch. Using a distinct uID guarantees Windows 11
    gives the EarTrumpet horn icon its own independent taskbar pin/overflow state.
    """

    activated = Signal(object)

    def __init__(self, uid: int = _AUDIO_TRAY_UID, parent=None):
        super().__init__(parent)
        self._uid = int(uid)
        self._visible = False
        self._registered = False
        self._hicon: int = 0
        self._tooltip = "Aurora 音量合成器"
        self._context_menu: QMenu | None = None
        self._suppress_next_lbuttonup = False
        self._headless = (QGuiApplication.platformName().lower() == "offscreen")

        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        self.resize(1, 1)

    def isVisible(self) -> bool:
        return self._visible

    def setContextMenu(self, menu: QMenu | None):
        self._context_menu = menu

    def _build_nid(self, flags: int) -> _NOTIFYICONDATAW:
        nid = _NOTIFYICONDATAW()
        nid.cbSize = sizeof(_NOTIFYICONDATAW)
        nid.hWnd = int(self.winId())
        nid.uID = self._uid
        nid.uFlags = flags
        nid.uCallbackMessage = _WM_AUDIO_TRAY
        if self._hicon:
            nid.hIcon = self._hicon
        nid.szTip = (self._tooltip or "")[:127]
        return nid

    def _icon_to_hicon(self, icon: QIcon) -> int:
        if icon is None or icon.isNull():
            return 0
        sm_px = max(16, min(64, int(user32.GetSystemMetrics(_SM_CXSMICON) or 24)))
        pm = icon.pixmap(sm_px, sm_px)
        if pm.isNull():
            return 0
        img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
        return int(img.toHICON() or 0)

    def setIcon(self, icon: QIcon):
        if self._headless:
            return
        new_hicon = self._icon_to_hicon(icon)
        if not new_hicon:
            return
        old_hicon = self._hicon
        self._hicon = new_hicon
        if self._registered:
            nid = self._build_nid(_NIF_ICON)
            _shell32_tray.Shell_NotifyIconW(_NIM_MODIFY, byref(nid))
        if old_hicon:
            _user32_tray.DestroyIcon(old_hicon)

    def setToolTip(self, text: str):
        self._tooltip = (text or "")[:127]
        if not self._headless and self._registered:
            nid = self._build_nid(_NIF_TIP)
            _shell32_tray.Shell_NotifyIconW(_NIM_MODIFY, byref(nid))

    def show(self):
        self._visible = True
        if self._headless:
            return
        flags = _NIF_MESSAGE | _NIF_TIP | (_NIF_ICON if self._hicon else 0)
        nid = self._build_nid(flags)
        if self._registered:
            ok = bool(_shell32_tray.Shell_NotifyIconW(_NIM_MODIFY, byref(nid)))
            if not ok:
                self._registered = bool(_shell32_tray.Shell_NotifyIconW(_NIM_ADD, byref(nid)))
        else:
            self._registered = bool(_shell32_tray.Shell_NotifyIconW(_NIM_ADD, byref(nid)))

    def hide(self):
        self._visible = False
        if not self._headless and self._registered:
            nid = self._build_nid(0)
            _shell32_tray.Shell_NotifyIconW(_NIM_DELETE, byref(nid))
            self._registered = False

    def geometry(self) -> QRect:
        if self._headless or not self._registered:
            return QRect()
        nii = _NOTIFYICONIDENTIFIER()
        nii.cbSize = sizeof(_NOTIFYICONIDENTIFIER)
        nii.hWnd = int(self.winId())
        nii.uID = self._uid
        rc = wintypes.RECT()
        hr = _shell32_tray.Shell_NotifyIconGetRect(byref(nii), byref(rc))
        if hr < 0 or rc.right <= rc.left or rc.bottom <= rc.top:
            return QRect()
        # Convert Win32 physical pixels to Qt logical screen coordinates
        cx_phys = (rc.left + rc.right) // 2
        cy_phys = (rc.top + rc.bottom) // 2
        dpr = 1.0
        for scr in QGuiApplication.screens():
            sdpr = max(1.0, float(scr.devicePixelRatio()))
            sg = scr.geometry()
            pl = int(round(sg.x() * sdpr))
            pt = int(round(sg.y() * sdpr))
            pr = int(round((sg.x() + sg.width()) * sdpr))
            pb = int(round((sg.y() + sg.height()) * sdpr))
            if pl <= cx_phys <= pr and pt <= cy_phys <= pb:
                dpr = sdpr
                break
        else:
            primary = QGuiApplication.primaryScreen()
            if primary is not None:
                dpr = max(1.0, float(primary.devicePixelRatio()))
        return QRect(
            int(round(rc.left / dpr)),
            int(round(rc.top / dpr)),
            max(1, int(round((rc.right - rc.left) / dpr))),
            max(1, int(round((rc.bottom - rc.top) / dpr))),
        )

    def _popup_context_menu(self):
        if self._context_menu is None:
            return
        hwnd = int(self.winId())
        user32.AllowSetForegroundWindow(ASFW_ANY)
        _user32_tray.SetForegroundWindow(hwnd)
        self._context_menu.popup(QCursor.pos())
        # KB135788: post WM_NULL so clicking outside reliably dismisses the tray menu
        user32.PostMessageW(hwnd, _WM_NULL, 0, 0)

    def nativeEvent(self, eventType, message):
        if eventType == b"windows_generic_MSG" or eventType == "windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == _WM_AUDIO_TRAY:
                ev = int(msg.lParam) & 0xFFFF
                if ev == _WM_LBUTTONDBLCLK:
                    self._suppress_next_lbuttonup = True
                    self.activated.emit(QSystemTrayIcon.DoubleClick)
                    return True, 0
                if ev == _WM_LBUTTONUP:
                    if self._suppress_next_lbuttonup:
                        self._suppress_next_lbuttonup = False
                    else:
                        self.activated.emit(QSystemTrayIcon.Trigger)
                    return True, 0
                if ev == _WM_MBUTTONUP:
                    self.activated.emit(QSystemTrayIcon.MiddleClick)
                    return True, 0
                if ev in (_WM_RBUTTONUP, _WM_CONTEXTMENU):
                    self._popup_context_menu()
                    return True, 0
            elif _WM_TASKBAR_CREATED and msg.message == _WM_TASKBAR_CREATED:
                if self._visible:
                    self._registered = False
                    self.show()
                return True, 0
        return super().nativeEvent(eventType, message)

    def cleanup(self):
        self.hide()
        if self._hicon:
            _user32_tray.DestroyIcon(self._hicon)
            self._hicon = 0
        self.close()


# ---------------------------------------------------------------------------
# Crisp Multi-DPI Vector Tray Icon Renderer (EarTrumpet Horn + Dynamic Speaker)
# ---------------------------------------------------------------------------

def _paint_eartrumpet_horn(painter: QPainter, size: float, color: QColor, muted: bool):
    """Render the iconic EarTrumpet horn silhouette cleanly on a normalized 24x24 grid."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    scale = size / 24.0
    painter.scale(scale, scale)

    fg = QColor(color)
    if muted:
        fg.setAlpha(int(fg.alpha() * 0.56))

    # 1. Sweeping curved horn body (sharp mouthpiece left -> sweeping bottom curve -> flared bell right)
    body = QPainterPath()
    body.moveTo(2.1, 13.0)
    # Outer (lower) dramatic curve sweeping to bottom lip of bell
    body.cubicTo(7.4, 20.6, 16.4, 20.2, 21.6, 10.2)
    # Crisp flared bell mouth opening diagonally up-left
    body.lineTo(17.1, 7.2)
    # Inner (upper) concave curve returning to sharp left mouthpiece tip
    body.cubicTo(14.3, 14.3, 8.6, 16.6, 2.7, 12.2)
    body.closeSubpath()

    painter.setPen(Qt.NoPen)
    painter.setBrush(fg)
    painter.drawPath(body)

    # 2. Classic hollow circular loop nestled inside the horn curve
    ring_pen = QPen(fg, 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(ring_pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(QPointF(11.3, 11.4), 3.35, 3.35)

    # 3. Clean mute indicator badge (bottom-right crisp X) when master audio is muted
    if muted:
        # Subtle dark/light halo behind X for contrast on any taskbar wallpaper
        halo = QColor(15, 23, 42, 215) if color.lightness() > 127 else QColor(248, 250, 252, 215)
        painter.setPen(QPen(halo, 3.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(15.6, 15.6), QPointF(21.6, 21.6))
        painter.drawLine(QPointF(21.6, 15.6), QPointF(15.6, 21.6))

        slash_col = QColor("#f87171") if color.lightness() > 127 else QColor("#dc2626")
        painter.setPen(QPen(slash_col, 1.9, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(15.6, 15.6), QPointF(21.6, 21.6))
        painter.drawLine(QPointF(21.6, 15.6), QPointF(15.6, 21.6))

    painter.restore()


def _paint_speaker_glyph(painter: QPainter, size: float, color: QColor, volume: float, muted: bool):
    """Render a crisp Windows 11 Fluent speaker icon with 0/1/2/3 dynamic waves or mute X."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    scale = size / 24.0
    painter.scale(scale, scale)

    fg = QColor(color)
    if muted:
        fg.setAlpha(int(fg.alpha() * 0.72))

    # Speaker cone silhouette
    cone = QPainterPath()
    cone.moveTo(3.0, 9.2)
    cone.lineTo(6.6, 9.2)
    cone.lineTo(11.4, 5.2)
    cone.lineTo(12.2, 5.8)
    cone.lineTo(12.2, 18.2)
    cone.lineTo(11.4, 18.8)
    cone.lineTo(6.6, 14.8)
    cone.lineTo(3.0, 14.8)
    cone.closeSubpath()

    painter.setPen(Qt.NoPen)
    painter.setBrush(fg)
    painter.drawPath(cone)

    if muted:
        x_col = QColor("#f87171") if color.lightness() > 127 else QColor("#dc2626")
        painter.setPen(QPen(x_col, 1.9, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(15.2, 9.0), QPointF(20.8, 15.0))
        painter.drawLine(QPointF(20.8, 9.0), QPointF(15.2, 15.0))
    else:
        pct = int(round(max(0.0, min(1.0, volume)) * 100))
        painter.setBrush(Qt.NoBrush)
        pen = QPen(fg, 1.65, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        if pct >= 1:
            painter.drawArc(QRectF(12.0, 8.6, 4.4, 6.8), -52 * 16, 104 * 16)
        if pct >= 34:
            painter.drawArc(QRectF(12.8, 6.2, 6.8, 11.6), -52 * 16, 104 * 16)
        if pct >= 67:
            painter.drawArc(QRectF(13.6, 3.8, 9.2, 16.4), -52 * 16, 104 * 16)

    painter.restore()


def _paint_device_form_glyph(painter: QPainter, rect: QRectF, form_factor: int, color: QColor):
    """Paint crisp vector glyph matching Windows audio endpoint form factor."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    side = min(rect.width(), rect.height())
    painter.translate(rect.center().x() - side / 2.0, rect.center().y() - side / 2.0)
    painter.scale(side / 24.0, side / 24.0)

    pen = QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    if form_factor in (FORM_HEADPHONES, FORM_HEADSET):
        # Headband arc
        painter.drawArc(QRectF(4.2, 4.0, 15.6, 15.2), 0, 180 * 16)
        # Left & right earcups
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(3.4, 11.4, 3.4, 6.4), 1.6, 1.6)
        painter.drawRoundedRect(QRectF(17.2, 11.4, 3.4, 6.4), 1.6, 1.6)
        if form_factor == FORM_HEADSET:
            # Mic boom curving from right cup
            painter.setBrush(Qt.NoBrush)
            boom = QPainterPath()
            boom.moveTo(18.5, 17.5)
            boom.quadTo(17.6, 20.6, 12.8, 20.4)
            painter.drawPath(boom)
    elif form_factor == FORM_DIGITAL_DISPLAY:
        # Monitor frame + stand
        painter.drawRoundedRect(QRectF(3.0, 4.5, 18.0, 12.0), 2.0, 2.0)
        painter.drawLine(QPointF(12.0, 16.5), QPointF(12.0, 19.6))
        painter.drawLine(QPointF(8.2, 19.8), QPointF(15.8, 19.8))
    else:
        _paint_speaker_glyph(painter, 24.0, color, 0.75, False)

    painter.restore()


_TRAY_ICON_CACHE: OrderedDict[tuple, QIcon] = OrderedDict()


def render_tray_icon(
    style: str = "horn",
    volume: float = 0.5,
    muted: bool = False,
    light_taskbar: bool = False,
) -> QIcon:
    """Create a multi-resolution crisp QIcon for the Windows taskbar notification area."""
    norm_style = style if style in VOLUME_MIXER_ICON_STYLES else "horn"
    if norm_style == "horn":
        vol_bucket = 0
    else:
        pct = int(round(max(0.0, min(1.0, volume)) * 100))
        vol_bucket = 0 if pct == 0 else (1 if pct < 34 else (2 if pct < 67 else 3))

    key = (norm_style, vol_bucket, bool(muted), bool(light_taskbar))
    cached = _TRAY_ICON_CACHE.get(key)
    if cached is not None:
        _TRAY_ICON_CACHE.move_to_end(key)
        return cached

    fg = QColor(24, 24, 27, 246) if light_taskbar else QColor(255, 255, 255, 248)
    icon = QIcon()
    for px in (16, 20, 24, 32, 48, 64):
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        if norm_style == "horn":
            _paint_eartrumpet_horn(p, float(px), fg, muted)
        else:
            _paint_speaker_glyph(p, float(px), fg, volume, muted)
        p.end()
        icon.addPixmap(pm)

    _TRAY_ICON_CACHE[key] = icon
    if len(_TRAY_ICON_CACHE) > 40:
        _TRAY_ICON_CACHE.popitem(last=False)
    return icon


# ---------------------------------------------------------------------------
# App & System Session Icon Cache (Bounded LRU, Zero GDI Leaks)
# ---------------------------------------------------------------------------

class AudioIconCache:
    """Extracts and caches high-DPI app icons for audio sessions with bounded memory."""

    MAX_CACHE = 96

    def __init__(self):
        self._cache: OrderedDict[str, QPixmap] = OrderedDict()

    def clear(self):
        self._cache.clear()

    def _put(self, key: str, pm: QPixmap) -> QPixmap:
        self._cache[key] = pm
        self._cache.move_to_end(key)
        while len(self._cache) > self.MAX_CACHE:
            self._cache.popitem(last=False)
        return pm

    @staticmethod
    def _extract_from_path(path: str, index: int = 0, size: int = 64) -> QPixmap:
        if not path or not os.path.exists(path):
            return QPixmap()
        try:
            pm = _extract_hicon_to_pixmap(path, index, size)
            if not pm.isNull():
                return pm
        except Exception:
            pass
        if index == 0:
            try:
                return _shgetfileinfo_pixmap(path)
            except Exception:
                pass
        return QPixmap()

    @staticmethod
    def _parse_indirect_icon_spec(spec: str) -> tuple[str, int]:
        s = (spec or "").strip()
        if s.startswith("@"):
            s = s[1:]
        s = os.path.expandvars(s).strip().strip('"')
        if not s:
            return "", 0
        if "," in s:
            left, right = s.rsplit(",", 1)
            try:
                return left.strip().strip('"'), int(right.strip())
            except ValueError:
                return s, 0
        return s, 0

    @staticmethod
    def _try_uwp_logo(exe_path: str) -> QPixmap:
        if not exe_path or "windowsapps" not in exe_path.lower():
            return QPixmap()
        try:
            cur = Path(exe_path).resolve().parent
            for _ in range(3):
                manifest = cur / "AppxManifest.xml"
                if manifest.exists():
                    root = ET.parse(str(manifest)).getroot()
                    for elem in root.iter():
                        if elem.tag.endswith("VisualElements"):
                            for attr in ("Square44x44Logo", "Square150x150Logo", "Logo"):
                                rel = elem.attrib.get(attr)
                                if not rel:
                                    continue
                                candidate = cur / rel
                                if candidate.exists():
                                    pm = QPixmap(str(candidate))
                                    if not pm.isNull():
                                        return pm
                                # Look for scaled variants e.g. Logo.scale-200.png
                                stem = candidate.stem
                                suffix = candidate.suffix or ".png"
                                if candidate.parent.exists():
                                    matches = sorted(candidate.parent.glob(f"{stem}*{suffix}"), reverse=True)
                                    for m in matches:
                                        pm = QPixmap(str(m))
                                        if not pm.isNull():
                                            return pm
                    break
                cur = cur.parent
        except Exception:
            pass
        return QPixmap()

    @staticmethod
    def _render_system_sounds_badge(size: int = 64) -> QPixmap:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, QColor("#38bdf8"))
        grad.setColorAt(1.0, QColor("#2dd4bf"))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(4, 4, size - 8, size - 8), size * 0.24, size * 0.24)
        p.save()
        p.translate(size * 0.18, size * 0.18)
        _paint_speaker_glyph(p, size * 0.64, QColor("#04131a"), 0.8, False)
        p.restore()
        p.end()
        return pm

    @staticmethod
    def _render_monogram_badge(name: str, size: int = 64) -> QPixmap:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        h = abs(hash((name or "A").lower())) % 360
        c1 = QColor.fromHsv(h, 150, 210)
        c2 = QColor.fromHsv((h + 36) % 360, 165, 160)
        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(4, 4, size - 8, size - 8), size * 0.24, size * 0.24)
        letter = (name.strip()[:1] or "♪").upper()
        p.setFont(make_apple_font(int(size * 0.42), QFont.Bold))
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, letter)
        p.end()
        return pm

    def get_session_pixmap(self, session: AudioSessionInfo) -> QPixmap:
        if session.is_system_sounds:
            key = "__sys_sounds__"
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            # Use clean vector badge matching Aurora aesthetics (crisper than legacy Win7 bell icon)
            return self._put(key, self._render_system_sounds_badge(64))

        key = (session.exe_path or session.icon_path or session.display_name).lower()
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        pm = QPixmap()
        if session.exe_path:
            pm = self._extract_from_path(session.exe_path, 0, 64)
            if pm.isNull():
                pm = self._try_uwp_logo(session.exe_path)
        if pm.isNull() and session.icon_path:
            p_path, idx = self._parse_indirect_icon_spec(session.icon_path)
            if p_path:
                if p_path.lower().endswith((".png", ".ico", ".bmp", ".jpg", ".jpeg")) and os.path.exists(p_path):
                    pm = QPixmap(p_path)
                else:
                    pm = self._extract_from_path(p_path, idx, 64)
        if pm.isNull():
            pm = self._render_monogram_badge(session.display_name, 64)
        return self._put(key, pm)


# ---------------------------------------------------------------------------
# Interactive EarTrumpet Slider with Live Real-Time Audio Peak Meter
# ---------------------------------------------------------------------------

class _PeakVolumeSlider(QWidget):
    """Smooth dark-glass volume slider featuring a live EarTrumpet peak VU bar."""

    volumeChanged = Signal(float)        # 0.0 .. 1.0
    dragStateChanged = Signal(bool)      # True on drag start, False on release

    def __init__(self, theme_provider, parent=None):
        super().__init__(parent)
        self._theme_provider = theme_provider
        self._value = 0.5
        self._peak = 0.0
        self._muted = False
        self._hovered = False
        self._dragging = False
        self._last_user_ts = 0.0
        self.setFixedHeight(24)
        self.setMinimumWidth(110)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    @property
    def is_user_interacting(self) -> bool:
        return self._dragging or (time.monotonic() - self._last_user_ts) < 0.42

    def value(self) -> float:
        return self._value

    def set_state(self, volume: float, muted: bool, force: bool = False):
        if not force and self.is_user_interacting:
            if self._muted != bool(muted):
                self._muted = bool(muted)
                self.update()
            return
        nv = max(0.0, min(1.0, float(volume)))
        nm = bool(muted)
        if abs(nv - self._value) > 0.002 or nm != self._muted:
            self._value = nv
            self._muted = nm
            self.update()

    def set_peak(self, raw_peak: float):
        clamped = max(0.0, min(1.0, float(raw_peak)))
        # Smooth visual decay so the VU bar feels silky like native EarTrumpet
        smoothed = clamped if clamped >= self._peak else (self._peak * 0.72 + clamped * 0.28)
        if smoothed < 0.008:
            smoothed = 0.0
        if abs(smoothed - self._peak) > 0.005:
            self._peak = smoothed
            self.update()

    def step_by(self, delta: float):
        nv = max(0.0, min(1.0, round((self._value + delta) * 100.0) / 100.0))
        self._last_user_ts = time.monotonic()
        self._value = nv
        if nv > 0.0:
            self._muted = False
        self.update()
        self.volumeChanged.emit(nv)

    def _ratio_for_x(self, x: float) -> float:
        pad = 8.0
        span = max(1.0, float(self.width()) - pad * 2.0)
        return max(0.0, min(1.0, (x - pad) / span))

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._last_user_ts = time.monotonic()
            self.dragStateChanged.emit(True)
            nv = self._ratio_for_x(event.position().x())
            self._value = nv
            if nv > 0.0:
                self._muted = False
            self.update()
            self.volumeChanged.emit(nv)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._last_user_ts = time.monotonic()
            nv = self._ratio_for_x(event.position().x())
            if abs(nv - self._value) > 0.002:
                self._value = nv
                if nv > 0.0:
                    self._muted = False
                self.update()
                self.volumeChanged.emit(nv)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._last_user_ts = time.monotonic()
            self.dragStateChanged.emit(False)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if dy != 0:
            self.step_by(0.02 if dy > 0 else -0.02)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        c1, _cmid, c2 = self._theme_provider()
        pad = 8.0
        track_h = 4.6 if (self._hovered or self._dragging) else 4.0
        cy = self.height() / 2.0
        track_x = pad
        track_w = max(8.0, float(self.width()) - pad * 2.0)
        track_rect = QRectF(track_x, cy - track_h / 2.0, track_w, track_h)
        radius = track_h / 2.0

        # 1. Track background
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 34))
        p.drawRoundedRect(track_rect, radius, radius)

        # 2. Active filled track (dimmed slate when muted)
        fill_w = track_w * self._value
        if fill_w > 0.5:
            fill_rect = QRectF(track_x, cy - track_h / 2.0, fill_w, track_h)
            if self._muted:
                p.setBrush(QColor(148, 163, 184, 115))
            else:
                grad = QLinearGradient(track_x, 0, track_x + track_w, 0)
                grad.setColorAt(0.0, QColor(c1))
                grad.setColorAt(1.0, QColor(c2))
                p.setBrush(grad)
            p.drawRoundedRect(fill_rect, radius, radius)

        # 3. EarTrumpet live peak VU glow inside active volume span
        if not self._muted and self._peak > 0.01 and fill_w > 1.5:
            peak_w = min(fill_w, fill_w * min(1.0, self._peak * 1.15))
            if peak_w > 1.2:
                peak_rect = QRectF(track_x, cy - track_h / 2.0, peak_w, track_h)
                p.setBrush(QColor(255, 255, 255, 165))
                p.drawRoundedRect(peak_rect, radius, radius)

        # 4. Crisp circular thumb
        thumb_x = track_x + fill_w
        thumb_r = 7.2 if self._dragging else (6.5 if self._hovered else 5.5)
        p.setPen(QPen(QColor(8, 13, 24, 170), 1.4))
        p.setBrush(QColor(248, 250, 252, 248) if not self._muted else QColor(148, 163, 184, 215))
        p.drawEllipse(QPointF(thumb_x, cy), thumb_r, thumb_r)

        if not self._muted:
            inner_r = 3.0 if self._dragging else (2.6 if self._hovered else 2.2)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c1))
            p.drawEllipse(QPointF(thumb_x, cy), inner_r, inner_r)

        p.end()


# ---------------------------------------------------------------------------
# Clickable Mute Icon Buttons (Master Speaker & Per-App Icon)
# ---------------------------------------------------------------------------

class _SpeakerMuteButton(QWidget):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._volume = 0.5
        self._muted = False
        self._hovered = False
        self.setFixedSize(32, 32)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击静音 / 取消静音")

    def set_state(self, volume: float, muted: bool):
        if abs(volume - self._volume) > 0.01 or muted != self._muted:
            self._volume = volume
            self._muted = muted
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 8.0, 8.0)
        p.translate(5.0, 5.0)
        _paint_speaker_glyph(p, 22.0, QColor(241, 245, 249, 242), self._volume, self._muted)
        p.end()


class _AppMuteIconButton(QWidget):
    clicked = Signal()

    def __init__(self, pixmap: QPixmap, parent=None):
        super().__init__(parent)
        self._pixmap = pixmap
        self._muted = False
        self._hovered = False
        self.setFixedSize(34, 34)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击静音 / 取消静音此应用")

    def set_pixmap(self, pm: QPixmap):
        self._pixmap = pm
        self.update()

    def set_muted(self, muted: bool):
        if self._muted != bool(muted):
            self._muted = bool(muted)
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)

        if self._hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 9.0, 9.0)

        if not self._pixmap.isNull():
            p.save()
            if self._muted:
                p.setOpacity(0.42)
            target = QRect(5, 5, 24, 24)
            p.drawPixmap(target, self._pixmap)
            p.restore()

        if self._muted:
            # Crisp red muted badge in bottom-right corner
            badge_r = QRectF(18.0, 18.0, 14.0, 14.0)
            p.setPen(QPen(QColor(11, 17, 31, 235), 1.4))
            p.setBrush(QColor("#ef4444"))
            p.drawEllipse(badge_r)
            p.setPen(QPen(QColor("#ffffff"), 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(22.2, 22.2), QPointF(27.8, 27.8))
            p.drawLine(QPointF(27.8, 22.2), QPointF(22.2, 27.8))

        p.end()


# ---------------------------------------------------------------------------
# Per-App Volume Row Widget
# ---------------------------------------------------------------------------

class _AppSessionRow(QWidget):
    volumeChanged = Signal(str, str, float)       # device_id, group_key, volume
    muteToggled = Signal(str, str, bool)          # device_id, group_key, target_muted
    menuRequested = Signal(object, QPoint)        # AudioSessionInfo, global_pos

    def __init__(self, session: AudioSessionInfo, icon_cache: AudioIconCache, theme_provider, multi_device: bool, parent=None):
        super().__init__(parent)
        self._session = session
        self._icon_cache = icon_cache
        self._multi_device = multi_device
        self._hovered = False
        self.setFixedHeight(46)
        self.setMouseTracking(True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(8)

        self.btn_icon = _AppMuteIconButton(icon_cache.get_session_pixmap(session), self)
        self.btn_icon.clicked.connect(self._on_mute_clicked)
        lay.addWidget(self.btn_icon, 0, Qt.AlignVCenter)

        right = QVBoxLayout()
        right.setContentsMargins(0, 1, 0, 0)
        right.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 0, 0)
        top.setSpacing(5)

        self.dot_active = QFrame()
        self.dot_active.setFixedSize(6, 6)
        self.dot_active.setStyleSheet("background-color: #34d399; border-radius: 3px; border: none;")
        top.addWidget(self.dot_active, 0, Qt.AlignVCenter)

        self.lbl_name = QLabel(session.display_name)
        self.lbl_name.setFont(make_apple_font(12, QFont.Medium))
        self.lbl_name.setStyleSheet("color: #e2e8f0; background: transparent;")
        self.lbl_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        top.addWidget(self.lbl_name, 1)

        self.btn_route = QPushButton("⇄")
        self.btn_route.setFixedSize(22, 18)
        self.btn_route.setCursor(Qt.PointingHandCursor)
        self.btn_route.setToolTip("移至其他输出设备 / 更多操作")
        self.btn_route.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: rgba(148, 163, 184, 175);
                border: none;
                border-radius: 5px;
                font-size: 11px;
                font-weight: 600;
                padding: 0px;
            }
            QPushButton:hover {
                background: rgba(45, 212, 191, 35);
                color: #5eead4;
            }
        """)
        self.btn_route.clicked.connect(self._on_route_clicked)
        top.addWidget(self.btn_route, 0, Qt.AlignVCenter)

        self.lbl_pct = QLabel("100")
        self.lbl_pct.setFixedWidth(28)
        self.lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_pct.setFont(make_apple_font(11, QFont.DemiBold))
        self.lbl_pct.setStyleSheet("color: #cbd5e1; background: transparent;")
        top.addWidget(self.lbl_pct, 0, Qt.AlignVCenter)

        self.slider = _PeakVolumeSlider(theme_provider, self)
        self.slider.volumeChanged.connect(self._on_slider_changed)

        right.addLayout(top)
        right.addWidget(self.slider)
        lay.addLayout(right, 1)

        self.update_session(session, multi_device=multi_device, force=True)

    @property
    def session(self) -> AudioSessionInfo:
        return self._session

    def update_session(self, session: AudioSessionInfo, multi_device: bool, force: bool = False):
        old_icon_key = (self._session.exe_path, self._session.icon_path)
        self._session = session
        self._multi_device = multi_device

        if (session.exe_path, session.icon_path) != old_icon_key:
            self.btn_icon.set_pixmap(self._icon_cache.get_session_pixmap(session))

        fm = QFontMetrics(self.lbl_name.font())
        elided = fm.elidedText(session.display_name, Qt.ElideRight, 196)
        self.lbl_name.setText(elided)
        self.lbl_name.setToolTip(session.display_name)
        self.dot_active.setVisible(bool(session.is_active and not session.muted))
        self.btn_route.setVisible(bool(not session.is_system_sounds and session.pids))

        self.slider.set_state(session.volume, session.muted, force=force)
        if not self.slider.is_user_interacting or force:
            self._sync_pct_label(session.volume, session.muted)
        self.btn_icon.set_muted(session.muted)
        self.slider.set_peak(session.peak)

    def update_peak(self, peak: float):
        self.slider.set_peak(peak)

    def _sync_pct_label(self, volume: float, muted: bool):
        pct = int(round(max(0.0, min(1.0, volume)) * 100))
        self.lbl_pct.setText(str(pct))
        if muted:
            self.lbl_pct.setStyleSheet("color: rgba(148, 163, 184, 130); background: transparent;")
        else:
            self.lbl_pct.setStyleSheet("color: #e2e8f0; background: transparent;")

    def _on_slider_changed(self, vol: float):
        muted = False if vol > 0.0 else self._session.muted
        self._sync_pct_label(vol, muted)
        self.btn_icon.set_muted(muted)
        self.volumeChanged.emit(self._session.device_id, self._session.group_key, vol)

    def _on_mute_clicked(self):
        target = not self._session.muted
        self.btn_icon.set_muted(target)
        self.slider.set_state(self.slider.value(), target, force=True)
        self._sync_pct_label(self.slider.value(), target)
        self.muteToggled.emit(self._session.device_id, self._session.group_key, target)

    def _on_route_clicked(self):
        pos = self.btn_route.mapToGlobal(QPoint(0, self.btn_route.height() + 4))
        self.menuRequested.emit(self._session, pos)

    def contextMenuEvent(self, event):
        self.menuRequested.emit(self._session, event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if dy != 0:
            self.slider.step_by(0.02 if dy > 0 else -0.02)
            event.accept()
            return
        super().wheelEvent(event)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        if self._hovered:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 11))
            p.drawRoundedRect(QRectF(0, 1, self.width(), self.height() - 2), 9.0, 9.0)
            p.end()


# ---------------------------------------------------------------------------
# Device Block Card (Header + Master Volume + Per-App Session Rows)
# ---------------------------------------------------------------------------

class _DeviceGlyphWidget(QWidget):
    def __init__(self, form_factor: int = FORM_SPEAKERS, accent: str = "#5eead4", parent=None):
        super().__init__(parent)
        self._form = form_factor
        self._color = QColor(accent)
        self.setFixedSize(22, 22)

    def set_style(self, form_factor: int, color: QColor):
        self._form = form_factor
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        _paint_device_form_glyph(p, QRectF(1, 1, self.width() - 2, self.height() - 2), self._form, self._color)
        p.end()


class _DeviceMixerBlock(QFrame):
    masterVolumeChanged = Signal(str, float)        # device_id, vol
    masterMuteToggled = Signal(str, bool)           # device_id, target_muted
    setDefaultRequested = Signal(str)               # device_id
    sessionVolumeChanged = Signal(str, str, float)  # device_id, group_key, vol
    sessionMuteToggled = Signal(str, str, bool)     # device_id, group_key, target_muted
    sessionMenuRequested = Signal(object, QPoint)   # AudioSessionInfo, global_pos

    def __init__(self, device: AudioDeviceInfo, icon_cache: AudioIconCache, theme_provider, multi_device: bool, parent=None):
        super().__init__(parent)
        self._device = device
        self._icon_cache = icon_cache
        self._theme_provider = theme_provider
        self._multi_device = multi_device
        self._rows: dict[str, _AppSessionRow] = {}
        self._row_order: list[str] = []

        self.setObjectName("DeviceMixerBlock")
        self.setStyleSheet("""
            QFrame#DeviceMixerBlock {
                background-color: rgba(255, 255, 255, 9);
                border: 1px solid rgba(255, 255, 255, 18);
                border-radius: 12px;
            }
        """)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(10, 9, 10, 8)
        self._root.setSpacing(6)

        # 1. Device Header Row
        hdr = QHBoxLayout()
        hdr.setContentsMargins(2, 0, 2, 0)
        hdr.setSpacing(7)

        self.glyph = _DeviceGlyphWidget(device.form_factor, parent=self)
        hdr.addWidget(self.glyph, 0, Qt.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        self.lbl_title = QLabel()
        self.lbl_title.setFont(make_apple_font(12, QFont.DemiBold))
        self.lbl_title.setStyleSheet("color: #f8fafc; background: transparent;")
        self.lbl_sub = QLabel()
        self.lbl_sub.setFont(make_apple_font(10, QFont.Normal))
        self.lbl_sub.setStyleSheet("color: #94a3b8; background: transparent;")
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_sub)
        hdr.addLayout(title_col, 1)

        self.btn_default = QPushButton("设为默认")
        self.btn_default.setCursor(Qt.PointingHandCursor)
        self.btn_default.setFixedHeight(22)
        self.btn_default.clicked.connect(lambda: self.setDefaultRequested.emit(self._device.device_id))
        hdr.addWidget(self.btn_default, 0, Qt.AlignVCenter)

        self._root.addLayout(hdr)

        # 2. Master Volume Control Row
        master_wrap = QWidget(self)
        master_wrap.setFixedHeight(34)
        m_lay = QHBoxLayout(master_wrap)
        m_lay.setContentsMargins(0, 0, 2, 0)
        m_lay.setSpacing(8)

        self.btn_master_mute = _SpeakerMuteButton(master_wrap)
        self.btn_master_mute.clicked.connect(self._on_master_mute_clicked)
        m_lay.addWidget(self.btn_master_mute, 0, Qt.AlignVCenter)

        self.master_slider = _PeakVolumeSlider(theme_provider, master_wrap)
        self.master_slider.volumeChanged.connect(self._on_master_slider_changed)
        m_lay.addWidget(self.master_slider, 1)

        self.lbl_master_pct = QLabel("50")
        self.lbl_master_pct.setFixedWidth(30)
        self.lbl_master_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_master_pct.setFont(make_apple_font(13, QFont.Bold))
        self.lbl_master_pct.setStyleSheet("color: #f8fafc; background: transparent;")
        m_lay.addWidget(self.lbl_master_pct, 0, Qt.AlignVCenter)
        self._root.addWidget(master_wrap)

        # 3. Divider + Per-App Sessions Container
        self.divider = QFrame(self)
        self.divider.setFixedHeight(1)
        self.divider.setStyleSheet("background-color: rgba(255, 255, 255, 16);")
        self._root.addWidget(self.divider)

        self._sess_layout = QVBoxLayout()
        self._sess_layout.setContentsMargins(0, 0, 0, 0)
        self._sess_layout.setSpacing(2)
        self._root.addLayout(self._sess_layout)

        self.lbl_empty = QLabel("此设备当前暂无活跃应用音频流")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setFont(make_apple_font(11, QFont.Normal))
        self.lbl_empty.setStyleSheet("color: rgba(148, 163, 184, 165); padding: 6px 0px; background: transparent;")
        self._root.addWidget(self.lbl_empty)

        self.update_device(device, multi_device=multi_device, allow_rebuild=True, force=True)

    @property
    def device(self) -> AudioDeviceInfo:
        return self._device

    def update_device(
        self,
        device: AudioDeviceInfo,
        multi_device: bool,
        allow_rebuild: bool = True,
        force: bool = False,
    ):
        self._device = device
        self._multi_device = multi_device

        c1, _, _ = self._theme_provider()
        accent = QColor(c1) if device.is_default else QColor("#94a3b8")
        self.glyph.set_style(device.form_factor, accent)

        fm = QFontMetrics(self.lbl_title.font())
        self.lbl_title.setText(fm.elidedText(device.short_name, Qt.ElideRight, 206))
        self.lbl_title.setToolTip(device.friendly_name)
        sub_txt = device.device_desc
        if device.is_default_comm and not device.is_default:
            sub_txt = f"{sub_txt} · 通信设备" if sub_txt else "默认通信设备"
        self.lbl_sub.setText(fm.elidedText(sub_txt, Qt.ElideRight, 206))
        self.lbl_sub.setVisible(bool(sub_txt))

        if device.is_default:
            self.btn_default.setText("默认设备")
            self.btn_default.setEnabled(False)
            self.btn_default.setStyleSheet(f"""
                QPushButton {{
                    background-color: rgba(45, 212, 191, 28);
                    color: {c1};
                    border: 1px solid rgba(45, 212, 191, 88);
                    border-radius: 7px;
                    padding: 1px 8px;
                    font-size: 10px;
                    font-weight: 600;
                }}
            """)
        else:
            self.btn_default.setText("设为默认")
            self.btn_default.setEnabled(True)
            self.btn_default.setStyleSheet("""
                QPushButton {
                    background-color: rgba(255, 255, 255, 14);
                    color: #cbd5e1;
                    border: 1px solid rgba(255, 255, 255, 26);
                    border-radius: 7px;
                    padding: 1px 8px;
                    font-size: 10px;
                    font-weight: 500;
                }
                QPushButton:hover {
                    background-color: rgba(45, 212, 191, 40);
                    color: #ffffff;
                    border: 1px solid rgba(45, 212, 191, 130);
                }
            """)

        self.master_slider.set_state(device.volume, device.muted, force=force)
        if not self.master_slider.is_user_interacting or force:
            self._sync_master_labels(device.volume, device.muted)
        self.master_slider.set_peak(device.peak)

        # Reconcile session rows in-place (prevents flicker & never drops an active drag)
        new_keys = [s.group_key for s in device.sessions]
        sess_map = {s.group_key: s for s in device.sessions}

        if allow_rebuild and new_keys != self._row_order:
            # Remove stale rows
            keep = set(new_keys)
            for k in list(self._rows.keys()):
                if k not in keep:
                    row = self._rows.pop(k)
                    self._sess_layout.removeWidget(row)
                    row.deleteLater()

            # Detach existing rows temporarily so order matches new_keys cleanly
            for k in list(self._rows.keys()):
                self._sess_layout.removeWidget(self._rows[k])

            for k in new_keys:
                s_info = sess_map[k]
                row = self._rows.get(k)
                if row is None:
                    row = _AppSessionRow(s_info, self._icon_cache, self._theme_provider, multi_device, self)
                    row.volumeChanged.connect(self.sessionVolumeChanged)
                    row.muteToggled.connect(self.sessionMuteToggled)
                    row.menuRequested.connect(self.sessionMenuRequested)
                    self._rows[k] = row
                else:
                    row.update_session(s_info, multi_device=multi_device, force=force)
                self._sess_layout.addWidget(row)
            self._row_order = new_keys
        else:
            for k, row in self._rows.items():
                s_info = sess_map.get(k)
                if s_info is not None:
                    row.update_session(s_info, multi_device=multi_device, force=force)

        has_rows = len(self._rows) > 0
        self.divider.setVisible(has_rows or device.is_default)
        self.lbl_empty.setVisible(not has_rows and device.is_default)

    def update_peaks(self, dev_peak: float, sess_peaks: dict[tuple[str, str], float]):
        self.master_slider.set_peak(dev_peak)
        did = self._device.device_id
        for gkey, row in self._rows.items():
            row.update_peak(sess_peaks.get((did, gkey), 0.0))

    def _sync_master_labels(self, vol: float, muted: bool):
        self.btn_master_mute.set_state(vol, muted)
        pct = int(round(max(0.0, min(1.0, vol)) * 100))
        self.lbl_master_pct.setText(str(pct))
        if muted:
            self.lbl_master_pct.setStyleSheet("color: rgba(148, 163, 184, 130); background: transparent;")
        else:
            self.lbl_master_pct.setStyleSheet("color: #f8fafc; background: transparent;")

    def _on_master_slider_changed(self, vol: float):
        muted = False if vol > 0.0 else self._device.muted
        self._sync_master_labels(vol, muted)
        self.masterVolumeChanged.emit(self._device.device_id, vol)

    def _on_master_mute_clicked(self):
        target = not self._device.muted
        self.master_slider.set_state(self.master_slider.value(), target, force=True)
        self._sync_master_labels(self.master_slider.value(), target)
        self.masterMuteToggled.emit(self._device.device_id, target)

    def wheelEvent(self, event):
        # Allow scrolling anywhere on the header/master area to adjust device volume
        child = self.childAt(event.position().toPoint())
        in_row = False
        cur = child
        while cur is not None and cur is not self:
            if isinstance(cur, _AppSessionRow):
                in_row = True
                break
            cur = cur.parentWidget()
        if not in_row and event.angleDelta().y() != 0:
            self.master_slider.step_by(0.02 if event.angleDelta().y() > 0 else -0.02)
            event.accept()
            return
        super().wheelEvent(event)


# ---------------------------------------------------------------------------
# Flyout Positioning Helper (Pure Geometry, Multi-Monitor & DPI Safe)
# ---------------------------------------------------------------------------

def compute_flyout_slide_offset(screen_geom: QRect, avail_geom: QRect, distance: int = 34) -> QPoint:
    """Return initial (dx, dy) slide vector so the flyout emerges smoothly out of the taskbar edge."""
    sg_right = screen_geom.x() + screen_geom.width()
    sg_bottom = screen_geom.y() + screen_geom.height()
    ag_left = avail_geom.x()
    ag_top = avail_geom.y()
    ag_right = avail_geom.x() + avail_geom.width()
    ag_bottom = avail_geom.y() + avail_geom.height()

    if ag_bottom < sg_bottom:
        return QPoint(0, distance)       # Bottom taskbar -> slide UP
    if ag_top > screen_geom.y():
        return QPoint(0, -distance)      # Top taskbar -> slide DOWN
    if ag_left > screen_geom.x():
        return QPoint(-distance, 0)      # Left taskbar -> slide RIGHT
    if ag_right < sg_right:
        return QPoint(distance, 0)       # Right taskbar -> slide LEFT
    return QPoint(0, distance)           # Auto-hide taskbar -> slide UP


def compute_flyout_geometry(
    anchor_rect: QRect | None,
    screen_geom: QRect,
    avail_geom: QRect,
    flyout_w: int,
    flyout_h: int,
    margin: int = 10,
) -> QPoint:
    """Compute top-left logical coordinates anchoring the EarTrumpet flyout above the taskbar."""
    sg_right = screen_geom.x() + screen_geom.width()
    sg_bottom = screen_geom.y() + screen_geom.height()
    ag_left = avail_geom.x()
    ag_top = avail_geom.y()
    ag_right = avail_geom.x() + avail_geom.width()
    ag_bottom = avail_geom.y() + avail_geom.height()

    # Default bottom-right above taskbar
    if anchor_rect is not None and anchor_rect.isValid() and screen_geom.intersects(anchor_rect):
        # Align flyout near tray icon center, clamped inside available work area
        x = anchor_rect.center().x() - flyout_w // 2
    else:
        x = ag_right - flyout_w - margin

    # Detect taskbar edge relative to screen vs availableGeometry
    if ag_bottom < sg_bottom:
        # Bottom taskbar (99% of Windows setups)
        y = ag_bottom - flyout_h - margin
    elif ag_top > screen_geom.y():
        # Top taskbar
        y = ag_top + margin
    elif ag_left > screen_geom.x():
        # Left taskbar
        x = ag_left + margin
        y = ag_bottom - flyout_h - margin
    elif ag_right < sg_right:
        # Right taskbar
        x = ag_right - flyout_w - margin
        y = ag_bottom - flyout_h - margin
    else:
        # Auto-hide taskbar fallback: anchor slightly above bottom-right
        y = sg_bottom - flyout_h - max(margin, 54)

    min_x = ag_left + margin
    max_x = max(min_x, ag_right - flyout_w - margin)
    min_y = ag_top + margin
    max_y = max(min_y, ag_bottom - flyout_h - margin)

    return QPoint(max(min_x, min(max_x, int(x))), max(min_y, min(max_y, int(y))))


# ---------------------------------------------------------------------------
# EarTrumpet Dark-Glass Flyout Window
# ---------------------------------------------------------------------------

class AuroraVolumeMixerFlyout(QWidget):
    """Frameless Windows 11 Acrylic Dark-Glass Volume Mixer Flyout (EarTrumpet UI)."""

    FLYOUT_W = 376

    expandedModeChanged = Signal(bool)
    masterVolumeChanged = Signal(str, float)
    masterMuteToggled = Signal(str, bool)
    setDefaultRequested = Signal(str)
    sessionVolumeChanged = Signal(str, str, float)
    sessionMuteToggled = Signal(str, str, bool)
    moveAppRequested = Signal(object, object)      # (pids_tuple, target_device_id_or_None)
    openSettingsRequested = Signal()
    dismissed = Signal()

    def __init__(self, theme_provider, icon_cache: AudioIconCache, parent=None):
        super().__init__(parent)
        self._theme_provider = theme_provider
        self._icon_cache = icon_cache
        self._snapshot = AudioSnapshot()
        self._expanded_all = False
        self._acrylic_ready = False
        self._menu_open = False
        self._last_dismiss_ts = 0.0
        self._opened_ts = 0.0
        self._anchor_rect: QRect | None = None
        self._target_pos = QPoint(0, 0)
        self._slide_offset = QPoint(0, 34)
        self._anim_state = "hidden"  # "hidden" | "opening" | "open" | "closing"
        self._anim_progress = 0.0
        self._prev_mouse_mask = 0
        self._headless = (QGuiApplication.platformName().lower() == "offscreen")
        self._device_blocks: dict[str, _DeviceMixerBlock] = {}
        self._device_order: list[str] = []

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(self.FLYOUT_W)

        # 240Hz Windows 11-style taskbar pop-up / slide-down animation
        self._slide_anim = HighRefreshAnimation(self)
        self._slide_anim.valueChanged.connect(self._on_slide_anim_val)
        self._slide_anim.finished.connect(self._on_slide_anim_finished)

        # Active-only outside-click detector (runs ONLY while flyout is open -> 0% CPU & zero hooks when closed!)
        self._outside_click_timer = QTimer(self)
        self._outside_click_timer.setInterval(25)
        self._outside_click_timer.timeout.connect(self._poll_outside_click)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Top header strip
        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 2, 0)
        top.setSpacing(6)

        self._horn_badge = QLabel()
        self._horn_badge.setFixedSize(20, 20)
        top.addWidget(self._horn_badge, 0, Qt.AlignVCenter)

        self.lbl_header = QLabel("音量合成器")
        self.lbl_header.setFont(make_apple_font(13, QFont.Bold))
        self.lbl_header.setStyleSheet("color: #f8fafc; background: transparent;")
        top.addWidget(self.lbl_header, 0, Qt.AlignVCenter)

        self.lbl_dev_count = QLabel("")
        self.lbl_dev_count.setFont(make_apple_font(10, QFont.DemiBold))
        self.lbl_dev_count.setStyleSheet(
            "background-color: rgba(255, 255, 255, 14); color: #94a3b8; "
            "border-radius: 6px; padding: 1px 6px;"
        )
        top.addWidget(self.lbl_dev_count, 0, Qt.AlignVCenter)
        top.addStretch(1)

        self.btn_expand = QPushButton("▴ 全部设备")
        self.btn_expand.setCursor(Qt.PointingHandCursor)
        self.btn_expand.setFixedHeight(24)
        self.btn_expand.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 12);
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 22);
                border-radius: 7px;
                padding: 2px 9px;
                font-size: 11px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: rgba(45, 212, 191, 34);
                color: #ffffff;
                border: 1px solid rgba(45, 212, 191, 120);
            }
        """)
        self.btn_expand.clicked.connect(self._toggle_expanded_mode)
        top.addWidget(self.btn_expand, 0, Qt.AlignVCenter)

        self.btn_sound_menu = QPushButton("⋯")
        self.btn_sound_menu.setCursor(Qt.PointingHandCursor)
        self.btn_sound_menu.setFixedSize(26, 24)
        self.btn_sound_menu.setToolTip("声音与合成器选项")
        self.btn_sound_menu.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 10);
                color: #cbd5e1;
                border: 1px solid rgba(255, 255, 255, 18);
                border-radius: 7px;
                font-size: 14px;
                font-weight: 700;
                padding: 0px 0px 1px 0px;
            }
            QPushButton:hover {
                background-color: rgba(45, 212, 191, 36);
                color: #ffffff;
                border: 1px solid rgba(45, 212, 191, 120);
            }
        """)
        self.btn_sound_menu.clicked.connect(self._open_header_menu)
        top.addWidget(self.btn_sound_menu, 0, Qt.AlignVCenter)

        root.addLayout(top)

        # Scroll area hosting device cards
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollArea > QWidget > QWidget { background: transparent; }
            QScrollBar:vertical { background: transparent; width: 6px; margin: 2px 0px; }
            QScrollBar::handle:vertical { background: rgba(148, 163, 184, 75); border-radius: 3px; min-height: 24px; }
            QScrollBar::handle:vertical:hover { background: rgba(45, 212, 191, 165); }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
        """)

        self._body = QWidget()
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(8)
        self._body_lay.addStretch(1)
        self.scroll.setWidget(self._body)
        root.addWidget(self.scroll, 1)

        self.lbl_no_device = QLabel("未检测到已启用的音频播放设备")
        self.lbl_no_device.setAlignment(Qt.AlignCenter)
        self.lbl_no_device.setFont(make_apple_font(12, QFont.Medium))
        self.lbl_no_device.setStyleSheet("color: #94a3b8; padding: 24px 8px; background: transparent;")
        self.lbl_no_device.hide()
        root.addWidget(self.lbl_no_device)

        self._refresh_header_horn_badge()

    @property
    def expanded_all(self) -> bool:
        return self._expanded_all

    @property
    def is_closing(self) -> bool:
        return self._anim_state == "closing"

    @property
    def recently_dismissed(self) -> bool:
        return (time.monotonic() - self._last_dismiss_ts) < 0.38

    def _refresh_header_horn_badge(self):
        c1, _, _ = self._theme_provider()
        pm = QPixmap(20, 20)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        _paint_eartrumpet_horn(p, 20.0, QColor(c1), False)
        p.end()
        self._horn_badge.setPixmap(pm)

    def set_expanded_mode(self, expanded: bool):
        expanded = bool(expanded)
        if self._expanded_all != expanded:
            self._expanded_all = expanded
            self._sync_expand_button()
            self.expandedModeChanged.emit(self._expanded_all)
            self._reconcile_devices(self._snapshot, force=False)
            self._fit_and_position()

    def _toggle_expanded_mode(self):
        self.set_expanded_mode(not self._expanded_all)

    def _sync_expand_button(self):
        n = len(self._snapshot.devices)
        self.lbl_dev_count.setVisible(n > 1)
        if n > 1:
            self.lbl_dev_count.setText(f"{n} 台设备")
        self.btn_expand.setVisible(n > 1)
        self.btn_expand.setText("▾ 收起设备" if self._expanded_all else "▴ 全部设备")

    def apply_snapshot(self, snap: AudioSnapshot):
        self._snapshot = snap
        self._sync_expand_button()
        self._reconcile_devices(snap, force=False)
        if self.isVisible():
            self._fit_and_position()

    def apply_peaks(self, dev_peaks: dict[str, float], sess_peaks: dict[tuple[str, str], float]):
        if not self.isVisible():
            return
        for dev_id, block in self._device_blocks.items():
            block.update_peaks(dev_peaks.get(dev_id, 0.0), sess_peaks)

    def _reconcile_devices(self, snap: AudioSnapshot, force: bool = False):
        if not snap.devices:
            for blk in list(self._device_blocks.values()):
                self._body_lay.removeWidget(blk)
                blk.deleteLater()
            self._device_blocks.clear()
            self._device_order.clear()
            self.scroll.hide()
            self.lbl_no_device.show()
            return

        self.lbl_no_device.hide()
        self.scroll.show()

        if self._expanded_all:
            target_devices = list(snap.devices)
        else:
            default_dev = snap.default_device
            target_devices = [default_dev] if default_dev is not None else []

        multi = len(snap.devices) > 1
        new_ids = [d.device_id for d in target_devices]
        dev_map = {d.device_id: d for d in target_devices}
        allow_rebuild = not self._menu_open

        if allow_rebuild and new_ids != self._device_order:
            keep = set(new_ids)
            for did in list(self._device_blocks.keys()):
                if did not in keep:
                    blk = self._device_blocks.pop(did)
                    self._body_lay.removeWidget(blk)
                    blk.deleteLater()

            for did in list(self._device_blocks.keys()):
                self._body_lay.removeWidget(self._device_blocks[did])

            for idx, did in enumerate(new_ids):
                d_info = dev_map[did]
                blk = self._device_blocks.get(did)
                if blk is None:
                    blk = _DeviceMixerBlock(d_info, self._icon_cache, self._theme_provider, multi, self._body)
                    blk.masterVolumeChanged.connect(self.masterVolumeChanged)
                    blk.masterMuteToggled.connect(self.masterMuteToggled)
                    blk.setDefaultRequested.connect(self.setDefaultRequested)
                    blk.sessionVolumeChanged.connect(self.sessionVolumeChanged)
                    blk.sessionMuteToggled.connect(self.sessionMuteToggled)
                    blk.sessionMenuRequested.connect(self._open_session_menu)
                    self._device_blocks[did] = blk
                else:
                    blk.update_device(d_info, multi_device=multi, allow_rebuild=True, force=force)
                self._body_lay.insertWidget(idx, blk)
            self._device_order = new_ids
        else:
            for did, blk in self._device_blocks.items():
                d_info = dev_map.get(did)
                if d_info is not None:
                    blk.update_device(d_info, multi_device=multi, allow_rebuild=allow_rebuild, force=force)

    def _compute_desired_height(self) -> int:
        if not self._device_order:
            return 132
        self._body_lay.activate()
        content_h = 0
        for idx, did in enumerate(self._device_order):
            blk = self._device_blocks.get(did)
            if blk is None:
                continue
            blk.layout().activate()
            bh = blk.sizeHint().height()
            if bh <= 0:
                d = blk.device
                n_rows = len(d.sessions)
                bh = 104 + (n_rows * 48 if n_rows > 0 else (36 if d.is_default else 0))
            content_h += bh + (8 if idx > 0 else 0)
        # Top/bottom margins (24) + top header (26) + root spacing (8) + small buffer (4)
        total_h = 62 + content_h
        scr = self._target_screen()
        avail_h = scr.availableGeometry().height() if scr else 1000
        max_h = max(240, min(680, int(avail_h * 0.74)))
        return max(148, min(max_h, total_h))

    def _target_screen(self):
        if self._anchor_rect is not None and self._anchor_rect.isValid():
            scr = QGuiApplication.screenAt(self._anchor_rect.center())
            if scr is not None:
                return scr
        scr = QGuiApplication.screenAt(QCursor.pos())
        return scr or QGuiApplication.primaryScreen()

    def _fit_and_position(self):
        desired_h = self._compute_desired_height()
        if self.height() != desired_h:
            self.setFixedHeight(desired_h)
        scr = self._target_screen()
        sg = scr.geometry() if scr else QRect(0, 0, 1920, 1080)
        ag = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1040)
        self._target_pos = compute_flyout_geometry(self._anchor_rect, sg, ag, self.width(), self.height())
        self._slide_offset = compute_flyout_slide_offset(sg, ag, distance=34)
        if self._anim_state in ("open", "hidden"):
            if self.pos() != self._target_pos:
                self.move(self._target_pos)
        else:
            self._apply_slide_progress(self._anim_progress)

    def _apply_slide_progress(self, progress: float):
        t = max(0.0, min(1.0, float(progress)))
        self._anim_progress = t
        rem = 1.0 - t
        x = int(round(self._target_pos.x() + self._slide_offset.x() * rem))
        y = int(round(self._target_pos.y() + self._slide_offset.y() * rem))
        if self.x() != x or self.y() != y:
            self.move(x, y)
        # Opacity leads slightly so glass feels solid & crisp while emerging from taskbar
        alpha = min(1.0, t * 1.45) if self._anim_state == "opening" else t
        self.setWindowOpacity(alpha)

    def _on_slide_anim_val(self, val: float):
        self._apply_slide_progress(float(val))

    def _on_slide_anim_finished(self):
        if self._anim_state == "opening":
            self._anim_state = "open"
            self._apply_slide_progress(1.0)
        elif self._anim_state == "closing":
            self._anim_state = "hidden"
            self._outside_click_timer.stop()
            self.hide()
            self.setWindowOpacity(1.0)
            self.dismissed.emit()

    def _poll_outside_click(self):
        if self._anim_state not in ("opening", "open") or not self.isVisible() or self._menu_open:
            self._prev_mouse_mask = _read_mouse_button_mask()
            return
        cur_mask = _read_mouse_button_mask()
        newly_pressed = cur_mask & (~self._prev_mouse_mask)
        self._prev_mouse_mask = cur_mask
        if not newly_pressed:
            return
        # Short grace right after opening so the opening click's own transition never dismisses
        if (time.monotonic() - self._opened_ts) < 0.12:
            return
        pos = QCursor.pos()
        if not self.frameGeometry().contains(pos):
            self.dismiss()

    def show_at_anchor(self, anchor_rect: QRect | None, expanded: bool = False):
        self._anchor_rect = QRect(anchor_rect) if (anchor_rect and anchor_rect.isValid()) else None
        self._refresh_header_horn_badge()
        if self._expanded_all != bool(expanded):
            self._expanded_all = bool(expanded)
            self._sync_expand_button()
            self._reconcile_devices(self._snapshot, force=True)

        self._slide_anim.stop()
        self._anim_state = "hidden"
        self._fit_and_position()

        start_t = self._anim_progress if self.isVisible() else 0.0
        self._anim_state = "opening"
        self._opened_ts = time.monotonic()
        self._prev_mouse_mask = _read_mouse_button_mask()

        if self._headless:
            self._anim_state = "open"
            self.move(self._target_pos)
            self.setWindowOpacity(1.0)
            self.show()
            return

        self._apply_slide_progress(start_t)
        self.show()
        hwnd = int(self.winId())
        if not self._acrylic_ready:
            apply_acrylic_and_rounded_corners(hwnd)
            self._acrylic_ready = True

        # Reliably claim Windows foreground focus even when triggered from Explorer's taskbar tray!
        _force_foreground_window(hwnd)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.ActiveWindowFocusReason)

        self._outside_click_timer.start()

        self._slide_anim.setDuration(235)
        self._slide_anim.setEasingCurve(QEasingCurve.OutExpo)
        self._slide_anim.setStartValue(start_t)
        self._slide_anim.setEndValue(1.0)
        self._slide_anim.start()

    def dismiss(self, immediate: bool = False):
        if self._anim_state == "hidden" and not self.isVisible():
            return
        if self._anim_state == "closing" and not immediate:
            return
        self._last_dismiss_ts = time.monotonic()
        self._outside_click_timer.stop()
        self._slide_anim.stop()

        if immediate or self._headless or not self.isVisible():
            self._anim_state = "hidden"
            self._anim_progress = 0.0
            self.hide()
            self.setWindowOpacity(1.0)
            self.dismissed.emit()
            return

        self._anim_state = "closing"
        self._slide_anim.setDuration(155)
        self._slide_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_anim.setStartValue(max(0.05, self._anim_progress))
        self._slide_anim.setEndValue(0.0)
        self._slide_anim.start()

    def invalidate_surface(self):
        self._acrylic_ready = False

    def on_theme_changed(self):
        self._refresh_header_horn_badge()
        self._reconcile_devices(self._snapshot, force=False)
        self.update()

    # ---- Context Menus (Guarded against premature WindowDeactivate!) ----

    def _open_header_menu(self):
        self._menu_open = True
        try:
            menu = QMenu(self)
            menu.setStyleSheet(MENU_QSS)
            act_win_sound = menu.addAction("⚙️ Windows 声音设置")
            act_win_apps = menu.addAction("🎚️ 应用音量与设备首选项")
            act_mmsys = menu.addAction("🔊 传统声音控制面板 (mmsys.cpl)")
            menu.addSeparator()
            act_aurora = menu.addAction("✨ 打开极光主控台...")

            pos = self.btn_sound_menu.mapToGlobal(QPoint(0, self.btn_sound_menu.height() + 4))
            chosen = menu.exec(pos)
            if chosen == act_win_sound:
                _open_windows_uri("ms-settings:sound")
                self.dismiss()
            elif chosen == act_win_apps:
                _open_windows_uri("ms-settings:apps-volume")
                self.dismiss()
            elif chosen == act_mmsys:
                _open_classic_sound_panel()
                self.dismiss()
            elif chosen == act_aurora:
                self.dismiss()
                self.openSettingsRequested.emit()
        finally:
            self._menu_open = False
            self._prev_mouse_mask = _read_mouse_button_mask()
            if self.isVisible():
                _force_foreground_window(int(self.winId()))
                self.activateWindow()

    def _open_session_menu(self, session: AudioSessionInfo, global_pos: QPoint):
        self._menu_open = True
        try:
            menu = QMenu(self)
            menu.setStyleSheet(MENU_QSS)

            act_mute = menu.addAction("🔊 取消静音" if session.muted else "🔇 静音此应用")
            act_reset_vol = menu.addAction("↺ 重置音量为 100%")

            route_actions: dict = {}
            act_reset_route = None
            if not session.is_system_sounds and session.pids and len(self._snapshot.devices) > 1:
                menu.addSeparator()
                route_menu = menu.addMenu("🔀 移至输出设备")
                route_menu.setStyleSheet(MENU_QSS)
                grp = QActionGroup(route_menu)
                grp.setExclusive(True)
                for dev in self._snapshot.devices:
                    lbl = f"{dev.short_name} ({dev.device_desc})" if dev.device_desc else dev.short_name
                    a = route_menu.addAction(lbl)
                    a.setCheckable(True)
                    a.setChecked(dev.device_id == session.device_id)
                    grp.addAction(a)
                    route_actions[a] = dev.device_id
                route_menu.addSeparator()
                act_reset_route = route_menu.addAction("↺ 恢复跟随系统默认设备")

            act_open_loc = None
            if session.exe_path and os.path.exists(session.exe_path):
                menu.addSeparator()
                act_open_loc = menu.addAction("📂 打开程序所在位置")

            chosen = menu.exec(global_pos)
            if chosen is None:
                return
            if chosen == act_mute:
                self.sessionMuteToggled.emit(session.device_id, session.group_key, not session.muted)
            elif chosen == act_reset_vol:
                blk = self._device_blocks.get(session.device_id)
                if blk is not None and session.group_key in blk._rows:
                    row = blk._rows[session.group_key]
                    row.slider.set_state(1.0, False, force=True)
                    row._sync_pct_label(1.0, False)
                    row.btn_icon.set_muted(False)
                self.sessionVolumeChanged.emit(session.device_id, session.group_key, 1.0)
            elif chosen in route_actions:
                target_id = route_actions[chosen]
                if target_id != session.device_id:
                    self.moveAppRequested.emit(session.pids, target_id)
            elif act_reset_route is not None and chosen == act_reset_route:
                self.moveAppRequested.emit(session.pids, None)
            elif act_open_loc is not None and chosen == act_open_loc:
                try:
                    subprocess.Popen(["explorer.exe", f"/select,{session.exe_path}"])
                except Exception:
                    pass
                self.dismiss()
        finally:
            self._menu_open = False
            self._prev_mouse_mask = _read_mouse_button_mask()
            if self.isVisible():
                _force_foreground_window(int(self.winId()))
                self.activateWindow()

    # ---- Keyboard, Focus & Glass Paint ----

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            self.dismiss()
            event.accept()
            return
        if self._snapshot.default_device is not None:
            blk = self._device_blocks.get(self._snapshot.default_device.device_id)
            if blk is not None:
                if key in (Qt.Key_Up, Qt.Key_Right):
                    blk.master_slider.step_by(0.02)
                    event.accept()
                    return
                if key in (Qt.Key_Down, Qt.Key_Left):
                    blk.master_slider.step_by(-0.02)
                    event.accept()
                    return
                if key == Qt.Key_M:
                    blk._on_master_mute_clicked()
                    event.accept()
                    return
        super().keyPressEvent(event)

    def changeEvent(self, event):
        if (
            event.type() == QEvent.WindowDeactivate
            and self.isVisible()
            and self._anim_state in ("opening", "open")
            and not self._menu_open
            and (time.monotonic() - self._opened_ts) >= 0.14
        ):
            self.dismiss()
        super().changeEvent(event)

    def closeEvent(self, event):
        self._outside_click_timer.stop()
        self._slide_anim.stop()
        super().closeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = 14.0

        # Deep frosted glass backing (paired with Windows 11 Acrylic behind window)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 16, 30, 224))
        p.drawRoundedRect(rect, radius, radius)

        # Subtle Aurora top rim highlight
        c1, cmid, c2 = self._theme_provider()
        top_grad = QLinearGradient(0, 0, self.width(), 0)
        ca, cb, cc = QColor(c1), QColor(cmid), QColor(c2)
        ca.setAlpha(155)
        cb.setAlpha(125)
        cc.setAlpha(155)
        top_grad.setColorAt(0.0, ca)
        top_grad.setColorAt(0.5, cb)
        top_grad.setColorAt(1.0, cc)

        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.save()
        p.setClipPath(clip)
        p.fillRect(QRectF(0.0, 0.0, float(self.width()), 2.2), top_grad)
        p.restore()

        # Crisp translucent glass border
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect, radius, radius)
        p.end()


# ---------------------------------------------------------------------------
# System Sound Shortcut Launchers
# ---------------------------------------------------------------------------

def _open_windows_uri(uri: str):
    try:
        os.startfile(uri)
    except Exception:
        pass


def _open_classic_sound_panel():
    try:
        subprocess.Popen(["control.exe", "mmsys.cpl", "sounds"])
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Top-Level Aurora Volume Mixer Manager (Owns Tray Icon + Worker + Flyout)
# ---------------------------------------------------------------------------

class AuroraVolumeMixerManager(QObject):
    """Coordinates the EarTrumpet system tray icon, audio worker thread, and glass flyout."""

    defaultDeviceChanged = Signal(str)
    hideRequested = Signal()
    openSettingsRequested = Signal()

    def __init__(
        self,
        *,
        enabled: bool = True,
        icon_style: str = "horn",
        theme_provider=None,
        is_dark_taskbar_provider=None,
        parent=None,
    ):
        super().__init__(parent)
        self._enabled = bool(enabled)
        self._icon_style = icon_style if icon_style in VOLUME_MIXER_ICON_STYLES else "horn"
        self._theme_provider = theme_provider or (lambda: ("#2dd4bf", "#38bdf8", "#818cf8"))
        self._is_dark_taskbar_provider = is_dark_taskbar_provider or (lambda: True)
        self._closed = False

        self._cur_dev_id = ""
        self._cur_dev_name = "系统音频"
        self._cur_vol = 0.5
        self._cur_muted = False
        self._latest_snapshot = AudioSnapshot()
        self._light_taskbar = self._detect_light_taskbar()

        self.icon_cache = AudioIconCache()
        self.worker = AudioServiceWorker(self)
        self.worker.defaultSummaryUpdated.connect(self._on_default_summary)
        self.worker.snapshotUpdated.connect(self._on_snapshot_updated)
        self.worker.peaksUpdated.connect(self._on_peaks_updated)
        self.worker.defaultDeviceChanged.connect(self.defaultDeviceChanged)

        # Independent Win32 tray icon (uID=2001) so Windows 11 manages its taskbar pin state
        # completely independently from AuroraDesktop's main QSystemTrayIcon (uID=0)!
        self.tray_icon = _NativeWin32TrayIcon(uid=_AUDIO_TRAY_UID)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self._tray_menu = QMenu()
        self._tray_menu.setStyleSheet(MENU_QSS)
        self._tray_menu.aboutToShow.connect(self._populate_tray_menu)
        self.tray_icon.setContextMenu(self._tray_menu)

        self.flyout: AuroraVolumeMixerFlyout | None = None

        # Refresh taskbar light/dark theme tint periodically (every 15s, ultra-cheap registry check)
        self._theme_timer = QTimer(self)
        self._theme_timer.setInterval(15_000)
        self._theme_timer.timeout.connect(self._refresh_taskbar_theme)

        self._update_tray_appearance()
        if self._enabled:
            self.tray_icon.show()
            self.worker.start()
            self._theme_timer.start()

    def _detect_light_taskbar(self) -> bool:
        try:
            return bool(is_windows_light_taskbar()) and not bool(self._is_dark_taskbar_provider())
        except Exception:
            return False

    def _refresh_taskbar_theme(self):
        if self._closed or not self._enabled:
            return
        now_light = self._detect_light_taskbar()
        if now_light != self._light_taskbar:
            self._light_taskbar = now_light
            self._update_tray_appearance()

    def _update_tray_appearance(self):
        icon = render_tray_icon(
            style=self._icon_style,
            volume=self._cur_vol,
            muted=self._cur_muted,
            light_taskbar=self._light_taskbar,
        )
        self.tray_icon.setIcon(icon)
        pct = int(round(max(0.0, min(1.0, self._cur_vol)) * 100))
        status = "已静音" if self._cur_muted else f"{pct}%"
        self.tray_icon.setToolTip(
            f"{self._cur_dev_name}: {status}\n"
            f"左键打开音量合成器 · 中键静音 · 右键切换设备"
        )

    def _ensure_flyout(self) -> AuroraVolumeMixerFlyout:
        if self.flyout is None:
            self.flyout = AuroraVolumeMixerFlyout(self._theme_provider, self.icon_cache)
            self.flyout.expandedModeChanged.connect(self._on_flyout_expanded_changed)
            self.flyout.masterVolumeChanged.connect(self._on_ui_master_volume)
            self.flyout.masterMuteToggled.connect(self._on_ui_master_mute)
            self.flyout.setDefaultRequested.connect(self._on_ui_set_default)
            self.flyout.sessionVolumeChanged.connect(self._on_ui_session_volume)
            self.flyout.sessionMuteToggled.connect(self._on_ui_session_mute)
            self.flyout.moveAppRequested.connect(self._on_ui_move_app)
            self.flyout.openSettingsRequested.connect(self.openSettingsRequested)
            self.flyout.dismissed.connect(self._on_flyout_dismissed)
        return self.flyout

    # ---- Public API for AuroraController ----

    def set_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if self._enabled == enabled:
            return
        self._enabled = enabled
        if enabled:
            self._light_taskbar = self._detect_light_taskbar()
            self._update_tray_appearance()
            self.tray_icon.show()
            self.worker.start()
            self.worker.request_refresh()
            self._theme_timer.start()
        else:
            self._theme_timer.stop()
            if self.flyout is not None and self.flyout.isVisible():
                self.flyout.dismiss(immediate=True)
            self.tray_icon.hide()
            self.worker.shutdown()

    def set_icon_style(self, style: str):
        norm = style if style in VOLUME_MIXER_ICON_STYLES else "horn"
        if norm != self._icon_style:
            self._icon_style = norm
            self._update_tray_appearance()

    def toggle_flyout(self, expanded: bool = False):
        if self._closed:
            return
        if not self._enabled:
            self.worker.start()
        fly = self._ensure_flyout()
        if fly.is_closing:
            return
        if fly.isVisible():
            fly.dismiss()
            return
        if fly.recently_dismissed and not expanded:
            return
        self._open_flyout(expanded=expanded)

    def open_full_mixer(self):
        if self._closed:
            return
        if not self._enabled:
            self.worker.start()
        self._open_flyout(expanded=True)

    def _open_flyout(self, expanded: bool = False):
        fly = self._ensure_flyout()
        anchor = self.tray_icon.geometry() if self.tray_icon.isVisible() else QRect()
        if not anchor.isValid() or anchor.width() <= 0:
            anchor = None
        if self._latest_snapshot.devices:
            fly.apply_snapshot(self._latest_snapshot)
        fly.show_at_anchor(anchor, expanded=expanded)
        self.worker.set_flyout_active(True, include_all_sessions=expanded)

    def toggle_default_mute(self):
        if not self._closed:
            self.worker.toggle_default_mute()

    def flyout_hwnd(self) -> int:
        if self.flyout is not None and self.flyout.isVisible():
            return int(self.flyout.winId())
        return 0

    def on_theme_changed(self):
        self._light_taskbar = self._detect_light_taskbar()
        self._update_tray_appearance()
        if self.flyout is not None:
            self.flyout.on_theme_changed()

    def on_display_topology_changed(self):
        if self.flyout is not None:
            if self.flyout.isVisible():
                self.flyout.dismiss(immediate=True)
            self.flyout.invalidate_surface()

    def on_explorer_restarted(self):
        self._light_taskbar = self._detect_light_taskbar()
        self._update_tray_appearance()
        if self._enabled:
            self.tray_icon.show()

    def trim_caches(self):
        if self.flyout is None or not self.flyout.isVisible():
            self.icon_cache.clear()
            self.worker.trim_caches()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._theme_timer.stop()
        if self.flyout is not None:
            self.flyout.dismiss(immediate=True)
            self.flyout.close()
            self.flyout.deleteLater()
            self.flyout = None
        self.worker.shutdown()
        self.tray_icon.cleanup()
        self._tray_menu.deleteLater()
        self.icon_cache.clear()

    # ---- Worker & UI Signal Handlers ----

    def _on_default_summary(self, dev_id: str, friendly: str, vol: float, muted: bool):
        if self._closed:
            return
        self._cur_dev_id = dev_id
        self._cur_dev_name = friendly or "系统音频"
        self._cur_vol = vol
        self._cur_muted = muted
        self._update_tray_appearance()

    def _on_snapshot_updated(self, snap: AudioSnapshot):
        if self._closed:
            return
        self._latest_snapshot = snap
        if self.flyout is not None and self.flyout.isVisible():
            self.flyout.apply_snapshot(snap)

    def _on_peaks_updated(self, dev_peaks: dict, sess_peaks: dict):
        if self._closed:
            return
        if self.flyout is not None and self.flyout.isVisible():
            self.flyout.apply_peaks(dev_peaks, sess_peaks)

    def _on_flyout_expanded_changed(self, expanded: bool):
        if self.flyout is not None and self.flyout.isVisible():
            self.worker.set_flyout_active(True, include_all_sessions=expanded)

    def _on_flyout_dismissed(self):
        self.worker.set_flyout_active(False, include_all_sessions=False)

    def _on_ui_master_volume(self, dev_id: str, vol: float):
        if dev_id == self._cur_dev_id:
            self._cur_vol = vol
            if vol > 0.0:
                self._cur_muted = False
            self._update_tray_appearance()
        self.worker.set_device_volume(dev_id, vol)

    def _on_ui_master_mute(self, dev_id: str, muted: bool):
        if dev_id == self._cur_dev_id:
            self._cur_muted = muted
            self._update_tray_appearance()
        self.worker.set_device_mute(dev_id, muted)

    def _on_ui_set_default(self, dev_id: str):
        self.worker.set_default_device(dev_id, include_comm=True)

    def _on_ui_session_volume(self, dev_id: str, group_key: str, vol: float):
        self.worker.set_session_volume(dev_id, group_key, vol)

    def _on_ui_session_mute(self, dev_id: str, group_key: str, muted: bool):
        self.worker.set_session_mute(dev_id, group_key, muted)

    def _on_ui_move_app(self, pids, target_dev_id):
        self.worker.move_app_to_device(tuple(pids), target_dev_id)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_flyout(expanded=False)
        elif reason == QSystemTrayIcon.DoubleClick:
            self.open_full_mixer()
        elif reason == QSystemTrayIcon.MiddleClick:
            self.toggle_default_mute()

    def _populate_tray_menu(self):
        """Rebuild the EarTrumpet right-click tray menu with live playback devices."""
        self._tray_menu.clear()

        # Trigger a fast refresh so next open / snapshot stays completely up to date
        self.worker.request_refresh(include_all_sessions=False)

        devices = self._latest_snapshot.devices
        if devices:
            hdr = self._tray_menu.addAction("🔊 切换默认播放设备")
            hdr.setEnabled(False)
            dev_grp = QActionGroup(self._tray_menu)
            dev_grp.setExclusive(True)
            for dev in devices:
                pct = int(round(dev.volume * 100))
                suffix = "静音" if dev.muted else f"{pct}%"
                label = f"{dev.short_name}  ({suffix})"
                act = self._tray_menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(dev.is_default or dev.device_id == self._cur_dev_id)
                dev_grp.addAction(act)
                act.triggered.connect(lambda _=False, did=dev.device_id: self.worker.set_default_device(did, True))
        else:
            lbl = self._tray_menu.addAction(f"🔊 {self._cur_dev_name}")
            lbl.setEnabled(False)

        self._tray_menu.addSeparator()

        act_full = self._tray_menu.addAction("🎛️ 展开全部设备音量合成器")
        act_full.triggered.connect(self.open_full_mixer)

        mute_txt = "🔊 取消主音量静音" if self._cur_muted else "🔇 静音主音量"
        act_mute = self._tray_menu.addAction(mute_txt)
        act_mute.triggered.connect(self.toggle_default_mute)

        self._tray_menu.addSeparator()

        act_win_sound = self._tray_menu.addAction("⚙️ Windows 声音设置")
        act_win_sound.triggered.connect(lambda: _open_windows_uri("ms-settings:sound"))

        act_win_apps = self._tray_menu.addAction("🎚️ 应用音量与设备首选项")
        act_win_apps.triggered.connect(lambda: _open_windows_uri("ms-settings:apps-volume"))

        act_mmsys = self._tray_menu.addAction("🔊 传统声音控制面板 (mmsys.cpl)")
        act_mmsys.triggered.connect(_open_classic_sound_panel)

        self._tray_menu.addSeparator()

        act_aurora = self._tray_menu.addAction("✨ 打开极光主控台...")
        act_aurora.triggered.connect(self.openSettingsRequested.emit)

        act_hide = self._tray_menu.addAction("隐藏音量合成器图标")
        act_hide.triggered.connect(self.hideRequested.emit)
