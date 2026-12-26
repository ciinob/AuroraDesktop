# -*- coding: utf-8 -*-
"""Aurora Desktop Settings Center.

Centralized VisionOS / macOS-inspired dark glass settings window covering:
  1. General & Performance (desktop takeover, autostart, layout presets, live RAM cleaner, updates)
  2. Desktop Widgets (media capsule, weather & city picker, quick memo, mouse battery, artistic clock)
  3. Capsules & Groups (create, rename, switch bar/card/portal kind, reorder, delete, add items)
  4. Custom Icons & Items (lazy-loaded high-DPI icon customizer, rename, move, cache reset)
  5. Global Hotkeys (interactive shortcut recorder with conflict detection + Double-Ctrl toggle)
  6. Appearance & Taskbar (visual theme swatch cards, segmented opacity/taskbar controls)
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from clock_widget import CLOCK_STYLES
from headset_control_widget import SonyInzoneControlPanel
from icon_extractor import format_display_name
from mouse_control_widget import LogitechMouseControlPanel
from paths import APP_VERSION, DATA_ROOT, GROUPS_DIR, ICON_ICO_PATH, ICON_PNG_PATH
from taskbar_engine import TASKBAR_MODES
from tx_control_widget import TxControlPanel
from volume_mixer import VOLUME_MIXER_ICON_STYLES
from wallpaper_panel import AuroraWallpaperControlPanel
from widgets import (
    AURORA_THEMES,
    DIALOG_QSS,
    GLASS_OPACITY_LEVELS,
    MENU_QSS,
    NewCapsuleDialog,
    SYSTEM_SHELL_ITEMS,
    create_system_shell_shortcut,
    extract_vibrant_accent,
    make_apple_font,
)
from win32_utils import apply_dark_title_bar, format_hotkey_label

if TYPE_CHECKING:
    from main import AuroraController


SETTINGS_QSS = """
QWidget#SettingsRoot {
    background-color: #090f1d;
    color: #f1f5f9;
    font-family: "Inter", "Noto Sans SC", "Microsoft YaHei UI";
    font-size: 13px;
}
QFrame#Sidebar {
    background-color: #0c1322;
    border-right: 1px solid rgba(255, 255, 255, 18);
}
QLabel#VersionPill {
    background-color: rgba(45, 212, 191, 28);
    color: #5eead4;
    border: 1px solid rgba(45, 212, 191, 80);
    border-radius: 6px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 700;
}
QLabel#SidebarMemPill {
    background-color: rgba(255, 255, 255, 10);
    color: #cbd5e1;
    border: 1px solid rgba(255, 255, 255, 16);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton.quickBtn {
    background-color: #141f35;
    color: #dbeafe;
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 8px;
    padding: 6px 8px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton.quickBtn:hover {
    background-color: #1c2b47;
    border: 1px solid rgba(45, 212, 191, 105);
    color: #ffffff;
}
QPushButton.navBtn {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 10px 14px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
}
QPushButton.navBtn:hover {
    background-color: rgba(255, 255, 255, 9);
    color: #e2e8f0;
}
QPushButton.navBtn:checked {
    background-color: rgba(45, 212, 191, 30);
    border: 1px solid rgba(45, 212, 191, 105);
    color: #5eead4;
    font-weight: 600;
}
QFrame.sectionCard {
    background-color: #11192c;
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 14px;
}
QFrame.rowDivider {
    background-color: rgba(255, 255, 255, 14);
    max-height: 1px;
    min-height: 1px;
}
QFrame#SegmentedWrap {
    background-color: #0b1220;
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 10px;
}
QPushButton.segBtn {
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton.segBtn:hover {
    color: #e2e8f0;
    background-color: rgba(255, 255, 255, 8);
}
QPushButton.segBtn:checked {
    background-color: rgba(45, 212, 191, 36);
    border: 1px solid rgba(45, 212, 191, 120);
    color: #5eead4;
    font-weight: 600;
}
QLabel.pageTitle {
    color: #f8fafc;
    font-size: 21px;
    font-weight: 700;
}
QLabel.pageSub {
    color: #94a3b8;
    font-size: 12px;
}
QLabel.cardHeader {
    color: #5eead4;
    font-size: 12px;
    font-weight: 700;
}
QLabel.rowTitle {
    color: #f1f5f9;
    font-size: 13px;
    font-weight: 500;
}
QLabel.rowDesc {
    color: #94a3b8;
    font-size: 11px;
}
QLabel.hkBadge {
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 4px 1px;
}
QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 65);
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(45, 212, 191, 145);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QLineEdit, QComboBox {
    background-color: #162138;
    color: #f8fafc;
    border: 1px solid rgba(148, 163, 184, 48);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid rgba(45, 212, 191, 170);
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #141e33;
    color: #f8fafc;
    selection-background-color: rgba(45, 212, 191, 68);
    border: 1px solid rgba(45, 212, 191, 110);
    outline: 0;
}
QListWidget {
    background-color: #0c1322;
    color: #e2e8f0;
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 12px;
    padding: 5px;
    outline: 0;
}
QListWidget::item {
    border-radius: 8px;
    padding: 8px 10px;
    margin: 2px 2px;
}
QListWidget::item:hover {
    background-color: rgba(255, 255, 255, 10);
}
QListWidget::item:selected {
    background-color: rgba(45, 212, 191, 38);
    color: #ffffff;
    border: 1px solid rgba(45, 212, 191, 110);
}
QPushButton {
    background-color: #19243b;
    color: #e2e8f0;
    border: 1px solid rgba(255, 255, 255, 24);
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #243350;
    border: 1px solid rgba(45, 212, 191, 95);
}
QPushButton:disabled {
    background-color: #131b2c;
    color: #64748b;
    border: 1px solid rgba(255, 255, 255, 10);
}
QPushButton#primaryBtn {
    background-color: #14b8a6;
    color: #04131a;
    border: none;
    font-weight: 600;
}
QPushButton#primaryBtn:hover {
    background-color: #2dd4bf;
}
QPushButton#dangerBtn {
    background-color: rgba(239, 68, 68, 24);
    color: #fca5a5;
    border: 1px solid rgba(239, 68, 68, 80);
}
QPushButton#dangerBtn:hover {
    background-color: rgba(239, 68, 68, 52);
    color: #ffffff;
}
"""


class AuroraToggleSwitch(QWidget):
    """Smooth iOS / VisionOS style pill toggle switch with subtle active glow."""
    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, animate: bool = False):
        checked = bool(checked)
        if self._checked == checked:
            return
        self._checked = checked
        self._anim.stop()
        if animate:
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if checked else 0.0)
            self._anim.start()
        else:
            self._pos = 1.0 if checked else 0.0
            self.update()

    def _on_anim(self, val):
        self._pos = float(val)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        off_c = QColor("#334155")
        on_c = QColor("#14b8a6")
        p = self._pos
        bg = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * p),
            int(off_c.green() + (on_c.green() - off_c.green()) * p),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * p),
        )
        bd_col = QColor(94, 234, 212, int(35 + 110 * p))
        painter.setPen(QPen(bd_col, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(r, 11.0, 11.0)

        knob_d = 18.0
        kx = 3.0 + p * (self.width() - knob_d - 6.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(kx, 3.0, knob_d, knob_d))


class SegmentedPillControl(QFrame):
    """Horizontal segmented pill selector for compact one-click choices."""

    valueChanged = Signal(object)

    def __init__(self, options: list[tuple[object, str]], parent=None):
        super().__init__(parent)
        self.setObjectName("SegmentedWrap")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[tuple[object, QPushButton]] = []

        for val, label in options:
            btn = QPushButton(label)
            btn.setProperty("class", "segBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self._group.addButton(btn)
            self._buttons.append((val, btn))
            lay.addWidget(btn)
            btn.clicked.connect(lambda _=False, v=val: self.valueChanged.emit(v))

    def set_value(self, value: object, float_tol: float | None = None):
        for val, btn in self._buttons:
            matched = (
                abs(float(val) - float(value)) < float_tol
                if float_tol is not None and isinstance(val, (int, float)) and isinstance(value, (int, float))
                else val == value
            )
            btn.blockSignals(True)
            btn.setChecked(matched)
            btn.blockSignals(False)


class ThemeSwatchCard(QPushButton):
    """Visual 3-stop Aurora gradient swatch card for selecting color themes."""

    def __init__(self, theme_key: str, c1: QColor, c_mid: QColor, c2: QColor, label: str, parent=None):
        super().__init__(parent)
        self.theme_key = theme_key
        self._c1 = QColor(c1)
        self._c_mid = QColor(c_mid)
        self._c2 = QColor(c2)
        self._label = label
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(66)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        checked = self.isChecked()
        hovered = self.underMouse()

        if checked:
            bg = QColor("#16233b")
            bd = QColor(self._c1)
            bd.setAlpha(220)
            pen_w = 1.6
        elif hovered:
            bg = QColor("#141e33")
            bd = QColor(255, 255, 255, 58)
            pen_w = 1.1
        else:
            bg = QColor("#0d1424")
            bd = QColor(255, 255, 255, 22)
            pen_w = 1.0

        painter.setBrush(bg)
        painter.setPen(QPen(bd, pen_w))
        painter.drawRoundedRect(rect, 11.0, 11.0)

        # Gradient swatch pill on top
        bar_rect = QRectF(12.0, 11.0, self.width() - 24.0, 14.0)
        grad = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
        grad.setColorAt(0.0, self._c1)
        grad.setColorAt(0.5, self._c_mid)
        grad.setColorAt(1.0, self._c2)
        painter.setBrush(grad)
        painter.setPen(QPen(QColor(255, 255, 255, 45), 0.8))
        painter.drawRoundedRect(bar_rect, 7.0, 7.0)

        # Label + active check indicator
        painter.setFont(make_apple_font(12, QFont.DemiBold if checked else QFont.Medium))
        painter.setPen(QColor("#f8fafc") if checked else QColor("#cbd5e1"))
        txt_rect = QRectF(12.0, 32.0, self.width() - 42.0, 24.0)
        painter.drawText(txt_rect, Qt.AlignLeft | Qt.AlignVCenter, self._label)

        if checked:
            painter.setFont(make_apple_font(12, QFont.Bold))
            painter.setPen(self._c1)
            painter.drawText(QRectF(self.width() - 30.0, 32.0, 18.0, 24.0), Qt.AlignCenter, "✓")


def _qt_key_to_token(key: int) -> str | None:
    if Qt.Key_A <= key <= Qt.Key_Z:
        return chr(ord("A") + (key - Qt.Key_A))
    if Qt.Key_0 <= key <= Qt.Key_9:
        return chr(ord("0") + (key - Qt.Key_0))
    if Qt.Key_F1 <= key <= Qt.Key_F12:
        return f"F{key - Qt.Key_F1 + 1}"
    mapping = {
        Qt.Key_QuoteLeft: "~",
        Qt.Key_AsciiTilde: "~",
        Qt.Key_Space: "Space",
        Qt.Key_Tab: "Tab",
        Qt.Key_Return: "Enter",
        Qt.Key_Enter: "Enter",
        Qt.Key_Minus: "-",
        Qt.Key_Equal: "=",
        Qt.Key_BracketLeft: "[",
        Qt.Key_BracketRight: "]",
        Qt.Key_Backslash: "\\",
        Qt.Key_Semicolon: ";",
        Qt.Key_Apostrophe: "'",
        Qt.Key_Comma: ",",
        Qt.Key_Period: ".",
        Qt.Key_Slash: "/",
        Qt.Key_Up: "Up",
        Qt.Key_Down: "Down",
        Qt.Key_Left: "Left",
        Qt.Key_Right: "Right",
        Qt.Key_Home: "Home",
        Qt.Key_End: "End",
        Qt.Key_PageUp: "PageUp",
        Qt.Key_PageDown: "PageDown",
        Qt.Key_Insert: "Insert",
        Qt.Key_Delete: "Delete",
    }
    return mapping.get(key)


class HotkeyRecorderButton(QPushButton):
    """Interactive click-to-record global shortcut button."""
    hotkeyChanged = Signal(str)

    def __init__(self, spec: str = "", parent=None):
        super().__init__(parent)
        self._spec = spec
        self._recording = False
        self.setMinimumWidth(164)
        self.setCursor(Qt.PointingHandCursor)
        self._refresh_text()
        self.clicked.connect(self._start_recording)

    def spec(self) -> str:
        return self._spec

    def set_spec(self, spec: str):
        self._spec = spec or ""
        self._recording = False
        self._refresh_text()

    def _refresh_text(self):
        if self._recording:
            self.setText("请按下组合键... (Esc 取消)")
            self.setStyleSheet(
                "background-color: rgba(45, 212, 191, 45); color: #5eead4; "
                "border: 1px solid #2dd4bf; font-weight: 600;"
            )
        else:
            self.setText(format_hotkey_label(self._spec) if self._spec else "未设置（点击录制）")
            self.setStyleSheet("")

    def _start_recording(self):
        self._recording = True
        self._refresh_text()
        self.setFocus(Qt.MouseFocusReason)

    def focusOutEvent(self, event):
        if self._recording:
            self._recording = False
            self._refresh_text()
        super().focusOutEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        if not self._recording:
            super().keyPressEvent(event)
            return

        key = event.key()
        if key == Qt.Key_Escape:
            self._recording = False
            self._refresh_text()
            event.accept()
            return
        if key == Qt.Key_Backspace:
            self._spec = ""
            self._recording = False
            self._refresh_text()
            self.hotkeyChanged.emit("")
            event.accept()
            return

        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            event.accept()
            return

        token = _qt_key_to_token(key)
        if not token:
            event.accept()
            return

        mods = event.modifiers()
        parts: list[str] = []
        if mods & Qt.ControlModifier:
            parts.append("Ctrl")
        if mods & Qt.AltModifier:
            parts.append("Alt")
        if mods & Qt.ShiftModifier:
            parts.append("Shift")
        if mods & Qt.MetaModifier:
            parts.append("Win")

        is_fn = token.startswith("F") and token[1:].isdigit()
        if not parts and not is_fn:
            self.setText("需包含 Ctrl / Alt / Shift / Win")
            event.accept()
            return

        parts.append(token)
        new_spec = "+".join(parts)
        self._spec = new_spec
        self._recording = False
        self._refresh_text()
        self.hotkeyChanged.emit(new_spec)
        event.accept()


class IconPreviewBadge(QWidget):
    """High-DPI glass tile preview showing how an icon & its adaptive glow look on the desktop."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(96, 96)
        self._pixmap = QPixmap()
        self._accent = QColor("#2dd4bf")

    def set_pixmap(self, pm: QPixmap):
        self._pixmap = pm
        self._accent = extract_vibrant_accent(pm)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)

        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        c1 = QColor(self._accent)
        c1.setAlpha(58)
        c2 = QColor("#0f172a")
        c2.setAlpha(220)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)

        border = QColor(self._accent)
        border.setAlpha(140)
        painter.setBrush(grad)
        painter.setPen(QPen(border, 1.2))
        painter.drawRoundedRect(rect, 18.0, 18.0)

        if not self._pixmap.isNull():
            isz = 56.0
            ix = (self.width() - isz) / 2.0
            iy = (self.height() - isz) / 2.0
            painter.drawPixmap(QRectF(ix, iy, isz, isz), self._pixmap, QRectF(self._pixmap.rect()))


