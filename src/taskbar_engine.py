import ctypes
from ctypes import wintypes
import hashlib
import mmap
import shutil
import struct
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from paths import ASSETS_DIR, DATA_ROOT
from widgets import MENU_QSS
from win32_utils import (
    ACCENT_POLICY,
    MONITOR_DEFAULTTONEAREST,
    WCA_ACCENT_POLICY,
    WINDOWCOMPOSITIONATTRIBDATA,
    get_maximized_app_monitors,
    is_fullscreen_app_on_primary_monitor,
    user32,
)

ACCENT_DISABLED = 0
ACCENT_ENABLE_TRANSPARENTGRADIENT = 2
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# {D4E8A9B2-71F3-4C6D-9A2E-8B5F1C3D4E61} (v4 per-monitor TAP)
CLSID_AURORA_TAP = GUID(
    0xD4E8A9B2,
    0x71F3,
    0x4C6D,
    (ctypes.c_ubyte * 8)(0x9A, 0x2E, 0x8B, 0x5F, 0x1C, 0x3D, 0x4E, 0x61),
)

# Mode IDs matching AuroraTaskbarTAP.cpp:
# 0 = Clear (0.0 opacity), 1 = Airy Glass (0.32), 2 = Deep Aurora Glass (0.68), 3 = System Default
TASKBAR_MODES: dict[str, tuple[str, int]] = {
    "clear": ("💎 全透明纯净无底色 (Clear · 默认)", 0),
    "acrylic_clear": ("✨ 轻透微雾毛玻璃 (Airy Glass)", 1),
    "aurora_glass": ("🌌 深邃极光暗夜底栏 (Deep Glass)", 2),
    "normal": ("⬛ 恢复系统默认任务栏 (System Default)", 3),
}

SHARED_MEM_NAME = "Local\\AuroraTaskbarSharedState_v2"
SHARED_MEM_MAX_ENTRIES = 16
SHARED_MEM_HEADER_SIZE = 16
SHARED_MEM_ENTRY_SIZE = 16
SHARED_MEM_SIZE = SHARED_MEM_HEADER_SIZE + SHARED_MEM_MAX_ENTRIES * SHARED_MEM_ENTRY_SIZE
PERSISTENT_TAP_DLL = DATA_ROOT / "cache" / "AuroraTaskbarTAP_v4.dll"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_tray_windows() -> tuple[tuple[int, int, bool], ...]:
    """Return tuple of (hwnd, hmon, is_primary) for all visible taskbar windows."""
    windows: list[tuple[int, int, bool]] = []
    primary = user32.FindWindowW("Shell_TrayWnd", None)
    if primary and user32.IsWindow(primary) and user32.IsWindowVisible(primary):
        hmon = int(user32.MonitorFromWindow(primary, MONITOR_DEFAULTTONEAREST) or 0)
        windows.append((int(primary), hmon, True))

    sec = None
    while True:
        sec = user32.FindWindowExW(None, sec, "Shell_SecondaryTrayWnd", None)
        if not sec:
            break
        if user32.IsWindow(sec) and user32.IsWindowVisible(sec):
            hmon = int(user32.MonitorFromWindow(sec, MONITOR_DEFAULTTONEAREST) or 0)
            windows.append((int(sec), hmon, False))
    return tuple(windows)


def _collect_tray_hwnds() -> tuple[int, ...]:
    return tuple(hwnd for hwnd, _hmon, _is_primary in _collect_tray_windows())


def _set_hwnd_accent(hwnd: int, state: int, flags: int = 0, color: int = 0):
    if not (hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd)):
        return
    accent = ACCENT_POLICY()
    accent.AccentState = state
    accent.AccentFlags = flags
    accent.GradientColor = color
    accent.AnimationId = 0

    data = WINDOWCOMPOSITIONATTRIBDATA()
    data.Attrib = WCA_ACCENT_POLICY
    data.pvData = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
    data.cbData = ctypes.sizeof(accent)
    user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))


def _set_tray_accent(state: int, flags: int = 0, color: int = 0):
    for hwnd in _collect_tray_hwnds():
        _set_hwnd_accent(hwnd, state, flags, color)


