import ctypes
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
import winreg
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QActionGroup, QFontDatabase, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox, QSystemTrayIcon, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parent))

from battery_widget import MouseBatteryTaskbarWidget
from clock_widget import AuroraClockWidget
from everything_search import AuroraFileSearchOverlay
from icon_extractor import ShortcutIconLoader, item_rel_key, query_recycle_bin_state
from media_capsule import AuroraMediaCapsule
from memo_card import AuroraMemoCard
from organize_shortcuts import scan_and_organize
from paths import APP_VERSION, CONFIG_PATH, DATA_ROOT, FONTS_DIR, GROUPS_DIR, ICON_ICO_PATH, ICON_PNG_PATH
from settings_dialog import AuroraSettingsWindow
from smart_guides import SmartGuideManager
from spotlight import AuroraSpotlightOverlay
from taskbar_engine import TASKBAR_MODES, TaskbarTransparencyEngine, import_existing_ttb_config
from updater import UpdateChecker
from weather_widget import AuroraWeatherWidget
from widgets import (
    AICapsuleBar,
    AURORA_THEMES,
    AuroraBaseWindow,
    AuroraIconTile,
    CollapsibleAuroraCard,
    DIALOG_QSS,
    GLASS_OPACITY_LEVELS,
    MENU_QSS,
    NewCapsuleDialog,
    launch_item,
    list_portal_items,
    list_valid_partition_items,
    make_apple_font,
    open_target_location,
    prompt_add_directory_to_folder,
    prompt_add_items_to_folder,
    safe_remove_shortcut,
    sort_group_items,
)
from win32_utils import (
    ASFW_ANY,
    DesktopDoubleClickWatcher,
    DoubleCtrlWatcher,
    HWND_BROADCAST,
    MOD_NOREPEAT,
    WM_AURORA_OPEN_PANEL,
    WM_AURORA_SHOW,
    WM_DISPLAYCHANGE,
    WM_HOTKEY,
    are_system_desktop_icons_visible,
    batch_defer_window_rects,
    format_hotkey_label,
    get_current_desktop_name,
    get_process_memory_mb,
    parse_hotkey_spec,
    send_to_bottom,
    set_system_desktop_icons_visible,
    trim_process_working_set,
    user32,
)

HOTKEY_ID_TOGGLE = 0xA001
HOTKEY_ID_SPOTLIGHT = 0xA002
HOTKEY_ID_SETTINGS = 0xA003
HOTKEY_ID_DESKTOP_ICONS = 0xA004
HOTKEY_ID_MEMO = 0xA005
HOTKEY_ID_FILE_SEARCH = 0xA006
AUTORUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
AUTORUN_KEY_NAME = "AuroraDesktop"
WM_TASKBAR_CREATED = user32.RegisterWindowMessageW("TaskbarCreated")

DEFAULT_HOTKEYS = {
    "double_ctrl_spotlight": True,
    "spotlight": "Alt+S",
    "file_search": "Alt+F",
    "toggle_cards": "Alt+~",
    "toggle_desktop_icons": "Alt+.",
    "toggle_memo": "Alt+M",
    "settings": "Alt+,",
}

DEFAULT_PARTITIONS = [
    {"key": "AI_CAPSULE", "title": "AI 悬浮胶囊栏", "folder": "01_AI_CAPSULE", "kind": "bar", "badge": "AI"},
    {"key": "RESEARCH_DEV", "title": "RESEARCH & DEV", "folder": "02_RESEARCH_DEV", "kind": "card"},
    {"key": "PLAY_SOCIAL", "title": "PLAY & SOCIAL", "folder": "03_PLAY_SOCIAL", "kind": "card"},
    {"key": "TOOLS_NET", "title": "TOOLS & NET", "folder": "04_TOOLS_NET", "kind": "card"},
]


class HotkeyReceiver(QWidget):
    """Hidden Win32 message receiver for configurable global hotkeys, single-instance wakeup, and Explorer restarts."""

    def __init__(
        self,
        on_toggle_vis,
        on_spotlight,
        on_open_settings,
        on_toggle_desktop_icons,
        on_toggle_memo,
        on_force_show,
        on_explorer_restarted,
        on_display_changed=None,
        on_file_search=None,
    ):
        super().__init__()
        self._on_toggle_vis = on_toggle_vis
        self._on_spotlight = on_spotlight
        self._on_open_settings = on_open_settings
        self._on_toggle_desktop_icons = on_toggle_desktop_icons
        self._on_toggle_memo = on_toggle_memo
        self._on_force_show = on_force_show
        self._on_explorer_restarted = on_explorer_restarted
        self._on_display_changed = on_display_changed
        self._on_file_search = on_file_search
        self._registered_ids: set[int] = set()
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        self.resize(1, 1)

    def apply_hotkeys(
        self,
        toggle_spec: str,
        spotlight_spec: str,
        settings_spec: str,
        desktop_icons_spec: str = "",
        memo_spec: str = "",
        file_search_spec: str = "",
    ) -> dict[str, bool]:
        hwnd = int(self.winId())
        for hk_id in list(self._registered_ids):
            user32.UnregisterHotKey(hwnd, hk_id)
        self._registered_ids.clear()

        results: dict[str, bool] = {}
        for slot, hk_id, spec in [
            ("toggle_cards", HOTKEY_ID_TOGGLE, toggle_spec),
            ("spotlight", HOTKEY_ID_SPOTLIGHT, spotlight_spec),
            ("file_search", HOTKEY_ID_FILE_SEARCH, file_search_spec),
            ("settings", HOTKEY_ID_SETTINGS, settings_spec),
            ("toggle_desktop_icons", HOTKEY_ID_DESKTOP_ICONS, desktop_icons_spec),
            ("toggle_memo", HOTKEY_ID_MEMO, memo_spec),
        ]:
            if not spec or not spec.strip():
                results[slot] = True
                continue
            parsed = parse_hotkey_spec(spec)
            if not parsed:
                results[slot] = False
                continue
            mods, vk = parsed
            ok = bool(user32.RegisterHotKey(hwnd, hk_id, mods | MOD_NOREPEAT, vk))
            if ok:
                self._registered_ids.add(hk_id)
            results[slot] = ok
        return results

    def nativeEvent(self, eventType, message):
        if eventType == b"windows_generic_MSG" or eventType == "windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                if msg.wParam == HOTKEY_ID_TOGGLE:
                    self._on_toggle_vis()
                    return True, 0
                if msg.wParam == HOTKEY_ID_SPOTLIGHT:
                    self._on_spotlight()
                    return True, 0
                if msg.wParam == HOTKEY_ID_FILE_SEARCH:
                    if self._on_file_search:
                        self._on_file_search()
                    return True, 0
                if msg.wParam == HOTKEY_ID_SETTINGS:
                    self._on_open_settings()
                    return True, 0
                if msg.wParam == HOTKEY_ID_DESKTOP_ICONS:
                    self._on_toggle_desktop_icons()
                    return True, 0
                if msg.wParam == HOTKEY_ID_MEMO:
                    self._on_toggle_memo()
                    return True, 0
            elif WM_AURORA_OPEN_PANEL and msg.message == WM_AURORA_OPEN_PANEL:
                self._on_open_settings()
                return True, 0
            elif WM_AURORA_SHOW and msg.message == WM_AURORA_SHOW:
                self._on_force_show()
                return True, 0
            elif WM_TASKBAR_CREATED and msg.message == WM_TASKBAR_CREATED:
                self._on_explorer_restarted()
                return True, 0
            elif msg.message == WM_DISPLAYCHANGE:
                if self._on_display_changed:
                    self._on_display_changed()
        return super().nativeEvent(eventType, message)

    def cleanup(self):
        hwnd = int(self.winId())
        for hk_id in list(self._registered_ids):
            user32.UnregisterHotKey(hwnd, hk_id)
        self._registered_ids.clear()


