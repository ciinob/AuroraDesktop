# -*- coding: utf-8 -*-
"""Aurora Built-in NTFS File Search — Native Win32 MFT Indexer & Dedicated Glass UI.

Indexes all fixed NTFS volumes directly inside AuroraDesktop via Win32
FSCTL_ENUM_USN_DATA (zero external everything.exe process, zero extra taskbar/tray
icons), with automatic os.scandir fallback on non-NTFS / restricted volumes.
"""
from __future__ import annotations

from array import array
import ctypes
from ctypes import byref, wintypes
from dataclasses import dataclass, field
import fnmatch
import gc
import math
import os
from pathlib import Path
import re
import struct
import threading

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from animator import HighRefreshAnimation
from icon_extractor import ShortcutIconLoader
from win32_utils import apply_acrylic_and_rounded_corners, trim_process_working_set


_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_DRIVE_FIXED = 3

_FSCTL_ENUM_USN_DATA = 0x000900B3
_FSCTL_QUERY_USN_JOURNAL = 0x000900F4
_USN_ENUM_BUF_SIZE = 65536
_NTFS_ROOT_FRN = 5
_FRN_MASK = 0x0000FFFFFFFFFFFF

_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetLogicalDrives.argtypes = []
_k32.GetLogicalDrives.restype = wintypes.DWORD
_k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
_k32.GetDriveTypeW.restype = wintypes.UINT
_k32.GetVolumeInformationW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPWSTR,
    wintypes.DWORD,
]
_k32.GetVolumeInformationW.restype = wintypes.BOOL
_k32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.DeviceIoControl.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
_k32.DeviceIoControl.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL

_SKIP_DIR_NAMES_LOWER = frozenset({"$recycle.bin", "system volume information"})
_NOISY_PATH_PARTS = (
    "\\windows\\winsxs\\",
    "\\windows\\servicing\\",
    "\\appdata\\local\\packages\\",
    "\\appdata\\local\\temp\\",
    "\\$recycle.bin\\",
    "\\node_modules\\",
    "\\.git\\",
)
_USER_PATH_BOOSTS = ("\\desktop\\", "\\documents\\", "\\downloads\\", "桌面", "\\aurora")


@dataclass(frozen=True)
class EverythingItem:
    """Single indexed file or folder search result."""

    name: str
    folder: str
    full_path: Path
    is_folder: bool


FileSearchItem = EverythingItem


@dataclass
class _VolumeIndex:
    """Compact in-memory index for a single NTFS volume (or fallback root)."""

    drive_letter: str
    root_path: str
    is_ntfs: bool = True
    names: list[str] = field(default_factory=list)
    names_lower: list[str] = field(default_factory=list)
    parents: array = field(default_factory=lambda: array("Q"))
    is_dirs: bytearray = field(default_factory=bytearray)
    dirs: dict[int, tuple[int, str]] = field(default_factory=dict)
    dir_path_cache: dict[int, str] = field(default_factory=dict)
    journal_id: int = 0
    next_usn: int = 0

    def __len__(self) -> int:
        return len(self.names)

    def clear(self):
        self.names.clear()
        self.names_lower.clear()
        del self.parents[:]
        self.is_dirs.clear()
        self.dirs.clear()
        self.dir_path_cache.clear()

    def resolve_dir(self, parent_frn: int) -> str:
        """Lazily reconstruct and memoize the directory path for a parent FRN."""
        if parent_frn == _NTFS_ROOT_FRN or parent_frn == 0:
            return self.root_path
        cached = self.dir_path_cache.get(parent_frn)
        if cached is not None:
            return cached

        chain: list[tuple[int, str]] = []
        seen: set[int] = set()
        cur = parent_frn
        base = self.root_path
        for _ in range(64):
            if cur == _NTFS_ROOT_FRN or cur == 0 or cur in seen:
                break
            cached_cur = self.dir_path_cache.get(cur)
            if cached_cur is not None:
                base = cached_cur
                break
            info = self.dirs.get(cur)
            if info is None:
                break
            seen.add(cur)
            chain.append((cur, info[1]))
            cur = info[0]

        cur_path = base
        for frn, seg in reversed(chain):
            cur_path = f"{cur_path}\\{seg}" if not cur_path.endswith("\\") else f"{cur_path}{seg}"
            self.dir_path_cache[frn] = cur_path
        return cur_path


def list_fixed_ntfs_drives() -> list[str]:
    """Return drive letters (e.g. ['C', 'D']) for fixed NTFS volumes."""
    mask = _k32.GetLogicalDrives()
    drives: list[str] = []
    fs_buf = ctypes.create_unicode_buffer(32)
    for i in range(26):
        if not (mask & (1 << i)):
            continue
        letter = chr(ord("A") + i)
        root = f"{letter}:\\"
        if _k32.GetDriveTypeW(root) != _DRIVE_FIXED:
            continue
        fs_buf.value = ""
        ok = _k32.GetVolumeInformationW(root, None, 0, None, None, None, fs_buf, 32)
        if ok and fs_buf.value.upper() == "NTFS":
            drives.append(letter)
    return drives


