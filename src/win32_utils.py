import ctypes
from ctypes import wintypes
import gc
import threading
import time
from PySide6.QtCore import QObject, Signal, QTimer

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.windll.kernel32
oleacc = ctypes.windll.oleacc
psapi = ctypes.windll.psapi
shell32 = ctypes.windll.shell32

# 64-bit safe types
LRESULT = ctypes.c_ssize_t
LONG_PTR = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

# Constants
GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8

WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000

WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_LAYERED = 0x00080000
LWA_ALPHA = 0x00000002
GW_OWNER = 4
GW_HWNDNEXT = 2
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2
MONITORINFOF_PRIMARY = 1

QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

HWND_BOTTOM = wintypes.HWND(1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_NOCOPYBITS = 0x0100
SWP_NOSENDCHANGING = 0x0400

WM_WINDOWPOSCHANGING = 0x0046
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WM_SYSCOMMAND = 0x0112
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_DISPLAYCHANGE = 0x007E
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMPOWERSTATUSCHANGE = 0x000A
PBT_APMRESUMEAUTOMATIC = 0x0012
SC_MINIMIZE = 0xF020
SHELL_TOGGLE_DESKTOP_ICONS_CMD = 0x7402

WS_EX_APPWINDOW = 0x00040000
WS_EX_TRANSPARENT = 0x00000020

DWMWA_CLOAKED = 14
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_TRANSITIONS_FORCEDISABLED = 3

WCA_ACCENT_POLICY = 19
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_QUIT = 0x0012
WM_LBUTTONDOWN = 0x0201
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
SM_CXDOUBLECLK = 36
SM_CYDOUBLECLK = 37
GA_ROOT = 2

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
VK_OEM_3 = 0xC0  # '~' / '`' key
VK_S = 0x53      # 'S' key

SPECIAL_VK_MAP: dict[str, int] = {
    "`": 0xC0,
    "~": 0xC0,
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "insert": 0x2D,
    "delete": 0x2E,
}
for _i in range(1, 13):
    SPECIAL_VK_MAP[f"f{_i}"] = 0x70 + (_i - 1)


def parse_hotkey_spec(spec: str) -> tuple[int, int] | None:
    """Parse a hotkey string like 'Alt+S', 'Ctrl+Shift+Space', 'Alt+~' into (win32_mods, vk)."""
    if not spec or not spec.strip():
        return None
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_token = ""
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "alt":
            mods |= MOD_ALT
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("win", "meta", "super"):
            mods |= MOD_WIN
        else:
            key_token = p

    if not key_token:
        return None

    low_k = key_token.lower()
    vk = 0
    if low_k in SPECIAL_VK_MAP:
        vk = SPECIAL_VK_MAP[low_k]
    elif len(key_token) == 1 and "a" <= low_k <= "z":
        vk = ord(low_k.upper())
    elif len(key_token) == 1 and "0" <= low_k <= "9":
        vk = ord(low_k)

    if vk == 0:
        return None
    # Require at least one modifier unless it's a function key F1..F12
    if mods == 0 and not (0x70 <= vk <= 0x7B):
        return None
    return mods, vk


def format_hotkey_label(spec: str) -> str:
    """Human-friendly display string, e.g. 'Alt+~' -> 'Alt + ~'."""
    if not spec or not spec.strip():
        return "未设置"
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    pretty = []
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            pretty.append("Ctrl")
        elif low == "alt":
            pretty.append("Alt")
        elif low == "shift":
            pretty.append("Shift")
        elif low in ("win", "meta", "super"):
            pretty.append("Win")
        elif low in ("`", "~"):
            pretty.append("~")
        elif low == "space":
            pretty.append("Space")
        else:
            pretty.append(p.upper() if len(p) <= 3 else p.capitalize())
    return " + ".join(pretty)


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint32),
        ("AnimationId", ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attrib", ctypes.c_int),
        ("pvData", ctypes.c_void_p),
        ("cbData", ctypes.c_size_t),
    ]


class WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("hwndInsertAfter", wintypes.HWND),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("cy", ctypes.c_int),
        ("flags", wintypes.UINT),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


# Configure ctypes signatures properly for 64-bit Windows
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND

user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND

user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL

user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL

user32.BeginDeferWindowPos.argtypes = [ctypes.c_int]
user32.BeginDeferWindowPos.restype = wintypes.HANDLE

user32.DeferWindowPos.argtypes = [
    wintypes.HANDLE, wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]
user32.DeferWindowPos.restype = wintypes.HANDLE

user32.EndDeferWindowPos.argtypes = [wintypes.HANDLE]
user32.EndDeferWindowPos.restype = wintypes.BOOL

user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = LONG_PTR

user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
user32.SetWindowLongPtrW.restype = LONG_PTR

user32.SetWindowCompositionAttribute.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
user32.SetWindowCompositionAttribute.restype = wintypes.BOOL

dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long

dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL

user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long

user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int

user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND

user32.GetLayeredWindowAttributes.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.COLORREF),
    ctypes.POINTER(wintypes.BYTE),
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetLayeredWindowAttributes.restype = wintypes.BOOL

user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR

user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
shell32.SHQueryUserNotificationState.restype = ctypes.c_long

user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK

user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT

user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL

user32.GetDoubleClickTime.argtypes = []
user32.GetDoubleClickTime.restype = wintypes.UINT

user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL

user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT

user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL

user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL

user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT

user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
user32.AllowSetForegroundWindow.restype = wintypes.BOOL

user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
user32.GetThreadDesktop.restype = wintypes.HANDLE

user32.GetUserObjectInformationW.argtypes = [
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
]
user32.GetUserObjectInformationW.restype = wintypes.BOOL

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

HWND_BROADCAST = wintypes.HWND(0xFFFF)
ASFW_ANY = 0xFFFFFFFF
UOI_NAME = 2
WM_AURORA_SHOW = user32.RegisterWindowMessageW("AuroraDesktop_ShowAllCards_v1")
WM_AURORA_OPEN_PANEL = user32.RegisterWindowMessageW("AuroraDesktop_OpenMainPanel_v1")


def get_current_desktop_name() -> str:
    tid = kernel32.GetCurrentThreadId()
    hdesk = user32.GetThreadDesktop(tid)
    if not hdesk:
        return "Default"
    buf = ctypes.create_unicode_buffer(128)
    needed = wintypes.DWORD(0)
    if user32.GetUserObjectInformationW(hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
        return buf.value or "Default"
    return "Default"


def get_window_class(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    length = user32.GetClassNameW(hwnd, buf, 256)
    return buf.value if length > 0 else ""


def find_desktop_shell_host() -> tuple[int, int, int]:
    """Return (host_hwnd, defview_hwnd, listview_hwnd) for Windows Desktop."""
    progman = user32.FindWindowW("Progman", None)
    defview = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None) if progman else 0
    host = progman

    if not defview:
        worker = None
        while True:
            worker = user32.FindWindowExW(None, worker, "WorkerW", None)
            if not worker:
                break
            dv = user32.FindWindowExW(worker, None, "SHELLDLL_DefView", None)
            if dv:
                defview = dv
                host = worker
                break

    listview = user32.FindWindowExW(defview, None, "SysListView32", None) if defview else 0
    return (host or 0, defview or 0, listview or 0)


def are_system_desktop_icons_visible() -> bool:
    """Return True if Windows native desktop icons (SysListView32) are currently shown."""
    _, _, listview = find_desktop_shell_host()
    if not listview:
        return True
    return bool(user32.IsWindowVisible(listview))


def set_system_desktop_icons_visible(visible: bool) -> bool:
    """Idempotently show or hide Windows native desktop icons without touching any files."""
    _, defview, listview = find_desktop_shell_host()
    if not defview or not listview:
        return False
    cur = bool(user32.IsWindowVisible(listview))
    if cur != bool(visible):
        user32.SendMessageW(defview, WM_COMMAND, SHELL_TOGGLE_DESKTOP_ICONS_CMD, 0)
    return bool(user32.IsWindowVisible(listview)) == bool(visible)


_IGNORED_MAX_CLASSES = {
    "Progman",
    "WorkerW",
    "SHELLDLL_DefView",
    "SysListView32",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "XamlExplorerHostIslandWindow",
    "CEF-OSC-WIDGET",
    "DummyDWMListenerWindow",
    "EdgeUiInputTopWndClass",
    "RainmeterMeterWindow",
}


def get_maximized_app_monitors(own_hwnds: set[int] | None = None) -> set[int]:
    """Return the set of HMONITOR handles that currently have a real, visible, uncloaked
    maximized app window in front of the desktop.

    Walks top-to-bottom Z-order via EnumWindows and stops immediately upon reaching the
    Desktop Shell Host (Progman/WorkerW), so pressing Win+D (Show Desktop) immediately
    returns an empty set and restores crystal-clear taskbars on all monitors. Also filters
    out gaming/recording overlays (e.g. NVIDIA GeForce Overlay), transparent layered hosts,
    and cloaked UWP apps.
    """
    skip = own_hwnds or set()
    host_hwnd, defview_hwnd, listview_hwnd = find_desktop_shell_host()
    desktop_barrier = {h for h in (host_hwnd, defview_hwnd, listview_hwnd) if h}
    monitors: set[int] = set()

    def _enum_cb(hwnd, _lparam):
        if not hwnd:
            return True
        # Z-order barrier: anything below the desktop wallpaper/icon host is hidden behind Win+D!
        if hwnd in desktop_barrier:
            return False
        if hwnd in skip:
            return True
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or not user32.IsZoomed(hwnd):
            return True

        cls = get_window_class(hwnd)
        if not cls or cls in _IGNORED_MAX_CLASSES:
            return True

        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_APPWINDOW):
            return True
        if (ex & WS_EX_NOACTIVATE) or (ex & WS_EX_TRANSPARENT):
            return True

        # Skip owned popup/helper windows that aren't explicit taskbar app windows
        if user32.GetWindow(hwnd, GW_OWNER) and not (ex & WS_EX_APPWINDOW):
            return True

        # Real maximized app windows carry standard frame/menu styles; raw popup overlays do not
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        if (style & (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU)) == 0:
            return True

        if user32.GetWindowTextLengthW(hwnd) <= 0:
            return True

        # Skip transparent/invisible WS_EX_LAYERED windows
        if ex & WS_EX_LAYERED:
            cr = wintypes.COLORREF(0)
            alpha = wintypes.BYTE(255)
            lwa_flags = wintypes.DWORD(0)
            if user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(cr), ctypes.byref(alpha), ctypes.byref(lwa_flags)):
                if (lwa_flags.value & LWA_ALPHA) and alpha.value < 120:
                    return True

        cloaked = ctypes.c_int(0)
        hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if hr == 0 and cloaked.value != 0:
            return True

        rc = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            if (rc.right - rc.left) < 600 or (rc.bottom - rc.top) < 400:
                return True

        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if hmon:
            monitors.add(int(hmon))
        return True

    cb = WNDENUMPROC(_enum_cb)
    user32.EnumWindows(cb, 0)
    return monitors