def _make_card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setProperty("class", "sectionCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(11)
    if title:
        hdr = QLabel(title)
        hdr.setProperty("class", "cardHeader")
        lay.addWidget(hdr)
    return card, lay


def _add_divider(lay: QVBoxLayout):
    div = QFrame()
    div.setProperty("class", "rowDivider")
    div.setFrameShape(QFrame.HLine)
    lay.addWidget(div)


def _make_setting_row(title: str, desc: str, right_widget: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(14)
    txt_col = QVBoxLayout()
    txt_col.setSpacing(2)
    lbl_t = QLabel(title)
    lbl_t.setProperty("class", "rowTitle")
    txt_col.addWidget(lbl_t)
    if desc:
        lbl_d = QLabel(desc)
        lbl_d.setProperty("class", "rowDesc")
        lbl_d.setWordWrap(True)
        txt_col.addWidget(lbl_d)
    row.addLayout(txt_col, 1)
    row.addWidget(right_widget, 0, Qt.AlignVCenter)
    return row


def _wrap_scroll(content: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.setWidget(content)
    return sa


class AuroraSettingsWindow(QWidget):
    """Unified Settings Center for Aurora Desktop (destroys itself cleanly on close)."""

    PAGE_INDEX = {
        "general": 0,
        "widgets": 1,
        "wallpaper": 2,
        "mouse": 3,
        "headset": 4,
        "tx_control": 5,
        "groups": 6,
        "icons": 7,
        "hotkeys": 8,
        "appearance": 9,
    }

    def __init__(self, controller: AuroraController, parent=None):
        super().__init__(parent)
        self.ctrl = controller
        self._syncing = False
        self._closed = False
        self._icons_dirty = True
        self._wallpaper_loaded = False
        self._mouse_loaded = False
        self._headset_loaded = False
        self._tx_loaded = False
        self._selected_group_key: str = ""
        self._selected_item_path: Path | None = None

        self.setObjectName("SettingsRoot")
        self.setWindowTitle(f"Aurora Desktop · 极光桌面主控台 v{APP_VERSION}")
        self.resize(980, 670)
        self.setMinimumSize(880, 580)
        self.setStyleSheet(SETTINGS_QSS)

        icon_file = ICON_ICO_PATH if ICON_ICO_PATH.exists() else ICON_PNG_PATH
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left navigation sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 20, 14, 16)
        sb_lay.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo_lbl = QLabel()
        if ICON_PNG_PATH.exists():
            pm = QPixmap(str(ICON_PNG_PATH)).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            logo_lbl.setPixmap(pm)
        brand_col = QVBoxLayout()
        brand_col.setSpacing(3)
        b_title = QLabel("Aurora Desktop")
        b_title.setFont(make_apple_font(14, QFont.Bold))
        b_title.setStyleSheet("color: #f8fafc;")
        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(0, 0, 0, 0)
        ver_row.setSpacing(6)
        b_ver = QLabel(f"v{APP_VERSION}")
        b_ver.setObjectName("VersionPill")
        b_sub = QLabel("极光主控台")
        b_sub.setStyleSheet("color: #94a3b8; font-size: 11px;")
        ver_row.addWidget(b_ver)
        ver_row.addWidget(b_sub)
        ver_row.addStretch(1)
        brand_col.addWidget(b_title)
        brand_col.addLayout(ver_row)
        brand_row.addWidget(logo_lbl)
        brand_row.addLayout(brand_col, 1)
        sb_lay.addLayout(brand_row)
        sb_lay.addSpacing(8)

        # Balanced two-row quick actions (prevents label clipping)
        qa_row1 = QHBoxLayout()
        qa_row1.setSpacing(6)
        btn_qa_spot = QPushButton("🔍 应用搜索")
        btn_qa_spot.setProperty("class", "quickBtn")
        btn_qa_spot.setCursor(Qt.PointingHandCursor)
        btn_qa_spot.setToolTip("呼出极光应用搜索 (双击 Ctrl / Alt+S)")
        btn_qa_spot.clicked.connect(self.ctrl.spotlight.toggle_spotlight)

        btn_qa_files = QPushButton("📂 文件秒搜")
        btn_qa_files.setProperty("class", "quickBtn")
        btn_qa_files.setCursor(Qt.PointingHandCursor)
        btn_qa_files.setToolTip("呼出全盘文件秒搜 (Alt+F)")
        btn_qa_files.clicked.connect(self.ctrl.toggle_file_search)

        qa_row1.addWidget(btn_qa_spot, 1)
        qa_row1.addWidget(btn_qa_files, 1)
        sb_lay.addLayout(qa_row1)

        self.btn_qa_vis = QPushButton("🙈 隐藏桌面卡片")
        self.btn_qa_vis.setProperty("class", "quickBtn")
        self.btn_qa_vis.setCursor(Qt.PointingHandCursor)
        self.btn_qa_vis.setToolTip("一键隐藏或恢复桌面上的所有极光胶囊")
        self.btn_qa_vis.clicked.connect(self._on_toggle_desktop_cards)
        sb_lay.addWidget(self.btn_qa_vis)
        sb_lay.addSpacing(8)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[QPushButton] = []

        nav_specs = [
            ("⚡  常规与性能", 0),
            ("🧩  桌面组件", 1),
            ("🖼️  壁纸与频谱", 2),
            ("🖱️  罗技鼠标控制", 3),
            ("🎧  索尼耳机控制", 4),
            ("💻  天选硬件控制", 5),
            ("🧊  胶囊分组", 6),
            ("🎨  图标自定义", 7),
            ("⌨️  全局热键", 8),
            ("✨  外观与任务栏", 9),
        ]
        for label, idx in nav_specs:
            btn = QPushButton(label)
            btn.setProperty("class", "navBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            sb_lay.addWidget(btn)

        sb_lay.addStretch(1)

        self.lbl_sidebar_mem = QLabel("🧠 内存占用：-- MB")
        self.lbl_sidebar_mem.setObjectName("SidebarMemPill")
        sb_lay.addWidget(self.lbl_sidebar_mem)

        foot_hint = QLabel("关闭本窗口即彻底释放界面内存\n桌面胶囊与任务栏持续低功耗运行")
        foot_hint.setStyleSheet("color: #64748b; font-size: 11px;")
        sb_lay.addWidget(foot_hint)
        sb_lay.addSpacing(4)

        btn_quit_app = QPushButton("🚪 完全退出程序")
        btn_quit_app.setObjectName("dangerBtn")
        btn_quit_app.setCursor(Qt.PointingHandCursor)
        btn_quit_app.clicked.connect(self.ctrl.quit_app)
        sb_lay.addWidget(btn_quit_app)

        # Right stacked pages
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_general_page())
        self.stack.addWidget(self._build_widgets_page())
        self.stack.addWidget(self._build_wallpaper_page())
        self.stack.addWidget(self._build_mouse_page())
        self.stack.addWidget(self._build_headset_page())
        self.stack.addWidget(self._build_tx_page())
        self.stack.addWidget(self._build_groups_page())
        self.stack.addWidget(self._build_icons_page())
        self.stack.addWidget(self._build_hotkeys_page())
        self.stack.addWidget(self._build_appearance_page())

        self._nav_group.idClicked.connect(self._on_nav_clicked)
        self._nav_buttons[0].setChecked(True)

        root.addWidget(sidebar)
        root.addWidget(self.stack, 1)

        self.ctrl.stateChanged.connect(self.refresh_all)
        self.ctrl.update_checker.checkStarted.connect(self._on_upd_started)
        self.ctrl.update_checker.checkFinished.connect(self._on_upd_finished)

        self._mem_timer = QTimer(self)
        self._mem_timer.setInterval(2500)
        self._mem_timer.timeout.connect(self._refresh_memory_labels)

        self._center_on_screen()
        self.refresh_all()

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_title_bar(int(self.winId()))
        self._refresh_memory_labels()
        if not self._mem_timer.isActive():
            self._mem_timer.start()

    def hideEvent(self, event):
        self._mem_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        if not self._closed:
            self._closed = True
            self._mem_timer.stop()
            for sig, slot in (
                (self.ctrl.stateChanged, self.refresh_all),
                (self.ctrl.update_checker.checkStarted, self._on_upd_started),
                (self.ctrl.update_checker.checkFinished, self._on_upd_finished),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            if hasattr(self, "wallpaper_panel") and self.wallpaper_panel is not None:
                self.wallpaper_panel.shutdown()
            if hasattr(self, "mouse_panel") and self.mouse_panel is not None:
                self.mouse_panel.shutdown()
            if hasattr(self, "headset_panel") and self.headset_panel is not None:
                self.headset_panel.shutdown()
            if hasattr(self, "tx_panel") and self.tx_panel is not None:
                self.tx_panel.shutdown()
            if hasattr(self, "item_list"):
                self.item_list.clear()
            self.ctrl._on_settings_closed()
            self.deleteLater()
        super().closeEvent(event)

    def _on_nav_clicked(self, idx: int):
        self.stack.setCurrentIndex(idx)
        if hasattr(self, "tx_panel") and self.tx_panel is not None:
            if idx == self.PAGE_INDEX["tx_control"]:
                self._tx_loaded = True
                self.tx_panel.start_polling()
            else:
                self.tx_panel.pause_polling()
        if idx == self.PAGE_INDEX["icons"] and self._icons_dirty:
            self._refresh_icons_page()
        elif idx == self.PAGE_INDEX["wallpaper"]:
            self._wallpaper_loaded = True
            self.wallpaper_panel.refresh()
        elif idx == self.PAGE_INDEX["mouse"] and not self._mouse_loaded:
            self._mouse_loaded = True
            self.mouse_panel.refresh_hardware(force_rescan=False)
        elif idx == self.PAGE_INDEX["headset"] and not self._headset_loaded:
            self._headset_loaded = True
            self.headset_panel.refresh_hardware(force_rescan=False)

    def _center_on_screen(self):
        scr = QGuiApplication.primaryScreen()
        if scr:
            ag = scr.availableGeometry()
            self.move(ag.center().x() - self.width() // 2, ag.center().y() - self.height() // 2)

    def navigate_to(self, page_key: str = "general", target: object = None):
        idx = self.PAGE_INDEX.get(page_key, 0)
        if 0 <= idx < len(self._nav_buttons):
            self._nav_buttons[idx].setChecked(True)
            self.stack.setCurrentIndex(idx)

        self.refresh_all()

        if page_key == "groups" and isinstance(target, str) and target:
            self._select_group_in_list(target)
        elif page_key == "icons" and isinstance(target, Path):
            self._focus_specific_item(target)
        elif page_key == "wallpaper":
            self._wallpaper_loaded = True
            self.wallpaper_panel.refresh()
        elif page_key == "mouse":
            self._mouse_loaded = True
            self.mouse_panel.refresh_hardware(force_rescan=False)
        elif page_key == "headset":
            self._headset_loaded = True
            self.headset_panel.refresh_hardware(force_rescan=False)
        elif page_key == "tx_control":
            self._tx_loaded = True
            self.tx_panel.start_polling()
        if page_key != "tx_control" and hasattr(self, "tx_panel") and self.tx_panel is not None:
            self.tx_panel.pause_polling()

    # =========================================================================
    # Page 0: General & Performance
    # =========================================================================
    def _build_general_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        t = QLabel("常规与性能")
        t.setProperty("class", "pageTitle")
        s = QLabel("集中管理开机自启、桌面交互手势、布局预设、后台内存优化与版本更新")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        c_boot, l_boot = _make_card("🚀 启动与桌面接管")
        self.sw_hide_desk_icons = AuroraToggleSwitch()
        self.sw_hide_desk_icons.toggled.connect(
            lambda v: not self._syncing and self.ctrl.set_hide_desktop_icons(v)
        )
        l_boot.addLayout(_make_setting_row(
            "✨ 接管纯净桌面（隐藏 Windows 原生桌面图标）",
            "一键隐藏原本杂乱的系统桌面图标，壁纸 100% 纯净通透（关闭或退出时自动无损还原）",
            self.sw_hide_desk_icons,
        ))
        _add_divider(l_boot)

        self.sw_autorun = AuroraToggleSwitch()
        self.sw_autorun.toggled.connect(self._on_autorun_toggled)
        l_boot.addLayout(_make_setting_row(
            "开机自动启动",
            "登录 Windows 时静默后台启动 Aurora Desktop，并写入任务管理器批准标志",
            self.sw_autorun,
        ))
        _add_divider(l_boot)

        self.sw_dbl_hide = AuroraToggleSwitch()
        self.sw_dbl_hide.toggled.connect(lambda v: not self._syncing and self.ctrl.set_double_click_hide(v))
        l_boot.addLayout(_make_setting_row(
            "双击桌面空白处一键隐身",
            "在壁纸空白区域双击左键淡出隐藏全部卡片，再次双击立即恢复",
            self.sw_dbl_hide,
        ))
        _add_divider(l_boot)

        self.sw_lock_pos = AuroraToggleSwitch()
        self.sw_lock_pos.toggled.connect(lambda v: not self._syncing and self.ctrl.set_lock_positions(v))
        l_boot.addLayout(_make_setting_row(
            "锁定桌面胶囊卡片位置",
            "防止日常点击时误拖拽移动卡片（仍支持展开、卷起与内部图标拖拽）",
            self.sw_lock_pos,
        ))
        _add_divider(l_boot)

        self.sw_smart_guides = AuroraToggleSwitch()
        self.sw_smart_guides.toggled.connect(lambda v: not self._syncing and self.ctrl.set_smart_guides_enabled(v))
        l_boot.addLayout(_make_setting_row(
            "拖动时显示智能参考线与磁吸对齐",
            "拖动胶囊、卡片或时钟时自动磁吸对齐并显示辅助标尺（按住 Alt 临时禁用吸附）",
            self.sw_smart_guides,
        ))
        lay.addWidget(c_boot)

        c_layout, l_layout = _make_card("📐 布局预设与快捷方式同步")
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        self.combo_layout_preset = QComboBox()
        self.combo_layout_preset.currentIndexChanged.connect(self._sync_preset_buttons)
        b_apply_preset = QPushButton("应用布局")
        b_apply_preset.setObjectName("primaryBtn")
        b_apply_preset.clicked.connect(self._on_apply_layout_preset)
        b_save_preset = QPushButton("💾 保存当前布局...")
        b_save_preset.clicked.connect(self._on_save_layout_preset)
        self.btn_del_preset = QPushButton("删除")
        self.btn_del_preset.setObjectName("dangerBtn")
        self.btn_del_preset.clicked.connect(self._on_delete_layout_preset)
        preset_row.addWidget(self.combo_layout_preset, 1)
        preset_row.addWidget(b_apply_preset)
        preset_row.addWidget(b_save_preset)
        preset_row.addWidget(self.btn_del_preset)
        l_layout.addLayout(preset_row)

        btn_row1 = QHBoxLayout()
        btn_row1.setSpacing(10)
        b_reset = QPushButton("重置左侧黄金布局")
        b_reset.clicked.connect(lambda: self.ctrl.reset_to_left_golden_layout(True))
        b_pin_all = QPushButton("全部展开并常驻")
        b_pin_all.clicked.connect(lambda: self.ctrl.handle_context_action("pin_all"))
        b_unpin_all = QPushButton("全部开启 0.5s 自动卷起")
        b_unpin_all.clicked.connect(lambda: self.ctrl.handle_context_action("unpin_all"))
        btn_row1.addWidget(b_reset)
        btn_row1.addWidget(b_pin_all)
        btn_row1.addWidget(b_unpin_all)
        btn_row1.addStretch(1)
        l_layout.addLayout(btn_row1)

        btn_row2 = QHBoxLayout()
        btn_row2.setSpacing(10)
        b_rescan = QPushButton("🔄 重新扫描导入桌面快捷方式")
        b_rescan.clicked.connect(self._on_rescan_clicked)
        b_open_data = QPushButton("📂 打开数据存储目录")
        b_open_data.clicked.connect(self.ctrl.open_data_root)
        btn_row2.addWidget(b_rescan)
        btn_row2.addWidget(b_open_data)
        btn_row2.addStretch(1)
        l_layout.addLayout(btn_row2)
        lay.addWidget(c_layout)

        c_perf, l_perf = _make_card("⚡ 内存占用与后台性能")
        self.btn_opt_memory = QPushButton("🧹 立即释放内存")
        self.btn_opt_memory.setObjectName("primaryBtn")
        self.btn_opt_memory.clicked.connect(self._on_optimize_memory)

        mem_txt_col = QVBoxLayout()
        mem_txt_col.setSpacing(2)
        self.lbl_mem_title = QLabel("当前进程内存：正在采样...")
        self.lbl_mem_title.setProperty("class", "rowTitle")
        self.lbl_mem_detail = QLabel("全盘文件索引采用按需构建与 60s 闲置自动回收，关闭主控台也会立刻释放界面内存")
        self.lbl_mem_detail.setProperty("class", "rowDesc")
        self.lbl_mem_detail.setWordWrap(True)
        mem_txt_col.addWidget(self.lbl_mem_title)
        mem_txt_col.addWidget(self.lbl_mem_detail)

        mem_row = QHBoxLayout()
        mem_row.setSpacing(14)
        mem_row.addLayout(mem_txt_col, 1)
        mem_row.addWidget(self.btn_opt_memory, 0, Qt.AlignVCenter)
        l_perf.addLayout(mem_row)
        lay.addWidget(c_perf)

        c_about, l_about = _make_card("📦 版本与数据存储")
        self.btn_check_update = QPushButton("🔄 检查新版本")
        self.btn_check_update.clicked.connect(self.ctrl.update_checker.check)
        l_about.addLayout(_make_setting_row(
            f"当前版本：v{APP_VERSION}",
            f"配置与分组目录：{DATA_ROOT}",
            self.btn_check_update,
        ))
        lay.addWidget(c_about)
        lay.addStretch(1)
        return _wrap_scroll(page)

    def _refresh_memory_labels(self):
        if self._closed:
            return
        ws, priv = self.ctrl.get_memory_stats_mb()
        if hasattr(self, "lbl_sidebar_mem"):
            self.lbl_sidebar_mem.setText(f"🧠 专用 {priv:.1f} MB · 工作集 {ws:.1f} MB")
        if hasattr(self, "lbl_mem_title"):
            self.lbl_mem_title.setText(f"当前后台占用：专用内存 {priv:.1f} MB  ·  工作集 {ws:.1f} MB")

    def _on_optimize_memory(self):
        ws_before, priv_before = self.ctrl.get_memory_stats_mb()
        ws_after, priv_after = self.ctrl.optimize_memory()
        self._refresh_memory_labels()
        if hasattr(self, "lbl_mem_detail"):
            self.lbl_mem_detail.setText(
                f"优化完成：专用内存 {priv_before:.1f} → {priv_after:.1f} MB，"
                f"工作集 {ws_before:.1f} → {ws_after:.1f} MB"
            )

    def _on_autorun_toggled(self, val: bool):
        if self._syncing:
            return
        self.ctrl.set_autorun(val)

    def _on_rescan_clicked(self):
        added = self.ctrl.rescan_desktop_shortcuts()
        box = QMessageBox(self)
        box.setStyleSheet(DIALOG_QSS)
        box.setWindowTitle("扫描完成")
        box.setText(f"已同步桌面快捷方式，本次新导入 {added} 个条目。" if added else "桌面没有发现尚未收纳的新快捷方式。")
        box.addButton("知道了", QMessageBox.AcceptRole)
        box.exec()

    def _on_upd_started(self):
        if self._closed:
            return
        self.btn_check_update.setEnabled(False)
        self.btn_check_update.setText("⏳ 正在检查...")

    def _on_upd_finished(self):
        if self._closed:
            return
        self.btn_check_update.setEnabled(True)
        self.btn_check_update.setText("🔄 检查新版本")

    # =========================================================================
    # Page 1: Desktop Widgets & Artistic Clock
    # =========================================================================
    def _build_widgets_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        t = QLabel("桌面组件与时钟")
        t.setProperty("class", "pageTitle")
        s = QLabel("按需开启桌面小组件（关闭的组件不会占用后台线程与渲染资源）")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        c_wid, l_wid = _make_card("🧩 媒体 · 天气 · 便签 · 任务栏电量")
        self.sw_media_capsule = AuroraToggleSwitch()
        self.sw_media_capsule.toggled.connect(lambda v: not self._syncing and self.ctrl.set_show_media_capsule(v))
        l_wid.addLayout(_make_setting_row(
            "🎵 极光媒体播放胶囊 (Windows SMTC)",
            "识别网易云 / Apple Music / Spotify / 浏览器播放状态，专辑封面自适应极光背光与灵动岛展开",
            self.sw_media_capsule,
        ))
        _add_divider(l_wid)

        self.sw_weather_widget = AuroraToggleSwitch()
        self.sw_weather_widget.toggled.connect(lambda v: not self._syncing and self.ctrl.set_show_weather_widget(v))
        l_wid.addLayout(_make_setting_row(
            "🌤 极光天气小组件 (Weather)",
            "Apple 液态玻璃风格实时天气卡，提供未来 6 小时逐时预报与离线缓存",
            self.sw_weather_widget,
        ))

        city_wrap = QWidget()
        city_lay = QHBoxLayout(city_wrap)
        city_lay.setContentsMargins(0, 0, 0, 0)
        city_lay.setSpacing(8)
        self.lbl_weather_city = QLabel("当前：--")
        self.lbl_weather_city.setStyleSheet("color: #5eead4; font-weight: 600;")
        self.btn_pick_city = QPushButton("📍 切换城市...")
        self.btn_pick_city.clicked.connect(self._on_pick_weather_city)
        city_lay.addWidget(self.lbl_weather_city)
        city_lay.addWidget(self.btn_pick_city)
        l_wid.addLayout(_make_setting_row(
            "天气城市定位",
            "支持全国城市中文/拼音即时搜索与中国气象局直连",
            city_wrap,
        ))
        _add_divider(l_wid)

        self.sw_memo = AuroraToggleSwitch()
        self.sw_memo.toggled.connect(lambda v: not self._syncing and self.ctrl.set_show_memo(v))
        l_wid.addLayout(_make_setting_row(
            "📝 极光速记便签卡 (Quick Memo)",
            "在胶囊瀑布流末尾挂载一张实时自动保存的毛玻璃桌面速记便签",
            self.sw_memo,
        ))
        _add_divider(l_wid)

        mouse_bat_wrap = QWidget()
        mb_lay = QHBoxLayout(mouse_bat_wrap)
        mb_lay.setContentsMargins(0, 0, 0, 0)
        mb_lay.setSpacing(10)
        btn_open_mouse = QPushButton("🎯 DPI / 回报率调参")
        btn_open_mouse.setCursor(Qt.PointingHandCursor)
        btn_open_mouse.clicked.connect(lambda: self.navigate_to("mouse"))
        self.sw_mouse_battery_tray = AuroraToggleSwitch()
        self.sw_mouse_battery_tray.toggled.connect(lambda v: not self._syncing and self.ctrl.set_show_mouse_battery_tray(v))
        mb_lay.addWidget(btn_open_mouse)
        mb_lay.addWidget(self.sw_mouse_battery_tray)
        l_wid.addLayout(_make_setting_row(
            "🖱️ 任务栏右侧显示鼠标电量 (原生 HID++ 2.0)",
            "原生直连罗技 HID++ 2.0 / 蓝牙 / G HUB 实时读取电量；左键点击任务栏电量可快捷切换 DPI 与回报率",
            mouse_bat_wrap,
        ))
        _add_divider(l_wid)

        headset_bat_wrap = QWidget()
        hb_lay = QHBoxLayout(headset_bat_wrap)
        hb_lay.setContentsMargins(0, 0, 0, 0)
        hb_lay.setSpacing(10)
        btn_open_headset = QPushButton("🎚️ EQ / 降噪调参")
        btn_open_headset.setCursor(Qt.PointingHandCursor)
        btn_open_headset.clicked.connect(lambda: self.navigate_to("headset"))
        self.sw_headset_battery_tray = AuroraToggleSwitch()
        self.sw_headset_battery_tray.toggled.connect(
            lambda v: not self._syncing and hasattr(self.ctrl, "set_show_headset_battery_tray") and self.ctrl.set_show_headset_battery_tray(v)
        )
        hb_lay.addWidget(btn_open_headset)
        hb_lay.addWidget(self.sw_headset_battery_tray)
        l_wid.addLayout(_make_setting_row(
            "🎧 任务栏右侧显示耳机电量 (索尼 INZONE H9 II)",
            "原生 USB HID 直读耳机实时电量；左键点击任务栏耳机电量可快捷切换降噪模式、声音预设与音量平衡",
            headset_bat_wrap,
        ))
        _add_divider(l_wid)

        tx_bat_wrap = QWidget()
        tb_lay = QHBoxLayout(tx_bat_wrap)
        tb_lay.setContentsMargins(0, 0, 0, 0)
        tb_lay.setSpacing(10)
        btn_open_tx = QPushButton("🎛️ 模式 / 风扇 / 睿频")
        btn_open_tx.setCursor(Qt.PointingHandCursor)
        btn_open_tx.clicked.connect(lambda: self.navigate_to("tx_control"))
        self.sw_tx_taskbar_tray = AuroraToggleSwitch()
        self.sw_tx_taskbar_tray.toggled.connect(
            lambda v: not self._syncing and hasattr(self.ctrl, "set_show_tx_taskbar_tray") and self.ctrl.set_show_tx_taskbar_tray(v)
        )
        tb_lay.addWidget(btn_open_tx)
        tb_lay.addWidget(self.sw_tx_taskbar_tray)
        l_wid.addLayout(_make_setting_row(
            "💻 任务栏右侧显示硬件温控角标 (天选)",
            "直连华硕 ATKACPI 实时显示 CPU 温度与当前性能模式；左键弹出快捷控制，右键切换模式与睿频",
            tx_bat_wrap,
        ))
        _add_divider(l_wid)

        self.sw_volume_mixer_tray = AuroraToggleSwitch()
        self.sw_volume_mixer_tray.toggled.connect(
            lambda v: not self._syncing and hasattr(self.ctrl, "set_show_volume_mixer_tray") and self.ctrl.set_show_volume_mixer_tray(v)
        )
        l_wid.addLayout(_make_setting_row(
            "🔊 任务栏独立音量合成器 (EarTrumpet 融合版)",
            "在任务栏托盘常驻 EarTrumpet 小图标：左键独立控制每个应用音量与实时电平，中键静音，右键一键切换输出设备与移至设备",
            self.sw_volume_mixer_tray,
        ))

        vm_wrap = QWidget()
        vm_lay = QHBoxLayout(vm_wrap)
        vm_lay.setContentsMargins(0, 0, 0, 0)
        vm_lay.setSpacing(8)
        self.seg_vm_icon_style = SegmentedPillControl([
            (k, lbl) for k, lbl in VOLUME_MIXER_ICON_STYLES.items()
        ])
        self.seg_vm_icon_style.valueChanged.connect(
            lambda v: not self._syncing and hasattr(self.ctrl, "set_volume_mixer_icon_style") and self.ctrl.set_volume_mixer_icon_style(str(v))
        )
        self.btn_open_vm = QPushButton("立即打开")
        self.btn_open_vm.clicked.connect(
            lambda: hasattr(self.ctrl, "toggle_volume_mixer") and self.ctrl.toggle_volume_mixer(False)
        )
        vm_lay.addWidget(self.seg_vm_icon_style)
        vm_lay.addWidget(self.btn_open_vm)
        l_wid.addLayout(_make_setting_row(
            "音量合成器托盘图标样式",
            "默认使用经典 EarTrumpet 号角图标，自动适配深色 / 浅色任务栏",
            vm_wrap,
        ))
        lay.addWidget(c_wid)

        # Clock card
        c_clk, l_clk = _make_card("🕒 右上角高定艺术桌面时钟")
        self.sw_clk_en = AuroraToggleSwitch()
        self.sw_clk_en.toggled.connect(lambda v: not self._syncing and self.ctrl.clock_widget._set_enabled(v))
        l_clk.addLayout(_make_setting_row(
            "启用桌面艺术时钟",
            "替代 Rainmeter，无秒针模式下每分钟仅重绘一次，零后台负担",
            self.sw_clk_en,
        ))
        _add_divider(l_clk)

        self.combo_clk_style = QComboBox()
        for s_key, s_lbl in CLOCK_STYLES.items():
            self.combo_clk_style.addItem(s_lbl, s_key)
        self.combo_clk_style.currentIndexChanged.connect(
            lambda: not self._syncing and self.ctrl.clock_widget._set_style(str(self.combo_clk_style.currentData()))
        )
        l_clk.addLayout(_make_setting_row("时钟字体排版风格", "8 款手工调校中西文字体排版，切换时平滑交叉淡入", self.combo_clk_style))
        _add_divider(l_clk)

        self.seg_clk_scale = SegmentedPillControl([
            (0.85, "85%"),
            (1.00, "100%"),
            (1.15, "115%"),
            (1.30, "130%"),
            (1.50, "150%"),
        ])
        self.seg_clk_scale.valueChanged.connect(
            lambda v: not self._syncing and self.ctrl.clock_widget._set_scale(float(v))
        )
        l_clk.addLayout(_make_setting_row("时钟显示比例", "适配 1080p / 2K / 4K 不同显示器观感", self.seg_clk_scale))
        _add_divider(l_clk)

        self.sw_clk_24h = AuroraToggleSwitch()
        self.sw_clk_24h.toggled.connect(lambda v: not self._syncing and self.ctrl.clock_widget._set_24h(v))
        l_clk.addLayout(_make_setting_row("使用 24 小时制", "关闭后以 12 小时制 + AM/PM 展示", self.sw_clk_24h))
        _add_divider(l_clk)

        self.sw_clk_sec = AuroraToggleSwitch()
        self.sw_clk_sec.toggled.connect(lambda v: not self._syncing and self.ctrl.clock_widget._set_seconds(v))
        l_clk.addLayout(_make_setting_row("显示秒数 (:SS)", "精确对齐每秒边界刷新", self.sw_clk_sec))
        _add_divider(l_clk)

        self.sw_clk_lock = AuroraToggleSwitch()
        self.sw_clk_lock.toggled.connect(lambda v: not self._syncing and self.ctrl.clock_widget._set_locked(v))
        l_clk.addLayout(_make_setting_row("锁定时钟位置", "防止鼠标拖动时钟", self.sw_clk_lock))
        _add_divider(l_clk)

        self.sw_clk_ct = AuroraToggleSwitch()
        self.sw_clk_ct.toggled.connect(lambda v: not self._syncing and self.ctrl.clock_widget._set_click_through(v))
        l_clk.addLayout(_make_setting_row("鼠标点击穿透 (Click-Through)", "开启后鼠标完全穿透时钟直达下层壁纸", self.sw_clk_ct))

        clk_btn_row = QHBoxLayout()
        clk_btn_row.addStretch(1)
        b_clk_rst = QPushButton("重置时钟回主屏右上角")
        b_clk_rst.clicked.connect(self.ctrl.clock_widget._reset_top_right)
        clk_btn_row.addWidget(b_clk_rst)
        l_clk.addLayout(clk_btn_row)
        lay.addWidget(c_clk)

        lay.addStretch(1)
        return _wrap_scroll(page)

    def _on_pick_weather_city(self):
        if not self.ctrl.show_weather_widget:
            self.ctrl.set_show_weather_widget(True)
        if self.ctrl.weather_widget is not None:
            self.ctrl.weather_widget.open_city_picker()
            self._refresh_widgets_page()

    def _refresh_widgets_page(self):
        self.sw_media_capsule.setChecked(self.ctrl.show_media_capsule)
        self.sw_weather_widget.setChecked(self.ctrl.show_weather_widget)
        self.sw_memo.setChecked(self.ctrl.show_memo)
        self.sw_mouse_battery_tray.setChecked(self.ctrl.show_mouse_battery_tray)
        self.sw_headset_battery_tray.setChecked(bool(getattr(self.ctrl, "show_headset_battery_tray", True)))
        self.sw_tx_taskbar_tray.setChecked(bool(getattr(self.ctrl, "show_tx_taskbar_tray", True)))
        self.sw_volume_mixer_tray.setChecked(bool(getattr(self.ctrl, "show_volume_mixer_tray", True)))
        self.seg_vm_icon_style.set_value(str(getattr(self.ctrl, "volume_mixer_icon_style", "horn")))
        city = self.ctrl.weather_cfg.get("city", "北京")
        self.lbl_weather_city.setText(f"当前：{city}")

        cc = self.ctrl.clock_cfg
        self.sw_clk_en.setChecked(bool(cc.get("enabled", True)))
        for i in range(self.combo_clk_style.count()):
            if self.combo_clk_style.itemData(i) == cc.get("style", "nordic_modern"):
                self.combo_clk_style.setCurrentIndex(i)
                break
        self.seg_clk_scale.set_value(float(cc.get("scale", 1.0)), float_tol=0.04)
        self.sw_clk_24h.setChecked(bool(cc.get("use_24h", True)))
        self.sw_clk_sec.setChecked(bool(cc.get("show_seconds", False)))
        self.sw_clk_lock.setChecked(bool(cc.get("locked", False)))
        self.sw_clk_ct.setChecked(bool(cc.get("click_through", False)))

    # =========================================================================
    # Page 2: Logitech HID++ 2.0 Mouse Control
    # =========================================================================
    def _build_wallpaper_page(self) -> QWidget:
        self.wallpaper_panel = AuroraWallpaperControlPanel(
            controller=self.ctrl,
            toggle_cls=AuroraToggleSwitch,
            segmented_cls=SegmentedPillControl,
            make_card_fn=_make_card,
            add_divider_fn=_add_divider,
            make_row_fn=_make_setting_row,
            parent=self,
        )
        return _wrap_scroll(self.wallpaper_panel)

    def _build_mouse_page(self) -> QWidget:
        initial_cfg = self.ctrl.get_mouse_cfg() if hasattr(self.ctrl, "get_mouse_cfg") else {}
        self.mouse_panel = LogitechMouseControlPanel(mouse_cfg=initial_cfg)
        if hasattr(self.ctrl, "update_mouse_cfg"):
            self.mouse_panel.configChanged.connect(self.ctrl.update_mouse_cfg)
        if hasattr(self.ctrl, "on_mouse_live_metrics"):
            self.mouse_panel.liveMetricsUpdated.connect(self.ctrl.on_mouse_live_metrics)
        return _wrap_scroll(self.mouse_panel)

    # =========================================================================
    # Page 3: Sony INZONE H9 II Headset Control
    # =========================================================================
    def _build_headset_page(self) -> QWidget:
        initial_cfg = self.ctrl.get_inzone_cfg() if hasattr(self.ctrl, "get_inzone_cfg") else {}
        self.headset_panel = SonyInzoneControlPanel(inzone_cfg=initial_cfg)
        if hasattr(self.ctrl, "update_inzone_cfg"):
            self.headset_panel.configChanged.connect(self.ctrl.update_inzone_cfg)
        if hasattr(self.ctrl, "on_headset_live_state"):
            self.headset_panel.liveStateUpdated.connect(self.ctrl.on_headset_live_state)
        return _wrap_scroll(self.headset_panel)

    # =========================================================================
    # Page 5: ASUS TX Gaming Hardware Control
    # =========================================================================
    def _build_tx_page(self) -> QWidget:
        initial_cfg = self.ctrl.get_tx_cfg() if hasattr(self.ctrl, "get_tx_cfg") else {}
        self.tx_panel = TxControlPanel(tx_cfg=initial_cfg)
        if hasattr(self.ctrl, "update_tx_cfg"):
            self.tx_panel.configChanged.connect(self.ctrl.update_tx_cfg)
        if hasattr(self.ctrl, "on_tx_live_snapshot"):
            self.tx_panel.liveSnapshotUpdated.connect(self.ctrl.on_tx_live_snapshot)
        return _wrap_scroll(self.tx_panel)

    # =========================================================================
    # Page 3: Capsules & Groups
    # =========================================================================
    def _build_groups_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)

        t = QLabel("胶囊分组管理")
        t.setProperty("class", "pageTitle")
        s = QLabel("自由增删胶囊分区、切换「折叠卡片 / 横向胶囊栏 / 实时文件夹映射」形态，或上下调整排列顺序")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        split = QHBoxLayout()
        split.setSpacing(16)

        left_col = QVBoxLayout()
        left_col.setSpacing(10)
        self.group_list = QListWidget()
        self.group_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.group_list.currentRowChanged.connect(self._on_group_selected)
        left_col.addWidget(self.group_list, 1)

        bar_btns = QHBoxLayout()
        bar_btns.setSpacing(6)
        self.btn_grp_add = QPushButton("➕ 新建")
        self.btn_grp_add.setObjectName("primaryBtn")
        self.btn_grp_add.clicked.connect(self._on_create_group)
        self.btn_grp_up = QPushButton("⬆️ 上移")
        self.btn_grp_up.clicked.connect(lambda: self._on_move_group(-1))
        self.btn_grp_down = QPushButton("⬇️ 下移")
        self.btn_grp_down.clicked.connect(lambda: self._on_move_group(1))
        self.btn_grp_del = QPushButton("🗑️ 删除")
        self.btn_grp_del.setObjectName("dangerBtn")
        self.btn_grp_del.clicked.connect(self._on_delete_group)
        bar_btns.addWidget(self.btn_grp_add)
        bar_btns.addWidget(self.btn_grp_up)
        bar_btns.addWidget(self.btn_grp_down)
        bar_btns.addWidget(self.btn_grp_del)
        left_col.addLayout(bar_btns)

        self.grp_detail_card, d_lay = _make_card("✏️ 当前选中分组属性")
        lbl_title = QLabel("分组标题：")
        self.edit_grp_title = QLineEdit()
        self.edit_grp_title.setPlaceholderText("输入胶囊标题...")

        lbl_kind = QLabel("展示形态：")
        self.combo_grp_kind = QComboBox()
        self.combo_grp_kind.addItem("🧊 可折叠极光卡片（5 列网格，支持自动卷起）", "card")
        self.combo_grp_kind.addItem("💊 横向单行悬浮胶囊栏（紧凑单行徽标栏）", "bar")
        self.combo_grp_kind.addItem("📂 文件夹实时映射胶囊（Folder Portal · 实时同步目录）", "portal")

        self.lbl_grp_badge = QLabel("左侧徽标文字（1~3 字符，仅横向胶囊栏显示）：")
        self.edit_grp_badge = QLineEdit()
        self.edit_grp_badge.setMaxLength(4)
        self.edit_grp_badge.setPlaceholderText("如 AI / DEV")

        self.portal_props_wrap = QWidget()
        pp_lay = QVBoxLayout(self.portal_props_wrap)
        pp_lay.setContentsMargins(0, 2, 0, 2)
        pp_lay.setSpacing(8)
        pp_lay.addWidget(QLabel("实时映射源目录（新增/删除文件将自动同步展示）："))
        pp_path_row = QHBoxLayout()
        pp_path_row.setSpacing(6)
        self.edit_grp_portal_path = QLineEdit()
        btn_pp_browse = QPushButton("浏览...")
        btn_pp_browse.clicked.connect(self._browse_grp_portal_path)
        pp_path_row.addWidget(self.edit_grp_portal_path, 1)
        pp_path_row.addWidget(btn_pp_browse)
        pp_lay.addLayout(pp_path_row)

        pp_opt_row = QHBoxLayout()
        pp_opt_row.setSpacing(8)
        self.combo_grp_portal_sort = QComboBox()
        self.combo_grp_portal_sort.addItem("🕒 最新修改优先", "mtime_desc")
        self.combo_grp_portal_sort.addItem("📁 文件夹优先", "dirs_first")
        self.combo_grp_portal_sort.addItem("🔤 按名称排序", "name_asc")
        self.combo_grp_portal_max = QComboBox()
        for cnt_v in (10, 15, 20, 30, 50):
            self.combo_grp_portal_max.addItem(f"最多显示 {cnt_v} 项", cnt_v)
        pp_opt_row.addWidget(self.combo_grp_portal_sort, 3)
        pp_opt_row.addWidget(self.combo_grp_portal_max, 2)
        pp_lay.addLayout(pp_opt_row)

        self.sw_grp_pin = AuroraToggleSwitch()
        self.row_grp_pin_wrap = QWidget()
        pin_lay = _make_setting_row("常驻展开（不自动卷起）", "关闭后鼠标移开 0.5 秒自动折叠为紧凑标题条", self.sw_grp_pin)
        pin_lay.setContentsMargins(0, 4, 0, 4)
        self.row_grp_pin_wrap.setLayout(pin_lay)

        self.btn_save_grp = QPushButton("💾 保存分组修改")
        self.btn_save_grp.setObjectName("primaryBtn")
        self.btn_save_grp.clicked.connect(self._on_save_group_props)
        self.edit_grp_title.returnPressed.connect(self._on_save_group_props)
        self.edit_grp_badge.returnPressed.connect(self._on_save_group_props)
        self.combo_grp_kind.currentIndexChanged.connect(self._update_grp_kind_visibility)

        d_lay.addWidget(lbl_title)
        d_lay.addWidget(self.edit_grp_title)
        d_lay.addWidget(lbl_kind)
        d_lay.addWidget(self.combo_grp_kind)
        d_lay.addWidget(self.lbl_grp_badge)
        d_lay.addWidget(self.edit_grp_badge)
        d_lay.addWidget(self.portal_props_wrap)
        d_lay.addWidget(self.row_grp_pin_wrap)
        d_lay.addWidget(self.btn_save_grp)
        d_lay.addSpacing(6)
        _add_divider(d_lay)

        act_hdr = QLabel("📦 分组内容快捷管理")
        act_hdr.setProperty("class", "cardHeader")
        d_lay.addWidget(act_hdr)

        g_act_row = QHBoxLayout()
        g_act_row.setSpacing(8)
        self.btn_grp_add_file = QPushButton("➕ 添加应用/文件...")
        self.btn_grp_add_file.clicked.connect(self._on_add_files_to_selected_group)
        self.btn_grp_add_dir = QPushButton("📁 添加文件夹...")
        self.btn_grp_add_dir.clicked.connect(self._on_add_dir_to_selected_group)
        b_open_dir = QPushButton("📂 打开文件夹")
        b_open_dir.clicked.connect(self._on_open_selected_group_folder)
        g_act_row.addWidget(self.btn_grp_add_file)
        g_act_row.addWidget(self.btn_grp_add_dir)
        g_act_row.addWidget(b_open_dir)
        d_lay.addLayout(g_act_row)

        self.btn_add_sys_item = QPushButton("🖥️ 一键添加系统图标（此电脑 / 回收站 / 控制面板 / 网络 / 下载） ▾")
        self.btn_add_sys_item.clicked.connect(self._on_add_system_item_menu)
        d_lay.addWidget(self.btn_add_sys_item)

        self.btn_jump_icons = QPushButton("🎨 前往「图标自定义」管理此分组内的图标 →")
        self.btn_jump_icons.clicked.connect(self._jump_to_group_icons)
        d_lay.addWidget(self.btn_jump_icons)
        d_lay.addStretch(1)

        split.addLayout(left_col, 5)
        split.addWidget(self.grp_detail_card, 6)
        lay.addLayout(split, 1)
        return page

    def _refresh_groups_page(self):
        prev_key = self._selected_group_key
        self.group_list.blockSignals(True)
        self.group_list.clear()

        target_row = 0
        for i, p in enumerate(self.ctrl.partitions):
            pk = p.get("kind", "card")
            kind_tag = "胶囊栏" if pk == "bar" else ("📂映射" if pk == "portal" else "折叠卡")
            cnt = len(self.ctrl.get_partition_items(p["key"]))
            item = QListWidgetItem(f"[{kind_tag}]  {p['title']}   ·   {cnt} 项")
            item.setData(Qt.UserRole, p["key"])
            self.group_list.addItem(item)
            if p["key"] == prev_key:
                target_row = i

        self.group_list.blockSignals(False)
        if self.group_list.count() > 0:
            self.group_list.setCurrentRow(target_row)
            self._on_group_selected(target_row)
        self.btn_grp_del.setEnabled(len(self.ctrl.partitions) > 1)

    def _select_group_in_list(self, group_key: str):
        for i in range(self.group_list.count()):
            if self.group_list.item(i).data(Qt.UserRole) == group_key:
                self.group_list.setCurrentRow(i)
                break

    def _on_group_selected(self, row: int):
        if row < 0 or row >= len(self.ctrl.partitions):
            self._selected_group_key = ""
            return
        p = self.ctrl.partitions[row]
        self._selected_group_key = p["key"]
        self.edit_grp_title.setText(p["title"])
        pk = p.get("kind", "card")
        kind_idx = 1 if pk == "bar" else (2 if pk == "portal" else 0)
        self.combo_grp_kind.blockSignals(True)
        self.combo_grp_kind.setCurrentIndex(kind_idx)
        self.combo_grp_kind.blockSignals(False)
        self.edit_grp_badge.setText(p.get("badge") or p["title"][:2].upper())
        default_dl = Path.home() / "Downloads"
        self.edit_grp_portal_path.setText(p.get("portal_path") or str(default_dl if default_dl.exists() else Path.home()))
        cur_sort = p.get("sort_by", "mtime_desc")
        for i in range(self.combo_grp_portal_sort.count()):
            if self.combo_grp_portal_sort.itemData(i) == cur_sort:
                self.combo_grp_portal_sort.setCurrentIndex(i)
                break
        cur_max = int(p.get("max_items") or 15)
        for i in range(self.combo_grp_portal_max.count()):
            if int(self.combo_grp_portal_max.itemData(i)) == cur_max:
                self.combo_grp_portal_max.setCurrentIndex(i)
                break
        self.sw_grp_pin.setChecked(self.ctrl.is_partition_pinned(p["key"]))
        self._update_grp_kind_visibility()

        self.btn_grp_up.setEnabled(row > 0)
        self.btn_grp_down.setEnabled(row < len(self.ctrl.partitions) - 1)
        self.btn_grp_del.setEnabled(len(self.ctrl.partitions) > 1)

    def _browse_grp_portal_path(self):
        cur = self.edit_grp_portal_path.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "选择要实时映射的本地目录", cur)
        if chosen:
            self.edit_grp_portal_path.setText(chosen)

    def _update_grp_kind_visibility(self):
        cur_k = self.combo_grp_kind.currentData()
        is_bar = cur_k == "bar"
        is_portal = cur_k == "portal"
        self.lbl_grp_badge.setVisible(is_bar)
        self.edit_grp_badge.setVisible(is_bar)
        self.portal_props_wrap.setVisible(is_portal)
        self.row_grp_pin_wrap.setVisible(not is_bar)
        self.btn_grp_add_file.setVisible(not is_portal)
        self.btn_grp_add_dir.setVisible(not is_portal)
        self.btn_add_sys_item.setVisible(not is_portal)
        self.btn_jump_icons.setVisible(not is_portal)

    def _on_save_group_props(self):
        if not self._selected_group_key:
            return
        title = self.edit_grp_title.text().strip()
        if not title:
            self.edit_grp_title.setFocus()
            return
        kind = str(self.combo_grp_kind.currentData())
        p_path = self.edit_grp_portal_path.text().strip()
        if kind == "portal" and (not p_path or not Path(p_path).is_dir()):
            self.edit_grp_portal_path.setFocus()
            return
        badge = self.edit_grp_badge.text().strip() or title[:2].upper()
        pinned = self.sw_grp_pin.isChecked()
        self.ctrl.update_partition(
            self._selected_group_key,
            title=title,
            kind=kind,
            badge=badge,
            pinned=pinned,
            portal_path=p_path if kind == "portal" else None,
            sort_by=str(self.combo_grp_portal_sort.currentData() or "mtime_desc"),
            max_items=int(self.combo_grp_portal_max.currentData() or 15),
        )

    def _on_create_group(self):
        dlg = NewCapsuleDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        title, kind = dlg.get_result()
        p_path, p_sort, p_max = dlg.get_portal_options()
        part = self.ctrl.add_partition(title, kind, portal_path=p_path, sort_by=p_sort, max_items=p_max)
        self._selected_group_key = part["key"]
        self.refresh_all()

    def _on_move_group(self, delta: int):
        if self._selected_group_key:
            self.ctrl.move_partition(self._selected_group_key, delta)

    def _on_delete_group(self):
        if not self._selected_group_key or len(self.ctrl.partitions) <= 1:
            return
        self.ctrl.delete_capsule_dialog(self._selected_group_key, parent_widget=self)

    def _on_add_files_to_selected_group(self):
        if self._selected_group_key:
            self.ctrl.add_files_to_partition(self, self._selected_group_key)

    def _on_add_dir_to_selected_group(self):
        if self._selected_group_key:
            self.ctrl.add_dir_to_partition(self, self._selected_group_key)

    def _on_open_selected_group_folder(self):
        if self._selected_group_key:
            self.ctrl.open_partition_folder(self._selected_group_key)

    def _on_add_system_item_menu(self):
        if not self._selected_group_key:
            return
        part = next((p for p in self.ctrl.partitions if p["key"] == self._selected_group_key), None)
        if not part:
            return
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        actions = {menu.addAction(v["label"]): k for k, v in SYSTEM_SHELL_ITEMS.items()}
        chosen = menu.exec(self.btn_add_sys_item.mapToGlobal(self.btn_add_sys_item.rect().bottomLeft()))
        if chosen in actions:
            dest_folder = GROUPS_DIR / part["folder"]
            if create_system_shell_shortcut(actions[chosen], dest_folder):
                self.ctrl.reload_all_groups()
                self.refresh_all()

    def _jump_to_group_icons(self):
        key = self._selected_group_key
        icons_idx = self.PAGE_INDEX["icons"]
        self._nav_buttons[icons_idx].setChecked(True)
        self.stack.setCurrentIndex(icons_idx)
        if self._icons_dirty:
            self._refresh_icons_page()
        for i in range(self.combo_icon_group_filter.count()):
            if self.combo_icon_group_filter.itemData(i) == key:
                self.combo_icon_group_filter.setCurrentIndex(i)
                break

    # =========================================================================
    # Page 3: Custom Icons & Items (lazy populated for minimal RAM)
    # =========================================================================
    def _build_icons_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)

        t = QLabel("图标自定义与快捷方式管理")
        t.setProperty("class", "pageTitle")
        s = QLabel("为任意应用、文件夹或文档替换高清 PNG / ICO / EXE 图标，实时预览自适应流光光晕")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        f_row = QHBoxLayout()
        f_row.setSpacing(10)
        self.combo_icon_group_filter = QComboBox()
        self.combo_icon_group_filter.setMinimumWidth(200)
        self.combo_icon_group_filter.currentIndexChanged.connect(self._populate_items_list)

        self.edit_icon_search = QLineEdit()
        self.edit_icon_search.setPlaceholderText("🔍 输入名称筛选图标...")
        self.edit_icon_search.textChanged.connect(self._populate_items_list)

        btn_clear_cache = QPushButton("🧹 清空图标缓存并重提")
        btn_clear_cache.clicked.connect(self._on_clear_icon_cache)

        f_row.addWidget(self.combo_icon_group_filter)
        f_row.addWidget(self.edit_icon_search, 1)
        f_row.addWidget(btn_clear_cache)
        lay.addLayout(f_row)

        split = QHBoxLayout()
        split.setSpacing(16)

        self.item_list = QListWidget()
        self.item_list.setIconSize(QSize(34, 34))
        self.item_list.currentRowChanged.connect(self._on_item_selected)
        split.addWidget(self.item_list, 5)

        detail_card, i_lay = _make_card("🖼️ 图标与条目编辑")
        prev_row = QHBoxLayout()
        prev_row.setSpacing(16)
        self.icon_preview = IconPreviewBadge()
        prev_info = QVBoxLayout()
        prev_info.setSpacing(6)
        self.lbl_item_title = QLabel("未选择条目")
        self.lbl_item_title.setFont(make_apple_font(15, QFont.DemiBold))
        self.lbl_item_status = QLabel("从左侧列表点击任意图标进行编辑")
        self.lbl_item_status.setProperty("class", "rowDesc")
        self.lbl_item_target = QLabel("")
        self.lbl_item_target.setProperty("class", "rowDesc")
        self.lbl_item_target.setWordWrap(True)
        prev_info.addWidget(self.lbl_item_title)
        prev_info.addWidget(self.lbl_item_status)
        prev_info.addWidget(self.lbl_item_target)
        prev_row.addWidget(self.icon_preview)
        prev_row.addLayout(prev_info, 1)
        i_lay.addLayout(prev_row)

        icon_btn_row = QHBoxLayout()
        icon_btn_row.setSpacing(8)
        self.btn_pick_icon = QPushButton("🖼️ 更换自定义图标...")
        self.btn_pick_icon.setObjectName("primaryBtn")
        self.btn_pick_icon.clicked.connect(self._on_pick_custom_icon)
        self.btn_reset_icon = QPushButton("↺ 恢复默认图标")
        self.btn_reset_icon.clicked.connect(self._on_reset_custom_icon)
        icon_btn_row.addWidget(self.btn_pick_icon)
        icon_btn_row.addWidget(self.btn_reset_icon)
        icon_btn_row.addStretch(1)
        i_lay.addLayout(icon_btn_row)

        i_lay.addSpacing(4)
        _add_divider(i_lay)
        i_lay.addWidget(QLabel("显示名称："))
        ren_row = QHBoxLayout()
        ren_row.setSpacing(8)
        self.edit_item_name = QLineEdit()
        self.edit_item_name.returnPressed.connect(self._on_rename_item)
        self.btn_rename_item = QPushButton("保存名称")
        self.btn_rename_item.clicked.connect(self._on_rename_item)
        ren_row.addWidget(self.edit_item_name, 1)
        ren_row.addWidget(self.btn_rename_item)
        i_lay.addLayout(ren_row)

        i_lay.addWidget(QLabel("所属胶囊分组："))
        mv_row = QHBoxLayout()
        mv_row.setSpacing(8)
        self.combo_item_move = QComboBox()
        self.btn_move_item = QPushButton("移至此分组")
        self.btn_move_item.clicked.connect(self._on_move_item_group)
        mv_row.addWidget(self.combo_item_move, 1)
        mv_row.addWidget(self.btn_move_item)
        i_lay.addLayout(mv_row)

        i_lay.addStretch(1)
        bot_row = QHBoxLayout()
        bot_row.setSpacing(8)
        self.btn_item_loc = QPushButton("📂 打开目标位置")
        self.btn_item_loc.clicked.connect(self._on_open_item_loc)
        self.btn_item_remove = QPushButton("🗑️ 从分组移除")
        self.btn_item_remove.setObjectName("dangerBtn")
        self.btn_item_remove.clicked.connect(self._on_remove_item)
        bot_row.addWidget(self.btn_item_loc)
        bot_row.addStretch(1)
        bot_row.addWidget(self.btn_item_remove)
        i_lay.addLayout(bot_row)

        split.addWidget(detail_card, 6)
        lay.addLayout(split, 1)
        return page

    def _refresh_icons_page(self):
        self._icons_dirty = False
        cur_filter = self.combo_icon_group_filter.currentData()
        self.combo_icon_group_filter.blockSignals(True)
        self.combo_icon_group_filter.clear()
        self.combo_icon_group_filter.addItem("📚 全部分组图标", "__ALL__")
        restore_idx = 0
        managed_parts = [p for p in self.ctrl.partitions if p.get("kind") != "portal"]
        for idx, p in enumerate(managed_parts, start=1):
            self.combo_icon_group_filter.addItem(f"{p['title']}", p["key"])
            if p["key"] == cur_filter:
                restore_idx = idx
        self.combo_icon_group_filter.setCurrentIndex(restore_idx)
        self.combo_icon_group_filter.blockSignals(False)

        self.combo_item_move.clear()
        for p in managed_parts:
            self.combo_item_move.addItem(p["title"], p["key"])

        self._populate_items_list()

    def _populate_items_list(self):
        grp_filter = self.combo_icon_group_filter.currentData() or "__ALL__"
        q = self.edit_icon_search.text().strip().lower()
        prev_path = self._selected_item_path

        self.item_list.blockSignals(True)
        self.item_list.clear()

        selected_row = -1
        row_idx = 0
        for p in self.ctrl.partitions:
            if p.get("kind") == "portal":
                continue
            if grp_filter != "__ALL__" and p["key"] != grp_filter:
                continue
            for item_path in self.ctrl.get_partition_items(p["key"]):
                short_name, full_name = format_display_name(item_path)
                if q and q not in short_name.lower() and q not in full_name.lower() and q not in item_path.name.lower():
                    continue
                is_custom = self.ctrl.icon_loader.has_custom_icon(item_path)
                prefix = "✨ " if is_custom else ""
                grp_hint = f"  ·  {p['title']}" if grp_filter == "__ALL__" else ""
                lw_item = QListWidgetItem(f"{prefix}{short_name}{grp_hint}")
                pm = self.ctrl.icon_loader.get_icon_pixmap(item_path, 68)
                if not pm.isNull():
                    lw_item.setIcon(QIcon(pm))
                lw_item.setData(Qt.UserRole, (p["key"], str(item_path)))
                self.item_list.addItem(lw_item)
                if prev_path is not None and item_path == prev_path:
                    selected_row = row_idx
                row_idx += 1

        self.item_list.blockSignals(False)
        if self.item_list.count() > 0:
            sel = selected_row if selected_row >= 0 else 0
            self.item_list.setCurrentRow(sel)
            self._on_item_selected(sel)
        else:
            self._on_item_selected(-1)

    def _focus_specific_item(self, target_path: Path):
        self._selected_item_path = target_path
        if self._icons_dirty:
            self._refresh_icons_page()
        self.combo_icon_group_filter.setCurrentIndex(0)
        self.edit_icon_search.clear()
        self._populate_items_list()

    def _on_item_selected(self, row: int):
        has_sel = 0 <= row < self.item_list.count()
        for w in (
            self.btn_pick_icon, self.btn_reset_icon, self.edit_item_name,
            self.btn_rename_item, self.combo_item_move, self.btn_move_item,
            self.btn_item_loc, self.btn_item_remove,
        ):
            w.setEnabled(has_sel)

        if not has_sel:
            self._selected_item_path = None
            self.icon_preview.set_pixmap(QPixmap())
            self.lbl_item_title.setText("未选择条目")
            self.lbl_item_status.setText("在左侧列表选择任意图标以自定义")
            self.lbl_item_target.setText("")
            self.edit_item_name.clear()
            return

        grp_key, path_str = self.item_list.item(row).data(Qt.UserRole)
        p = Path(path_str)
        self._selected_item_path = p
        short_name, _ = format_display_name(p)
        pm = self.ctrl.icon_loader.get_icon_pixmap(p, 128)
        is_custom = self.ctrl.icon_loader.has_custom_icon(p)
        target_str = self.ctrl.icon_loader.resolve_target_path(p)

        self.icon_preview.set_pixmap(pm)
        self.lbl_item_title.setText(short_name)
        self.lbl_item_status.setText("✨ 当前使用自定义图标" if is_custom else "使用程序原生高清图标")
        self.lbl_item_target.setText(f"目标：{target_str}")
        self.btn_reset_icon.setEnabled(is_custom)
        self.edit_item_name.setText(short_name)

        for i in range(self.combo_item_move.count()):
            if self.combo_item_move.itemData(i) == grp_key:
                self.combo_item_move.setCurrentIndex(i)
                break

    def _on_pick_custom_icon(self):
        if not self._selected_item_path:
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择自定义图标图片或程序文件",
            str(Path.home()),
            "图标与图片 (*.png *.ico *.webp *.jpg *.jpeg *.bmp *.svg *.exe *.dll);;所有文件 (*.*)",
        )
        if not file_path:
            return
        ok = self.ctrl.set_item_custom_icon(self._selected_item_path, Path(file_path))
        if not ok:
            box = QMessageBox(self)
            box.setStyleSheet(DIALOG_QSS)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("无法读取图标")
            box.setText("未能从所选文件中提取有效图像，请换一张 PNG / ICO 图片或 EXE 程序试试。")
            box.addButton("知道了", QMessageBox.AcceptRole)
            box.exec()

    def _on_reset_custom_icon(self):
        if self._selected_item_path:
            self.ctrl.clear_item_custom_icon(self._selected_item_path)

    def _on_rename_item(self):
        if not self._selected_item_path:
            return
        new_name = self.edit_item_name.text().strip()
        if not new_name:
            return
        new_path = self.ctrl.rename_partition_item(self._selected_item_path, new_name)
        if new_path is not None:
            self._selected_item_path = new_path
            self.refresh_all()

    def _on_move_item_group(self):
        if not self._selected_item_path:
            return
        target_key = str(self.combo_item_move.currentData() or "")
        if target_key:
            new_path = self.ctrl.move_shortcut_between_groups(self._selected_item_path, target_key)
            if new_path is not None:
                self._selected_item_path = new_path
                self.refresh_all()

    def _on_open_item_loc(self):
        if self._selected_item_path:
            self.ctrl.open_item_location(self._selected_item_path)

    def _on_remove_item(self):
        if self._selected_item_path:
            self.ctrl.remove_partition_item(self._selected_item_path)
            self._selected_item_path = None
            self.refresh_all()

    def _on_clear_icon_cache(self):
        self.ctrl.clear_icon_cache()
        self.refresh_all()

    # =========================================================================
    # Page 4: Global Hotkeys
    # =========================================================================
    def _build_hotkeys_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        t = QLabel("全局热键")
        t.setProperty("class", "pageTitle")
        s = QLabel("点击按钮即可直接按下新组合键录制；按 Backspace 可清除禁用，自动检测系统热键占用冲突")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        c_hk, l_hk = _make_card("⚡ 快捷唤出与隐身热键")

        self.sw_double_ctrl = AuroraToggleSwitch()
        self.sw_double_ctrl.toggled.connect(
            lambda v: not self._syncing and self._apply_hotkey_change(double_ctrl_spotlight=v)
        )
        l_hk.addLayout(_make_setting_row(
            "连按两下 Ctrl 唤出极光全局搜索",
            "类似 Raycast / Listary 的零心智负担手势，单独快速敲击两次 Ctrl 键立即呼出",
            self.sw_double_ctrl,
        ))
        _add_divider(l_hk)

        self.rec_spotlight, self.lbl_st_spot, row_spot = self._build_hotkey_row(
            "🔍 极光应用搜索 (Spotlight) 组合键",
            "快速搜索桌面胶囊、开始菜单应用与计算器",
            on_change=lambda spec: self._apply_hotkey_change(spotlight=spec),
        )
        l_hk.addLayout(row_spot)
        _add_divider(l_hk)

        self.rec_file_search, self.lbl_st_file_search, row_file_search = self._build_hotkey_row(
            "📂 全盘文件秒搜组合键",
            "内置原生 NTFS MFT 引擎按需毫秒级检索全盘文件与文件夹（闲置自动回收内存）",
            on_change=lambda spec: self._apply_hotkey_change(file_search=spec),
        )
        l_hk.addLayout(row_file_search)
        _add_divider(l_hk)

        self.rec_toggle, self.lbl_st_toggle, row_toggle = self._build_hotkey_row(
            "一键隐藏 / 显示全部极光胶囊卡片",
            "快速淡出或唤回桌面上的所有极光胶囊与便签卡",
            on_change=lambda spec: self._apply_hotkey_change(toggle_cards=spec),
        )
        l_hk.addLayout(row_toggle)
        _add_divider(l_hk)

        self.rec_desk_icons, self.lbl_st_desk_icons, row_desk_icons = self._build_hotkey_row(
            "✨ 一键接管纯净桌面（隐藏 / 恢复系统原生桌面图标）",
            "按一下隐藏杂乱的 Windows 原生桌面图标，再按一下立即恢复原状",
            on_change=lambda spec: self._apply_hotkey_change(toggle_desktop_icons=spec),
        )
        l_hk.addLayout(row_desk_icons)
        _add_divider(l_hk)

        self.rec_memo, self.lbl_st_memo, row_memo = self._build_hotkey_row(
            "📝 打开 / 隐藏极光速记便签卡",
            "随时呼出或收起桌面毛玻璃速记便签",
            on_change=lambda spec: self._apply_hotkey_change(toggle_memo=spec),
        )
        l_hk.addLayout(row_memo)
        _add_divider(l_hk)

        self.rec_volume_mixer, self.lbl_st_volume_mixer, row_vm = self._build_hotkey_row(
            "🔊 呼出任务栏音量合成器 (EarTrumpet)",
            "全局快捷键一键弹出或收起独立应用音量合成器浮层",
            on_change=lambda spec: self._apply_hotkey_change(volume_mixer=spec),
        )
        l_hk.addLayout(row_vm)
        _add_divider(l_hk)

        self.rec_tx_control, self.lbl_st_tx_control, row_tx = self._build_hotkey_row(
            "💻 呼出天选硬件快捷控制浮层",
            "一键切换性能模式、CPU 睿频与电池充电上限",
            on_change=lambda spec: self._apply_hotkey_change(tx_control=spec),
        )
        l_hk.addLayout(row_tx)
        _add_divider(l_hk)

        self.rec_settings, self.lbl_st_settings, row_settings = self._build_hotkey_row(
            "⚙️ 打开极光桌面主控台",
            "随时呼出本设置主窗口",
            on_change=lambda spec: self._apply_hotkey_change(settings=spec),
        )
        l_hk.addLayout(row_settings)

        rst_row = QHBoxLayout()
        rst_row.addStretch(1)
        b_rst_hk = QPushButton("↺ 恢复全部默认热键")
        b_rst_hk.clicked.connect(self._on_reset_hotkeys)
        rst_row.addWidget(b_rst_hk)
        l_hk.addLayout(rst_row)

        lay.addWidget(c_hk)
        lay.addStretch(1)
        return _wrap_scroll(page)

    def _build_hotkey_row(self, title: str, desc: str, on_change):
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        status_lbl = QLabel("")
        status_lbl.setProperty("class", "hkBadge")
        rec = HotkeyRecorderButton()
        rec.hotkeyChanged.connect(on_change)
        btn_clr = QPushButton("清除")
        btn_clr.setFixedWidth(56)
        btn_clr.clicked.connect(lambda: (rec.set_spec(""), on_change("")))
        h.addWidget(status_lbl)
        h.addWidget(rec)
        h.addWidget(btn_clr)
        return rec, status_lbl, _make_setting_row(title, desc, wrap)

    def _apply_hotkey_change(self, **kwargs):
        self.ctrl.update_hotkeys(**kwargs)
        self._refresh_hotkeys_page()

    def _on_reset_hotkeys(self):
        self.ctrl.reset_default_hotkeys()
        self._refresh_hotkeys_page()

    def _refresh_hotkeys_page(self):
        hk = self.ctrl.hotkeys_cfg
        st = self.ctrl.hotkey_status
        self.sw_double_ctrl.setChecked(bool(hk.get("double_ctrl_spotlight", True)))
        self.rec_spotlight.set_spec(hk.get("spotlight", ""))
        self.rec_file_search.set_spec(hk.get("file_search", ""))
        self.rec_toggle.set_spec(hk.get("toggle_cards", ""))
        self.rec_desk_icons.set_spec(hk.get("toggle_desktop_icons", ""))
        self.rec_memo.set_spec(hk.get("toggle_memo", ""))
        self.rec_volume_mixer.set_spec(hk.get("volume_mixer", ""))
        self.rec_tx_control.set_spec(hk.get("tx_control", ""))
        self.rec_settings.set_spec(hk.get("settings", ""))

        for key, spec_val, lbl in [
            ("spotlight", hk.get("spotlight", ""), self.lbl_st_spot),
            ("file_search", hk.get("file_search", ""), self.lbl_st_file_search),
            ("toggle_cards", hk.get("toggle_cards", ""), self.lbl_st_toggle),
            ("toggle_desktop_icons", hk.get("toggle_desktop_icons", ""), self.lbl_st_desk_icons),
            ("toggle_memo", hk.get("toggle_memo", ""), self.lbl_st_memo),
            ("volume_mixer", hk.get("volume_mixer", ""), self.lbl_st_volume_mixer),
            ("tx_control", hk.get("tx_control", ""), self.lbl_st_tx_control),
            ("settings", hk.get("settings", ""), self.lbl_st_settings),
        ]:
            if not spec_val:
                lbl.setText("已停用")
                lbl.setStyleSheet(
                    "background-color: rgba(100, 116, 139, 32); color: #94a3b8; "
                    "border-radius: 6px; padding: 2px 8px; font-size: 11px;"
                )
            elif st.get(key, True):
                lbl.setText("✓ 已生效")
                lbl.setStyleSheet(
                    "background-color: rgba(52, 211, 153, 30); color: #34d399; "
                    "border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
                )
            else:
                lbl.setText("⚠️ 热键冲突")
                lbl.setStyleSheet(
                    "background-color: rgba(251, 191, 36, 30); color: #fbbf24; "
                    "border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
                )

    # =========================================================================
    # Page 5: Appearance & Taskbar
    # =========================================================================
    def _build_appearance_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(16)

        t = QLabel("外观与任务栏")
        t.setProperty("class", "pageTitle")
        s = QLabel("所见即所得的极光主题色温卡片、毛玻璃通透度调节与原生 XAML 任务栏透明引擎")
        s.setProperty("class", "pageSub")
        lay.addWidget(t)
        lay.addWidget(s)

        # Card 1: Theme swatch grid
        c_theme, l_theme = _make_card("🌌 极光流光色温（点击卡片即时预览）")
        grid = QGridLayout()
        grid.setSpacing(10)
        self._theme_group = QButtonGroup(self)
        self._theme_group.setExclusive(True)
        self._theme_cards: dict[str, ThemeSwatchCard] = {}
        for idx, (t_key, (c1, c_mid, c2, t_label)) in enumerate(AURORA_THEMES.items()):
            card = ThemeSwatchCard(t_key, c1, c_mid, c2, t_label)
            self._theme_group.addButton(card)
            self._theme_cards[t_key] = card
            card.clicked.connect(lambda _=False, k=t_key: not self._syncing and self.ctrl.set_aurora_theme(k))
            grid.addWidget(card, idx // 2, idx % 2)
        l_theme.addLayout(grid)
        lay.addWidget(c_theme)

        # Card 2: Glass Opacity segmented pill
        c_vis, l_vis = _make_card("🪟 毛玻璃底色通透度")
        self.seg_opacity = SegmentedPillControl([
            (o_key, o_label) for o_key, (_, o_label) in GLASS_OPACITY_LEVELS.items()
        ])
        self.seg_opacity.valueChanged.connect(
            lambda v: not self._syncing and self.ctrl.set_glass_opacity(str(v))
        )
        l_vis.addLayout(_make_setting_row(
            "卡片玻璃浓度",
            "针对亮色或暗色壁纸调节桌面胶囊与卡片底色通透度",
            self.seg_opacity,
        ))
        lay.addWidget(c_vis)

        # Card 3: Taskbar
        c_tb, l_tb = _make_card("💠 自研原生全透明任务栏引擎 (AuroraTaskbarTAP)")
        tb_short_labels = {
            "clear": "💎 全透明",
            "acrylic_clear": "✨ 微雾玻璃",
            "aurora_glass": "🌌 深邃暗夜",
            "normal": "⬛ 系统默认",
        }
        self.seg_tb_mode = SegmentedPillControl([
            (m_key, tb_short_labels.get(m_key, m_lbl))
            for m_key, (m_lbl, _) in TASKBAR_MODES.items()
        ])
        self.seg_tb_mode.valueChanged.connect(
            lambda v: not self._syncing and self.ctrl.taskbar_engine._set_mode(str(v))
        )
        l_tb.addLayout(_make_setting_row(
            "任务栏视觉模式",
            "无需 TranslucentTB，原生注入 Explorer XAML 渲染树消除黑底",
            self.seg_tb_mode,
        ))
        _add_divider(l_tb)

        self.sw_tb_max_acrylic = AuroraToggleSwitch()
        self.sw_tb_max_acrylic.toggled.connect(
            lambda v: not self._syncing and self.ctrl.taskbar_engine._set_max_win_acrylic(v)
        )
        l_tb.addLayout(_make_setting_row(
            "窗口最大化时自动切换深色毛玻璃",
            "桌面空闲时保持全透明看壁纸；当窗口全屏最大化时自动切换深色毛玻璃，防止白底网页刺眼",
            self.sw_tb_max_acrylic,
        ))
        _add_divider(l_tb)

        self.sw_tb_per_monitor = AuroraToggleSwitch()
        self.sw_tb_per_monitor.toggled.connect(
            lambda v: not self._syncing and self.ctrl.taskbar_engine._set_per_monitor_max(v)
        )
        l_tb.addLayout(_make_setting_row(
            "多屏独立判定任务栏透明",
            "主屏与副屏独立检测最大化窗口：主屏全屏化时仅主屏任务栏变不透明，空闲副屏任务栏保持透明",
            self.sw_tb_per_monitor,
        ))
        _add_divider(l_tb)

        self.sw_tb_line = AuroraToggleSwitch()
        self.sw_tb_line.toggled.connect(lambda v: not self._syncing and self.ctrl.taskbar_engine._set_show_line(v))
        l_tb.addLayout(_make_setting_row(
            "保留任务栏顶部 1px 分割细线",
            "关闭时壁纸从屏幕顶部无缝贯穿到底部",
            self.sw_tb_line,
        ))
        lay.addWidget(c_tb)

        lay.addStretch(1)
        return _wrap_scroll(page)

    def _refresh_appearance_page(self):
        for t_key, card in self._theme_cards.items():
            card.blockSignals(True)
            card.setChecked(t_key == self.ctrl.theme_key)
            card.blockSignals(False)

        self.seg_opacity.set_value(self.ctrl.opacity_key)

        tc = self.ctrl.taskbar_cfg
        self.seg_tb_mode.set_value(tc.get("mode", "clear"))
        self.sw_tb_max_acrylic.setChecked(bool(tc.get("max_win_acrylic", False)))
        self.sw_tb_per_monitor.setChecked(bool(tc.get("per_monitor_max", True)))
        self.sw_tb_line.setChecked(bool(tc.get("show_line", False)))

    # =========================================================================
    # Master Refresh
    # =========================================================================
    def _on_toggle_desktop_cards(self):
        self.ctrl.toggle_all_visibility()
        self._sync_vis_btn()

    def _sync_vis_btn(self):
        if hasattr(self, "btn_qa_vis"):
            self.btn_qa_vis.setText("🙈 隐藏桌面卡片" if self.ctrl.visible_state else "✨ 显示桌面卡片")

    def _refresh_layout_presets(self):
        if not hasattr(self, "combo_layout_preset"):
            return
        cur_data = self.combo_layout_preset.currentData()
        self.combo_layout_preset.blockSignals(True)
        self.combo_layout_preset.clear()
        for key, label in self.ctrl.get_builtin_layout_presets():
            self.combo_layout_preset.addItem(label, ("builtin", key))
        for name in sorted(self.ctrl.layout_presets.keys(), key=lambda s: s.lower()):
            self.combo_layout_preset.addItem(f"⭐ 自定义：{name}", ("custom", name))
        if cur_data is not None:
            for i in range(self.combo_layout_preset.count()):
                if self.combo_layout_preset.itemData(i) == cur_data:
                    self.combo_layout_preset.setCurrentIndex(i)
                    break
        self.combo_layout_preset.blockSignals(False)
        self._sync_preset_buttons()

    def _sync_preset_buttons(self):
        if not hasattr(self, "btn_del_preset"):
            return
        data = self.combo_layout_preset.currentData()
        self.btn_del_preset.setEnabled(bool(isinstance(data, tuple) and data[0] == "custom"))

    def _on_apply_layout_preset(self):
        data = self.combo_layout_preset.currentData()
        if not isinstance(data, tuple):
            return
        kind, key = data
        if kind == "builtin":
            self.ctrl.apply_builtin_layout(key)
        else:
            self.ctrl.apply_layout_preset(key)

    def _on_save_layout_preset(self):
        dlg = QInputDialog(self)
        dlg.setStyleSheet(DIALOG_QSS)
        dlg.setWindowTitle("保存当前桌面布局")
        dlg.setLabelText("请输入布局预设名称（例如：工作双栏 / 极简壁纸）：")
        if dlg.exec() != QInputDialog.Accepted:
            return
        name = dlg.textValue().strip()
        if not name:
            return
        self.ctrl.save_layout_preset(name)
        self._refresh_layout_presets()
        for i in range(self.combo_layout_preset.count()):
            if self.combo_layout_preset.itemData(i) == ("custom", name):
                self.combo_layout_preset.setCurrentIndex(i)
                break

    def _on_delete_layout_preset(self):
        data = self.combo_layout_preset.currentData()
        if isinstance(data, tuple) and data[0] == "custom":
            self.ctrl.delete_layout_preset(data[1])

    def refresh_all(self):
        if self._closed:
            return
        self._syncing = True
        try:
            self._sync_vis_btn()
            self.sw_hide_desk_icons.setChecked(self.ctrl.are_desktop_icons_hidden())
            self.sw_autorun.setChecked(self.ctrl.is_autorun_enabled())
            self.sw_dbl_hide.setChecked(self.ctrl.double_click_hide)
            self.sw_lock_pos.setChecked(self.ctrl.lock_positions)
            self.sw_smart_guides.setChecked(self.ctrl.smart_guides_enabled)
            self._refresh_layout_presets()
            self._refresh_memory_labels()
            self._refresh_widgets_page()
            if self.stack.currentIndex() == self.PAGE_INDEX["wallpaper"] and hasattr(self, "wallpaper_panel"):
                self.wallpaper_panel.refresh()
            self._refresh_groups_page()
            if self.stack.currentIndex() == self.PAGE_INDEX["icons"]:
                self._refresh_icons_page()
            else:
                self._icons_dirty = True
            self._refresh_hotkeys_page()
            self._refresh_appearance_page()
        finally:
            self._syncing = False
