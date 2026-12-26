# -*- coding: utf-8 -*-
r"""ASUS TX Gaming / TUF hardware control & zero-driver real-time telemetry backend.

Ported from TXControl and refactored for AuroraDesktop:
- 100% pure Python stdlib + ctypes Win32 APIs (zero psutil, comtypes, or PIL).
- Direct ASUS ATKACPI (\\.\ATKACPI) IOCTL communication (independent of Armoury Crate).
- Direct NVIDIA NVML / NVAPI64 GPU telemetry + Windows PDH CPU frequency & utility.
- Fixes the CPU Boost ("CPU 睿频") persistence bug by:
  1. Persisting cpu_boost_mode, cpu_max_state, cpu_boost_lock_all_modes (default True),
     and per-mode mode_boost_map inside AuroraDesktop's config.json.
  2. Writing AC and DC indices for PERFBOOSTMODE & MAX_PROC_STATE across ALL Windows
     power schemes when cpu_boost_lock_all_modes is enabled, then verifying readback.
  3. Re-enforcing desired boost after mode switches and on startup / wake / AC-DC events,
     and never clobbering boost back to 2 when exiting manual mode.
"""

from __future__ import annotations

import collections
import copy
import ctypes
from ctypes import wintypes
import datetime
import math
import mmap
import os
import struct
import subprocess
import threading
import time
import uuid
import winreg
from dataclasses import dataclass
from typing import Any

kernel32 = ctypes.windll.kernel32
powrprof = ctypes.windll.powrprof
pdh = ctypes.windll.pdh

# ---------------------------------------------------------------------------
# Public Mode & CPU Boost Constants
# ---------------------------------------------------------------------------

TX_MODE_META: list[tuple[str, str, str]] = [
    ("windows", "Windows®", "系统调度"),
    ("silent", "安静", "极静低噪"),
    ("performance", "性能", "均衡流畅"),
    ("turbo", "增强", "满血释放"),
    ("manual", "手动", "定制曲线"),
]
TX_MODE_NAMES: dict[str, str] = {k: label for k, label, _sub in TX_MODE_META}
TX_MODE_SHORT: dict[str, str] = {
    "windows": "WIN",
    "silent": "静",
    "performance": "性",
    "turbo": "增",
    "manual": "手",
}
TX_MODE_KEYS: tuple[str, ...] = tuple(k for k, _l, _s in TX_MODE_META)

CPU_BOOST_QUICK_OPTIONS: list[tuple[int, str]] = [
    (0, "关闭"),
    (4, "高效"),
    (2, "积极"),
]
CPU_BOOST_LABELS: dict[int, str] = {
    0: "关闭睿频（低温极静）",
    1: "启用",
    2: "积极（全速释放）",
    3: "高效启用",
    4: "高效积极（温控平衡）",
    5: "积极且有保障",
    6: "高效、积极且有保障",
}