_backdrop_lock = threading.Lock()
_pending_backdrops: dict[int, tuple[str, bool]] = {}
_backdrop_worker_running = False


def _backdrop_worker():
    global _backdrop_worker_running
    while True:
        with _backdrop_lock:
            if not _pending_backdrops:
                _backdrop_worker_running = False
                return
            batch = list(_pending_backdrops.items())
            _pending_backdrops.clear()
        for hwnd, (mode_key, force_reset_blur) in batch:
            if mode_key in ("normal", "max_frosted"):
                _set_hwnd_accent(hwnd, ACCENT_DISABLED, 0, 0x00000000)
            else:
                if force_reset_blur:
                    _set_hwnd_accent(hwnd, ACCENT_DISABLED, 0, 0x00000000)
                _set_hwnd_accent(hwnd, ACCENT_ENABLE_TRANSPARENTGRADIENT, 2, 0x00000000)


def apply_win32_taskbar_backdrops(
    hwnd_modes: tuple[tuple[int, str], ...] | list[tuple[int, str]],
    force_reset_blur: bool = False,
):
    """Asynchronously apply per-HWND Win32 taskbar backdrop without blocking the UI thread."""
    global _backdrop_worker_running
    if not hwnd_modes:
        return
    with _backdrop_lock:
        for hwnd, mode_key in hwnd_modes:
            prev = _pending_backdrops.get(hwnd)
            reset_flag = bool(force_reset_blur) or (prev is not None and prev[1])
            _pending_backdrops[hwnd] = (mode_key, reset_flag)
        if not _backdrop_worker_running:
            _backdrop_worker_running = True
            threading.Thread(target=_backdrop_worker, name="AuroraTaskbarBackdrop", daemon=True).start()


def apply_win32_taskbar_backdrop(mode_key: str, force_reset_blur: bool = False):
    """Apply the same Win32 taskbar backdrop to all visible taskbar windows."""
    hwnd_modes = tuple((hwnd, mode_key) for hwnd in _collect_tray_hwnds())
    apply_win32_taskbar_backdrops(hwnd_modes, force_reset_blur=force_reset_blur)


def import_existing_ttb_config() -> dict:
    return {
        "enabled": True,
        "mode": "clear",
        "show_line": False,
        "max_win_acrylic": True,
        "per_monitor_max": True,
    }


def _get_explorer_taskbar_pid() -> int:
    tray = user32.FindWindowW("Shell_TrayWnd", None)
    if not tray:
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(tray, ctypes.byref(pid))
    return int(pid.value)


