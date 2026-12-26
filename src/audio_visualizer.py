# -*- coding: utf-8 -*-
"""Aurora Ambient Audio Spectrum Visualizer & Fuji-Style Desktop Date/Time Overlay.

A unified, draggable desktop HUD inspired by the Mount Fuji secondary-monitor overlay:
  - Top: Live system-audio spectrum bars (WASAPI Loopback, pure ctypes, zero third-party deps)
  - Middle: Wide-tracked weekday banner (`『 MONDAY 』` / `『 星期一 』` / `『 月曜日 』`)
  - Bottom: Crisp uppercase date (`21 DEC 2026`) and live time (`11:15`)

Power & memory discipline:
  - WASAPI loopback runs on a single low-priority STA worker thread and automatically reconnects
    when the default Windows audio output device changes.
  - Pure-Python radix-2 FFT (N=512, precomputed Hann window & twiddle factors) runs only when
    non-silent audio frames arrive; silent/idle periods skip FFT completely and pause UI repaints.
  - Pinned above the desktop wallpaper and below normal windows, surviving Win+D cleanly.
"""
from __future__ import annotations

import array
import ctypes
from ctypes import POINTER, byref, c_float, c_int, c_long, c_ubyte, c_uint, c_uint32, c_uint64, c_ulong, c_ushort, c_void_p
from datetime import datetime
import math
import threading
import time
import uuid

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QMenu, QWidget

from widgets import MENU_QSS
from win32_utils import (
    GWL_EXSTYLE,
    MA_NOACTIVATE,
    SC_MINIMIZE,
    WM_MOUSEACTIVATE,
    WM_SYSCOMMAND,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    get_physical_monitors,
    is_monitor_occluded,
    pin_window_to_desktop_bottom,
    send_to_bottom,
    user32,
)

WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000

WEEKDAY_EN = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
WEEKDAY_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
WEEKDAY_JP = ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"]
MONTH_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]

VISUALIZER_COLOR_MODES = {
    "white": "❄️ 原版纯白星光",
    "aurora": "🌈 跟随极光主题渐变",
    "lavender": "🌌 富士山紫罗兰柔光",
}

DAY_LANG_MODES = {
    "en": "EN (『 MONDAY 』)",
    "cn": "中文 (『 星期一 』)",
    "jp": "日本語 (『 月曜日 』)",
}

DEFAULT_AMBIENT_CFG: dict = {
    "enabled": True,
    "show_visualizer": True,
    "show_clock": True,
    "monitor_key": "",  # "" -> auto-select secondary monitor if present, else primary
    "day_lang": "en",  # "en" | "cn" | "jp"
    "color_mode": "white",  # "white" | "aurora" | "lavender"
    "use_24h": True,
    "show_seconds": False,
    "bar_count": 32,
    "sensitivity": 1.25,
    "scale": 1.0,
    "locked": False,
    "click_through": False,
    "x": None,
    "y": None,
}


def normalize_ambient_cfg(raw: dict | None) -> dict:
    src = raw if isinstance(raw, dict) else {}
    lang = str(src.get("day_lang", "en")).lower()
    if lang not in DAY_LANG_MODES:
        lang = "en"
    cmode = str(src.get("color_mode", "white")).lower()
    if cmode not in VISUALIZER_COLOR_MODES:
        cmode = "white"
    try:
        bar_count = max(16, min(48, int(src.get("bar_count", 32))))
    except (TypeError, ValueError):
        bar_count = 32
    try:
        sens = max(0.4, min(3.0, float(src.get("sensitivity", 1.25))))
    except (TypeError, ValueError):
        sens = 1.25
    try:
        scale = max(0.6, min(1.8, float(src.get("scale", 1.0))))
    except (TypeError, ValueError):
        scale = 1.0
    x = src.get("x")
    y = src.get("y")
    try:
        x = int(x) if x is not None else None
        y = int(y) if y is not None else None
    except (TypeError, ValueError):
        x, y = None, None

    return {
        "enabled": bool(src.get("enabled", True)),
        "show_visualizer": bool(src.get("show_visualizer", True)),
        "show_clock": bool(src.get("show_clock", True)),
        "monitor_key": str(src.get("monitor_key", "") or "").strip(),
        "day_lang": lang,
        "color_mode": cmode,
        "use_24h": bool(src.get("use_24h", True)),
        "show_seconds": bool(src.get("show_seconds", False)),
        "bar_count": bar_count,
        "sensitivity": round(sens, 2),
        "scale": round(scale, 2),
        "locked": bool(src.get("locked", False)),
        "click_through": bool(src.get("click_through", False)),
        "x": x,
        "y": y,
    }


# =============================================================================
# Pure-Python Lightweight Radix-2 FFT & Logarithmic Spectrum Binning
# =============================================================================

_FFT_N = 512
_HANN_WINDOW = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (_FFT_N - 1))) for i in range(_FFT_N)]


def _bit_reverse_table(n: int) -> list[int]:
    bits = int(math.log2(n))
    tbl = [0] * n
    for i in range(n):
        r = 0
        x = i
        for _ in range(bits):
            r = (r << 1) | (x & 1)
            x >>= 1
        tbl[i] = r
    return tbl


_BIT_REV = _bit_reverse_table(_FFT_N)


def _build_twiddles(n: int) -> list[list[tuple[float, float]]]:
    stages = []
    size = 2
    while size <= n:
        half = size // 2
        step = -2.0 * math.pi / size
        stages.append([(math.cos(step * k), math.sin(step * k)) for k in range(half)])
        size <<= 1
    return stages


_TWIDDLES = _build_twiddles(_FFT_N)