DEFAULT_TX_CONFIG: dict[str, Any] = {
    "current_mode": "performance",
    "battery_limit": 100,
    "cpu_boost_mode": 0,
    "cpu_max_state": 100,
    "cpu_boost_lock_all_modes": True,
    "mode_boost_map": {
        "windows": 0,
        "silent": 0,
        "performance": 0,
        "turbo": 0,
        "manual": 0,
    },
    "manual": {
        "cpu_curve": {
            "temps": [30, 50, 58, 65, 72, 78, 84, 90],
            "speeds": [5, 14, 24, 34, 46, 60, 74, 88],
        },
        "gpu_curve": {
            "temps": [30, 48, 55, 62, 68, 74, 80, 86],
            "speeds": [5, 14, 25, 35, 48, 62, 76, 90],
        },
        "gpu_extra_tgp": 45,
        "gpu_dynamic_boost": 15,
        "gpu_temp_target": 87,
        "cpu_boost_mode": 0,
        "cpu_max_state": 100,
        "cpu_spl": 65,
        "cpu_sppt": 80,
    },
}


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        v = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_tx_cfg(raw_cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Sanitize and deep-normalize a tx_control config dict (also handles legacy TXControl config)."""
    out = copy.deepcopy(DEFAULT_TX_CONFIG)
    if not isinstance(raw_cfg, dict):
        return out

    mode = str(raw_cfg.get("current_mode", out["current_mode"])).lower()
    out["current_mode"] = mode if mode in TX_MODE_NAMES else "performance"
    out["battery_limit"] = _clamp_int(raw_cfg.get("battery_limit", 100), 40, 100, 100)

    raw_manual = raw_cfg.get("manual")
    if isinstance(raw_manual, dict):
        for fan_key in ("cpu_curve", "gpu_curve"):
            fc = raw_manual.get(fan_key)
            if isinstance(fc, dict):
                temps = fc.get("temps")
                speeds = fc.get("speeds")
                if isinstance(temps, (list, tuple)) and isinstance(speeds, (list, tuple)) and temps and speeds:
                    tc, sc = AsusACPI._sanitize_curve(list(temps), list(speeds))
                    out["manual"][fan_key] = {"temps": tc, "speeds": sc}
        out["manual"]["gpu_extra_tgp"] = _clamp_int(raw_manual.get("gpu_extra_tgp", 45), 0, 90, 45)
        out["manual"]["gpu_dynamic_boost"] = _clamp_int(raw_manual.get("gpu_dynamic_boost", 15), 5, 25, 15)
        out["manual"]["gpu_temp_target"] = _clamp_int(raw_manual.get("gpu_temp_target", 87), 75, 87, 87)
        out["manual"]["cpu_spl"] = _clamp_int(raw_manual.get("cpu_spl", 65), 15, 115, 65)
        out["manual"]["cpu_sppt"] = _clamp_int(raw_manual.get("cpu_sppt", 80), 15, 135, 80)

    # Resolve CPU boost mode with fallback to manual.cpu_boost_mode for legacy migration
    if "cpu_boost_mode" in raw_cfg:
        boost = _clamp_int(raw_cfg["cpu_boost_mode"], 0, 6, 0)
    elif isinstance(raw_manual, dict) and "cpu_boost_mode" in raw_manual:
        boost = _clamp_int(raw_manual["cpu_boost_mode"], 0, 6, 0)
    else:
        boost = DEFAULT_TX_CONFIG["cpu_boost_mode"]

    if "cpu_max_state" in raw_cfg:
        max_state = _clamp_int(raw_cfg["cpu_max_state"], 50, 100, 100)
    elif isinstance(raw_manual, dict) and "cpu_max_state" in raw_manual:
        max_state = _clamp_int(raw_manual["cpu_max_state"], 50, 100, 100)
    else:
        max_state = DEFAULT_TX_CONFIG["cpu_max_state"]

    lock_all = bool(raw_cfg.get("cpu_boost_lock_all_modes", True))
    out["cpu_boost_mode"] = boost
    out["cpu_max_state"] = max_state
    out["cpu_boost_lock_all_modes"] = lock_all

    # Mode boost map
    raw_map = raw_cfg.get("mode_boost_map")
    mode_map: dict[str, int] = {}
    for mk in TX_MODE_KEYS:
        if isinstance(raw_map, dict) and mk in raw_map:
            mode_map[mk] = _clamp_int(raw_map[mk], 0, 6, boost)
        elif mk == "manual" and isinstance(raw_manual, dict) and "cpu_boost_mode" in raw_manual and not lock_all:
            mode_map[mk] = _clamp_int(raw_manual["cpu_boost_mode"], 0, 6, boost)
        else:
            mode_map[mk] = boost
    if lock_all:
        for mk in TX_MODE_KEYS:
            mode_map[mk] = boost
    out["mode_boost_map"] = mode_map

    if lock_all:
        out["manual"]["cpu_boost_mode"] = boost
    elif isinstance(raw_manual, dict) and "cpu_boost_mode" in raw_manual:
        out["manual"]["cpu_boost_mode"] = _clamp_int(raw_manual["cpu_boost_mode"], 0, 6, boost)
    else:
        out["manual"]["cpu_boost_mode"] = mode_map["manual"]
    out["manual"]["cpu_max_state"] = max_state
    return out


# ---------------------------------------------------------------------------
# ASUS ATKACPI Hardware Interface
# ---------------------------------------------------------------------------

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

IOCTL_ASUS_ACPI = 0x0022240C
METHOD_DSTS = 0x53545344  # "DSTS"
METHOD_DEVS = 0x53564544  # "DEVS"

DEV_CPU_FAN = 0x00110013
DEV_GPU_FAN = 0x00110014
DEV_MID_FAN = 0x00110031
DEV_CPU_FAN_CURVE = 0x00110024
DEV_GPU_FAN_CURVE = 0x00110025
DEV_MID_FAN_CURVE = 0x00110032

DEV_PERFORMANCE_MODE = 0x00120075
DEV_VIVO_MODE = 0x00110019
DEV_STATUS_MODE = 0x00090031

DEV_TEMP_CPU = 0x00120094
DEV_TEMP_GPU = 0x00120097

DEV_GPU_BASE = 0x00120099
DEV_GPU_POWER = 0x00120098
DEV_PPT_GPU_BOOST = 0x001200C0
DEV_PPT_GPU_TEMP = 0x001200C2

DEV_PPT_APU_SPPT = 0x001200A0
DEV_PPT_APU_SPL = 0x001200A3
DEV_PPT_APU_FPPT = 0x001200C1
DEV_PPT_CPU_TEMP = 0x0012009E

DEV_GPU_ECO = 0x00090020
DEV_GPU_MUX = 0x00090016
DEV_BATTERY_LIMIT = 0x00120057

PERF_BALANCED = 0
PERF_TURBO = 1
PERF_SILENT = 2
PERF_FULL_SPEED = 3
PERF_MANUAL = 4

# Win32 kernel32 signatures (64-bit safe)
kernel32.CreateFileW.argtypes = [
    ctypes.c_wchar_p,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_void_p,
]
kernel32.CreateFileW.restype = ctypes.c_void_p

kernel32.DeviceIoControl.argtypes = [
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.POINTER(ctypes.c_uint32),
    ctypes.c_void_p,
]
kernel32.DeviceIoControl.restype = ctypes.c_bool

kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_bool

kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p

kernel32.GetSystemFirmwareTable.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
kernel32.GetSystemFirmwareTable.restype = ctypes.c_uint32


@dataclass
class HardwareCapabilities:
    connected: bool = False
    performance_mode: bool = False
    cpu_fan: bool = False
    gpu_fan: bool = False
    cpu_temp: bool = False
    fan_curve: bool = False
    gpu_base_tgp: int = 55
    gpu_max_extra_tgp: int = 45
    gpu_power_control: bool = False
    gpu_boost_control: bool = False
    gpu_boost_max: int = 15
    gpu_temp_control: bool = False
    cpu_ppt_control: bool = False
    battery_limit: bool = False
    gpu_eco: bool = False
    gpu_mux: bool = False


class AsusACPI:
    r"""Thread-safe wrapper around \\.\ATKACPI IOCTL calls."""

    def __init__(self, model_name: str = "") -> None:
        self._lock = threading.RLock()
        self._handle: int | None = None
        self._model_name = model_name.upper()
        self._support_cache: dict[int, bool] = {}
        self.capabilities = HardwareCapabilities()
        self.connect()
        self.probe_capabilities()

    def connect(self) -> bool:
        with self._lock:
            self.close()
            handle = kernel32.CreateFileW(
                r"\\.\ATKACPI",
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                FILE_ATTRIBUTE_NORMAL,
                None,
            )
            if handle is None or handle == INVALID_HANDLE_VALUE:
                self._handle = None
                self.capabilities.connected = False
                return False
            self._handle = int(handle)
            self.capabilities.connected = True
            return True

    def close(self) -> None:
        with self._lock:
            if self._handle is not None:
                try:
                    kernel32.CloseHandle(ctypes.c_void_p(self._handle))
                except Exception:
                    pass
                self._handle = None
            self.capabilities.connected = False

    def is_connected(self) -> bool:
        return self._handle is not None

    def _ensure_connected(self) -> bool:
        if self._handle is not None:
            return True
        return self.connect()

    def _call_method(self, method_id: int, args: bytes, out_size: int = 64) -> bytes | None:
        with self._lock:
            if not self._ensure_connected():
                return None
            in_buf = struct.pack("<II", method_id, len(args)) + args
            out_buf = ctypes.create_string_buffer(out_size)
            bytes_ret = ctypes.c_uint32(0)
            ok = kernel32.DeviceIoControl(
                ctypes.c_void_p(self._handle),
                IOCTL_ASUS_ACPI,
                in_buf,
                len(in_buf),
                out_buf,
                out_size,
                ctypes.byref(bytes_ret),
                None,
            )
            if not ok:
                err = kernel32.GetLastError()
                if err in (6, 21, 1167) and self.connect():
                    ok = kernel32.DeviceIoControl(
                        ctypes.c_void_p(self._handle),
                        IOCTL_ASUS_ACPI,
                        in_buf,
                        len(in_buf),
                        out_buf,
                        out_size,
                        ctypes.byref(bytes_ret),
                        None,
                    )
                if not ok:
                    return None
            return out_buf.raw[: max(bytes_ret.value, 16)]

    def device_get(self, device_id: int) -> int:
        args = struct.pack("<II", device_id, 0)
        res = self._call_method(METHOD_DSTS, args, out_size=64)
        if not res or len(res) < 4:
            return -1
        raw = struct.unpack("<i", res[:4])[0]
        return raw - 65536

    def device_get_buffer(self, device_id: int, status: int = 0, out_size: int = 64) -> bytes:
        args = struct.pack("<II", device_id, status)
        res = self._call_method(METHOD_DSTS, args, out_size=out_size)
        return res if res else bytes(16)

    def device_set_int(self, device_id: int, status: int) -> int:
        args = struct.pack("<II", device_id, status & 0xFFFFFFFF)
        res = self._call_method(METHOD_DEVS, args, out_size=64)
        if not res or len(res) < 4:
            return -1
        return struct.unpack("<i", res[:4])[0]

    def device_set_bytes(self, device_id: int, payload: bytes) -> int:
        args = struct.pack("<I", device_id) + payload
        res = self._call_method(METHOD_DEVS, args, out_size=64)
        if not res or len(res) < 4:
            return -1
        return struct.unpack("<i", res[:4])[0]

    def is_supported(self, device_id: int, use_cache: bool = True) -> bool:
        if use_cache and device_id in self._support_cache:
            return self._support_cache[device_id]
        supported = self.device_get(device_id) >= 0
        self._support_cache[device_id] = supported
        return supported

    def probe_capabilities(self) -> HardwareCapabilities:
        cap = HardwareCapabilities(connected=self.is_connected())
        if not cap.connected:
            self.capabilities = cap
            return cap

        cap.performance_mode = self.is_supported(DEV_PERFORMANCE_MODE)
        cap.cpu_fan = self.is_supported(DEV_CPU_FAN)
        cap.gpu_fan = self.is_supported(DEV_GPU_FAN)
        cap.cpu_temp = self.is_supported(DEV_TEMP_CPU)

        cpu_curve = self.get_default_fan_curve("cpu", "performance")
        cap.fan_curve = len(cpu_curve["temps"]) == 8 and any(cpu_curve["speeds"])

        gpu_base = self.device_get(DEV_GPU_BASE)
        if 20 <= gpu_base <= 175:
            cap.gpu_base_tgp = gpu_base
        gpu_extra = self.device_get(DEV_GPU_POWER)
        if gpu_extra >= 0:
            cap.gpu_power_control = True
            cap.gpu_max_extra_tgp = max(gpu_extra, 45) if gpu_extra <= 90 else 45

        cap.gpu_boost_control = self.is_supported(DEV_PPT_GPU_BOOST)
        if any(tag in self._model_name for tag in ("FA608U", "FA608P", "FX608", "FA401U", "GA403UM", "GA403UH")):
            cap.gpu_boost_max = 15
        else:
            cap.gpu_boost_max = 25

        cap.gpu_temp_control = self.is_supported(DEV_PPT_GPU_TEMP)
        cap.cpu_ppt_control = self.is_supported(DEV_PPT_APU_SPL) and self.is_supported(DEV_PPT_APU_SPPT)
        cap.battery_limit = self.is_supported(DEV_BATTERY_LIMIT)
        cap.gpu_eco = self.is_supported(DEV_GPU_ECO)
        cap.gpu_mux = self.is_supported(DEV_GPU_MUX)

        self.capabilities = cap
        return cap

    def get_fan_rpm(self, fan: str) -> int:
        dev_id = DEV_GPU_FAN if fan == "gpu" else DEV_CPU_FAN
        raw = self.device_get(dev_id)
        if raw < 0:
            return 0
        hundreds = raw & 0xFFFF
        if hundreds > 120:
            return 0
        return hundreds * 100

    def get_cpu_temp(self) -> int | None:
        val = self.device_get(DEV_TEMP_CPU)
        if 10 <= val <= 115:
            return val
        return None

    def get_gpu_eco(self) -> int:
        val = self.device_get(DEV_GPU_ECO)
        return val if val in (0, 1) else 0

    def get_gpu_mux(self) -> int:
        val = self.device_get(DEV_GPU_MUX)
        return val if val in (0, 1) else -1

    def set_battery_limit(self, limit: int) -> bool:
        limit = max(40, min(100, int(limit)))
        res = self.device_set_int(DEV_BATTERY_LIMIT, limit)
        return res == 1

    @staticmethod
    def _sanitize_curve(temps: list[int], speeds: list[int]) -> tuple[list[int], list[int]]:
        """Ensure 8 strictly increasing temperatures (20..100C) and non-decreasing speeds (0..100%)."""
        t_clean = [int(x) for x in temps[:8]]
        s_clean = [max(0, min(100, int(x))) for x in speeds[:8]]
        while len(t_clean) < 8:
            t_clean.append(min(100, (t_clean[-1] + 5) if t_clean else 30))
        while len(s_clean) < 8:
            s_clean.append(s_clean[-1] if s_clean else 0)

        for i in range(8):
            if t_clean[i] > 100 or t_clean[i] < 20:
                if i == 0:
                    t_clean[i] = 30
                else:
                    t_clean[i] = min(98, t_clean[i - 1] + 5)

        t_clean[0] = max(20, min(90, t_clean[0]))
        for i in range(1, 8):
            if t_clean[i] <= t_clean[i - 1]:
                t_clean[i] = min(100, t_clean[i - 1] + 2)
        for i in range(6, -1, -1):
            if t_clean[i] >= t_clean[i + 1]:
                t_clean[i] = max(20, t_clean[i + 1] - 1)

        for i in range(1, 8):
            if s_clean[i] < s_clean[i - 1]:
                s_clean[i] = s_clean[i - 1]

        return t_clean, s_clean

    def get_default_fan_curve(self, fan: str, mode: str = "performance") -> dict[str, list[int]]:
        mode_map = {
            "performance": 0,
            "windows": 0,
            "balanced": 0,
            "silent": 1,
            "turbo": 2,
            "manual": 2,
        }
        fan_mode = mode_map.get(mode, 0)
        dev_id = DEV_GPU_FAN_CURVE if fan == "gpu" else DEV_CPU_FAN_CURVE
        raw = self.device_get_buffer(dev_id, fan_mode, out_size=64)
        if len(raw) >= 16 and any(raw[:16]):
            temps = list(raw[:8])
            speeds = list(raw[8:16])
            t_clean, s_clean = self._sanitize_curve(temps, speeds)
            return {"temps": t_clean, "speeds": s_clean}

        return {
            "temps": [30, 40, 50, 60, 70, 78, 85, 92],
            "speeds": [0, 8, 18, 30, 45, 62, 80, 95],
        }

    def set_fan_curve(self, fan: str, temps: list[int], speeds: list[int]) -> bool:
        t_clean, s_clean = self._sanitize_curve(temps, speeds)
        payload = bytes(t_clean + s_clean)
        dev_id = DEV_GPU_FAN_CURVE if fan == "gpu" else DEV_CPU_FAN_CURVE
        res = self.device_set_bytes(dev_id, payload)
        return res == 1

    def set_performance_mode(self, mode_key: str) -> dict[str, Any]:
        target_map = {
            "windows": PERF_BALANCED,
            "silent": PERF_SILENT,
            "performance": PERF_BALANCED,
            "turbo": PERF_TURBO,
            "manual": PERF_MANUAL,
        }
        code = target_map.get(mode_key, PERF_BALANCED)
        if not self.is_connected():
            return {"ok": False, "raw_result": -1, "firmware_code": code, "detail": "ATKACPI 未连接"}

        res = self.device_set_int(DEV_PERFORMANCE_MODE, code)
        used_code = code
        if mode_key == "manual" and res != 1:
            used_code = PERF_TURBO
            res = self.device_set_int(DEV_PERFORMANCE_MODE, PERF_TURBO)
        return {"ok": res == 1, "raw_result": res, "firmware_code": used_code}

    def apply_manual_profile(self, manual_cfg: dict[str, Any]) -> dict[str, Any]:
        report: dict[str, Any] = {
            "mode_ok": False,
            "cpu_fan_ok": False,
            "gpu_fan_ok": False,
            "gpu_power_ok": None,
            "gpu_boost_ok": None,
            "gpu_temp_ok": None,
            "cpu_ppt_ok": None,
        }
        mode_res = self.set_performance_mode("manual")
        report["mode_ok"] = mode_res["ok"]
        report["firmware_code"] = mode_res.get("firmware_code")

        time.sleep(0.12)

        cpu_curve = manual_cfg.get("cpu_curve")
        gpu_curve = manual_cfg.get("gpu_curve")
        if cpu_curve:
            ok_cpu = self.set_fan_curve("cpu", cpu_curve["temps"], cpu_curve["speeds"])
            if not ok_cpu and report.get("firmware_code") == PERF_MANUAL:
                self.device_set_int(DEV_PERFORMANCE_MODE, PERF_TURBO)
                time.sleep(0.12)
                ok_cpu = self.set_fan_curve("cpu", cpu_curve["temps"], cpu_curve["speeds"])
                report["firmware_code"] = PERF_TURBO
            report["cpu_fan_ok"] = ok_cpu

        if gpu_curve:
            report["gpu_fan_ok"] = self.set_fan_curve("gpu", gpu_curve["temps"], gpu_curve["speeds"])

        if self.capabilities.gpu_power_control and "gpu_extra_tgp" in manual_cfg:
            extra = max(0, min(self.capabilities.gpu_max_extra_tgp, int(manual_cfg["gpu_extra_tgp"])))
            report["gpu_power_ok"] = self.device_set_int(DEV_GPU_POWER, extra) == 1

        if self.capabilities.gpu_boost_control and "gpu_dynamic_boost" in manual_cfg:
            boost = max(5, min(self.capabilities.gpu_boost_max, int(manual_cfg["gpu_dynamic_boost"])))
            r_boost = self.device_set_int(DEV_PPT_GPU_BOOST, boost)
            if r_boost == 0:
                r_boost = self.device_set_int(DEV_PPT_GPU_BOOST, boost)
            report["gpu_boost_ok"] = r_boost == 1

        if self.capabilities.gpu_temp_control and "gpu_temp_target" in manual_cfg:
            temp_t = max(75, min(87, int(manual_cfg["gpu_temp_target"])))
            report["gpu_temp_ok"] = self.device_set_int(DEV_PPT_GPU_TEMP, temp_t) == 1

        if self.capabilities.cpu_ppt_control and "cpu_spl" in manual_cfg:
            spl = max(15, min(115, int(manual_cfg["cpu_spl"])))
            sppt = max(spl, min(135, int(manual_cfg.get("cpu_sppt", spl))))
            ok_spl = self.device_set_int(DEV_PPT_APU_SPL, spl) == 1
            ok_sppt = self.device_set_int(DEV_PPT_APU_SPPT, sppt) == 1
            report["cpu_ppt_ok"] = ok_spl and ok_sppt

        return report


# ---------------------------------------------------------------------------
# Pure Win32 Telemetry Helpers (Zero psutil)
# ---------------------------------------------------------------------------


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_uint32),
        ("BatteryFullLifeTime", ctypes.c_uint32),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", ctypes.c_uint32),
        ("dwHighDateTime", ctypes.c_uint32),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _get_battery_status() -> dict[str, Any]:
    sps = _SYSTEM_POWER_STATUS()
    try:
        if kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            no_bat = bool(sps.BatteryFlag & 128) or sps.BatteryFlag == 255
            pct = int(sps.BatteryLifePercent) if sps.BatteryLifePercent <= 100 else 100
            plugged = sps.ACLineStatus != 0
            return {"present": not no_bat, "percent": pct, "plugged": plugged}
    except Exception:
        pass
    return {"present": False, "percent": 100, "plugged": True}


def _get_virtual_memory_info() -> dict[str, float]:
    ms = _MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    try:
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)) and ms.ullTotalPhys > 0:
            total = ms.ullTotalPhys / (1024 ** 3)
            avail = ms.ullAvailPhys / (1024 ** 3)
            used = max(0.0, total - avail)
            pct = (used / total) * 100.0
            return {
                "ram_total_gb": round(total, 1),
                "ram_used_gb": round(used, 1),
                "ram_avail_gb": round(avail, 1),
                "ram_percent": round(pct, 1),
            }
    except Exception:
        pass
    return {"ram_total_gb": 0.0, "ram_used_gb": 0.0, "ram_avail_gb": 0.0, "ram_percent": 0.0}


def _get_fixed_disks() -> dict[str, Any]:
    DRIVE_FIXED = 3
    total_bytes = 0
    used_bytes = 0
    drives: list[dict[str, Any]] = []
    try:
        buf = ctypes.create_unicode_buffer(512)
        length = kernel32.GetLogicalDriveStringsW(len(buf), buf)
        if length > 0:
            raw = buf[:length]
            roots = [r for r in raw.split("\x00") if r]
            for root in roots:
                try:
                    if kernel32.GetDriveTypeW(root) != DRIVE_FIXED:
                        continue
                    free_avail = ctypes.c_uint64(0)
                    total_b = ctypes.c_uint64(0)
                    total_free = ctypes.c_uint64(0)
                    if kernel32.GetDiskFreeSpaceExW(
                        root, ctypes.byref(free_avail), ctypes.byref(total_b), ctypes.byref(total_free)
                    ):
                        t = int(total_b.value)
                        f = int(total_free.value)
                        u = max(0, t - f)
                        if t <= 0:
                            continue
                        total_bytes += t
                        used_bytes += u
                        drives.append(
                            {
                                "drive": root.rstrip("\\"),
                                "used_gb": round(u / (1024 ** 3), 1),
                                "total_gb": round(t / (1024 ** 3), 1),
                                "free_gb": round(f / (1024 ** 3), 1),
                                "percent": round((u / t) * 100.0, 1),
                            }
                        )
                except Exception:
                    continue
    except Exception:
        pass
    total_gb = round(total_bytes / (1024 ** 3), 1)
    used_gb = round(used_bytes / (1024 ** 3), 1)
    pct = round((used_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
    return {"used_gb": used_gb, "total_gb": total_gb, "percent": pct, "drives": drives}


def _get_cpu_core_thread_counts() -> tuple[int, int]:
    threads = os.cpu_count() or 8
    phys_cores = 0
    try:
        RelationProcessorCore = 0
        size = wintypes.DWORD(0)
        kernel32.GetLogicalProcessorInformationEx(RelationProcessorCore, None, ctypes.byref(size))
        if size.value > 0:
            buf = ctypes.create_string_buffer(size.value)
            if kernel32.GetLogicalProcessorInformationEx(RelationProcessorCore, buf, ctypes.byref(size)):
                offset = 0
                raw = buf.raw[: size.value]
                while offset + 8 <= len(raw):
                    rel, rec_sz = struct.unpack_from("<II", raw, offset)
                    if rec_sz == 0:
                        break
                    if rel == RelationProcessorCore:
                        phys_cores += 1
                    offset += rec_sz
    except Exception:
        pass
    if phys_cores <= 0:
        phys_cores = max(1, threads // 2)
    return phys_cores, threads


class _SystemCpuUsageReader:
    """Fallback CPU usage (%) via Win32 GetSystemTimes FILETIME deltas."""

    def __init__(self) -> None:
        self._last: tuple[int, int, int] | None = None
        self.read()

    @staticmethod
    def _ft(ft: _FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    def read(self) -> int:
        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        try:
            if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
                return 0
            cur = (self._ft(idle), self._ft(kern), self._ft(user))
            prev = self._last
            self._last = cur
            if prev is None:
                return 0
            di = cur[0] - prev[0]
            dk = cur[1] - prev[1]
            du = cur[2] - prev[2]
            total = dk + du
            if total <= 0:
                return 0
            busy = max(0, total - di)
            return max(0, min(100, int(round((busy / total) * 100.0))))
        except Exception:
            return 0


def check_armoury_crate_running() -> bool:
    TH32CS_SNAPPROCESS = 0x00000002
    targets = {"armourycrate.service.exe", "armourycrateservice.exe", "armourycrate.exe"}
    snap = None
    try:
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL

        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return False
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if kernel32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(pe)):
            while True:
                if str(pe.szExeFile).lower() in targets:
                    return True
                if not kernel32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(pe)):
                    break
    except Exception:
        pass
    finally:
        if snap and snap != INVALID_HANDLE_VALUE:
            try:
                kernel32.CloseHandle(ctypes.c_void_p(snap))
            except Exception:
                pass
    return False


# ---------------------------------------------------------------------------
# Windows Power Plan & CPU Boost Persistence Controller (Bug Fix!)
# ---------------------------------------------------------------------------

OVERLAY_BEST_EFFICIENCY = "961cc777-2547-4f9d-8174-7d86181b8a7a"
OVERLAY_BALANCED = "00000000-0000-0000-0000-000000000000"
OVERLAY_BEST_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"

SCHEME_WINDOWS_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
SUBGROUP_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
SETTING_PERF_BOOST_MODE = "be337238-0d82-4146-a960-4f3749d470c7"
SETTING_MAX_PROC_STATE = "bc5038f7-23e0-4960-96da-33abaf5935ec"


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, guid_str: str) -> "GUID":
        u = uuid.UUID(guid_str)
        data4 = (ctypes.c_ubyte * 8)(*u.bytes[8:])
        return cls(u.time_low, u.time_mid, u.time_hi_version, data4)

    def to_str(self) -> str:
        raw = (
            self.Data1.to_bytes(4, "big")
            + self.Data2.to_bytes(2, "big")
            + self.Data3.to_bytes(2, "big")
            + bytes(self.Data4)
        )
        return str(uuid.UUID(bytes=raw))


powrprof.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(GUID))]
powrprof.PowerGetActiveScheme.restype = ctypes.c_uint32
powrprof.PowerSetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(GUID)]
powrprof.PowerSetActiveScheme.restype = ctypes.c_uint32
powrprof.PowerWriteACValueIndex.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.c_uint32,
]
powrprof.PowerWriteACValueIndex.restype = ctypes.c_uint32
powrprof.PowerWriteDCValueIndex.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.c_uint32,
]
powrprof.PowerWriteDCValueIndex.restype = ctypes.c_uint32
powrprof.PowerReadACValueIndex.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint32),
]
powrprof.PowerReadACValueIndex.restype = ctypes.c_uint32
powrprof.PowerReadDCValueIndex.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_uint32),
]
powrprof.PowerReadDCValueIndex.restype = ctypes.c_uint32


def _set_overlay(guid_str: str) -> bool:
    try:
        fn = powrprof.PowerSetActiveOverlayScheme
        fn.argtypes = [ctypes.POINTER(GUID)]
        fn.restype = ctypes.c_uint32
        g = GUID.from_str(guid_str)
        return fn(ctypes.byref(g)) == 0
    except Exception:
        return False


class PowerController:
    """Manages Windows power schemes, overlay modes, and persistent CPU boost settings."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.schemes: dict[str, str] = {}
        self.refresh_schemes()

    def refresh_schemes(self) -> dict[str, str]:
        with self._lock:
            self.schemes.clear()
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                out = subprocess.check_output(
                    ["powercfg", "/list"],
                    startupinfo=si,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stderr=subprocess.DEVNULL,
                )
                text = ""
                for enc in ("utf-8", "gbk", "mbcs"):
                    try:
                        text = out.decode(enc)
                        break
                    except Exception:
                        continue
                for line in text.splitlines():
                    if "(" in line and ")" in line and "-" in line:
                        for token in line.replace(":", " ").split():
                            if len(token) == 36 and token.count("-") == 4:
                                name_start = line.find("(")
                                name_end = line.rfind(")")
                                name = line[name_start + 1 : name_end].strip() if name_start != -1 else token
                                self.schemes[token.lower()] = name
                                break
            except Exception:
                pass
            return dict(self.schemes)

    def get_active_scheme_guid(self) -> str:
        ptr = ctypes.POINTER(GUID)()
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(ptr)) == 0 and ptr:
            try:
                return ptr.contents.to_str().lower()
            finally:
                kernel32.LocalFree(ptr)
        return SCHEME_WINDOWS_BALANCED

    def get_active_scheme_name(self) -> str:
        guid = self.get_active_scheme_guid()
        with self._lock:
            if guid not in self.schemes:
                self.refresh_schemes()
            return self.schemes.get(guid, "平衡")

    def detect_initial_mode(self) -> str:
        name = self.get_active_scheme_name().lower()
        if "turbo" in name or "增强" in name:
            return "turbo"
        if "silent" in name or "quiet" in name or "安静" in name:
            return "silent"
        if "performance" in name or "性能" in name:
            return "performance"
        return "windows"

    def _find_scheme_by_keywords(self, keywords: tuple[str, ...]) -> str | None:
        for guid, name in self.schemes.items():
            low = name.lower()
            if any(k in low for k in keywords):
                return guid
        return None

    def set_scheme(self, guid_str: str) -> bool:
        try:
            g = GUID.from_str(guid_str)
            return powrprof.PowerSetActiveScheme(None, ctypes.byref(g)) == 0
        except Exception:
            return False

    def apply_windows_mode(self, mode_key: str) -> dict[str, Any]:
        with self._lock:
            if not self.schemes:
                self.refresh_schemes()

            balanced_guid = SCHEME_WINDOWS_BALANCED
            if balanced_guid not in self.schemes:
                balanced_guid = self._find_scheme_by_keywords(("平衡", "balanced")) or self.get_active_scheme_guid()

            turbo_guid = self._find_scheme_by_keywords(("turbo", "增强"))
            perf_guid = self._find_scheme_by_keywords(("performance", "性能"))
            silent_guid = self._find_scheme_by_keywords(("silent", "quiet", "安静"))

            target_scheme = balanced_guid
            target_overlay = OVERLAY_BALANCED

            if mode_key == "windows":
                target_scheme = balanced_guid
                target_overlay = OVERLAY_BALANCED
            elif mode_key == "silent":
                target_scheme = silent_guid or balanced_guid
                target_overlay = OVERLAY_BEST_EFFICIENCY
            elif mode_key == "performance":
                target_scheme = perf_guid or balanced_guid
                target_overlay = OVERLAY_BALANCED
            elif mode_key in ("turbo", "manual"):
                target_scheme = turbo_guid or perf_guid or balanced_guid
                target_overlay = OVERLAY_BEST_PERFORMANCE

            scheme_ok = self.set_scheme(target_scheme)
            if not scheme_ok:
                self.refresh_schemes()
                scheme_ok = self.set_scheme(target_scheme)

            overlay_ok = _set_overlay(target_overlay)
            return {
                "scheme_guid": target_scheme,
                "scheme_name": self.schemes.get(target_scheme, target_scheme),
                "scheme_ok": scheme_ok,
                "overlay_ok": overlay_ok,
            }

    def get_cpu_boost_settings(self, scheme_guid: str | None = None) -> dict[str, int]:
        guid_str = (scheme_guid or self.get_active_scheme_guid()).lower()
        target_guid = GUID.from_str(guid_str)
        sub = GUID.from_str(SUBGROUP_PROCESSOR)
        boost_id = GUID.from_str(SETTING_PERF_BOOST_MODE)
        max_id = GUID.from_str(SETTING_MAX_PROC_STATE)

        ac_boost = ctypes.c_uint32(2)
        dc_boost = ctypes.c_uint32(2)
        ac_max = ctypes.c_uint32(100)
        dc_max = ctypes.c_uint32(100)

        powrprof.PowerReadACValueIndex(None, ctypes.byref(target_guid), ctypes.byref(sub), ctypes.byref(boost_id), ctypes.byref(ac_boost))
        powrprof.PowerReadDCValueIndex(None, ctypes.byref(target_guid), ctypes.byref(sub), ctypes.byref(boost_id), ctypes.byref(dc_boost))
        powrprof.PowerReadACValueIndex(None, ctypes.byref(target_guid), ctypes.byref(sub), ctypes.byref(max_id), ctypes.byref(ac_max))
        powrprof.PowerReadDCValueIndex(None, ctypes.byref(target_guid), ctypes.byref(sub), ctypes.byref(max_id), ctypes.byref(dc_max))

        plugged = _get_battery_status().get("plugged", True)
        cur_boost = int(ac_boost.value if plugged else dc_boost.value)
        cur_max = max(50, min(100, int(ac_max.value if plugged else dc_max.value)))
        return {
            "cpu_boost_mode": cur_boost,
            "cpu_max_state": cur_max,
            "ac_boost": int(ac_boost.value),
            "dc_boost": int(dc_boost.value),
        }

    def set_cpu_boost_settings(
        self,
        boost_mode: int,
        max_state: int = 100,
        apply_all_schemes: bool = True,
    ) -> bool:
        """Write AC & DC boost mode and max processor state across all schemes (or active only)."""
        boost_mode = max(0, min(6, int(boost_mode)))
        max_state = max(50, min(100, int(max_state)))
        with self._lock:
            active_guid_str = self.get_active_scheme_guid().lower()
            if apply_all_schemes and not self.schemes:
                self.refresh_schemes()

            target_guids = {active_guid_str}
            if apply_all_schemes:
                target_guids.update(g.lower() for g in self.schemes.keys())

            sub = GUID.from_str(SUBGROUP_PROCESSOR)
            boost_id = GUID.from_str(SETTING_PERF_BOOST_MODE)
            max_id = GUID.from_str(SETTING_MAX_PROC_STATE)

            active_ok = False
            all_ok = True
            for g_str in sorted(target_guids):
                try:
                    g = GUID.from_str(g_str)
                    r1 = powrprof.PowerWriteACValueIndex(None, ctypes.byref(g), ctypes.byref(sub), ctypes.byref(boost_id), boost_mode)
                    r2 = powrprof.PowerWriteDCValueIndex(None, ctypes.byref(g), ctypes.byref(sub), ctypes.byref(boost_id), boost_mode)
                    r3 = powrprof.PowerWriteACValueIndex(None, ctypes.byref(g), ctypes.byref(sub), ctypes.byref(max_id), max_state)
                    r4 = powrprof.PowerWriteDCValueIndex(None, ctypes.byref(g), ctypes.byref(sub), ctypes.byref(max_id), max_state)
                    ok = all(r == 0 for r in (r1, r2, r3, r4))
                    if g_str == active_guid_str:
                        active_ok = ok
                    if not ok:
                        all_ok = False
                except Exception:
                    all_ok = False

            active_guid = GUID.from_str(active_guid_str)
            r_apply = powrprof.PowerSetActiveScheme(None, ctypes.byref(active_guid))
            if not active_ok or r_apply != 0:
                return False

            # Verify readback on active scheme
            readback = self.get_cpu_boost_settings(active_guid_str)
            verified = (
                readback["ac_boost"] == boost_mode
                and readback["dc_boost"] == boost_mode
                and readback["cpu_max_state"] == max_state
            )
            return verified and (all_ok if not apply_all_schemes else True)