class TaskbarTransparencyEngine(QObject):
    """100% Self-Contained Native Windows 11 Per-Monitor Taskbar XAML Transparency Engine!
    Uses our bundled AuroraTaskbarTAP.dll via Windows.UI.Xaml!InitializeXamlDiagnosticsEx.
    Zero external dependency on TranslucentTB or Rainmeter!
    """
    configChanged = Signal()

    def __init__(self, tb_cfg: dict, parent=None, own_hwnds_provider=None):
        super().__init__(parent)
        self.cfg = tb_cfg
        if self.cfg.get("mode") not in TASKBAR_MODES:
            self.cfg["mode"] = "clear"
        self.cfg.setdefault("max_win_acrylic", True)
        self.cfg.setdefault("per_monitor_max", True)
        self._own_hwnds_provider = own_hwnds_provider or (lambda: set())

        self._version = (int(time.time() * 1000) & 0x7FFFFFFF) or 1
        self._shm: mmap.mmap | None = None
        self._injected_pid = 0
        self._last_inject_attempt = 0.0
        self._display_pause_until = 0.0
        self._last_shared_modes: tuple[tuple[int, str], ...] | None = None
        self._last_win32_modes: dict[int, str] = {}
        self._maximized_monitors: set[int] = set()
        self._maximized_active = False

        self._ensure_persistent_tap_dll()
        self._init_shared_memory()
        self.apply_all(force_reset_blur=True)

        # Maintain Win32 backdrop + re-attach TAP DLL if Explorer restarts
        self._guard_timer = QTimer(self)
        self._guard_timer.setInterval(1500)
        self._guard_timer.timeout.connect(self._check_explorer_alive)
        self._guard_timer.start()

        # Fast 220ms watcher for per-monitor window maximize / restore transitions (~0.08ms per poll)
        self._max_timer = QTimer(self)
        self._max_timer.setInterval(220)
        self._max_timer.timeout.connect(self._poll_maximized_window)
        self._max_timer.start()

    def _detect_maximized_monitors(self) -> set[int]:
        if not self.cfg.get("enabled", True) or not self.cfg.get("max_win_acrylic", False):
            return set()
        if self.cfg.get("mode") == "normal":
            return set()
        return get_maximized_app_monitors(self._own_hwnds_provider())

    def _compute_tray_modes(
        self,
        tray_windows: tuple[tuple[int, int, bool], ...],
        maximized_monitors: set[int],
    ) -> tuple[tuple[int, str], ...]:
        if not self.cfg.get("enabled", True):
            return tuple((hwnd, "normal") for hwnd, _hmon, _is_primary in tray_windows)

        base = self.cfg.get("mode", "clear")
        if base == "normal" or not self.cfg.get("max_win_acrylic", False):
            return tuple((hwnd, base) for hwnd, _hmon, _is_primary in tray_windows)

        per_monitor = bool(self.cfg.get("per_monitor_max", True))
        if not per_monitor:
            primary_max = any(
                is_primary and hmon and (hmon in maximized_monitors)
                for _hwnd, hmon, is_primary in tray_windows
            )
            eff = "max_frosted" if primary_max else base
            return tuple((hwnd, eff) for hwnd, _hmon, _is_primary in tray_windows)

        result: list[tuple[int, str]] = []
        for hwnd, hmon, _is_primary in tray_windows:
            eff = "max_frosted" if (hmon and hmon in maximized_monitors) else base
            result.append((hwnd, eff))
        return tuple(result)

    def _effective_mode_key(self) -> str:
        """Return effective mode key for the primary taskbar (used by primary-tray widgets)."""
        if not self.cfg.get("enabled", True):
            return "normal"
        base = self.cfg.get("mode", "clear")
        if base != "normal" and self.cfg.get("max_win_acrylic", False) and self._maximized_active:
            return "max_frosted"
        return base

    def pause_for_display_change(self, seconds: float = 2.2):
        """Suspend Win32 taskbar DWM calls while Windows switches/unplugs monitors."""
        self._display_pause_until = max(self._display_pause_until, time.monotonic() + seconds)
        self._last_shared_modes = None
        self._last_win32_modes.clear()

    def _is_display_paused(self) -> bool:
        return time.monotonic() < self._display_pause_until

    def _sync_taskbars(self, force_all: bool = False, force_reset_blur: bool = False):
        tray_windows = _collect_tray_windows()
        now_monitors = self._detect_maximized_monitors()
        tray_modes = self._compute_tray_modes(tray_windows, now_monitors)

        primary_hwnd = 0
        primary_max = False
        for hwnd, hmon, is_primary in tray_windows:
            if is_primary:
                primary_hwnd = hwnd
                primary_max = bool(hmon and hmon in now_monitors)
                break

        self._maximized_monitors = now_monitors
        self._maximized_active = primary_max

        primary_fullscreen = is_fullscreen_app_on_primary_monitor(self._own_hwnds_provider())

        # Prune destroyed taskbar HWNDs from Win32 cache
        live_hwnds = {hwnd for hwnd, _mode in tray_modes}
        for stale in list(self._last_win32_modes.keys()):
            if stale not in live_hwnds:
                del self._last_win32_modes[stale]

        win32_updates: list[tuple[int, str]] = []
        for hwnd, mode_key in tray_modes:
            if primary_fullscreen and hwnd == primary_hwnd:
                # Never poke primary Shell_TrayWnd while a fullscreen app/game covers primary monitor
                continue
            if force_all or self._last_win32_modes.get(hwnd) != mode_key:
                win32_updates.append((hwnd, mode_key))
                self._last_win32_modes[hwnd] = mode_key

        if win32_updates:
            apply_win32_taskbar_backdrops(win32_updates, force_reset_blur=force_reset_blur)

        if force_all or tray_modes != self._last_shared_modes:
            self._last_shared_modes = tray_modes
            self._write_shared_state(tray_modes)

    def _poll_maximized_window(self):
        if self._is_display_paused():
            return
        self._sync_taskbars(force_all=False, force_reset_blur=False)

    def _ensure_persistent_tap_dll(self):
        bundled = ASSETS_DIR / "AuroraTaskbarTAP.dll"
        if bundled.exists():
            try:
                PERSISTENT_TAP_DLL.parent.mkdir(parents=True, exist_ok=True)
                for stale in PERSISTENT_TAP_DLL.parent.glob("AuroraTaskbarTAP*.dll"):
                    if stale.name != PERSISTENT_TAP_DLL.name:
                        try:
                            stale.unlink()
                        except OSError:
                            pass
                needs_copy = not PERSISTENT_TAP_DLL.exists() or (
                    _file_sha256(bundled) != _file_sha256(PERSISTENT_TAP_DLL)
                )
                if needs_copy:
                    shutil.copy2(str(bundled), str(PERSISTENT_TAP_DLL))
                    subprocess.run(
                        ["icacls", str(PERSISTENT_TAP_DLL.parent), "/grant", "*S-1-15-2-1:(OI)(CI)(RX)", "/grant", "*S-1-1-0:(OI)(CI)(RX)"],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=False,
                    )
                    subprocess.run(
                        ["icacls", str(PERSISTENT_TAP_DLL), "/grant", "*S-1-15-2-1:(RX)", "/grant", "*S-1-1-0:(RX)"],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=False,
                    )
            except OSError:
                # Already loaded in explorer.exe — existing DLL on disk is active and valid!
                pass

    def _init_shared_memory(self):
        try:
            self._shm = mmap.mmap(-1, SHARED_MEM_SIZE, tagname=SHARED_MEM_NAME, access=mmap.ACCESS_WRITE)
        except Exception:
            self._shm = None

    def _mode_key_to_int(self, mode_key: str) -> int:
        if mode_key == "max_frosted":
            return 3
        return TASKBAR_MODES.get(mode_key, TASKBAR_MODES["clear"])[1]

    def _write_shared_state(self, tray_modes: tuple[tuple[int, str], ...] | None = None):
        if not self._shm:
            self._init_shared_memory()
        if not self._shm:
            return
        if tray_modes is None:
            tray_modes = self._last_shared_modes
        if tray_modes is None:
            tray_windows = _collect_tray_windows()
            tray_modes = self._compute_tray_modes(tray_windows, self._maximized_monitors)

        enabled = bool(self.cfg.get("enabled", True))
        base_key = self.cfg.get("mode", "clear")
        default_mode_int = 3 if not enabled else self._mode_key_to_int(base_key)
        show_line = 1 if self.cfg.get("show_line", False) else 0

        clipped = tray_modes[:SHARED_MEM_MAX_ENTRIES]
        entry_count = len(clipped)

        payload = bytearray(SHARED_MEM_SIZE - 4)
        struct.pack_into("<III", payload, 0, default_mode_int, show_line, entry_count)
        offset = SHARED_MEM_HEADER_SIZE - 4
        for hwnd, eff_mode in clipped:
            struct.pack_into("<QII", payload, offset, int(hwnd) & 0xFFFFFFFFFFFFFFFF, self._mode_key_to_int(eff_mode), 0)
            offset += SHARED_MEM_ENTRY_SIZE

        # Write payload bytes [4..272) first, then bump version at offset 0 so reader sees a consistent snapshot
        self._version = ((self._version + 1) & 0x7FFFFFFF) or 1
        self._shm.seek(4)
        self._shm.write(payload)
        self._shm.seek(0)
        self._shm.write(struct.pack("<I", self._version))
        self._shm.flush()

    def _inject_tap_into_explorer(self) -> bool:
        if not PERSISTENT_TAP_DLL.exists():
            return False
        pid = _get_explorer_taskbar_pid()
        if pid <= 0:
            return False
        if pid == self._injected_pid:
            return True
        now = time.monotonic()
        if now - self._last_inject_attempt < 4.0:
            return False
        self._last_inject_attempt = now

        try:
            wux = ctypes.WinDLL("Windows.UI.Xaml.dll")
            init_fn = wux.InitializeXamlDiagnosticsEx
            init_fn.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                GUID,
                wintypes.LPCWSTR,
            ]
            init_fn.restype = ctypes.c_long

            dll_str = str(PERSISTENT_TAP_DLL)
            for idx in range(1, 12):
                conn = f"VisualDiagConnection{idx}"
                hr = init_fn(conn, pid, None, dll_str, CLSID_AURORA_TAP, None)
                if hr == 0:
                    self._injected_pid = pid
                    return True
        except Exception:
            pass
        return False

    def _check_explorer_alive(self):
        if not self.cfg.get("enabled", True) or self._is_display_paused():
            return
        self._sync_taskbars(force_all=False, force_reset_blur=False)
        pid = _get_explorer_taskbar_pid()
        if pid > 0 and pid != self._injected_pid:
            self._write_shared_state()
            self._inject_tap_into_explorer()

    def apply_all(self, force_reset_blur: bool = True):
        if self._is_display_paused():
            return
        self._sync_taskbars(force_all=True, force_reset_blur=force_reset_blur)
        if self.cfg.get("enabled", True):
            self._inject_tap_into_explorer()

    def shutdown_restore(self):
        """Stop background timers and release shared memory handle on exit."""
        self._guard_timer.stop()
        self._max_timer.stop()
        if self._shm is not None:
            try:
                self._shm.close()
            except Exception:
                pass
            self._shm = None

    def build_taskbar_menu(self, parent_menu: QMenu) -> QMenu:
        tb_menu = parent_menu.addMenu("🖥️ 自研任务栏透明引擎 (无需 TranslucentTB)")
        tb_menu.setStyleSheet(MENU_QSS)

        cur_mode = self.cfg.get("mode", "clear")
        grp = QActionGroup(tb_menu)
        for m_key, (m_label, _) in TASKBAR_MODES.items():
            a = tb_menu.addAction(m_label)
            a.setCheckable(True)
            a.setChecked(m_key == cur_mode)
            grp.addAction(a)
            a.triggered.connect(lambda checked=False, k=m_key: self._set_mode(k))

        tb_menu.addSeparator()
        act_max = tb_menu.addAction("窗口最大化时自动切换深色毛玻璃")
        act_max.setCheckable(True)
        act_max.setChecked(bool(self.cfg.get("max_win_acrylic", False)))
        act_max.toggled.connect(self._set_max_win_acrylic)

        act_per_mon = tb_menu.addAction("多屏独立判定任务栏透明 (主副屏互不影响)")
        act_per_mon.setCheckable(True)
        act_per_mon.setChecked(bool(self.cfg.get("per_monitor_max", True)))
        act_per_mon.toggled.connect(self._set_per_monitor_max)

        act_line = tb_menu.addAction("保留任务栏顶部 1px 分割细线")
        act_line.setCheckable(True)
        act_line.setChecked(bool(self.cfg.get("show_line", False)))
        act_line.toggled.connect(self._set_show_line)

        return tb_menu

    def _set_mode(self, mode_key: str):
        self.cfg["mode"] = mode_key
        self.apply_all()
        self.configChanged.emit()

    def _set_max_win_acrylic(self, val: bool):
        self.cfg["max_win_acrylic"] = bool(val)
        self.apply_all()
        self.configChanged.emit()

    def _set_per_monitor_max(self, val: bool):
        self.cfg["per_monitor_max"] = bool(val)
        self.apply_all()
        self.configChanged.emit()

    def _set_show_line(self, val: bool):
        self.cfg["show_line"] = val
        self._write_shared_state()
        self.configChanged.emit()