def has_maximized_app_window(own_hwnds: set[int] | None = None) -> bool:
    """Return True when a real, visible, uncloaked app window is maximized on the primary monitor."""
    monitors = get_maximized_app_monitors(own_hwnds)
    if not monitors:
        return False
    primary = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    if primary and int(primary) in monitors:
        return True
    for hmon in monitors:
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)) and (mi.dwFlags & MONITORINFOF_PRIMARY):
            return True
    return False


_IGNORED_FULLSCREEN_CLASSES = _IGNORED_MAX_CLASSES | {
    "TopLevelWindowForOverflowXamlIsland",
    "NotifyIconOverflowWindow",
    "TaskListThumbnailWnd",
    "Shell_InputSwitchTopLevelWindow",
    "IME",
    "MSCTFIME UI",
}


def is_rect_covering_monitor(
    win_rect: tuple[int, int, int, int],
    mon_rect: tuple[int, int, int, int],
    tolerance: int = 2,
) -> bool:
    """Return True iff non-empty `win_rect` covers all edges of `mon_rect` within `tolerance` pixels."""
    wl, wt, wr, wb = win_rect
    ml, mt, mr, mb = mon_rect
    if wr <= wl or wb <= wt or mr <= ml or mb <= mt:
        return False
    return (
        wl <= ml + tolerance
        and wt <= mt + tolerance
        and wr >= mr - tolerance
        and wb >= mb - tolerance
    )


def is_taskbar_autohide_work_area(
    mon_rect: tuple[int, int, int, int],
    work_rect: tuple[int, int, int, int],
    tolerance: int = 4,
) -> bool:
    """Return True when primary monitor work area nearly equals full monitor bounds (auto-hide taskbar)."""
    ml, mt, mr, mb = mon_rect
    wl, wt, wr, wb = work_rect
    return (
        abs(wl - ml) <= tolerance
        and abs(wt - mt) <= tolerance
        and abs(wr - mr) <= tolerance
        and abs(wb - mb) <= tolerance
    )


def get_primary_monitor_rects() -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]] | None:
    """Return (rcMonitor, rcWork) in raw physical pixels for the primary monitor."""
    hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    if not hmon:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    rm = mi.rcMonitor
    rw = mi.rcWork
    return (rm.left, rm.top, rm.right, rm.bottom), (rw.left, rw.top, rw.right, rw.bottom)


def is_window_below_hwnd(hwnd: int, reference_hwnd: int, max_steps: int = 64) -> bool:
    """Return True if `hwnd` sits strictly below `reference_hwnd` in the Win32 Z-order."""
    if not hwnd or not reference_hwnd or hwnd == reference_hwnd:
        return False
    cur = hwnd
    for _ in range(max_steps):
        cur = user32.GetWindow(cur, GW_HWNDNEXT)
        if not cur:
            break
        if int(cur) == int(reference_hwnd):
            return False
    cur = reference_hwnd
    for _ in range(max_steps):
        cur = user32.GetWindow(cur, GW_HWNDNEXT)
        if not cur:
            break
        if int(cur) == int(hwnd):
            return True
    return False


def is_fullscreen_app_on_primary_monitor(own_hwnds: set[int] | None = None) -> bool:
    """Return True when a game, media player, or fullscreen app covers the primary monitor.

    Combines SHQueryUserNotificationState (D3D exclusive fullscreen / presentation mode) with
    raw physical-pixel Z-order inspection so borderless-fullscreen games are detected accurately
    even with fractional DPI scaling or while focus momentarily shifts on multi-monitor setups.
    Note: QUNS_BUSY (2) is intentionally not treated as fullscreen because Windows can report it
    on a normal desktop.
    """
    try:
        qstate = ctypes.c_int(0)
        if shell32.SHQueryUserNotificationState(ctypes.byref(qstate)) == 0:
            if qstate.value in (QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE):
                return True
    except Exception:
        pass

    rects = get_primary_monitor_rects()
    if rects is None:
        return False
    mon_rect, work_rect = rects
    autohide = is_taskbar_autohide_work_area(mon_rect, work_rect)
    tray_hwnd = int(user32.FindWindowW("Shell_TrayWnd", None) or 0)

    skip = own_hwnds or set()
    host_hwnd, defview_hwnd, listview_hwnd = find_desktop_shell_host()
    desktop_barrier = {h for h in (host_hwnd, defview_hwnd, listview_hwnd) if h}
    seen_tray = False
    found = False

    def _enum_cb(hwnd, _lparam):
        nonlocal seen_tray, found
        if not hwnd:
            return True
        if hwnd in desktop_barrier:
            return False
        if tray_hwnd and int(hwnd) == tray_hwnd:
            seen_tray = True
            return True
        if hwnd in skip or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True

        cls = get_window_class(hwnd)
        if not cls or cls in _IGNORED_FULLSCREEN_CLASSES:
            return True

        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_APPWINDOW):
            return True
        if (ex & WS_EX_NOACTIVATE) or (ex & WS_EX_TRANSPARENT):
            return True

        if ex & WS_EX_LAYERED:
            cr = wintypes.COLORREF(0)
            alpha = wintypes.BYTE(255)
            lwa_flags = wintypes.DWORD(0)
            if user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(cr), ctypes.byref(alpha), ctypes.byref(lwa_flags)):
                if (lwa_flags.value & LWA_ALPHA) and alpha.value < 120:
                    return True

        cloaked = ctypes.c_int(0)
        hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if hr == 0 and cloaked.value != 0:
            return True

        rc = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            if is_rect_covering_monitor((rc.left, rc.top, rc.right, rc.bottom), mon_rect, tolerance=2):
                if autohide:
                    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                    if seen_tray and user32.IsZoomed(hwnd) and (style & WS_CAPTION):
                        return True
                found = True
                return False
        return True

    cb = WNDENUMPROC(_enum_cb)
    user32.EnumWindows(cb, 0)
    return found