# ---------------------------------------------------------------------------
# SMBIOS, PDH CPU Frequency, HWiNFO Optional Voltage & NVIDIA NVML/NVAPI64
# ---------------------------------------------------------------------------

PDH_FMT_DOUBLE = 0x00000200
PDH_CSTATUS_VALID_DATA = 0x00000000
PDH_CSTATUS_NEW_DATA = 0x00000001


class PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [
        ("CStatus", ctypes.c_uint32),
        ("_pad", ctypes.c_uint32),
        ("doubleValue", ctypes.c_double),
    ]


pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhOpenQueryW.restype = ctypes.c_uint32
pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhAddEnglishCounterW.restype = ctypes.c_uint32
pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
pdh.PdhCollectQueryData.restype = ctypes.c_uint32
pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(PDH_FMT_COUNTERVALUE)]
pdh.PdhGetFormattedCounterValue.restype = ctypes.c_uint32
pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
pdh.PdhCloseQuery.restype = ctypes.c_uint32


def _read_registry_str(root, path: str, name: str, default: str = "") -> str:
    try:
        with winreg.OpenKey(root, path) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return str(val).strip()
    except Exception:
        return default


def _read_registry_int(root, path: str, name: str, default: int = 0) -> int:
    try:
        with winreg.OpenKey(root, path) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return int(val)
    except Exception:
        return default


