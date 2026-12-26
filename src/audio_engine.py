# -*- coding: utf-8 -*-
"""Aurora Windows Core Audio & Policy Engine (Native EarTrumpet Backend).

Pure-ctypes Windows Core Audio (WASAPI / MMDeviceAPI / PolicyConfig / WinRT AudioPolicyConfig)
implementation with zero third-party dependencies:
  - Enumerates all active audio playback devices (friendly name, form factor, volume, mute, peak)
  - Enumerates & groups per-application audio sessions (including System Sounds)
  - Controls master & per-app volume/mute with automatic unmute-on-raise
  - Reads real-time audio peak levels for live VU meters
  - Switches Windows default playback device (Console / Multimedia / Communications)
  - Routes individual apps to a specific playback device (EarTrumpet "Move App")
  - Runs all COM operations on a single dedicated STA worker thread so the Qt UI thread
    NEVER stalls even if Windows Audio Service hiccups or Bluetooth devices reconnect.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
from ctypes import POINTER, byref, c_float, c_int, c_long, c_ubyte, c_uint, c_ulong, c_ushort, c_void_p, c_wchar_p, wintypes
from dataclasses import dataclass
import os
from pathlib import Path
import queue
import threading
import time
import uuid

from PySide6.QtCore import QObject, Signal

# ---------------------------------------------------------------------------
# COM GUIDs, Structures & Constants
# ---------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", c_ushort),
        ("Data3", c_ushort),
        ("Data4", c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        u = uuid.UUID(s)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        tail = u.bytes[8:]
        for i in range(8):
            g.Data4[i] = tail[i]
        return g

    def to_str(self) -> str:
        tail = bytes(self.Data4)
        return str(uuid.UUID(fields=(
            self.Data1,
            self.Data2,
            self.Data3,
            tail[0],
            tail[1],
            int.from_bytes(tail[2:], "big"),
        )))


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", c_ulong)]


class _PROPVARIANT(ctypes.Structure):
    # 24 bytes on x64 (16 bytes on x86) — matches Windows PROPVARIANT layout
    _fields_ = [
        ("vt", c_ushort),
        ("wReserved1", c_ushort),
        ("wReserved2", c_ushort),
        ("wReserved3", c_ushort),
        ("val", c_void_p),
        ("val2", c_void_p),
    ]


_CLSCTX_ALL = 23
_COINIT_APARTMENTTHREADED = 2
_E_RENDER = 0
_DEVICE_STATE_ACTIVE = 0x00000001
_STGM_READ = 0
_E_CONSOLE = 0
_E_MULTIMEDIA = 1
_E_COMMUNICATIONS = 2
_VT_UI4 = 19
_VT_LPWSTR = 31
_SESSION_STATE_INACTIVE = 0
_SESSION_STATE_ACTIVE = 1
_SESSION_STATE_EXPIRED = 2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259

# Device form factors (EndpointFormFactor)
FORM_REMOTE = 0
FORM_SPEAKERS = 1
FORM_LINE_LEVEL = 2
FORM_HEADPHONES = 3
FORM_MICROPHONE = 4
FORM_HEADSET = 5
FORM_HANDSET = 6
FORM_SPDIF = 8
FORM_DIGITAL_DISPLAY = 9
FORM_UNKNOWN = 10

_CLSID_MMDEVICE_ENUMERATOR = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDEVICE_ENUMERATOR = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAUDIO_ENDPOINT_VOLUME = _GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")
_IID_IAUDIO_METER_INFO = _GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
_IID_IAUDIO_SESSION_MANAGER2 = _GUID.from_str("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_IAUDIO_SESSION_CONTROL2 = _GUID.from_str("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
_IID_ISIMPLE_AUDIO_VOLUME = _GUID.from_str("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")

_CLSID_POLICY_CONFIG = _GUID.from_str("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}")
_IID_IPOLICY_CONFIG = _GUID.from_str("{F8679F50-850A-41CF-9C72-430F290290C8}")

# WinRT Windows.Media.Internal.AudioPolicyConfig factory IIDs (Win11/21H2+ and Win10 downlevel)
_IID_AUDIO_POLICY_21H2 = _GUID.from_str("{AB3D4648-E242-459F-B02F-541C70306324}")
_IID_AUDIO_POLICY_DOWNLEVEL = _GUID.from_str("{2A59116D-6C4F-45E0-A74F-707E3FEF9258}")
_DEVINTERFACE_AUDIO_RENDER = "{e6327cad-dcec-4949-ae8a-991e976a79d2}"

_PKEY_DEVICE_FRIENDLY_NAME = _PROPERTYKEY(_GUID.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)
_PKEY_DEVICE_DESC = _PROPERTYKEY(_GUID.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 2)
_PKEY_DEVICE_IFACE_NAME = _PROPERTYKEY(_GUID.from_str("{026E516E-B814-414B-83CD-856D6FEF4822}"), 2)
_PKEY_DEVICE_ICON_PATH = _PROPERTYKEY(_GUID.from_str("{259ABFFC-50A7-47CE-AF08-68C9A7D73366}"), 12)
_PKEY_ENDPOINT_FORM_FACTOR = _PROPERTYKEY(_GUID.from_str("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E}"), 0)

# Configure Win32 DLL signatures cleanly (use c_long for HRESULT so COM errors never raise unhandled OSError)
_ole32 = ctypes.WinDLL("ole32", use_last_error=False)
_ole32.CoInitializeEx.argtypes = [c_void_p, c_ulong]
_ole32.CoInitializeEx.restype = c_long
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None
_ole32.CoCreateInstance.argtypes = [POINTER(_GUID), c_void_p, c_ulong, POINTER(_GUID), POINTER(c_void_p)]
_ole32.CoCreateInstance.restype = c_long
_ole32.CoTaskMemFree.argtypes = [c_void_p]
_ole32.CoTaskMemFree.restype = None
_ole32.PropVariantClear.argtypes = [POINTER(_PROPVARIANT)]
_ole32.PropVariantClear.restype = c_long

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=False)
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_shlwapi = ctypes.WinDLL("shlwapi", use_last_error=False)
_shlwapi.SHLoadIndirectString.argtypes = [c_wchar_p, wintypes.LPWSTR, c_uint, c_void_p]
_shlwapi.SHLoadIndirectString.restype = c_long

try:
    _version_dll = ctypes.WinDLL("version", use_last_error=False)
    _version_dll.GetFileVersionInfoSizeW.argtypes = [c_wchar_p, POINTER(wintypes.DWORD)]
    _version_dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    _version_dll.GetFileVersionInfoW.argtypes = [c_wchar_p, wintypes.DWORD, wintypes.DWORD, c_void_p]
    _version_dll.GetFileVersionInfoW.restype = wintypes.BOOL
    _version_dll.VerQueryValueW.argtypes = [c_void_p, c_wchar_p, POINTER(c_void_p), POINTER(c_uint)]
    _version_dll.VerQueryValueW.restype = wintypes.BOOL
except Exception:
    _version_dll = None

try:
    _combase = ctypes.WinDLL("combase", use_last_error=False)
    _combase.WindowsCreateString.argtypes = [c_wchar_p, c_uint, POINTER(c_void_p)]
    _combase.WindowsCreateString.restype = c_long
    _combase.WindowsDeleteString.argtypes = [c_void_p]
    _combase.WindowsDeleteString.restype = c_long
    _combase.WindowsGetStringRawBuffer.argtypes = [c_void_p, POINTER(c_uint)]
    _combase.WindowsGetStringRawBuffer.restype = c_wchar_p
    _combase.RoGetActivationFactory.argtypes = [c_void_p, POINTER(_GUID), POINTER(c_void_p)]
    _combase.RoGetActivationFactory.restype = c_long
except Exception:
    _combase = None


# Friendly display names for common applications (matches Chinese & international apps cleanly)
_EXE_FRIENDLY_NAMES: dict[str, str] = {
    "cloudmusic.exe": "网易云音乐",
    "qqmusic.exe": "QQ 音乐",
    "kugou.exe": "酷狗音乐",
    "kuwo.exe": "酷我音乐",
    "applemusic.exe": "Apple Music",
    "spotify.exe": "Spotify",
    "foobar2000.exe": "foobar2000",
    "msedge.exe": "Microsoft Edge",
    "chrome.exe": "Google Chrome",
    "firefox.exe": "Firefox",
    "brave.exe": "Brave",
    "opera.exe": "Opera",
    "vivaldi.exe": "Vivaldi",
    "wechat.exe": "微信",
    "weixin.exe": "微信",
    "wechatappex.exe": "微信小程序",
    "qq.exe": "QQ",
    "kook.exe": "KOOK",
    "discord.exe": "Discord",
    "telegram.exe": "Telegram",
    "obs64.exe": "OBS Studio",
    "obs32.exe": "OBS Studio",
    "wallpaper64.exe": "Wallpaper Engine",
    "wallpaper32.exe": "Wallpaper Engine",
    "potplayermini64.exe": "PotPlayer",
    "potplayermini.exe": "PotPlayer",
    "vlc.exe": "VLC",
    "bilibili.exe": "哔哩哔哩",
    "steam.exe": "Steam",
    "steamwebhelper.exe": "Steam",
    "pallas.exe": "WeGame",
    "wegame.exe": "WeGame",
    "league of legends.exe": "英雄联盟",
    "leagueclientux.exe": "英雄联盟客户端",
    "leagueclientuxrender.exe": "英雄联盟客户端",
    "cs2.exe": "Counter-Strike 2",
    "valorant-win64-shipping.exe": "无畏契约",
    "yuanshen.exe": "原神",
    "starrail.exe": "崩坏：星穹铁道",
    "douyin.exe": "抖音",
    "jianyingpro.exe": "剪映专业版",
    "code.exe": "VS Code",
    "antigravity.exe": "Antigravity",
    "auroradesktop.exe": "Aurora Desktop",
    "zoom.exe": "Zoom",
    "wemeetapp.exe": "腾讯会议",
    "dingtalk.exe": "钉钉",
    "feishu.exe": "飞书",
    "quarkcloud.exe": "夸克网盘",
    "baidunetdisk.exe": "百度网盘",
}

# Helper processes that should merge into their parent app row just like EarTrumpet
_EXE_GROUP_ALIASES: dict[str, str] = {
    "steamwebhelper.exe": "steam.exe",
    "leagueclientuxrender.exe": "leagueclientux.exe",
}

# System / internal audio host processes to omit if non-system-sounds
_IGNORED_EXES: set[str] = {"audiodg.exe"}

SYSTEM_SOUNDS_KEY = "__system_sounds__"


# ---------------------------------------------------------------------------
# Immutable Data Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AudioSessionInfo:
    group_key: str
    session_ids: tuple[str, ...]
    pids: tuple[int, ...]
    display_name: str
    exe_path: str
    icon_path: str
    volume: float
    muted: bool
    peak: float
    is_active: bool
    is_system_sounds: bool
    device_id: str


@dataclass(frozen=True)
class AudioDeviceInfo:
    device_id: str
    friendly_name: str
    short_name: str
    device_desc: str
    icon_path: str
    form_factor: int
    volume: float
    muted: bool
    peak: float
    is_default: bool
    is_default_comm: bool
    sessions: tuple[AudioSessionInfo, ...] = ()


@dataclass(frozen=True)
class AudioSnapshot:
    default_device_id: str = ""
    default_comm_device_id: str = ""
    devices: tuple[AudioDeviceInfo, ...] = ()
    timestamp: float = 0.0

    @property
    def default_device(self) -> AudioDeviceInfo | None:
        for d in self.devices:
            if d.is_default or (self.default_device_id and d.device_id == self.default_device_id):
                return d
        return self.devices[0] if self.devices else None


# ---------------------------------------------------------------------------
# Pure Utility Helpers (Testable without COM)
# ---------------------------------------------------------------------------

def _com_release(ptr: c_void_p | None):
    if ptr and ptr.value:
        try:
            vt = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
            ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vt[2])(ptr)
        except Exception:
            pass


def _com_qi(ptr: c_void_p | None, iid: _GUID) -> c_void_p | None:
    if not ptr or not ptr.value:
        return None
    try:
        vt = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
        out = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(_GUID), POINTER(c_void_p))(vt[0])(ptr, byref(iid), byref(out))
        if hr >= 0 and out.value:
            return out
    except Exception:
        pass
    return None


def resolve_indirect_string(raw: str) -> str:
    """Resolve Windows @dll,-resId indirect strings via SHLoadIndirectString."""
    if not raw:
        return ""
    s = raw.strip()
    if not s.startswith("@"):
        return s
    try:
        buf = ctypes.create_unicode_buffer(512)
        hr = _shlwapi.SHLoadIndirectString(s, buf, 512, None)
        if hr >= 0 and buf.value.strip():
            return buf.value.strip()
    except Exception:
        pass
    return ""


_GENERIC_ENDPOINT_PREFIXES: tuple[str, ...] = (
    "扬声器",
    "耳机",
    "头戴式耳机",
    "耳机听筒",
    "数字音频",
    "线路输出",
    "speakers",
    "speaker",
    "headphones",
    "headphone",
    "headset",
    "headset earphone",
    "earphone",
    "digital audio",
    "line out",
    "realtek digital output",
)


def parse_device_display_parts(friendly_name: str, desc: str = "", iface: str = "") -> tuple[str, str]:
    """Split a Windows audio endpoint friendly name into (primary_title, subtitle)."""
    fn = (friendly_name or "").strip()
    d = (desc or "").strip()
    if not fn:
        return (d or "音频输出设备"), (iface or "").strip()
    if "(" in fn and fn.endswith(")"):
        idx = fn.find("(")
        prefix = fn[:idx].strip()
        inside = fn[idx + 1:-1].strip()
        if prefix and inside:
            low_p = prefix.lower()
            if any(low_p == g or low_p.startswith(g + " ") for g in _GENERIC_ENDPOINT_PREFIXES):
                return inside, prefix
            return prefix, inside
    return fn, (d if d and d != fn else (iface or "").strip())


def format_policy_endpoint_id(device_id: str | None) -> str | None:
    """Format an MMDevice ID into the WinRT SWD interface path expected by AudioPolicyConfig."""
    if not device_id:
        return None
    clean = device_id.strip()
    if not clean:
        return None
    if clean.startswith("\\\\?\\SWD#MMDEVAPI#"):
        return clean
    return f"\\\\?\\SWD#MMDEVAPI#{clean}#{_DEVINTERFACE_AUDIO_RENDER}"


def build_session_group_key(is_system_sounds: bool, exe_path: str, grouping_guid: str, pid: int, session_id: str) -> str:
    """Compute stable EarTrumpet-style grouping key so multi-stream apps share one slider."""
    if is_system_sounds:
        return SYSTEM_SOUNDS_KEY
    if exe_path:
        low_path = os.path.normpath(exe_path).lower()
        base = os.path.basename(low_path)
        alias = _EXE_GROUP_ALIASES.get(base)
        if alias:
            return f"alias:{alias}"
        return f"exe:{low_path}"
    if grouping_guid and grouping_guid != "00000000-0000-0000-0000-000000000000":
        return f"grp:{grouping_guid.lower()}"
    if pid > 0:
        return f"pid:{pid}"
    return f"sid:{(session_id or '').lower()}"


def _read_pe_description(exe_path: str) -> str:
    """Read FileDescription (or ProductName) from a Windows PE executable's version resource."""
    if not _version_dll or not exe_path or not os.path.exists(exe_path):
        return ""
    try:
        dummy = wintypes.DWORD(0)
        size = _version_dll.GetFileVersionInfoSizeW(exe_path, byref(dummy))
        if not size or size > 4 * 1024 * 1024:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not _version_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
            return ""

        # Query translation table for language/codepage pairs
        trans_ptr = c_void_p()
        trans_len = c_uint(0)
        lang_pairs: list[tuple[int, int]] = []
        if _version_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation", byref(trans_ptr), byref(trans_len)):
            if trans_ptr.value and trans_len.value >= 4:
                count = min(8, trans_len.value // 4)
                arr = ctypes.cast(trans_ptr, POINTER(c_ushort * (count * 2))).contents
                for i in range(count):
                    lang_pairs.append((arr[i * 2], arr[i * 2 + 1]))
        # Common fallbacks (Chinese Simplified, US English Unicode)
        for fallback in ((0x0804, 0x04B0), (0x0409, 0x04B0), (0x0409, 0x04E4)):
            if fallback not in lang_pairs:
                lang_pairs.append(fallback)

        for field in ("FileDescription", "ProductName"):
            for lang, cp in lang_pairs:
                sub = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{field}"
                val_ptr = c_void_p()
                val_len = c_uint(0)
                if _version_dll.VerQueryValueW(buf, sub, byref(val_ptr), byref(val_len)):
                    if val_ptr.value and val_len.value > 1:
                        text = ctypes.wstring_at(val_ptr.value).strip()
                        if text and text.lower() not in ("application", "host process", "chrome_proxy"):
                            return text
    except Exception:
        pass
    return ""


def _query_process_info(pid: int) -> tuple[str, bool]:
    """Return (exe_path, is_alive) for a Windows PID using PROCESS_QUERY_LIMITED_INFORMATION."""
    if pid <= 0:
        return "", False
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "", False
    try:
        exit_code = wintypes.DWORD(0)
        alive = True
        if _kernel32.GetExitCodeProcess(h, byref(exit_code)):
            alive = (exit_code.value == _STILL_ACTIVE)
        pbuf = ctypes.create_unicode_buffer(1024)
        sz = wintypes.DWORD(1024)
        exe = pbuf.value if _kernel32.QueryFullProcessImageNameW(h, 0, pbuf, byref(sz)) else ""
        return exe, alive
    finally:
        _kernel32.CloseHandle(h)


class _ProcessMetaCache:
    """Bounded LRU cache mapping exe_path -> friendly display name."""
    MAX_SIZE = 160

    def __init__(self):
        self._cache: OrderedDict[str, str] = OrderedDict()

    def resolve_name(self, is_system_sounds: bool, raw_display_name: str, exe_path: str, pid: int) -> str:
        if is_system_sounds:
            resolved = resolve_indirect_string(raw_display_name)
            return resolved or "系统声音"

        if exe_path:
            base = os.path.basename(exe_path).lower()
            if base in _EXE_FRIENDLY_NAMES:
                return _EXE_FRIENDLY_NAMES[base]
            key = os.path.normpath(exe_path).lower()
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached

            # Try raw session display name if meaningful
            resolved_dn = resolve_indirect_string(raw_display_name)
            desc = _read_pe_description(exe_path)
            name = desc or resolved_dn or Path(exe_path).stem
            if name:
                self._cache[key] = name
                if len(self._cache) > self.MAX_SIZE:
                    self._cache.popitem(last=False)
                return name

        resolved_dn = resolve_indirect_string(raw_display_name)
        if resolved_dn:
            return resolved_dn
        return f"应用 (PID {pid})" if pid > 0 else "音频应用"

    def clear(self):
        self._cache.clear()


# ---------------------------------------------------------------------------
# Pure COM Core Audio Engine (designed to run on one COM STA thread)
# ---------------------------------------------------------------------------

class WindowsAudioEngine:
    """Thread-confined Windows Core Audio + PolicyConfig + AudioPolicyConfig engine."""

    def __init__(self):
        self._com_ready = False
        self._p_enum: c_void_p | None = None
        self._meta_cache = _ProcessMetaCache()
        # Transient peak-meter pointers held ONLY while flyout is open (cleared immediately on close)
        self._device_meters: dict[str, c_void_p] = {}
        self._session_meters: dict[tuple[str, str], list[c_void_p]] = {}

    def _ensure_com(self) -> bool:
        if not self._com_ready:
            hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
            # S_OK (0), S_FALSE (1), RPC_E_CHANGED_MODE (-2147417850) are all usable
            if hr >= 0 or hr == -2147417850:
                self._com_ready = True
        return self._com_ready

    def _ensure_enumerator(self) -> c_void_p | None:
        if self._p_enum and self._p_enum.value:
            return self._p_enum
        if not self._ensure_com():
            return None
        p_enum = c_void_p()
        hr = _ole32.CoCreateInstance(
            byref(_CLSID_MMDEVICE_ENUMERATOR),
            None,
            _CLSCTX_ALL,
            byref(_IID_IMMDEVICE_ENUMERATOR),
            byref(p_enum),
        )
        if hr >= 0 and p_enum.value:
            self._p_enum = p_enum
            return self._p_enum
        return None

    def release_peak_meters(self):
        """Release all cached IAudioMeterInformation pointers (called when flyout closes)."""
        for ptr in self._device_meters.values():
            _com_release(ptr)
        self._device_meters.clear()
        for ptrs in self._session_meters.values():
            for ptr in ptrs:
                _com_release(ptr)
        self._session_meters.clear()

    def trim_caches(self):
        self._meta_cache.clear()

    def close(self):
        self.release_peak_meters()
        _com_release(self._p_enum)
        self._p_enum = None
        self._meta_cache.clear()
        if self._com_ready:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass
            self._com_ready = False

    # ---- Low-level device helpers ----

    def _get_device_id(self, p_dev: c_void_p) -> str:
        dvt = ctypes.cast(p_dev, POINTER(POINTER(c_void_p)))[0]
        pid_p = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(dvt[5])(p_dev, byref(pid_p))
        if hr >= 0 and pid_p.value:
            try:
                return ctypes.wstring_at(pid_p.value)
            finally:
                _ole32.CoTaskMemFree(pid_p)
        return ""

    def _get_default_device_id(self, p_enum: c_void_p, role: int) -> str:
        evt = ctypes.cast(p_enum, POINTER(POINTER(c_void_p)))[0]
        p_dev = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint, c_uint, POINTER(c_void_p))(evt[4])(
            p_enum, _E_RENDER, role, byref(p_dev)
        )
        if hr >= 0 and p_dev.value:
            try:
                return self._get_device_id(p_dev)
            finally:
                _com_release(p_dev)
        return ""

    def _get_device_by_id(self, p_enum: c_void_p, device_id: str) -> c_void_p | None:
        if not device_id:
            return None
        evt = ctypes.cast(p_enum, POINTER(POINTER(c_void_p)))[0]
        p_dev = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_wchar_p, POINTER(c_void_p))(evt[5])(
            p_enum, device_id, byref(p_dev)
        )
        if hr >= 0 and p_dev.value:
            return p_dev
        return None

    def _read_device_props(self, p_dev: c_void_p) -> tuple[str, str, str, str, int]:
        """Return (friendly_name, device_desc, iface_name, icon_path, form_factor)."""
        dvt = ctypes.cast(p_dev, POINTER(POINTER(c_void_p)))[0]
        p_ps = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_ulong, POINTER(c_void_p))(dvt[4])(p_dev, _STGM_READ, byref(p_ps))
        if hr < 0 or not p_ps.value:
            return "音频输出设备", "", "", "", FORM_SPEAKERS

        try:
            psvt = ctypes.cast(p_ps, POINTER(POINTER(c_void_p)))[0]
            get_val = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT))(psvt[5])

            def _read_str(pkey: _PROPERTYKEY) -> str:
                pv = _PROPVARIANT()
                try:
                    if get_val(p_ps, byref(pkey), byref(pv)) >= 0 and pv.vt == _VT_LPWSTR and pv.val:
                        return ctypes.wstring_at(pv.val)
                finally:
                    _ole32.PropVariantClear(byref(pv))
                return ""

            def _read_u32(pkey: _PROPERTYKEY, default: int) -> int:
                pv = _PROPVARIANT()
                try:
                    if get_val(p_ps, byref(pkey), byref(pv)) >= 0 and pv.vt == _VT_UI4:
                        return int(pv.val or 0) & 0xFFFFFFFF
                finally:
                    _ole32.PropVariantClear(byref(pv))
                return default

            friendly = _read_str(_PKEY_DEVICE_FRIENDLY_NAME)
            desc = _read_str(_PKEY_DEVICE_DESC)
            iface = _read_str(_PKEY_DEVICE_IFACE_NAME)
            icon = _read_str(_PKEY_DEVICE_ICON_PATH)
            form = _read_u32(_PKEY_ENDPOINT_FORM_FACTOR, FORM_SPEAKERS)
            return friendly or desc or "音频输出设备", desc, iface, icon, form
        finally:
            _com_release(p_ps)

    def _activate(self, p_dev: c_void_p, iid: _GUID) -> c_void_p | None:
        dvt = ctypes.cast(p_dev, POINTER(POINTER(c_void_p)))[0]
        out = c_void_p()
        hr = ctypes.WINFUNCTYPE(
            c_long, c_void_p, POINTER(_GUID), c_ulong, c_void_p, POINTER(c_void_p)
        )(dvt[3])(p_dev, byref(iid), _CLSCTX_ALL, None, byref(out))
        if hr >= 0 and out.value:
            return out
        return None

    def _read_endpoint_volume(self, p_dev: c_void_p) -> tuple[float, bool]:
        p_vol = self._activate(p_dev, _IID_IAUDIO_ENDPOINT_VOLUME)
        if not p_vol:
            return 0.0, False
        try:
            vvt = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
            lvl = c_float(0.0)
            mut = c_long(0)
            hr1 = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(vvt[9])(p_vol, byref(lvl))
            hr2 = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_long))(vvt[15])(p_vol, byref(mut))
            vol = max(0.0, min(1.0, float(lvl.value))) if hr1 >= 0 else 0.0
            muted = bool(mut.value) if hr2 >= 0 else False
            return vol, muted
        finally:
            _com_release(p_vol)

    def _read_peak(self, p_meter: c_void_p | None) -> float:
        if not p_meter or not p_meter.value:
            return 0.0
        try:
            mvt = ctypes.cast(p_meter, POINTER(POINTER(c_void_p)))[0]
            pk = c_float(0.0)
            hr = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(mvt[3])(p_meter, byref(pk))
            if hr >= 0:
                return max(0.0, min(1.0, float(pk.value)))
        except Exception:
            pass
        return 0.0

    # ---- Fast Default Device Summary (for closed-flyout tray sync) ----

    def get_default_summary(self) -> tuple[str, str, float, bool] | None:
        """Ultra-fast read of default playback device (id, friendly_name, volume, muted)."""
        p_enum = self._ensure_enumerator()
        if not p_enum:
            return None
        evt = ctypes.cast(p_enum, POINTER(POINTER(c_void_p)))[0]
        p_dev = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint, c_uint, POINTER(c_void_p))(evt[4])(
            p_enum, _E_RENDER, _E_MULTIMEDIA, byref(p_dev)
        )
        if hr < 0 or not p_dev.value:
            # Reset enumerator on unexpected RPC/service failure so next poll auto-recovers
            if hr != -2147023728:  # E_NOTFOUND (no audio device plugged in)
                _com_release(self._p_enum)
                self._p_enum = None
            return None
        try:
            dev_id = self._get_device_id(p_dev)
            friendly, _, _, _, _ = self._read_device_props(p_dev)
            vol, muted = self._read_endpoint_volume(p_dev)
            return dev_id, friendly, vol, muted
        finally:
            _com_release(p_dev)

    # ---- Full Audio Snapshot + Optional Peak Meter Cache ----

    def _enumerate_device_sessions(
        self,
        p_dev: c_void_p,
        device_id: str,
        cache_meters: bool,
    ) -> tuple[AudioSessionInfo, ...]:
        p_sm2 = self._activate(p_dev, _IID_IAUDIO_SESSION_MANAGER2)
        if not p_sm2:
            return ()

        grouped: dict[str, dict] = {}
        try:
            smvt = ctypes.cast(p_sm2, POINTER(POINTER(c_void_p)))[0]
            p_se = c_void_p()
            hr = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(smvt[5])(p_sm2, byref(p_se))
            if hr < 0 or not p_se.value:
                return ()
            try:
                sevt = ctypes.cast(p_se, POINTER(POINTER(c_void_p)))[0]
                scnt = c_int(0)
                if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_int))(sevt[3])(p_se, byref(scnt)) < 0:
                    return ()

                for j in range(max(0, scnt.value)):
                    p_sc = c_void_p()
                    if ctypes.WINFUNCTYPE(c_long, c_void_p, c_int, POINTER(c_void_p))(sevt[4])(p_se, j, byref(p_sc)) < 0:
                        continue
                    if not p_sc.value:
                        continue

                    p_sc2 = None
                    p_sav = None
                    p_meter = None
                    meter_kept = False
                    try:
                        p_sc2 = _com_qi(p_sc, _IID_IAUDIO_SESSION_CONTROL2)
                        p_sav = _com_qi(p_sc, _IID_ISIMPLE_AUDIO_VOLUME)
                        if not p_sc2 or not p_sav:
                            continue

                        sc2vt = ctypes.cast(p_sc2, POINTER(POINTER(c_void_p)))[0]
                        state = c_int(0)
                        ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_int))(sc2vt[3])(p_sc2, byref(state))
                        if state.value == _SESSION_STATE_EXPIRED:
                            continue

                        is_sys = ctypes.WINFUNCTYPE(c_long, c_void_p)(sc2vt[15])(p_sc2) == 0
                        pid_val = c_ulong(0)
                        ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_ulong))(sc2vt[14])(p_sc2, byref(pid_val))
                        pid = int(pid_val.value)

                        exe_path = ""
                        if not is_sys and pid > 0:
                            exe_path, alive = _query_process_info(pid)
                            if not alive and state.value != _SESSION_STATE_ACTIVE:
                                continue
                            if exe_path and os.path.basename(exe_path).lower() in _IGNORED_EXES:
                                continue

                        # Read raw display name, icon path, session instance id, grouping param
                        def _read_session_str(slot: int) -> str:
                            p_str = c_void_p()
                            if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(sc2vt[slot])(p_sc2, byref(p_str)) >= 0:
                                if p_str.value:
                                    try:
                                        return ctypes.wstring_at(p_str.value)
                                    finally:
                                        _ole32.CoTaskMemFree(p_str)
                            return ""

                        raw_dn = _read_session_str(4)
                        raw_icon = _read_session_str(6)
                        inst_id = _read_session_str(13) or _read_session_str(12)

                        grp_guid = _GUID()
                        grp_guid_str = ""
                        if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(_GUID))(sc2vt[8])(p_sc2, byref(grp_guid)) >= 0:
                            grp_guid_str = grp_guid.to_str()

                        savvt = ctypes.cast(p_sav, POINTER(POINTER(c_void_p)))[0]
                        sv = c_float(1.0)
                        sm = c_long(0)
                        ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(savvt[4])(p_sav, byref(sv))
                        ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_long))(savvt[6])(p_sav, byref(sm))
                        vol = max(0.0, min(1.0, float(sv.value)))
                        muted = bool(sm.value)

                        p_meter = _com_qi(p_sc, _IID_IAUDIO_METER_INFO)
                        peak = self._read_peak(p_meter)

                        gkey = build_session_group_key(is_sys, exe_path, grp_guid_str, pid, inst_id)
                        is_active = (state.value == _SESSION_STATE_ACTIVE)

                        if cache_meters and p_meter:
                            self._session_meters.setdefault((device_id, gkey), []).append(p_meter)
                            meter_kept = True

                        entry = grouped.get(gkey)
                        if entry is None:
                            disp = self._meta_cache.resolve_name(is_sys, raw_dn, exe_path, pid)
                            grouped[gkey] = {
                                "group_key": gkey,
                                "session_ids": [inst_id] if inst_id else [],
                                "pids": [pid] if pid > 0 else [],
                                "display_name": disp,
                                "exe_path": exe_path,
                                "icon_path": raw_icon,
                                "volume": vol,
                                "muted": muted,
                                "peak": peak,
                                "is_active": is_active,
                                "is_system_sounds": is_sys,
                            }
                        else:
                            if inst_id and inst_id not in entry["session_ids"]:
                                entry["session_ids"].append(inst_id)
                            if pid > 0 and pid not in entry["pids"]:
                                entry["pids"].append(pid)
                            entry["peak"] = max(entry["peak"], peak)
                            if is_active and not entry["is_active"]:
                                entry["is_active"] = True
                                entry["volume"] = vol
                                entry["muted"] = muted
                            else:
                                entry["muted"] = entry["muted"] and muted
                            if not entry["icon_path"] and raw_icon:
                                entry["icon_path"] = raw_icon
                            if not entry["exe_path"] and exe_path:
                                entry["exe_path"] = exe_path
                    finally:
                        if not meter_kept:
                            _com_release(p_meter)
                        _com_release(p_sav)
                        _com_release(p_sc2)
                        _com_release(p_sc)
            finally:
                _com_release(p_se)
        finally:
            _com_release(p_sm2)

        sessions = [
            AudioSessionInfo(
                group_key=e["group_key"],
                session_ids=tuple(e["session_ids"]),
                pids=tuple(e["pids"]),
                display_name=e["display_name"],
                exe_path=e["exe_path"],
                icon_path=e["icon_path"],
                volume=e["volume"],
                muted=e["muted"],
                peak=e["peak"],
                is_active=e["is_active"],
                is_system_sounds=e["is_system_sounds"],
                device_id=device_id,
            )
            for e in grouped.values()
        ]
        # Stable alphabetical order with System Sounds cleanly at top (prevents sliders jumping while dragging!)
        sessions.sort(key=lambda s: (0 if s.is_system_sounds else 1, s.display_name.lower(), s.group_key))
        return tuple(sessions)

    def snapshot(self, include_all_sessions: bool = False, cache_meters: bool = False) -> AudioSnapshot:
        """Enumerate all active playback devices and sessions."""
        if cache_meters:
            self.release_peak_meters()

        p_enum = self._ensure_enumerator()
        if not p_enum:
            return AudioSnapshot(timestamp=time.monotonic())

        def_id = self._get_default_device_id(p_enum, _E_MULTIMEDIA) or self._get_default_device_id(p_enum, _E_CONSOLE)
        def_comm_id = self._get_default_device_id(p_enum, _E_COMMUNICATIONS)

        evt = ctypes.cast(p_enum, POINTER(POINTER(c_void_p)))[0]
        p_col = c_void_p()
        hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint, c_ulong, POINTER(c_void_p))(evt[3])(
            p_enum, _E_RENDER, _DEVICE_STATE_ACTIVE, byref(p_col)
        )
        if hr < 0 or not p_col.value:
            return AudioSnapshot(default_device_id=def_id, default_comm_device_id=def_comm_id, timestamp=time.monotonic())

        devices: list[AudioDeviceInfo] = []
        try:
            cvt = ctypes.cast(p_col, POINTER(POINTER(c_void_p)))[0]
            cnt = c_uint(0)
            if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_uint))(cvt[3])(p_col, byref(cnt)) < 0:
                cnt.value = 0

            for i in range(cnt.value):
                p_dev = c_void_p()
                if ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint, POINTER(c_void_p))(cvt[4])(p_col, i, byref(p_dev)) < 0:
                    continue
                if not p_dev.value:
                    continue
                try:
                    dev_id = self._get_device_id(p_dev)
                    if not dev_id:
                        continue
                    friendly, desc, iface, icon_path, form = self._read_device_props(p_dev)
                    short_name, sub_desc = parse_device_display_parts(friendly, desc, iface)
                    vol, muted = self._read_endpoint_volume(p_dev)
                    is_def = (dev_id == def_id)
                    is_comm = (dev_id == def_comm_id)

                    need_sessions = include_all_sessions or is_def or (not def_id and i == 0)
                    p_meter = self._activate(p_dev, _IID_IAUDIO_METER_INFO) if need_sessions else None
                    peak = self._read_peak(p_meter)
                    if cache_meters and p_meter and need_sessions:
                        self._device_meters[dev_id] = p_meter
                    else:
                        _com_release(p_meter)

                    sessions = self._enumerate_device_sessions(p_dev, dev_id, cache_meters=cache_meters) if need_sessions else ()
                    devices.append(AudioDeviceInfo(
                        device_id=dev_id,
                        friendly_name=friendly,
                        short_name=short_name,
                        device_desc=sub_desc,
                        icon_path=icon_path,
                        form_factor=form,
                        volume=vol,
                        muted=muted,
                        peak=peak,
                        is_default=is_def,
                        is_default_comm=is_comm,
                        sessions=sessions,
                    ))
                finally:
                    _com_release(p_dev)
        finally:
            _com_release(p_col)

        # Put default device first, then alphabetical by friendly name
        devices.sort(key=lambda d: (0 if d.is_default else 1, d.friendly_name.lower(), d.device_id))
        return AudioSnapshot(
            default_device_id=def_id,
            default_comm_device_id=def_comm_id,
            devices=tuple(devices),
            timestamp=time.monotonic(),
        )

    def sample_cached_peaks(self) -> tuple[dict[str, float], dict[tuple[str, str], float]]:
        """Read cached IAudioMeterInformation peak levels (<0.2ms, zero enumeration)."""
        dev_peaks: dict[str, float] = {}
        sess_peaks: dict[tuple[str, str], float] = {}
        for dev_id, ptr in list(self._device_meters.items()):
            dev_peaks[dev_id] = self._read_peak(ptr)
        for key, ptrs in list(self._session_meters.items()):
            mx = 0.0
            for ptr in ptrs:
                v = self._read_peak(ptr)
                if v > mx:
                    mx = v
            sess_peaks[key] = mx
        return dev_peaks, sess_peaks

    # ---- Device & Session Control ----

    def set_device_volume(self, device_id: str, level: float, auto_unmute: bool = True) -> bool:
        p_enum = self._ensure_enumerator()
        if not p_enum:
            return False
        p_dev = self._get_device_by_id(p_enum, device_id)
        if not p_dev:
            return False
        try:
            p_vol = self._activate(p_dev, _IID_IAUDIO_ENDPOINT_VOLUME)
            if not p_vol:
                return False
            try:
                clamped = max(0.0, min(1.0, float(level)))
                vvt = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
                hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_float, c_void_p)(vvt[7])(p_vol, c_float(clamped), None)
                if hr >= 0 and auto_unmute and clamped > 0.0:
                    mut = c_long(0)
                    if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_long))(vvt[15])(p_vol, byref(mut)) >= 0 and mut.value:
                        ctypes.WINFUNCTYPE(c_long, c_void_p, c_long, c_void_p)(vvt[14])(p_vol, 0, None)
                return hr >= 0
            finally:
                _com_release(p_vol)
        finally:
            _com_release(p_dev)

    def set_device_mute(self, device_id: str, muted: bool) -> bool:
        p_enum = self._ensure_enumerator()
        if not p_enum:
            return False
        p_dev = self._get_device_by_id(p_enum, device_id)
        if not p_dev:
            return False
        try:
            p_vol = self._activate(p_dev, _IID_IAUDIO_ENDPOINT_VOLUME)
            if not p_vol:
                return False
            try:
                vvt = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
                hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_long, c_void_p)(vvt[14])(p_vol, 1 if muted else 0, None)
                return hr >= 0
            finally:
                _com_release(p_vol)
        finally:
            _com_release(p_dev)

    def toggle_default_mute(self) -> tuple[str, float, bool] | None:
        summary = self.get_default_summary()
        if not summary:
            return None
        dev_id, _name, vol, muted = summary
        target = not muted
        if self.set_device_mute(dev_id, target):
            return dev_id, vol, target
        return dev_id, vol, muted

    def _for_each_matching_session(self, device_id: str, group_key: str, fn) -> bool:
        p_enum = self._ensure_enumerator()
        if not p_enum:
            return False
        p_dev = self._get_device_by_id(p_enum, device_id)
        if not p_dev:
            return False
        updated = False
        try:
            p_sm2 = self._activate(p_dev, _IID_IAUDIO_SESSION_MANAGER2)
            if not p_sm2:
                return False
            try:
                smvt = ctypes.cast(p_sm2, POINTER(POINTER(c_void_p)))[0]
                p_se = c_void_p()
                if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(smvt[5])(p_sm2, byref(p_se)) < 0 or not p_se.value:
                    return False
                try:
                    sevt = ctypes.cast(p_se, POINTER(POINTER(c_void_p)))[0]
                    scnt = c_int(0)
                    if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_int))(sevt[3])(p_se, byref(scnt)) < 0:
                        return False
                    for j in range(max(0, scnt.value)):
                        p_sc = c_void_p()
                        if ctypes.WINFUNCTYPE(c_long, c_void_p, c_int, POINTER(c_void_p))(sevt[4])(p_se, j, byref(p_sc)) < 0 or not p_sc.value:
                            continue
                        p_sc2 = None
                        p_sav = None
                        try:
                            p_sc2 = _com_qi(p_sc, _IID_IAUDIO_SESSION_CONTROL2)
                            p_sav = _com_qi(p_sc, _IID_ISIMPLE_AUDIO_VOLUME)
                            if not p_sc2 or not p_sav:
                                continue
                            sc2vt = ctypes.cast(p_sc2, POINTER(POINTER(c_void_p)))[0]
                            is_sys = ctypes.WINFUNCTYPE(c_long, c_void_p)(sc2vt[15])(p_sc2) == 0
                            pid_val = c_ulong(0)
                            ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_ulong))(sc2vt[14])(p_sc2, byref(pid_val))
                            pid = int(pid_val.value)
                            exe_path = ""
                            if not is_sys and pid > 0:
                                exe_path, _ = _query_process_info(pid)
                            grp_guid = _GUID()
                            grp_str = ""
                            if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(_GUID))(sc2vt[8])(p_sc2, byref(grp_guid)) >= 0:
                                grp_str = grp_guid.to_str()
                            inst_id = ""
                            p_str = c_void_p()
                            if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(sc2vt[13])(p_sc2, byref(p_str)) >= 0 and p_str.value:
                                try:
                                    inst_id = ctypes.wstring_at(p_str.value)
                                finally:
                                    _ole32.CoTaskMemFree(p_str)
                            gkey = build_session_group_key(is_sys, exe_path, grp_str, pid, inst_id)
                            if gkey == group_key:
                                if fn(p_sav):
                                    updated = True
                        finally:
                            _com_release(p_sav)
                            _com_release(p_sc2)
                            _com_release(p_sc)
                finally:
                    _com_release(p_se)
            finally:
                _com_release(p_sm2)
        finally:
            _com_release(p_dev)
        return updated

    def set_session_volume(self, device_id: str, group_key: str, level: float, auto_unmute: bool = True) -> bool:
        clamped = max(0.0, min(1.0, float(level)))

        def _apply(p_sav: c_void_p) -> bool:
            savvt = ctypes.cast(p_sav, POINTER(POINTER(c_void_p)))[0]
            hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_float, c_void_p)(savvt[3])(p_sav, c_float(clamped), None)
            if hr >= 0 and auto_unmute and clamped > 0.0:
                mut = c_long(0)
                if ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_long))(savvt[6])(p_sav, byref(mut)) >= 0 and mut.value:
                    ctypes.WINFUNCTYPE(c_long, c_void_p, c_long, c_void_p)(savvt[5])(p_sav, 0, None)
            return hr >= 0

        return self._for_each_matching_session(device_id, group_key, _apply)

    def set_session_mute(self, device_id: str, group_key: str, muted: bool) -> bool:
        val = 1 if muted else 0

        def _apply(p_sav: c_void_p) -> bool:
            savvt = ctypes.cast(p_sav, POINTER(POINTER(c_void_p)))[0]
            hr = ctypes.WINFUNCTYPE(c_long, c_void_p, c_long, c_void_p)(savvt[5])(p_sav, val, None)
            return hr >= 0

        return self._for_each_matching_session(device_id, group_key, _apply)

    def set_default_device(self, device_id: str, include_comm: bool = True) -> bool:
        """Switch Windows default playback device via IPolicyConfig::SetDefaultEndpoint."""
        if not device_id or not self._ensure_com():
            return False
        p_pc = c_void_p()
        hr = _ole32.CoCreateInstance(
            byref(_CLSID_POLICY_CONFIG),
            None,
            _CLSCTX_ALL,
            byref(_IID_IPOLICY_CONFIG),
            byref(p_pc),
        )
        if hr < 0 or not p_pc.value:
            return False
        try:
            vt = ctypes.cast(p_pc, POINTER(POINTER(c_void_p)))[0]
            # IPolicyConfig::SetDefaultEndpoint is vtable index 13 (IUnknown 3 + 10)
            set_def = ctypes.WINFUNCTYPE(c_long, c_void_p, c_wchar_p, c_uint)(vt[13])
            roles = (_E_CONSOLE, _E_MULTIMEDIA, _E_COMMUNICATIONS) if include_comm else (_E_CONSOLE, _E_MULTIMEDIA)
            ok = False
            for role in roles:
                if set_def(p_pc, device_id, role) >= 0:
                    ok = True
            return ok
        finally:
            _com_release(p_pc)

    def move_app_to_device(self, pids: tuple[int, ...], target_device_id: str | None) -> bool:
        """Route a running process to target_device_id (or None to reset to system default)."""
        if not pids or not _combase or not self._ensure_com():
            return False

        cname = "Windows.Media.Internal.AudioPolicyConfig"
        h_class = c_void_p()
        if _combase.WindowsCreateString(cname, len(cname), byref(h_class)) < 0 or not h_class.value:
            return False

        p_factory = c_void_p()
        try:
            for iid in (_IID_AUDIO_POLICY_21H2, _IID_AUDIO_POLICY_DOWNLEVEL):
                hr = _combase.RoGetActivationFactory(h_class, byref(iid), byref(p_factory))
                if hr >= 0 and p_factory.value:
                    break
        finally:
            _combase.WindowsDeleteString(h_class)

        if not p_factory.value:
            return False

        h_dev = c_void_p(0)
        formatted = format_policy_endpoint_id(target_device_id)
        try:
            if formatted:
                if _combase.WindowsCreateString(formatted, len(formatted), byref(h_dev)) < 0:
                    return False
            vt = ctypes.cast(p_factory, POINTER(POINTER(c_void_p)))[0]
            # IInspectable (6) + method index 19 = vtable slot 25: SetPersistedDefaultAudioEndpoint
            set_persisted = ctypes.WINFUNCTYPE(c_long, c_void_p, c_ulong, c_uint, c_uint, c_void_p)(vt[25])
            ok = False
            for pid in pids:
                if pid <= 0:
                    continue
                for role in (_E_CONSOLE, _E_MULTIMEDIA):
                    if set_persisted(p_factory, int(pid), _E_RENDER, role, h_dev) >= 0:
                        ok = True
            return ok
        finally:
            if h_dev.value:
                _combase.WindowsDeleteString(h_dev)
            _com_release(p_factory)


