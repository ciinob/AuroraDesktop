# -*- coding: utf-8 -*-
"""Aurora Multi-Monitor Local Wallpaper Engine (Static + Hardware-Accelerated Video).

Features:
  - External `Wallpapers/` directory with live QFileSystemWatcher scanning (zero network requests)
  - Supports static images (.jpg/.jpeg/.png/.webp/.bmp) and videos (.mp4/.webm/.mov/.mkv/.m4v/.wmv/.avi)
  - Per-monitor independent wallpaper assignment with mixed-DPI physical coordinate accuracy
  - Compatible with Windows 11 26H2 / 24H2 ("Raised Desktop") and Windows 10 / 11 23H2 WorkerW hierarchy
  - Hardware-accelerated looping video via PySide6.QtMultimedia, zero-CPU static rendering
  - Automatic per-monitor pause when fullscreen or maximized windows occlude that screen
  - Global mute & volume control + optional auto-mute when other apps play audio
  - Configurable sequential/random slideshow across static, video, or mixed wallpapers
  - Async disk-cached 16:9 thumbnail generator for instant Settings UI previews
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import random
import shutil
import time
from typing import Callable

from PySide6.QtCore import (
    QFileSystemWatcher,
    QObject,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QImage, QImageReader, QLinearGradient, QPainter, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QWidget

from live_scene_renderer import AuroraLiveSceneSurface, load_scene_metadata
from paths import WALLPAPERS_DIR, WALLPAPER_THUMB_DIR
from win32_utils import (
    attach_window_to_wallpaper_layer,
    detach_window_from_wallpaper_layer,
    get_physical_monitors,
    is_monitor_occluded,
    refresh_desktop_wallpaper_surface,
)

STATIC_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".wmv", ".m4v"}
ALL_WALLPAPER_EXTS = STATIC_EXTS | VIDEO_EXTS

THUMB_W = 320
THUMB_H = 180

DEFAULT_WALLPAPER_CFG: dict = {
    "enabled": True,
    "monitors": {},  # monitor_key -> rel_path under Wallpapers/ ("" means system default)
    "fit_mode": "fill",  # "fill" | "contain"
    "muted": True,
    "volume": 35,  # 0..100
    "pause_on_fullscreen": True,
    "pause_on_maximized": True,
    "pause_all_on_fullscreen": False,
    "mute_on_other_audio": True,
    "slideshow": {
        "enabled": False,
        "interval_min": 15,
        "mode": "sequential",  # "sequential" | "random"
        "scope": "all",  # "all" | "static" | "video"
    },
}


def normalize_wallpaper_cfg(raw: dict | None) -> dict:
    """Return a validated, backwards-compatible wallpaper configuration dictionary."""
    src = raw if isinstance(raw, dict) else {}
    raw_mon = src.get("monitors")
    monitors: dict[str, str] = {}
    if isinstance(raw_mon, dict):
        for k, v in raw_mon.items():
            ks = str(k).strip()
            vs = str(v or "").strip().replace("\\", "/")
            if ks:
                monitors[ks] = vs

    fit_mode = str(src.get("fit_mode", "fill")).lower()
    if fit_mode not in ("fill", "contain"):
        fit_mode = "fill"

    try:
        volume = max(0, min(100, int(src.get("volume", 35))))
    except (TypeError, ValueError):
        volume = 35

    raw_ss = src.get("slideshow") if isinstance(src.get("slideshow"), dict) else {}
    try:
        interval_min = max(1, min(1440, int(raw_ss.get("interval_min", 15))))
    except (TypeError, ValueError):
        interval_min = 15
    ss_mode = str(raw_ss.get("mode", "sequential")).lower()
    if ss_mode not in ("sequential", "random"):
        ss_mode = "sequential"
    ss_scope = str(raw_ss.get("scope", "all")).lower()
    if ss_scope not in ("all", "static", "video"):
        ss_scope = "all"

    return {
        "enabled": bool(src.get("enabled", True)),
        "monitors": monitors,
        "fit_mode": fit_mode,
        "muted": bool(src.get("muted", True)),
        "volume": volume,
        "pause_on_fullscreen": bool(src.get("pause_on_fullscreen", True)),
        "pause_on_maximized": bool(src.get("pause_on_maximized", True)),
        "pause_all_on_fullscreen": bool(src.get("pause_all_on_fullscreen", False)),
        "mute_on_other_audio": bool(src.get("mute_on_other_audio", True)),
        "slideshow": {
            "enabled": bool(raw_ss.get("enabled", False)),
            "interval_min": interval_min,
            "mode": ss_mode,
            "scope": ss_scope,
        },
    }


@dataclass(frozen=True)
class WallpaperItem:
    rel_path: str  # POSIX relative path under Wallpapers/
    abs_path: Path
    name: str
    kind: str  # "scene" | "static" | "video"
    ext: str
    size_bytes: int
    mtime: float

    @property
    def is_video(self) -> bool:
        return self.kind == "video"

    @property
    def is_scene(self) -> bool:
        return self.kind == "scene"

    @property
    def is_live(self) -> bool:
        return self.kind in ("video", "scene")


def classify_wallpaper_ext(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in STATIC_EXTS:
        return "static"
    if ext in VIDEO_EXTS:
        return "video"
    return None


def scan_wallpapers_dir(root: Path | None = None) -> list[WallpaperItem]:
    """Scan `Wallpapers/` (root + immediate subdirectories) for supported static/video wallpapers."""
    base = Path(root) if root is not None else WALLPAPERS_DIR
    if not base.exists():
        return []

    items: list[WallpaperItem] = []

    def _collect_dir(d: Path, depth: int):
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for p in entries:
            if p.name.startswith(".") or p.name.startswith("_"):
                continue
            if p.is_dir():
                if p.suffix.lower() == ".aurorascene":
                    meta = load_scene_metadata(p)
                    if meta is not None:
                        try:
                            total_sz = sum(f.stat().st_size for f in p.iterdir() if f.is_file())
                            st = (p / "scene.json").stat()
                            items.append(
                                WallpaperItem(
                                    rel_path=p.relative_to(base).as_posix(),
                                    abs_path=p,
                                    name=meta["name"],
                                    kind="scene",
                                    ext="scene",
                                    size_bytes=int(total_sz),
                                    mtime=float(st.st_mtime),
                                )
                            )
                        except OSError:
                            pass
                    continue
                if depth < 1:
                    _collect_dir(p, depth + 1)
                continue
            if not p.is_file():
                continue
            kind = classify_wallpaper_ext(p)
            if kind is None:
                continue
            try:
                st = p.stat()
                rel = p.relative_to(base).as_posix()
                items.append(
                    WallpaperItem(
                        rel_path=rel,
                        abs_path=p,
                        name=p.stem,
                        kind=kind,
                        ext=p.suffix.lower().lstrip("."),
                        size_bytes=int(st.st_size),
                        mtime=float(st.st_mtime),
                    )
                )
            except OSError:
                continue

    _collect_dir(base, 0)
    # Native GPU scenes first, then videos, then static images
    _order = {"scene": 0, "video": 1, "static": 2}
    items.sort(key=lambda it: (_order.get(it.kind, 9), it.name.lower(), it.rel_path.lower()))
    return items


def pick_next_slideshow_item(
    items: list[WallpaperItem],
    current_rel: str,
    mode: str = "sequential",
    scope: str = "all",
    rng: random.Random | None = None,
) -> WallpaperItem | None:
    """Pure selection helper for wallpaper slideshow scheduling."""
    if scope == "static":
        pool = [it for it in items if not it.is_live]
    elif scope == "video":
        pool = [it for it in items if it.is_live]
    else:
        pool = list(items)

    if not pool:
        return None
    if len(pool) == 1:
        return pool[0]

    cur_norm = (current_rel or "").replace("\\", "/").lower()
    if mode == "random":
        candidates = [it for it in pool if it.rel_path.lower() != cur_norm]
        chooser = rng if rng is not None else random
        return chooser.choice(candidates or pool)

    # Sequential
    idx = -1
    for i, it in enumerate(pool):
        if it.rel_path.lower() == cur_norm:
            idx = i
            break
    return pool[(idx + 1) % len(pool)]


def _thumb_cache_path(item: WallpaperItem, cache_dir: Path | None = None) -> Path:
    cdir = cache_dir if cache_dir is not None else WALLPAPER_THUMB_DIR
    sig = f"{item.rel_path}|{item.size_bytes}|{int(item.mtime)}"
    digest = hashlib.sha1(sig.encode("utf-8", errors="ignore")).hexdigest()[:20]
    return cdir / f"{digest}.jpg"


def _crop_center_thumbnail(img: QImage, w: int = THUMB_W, h: int = THUMB_H) -> QImage:
    if img.isNull():
        return QImage()
    scaled = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - w) // 2)
    y = max(0, (scaled.height() - h) // 2)
    return scaled.copy(x, y, min(w, scaled.width()), min(h, scaled.height()))


def make_placeholder_thumbnail(item: WallpaperItem, w: int = THUMB_W, h: int = THUMB_H) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    grad = QLinearGradient(0, 0, w, h)
    if item.is_video:
        grad.setColorAt(0.0, QColor(24, 34, 62))
        grad.setColorAt(1.0, QColor(45, 28, 74))
    else:
        grad.setColorAt(0.0, QColor(18, 36, 52))
        grad.setColorAt(1.0, QColor(22, 46, 58))
    p.fillRect(0, 0, w, h, grad)
    p.setPen(QColor(226, 232, 240, 210))
    label = f"🎬 {item.ext.upper()}" if item.is_video else f"🖼️ {item.ext.upper()}"
    p.drawText(QRect(0, 0, w, h), Qt.AlignCenter, label)
    p.end()
    return pm


class WallpaperThumbnailGenerator(QObject):
    """Disk-cached thumbnail provider with sequential, low-RAM video frame extraction."""

    thumbnailReady = Signal(str)  # rel_path

    def __init__(self, cache_dir: Path | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else WALLPAPER_THUMB_DIR
        self._queue: list[WallpaperItem] = []
        self._queued_keys: set[str] = set()
        self._active_item: WallpaperItem | None = None
        self._player: QMediaPlayer | None = None
        self._sink: QVideoSink | None = None
        self._grabbed = False
        self._seeked = False
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(4500)
        self._timeout.timeout.connect(self._finish_current_video)

    def get_thumbnail(self, item: WallpaperItem) -> QPixmap:
        """Return cached thumbnail immediately if available; otherwise generate or enqueue."""
        cpath = _thumb_cache_path(item, self.cache_dir)
        if cpath.exists():
            pm = QPixmap(str(cpath))
            if not pm.isNull():
                return pm

        if item.is_scene:
            src_img = item.abs_path / "preview.jpg"
            if not src_img.exists():
                src_img = item.abs_path / "bg.png"
            if src_img.exists():
                pm = self._generate_static_thumb_from_path(src_img, cpath)
                if not pm.isNull():
                    return pm
            return make_placeholder_thumbnail(item)

        if not item.is_video:
            pm = self._generate_static_thumb_from_path(item.abs_path, cpath)
            if not pm.isNull():
                return pm
            return make_placeholder_thumbnail(item)

        if item.rel_path not in self._queued_keys:
            self._queued_keys.add(item.rel_path)
            self._queue.append(item)
            if self._active_item is None:
                QTimer.singleShot(20, self._pump_video_queue)
        return make_placeholder_thumbnail(item)

    def _generate_static_thumb_from_path(self, src_path: Path, cpath: Path) -> QPixmap:
        try:
            reader = QImageReader(str(src_path))
            reader.setAutoTransform(True)
            orig = reader.size()
            if orig.isValid() and orig.width() > 0 and orig.height() > 0:
                scaled = orig.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatioByExpanding)
                reader.setScaledSize(scaled)
            img = reader.read()
            if img.isNull():
                return QPixmap()
            thumb = _crop_center_thumbnail(img)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            thumb.save(str(cpath), "JPG", 86)
            return QPixmap.fromImage(thumb)
        except Exception:
            return QPixmap()

    def _pump_video_queue(self):
        if self._active_item is not None or not self._queue:
            return
        item = self._queue.pop(0)
        self._queued_keys.discard(item.rel_path)
        cpath = _thumb_cache_path(item, self.cache_dir)
        if cpath.exists() or not item.abs_path.exists():
            self.thumbnailReady.emit(item.rel_path)
            QTimer.singleShot(0, self._pump_video_queue)
            return

        self._active_item = item
        self._grabbed = False
        self._seeked = False
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._sink = QVideoSink(self)
            self._player.setVideoSink(self._sink)
            self._sink.videoFrameChanged.connect(self._on_video_frame)
            self._player.mediaStatusChanged.connect(self._on_media_status)
            self._player.errorOccurred.connect(lambda *_args: self._finish_current_video())

        self._timeout.start()
        self._player.setSource(QUrl.fromLocalFile(str(item.abs_path)))
        self._player.play()

    def _on_media_status(self, status):
        if self._active_item is None or self._player is None:
            return
        if status == QMediaPlayer.MediaStatus.LoadedMedia and not self._seeked:
            dur = int(self._player.duration())
            if dur > 1200:
                self._seeked = True
                self._player.setPosition(min(800, dur // 5))
        elif status in (
            QMediaPlayer.MediaStatus.InvalidMedia,
            QMediaPlayer.MediaStatus.EndOfMedia,
        ):
            self._finish_current_video()

    def _on_video_frame(self, frame):
        if self._grabbed or self._active_item is None:
            return
        if frame is None or not frame.isValid():
            return
        try:
            img = frame.toImage()
            if img.isNull():
                return
            self._grabbed = True
            thumb = _crop_center_thumbnail(img)
            cpath = _thumb_cache_path(self._active_item, self.cache_dir)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            thumb.save(str(cpath), "JPG", 86)
            rel = self._active_item.rel_path
            self._finish_current_video()
            self.thumbnailReady.emit(rel)
        except Exception:
            self._finish_current_video()

    def _finish_current_video(self):
        self._timeout.stop()
        self._active_item = None
        if self._player is not None:
            try:
                self._player.stop()
                self._player.setSource(QUrl())
            except Exception:
                pass
        if self._queue:
            QTimer.singleShot(25, self._pump_video_queue)
        else:
            self._release_player()

    def _release_player(self):
        if self._player is not None:
            try:
                self._player.stop()
                self._player.setVideoSink(None)
                self._player.deleteLater()
            except Exception:
                pass
            self._player = None
        if self._sink is not None:
            try:
                self._sink.deleteLater()
            except Exception:
                pass
            self._sink = None

    def shutdown(self):
        self._queue.clear()
        self._queued_keys.clear()
        self._active_item = None
        self._timeout.stop()
        self._release_player()


class _MonitorWallpaperSurface(QWidget):
    """Per-monitor single-HWND wallpaper surface embedded behind desktop icons.

    Uses QMediaPlayer + QVideoSink directly into paintEvent (no nested native QVideoWidget HWND),
    avoiding Win11 24H2/26H2 child-HWND zero-size and DirectComposition layering glitches while
    keeping the last decoded frame frozen on screen when auto-paused.
    """

    def __init__(self, monitor_key: str, phys_rect: tuple[int, int, int, int], fit_mode: str = "fill"):
        super().__init__(None)
        self.monitor_key = monitor_key
        self.phys_rect = phys_rect
        self.fit_mode = fit_mode
        self._mode: str = "none"  # "none" | "static" | "video"
        self._source_path: Path | None = None
        self._static_pixmap: QPixmap = QPixmap()
        self._scaled_pixmap: QPixmap = QPixmap()
        self._scaled_cache_key: tuple[int, int, str] | None = None

        self._video_img: QImage = QImage()
        self._sink: QVideoSink | None = None
        self._player: QMediaPlayer | None = None
        self._audio: QAudioOutput | None = None
        self._muted: bool = True
        self._volume: int = 35
        self._paused_by_occlusion: bool = False
        self._paused_by_user: bool = False
        self._has_first_frame: bool = False
        self._attached: bool = False

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def _ensure_attached(self) -> bool:
        # Ensure Qt widget geometry is non-zero before Win32 SetWindowPos sets exact physical rect
        pw = max(1, self.phys_rect[2] - self.phys_rect[0])
        ph = max(1, self.phys_rect[3] - self.phys_rect[1])
        if self.width() <= 1 or self.height() <= 1:
            self.resize(pw, ph)
        if not self.isVisible():
            self.show()
        hwnd = int(self.winId())
        ok = attach_window_to_wallpaper_layer(hwnd, self.phys_rect)
        self._attached = ok
        return ok

    def update_geometry(self, phys_rect: tuple[int, int, int, int]):
        self.phys_rect = phys_rect
        self._scaled_cache_key = None
        if self._mode != "none":
            self._ensure_attached()
            self.update()

    def set_fit_mode(self, fit_mode: str):
        if fit_mode not in ("fill", "contain"):
            return
        self.fit_mode = fit_mode
        self._scaled_cache_key = None
        if self._mode != "none":
            self.update()

    def set_audio(self, muted: bool, volume: int):
        self._muted = bool(muted)
        self._volume = max(0, min(100, int(volume)))
        if self._audio is not None:
            self._audio.setMuted(self._muted)
            self._audio.setVolume(self._volume / 100.0)

    def set_static_image(self, path: Path) -> bool:
        if self._mode == "static" and self._source_path == path and not self._static_pixmap.isNull():
            self._ensure_attached()
            return True

        self._teardown_video()
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        pw = max(1, self.phys_rect[2] - self.phys_rect[0])
        ph = max(1, self.phys_rect[3] - self.phys_rect[1])
        orig = reader.size()
        if orig.isValid() and (orig.width() > pw * 1.25 or orig.height() > ph * 1.25):
            reader.setScaledSize(orig.scaled(pw, ph, Qt.KeepAspectRatioByExpanding))
        img = reader.read()
        if img.isNull():
            return False

        self._static_pixmap = QPixmap.fromImage(img)
        self._scaled_pixmap = QPixmap()
        self._scaled_cache_key = None
        self._source_path = path
        self._mode = "static"
        self._ensure_attached()
        self.update()
        return True

    def set_video(self, path: Path, paused_by_user: bool = False, paused_by_occlusion: bool = False) -> bool:
        self._paused_by_user = bool(paused_by_user)
        self._paused_by_occlusion = bool(paused_by_occlusion)
        if self._mode == "video" and self._source_path == path and self._player is not None:
            self._ensure_attached()
            self._sync_playback_state()
            return True

        self._static_pixmap = QPixmap()
        self._scaled_pixmap = QPixmap()
        self._scaled_cache_key = None
        self._video_img = QImage()
        self._has_first_frame = False

        if self._player is None:
            self._player = QMediaPlayer(self)
            self._audio = QAudioOutput(self)
            self._sink = QVideoSink(self)
            self._audio.setMuted(self._muted)
            self._audio.setVolume(self._volume / 100.0)
            self._player.setAudioOutput(self._audio)
            self._player.setVideoSink(self._sink)
            self._player.setLoops(QMediaPlayer.Loops.Infinite)
            self._sink.videoFrameChanged.connect(self._on_video_frame)
            self._player.mediaStatusChanged.connect(self._on_media_status)

        self._source_path = path
        self._mode = "video"
        self._ensure_attached()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        # Always start briefly so frame 1 is decoded and visible even if screen is currently occluded
        self._player.play()
        return True

    def _on_video_frame(self, frame):
        if frame is None or not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        self._video_img = img
        was_first = not self._has_first_frame
        self._has_first_frame = True
        self.update()
        if was_first and (self._paused_by_user or self._paused_by_occlusion):
            self._sync_playback_state()

    def _on_media_status(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._player is not None:
            if not self._paused_by_user and not self._paused_by_occlusion:
                self._player.setPosition(0)
                self._player.play()

    def set_paused_flags(self, paused_by_user: bool | None = None, paused_by_occlusion: bool | None = None):
        if paused_by_user is not None:
            self._paused_by_user = bool(paused_by_user)
        if paused_by_occlusion is not None:
            self._paused_by_occlusion = bool(paused_by_occlusion)
        self._sync_playback_state()

    def _sync_playback_state(self):
        if self._mode != "video" or self._player is None:
            return
        should_pause = (self._paused_by_user or self._paused_by_occlusion) and self._has_first_frame
        st = self._player.playbackState()
        if should_pause:
            if st == QMediaPlayer.PlaybackState.PlayingState:
                self._player.pause()
        else:
            if st != QMediaPlayer.PlaybackState.PlayingState:
                self._player.play()

    def is_video_active(self) -> bool:
        return self._mode == "video" and self._player is not None

    def is_playing(self) -> bool:
        return (
            self._mode == "video"
            and self._player is not None
            and self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        )

    def _teardown_video(self):
        self._video_img = QImage()
        self._has_first_frame = False
        if self._player is not None:
            try:
                self._player.stop()
                self._player.setSource(QUrl())
                self._player.setVideoSink(None)
                self._player.setAudioOutput(None)
                self._player.deleteLater()
            except Exception:
                pass
            self._player = None
        if self._sink is not None:
            try:
                self._sink.deleteLater()
            except Exception:
                pass
            self._sink = None
        if self._audio is not None:
            try:
                self._audio.deleteLater()
            except Exception:
                pass
            self._audio = None

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)

        if self._mode == "video" and not self._video_img.isNull():
            iw, ih = float(self._video_img.width()), float(self._video_img.height())
            if iw > 0 and ih > 0:
                if self.fit_mode == "contain":
                    scale = min(w / iw, h / ih)
                    dw, dh = iw * scale, ih * scale
                    dx, dy = (w - dw) * 0.5, (h - dh) * 0.5
                    p.setRenderHint(QPainter.SmoothPixmapTransform, abs(scale - 1.0) > 0.02)
                    p.drawImage(QRectF(dx, dy, dw, dh), self._video_img)
                else:
                    # "fill": center-crop source rect to match widget aspect ratio cleanly
                    target_ratio = w / float(h)
                    src_ratio = iw / ih
                    if abs(src_ratio - target_ratio) < 0.01:
                        src_rect = QRectF(0.0, 0.0, iw, ih)
                    elif src_ratio > target_ratio:
                        crop_w = ih * target_ratio
                        src_rect = QRectF((iw - crop_w) * 0.5, 0.0, crop_w, ih)
                    else:
                        crop_h = iw / target_ratio
                        src_rect = QRectF(0.0, (ih - crop_h) * 0.5, iw, crop_h)
                    need_smooth = abs(src_rect.width() - w) > 2.0 or abs(src_rect.height() - h) > 2.0
                    p.setRenderHint(QPainter.SmoothPixmapTransform, need_smooth)
                    p.drawImage(QRectF(0.0, 0.0, float(w), float(h)), self._video_img, src_rect)
            p.end()
            return

        if self._mode == "static" and not self._static_pixmap.isNull():
            dpr = max(1.0, float(self.devicePixelRatioF()))
            tw = max(1, int(round(w * dpr)))
            th = max(1, int(round(h * dpr)))
            ck = (tw, th, self.fit_mode)
            if self._scaled_cache_key != ck or self._scaled_pixmap.isNull():
                aspect = Qt.KeepAspectRatioByExpanding if self.fit_mode == "fill" else Qt.KeepAspectRatio
                pm = self._static_pixmap.scaled(tw, th, aspect, Qt.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
                self._scaled_pixmap = pm
                self._scaled_cache_key = ck
            pw = self._scaled_pixmap.width() / dpr
            ph = self._scaled_pixmap.height() / dpr
            dx = int(round((w - pw) / 2.0))
            dy = int(round((h - ph) / 2.0))
            p.drawPixmap(dx, dy, self._scaled_pixmap)
        p.end()

    def detach_and_close(self):
        self._mode = "none"
        self._source_path = None
        self._static_pixmap = QPixmap()
        self._scaled_pixmap = QPixmap()
        self._teardown_video()
        if self._attached:
            detach_window_from_wallpaper_layer(int(self.winId()))
            self._attached = False
        self.hide()
        self.close()
        self.deleteLater()


class AuroraWallpaperEngine(QObject):
    """Coordinates multi-monitor local static/video wallpapers, slideshow, occlusion pause & thumbnails."""

    configChanged = Signal()
    libraryChanged = Signal()
    thumbnailReady = Signal(str)
    playbackStateChanged = Signal()

    def __init__(
        self,
        cfg: dict | None = None,
        own_hwnds_provider: Callable[[], set[int]] | None = None,
        other_audio_active_provider: Callable[[], bool] | None = None,
        wallpapers_dir: Path | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.wallpapers_dir = Path(wallpapers_dir) if wallpapers_dir is not None else WALLPAPERS_DIR
        self.wallpapers_dir.mkdir(parents=True, exist_ok=True)
        self.cfg = normalize_wallpaper_cfg(cfg)
        self._own_hwnds_provider = own_hwnds_provider
        self._other_audio_active_provider = other_audio_active_provider

        self._monitors: list[dict] = []
        self._surfaces: dict[str, _MonitorWallpaperSurface] = {}
        self._library: list[WallpaperItem] = []
        self._library_map: dict[str, WallpaperItem] = {}
        self._manual_paused: bool = False
        self._display_paused_until: float = 0.0
        self._shutting_down: bool = False

        self.thumbs = WallpaperThumbnailGenerator(parent=self)
        self.thumbs.thumbnailReady.connect(self.thumbnailReady)

        self._fs_watcher = QFileSystemWatcher(self)
        self._rescan_debounce = QTimer(self)
        self._rescan_debounce.setSingleShot(True)
        self._rescan_debounce.setInterval(350)
        self._rescan_debounce.timeout.connect(self._on_fs_changed)
        self._fs_watcher.directoryChanged.connect(lambda _: self._rescan_debounce.start())

        self._guard_timer = QTimer(self)
        self._guard_timer.setInterval(900)
        self._guard_timer.timeout.connect(self._check_occlusion_and_audio)

        self._slideshow_timer = QTimer(self)
        self._slideshow_timer.timeout.connect(self.advance_slideshow)

        self.rescan_library(emit_signal=False)
        self._sync_watcher()
        self.apply_all()
        self._sync_slideshow_timer()
        self._guard_timer.start()

    # ------------------------------------------------------------------
    # Library & Monitor Discovery
    # ------------------------------------------------------------------
    def _sync_watcher(self):
        existing = self._fs_watcher.directories()
        if existing:
            self._fs_watcher.removePaths(existing)
        watch_paths = [str(self.wallpapers_dir)]
        try:
            for sub in self.wallpapers_dir.iterdir():
                if sub.is_dir() and not sub.name.startswith("."):
                    watch_paths.append(str(sub))
        except OSError:
            pass
        self._fs_watcher.addPaths(watch_paths)

    def _on_fs_changed(self):
        self._sync_watcher()
        self.rescan_library(emit_signal=True)

    def rescan_library(self, emit_signal: bool = True) -> list[WallpaperItem]:
        self._library = scan_wallpapers_dir(self.wallpapers_dir)
        self._library_map = {it.rel_path.lower(): it for it in self._library}
        if emit_signal:
            self.libraryChanged.emit()
        return list(self._library)

    def get_library(self) -> list[WallpaperItem]:
        return list(self._library)

    def get_monitors(self, refresh: bool = True) -> list[dict]:
        if refresh or not self._monitors:
            self._monitors = get_physical_monitors()
        return list(self._monitors)

    def resolve_item(self, rel_path: str) -> WallpaperItem | None:
        if not rel_path:
            return None
        key = rel_path.replace("\\", "/").strip().lower()
        it = self._library_map.get(key)
        if it is not None and it.abs_path.exists():
            return it
        # Fallback: basename match in case a wallpaper was moved into a subfolder
        base = Path(key).name
        for cand in self._library:
            if cand.abs_path.name.lower() == base and cand.abs_path.exists():
                return cand
        return None

    def get_monitor_assignment(self, monitor_key: str) -> str:
        return str(self.cfg["monitors"].get(monitor_key, "") or "")

    # ------------------------------------------------------------------
    # Applying Wallpapers
    # ------------------------------------------------------------------
    def apply_all(self):
        if self._shutting_down:
            return
        monitors = self.get_monitors(refresh=True)
        if not self.cfg.get("enabled", True):
            self._clear_all_surfaces()
            refresh_desktop_wallpaper_surface()
            self.playbackStateChanged.emit()
            return

        active_keys = {m["key"] for m in monitors}
        # Remove surfaces for disconnected monitors
        for old_key in list(self._surfaces.keys()):
            if old_key not in active_keys:
                surf = self._surfaces.pop(old_key)
                surf.detach_and_close()

        fit_mode = self.cfg.get("fit_mode", "fill")
        muted = bool(self.cfg.get("muted", True))
        volume = int(self.cfg.get("volume", 35))

        for m in monitors:
            mkey = m["key"]
            rel = self.get_monitor_assignment(mkey)
            item = self.resolve_item(rel) if rel else None
            if item is None:
                if mkey in self._surfaces:
                    self._surfaces.pop(mkey).detach_and_close()
                    refresh_desktop_wallpaper_surface()
                continue

            surf = self._surfaces.get(mkey)
            want_scene = item.is_scene
            if surf is not None:
                is_scene_surf = isinstance(surf, AuroraLiveSceneSurface)
                if is_scene_surf != want_scene:
                    surf.detach_and_close()
                    surf = None
                    self._surfaces.pop(mkey, None)

            if surf is None:
                if want_scene:
                    surf = AuroraLiveSceneSurface(mkey, m["rect"], fit_mode=fit_mode)
                else:
                    surf = _MonitorWallpaperSurface(mkey, m["rect"], fit_mode=fit_mode)
                self._surfaces[mkey] = surf
            else:
                surf.set_fit_mode(fit_mode)
                surf.update_geometry(m["rect"])

            surf.set_audio(muted=muted, volume=volume)
            if want_scene:
                surf.set_scene(item.abs_path, paused_by_user=self._manual_paused)
            elif item.is_video:
                surf.set_video(item.abs_path, paused_by_user=self._manual_paused)
            else:
                surf.set_static_image(item.abs_path)

        self._check_occlusion_and_audio()
        self.playbackStateChanged.emit()

    def _clear_all_surfaces(self):
        for surf in list(self._surfaces.values()):
            surf.detach_and_close()
        self._surfaces.clear()

    def set_enabled(self, enabled: bool):
        val = bool(enabled)
        if self.cfg["enabled"] == val:
            return
        self.cfg["enabled"] = val
        self.apply_all()
        self._sync_slideshow_timer()
        self.configChanged.emit()

    def set_monitor_wallpaper(self, monitor_key: str, rel_path: str):
        norm = str(rel_path or "").replace("\\", "/").strip()
        if not norm:
            self.cfg["monitors"].pop(monitor_key, None)
        else:
            self.cfg["monitors"][monitor_key] = norm
        self.apply_all()
        self.configChanged.emit()

    def set_all_monitors_wallpaper(self, rel_path: str):
        norm = str(rel_path or "").replace("\\", "/").strip()
        for m in self.get_monitors(refresh=True):
            if norm:
                self.cfg["monitors"][m["key"]] = norm
            else:
                self.cfg["monitors"].pop(m["key"], None)
        self.apply_all()
        self.configChanged.emit()

    def set_fit_mode(self, fit_mode: str):
        if fit_mode not in ("fill", "contain") or self.cfg["fit_mode"] == fit_mode:
            return
        self.cfg["fit_mode"] = fit_mode
        for surf in self._surfaces.values():
            surf.set_fit_mode(fit_mode)
        self.configChanged.emit()

    def set_muted(self, muted: bool):
        val = bool(muted)
        if self.cfg["muted"] == val:
            return
        self.cfg["muted"] = val
        self._apply_audio_settings()
        self.configChanged.emit()

    def set_volume(self, volume: int):
        v = max(0, min(100, int(volume)))
        if self.cfg["volume"] == v:
            return
        self.cfg["volume"] = v
        self._apply_audio_settings()
        self.configChanged.emit()

    def set_pause_rules(
        self,
        pause_on_fullscreen: bool | None = None,
        pause_on_maximized: bool | None = None,
        pause_all_on_fullscreen: bool | None = None,
        mute_on_other_audio: bool | None = None,
    ):
        changed = False
        for k, v in (
            ("pause_on_fullscreen", pause_on_fullscreen),
            ("pause_on_maximized", pause_on_maximized),
            ("pause_all_on_fullscreen", pause_all_on_fullscreen),
            ("mute_on_other_audio", mute_on_other_audio),
        ):
            if v is not None and self.cfg[k] != bool(v):
                self.cfg[k] = bool(v)
                changed = True
        if changed:
            self._check_occlusion_and_audio()
            self.configChanged.emit()

    def set_slideshow_cfg(
        self,
        enabled: bool | None = None,
        interval_min: int | None = None,
        mode: str | None = None,
        scope: str | None = None,
    ):
        ss = self.cfg["slideshow"]
        changed = False
        if enabled is not None and ss["enabled"] != bool(enabled):
            ss["enabled"] = bool(enabled)
            changed = True
        if interval_min is not None:
            iv = max(1, min(1440, int(interval_min)))
            if ss["interval_min"] != iv:
                ss["interval_min"] = iv
                changed = True
        if mode in ("sequential", "random") and ss["mode"] != mode:
            ss["mode"] = mode
            changed = True
        if scope in ("all", "static", "video") and ss["scope"] != scope:
            ss["scope"] = scope
            changed = True
        if changed:
            self._sync_slideshow_timer()
            self.configChanged.emit()

    def _sync_slideshow_timer(self):
        ss = self.cfg["slideshow"]
        if self.cfg.get("enabled", True) and ss.get("enabled", False):
            interval_ms = max(60_000, int(ss.get("interval_min", 15)) * 60_000)
            self._slideshow_timer.setInterval(interval_ms)
            if not self._slideshow_timer.isActive():
                self._slideshow_timer.start()
        else:
            self._slideshow_timer.stop()

    def advance_slideshow(self, monitor_key: str | None = None):
        """Advance wallpaper on one monitor (or all monitors) according to slideshow settings."""
        if not self.cfg.get("enabled", True) or not self._library:
            return
        ss = self.cfg["slideshow"]
        mode = ss.get("mode", "sequential")
        scope = ss.get("scope", "all")
        monitors = self.get_monitors(refresh=False)
        targets = [m for m in monitors if monitor_key is None or m["key"] == monitor_key]
        changed = False
        for m in targets:
            cur = self.get_monitor_assignment(m["key"])
            nxt = pick_next_slideshow_item(self._library, cur, mode=mode, scope=scope)
            if nxt is not None and nxt.rel_path != cur:
                self.cfg["monitors"][m["key"]] = nxt.rel_path
                changed = True
        if changed:
            self.apply_all()
            self.configChanged.emit()

    def toggle_manual_pause(self) -> bool:
        self._manual_paused = not self._manual_paused
        for surf in self._surfaces.values():
            surf.set_paused_flags(paused_by_user=self._manual_paused)
        self.playbackStateChanged.emit()
        return self._manual_paused

    def is_manually_paused(self) -> bool:
        return self._manual_paused

    def has_any_video(self) -> bool:
        return any(surf.is_video_active() for surf in self._surfaces.values())

    def import_files(self, file_paths: list[str | Path]) -> list[str]:
        """Copy user-selected image/video files into `Wallpapers/` and return imported rel_paths."""
        imported: list[str] = []
        self.wallpapers_dir.mkdir(parents=True, exist_ok=True)
        for raw in file_paths:
            src = Path(raw)
            if not src.is_file() or classify_wallpaper_ext(src) is None:
                continue
            dest = self.wallpapers_dir / src.name
            if dest.resolve() != src.resolve():
                if dest.exists():
                    stem, suffix = src.stem, src.suffix
                    idx = 2
                    while dest.exists():
                        dest = self.wallpapers_dir / f"{stem}_{idx}{suffix}"
                        idx += 1
                try:
                    shutil.copy2(str(src), str(dest))
                except OSError:
                    continue
            imported.append(dest.relative_to(self.wallpapers_dir).as_posix())
        if imported:
            self.rescan_library(emit_signal=True)
        return imported

    def delete_wallpaper(self, rel_path: str) -> bool:
        item = self.resolve_item(rel_path)
        if item is None:
            return False
        # Clear any monitor currently holding a file handle on this wallpaper first
        used_keys = [k for k, v in self.cfg["monitors"].items() if v.lower() == item.rel_path.lower()]
        for k in used_keys:
            self.cfg["monitors"].pop(k, None)
        if used_keys:
            self.apply_all()
            self.configChanged.emit()
        try:
            if item.abs_path.is_dir():
                shutil.rmtree(item.abs_path, ignore_errors=False)
            else:
                item.abs_path.unlink(missing_ok=True)
        except OSError:
            return False
        self.rescan_library(emit_signal=True)
        return True

    # ------------------------------------------------------------------
    # Occlusion Auto-Pause, Audio Auto-Mute & Display Recovery
    # ------------------------------------------------------------------
    def _apply_audio_settings(self, force_mute: bool = False):
        muted = True if force_mute else bool(self.cfg.get("muted", True))
        volume = int(self.cfg.get("volume", 35))
        for surf in self._surfaces.values():
            surf.set_audio(muted=muted, volume=volume)

    def _check_occlusion_and_audio(self):
        if self._shutting_down or not self.cfg.get("enabled", True):
            return
        if time.monotonic() < self._display_paused_until:
            return

        video_surfs = {k: s for k, s in self._surfaces.items() if s.is_video_active()}
        if not video_surfs:
            return

        own_hwnds = self._own_hwnds_provider() if self._own_hwnds_provider else set()
        chk_fs = bool(self.cfg.get("pause_on_fullscreen", True))
        chk_max = bool(self.cfg.get("pause_on_maximized", True))
        pause_all_fs = bool(self.cfg.get("pause_all_on_fullscreen", False))

        any_fs = False
        mon_by_key = {m["key"]: m for m in self.get_monitors(refresh=False)}
        if pause_all_fs and chk_fs:
            for m in mon_by_key.values():
                if is_monitor_occluded(m["rect"], own_hwnds, check_maximized=False, check_fullscreen=True):
                    any_fs = True
                    break

        for mkey, surf in video_surfs.items():
            m = mon_by_key.get(mkey)
            if m is None:
                continue
            if any_fs:
                occ = True
            else:
                occ = is_monitor_occluded(
                    m["rect"],
                    own_hwnds,
                    check_maximized=chk_max,
                    check_fullscreen=chk_fs,
                )
            surf.set_paused_flags(paused_by_occlusion=occ)

        # Auto-mute wallpaper audio when another application is actively outputting sound
        if not self.cfg.get("muted", True) and self.cfg.get("mute_on_other_audio", True):
            other_playing = False
            if self._other_audio_active_provider is not None:
                try:
                    other_playing = bool(self._other_audio_active_provider())
                except Exception:
                    other_playing = False
            self._apply_audio_settings(force_mute=other_playing)
        else:
            self._apply_audio_settings(force_mute=False)

    def pause_for_display_change(self, seconds: float = 2.2):
        self._display_paused_until = time.monotonic() + max(0.5, float(seconds))
        for surf in self._surfaces.values():
            surf.set_paused_flags(paused_by_occlusion=True)

    def on_display_topology_settled(self):
        if self._shutting_down:
            return
        self._display_paused_until = 0.0
        self.apply_all()

    def on_explorer_restarted(self):
        if self._shutting_down:
            return
        self.apply_all()

    def shutdown(self):
        self._shutting_down = True
        self._guard_timer.stop()
        self._slideshow_timer.stop()
        self._rescan_debounce.stop()
        self.thumbs.shutdown()
        self._clear_all_surfaces()
        refresh_desktop_wallpaper_surface()
