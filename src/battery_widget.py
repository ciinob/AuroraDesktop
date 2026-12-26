# -*- coding: utf-8 -*-
"""Aurora Mouse Battery Taskbar Badge — Native Windows 11-style Taskbar Battery Indicator.

Docks cleanly on the Windows taskbar right-hand side (next to the tray/overflow chevron),
rendering a crisp mouse icon, Windows 11 horizontal green/yellow/red battery icon, and
live percentage from Windows Bluetooth PnP or Logitech G HUB.
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, create_unicode_buffer, sizeof, wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import winreg

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from logitech_hidpp import get_shared_hidpp_manager
from widgets import MENU_QSS, make_apple_font
from win32_utils import (
    get_primary_monitor_rects,
    is_fullscreen_app_on_primary_monitor,
    is_window_below_hwnd,
)

_u32 = ctypes.WinDLL("user32", use_last_error=False)
_u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32.FindWindowW.restype = wintypes.HWND
_u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32.FindWindowExW.restype = wintypes.HWND
_u32.GetWindowRect.argtypes = [wintypes.HWND, POINTER(wintypes.RECT)]
_u32.GetWindowRect.restype = wintypes.BOOL
_u32.IsWindow.argtypes = [wintypes.HWND]
_u32.IsWindow.restype = wintypes.BOOL
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.IsWindowVisible.restype = wintypes.BOOL
_u32.GetForegroundWindow.argtypes = []
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.GetClassNameW.restype = ctypes.c_int
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
_u32.SetWindowPos.restype = wintypes.BOOL
_u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
_u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t

_HWND_TOPMOST = wintypes.HWND(-1)
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WM_MOUSEACTIVATE = 0x0021
_MA_NOACTIVATE = 3


@dataclass(frozen=True)
class MouseBatteryInfo:
    name: str
    percent: int | None
    charging: bool = False
    source: str = ""
    dpi: int | None = None
    report_rate: int | None = None
    is_logitech_hidpp: bool = False


def _is_mouse_name(name_or_key: str) -> bool:
    low = (name_or_key or "").lower()
    return any(
        k in low
        for k in ("mouse", "superlight", "gpro", "proxwireless", "g502", "g304", "g305", "g703", "g903", "鼠标")
    )


def _load_lghub_latest_json(db_path: Path) -> dict | None:
    if not db_path.exists():
        return None
    for target in (db_path, None):
        tmp_path = None
        try:
            if target is None:
                fd, tmp_str = tempfile.mkstemp(prefix="aurora_lghub_", suffix=".db")
                os.close(fd)
                tmp_path = Path(tmp_str)
                shutil.copy2(str(db_path), str(tmp_path))
                for ext in ("-wal", "-shm"):
                    side = Path(str(db_path) + ext)
                    if side.exists():
                        shutil.copy2(str(side), str(tmp_path) + ext)
                use_path = tmp_path
            else:
                use_path = target

            con = sqlite3.connect(f"file:{use_path}?mode=ro", uri=True, timeout=0.6)
            try:
                row = con.execute("SELECT file FROM data ORDER BY _id DESC LIMIT 1").fetchone()
                if row:
                    raw = row[0].decode("utf-8", "ignore") if isinstance(row[0], bytes) else str(row[0])
                    return json.loads(raw)
            finally:
                con.close()
        except Exception:
            pass
        finally:
            if tmp_path is not None:
                for ext in ("", "-wal", "-shm"):
                    try:
                        Path(str(tmp_path) + ext).unlink(missing_ok=True)
                    except Exception:
                        pass
    return None


_LGHUB_CACHE_SIG: tuple[tuple[int, int] | None, tuple[int, int] | None] | None = None
_LGHUB_CACHE_VAL: MouseBatteryInfo | None = None


def _file_sig(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _read_lghub_mouse_battery() -> MouseBatteryInfo | None:
    global _LGHUB_CACHE_SIG, _LGHUB_CACHE_VAL
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return None
    db_path = Path(local_app) / "LGHUB" / "settings.db"
    if not db_path.exists():
        _LGHUB_CACHE_SIG = None
        _LGHUB_CACHE_VAL = None
        return None

    sig = (_file_sig(db_path), _file_sig(Path(str(db_path) + "-wal")))
    if sig == _LGHUB_CACHE_SIG:
        return _LGHUB_CACHE_VAL

    data = _load_lghub_latest_json(db_path)
    if not isinstance(data, dict):
        return None

    known_names: dict[str, str] = {}
    known = data.get("devices/known")
    if isinstance(known, dict):
        for k, v in known.items():
            if isinstance(v, dict):
                known_names[k.lower()] = str(v.get("displayName") or v.get("name") or k)

    found: MouseBatteryInfo | None = None
    for key, val in data.items():
        if not (isinstance(key, str) and key.startswith("battery/") and key.endswith("/percentage")):
            continue
        if not isinstance(val, dict) or "percentage" not in val:
            continue
        dev_slug = key[len("battery/"):-len("/percentage")]
        if not _is_mouse_name(dev_slug):
            continue
        try:
            pct = max(0, min(100, int(round(float(val["percentage"])))))
        except Exception:
            continue
        friendly = known_names.get(dev_slug.lower(), dev_slug)
        found = MouseBatteryInfo(
            name=f"Logitech {friendly}" if "logi" not in friendly.lower() else friendly,
            percent=pct,
            charging=bool(val.get("charging", False)),
            source="G HUB",
        )
        break
    _LGHUB_CACHE_SIG = sig
    _LGHUB_CACHE_VAL = found
    return found


class _DEVPROPKEY(Structure):
    class _GUID(Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_ulong)]

    @classmethod
    def from_str(cls, guid_str: str, pid: int) -> "_DEVPROPKEY":
        u = uuid.UUID(guid_str)
        k = cls()
        k.fmtid.Data1, k.fmtid.Data2, k.fmtid.Data3 = u.fields[0], u.fields[1], u.fields[2]
        tail = u.bytes[8:]
        for i in range(8):
            k.fmtid.Data4[i] = tail[i]
        k.pid = pid
        return k


_DEVPKEY_BT_BATTERY = _DEVPROPKEY.from_str("{104EA319-6EE2-4701-BD47-8DDBF425BBE5}", 2)
_DEVPKEY_FRIENDLY_NAME = _DEVPROPKEY.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)
_DEVPKEY_DEVICE_DESC = _DEVPROPKEY.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 2)


_CFGMGR_CONFIGURED = False


def _get_cfgmgr32():
    global _CFGMGR_CONFIGURED
    cfgmgr = getattr(ctypes.windll, "cfgmgr32", None)
    if cfgmgr is None:
        return None
    if not _CFGMGR_CONFIGURED:
        cfgmgr.CM_Get_Device_ID_List_SizeW.argtypes = [POINTER(wintypes.ULONG), wintypes.LPCWSTR, wintypes.ULONG]
        cfgmgr.CM_Get_Device_ID_List_SizeW.restype = wintypes.ULONG
        cfgmgr.CM_Get_Device_ID_ListW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
        cfgmgr.CM_Get_Device_ID_ListW.restype = wintypes.ULONG
        cfgmgr.CM_Locate_DevNodeW.argtypes = [POINTER(wintypes.DWORD), wintypes.LPCWSTR, wintypes.ULONG]
        cfgmgr.CM_Locate_DevNodeW.restype = wintypes.ULONG
        cfgmgr.CM_Get_DevNode_PropertyW.argtypes = [
            wintypes.DWORD,
            POINTER(_DEVPROPKEY),
            POINTER(wintypes.ULONG),
            ctypes.c_void_p,
            POINTER(wintypes.ULONG),
            wintypes.ULONG,
        ]
        cfgmgr.CM_Get_DevNode_PropertyW.restype = wintypes.ULONG
        _CFGMGR_CONFIGURED = True
    return cfgmgr


def _read_bluetooth_mouse_battery() -> MouseBatteryInfo | None:
    cfgmgr = _get_cfgmgr32()
    if cfgmgr is None:
        return None
    try:
        CM_GETIDLIST_FILTER_PRESENT = 0x00000100
        CM_LOCATE_DEVNODE_NORMAL = 0x00000000
        buf_len = wintypes.ULONG(0)
        if cfgmgr.CM_Get_Device_ID_List_SizeW(byref(buf_len), None, CM_GETIDLIST_FILTER_PRESENT) != 0 or buf_len.value <= 1:
            return None
        buf = create_unicode_buffer(buf_len.value)
        if cfgmgr.CM_Get_Device_ID_ListW(None, buf, buf_len, CM_GETIDLIST_FILTER_PRESENT) != 0:
            return None

        raw_list = ctypes.wstring_at(buf, buf_len.value)
        for inst_id in raw_list.split("\x00"):
            if not inst_id:
                break
            low_id = inst_id.lower()
            if not (low_id.startswith("bthenum\\") or low_id.startswith("bthle\\") or low_id.startswith("bthledevice\\")):
                continue

            devnode = wintypes.DWORD(0)
            if cfgmgr.CM_Locate_DevNodeW(byref(devnode), inst_id, CM_LOCATE_DEVNODE_NORMAL) != 0:
                continue

            prop_type = wintypes.ULONG(0)
            bat_byte = ctypes.c_ubyte(0)
            sz = wintypes.ULONG(sizeof(bat_byte))
            cr = cfgmgr.CM_Get_DevNode_PropertyW(
                devnode, byref(_DEVPKEY_BT_BATTERY), byref(prop_type), byref(bat_byte), byref(sz), 0
            )
            if cr != 0 or int(bat_byte.value) > 100:
                continue

            name = ""
            for key_obj in (_DEVPKEY_FRIENDLY_NAME, _DEVPKEY_DEVICE_DESC):
                nbuf = create_unicode_buffer(260)
                nsz = wintypes.ULONG(sizeof(nbuf))
                if cfgmgr.CM_Get_DevNode_PropertyW(devnode, byref(key_obj), byref(prop_type), nbuf, byref(nsz), 0) == 0:
                    name = nbuf.value.strip()
                    if name:
                        break

            if _is_mouse_name(f"{name} {inst_id}"):
                return MouseBatteryInfo(
                    name=name or "蓝牙鼠标",
                    percent=int(bat_byte.value),
                    charging=False,
                    source="蓝牙",
                )
    except Exception:
        return None
    return None


_HIDPP_BAT_CACHE: tuple[float, MouseBatteryInfo] | None = None
_HIDPP_BAT_CACHE_TTL_SEC = 7200.0


def _read_logitech_hidpp_battery() -> MouseBatteryInfo | None:
    global _HIDPP_BAT_CACHE
    try:
        st = get_shared_hidpp_manager().read_state(force_rescan=False)
        if st.connected and st.battery_percent is not None:
            info = MouseBatteryInfo(
                name=st.name or "Logitech Mouse",
                percent=max(0, min(100, int(st.battery_percent))),
                charging=bool(st.charging),
                source="HID++ 2.0",
                dpi=st.current_dpi,
                report_rate=st.current_report_rate,
                is_logitech_hidpp=True,
            )
            _HIDPP_BAT_CACHE = (time.monotonic(), info)
            return info
    except Exception:
        pass
    # If mouse temporarily entered wireless sleep, retain last native HID++ reading
    if _HIDPP_BAT_CACHE is not None:
        ts, cached = _HIDPP_BAT_CACHE
        if (time.monotonic() - ts) <= _HIDPP_BAT_CACHE_TTL_SEC:
            return cached
        _HIDPP_BAT_CACHE = None
    return None


def read_mouse_battery() -> MouseBatteryInfo:
    """Read live mouse battery: native Logitech HID++ 2.0 first, then Bluetooth PnP, then G HUB."""
    hidpp = _read_logitech_hidpp_battery()
    if hidpp is not None:
        return hidpp
    bt = _read_bluetooth_mouse_battery()
    if bt is not None:
        return bt
    lg = _read_lghub_mouse_battery()
    if lg is not None:
        return lg
    return MouseBatteryInfo(name="无线鼠标", percent=None, charging=False, source="未检测到")


def is_windows_light_taskbar() -> bool:
    """Return True when Windows 11 taskbar uses Light theme (SystemUsesLightTheme == 1)."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            val, _ = winreg.QueryValueEx(k, "SystemUsesLightTheme")
            return bool(int(val))
    except Exception:
        return False