# ---------------------------------------------------------------------------
# Dedicated Background Audio Service (Zero UI Thread Stalls!)
# ---------------------------------------------------------------------------

class AudioServiceWorker(QObject):
    """Qt bridge owning one dedicated STA COM thread for zero-jank EarTrumpet operation."""

    defaultSummaryUpdated = Signal(str, str, float, bool)   # (dev_id, friendly_name, vol, muted)
    snapshotUpdated = Signal(object)                        # AudioSnapshot
    peaksUpdated = Signal(object, object)                   # (dev_peaks dict, sess_peaks dict)
    defaultDeviceChanged = Signal(str)                      # new_default_device_id

    IDLE_POLL_SEC = 1.5
    OPEN_SNAPSHOT_SEC = 0.65
    OPEN_PEAK_SEC = 0.045

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_evt = threading.Event()
        self._cmd_q: queue.Queue[tuple] = queue.Queue()
        self._state_lock = threading.Lock()
        self._flyout_open = False
        self._include_all_sessions = False
        self._last_default_id = ""
        self._last_summary_sig: tuple | None = None
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run, name="AuroraAudioWorker", daemon=True)
        self._thread.start()

    def shutdown(self):
        self._stop_evt.set()
        self._cmd_q.put(("stop",))
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=0.6)
        self._thread = None

    def set_flyout_active(self, active: bool, include_all_sessions: bool = False):
        with self._state_lock:
            self._flyout_open = bool(active)
            self._include_all_sessions = bool(include_all_sessions)
        self._cmd_q.put(("mode", bool(active), bool(include_all_sessions)))

    def request_refresh(self, include_all_sessions: bool | None = None):
        if include_all_sessions is not None:
            with self._state_lock:
                self._include_all_sessions = bool(include_all_sessions)
        self._cmd_q.put(("refresh",))

    def set_device_volume(self, device_id: str, volume: float):
        self._cmd_q.put(("set_dev_vol", device_id, float(volume)))

    def set_device_mute(self, device_id: str, muted: bool):
        self._cmd_q.put(("set_dev_mute", device_id, bool(muted)))

    def toggle_default_mute(self):
        self._cmd_q.put(("toggle_def_mute",))

    def set_session_volume(self, device_id: str, group_key: str, volume: float):
        self._cmd_q.put(("set_sess_vol", device_id, group_key, float(volume)))

    def set_session_mute(self, device_id: str, group_key: str, muted: bool):
        self._cmd_q.put(("set_sess_mute", device_id, group_key, bool(muted)))

    def set_default_device(self, device_id: str, include_comm: bool = True):
        self._cmd_q.put(("set_def_dev", device_id, bool(include_comm)))

    def move_app_to_device(self, pids: tuple[int, ...], target_device_id: str | None):
        self._cmd_q.put(("move_app", tuple(pids), target_device_id))

    def trim_caches(self):
        self._cmd_q.put(("trim",))

    def _safe_emit(self, sig, *args):
        if self._stop_evt.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _emit_summary(self, dev_id: str, friendly: str, vol: float, muted: bool):
        if dev_id and self._last_default_id and dev_id != self._last_default_id:
            self._last_default_id = dev_id
            self._safe_emit(self.defaultDeviceChanged, dev_id)
        elif dev_id and not self._last_default_id:
            self._last_default_id = dev_id

        sig = (dev_id, friendly, int(round(vol * 100)), muted)
        if sig != self._last_summary_sig:
            self._last_summary_sig = sig
            self._safe_emit(self.defaultSummaryUpdated, dev_id, friendly, vol, muted)

    def _drain_and_coalesce_commands(self, first: tuple) -> list[tuple]:
        """Drain queued commands (including first) and coalesce rapid slider drags."""
        raw: list[tuple] = [first]
        while True:
            try:
                raw.append(self._cmd_q.get_nowait())
            except queue.Empty:
                break
        if len(raw) <= 1:
            return raw

        # Keep only the latest volume command per (kind, device_id[, group_key])
        latest_idx: dict[tuple, int] = {}
        for idx, cmd in enumerate(raw):
            op = cmd[0]
            if op == "set_dev_vol":
                latest_idx[("dev_vol", cmd[1])] = idx
            elif op == "set_sess_vol":
                latest_idx[("sess_vol", cmd[1], cmd[2])] = idx
            elif op == "refresh":
                latest_idx[("refresh",)] = idx

        out: list[tuple] = []
        for idx, cmd in enumerate(raw):
            op = cmd[0]
            if op == "set_dev_vol" and latest_idx.get(("dev_vol", cmd[1])) != idx:
                continue
            if op == "set_sess_vol" and latest_idx.get(("sess_vol", cmd[1], cmd[2])) != idx:
                continue
            if op == "refresh" and latest_idx.get(("refresh",)) != idx:
                continue
            out.append(cmd)
        return out

    def _run(self):
        engine = WindowsAudioEngine()
        last_idle_ts = 0.0
        last_snap_ts = 0.0
        last_peak_ts = 0.0

        try:
            # Initial lightweight device list + summary so right-click device switcher is ready immediately
            init_snap = engine.snapshot(include_all_sessions=False, cache_meters=False)
            if init_snap.default_device is not None:
                d = init_snap.default_device
                self._emit_summary(d.device_id, d.friendly_name, d.volume, d.muted)
            self._safe_emit(self.snapshotUpdated, init_snap)
            last_idle_ts = time.monotonic()

            while not self._stop_evt.is_set():
                with self._state_lock:
                    is_open = self._flyout_open
                    all_sess = self._include_all_sessions

                now = time.monotonic()
                if is_open:
                    wait_s = min(
                        max(0.005, self.OPEN_PEAK_SEC - (now - last_peak_ts)),
                        max(0.005, self.OPEN_SNAPSHOT_SEC - (now - last_snap_ts)),
                    )
                else:
                    wait_s = max(0.02, self.IDLE_POLL_SEC - (now - last_idle_ts))

                try:
                    first = self._cmd_q.get(timeout=wait_s)
                    cmds = self._drain_and_coalesce_commands(first)
                except queue.Empty:
                    cmds = []

                if self._stop_evt.is_set():
                    break

                need_snap = False
                need_summary = False

                for cmd in cmds:
                    op = cmd[0]
                    if op == "stop":
                        return
                    elif op == "mode":
                        active, inc_all = cmd[1], cmd[2]
                        if not active:
                            engine.release_peak_meters()
                        else:
                            is_open = True
                            all_sess = inc_all
                            need_snap = True
                    elif op == "refresh":
                        need_snap = True
                    elif op == "set_dev_vol":
                        engine.set_device_volume(cmd[1], cmd[2])
                        need_summary = True
                    elif op == "set_dev_mute":
                        engine.set_device_mute(cmd[1], cmd[2])
                        need_snap = is_open
                        need_summary = True
                    elif op == "toggle_def_mute":
                        engine.toggle_default_mute()
                        need_snap = is_open
                        need_summary = True
                    elif op == "set_sess_vol":
                        engine.set_session_volume(cmd[1], cmd[2], cmd[3])
                    elif op == "set_sess_mute":
                        engine.set_session_mute(cmd[1], cmd[2], cmd[3])
                        need_snap = is_open
                    elif op == "set_def_dev":
                        if engine.set_default_device(cmd[1], include_comm=cmd[2]):
                            self._last_default_id = cmd[1]
                            self._safe_emit(self.defaultDeviceChanged, cmd[1])
                            need_snap = True
                            need_summary = True
                    elif op == "move_app":
                        engine.move_app_to_device(cmd[1], cmd[2])
                        need_snap = True
                    elif op == "trim":
                        engine.trim_caches()

                with self._state_lock:
                    is_open = self._flyout_open
                    all_sess = self._include_all_sessions

                now = time.monotonic()

                if need_snap or (is_open and (now - last_snap_ts) >= self.OPEN_SNAPSHOT_SEC):
                    snap = engine.snapshot(include_all_sessions=(all_sess if is_open else False), cache_meters=is_open)
                    last_snap_ts = time.monotonic()
                    last_peak_ts = last_snap_ts
                    last_idle_ts = last_snap_ts
                    if snap.default_device is not None:
                        d = snap.default_device
                        self._emit_summary(d.device_id, d.friendly_name, d.volume, d.muted)
                    self._safe_emit(self.snapshotUpdated, snap)
                elif is_open and (now - last_peak_ts) >= self.OPEN_PEAK_SEC:
                    dev_peaks, sess_peaks = engine.sample_cached_peaks()
                    last_peak_ts = time.monotonic()
                    self._safe_emit(self.peaksUpdated, dev_peaks, sess_peaks)
                    if need_summary:
                        summary = engine.get_default_summary()
                        if summary:
                            self._emit_summary(*summary)
                elif (not is_open) and (need_summary or (now - last_idle_ts) >= self.IDLE_POLL_SEC):
                    prev_def = self._last_default_id
                    summary = engine.get_default_summary()
                    last_idle_ts = time.monotonic()
                    if summary:
                        self._emit_summary(*summary)
                        if prev_def and summary[0] != prev_def:
                            snap = engine.snapshot(include_all_sessions=False, cache_meters=False)
                            self._safe_emit(self.snapshotUpdated, snap)
        except Exception:
            pass
        finally:
            engine.close()
