# -*- coding: utf-8 -*-
"""Aurora Media Capsule — Windows SMTC Dynamic Island Glass Widget.

Automatically detects active media playback from NetEase Cloud Music, Spotify,
QQ Music, Apple Music, Edge/Chrome/Firefox, Bilibili, etc. via Windows SMTC
(GlobalSystemMediaTransportControlsSessionManager), extracts dominant colors
from the album cover for an adaptive Northern Lights backlight, reveals sleek
hover transport controls in compact mode, and morphs into an Apple Dynamic
Island expanded player on click with seekable timeline & system volume control.
"""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import POINTER, byref, c_float, c_long, c_uint, c_void_p, HRESULT
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import threading
import time
import uuid

from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QMenu

from animator import HighRefreshAnimation
from widgets import AuroraBaseWindow, MENU_QSS, make_apple_font

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _GSMTC,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PBStatus,
    )
    from winrt.windows.storage.streams import DataReader as _DataReader

    SMTC_AVAILABLE = True
except Exception:
    _GSMTC = None
    _PBStatus = None
    _DataReader = None
    SMTC_AVAILABLE = False


# Friendly app names + preference boost for dedicated music players
_APP_LABELS: tuple[tuple[str, str, int], ...] = (
    ("cloudmusic", "网易云音乐", 30),
    ("netease", "网易云音乐", 30),
    ("appleinc.applemusic", "Apple Music", 30),
    ("applemusic", "Apple Music", 30),
    ("appmusic", "Apple Music", 30),
    ("music.apple", "Apple Music", 30),
    ("cider", "Apple Music (Cider)", 30),
    ("itunes", "Apple Music", 29),
    ("spotify", "Spotify", 30),
    ("qqmusic", "QQ 音乐", 28),
    ("kugou", "酷狗音乐", 25),
    ("kuwo", "酷我音乐", 25),
    ("foobar", "foobar2000", 24),
    ("potplayer", "PotPlayer", 18),
    ("vlc", "VLC", 18),
    ("bilibili", "哔哩哔哩", 16),
    ("msedgewebview2", "媒体播放", 2),
    ("msedge", "Edge", 12),
    ("chrome", "Chrome", 12),
    ("firefox", "Firefox", 12),
    ("brave", "Brave", 12),
    ("opera", "Opera", 12),
)


class _COMGUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_COMGUID":
        u = uuid.UUID(s)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        tail = u.bytes[8:]
        for i in range(8):
            g.Data4[i] = tail[i]
        return g


_CLSID_MMDEVICE_ENUMERATOR = _COMGUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDEVICE_ENUMERATOR = _COMGUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAUDIO_ENDPOINT_VOLUME = _COMGUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")
_CLSCTX_ALL = 23
_COINIT_APARTMENTTHREADED = 2


class SystemVolumeController:
    """Pure-ctypes Windows Core Audio IAudioEndpointVolume controller (zero extra dependencies)."""

    def __init__(self):
        self._ole32 = getattr(ctypes.windll, "ole32", None)
        self._p_vol: c_void_p | None = None
        self._com_initialized = False

    def _release_ptr(self, ptr: c_void_p | None):
        if ptr and ptr.value:
            try:
                vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
                release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtbl[2])
                release_fn(ptr)
            except Exception:
                pass

    def close(self):
        self._release_ptr(self._p_vol)
        self._p_vol = None

    def _ensure_endpoint(self) -> c_void_p | None:
        if self._p_vol and self._p_vol.value:
            return self._p_vol
        if self._ole32 is None:
            return None
        try:
            if not self._com_initialized:
                # S_OK (0), S_FALSE (1), or RPC_E_CHANGED_MODE (-2147417850) are all usable
                self._ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
                self._com_initialized = True

            p_enum = c_void_p()
            hr = self._ole32.CoCreateInstance(
                byref(_CLSID_MMDEVICE_ENUMERATOR),
                None,
                _CLSCTX_ALL,
                byref(_IID_IMMDEVICE_ENUMERATOR),
                byref(p_enum),
            )
            if hr < 0 or not p_enum.value:
                return None

            p_dev = c_void_p()
            try:
                enum_vtbl = ctypes.cast(p_enum, POINTER(POINTER(c_void_p)))[0]
                get_default = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_uint, c_uint, POINTER(c_void_p))(enum_vtbl[4])
                # eRender = 0, eMultimedia = 1
                hr = get_default(p_enum, 0, 1, byref(p_dev))
                if hr < 0 or not p_dev.value:
                    return None
            finally:
                self._release_ptr(p_enum)

            p_vol = c_void_p()
            try:
                dev_vtbl = ctypes.cast(p_dev, POINTER(POINTER(c_void_p)))[0]
                activate = ctypes.WINFUNCTYPE(
                    HRESULT, c_void_p, POINTER(_COMGUID), c_uint, c_void_p, POINTER(c_void_p)
                )(dev_vtbl[3])
                hr = activate(p_dev, byref(_IID_IAUDIO_ENDPOINT_VOLUME), _CLSCTX_ALL, None, byref(p_vol))
                if hr < 0 or not p_vol.value:
                    return None
            finally:
                self._release_ptr(p_dev)

            self._p_vol = p_vol
            return self._p_vol
        except Exception:
            self.close()
            return None

    def get_volume_and_mute(self) -> tuple[float, bool]:
        for _ in range(2):
            p_vol = self._ensure_endpoint()
            if not p_vol:
                return 0.5, False
            try:
                vtbl = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
                get_scalar = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_float))(vtbl[9])
                get_mute = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_long))(vtbl[15])
                lvl = c_float()
                muted = c_long()
                hr1 = get_scalar(p_vol, byref(lvl))
                hr2 = get_mute(p_vol, byref(muted))
                if hr1 >= 0 and hr2 >= 0:
                    return max(0.0, min(1.0, float(lvl.value))), bool(muted.value)
            except Exception:
                pass
            self.close()
        return 0.5, False

    def set_volume(self, level: float) -> bool:
        clamped = max(0.0, min(1.0, float(level)))
        for _ in range(2):
            p_vol = self._ensure_endpoint()
            if not p_vol:
                return False
            try:
                vtbl = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
                set_scalar = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_float, c_void_p)(vtbl[7])
                hr = set_scalar(p_vol, c_float(clamped), None)
                if hr >= 0:
                    if clamped > 0.0:
                        get_mute = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(c_long))(vtbl[15])
                        muted = c_long()
                        if get_mute(p_vol, byref(muted)) >= 0 and muted.value:
                            set_mute = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_long, c_void_p)(vtbl[14])
                            set_mute(p_vol, 0, None)
                    return True
            except Exception:
                pass
            self.close()
        return False

    def set_mute(self, muted: bool) -> bool:
        val = 1 if muted else 0
        for _ in range(2):
            p_vol = self._ensure_endpoint()
            if not p_vol:
                return False
            try:
                vtbl = ctypes.cast(p_vol, POINTER(POINTER(c_void_p)))[0]
                set_mute = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_long, c_void_p)(vtbl[14])
                hr = set_mute(p_vol, val, None)
                if hr >= 0:
                    return True
            except Exception:
                pass
            self.close()
        return False

    def toggle_mute(self) -> tuple[float, bool]:
        vol, muted = self.get_volume_and_mute()
        target = not muted
        if self.set_mute(target):
            return vol, target
        return vol, muted


def format_duration(seconds: float) -> str:
    """Format seconds as M:SS or H:MM:SS (returns '--:--' when invalid/negative)."""
    if seconds < 0 or math.isnan(seconds) or math.isinf(seconds):
        return "--:--"
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def friendly_app_name(aumid: str) -> tuple[str, int]:
    """Return (human_label, priority_score) for a Windows SMTC source AUMID."""
    low = (aumid or "").lower()
    for token, label, score in _APP_LABELS:
        if token in low:
            return label, score
    cleaned = (aumid or "").split("!")[0].split("\\")[-1]
    if cleaned.lower().endswith(".exe"):
        cleaned = cleaned[:-4]
    return (cleaned[:18] or "系统媒体"), 8


@dataclass
class MediaState:
    has_session: bool = False
    is_playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    app_id: str = ""
    app_label: str = ""
    cover_bytes: bytes = b""
    cover_key: str = ""
    progress: float = -1.0  # 0.0..1.0 or -1.0 when unknown
    start_s: float = 0.0
    position_s: float = -1.0
    duration_s: float = 0.0
    position_ts: float = 0.0
    can_seek: bool = False
    can_prev: bool = True
    can_next: bool = True
    can_toggle: bool = True
    # List of (app_id, friendly_label, is_playing) for all active SMTC sources
    sources: tuple[tuple[str, str, bool], ...] = ()
    pinned_app_id: str = ""