def _query_volume_usn_state(handle: wintypes.HANDLE) -> tuple[int, int]:
    """Query (UsnJournalID, NextUsn) for an open volume handle."""
    out = ctypes.create_string_buffer(64)
    bytes_ret = wintypes.DWORD(0)
    ok = _k32.DeviceIoControl(
        handle,
        _FSCTL_QUERY_USN_JOURNAL,
        None,
        0,
        out,
        len(out),
        byref(bytes_ret),
        None,
    )
    if ok and bytes_ret.value >= 24:
        journal_id, _first_usn, next_usn = struct.unpack_from("<Qqq", out.raw, 0)
        return int(journal_id), int(next_usn)
    return 0, 0


def check_volume_usn_state(drive_letter: str) -> tuple[int, int] | None:
    """Open volume read-only briefly to check current USN journal state."""
    vol_path = f"\\\\.\\{drive_letter}:"
    handle = _k32.CreateFileW(
        vol_path,
        _GENERIC_READ,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
        None,
        _OPEN_EXISTING,
        _FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if not handle or handle == _INVALID_HANDLE_VALUE:
        return None
    try:
        return _query_volume_usn_state(handle)
    finally:
        _k32.CloseHandle(handle)


def _enum_ntfs_volume(drive_letter: str) -> _VolumeIndex | None:
    """Enumerate all MFT entries of an NTFS volume via FSCTL_ENUM_USN_DATA."""
    vol_path = f"\\\\.\\{drive_letter}:"
    handle = _k32.CreateFileW(
        vol_path,
        _GENERIC_READ,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
        None,
        _OPEN_EXISTING,
        _FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if not handle or handle == _INVALID_HANDLE_VALUE:
        return None

    vol = _VolumeIndex(drive_letter=drive_letter, root_path=f"{drive_letter}:\\", is_ntfs=True)
    vol.dir_path_cache[_NTFS_ROOT_FRN] = vol.root_path

    try:
        vol.journal_id, vol.next_usn = _query_volume_usn_state(handle)

        out_buf = ctypes.create_string_buffer(_USN_ENUM_BUF_SIZE)
        mv = memoryview(out_buf)
        bytes_ret = wintypes.DWORD(0)
        start_frn = 0

        names = vol.names
        names_lower = vol.names_lower
        parents = vol.parents
        is_dirs = vol.is_dirs
        dirs = vol.dirs

        while True:
            in_buf = struct.pack("<Qqq", start_frn, 0, 0x7FFFFFFFFFFFFFFF)
            ok = _k32.DeviceIoControl(
                handle,
                _FSCTL_ENUM_USN_DATA,
                in_buf,
                len(in_buf),
                out_buf,
                _USN_ENUM_BUF_SIZE,
                byref(bytes_ret),
                None,
            )
            if not ok:
                break

            total_bytes = int(bytes_ret.value)
            if total_bytes <= 8:
                break

            start_frn = struct.unpack_from("<Q", mv, 0)[0]
            pos = 8
            while pos + 60 <= total_bytes:
                rec_len = struct.unpack_from("<I", mv, pos)[0]
                if rec_len < 60 or pos + rec_len > total_bytes:
                    break

                frn_raw, parent_raw = struct.unpack_from("<QQ", mv, pos + 8)
                attrs, name_len, name_off = struct.unpack_from("<IHH", mv, pos + 52)
                pos += rec_len

                if name_len <= 0 or name_off < 58:
                    continue

                rec_start = pos - rec_len
                if rec_start + name_off + name_len > total_bytes:
                    continue

                name = bytes(mv[rec_start + name_off : rec_start + name_off + name_len]).decode(
                    "utf-16le", errors="ignore"
                )
                if not name or name[0] == "$":
                    continue

                name_l = name if name.islower() else name.lower()
                if name_l in _SKIP_DIR_NAMES_LOWER:
                    continue

                frn = frn_raw & _FRN_MASK
                parent_frn = parent_raw & _FRN_MASK
                is_dir = bool(attrs & _FILE_ATTRIBUTE_DIRECTORY)
                if is_dir:
                    dirs[frn] = (parent_frn, name)

                names.append(name)
                names_lower.append(name_l)
                parents.append(parent_frn)
                is_dirs.append(is_dir)
    finally:
        _k32.CloseHandle(handle)

    return vol


def _scandir_fallback_volume(roots: list[Path] | None = None, max_entries: int = 120_000) -> _VolumeIndex:
    """Fallback directory walker when raw volume access is unavailable."""
    vol = _VolumeIndex(drive_letter="*", root_path="", is_ntfs=False)
    if roots is None:
        home = Path.home()
        roots = [
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            Path("D:\\"),
        ]

    next_frn = 100
    stack: list[tuple[Path, int, int]] = []
    seen_roots: set[str] = set()
    for r in roots:
        try:
            if not r.exists():
                continue
            r_str = str(r.resolve())
        except OSError:
            continue
        if r_str.lower() in seen_roots:
            continue
        seen_roots.add(r_str.lower())
        r_frn = next_frn
        next_frn += 1
        vol.dir_path_cache[r_frn] = r_str
        stack.append((Path(r_str), r_frn, 0))

    while stack and len(vol.names) < max_entries:
        cur_dir, cur_frn, depth = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    name = entry.name
                    if not name or name[0] == "$":
                        continue
                    name_l = name if name.islower() else name.lower()
                    if name_l in _SKIP_DIR_NAMES_LOWER:
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False

                    vol.names.append(name)
                    vol.names_lower.append(name_l)
                    vol.parents.append(cur_frn)
                    vol.is_dirs.append(is_dir)

                    if is_dir and depth < 5 and name_l not in {"node_modules", ".git", "winsxs", "__pycache__"}:
                        child_frn = next_frn
                        next_frn += 1
                        vol.dir_path_cache[child_frn] = entry.path
                        stack.append((Path(entry.path), child_frn, depth + 1))
                    if len(vol.names) >= max_entries:
                        break
        except OSError:
            continue
    return vol


def _compile_token_matcher(tok: str):
    """Return a callable (target_lower -> bool) for a plain or wildcard token."""
    if "*" in tok or "?" in tok:
        pattern = fnmatch.translate(tok)
        regex = re.compile(pattern)
        return lambda s, rx=regex: bool(rx.match(s))
    return lambda s, t=tok: t in s


def _score_candidate(name_l: str, full_l: str, is_dir: bool, query_l: str, tokens: list[str], drive_letter: str) -> int:
    score = 0
    if name_l == query_l:
        score += 1400
    elif tokens and name_l == tokens[0]:
        score += 900
    elif tokens and name_l.startswith(tokens[0]):
        score += 420

    if not is_dir:
        score += 40
    if drive_letter and drive_letter != "C":
        score += 80

    if any(b in full_l for b in _USER_PATH_BOOSTS):
        score += 180
    for noisy in _NOISY_PATH_PARTS:
        if noisy in full_l:
            score -= 650
            break

    # Shorter filenames and shallower paths rank higher on ties
    score -= min(len(name_l), 80) * 2
    score -= min(full_l.count("\\"), 12) * 12
    return score


def search_volumes(volumes: list[_VolumeIndex], query: str, max_results: int = 10) -> tuple[int, list[EverythingItem]]:
    """Search across all indexed volumes with multi-term AND, wildcards, and ranking."""
    q = (query or "").strip()
    if not q or not volumes:
        return 0, []

    q_lower = q.lower()
    raw_tokens = [t for t in q_lower.split() if t]
    if not raw_tokens:
        return 0, []

    path_tokens: list[str] = []
    plain_tokens: list[str] = []
    glob_tokens: list[str] = []

    for tok in raw_tokens:
        if "\\" in tok or "/" in tok or ":" in tok:
            path_tokens.append(tok.replace("/", "\\"))
        elif "*" in tok or "?" in tok:
            glob_tokens.append(tok)
        else:
            plain_tokens.append(tok)

    # Pick the longest plain token as the fast C-level anchor filter
    anchor = max(plain_tokens, key=len) if plain_tokens else ""
    extra_plain = [t for t in plain_tokens if t != anchor]
    extra_matchers = [_compile_token_matcher(t) for t in (extra_plain + glob_tokens)]

    exact_hits: list[tuple[_VolumeIndex, int]] = []
    prefix_hits: list[tuple[_VolumeIndex, int]] = []
    other_hits: list[tuple[_VolumeIndex, int]] = []
    total_matches = 0
    first_tok = (plain_tokens[0] if plain_tokens else "").rstrip("*?")

    for vol in volumes:
        names_lower = vol.names_lower
        parents = vol.parents
        if anchor:
            for idx, nl in enumerate(names_lower):
                if anchor not in nl:
                    continue
                if extra_matchers and not all(fn(nl) for fn in extra_matchers):
                    continue
                if path_tokens:
                    folder_l = vol.resolve_dir(parents[idx]).lower()
                    full_l = f"{folder_l}\\{nl}" if not folder_l.endswith("\\") else f"{folder_l}{nl}"
                    if not all(pt in full_l for pt in path_tokens):
                        continue
                total_matches += 1
                if nl == q_lower:
                    if len(exact_hits) < 120:
                        exact_hits.append((vol, idx))
                elif first_tok and nl.startswith(first_tok):
                    if len(prefix_hits) < 300:
                        prefix_hits.append((vol, idx))
                elif len(other_hits) < 600:
                    other_hits.append((vol, idx))
        elif glob_tokens:
            for idx, nl in enumerate(names_lower):
                if not all(fn(nl) for fn in extra_matchers):
                    continue
                if path_tokens:
                    folder_l = vol.resolve_dir(parents[idx]).lower()
                    full_l = f"{folder_l}\\{nl}" if not folder_l.endswith("\\") else f"{folder_l}{nl}"
                    if not all(pt in full_l for pt in path_tokens):
                        continue
                total_matches += 1
                if len(prefix_hits) < 400:
                    prefix_hits.append((vol, idx))
        else:
            # Pure path-token query (e.g. "D:\Aurora")
            for idx, nl in enumerate(names_lower):
                folder_l = vol.resolve_dir(parents[idx]).lower()
                full_l = f"{folder_l}\\{nl}" if not folder_l.endswith("\\") else f"{folder_l}{nl}"
                if not all(pt in full_l for pt in path_tokens):
                    continue
                total_matches += 1
                if len(prefix_hits) < 400:
                    prefix_hits.append((vol, idx))

    pool = exact_hits + prefix_hits + other_hits
    scored: list[tuple[int, EverythingItem]] = []
    for vol, idx in pool[:900]:
        name = vol.names[idx]
        name_l = vol.names_lower[idx]
        folder = vol.resolve_dir(vol.parents[idx])
        is_dir = bool(vol.is_dirs[idx])
        full_str = f"{folder}\\{name}" if folder and not folder.endswith("\\") else f"{folder}{name}"
        full_l = full_str.lower()
        if any(s in full_l for s in ("\\$recycle.bin\\", "\\system volume information\\")):
            continue
        score = _score_candidate(name_l, full_l, is_dir, q_lower, raw_tokens, vol.drive_letter)
        scored.append(
            (
                score,
                EverythingItem(
                    name=name,
                    folder=folder,
                    full_path=Path(full_str),
                    is_folder=is_dir,
                ),
            )
        )

    scored.sort(key=lambda pair: (-pair[0], len(pair[1].name), pair[1].name.lower()))
    return total_matches, [item for _, item in scored[:max_results]]


class NtfsFileIndexEngine(QObject):
    """Self-contained Win32 NTFS MFT indexer & background search engine."""

    resultsReady = Signal(str, int, list)  # (query, total_items, list[EverythingItem])
    statusChanged = Signal(str)           # "idle" | "indexing" | "ready" | "fallback"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._volumes: list[_VolumeIndex] = []
        self._status = "idle"
        self._started = False
        self._indexing = False
        self._refreshing = False
        self._closed = False
        self._generation = 0
        self._query_seq = 0
        self._pending_query: tuple[str, int] | None = None

    def _safe_emit_status(self, st: str):
        if self._closed:
            return
        try:
            self.statusChanged.emit(st)
        except RuntimeError:
            pass

    def _safe_emit_results(self, q: str, total: int, items: list):
        if self._closed:
            return
        try:
            self.resultsReady.emit(q, total, items)
        except RuntimeError:
            pass

    def shutdown(self):
        self._closed = True
        with self._lock:
            self._generation += 1
            old_vols = self._volumes
            self._volumes = []
        for v in old_vols:
            v.clear()

    def status(self) -> str:
        return self._status

    def total_indexed(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._volumes)

    def start_indexing(self):
        if self._started or self._closed:
            return
        self._started = True
        self._indexing = True
        self._status = "indexing"
        gen = self._generation
        self._safe_emit_status("indexing")
        threading.Thread(
            target=self._build_initial_index_worker,
            args=(gen,),
            daemon=True,
            name="AuroraNtfsIndex",
        ).start()

    def _build_initial_index_worker(self, gen: int):
        drives = list_fixed_ntfs_drives()
        built: list[_VolumeIndex] = []
        used_fallback = False

        for letter in drives:
            if self._closed or gen != self._generation:
                for v in built:
                    v.clear()
                return
            vol = _enum_ntfs_volume(letter)
            if vol is not None:
                built.append(vol)

        if not built and not self._closed and gen == self._generation:
            used_fallback = True
            built.append(_scandir_fallback_volume())

        if self._closed or gen != self._generation:
            for v in built:
                v.clear()
            return

        with self._lock:
            if gen != self._generation:
                for v in built:
                    v.clear()
                return
            self._volumes = built
            self._indexing = False
            self._status = "fallback" if used_fallback else "ready"
            pending = self._pending_query
            self._pending_query = None

        self._safe_emit_status(self._status)
        if pending is not None:
            pq, pmax = pending
            self.query(pq, max_results=pmax)

    def refresh_if_stale(self):
        """On-demand USN staleness check when File Search opens (no background polling)."""
        if self._closed or self._indexing or self._refreshing or self._status != "ready":
            return
        self._refreshing = True
        gen = self._generation
        threading.Thread(
            target=self._usn_refresh_worker,
            args=(gen,),
            daemon=True,
            name="AuroraNtfsUsnSync",
        ).start()

    def _usn_refresh_worker(self, gen: int):
        try:
            with self._lock:
                snapshot = [(v.drive_letter, v.is_ntfs, v.journal_id, v.next_usn) for v in self._volumes]
            changed_drives: list[str] = []
            for letter, is_ntfs, jid_old, usn_old in snapshot:
                if not is_ntfs or self._closed or gen != self._generation:
                    continue
                state = check_volume_usn_state(letter)
                if state is None:
                    continue
                jid, next_usn = state
                if jid != jid_old or next_usn != usn_old:
                    changed_drives.append(letter)

            if not changed_drives or self._closed or gen != self._generation:
                return

            for letter in changed_drives:
                if self._closed or gen != self._generation:
                    return
                # Drop the old volume first so two full C: MFT snapshots are never held simultaneously
                with self._lock:
                    if gen != self._generation:
                        return
                    kept: list[_VolumeIndex] = []
                    dropped: list[_VolumeIndex] = []
                    for v in self._volumes:
                        if v.drive_letter == letter:
                            dropped.append(v)
                        else:
                            kept.append(v)
                    self._volumes = kept
                for dv in dropped:
                    dv.clear()
                dropped.clear()
                gc.collect()

                new_vol = _enum_ntfs_volume(letter)
                if new_vol is not None:
                    with self._lock:
                        if gen == self._generation and not self._closed:
                            self._volumes.append(new_vol)
                        else:
                            new_vol.clear()

            if not self._closed and gen == self._generation:
                self._safe_emit_status(self._status)
        finally:
            self._refreshing = False

    def release_index(self) -> tuple[float, float]:
        """Release all in-memory MFT index structures and trim process working set."""
        with self._lock:
            self._generation += 1
            old_vols = self._volumes
            self._volumes = []
            self._started = False
            self._indexing = False
            self._pending_query = None
            self._status = "idle"
        for v in old_vols:
            v.clear()
        old_vols.clear()
        gc.collect()
        res = trim_process_working_set(run_gc=False)
        self._safe_emit_status("idle")
        return res

    def query(self, text: str, max_results: int = 10):
        q = (text or "").strip()
        self._query_seq += 1
        seq = self._query_seq

        if not q:
            self._pending_query = None
            self._safe_emit_results("", 0, [])
            return

        if not self._started:
            self.start_indexing()

        with self._lock:
            volumes = list(self._volumes)
            is_indexing = self._indexing

        if not volumes and is_indexing:
            self._pending_query = (q, max_results)
            return

        threading.Thread(
            target=self._search_worker,
            args=(seq, q, max_results, volumes),
            daemon=True,
            name="AuroraNtfsSearch",
        ).start()

    def _search_worker(self, seq: int, q: str, max_results: int, volumes: list[_VolumeIndex]):
        if self._closed or seq != self._query_seq:
            return
        tot, items = search_volumes(volumes, q, max_results=max_results)
        if self._closed or seq != self._query_seq:
            return
        self._safe_emit_results(q, tot, items)


@dataclass
class FileResultRow:
    item: EverythingItem
    badge: str
    pixmap: QPixmap | None = None


class FileSearchResultList(QWidget):
    """Glass file search result rows with middle-elided directory paths & file type badges."""

    entryActivated = Signal(object, int)  # (EverythingItem, mode: 0=open, 1=open_loc, 2=copy_path)

    ROW_H = 50

    def __init__(self, font_maker, theme_provider, parent=None):
        super().__init__(parent)
        self._make_font = font_maker
        self._theme_provider = theme_provider
        self.rows: list[FileResultRow] = []
        self.selected_idx = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def set_rows(self, rows: list[FileResultRow]):
        self.rows = rows[:10]
        self.selected_idx = 0 if self.rows else -1
        self.setFixedHeight(len(self.rows) * self.ROW_H + (8 if self.rows else 0))
        self.update()

    def move_selection(self, delta: int):
        if not self.rows:
            return
        self.selected_idx = (self.selected_idx + delta) % len(self.rows)
        self.update()

    def current_row(self) -> FileResultRow | None:
        if 0 <= self.selected_idx < len(self.rows):
            return self.rows[self.selected_idx]
        return None

    def mouseMoveEvent(self, event):
        idx = int((event.position().y() - 4) // self.ROW_H)
        if 0 <= idx < len(self.rows) and idx != self.selected_idx:
            self.selected_idx = idx
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            idx = int((event.position().y() - 4) // self.ROW_H)
            if 0 <= idx < len(self.rows):
                mods = event.modifiers()
                if mods & Qt.ControlModifier:
                    mode = 2
                elif mods & Qt.AltModifier:
                    mode = 1
                else:
                    mode = 0
                self.entryActivated.emit(self.rows[idx].item, mode)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        if not self.rows:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)

        c1, _, c2 = self._theme_provider()
        w = self.width()

        painter.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        painter.drawLine(QPointF(14.0, 1.0), QPointF(w - 14.0, 1.0))

        title_font = self._make_font(13, QFont.Medium, 0.0)
        sub_font = self._make_font(11, QFont.Normal, 0.0)
        badge_font = self._make_font(10, QFont.DemiBold, 0.3)
        fm_title = QFontMetrics(title_font)
        fm_sub = QFontMetrics(sub_font)
        fm_badge = QFontMetrics(badge_font)

        for i, row in enumerate(self.rows):
            ry = 4.0 + i * self.ROW_H
            row_rect = QRectF(8.0, ry + 2.0, w - 16.0, self.ROW_H - 4.0)
            is_sel = i == self.selected_idx

            if is_sel:
                grad = QLinearGradient(row_rect.topLeft(), row_rect.topRight())
                cl = QColor(c1); cl.setAlpha(52)
                cr = QColor(c2); cr.setAlpha(42)
                grad.setColorAt(0.0, cl)
                grad.setColorAt(1.0, cr)
                painter.setBrush(grad)
                bd = QColor(c1); bd.setAlpha(120)
                painter.setPen(QPen(bd, 1.0))
                painter.drawRoundedRect(row_rect, 10.0, 10.0)

            icon_rect = QRectF(20.0, ry + 9.0, 32.0, 32.0)
            if row.pixmap and not row.pixmap.isNull():
                painter.drawPixmap(icon_rect, row.pixmap, QRectF(row.pixmap.rect()))
            else:
                sym_bg = QColor(c1)
                sym_bg.setAlpha(44 if is_sel else 28)
                painter.setBrush(sym_bg)
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(icon_rect, 8.0, 8.0)
                painter.setFont(self._make_font(15, QFont.Medium))
                painter.setPen(QColor(255, 255, 255, 235))
                painter.drawText(icon_rect, Qt.AlignCenter, "📁" if row.item.is_folder else "📄")

            bw = max(44, fm_badge.horizontalAdvance(row.badge) + 14)
            badge_rect = QRectF(w - bw - 20.0, ry + 14.0, float(bw), 22.0)
            painter.setBrush(QColor(255, 255, 255, 26 if is_sel else 14))
            painter.setPen(QPen(QColor(255, 255, 255, 38 if is_sel else 18), 1.0))
            painter.drawRoundedRect(badge_rect, 6.0, 6.0)
            painter.setFont(badge_font)
            painter.setPen(QColor(226, 242, 255, 230 if is_sel else 165))
            painter.drawText(badge_rect, Qt.AlignCenter, row.badge)

            avail_tw = max(80, int(badge_rect.left() - 68.0))
            painter.setFont(title_font)
            painter.setPen(QColor(255, 255, 255, 252 if is_sel else 228))
            t_elided = fm_title.elidedText(row.item.name, Qt.ElideRight, avail_tw)
            painter.drawText(QRectF(62.0, ry + 6.0, float(avail_tw), 21.0), Qt.AlignLeft | Qt.AlignVCenter, t_elided)

            painter.setFont(sub_font)
            painter.setPen(QColor(186, 206, 230, 195 if is_sel else 140))
            s_elided = fm_sub.elidedText(row.item.folder or str(row.item.full_path), Qt.ElideMiddle, avail_tw)
            painter.drawText(QRectF(62.0, ry + 26.0, float(avail_tw), 17.0), Qt.AlignLeft | Qt.AlignVCenter, s_elided)


class AuroraFileSearchOverlay(QWidget):
    """Standalone built-in NTFS MFT full-disk file search launcher (separated from App Search)."""

    WIDTH = 660
    INPUT_BAR_H = 58
    FOOTER_H = 28
    RADIUS = 16.0

    def __init__(
        self,
        icon_loader: ShortcutIconLoader,
        launch_callback,
        open_loc_callback,
        font_maker,
        theme_provider,
        switch_to_apps_callback=None,
        parent=None,
    ):
        super().__init__(parent)
        self.icon_loader = icon_loader
        self._launch_cb = launch_callback
        self._open_loc_cb = open_loc_callback
        self._make_font = font_maker
        self._theme_provider = theme_provider
        self._switch_to_apps_cb = switch_to_apps_callback

        self._acrylic_ready = False
        self._phase = 0.0
        self._total_matches = 0
        self._last_query = ""
        self._apps_pill_rect = QRectF(self.WIDTH - 102.0, 18.0, 44.0, 22.0)
        self._hover_apps_pill = False

        self._engine = NtfsFileIndexEngine(self)
        self._engine.resultsReady.connect(self._on_results_ready)
        self._engine.statusChanged.connect(self._on_status_changed)

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFixedWidth(self.WIDTH)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        top_bar = QWidget(self)
        top_bar.setFixedHeight(self.INPUT_BAR_H)
        top_row = QHBoxLayout(top_bar)
        right_pad = 112 if switch_to_apps_callback else 60
        top_row.setContentsMargins(50, 10, right_pad, 10)

        self.input = QLineEdit(top_bar)
        self.input.setPlaceholderText("全盘秒搜文件与文件夹... (支持通配符 *.pdf / 空格多词)")
        self.input.setFont(self._make_font(15, QFont.Medium))
        self.input.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #ffffff;
                selection-background-color: rgba(45, 212, 191, 90);
            }
        """)
        self.input.textChanged.connect(self._on_text_changed)
        self.input.installEventFilter(self)
        top_row.addWidget(self.input)

        self.result_list = FileSearchResultList(self._make_font, self._theme_provider, self)
        self.result_list.entryActivated.connect(self._execute_item)

        self._footer_spacer = QWidget(self)
        self._footer_spacer.setFixedHeight(self.FOOTER_H)

        root_layout.addWidget(top_bar)
        root_layout.addWidget(self.result_list)
        root_layout.addWidget(self._footer_spacer)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(45)
        self._debounce.timeout.connect(self._run_query)

        self._shimmer_timer = QTimer(self)
        self._shimmer_timer.setTimerType(Qt.PreciseTimer)
        self._shimmer_timer.setInterval(16)
        self._shimmer_timer.timeout.connect(self._tick_shimmer)

        self._idle_release_timer = QTimer(self)
        self._idle_release_timer.setSingleShot(True)
        self._idle_release_timer.setInterval(60_000)
        self._idle_release_timer.timeout.connect(self._on_idle_release)

        self._fade_anim = HighRefreshAnimation(self)
        self._fade_anim.setDuration(140)
        self._fade_anim.setEasingCurve(QEasingCurve.OutQuart)
        self._fade_anim.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))

    def shutdown(self):
        self._idle_release_timer.stop()
        self._debounce.stop()
        self._shimmer_timer.stop()
        self._engine.shutdown()

    def _on_idle_release(self):
        if not self.isVisible():
            self._engine.release_index()

    def release_if_idle(self):
        if not self.isVisible():
            self._idle_release_timer.stop()
            self._engine.release_index()

    def warmup_index(self):
        self._engine.start_indexing()

    def _on_status_changed(self, _status: str):
        if self.isVisible() and self._last_query:
            self._run_query()
        self.update()

    def _tick_shimmer(self):
        self._phase = (self._phase + 0.025) % (math.pi * 2)
        self.update()

    def toggle_file_search(self):
        if self.isVisible():
            self.dismiss()
        else:
            self.summon()

    def summon(self):
        self._idle_release_timer.stop()
        if self._engine.status() == "idle":
            self._engine.start_indexing()
        else:
            self._engine.refresh_if_stale()
        self.input.clear()
        self._last_query = ""
        self._total_matches = 0
        self.result_list.set_rows([])
        self._recenter_and_resize()

        self.setWindowOpacity(0.0)
        self.show()
        if not self._acrylic_ready:
            apply_acrylic_and_rounded_corners(int(self.winId()))
            self._acrylic_ready = True

        self.raise_()
        self.activateWindow()
        self.input.setFocus(Qt.ActiveWindowFocusReason)
        self._shimmer_timer.start()

        self._fade_anim.stop()
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def dismiss(self):
        self._debounce.stop()
        self._shimmer_timer.stop()
        self._last_query = ""
        self._total_matches = 0
        self.result_list.set_rows([])
        self.hide()
        self._idle_release_timer.start()

    def _recenter_and_resize(self):
        total_h = self.INPUT_BAR_H + self.result_list.height() + self.FOOTER_H
        self.setFixedHeight(total_h)
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRectF(0, 0, 2560, 1392)
        x = int(avail.x() + (avail.width() - self.WIDTH) / 2)
        y = int(avail.y() + avail.height() * 0.20)
        self.move(x, y)

    def _on_text_changed(self, text: str):
        q = text.strip()
        self._last_query = q
        if not q:
            self._debounce.stop()
            self._total_matches = 0
            self.result_list.set_rows([])
            self._recenter_and_resize()
            self.update()
            return
        self._debounce.start()

    def _run_query(self):
        self._engine.query(self._last_query, max_results=10)

    def _on_results_ready(self, query: str, totitems: int, items: list):
        if query != self._last_query:
            return
        self._total_matches = totitems
        rows: list[FileResultRow] = []
        for it in items[:10]:
            if it.is_folder:
                badge = "文件夹"
                pm = None
            else:
                ext = it.full_path.suffix.upper()
                badge = ext[:8] if ext else "文件"
                pm = self.icon_loader.get_icon_pixmap(it.full_path, 48) if it.full_path.exists() else None
            rows.append(FileResultRow(item=it, badge=badge, pixmap=pm))
        self.result_list.set_rows(rows)
        self._recenter_and_resize()
        self.update()

    def _execute_item(self, item: EverythingItem, mode: int):
        self.dismiss()
        if mode == 2:
            QApplication.clipboard().setText(str(item.full_path))
        elif mode == 1:
            self._open_loc_cb(item.full_path)
        else:
            self._launch_cb(item.full_path, False)

    def eventFilter(self, obj, event):
        if obj == self.input and event.type() == QEvent.KeyPress:
            ke: QKeyEvent = event
            key = ke.key()
            if key == Qt.Key_Escape:
                self.dismiss()
                return True
            if key == Qt.Key_Down:
                self.result_list.move_selection(1)
                return True
            if key == Qt.Key_Up:
                self.result_list.move_selection(-1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                row = self.result_list.current_row()
                if row is not None:
                    mods = ke.modifiers()
                    if mods & Qt.ControlModifier:
                        mode = 2
                    elif mods & Qt.AltModifier:
                        mode = 1
                    else:
                        mode = 0
                    self._execute_item(row.item, mode)
                return True
        return super().eventFilter(obj, event)

    def mouseMoveEvent(self, event):
        if self._switch_to_apps_cb:
            hov = self._apps_pill_rect.contains(event.position())
            if hov != self._hover_apps_pill:
                self._hover_apps_pill = hov
                self.setCursor(Qt.PointingHandCursor if hov else Qt.ArrowCursor)
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if (
            event.button() == Qt.LeftButton
            and self._switch_to_apps_cb
            and self._apps_pill_rect.contains(event.position())
        ):
            self.dismiss()
            self._switch_to_apps_cb()
            return
        super().mouseReleaseEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.dismiss()
        super().changeEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self.RADIUS, self.RADIUS)

        painter.fillPath(path, QColor(10, 15, 28, 204))

        sheen = QLinearGradient(0, 0, 0, 56)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 18))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, sheen)

        c1, c_mid, c2 = self._theme_provider()
        cx, cy = rect.center().x(), rect.center().y()
        conical = QConicalGradient(QPointF(cx, cy), math.degrees(self._phase))
        col1 = QColor(c1); col1.setAlpha(220)
        col_m = QColor(c_mid); col_m.setAlpha(155)
        col2 = QColor(c2); col2.setAlpha(220)
        col_dim = QColor(c1); col_dim.setAlpha(75)
        conical.setColorAt(0.0, col1)
        conical.setColorAt(0.28, col_m)
        conical.setColorAt(0.55, col2)
        conical.setColorAt(0.80, col_dim)
        conical.setColorAt(1.0, col1)

        painter.setPen(QPen(conical, 1.4))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # Lens emblem on left
        ix, iy = 25.0, 27.0
        lens_pen = QPen(QColor(c2), 2.0)
        lens_pen.setCapStyle(Qt.RoundCap)
        painter.setPen(lens_pen)
        painter.drawEllipse(QPointF(ix, iy), 6.8, 6.8)
        painter.drawLine(QPointF(ix + 5.0, iy + 5.0), QPointF(ix + 10.2, iy + 10.2))

        # Optional '应用' switcher pill + 'ESC' badge
        if self._switch_to_apps_cb:
            painter.setBrush(QColor(255, 255, 255, 34 if self._hover_apps_pill else 16))
            painter.setPen(QPen(QColor(255, 255, 255, 62 if self._hover_apps_pill else 34), 1.0))
            painter.drawRoundedRect(self._apps_pill_rect, 6.0, 6.0)
            painter.setFont(self._make_font(10, QFont.DemiBold, 0.2))
            painter.setPen(QColor(220, 236, 255, 225 if self._hover_apps_pill else 175))
            painter.drawText(self._apps_pill_rect, Qt.AlignCenter, "应用")

        esc_rect = QRectF(self.width() - 52.0, 18.0, 34.0, 22.0)
        painter.setBrush(QColor(255, 255, 255, 16))
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        painter.drawRoundedRect(esc_rect, 6.0, 6.0)
        painter.setFont(self._make_font(10, QFont.DemiBold, 0.4))
        painter.setPen(QColor(200, 215, 235, 170))
        painter.drawText(esc_rect, Qt.AlignCenter, "ESC")

        # Footer status & hotkey hints
        fy = float(self.height() - self.FOOTER_H)
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        painter.drawLine(QPointF(14.0, fy), QPointF(self.width() - 14.0, fy))

        st = self._engine.status()
        if st == "idle":
            left_msg = "按需构建极速全盘索引 · 后台零内存占用"
        elif st == "indexing":
            left_msg = "正在构建全盘 NTFS 极速索引..."
        elif self._last_query:
            left_msg = f"极光全盘索引 · 共匹配 {self._total_matches:,} 项"
        elif st == "fallback":
            left_msg = f"标准索引模式 · 已索引 {self._engine.total_indexed():,} 项"
        else:
            left_msg = f"全盘索引已就绪 · 已索引 {self._engine.total_indexed():,} 项"

        foot_font = self._make_font(11, QFont.Normal, 0.1)
        painter.setFont(foot_font)
        painter.setPen(QColor(190, 210, 235, 185))
        painter.drawText(QRectF(18.0, fy, 310.0, float(self.FOOTER_H)), Qt.AlignLeft | Qt.AlignVCenter, left_msg)

        hint_msg = "Enter 打开  ·  Alt+Enter 位置  ·  Ctrl+Enter 复制路径"
        painter.setPen(QColor(168, 188, 216, 150))
        painter.drawText(QRectF(310.0, fy, self.width() - 328.0, float(self.FOOTER_H)), Qt.AlignRight | Qt.AlignVCenter, hint_msg)
