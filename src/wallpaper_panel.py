# -*- coding: utf-8 -*-
"""Aurora Settings Center panel for Local Multi-Monitor Wallpapers & Ambient Audio Visualizer."""
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from audio_visualizer import DAY_LANG_MODES, VISUALIZER_COLOR_MODES
from paths import WALLPAPERS_DIR
from wallpaper_engine import WallpaperItem
from widgets import DIALOG_QSS, MENU_QSS, make_apple_font

if TYPE_CHECKING:
    from main import AuroraController


class WallpaperThumbCard(QPushButton):
    """Visual 16:9 wallpaper card with video/static badge and active monitor indicator."""

    applyAllRequested = Signal(str)
    revealRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, item: WallpaperItem, pixmap: QPixmap, selected: bool = False, parent=None):
        super().__init__(parent)
        self.item = item
        self._pixmap = pixmap
        self._selected = selected
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(144)
        self.setMinimumWidth(185)
        kind_label = "原生 GPU 实时场景（无限连续）" if item.is_scene else ("动态视频" if item.is_video else "静态图片")
        self.setToolTip(
            f"{item.name}\n类型：{kind_label} ({item.ext.upper()})\n"
            f"大小：{item.size_bytes / (1024 * 1024):.1f} MB\n左键应用到当前屏幕 · 右键更多操作"
        )

    def set_thumbnail(self, pixmap: QPixmap):
        self._pixmap = pixmap
        self.update()

    def set_selected(self, selected: bool):
        if self._selected != selected:
            self._selected = selected
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        r = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        hovered = self.underMouse()

        if self._selected:
            border_c = QColor("#2dd4bf")
            pen_w = 2.0
            bg_c = QColor("#15253d")
        elif hovered:
            border_c = QColor(255, 255, 255, 90)
            pen_w = 1.2
            bg_c = QColor("#131f35")
        else:
            border_c = QColor(255, 255, 255, 26)
            pen_w = 1.0
            bg_c = QColor("#0d1526")

        p.setBrush(bg_c)
        p.setPen(QPen(border_c, pen_w))
        p.drawRoundedRect(r, 11.0, 11.0)

        # Thumbnail image clipped inside top area
        img_rect = QRectF(6.0, 6.0, self.width() - 12.0, self.height() - 36.0)
        clip = QPainterPath()
        clip.addRoundedRect(img_rect, 8.0, 8.0)
        p.save()
        p.setClipPath(clip)
        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                int(img_rect.width()),
                int(img_rect.height()),
                Qt.KeepAspectRatioByExpanding,
                Qt.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(img_rect.width())) // 2)
            sy = max(0, (scaled.height() - int(img_rect.height())) // 2)
            p.drawPixmap(img_rect.toRect(), scaled, scaled.rect().adjusted(sx, sy, -sx, -sy))
        else:
            p.fillRect(img_rect, QColor("#131c31"))
        p.restore()

        # Corner type pill (SCENE / VIDEO / IMG)
        if self.item.is_scene:
            badge_txt = "✨ 原生实时"
            badge_w = 78.0
            badge_col = QColor("#c084fc")
        elif self.item.is_video:
            badge_txt = f"🎬 {self.item.ext.upper()}"
            badge_w = 68.0
            badge_col = QColor("#5eead4")
        else:
            badge_txt = f"🖼️ {self.item.ext.upper()}"
            badge_w = 68.0
            badge_col = QColor("#cbd5e1")
        badge_rect = QRectF(12.0, 12.0, badge_w, 20.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(9, 15, 29, 205))
        p.drawRoundedRect(badge_rect, 6.0, 6.0)
        p.setFont(make_apple_font(9, QFont.DemiBold))
        p.setPen(badge_col)
        p.drawText(badge_rect, Qt.AlignCenter, badge_txt)

        # Active checkmark badge on top-right
        if self._selected:
            chk_rect = QRectF(self.width() - 34.0, 12.0, 22.0, 22.0)
            p.setBrush(QColor("#14b8a6"))
            p.drawEllipse(chk_rect)
            p.setFont(make_apple_font(11, QFont.Bold))
            p.setPen(QColor("#042f2e"))
            p.drawText(chk_rect, Qt.AlignCenter, "✓")

        # Title footer
        title_rect = QRectF(10.0, self.height() - 28.0, self.width() - 20.0, 22.0)
        p.setFont(make_apple_font(11, QFont.DemiBold if self._selected else QFont.Medium))
        p.setPen(QColor("#f8fafc") if self._selected else QColor("#cbd5e1"))
        elided = p.fontMetrics().elidedText(self.item.name, Qt.ElideRight, int(title_rect.width()))
        p.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)
        p.end()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        a_cur = menu.addAction("🖥️ 应用到当前选中屏幕")
        a_cur.triggered.connect(self.click)
        a_all = menu.addAction("🖥️ 同时应用到全部屏幕")
        a_all.triggered.connect(lambda: self.applyAllRequested.emit(self.item.rel_path))
        menu.addSeparator()
        a_loc = menu.addAction("📂 打开文件所在位置")
        a_loc.triggered.connect(lambda: self.revealRequested.emit(self.item.rel_path))
        a_del = menu.addAction("🗑️ 从 Wallpapers 目录删除")
        a_del.triggered.connect(lambda: self.deleteRequested.emit(self.item.rel_path))
        menu.exec(event.globalPos())