def apply_dark_title_bar(hwnd: int):
    """Apply Windows 11 native immersive dark title bar and rounded corners to standard dialogs/windows."""
    if not hwnd:
        return
    dark = ctypes.c_int(1)
    dwmapi.DwmSetWindowAttribute(
        hwnd,
        DWMWA_USE_IMMERSIVE_DARK_MODE,
        ctypes.byref(dark),
        ctypes.sizeof(dark),
    )
    corner_pref = ctypes.c_int(DWMWCP_ROUND)
    dwmapi.DwmSetWindowAttribute(
        hwnd,
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(corner_pref),
        ctypes.sizeof(corner_pref),
    )


def apply_acrylic_and_rounded_corners(hwnd: int, reset_first: bool = False):
    """Enable Windows 11 rounded composition surface + Acrylic Gaussian blur."""
    if not hwnd or not user32.IsWindow(hwnd):
        return

    # 1. Native Windows 11 hardware-anti-aliased rounded corners (prevents square acrylic bleed)
    corner_pref = ctypes.c_int(DWMWCP_ROUND)
    dwmapi.DwmSetWindowAttribute(
        hwnd,
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(corner_pref),
        ctypes.sizeof(corner_pref),
    )

    # 2. Windows 11 Acrylic blur behind window (persists even when unfocused on desktop)
    # GradientColor is AABBGGRR: tiny non-zero alpha (0x02) activates full blur while Qt controls exact RGBA tint
    accent = ACCENT_POLICY()
    data = WINDOWCOMPOSITIONATTRIBDATA()
    data.Attrib = WCA_ACCENT_POLICY
    data.pvData = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
    data.cbData = ctypes.sizeof(accent)

    if reset_first:
        accent.AccentState = 0
        accent.AccentFlags = 0
        accent.GradientColor = 0
        accent.AnimationId = 0
        user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))

    accent.AccentState = ACCENT_ENABLE_ACRYLICBLURBEHIND
    accent.AccentFlags = 0
    accent.GradientColor = 0x021C0F0A
    accent.AnimationId = 0

    ok = user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    if not ok:
        accent.AccentState = ACCENT_ENABLE_BLURBEHIND
        user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))


def pin_window_to_desktop_bottom(hwnd: int):
    """Pin window above wallpaper, below normal windows, hidden from Alt+Tab, surviving Win+D."""
    if not hwnd or not user32.IsWindow(hwnd):
        return

    ex_style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new_ex_style = ex_style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    if new_ex_style != ex_style:
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_ex_style)

    # Set Owner to Desktop host (Progman/WorkerW) so Win+D keeps cards visible above desktop!
    host_hwnd, _, _ = find_desktop_shell_host()
    if host_hwnd and user32.IsWindow(host_hwnd):
        user32.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, LONG_PTR(host_hwnd))

    send_to_bottom(hwnd)