def _parse_smbios_info() -> dict[str, Any]:
    result: dict[str, Any] = {"ram_speed_mts": 0, "cpu_nominal_mv": 0, "cpu_max_mhz": 0}
    try:
        sig_rsmb = 0x52534D42  # 'RSMB'
        size = kernel32.GetSystemFirmwareTable(sig_rsmb, 0, None, 0)
        if size <= 8:
            return result
        buf = ctypes.create_string_buffer(size)
        got = kernel32.GetSystemFirmwareTable(sig_rsmb, 0, buf, size)
        if got <= 8:
            return result
        raw = buf.raw[:got]
        table_len = struct.unpack_from("<I", raw, 4)[0]
        data = raw[8 : 8 + table_len]

        pos = 0
        ram_speeds: list[int] = []
        while pos + 4 <= len(data):
            stype = data[pos]
            slen = data[pos + 1]
            if slen < 4 or pos + slen > len(data):
                break
            if stype == 4 and slen >= 0x16:
                volt_byte = data[pos + 0x11]
                if volt_byte & 0x80:
                    v_tenths = volt_byte & 0x7F
                    if 5 <= v_tenths <= 25:
                        result["cpu_nominal_mv"] = v_tenths * 100
                max_mhz = struct.unpack_from("<H", data, pos + 0x14)[0]
                if 1000 <= max_mhz <= 7000:
                    result["cpu_max_mhz"] = max_mhz
            elif stype == 17:
                mem_size = struct.unpack_from("<H", data, pos + 0x0C)[0] if slen >= 0x0E else 0
                if mem_size > 0:
                    conf_speed = struct.unpack_from("<H", data, pos + 0x20)[0] if slen >= 0x22 else 0
                    rated_speed = struct.unpack_from("<H", data, pos + 0x15)[0] if slen >= 0x17 else 0
                    if conf_speed == 0xFFFF and slen >= 0x5C:
                        conf_speed = struct.unpack_from("<I", data, pos + 0x58)[0]
                    spd = conf_speed if 800 <= conf_speed <= 12800 else rated_speed
                    if 800 <= spd <= 12800:
                        ram_speeds.append(spd)

            pos += slen
            while pos + 1 < len(data):
                if data[pos] == 0 and data[pos + 1] == 0:
                    pos += 2
                    break
                pos += 1
            else:
                break
        if ram_speeds:
            result["ram_speed_mts"] = max(ram_speeds)
    except Exception:
        pass
    return result