def compute_spectrum_bars(
    samples: list[float],
    sample_rate: int = 48000,
    bar_count: int = 32,
    sensitivity: float = 1.25,
) -> list[float]:
    """Compute normalized [0.0..1.0] logarithmic frequency-band energies from mono PCM floats."""
    n = _FFT_N
    if len(samples) < n:
        padded = [0.0] * (n - len(samples)) + list(samples)
    else:
        padded = samples[-n:]

    # Fast silence gate before running FFT
    peak = 0.0
    for v in padded:
        av = v if v >= 0.0 else -v
        if av > peak:
            peak = av
    if peak < 1e-4:
        return [0.0] * bar_count

    re = [0.0] * n
    im = [0.0] * n
    win = _HANN_WINDOW
    rev = _BIT_REV
    for i in range(n):
        re[rev[i]] = padded[i] * win[i]

    size = 2
    stage_idx = 0
    while size <= n:
        half = size // 2
        tw = _TWIDDLES[stage_idx]
        for start in range(0, n, size):
            for k in range(half):
                wr, wi = tw[k]
                i1 = start + k
                i2 = i1 + half
                tr = wr * re[i2] - wi * im[i2]
                ti = wr * im[i2] + wi * re[i2]
                re[i2] = re[i1] - tr
                im[i2] = im[i1] - ti
                re[i1] += tr
                im[i1] += ti
        size <<= 1
        stage_idx += 1

    half_n = n // 2
    inv_n = 2.0 / n
    mags = [math.hypot(re[i], im[i]) * inv_n for i in range(half_n)]

    sr = max(8000, int(sample_rate))
    bin_hz = sr / float(n)
    f_min = 45.0
    f_max = min(14500.0, sr * 0.45)
    ratio = f_max / f_min

    bars = [0.0] * bar_count
    sens = max(0.2, float(sensitivity))
    for b in range(bar_count):
        f0 = f_min * (ratio ** (b / bar_count))
        f1 = f_min * (ratio ** ((b + 1) / bar_count))
        i0 = max(1, min(half_n - 1, int(f0 / bin_hz)))
        i1 = max(i0 + 1, min(half_n, int(math.ceil(f1 / bin_hz))))
        # Use max + mean blend for punchy yet smooth music visualization
        seg = mags[i0:i1]
        val = (max(seg) * 0.65 + (sum(seg) / len(seg)) * 0.35) if seg else 0.0
        # Gentle high-frequency tilt compensation (music has less raw energy in highs)
        tilt = 1.0 + (b / max(1, bar_count - 1)) * 1.45
        # Perceptual log compression
        scaled = math.log1p(val * 18.0 * sens * tilt) / math.log1p(18.0 * 0.42)
        bars[b] = max(0.0, min(1.0, scaled))
    return bars


# =============================================================================
# Pure-ctypes Windows WASAPI Loopback Audio Capture
# =============================================================================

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


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", c_ushort),
        ("nChannels", c_ushort),
        ("nSamplesPerSec", c_uint32),
        ("nAvgBytesPerSec", c_uint32),
        ("nBlockAlign", c_ushort),
        ("wBitsPerSample", c_ushort),
        ("cbSize", c_ushort),
    ]


class _WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _fields_ = [
        ("Format", _WAVEFORMATEX),
        ("wValidBitsPerSample", c_ushort),
        ("dwChannelMask", c_uint32),
        ("SubFormat", _GUID),
    ]