def _get_taskbar_and_notify_rects() -> tuple[QRect | None, QRect | None, bool, int]:
    """Return (tray_rect_logical, notify_rect_logical, tray_visible, tray_hwnd)."""
    screen = QGuiApplication.primaryScreen()
    dpr = max(1.0, float(screen.devicePixelRatio())) if screen else 1.0

    tray = _u32.FindWindowW("Shell_TrayWnd", None)
    if not tray or not _u32.IsWindow(tray):
        return None, None, True, 0

    tray_vis = bool(_u32.IsWindowVisible(tray))
    r_tray = wintypes.RECT()
    tray_rect = None
    if _u32.GetWindowRect(tray, byref(r_tray)) and (r_tray.right > r_tray.left):
        if (r_tray.right - r_tray.left) <= 4 or (r_tray.bottom - r_tray.top) <= 4:
            tray_vis = False
        else:
            mon_rects = get_primary_monitor_rects()
            if mon_rects is not None:
                ml, mt, mr, mb = mon_rects[0]
                if r_tray.top >= mb - 4 or r_tray.bottom <= mt + 4 or r_tray.left >= mr - 4 or r_tray.right <= ml + 4:
                    tray_vis = False
        tray_rect = QRect(
            int(round(r_tray.left / dpr)),
            int(round(r_tray.top / dpr)),
            int(round((r_tray.right - r_tray.left) / dpr)),
            int(round((r_tray.bottom - r_tray.top) / dpr)),
        )

    notify_rect = None
    notify = _u32.FindWindowExW(tray, None, "TrayNotifyWnd", None)
    if notify and _u32.IsWindow(notify):
        r_not = wintypes.RECT()
        if _u32.GetWindowRect(notify, byref(r_not)) and (r_not.right > r_not.left):
            notify_rect = QRect(
                int(round(r_not.left / dpr)),
                int(round(r_not.top / dpr)),
                int(round((r_not.right - r_not.left) / dpr)),
                int(round((r_not.bottom - r_not.top) / dpr)),
            )
    return tray_rect, notify_rect, tray_vis, int(tray)