def send_to_bottom(hwnd: int):
    if not hwnd:
        return
    # Note: omit SWP_NOSENDCHANGING so Win32 enforces owner Z-order above Progman/WorkerW during Win+D!
    user32.SetWindowPos(
        hwnd,
        HWND_BOTTOM,
        0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def batch_defer_window_rects(rect_updates: list[tuple[int, int, int, int, int]]):
    """Atomically move multiple HWNDs in one single 240Hz DWM composition transaction!"""
    if not rect_updates:
        return
    hdwp = user32.BeginDeferWindowPos(len(rect_updates))
    if not hdwp:
        return
    flags = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOCOPYBITS
    for hwnd, x, y, w, h in rect_updates:
        hdwp = user32.DeferWindowPos(hdwp, hwnd, None, x, y, 0, 0, flags)
        if not hdwp:
            return
    user32.EndDeferWindowPos(hdwp)


def is_click_on_blank_desktop(x: int, y: int, own_hwnds: set[int]) -> bool:
    """Return True if (x, y) is on empty Windows desktop wallpaper rather than an app or desktop icon."""
    pt = wintypes.POINT(x, y)
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return False

    root = user32.GetAncestor(hwnd, GA_ROOT)
    if hwnd in own_hwnds or root in own_hwnds:
        return False

    cls = get_window_class(hwnd)
    root_cls = get_window_class(root)

    # Ignore Rainmeter widgets (like top-right clock)
    if "Rainmeter" in cls or "Rainmeter" in root_cls:
        return False

    desktop_classes = {"Progman", "WorkerW", "SHELLDLL_DefView", "SysListView32"}
    if cls not in desktop_classes and root_cls not in {"Progman", "WorkerW"}:
        return False

    # If SysListView32 is visible (desktop icons still enabled), check if user double-clicked an actual icon
    if cls == "SysListView32" and user32.IsWindowVisible(hwnd):
        try:
            pacc = ctypes.c_void_p()
            var_child = (ctypes.c_byte * 24)()  # VARIANT struct (24 bytes on x64)
            hr = oleacc.AccessibleObjectFromPoint(pt, ctypes.byref(pacc), ctypes.byref(var_child))
            if hr == 0 and pacc.value:
                # In VARIANT: offset 0 is vt (USHORT, VT_I4=3), offset 8 is lVal (LONG)
                vt = ctypes.c_ushort.from_buffer(var_child, 0).value
                lval = ctypes.c_long.from_buffer(var_child, 8).value
                # Release COM pointer IUnknown::Release (vtable index 2)
                vtable = ctypes.cast(ctypes.cast(pacc, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
                release_fn = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
                release_fn(pacc)
                # lval > 0 means a specific desktop listview icon item was clicked!
                if vt == 3 and lval > 0:
                    return False
        except Exception:
            pass

    return True


class DesktopDoubleClickWatcher(QObject):
    """Dedicated-thread WH_MOUSE_LL listener so UI rendering or DWM calls NEVER stall the mouse cursor."""
    desktopDoubleClicked = Signal()
    _candidateDoubleClicked = Signal(int, int)

    def __init__(self, own_hwnds_provider, parent=None):
        super().__init__(parent)
        self._own_hwnds_provider = own_hwnds_provider
        self._hook = None
        self._thread: threading.Thread | None = None
        self._hook_tid: int = 0
        self._last_click_time = 0.0
        self._last_pt = (0, 0)
        self._dbl_sec = user32.GetDoubleClickTime() / 1000.0
        self._dx = max(user32.GetSystemMetrics(SM_CXDOUBLECLK), 6)
        self._dy = max(user32.GetSystemMetrics(SM_CYDOUBLECLK), 6)
        self._hook_proc = HOOKPROC(self._mouse_callback)
        self._candidateDoubleClicked.connect(self._verify_and_emit)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._dbl_sec = user32.GetDoubleClickTime() / 1000.0
        self._dx = max(user32.GetSystemMetrics(SM_CXDOUBLECLK), 6)
        self._dy = max(user32.GetSystemMetrics(SM_CYDOUBLECLK), 6)
        self._thread = threading.Thread(target=self._thread_loop, name="AuroraMouseHook", daemon=True)
        self._thread.start()

    def stop(self):
        tid = self._hook_tid
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        self._thread = None
        self._hook_tid = 0

    def _thread_loop(self):
        self._hook_tid = int(kernel32.GetCurrentThreadId())
        hmod = kernel32.GetModuleHandleW(None)
        self._hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._hook_proc, hmod, 0)
        if not self._hook:
            self._hook_tid = 0
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
        self._hook_tid = 0

    def _mouse_callback(self, nCode: int, wParam: int, lParam: int) -> int:
        # Fast-path 99.99% of events (WM_MOUSEMOVE at 1000-8000Hz) in ~1 microsecond!
        if nCode < 0 or wParam != WM_LBUTTONDOWN:
            return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

        info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
        x, y = info.pt.x, info.pt.y
        now = time.monotonic()

        if (
            (now - self._last_click_time) <= self._dbl_sec
            and abs(x - self._last_pt[0]) <= self._dx
            and abs(y - self._last_pt[1]) <= self._dy
        ):
            self._last_click_time = 0.0
            self._candidateDoubleClicked.emit(x, y)
        else:
            self._last_click_time = now
            self._last_pt = (x, y)

        return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

    def _verify_and_emit(self, x: int, y: int):
        own_hwnds = self._own_hwnds_provider()
        if is_click_on_blank_desktop(x, y, own_hwnds):
            self.desktopDoubleClicked.emit()


class DoubleCtrlWatcher(QObject):
    """Dedicated-thread WH_KEYBOARD_LL listener that detects quick Double-Tap Ctrl."""
    doubleCtrlPressed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hook = None
        self._thread: threading.Thread | None = None
        self._hook_tid: int = 0
        self._ctrl_down = False
        self._other_key_pressed = False
        self._last_ctrl_up_time = 0.0
        self._hook_proc = HOOKPROC(self._kbd_callback)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._thread_loop, name="AuroraKbdHook", daemon=True)
        self._thread.start()

    def stop(self):
        tid = self._hook_tid
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        self._thread = None
        self._hook_tid = 0

    def _thread_loop(self):
        self._hook_tid = int(kernel32.GetCurrentThreadId())
        hmod = kernel32.GetModuleHandleW(None)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, hmod, 0)
        if not self._hook:
            self._hook_tid = 0
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
        self._hook_tid = 0

    def _kbd_callback(self, nCode: int, wParam: int, lParam: int) -> int:
        if nCode >= 0 and wParam in (WM_KEYDOWN, WM_KEYUP):
            info = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = info.vkCode
            is_ctrl = vk in (VK_CONTROL, VK_LCONTROL, VK_RCONTROL)

            if wParam == WM_KEYDOWN:
                if is_ctrl:
                    self._ctrl_down = True
                else:
                    self._other_key_pressed = True
            else:
                if is_ctrl:
                    now = time.monotonic()
                    if self._ctrl_down and not self._other_key_pressed:
                        if 0.04 <= (now - self._last_ctrl_up_time) <= 0.36:
                            self._last_ctrl_up_time = 0.0
                            self.doubleCtrlPressed.emit()
                        else:
                            self._last_ctrl_up_time = now
                    self._ctrl_down = False
                    self._other_key_pressed = False

        return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
    wintypes.DWORD,
]
psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
psapi.EmptyWorkingSet.restype = wintypes.BOOL