_CLSID_MMDEVICE_ENUMERATOR = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDEVICE_ENUMERATOR = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAUDIO_CLIENT = _GUID.from_str("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
_IID_IAUDIO_CAPTURE_CLIENT = _GUID.from_str("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
_IID_IAUDIO_SESSION_MANAGER2 = _GUID.from_str("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_IAUDIO_SESSION_CONTROL2 = _GUID.from_str("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
_SUBTYPE_IEEE_FLOAT = _GUID.from_str("{00000003-0000-0010-8000-00AA00389B71}")
_SUBTYPE_PCM = _GUID.from_str("{00000001-0000-0010-8000-00AA00389B71}")

_CLSCTX_ALL = 23
_COINIT_MULTITHREADED = 0
_E_RENDER = 0
_E_CONSOLE = 0
_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_WAVE_FORMAT_PCM = 1
_WAVE_FORMAT_IEEE_FLOAT = 3
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE
_AUDCLNT_E_DEVICE_INVALIDATED = -2004287484  # 0x88890004 as signed int32

_ole32 = ctypes.windll.ole32
_ole32.CoInitializeEx.argtypes = [c_void_p, c_ulong]
_ole32.CoInitializeEx.restype = c_long
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None
_ole32.CoCreateInstance.argtypes = [POINTER(_GUID), c_void_p, c_ulong, POINTER(_GUID), POINTER(c_void_p)]
_ole32.CoCreateInstance.restype = c_long
_ole32.CoTaskMemFree.argtypes = [c_void_p]
_ole32.CoTaskMemFree.restype = None


def _vtable_fn(obj_ptr: c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj_ptr, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtbl[index])


def _com_release(ptr: c_void_p | None):
    if ptr and ptr.value:
        try:
            _vtable_fn(ptr, 2, c_ulong)(ptr)
        except Exception:
            pass


def _guids_equal(a: _GUID, b: _GUID) -> bool:
    return (
        a.Data1 == b.Data1
        and a.Data2 == b.Data2
        and a.Data3 == b.Data3
        and bytes(a.Data4) == bytes(b.Data4)
    )


def is_other_app_audio_active(exclude_pid: int | None = None) -> bool:
    """Return True if any non-Aurora Windows audio session is actively playing on the default device."""
    import os as _os

    skip_pid = int(_os.getpid() if exclude_pid is None else exclude_pid)
    hr_co = _ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED (matches Qt main thread)
    co_inited = hr_co in (0, 1)
    enum_ptr = c_void_p()
    dev_ptr = c_void_p()
    mgr_ptr = c_void_p()
    senum_ptr = c_void_p()
    try:
        hr = _ole32.CoCreateInstance(
            byref(_CLSID_MMDEVICE_ENUMERATOR),
            None,
            _CLSCTX_ALL,
            byref(_IID_IMMDEVICE_ENUMERATOR),
            byref(enum_ptr),
        )
        if hr < 0 or not enum_ptr.value:
            return False
        hr = _vtable_fn(enum_ptr, 4, c_long, c_int, c_int, POINTER(c_void_p))(
            enum_ptr, _E_RENDER, _E_CONSOLE, byref(dev_ptr)
        )
        if hr < 0 or not dev_ptr.value:
            return False
        hr = _vtable_fn(dev_ptr, 3, c_long, POINTER(_GUID), c_ulong, c_void_p, POINTER(c_void_p))(
            dev_ptr, byref(_IID_IAUDIO_SESSION_MANAGER2), _CLSCTX_ALL, None, byref(mgr_ptr)
        )
        if hr < 0 or not mgr_ptr.value:
            return False
        # IAudioSessionManager2::GetSessionEnumerator is vtable index 5
        hr = _vtable_fn(mgr_ptr, 5, c_long, POINTER(c_void_p))(mgr_ptr, byref(senum_ptr))
        if hr < 0 or not senum_ptr.value:
            return False
        count = c_int(0)
        if _vtable_fn(senum_ptr, 3, c_long, POINTER(c_int))(senum_ptr, byref(count)) < 0:
            return False
        get_sess = _vtable_fn(senum_ptr, 4, c_long, c_int, POINTER(c_void_p))
        for i in range(int(count.value)):
            ctrl = c_void_p()
            ctrl2 = c_void_p()
            try:
                if get_sess(senum_ptr, i, byref(ctrl)) < 0 or not ctrl.value:
                    continue
                state = c_int(0)
                # IAudioSessionControl::GetState is vtable index 3; AudioSessionStateActive == 1
                if _vtable_fn(ctrl, 3, c_long, POINTER(c_int))(ctrl, byref(state)) < 0 or state.value != 1:
                    continue
                if _vtable_fn(ctrl, 0, c_long, POINTER(_GUID), POINTER(c_void_p))(
                    ctrl, byref(_IID_IAUDIO_SESSION_CONTROL2), byref(ctrl2)
                ) < 0 or not ctrl2.value:
                    continue
                # IAudioSessionControl2::GetProcessId is vtable index 14
                pid = c_uint32(0)
                if _vtable_fn(ctrl2, 14, c_long, POINTER(c_uint32))(ctrl2, byref(pid)) == 0:
                    if int(pid.value) not in (0, skip_pid):
                        return True
            finally:
                _com_release(ctrl2)
                _com_release(ctrl)
        return False
    except Exception:
        return False
    finally:
        _com_release(senum_ptr)
        _com_release(mgr_ptr)
        _com_release(dev_ptr)
        _com_release(enum_ptr)
        if co_inited:
            _ole32.CoUninitialize()


class WasapiLoopbackSpectrumReader:
    """Background WASAPI loopback reader exposing latest spectrum bars & live-audio flag."""

    def __init__(self, bar_count: int = 32, sensitivity: float = 1.25):
        self._lock = threading.Lock()
        self._bar_count = max(16, min(48, int(bar_count)))
        self._sensitivity = float(sensitivity)
        self._latest_bars: list[float] = [0.0] * self._bar_count
        self._last_audio_ts: float = 0.0
        self._stop_evt = threading.Event()
        self._reset_evt = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run, name="AuroraWasapiLoopback", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.2)
        self._thread = None

    def request_device_reset(self):
        self._reset_evt.set()

    def set_paused(self, paused: bool):
        self._paused = bool(paused)
        if self._paused:
            with self._lock:
                self._latest_bars = [0.0] * self._bar_count

    def set_params(self, bar_count: int, sensitivity: float):
        bc = max(16, min(48, int(bar_count)))
        sens = max(0.4, min(3.0, float(sensitivity)))
        with self._lock:
            if bc != self._bar_count:
                self._bar_count = bc
                self._latest_bars = [0.0] * bc
            self._sensitivity = sens

    def get_spectrum(self) -> tuple[list[float], bool]:
        """Return (copy of latest target bars, is_audio_currently_active)."""
        now = time.monotonic()
        with self._lock:
            active = (now - self._last_audio_ts) < 0.75
            if not active:
                return [0.0] * self._bar_count, False
            return list(self._latest_bars), True

    def is_audio_active(self) -> bool:
        return (time.monotonic() - self._last_audio_ts) < 0.75

    def _run(self):
        hr_co = _ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        co_inited = hr_co in (0, 1)
        try:
            while not self._stop_evt.is_set():
                if self._paused:
                    self._stop_evt.wait(0.25)
                    continue
                self._reset_evt.clear()
                self._capture_session()
                if not self._stop_evt.is_set():
                    self._stop_evt.wait(0.6)
        finally:
            if co_inited:
                _ole32.CoUninitialize()

    def _capture_session(self):
        enum_ptr = c_void_p()
        dev_ptr = c_void_p()
        client_ptr = c_void_p()
        capture_ptr = c_void_p()
        fmt_ptr = c_void_p()
        started = False

        try:
            hr = _ole32.CoCreateInstance(
                byref(_CLSID_MMDEVICE_ENUMERATOR),
                None,
                _CLSCTX_ALL,
                byref(_IID_IMMDEVICE_ENUMERATOR),
                byref(enum_ptr),
            )
            if hr < 0 or not enum_ptr.value:
                return

            hr = _vtable_fn(enum_ptr, 4, c_long, c_int, c_int, POINTER(c_void_p))(
                enum_ptr, _E_RENDER, _E_CONSOLE, byref(dev_ptr)
            )
            if hr < 0 or not dev_ptr.value:
                return

            hr = _vtable_fn(dev_ptr, 3, c_long, POINTER(_GUID), c_ulong, c_void_p, POINTER(c_void_p))(
                dev_ptr, byref(_IID_IAUDIO_CLIENT), _CLSCTX_ALL, None, byref(client_ptr)
            )
            if hr < 0 or not client_ptr.value:
                return

            hr = _vtable_fn(client_ptr, 8, c_long, POINTER(c_void_p))(client_ptr, byref(fmt_ptr))
            if hr < 0 or not fmt_ptr.value:
                return

            wfx = ctypes.cast(fmt_ptr, POINTER(_WAVEFORMATEX)).contents
            channels = max(1, int(wfx.nChannels))
            sample_rate = max(8000, int(wfx.nSamplesPerSec))
            bits = int(wfx.wBitsPerSample)
            is_float = (wfx.wFormatTag == _WAVE_FORMAT_IEEE_FLOAT)
            is_pcm = (wfx.wFormatTag == _WAVE_FORMAT_PCM)
            if wfx.wFormatTag == _WAVE_FORMAT_EXTENSIBLE:
                wfxe = ctypes.cast(fmt_ptr, POINTER(_WAVEFORMATEXTENSIBLE)).contents
                if _guids_equal(wfxe.SubFormat, _SUBTYPE_IEEE_FLOAT):
                    is_float = True
                elif _guids_equal(wfxe.SubFormat, _SUBTYPE_PCM):
                    is_pcm = True

            # 100ms shared-mode loopback buffer (in 100-ns units)
            hns_buf = ctypes.c_int64(1_000_000)
            hr = _vtable_fn(
                client_ptr,
                3,
                c_long,
                c_int,
                c_ulong,
                ctypes.c_int64,
                ctypes.c_int64,
                c_void_p,
                c_void_p,
            )(
                client_ptr,
                _AUDCLNT_SHAREMODE_SHARED,
                _AUDCLNT_STREAMFLAGS_LOOPBACK,
                hns_buf,
                0,
                fmt_ptr,
                None,
            )
            if hr < 0:
                return

            hr = _vtable_fn(client_ptr, 14, c_long, POINTER(_GUID), POINTER(c_void_p))(
                client_ptr, byref(_IID_IAUDIO_CAPTURE_CLIENT), byref(capture_ptr)
            )
            if hr < 0 or not capture_ptr.value:
                return

            hr = _vtable_fn(client_ptr, 10, c_long)(client_ptr)  # Start()
            if hr < 0:
                return
            started = True

            get_next_pkt = _vtable_fn(capture_ptr, 5, c_long, POINTER(c_uint32))
            get_buf = _vtable_fn(
                capture_ptr,
                3,
                c_long,
                POINTER(c_void_p),
                POINTER(c_uint32),
                POINTER(c_ulong),
                POINTER(c_uint64),
                POINTER(c_uint64),
            )
            rel_buf = _vtable_fn(capture_ptr, 4, c_long, c_uint32)

            ring: list[float] = [0.0] * _FFT_N
            pkt_len = c_uint32(0)
            data_ptr = c_void_p()
            num_frames = c_uint32(0)
            flags = c_ulong(0)
            dev_pos = c_uint64(0)
            qpc_pos = c_uint64(0)
            last_device_check = time.monotonic()

            while not self._stop_evt.is_set() and not self._reset_evt.is_set():
                if self._paused:
                    self._stop_evt.wait(0.15)
                    continue

                hr = get_next_pkt(capture_ptr, byref(pkt_len))
                if hr == _AUDCLNT_E_DEVICE_INVALIDATED or hr < 0:
                    return

                got_non_silent = False
                while pkt_len.value > 0:
                    hr = get_buf(
                        capture_ptr,
                        byref(data_ptr),
                        byref(num_frames),
                        byref(flags),
                        byref(dev_pos),
                        byref(qpc_pos),
                    )
                    if hr < 0:
                        return

                    n_fr = int(num_frames.value)
                    silent = bool(flags.value & _AUDCLNT_BUFFERFLAGS_SILENT)
                    if n_fr > 0 and not silent and data_ptr.value:
                        mono = self._decode_mono(data_ptr.value, n_fr, channels, bits, is_float, is_pcm)
                        if mono:
                            # Keep tail up to _FFT_N
                            if len(mono) >= _FFT_N:
                                ring = mono[-_FFT_N:]
                            else:
                                ring = ring[len(mono):] + mono
                            got_non_silent = True

                    rel_buf(capture_ptr, num_frames.value)
                    hr = get_next_pkt(capture_ptr, byref(pkt_len))
                    if hr < 0:
                        return

                if got_non_silent:
                    with self._lock:
                        bc = self._bar_count
                        sens = self._sensitivity
                    bars = compute_spectrum_bars(ring, sample_rate=sample_rate, bar_count=bc, sensitivity=sens)
                    if any(v > 0.004 for v in bars):
                        now = time.monotonic()
                        with self._lock:
                            self._latest_bars = bars
                            self._last_audio_ts = now
                else:
                    # Periodically verify default playback device hasn't changed silently
                    now = time.monotonic()
                    if now - last_device_check > 3.0:
                        last_device_check = now
                        # Lightweight check: if silent for >3s, sleep slightly longer to stay at ~0% CPU
                        if (now - self._last_audio_ts) > 2.0:
                            self._stop_evt.wait(0.06)
                            continue

                self._stop_evt.wait(0.025)
        except Exception:
            pass
        finally:
            if started and client_ptr.value:
                try:
                    _vtable_fn(client_ptr, 11, c_long)(client_ptr)  # Stop()
                except Exception:
                    pass
            if fmt_ptr.value:
                _ole32.CoTaskMemFree(fmt_ptr)
            _com_release(capture_ptr)
            _com_release(client_ptr)
            _com_release(dev_ptr)
            _com_release(enum_ptr)

    @staticmethod
    def _decode_mono(
        addr: int,
        num_frames: int,
        channels: int,
        bits: int,
        is_float: bool,
        is_pcm: bool,
    ) -> list[float]:
        # Only decode at most the latest 1024 frames to bound work per packet
        take = min(num_frames, 1024)
        skip = num_frames - take
        if is_float and bits == 32:
            byte_off = skip * channels * 4
            raw = ctypes.string_at(addr + byte_off, take * channels * 4)
            arr = array.array("f")
            arr.frombytes(raw)
            if channels == 1:
                return list(arr)
            if channels == 2:
                return [(arr[i] + arr[i + 1]) * 0.5 for i in range(0, len(arr), 2)]
            inv = 1.0 / channels
            return [sum(arr[i:i + channels]) * inv for i in range(0, len(arr), channels)]
        if is_pcm and bits == 16:
            byte_off = skip * channels * 2
            raw = ctypes.string_at(addr + byte_off, take * channels * 2)
            arr = array.array("h")
            arr.frombytes(raw)
            inv = 1.0 / (32768.0 * channels)
            if channels == 1:
                return [v * inv for v in arr]
            return [sum(arr[i:i + channels]) * inv for i in range(0, len(arr), channels)]
        return []


# =============================================================================
# Fuji-Style Unified Draggable Spectrum + Date/Time Desktop Widget
# =============================================================================

class AuroraAmbientOverlayWidget(QWidget):
    """Unified draggable desktop widget: live audio spectrum bars + centered Fuji date/time."""

    configChanged = Signal()
    openSettingsRequested = Signal()

    BASE_W = 680
    BASE_H_BOTH = 224
    BASE_H_VIS_ONLY = 92
    BASE_H_CLOCK_ONLY = 148

    def __init__(
        self,
        ambient_cfg: dict | None,
        theme_provider,
        snap_manager=None,
        own_hwnds_provider=None,
        start_audio: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.cfg = normalize_ambient_cfg(ambient_cfg)
        self._theme_provider = theme_provider
        self._snap_manager = snap_manager
        self._own_hwnds_provider = own_hwnds_provider
        self._dragging = False
        self._drag_offset = QPoint()
        self._hovering = False
        self._pinned_once = False
        self._occluded = False

        bc = int(self.cfg["bar_count"])
        self._display_bars: list[float] = [0.0] * bc
        self._peaks: list[float] = [0.0] * bc

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._audio_reader = WasapiLoopbackSpectrumReader(
            bar_count=bc,
            sensitivity=self.cfg["sensitivity"],
        )

        # ~33fps visualizer animation timer (auto-stops when silent or disabled)
        self._vis_timer = QTimer(self)
        self._vis_timer.setInterval(30)
        self._vis_timer.timeout.connect(self._tick_visualizer)

        # 250ms lightweight watcher that wakes up the 30ms visualizer only when sound starts
        self._wake_timer = QTimer(self)
        self._wake_timer.setInterval(250)
        self._wake_timer.timeout.connect(self._check_audio_wake)

        # Precise clock boundary timer
        self._clock_timer = QTimer(self)
        self._clock_timer.setSingleShot(True)
        self._clock_timer.timeout.connect(self._on_clock_tick)

        # Occlusion guard (pause visualizer repaint when covered by maximized/fullscreen app)
        self._occ_timer = QTimer(self)
        self._occ_timer.setInterval(1200)
        self._occ_timer.timeout.connect(self._check_occlusion)

        self._apply_size()
        self._apply_position_or_default()
        self._schedule_clock_tick()

        if start_audio and self.cfg["enabled"] and self.cfg["show_visualizer"]:
            self._audio_reader.start()
            self._wake_timer.start()
        if self.cfg["enabled"]:
            self._occ_timer.start()

    # ------------------------------------------------------------------
    # Public Control API
    # ------------------------------------------------------------------
    def is_audio_active(self) -> bool:
        return self._audio_reader.is_audio_active()

    def on_audio_device_changed(self):
        self._audio_reader.request_device_reset()

    def ensure_desktop_pinned(self):
        if not self.isVisible():
            return
        hwnd = int(self.winId())
        pin_window_to_desktop_bottom(hwnd)
        self._apply_click_through_flag()
        self._pinned_once = True

    def _apply_click_through_flag(self):
        hwnd = int(self.winId())
        if not hwnd:
            return
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if self.cfg.get("click_through", False):
            new_ex = ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        else:
            new_ex = (ex & ~WS_EX_TRANSPARENT) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        if new_ex != ex:
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_ex)

    def _current_base_height(self) -> int:
        sv = bool(self.cfg.get("show_visualizer", True))
        sc = bool(self.cfg.get("show_clock", True))
        if sv and sc:
            return self.BASE_H_BOTH
        if sv:
            return self.BASE_H_VIS_ONLY
        return self.BASE_H_CLOCK_ONLY

    def _apply_size(self):
        sc = float(self.cfg.get("scale", 1.0))
        w = max(280, int(round(self.BASE_W * sc)))
        h = max(72, int(round(self._current_base_height() * sc)))
        self.setFixedSize(w, h)

    def _pick_target_qscreen(self):
        screens = QGuiApplication.screens()
        if not screens:
            return None
        primary = QGuiApplication.primaryScreen() or screens[0]
        mkey = self.cfg.get("monitor_key", "")
        if mkey:
            phys = get_physical_monitors()
            target_idx = None
            for m in phys:
                if m["key"] == mkey:
                    target_idx = m["index"]
                    break
            if target_idx is not None:
                # Match Qt screen by primary status or order
                if target_idx == 0:
                    return primary
                non_primary = [s for s in screens if s != primary]
                if 0 <= (target_idx - 1) < len(non_primary):
                    return non_primary[target_idx - 1]
        # Default: prefer secondary monitor (Fuji wallpaper sits on Monitor1), fallback to primary
        non_primary = [s for s in screens if s != primary]
        return non_primary[0] if non_primary else primary

    def _apply_position_or_default(self):
        x = self.cfg.get("x")
        y = self.cfg.get("y")
        if x is not None and y is not None:
            self.move(int(x), int(y))
            if QGuiApplication.screenAt(self.frameGeometry().center()) is not None:
                return
        self.reset_to_monitor_bottom_center(save=False)

    def reset_to_monitor_bottom_center(self, save: bool = True):
        scr = self._pick_target_qscreen()
        if scr is None:
            return
        ag = scr.availableGeometry()
        nx = int(ag.x() + (ag.width() - self.width()) / 2)
        ny = int(ag.y() + ag.height() - self.height() - max(36, int(ag.height() * 0.05)))
        self.move(nx, ny)
        self.cfg["x"] = nx
        self.cfg["y"] = ny
        if save:
            self.configChanged.emit()

    def apply_config_changes(self, **kwargs):
        changed = False
        size_dirty = False
        audio_dirty = False
        pos_reset = False

        for k, v in kwargs.items():
            if k not in DEFAULT_AMBIENT_CFG:
                continue
            if self.cfg.get(k) != v:
                self.cfg[k] = v
                changed = True
                if k in ("scale", "show_visualizer", "show_clock"):
                    size_dirty = True
                if k in ("bar_count", "sensitivity", "enabled", "show_visualizer"):
                    audio_dirty = True
                if k == "monitor_key":
                    pos_reset = True

        self.cfg = normalize_ambient_cfg(self.cfg)

        if size_dirty:
            old_cx = self.x() + self.width() // 2
            old_bottom = self.y() + self.height()
            self._apply_size()
            if not pos_reset and self.cfg["x"] is not None:
                nx = old_cx - self.width() // 2
                ny = old_bottom - self.height()
                self.move(nx, ny)
                self.cfg["x"] = nx
                self.cfg["y"] = ny

        if pos_reset:
            self.reset_to_monitor_bottom_center(save=False)

        if audio_dirty:
            bc = int(self.cfg["bar_count"])
            if len(self._display_bars) != bc:
                self._display_bars = [0.0] * bc
                self._peaks = [0.0] * bc
            self._audio_reader.set_params(bc, self.cfg["sensitivity"])

        want_visible = bool(self.cfg["enabled"]) and (
            bool(self.cfg["show_visualizer"]) or bool(self.cfg["show_clock"])
        )
        if want_visible:
            if not self.isVisible():
                self.show()
            self.ensure_desktop_pinned()
            self._occ_timer.start()
            if self.cfg["show_visualizer"]:
                self._audio_reader.set_paused(False)
                self._audio_reader.start()
                self._wake_timer.start()
            else:
                self._vis_timer.stop()
                self._wake_timer.stop()
                self._audio_reader.set_paused(True)
        else:
            self._vis_timer.stop()
            self._wake_timer.stop()
            self._occ_timer.stop()
            self._audio_reader.set_paused(True)
            self.hide()

        self._apply_click_through_flag()
        self._schedule_clock_tick()
        self.update()
        if changed:
            self.configChanged.emit()

    def refresh(self):
        self.update()

    # ------------------------------------------------------------------
    # Timers & Animation
    # ------------------------------------------------------------------
    def _schedule_clock_tick(self):
        now = datetime.now()
        if self.cfg.get("show_seconds", False):
            delay_ms = max(120, 1000 - now.microsecond // 1000 + 25)
        else:
            delay_ms = max(250, (60 - now.second) * 1000 - now.microsecond // 1000 + 40)
        self._clock_timer.start(delay_ms)

    def _on_clock_tick(self):
        if self.isVisible() and self.cfg.get("show_clock", True):
            self.update()
        self._schedule_clock_tick()

    def _check_occlusion(self):
        if not self.isVisible():
            self._occluded = True
            return
        scr = QGuiApplication.screenAt(self.frameGeometry().center())
        if scr is None:
            self._occluded = False
            return
        g = scr.geometry()
        dpr = max(1.0, float(scr.devicePixelRatio()))
        # Match physical monitor rect containing this widget
        phys = get_physical_monitors()
        mon_rect = None
        for m in phys:
            if (m["is_primary"] and scr == QGuiApplication.primaryScreen()) or (
                abs(m["rect"][0] - g.x()) <= 4 and abs(m["rect"][1] - g.y()) <= 4
            ):
                mon_rect = m["rect"]
                break
        if mon_rect is None:
            mon_rect = (g.x(), g.y(), int(g.x() + g.width() * dpr), int(g.y() + g.height() * dpr))

        own = self._own_hwnds_provider() if self._own_hwnds_provider else set()
        occ = is_monitor_occluded(mon_rect, own, check_maximized=True, check_fullscreen=True)
        self._occluded = occ
        if occ and self._vis_timer.isActive():
            self._vis_timer.stop()

    def _check_audio_wake(self):
        if not self.isVisible() or not self.cfg.get("show_visualizer", True) or self._occluded:
            return
        if self._audio_reader.is_audio_active() and not self._vis_timer.isActive():
            self._vis_timer.start()

    def _tick_visualizer(self):
        if not self.isVisible() or not self.cfg.get("show_visualizer", True) or self._occluded:
            self._vis_timer.stop()
            return

        target, active = self._audio_reader.get_spectrum()
        bc = len(self._display_bars)
        if len(target) != bc:
            target = (target + [0.0] * bc)[:bc]

        any_alive = active
        for i in range(bc):
            cur = self._display_bars[i]
            tgt = target[i]
            if tgt > cur:
                nxt = cur + (tgt - cur) * 0.52  # snappy attack
            else:
                nxt = cur * 0.80 + tgt * 0.20  # silky gravity decay
            if nxt < 0.004:
                nxt = 0.0
            else:
                any_alive = True
            self._display_bars[i] = nxt

        self.update()
        if not any_alive:
            self._vis_timer.stop()

    # ------------------------------------------------------------------
    # Rendering (Mount Fuji SoundBar + 『 DAY 』 + Date + Time)
    # ------------------------------------------------------------------
    def _resolve_palette(self) -> tuple[QColor, QColor, QColor]:
        mode = self.cfg.get("color_mode", "white")
        if mode == "aurora" and self._theme_provider is not None:
            c1, c2, c3 = self._theme_provider()
            return QColor(*c1), QColor(*c2), QColor(*c3)
        if mode == "lavender":
            return QColor(236, 224, 255), QColor(196, 165, 255), QColor(156, 214, 255)
        # "white": crisp luminous white like original Mount Fuji SoundBar + Garet clock
        return QColor(255, 255, 255), QColor(244, 247, 255), QColor(228, 236, 255)

    def _make_font(self, families: list[str], pt_size: float, weight=QFont.Light, tracking: float = 0.0) -> QFont:
        f = QFont()
        f.setFamilies(families)
        f.setPointSizeF(max(6.0, pt_size))
        f.setWeight(weight)
        f.setStyleStrategy(QFont.PreferAntialias)
        if tracking > 0.0:
            f.setLetterSpacing(QFont.AbsoluteSpacing, tracking)
        return f

    def _draw_glow_text(self, p: QPainter, x: float, baseline_y: float, font: QFont, text: str, fill_brush: QBrush):
        path = QPainterPath()
        path.addText(x, baseline_y, font, text)
        # Soft multi-pass dark shadow so white text stays crisp over bright or dark areas
        for dy, alpha, pen_w in ((2.0, 95, 5.0), (1.0, 130, 2.5)):
            p.save()
            p.translate(0.0, dy)
            p.setPen(QPen(QColor(8, 6, 22, alpha), pen_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.restore()
        p.setPen(Qt.NoPen)
        p.setBrush(fill_brush)
        p.drawPath(path)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        sc = float(self.cfg.get("scale", 1.0))

        # Subtle hover/drag guide frame so user can easily grab and reposition the overlay
        if (self._hovering or self._dragging) and not self.cfg.get("locked", False) and not self.cfg.get("click_through", False):
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.0, Qt.DashLine))
            p.setBrush(QColor(15, 23, 42, 42))
            p.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 14 * sc, 14 * sc)

        c1, c2, c3 = self._resolve_palette()
        y_cursor = 10.0 * sc

        # 1. Audio Spectrum Bars (SoundBar)
        if self.cfg.get("show_visualizer", True):
            bar_area_h = 62.0 * sc
            bar_area_w = min(w - 36.0 * sc, 540.0 * sc)
            left_x = (w - bar_area_w) * 0.5
            base_y = y_cursor + bar_area_h
            bc = max(1, len(self._display_bars))
            step = bar_area_w / bc
            bar_w = max(2.2 * sc, min(5.4 * sc, step * 0.36))
            min_h = max(3.2 * sc, bar_w * 1.05)

            bar_grad = QLinearGradient(left_x, base_y - bar_area_h, left_x + bar_area_w, base_y)
            bar_grad.setColorAt(0.0, c1)
            bar_grad.setColorAt(0.5, c2)
            bar_grad.setColorAt(1.0, c3)

            for i, lvl in enumerate(self._display_bars):
                bh = min_h + lvl * (bar_area_h - min_h)
                bx = left_x + i * step + (step - bar_w) * 0.5
                by = base_y - bh
                rad = bar_w * 0.5

                # Soft atmospheric shadow behind each bar
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(8, 6, 22, 95))
                p.drawRoundedRect(QRectF(bx, by + 1.5 * sc, bar_w, bh), rad, rad)

                # Subtle outer glow when active
                if lvl > 0.08:
                    glow = QColor(c2)
                    glow.setAlpha(int(min(95, 25 + lvl * 80)))
                    p.setBrush(glow)
                    p.drawRoundedRect(
                        QRectF(bx - 1.5 * sc, by - 1.5 * sc, bar_w + 3.0 * sc, bh + 3.0 * sc),
                        rad + 1.5 * sc,
                        rad + 1.5 * sc,
                    )

                p.setBrush(QBrush(bar_grad))
                p.drawRoundedRect(QRectF(bx, by, bar_w, bh), rad, rad)

            y_cursor = base_y + 18.0 * sc

        # 2. Fuji-Style Centered Weekday / Date / Time
        if self.cfg.get("show_clock", True):
            now = datetime.now()
            lang = self.cfg.get("day_lang", "en")

            if lang == "cn":
                day_core = WEEKDAY_CN[now.weekday()]
                day_str = f"『 {day_core} 』"
                date_str = f"{now.year}年{now.month:02d}月{now.day:02d}日"
                day_tracking = 7.0 * sc
            elif lang == "jp":
                day_core = WEEKDAY_JP[now.weekday()]
                day_str = f"『 {day_core} 』"
                date_str = f"{now.year}.{now.month:02d}.{now.day:02d}"
                day_tracking = 7.0 * sc
            else:
                day_core = WEEKDAY_EN[now.weekday()]
                day_str = f"『 {day_core} 』"
                date_str = f"{now.day:02d} {MONTH_EN[now.month - 1]} {now.year}"
                day_tracking = 10.5 * sc

            if self.cfg.get("use_24h", True):
                time_str = now.strftime("%H:%M:%S" if self.cfg.get("show_seconds", False) else "%H:%M")
            else:
                h12 = now.hour % 12 or 12
                ampm = "AM" if now.hour < 12 else "PM"
                sec = f":{now.second:02d}" if self.cfg.get("show_seconds", False) else ""
                time_str = f"{h12:02d}:{now.minute:02d}{sec} {ampm}"

            text_grad = QLinearGradient(w * 0.2, y_cursor, w * 0.8, h)
            text_grad.setColorAt(0.0, c1)
            text_grad.setColorAt(0.55, c2)
            text_grad.setColorAt(1.0, c3)
            text_brush = QBrush(text_grad)

            # Row A: 『 THURSDAY 』
            f_day = self._make_font(
                ["Outfit Light", "Outfit Thin", "Segoe UI Variable Display Light", "Microsoft YaHei UI Light"],
                32.0 * sc,
                QFont.Light,
                tracking=day_tracking,
            )
            fm_day = QFontMetricsF(f_day)
            day_w = fm_day.horizontalAdvance(day_str)
            day_base = y_cursor + fm_day.ascent()
            self._draw_glow_text(p, (w - day_w) * 0.5, day_base, f_day, day_str, text_brush)

            # Row B: 15 MAY 2025
            f_date = self._make_font(
                ["Outfit", "Segoe UI Variable Text", "Microsoft YaHei UI"],
                12.5 * sc,
                QFont.Medium,
                tracking=2.6 * sc,
            )
            fm_date = QFontMetricsF(f_date)
            date_w = fm_date.horizontalAdvance(date_str)
            date_base = day_base + 24.0 * sc
            sub_color = QColor(c2)
            sub_color.setAlpha(232)
            self._draw_glow_text(p, (w - date_w) * 0.5, date_base, f_date, date_str, QBrush(sub_color))

            # Row C: 10:54
            f_time = self._make_font(
                ["Outfit", "Segoe UI Variable Text", "Microsoft YaHei UI"],
                15.0 * sc,
                QFont.DemiBold,
                tracking=2.2 * sc,
            )
            fm_time = QFontMetricsF(f_time)
            time_w = fm_time.horizontalAdvance(time_str)
            time_base = date_base + 24.0 * sc
            self._draw_glow_text(p, (w - time_w) * 0.5, time_base, f_time, time_str, text_brush)

        p.end()

    # ------------------------------------------------------------------
    # Win32 Events, Dragging, Context Menu & Lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self.ensure_desktop_pinned()

    def nativeEvent(self, eventType, message):
        if eventType == b"windows_generic_MSG" or eventType == "windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_MOUSEACTIVATE:
                return True, MA_NOACTIVATE
            if msg.message == WM_SYSCOMMAND and (msg.wParam & 0xFFF0) == SC_MINIMIZE:
                return True, 0
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event):
        self._hovering = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovering = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.cfg.get("locked", False):
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            if self._snap_manager is not None:
                self._snap_manager.begin_drag(self)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            if self._snap_manager is not None:
                alt_held = bool(event.modifiers() & Qt.AltModifier)
                target = self._snap_manager.snap_move(self, target, alt_bypass=alt_held)
            self.move(target)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            if self._snap_manager is not None:
                self._snap_manager.end_drag()
            self.cfg["x"] = self.x()
            self.cfg["y"] = self.y()
            self.update()
            self.configChanged.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)

        act_vis = menu.addAction("🎵 显示实时音频频谱条")
        act_vis.setCheckable(True)
        act_vis.setChecked(bool(self.cfg.get("show_visualizer", True)))
        act_vis.triggered.connect(lambda v: self.apply_config_changes(show_visualizer=bool(v)))

        act_clk = menu.addAction("🕒 显示居中日期与时间")
        act_clk.setCheckable(True)
        act_clk.setChecked(bool(self.cfg.get("show_clock", True)))
        act_clk.triggered.connect(lambda v: self.apply_config_changes(show_clock=bool(v)))

        menu.addSeparator()

        color_menu = menu.addMenu("🎨 频谱与文字配色")
        color_menu.setStyleSheet(MENU_QSS)
        c_grp = QActionGroup(menu)
        c_grp.setExclusive(True)
        for ck, clabel in VISUALIZER_COLOR_MODES.items():
            a = color_menu.addAction(clabel)
            a.setCheckable(True)
            a.setChecked(self.cfg.get("color_mode") == ck)
            c_grp.addAction(a)
            a.triggered.connect(lambda _=False, k=ck: self.apply_config_changes(color_mode=k))

        lang_menu = menu.addMenu("🌐 星期显示语言")
        lang_menu.setStyleSheet(MENU_QSS)
        l_grp = QActionGroup(menu)
        l_grp.setExclusive(True)
        for lk, llabel in DAY_LANG_MODES.items():
            a = lang_menu.addAction(llabel)
            a.setCheckable(True)
            a.setChecked(self.cfg.get("day_lang") == lk)
            l_grp.addAction(a)
            a.triggered.connect(lambda _=False, k=lk: self.apply_config_changes(day_lang=k))

        menu.addSeparator()

        act_rst = menu.addAction("🎯 复位到屏幕底部居中")
        act_rst.triggered.connect(lambda: self.reset_to_monitor_bottom_center(save=True))

        act_lock = menu.addAction("🔒 锁定位置")
        act_lock.setCheckable(True)
        act_lock.setChecked(bool(self.cfg.get("locked", False)))
        act_lock.triggered.connect(lambda v: self.apply_config_changes(locked=bool(v)))

        act_ct = menu.addAction("👻 鼠标点击穿透")
        act_ct.setCheckable(True)
        act_ct.setChecked(bool(self.cfg.get("click_through", False)))
        act_ct.triggered.connect(lambda v: self.apply_config_changes(click_through=bool(v)))

        menu.addSeparator()

        act_cfg = menu.addAction("⚙️ 打开壁纸与频谱设置...")
        act_cfg.triggered.connect(self.openSettingsRequested.emit)

        act_hide = menu.addAction("🙈 隐藏氛围频谱组件")
        act_hide.triggered.connect(lambda: self.apply_config_changes(enabled=False))

        menu.exec(event.globalPos())

    def shutdown(self):
        self._vis_timer.stop()
        self._wake_timer.stop()
        self._clock_timer.stop()
        self._occ_timer.stop()
        self._audio_reader.stop()