class AuroraController(QObject):
    """Flagship Controller: Settings Center, Custom Icons, Configurable Hotkeys, Spotlight, Clock & Taskbar."""

    stateChanged = Signal()

    LEFT_MARGIN = 24
    TOP_MARGIN = 24
    CARD_GAP = 10
    COL_GAP = 14
    CARD_W = 368

    def __init__(self, app: QApplication, open_panel_on_start: bool = True):
        super().__init__()
        self.app = app
        self._open_panel_on_start = open_panel_on_start
        self.config = self._load_config()
        self.visible_state = True
        self.lock_positions = bool(self.config.get("lock_positions", False))
        self.smart_guides_enabled = bool(self.config.get("smart_guides", True))
        self.double_click_hide = bool(self.config.get("double_click_hide", True))
        self.hide_desktop_icons: bool | None = (
            bool(self.config["hide_desktop_icons"]) if "hide_desktop_icons" in self.config else None
        )
        self._last_rb_non_empty, _, _ = query_recycle_bin_state()
        self.theme_key = self.config.get("theme", "aurora")
        if self.theme_key not in AURORA_THEMES:
            self.theme_key = "aurora"
        self.opacity_key = self.config.get("glass_opacity", "standard")
        if self.opacity_key not in GLASS_OPACITY_LEVELS:
            self.opacity_key = "standard"

        self.show_memo = bool(self.config.get("show_memo", False))
        self.memo_pinned = bool(self.config.get("memo_pinned", True))
        self.show_media_capsule = bool(self.config.get("show_media_capsule", True))
        self.show_weather_widget = bool(self.config.get("show_weather_widget", True))
        self.weather_cfg: dict = {
            "city": "北京",
            "lat": 39.9075,
            "lon": 116.39723,
            **dict(self.config.get("weather", {})),
        }
        self.show_mouse_battery_tray = bool(self.config.get("show_mouse_battery_tray", True))
        self.item_orders: dict[str, list[str]] = dict(self.config.get("item_orders", {}))
        self.custom_icons: dict[str, str] = {
            k.lower(): v for k, v in dict(self.config.get("custom_icons", {})).items()
        }
        self.dragged_keys: set[str] = set(self.config.get("dragged_keys", []))
        self.layout_presets: dict[str, dict] = dict(self.config.get("layout_presets", {}))
        self.hotkeys_cfg: dict = {**DEFAULT_HOTKEYS, **dict(self.config.get("hotkeys", {}))}
        self.hotkey_status: dict[str, bool] = {
            "spotlight": True, "file_search": True, "toggle_cards": True, "settings": True
        }
        self.windows: list[AuroraBaseWindow] = []
        self.memo_card: AuroraMemoCard | None = None
        self.media_capsule: AuroraMediaCapsule | None = None
        self.weather_widget: AuroraWeatherWidget | None = None
        self.mouse_battery_tray: MouseBatteryTaskbarWidget | None = None
        self.spotlight: AuroraSpotlightOverlay | None = None
        self.file_search: AuroraFileSearchOverlay | None = None
        self.settings_win: AuroraSettingsWindow | None = None

        GROUPS_DIR.mkdir(parents=True, exist_ok=True)
        if not any(GROUPS_DIR.rglob("*.lnk")):
            scan_and_organize()

        self.partitions: list[dict] = self._init_partitions()
        self.all_groups_meta: dict[str, tuple[str, Path]] = {}
        self._rebuild_groups_meta()

        if FONTS_DIR.exists():
            for fp in sorted(list(FONTS_DIR.glob("*.ttf")) + list(FONTS_DIR.glob("*.otf"))):
                QFontDatabase.addApplicationFont(str(fp))
        self.header_font_family = "Inter"
        self.icon_loader = ShortcutIconLoader(self.custom_icons)

        # 0. Unified Smart Guides & Magnetic Snap Engine (Capsules, Cards, Memo & Clock)
        self.smart_guides = SmartGuideManager(
            widgets_provider=self._all_snap_widgets,
            theme_provider=self.get_current_theme_colors,
            enabled_provider=lambda: self.smart_guides_enabled,
            margin_x=self.LEFT_MARGIN,
            margin_y=self.TOP_MARGIN,
            card_gap=self.CARD_GAP,
            col_gap=self.COL_GAP,
            snap_threshold=10,
        )

        # 1. Native Desktop Clock
        default_clock_cfg = {
            "enabled": True,
            "style": "nordic_modern",
            "use_24h": True,
            "show_seconds": False,
            "scale": 1.0,
            "locked": False,
            "click_through": False,
            "x": None,
            "y": None,
        }
        self.clock_cfg: dict = {**default_clock_cfg, **self.config.get("clock", {})}
        self.clock_widget = AuroraClockWidget(
            clock_cfg=self.clock_cfg,
            theme_provider=self.get_current_theme_colors,
            snap_manager=self.smart_guides,
        )
        self.clock_widget.configChanged.connect(self._on_subcomponent_changed)
        self.clock_widget.openSettingsRequested.connect(lambda: self.open_settings("widgets"))

        # 2. Native Dual-Core Taskbar Transparency Engine
        if "taskbar" in self.config and isinstance(self.config["taskbar"], dict):
            self.taskbar_cfg = self.config["taskbar"]
        else:
            self.taskbar_cfg = import_existing_ttb_config()
        self.taskbar_engine = TaskbarTransparencyEngine(
            self.taskbar_cfg,
            self,
            own_hwnds_provider=self.get_all_hwnds,
        )
        self.taskbar_engine.configChanged.connect(self._on_subcomponent_changed)

        self.windows: list[AuroraBaseWindow] = []
        self.memo_card: AuroraMemoCard | None = None
        self.media_capsule: AuroraMediaCapsule | None = None
        self.weather_widget: AuroraWeatherWidget | None = None
        self.mouse_battery_tray: MouseBatteryTaskbarWidget | None = None
        self._build_all_windows()
        self._sync_memo_card(initial=True)
        self._sync_media_capsule(initial=True)
        self._sync_weather_widget(initial=True)
        self._sync_mouse_battery_tray()
        self._apply_initial_positions()

        # Global Aurora Spotlight Search Overlay (Apps & Commands)
        self.spotlight = AuroraSpotlightOverlay(
            icon_loader=self.icon_loader,
            partitions_provider=lambda: list(self.all_groups_meta.values()),
            launch_callback=launch_item,
            open_loc_callback=lambda p: open_target_location(p, self.icon_loader),
            font_maker=make_apple_font,
            theme_provider=self.get_current_theme_colors,
            settings_callback=lambda: self.open_settings("general"),
            file_search_callback=self.toggle_file_search,
        )

        # Standalone Built-in NTFS Full-Disk File Search Overlay (lazily created on first use)
        self.file_search = None

        # Watch mapping folders for live updates
        self.fs_watcher = QFileSystemWatcher(self)
        self._sync_watcher_paths()
        self._reload_debounce = QTimer(self)
        self._reload_debounce.setSingleShot(True)
        self._reload_debounce.setInterval(300)
        self._reload_debounce.timeout.connect(self._on_fs_changed)
        self.fs_watcher.directoryChanged.connect(lambda _: self._reload_debounce.start())

        # Desktop blank double-click stealth watcher
        self.dbl_watcher = DesktopDoubleClickWatcher(self.get_all_hwnds, self)
        self.dbl_watcher.desktopDoubleClicked.connect(self.toggle_all_visibility)
        if self.double_click_hide:
            self.dbl_watcher.start()

        # Double-Tap Ctrl Spotlight trigger watcher
        self.ctrl_watcher = DoubleCtrlWatcher(self)
        self.ctrl_watcher.doubleCtrlPressed.connect(self.spotlight.toggle_spotlight)
        if self.hotkeys_cfg.get("double_ctrl_spotlight", True):
            self.ctrl_watcher.start()

        # Configurable global hotkeys + Explorer restart & display-change recovery
        self._display_recovery_timer = QTimer(self)
        self._display_recovery_timer.setSingleShot(True)
        self._display_recovery_timer.setInterval(1600)
        self._display_recovery_timer.timeout.connect(self._on_display_topology_settled)

        self.app.screenAdded.connect(lambda _s: self._on_display_topology_changed())
        self.app.screenRemoved.connect(lambda _s: self._on_display_topology_changed())
        self.app.primaryScreenChanged.connect(lambda _s: self._on_display_topology_changed())

        self.hotkey_receiver = HotkeyReceiver(
            self.toggle_all_visibility,
            self.spotlight.toggle_spotlight,
            lambda: self.open_settings("general"),
            self.toggle_hide_desktop_icons,
            self.toggle_memo_card,
            self.force_show_and_showcase,
            self._on_explorer_restarted,
            self._on_display_topology_changed,
            on_file_search=self.toggle_file_search,
        )
        self.hotkey_status = self.hotkey_receiver.apply_hotkeys(
            self.hotkeys_cfg.get("toggle_cards", ""),
            self.hotkeys_cfg.get("spotlight", ""),
            self.hotkeys_cfg.get("settings", ""),
            self.hotkeys_cfg.get("toggle_desktop_icons", ""),
            self.hotkeys_cfg.get("toggle_memo", ""),
            self.hotkeys_cfg.get("file_search", ""),
        )

        # Periodic light z-order guard + cold-boot shell readiness re-pin + memory hygiene
        self.z_guard_timer = QTimer(self)
        self.z_guard_timer.setInterval(5000)
        self.z_guard_timer.timeout.connect(self._enforce_all_bottom)
        self.z_guard_timer.start()
        QTimer.singleShot(2000, self._on_explorer_restarted)
        QTimer.singleShot(6000, self._background_trim_if_idle)

        self._mem_maint_timer = QTimer(self)
        self._mem_maint_timer.setInterval(600_000)
        self._mem_maint_timer.timeout.connect(self._background_trim_if_idle)
        self._mem_maint_timer.start()

        self._setup_tray()

        for w in self.windows:
            w.show()
        if self.memo_card and self.show_memo:
            self.memo_card.show()
        if self.media_capsule and self.show_media_capsule:
            self.media_capsule.show()
        if self.weather_widget and self.show_weather_widget:
            self.weather_widget.show()
        if self.clock_cfg.get("enabled", True):
            self.clock_widget.show()

        # Ensure existing autorun entry uses --autostart so Windows boot stays silent
        if self.is_autorun_enabled():
            self._write_autorun_registry(True)

        if self.hide_desktop_icons is True:
            set_system_desktop_icons_visible(False)

        self._save_config()
        QTimer.singleShot(3500, self._initial_auto_collapse)
        if self._open_panel_on_start:
            QTimer.singleShot(120, lambda: self.open_settings("general"))

    def _on_subcomponent_changed(self):
        self._refresh_tray_labels()
        self._save_config()
        self.stateChanged.emit()

    @property
    def ai_bar(self):
        return self.windows[0] if self.windows else None

    @property
    def cards(self) -> list[CollapsibleAuroraCard]:
        return [w for w in self.windows if isinstance(w, CollapsibleAuroraCard)]

    def get_current_theme_colors(self):
        return AURORA_THEMES[self.theme_key][:3]

    def get_current_glass_opacity(self) -> int:
        return GLASS_OPACITY_LEVELS[self.opacity_key][0]

    def get_custom_order(self, group_key: str) -> list[str]:
        return self.item_orders.get(group_key, [])

    def _on_order_changed(self, group_key: str, new_names: list[str]):
        self.item_orders[group_key] = new_names
        self._save_config()

    def _partition_folder(self, p: dict) -> Path:
        if p.get("kind") == "portal" and p.get("portal_path"):
            return Path(p["portal_path"])
        return GROUPS_DIR / p.get("folder", "Capsule")

    def get_portal_sort(self, group_key: str) -> str:
        p = next((x for x in self.partitions if x["key"] == group_key), None)
        return str((p or {}).get("sort_by") or "mtime_desc")

    def get_portal_max_items(self, group_key: str) -> int:
        p = next((x for x in self.partitions if x["key"] == group_key), None)
        return int((p or {}).get("max_items") or 15)

    def _init_partitions(self) -> list[dict]:
        saved = self.config.get("partitions")
        parts = [dict(p) for p in (saved if isinstance(saved, list) and saved else DEFAULT_PARTITIONS)]

        known_folders = {p["folder"].lower() for p in parts if p.get("folder") and p.get("kind") != "portal"}
        for p in parts:
            if p.get("kind") != "portal" and p.get("folder"):
                (GROUPS_DIR / p["folder"]).mkdir(parents=True, exist_ok=True)

        for sub in sorted(GROUPS_DIR.iterdir(), key=lambda x: x.name.lower()):
            if sub.is_dir() and sub.name.lower() not in known_folders:
                clean_title = re.sub(r"^\d+[_\s-]*", "", sub.name).strip() or sub.name
                parts.append({
                    "key": f"CUSTOM_{sub.name.upper()}",
                    "title": clean_title,
                    "folder": sub.name,
                    "kind": "card",
                })
                known_folders.add(sub.name.lower())
        return parts

    def _rebuild_groups_meta(self):
        self.all_groups_meta.clear()
        for p in self.partitions:
            if p.get("kind") != "portal":
                self.all_groups_meta[p["key"]] = (p["title"], self._partition_folder(p))

    def _sync_watcher_paths(self):
        existing = self.fs_watcher.directories()
        if existing:
            self.fs_watcher.removePaths(existing)
        paths = [str(GROUPS_DIR)]
        for p in self.partitions:
            f = self._partition_folder(p)
            if f.exists():
                paths.append(str(f))
        self.fs_watcher.addPaths(paths)

    def _create_window_for_partition(self, p: dict, is_first_bar: bool = False) -> AuroraBaseWindow:
        g_key = p["key"]
        title = p["title"]
        is_portal = p.get("kind") == "portal"
        folder = self._partition_folder(p)
        if not is_portal:
            folder.mkdir(parents=True, exist_ok=True)
        pinned_map = self.config.get("pinned", {})

        if p.get("kind") == "bar":
            badge = p.get("badge") or title[:2].upper()
            win = AICapsuleBar(
                folder_path=folder,
                icon_loader=self.icon_loader,
                header_font_family=self.header_font_family,
                all_groups=self.all_groups_meta,
                allow_drag_provider=lambda: not self.lock_positions,
                theme_provider=self.get_current_theme_colors,
                opacity_provider=self.get_current_glass_opacity,
                custom_order_provider=self.get_custom_order,
                group_key=g_key,
                title=title,
                badge_text=badge,
                show_search_pill=is_first_bar,
                snap_manager=self.smart_guides,
            )
            win.orderChanged.connect(self._on_order_changed)
            win.spotlightRequested.connect(lambda: self.spotlight.toggle_spotlight())
        else:
            win = CollapsibleAuroraCard(
                group_key=g_key,
                title=title,
                folder_path=folder,
                icon_loader=self.icon_loader,
                header_font_family=self.header_font_family,
                all_groups=self.all_groups_meta,
                pinned=bool(pinned_map.get(g_key, False)),
                allow_drag_provider=lambda: not self.lock_positions,
                theme_provider=self.get_current_theme_colors,
                opacity_provider=self.get_current_glass_opacity,
                custom_order_provider=self.get_custom_order,
                is_portal=is_portal,
                portal_sort_provider=self.get_portal_sort,
                portal_max_provider=self.get_portal_max_items,
                snap_manager=self.smart_guides,
            )
            win.heightAnimated.connect(self.reflow_vertical_stack)
            win.pinToggled.connect(self._on_pin_toggled)
            win.orderChanged.connect(self._on_order_changed)
            win.spotlightRequested.connect(lambda: self.spotlight.toggle_spotlight())

        win.itemMoveRequested.connect(self.move_shortcut_between_groups)
        win.contextActionTriggered.connect(self.handle_context_action)
        win.renameCapsuleRequested.connect(self.rename_capsule_dialog)
        win.deleteCapsuleRequested.connect(self.delete_capsule_dialog)
        win.openSettingsRequested.connect(self.open_settings)
        win.positionChangedByUser.connect(lambda k=g_key: self._on_user_dragged(k))
        return win

    def _build_all_windows(self):
        # Snapshot current pin state so rebuilding windows preserves runtime toggles
        if self.windows:
            pinned_now = dict(self.config.get("pinned", {}))
            for w in self.windows:
                if isinstance(w, CollapsibleAuroraCard):
                    pinned_now[w.group_key] = w.pinned
            self.config["pinned"] = pinned_now

        for w in self.windows:
            w.close()
            w.deleteLater()
        self.windows.clear()
        first_bar_assigned = False
        for p in self.partitions:
            is_first = False
            if p.get("kind") == "bar" and not first_bar_assigned:
                is_first = True
                first_bar_assigned = True
            self.windows.append(self._create_window_for_partition(p, is_first_bar=is_first))

    def _sync_memo_card(self, initial: bool = False):
        if self.show_memo and self.memo_card is None:
            self.memo_card = AuroraMemoCard(
                pinned=self.memo_pinned,
                allow_drag_provider=lambda: not self.lock_positions,
                theme_provider=self.get_current_theme_colors,
                opacity_provider=self.get_current_glass_opacity,
                snap_manager=self.smart_guides,
            )
            self.memo_card.heightAnimated.connect(self.reflow_vertical_stack)
            self.memo_card.pinToggled.connect(self._on_memo_pin_toggled)
            self.memo_card.closeMemoRequested.connect(self.toggle_memo_card)
            self.memo_card.positionChangedByUser.connect(lambda: self._on_user_dragged("__AURORA_MEMO__"))
            if not initial and self.visible_state:
                self.reflow_vertical_stack()
                self.memo_card.show()
        elif not self.show_memo and self.memo_card is not None:
            self.memo_card.close()
            self.memo_card.deleteLater()
            self.memo_card = None
            self.reflow_vertical_stack()

    def set_show_memo(self, show: bool):
        show = bool(show)
        if self.show_memo == show:
            return
        self.show_memo = show
        self._sync_memo_card(initial=False)
        if hasattr(self, "act_memo_tray"):
            self.act_memo_tray.blockSignals(True)
            self.act_memo_tray.setChecked(self.show_memo)
            self.act_memo_tray.blockSignals(False)
        self._save_config()
        self.stateChanged.emit()

    def toggle_memo_card(self):
        self.set_show_memo(not self.show_memo)

    def _on_memo_pin_toggled(self, pinned: bool):
        self.memo_pinned = pinned
        self._save_config()

    def _sync_media_capsule(self, initial: bool = False):
        if self.show_media_capsule and self.media_capsule is None:
            self.media_capsule = AuroraMediaCapsule(
                allow_drag_provider=lambda: not self.lock_positions,
                theme_provider=self.get_current_theme_colors,
                opacity_provider=self.get_current_glass_opacity,
                snap_manager=self.smart_guides,
            )
            self.media_capsule.closeMediaRequested.connect(self.toggle_media_capsule)
            self.media_capsule.heightAnimated.connect(self.reflow_vertical_stack)
            self.media_capsule.expandStateChanged.connect(lambda _exp: self._enforce_desktop_z_order())
            self.media_capsule.positionChangedByUser.connect(lambda: self._on_user_dragged("__AURORA_MEDIA__"))
            if not initial and self.visible_state:
                self.reflow_vertical_stack()
                self.media_capsule.show()
        elif not self.show_media_capsule and self.media_capsule is not None:
            self.media_capsule.shutdown()
            self.media_capsule.close()
            self.media_capsule.deleteLater()
            self.media_capsule = None
            self.reflow_vertical_stack()

    def set_show_media_capsule(self, show: bool):
        show = bool(show)
        if self.show_media_capsule == show:
            return
        self.show_media_capsule = show
        self._sync_media_capsule(initial=False)
        if hasattr(self, "act_media_tray"):
            self.act_media_tray.blockSignals(True)
            self.act_media_tray.setChecked(self.show_media_capsule)
            self.act_media_tray.blockSignals(False)
        self._save_config()
        self.stateChanged.emit()

    def toggle_media_capsule(self):
        self.set_show_media_capsule(not self.show_media_capsule)

    def _on_weather_city_changed(self, cfg: dict):
        self.weather_cfg = dict(cfg)
        self._save_config()

    def _sync_weather_widget(self, initial: bool = False):
        if self.show_weather_widget and self.weather_widget is None:
            self.weather_widget = AuroraWeatherWidget(
                weather_cfg=self.weather_cfg,
                allow_drag_provider=lambda: not self.lock_positions,
                theme_provider=self.get_current_theme_colors,
                opacity_provider=self.get_current_glass_opacity,
                snap_manager=self.smart_guides,
            )
            self.weather_widget.closeWeatherRequested.connect(self.toggle_weather_widget)
            self.weather_widget.cityConfigChanged.connect(self._on_weather_city_changed)
            self.weather_widget.positionChangedByUser.connect(lambda: self._on_user_dragged("__AURORA_WEATHER__"))
            if not initial and self.visible_state:
                self._place_widget_default_right(self.weather_widget, y_offset=206)
                self.weather_widget.show()
        elif not self.show_weather_widget and self.weather_widget is not None:
            self.weather_widget.shutdown()
            self.weather_widget.close()
            self.weather_widget.deleteLater()
            self.weather_widget = None
            self.reflow_vertical_stack()

    def set_show_weather_widget(self, show: bool):
        show = bool(show)
        if self.show_weather_widget == show:
            return
        self.show_weather_widget = show
        self._sync_weather_widget(initial=False)
        if hasattr(self, "act_weather_tray"):
            self.act_weather_tray.blockSignals(True)
            self.act_weather_tray.setChecked(self.show_weather_widget)
            self.act_weather_tray.blockSignals(False)
        self._save_config()
        self.stateChanged.emit()

    def toggle_weather_widget(self):
        self.set_show_weather_widget(not self.show_weather_widget)

    def _is_taskbar_visually_dark(self) -> bool:
        return self.taskbar_engine._effective_mode_key() in ("clear", "acrylic_clear", "aurora_glass")

    def _sync_mouse_battery_tray(self):
        if self.show_mouse_battery_tray and self.mouse_battery_tray is None:
            self.mouse_battery_tray = MouseBatteryTaskbarWidget(
                is_dark_taskbar_provider=self._is_taskbar_visually_dark,
                parent=None,
            )
            self.mouse_battery_tray.hideRequested.connect(lambda: self.set_show_mouse_battery_tray(False))
            self.mouse_battery_tray.start()
        elif not self.show_mouse_battery_tray and self.mouse_battery_tray is not None:
            self.mouse_battery_tray.shutdown()
            self.mouse_battery_tray.deleteLater()
            self.mouse_battery_tray = None

    def set_show_mouse_battery_tray(self, show: bool):
        show = bool(show)
        if self.show_mouse_battery_tray == show:
            return
        self.show_mouse_battery_tray = show
        self._sync_mouse_battery_tray()
        if hasattr(self, "act_mouse_bat_tray"):
            self.act_mouse_bat_tray.blockSignals(True)
            self.act_mouse_bat_tray.setChecked(self.show_mouse_battery_tray)
            self.act_mouse_bat_tray.blockSignals(False)
        self._save_config()
        self.stateChanged.emit()

    def toggle_mouse_battery_tray(self):
        self.set_show_mouse_battery_tray(not self.show_mouse_battery_tray)

    def _place_widget_default_right(self, w: AuroraBaseWindow, y_offset: int):
        saved_pos = self.config.get("positions", {})
        if w.group_key in saved_pos and len(saved_pos[w.group_key]) == 2:
            w.move(int(saved_pos[w.group_key][0]), int(saved_pos[w.group_key][1]))
            self.dragged_keys.add(w.group_key)
            return
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        rx = ((avail.x() + avail.width()) if avail else 1920) - w.width() - self.LEFT_MARGIN
        ry = (avail.y() if avail else 0) + y_offset
        w.move(max(8, rx), max(8, ry))
        self.dragged_keys.add(w.group_key)

    def _load_config(self) -> dict:
        if CONFIG_PATH.exists():
            try:
                return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"pinned": {"RESEARCH_DEV": False, "PLAY_SOCIAL": False, "TOOLS_NET": False}}

    def _save_config(self):
        positions = {w.group_key: [w.x(), w.y()] for w in self.windows}
        if self.memo_card is not None:
            positions["__AURORA_MEMO__"] = [self.memo_card.x(), self.memo_card.y()]
        if self.media_capsule is not None:
            positions["__AURORA_MEDIA__"] = list(self.media_capsule.compact_anchor_pos())
        if self.weather_widget is not None:
            positions["__AURORA_WEATHER__"] = [self.weather_widget.x(), self.weather_widget.y()]
        pinned = dict(self.config.get("pinned", {}))
        for w in self.windows:
            if isinstance(w, CollapsibleAuroraCard):
                pinned[w.group_key] = w.pinned
        self.config["pinned"] = pinned

        data = {
            "partitions": self.partitions,
            "pinned": pinned,
            "theme": self.theme_key,
            "glass_opacity": self.opacity_key,
            "show_memo": self.show_memo,
            "memo_pinned": self.memo_pinned,
            "show_media_capsule": self.show_media_capsule,
            "show_weather_widget": self.show_weather_widget,
            "weather": self.weather_cfg,
            "show_mouse_battery_tray": self.show_mouse_battery_tray,
            "double_click_hide": self.double_click_hide,
            "hotkeys": self.hotkeys_cfg,
            "custom_icons": self.custom_icons,
            "clock": self.clock_cfg,
            "taskbar": self.taskbar_cfg,
            "item_orders": self.item_orders,
            "lock_positions": self.lock_positions,
            "smart_guides": self.smart_guides_enabled,
            "dragged_keys": sorted(self.dragged_keys),
            "positions": positions,
            "layout_presets": self.layout_presets,
        }
        if self.hide_desktop_icons is not None:
            data["hide_desktop_icons"] = self.hide_desktop_icons
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _all_stackable_windows(self) -> list[AuroraBaseWindow]:
        wins = list(self.windows)
        if self.memo_card is not None and self.show_memo:
            wins.append(self.memo_card)
        if self.media_capsule is not None and self.show_media_capsule:
            wins.append(self.media_capsule)
        if self.weather_widget is not None and self.show_weather_widget:
            wins.append(self.weather_widget)
        return wins

    def _all_snap_widgets(self) -> list[QWidget]:
        widgets: list[QWidget] = list(self._all_stackable_windows())
        if hasattr(self, "clock_widget") and self.clock_widget is not None:
            widgets.append(self.clock_widget)
        return widgets

    def _apply_initial_positions(self):
        saved_pos = self.config.get("positions", {})
        if self.weather_widget is not None and "__AURORA_WEATHER__" not in saved_pos:
            self._place_widget_default_right(self.weather_widget, y_offset=206)
        self.reflow_vertical_stack()
        for w in self._all_stackable_windows():
            if w.group_key in self.dragged_keys and w.group_key in saved_pos:
                wx, wy = saved_pos[w.group_key]
                w.move(wx, wy)

    def reset_to_left_golden_layout(self, save: bool = True):
        self.dragged_keys.clear()
        self.reflow_vertical_stack()
        if save:
            self._save_config()

    def get_builtin_layout_presets(self) -> list[tuple[str, str]]:
        return [
            ("left_golden", "📐 左侧黄金纵列（默认经典）"),
            ("dual_wings", "🪽 双翼对称分栏（左右卡片 + 居中时钟）"),
            ("zen_minimal", "🌿 极简留白模式（自动卷起 + 居中时钟）"),
        ]

    def apply_builtin_layout(self, preset_key: str):
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        left_x = (avail.x() if avail else 0) + self.LEFT_MARGIN
        top_y = (avail.y() if avail else 0) + self.TOP_MARGIN
        right_edge = (avail.x() + avail.width() if avail else 1920) - self.LEFT_MARGIN
        center_x = (avail.x() + avail.width() // 2) if avail else 960

        if preset_key == "left_golden":
            self.dragged_keys.clear()
            self.reflow_vertical_stack()
            self.clock_widget._reset_top_right()
            self._save_config()
            self.stateChanged.emit()
            return

        if preset_key == "dual_wings":
            self.dragged_keys.clear()
            all_wins = self._all_stackable_windows()
            bars = [w for w in all_wins if isinstance(w, AICapsuleBar)]
            cards = [w for w in all_wins if not isinstance(w, AICapsuleBar)]

            left_y = top_y
            for b in bars:
                b.move(left_x, left_y)
                self.dragged_keys.add(b.group_key)
                left_y += b.height() + self.CARD_GAP + 2

            right_y = top_y
            half = (len(cards) + 1) // 2
            for w in cards[:half]:
                w.move(left_x, left_y)
                self.dragged_keys.add(w.group_key)
                dh = w.desired_stack_height() if hasattr(w, "desired_stack_height") else w.height()
                left_y += dh + self.CARD_GAP
            for w in cards[half:]:
                rx = max(left_x, right_edge - w.width())
                w.move(rx, right_y)
                self.dragged_keys.add(w.group_key)
                dh = w.desired_stack_height() if hasattr(w, "desired_stack_height") else w.height()
                right_y += dh + self.CARD_GAP

            # Center clock horizontally near top
            clk_x = int(center_x - self.clock_widget.width() // 2)
            clk_y = top_y
            self.clock_cfg["x"] = clk_x
            self.clock_cfg["y"] = clk_y
            self.clock_widget.move(clk_x, clk_y)
            self._save_config()
            self.stateChanged.emit()
            return

        if preset_key == "zen_minimal":
            self.dragged_keys.clear()
            for c in self.cards:
                c.pinned = False
                c.collapse_card(force=True)
                c.update()
            if self.memo_card is not None:
                self.memo_card.pinned = False
                self.memo_card.collapse_card(force=True)
                self.memo_card.update()
            self.reflow_vertical_stack()
            # Center clock prominently in upper-middle focal area
            clk_x = int(center_x - self.clock_widget.width() // 2)
            clk_y = (avail.y() if avail else 0) + max(48, int((avail.height() if avail else 1040) * 0.14))
            self.clock_cfg["x"] = clk_x
            self.clock_cfg["y"] = clk_y
            self.clock_widget.move(clk_x, clk_y)
            self._save_config()
            self.stateChanged.emit()

    def save_layout_preset(self, name: str) -> bool:
        clean = name.strip()
        if not clean:
            return False
        positions = {w.group_key: [w.x(), w.y()] for w in self._all_stackable_windows()}
        pinned = {c.group_key: bool(c.pinned) for c in self.cards}
        self.layout_presets[clean] = {
            "positions": positions,
            "dragged_keys": sorted(self.dragged_keys),
            "pinned": pinned,
            "clock": {
                "x": self.clock_widget.x(),
                "y": self.clock_widget.y(),
                "enabled": bool(self.clock_cfg.get("enabled", True)),
            },
            "show_memo": bool(self.show_memo),
            "memo_pinned": bool(self.memo_pinned),
        }
        self._save_config()
        self.stateChanged.emit()
        return True

    def apply_layout_preset(self, name: str) -> bool:
        preset = self.layout_presets.get(name)
        if not isinstance(preset, dict):
            return False

        if "show_memo" in preset:
            self.set_show_memo(bool(preset["show_memo"]))
        if "memo_pinned" in preset and self.memo_card is not None:
            self.memo_pinned = bool(preset["memo_pinned"])
            self.memo_card.pinned = self.memo_pinned
            self.memo_card.update()

        pinned_map = preset.get("pinned", {})
        for c in self.cards:
            if c.group_key in pinned_map:
                c.pinned = bool(pinned_map[c.group_key])
                if c.pinned:
                    c.expand_card()
                else:
                    c.collapse_card(force=True)
                c.update()

        self.dragged_keys = set(preset.get("dragged_keys", []))
        self.reflow_vertical_stack()

        saved_pos = preset.get("positions", {})
        for w in self._all_stackable_windows():
            if w.group_key in saved_pos and len(saved_pos[w.group_key]) == 2:
                wx, wy = int(saved_pos[w.group_key][0]), int(saved_pos[w.group_key][1])
                w.move(wx, wy)
                self.dragged_keys.add(w.group_key)

        clk = preset.get("clock")
        if isinstance(clk, dict):
            if "enabled" in clk:
                self.clock_widget._set_enabled(bool(clk["enabled"]))
            if clk.get("x") is not None and clk.get("y") is not None:
                cx, cy = int(clk["x"]), int(clk["y"])
                self.clock_cfg["x"] = cx
                self.clock_cfg["y"] = cy
                self.clock_widget.move(cx, cy)

        self._save_config()
        self.stateChanged.emit()
        return True

    def delete_layout_preset(self, name: str) -> bool:
        if name not in self.layout_presets:
            return False
        self.layout_presets.pop(name, None)
        self._save_config()
        self.stateChanged.emit()
        return True

    def reflow_vertical_stack(self):
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        start_x = (avail.x() if avail else 0) + self.LEFT_MARGIN
        start_y = (avail.y() if avail else 0) + self.TOP_MARGIN
        max_bottom = (avail.bottom() - 12) if avail else 1380

        col_x = start_x
        curr_y = start_y
        updates: list[tuple[int, int, int, int, int]] = []

        for idx, w in enumerate(self._all_stackable_windows()):
            if w.group_key in self.dragged_keys:
                if hasattr(w, "desired_stack_height"):
                    dh = w.desired_stack_height()
                    if w.height() != dh:
                        updates.append((int(w.winId()), w.x(), w.y(), w.width(), dh))
                continue

            target_h = w.desired_stack_height() if hasattr(w, "desired_stack_height") else w.height()
            if curr_y > start_y and (curr_y + target_h > max_bottom):
                col_x += self.CARD_W + self.COL_GAP
                curr_y = start_y

            is_media_island_active = (
                w is self.media_capsule and (w._expanded or w._animating_expand)
            )
            if not is_media_island_active:
                if w.x() != col_x or w.y() != curr_y:
                    updates.append((int(w.winId()), col_x, curr_y, w.width(), w.height()))

            extra_gap = 2 if idx == 0 else 0
            curr_y += target_h + self.CARD_GAP + extra_gap

        if updates:
            batch_defer_window_rects(updates)

    def set_aurora_theme(self, theme_key: str):
        if theme_key not in AURORA_THEMES:
            return
        self.theme_key = theme_key
        for w in self._all_stackable_windows():
            w.update()
        self.clock_widget.refresh()
        self._refresh_tray_labels()
        self._save_config()
        self.stateChanged.emit()

    def set_glass_opacity(self, opacity_key: str):
        if opacity_key not in GLASS_OPACITY_LEVELS:
            return
        self.opacity_key = opacity_key
        for w in self._all_stackable_windows():
            w.update()
        self._save_config()
        self.stateChanged.emit()

    # =========================================================================
    # Settings Center & Partition / Icon / Hotkey Management APIs
    # =========================================================================
    def ensure_file_search(self) -> AuroraFileSearchOverlay:
        if self.file_search is None:
            self.file_search = AuroraFileSearchOverlay(
                icon_loader=self.icon_loader,
                launch_callback=launch_item,
                open_loc_callback=lambda p: open_target_location(p, self.icon_loader),
                font_maker=make_apple_font,
                theme_provider=self.get_current_theme_colors,
                switch_to_apps_callback=lambda: self.spotlight.toggle_spotlight(),
            )
        return self.file_search

    def toggle_file_search(self):
        self.ensure_file_search().toggle_file_search()

    def get_memory_stats_mb(self) -> tuple[float, float]:
        return get_process_memory_mb()

    def optimize_memory(self) -> tuple[float, float]:
        if self.file_search is not None and not self.file_search.isVisible():
            self.file_search.release_if_idle()
        if self.spotlight is not None and not self.spotlight.isVisible():
            self.spotlight.result_list.set_entries([])
        self.icon_loader.trim_mem_cache()
        gc.collect()
        return trim_process_working_set(run_gc=False)

    def _background_trim_if_idle(self):
        if (
            (self.settings_win is None or not self.settings_win.isVisible())
            and (self.spotlight is None or not self.spotlight.isVisible())
            and (self.file_search is None or not self.file_search.isVisible())
        ):
            if self.file_search is not None:
                self.file_search.release_if_idle()
            trim_process_working_set(run_gc=True)

    def _on_settings_closed(self):
        self.settings_win = None
        QTimer.singleShot(250, lambda: trim_process_working_set(run_gc=True))

    def open_settings(self, page_key: str = "general", target: object = None):
        if self.spotlight.isVisible():
            self.spotlight.dismiss()
        if self.file_search is not None and self.file_search.isVisible():
            self.file_search.dismiss()
        user32.AllowSetForegroundWindow(ASFW_ANY)
        if self.settings_win is None:
            self.settings_win = AuroraSettingsWindow(self)
        self.settings_win.navigate_to(page_key, target)
        if self.settings_win.isMinimized():
            self.settings_win.showNormal()
        else:
            self.settings_win.show()
        self.settings_win.raise_()
        self.settings_win.activateWindow()

    def get_partition_items(self, group_key: str) -> list[Path]:
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        if not part:
            return []
        folder = self._partition_folder(part)
        if part.get("kind") == "portal":
            return list_portal_items(folder, self.get_portal_sort(group_key), self.get_portal_max_items(group_key))
        return sort_group_items(group_key, list_valid_partition_items(folder), self.get_custom_order(group_key))

    def is_partition_pinned(self, group_key: str) -> bool:
        win = next((w for w in self.windows if w.group_key == group_key), None)
        if isinstance(win, CollapsibleAuroraCard):
            return bool(win.pinned)
        return bool(self.config.get("pinned", {}).get(group_key, False))

    def add_partition(
        self,
        title: str,
        kind: str,
        badge: str = "",
        portal_path: str = "",
        sort_by: str = "mtime_desc",
        max_items: int = 15,
    ) -> dict:
        safe_slug = re.sub(r'[<>:"/\\|?*\s]+', "_", title).strip("_") or "Capsule"
        next_idx = len(self.partitions) + 1
        folder_name = f"{next_idx:02d}_{safe_slug}"
        while (GROUPS_DIR / folder_name).exists():
            next_idx += 1
            folder_name = f"{next_idx:02d}_{safe_slug}"

        key = f"CAP_{next_idx:02d}_{safe_slug.upper()}"
        norm_kind = kind if kind in ("card", "bar", "portal") else "card"
        part: dict = {
            "key": key,
            "title": title,
            "folder": folder_name,
            "kind": norm_kind,
        }
        if norm_kind == "bar":
            part["badge"] = (badge or title[:2]).upper()
        elif norm_kind == "portal":
            part["portal_path"] = portal_path
            part["sort_by"] = sort_by or "mtime_desc"
            part["max_items"] = int(max_items or 15)
        else:
            (GROUPS_DIR / folder_name).mkdir(parents=True, exist_ok=True)
        if norm_kind == "bar":
            (GROUPS_DIR / folder_name).mkdir(parents=True, exist_ok=True)

        self.partitions.append(part)
        self._rebuild_groups_meta()
        self._sync_watcher_paths()

        has_bar = any(isinstance(w, AICapsuleBar) and w.show_search_pill for w in self.windows)
        win = self._create_window_for_partition(part, is_first_bar=(norm_kind == "bar" and not has_bar))
        if isinstance(win, CollapsibleAuroraCard):
            win.pinned = True
        self.windows.append(win)
        self.reload_all_groups()
        self.reflow_vertical_stack()
        if self.visible_state:
            win.show()
        self._save_config()
        self.stateChanged.emit()
        return part

    def create_new_capsule_dialog(self):
        dlg = NewCapsuleDialog()
        if dlg.exec() != NewCapsuleDialog.Accepted:
            return
        title, kind = dlg.get_result()
        p_path, p_sort, p_max = dlg.get_portal_options()
        self.add_partition(title, kind, portal_path=p_path, sort_by=p_sort, max_items=p_max)

    def update_partition(
        self,
        group_key: str,
        *,
        title: str | None = None,
        kind: str | None = None,
        badge: str | None = None,
        pinned: bool | None = None,
        portal_path: str | None = None,
        sort_by: str | None = None,
        max_items: int | None = None,
    ):
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        win = next((w for w in self.windows if w.group_key == group_key), None)
        if not part or not win:
            return

        old_kind = part.get("kind", "card")
        new_kind = kind if kind in ("card", "bar", "portal") else old_kind
        if title:
            part["title"] = title
        part["kind"] = new_kind
        if new_kind == "bar":
            part["badge"] = (badge or part.get("badge") or part["title"][:2]).upper()
        elif new_kind == "portal":
            if portal_path:
                part["portal_path"] = portal_path
            if sort_by:
                part["sort_by"] = sort_by
            if max_items is not None:
                part["max_items"] = int(max_items)

        if pinned is not None:
            self.config.setdefault("pinned", {})[group_key] = bool(pinned)

        self._rebuild_groups_meta()
        self._sync_watcher_paths()

        if new_kind != old_kind or (new_kind == "portal" and portal_path):
            self._build_all_windows()
            self._apply_initial_positions()
            if self.visible_state:
                for w in self.windows:
                    w.show()
        else:
            win.title = part["title"]
            if isinstance(win, AICapsuleBar):
                win.badge_text = part.get("badge", part["title"][:2].upper())
            elif isinstance(win, CollapsibleAuroraCard) and pinned is not None:
                win.pinned = bool(pinned)
                if win.pinned:
                    win.expand_card()
                else:
                    win.collapse_card(force=True)
            win.update()
            self.reload_all_groups()

        self._save_config()
        self.stateChanged.emit()

    def move_partition(self, group_key: str, delta: int) -> bool:
        idx = next((i for i, p in enumerate(self.partitions) if p["key"] == group_key), -1)
        target_idx = idx + delta
        if idx < 0 or not (0 <= target_idx < len(self.partitions)):
            return False

        other_key = self.partitions[target_idx]["key"]
        self.partitions[idx], self.partitions[target_idx] = self.partitions[target_idx], self.partitions[idx]
        self.windows[idx], self.windows[target_idx] = self.windows[target_idx], self.windows[idx]
        self.dragged_keys.discard(group_key)
        self.dragged_keys.discard(other_key)

        # Ensure only the topmost horizontal bar shows the Spotlight pill
        first_bar_seen = False
        for w in self.windows:
            if isinstance(w, AICapsuleBar):
                want_pill = not first_bar_seen
                first_bar_seen = True
                if w.show_search_pill != want_pill:
                    w.show_search_pill = want_pill
                    w.reload_items()

        self._rebuild_groups_meta()
        self.reflow_vertical_stack()
        self._save_config()
        self.stateChanged.emit()
        return True

    def rename_capsule_dialog(self, group_key: str):
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        if not part:
            return
        dlg = QInputDialog()
        dlg.setStyleSheet(DIALOG_QSS)
        dlg.setWindowTitle("重命名极光胶囊")
        dlg.setLabelText("请输入新的胶囊标题 / 徽标：")
        dlg.setTextValue(part.get("badge", part["title"]) if part.get("kind") == "bar" else part["title"])
        if dlg.exec() != QInputDialog.Accepted:
            return
        new_title = dlg.textValue().strip()
        if not new_title:
            return
        if part.get("kind") == "bar":
            self.update_partition(group_key, title=f"{new_title} 悬浮胶囊栏", badge=new_title[:3])
        else:
            self.update_partition(group_key, title=new_title)

    def delete_capsule_dialog(self, group_key: str, parent_widget: QWidget | None = None):
        if len(self.partitions) <= 1:
            return
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        win = next((w for w in self.windows if w.group_key == group_key), None)
        if not part or not win:
            return

        is_portal = part.get("kind") == "portal"
        box = QMessageBox(parent_widget)
        box.setStyleSheet(DIALOG_QSS)
        box.setWindowTitle("删除极光胶囊")
        if is_portal:
            box.setText(f"确定要移除文件夹映射胶囊「{part['title']}」吗？\n（仅解除桌面胶囊映射，绝不修改或删除原文件夹内的任何文件）")
        else:
            box.setText(f"确定要移除胶囊「{part['title']}」吗？\n（内部快捷方式将安全移入 Removed_Backup 备份夹，绝不删除原程序）")
        btn_yes = box.addButton("确认移除", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() != btn_yes:
            return

        if not is_portal:
            folder = GROUPS_DIR / part["folder"]
            if folder.exists():
                for item in list(folder.iterdir()):
                    if item.is_file() or item.is_dir():
                        safe_remove_shortcut(item)
                try:
                    folder.rmdir()
                except OSError:
                    pass

        self.partitions = [p for p in self.partitions if p["key"] != group_key]
        self.dragged_keys.discard(group_key)
        self.item_orders.pop(group_key, None)
        self.windows.remove(win)
        win.close()
        win.deleteLater()

        self._rebuild_groups_meta()
        self._sync_watcher_paths()
        self.reload_all_groups()
        self.reflow_vertical_stack()
        self._save_config()
        self.stateChanged.emit()

    def add_files_to_partition(self, parent_widget: QWidget, group_key: str) -> bool:
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        if not part:
            return False
        if prompt_add_items_to_folder(parent_widget, GROUPS_DIR / part["folder"]):
            self.reload_all_groups()
            self.stateChanged.emit()
            return True
        return False

    def add_dir_to_partition(self, parent_widget: QWidget, group_key: str) -> bool:
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        if not part:
            return False
        if prompt_add_directory_to_folder(parent_widget, GROUPS_DIR / part["folder"]):
            self.reload_all_groups()
            self.stateChanged.emit()
            return True
        return False

    def open_partition_folder(self, group_key: str):
        part = next((p for p in self.partitions if p["key"] == group_key), None)
        if part:
            folder = self._partition_folder(part)
            if part.get("kind") != "portal":
                folder.mkdir(parents=True, exist_ok=True)
            if folder.exists():
                subprocess.Popen(["explorer.exe", str(folder)])

    def are_desktop_icons_hidden(self) -> bool:
        return not are_system_desktop_icons_visible()

    def set_hide_desktop_icons(self, hide: bool):
        hide = bool(hide)
        self.hide_desktop_icons = hide
        set_system_desktop_icons_visible(not hide)
        self._refresh_tray_labels()
        self._save_config()
        self.stateChanged.emit()

    def toggle_hide_desktop_icons(self):
        self.set_hide_desktop_icons(not self.are_desktop_icons_hidden())

    def open_data_root(self):
        subprocess.Popen(["explorer.exe", str(DATA_ROOT)])

    def set_item_custom_icon(self, item_path: Path, src_icon_file: Path) -> bool:
        out_name = self.icon_loader.import_custom_icon(src_icon_file)
        if not out_name:
            return False
        rel = item_rel_key(item_path)
        self.custom_icons[rel] = out_name
        self.icon_loader.set_custom_icons(self.custom_icons)
        self.reload_all_groups()
        self._save_config()
        self.stateChanged.emit()
        return True

    def clear_item_custom_icon(self, item_path: Path):
        rel = item_rel_key(item_path)
        if rel in self.custom_icons:
            self.custom_icons.pop(rel, None)
            self.icon_loader.set_custom_icons(self.custom_icons)
            self.reload_all_groups()
            self._save_config()
            self.stateChanged.emit()

    def rename_partition_item(self, item_path: Path, new_name: str) -> Path | None:
        if not item_path.exists():
            return None
        for ch in '<>:"/\\|?*':
            new_name = new_name.replace(ch, "")
        new_name = new_name.strip()
        if not new_name:
            return None
        suffix = item_path.suffix if item_path.is_file() else ""
        new_path = item_path.with_name(f"{new_name}{suffix}")
        if new_path == item_path:
            return item_path
        if new_path.exists():
            return None

        old_rel = item_rel_key(item_path)
        old_filename = item_path.name
        try:
            item_path.rename(new_path)
        except OSError:
            return None

        new_rel = item_rel_key(new_path)
        if old_rel in self.custom_icons:
            self.custom_icons[new_rel] = self.custom_icons.pop(old_rel)
            self.icon_loader.set_custom_icons(self.custom_icons)

        for grp_k, order_list in self.item_orders.items():
            self.item_orders[grp_k] = [new_path.name if n == old_filename else n for n in order_list]

        self.reload_all_groups()
        self._save_config()
        self.stateChanged.emit()
        return new_path

    def open_item_location(self, item_path: Path):
        open_target_location(item_path, self.icon_loader)

    def remove_partition_item(self, item_path: Path):
        rel = item_rel_key(item_path)
        self.custom_icons.pop(rel, None)
        self.icon_loader.set_custom_icons(self.custom_icons)
        safe_remove_shortcut(item_path)
        self.reload_all_groups()
        self._save_config()
        self.stateChanged.emit()

    def clear_icon_cache(self):
        self.icon_loader.invalidate(clear_disk_cache=True)
        self.reload_all_groups()

    def update_hotkeys(
        self,
        *,
        double_ctrl_spotlight: bool | None = None,
        spotlight: str | None = None,
        file_search: str | None = None,
        toggle_cards: str | None = None,
        toggle_desktop_icons: str | None = None,
        toggle_memo: str | None = None,
        settings: str | None = None,
    ) -> dict[str, bool]:
        if double_ctrl_spotlight is not None:
            self.hotkeys_cfg["double_ctrl_spotlight"] = bool(double_ctrl_spotlight)
            if double_ctrl_spotlight:
                self.ctrl_watcher.start()
            else:
                self.ctrl_watcher.stop()
        if spotlight is not None:
            self.hotkeys_cfg["spotlight"] = spotlight.strip()
        if file_search is not None:
            self.hotkeys_cfg["file_search"] = file_search.strip()
        if toggle_cards is not None:
            self.hotkeys_cfg["toggle_cards"] = toggle_cards.strip()
        if toggle_desktop_icons is not None:
            self.hotkeys_cfg["toggle_desktop_icons"] = toggle_desktop_icons.strip()
        if toggle_memo is not None:
            self.hotkeys_cfg["toggle_memo"] = toggle_memo.strip()
        if settings is not None:
            self.hotkeys_cfg["settings"] = settings.strip()

        self.hotkey_status = self.hotkey_receiver.apply_hotkeys(
            self.hotkeys_cfg.get("toggle_cards", ""),
            self.hotkeys_cfg.get("spotlight", ""),
            self.hotkeys_cfg.get("settings", ""),
            self.hotkeys_cfg.get("toggle_desktop_icons", ""),
            self.hotkeys_cfg.get("toggle_memo", ""),
            self.hotkeys_cfg.get("file_search", ""),
        )
        self._refresh_tray_labels()
        self._save_config()
        return self.hotkey_status

    def reset_default_hotkeys(self) -> dict[str, bool]:
        return self.update_hotkeys(
            double_ctrl_spotlight=DEFAULT_HOTKEYS["double_ctrl_spotlight"],
            spotlight=DEFAULT_HOTKEYS["spotlight"],
            file_search=DEFAULT_HOTKEYS["file_search"],
            toggle_cards=DEFAULT_HOTKEYS["toggle_cards"],
            toggle_desktop_icons=DEFAULT_HOTKEYS["toggle_desktop_icons"],
            toggle_memo=DEFAULT_HOTKEYS["toggle_memo"],
            settings=DEFAULT_HOTKEYS["settings"],
        )

    def set_double_click_hide(self, enabled: bool):
        self.double_click_hide = bool(enabled)
        if self.double_click_hide:
            self.dbl_watcher.start()
        else:
            self.dbl_watcher.stop()
        self._save_config()
        self.stateChanged.emit()

    def set_lock_positions(self, locked: bool):
        self.lock_positions = bool(locked)
        self._save_config()
        self.stateChanged.emit()

    def set_smart_guides_enabled(self, enabled: bool):
        self.smart_guides_enabled = bool(enabled)
        if not self.smart_guides_enabled:
            self.smart_guides.end_drag()
        self._save_config()
        self.stateChanged.emit()

    def _on_fs_changed(self):
        known_folders = {p["folder"].lower() for p in self.partitions if p.get("folder") and p.get("kind") != "portal"}
        added_new = False
        if GROUPS_DIR.exists():
            for sub in sorted(GROUPS_DIR.iterdir(), key=lambda x: x.name.lower()):
                if sub.is_dir() and sub.name.lower() not in known_folders:
                    clean_title = re.sub(r"^\d+[_\s-]*", "", sub.name).strip() or sub.name
                    part = {
                        "key": f"CUSTOM_{sub.name.upper()}",
                        "title": clean_title,
                        "folder": sub.name,
                        "kind": "card",
                    }
                    self.partitions.append(part)
                    known_folders.add(sub.name.lower())
                    self._rebuild_groups_meta()
                    win = self._create_window_for_partition(part)
                    self.windows.append(win)
                    if self.visible_state:
                        win.show()
                    added_new = True

        if added_new:
            self._sync_watcher_paths()
            self._save_config()

        self.reload_all_groups()
        self.stateChanged.emit()

    def _initial_auto_collapse(self):
        for c in self.cards:
            if not c.pinned and not c.underMouse():
                c.collapse_card()
        if self.memo_card and not self.memo_card.pinned and not self.memo_card.underMouse():
            self.memo_card.collapse_card()

    def _on_pin_toggled(self, group_key: str, pinned: bool):
        self._save_config()
        self.stateChanged.emit()

    def _on_user_dragged(self, group_key: str):
        self.dragged_keys.add(group_key)
        self._save_config()

    def get_all_hwnds(self) -> set[int]:
        hwnds = {int(w.winId()) for w in self._all_stackable_windows()}
        if hasattr(self, "clock_widget") and self.clock_widget.isVisible():
            hwnds.add(int(self.clock_widget.winId()))
        if self.spotlight is not None and self.spotlight.isVisible():
            hwnds.add(int(self.spotlight.winId()))
        if self.file_search is not None and self.file_search.isVisible():
            hwnds.add(int(self.file_search.winId()))
        if self.settings_win is not None and self.settings_win.isVisible():
            hwnds.add(int(self.settings_win.winId()))
        return hwnds

    def _on_display_topology_changed(self):
        """Immediately pause DWM/taskbar mutations when a monitor connects/disconnects to prevent gray-screen hangs."""
        self.smart_guides.end_drag(immediate=True)
        if self.spotlight is not None and self.spotlight.isVisible():
            self.spotlight.dismiss()
        if self.file_search is not None and self.file_search.isVisible():
            self.file_search.dismiss()
        # Pause Win32 taskbar DWM calls while Windows/Explorer rebuilds display topology
        self.taskbar_engine.pause_for_display_change(2.2)
        self._display_recovery_timer.start()

    def _rescue_widget_onto_visible_screen(self, w: QWidget, prefer_top_right: bool = False):
        primary = QGuiApplication.primaryScreen()
        if not primary:
            return
        avail = primary.availableGeometry()
        rect = w.frameGeometry()
        if QGuiApplication.screenAt(rect.center()) is not None:
            return
        if prefer_top_right:
            nx = max(avail.x() + 12, avail.x() + avail.width() - w.width() - 28)
            ny = avail.y() + 22
        else:
            nx = max(avail.x() + self.LEFT_MARGIN, min(avail.x() + avail.width() - w.width() - 12, rect.x()))
            ny = max(avail.y() + self.TOP_MARGIN, min(avail.y() + avail.height() - w.height() - 12, rect.y()))
        w.move(int(nx), int(ny))

    def _on_display_topology_settled(self):
        """After monitor hot-plug/unplug settles, cleanly rebuild Acrylic surfaces, re-pin desktop hosts, and rescue off-screen widgets."""
        if not QGuiApplication.screens():
            return

        # 1. Reflow non-dragged cards and rescue any dragged widgets stranded on a disconnected monitor
        self.reflow_vertical_stack()
        for w in self._all_stackable_windows():
            if w.group_key in self.dragged_keys:
                self._rescue_widget_onto_visible_screen(w, prefer_top_right=False)
            if w.isVisible():
                w.ensure_native_desktop_style(reset_surface=True)
                w.update()

        if self.clock_widget.isVisible():
            self._rescue_widget_onto_visible_screen(self.clock_widget, prefer_top_right=True)
            self.clock_widget.ensure_desktop_pinned()
            self.clock_widget.refresh()

        if self.spotlight is not None:
            self.spotlight._acrylic_ready = False
        if self.file_search is not None:
            self.file_search._acrylic_ready = False

        # 2. Re-apply taskbar transparency safely after the pause window expires
        QTimer.singleShot(800, lambda: self.taskbar_engine.apply_all(force_reset_blur=True))

    def _on_explorer_restarted(self):
        """Re-pin all desktop widgets, re-show tray, and re-apply taskbar transparency after cold boot or Explorer restart."""
        for w in self._all_stackable_windows():
            if w.isVisible():
                w.ensure_native_desktop_style(reset_surface=True)
        if self.clock_widget.isVisible():
            self.clock_widget.ensure_desktop_pinned()
        if self.hide_desktop_icons is True:
            set_system_desktop_icons_visible(False)
        self.taskbar_engine.apply_all()
        if hasattr(self, "tray") and not self.tray.isVisible():
            self.tray.show()

    def _enforce_desktop_z_order(self):
        if self._display_recovery_timer.isActive():
            return

        # First HWND sent to HWND_BOTTOM ends up highest among desktop widgets; last ends up lowest.
        media_on_top = (
            self.visible_state
            and self.media_capsule is not None
            and self.media_capsule.isVisible()
            and (self.media_capsule._expanded or self.media_capsule._animating_expand)
        )
        if media_on_top:
            send_to_bottom(int(self.media_capsule.winId()))

        if self.visible_state:
            for w in self._all_stackable_windows():
                if media_on_top and w is self.media_capsule:
                    continue
                send_to_bottom(int(w.winId()))

        if self.clock_widget.isVisible():
            send_to_bottom(int(self.clock_widget.winId()))

    def _enforce_all_bottom(self):
        if self._display_recovery_timer.isActive():
            return
        # Refresh Recycle Bin dynamic empty/full icon if state changed externally
        rb_now, _, _ = query_recycle_bin_state()
        if rb_now != self._last_rb_non_empty:
            self._last_rb_non_empty = rb_now
            for w in self.windows:
                for tile in w.findChildren(AuroraIconTile):
                    if tile._is_recycle_bin:
                        tile.refresh_dynamic_icon()

        self._enforce_desktop_z_order()

    def force_show_and_showcase(self):
        if not self.visible_state:
            self.toggle_all_visibility()
        for c in self.cards:
            c.expand_card()
        QTimer.singleShot(4000, self._initial_auto_collapse)

    def toggle_all_visibility(self):
        self.visible_state = not self.visible_state
        for w in self._all_stackable_windows():
            if self.visible_state:
                w.fade_in()
            else:
                w.fade_out()
        self._refresh_tray_labels()
        self.stateChanged.emit()

    def move_shortcut_between_groups(self, src_path: Path, target_group_key: str) -> Path | None:
        if target_group_key not in self.all_groups_meta or not src_path.exists():
            return None
        dest_folder = self.all_groups_meta[target_group_key][1]
        dest_path = dest_folder / src_path.name
        if dest_path.resolve() == src_path.resolve():
            return src_path

        old_rel = item_rel_key(src_path)
        try:
            shutil.move(str(src_path), str(dest_path))
        except Exception:
            shutil.copy2(str(src_path), str(dest_path))

        new_rel = item_rel_key(dest_path)
        if old_rel in self.custom_icons:
            self.custom_icons[new_rel] = self.custom_icons.pop(old_rel)
            self.icon_loader.set_custom_icons(self.custom_icons)
            self._save_config()

        self.reload_all_groups()
        self.stateChanged.emit()
        return dest_path

    def reload_all_groups(self):
        for w in self.windows:
            w.all_groups = self.all_groups_meta
            w.reload_items()
        self.reflow_vertical_stack()

    def handle_context_action(self, action_name: str):
        if action_name == "create_capsule":
            self.create_new_capsule_dialog()
        elif action_name == "toggle_memo":
            self.toggle_memo_card()
        elif action_name == "reset_layout":
            self.reset_to_left_golden_layout()
        elif action_name == "toggle_visibility":
            self.toggle_all_visibility()
        elif action_name == "pin_all":
            for c in self.cards:
                c.pinned = True
                c.expand_card()
                c.update()
            self._save_config()
            self.stateChanged.emit()
        elif action_name == "unpin_all":
            for c in self.cards:
                c.pinned = False
                c.collapse_card(force=True)
                c.update()
            self._save_config()
            self.stateChanged.emit()

    def is_autorun_enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REG_PATH, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, AUTORUN_KEY_NAME)
                if not val:
                    return False
        except OSError:
            return False

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_REG_PATH, 0, winreg.KEY_READ) as skey:
                bval, _ = winreg.QueryValueEx(skey, AUTORUN_KEY_NAME)
                if isinstance(bval, bytes) and len(bval) > 0 and (bval[0] & 1) == 1:
                    return False
        except OSError:
            pass
        return True

    def _write_autorun_registry(self, checked: bool):
        if getattr(sys, "frozen", False):
            exe_cmd = f'"{sys.executable}" --autostart'
        else:
            exe_cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --autostart'

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
                if checked:
                    winreg.SetValueEx(key, AUTORUN_KEY_NAME, 0, winreg.REG_SZ, exe_cmd)
                else:
                    try:
                        winreg.DeleteValue(key, AUTORUN_KEY_NAME)
                    except OSError:
                        pass
            if checked:
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_REG_PATH, 0, winreg.KEY_SET_VALUE) as skey:
                    winreg.SetValueEx(skey, AUTORUN_KEY_NAME, 0, winreg.REG_BINARY, b"\x02" + b"\x00" * 11)
        except OSError:
            pass

    def set_autorun(self, checked: bool):
        self._write_autorun_registry(checked)
        self.stateChanged.emit()

    # =========================================================================
    # Clean, Grouped System Tray Menu (heavy settings live in AuroraSettingsWindow)
    # =========================================================================
    def _setup_tray(self):
        icon_file = ICON_ICO_PATH if ICON_ICO_PATH.exists() else ICON_PNG_PATH
        tray_icon = QIcon(str(icon_file)) if icon_file.exists() else self.app.style().standardIcon(self.app.style().StandardPixmap.SP_DesktopIcon)

        self.tray = QSystemTrayIcon(tray_icon, self)

        self.update_checker = UpdateChecker(APP_VERSION, self)
        self.update_checker.checkStarted.connect(self._on_update_check_started)
        self.update_checker.checkFinished.connect(self._on_update_check_finished)
        self.update_checker.updateFound.connect(self._on_update_found)
        self.update_checker.upToDate.connect(self._on_update_up_to_date)
        self.update_checker.checkFailed.connect(self._on_update_check_failed)

        menu = QMenu()
        menu.setStyleSheet(MENU_QSS)

        self.act_settings = menu.addAction("⚙️ 打开极光主控台...")
        self.act_settings.triggered.connect(lambda: self.open_settings("general"))

        self.act_spot = menu.addAction("🔍 极光应用搜索")
        self.act_spot.triggered.connect(self.spotlight.toggle_spotlight)

        self.act_file_search = menu.addAction("📂 全盘文件秒搜")
        self.act_file_search.triggered.connect(self.toggle_file_search)

        menu.addSeparator()

        self.act_desk_icons = menu.addAction("✨ 接管纯净桌面 (隐藏系统图标)")
        self.act_desk_icons.setCheckable(True)
        self.act_desk_icons.setChecked(self.are_desktop_icons_hidden())
        self.act_desk_icons.triggered.connect(self.set_hide_desktop_icons)

        self.act_vis = menu.addAction("🙈 隐藏全部桌面卡片")
        self.act_vis.triggered.connect(self.toggle_all_visibility)

        widgets_menu = menu.addMenu("🧩 桌面组件")
        widgets_menu.setStyleSheet(MENU_QSS)

        self.act_media_tray = widgets_menu.addAction("🎵 极光媒体播放胶囊")
        self.act_media_tray.setCheckable(True)
        self.act_media_tray.setChecked(self.show_media_capsule)
        self.act_media_tray.triggered.connect(self.set_show_media_capsule)

        self.act_weather_tray = widgets_menu.addAction("🌤 极光天气小组件")
        self.act_weather_tray.setCheckable(True)
        self.act_weather_tray.setChecked(self.show_weather_widget)
        self.act_weather_tray.triggered.connect(self.set_show_weather_widget)

        self.act_clock_tray = widgets_menu.addAction("🕒 桌面艺术时钟")
        self.act_clock_tray.setCheckable(True)
        self.act_clock_tray.setChecked(bool(self.clock_cfg.get("enabled", True)))
        self.act_clock_tray.triggered.connect(lambda checked: self.clock_widget._set_enabled(bool(checked)))

        self.act_memo_tray = widgets_menu.addAction("📝 极光速记便签")
        self.act_memo_tray.setCheckable(True)
        self.act_memo_tray.setChecked(self.show_memo)
        self.act_memo_tray.triggered.connect(self.set_show_memo)

        self.act_mouse_bat_tray = widgets_menu.addAction("🖱️ 任务栏鼠标电量")
        self.act_mouse_bat_tray.setCheckable(True)
        self.act_mouse_bat_tray.setChecked(self.show_mouse_battery_tray)
        self.act_mouse_bat_tray.triggered.connect(self.set_show_mouse_battery_tray)

        look_menu = menu.addMenu("🎨 外观与任务栏")
        look_menu.setStyleSheet(MENU_QSS)

        theme_grp = QActionGroup(menu)
        theme_grp.setExclusive(True)
        self._tray_theme_actions: dict = {}
        for t_key, (_, _, _, t_label) in AURORA_THEMES.items():
            a = look_menu.addAction(t_label)
            a.setCheckable(True)
            a.setChecked(t_key == self.theme_key)
            theme_grp.addAction(a)
            a.triggered.connect(lambda checked=False, k=t_key: self.set_aurora_theme(k))
            self._tray_theme_actions[t_key] = a

        look_menu.addSeparator()

        tb_grp = QActionGroup(menu)
        tb_grp.setExclusive(True)
        self._tray_tb_actions: dict = {}
        cur_tb_mode = self.taskbar_cfg.get("mode", "clear")
        for m_key, (m_label, _) in TASKBAR_MODES.items():
            a = look_menu.addAction(m_label)
            a.setCheckable(True)
            a.setChecked(m_key == cur_tb_mode)
            tb_grp.addAction(a)
            a.triggered.connect(lambda checked=False, k=m_key: self.taskbar_engine._set_mode(k))
            self._tray_tb_actions[m_key] = a

        menu.addSeparator()

        self.act_opt_mem = menu.addAction("🧹 释放后台内存")
        self.act_opt_mem.triggered.connect(self._on_tray_optimize_memory)

        self.act_update = menu.addAction("🔄 检查更新")
        self.act_update.triggered.connect(self.update_checker.check)

        act_quit = menu.addAction("🚪 退出 AuroraDesktop")
        act_quit.triggered.connect(self.quit_app)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self._refresh_tray_labels()
        self.tray.show()

    def _on_tray_optimize_memory(self):
        ws, priv = self.optimize_memory()
        if hasattr(self, "tray"):
            self.tray.showMessage(
                "Aurora Desktop",
                f"后台内存已清理完成（工作集 {ws:.1f} MB / 专用内存 {priv:.1f} MB）",
                QSystemTrayIcon.Information,
                2500,
            )

    def _refresh_tray_labels(self):
        spot_hk = self.hotkeys_cfg.get("spotlight", "")
        dbl_ctrl = self.hotkeys_cfg.get("double_ctrl_spotlight", True)
        spot_hints = []
        if dbl_ctrl:
            spot_hints.append("双击 Ctrl")
        if spot_hk:
            spot_hints.append(format_hotkey_label(spot_hk))
        spot_suffix = f" ({' / '.join(spot_hints)})" if spot_hints else ""

        tog_hk = self.hotkeys_cfg.get("toggle_cards", "")
        tog_suffix = f" ({format_hotkey_label(tog_hk)})" if tog_hk else ""

        desk_hk = self.hotkeys_cfg.get("toggle_desktop_icons", "")
        desk_suffix = f" ({format_hotkey_label(desk_hk)})" if desk_hk else ""

        memo_hk = self.hotkeys_cfg.get("toggle_memo", "")
        memo_suffix = f" ({format_hotkey_label(memo_hk)})" if memo_hk else ""

        file_hk = self.hotkeys_cfg.get("file_search", "")
        file_suffix = f" ({format_hotkey_label(file_hk)})" if file_hk else ""

        if hasattr(self, "act_spot"):
            self.act_spot.setText(f"🔍 极光应用搜索{spot_suffix}")
        if hasattr(self, "act_file_search"):
            self.act_file_search.setText(f"📂 全盘文件秒搜{file_suffix}")
        if hasattr(self, "act_desk_icons"):
            self.act_desk_icons.blockSignals(True)
            self.act_desk_icons.setChecked(self.are_desktop_icons_hidden())
            self.act_desk_icons.setText(f"✨ 接管纯净桌面 (隐藏系统图标){desk_suffix}")
            self.act_desk_icons.blockSignals(False)
        if hasattr(self, "act_memo_tray"):
            self.act_memo_tray.blockSignals(True)
            self.act_memo_tray.setChecked(self.show_memo)
            self.act_memo_tray.setText(f"📝 极光速记便签{memo_suffix}")
            self.act_memo_tray.blockSignals(False)
        if hasattr(self, "act_clock_tray"):
            self.act_clock_tray.blockSignals(True)
            self.act_clock_tray.setChecked(bool(self.clock_cfg.get("enabled", True)))
            self.act_clock_tray.blockSignals(False)
        if hasattr(self, "act_media_tray"):
            self.act_media_tray.blockSignals(True)
            self.act_media_tray.setChecked(self.show_media_capsule)
            self.act_media_tray.blockSignals(False)
        if hasattr(self, "act_weather_tray"):
            self.act_weather_tray.blockSignals(True)
            self.act_weather_tray.setChecked(self.show_weather_widget)
            self.act_weather_tray.blockSignals(False)
        if hasattr(self, "act_mouse_bat_tray"):
            self.act_mouse_bat_tray.blockSignals(True)
            self.act_mouse_bat_tray.setChecked(self.show_mouse_battery_tray)
            self.act_mouse_bat_tray.blockSignals(False)
        if hasattr(self, "_tray_theme_actions"):
            for k, act in self._tray_theme_actions.items():
                act.blockSignals(True)
                act.setChecked(k == self.theme_key)
                act.blockSignals(False)
        if hasattr(self, "_tray_tb_actions"):
            cur_tb_mode = self.taskbar_cfg.get("mode", "clear")
            for k, act in self._tray_tb_actions.items():
                act.blockSignals(True)
                act.setChecked(k == cur_tb_mode)
                act.blockSignals(False)
        if hasattr(self, "act_vis"):
            verb = "🙈 隐藏全部桌面卡片" if self.visible_state else "✨ 显示全部桌面卡片"
            self.act_vis.setText(f"{verb}{tog_suffix}")
        if hasattr(self, "tray"):
            self.tray.setToolTip(
                f"Aurora Desktop v{APP_VERSION} · 极光毛玻璃桌面套件\n"
                f"全局搜索{spot_suffix or '：托盘唤出'} | 右键打开设置中心"
            )

    def _on_update_check_started(self):
        if hasattr(self, "act_update"):
            self.act_update.setEnabled(False)
            self.act_update.setText("⏳ 正在检查更新...")

    def _on_update_check_finished(self):
        if hasattr(self, "act_update"):
            self.act_update.setEnabled(True)
            self.act_update.setText("🔄 检查更新")

    def _show_update_box(self, title: str, text: str, icon=QMessageBox.Information, ask_open: bool = False) -> bool:
        parent = self.settings_win if (self.settings_win and self.settings_win.isVisible()) else None
        box = QMessageBox(parent)
        box.setStyleSheet(DIALOG_QSS)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setText(text)
        if ask_open:
            btn_yes = box.addButton("前往下载页", QMessageBox.AcceptRole)
            box.addButton("稍后再说", QMessageBox.RejectRole)
            box.exec()
            return box.clickedButton() == btn_yes
        box.addButton("知道了", QMessageBox.AcceptRole)
        box.exec()
        return False

    def _on_update_found(self, tag: str, url: str):
        if self._show_update_box(
            "Aurora Desktop 更新",
            f"发现新版本 {tag}（当前 v{APP_VERSION}），是否前往下载页？",
            icon=QMessageBox.Information,
            ask_open=True,
        ):
            webbrowser.open(url)

    def _on_update_up_to_date(self):
        self._show_update_box("Aurora Desktop", f"当前 v{APP_VERSION} 已是最新版本 ✨")

    def _on_update_check_failed(self, err: str):
        self._show_update_box("Aurora Desktop", f"检查更新失败：{err}", icon=QMessageBox.Warning)

    def rescan_desktop_shortcuts(self) -> int:
        summary = scan_and_organize()
        self.reload_all_groups()
        self.stateChanged.emit()
        return sum(len(v) for v in summary.values())

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_settings("general")
        elif reason == QSystemTrayIcon.MiddleClick:
            self.toggle_all_visibility()

    def quit_app(self):
        # Safely restore native Windows desktop icons if Aurora was hiding them
        if self.hide_desktop_icons:
            set_system_desktop_icons_visible(True)
        self._mem_maint_timer.stop()
        self.z_guard_timer.stop()
        self.dbl_watcher.stop()
        self.ctrl_watcher.stop()
        self.hotkey_receiver.cleanup()
        if self.settings_win is not None:
            self.settings_win.close()
        if self.media_capsule is not None:
            self.media_capsule.shutdown()
            self.media_capsule.close()
        if self.weather_widget is not None:
            self.weather_widget.shutdown()
            self.weather_widget.close()
        if self.mouse_battery_tray is not None:
            self.mouse_battery_tray.shutdown()
        self.smart_guides.close()
        self.spotlight.close()
        if self.file_search is not None:
            self.file_search.shutdown()
            self.file_search.close()
        self.clock_widget.close()
        self.tray.hide()
        self.app.quit()


def acquire_single_instance_mutex(silent_autostart: bool = False) -> int:
    desk_name = "".join(ch if ch.isalnum() else "_" for ch in get_current_desktop_name())
    mutex_name = f"Local\\AuroraDesktop_SingleInstance_{desk_name}_v2"
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    mutex = kernel32.CreateMutexW(None, False, mutex_name)
    ERROR_ALREADY_EXISTS = 183
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if not silent_autostart and WM_AURORA_OPEN_PANEL:
            user32.AllowSetForegroundWindow(ASFW_ANY)
            user32.PostMessageW(HWND_BROADCAST, WM_AURORA_OPEN_PANEL, 0, 0)
        elif WM_AURORA_SHOW:
            user32.PostMessageW(HWND_BROADCAST, WM_AURORA_SHOW, 0, 0)
        sys.exit(0)
    return mutex


def main():
    silent_autostart = ("--autostart" in sys.argv or "--minimized" in sys.argv)
    _mutex = acquire_single_instance_mutex(silent_autostart=silent_autostart)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("AuroraDesktop")
    app.setStyleSheet("""
        QToolTip {
            background-color: rgba(14, 20, 36, 242);
            color: rgba(255, 255, 255, 248);
            border: 1px solid rgba(45, 212, 191, 130);
            border-radius: 8px;
            padding: 5px 10px;
            font-family: "Inter", "Noto Sans SC", "Microsoft YaHei UI";
            font-size: 11px;
            font-weight: 500;
        }
    """)

    if ICON_ICO_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_ICO_PATH)))

    controller = AuroraController(app, open_panel_on_start=(not silent_autostart))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