def get_process_memory_mb() -> tuple[float, float]:
    """Return (working_set_mb, private_mb) for the current process."""
    try:
        pmc = PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
        hproc = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            ws = pmc.WorkingSetSize / (1024.0 * 1024.0)
            priv = pmc.PrivateUsage / (1024.0 * 1024.0)
            return ws, priv
    except Exception:
        pass
    return 0.0, 0.0


def trim_process_working_set(run_gc: bool = True) -> tuple[float, float]:
    """Collect Python garbage and ask Windows to trim unused pages from the working set."""
    if run_gc:
        gc.collect()
    try:
        hproc = kernel32.GetCurrentProcess()
        max_sz = ctypes.c_size_t(-1).value
        if not kernel32.SetProcessWorkingSetSize(hproc, max_sz, max_sz):
            psapi.EmptyWorkingSet(hproc)
    except Exception:
        pass
    return get_process_memory_mb()


# =============================================================================
# Windows 10 / 11 (23H2 / 24H2 / 26H2) Multi-Monitor Wallpaper Layer Helpers
# =============================================================================

WS_CHILD = 0x40000000
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_CLIPSIBLINGS = 0x04000000
WS_CLIPCHILDREN = 0x02000000
WS_BORDER = 0x00800000
WS_DLGFRAME = 0x00400000

HWND_TOP = wintypes.HWND(0)
SWP_SHOWWINDOW = 0x0040
SMTO_NORMAL = 0x0000
SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HMONITOR,
    wintypes.HDC,
    ctypes.POINTER(wintypes.RECT),
    wintypes.LPARAM,
)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


user32.EnumDisplayMonitors.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(wintypes.RECT),
    MONITORENUMPROC,
    wintypes.LPARAM,
]
user32.EnumDisplayMonitors.restype = wintypes.BOOL

user32.EnumDisplayDevicesW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(DISPLAY_DEVICEW),
    wintypes.DWORD,
]
user32.EnumDisplayDevicesW.restype = wintypes.BOOL

user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.POINTER(ULONG_PTR),
]
user32.SendMessageTimeoutW.restype = LRESULT

user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
user32.SetParent.restype = wintypes.HWND

user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
user32.InvalidateRect.restype = wintypes.BOOL

user32.UpdateWindow.argtypes = [wintypes.HWND]
user32.UpdateWindow.restype = wintypes.BOOL

user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND,
    wintypes.COLORREF,
    wintypes.BYTE,
    wintypes.DWORD,
]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL

user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
]
user32.SystemParametersInfoW.restype = wintypes.BOOL