class PdhCpuFreqReader:
    """Zero-subprocess Windows PDH real-time CPU frequency & utility reader."""

    def __init__(self, base_mhz: int) -> None:
        self._base_mhz = max(1000, base_mhz)
        self._query = ctypes.c_void_p()
        self._total_counter = ctypes.c_void_p()
        self._util_counter = ctypes.c_void_p()
        self._core_counters: list[ctypes.c_void_p] = []
        self._ready = False
        self._init_pdh()

    def _init_pdh(self) -> None:
        try:
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query)) != 0:
                return
            r = pdh.PdhAddEnglishCounterW(
                self._query,
                r"\Processor Information(_Total)\% Processor Performance",
                None,
                ctypes.byref(self._total_counter),
            )
            if r != 0:
                self.close()
                return
            rc_util = pdh.PdhAddEnglishCounterW(
                self._query,
                r"\Processor Information(_Total)\% Processor Utility",
                None,
                ctypes.byref(self._util_counter),
            )
            if rc_util != 0:
                self._util_counter = ctypes.c_void_p()

            logical = min(os.cpu_count() or 8, 32)
            for idx in range(logical):
                c = ctypes.c_void_p()
                rc = pdh.PdhAddEnglishCounterW(
                    self._query,
                    rf"\Processor Information(0,{idx})\% Processor Performance",
                    None,
                    ctypes.byref(c),
                )
                if rc == 0:
                    self._core_counters.append(c)
            pdh.PdhCollectQueryData(self._query)
            self._ready = True
        except Exception:
            self.close()

    def read(self) -> tuple[int, int, int | None]:
        if not self._ready:
            return self._base_mhz, self._base_mhz, None
        try:
            if pdh.PdhCollectQueryData(self._query) != 0:
                return self._base_mhz, self._base_mhz, None
            val = PDH_FMT_COUNTERVALUE()
            avg_mhz = self._base_mhz
            if pdh.PdhGetFormattedCounterValue(self._total_counter, PDH_FMT_DOUBLE, None, ctypes.byref(val)) == 0:
                if val.CStatus in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA) and val.doubleValue > 5:
                    avg_mhz = int(round(self._base_mhz * val.doubleValue / 100.0))

            usage_pct: int | None = None
            if self._util_counter:
                uv = PDH_FMT_COUNTERVALUE()
                if pdh.PdhGetFormattedCounterValue(self._util_counter, PDH_FMT_DOUBLE, None, ctypes.byref(uv)) == 0:
                    if uv.CStatus in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA):
                        usage_pct = max(0, min(100, int(round(uv.doubleValue))))

            peak_mhz = avg_mhz
            for c in self._core_counters:
                cv = PDH_FMT_COUNTERVALUE()
                if pdh.PdhGetFormattedCounterValue(c, PDH_FMT_DOUBLE, None, ctypes.byref(cv)) == 0:
                    if cv.CStatus in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA) and cv.doubleValue > 5:
                        m = int(round(self._base_mhz * cv.doubleValue / 100.0))
                        if m > peak_mhz:
                            peak_mhz = m
            return avg_mhz, peak_mhz, usage_pct
        except Exception:
            return self._base_mhz, self._base_mhz, None

    def close(self) -> None:
        if self._query:
            try:
                pdh.PdhCloseQuery(self._query)
            except Exception:
                pass
            self._query = ctypes.c_void_p()
        self._ready = False


class HwInfoVoltageReader:
    """Optional zero-driver reader for HWiNFO64 shared memory if running."""

    def read_cpu_voltage_mv(self) -> int | None:
        try:
            FILE_MAP_READ = 0x0004
            OpenFileMappingW = kernel32.OpenFileMappingW
            OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
            OpenFileMappingW.restype = ctypes.c_void_p
            hmap = OpenFileMappingW(FILE_MAP_READ, False, "Global\\HWiNFO_SENS_SM2")
            if not hmap:
                return None
            kernel32.CloseHandle(ctypes.c_void_p(hmap))

            with mmap.mmap(-1, 44, tagname="Global\\HWiNFO_SENS_SM2", access=mmap.ACCESS_READ) as mm:
                hdr = mm.read(44)
            sig, _ver, _rev, _pt, _os, _ss, _ns, off_r, sz_r, num_r = struct.unpack("<4sIIqIIIIII", hdr)
            if sig != b"HWiS" or sz_r < 280 or num_r == 0 or num_r > 4096:
                return None
            total_sz = off_r + sz_r * num_r
            with mmap.mmap(-1, total_sz, tagname="Global\\HWiNFO_SENS_SM2", access=mmap.ACCESS_READ) as mm:
                buf = mm.read(total_sz)
            for i in range(num_r):
                base = off_r + i * sz_r
                rtype = struct.unpack_from("<I", buf, base)[0]
                if rtype != 2:
                    continue
                label = buf[base + 12 : base + 140].split(b"\x00", 1)[0].decode("latin1", errors="ignore").lower()
                if any(k in label for k in ("cpu core vid", "core vid", "vcore", "svi2 tfn", "svi3", "cpu core voltage")):
                    val = struct.unpack_from("<d", buf, base + 284)[0]
                    if 0.3 <= val <= 1.8:
                        return int(round(val * 1000))
        except Exception:
            pass
        return None


class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint32), ("memory", ctypes.c_uint32)]


class _NvmlMemory(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("free", ctypes.c_uint64), ("used", ctypes.c_uint64)]


