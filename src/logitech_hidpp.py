# -*- coding: utf-8 -*-
"""Native Logitech HID++ 2.0 Engine (Pure Python + Windows Win32 ctypes).

Zero external dependencies: talks directly to Logitech LIGHTSPEED / Bolt / Unifying
receivers and direct USB/Bluetooth Logitech mice using Windows setupapi.dll, hid.dll,
and kernel32.dll with asynchronous OVERLAPPED I/O and FILE_SHARE_READ|FILE_SHARE_WRITE
so it works standalone AND coexists peacefully with Logitech G HUB.

Supported HID++ 2.0 Features:
  - 0x0000 IRoot (protocol ping & feature lookup)
  - 0x0005 DeviceName (device marketing name & device type)
  - 0x1004 Unified Battery (real-time percentage + charging status)
  - 0x1001 Battery Voltage (mV -> accurate Li-Po percentage curve + charging flag)
  - 0x1000 Battery Status (legacy percentage + charging status)
  - 0x2201 Adjustable DPI (sensor DPI range/step/list, read & write current DPI)
  - 0x2202 Extended Adjustable DPI (HERO 2 X/Y DPI fallback)
  - 0x8060 Report Rate (supported polling rates bitmask, read & write 125~1000 Hz)
  - 0x8061 Extended Adjustable Report Rate (125~8000 Hz fallback)
  - 0x8100 Onboard Profiles (read current host/onboard mode)
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, create_string_buffer, sizeof, wintypes
from dataclasses import dataclass, field
import re
import struct
import threading
import time

LOGITECH_VID = 0x046D

# HID++ report IDs and packet lengths
REPORT_ID_SHORT = 0x10
REPORT_ID_LONG = 0x11
REPORT_LEN_SHORT = 7
REPORT_LEN_LONG = 20

# HID++ Usage Pages: 0xFF00 (USB / LIGHTSPEED / Unifying / Bolt), 0xFF43 (BLE HOGP)
HIDPP_USAGE_PAGES = (0xFF00, 0xFF43)

# Dedicated Software ID (nibble 1..15). 0x0A avoids 0x00 (device events) & 0x01 (G HUB).
DEFAULT_SW_ID = 0x0A

# HID++ 2.0 Feature IDs
FEAT_ROOT = 0x0000
FEAT_FEATURE_SET = 0x0001
FEAT_DEVICE_NAME = 0x0005
FEAT_WIRELESS_STATUS = 0x1D4B
FEAT_BATTERY_STATUS = 0x1000
FEAT_BATTERY_VOLTAGE = 0x1001
FEAT_UNIFIED_BATTERY = 0x1004
FEAT_ADJUSTABLE_DPI = 0x2201
FEAT_EXTENDED_DPI = 0x2202
FEAT_REPORT_RATE = 0x8060
FEAT_EXTENDED_REPORT_RATE = 0x8061
FEAT_ONBOARD_PROFILES = 0x8100

# Device types returned by 0x0005 getDeviceType
DEVICE_TYPE_MOUSE = 0x03
DEVICE_TYPE_TRACKBALL = 0x06
DEVICE_TYPE_TRACKPAD = 0x04

# Friendly marketing names for well-known Logitech receiver / mouse PIDs & raw names
_FRIENDLY_NAME_OVERRIDES: dict[tuple[int, str], str] = {
    (0xC547, "pro x wireless"): "PRO X SUPERLIGHT",
    (0xC094, "pro x wireless"): "PRO X SUPERLIGHT",
    (0xC54D, "pro x 2"): "PRO X SUPERLIGHT 2",
    (0xC09B, "pro x 2"): "PRO X SUPERLIGHT 2",
}

# Extended Report Rate (0x8061) bit index -> Hz mapping
EXTENDED_REPORT_RATES: tuple[tuple[int, int], ...] = (
    (0, 125),
    (1, 250),
    (2, 500),
    (3, 1000),
    (4, 2000),
    (5, 4000),
    (6, 8000),
)

# Li-Po discharge voltage curve (mV -> %) matching Solaar / Logitech firmware telemetry
_LIPO_VOLTAGE_CURVE: tuple[tuple[int, int], ...] = (
    (4186, 100),
    (4067, 90),
    (3989, 80),
    (3922, 70),
    (3859, 60),
    (3811, 50),
    (3778, 40),
    (3751, 30),
    (3717, 20),
    (3671, 10),
    (3646, 5),
    (3500, 0),
)

# Win32 constants
_DIGCF_PRESENT = 0x00000002
_DIGCF_DEVICEINTERFACE = 0x00000010
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0x00000000
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class _GUID(Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class _HIDD_ATTRIBUTES(Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", ctypes.c_ushort),
        ("ProductID", ctypes.c_ushort),
        ("VersionNumber", ctypes.c_ushort),
    ]


class _HIDP_CAPS(Structure):
    _fields_ = [
        ("Usage", ctypes.c_ushort),
        ("UsagePage", ctypes.c_ushort),
        ("InputReportByteLength", ctypes.c_ushort),
        ("OutputReportByteLength", ctypes.c_ushort),
        ("FeatureReportByteLength", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort * 17),
        ("NumberLinkCollectionNodes", ctypes.c_ushort),
        ("NumberInputButtonCaps", ctypes.c_ushort),
        ("NumberInputValueCaps", ctypes.c_ushort),
        ("NumberInputDataIndices", ctypes.c_ushort),
        ("NumberOutputButtonCaps", ctypes.c_ushort),
        ("NumberOutputValueCaps", ctypes.c_ushort),
        ("NumberOutputDataIndices", ctypes.c_ushort),
        ("NumberFeatureButtonCaps", ctypes.c_ushort),
        ("NumberFeatureValueCaps", ctypes.c_ushort),
        ("NumberFeatureDataIndices", ctypes.c_ushort),
    ]


class _OVERLAPPED(Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_WIN32_LOCK = threading.Lock()
_WIN32_LIBS: tuple | None = None


def _get_win32_libs():
    global _WIN32_LIBS
    if _WIN32_LIBS is not None:
        return _WIN32_LIBS
    with _WIN32_LOCK:
        if _WIN32_LIBS is not None:
            return _WIN32_LIBS
        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        hid = ctypes.WinDLL("hid", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        hid.HidD_GetHidGuid.argtypes = [POINTER(_GUID)]
        hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, POINTER(_HIDD_ATTRIBUTES)]
        hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
        hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, POINTER(ctypes.c_void_p)]
        hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
        hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
        hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
        hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, POINTER(_HIDP_CAPS)]
        hid.HidP_GetCaps.restype = ctypes.c_long
        hid.HidD_SetNumInputBuffers.argtypes = [wintypes.HANDLE, wintypes.ULONG]
        hid.HidD_SetNumInputBuffers.restype = wintypes.BOOLEAN
        hid.HidD_FlushQueue.argtypes = [wintypes.HANDLE]
        hid.HidD_FlushQueue.restype = wintypes.BOOLEAN

        setupapi.SetupDiGetClassDevsW.argtypes = [POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
        setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
        setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, POINTER(_GUID), wintypes.DWORD, POINTER(_SP_DEVICE_INTERFACE_DATA)
        ]
        setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
        setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
            ctypes.c_void_p, POINTER(_SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
            wintypes.DWORD, POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
        setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        kernel32.SetEvent.restype = wintypes.BOOL
        kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
        kernel32.ResetEvent.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, POINTER(wintypes.DWORD), POINTER(_OVERLAPPED)
        ]
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, POINTER(wintypes.DWORD), POINTER(_OVERLAPPED)
        ]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.WaitForMultipleObjects.argtypes = [
            wintypes.DWORD, POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD
        ]
        kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
        kernel32.GetOverlappedResult.argtypes = [
            wintypes.HANDLE, POINTER(_OVERLAPPED), POINTER(wintypes.DWORD), wintypes.BOOL
        ]
        kernel32.GetOverlappedResult.restype = wintypes.BOOL
        kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, POINTER(_OVERLAPPED)]
        kernel32.CancelIoEx.restype = wintypes.BOOL

        _WIN32_LIBS = (setupapi, hid, kernel32)
        return _WIN32_LIBS


# ---------------------------------------------------------------------------
# Pure Protocol Helpers (100% deterministic & unit-testable without hardware)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DpiCapabilities:
    min_dpi: int = 100
    max_dpi: int = 25600
    step: int = 50
    discrete_values: tuple[int, ...] = ()

    def snap(self, dpi: int) -> int:
        val = int(round(dpi))
        if self.discrete_values:
            return min(self.discrete_values, key=lambda v: abs(v - val))
        clamped = max(self.min_dpi, min(self.max_dpi, val))
        step = max(1, int(self.step))
        offset = clamped - self.min_dpi
        snapped = self.min_dpi + int(round(offset / step)) * step
        return max(self.min_dpi, min(self.max_dpi, snapped))


@dataclass(frozen=True)
class LogitechBatteryReading:
    percent: int | None
    charging: bool = False
    voltage_mv: int | None = None
    feature_id: int = 0
    status_code: int = 0


@dataclass(frozen=True)
class LogitechMouseState:
    connected: bool = False
    name: str = ""
    raw_name: str = ""
    vid: int = LOGITECH_VID
    pid: int = 0
    device_index: int = 0
    protocol: str = ""
    battery_percent: int | None = None
    charging: bool = False
    current_dpi: int | None = None
    default_dpi: int | None = None
    dpi_caps: DpiCapabilities = field(default_factory=DpiCapabilities)
    current_report_rate: int | None = None
    supported_report_rates: tuple[int, ...] = (1000, 500, 250, 125)
    onboard_mode: int | None = None  # 1 = Onboard, 2 = Host
    supports_dpi: bool = False
    supports_report_rate: bool = False
    supports_battery: bool = False
    error: str = ""


def format_device_display_name(raw_name: str, pid: int = 0) -> str:
    clean = (raw_name or "").strip()
    key = (int(pid), clean.lower())
    if key in _FRIENDLY_NAME_OVERRIDES:
        return _FRIENDLY_NAME_OVERRIDES[key]
    return clean or "Logitech Mouse"


def voltage_mv_to_percent(voltage_mv: int) -> int:
    """Convert Li-Po battery voltage in millivolts to percentage (0..100)."""
    mv = int(voltage_mv)
    if mv >= _LIPO_VOLTAGE_CURVE[0][0]:
        return 100
    if mv <= _LIPO_VOLTAGE_CURVE[-1][0]:
        return 0
    for idx in range(len(_LIPO_VOLTAGE_CURVE) - 1):
        hi_v, hi_p = _LIPO_VOLTAGE_CURVE[idx]
        lo_v, lo_p = _LIPO_VOLTAGE_CURVE[idx + 1]
        if lo_v <= mv <= hi_v:
            ratio = (mv - lo_v) / max(1, hi_v - lo_v)
            return max(0, min(100, int(round(lo_p + ratio * (hi_p - lo_p)))))
    return 0


def parse_dpi_list_payload(payload: bytes) -> DpiCapabilities:
    """Parse HID++ 2.0 feature 0x2201 getSensorDpiList response parameters.

    payload starts at byte 4 of the 20-byte packet: [sensor_idx, d0_hi, d0_lo, ...].
    """
    if len(payload) < 3:
        return DpiCapabilities()
    entries: list[int] = []
    for off in range(1, len(payload) - 1, 2):
        val = (payload[off] << 8) | payload[off + 1]
        if val == 0:
            break
        entries.append(val)

    if not entries:
        return DpiCapabilities()

    # Check for range encoding: [min_dpi, 0xE000 | step, max_dpi]
    for i, val in enumerate(entries):
        if (val & 0xE000) == 0xE000 and i >= 1 and i + 1 < len(entries):
            step = val & 0x1FFF
            min_dpi = entries[i - 1]
            max_dpi = entries[i + 1]
            if min_dpi > 0 and max_dpi >= min_dpi and step > 0:
                return DpiCapabilities(min_dpi=min_dpi, max_dpi=max_dpi, step=step, discrete_values=())

    discrete = tuple(sorted(set(v for v in entries if 50 <= v <= 64000)))
    if not discrete:
        return DpiCapabilities()
    return DpiCapabilities(
        min_dpi=discrete[0],
        max_dpi=discrete[-1],
        step=50,
        discrete_values=discrete,
    )


def parse_report_rate_mask(mask: int) -> tuple[int, ...]:
    """Parse HID++ 2.0 feature 0x8060 getReportRateList bitmask into descending Hz tuple."""
    rates: list[int] = []
    for bit in range(8):
        if mask & (1 << bit):
            ms = bit + 1
            hz = int(round(1000.0 / ms))
            if hz in (1000, 500, 333, 250, 200, 167, 143, 125):
                rates.append(hz)
    if not rates:
        return (1000, 500, 250, 125)
    return tuple(sorted(set(rates), reverse=True))


def report_rate_hz_to_ms(rate_hz: int) -> int:
    hz = max(125, int(rate_hz))
    ms = int(round(1000.0 / hz))
    return max(1, min(8, ms))


def parse_extended_report_rate_mask(mask: int) -> tuple[int, ...]:
    """Parse HID++ 2.0 feature 0x8061 bitmask into descending Hz tuple."""
    rates = [hz for bit, hz in EXTENDED_REPORT_RATES if mask & (1 << bit)]
    return tuple(sorted(set(rates), reverse=True)) if rates else (1000, 500, 250, 125)


def parse_unified_battery_status(payload: bytes, caps_flags: int = 0x02) -> LogitechBatteryReading:
    """Parse HID++ 2.0 feature 0x1004 get_status response parameters."""
    if len(payload) < 3:
        return LogitechBatteryReading(percent=None, feature_id=FEAT_UNIFIED_BATTERY)
    soc = int(payload[0])
    level = int(payload[1])
    status = int(payload[2])
    external_pwr = int(payload[3]) if len(payload) >= 4 else 0

    pct: int | None = None
    if (caps_flags & 0x02) and 0 < soc <= 100:
        pct = soc
    elif 0 <= soc <= 100 and soc > 0:
        pct = soc
    else:
        # Fallback to coarse level bitmask: 8=full, 4=good, 2=low, 1=critical
        if level & 0x08:
            pct = 90
        elif level & 0x04:
            pct = 50
        elif level & 0x02:
            pct = 20
        elif level & 0x01:
            pct = 5
        elif soc == 0 and level == 0:
            pct = 0

    # 0=discharging, 1=recharging, 2=almost_full, 3=full, 4=slow_recharge
    charging = status in (1, 2, 4) or (status == 3 and external_pwr != 0)
    return LogitechBatteryReading(
        percent=pct,
        charging=charging,
        feature_id=FEAT_UNIFIED_BATTERY,
        status_code=status,
    )


def parse_battery_voltage(payload: bytes) -> LogitechBatteryReading:
    """Parse HID++ 2.0 feature 0x1001 get_voltage response parameters."""
    if len(payload) < 3:
        return LogitechBatteryReading(percent=None, feature_id=FEAT_BATTERY_VOLTAGE)
    mv = (payload[0] << 8) | payload[1]
    flags = payload[2]
    charging = bool(flags & 0x80)
    pct = voltage_mv_to_percent(mv) if mv > 2000 else None
    return LogitechBatteryReading(
        percent=pct,
        charging=charging,
        voltage_mv=mv,
        feature_id=FEAT_BATTERY_VOLTAGE,
        status_code=flags,
    )


def parse_battery_status_legacy(payload: bytes) -> LogitechBatteryReading:
    """Parse HID++ 2.0 feature 0x1000 get_level response parameters."""
    if len(payload) < 3:
        return LogitechBatteryReading(percent=None, feature_id=FEAT_BATTERY_STATUS)
    pct = max(0, min(100, int(payload[0])))
    status = int(payload[2])
    charging = status in (1, 2, 4)
    return LogitechBatteryReading(
        percent=pct,
        charging=charging,
        feature_id=FEAT_BATTERY_STATUS,
        status_code=status,
    )


# ---------------------------------------------------------------------------
# Win32 HID Enumeration & Overlapped Async Transport
# ---------------------------------------------------------------------------


@dataclass
class _HidEndpointGroup:
    key: str
    vid: int
    pid: int
    usage_page: int
    long_path: str | None = None
    short_path: str | None = None


def _device_group_key(path: str) -> str:
    """Group short/long HID++ collections belonging to the same physical interface."""
    low = path.lower()
    # Strip &col01 / &col02 suffix before the instance hash
    m = re.match(r"^(.+?)(?:&col\d+)?#[^#]+#\{", low)
    return m.group(1) if m else low


def enumerate_logitech_hidpp_endpoints() -> list[_HidEndpointGroup]:
    """Enumerate all present Logitech (VID 0x046D) HID++ vendor collections."""
    try:
        setupapi, hid, kernel32 = _get_win32_libs()
    except Exception:
        return []

    guid = _GUID()
    hid.HidD_GetHidGuid(byref(guid))
    hdev = setupapi.SetupDiGetClassDevsW(
        byref(guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE
    )
    if not hdev or hdev == _INVALID_HANDLE_VALUE:
        return []

    groups: dict[str, _HidEndpointGroup] = {}
    try:
        idx = 0
        detail_cb = 8 if sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            did = _SP_DEVICE_INTERFACE_DATA()
            did.cbSize = sizeof(_SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(hdev, None, byref(guid), idx, byref(did)):
                break
            idx += 1

            req = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, byref(did), None, 0, byref(req), None)
            if req.value <= 4:
                continue
            buf = create_string_buffer(req.value)
            struct.pack_into("<I", buf, 0, detail_cb)
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, byref(did), buf, req.value, None, None):
                continue

            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if "vid_046d" not in path.lower():
                continue

            h = kernel32.CreateFileW(
                path, 0, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None, _OPEN_EXISTING, 0, None
            )
            if not h or h == _INVALID_HANDLE_VALUE:
                continue
            try:
                attr = _HIDD_ATTRIBUTES()
                attr.Size = sizeof(_HIDD_ATTRIBUTES)
                if not hid.HidD_GetAttributes(h, byref(attr)):
                    continue
                if attr.VendorID != LOGITECH_VID:
                    continue
                pp = ctypes.c_void_p()
                if not hid.HidD_GetPreparsedData(h, byref(pp)):
                    continue
                caps = _HIDP_CAPS()
                try:
                    hid.HidP_GetCaps(pp, byref(caps))
                finally:
                    hid.HidD_FreePreparsedData(pp)
            finally:
                kernel32.CloseHandle(h)

            if caps.UsagePage not in HIDPP_USAGE_PAGES:
                continue
            if caps.InputReportByteLength not in (REPORT_LEN_SHORT, REPORT_LEN_LONG):
                continue
            if caps.OutputReportByteLength not in (REPORT_LEN_SHORT, REPORT_LEN_LONG):
                continue

            gkey = f"{_device_group_key(path)}:{caps.UsagePage:04x}"
            grp = groups.get(gkey)
            if grp is None:
                grp = _HidEndpointGroup(
                    key=gkey,
                    vid=int(attr.VendorID),
                    pid=int(attr.ProductID),
                    usage_page=int(caps.UsagePage),
                )
                groups[gkey] = grp
            if caps.InputReportByteLength == REPORT_LEN_LONG and caps.OutputReportByteLength == REPORT_LEN_LONG:
                grp.long_path = path
            elif caps.InputReportByteLength == REPORT_LEN_SHORT and caps.OutputReportByteLength == REPORT_LEN_SHORT:
                grp.short_path = path
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)

    # Prefer groups that have a 20-byte long report path (required for HID++ 2.0)
    return [g for g in groups.values() if g.long_path]


class _HidppChannel:
    """Thread-safe Win32 OVERLAPPED HID++ channel (handles long 20B + optional short 7B)."""

    def __init__(self, endpoint: _HidEndpointGroup, sw_id: int = DEFAULT_SW_ID):
        self.endpoint = endpoint
        self.sw_id = sw_id & 0x0F
        self._h20: int = 0
        self._h7: int = 0
        self._open()

    def _open(self):
        _, hid, kernel32 = _get_win32_libs()
        if self.endpoint.long_path:
            h20 = kernel32.CreateFileW(
                self.endpoint.long_path,
                _GENERIC_READ | _GENERIC_WRITE,
                _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                None,
                _OPEN_EXISTING,
                _FILE_FLAG_OVERLAPPED,
                None,
            )
            if h20 and h20 != _INVALID_HANDLE_VALUE:
                self._h20 = int(h20)
                hid.HidD_SetNumInputBuffers(self._h20, 64)

        if self.endpoint.short_path:
            h7 = kernel32.CreateFileW(
                self.endpoint.short_path,
                _GENERIC_READ | _GENERIC_WRITE,
                _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                None,
                _OPEN_EXISTING,
                _FILE_FLAG_OVERLAPPED,
                None,
            )
            if h7 and h7 != _INVALID_HANDLE_VALUE:
                self._h7 = int(h7)
                hid.HidD_SetNumInputBuffers(self._h7, 64)

    @property
    def is_open(self) -> bool:
        return bool(self._h20)

    def close(self):
        try:
            _, _, kernel32 = _get_win32_libs()
        except Exception:
            return
        if self._h20:
            kernel32.CloseHandle(self._h20)
            self._h20 = 0
        if self._h7:
            kernel32.CloseHandle(self._h7)
            self._h7 = 0

    def _write_report(self, handle: int, packet: bytes, timeout_ms: int) -> bool:
        _, _, kernel32 = _get_win32_libs()
        wbuf = create_string_buffer(packet, len(packet))
        ev = kernel32.CreateEventW(None, True, False, None)
        if not ev:
            return False
        try:
            ov = _OVERLAPPED(hEvent=ev)
            written = wintypes.DWORD(0)
            ok = kernel32.WriteFile(handle, wbuf, len(packet), byref(written), byref(ov))
            if not ok:
                err = ctypes.get_last_error()
                if err != _ERROR_IO_PENDING:
                    return False
                wait_rc = kernel32.WaitForSingleObject(ev, max(10, timeout_ms))
                if wait_rc != _WAIT_OBJECT_0:
                    kernel32.CancelIoEx(handle, byref(ov))
                    return False
                if not kernel32.GetOverlappedResult(handle, byref(ov), byref(written), False):
                    return False
            return written.value == len(packet)
        finally:
            kernel32.CloseHandle(ev)

    def _flush_queues(self):
        _, hid, _ = _get_win32_libs()
        if self._h20:
            hid.HidD_FlushQueue(self._h20)
        if self._h7:
            hid.HidD_FlushQueue(self._h7)

    def request(
        self,
        dev_idx: int,
        feat_idx: int,
        func_id: int,
        params: bytes = b"",
        timeout_ms: int = 450,
    ) -> tuple[str, bytes] | None:
        """Send an HID++ 2.0 long request and wait for the matching reply on h20 (or error on h7/h20).

        Returns:
          - ("OK", response_params_bytes) on success
          - ("HIDPP2_ERR", bytes([error_code])) on HID++ 2.0 protocol error (0xFF)
          - ("HIDPP1_ERR", bytes([error_code])) on HID++ 1.0 receiver error (0x8F)
          - None on timeout or I/O failure
        """
        if not self._h20:
            return None
        _, _, kernel32 = _get_win32_libs()

        func_sw = ((func_id & 0x0F) << 4) | self.sw_id
        pkt = bytearray(REPORT_LEN_LONG)
        pkt[0] = REPORT_ID_LONG
        pkt[1] = dev_idx & 0xFF
        pkt[2] = feat_idx & 0xFF
        pkt[3] = func_sw
        if params:
            n = min(16, len(params))
            pkt[4:4 + n] = params[:n]

        self._flush_queues()

        # Listen on h20 (and h7 if available so HID++ 1.0 receiver errors abort instantly!).
        # Post overlapped ReadFile BEFORE WriteFile so ultra-fast USB replies can never be missed.
        readers: list[tuple[int, int]] = [(self._h20, REPORT_LEN_LONG)]
        if self._h7:
            readers.append((self._h7, REPORT_LEN_SHORT))

        events = [kernel32.CreateEventW(None, True, False, None) for _ in readers]
        if any(not e for e in events):
            for e in events:
                if e:
                    kernel32.CloseHandle(e)
            return None

        ovs = [_OVERLAPPED(hEvent=e) for e in events]
        bufs = [create_string_buffer(length) for _, length in readers]
        nreads = [wintypes.DWORD(0) for _ in readers]
        pending = [False] * len(readers)

        def _start_read(slot: int) -> bool:
            h, length = readers[slot]
            kernel32.ResetEvent(events[slot])
            ovs[slot] = _OVERLAPPED(hEvent=events[slot])
            nreads[slot] = wintypes.DWORD(0)
            ok = kernel32.ReadFile(h, bufs[slot], length, byref(nreads[slot]), byref(ovs[slot]))
            if ok:
                pending[slot] = False
                return True
            err = ctypes.get_last_error()
            if err == _ERROR_IO_PENDING:
                pending[slot] = True
                return True
            pending[slot] = False
            return False

        def _match_packet(raw: bytes) -> tuple[str, bytes] | None:
            if len(raw) < 6:
                return None
            rid, rdev, rfeat, rfunc = raw[0], raw[1], raw[2], raw[3]
            if rid not in (REPORT_ID_SHORT, REPORT_ID_LONG):
                return None
            if rdev != (dev_idx & 0xFF):
                return None
            # HID++ 2.0 error: [0x11, dev, 0xFF, feat_idx, func_sw, err_code, ...]
            if rfeat == 0xFF and rfunc == (feat_idx & 0xFF) and raw[4] == func_sw:
                return ("HIDPP2_ERR", bytes([raw[5]]))
            # HID++ 1.0 receiver error: [0x10/0x11, dev, 0x8F, sub_id, addr, err_code, ...]
            if rfeat == 0x8F and rfunc == (feat_idx & 0xFF) and raw[4] == func_sw:
                return ("HIDPP1_ERR", bytes([raw[5]]))
            # Normal HID++ 2.0 reply
            if rfeat == (feat_idx & 0xFF) and rfunc == func_sw:
                return ("OK", raw[4:])
            return None

        try:
            for slot in range(len(readers)):
                # Drain any immediate pre-queued reports until ReadFile is pending
                for _ in range(4):
                    if not _start_read(slot):
                        return None
                    if pending[slot]:
                        break

            if not self._write_report(self._h20, bytes(pkt), timeout_ms=min(300, timeout_ms)):
                return None

            deadline = time.monotonic() + (timeout_ms / 1000.0)
            arr_type = wintypes.HANDLE * len(events)
            handle_arr = arr_type(*events)

            while True:
                rem_ms = int((deadline - time.monotonic()) * 1000)
                if rem_ms <= 0:
                    return None
                rc = kernel32.WaitForMultipleObjects(len(events), handle_arr, False, rem_ms)
                if rc < _WAIT_OBJECT_0 or rc >= _WAIT_OBJECT_0 + len(events):
                    return None
                slot = int(rc - _WAIT_OBJECT_0)
                h, _ = readers[slot]
                pending[slot] = False
                if kernel32.GetOverlappedResult(h, byref(ovs[slot]), byref(nreads[slot]), False):
                    matched = _match_packet(bufs[slot].raw[:nreads[slot].value])
                    if matched is not None:
                        return matched
                while True:
                    if not _start_read(slot):
                        return None
                    if pending[slot]:
                        break
                    matched = _match_packet(bufs[slot].raw[:nreads[slot].value])
                    if matched is not None:
                        return matched
                    if time.monotonic() >= deadline:
                        return None
        finally:
            for slot, is_pend in enumerate(pending):
                if is_pend:
                    kernel32.CancelIoEx(readers[slot][0], byref(ovs[slot]))
                    # Wait briefly for cancellation so bufs/ovs stay valid until kernel releases them
                    kernel32.WaitForSingleObject(events[slot], 50)
            for e in events:
                kernel32.CloseHandle(e)


# ---------------------------------------------------------------------------
# High-Level Logitech HID++ 2.0 Mouse Manager
# ---------------------------------------------------------------------------


@dataclass
class _DiscoveredDevice:
    endpoint: _HidEndpointGroup
    dev_idx: int
    protocol: str
    raw_name: str
    display_name: str
    features: dict[int, int]  # feature_id -> feature_index
    battery_caps_flags: int = 0x02
    dpi_caps: DpiCapabilities = field(default_factory=DpiCapabilities)
    supported_report_rates: tuple[int, ...] = (1000, 500, 250, 125)
    uses_extended_dpi: bool = False
    uses_extended_report_rate: bool = False


class LogitechHidppManager:
    """Thread-safe high-level Logitech HID++ 2.0 controller for AuroraDesktop."""

    def __init__(self, sw_id: int = DEFAULT_SW_ID):
        self._sw_id = sw_id & 0x0F
        self._lock = threading.RLock()
        self._device: _DiscoveredDevice | None = None
        self._channel: _HidppChannel | None = None
        self._last_state: LogitechMouseState = LogitechMouseState()
        self._saw_sleeping_device: bool = False

    def close(self):
        with self._lock:
            self._close_channel_locked()
            self._device = None

    def _close_channel_locked(self):
        if self._channel is not None:
            try:
                self._channel.close()
            except Exception:
                pass
            self._channel = None

    def last_state(self) -> LogitechMouseState:
        with self._lock:
            return self._last_state

    def get_wireless_status_feat_idx(self) -> int | None:
        with self._lock:
            if self._device is None:
                return None
            return self._device.features.get(FEAT_WIRELESS_STATUS)

    def _lookup_feature(self, ch: _HidppChannel, dev_idx: int, feature_id: int) -> int | None:
        res = ch.request(dev_idx, 0x00, 0x00, struct.pack(">H", feature_id), timeout_ms=300)
        if not res or res[0] != "OK" or len(res[1]) < 1:
            return None
        fidx = int(res[1][0])
        return fidx if fidx != 0 else None

    def _read_device_name(self, ch: _HidppChannel, dev_idx: int, feat_idx: int) -> tuple[str, int]:
        r_len = ch.request(dev_idx, feat_idx, 0x00, timeout_ms=300)
        if not r_len or r_len[0] != "OK" or len(r_len[1]) < 1:
            return "", DEVICE_TYPE_MOUSE
        total = min(64, int(r_len[1][0]))
        buf = bytearray()
        while len(buf) < total:
            r_chunk = ch.request(dev_idx, feat_idx, 0x01, bytes([len(buf)]), timeout_ms=300)
            if not r_chunk or r_chunk[0] != "OK" or not r_chunk[1]:
                break
            buf.extend(r_chunk[1][: total - len(buf)])
        name = buf.decode("utf-8", errors="ignore").strip("\x00 ").strip()

        dtype = DEVICE_TYPE_MOUSE
        r_type = ch.request(dev_idx, feat_idx, 0x02, timeout_ms=300)
        if r_type and r_type[0] == "OK" and len(r_type[1]) >= 1:
            dtype = int(r_type[1][0])
        return name, dtype

    def _probe_slot(self, ch: _HidppChannel, endpoint: _HidEndpointGroup, dev_idx: int) -> _DiscoveredDevice | None:
        # 1. Ping IRoot (feature 0x00, func 0x01); retry once on timeout for RF wake-up
        ping_byte = 0x5A
        res = ch.request(dev_idx, 0x00, 0x01, bytes([0x00, 0x00, ping_byte]), timeout_ms=260)
        if res is None:
            res = ch.request(dev_idx, 0x00, 0x01, bytes([0x00, 0x00, ping_byte]), timeout_ms=420)
        if res and res[0] == "HIDPP1_ERR" and res[1] and res[1][0] in (0x08, 0x09):
            # Receiver confirmed a paired device exists on this slot, currently in wireless sleep
            if dev_idx != 0xFF and res[1][0] == 0x08:
                self._saw_sleeping_device = True
            return None
        if not res or res[0] != "OK" or len(res[1]) < 3:
            return None
        proto_major, proto_minor, echo = res[1][0], res[1][1], res[1][2]
        if proto_major < 2 or echo != ping_byte:
            return None

        # 2. Discover features of interest
        wanted = (
            FEAT_DEVICE_NAME,
            FEAT_WIRELESS_STATUS,
            FEAT_UNIFIED_BATTERY,
            FEAT_BATTERY_VOLTAGE,
            FEAT_BATTERY_STATUS,
            FEAT_ADJUSTABLE_DPI,
            FEAT_EXTENDED_DPI,
            FEAT_REPORT_RATE,
            FEAT_EXTENDED_REPORT_RATE,
            FEAT_ONBOARD_PROFILES,
        )
        feats: dict[int, int] = {}
        for fid in wanted:
            fidx = self._lookup_feature(ch, dev_idx, fid)
            if fidx is not None:
                feats[fid] = fidx

        # Must be a mouse (either device type is mouse/trackball or supports DPI/report rate)
        raw_name = ""
        dtype = -1
        if FEAT_DEVICE_NAME in feats:
            raw_name, dtype = self._read_device_name(ch, dev_idx, feats[FEAT_DEVICE_NAME])

        has_mouse_feats = any(
            fid in feats for fid in (FEAT_ADJUSTABLE_DPI, FEAT_EXTENDED_DPI, FEAT_REPORT_RATE, FEAT_EXTENDED_REPORT_RATE)
        )
        if not has_mouse_feats and dtype not in (DEVICE_TYPE_MOUSE, DEVICE_TYPE_TRACKBALL):
            return None

        # 3. Read static capabilities (battery caps, DPI range/list, supported report rates)
        bat_flags = 0x02
        if FEAT_UNIFIED_BATTERY in feats:
            bc = ch.request(dev_idx, feats[FEAT_UNIFIED_BATTERY], 0x00, timeout_ms=300)
            if bc and bc[0] == "OK" and len(bc[1]) >= 2:
                bat_flags = int(bc[1][1])

        dpi_caps = DpiCapabilities()
        uses_ext_dpi = False
        if FEAT_ADJUSTABLE_DPI in feats:
            dl = ch.request(dev_idx, feats[FEAT_ADJUSTABLE_DPI], 0x01, bytes([0x00]), timeout_ms=350)
            if dl and dl[0] == "OK":
                dpi_caps = parse_dpi_list_payload(dl[1])
        elif FEAT_EXTENDED_DPI in feats:
            uses_ext_dpi = True
            dpi_caps = DpiCapabilities(min_dpi=100, max_dpi=32000, step=50)

        supported_rates: tuple[int, ...] = (1000, 500, 250, 125)
        uses_ext_rr = False
        if FEAT_EXTENDED_REPORT_RATE in feats:
            rl = ch.request(dev_idx, feats[FEAT_EXTENDED_REPORT_RATE], 0x00, timeout_ms=300)
            if rl and rl[0] == "OK" and len(rl[1]) >= 1:
                supported_rates = parse_extended_report_rate_mask(int(rl[1][0]))
                uses_ext_rr = True
        elif FEAT_REPORT_RATE in feats:
            rl = ch.request(dev_idx, feats[FEAT_REPORT_RATE], 0x00, timeout_ms=300)
            if rl and rl[0] == "OK" and len(rl[1]) >= 1:
                supported_rates = parse_report_rate_mask(int(rl[1][0]))

        return _DiscoveredDevice(
            endpoint=endpoint,
            dev_idx=dev_idx,
            protocol=f"{proto_major}.{proto_minor}",
            raw_name=raw_name,
            display_name=format_device_display_name(raw_name, endpoint.pid),
            features=feats,
            battery_caps_flags=bat_flags,
            dpi_caps=dpi_caps,
            supported_report_rates=supported_rates,
            uses_extended_dpi=uses_ext_dpi,
            uses_extended_report_rate=uses_ext_rr,
        )

    def _ensure_connected_locked(self, force_rescan: bool = False) -> bool:
        if not force_rescan and self._device is not None and self._channel is not None and self._channel.is_open:
            # Lightweight liveness ping
            res = self._channel.request(self._device.dev_idx, 0x00, 0x01, bytes([0, 0, 0x3C]), timeout_ms=260)
            if res and res[0] == "OK" and len(res[1]) >= 3 and res[1][2] == 0x3C:
                return True
            self._close_channel_locked()
            self._device = None

        self._close_channel_locked()
        self._device = None
        self._saw_sleeping_device = False

        endpoints = enumerate_logitech_hidpp_endpoints()
        for ep in endpoints:
            ch = _HidppChannel(ep, sw_id=self._sw_id)
            if not ch.is_open:
                ch.close()
                continue
            # Probe direct USB/BLE (0xFF) and receiver paired slots (0x01..0x06)
            found: _DiscoveredDevice | None = None
            slot_order = (0xFF,) if ep.usage_page == 0xFF43 else (0x01, 0xFF, 0x02, 0x03, 0x04, 0x05, 0x06)
            for dev_idx in slot_order:
                dev = self._probe_slot(ch, ep, dev_idx)
                if dev is not None:
                    found = dev
                    break
            if found is not None:
                self._channel = ch
                self._device = found
                return True
            ch.close()
        return False

    def _read_battery_locked(self) -> LogitechBatteryReading:
        dev = self._device
        ch = self._channel
        if dev is None or ch is None:
            return LogitechBatteryReading(percent=None)
        if FEAT_UNIFIED_BATTERY in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_UNIFIED_BATTERY], 0x01, timeout_ms=350)
            if r and r[0] == "OK":
                return parse_unified_battery_status(r[1], dev.battery_caps_flags)
        if FEAT_BATTERY_VOLTAGE in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_BATTERY_VOLTAGE], 0x00, timeout_ms=350)
            if r and r[0] == "OK":
                return parse_battery_voltage(r[1])
        if FEAT_BATTERY_STATUS in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_BATTERY_STATUS], 0x00, timeout_ms=350)
            if r and r[0] == "OK":
                return parse_battery_status_legacy(r[1])
        return LogitechBatteryReading(percent=None)

    def _read_dpi_locked(self) -> tuple[int | None, int | None]:
        dev = self._device
        ch = self._channel
        if dev is None or ch is None:
            return None, None
        if FEAT_ADJUSTABLE_DPI in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_ADJUSTABLE_DPI], 0x02, bytes([0x00]), timeout_ms=350)
            if r and r[0] == "OK" and len(r[1]) >= 3:
                cur = (r[1][1] << 8) | r[1][2]
                default_v = ((r[1][3] << 8) | r[1][4]) if len(r[1]) >= 5 else 0
                return (cur if cur > 0 else None), (default_v if default_v > 0 else None)
        elif FEAT_EXTENDED_DPI in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_EXTENDED_DPI], 0x05, bytes([0x00]), timeout_ms=350)
            if r and r[0] == "OK" and len(r[1]) >= 3:
                cur = (r[1][1] << 8) | r[1][2]
                return (cur if cur > 0 else None), None
        return None, None

    def _read_report_rate_locked(self) -> int | None:
        dev = self._device
        ch = self._channel
        if dev is None or ch is None:
            return None
        if dev.uses_extended_report_rate and FEAT_EXTENDED_REPORT_RATE in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_EXTENDED_REPORT_RATE], 0x02, timeout_ms=350)
            if r and r[0] == "OK" and len(r[1]) >= 1:
                idx = int(r[1][0])
                for bit, hz in EXTENDED_REPORT_RATES:
                    if bit == idx:
                        return hz
        if FEAT_REPORT_RATE in dev.features:
            r = ch.request(dev.dev_idx, dev.features[FEAT_REPORT_RATE], 0x01, timeout_ms=350)
            if r and r[0] == "OK" and len(r[1]) >= 1 and r[1][0] > 0:
                return int(round(1000.0 / int(r[1][0])))
        return None

    def _read_onboard_mode_locked(self) -> int | None:
        dev = self._device
        ch = self._channel
        if dev is None or ch is None or FEAT_ONBOARD_PROFILES not in dev.features:
            return None
        r = ch.request(dev.dev_idx, dev.features[FEAT_ONBOARD_PROFILES], 0x02, timeout_ms=300)
        if r and r[0] == "OK" and len(r[1]) >= 1:
            return int(r[1][0])
        return None

    def read_battery(self) -> tuple[str, LogitechBatteryReading] | None:
        """Fast native battery poll for taskbar badge. Returns (display_name, reading) or None."""
        with self._lock:
            if not self._ensure_connected_locked(force_rescan=False):
                return None
            assert self._device is not None
            reading = self._read_battery_locked()
            if reading.percent is None:
                return None
            return self._device.display_name, reading

    def read_state(self, force_rescan: bool = False) -> LogitechMouseState:
        """Read full live state from the Logitech mouse over HID++ 2.0."""
        with self._lock:
            if not self._ensure_connected_locked(force_rescan=force_rescan):
                err_msg = (
                    "检测到罗技接收器，但鼠标当前处于休眠状态，轻轻晃动鼠标即可自动唤醒连接"
                    if self._saw_sleeping_device
                    else "未检测到已唤醒的罗技 HID++ 2.0 鼠标（请确认接收器已插入或晃动鼠标唤醒）"
                )
                st = LogitechMouseState(
                    connected=False,
                    error=err_msg,
                )
                self._last_state = st
                return st

            dev = self._device
            assert dev is not None
            bat = self._read_battery_locked()
            cur_dpi, def_dpi = self._read_dpi_locked()
            cur_rr = self._read_report_rate_locked()
            obp = self._read_onboard_mode_locked()

            st = LogitechMouseState(
                connected=True,
                name=dev.display_name,
                raw_name=dev.raw_name,
                vid=dev.endpoint.vid,
                pid=dev.endpoint.pid,
                device_index=dev.dev_idx,
                protocol=dev.protocol,
                battery_percent=bat.percent,
                charging=bat.charging,
                current_dpi=cur_dpi,
                default_dpi=def_dpi or 800,
                dpi_caps=dev.dpi_caps,
                current_report_rate=cur_rr,
                supported_report_rates=dev.supported_report_rates,
                onboard_mode=obp,
                supports_dpi=(FEAT_ADJUSTABLE_DPI in dev.features or FEAT_EXTENDED_DPI in dev.features),
                supports_report_rate=(FEAT_REPORT_RATE in dev.features or FEAT_EXTENDED_REPORT_RATE in dev.features),
                supports_battery=any(
                    f in dev.features for f in (FEAT_UNIFIED_BATTERY, FEAT_BATTERY_VOLTAGE, FEAT_BATTERY_STATUS)
                ),
                error="",
            )
            self._last_state = st
            return st

    def set_dpi(self, dpi: int) -> tuple[bool, int | None, str]:
        """Set live mouse DPI via HID++ 2.0 (0x2201 or 0x2202) and verify readback."""
        with self._lock:
            if not self._ensure_connected_locked(force_rescan=False):
                return False, None, "未检测到罗技鼠标，请晃动鼠标唤醒后重试"
            dev = self._device
            ch = self._channel
            assert dev is not None and ch is not None

            target = dev.dpi_caps.snap(dpi)
            if FEAT_ADJUSTABLE_DPI in dev.features:
                params = bytes([0x00, (target >> 8) & 0xFF, target & 0xFF])
                r = ch.request(dev.dev_idx, dev.features[FEAT_ADJUSTABLE_DPI], 0x03, params, timeout_ms=450)
                if not r or r[0] != "OK":
                    err_code = r[1][0] if (r and r[1]) else -1
                    return False, None, f"硬件写入 DPI 失败 (错误码 {err_code})"
            elif FEAT_EXTENDED_DPI in dev.features:
                params = bytes([
                    0x00,
                    (target >> 8) & 0xFF, target & 0xFF,
                    (target >> 8) & 0xFF, target & 0xFF,
                    0x00,
                ])
                r = ch.request(dev.dev_idx, dev.features[FEAT_EXTENDED_DPI], 0x06, params, timeout_ms=450)
                if not r or r[0] != "OK":
                    err_code = r[1][0] if (r and r[1]) else -1
                    return False, None, f"硬件写入扩展 DPI 失败 (错误码 {err_code})"
            else:
                return False, None, "当前鼠标不支持 HID++ 2.0 可调 DPI"

            actual, _ = self._read_dpi_locked()
            confirmed = actual if actual is not None else target
            self._last_state = LogitechMouseState(
                **{**self._last_state.__dict__, "connected": True, "current_dpi": confirmed, "error": ""}
            )
            return True, confirmed, ""

    def set_report_rate(self, rate_hz: int) -> tuple[bool, int | None, str]:
        """Set live mouse polling rate (Hz) via HID++ 2.0 (0x8060 or 0x8061)."""
        with self._lock:
            if not self._ensure_connected_locked(force_rescan=False):
                return False, None, "未检测到罗技鼠标，请晃动鼠标唤醒后重试"
            dev = self._device
            ch = self._channel
            assert dev is not None and ch is not None

            target_hz = int(rate_hz)
            if target_hz not in dev.supported_report_rates:
                target_hz = min(dev.supported_report_rates, key=lambda v: abs(v - target_hz))

            if dev.uses_extended_report_rate and FEAT_EXTENDED_REPORT_RATE in dev.features:
                bit_idx = next((b for b, hz in EXTENDED_REPORT_RATES if hz == target_hz), None)
                if bit_idx is None:
                    return False, None, f"不支持的回报率：{target_hz} Hz"
                r = ch.request(
                    dev.dev_idx, dev.features[FEAT_EXTENDED_REPORT_RATE], 0x03, bytes([bit_idx]), timeout_ms=450
                )
                if not r or r[0] != "OK":
                    err_code = r[1][0] if (r and r[1]) else -1
                    return False, None, f"硬件写入回报率失败 (错误码 {err_code})"
            elif FEAT_REPORT_RATE in dev.features:
                ms = report_rate_hz_to_ms(target_hz)
                r = ch.request(dev.dev_idx, dev.features[FEAT_REPORT_RATE], 0x02, bytes([ms]), timeout_ms=450)
                if not r or r[0] != "OK":
                    err_code = r[1][0] if (r and r[1]) else -1
                    return False, None, f"硬件写入回报率失败 (错误码 {err_code})"
            else:
                return False, None, "当前鼠标不支持 HID++ 2.0 回报率调节"

            actual = self._read_report_rate_locked()
            confirmed = actual if actual is not None else target_hz
            self._last_state = LogitechMouseState(
                **{**self._last_state.__dict__, "connected": True, "current_report_rate": confirmed, "error": ""}
            )
            return True, confirmed, ""


# ---------------------------------------------------------------------------
# Event-Driven Wake-Up Auto-Restore Guardian (0% Idle CPU, <120ms on Wake)
# ---------------------------------------------------------------------------


def classify_hidpp_notification(
    raw: bytes,
    wireless_status_feat_idx: int | None = None,
) -> tuple[str, int] | None:
    """Classify unsolicited Logitech HID++ wireless sleep/wake notifications.

    Returns:
      - ("WAKE", dev_idx) when mouse wakes up / reconnects and needs DPI/rate re-applied
      - ("SLEEP", dev_idx) when mouse enters wireless sleep / link lost
      - None for unrelated packets
    """
    if len(raw) < 6:
        return None
    rid, dev_idx, b2, b3 = raw[0], raw[1], raw[2], raw[3]
    # 1. HID++ 1.0 Device Connection notification (short 0x10, sub_id 0x41)
    #    byte 4 bit 6 (0x40): 0 = link established (woke up!), 1 = link lost (sleeping)
    if rid == REPORT_ID_SHORT and b2 == 0x41 and 1 <= dev_idx <= 6:
        link_lost = bool(raw[4] & 0x40)
        return ("SLEEP", dev_idx) if link_lost else ("WAKE", dev_idx)
    # 2. HID++ 2.0 WirelessDeviceStatus (0x1D4B) event 0x00 (Reconnection)
    #    [0x11, dev, feat_idx, 0x00, status=0x01 (reconnection), request, reason]
    if (
        rid == REPORT_ID_LONG
        and wireless_status_feat_idx is not None
        and b2 == wireless_status_feat_idx
        and (b3 & 0xF0) == 0x00
    ):
        if raw[4] == 0x01:
            return ("WAKE", dev_idx)
    return None


def _ensure_receiver_wireless_notifications(ep: _HidEndpointGroup) -> None:
    """Ensure HID++ 1.0 receiver register 0x00 bit p1.0 (Wireless Notifications) is enabled."""
    if not ep.short_path or ep.usage_page != 0xFF00:
        return
    try:
        _, hid, k32 = _get_win32_libs()
    except Exception:
        return
    h = k32.CreateFileW(
        ep.short_path,
        _GENERIC_READ | _GENERIC_WRITE,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_OVERLAPPED,
        None,
    )
    if not h or h == _INVALID_HANDLE_VALUE:
        return
    try:
        hid.HidD_FlushQueue(h)
        # Read register 0x00: [0x10, 0xFF, 0x81, 0x00, 0, 0, 0]
        ev_r = k32.CreateEventW(None, True, False, None)
        ev_w = k32.CreateEventW(None, True, False, None)
        if not ev_r or not ev_w:
            if ev_r:
                k32.CloseHandle(ev_r)
            if ev_w:
                k32.CloseHandle(ev_w)
            return
        try:
            rbuf = create_string_buffer(REPORT_LEN_SHORT)
            ov_r = _OVERLAPPED(hEvent=ev_r)
            nr = wintypes.DWORD(0)
            ok_r = k32.ReadFile(h, rbuf, REPORT_LEN_SHORT, byref(nr), byref(ov_r))
            r_pend = (not ok_r and ctypes.get_last_error() == _ERROR_IO_PENDING)

            wbuf = create_string_buffer(bytes([0x10, 0xFF, 0x81, 0x00, 0x00, 0x00, 0x00]), REPORT_LEN_SHORT)
            ov_w = _OVERLAPPED(hEvent=ev_w)
            nw = wintypes.DWORD(0)
            ok_w = k32.WriteFile(h, wbuf, REPORT_LEN_SHORT, byref(nw), byref(ov_w))
            if not ok_w and ctypes.get_last_error() == _ERROR_IO_PENDING:
                if k32.WaitForSingleObject(ev_w, 250) == _WAIT_OBJECT_0:
                    k32.GetOverlappedResult(h, byref(ov_w), byref(nw), False)
                else:
                    k32.CancelIoEx(h, byref(ov_w))

            if r_pend:
                if k32.WaitForSingleObject(ev_r, 300) == _WAIT_OBJECT_0:
                    k32.GetOverlappedResult(h, byref(ov_r), byref(nr), False)
                    r_pend = False
                else:
                    k32.CancelIoEx(h, byref(ov_r))
                    k32.WaitForSingleObject(ev_r, 50)
                    return

            resp = rbuf.raw[:nr.value]
            if len(resp) == REPORT_LEN_SHORT and resp[0] == 0x10 and resp[1] == 0xFF and resp[2] == 0x81 and resp[3] == 0x00:
                p0, p1, p2 = resp[4], resp[5], resp[6]
                if not (p1 & 0x01):
                    # Enable Wireless Notifications (p1 |= 0x01) preserving other flags
                    k32.ResetEvent(ev_w)
                    wbuf2 = create_string_buffer(bytes([0x10, 0xFF, 0x80, 0x00, p0, p1 | 0x01, p2]), REPORT_LEN_SHORT)
                    ov_w2 = _OVERLAPPED(hEvent=ev_w)
                    ok_w2 = k32.WriteFile(h, wbuf2, REPORT_LEN_SHORT, byref(nw), byref(ov_w2))
                    if not ok_w2 and ctypes.get_last_error() == _ERROR_IO_PENDING:
                        if k32.WaitForSingleObject(ev_w, 250) == _WAIT_OBJECT_0:
                            k32.GetOverlappedResult(h, byref(ov_w2), byref(nw), False)
                        else:
                            k32.CancelIoEx(h, byref(ov_w2))
        finally:
            k32.CloseHandle(ev_r)
            k32.CloseHandle(ev_w)
    finally:
        k32.CloseHandle(h)


class LogitechWakeRestoreGuard:
    """Zero-CPU event-driven guardian that immediately re-applies DPI & polling rate on mouse wake.

    In Host Mode (without G HUB running), Logitech LIGHTSPEED mice reset volatile DPI
    to firmware default (800 DPI) after deep RF sleep. This guard listens on a shared
    read-only overlapped HID handle for 0x41 (Device Connection) and 0x1D4B (Wireless
    Device Status Reconnection) notifications and restores user DPI + report rate in ~100ms.
    """

    def __init__(
        self,
        desired_cfg_provider,
        on_restored=None,
        manager: LogitechHidppManager | None = None,
    ):
        self._desired_cfg_provider = desired_cfg_provider
        self._on_restored = on_restored
        self._mgr = manager or get_shared_hidpp_manager()
        self._stop_flag = threading.Event()
        self._stop_win_event: int = 0
        self._thread: threading.Thread | None = None
        self._was_asleep: bool = True
        self._last_restore_ts: float = 0.0

    def notify_asleep(self):
        self._was_asleep = True

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_flag.clear()
        try:
            _, _, k32 = _get_win32_libs()
            ev = k32.CreateEventW(None, True, False, None)
            self._stop_win_event = int(ev) if ev else 0
        except Exception:
            self._stop_win_event = 0
        self._thread = threading.Thread(target=self._run, name="AuroraLogiWakeGuard", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_flag.set()
        if self._stop_win_event:
            try:
                _, _, k32 = _get_win32_libs()
                k32.SetEvent(self._stop_win_event)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.0)
        self._thread = None
        if self._stop_win_event:
            try:
                _, _, k32 = _get_win32_libs()
                k32.CloseHandle(self._stop_win_event)
            except Exception:
                pass
            self._stop_win_event = 0

    def _restore_if_needed(self, reason: str = "wake") -> bool:
        """Check live hardware state against desired user config and restore DPI/rate if reset."""
        try:
            cfg = dict(self._desired_cfg_provider() or {})
        except Exception:
            return False
        if not cfg.get("auto_restore_on_wake", True):
            return False

        target_dpi = cfg.get("last_dpi")
        target_rate = cfg.get("last_report_rate")
        if not target_dpi or int(target_dpi) <= 0:
            return False

        st = self._mgr.read_state(force_rescan=False)
        if not st.connected:
            self._was_asleep = True
            return False

        self._was_asleep = False
        changed = False
        cur_dpi = st.current_dpi
        cur_rate = st.current_report_rate

        snapped_dpi = st.dpi_caps.snap(int(target_dpi))
        if st.supports_dpi and cur_dpi != snapped_dpi:
            ok, confirmed, _ = self._mgr.set_dpi(snapped_dpi)
            if not ok and not self._stop_flag.is_set():
                # Sensor may still be initializing milliseconds after RF wake; retry once
                time.sleep(0.16)
                ok, confirmed, _ = self._mgr.set_dpi(snapped_dpi)
            if ok and confirmed is not None:
                cur_dpi = confirmed
                changed = True

        if st.supports_report_rate and target_rate:
            tr = int(target_rate)
            if tr in st.supported_report_rates and cur_rate != tr:
                ok_r, conf_r, _ = self._mgr.set_report_rate(tr)
                if ok_r and conf_r is not None:
                    cur_rate = conf_r
                    changed = True

        if changed or reason == "event":
            updated = LogitechMouseState(
                **{**st.__dict__, "current_dpi": cur_dpi, "current_report_rate": cur_rate}
            )
            self._last_restore_ts = time.monotonic()
            if self._on_restored is not None:
                try:
                    self._on_restored(updated)
                except Exception:
                    pass
        return changed

    def _run(self):
        # Initial check shortly after startup (handles waking up or booting at 800 DPI)
        if self._stop_flag.wait(0.8):
            return
        self._restore_if_needed(reason="startup")

        try:
            _, _, k32 = _get_win32_libs()
        except Exception:
            return

        while not self._stop_flag.is_set():
            eps = enumerate_logitech_hidpp_endpoints()
            if not eps:
                self._was_asleep = True
                if self._stop_flag.wait(3.0):
                    return
                continue

            ep = eps[0]
            _ensure_receiver_wireless_notifications(ep)

            readers: list[tuple[int, int]] = []
            for pth, rlen in ((ep.short_path, REPORT_LEN_SHORT), (ep.long_path, REPORT_LEN_LONG)):
                if not pth:
                    continue
                h = k32.CreateFileW(
                    pth,
                    _GENERIC_READ,
                    _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                    None,
                    _OPEN_EXISTING,
                    _FILE_FLAG_OVERLAPPED,
                    None,
                )
                if h and h != _INVALID_HANDLE_VALUE:
                    readers.append((int(h), rlen))

            if not readers:
                if self._stop_flag.wait(3.0):
                    return
                continue

            read_events = [k32.CreateEventW(None, True, False, None) for _ in readers]
            if any(not e for e in read_events):
                for e in read_events:
                    if e:
                        k32.CloseHandle(e)
                for h, _ in readers:
                    k32.CloseHandle(h)
                if self._stop_flag.wait(3.0):
                    return
                continue

            ovs = [_OVERLAPPED(hEvent=e) for e in read_events]
            bufs = [create_string_buffer(rlen) for _, rlen in readers]
            nreads = [wintypes.DWORD(0) for _ in readers]
            pending = [False] * len(readers)

            def _arm(slot: int) -> bool:
                h, rlen = readers[slot]
                k32.ResetEvent(read_events[slot])
                ovs[slot] = _OVERLAPPED(hEvent=read_events[slot])
                nreads[slot] = wintypes.DWORD(0)
                ok = k32.ReadFile(h, bufs[slot], rlen, byref(nreads[slot]), byref(ovs[slot]))
                if ok:
                    pending[slot] = False
                    return True
                if ctypes.get_last_error() == _ERROR_IO_PENDING:
                    pending[slot] = True
                    return True
                pending[slot] = False
                return False

            try:
                alive = True
                for slot in range(len(readers)):
                    for _ in range(4):
                        if not _arm(slot):
                            alive = False
                            break
                        if pending[slot]:
                            break
                    if not alive:
                        break

                wait_handles = ([self._stop_win_event] if self._stop_win_event else []) + [int(e) for e in read_events]
                arr_t = wintypes.HANDLE * len(wait_handles)
                h_arr = arr_t(*wait_handles)
                offset = 1 if self._stop_win_event else 0

                while alive and not self._stop_flag.is_set():
                    # Poll every 2.0s ONLY while sleeping (backup if receiver didn't fire 0x41);
                    # once awake, sleep quietly in WaitForMultipleObjects with 0% CPU.
                    timeout_ms = 2000 if self._was_asleep else 60000
                    rc = k32.WaitForMultipleObjects(len(wait_handles), h_arr, False, timeout_ms)
                    if self._stop_flag.is_set():
                        break
                    if offset == 1 and rc == _WAIT_OBJECT_0:
                        break
                    if _WAIT_OBJECT_0 + offset <= rc < _WAIT_OBJECT_0 + len(wait_handles):
                        slot = int(rc - (_WAIT_OBJECT_0 + offset))
                        h, _ = readers[slot]
                        pending[slot] = False
                        if k32.GetOverlappedResult(h, byref(ovs[slot]), byref(nreads[slot]), False):
                            raw = bufs[slot].raw[:nreads[slot].value]
                            ev_info = classify_hidpp_notification(
                                raw, self._mgr.get_wireless_status_feat_idx()
                            )
                            if ev_info is not None:
                                kind, _dev = ev_info
                                if kind == "SLEEP":
                                    self._was_asleep = True
                                elif kind == "WAKE":
                                    if time.monotonic() - self._last_restore_ts >= 0.4:
                                        # Let sensor finish waking (~80ms) then immediately restore DPI!
                                        if not self._stop_flag.wait(0.08):
                                            self._restore_if_needed(reason="event")
                        # Re-arm listener for next packet
                        for _ in range(4):
                            if not _arm(slot):
                                alive = False
                                break
                            if pending[slot]:
                                break
                    else:
                        # Timeout: if mouse was asleep, do a fast wake check
                        if self._was_asleep:
                            self._restore_if_needed(reason="wake_poll")
            finally:
                for slot, is_p in enumerate(pending):
                    if is_p:
                        k32.CancelIoEx(readers[slot][0], byref(ovs[slot]))
                        k32.WaitForSingleObject(read_events[slot], 50)
                for e in read_events:
                    k32.CloseHandle(e)
                for h, _ in readers:
                    k32.CloseHandle(h)


# Shared process-wide singleton so battery taskbar badge, flyout, and settings share one lock & handle
_SHARED_MANAGER_LOCK = threading.Lock()
_SHARED_MANAGER: LogitechHidppManager | None = None


def get_shared_hidpp_manager() -> LogitechHidppManager:
    global _SHARED_MANAGER
    if _SHARED_MANAGER is not None:
        return _SHARED_MANAGER
    with _SHARED_MANAGER_LOCK:
        if _SHARED_MANAGER is None:
            _SHARED_MANAGER = LogitechHidppManager()
        return _SHARED_MANAGER


def shutdown_shared_hidpp_manager():
    global _SHARED_MANAGER
    with _SHARED_MANAGER_LOCK:
        if _SHARED_MANAGER is not None:
            _SHARED_MANAGER.close()
            _SHARED_MANAGER = None