def get_physical_monitors() -> list[dict]:
    """Enumerate all active physical monitors in raw physical pixel coordinates.

    Sorted deterministically with primary monitor first, then left-to-right, top-to-bottom.
    """
    monitors: list[dict] = []

    def _cb(hmon, _hdc, _lprect, _lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if not user32.GetMonitorInfoW(hmon, ctypes.cast(ctypes.byref(info), ctypes.POINTER(MONITORINFO))):
            return True
        rm = info.rcMonitor
        rw = info.rcWork
        dev = str(info.szDevice or "").strip()
        is_primary = bool(info.dwFlags & MONITORINFOF_PRIMARY)

        friendly = ""
        dev_id = ""
        try:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if dev and user32.EnumDisplayDevicesW(dev, 0, ctypes.byref(dd), 0):
                friendly = str(dd.DeviceString or "").strip()
                dev_id = str(dd.DeviceID or "").strip()
        except Exception:
            pass

        rect = (int(rm.left), int(rm.top), int(rm.right), int(rm.bottom))
        work_rect = (int(rw.left), int(rw.top), int(rw.right), int(rw.bottom))
        w = max(1, rect[2] - rect[0])
        h = max(1, rect[3] - rect[1])
        monitors.append({
            "hmonitor": int(hmon),
            "device": dev,
            "device_id": dev_id,
            "friendly": friendly,
            "rect": rect,
            "work_rect": work_rect,
            "width": w,
            "height": h,
            "is_primary": is_primary,
        })
        return True

    cb = MONITORENUMPROC(_cb)
    user32.EnumDisplayMonitors(None, None, cb, 0)

    monitors.sort(key=lambda m: (0 if m["is_primary"] else 1, m["rect"][0], m["rect"][1]))
    for idx, m in enumerate(monitors):
        m["index"] = idx
        # Stable key prefers device name (e.g. \\.\DISPLAY1) so assignments survive restarts
        m["key"] = m["device"] or f"MONITOR_{idx}"
        role = "主屏" if m["is_primary"] else f"副屏 {idx}"
        m["label"] = f"{role} ({m['width']}×{m['height']})"
    return monitors


def find_wallpaper_workerw(spawn: bool = True) -> int:
    """Locate the desktop wallpaper WorkerW window behind SHELLDLL_DefView.

    Supports both:
      - Windows 11 24H2 / 26H2+ ("Raised Desktop"): WorkerW is a direct child of Progman
        sitting strictly behind SHELLDLL_DefView.
      - Classic Windows 10 / 11 23H2: WorkerW is a top-level sibling window behind the
        top-level host containing SHELLDLL_DefView.
    """
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return 0

    if spawn:
        result = ULONG_PTR(0)
        # 0x052C tells Explorer to spawn/ensure the wallpaper WorkerW layer
        user32.SendMessageTimeoutW(progman, 0x052C, 0x0D, 0x01, SMTO_NORMAL, 1000, ctypes.byref(result))
        user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, SMTO_NORMAL, 1000, ctypes.byref(result))

    # 1. Windows 11 24H2 / 26H2+ Raised Desktop: direct child WorkerW under Progman
    defview_in_progman = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    if defview_in_progman:
        worker_child = user32.FindWindowExW(progman, defview_in_progman, "WorkerW", None)
        if worker_child and user32.IsWindow(worker_child):
            return int(worker_child)
        worker_child = user32.FindWindowExW(progman, None, "WorkerW", None)
        if worker_child and user32.IsWindow(worker_child):
            return int(worker_child)

    # 2. Classic Windows 10 / Win11 23H2: top-level WorkerW after the window hosting SHELLDLL_DefView
    found_worker = 0

    def _enum_cb(hwnd, _lparam):
        nonlocal found_worker
        if not hwnd:
            return True
        dv = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
        if dv:
            w = user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if w and user32.IsWindow(w):
                found_worker = int(w)
                return False
        return True

    cb = WNDENUMPROC(_enum_cb)
    user32.EnumWindows(cb, 0)
    if found_worker:
        return found_worker

    # 3. Last resort: Progman itself if WorkerW wasn't created
    return int(progman)


def attach_window_to_wallpaper_layer(hwnd: int, phys_rect: tuple[int, int, int, int]) -> bool:
    """Reparent `hwnd` into the desktop wallpaper layer at exact physical coordinates.

    Handles both:
      - Windows 11 24H2 / 26H2+ ("Raised Desktop", Build 26100/26300+):
        `Progman` hosts `SHELLDLL_DefView` directly and carries `WS_EX_NOREDIRECTIONBITMAP`.
        A wallpaper window MUST be parented to `Progman`, given `WS_EX_LAYERED` with
        `LWA_ALPHA=255` so DWM composites its surface, and Z-ordered immediately after
        `SHELLDLL_DefView` (strictly below desktop icons & widgets, above default WorkerW).
      - Classic Windows 10 / Windows 11 23H2:
        Parented to the top-level `WorkerW` behind the `SHELLDLL_DefView` host.

    Also handles mixed-DPI setups and negative virtual-desktop offsets cleanly.
    """
    if not hwnd or not user32.IsWindow(hwnd):
        return False

    progman = user32.FindWindowW("Progman", None)
    if not progman or not user32.IsWindow(progman):
        return False

    # Ensure Explorer's wallpaper layer is initialized
    result = ULONG_PTR(0)
    user32.SendMessageTimeoutW(progman, 0x052C, 0x0D, 0x01, SMTO_NORMAL, 1000, ctypes.byref(result))
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, SMTO_NORMAL, 1000, ctypes.byref(result))

    defview_in_progman = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    if defview_in_progman and user32.IsWindow(defview_in_progman):
        # Windows 11 24H2 / 26H2 Raised Desktop path
        parent_hwnd = int(progman)
        insert_after = wintypes.HWND(int(defview_in_progman))
        use_layered = True
    else:
        # Classic Windows 10 / Win11 23H2 path
        workerw = find_wallpaper_workerw(spawn=False)
        if not workerw or not user32.IsWindow(workerw):
            return False
        parent_hwnd = int(workerw)
        insert_after = HWND_TOP
        use_layered = False

    # Configure child + click-through + no-activate styles before reparenting
    style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    new_style = (
        (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_BORDER | WS_DLGFRAME | WS_SYSMENU))
        | WS_CHILD
        | WS_VISIBLE
        | WS_CLIPSIBLINGS
        | WS_CLIPCHILDREN
    )
    if new_style != style:
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, new_style)

    ex_style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    target_ex = WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
    if use_layered:
        target_ex |= WS_EX_LAYERED
    new_ex_style = (ex_style & ~WS_EX_APPWINDOW) | target_ex
    if new_ex_style != ex_style:
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_ex_style)

    if use_layered:
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)

    if int(user32.GetParent(hwnd) or 0) != parent_hwnd:
        user32.SetParent(hwnd, parent_hwnd)

    p_rect = wintypes.RECT()
    if user32.GetWindowRect(parent_hwnd, ctypes.byref(p_rect)):
        origin_x, origin_y = int(p_rect.left), int(p_rect.top)
    else:
        origin_x, origin_y = 0, 0

    l, t, r, b = phys_rect
    rel_x = int(l - origin_x)
    rel_y = int(t - origin_y)
    width = max(1, int(r - l))
    height = max(1, int(b - t))

    user32.SetWindowPos(
        hwnd,
        insert_after,
        rel_x,
        rel_y,
        width,
        height,
        SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW,
    )
    return True