class NvidiaMonitor:
    """Direct NVML + NVAPI64 reader for RTX Laptop GPU metrics."""

    def __init__(self) -> None:
        self._nvml = None
        self._nvml_dev = ctypes.c_void_p()
        self._nvapi = None
        self._nvapi_gpu = ctypes.c_void_p()
        self._nvapi_get_clocks = None
        self._nvapi_get_volt = None

        self.gpu_name: str = ""
        self.vram_gb: float = 0.0
        self.bus_width_bits: int = 0
        self.base_clock_mhz: int = 0
        self.boost_clock_mhz: int = 0
        self.max_clock_mhz: int = 2600
        self.max_tgp_w: int = 115

        self._init_nvml()
        self._init_nvapi()

    def _init_nvml(self) -> None:
        for path in (
            r"C:\Windows\System32\nvml.dll",
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll",
        ):
            if os.path.exists(path):
                try:
                    lib = ctypes.CDLL(path)
                    if lib.nvmlInit_v2() == 0:
                        cnt = ctypes.c_uint32(0)
                        if lib.nvmlDeviceGetCount_v2(ctypes.byref(cnt)) == 0 and cnt.value > 0:
                            dev = ctypes.c_void_p()
                            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) == 0:
                                self._nvml = lib
                                self._nvml_dev = dev
                                self._read_static_nvml()
                                return
                except Exception:
                    pass

    def _read_static_nvml(self) -> None:
        if not self._nvml:
            return
        try:
            name_buf = ctypes.create_string_buffer(128)
            if self._nvml.nvmlDeviceGetName(self._nvml_dev, name_buf, 128) == 0:
                self.gpu_name = name_buf.value.decode("utf-8", errors="ignore").strip()

            mi = _NvmlMemory()
            if self._nvml.nvmlDeviceGetMemoryInfo(self._nvml_dev, ctypes.byref(mi)) == 0:
                self.vram_gb = round(mi.total / (1024 ** 3), 1)

            busw = ctypes.c_uint32(0)
            if self._nvml.nvmlDeviceGetMemoryBusWidth(self._nvml_dev, ctypes.byref(busw)) == 0:
                self.bus_width_bits = int(busw.value)

            max_clk = ctypes.c_uint32(0)
            if self._nvml.nvmlDeviceGetMaxClockInfo(self._nvml_dev, 0, ctypes.byref(max_clk)) == 0 and max_clk.value > 0:
                self.max_clock_mhz = int(max_clk.value)

            pmin, pmax = ctypes.c_uint32(0), ctypes.c_uint32(0)
            if self._nvml.nvmlDeviceGetPowerManagementLimitConstraints(self._nvml_dev, ctypes.byref(pmin), ctypes.byref(pmax)) == 0:
                if pmax.value > 0:
                    self.max_tgp_w = int(round(pmax.value / 1000.0))
        except Exception:
            pass

    def _init_nvapi(self) -> None:
        path = r"C:\Windows\System32\nvapi64.dll"
        if not os.path.exists(path):
            return
        try:
            lib = ctypes.CDLL(path)
            qi = lib.nvapi_QueryInterface
            qi.argtypes = [ctypes.c_uint32]
            qi.restype = ctypes.c_void_p

            p_init = qi(0x0150E828)
            p_enum = qi(0xE5AC921F)
            if not p_init or not p_enum:
                return
            if ctypes.CFUNCTYPE(ctypes.c_int)(p_init)() != 0:
                return

            handles = (ctypes.c_void_p * 64)()
            cnt = ctypes.c_uint32(0)
            enum_fn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32))(p_enum)
            if enum_fn(handles, ctypes.byref(cnt)) != 0 or cnt.value == 0:
                return

            self._nvapi = lib
            self._nvapi_gpu = handles[0]

            p_clk = qi(0xDCB616C3)
            if p_clk:
                self._nvapi_get_clocks = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(p_clk)
                for clk_type, attr in ((1, "base_clock_mhz"), (2, "boost_clock_mhz")):
                    buf = ctypes.create_string_buffer(264)
                    struct.pack_into("<II", buf, 0, (2 << 16) | 264, clk_type)
                    if self._nvapi_get_clocks(self._nvapi_gpu, buf) == 0:
                        pres, khz = struct.unpack_from("<II", buf, 8)
                        if pres and khz > 0:
                            setattr(self, attr, int(round(khz / 1000.0)))

            p_volt = qi(0x465F9BCF)
            if p_volt:
                self._nvapi_get_volt = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(p_volt)
        except Exception:
            pass

    def _read_nvapi_voltage_mv(self) -> int | None:
        if not self._nvapi_get_volt or not self._nvapi_gpu:
            return None
        try:
            buf = ctypes.create_string_buffer(76)
            struct.pack_into("<I", buf, 0, (1 << 16) | 76)
            if self._nvapi_get_volt(self._nvapi_gpu, buf) == 0:
                uv = struct.unpack_from("<I", buf, 40)[0]
                if 100_000 <= uv <= 2_000_000:
                    return int(round(uv / 1000.0))
        except Exception:
            pass
        return None

    def get_display_spec(self) -> str:
        if not self.gpu_name:
            return "NVIDIA GeForce GPU"
        parts = [self.gpu_name]
        extra = []
        if self.vram_gb > 0:
            vram_label = f"{int(round(self.vram_gb))}GB" if abs(self.vram_gb - round(self.vram_gb)) < 0.2 else f"{self.vram_gb:.1f}GB"
            extra.append(vram_label)
        if self.bus_width_bits > 0:
            extra.append(f"{self.bus_width_bits} bits")
        if extra:
            parts.append("@ " + " ".join(extra))
        return " ".join(parts)

    def _sleeping_dict(self, available: bool) -> dict[str, Any]:
        return {
            "available": available,
            "sleeping": True,
            "clock_mhz": 0,
            "base_clock_mhz": self.base_clock_mhz or 1440,
            "max_clock_mhz": self.max_clock_mhz or 2800,
            "usage_percent": 0,
            "mem_clock_mhz": 0,
            "temp_c": None,
            "voltage_mv": None,
            "power_w": 0.0,
            "max_tgp_w": self.max_tgp_w,
            "vram_used_gb": 0.0,
            "vram_total_gb": self.vram_gb,
        }

    def read(self) -> dict[str, Any]:
        if not self._nvml:
            return self._sleeping_dict(False)
        try:
            clk_gfx = ctypes.c_uint32(0)
            clk_mem = ctypes.c_uint32(0)
            temp = ctypes.c_uint32(0)
            pwr = ctypes.c_uint32(0)
            enforced = ctypes.c_uint32(0)
            util = _NvmlUtil()
            mi = _NvmlMemory()

            if self._nvml.nvmlDeviceGetClockInfo(self._nvml_dev, 0, ctypes.byref(clk_gfx)) != 0:
                return self._sleeping_dict(True)

            self._nvml.nvmlDeviceGetClockInfo(self._nvml_dev, 2, ctypes.byref(clk_mem))
            self._nvml.nvmlDeviceGetUtilizationRates(self._nvml_dev, ctypes.byref(util))
            self._nvml.nvmlDeviceGetTemperature(self._nvml_dev, 0, ctypes.byref(temp))
            r_pwr = self._nvml.nvmlDeviceGetPowerUsage(self._nvml_dev, ctypes.byref(pwr))
            r_enf = self._nvml.nvmlDeviceGetEnforcedPowerLimit(self._nvml_dev, ctypes.byref(enforced))
            self._nvml.nvmlDeviceGetMemoryInfo(self._nvml_dev, ctypes.byref(mi))

            cur_tgp = int(round(enforced.value / 1000.0)) if (r_enf == 0 and enforced.value > 0) else self.max_tgp_w
            return {
                "available": True,
                "sleeping": False,
                "clock_mhz": int(clk_gfx.value),
                "base_clock_mhz": self.base_clock_mhz or 1440,
                "boost_clock_mhz": self.boost_clock_mhz or 1687,
                "max_clock_mhz": max(self.max_clock_mhz, int(clk_gfx.value), 2500),
                "usage_percent": int(util.gpu),
                "mem_clock_mhz": int(clk_mem.value),
                "temp_c": int(temp.value),
                "voltage_mv": self._read_nvapi_voltage_mv(),
                "power_w": round(pwr.value / 1000.0, 1) if r_pwr == 0 else 0.0,
                "max_tgp_w": cur_tgp,
                "vram_used_gb": round(mi.used / (1024 ** 3), 2),
                "vram_total_gb": round(mi.total / (1024 ** 3), 1),
            }
        except Exception:
            return self._sleeping_dict(False)

    def read_light(self) -> dict[str, Any]:
        """Lightweight read: only temperature, power, and sleep state."""
        if not self._nvml:
            return {"sleeping": True, "temp_c": None, "power_w": 0.0}
        try:
            clk_gfx = ctypes.c_uint32(0)
            if self._nvml.nvmlDeviceGetClockInfo(self._nvml_dev, 0, ctypes.byref(clk_gfx)) != 0:
                return {"sleeping": True, "temp_c": None, "power_w": 0.0}
            temp = ctypes.c_uint32(0)
            pwr = ctypes.c_uint32(0)
            self._nvml.nvmlDeviceGetTemperature(self._nvml_dev, 0, ctypes.byref(temp))
            r_pwr = self._nvml.nvmlDeviceGetPowerUsage(self._nvml_dev, ctypes.byref(pwr))
            return {
                "sleeping": False,
                "temp_c": int(temp.value),
                "power_w": round(pwr.value / 1000.0, 1) if r_pwr == 0 else 0.0,
            }
        except Exception:
            return {"sleeping": True, "temp_c": None, "power_w": 0.0}

    def close(self) -> None:
        if self._nvml:
            try:
                self._nvml.nvmlShutdown()
            except Exception:
                pass
            self._nvml = None


def estimate_fan_noise_dba(cpu_rpm: int, gpu_rpm: int) -> float:
    if cpu_rpm <= 0 and gpu_rpm <= 0:
        return 0.0
    eff_rpm = math.sqrt((cpu_rpm ** 2 + gpu_rpm ** 2) / 2.0)
    if eff_rpm < 500:
        return 18.0
    dba = 18.0 + 9.8 * ((eff_rpm / 2750.0) ** 1.48)
    return round(min(58.0, max(18.0, dba)), 1)