def extract_cover_palette(pm: QPixmap, fallback: tuple[QColor, QColor, QColor]) -> tuple[QColor, QColor]:
    """Extract a vivid primary + harmonious secondary aurora tint from album cover art."""
    if pm.isNull():
        return QColor(fallback[0]), QColor(fallback[2])

    img = pm.scaled(20, 20, Qt.IgnoreAspectRatio, Qt.FastTransformation).toImage()
    if img.isNull():
        return QColor(fallback[0]), QColor(fallback[2])

    buckets: dict[int, list[float]] = {}
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() < 120:
                continue
            h, s, v, _ = c.getHsv()
            if h < 0 or s < 35 or v < 35:
                continue
            # Skip washed-out near-whites
            if s < 55 and v > 220:
                continue
            b = (h // 24) % 15
            w = 0.35 + (s / 255.0) * 2.2 + (0.45 if 55 < v < 235 else 0.0)
            acc = buckets.get(b)
            if acc is None:
                buckets[b] = [c.red() * w, c.green() * w, c.blue() * w, w]
            else:
                acc[0] += c.red() * w
                acc[1] += c.green() * w
                acc[2] += c.blue() * w
                acc[3] += w

    if not buckets:
        return QColor(fallback[0]), QColor(fallback[2])

    ranked = sorted(buckets.items(), key=lambda kv: kv[1][3], reverse=True)

    def _to_aurora_color(acc: list[float]) -> QColor:
        w = max(0.01, acc[3])
        col = QColor(int(acc[0] / w), int(acc[1] / w), int(acc[2] / w))
        h, s, l, _ = col.getHsl()
        if h < 0:
            return QColor(fallback[0])
        col.setHsl(h, max(145, min(238, s)), max(128, min(178, l)))
        return col

    c1 = _to_aurora_color(ranked[0][1])
    c2 = None
    h1 = c1.hslHue()
    for _, acc in ranked[1:]:
        cand = _to_aurora_color(acc)
        dh = abs(cand.hslHue() - h1)
        dh = min(dh, 360 - dh)
        if dh >= 28:
            c2 = cand
            break
    if c2 is None:
        c2 = QColor(c1)
        c2.setHsl((h1 + 42) % 360, c1.hslSaturation(), max(118, c1.lightness() - 10))
    return c1, c2


class SmtcBridge(QObject):
    """Dedicated background asyncio thread polling Windows SMTC & executing media commands."""

    mediaUpdated = Signal(object)  # MediaState

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_evt = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake_evt: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._mgr = None
        self._active_session = None
        self._pinned_app_id: str = ""
        self._available_sources: tuple[tuple[str, str, bool], ...] = ()
        self._cached_cover_key = ""
        self._cached_cover_size = 0
        self._last_is_playing = False
        self._last_sig: tuple | None = None

    def start(self):
        if not SMTC_AVAILABLE:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_thread, name="AuroraSmtcWorker", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_evt.set()
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                if self._wake_evt is not None:
                    loop.call_soon_threadsafe(self._wake_evt.set)
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.6)
        self._thread = None
        self._loop = None
        self._wake_evt = None

    def send_command(self, action: str):
        loop = self._loop
        if loop is None or loop.is_closed() or not SMTC_AVAILABLE:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._exec_command(action), loop)
        except Exception:
            pass

    def seek_to(self, target_rel_seconds: float, start_s: float = 0.0):
        loop = self._loop
        if loop is None or loop.is_closed() or not SMTC_AVAILABLE:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._exec_seek(target_rel_seconds, start_s), loop)
        except Exception:
            pass

    def set_pinned_source(self, app_id: str):
        """Pin a specific SMTC source app_id, or empty string for Auto."""
        self._pinned_app_id = app_id or ""
        self._last_sig = None
        loop = self._loop
        if loop is not None and not loop.is_closed() and SMTC_AVAILABLE:
            try:
                asyncio.run_coroutine_threadsafe(self._poll_once(), loop)
            except Exception:
                pass

    def cycle_source(self, delta: int = 1):
        sources = self._available_sources
        if len(sources) <= 1:
            return
        ids = [s[0] for s in sources]
        cur_id = self._pinned_app_id or (self._active_session.source_app_user_model_id if self._active_session else "")
        try:
            idx = ids.index(cur_id)
        except ValueError:
            idx = 0
        nxt = ids[(idx + delta) % len(ids)]
        self.set_pinned_source(nxt)

    def _run_thread(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._wake_evt = asyncio.Event()
        task = loop.create_task(self._poll_loop())
        try:
            loop.run_forever()
        finally:
            task.cancel()
            try:
                loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    async def _pick_best_session(self):
        if self._mgr is None:
            self._mgr = await _GSMTC.request_async()
        if self._mgr is None:
            self._available_sources = ()
            return None

        sessions = list(self._mgr.get_sessions())
        if not sessions:
            self._available_sources = ()
            return None

        current = self._mgr.get_current_session()
        current_id = current.source_app_user_model_id if current else ""

        valid_entries: list[tuple[tuple[int, int, int], object, str, str, bool]] = []
        for s in sessions:
            try:
                pb = s.get_playback_info()
                st = int(pb.playback_status) if pb else 0
                is_playing = st == int(_PBStatus.PLAYING)
                is_paused = st == int(_PBStatus.PAUSED)
                if not is_playing and not is_paused:
                    continue
                aid = s.source_app_user_model_id or ""
                lbl, app_prio = friendly_app_name(aid)
                is_cur = 1 if (aid == current_id) else 0
                rank = (1 if is_playing else 0, app_prio, is_cur)
                valid_entries.append((rank, s, aid, lbl, is_playing))
            except Exception:
                continue

        if not valid_entries:
            self._available_sources = ()
            return current

        valid_entries.sort(key=lambda e: e[0], reverse=True)
        self._available_sources = tuple((e[2], e[3], e[4]) for e in valid_entries)

        if self._pinned_app_id:
            for _, s, aid, _, _ in valid_entries:
                if aid == self._pinned_app_id:
                    return s

        return valid_entries[0][1]

    async def _read_thumbnail_bytes(self, thumb_ref) -> bytes:
        if thumb_ref is None or _DataReader is None:
            return b""
        try:
            stream = await thumb_ref.open_read_async()
            size = int(stream.size)
            if size <= 0 or size > 4 * 1024 * 1024:
                return b""
            reader = _DataReader(stream)
            await reader.load_async(size)
            buf = bytearray(size)
            reader.read_bytes(buf)
            return bytes(buf)
        except Exception:
            return b""

    async def _poll_once(self):
        session = await self._pick_best_session()
        self._active_session = session

        if session is None:
            self._last_is_playing = False
            sig = (False,)
            if sig != self._last_sig:
                self._last_sig = sig
                self._cached_cover_key = ""
                self._cached_cover_size = 0
                self.mediaUpdated.emit(MediaState(has_session=False))
            return

        pb = session.get_playback_info()
        st = int(pb.playback_status) if pb else 0
        is_playing = st == int(_PBStatus.PLAYING)
        self._last_is_playing = is_playing
        controls = pb.controls if pb else None
        can_prev = bool(getattr(controls, "is_previous_enabled", True))
        can_next = bool(getattr(controls, "is_next_enabled", True))
        can_toggle = bool(
            getattr(controls, "is_play_pause_toggle_enabled", True)
            or getattr(controls, "is_play_enabled", True)
            or getattr(controls, "is_pause_enabled", True)
        )

        props = await session.try_get_media_properties_async()
        title = (props.title or "").strip() if props else ""
        artist = (props.artist or "").strip() if props else ""
        album = (props.album_title or "").strip() if props else ""
        app_id = session.source_app_user_model_id or ""
        app_label, _ = friendly_app_name(app_id)

        if not title and not artist:
            self._last_is_playing = False
            sig = (False,)
            if sig != self._last_sig:
                self._last_sig = sig
                self._cached_cover_key = ""
                self._cached_cover_size = 0
                self.mediaUpdated.emit(MediaState(has_session=False))
            return

        cover_key = f"{app_id}|{title}|{artist}|{album}"
        emit_cover_bytes = b""
        if cover_key != self._cached_cover_key:
            raw = await self._read_thumbnail_bytes(props.thumbnail if props else None)
            self._cached_cover_key = cover_key
            self._cached_cover_size = len(raw)
            emit_cover_bytes = raw

        progress = -1.0
        start_s = 0.0
        position_s = -1.0
        duration_s = 0.0
        position_ts = 0.0
        can_seek = False
        try:
            tl = session.get_timeline_properties()
            if tl is not None:
                start_s = tl.start_time.total_seconds()
                end_s = tl.end_time.total_seconds()
                pos_s = tl.position.total_seconds()
                dur = end_s - start_s
                if dur > 1.0:
                    rel_pos = pos_s - start_s
                    if is_playing:
                        last_updated = getattr(tl, "last_updated_time", None)
                        if last_updated is not None:
                            try:
                                now_dt = datetime.now(timezone.utc) if last_updated.tzinfo else datetime.now()
                                elapsed = (now_dt - last_updated).total_seconds()
                                if 0.0 <= elapsed <= 3600.0:
                                    rel_pos += elapsed
                            except Exception:
                                pass
                    rel_pos = max(0.0, min(dur, rel_pos))
                    progress = rel_pos / dur
                    position_s = rel_pos
                    duration_s = dur
                    position_ts = time.monotonic()
                    can_seek = True
        except Exception:
            progress = -1.0
            position_s = -1.0
            duration_s = 0.0
            can_seek = False

        prog_bucket = round(progress, 3) if progress >= 0 else -1.0
        pos_sec_bucket = int(position_s) if position_s >= 0 else -1
        dur_bucket = round(duration_s, 1)
        sig = (
            True, is_playing, title, artist, album, app_label,
            self._cached_cover_size, prog_bucket, pos_sec_bucket, dur_bucket,
            can_prev, can_next, self._available_sources, self._pinned_app_id,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.mediaUpdated.emit(
                MediaState(
                    has_session=True,
                    is_playing=is_playing,
                    title=title,
                    artist=artist,
                    album=album,
                    app_id=app_id,
                    app_label=app_label,
                    cover_bytes=emit_cover_bytes,
                    cover_key=cover_key,
                    progress=progress,
                    start_s=start_s,
                    position_s=position_s,
                    duration_s=duration_s,
                    position_ts=position_ts,
                    can_seek=can_seek,
                    can_prev=can_prev,
                    can_next=can_next,
                    can_toggle=can_toggle,
                    sources=self._available_sources,
                    pinned_app_id=self._pinned_app_id,
                )
            )

    async def _exec_command(self, action: str):
        session = self._active_session or await self._pick_best_session()
        if session is None:
            return
        try:
            if action == "toggle":
                await session.try_toggle_play_pause_async()
            elif action == "next":
                await session.try_skip_next_async()
            elif action == "prev":
                await session.try_skip_previous_async()
        except Exception:
            pass
        await asyncio.sleep(0.12)
        try:
            self._last_sig = None
            await self._poll_once()
        except Exception:
            pass

    async def _exec_seek(self, target_rel_seconds: float, start_s: float):
        session = self._active_session or await self._pick_best_session()
        if session is None:
            return
        try:
            ticks = max(0, int(round((start_s + target_rel_seconds) * 10_000_000)))
            await session.try_change_playback_position_async(ticks)
        except Exception:
            pass
        await asyncio.sleep(0.12)
        try:
            self._last_sig = None
            await self._poll_once()
        except Exception:
            pass

    async def _poll_loop(self):
        while not self._stop_evt.is_set():
            try:
                await self._poll_once()
            except Exception:
                self._mgr = None
                self._active_session = None
                self._last_is_playing = False
            if self._active_session is None:
                delay = 3.0
            elif self._last_is_playing:
                delay = 1.0
            else:
                delay = 2.0
            if self._wake_evt is not None:
                self._wake_evt.clear()
                try:
                    await asyncio.wait_for(self._wake_evt.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(delay)


class AuroraMediaCapsule(AuroraBaseWindow):
    """Floating Northern Lights SMTC Media Capsule with Apple Dynamic Island expansion."""

    closeMediaRequested = Signal()
    heightAnimated = Signal()
    expandStateChanged = Signal(bool)

    COMPACT_W = 368
    COMPACT_H = 74
    CARD_WIDTH = COMPACT_W
    CARD_HEIGHT = COMPACT_H
    EXPANDED_W = 416
    EXPANDED_H = 228

    def __init__(
        self,
        allow_drag_provider=None,
        theme_provider=None,
        opacity_provider=None,
        snap_manager=None,
    ):
        super().__init__(
            allow_drag_provider=allow_drag_provider,
            theme_provider=theme_provider,
            opacity_provider=opacity_provider,
            snap_manager=snap_manager,
        )
        self.group_key = "__AURORA_MEDIA__"
        self.title = "NOW PLAYING · 媒体胶囊"

        self.resize(self.COMPACT_W, self.COMPACT_H)

        self._state = MediaState()
        self._cover_pm = QPixmap()
        self._cover_key = ""
        self._scaled_cover_key: tuple[str, int] | None = None
        self._scaled_cover_pm = QPixmap()

        c1, _, c2 = self.get_theme_colors()
        self._aura_c1 = QColor(c1)
        self._aura_c2 = QColor(c2)

        # Dynamic Island expand/collapse state
        self._expanded = False
        self._expand_t = 0.0
        self._animating_expand = False
        self._anchor_pos: QPoint | None = None
        self._target_expanded_rect = QRect(0, 0, self.EXPANDED_W, self.EXPANDED_H)

        self._expand_anim = HighRefreshAnimation(self)
        self._expand_anim.setDuration(320)
        self._expand_anim.valueChanged.connect(self._on_expand_val)
        self._expand_anim.finished.connect(self._on_expand_finished)

        # Compact hover controls geometry (right side)
        cy = self.COMPACT_H / 2.0
        self._btn_prev = QRectF(self.COMPACT_W - 114.0, cy - 15.0, 28.0, 30.0)
        self._btn_play = QRectF(self.COMPACT_W - 80.0, cy - 17.0, 34.0, 34.0)
        self._btn_next = QRectF(self.COMPACT_W - 40.0, cy - 15.0, 28.0, 30.0)
        self._hover_btn = ""
        self._pressed_btn = ""

        # Scrubbing & seek grace state
        self._scrubbing_seek = False
        self._scrub_progress = 0.0
        self._seek_grace_until = 0.0
        self._seek_grace_pos = 0.0

        # System volume controller & scrubbing state (lazily created when expanded/adjusted)
        self._vol_ctrl: SystemVolumeController | None = None
        self._volume, self._muted = 0.5, False
        self._scrubbing_vol = False

        self._vol_sync_timer = QTimer(self)
        self._vol_sync_timer.setInterval(1200)
        self._vol_sync_timer.timeout.connect(self._refresh_system_volume)

        # Smooth hover cross-fade between equalizer & transport buttons in compact mode
        self._ctrl_alpha = 0.0
        self._ctrl_anim = HighRefreshAnimation(self)
        self._ctrl_anim.setDuration(170)
        self._ctrl_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._ctrl_anim.valueChanged.connect(self._on_ctrl_alpha)

        # Gentle 20fps audio bar visualizer & live timeline interpolation timer
        self._viz_phase = 0.0
        self._viz_timer = QTimer(self)
        self._viz_timer.setInterval(50)
        self._viz_timer.timeout.connect(self._tick_viz)

        # SMTC background bridge
        self._smtc = SmtcBridge(self)
        self._smtc.mediaUpdated.connect(self._on_media_updated)
        self._smtc.start()

    def _ensure_vol_ctrl(self) -> SystemVolumeController:
        if self._vol_ctrl is None:
            self._vol_ctrl = SystemVolumeController()
        return self._vol_ctrl

    def shutdown(self):
        self._expand_anim.stop()
        self._ctrl_anim.stop()
        self._viz_timer.stop()
        self._vol_sync_timer.stop()
        self._smtc.stop()
        if self._vol_ctrl is not None:
            self._vol_ctrl.close()
            self._vol_ctrl = None

    def desired_stack_height(self) -> int:
        return self.height()

    def compact_anchor_pos(self) -> tuple[int, int]:
        if self._anchor_pos is not None and (self._expanded or self._animating_expand or self._expand_t > 0.01):
            return int(self._anchor_pos.x()), int(self._anchor_pos.y())
        return int(self.x()), int(self.y())

    def _compute_expanded_rect(self, anchor: QPoint) -> QRect:
        center_pt = QPoint(anchor.x() + self.COMPACT_W // 2, anchor.y() + self.COMPACT_H // 2)
        screen = QGuiApplication.screenAt(center_pt) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1040)

        x = anchor.x() + (self.COMPACT_W - self.EXPANDED_W) // 2
        min_x = avail.left() + 8
        max_x = max(min_x, avail.right() - self.EXPANDED_W - 8)
        x = max(min_x, min(max_x, x))

        y = anchor.y()
        if y + self.EXPANDED_H > avail.bottom() - 8:
            y = max(avail.top() + 8, anchor.y() + self.COMPACT_H - self.EXPANDED_H)
        min_y = avail.top() + 8
        max_y = max(min_y, avail.bottom() - self.EXPANDED_H - 8)
        y = max(min_y, min(max_y, y))

        return QRect(x, y, self.EXPANDED_W, self.EXPANDED_H)

    def _sync_vol_timer(self):
        should_run = self.isVisible() and (self._expanded or self._animating_expand)
        if should_run and not self._vol_sync_timer.isActive():
            self._vol_sync_timer.start()
        elif not should_run and self._vol_sync_timer.isActive():
            self._vol_sync_timer.stop()

    def _refresh_system_volume(self):
        if self._scrubbing_vol:
            return
        vol, muted = self._ensure_vol_ctrl().get_volume_and_mute()
        if abs(vol - self._volume) > 0.005 or muted != self._muted:
            self._volume = vol
            self._muted = muted
            self.update()

    def invalidate_volume_endpoint(self):
        """Release cached IAudioEndpointVolume so next read binds to the new default device."""
        if self._vol_ctrl is not None:
            self._vol_ctrl.close()
        if self.isVisible() and (self._expanded or self._animating_expand):
            self._refresh_system_volume()

    def expand_island(self):
        if self._expanded and not self._animating_expand and self.size().width() == self.EXPANDED_W:
            return
        if self._anchor_pos is None or (not self._expanded and not self._animating_expand):
            self._anchor_pos = QPoint(self.pos())
        self._target_expanded_rect = self._compute_expanded_rect(self._anchor_pos)
        self._expanded = True
        self._animating_expand = True
        self.expandStateChanged.emit(True)
        self._refresh_system_volume()
        self._sync_vol_timer()

        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(0.65)
        self._expand_anim.stop()
        self._expand_anim.setDuration(320)
        self._expand_anim.setEasingCurve(curve)
        self._expand_anim.setStartValue(self._expand_t)
        self._expand_anim.setEndValue(1.0)
        self._expand_anim.start()

    def collapse_island(self):
        if not self._expanded and not self._animating_expand and self._expand_t <= 0.001:
            return
        if self._anchor_pos is None:
            self._anchor_pos = QPoint(self.pos())
        self._expanded = False
        self._animating_expand = True
        self._scrubbing_seek = False
        self._scrubbing_vol = False
        self._hover_btn = ""
        self._pressed_btn = ""
        self.setCursor(Qt.ArrowCursor)
        self._sync_vol_timer()

        self._expand_anim.stop()
        self._expand_anim.setDuration(260)
        self._expand_anim.setEasingCurve(QEasingCurve(QEasingCurve.OutQuart))
        self._expand_anim.setStartValue(self._expand_t)
        self._expand_anim.setEndValue(0.0)
        self._expand_anim.start()

    def toggle_expanded(self):
        if self._expanded:
            self.collapse_island()
        else:
            self.expand_island()

    def _on_expand_val(self, val: float):
        self._expand_t = float(val)
        t_c = max(0.0, min(1.0, self._expand_t))
        anchor = self._anchor_pos or QPoint(self.pos())
        target = self._target_expanded_rect

        w = max(self.COMPACT_W, int(round(self.COMPACT_W + (self.EXPANDED_W - self.COMPACT_W) * self._expand_t)))
        h = max(self.COMPACT_H, int(round(self.COMPACT_H + (self.EXPANDED_H - self.COMPACT_H) * self._expand_t)))
        x = int(round(anchor.x() + (target.x() - anchor.x()) * self._expand_t))
        y = int(round(anchor.y() + (target.y() - anchor.y()) * self._expand_t))

        screen = QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left(), min(max(avail.left(), avail.right() - w + 1), x))
            y = max(avail.top(), min(max(avail.top(), avail.bottom() - h + 1), y))

        self.RADIUS = 14.0 + 8.0 * t_c
        self.setGeometry(x, y, w, h)
        self.heightAnimated.emit()
        self.update()

    def _on_expand_finished(self):
        self._animating_expand = False
        if self._expanded:
            self._expand_t = 1.0
            self.RADIUS = 22.0
            self.setGeometry(self._target_expanded_rect)
        else:
            self._expand_t = 0.0
            self.RADIUS = 14.0
            anchor = self._anchor_pos or QPoint(self.pos())
            self.setGeometry(anchor.x(), anchor.y(), self.COMPACT_W, self.COMPACT_H)
        self._sync_vol_timer()
        self.expandStateChanged.emit(self._expanded)
        self.heightAnimated.emit()
        self.update()

    def _move_smart_drag(self, global_pt: QPoint, modifiers: Qt.KeyboardModifiers):
        old_pos = QPoint(self.pos())
        super()._move_smart_drag(global_pt, modifiers)
        delta = self.pos() - old_pos
        if not delta.isNull() and (self._expanded or self._expand_t > 0.01):
            if self._anchor_pos is not None:
                self._anchor_pos += delta
            self._target_expanded_rect.translate(delta)

    def _on_ctrl_alpha(self, v):
        self._ctrl_alpha = float(v)
        self.update()

    def _tick_viz(self):
        self._viz_phase = (self._viz_phase + 0.22) % (math.pi * 20.0)
        self.update()

    def _sync_viz_timer(self):
        should_run = self.isVisible() and self._state.has_session and self._state.is_playing
        if should_run and not self._viz_timer.isActive():
            self._viz_timer.start()
        elif not should_run and self._viz_timer.isActive():
            self._viz_timer.stop()

    def _on_media_updated(self, state: MediaState):
        prev_key = self._state.cover_key
        self._state = state
        if state.cover_key != prev_key:
            self._seek_grace_until = 0.0
        if not state.has_session:
            self._cover_pm = QPixmap()
            self._cover_key = ""
            self._scaled_cover_key = None
            self._scaled_cover_pm = QPixmap()
            c1, _, c2 = self.get_theme_colors()
            self._aura_c1 = QColor(c1)
            self._aura_c2 = QColor(c2)
        elif state.cover_key != self._cover_key:
            self._cover_key = state.cover_key
            self._scaled_cover_key = None
            self._scaled_cover_pm = QPixmap()
            if state.cover_bytes:
                img = QImage.fromData(state.cover_bytes)
                if not img.isNull():
                    if img.width() > 192 or img.height() > 192:
                        img = img.scaled(192, 192, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self._cover_pm = QPixmap.fromImage(img)
                else:
                    self._cover_pm = QPixmap()
            else:
                self._cover_pm = QPixmap()
            self._aura_c1, self._aura_c2 = extract_cover_palette(self._cover_pm, self.get_theme_colors())
        self._state.cover_bytes = b""

        self._sync_viz_timer()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_viz_timer()
        self._sync_vol_timer()

    def hideEvent(self, event):
        self._viz_timer.stop()
        self._vol_sync_timer.stop()
        super().hideEvent(event)

    def enterEvent(self, event):
        self._ctrl_anim.stop()
        self._ctrl_anim.setStartValue(self._ctrl_alpha)
        self._ctrl_anim.setEndValue(1.0)
        self._ctrl_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_btn = ""
        if not self._scrubbing_seek and not self._scrubbing_vol:
            self._pressed_btn = ""
        if not self._menu_open:
            self._ctrl_anim.stop()
            self._ctrl_anim.setStartValue(self._ctrl_alpha)
            self._ctrl_anim.setEndValue(0.0)
            self._ctrl_anim.start()
        super().leaveEvent(event)

    def _expanded_rects(self, w: float | None = None, h: float | None = None) -> dict[str, QRectF]:
        ww = float(self.width() if w is None else w)
        _ = float(self.height() if h is None else h)
        cx = ww / 2.0
        src_w = min(170.0, max(72.0, ww - 168.0))
        return {
            "cover": QRectF(18.0, 16.0, 86.0, 86.0),
            "collapse": QRectF(ww - 40.0, 14.0, 26.0, 26.0),
            "source": QRectF(118.0, 17.0, src_w, 22.0),
            "seek_track": QRectF(18.0, 121.0, max(60.0, ww - 36.0), 5.0),
            "seek_hit": QRectF(14.0, 110.0, max(68.0, ww - 28.0), 28.0),
            "prev": QRectF(cx - 83.0, 151.0, 38.0, 38.0),
            "play": QRectF(cx - 23.0, 147.0, 46.0, 46.0),
            "next": QRectF(cx + 45.0, 151.0, 38.0, 38.0),
            "mute": QRectF(16.0, 196.0, 26.0, 26.0),
            "vol_track": QRectF(48.0, 206.0, max(60.0, ww - 98.0), 5.0),
            "vol_hit": QRectF(44.0, 195.0, max(68.0, ww - 90.0), 26.0),
            "vol_text": QRectF(ww - 46.0, 198.0, 30.0, 20.0),
        }

    def _is_expanded_interactive(self) -> bool:
        return self._expanded or self._expand_t >= 0.5

    def _hit_button(self, pos: QPointF) -> str:
        if self._is_expanded_interactive():
            rects = self._expanded_rects()
            if rects["collapse"].contains(pos):
                return "collapse"
            if rects["mute"].contains(pos):
                return "mute"
            if rects["vol_hit"].contains(pos):
                return "vol_bar"
            if self._state.has_session:
                if self._state.duration_s > 1.0 and rects["seek_hit"].contains(pos):
                    return "seek_bar"
                if rects["play"].contains(pos):
                    return "play"
                if rects["prev"].contains(pos):
                    return "prev"
                if rects["next"].contains(pos):
                    return "next"
                if len(self._state.sources) > 1 and rects["source"].contains(pos):
                    return "source"
            if rects["cover"].contains(pos):
                return "cover"
            return ""

        if not self._state.has_session:
            return ""
        if self._btn_play.contains(pos):
            return "play"
        if self._btn_prev.contains(pos):
            return "prev"
        if self._btn_next.contains(pos):
            return "next"
        return ""

    def _live_position_and_progress(self) -> tuple[float, float, float]:
        dur = self._state.duration_s
        if not self._state.has_session or dur <= 1.0:
            return -1.0, 0.0, self._state.progress

        if self._scrubbing_seek:
            p = max(0.0, min(1.0, self._scrub_progress))
            return p * dur, dur, p

        now = time.monotonic()
        if now < self._seek_grace_until:
            pos = max(0.0, min(dur, self._seek_grace_pos))
            return pos, dur, pos / dur

        pos = self._state.position_s
        if pos < 0.0:
            p = max(0.0, min(1.0, self._state.progress)) if self._state.progress >= 0.0 else -1.0
            return (-1.0, dur, p)

        if self._state.is_playing and self._state.position_ts > 0.0:
            pos += max(0.0, now - self._state.position_ts)
        pos = max(0.0, min(dur, pos))
        return pos, dur, pos / dur

    def _ratio_from_track_x(self, track: QRectF, x: float) -> float:
        w = max(1.0, track.width())
        return max(0.0, min(1.0, (x - track.left()) / w))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position()
            btn = self._hit_button(pos)
            if btn == "seek_bar":
                rects = self._expanded_rects()
                self._scrubbing_seek = True
                self._scrub_progress = self._ratio_from_track_x(rects["seek_track"], pos.x())
                self._pressed_btn = "seek_bar"
                self.update()
                return
            if btn == "vol_bar":
                rects = self._expanded_rects()
                val = self._ratio_from_track_x(rects["vol_track"], pos.x())
                self._scrubbing_vol = True
                self._pressed_btn = "vol_bar"
                self._volume = val
                if val > 0.0:
                    self._muted = False
                self._ensure_vol_ctrl().set_volume(val)
                self.update()
                return
            if btn:
                self._pressed_btn = btn
                self.update()
                return
            if self._allow_drag_provider():
                self._begin_smart_drag(event.globalPosition().toPoint())
            else:
                # Even if positions are locked, track potential click to toggle expand
                self._dragging = True
                self._drag_moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._scrubbing_seek:
            rects = self._expanded_rects()
            self._scrub_progress = self._ratio_from_track_x(rects["seek_track"], pos.x())
            self.update()
            return
        if self._scrubbing_vol:
            rects = self._expanded_rects()
            val = self._ratio_from_track_x(rects["vol_track"], pos.x())
            self._volume = val
            if val > 0.0:
                self._muted = False
            self._ensure_vol_ctrl().set_volume(val)
            self.update()
            return

        if not self._dragging:
            hit = self._hit_button(pos)
            if hit != self._hover_btn:
                self._hover_btn = hit
                self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
                self.update()
        if self._dragging and (event.buttons() & Qt.LeftButton):
            if self._allow_drag_provider():
                self._move_smart_drag(event.globalPosition().toPoint(), event.modifiers())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._scrubbing_seek:
                rects = self._expanded_rects()
                ratio = self._ratio_from_track_x(rects["seek_track"], event.position().x())
                self._scrub_progress = ratio
                self._scrubbing_seek = False
                self._pressed_btn = ""
                if self._state.has_session and self._state.duration_s > 1.0:
                    target_s = ratio * self._state.duration_s
                    self._seek_grace_pos = target_s
                    self._seek_grace_until = time.monotonic() + 1.1
                    self._smtc.seek_to(target_s, self._state.start_s)
                self.update()
                return

            if self._scrubbing_vol:
                self._scrubbing_vol = False
                self._pressed_btn = ""
                self.update()
                return

            if self._pressed_btn:
                btn = self._pressed_btn
                self._pressed_btn = ""
                if self._hit_button(event.position()) == btn:
                    if btn == "play":
                        self._smtc.send_command("toggle")
                    elif btn == "prev":
                        self._smtc.send_command("prev")
                    elif btn == "next":
                        self._smtc.send_command("next")
                    elif btn in ("collapse", "cover"):
                        self.collapse_island()
                    elif btn == "mute":
                        self._volume, self._muted = self._ensure_vol_ctrl().toggle_mute()
                    elif btn == "source":
                        self._smtc.cycle_source(1)
                self.update()
                return

            was_clean_click = self._dragging and not self._drag_moved
            if self._allow_drag_provider():
                self._end_smart_drag()
            else:
                self._dragging = False
                self._drag_moved = False

            if was_clean_click and not self._expanded and not self._animating_expand:
                self.expand_island()
                return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._is_expanded_interactive():
            rects = self._expanded_rects()
            if len(self._state.sources) > 1 and rects["source"].contains(event.position()):
                delta = -1 if event.angleDelta().y() > 0 else 1
                self._smtc.cycle_source(delta)
                event.accept()
                return
            step = 0.04 if event.angleDelta().y() > 0 else -0.04
            new_vol = max(0.0, min(1.0, self._volume + step))
            self._volume = new_vol
            if new_vol > 0.0:
                self._muted = False
            self._ensure_vol_ctrl().set_volume(new_vol)
            self.update()
            event.accept()
            return

        if len(self._state.sources) > 1:
            delta = -1 if event.angleDelta().y() > 0 else 1
            self._smtc.cycle_source(delta)
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event):
        self.set_menu_open(True)
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        act_expand = menu.addAction("✨ 收起为紧凑胶囊" if self._expanded else "✨ 展开灵动岛视图")
        menu.addSeparator()

        act_toggle = act_prev = act_next = None
        source_actions: dict = {}
        if self._state.has_session:
            act_toggle = menu.addAction("⏸ 暂停播放" if self._state.is_playing else "▶ 继续播放")
            act_prev = menu.addAction("⏮ 上一首")
            act_next = menu.addAction("⏭ 下一首")
            if self._state.sources:
                src_menu = menu.addMenu(f"🔀 切换媒体源（当前：{self._state.app_label}）")
                src_menu.setStyleSheet(MENU_QSS)
                a_auto = src_menu.addAction("✨ 自动选择（优先音乐播放器）")
                a_auto.setCheckable(True)
                a_auto.setChecked(not self._state.pinned_app_id)
                source_actions[a_auto] = ""
                src_menu.addSeparator()
                for aid, lbl, playing in self._state.sources:
                    dot = "▶ " if playing else "⏸ "
                    a_src = src_menu.addAction(f"{dot}{lbl}")
                    a_src.setCheckable(True)
                    a_src.setChecked(self._state.pinned_app_id == aid)
                    source_actions[a_src] = aid
            menu.addSeparator()
        act_close = menu.addAction("关闭媒体播放胶囊（可在主控台/托盘随时重开）")

        chosen = menu.exec(event.globalPos())
        self.set_menu_open(False)
        if chosen is not None:
            if chosen == act_expand:
                self.toggle_expanded()
            elif chosen == act_toggle:
                self._smtc.send_command("toggle")
            elif chosen == act_prev:
                self._smtc.send_command("prev")
            elif chosen == act_next:
                self._smtc.send_command("next")
            elif chosen in source_actions:
                self._smtc.set_pinned_source(source_actions[chosen])
            elif chosen == act_close:
                self.closeMediaRequested.emit()

    # ------------------------------------------------------------- painting
    def _draw_transport_icon(
        self,
        painter: QPainter,
        rect: QRectF,
        kind: str,
        alpha: float,
        is_hovered: bool,
        is_pressed: bool,
        large: bool = False,
    ):
        if alpha <= 0.01:
            return
        cx, cy = rect.center().x(), rect.center().y()
        scale = (0.88 if is_pressed else 1.0) * (1.24 if large else 1.0)

        painter.save()
        painter.translate(cx, cy)
        painter.scale(scale, scale)

        if kind == "play":
            bg_a = int((110 if is_hovered else 68) * alpha)
            bg = QColor(self._aura_c1)
            bg.setAlpha(max(0, min(255, bg_a)))
            border = QColor(self._aura_c1).lighter(125)
            border.setAlpha(max(0, min(255, int((210 if is_hovered else 145) * alpha))))
            painter.setBrush(bg)
            painter.setPen(QPen(border, 1.1))
            painter.drawEllipse(QPointF(0, 0), 16.5 if large else 15.0, 16.5 if large else 15.0)
        elif is_hovered:
            painter.setBrush(QColor(255, 255, 255, max(0, min(255, int(36 * alpha)))))
            painter.setPen(QPen(QColor(255, 255, 255, max(0, min(255, int(62 * alpha)))), 1.0))
            painter.drawEllipse(QPointF(0, 0), 14.0 if large else 12.5, 14.0 if large else 12.5)

        fg_a = max(0, min(255, int((252 if is_hovered or kind == "play" else 212) * alpha)))
        fg = QColor(255, 255, 255, fg_a)
        painter.setBrush(fg)
        painter.setPen(Qt.NoPen)

        if kind == "play":
            if self._state.is_playing:
                painter.drawRoundedRect(QRectF(-4.8, -5.5, 3.2, 11.0), 1.2, 1.2)
                painter.drawRoundedRect(QRectF(1.6, -5.5, 3.2, 11.0), 1.2, 1.2)
            else:
                tri = QPolygonF([QPointF(-3.2, -5.8), QPointF(6.0, 0.0), QPointF(-3.2, 5.8)])
                painter.drawPolygon(tri)
        elif kind == "prev":
            painter.drawRoundedRect(QRectF(-6.0, -4.8, 2.0, 9.6), 0.8, 0.8)
            tri = QPolygonF([QPointF(5.0, -4.8), QPointF(-3.2, 0.0), QPointF(5.0, 4.8)])
            painter.drawPolygon(tri)
        elif kind == "next":
            painter.drawRoundedRect(QRectF(4.0, -4.8, 2.0, 9.6), 0.8, 0.8)
            tri = QPolygonF([QPointF(-5.0, -4.8), QPointF(3.2, 0.0), QPointF(-5.0, 4.8)])
            painter.drawPolygon(tri)

        painter.restore()

    def _draw_speaker_icon(self, painter: QPainter, rect: QRectF, alpha: float, is_hovered: bool):
        if alpha <= 0.01:
            return
        cx, cy = rect.center().x(), rect.center().y()
        painter.save()
        painter.translate(cx, cy)

        if is_hovered:
            painter.setBrush(QColor(255, 255, 255, int(30 * alpha)))
            painter.setPen(QPen(QColor(255, 255, 255, int(52 * alpha)), 1.0))
            painter.drawEllipse(QPointF(0, 0), 12.0, 12.0)

        fg = QColor(255, 255, 255, int((240 if is_hovered else 205) * alpha))
        painter.setBrush(fg)
        painter.setPen(Qt.NoPen)

        # Speaker body & cone
        cone = QPolygonF([
            QPointF(-6.5, -2.5),
            QPointF(-3.6, -2.5),
            QPointF(0.2, -5.8),
            QPointF(0.2, 5.8),
            QPointF(-3.6, 2.5),
            QPointF(-6.5, 2.5),
        ])
        painter.drawPolygon(cone)

        pen = QPen(fg, 1.45, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if self._muted or self._volume <= 0.01:
            painter.setPen(QPen(QColor(248, 113, 113, int(235 * alpha)), 1.6, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(2.8, -2.8), QPointF(7.2, 2.8))
            painter.drawLine(QPointF(7.2, -2.8), QPointF(2.8, 2.8))
        else:
            painter.drawArc(QRectF(0.4, -3.5, 4.8, 7.0), -55 * 16, 110 * 16)
            if self._volume > 0.45:
                painter.drawArc(QRectF(1.2, -5.8, 7.6, 11.6), -55 * 16, 110 * 16)

        painter.restore()

    def _draw_collapse_button(self, painter: QPainter, rect: QRectF, alpha: float, is_hovered: bool, is_pressed: bool):
        if alpha <= 0.01:
            return
        cx, cy = rect.center().x(), rect.center().y()
        painter.save()
        painter.translate(cx, cy)
        if is_pressed:
            painter.scale(0.90, 0.90)

        bg_a = int((56 if is_hovered else 30) * alpha)
        bd_a = int((95 if is_hovered else 48) * alpha)
        painter.setBrush(QColor(255, 255, 255, bg_a))
        painter.setPen(QPen(QColor(255, 255, 255, bd_a), 1.0))
        painter.drawEllipse(QPointF(0, 0), 11.5, 11.5)

        # Upward chevron (collapse island)
        pen = QPen(QColor(255, 255, 255, int((245 if is_hovered else 200) * alpha)), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(-4.2, 1.8), QPointF(0.0, -2.4))
        painter.drawLine(QPointF(0.0, -2.4), QPointF(4.2, 1.8))
        painter.restore()

    def _draw_slider(
        self,
        painter: QPainter,
        track: QRectF,
        ratio: float,
        alpha: float,
        c1: QColor,
        c2: QColor,
        active: bool,
        enabled: bool = True,
    ):
        if alpha <= 0.01:
            return
        r = max(0.0, min(1.0, ratio))
        h = track.height() + (1.5 if active else 0.0)
        ty = track.center().y() - h / 2.0
        track_draw = QRectF(track.left(), ty, track.width(), h)
        rad = h / 2.0

        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, int((34 if enabled else 18) * alpha)))
        painter.drawRoundedRect(track_draw, rad, rad)

        fill_w = track_draw.width() * r
        if enabled and fill_w > 1.0:
            fg = QLinearGradient(track_draw.left(), ty, track_draw.right(), ty)
            fc1 = QColor(c1); fc1.setAlpha(int(235 * alpha))
            fc2 = QColor(c2); fc2.setAlpha(int(235 * alpha))
            fg.setColorAt(0.0, fc1)
            fg.setColorAt(1.0, fc2)
            painter.setBrush(fg)
            painter.drawRoundedRect(QRectF(track_draw.left(), ty, fill_w, h), rad, rad)

        if enabled:
            knob_x = track_draw.left() + fill_w
            knob_y = track_draw.center().y()
            knob_r = 6.2 if active else 4.2
            if active:
                halo = QColor(c1); halo.setAlpha(int(85 * alpha))
                painter.setBrush(halo)
                painter.drawEllipse(QPointF(knob_x, knob_y), knob_r + 3.5, knob_r + 3.5)
            painter.setBrush(QColor(255, 255, 255, int(248 * alpha)))
            painter.setPen(QPen(QColor(0, 0, 0, int(65 * alpha)), 0.8))
            painter.drawEllipse(QPointF(knob_x, knob_y), knob_r, knob_r)

        painter.restore()

    def _draw_ambient_waveform(
        self,
        painter: QPainter,
        area: QRectF,
        alpha: float,
        c1: QColor,
        c2: QColor,
    ):
        if alpha <= 0.01:
            return
        count = 36
        bar_w = 3.0
        span = max(10.0, area.width() - bar_w)
        step = span / max(1, count - 1)
        cy = area.center().y()
        is_live = self._state.has_session and self._state.is_playing

        grad = QLinearGradient(area.left(), cy, area.right(), cy)
        gc1 = QColor(c1)
        gc2 = QColor(c2)
        bar_alpha = int((210 if is_live else (105 if self._state.has_session else 60)) * alpha)
        bar_alpha = max(0, min(255, bar_alpha))
        gc1.setAlpha(bar_alpha)
        gc2.setAlpha(bar_alpha)
        grad.setColorAt(0.0, gc1)
        grad.setColorAt(1.0, gc2)

        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        for idx in range(count):
            env = 0.28 + 0.72 * (math.sin(math.pi * idx / max(1, count - 1)) ** 0.85)
            if is_live:
                wave = (
                    0.5
                    + 0.30 * math.sin(self._viz_phase * 1.15 + idx * 0.48)
                    + 0.20 * math.cos(self._viz_phase * 0.72 - idx * 0.83)
                )
                bh = 3.5 + env * (4.0 + wave * 18.0)
            else:
                bh = 3.0 + env * (3.0 + 1.5 * math.sin(idx * 0.7))
            bx = area.left() + idx * step
            painter.drawRoundedRect(QRectF(bx, cy - bh / 2.0, bar_w, bh), 1.5, 1.5)
        painter.restore()

    def _draw_compact_content(
        self,
        painter: QPainter,
        alpha: float,
        a1: QColor,
        a2: QColor,
        pos_s: float,
        dur_s: float,
        live_prog: float,
    ):
        if alpha <= 0.01:
            return
        painter.save()

        right_reserved = 46.0 + 74.0 * self._ctrl_alpha if self._state.has_session else 18.0
        text_x = 74.0
        text_w = max(80.0, self.width() - text_x - right_reserved)

        title_font = make_apple_font(14, QFont.Bold, 0.15)
        sub_font = make_apple_font(12, QFont.Medium, 0.05)

        if self._state.has_session:
            title_txt = self._state.title or "正在播放"
            src_hint = self._state.app_label
            if len(self._state.sources) > 1:
                src_hint = f"{src_hint} ({len(self._state.sources)}源)"
            sub_parts = [p for p in (self._state.artist, src_hint) if p]
            sub_txt = "  ·  ".join(sub_parts) if sub_parts else "Windows 媒体控制"
            title_a = int(255 * alpha)
            sub_a = int(238 * alpha)
        else:
            title_txt = "等待媒体播放"
            sub_txt = "支持 网易云 / Apple Music / Spotify / 浏览器"
            title_a = int(250 * alpha)
            sub_a = int(215 * alpha)

        fm_t = QFontMetrics(title_font)
        fm_s = QFontMetrics(sub_font)
        elided_t = fm_t.elidedText(title_txt, Qt.ElideRight, int(text_w))
        elided_s = fm_s.elidedText(sub_txt, Qt.ElideRight, int(text_w))

        t_rect = QRectF(text_x, 14.0, text_w, 23.0)
        s_rect = QRectF(text_x, 38.0, text_w, 20.0)

        painter.setFont(title_font)
        painter.setPen(QColor(0, 0, 0, int(185 * alpha)))
        painter.drawText(t_rect.translated(0, 1.2), Qt.AlignLeft | Qt.AlignVCenter, elided_t)
        painter.setPen(QColor(255, 255, 255, title_a))
        painter.drawText(t_rect, Qt.AlignLeft | Qt.AlignVCenter, elided_t)

        painter.setFont(sub_font)
        painter.setPen(QColor(0, 0, 0, int(165 * alpha)))
        painter.drawText(s_rect.translated(0, 1.0), Qt.AlignLeft | Qt.AlignVCenter, elided_s)
        painter.setPen(QColor(238, 246, 255, sub_a))
        painter.drawText(s_rect, Qt.AlignLeft | Qt.AlignVCenter, elided_s)

        if self._state.has_session:
            viz_alpha = max(0.0, 1.0 - self._ctrl_alpha * 1.4) * alpha
            if viz_alpha > 0.02:
                bar_x0 = self.width() - 34.0
                base_y = self.COMPACT_H / 2.0 + 9.0
                for idx in range(4):
                    if self._state.is_playing:
                        wave = 0.5 + 0.5 * math.sin(self._viz_phase + idx * 1.35)
                        bh = 5.0 + wave * 13.0
                    else:
                        bh = 5.0 + (idx % 2) * 2.5
                    bx = bar_x0 + idx * 5.2
                    bar_col = QColor(a1 if idx % 2 == 0 else a2)
                    bar_col.setAlpha(max(0, min(255, int((215 if self._state.is_playing else 120) * viz_alpha))))
                    painter.setBrush(bar_col)
                    painter.setPen(Qt.NoPen)
                    painter.drawRoundedRect(QRectF(bx, base_y - bh, 2.8, bh), 1.4, 1.4)

            ctrl_a = self._ctrl_alpha * alpha
            if ctrl_a > 0.02:
                self._draw_transport_icon(
                    painter, self._btn_prev, "prev", ctrl_a,
                    self._hover_btn == "prev", self._pressed_btn == "prev",
                )
                self._draw_transport_icon(
                    painter, self._btn_play, "play", ctrl_a,
                    self._hover_btn == "play", self._pressed_btn == "play",
                )
                self._draw_transport_icon(
                    painter, self._btn_next, "next", ctrl_a,
                    self._hover_btn == "next", self._pressed_btn == "next",
                )

            if live_prog >= 0.0:
                px1 = 14.0
                pw = (self.width() - 28.0) * max(0.0, min(1.0, live_prog))
                py = float(self.height() - 3.0)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(255, 255, 255, int(24 * alpha)))
                painter.drawRoundedRect(QRectF(px1, py, self.width() - 28.0, 2.0), 1.0, 1.0)
                if pw > 1.0:
                    pgrad = QLinearGradient(px1, py, px1 + max(20.0, pw), py)
                    p1 = QColor(a1); p1.setAlpha(int(240 * alpha))
                    p2 = QColor(a2); p2.setAlpha(int(240 * alpha))
                    pgrad.setColorAt(0.0, p1)
                    pgrad.setColorAt(1.0, p2)
                    painter.setBrush(pgrad)
                    painter.drawRoundedRect(QRectF(px1, py, pw, 2.0), 1.0, 1.0)

        painter.restore()

    def _draw_expanded_content(
        self,
        painter: QPainter,
        alpha: float,
        a1: QColor,
        a2: QColor,
        pos_s: float,
        dur_s: float,
        live_prog: float,
    ):
        if alpha <= 0.01:
            return
        painter.save()
        rects = self._expanded_rects()

        # 1. Top-right collapse button
        self._draw_collapse_button(
            painter, rects["collapse"], alpha,
            self._hover_btn == "collapse", self._pressed_btn == "collapse",
        )

        # 2. Source badge pill + mini live equalizer
        src_rect = rects["source"]
        src_txt = self._state.app_label if self._state.has_session else "系统媒体"
        if self._state.has_session and len(self._state.sources) > 1:
            src_txt = f"{src_txt} · {len(self._state.sources)}源 ⇄"
        src_font = make_apple_font(11, QFont.DemiBold, 0.2)
        fm_src = QFontMetrics(src_font)
        pill_w = min(src_rect.width(), float(fm_src.horizontalAdvance(src_txt)) + (36.0 if self._state.has_session else 20.0))
        pill_rect = QRectF(src_rect.left(), src_rect.top(), pill_w, src_rect.height())

        pill_bg = QColor(a1)
        pill_bg.setAlpha(int((55 if self._hover_btn == "source" else 36) * alpha))
        pill_bd = QColor(a1).lighter(120)
        pill_bd.setAlpha(int((130 if self._hover_btn == "source" else 80) * alpha))
        painter.setBrush(pill_bg)
        painter.setPen(QPen(pill_bd, 0.9))
        painter.drawRoundedRect(pill_rect, 11.0, 11.0)

        text_left = pill_rect.left() + 10.0
        if self._state.has_session:
            for idx in range(3):
                if self._state.is_playing:
                    wave = 0.5 + 0.5 * math.sin(self._viz_phase + idx * 1.45)
                    bh = 3.5 + wave * 7.0
                else:
                    bh = 3.5 + (idx % 2) * 1.8
                bx = text_left + idx * 3.8
                by = pill_rect.center().y() + 4.8 - bh
                bc = QColor(a1 if idx % 2 == 0 else a2)
                bc.setAlpha(int(235 * alpha))
                painter.setBrush(bc)
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(QRectF(bx, by, 2.2, bh), 1.1, 1.1)
            text_left += 15.0

        painter.setFont(src_font)
        src_text_rect = QRectF(text_left, pill_rect.top(), max(10.0, pill_rect.right() - text_left - 8.0), pill_rect.height())
        src_elided = fm_src.elidedText(src_txt, Qt.ElideRight, int(max(10.0, pill_rect.width() - 18.0)))
        painter.setPen(QColor(0, 0, 0, int(145 * alpha)))
        painter.drawText(src_text_rect.translated(0, 0.8), Qt.AlignLeft | Qt.AlignVCenter, src_elided)
        painter.setPen(QColor(250, 252, 255, int(248 * alpha)))
        painter.drawText(src_text_rect, Qt.AlignLeft | Qt.AlignVCenter, src_elided)

        # 3. Track Title + Artist / Album
        info_x = 118.0
        info_w = max(80.0, self.width() - info_x - 18.0)
        title_font = make_apple_font(16, QFont.Bold, 0.15)
        artist_font = make_apple_font(13, QFont.Medium, 0.05)
        album_font = make_apple_font(11, QFont.Normal, 0.05)

        if self._state.has_session:
            title_txt = self._state.title or "正在播放"
            artist_txt = self._state.artist or self._state.app_label
            album_txt = self._state.album
        else:
            title_txt = "等待媒体播放"
            artist_txt = "打开网易云 / Apple Music / Spotify / 浏览器"
            album_txt = "可点击左侧封面或右上角收起胶囊"

        fm_t = QFontMetrics(title_font)
        fm_a = QFontMetrics(artist_font)
        fm_al = QFontMetrics(album_font)

        t_rect = QRectF(info_x, 45.0, info_w, 24.0)
        a_rect = QRectF(info_x, 70.0, info_w, 19.0)
        al_rect = QRectF(info_x, 89.0, info_w, 16.0)

        painter.setFont(title_font)
        painter.setPen(QColor(0, 0, 0, int(185 * alpha)))
        painter.drawText(t_rect.translated(0, 1.2), Qt.AlignLeft | Qt.AlignVCenter, fm_t.elidedText(title_txt, Qt.ElideRight, int(info_w)))
        painter.setPen(QColor(255, 255, 255, int(252 * alpha)))
        painter.drawText(t_rect, Qt.AlignLeft | Qt.AlignVCenter, fm_t.elidedText(title_txt, Qt.ElideRight, int(info_w)))

        painter.setFont(artist_font)
        painter.setPen(QColor(0, 0, 0, int(160 * alpha)))
        painter.drawText(a_rect.translated(0, 1.0), Qt.AlignLeft | Qt.AlignVCenter, fm_a.elidedText(artist_txt, Qt.ElideRight, int(info_w)))
        painter.setPen(QColor(232, 244, 255, int(225 * alpha)))
        painter.drawText(a_rect, Qt.AlignLeft | Qt.AlignVCenter, fm_a.elidedText(artist_txt, Qt.ElideRight, int(info_w)))

        if album_txt:
            painter.setFont(album_font)
            painter.setPen(QColor(220, 234, 250, int(198 * alpha)))
            painter.drawText(al_rect, Qt.AlignLeft | Qt.AlignVCenter, fm_al.elidedText(album_txt, Qt.ElideRight, int(info_w)))

        # 4. Seekable progress bar + timestamps (or ambient aurora waveform when timeline unavailable)
        seek_track = rects["seek_track"]
        has_timeline = self._state.has_session and dur_s > 1.0 and live_prog >= 0.0
        if has_timeline:
            seek_active = self._scrubbing_seek or (self._hover_btn == "seek_bar")
            self._draw_slider(
                painter, seek_track, live_prog, alpha, a1, a2,
                active=seek_active, enabled=True,
            )

            time_font = make_apple_font(11, QFont.Medium, 0.2)
            painter.setFont(time_font)
            painter.setPen(QColor(220, 232, 248, int(200 * alpha)))
            pos_str = format_duration(pos_s)
            dur_str = format_duration(dur_s)
            painter.drawText(QRectF(seek_track.left(), 130.0, 70.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, pos_str)
            painter.drawText(QRectF(seek_track.right() - 70.0, 130.0, 70.0, 16.0), Qt.AlignRight | Qt.AlignVCenter, dur_str)
        else:
            self._draw_ambient_waveform(
                painter,
                QRectF(seek_track.left(), 114.0, seek_track.width(), 28.0),
                alpha,
                a1,
                a2,
            )

        # 5. Centered large transport controls
        ctrl_enabled_alpha = alpha * (1.0 if self._state.has_session else 0.35)
        self._draw_transport_icon(
            painter, rects["prev"], "prev", ctrl_enabled_alpha,
            self._hover_btn == "prev", self._pressed_btn == "prev", large=True,
        )
        self._draw_transport_icon(
            painter, rects["play"], "play", ctrl_enabled_alpha,
            self._hover_btn == "play", self._pressed_btn == "play", large=True,
        )
        self._draw_transport_icon(
            painter, rects["next"], "next", ctrl_enabled_alpha,
            self._hover_btn == "next", self._pressed_btn == "next", large=True,
        )

        # 6. Bottom system volume bar + mute toggle + percentage
        self._draw_speaker_icon(painter, rects["mute"], alpha, self._hover_btn == "mute")
        vol_active = self._scrubbing_vol or self._hover_btn == "vol_bar"
        display_vol = 0.0 if self._muted else self._volume
        self._draw_slider(
            painter, rects["vol_track"], display_vol, alpha, a1, a2,
            active=vol_active, enabled=True,
        )
        vol_font = make_apple_font(11, QFont.Medium, 0.1)
        painter.setFont(vol_font)
        painter.setPen(QColor(226, 238, 252, int(205 * alpha)))
        vol_label = "静音" if self._muted else f"{int(round(self._volume * 100))}%"
        painter.drawText(rects["vol_text"], Qt.AlignRight | Qt.AlignVCenter, vol_label)

        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.setClipPath(clip_path)

        t_c = max(0.0, min(1.0, self._expand_t))
        a1 = self._aura_c1
        a2 = self._aura_c2

        # 1. Album-cover adaptive aurora backlight glow + subtle dark readability scrim
        if self._state.has_session:
            glow_cx = 42.0 + 22.0 * t_c
            glow_cy = (self.COMPACT_H / 2.0) + (34.0 * t_c)
            glow_r = 175.0 + 145.0 * t_c
            glow_l = QRadialGradient(QPointF(glow_cx, glow_cy), glow_r)
            g1 = QColor(a1); g1.setAlpha(int((78 if self._state.is_playing else 46) + 20 * t_c))
            g2 = QColor(a2); g2.setAlpha(int((30 if self._state.is_playing else 16) + 18 * t_c))
            g3 = QColor(a2); g3.setAlpha(0)
            glow_l.setColorAt(0.0, g1)
            glow_l.setColorAt(0.55, g2)
            glow_l.setColorAt(1.0, g3)
            painter.fillPath(clip_path, glow_l)

            if t_c > 0.05:
                glow_r2 = QRadialGradient(QPointF(self.width() - 36.0, self.height() - 36.0), 190.0)
                rg1 = QColor(a2); rg1.setAlpha(int(42 * t_c))
                rg2 = QColor(a1); rg2.setAlpha(0)
                glow_r2.setColorAt(0.0, rg1)
                glow_r2.setColorAt(1.0, rg2)
                painter.fillPath(clip_path, glow_r2)

            # Subtle dark glass scrim behind text so typography stays crisp over any cover/wallpaper/clock
            scrim = QLinearGradient(62.0, 0.0, float(self.width()), float(self.height()) * t_c)
            scrim.setColorAt(0.0, QColor(6, 10, 22, min(225, int(62 + 110 * t_c))))
            scrim.setColorAt(1.0, QColor(6, 10, 22, min(225, int(92 + 112 * t_c))))
            painter.fillPath(clip_path, scrim)

            # Tinted adaptive accent rim over base border
            rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
            r1 = QColor(a1); r1.setAlpha(min(255, int(120 + 95 * self._border_glow + 20 * t_c)))
            r2 = QColor(a2); r2.setAlpha(min(255, int(95 + 85 * self._border_glow + 20 * t_c)))
            rim.setColorAt(0.0, r1)
            rim.setColorAt(1.0, r2)
            painter.setPen(QPen(QBrush(rim), 1.15))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(clip_path)
        elif t_c > 0.01:
            scrim = QLinearGradient(0.0, 0.0, float(self.width()), float(self.height()))
            scrim.setColorAt(0.0, QColor(6, 10, 22, min(225, int(110 * t_c))))
            scrim.setColorAt(1.0, QColor(6, 10, 22, min(225, int(135 * t_c))))
            painter.fillPath(clip_path, scrim)

        # 2. Shared-element morphing Album Cover Art (50x50 -> 86x86)
        art_x = 12.0 + (18.0 - 12.0) * t_c
        art_y = 12.0 + (16.0 - 12.0) * t_c
        art_s = 50.0 + (86.0 - 50.0) * t_c
        art_r = 11.0 + (16.0 - 11.0) * t_c
        art_rect = QRectF(art_x, art_y, art_s, art_s)
        art_path = QPainterPath()
        art_path.addRoundedRect(art_rect, art_r, art_r)

        if not self._cover_pm.isNull():
            halo_c = QColor(a1); halo_c.setAlpha(min(255, int(65 + 35 * t_c)))
            painter.setPen(QPen(halo_c, 3.0 + 1.5 * t_c))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(art_path)

            painter.save()
            painter.setClipPath(art_path)
            target_px = max(1, int(round(art_s * 2)))
            cache_key = (self._cover_key, target_px)
            if self._scaled_cover_key == cache_key and not self._scaled_cover_pm.isNull():
                scaled = self._scaled_cover_pm
            else:
                scaled = self._cover_pm.scaled(
                    target_px,
                    target_px,
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation,
                )
                self._scaled_cover_key = cache_key
                self._scaled_cover_pm = scaled
            sx = (scaled.width() - target_px) / 2.0
            sy = (scaled.height() - target_px) / 2.0
            src = QRectF(max(0.0, sx), max(0.0, sy), float(target_px), float(target_px))
            painter.drawPixmap(art_rect, scaled, src)
            painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, int(55 + 25 * t_c)), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(art_path)
        else:
            bg = QLinearGradient(art_rect.topLeft(), art_rect.bottomRight())
            p1 = QColor(a1); p1.setAlpha(60)
            p2 = QColor(a2); p2.setAlpha(48)
            bg.setColorAt(0.0, p1)
            bg.setColorAt(1.0, p2)
            painter.fillPath(art_path, bg)
            painter.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
            painter.drawPath(art_path)
            painter.setFont(make_apple_font(int(round(20 + 10 * t_c)), QFont.Medium))
            painter.setPen(QColor(255, 255, 255, 210 if self._state.has_session else 135))
            painter.drawText(art_rect, Qt.AlignCenter, "♫")

        # 3. Cross-fade compact content <-> expanded Dynamic Island content
        pos_s, dur_s, live_prog = self._live_position_and_progress()
        compact_alpha = max(0.0, min(1.0, 1.0 - t_c * 2.2))
        expanded_alpha = max(0.0, min(1.0, (t_c - 0.35) / 0.65))

        if compact_alpha > 0.01:
            self._draw_compact_content(painter, compact_alpha, a1, a2, pos_s, dur_s, live_prog)
        if expanded_alpha > 0.01:
            self._draw_expanded_content(painter, expanded_alpha, a1, a2, pos_s, dur_s, live_prog)