def detach_window_from_wallpaper_layer(hwnd: int):
    """Safely detach a wallpaper window from WorkerW before hiding/destroying it."""
    if not hwnd or not user32.IsWindow(hwnd):
        return
    try:
        user32.ShowWindow(hwnd, 0)  # SW_HIDE
        if user32.GetParent(hwnd):
            user32.SetParent(hwnd, None)
    except Exception:
        pass


def refresh_desktop_wallpaper_surface():
    """Ask WorkerW / Progman to repaint after removing a live wallpaper surface."""
    try:
        workerw = find_wallpaper_workerw(spawn=False)
        if workerw and user32.IsWindow(workerw):
            user32.InvalidateRect(workerw, None, True)
            user32.UpdateWindow(workerw)
        progman = user32.FindWindowW("Progman", None)
        if progman and user32.IsWindow(progman):
            user32.InvalidateRect(progman, None, True)
    except Exception:
        pass


def get_system_wallpaper_path() -> str:
    """Return the current Windows static wallpaper path via SPI_GETDESKWALLPAPER."""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        if user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, len(buf), buf, 0):
            return buf.value.strip()
    except Exception:
        pass
    return ""


def set_system_wallpaper_path(image_path: str) -> bool:
    """Fallback single-path Windows static wallpaper setter."""
    if not image_path:
        return False
    try:
        return bool(
            user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER,
                0,
                ctypes.c_wchar_p(str(image_path)),
                SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
            )
        )
    except Exception:
        return False


def is_monitor_occluded(
    mon_rect: tuple[int, int, int, int],
    own_hwnds: set[int] | None = None,
    check_maximized: bool = True,
    check_fullscreen: bool = True,
) -> bool:
    """Return True if a visible real app window covers `mon_rect` (fullscreen or maximized).

    Walks top-to-bottom Z-order and stops at the desktop shell barrier so Win+D immediately
    un-occludes all monitors.
    """
    if not check_maximized and not check_fullscreen:
        return False

    ml, mt, mr, mb = mon_rect
    mon_w = mr - ml
    mon_h = mb - mt
    if mon_w <= 0 or mon_h <= 0:
        return False

    skip = own_hwnds or set()
    host_hwnd, defview_hwnd, listview_hwnd = find_desktop_shell_host()
    desktop_barrier = {h for h in (host_hwnd, defview_hwnd, listview_hwnd) if h}
    mon_area = float(mon_w * mon_h)
    found = False

    def _enum_cb(hwnd, _lparam):
        nonlocal found
        if not hwnd:
            return True
        if hwnd in desktop_barrier:
            return False
        if hwnd in skip or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True

        cls = get_window_class(hwnd)
        if not cls or cls in _IGNORED_FULLSCREEN_CLASSES:
            return True

        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_APPWINDOW):
            return True
        if (ex & WS_EX_NOACTIVATE) or (ex & WS_EX_TRANSPARENT):
            return True

        if ex & WS_EX_LAYERED:
            cr = wintypes.COLORREF(0)
            alpha = wintypes.BYTE(255)
            lwa_flags = wintypes.DWORD(0)
            if user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(cr), ctypes.byref(alpha), ctypes.byref(lwa_flags)):
                if (lwa_flags.value & LWA_ALPHA) and alpha.value < 120:
                    return True

        cloaked = ctypes.c_int(0)
        hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if hr == 0 and cloaked.value != 0:
            return True

        rc = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return True

        w_rect = (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))

        # 1. Fullscreen check: covers entire physical monitor
        if check_fullscreen and is_rect_covering_monitor(w_rect, mon_rect, tolerance=4):
            found = True
            return False

        # 2. Maximized check: zoomed real frame window overlapping >= 75% of this monitor
        if check_maximized and user32.IsZoomed(hwnd):
            style = user32.GetWindowLongW(hwnd, GWL_STYLE)
            if (style & (WS_CAPTION | WS_THICKFRAME | WS_SYSMENU)) != 0 and user32.GetWindowTextLengthW(hwnd) > 0:
                ix = max(0, min(w_rect[2], mr) - max(w_rect[0], ml))
                iy = max(0, min(w_rect[3], mb) - max(w_rect[1], mt))
                if (ix * iy) / mon_area >= 0.72:
                    found = True
                    return False

        return True

    cb = WNDENUMPROC(_enum_cb)
    user32.EnumWindows(cb, 0)
    return found