class AuroraWallpaperControlPanel(QWidget):
    """Unified Settings Center panel for Local Wallpapers and Ambient Visualizer + Clock."""

    def __init__(
        self,
        controller: AuroraController,
        toggle_cls,
        segmented_cls,
        make_card_fn,
        add_divider_fn,
        make_row_fn,
        parent=None,
    ):
        super().__init__(parent)
        self.ctrl = controller
        self._Toggle = toggle_cls
        self._Segmented = segmented_cls
        self._make_card = make_card_fn
        self._add_divider = add_divider_fn
        self._make_row = make_row_fn
        self._syncing = False
        self._selected_monitor_key: str = ""
        self._monitor_buttons: dict[str, QPushButton] = {}
        self._thumb_cards: dict[str, WallpaperThumbCard] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 26)
        lay.setSpacing(16)

        h_title = QLabel("壁纸与氛围频谱")
        h_title.setFont(make_apple_font(20, QFont.Bold))
        h_sub = QLabel(
            "纯本地零联网 · 往 Wallpapers/ 文件夹放入图片或 MP4/WebM 即刻生效，支持双屏独立设置与副屏实时音频频谱"
        )
        h_sub.setStyleSheet("color: #94a3b8; font-size: 12px;")
        h_sub.setWordWrap(True)
        lay.addWidget(h_title)
        lay.addWidget(h_sub)

        # ------------------------------------------------------------------
        # Card 1: Local Multi-Monitor Wallpaper Library
        # ------------------------------------------------------------------
        c_lib, l_lib = self._make_card("本地壁纸库（Wallpapers/）")

        self.sw_wp_en = self._Toggle()
        self.sw_wp_en.toggled.connect(lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_enabled(v))
        l_lib.addLayout(self._make_row(
            "启用 Aurora 本地壁纸引擎",
            "原生挂载到 Win11 桌面底层，关闭时自动还原系统原壁纸并释放播放器内存",
            self.sw_wp_en,
        ))
        self._add_divider(l_lib)

        # Monitor switcher row
        mon_hdr = QHBoxLayout()
        mon_hdr.setSpacing(8)
        mon_lbl = QLabel("目标显示器：")
        mon_lbl.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: 600;")
        mon_hdr.addWidget(mon_lbl)
        self._mon_btn_wrap = QHBoxLayout()
        self._mon_btn_wrap.setSpacing(6)
        mon_hdr.addLayout(self._mon_btn_wrap)
        mon_hdr.addStretch(1)

        btn_clear_mon = QPushButton("还原当前屏")
        btn_clear_mon.setCursor(Qt.PointingHandCursor)
        btn_clear_mon.setToolTip("清除当前屏幕的 Aurora 壁纸，恢复 Windows 原壁纸")
        btn_clear_mon.clicked.connect(self._on_clear_current_monitor)
        mon_hdr.addWidget(btn_clear_mon)
        l_lib.addLayout(mon_hdr)

        # Action toolbar row
        tb_row = QHBoxLayout()
        tb_row.setSpacing(8)
        btn_open_dir = QPushButton("📂 打开 Wallpapers 目录")
        btn_open_dir.setCursor(Qt.PointingHandCursor)
        btn_open_dir.clicked.connect(self._on_open_wallpapers_dir)

        btn_import = QPushButton("➕ 导入图片 / 视频")
        btn_import.setObjectName("primaryBtn")
        btn_import.setCursor(Qt.PointingHandCursor)
        btn_import.clicked.connect(self._on_import_files)

        btn_rescan = QPushButton("🔄 刷新")
        btn_rescan.setCursor(Qt.PointingHandCursor)
        btn_rescan.clicked.connect(self._on_rescan)

        btn_next = QPushButton("⏭️ 下一张")
        btn_next.setCursor(Qt.PointingHandCursor)
        btn_next.clicked.connect(self._on_next_wallpaper)

        self.btn_pause_video = QPushButton("⏸️ 暂停动态")
        self.btn_pause_video.setCursor(Qt.PointingHandCursor)
        self.btn_pause_video.clicked.connect(self._on_toggle_pause)

        tb_row.addWidget(btn_open_dir)
        tb_row.addWidget(btn_import)
        tb_row.addWidget(btn_rescan)
        tb_row.addWidget(btn_next)
        tb_row.addWidget(self.btn_pause_video)
        tb_row.addStretch(1)
        l_lib.addLayout(tb_row)

        self.lbl_cur_assign = QLabel("当前屏幕壁纸：系统默认")
        self.lbl_cur_assign.setStyleSheet("color: #5eead4; font-size: 12px;")
        l_lib.addWidget(self.lbl_cur_assign)

        # Thumbnail Grid container
        self._grid_host = QWidget()
        self._grid_layout = QGridLayout(self._grid_host)
        self._grid_layout.setContentsMargins(0, 4, 0, 4)
        self._grid_layout.setHorizontalSpacing(10)
        self._grid_layout.setVerticalSpacing(10)
        l_lib.addWidget(self._grid_host)
        lay.addWidget(c_lib)

        # ------------------------------------------------------------------
        # Card 2: Playback, Audio, Power-Saving & Slideshow
        # ------------------------------------------------------------------
        c_play, l_play = self._make_card("播放、音效与定时轮播")

        self.seg_fit = self._Segmented([("fill", "铺满裁切 (推荐)"), ("contain", "完整适配")])
        self.seg_fit.valueChanged.connect(lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_fit_mode(v))
        l_play.addLayout(self._make_row(
            "画面缩放模式",
            "铺满裁切可消除黑边；完整适配保留全部画面",
            self.seg_fit,
        ))
        self._add_divider(l_play)

        self.sw_muted = self._Toggle()
        self.sw_muted.toggled.connect(lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_muted(v))
        l_play.addLayout(self._make_row(
            "静音动态壁纸声音",
            "默认静音，取消勾选后可开启视频壁纸背景音",
            self.sw_muted,
        ))

        vol_wrap = QWidget()
        vol_lay = QHBoxLayout(vol_wrap)
        vol_lay.setContentsMargins(0, 0, 0, 0)
        vol_lay.setSpacing(8)
        self.sld_vol = QSlider(Qt.Horizontal)
        self.sld_vol.setRange(0, 100)
        self.sld_vol.setFixedWidth(180)
        self.sld_vol.valueChanged.connect(self._on_vol_changed)
        self.lbl_vol = QLabel("35%")
        self.lbl_vol.setFixedWidth(40)
        self.lbl_vol.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        vol_lay.addWidget(self.sld_vol)
        vol_lay.addWidget(self.lbl_vol)
        l_play.addLayout(self._make_row(
            "动态壁纸音量",
            "非静音状态下生效",
            vol_wrap,
        ))

        self.sw_mute_other = self._Toggle()
        self.sw_mute_other.toggled.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_pause_rules(mute_on_other_audio=v)
        )
        l_play.addLayout(self._make_row(
            "其他软件出声时自动静音壁纸",
            "听音乐、看视频或开会时自动静音动态壁纸音频",
            self.sw_mute_other,
        ))
        self._add_divider(l_play)

        self.sw_pause_fs = self._Toggle()
        self.sw_pause_fs.toggled.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_pause_rules(pause_on_fullscreen=v)
        )
        l_play.addLayout(self._make_row(
            "全屏游戏 / 视频时自动暂停",
            "检测到当前屏全屏应用时瞬间暂停硬件解码，零显卡负担",
            self.sw_pause_fs,
        ))

        self.sw_pause_max = self._Toggle()
        self.sw_pause_max.toggled.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_pause_rules(pause_on_maximized=v)
        )
        l_play.addLayout(self._make_row(
            "窗口最大化时自动暂停",
            "该屏幕被最大化窗口遮挡时暂停播放，按 Win+D 瞬间恢复",
            self.sw_pause_max,
        ))

        self.sw_pause_all_fs = self._Toggle()
        self.sw_pause_all_fs.toggled.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_pause_rules(pause_all_on_fullscreen=v)
        )
        l_play.addLayout(self._make_row(
            "任一屏幕全屏时暂停全部屏幕动态壁纸",
            "游戏发烧友选项：主屏打全屏游戏时副屏动态壁纸也同步暂停",
            self.sw_pause_all_fs,
        ))
        self._add_divider(l_play)

        self.sw_ss_en = self._Toggle()
        self.sw_ss_en.toggled.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_slideshow_cfg(enabled=v)
        )
        l_play.addLayout(self._make_row(
            "启用定时壁纸轮播",
            "按设定间隔自动切换 Wallpapers/ 中的静态或动态壁纸",
            self.sw_ss_en,
        ))

        ss_ctrl = QWidget()
        ss_lay = QHBoxLayout(ss_ctrl)
        ss_lay.setContentsMargins(0, 0, 0, 0)
        ss_lay.setSpacing(8)
        self.cb_ss_interval = QComboBox()
        for mins, txt in ((5, "每 5 分钟"), (15, "每 15 分钟"), (30, "每 30 分钟"), (60, "每 1 小时"), (120, "每 2 小时")):
            self.cb_ss_interval.addItem(txt, mins)
        self.cb_ss_interval.currentIndexChanged.connect(self._on_ss_interval_changed)

        self.seg_ss_mode = self._Segmented([("sequential", "顺序"), ("random", "随机")])
        self.seg_ss_mode.valueChanged.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_slideshow_cfg(mode=v)
        )
        self.seg_ss_scope = self._Segmented([("all", "全部"), ("static", "仅静态"), ("video", "仅动态")])
        self.seg_ss_scope.valueChanged.connect(
            lambda v: not self._syncing and self.ctrl.wallpaper_engine.set_slideshow_cfg(scope=v)
        )
        ss_lay.addWidget(self.cb_ss_interval)
        ss_lay.addWidget(self.seg_ss_mode)
        ss_lay.addWidget(self.seg_ss_scope)
        l_play.addLayout(self._make_row(
            "轮播间隔与范围",
            "可选择混合轮播或仅轮播静态/视频壁纸",
            ss_ctrl,
        ))
        lay.addWidget(c_play)

        # ------------------------------------------------------------------
        # Card 3: Secondary-Screen Ambient Audio Visualizer + Fuji Date/Time
        # ------------------------------------------------------------------
        c_amb, l_amb = self._make_card("氛围实时频谱与日期时间组件（富士山同款 · 整体可拖动）")

        self.sw_amb_en = self._Toggle()
        self.sw_amb_en.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(enabled=v)
        )
        l_amb.addLayout(self._make_row(
            "启用氛围频谱与日期时间组件",
            "基于 Windows WASAPI 系统内录实时驱动，无声自动休眠零占用；左键可整体拖动",
            self.sw_amb_en,
        ))
        self._add_divider(l_amb)

        self.sw_amb_vis = self._Toggle()
        self.sw_amb_vis.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(show_visualizer=v)
        )
        l_amb.addLayout(self._make_row(
            "显示实时音频频谱条 (SoundBar)",
            "网易云 / Spotify / B站 / 游戏出声时自动随节奏跳动",
            self.sw_amb_vis,
        ))

        self.sw_amb_clk = self._Toggle()
        self.sw_amb_clk.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(show_clock=v)
        )
        l_amb.addLayout(self._make_row(
            "显示居中星期、日期与时间",
            "复刻『 THURSDAY 』+ 日期 + 实时时间居中排版",
            self.sw_amb_clk,
        ))
        self._add_divider(l_amb)

        amb_mon_wrap = QWidget()
        amb_mon_lay = QHBoxLayout(amb_mon_wrap)
        amb_mon_lay.setContentsMargins(0, 0, 0, 0)
        amb_mon_lay.setSpacing(8)
        self.cb_amb_mon = QComboBox()
        self.cb_amb_mon.setMinimumWidth(190)
        self.cb_amb_mon.currentIndexChanged.connect(self._on_amb_mon_changed)
        btn_amb_rst = QPushButton("🎯 复位到底部居中")
        btn_amb_rst.setCursor(Qt.PointingHandCursor)
        btn_amb_rst.clicked.connect(lambda: self.ctrl.ambient_overlay.reset_to_monitor_bottom_center(save=True))
        amb_mon_lay.addWidget(self.cb_amb_mon)
        amb_mon_lay.addWidget(btn_amb_rst)
        l_amb.addLayout(self._make_row(
            "默认停靠屏幕",
            "默认优先停靠副屏底部居中，也可随时直接拖动到任意位置",
            amb_mon_wrap,
        ))

        self.cb_amb_color = QComboBox()
        self.cb_amb_color.setMinimumWidth(210)
        for ck, clabel in VISUALIZER_COLOR_MODES.items():
            self.cb_amb_color.addItem(clabel, ck)
        self.cb_amb_color.currentIndexChanged.connect(
            lambda _: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(
                color_mode=self.cb_amb_color.currentData()
            )
        )
        l_amb.addLayout(self._make_row("视觉配色方案", "纯白原版星光、紫罗兰柔光或跟随全局极光主题", self.cb_amb_color))

        self.cb_amb_lang = QComboBox()
        self.cb_amb_lang.setMinimumWidth(210)
        for lk, llabel in DAY_LANG_MODES.items():
            self.cb_amb_lang.addItem(llabel, lk)
        self.cb_amb_lang.currentIndexChanged.connect(
            lambda _: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(
                day_lang=self.cb_amb_lang.currentData()
            )
        )
        l_amb.addLayout(self._make_row("星期显示语言", "支持英文原版、中文或日文星期", self.cb_amb_lang))

        # Scale & Sensitivity sliders
        sc_wrap = QWidget()
        sc_lay = QHBoxLayout(sc_wrap)
        sc_lay.setContentsMargins(0, 0, 0, 0)
        sc_lay.setSpacing(8)
        self.sld_amb_scale = QSlider(Qt.Horizontal)
        self.sld_amb_scale.setRange(60, 180)
        self.sld_amb_scale.setFixedWidth(180)
        self.sld_amb_scale.valueChanged.connect(self._on_amb_scale_changed)
        self.lbl_amb_scale = QLabel("100%")
        self.lbl_amb_scale.setFixedWidth(44)
        self.lbl_amb_scale.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        sc_lay.addWidget(self.sld_amb_scale)
        sc_lay.addWidget(self.lbl_amb_scale)
        l_amb.addLayout(self._make_row("整体缩放比例", "等比缩放频谱条与居中文字大小", sc_wrap))

        sens_wrap = QWidget()
        sens_lay = QHBoxLayout(sens_wrap)
        sens_lay.setContentsMargins(0, 0, 0, 0)
        sens_lay.setSpacing(8)
        self.sld_amb_sens = QSlider(Qt.Horizontal)
        self.sld_amb_sens.setRange(40, 250)
        self.sld_amb_sens.setFixedWidth(180)
        self.sld_amb_sens.valueChanged.connect(self._on_amb_sens_changed)
        self.lbl_amb_sens = QLabel("125%")
        self.lbl_amb_sens.setFixedWidth(44)
        self.lbl_amb_sens.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        sens_lay.addWidget(self.sld_amb_sens)
        sens_lay.addWidget(self.lbl_amb_sens)
        l_amb.addLayout(self._make_row("频谱响应灵敏度", "调高后轻柔音乐也能呈现明显律动", sens_wrap))

        self._add_divider(l_amb)

        self.sw_amb_24h = self._Toggle()
        self.sw_amb_24h.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(use_24h=v)
        )
        l_amb.addLayout(self._make_row("24 小时制", "关闭后显示 AM / PM", self.sw_amb_24h))

        self.sw_amb_sec = self._Toggle()
        self.sw_amb_sec.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(show_seconds=v)
        )
        l_amb.addLayout(self._make_row("显示秒数", "关闭时每分钟仅刷新一次文字", self.sw_amb_sec))

        self.sw_amb_lock = self._Toggle()
        self.sw_amb_lock.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(locked=v)
        )
        l_amb.addLayout(self._make_row("锁定位置", "防止误拖移动", self.sw_amb_lock))

        self.sw_amb_ct = self._Toggle()
        self.sw_amb_ct.toggled.connect(
            lambda v: not self._syncing and self.ctrl.ambient_overlay.apply_config_changes(click_through=v)
        )
        l_amb.addLayout(self._make_row("鼠标点击穿透", "开启后点击穿透至桌面，可在本页面随时关闭", self.sw_amb_ct))

        lay.addWidget(c_amb)
        lay.addStretch(1)

        # Subscribe to engine signals
        self.ctrl.wallpaper_engine.libraryChanged.connect(self.refresh)
        self.ctrl.wallpaper_engine.thumbnailReady.connect(self._on_thumbnail_ready)
        self.ctrl.wallpaper_engine.playbackStateChanged.connect(self._sync_pause_btn)

    # ------------------------------------------------------------------
    # Refresh & Event Handlers
    # ------------------------------------------------------------------
    def refresh(self):
        self._syncing = True
        try:
            eng = self.ctrl.wallpaper_engine
            cfg = eng.cfg
            self.sw_wp_en.setChecked(bool(cfg.get("enabled", True)))
            self.seg_fit.set_value(cfg.get("fit_mode", "fill"))
            self.sw_muted.setChecked(bool(cfg.get("muted", True)))
            vol = int(cfg.get("volume", 35))
            self.sld_vol.setValue(vol)
            self.lbl_vol.setText(f"{vol}%")
            self.sw_mute_other.setChecked(bool(cfg.get("mute_on_other_audio", True)))
            self.sw_pause_fs.setChecked(bool(cfg.get("pause_on_fullscreen", True)))
            self.sw_pause_max.setChecked(bool(cfg.get("pause_on_maximized", True)))
            self.sw_pause_all_fs.setChecked(bool(cfg.get("pause_all_on_fullscreen", False)))

            ss = cfg.get("slideshow", {})
            self.sw_ss_en.setChecked(bool(ss.get("enabled", False)))
            iv = int(ss.get("interval_min", 15))
            idx = self.cb_ss_interval.findData(iv)
            if idx >= 0:
                self.cb_ss_interval.setCurrentIndex(idx)
            self.seg_ss_mode.set_value(ss.get("mode", "sequential"))
            self.seg_ss_scope.set_value(ss.get("scope", "all"))

            self._rebuild_monitor_buttons()
            self._rebuild_library_grid()
            self._sync_pause_btn()

            # Ambient visualizer + clock controls
            ac = self.ctrl.ambient_overlay.cfg
            self.sw_amb_en.setChecked(bool(ac.get("enabled", True)))
            self.sw_amb_vis.setChecked(bool(ac.get("show_visualizer", True)))
            self.sw_amb_clk.setChecked(bool(ac.get("show_clock", True)))
            self.sw_amb_24h.setChecked(bool(ac.get("use_24h", True)))
            self.sw_amb_sec.setChecked(bool(ac.get("show_seconds", False)))
            self.sw_amb_lock.setChecked(bool(ac.get("locked", False)))
            self.sw_amb_ct.setChecked(bool(ac.get("click_through", False)))

            sc_pct = int(round(float(ac.get("scale", 1.0)) * 100))
            self.sld_amb_scale.setValue(sc_pct)
            self.lbl_amb_scale.setText(f"{sc_pct}%")

            sens_pct = int(round(float(ac.get("sensitivity", 1.25)) * 100))
            self.sld_amb_sens.setValue(sens_pct)
            self.lbl_amb_sens.setText(f"{sens_pct}%")

            ci = self.cb_amb_color.findData(ac.get("color_mode", "white"))
            if ci >= 0:
                self.cb_amb_color.setCurrentIndex(ci)
            li = self.cb_amb_lang.findData(ac.get("day_lang", "en"))
            if li >= 0:
                self.cb_amb_lang.setCurrentIndex(li)

            self._rebuild_ambient_monitor_combo(ac.get("monitor_key", ""))
        finally:
            self._syncing = False

    def _rebuild_monitor_buttons(self):
        monitors = self.ctrl.wallpaper_engine.get_monitors(refresh=True)
        while self._mon_btn_wrap.count():
            it = self._mon_btn_wrap.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._monitor_buttons.clear()

        if not monitors:
            self._selected_monitor_key = ""
            return
        keys = [m["key"] for m in monitors]
        if self._selected_monitor_key not in keys:
            self._selected_monitor_key = keys[0]

        for m in monitors:
            mk = m["key"]
            btn = QPushButton(m["label"])
            btn.setCheckable(True)
            btn.setChecked(mk == self._selected_monitor_key)
            btn.setCursor(Qt.PointingHandCursor)
            if mk == self._selected_monitor_key:
                btn.setObjectName("primaryBtn")
            btn.clicked.connect(lambda _=False, k=mk: self._on_select_monitor(k))
            self._mon_btn_wrap.addWidget(btn)
            self._monitor_buttons[mk] = btn

        cur_rel = self.ctrl.wallpaper_engine.get_monitor_assignment(self._selected_monitor_key)
        self.lbl_cur_assign.setText(f"当前屏幕壁纸：{cur_rel or 'Windows 系统默认'}")

    def _rebuild_ambient_monitor_combo(self, cur_key: str):
        monitors = self.ctrl.wallpaper_engine.get_monitors(refresh=False)
        self.cb_amb_mon.clear()
        self.cb_amb_mon.addItem("自动（优先副屏）", "")
        for m in monitors:
            self.cb_amb_mon.addItem(m["label"], m["key"])
        idx = self.cb_amb_mon.findData(cur_key or "")
        self.cb_amb_mon.setCurrentIndex(idx if idx >= 0 else 0)

    def _rebuild_library_grid(self):
        while self._grid_layout.count():
            it = self._grid_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._thumb_cards.clear()

        eng = self.ctrl.wallpaper_engine
        items = eng.get_library()
        cur_rel = eng.get_monitor_assignment(self._selected_monitor_key).lower()

        if not items:
            empty = QLabel(
                "📂 Wallpapers 目录目前为空\n点击上方「导入图片 / 视频」或直接将 JPG / PNG / MP4 / WebM 文件拖入 Wallpapers/ 文件夹"
            )
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(
                "color: #94a3b8; border: 1px dashed rgba(255,255,255,35); "
                "border-radius: 12px; padding: 28px; font-size: 12px;"
            )
            self._grid_layout.addWidget(empty, 0, 0, 1, 3)
            return

        cols = 3
        for i, item in enumerate(items):
            pm = eng.thumbs.get_thumbnail(item)
            card = WallpaperThumbCard(item, pm, selected=(item.rel_path.lower() == cur_rel))
            card.clicked.connect(lambda _=False, rp=item.rel_path: self._on_apply_to_selected(rp))
            card.applyAllRequested.connect(self._on_apply_to_all)
            card.revealRequested.connect(self._on_reveal_item)
            card.deleteRequested.connect(self._on_delete_item)
            self._grid_layout.addWidget(card, i // cols, i % cols)
            self._thumb_cards[item.rel_path] = card

    def _on_thumbnail_ready(self, rel_path: str):
        card = self._thumb_cards.get(rel_path)
        if card is None:
            return
        item = self.ctrl.wallpaper_engine.resolve_item(rel_path)
        if item is not None:
            card.set_thumbnail(self.ctrl.wallpaper_engine.thumbs.get_thumbnail(item))

    def _on_select_monitor(self, monitor_key: str):
        self._selected_monitor_key = monitor_key
        self.refresh()

    def _on_apply_to_selected(self, rel_path: str):
        if not self._selected_monitor_key:
            return
        self.ctrl.wallpaper_engine.set_monitor_wallpaper(self._selected_monitor_key, rel_path)
        self.refresh()

    def _on_apply_to_all(self, rel_path: str):
        self.ctrl.wallpaper_engine.set_all_monitors_wallpaper(rel_path)
        self.refresh()

    def _on_clear_current_monitor(self):
        if not self._selected_monitor_key:
            return
        self.ctrl.wallpaper_engine.set_monitor_wallpaper(self._selected_monitor_key, "")
        self.refresh()

    def _on_open_wallpapers_dir(self):
        WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(WALLPAPERS_DIR))
        except OSError:
            pass

    def _on_import_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "导入本地壁纸（支持静态图与 MP4 / WebM 动态视频）",
            str(Path.home()),
            "壁纸文件 (*.mp4 *.webm *.mov *.mkv *.jpg *.jpeg *.png *.webp *.bmp);;所有文件 (*.*)",
        )
        if not files:
            return
        imported = self.ctrl.wallpaper_engine.import_files(files)
        if imported and self._selected_monitor_key:
            self.ctrl.wallpaper_engine.set_monitor_wallpaper(self._selected_monitor_key, imported[0])
        self.refresh()

    def _on_rescan(self):
        self.ctrl.wallpaper_engine.rescan_library(emit_signal=False)
        self.refresh()

    def _on_next_wallpaper(self):
        self.ctrl.wallpaper_engine.advance_slideshow(self._selected_monitor_key or None)
        self.refresh()

    def _on_toggle_pause(self):
        self.ctrl.wallpaper_engine.toggle_manual_pause()
        self._sync_pause_btn()

    def _sync_pause_btn(self):
        paused = self.ctrl.wallpaper_engine.is_manually_paused()
        self.btn_pause_video.setText("▶️ 恢复动态" if paused else "⏸️ 暂停动态")

    def _on_reveal_item(self, rel_path: str):
        item = self.ctrl.wallpaper_engine.resolve_item(rel_path)
        if item is not None and item.abs_path.exists():
            try:
                os.startfile(str(item.abs_path.parent))
            except OSError:
                pass

    def _on_delete_item(self, rel_path: str):
        box = QMessageBox(self)
        box.setStyleSheet(DIALOG_QSS)
        box.setWindowTitle("删除壁纸")
        box.setText(f"确定要从 Wallpapers 目录永久删除「{rel_path}」吗？")
        btn_yes = box.addButton("删除", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == btn_yes:
            self.ctrl.wallpaper_engine.delete_wallpaper(rel_path)
            self.refresh()

    def _on_vol_changed(self, v: int):
        self.lbl_vol.setText(f"{v}%")
        if not self._syncing:
            self.ctrl.wallpaper_engine.set_volume(v)

    def _on_ss_interval_changed(self, _idx: int):
        if self._syncing:
            return
        iv = self.cb_ss_interval.currentData()
        if iv is not None:
            self.ctrl.wallpaper_engine.set_slideshow_cfg(interval_min=int(iv))

    def _on_amb_mon_changed(self, _idx: int):
        if self._syncing:
            return
        mk = self.cb_amb_mon.currentData()
        self.ctrl.ambient_overlay.apply_config_changes(monitor_key=str(mk or ""))

    def _on_amb_scale_changed(self, val: int):
        self.lbl_amb_scale.setText(f"{val}%")
        if not self._syncing:
            self.ctrl.ambient_overlay.apply_config_changes(scale=val / 100.0)

    def _on_amb_sens_changed(self, val: int):
        self.lbl_amb_sens.setText(f"{val}%")
        if not self._syncing:
            self.ctrl.ambient_overlay.apply_config_changes(sensitivity=val / 100.0)

    def shutdown(self):
        for sig, slot in (
            (self.ctrl.wallpaper_engine.libraryChanged, self.refresh),
            (self.ctrl.wallpaper_engine.thumbnailReady, self._on_thumbnail_ready),
            (self.ctrl.wallpaper_engine.playbackStateChanged, self._sync_pause_btn),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._thumb_cards.clear()