class HardwareMonitor:
    """Aggregates real-time hardware telemetry with zero psutil dependency."""

    def __init__(self, acpi: AsusACPI) -> None:
        self.acpi = acpi
        self._lock = threading.Lock()

        bios_path = r"HARDWARE\DESCRIPTION\System\BIOS"
        cpu_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"

        raw_model = _read_registry_str(winreg.HKEY_LOCAL_MACHINE, bios_path, "SystemProductName", "TX Gaming")
        self.model_full = raw_model
        if "_" in raw_model:
            left, right = raw_model.split("_", 1)
            self.model_code = right.strip()
            self.brand_title = left.replace(self.model_code, "").strip() or "TX Gaming"
        else:
            self.brand_title = "TX Gaming" if "TX" in raw_model.upper() else raw_model
            self.model_code = raw_model

        self.cpu_name = _read_registry_str(winreg.HKEY_LOCAL_MACHINE, cpu_path, "ProcessorNameString", "AMD Ryzen Processor")
        self.cpu_base_mhz = _read_registry_int(winreg.HKEY_LOCAL_MACHINE, cpu_path, "~MHz", 3800)
        self.cpu_cores, self.cpu_threads = _get_cpu_core_thread_counts()

        smbios = _parse_smbios_info()
        self.ram_speed_mts = smbios["ram_speed_mts"] or 5600
        self.cpu_nominal_mv = smbios["cpu_nominal_mv"] or 1200
        self.cpu_max_mhz = max(smbios["cpu_max_mhz"], self.cpu_base_mhz, 5100)

        self.pdh_cpu = PdhCpuFreqReader(self.cpu_base_mhz)
        self._sys_cpu = _SystemCpuUsageReader()
        self.nvidia = NvidiaMonitor()
        self.hwinfo = HwInfoVoltageReader()

        self._last_disk_ts = 0.0
        self._disk_cache: dict[str, Any] = _get_fixed_disks()

    def get_static_info(self) -> dict[str, Any]:
        return {
            "brand_title": self.brand_title,
            "model_code": self.model_code,
            "model_full": self.model_full,
            "cpu_name": self.cpu_name,
            "cpu_base_mhz": self.cpu_base_mhz,
            "cpu_max_mhz": self.cpu_max_mhz,
            "cpu_cores": self.cpu_cores,
            "cpu_threads": self.cpu_threads,
            "gpu_spec": self.nvidia.get_display_spec(),
            "gpu_name": self.nvidia.gpu_name,
            "ram_speed_mts": self.ram_speed_mts,
            "armoury_running": check_armoury_crate_running(),
        }

    def read_light_snapshot(self) -> dict[str, Any]:
        with self._lock:
            cpu_temp = self.acpi.get_cpu_temp()
            cpu_rpm = self.acpi.get_fan_rpm("cpu")
            gpu_rpm = self.acpi.get_fan_rpm("gpu")
            gpu = self.nvidia.read_light()
            return {
                "timestamp": time.time(),
                "light": True,
                "acpi_connected": self.acpi.is_connected(),
                "cpu": {"temp_c": cpu_temp},
                "gpu": gpu,
                "fan": {
                    "cpu_rpm": cpu_rpm,
                    "gpu_rpm": gpu_rpm,
                    "max_rpm": 6200,
                    "noise_dba": estimate_fan_noise_dba(cpu_rpm, gpu_rpm),
                },
                "battery": _get_battery_status(),
            }

    def read_snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            cpu_mhz, cpu_peak_mhz, pdh_usage = self.pdh_cpu.read()
            fallback_usage = self._sys_cpu.read()
            cpu_usage = pdh_usage if pdh_usage is not None else fallback_usage
            cpu_temp = self.acpi.get_cpu_temp()

            live_cpu_mv = self.hwinfo.read_cpu_voltage_mv()
            if live_cpu_mv is not None:
                cpu_volt_mv = live_cpu_mv
                cpu_volt_live = True
            else:
                cpu_volt_mv = self.cpu_nominal_mv
                cpu_volt_live = False

            gpu = self.nvidia.read()
            cpu_rpm = self.acpi.get_fan_rpm("cpu")
            gpu_rpm = self.acpi.get_fan_rpm("gpu")
            fan_dba = estimate_fan_noise_dba(cpu_rpm, gpu_rpm)

            vm = _get_virtual_memory_info()
            if now - self._last_disk_ts >= 5.0:
                self._disk_cache = _get_fixed_disks()
                self._last_disk_ts = now

            return {
                "timestamp": now,
                "light": False,
                "acpi_connected": self.acpi.is_connected(),
                "cpu": {
                    "clock_mhz": cpu_mhz,
                    "peak_mhz": cpu_peak_mhz,
                    "max_mhz": self.cpu_max_mhz,
                    "usage_percent": cpu_usage,
                    "ram_speed_mts": self.ram_speed_mts,
                    "temp_c": cpu_temp,
                    "voltage_mv": cpu_volt_mv,
                    "voltage_live": cpu_volt_live,
                },
                "gpu": gpu,
                "fan": {
                    "cpu_rpm": cpu_rpm,
                    "gpu_rpm": gpu_rpm,
                    "max_rpm": 6200,
                    "noise_dba": fan_dba,
                },
                "memory": {
                    "storage_used_gb": self._disk_cache["used_gb"],
                    "storage_total_gb": self._disk_cache["total_gb"],
                    "storage_percent": self._disk_cache["percent"],
                    "drives": self._disk_cache["drives"],
                    **vm,
                },
                "battery": _get_battery_status(),
            }

    def close(self) -> None:
        self.pdh_cpu.close()
        self.nvidia.close()


# ---------------------------------------------------------------------------
# Unified Hardware Manager (with persistent CPU Boost lock & audit log)
# ---------------------------------------------------------------------------