def _is_foreground_fullscreen(own_hwnds: set[int] | None = None) -> bool:
    """Return True when a fullscreen/borderless game or app covers the primary monitor."""
    return is_fullscreen_app_on_primary_monitor(own_hwnds)


class MouseBatteryTaskbarWidget(QWidget):
    """Native Windows 11-style taskbar mouse battery badge docked left of TrayNotifyWnd."""

    hideRequested = Signal()
    openControlFlyoutRequested = Signal(object)
    openMouseSettingsRequested = Signal()
    batteryUpdated = Signal(object)
    _polled = Signal(object)

    BADGE_W = 86
    BADGE_H = 30

    def __init__(self, is_dark_taskbar_provider=None, parent=None, own_hwnds_provider=None, peer_left_provider=None):
        super().__init__(parent)
        self._is_dark_taskbar_provider = is_dark_taskbar_provider or (lambda: False)
        self._own_hwnds_provider = own_hwnds_provider or (lambda: set())
        self._peer_left_provider = peer_left_provider or (lambda: None)
        self._closed = False
        self._active = False
        self._polling = False
        self._hovered = False
        self._light_mode = is_windows_light_taskbar()
        self._info = MouseBatteryInfo(name="无线鼠标", percent=None, source="检测中")

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFixedSize(self.BADGE_W, self.BADGE_H)
        self.setToolTip("鼠标电量：正在读取...")

        self._polled.connect(self._on_polled)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(30_000)
        self._poll_timer.timeout.connect(self.refresh)

        self._pos_tick_count = 0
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

    def set_battery_info(self, info: MouseBatteryInfo, light_mode: bool | None = None):
        """Inject MouseBatteryInfo directly (useful for tests)."""
        self._info = info
        if light_mode is not None:
            self._light_mode = light_mode
        self.update()

    def refresh(self):
        if self._closed or self._polling:
            return
        self._polling = True

        def _worker():
            try:
                info = read_mouse_battery()
            except Exception:
                info = MouseBatteryInfo(name="无线鼠标", percent=None, source="读取失败")
            if not self._closed:
                try:
                    self._polled.emit(info)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="AuroraMouseBatteryPoll", daemon=True).start()

    def _format_tooltip(self, info: MouseBatteryInfo) -> str:
        if info.percent is not None:
            ch = " · 充电中" if info.charging else ""
            extras: list[str] = []
            if info.dpi:
                extras.append(f"{info.dpi} DPI")
            if info.report_rate:
                extras.append(f"{info.report_rate} Hz")
            ext_str = f" · {' / '.join(extras)}" if extras else ""
            return f"{info.name} ({info.source})：{info.percent}%{ch}{ext_str}\n左键快捷调参 · 右键菜单"
        return f"{info.name}：未检测到电量信息\n左键打开鼠标控制 · 右键菜单"

    def update_live_mouse_metrics(
        self,
        *,
        name: str | None = None,
        percent: int | None = None,
        charging: bool | None = None,
        dpi: int | None = None,
        report_rate: int | None = None,
    ):
        """Sync taskbar badge immediately when DPI/rate/battery changes in the mouse panel or flyout."""
        cur = self._info
        new_info = MouseBatteryInfo(
            name=name or cur.name,
            percent=cur.percent if percent is None else max(0, min(100, int(percent))),
            charging=cur.charging if charging is None else bool(charging),
            source="HID++ 2.0" if (percent is not None or dpi is not None or report_rate is not None) else cur.source,
            dpi=cur.dpi if dpi is None else int(dpi),
            report_rate=cur.report_rate if report_rate is None else int(report_rate),
            is_logitech_hidpp=True if (dpi is not None or report_rate is not None) else cur.is_logitech_hidpp,
        )
        self._info = new_info
        self.setToolTip(self._format_tooltip(new_info))
        self.update()

    def _on_polled(self, info: MouseBatteryInfo):
        self._polling = False
        if self._closed:
            return
        self._info = info
        self.setToolTip(self._format_tooltip(info))
        self.batteryUpdated.emit(info)
        self.update()

    def _collect_own_hwnds(self) -> set[int]:
        own_hwnds = set(self._own_hwnds_provider() or ())
        if self.testAttribute(Qt.WA_WState_Created):
            own_hwnds.add(int(self.winId()))
        return own_hwnds

    def _sync_position_and_visibility(self):
        if self._closed or not self._active:
            return

        tick = self._pos_tick_count
        self._pos_tick_count += 1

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
            x = sg.right() - 320 - self.width()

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

    # ------------------------------------------------------------ interactions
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
        if self._info.percent is not None:
            ch = " · 充电中" if self._info.charging else ""
            status_txt = f"🖱️ {self._info.name} · {self._info.percent}%{ch}"
        else:
            status_txt = f"🖱️ {self._info.name} · 未连接"
        act_status = menu.addAction(status_txt)
        act_status.setEnabled(False)
        if self._info.dpi or self._info.report_rate:
            parts = []
            if self._info.dpi:
                parts.append(f"{self._info.dpi} DPI")
            if self._info.report_rate:
                parts.append(f"{self._info.report_rate} Hz")
            act_hw = menu.addAction(f"⚡ {' · '.join(parts)} ({self._info.source or 'HID++ 2.0'})")
            act_hw.setEnabled(False)
        menu.addSeparator()
        act_open_ctrl = menu.addAction("🎯 打开罗技鼠标控制面板 (DPI / 回报率)...")
        act_refresh = menu.addAction("🔄 立即刷新鼠标电量")
        menu.addSeparator()
        act_hide = menu.addAction("隐藏任务栏鼠标电量")

        chosen = menu.exec(event.globalPos())
        if chosen == act_open_ctrl:
            self.openMouseSettingsRequested.emit()
        elif chosen == act_refresh:
            self.refresh()
        elif chosen == act_hide:
            self.hideRequested.emit()

    # --------------------------------------------------------------- painting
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

        # 1. Mouse silhouette on left (x=8..19, y=8..22)
        painter.save()
        mx, my = 13.5, 15.0
        painter.setPen(QPen(fg, 1.35))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(mx - 4.6, my - 6.8, 9.2, 13.6), 4.6, 4.6)
        painter.drawLine(QPointF(mx, my - 4.4), QPointF(mx, my - 1.5))
        painter.restore()

        # 2. Windows 11 horizontal battery icon (x=23..46, y=9..21)
        bx, by, bw, bh = 23.0, 9.5, 20.5, 11.0
        pct = self._info.percent
        if pct is not None:
            pct_c = max(0, min(100, int(pct)))
            if pct_c >= 40:
                fill_col = QColor("#16a34a") if light else QColor("#22c55e")
            elif pct_c >= 20:
                fill_col = QColor("#d97706") if light else QColor("#facc15")
            else:
                fill_col = QColor("#dc2626") if light else QColor("#f87171")

            inner_w = max(2.0, (bw - 4.0) * (pct_c / 100.0)) if pct_c > 0 else 0.0
            if inner_w > 0.0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(fill_col)
                painter.drawRoundedRect(QRectF(bx + 2.0, by + 2.0, inner_w, bh - 4.0), 1.4, 1.4)

        # Battery outline & terminal nub
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(fg, 1.35))
        painter.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(bx + bw + 0.6, by + 3.2, 2.0, 4.6), 0.9, 0.9)

        if self._info.charging:
            cx, cy = bx + bw / 2.0, by + bh / 2.0
            bolt = QPolygonF([
                QPointF(cx + 0.6, cy - 3.8),
                QPointF(cx - 2.2, cy + 0.4),
                QPointF(cx - 0.1, cy + 0.4),
                QPointF(cx - 1.0, cy + 3.8),
                QPointF(cx + 2.2, cy - 0.4),
                QPointF(cx + 0.2, cy - 0.4),
            ])
            painter.setPen(QPen(QColor("#ffffff") if not light else QColor("#18181b"), 0.7))
            painter.setBrush(fg)
            painter.drawPolygon(bolt)

        # 3. Percentage text on right (matches Windows 11 taskbar clock weight)
        txt = f"{pct}%" if pct is not None else "--%"
        font = make_apple_font(12, QFont.DemiBold, 0.0)
        painter.setFont(font)
        painter.setPen(fg)
        painter.drawText(QRectF(47.0, 0.0, self.width() - 50.0, float(self.height())), Qt.AlignLeft | Qt.AlignVCenter, txt)


MouseBatteryTray = MouseBatteryTaskbarWidget