class TxHardwareManager:
    """Thread-safe coordinator for ATKACPI, Windows power schemes, CPU boost lock & telemetry."""

    def __init__(self, acpi: AsusACPI | None = None, power: PowerController | None = None, monitor: HardwareMonitor | None = None) -> None:
        self._lock = threading.RLock()
        self._logs: collections.deque[str] = collections.deque(maxlen=120)
        self._acpi = acpi
        self._power = power
        self._monitor = monitor
        self._closed = False
        self._static_info_cache: dict[str, Any] | None = None

    def _ensure_init(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._acpi is None:
                self._acpi = AsusACPI()
            if self._power is None:
                self._power = PowerController()
            if self._monitor is None:
                self._monitor = HardwareMonitor(self._acpi)
                self._acpi._model_name = self._monitor.model_full.upper()
                self._acpi.probe_capabilities()
            self._log(
                f"TX 硬件引擎就绪 · 机型 {self._monitor.model_full} · "
                f"ATKACPI={'已连接' if self._acpi.is_connected() else '未连接'}"
            )

    @property
    def acpi(self) -> AsusACPI:
        self._ensure_init()
        assert self._acpi is not None
        return self._acpi

    @property
    def power(self) -> PowerController:
        self._ensure_init()
        assert self._power is not None
        return self._power

    @property
    def monitor(self) -> HardwareMonitor:
        self._ensure_init()
        assert self._monitor is not None
        return self._monitor

    def _log(self, text: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._logs.append(f"[{ts}] {text}")

    def get_logs(self) -> list[str]:
        return list(self._logs)

    def get_static_info(self) -> dict[str, Any]:
        if self._static_info_cache is None:
            self._static_info_cache = self.monitor.get_static_info()
        else:
            self._static_info_cache["armoury_running"] = check_armoury_crate_running()
        return dict(self._static_info_cache)

    def get_capabilities_dict(self) -> dict[str, Any]:
        cap = self.acpi.capabilities
        return {
            "connected": cap.connected,
            "performance_mode": cap.performance_mode,
            "cpu_fan": cap.cpu_fan,
            "gpu_fan": cap.gpu_fan,
            "cpu_temp": cap.cpu_temp,
            "fan_curve": cap.fan_curve,
            "gpu_base_tgp": cap.gpu_base_tgp,
            "gpu_max_extra_tgp": cap.gpu_max_extra_tgp,
            "gpu_power_control": cap.gpu_power_control,
            "gpu_boost_control": cap.gpu_boost_control,
            "gpu_boost_max": cap.gpu_boost_max,
            "gpu_temp_control": cap.gpu_temp_control,
            "cpu_ppt_control": cap.cpu_ppt_control,
            "battery_limit": cap.battery_limit,
            "gpu_eco": cap.gpu_eco,
            "gpu_mux": cap.gpu_mux,
        }

    def get_default_fan_curve(self, fan: str, mode: str = "performance") -> dict[str, list[int]]:
        return self.acpi.get_default_fan_curve(fan, mode)

    def read_full_snapshot(self) -> dict[str, Any]:
        snap = self.monitor.read_snapshot()
        snap["active_scheme"] = self.power.get_active_scheme_name()
        snap["boost"] = self.power.get_cpu_boost_settings()
        return snap

    def read_light_snapshot(self) -> dict[str, Any]:
        snap = self.monitor.read_light_snapshot()
        snap["active_scheme"] = self.power.get_active_scheme_name()
        snap["boost"] = self.power.get_cpu_boost_settings()
        return snap

    @staticmethod
    def desired_boost_for_mode(cfg: dict[str, Any], mode_key: str) -> tuple[int, int]:
        norm = normalize_tx_cfg(cfg)
        max_state = int(norm["cpu_max_state"])
        if norm["cpu_boost_lock_all_modes"]:
            return int(norm["cpu_boost_mode"]), max_state
        mode_map = norm["mode_boost_map"]
        return int(mode_map.get(mode_key, norm["cpu_boost_mode"])), max_state

    def switch_mode(self, mode_key: str, cfg: dict[str, Any]) -> dict[str, Any]:
        mode_key = mode_key if mode_key in TX_MODE_NAMES else "performance"
        updated = normalize_tx_cfg(cfg)
        if mode_key == "manual":
            return self.apply_manual_profile(updated["manual"], updated, apply_now=True)

        acpi_res = self.acpi.set_performance_mode(mode_key)
        pwr_res = self.power.apply_windows_mode(mode_key)

        target_boost, target_max = self.desired_boost_for_mode(updated, mode_key)
        lock_all = bool(updated["cpu_boost_lock_all_modes"])
        boost_ok = self.power.set_cpu_boost_settings(
            target_boost, target_max, apply_all_schemes=lock_all
        )

        updated["current_mode"] = mode_key
        updated["cpu_boost_mode"] = target_boost
        updated["cpu_max_state"] = target_max
        if lock_all:
            for mk in TX_MODE_KEYS:
                updated["mode_boost_map"][mk] = target_boost
            updated["manual"]["cpu_boost_mode"] = target_boost

        scheme_name = str(pwr_res.get("scheme_name", ""))
        b_label = CPU_BOOST_LABELS.get(target_boost, str(target_boost)).split("（")[0]
        msg = f"已切换至「{TX_MODE_NAMES[mode_key]}」· 睿频 {b_label}"
        self._log(
            f"切换模式 -> {mode_key} | ATKACPI={'OK' if acpi_res.get('ok') else acpi_res.get('raw_result')} "
            f"(fw={acpi_res.get('firmware_code')}) | 电源={scheme_name} | "
            f"睿频={target_boost}({'锁定全方案' if lock_all else '分模式'}, ok={boost_ok})"
        )
        return {
            "ok": bool(acpi_res.get("ok") or pwr_res.get("scheme_ok")),
            "message": msg,
            "cfg": updated,
            "active_scheme": scheme_name,
            "boost_ok": boost_ok,
            "boost_mode": target_boost,
        }

    def apply_manual_profile(self, manual_cfg: dict[str, Any], cfg: dict[str, Any], apply_now: bool = True) -> dict[str, Any]:
        updated = normalize_tx_cfg(cfg)
        merged_manual = copy.deepcopy(updated["manual"])
        merged_manual.update(copy.deepcopy(manual_cfg))
        updated["manual"] = merged_manual

        boost_mode = _clamp_int(merged_manual.get("cpu_boost_mode", updated["cpu_boost_mode"]), 0, 6, updated["cpu_boost_mode"])
        max_state = _clamp_int(merged_manual.get("cpu_max_state", updated["cpu_max_state"]), 50, 100, updated["cpu_max_state"])
        lock_all = bool(updated["cpu_boost_lock_all_modes"])

        updated["manual"]["cpu_boost_mode"] = boost_mode
        updated["manual"]["cpu_max_state"] = max_state
        updated["mode_boost_map"]["manual"] = boost_mode
        if lock_all or updated["current_mode"] == "manual":
            updated["cpu_boost_mode"] = boost_mode
            updated["cpu_max_state"] = max_state
        if lock_all:
            for mk in TX_MODE_KEYS:
                updated["mode_boost_map"][mk] = boost_mode

        if not apply_now:
            if lock_all:
                self.power.set_cpu_boost_settings(boost_mode, max_state, apply_all_schemes=True)
            self._log(f"已保存手动模式配置 (睿频={boost_mode}, 最大状态={max_state}%)")
            return {"ok": True, "message": "手动模式配置已保存", "cfg": updated}

        pwr_res = self.power.apply_windows_mode("manual")
        report = self.acpi.apply_manual_profile(updated["manual"])
        boost_ok = self.power.set_cpu_boost_settings(boost_mode, max_state, apply_all_schemes=lock_all)
        report["cpu_boost_ok"] = boost_ok
        updated["current_mode"] = "manual"

        parts = []
        if report.get("cpu_fan_ok") and report.get("gpu_fan_ok"):
            parts.append("双风扇曲线")
        if report.get("gpu_power_ok") or report.get("gpu_boost_ok"):
            total_tgp = (
                self.acpi.capabilities.gpu_base_tgp
                + int(updated["manual"].get("gpu_extra_tgp", 0))
                + int(updated["manual"].get("gpu_dynamic_boost", 0))
            )
            parts.append(f"GPU {total_tgp}W")
        if boost_ok:
            b_label = CPU_BOOST_LABELS.get(boost_mode, str(boost_mode)).split("（")[0]
            parts.append(f"睿频 {b_label}")

        msg = f"手动模式已生效：{' · '.join(parts)}" if parts else "手动模式已启用"
        self._log(f"{msg} | detail={report}")
        return {
            "ok": True,
            "message": msg,
            "cfg": updated,
            "active_scheme": str(pwr_res.get("scheme_name", "")),
            "boost_ok": boost_ok,
            "boost_mode": boost_mode,
        }

    def set_cpu_boost(self, boost_mode: int, max_state: int | None, cfg: dict[str, Any]) -> dict[str, Any]:
        updated = normalize_tx_cfg(cfg)
        b_mode = _clamp_int(boost_mode, 0, 6, updated["cpu_boost_mode"])
        m_state = _clamp_int(max_state if max_state is not None else updated["cpu_max_state"], 50, 100, updated["cpu_max_state"])
        lock_all = bool(updated["cpu_boost_lock_all_modes"])

        ok = self.power.set_cpu_boost_settings(b_mode, m_state, apply_all_schemes=lock_all)
        updated["cpu_boost_mode"] = b_mode
        updated["cpu_max_state"] = m_state
        cur_mode = updated["current_mode"]
        if lock_all:
            for mk in TX_MODE_KEYS:
                updated["mode_boost_map"][mk] = b_mode
            updated["manual"]["cpu_boost_mode"] = b_mode
        else:
            updated["mode_boost_map"][cur_mode] = b_mode
            if cur_mode == "manual":
                updated["manual"]["cpu_boost_mode"] = b_mode
        updated["manual"]["cpu_max_state"] = m_state

        b_label = CPU_BOOST_LABELS.get(b_mode, str(b_mode))
        scope = "全部电源方案" if lock_all else f"「{TX_MODE_NAMES.get(cur_mode, cur_mode)}」模式"
        self._log(f"CPU 睿频 -> {b_mode} ({b_label}, {m_state}%, {scope}) : {'OK' if ok else 'FAIL'}")
        msg = f"CPU 睿频已设为：{b_label}（已写入{scope}）" if ok else "设置 CPU 睿频失败"
        return {"ok": ok, "message": msg, "cfg": updated, "boost_mode": b_mode, "max_state": m_state}

    def set_boost_lock_all_modes(self, locked: bool, cfg: dict[str, Any]) -> dict[str, Any]:
        updated = normalize_tx_cfg(cfg)
        locked = bool(locked)
        updated["cpu_boost_lock_all_modes"] = locked
        b_mode = int(updated["cpu_boost_mode"])
        m_state = int(updated["cpu_max_state"])
        ok = True
        if locked:
            for mk in TX_MODE_KEYS:
                updated["mode_boost_map"][mk] = b_mode
            updated["manual"]["cpu_boost_mode"] = b_mode
            ok = self.power.set_cpu_boost_settings(b_mode, m_state, apply_all_schemes=True)
            msg = f"已开启跨模式锁定：全部方案统一为「{CPU_BOOST_LABELS.get(b_mode, b_mode).split('（')[0]}」"
        else:
            msg = "已关闭跨模式锁定：每个性能模式将独立记忆各自的睿频策略"
        self._log(f"跨模式睿频锁定 -> {locked} (ok={ok})")
        return {"ok": ok, "message": msg, "cfg": updated}

    def set_battery_limit(self, limit: int, cfg: dict[str, Any]) -> dict[str, Any]:
        updated = normalize_tx_cfg(cfg)
        lim = _clamp_int(limit, 40, 100, 100)
        ok = self.acpi.set_battery_limit(lim)
        if ok:
            updated["battery_limit"] = lim
        self._log(f"电池充电上限 -> {lim}% : {'OK' if ok else 'FAIL'}")
        return {
            "ok": ok,
            "message": f"电池充电上限已设为 {lim}%" if ok else "设置电池上限失败",
            "cfg": updated,
        }

    def verify_and_enforce_boost(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Counter ASUSOptimization / OS drift: check active boost and re-apply if it diverged."""
        norm = normalize_tx_cfg(cfg)
        target_boost, target_max = self.desired_boost_for_mode(norm, norm["current_mode"])
        live = self.power.get_cpu_boost_settings()
        drifted = (
            live.get("cpu_boost_mode") != target_boost
            or live.get("ac_boost") != target_boost
            or live.get("dc_boost") != target_boost
            or live.get("cpu_max_state") != target_max
        )
        if not drifted:
            return {"ok": True, "drifted": False, "boost_mode": target_boost}
        ok = self.power.set_cpu_boost_settings(
            target_boost, target_max, apply_all_schemes=bool(norm["cpu_boost_lock_all_modes"])
        )
        self._log(
            f"检测到 CPU 睿频被系统改写 ({live.get('cpu_boost_mode')} -> {target_boost})，已自动纠偏: {'OK' if ok else 'FAIL'}"
        )
        return {"ok": ok, "drifted": True, "boost_mode": target_boost}

    def apply_startup_restore(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Restore saved battery limit and enforce CPU boost across schemes on boot/wake/AC-DC."""
        norm = normalize_tx_cfg(cfg)
        bat_lim = int(norm["battery_limit"])
        bat_ok = None
        if self.acpi.capabilities.battery_limit and bat_lim < 100:
            bat_ok = self.acpi.set_battery_limit(bat_lim)

        target_boost, target_max = self.desired_boost_for_mode(norm, norm["current_mode"])
        boost_ok = self.power.set_cpu_boost_settings(
            target_boost, target_max, apply_all_schemes=bool(norm["cpu_boost_lock_all_modes"])
        )
        self._log(
            f"自动恢复配置 · 睿频={target_boost} (max={target_max}%, lock={norm['cpu_boost_lock_all_modes']}, ok={boost_ok})"
            + (f" · 电池上限={bat_lim}% (ok={bat_ok})" if bat_ok is not None else "")
        )
        return {"ok": bool(boost_ok), "boost_ok": boost_ok, "battery_ok": bat_ok, "boost_mode": target_boost}

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._monitor is not None:
                try:
                    self._monitor.close()
                except Exception:
                    pass
                self._monitor = None
            if self._acpi is not None:
                try:
                    self._acpi.close()
                except Exception:
                    pass
                self._acpi = None


_SHARED_TX_LOCK = threading.Lock()
_SHARED_TX_MANAGER: TxHardwareManager | None = None


def get_shared_tx_manager() -> TxHardwareManager:
    global _SHARED_TX_MANAGER
    with _SHARED_TX_LOCK:
        if _SHARED_TX_MANAGER is None:
            _SHARED_TX_MANAGER = TxHardwareManager()
        return _SHARED_TX_MANAGER


def shutdown_shared_tx_manager() -> None:
    global _SHARED_TX_MANAGER
    with _SHARED_TX_LOCK:
        if _SHARED_TX_MANAGER is not None:
            try:
                _SHARED_TX_MANAGER.close()
            except Exception:
                pass
            _SHARED_TX_MANAGER = None
