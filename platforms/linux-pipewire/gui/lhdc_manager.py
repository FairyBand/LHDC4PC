#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""LHDC4PC Linux GUI Manager (GTK4 + Libadwaita, COUI 17 Design Language)."""

from __future__ import annotations

import os
from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

GUI_DIR = Path(__file__).resolve().parent
if str(GUI_DIR) not in sys.path:
    sys.path.insert(0, str(GUI_DIR))

from coui_theme import (
    CouiCard,
    build_coui_css,
    make_pill,
    make_preference_row,
    make_small_title,
    set_pill_tone,
)
from lhdc_controller import (
    QUALITY_LABELS,
    QUALITY_STRING_TO_INX,
    LhdcController,
    SystemState,
)


NAV_ITEMS = [
    ("dashboard", "状态看板", "audio-headphones-symbolic"),
    ("backend", "后端与固件", "application-x-firmware-symbolic"),
    ("install", "安装与服务", "system-software-install-symbolic"),
    ("logs", "运行日志", "utilities-terminal-symbolic"),
]

BITRATE_OPTIONS = [
    (9, "auto", "自动 ABR"),
    (8, "1000", "1000 kbps"),
    (7, "900", "900 kbps"),
    (6, "500", "500 kbps"),
    (5, "400", "400 kbps"),
]


class LhdcManagerWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, ctrl: LhdcController) -> None:
        super().__init__(application=app, title="LHDC4PC 蓝牙音频管理")
        self.ctrl = ctrl
        self.set_default_size(980, 700)
        self.set_size_request(360, 540)
        self.add_css_class("coui-window")

        self._theme_mode = "system"  # system | light | dark
        self._css_provider = Gtk.CssProvider()
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self._style_mgr = Adw.StyleManager.get_default()
        self._style_mgr.connect("notify::dark", lambda *_: self._apply_theme())
        self._apply_theme()

        self._busy = False
        self._last_state: SystemState | None = None
        self._profile_buttons: list[tuple[str, Gtk.Button]] = []
        self._bitrate_buttons: list[tuple[int, str, Gtk.Button]] = []
        self._nav_rail_btns: dict[str, Gtk.Button] = {}
        self._nav_bottom_btns: dict[str, Gtk.Button] = {}
        self._cap_pills: dict[str, Gtk.Label] = {}
        self._backend_radios: dict[str, Gtk.CheckButton] = {}
        self._build_mode = "auto"

        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        # Root layout: horizontal (sidebar + content) with bottom bar for narrow windows
        self._root_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._toast_overlay.set_child(self._root_vbox)

        self._main_hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._main_hbox.set_vexpand(True)
        self._root_vbox.append(self._main_hbox)

        self._sidebar = self._build_sidebar()
        self._main_hbox.append(self._sidebar)

        # Right content pane
        content_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        content_col.set_hexpand(True)
        content_col.set_vexpand(True)
        self._main_hbox.append(content_col)

        header = Adw.HeaderBar()
        header.add_css_class("coui-headerbar")
        header.set_show_title(False)

        self._header_title = Gtk.Label(label="状态看板")
        self._header_title.add_css_class("coui-brand-title")
        self._header_title.set_margin_start(16)
        header.pack_start(self._header_title)

        self._theme_btn = Gtk.Button(label="主题: 自动")
        self._theme_btn.add_css_class("coui-header-btn")
        self._theme_btn.connect("clicked", self._on_cycle_theme)
        header.pack_end(self._theme_btn)

        refresh_btn = Gtk.Button(label="刷新")
        refresh_btn.add_css_class("coui-header-btn")
        refresh_btn.connect("clicked", lambda _b: self.refresh_state(force=True))
        header.pack_end(refresh_btn)

        content_col.append(header)

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_vexpand(True)
        content_col.append(self._stack)

        self._stack.add_named(self._wrap_scroll(self._build_dashboard_page()), "dashboard")
        self._stack.add_named(self._wrap_scroll(self._build_backend_page()), "backend")
        self._stack.add_named(self._wrap_scroll(self._build_install_page()), "install")
        self._stack.add_named(self._wrap_scroll(self._build_logs_page()), "logs")

        self._bottom_bar = self._build_bottom_bar()
        self._bottom_bar.set_visible(False)
        self._root_vbox.append(self._bottom_bar)

        # Responsive breakpoint for touch/narrow windows
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760px"))
        bp.add_setter(self._sidebar, "visible", False)
        bp.add_setter(self._bottom_bar, "visible", True)
        self.add_breakpoint(bp)

        self._switch_page("dashboard")
        self.refresh_state(force=True)
        GLib.timeout_add(1200, self._on_timer_tick)

    def _apply_theme(self) -> None:
        if self._theme_mode == "dark":
            dark = True
        elif self._theme_mode == "light":
            dark = False
        else:
            dark = self._style_mgr.get_dark()
        self._css_provider.load_from_data(build_coui_css(dark).encode("utf-8"))

    def _on_cycle_theme(self, _btn: Gtk.Button) -> None:
        order = [("system", "主题: 自动"), ("light", "主题: 浅色"), ("dark", "主题: 深色")]
        cur_idx = next((i for i, (k, _) in enumerate(order) if k == self._theme_mode), 0)
        nxt_key, nxt_lbl = order[(cur_idx + 1) % len(order)]
        self._theme_mode = nxt_key
        self._theme_btn.set_label(nxt_lbl)
        self._apply_theme()

    def _wrap_scroll(self, child: Gtk.Widget) -> Gtk.ScrolledWindow:
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_vexpand(True)
        clamp = Adw.Clamp(maximum_size=780, tightening_threshold=560)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)
        clamp.set_margin_top(6)
        clamp.set_margin_bottom(24)
        clamp.set_child(child)
        sw.set_child(clamp)
        return sw

    def _build_sidebar(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("coui-sidebar")
        box.set_size_request(210, -1)

        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        brand.set_margin_start(10)
        brand.set_margin_end(10)
        brand.set_margin_bottom(14)
        t = Gtk.Label(label="LHDC4PC", xalign=0.0)
        t.add_css_class("coui-brand-title")
        s = Gtk.Label(label="COUI 17 · PipeWire", xalign=0.0)
        s.add_css_class("coui-brand-sub")
        brand.append(t)
        brand.append(s)
        box.append(brand)

        for key, label, _icon in NAV_ITEMS:
            btn = Gtk.Button(label=label)
            btn.add_css_class("coui-nav-btn")
            btn.set_halign(Gtk.Align.FILL)
            btn.get_child().set_halign(Gtk.Align.START)
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            box.append(btn)
            self._nav_rail_btns[key] = btn

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        box.append(spacer)

        self._sidebar_tier_pill = make_pill("检测中...", "neutral")
        self._sidebar_tier_pill.set_halign(Gtk.Align.START)
        self._sidebar_tier_pill.set_margin_start(8)
        box.append(self._sidebar_tier_pill)
        return box

    def _build_bottom_bar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.add_css_class("coui-bottom-bar")
        bar.set_homogeneous(True)
        for key, label, _icon in NAV_ITEMS:
            btn = Gtk.Button(label=label)
            btn.add_css_class("coui-nav-btn")
            btn.connect("clicked", lambda _b, k=key: self._switch_page(k))
            bar.append(btn)
            self._nav_bottom_btns[key] = btn
        return bar

    def _switch_page(self, key: str) -> None:
        self._stack.set_visible_child_name(key)
        title_map = {k: lbl for k, lbl, _ in NAV_ITEMS}
        self._header_title.set_text(title_map.get(key, "LHDC4PC"))
        for k, btn in self._nav_rail_btns.items():
            if k == key:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")
        for k, btn in self._nav_bottom_btns.items():
            if k == key:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    # ==================== Page 1: Dashboard ====================

    def _build_dashboard_page(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        # Onboarding banner when LHDC PipeWire SPA plugin is not yet installed
        self._not_installed_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._not_installed_card.add_css_class("coui-guide-card")
        self._not_installed_card.set_margin_top(6)
        self._not_installed_card.set_margin_bottom(8)
        self._not_installed_card.set_visible(False)

        ni_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        ni_title = Gtk.Label(label="LHDC PipeWire 服务未安装", xalign=0.0, wrap=True)
        ni_title.add_css_class("coui-row-title")
        ni_title.set_hexpand(True)
        ni_top.append(ni_title)
        ni_top.append(make_pill("未安装", "warn"))
        self._not_installed_card.append(ni_top)

        ni_sub = Gtk.Label(
            label="尚未安装用户态 LHDC PipeWire 插件。你可以直接前往「安装与服务」一键构建并安装（零手机固件即可开箱使用开源 LHDC V5）。",
            xalign=0.0,
            wrap=True,
        )
        ni_sub.add_css_class("coui-row-sub")
        self._not_installed_card.append(ni_sub)

        ni_btn = Gtk.Button(label="前往安装与服务")
        ni_btn.add_css_class("coui-btn-primary")
        ni_btn.set_halign(Gtk.Align.START)
        ni_btn.connect("clicked", lambda _b: self._switch_page("install"))
        self._not_installed_card.append(ni_btn)
        page.append(self._not_installed_card)

        # Hero Card
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        hero.add_css_class("coui-hero-card")
        hero.set_margin_top(6)

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        dev_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        dev_box.set_hexpand(True)
        self._hero_dev_name = Gtk.Label(label="未检测到蓝牙音频设备", xalign=0.0, wrap=True)
        self._hero_dev_name.add_css_class("coui-page-title")
        self._hero_dev_sub = Gtk.Label(label="请连接支持 LHDC 的蓝牙耳机", xalign=0.0, wrap=True)
        self._hero_dev_sub.add_css_class("coui-row-sub")
        dev_box.append(self._hero_dev_name)
        dev_box.append(self._hero_dev_sub)
        top_row.append(dev_box)

        self._hero_status_pill = make_pill("空闲", "neutral")
        top_row.append(self._hero_status_pill)
        hero.append(top_row)

        # 4-metric grid
        grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        grid.set_column_homogeneous(True)
        self._metric_codec = self._make_metric_tile("编码与采样率", "—")
        self._metric_fmt = self._make_metric_tile("位深与模式", "—")
        self._metric_br = self._make_metric_tile("实时码率", "—")
        self._metric_lat = self._make_metric_tile("平均编码延迟", "—")
        grid.attach(self._metric_codec[0], 0, 0, 1, 1)
        grid.attach(self._metric_fmt[0], 1, 0, 1, 1)
        grid.attach(self._metric_br[0], 0, 1, 1, 1)
        grid.attach(self._metric_lat[0], 1, 1, 1, 1)
        hero.append(grid)

        # Tier & negotiated features pills
        feat_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._hero_tier_pill = make_pill("后端: 检测中", "primary")
        self._hero_feat_pill = make_pill("扩展特性: 无", "neutral")
        feat_row.append(self._hero_tier_pill)
        feat_row.append(self._hero_feat_pill)
        hero.append(feat_row)
        page.append(hero)

        # Profile / Sample Rate Card
        page.append(make_small_title("编码版本与采样率（与 GNOME / KDE 系统声音设置同步）"))
        prof_card = CouiCard()
        prof_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        prof_inner.set_margin_start(18)
        prof_inner.set_margin_end(18)
        prof_inner.set_margin_top(14)
        prof_inner.set_margin_bottom(14)

        self._profile_flow = Gtk.FlowBox()
        self._profile_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._profile_flow.set_column_spacing(8)
        self._profile_flow.set_row_spacing(8)
        self._profile_flow.set_min_children_per_line(2)
        self._profile_flow.set_max_children_per_line(4)
        self._profile_flow.set_visible(False)
        prof_inner.append(self._profile_flow)

        self._profile_empty_lbl = Gtk.Label(
            label="连接蓝牙耳机后，可在此直接点击切换 LHDC V5 (44.1k/48k/96k/192k)、V3 及 AAC/SBC。",
            xalign=0.0,
            wrap=True,
        )
        self._profile_empty_lbl.add_css_class("coui-row-sub")
        self._profile_empty_lbl.set_valign(Gtk.Align.CENTER)
        prof_inner.append(self._profile_empty_lbl)
        prof_card.add_row(prof_inner)
        page.append(prof_card)

        # Bitrate / ABR Card
        page.append(make_small_title("码率与 ABR 音质控制"))
        br_card = CouiCard()
        br_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        br_inner.set_margin_start(16)
        br_inner.set_margin_end(16)
        br_inner.set_margin_top(12)
        br_inner.set_margin_bottom(10)

        br_flow = Gtk.FlowBox()
        br_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        br_flow.set_column_spacing(8)
        br_flow.set_row_spacing(8)
        br_flow.set_min_children_per_line(2)
        br_flow.set_max_children_per_line(5)
        for inx, qstr, qlabel in BITRATE_OPTIONS:
            btn = Gtk.Button(label=qlabel)
            btn.add_css_class("coui-chip")
            btn.connect("clicked", lambda _b, i=inx, s=qstr: self._on_select_bitrate(i, s))
            br_flow.append(btn)
            self._bitrate_buttons.append((inx, qstr, btn))
        br_inner.append(br_flow)
        br_card.add_row(br_inner)

        self._persist_switch = Gtk.Switch()
        self._persist_switch.set_active(True)
        row_persist, _, _ = make_preference_row(
            "同时保存为 WirePlumber 默认码率",
            "开启后重启或重新连接耳机仍保持所选码率",
            trailing=self._persist_switch,
        )
        br_card.add_row(row_persist)
        page.append(br_card)

        return page

    def _make_metric_tile(self, label: str, val: str) -> tuple[Gtk.Box, Gtk.Label]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("coui-metric-tile")
        l1 = Gtk.Label(label=label, xalign=0.0)
        l1.add_css_class("coui-metric-label")
        l2 = Gtk.Label(label=val, xalign=0.0, wrap=True)
        l2.add_css_class("coui-metric-val")
        box.append(l1)
        box.append(l2)
        return box, l2

    # ==================== Page 2: Backend & Firmware ====================

    def _build_backend_page(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        page.append(make_small_title("LHDC 实现方式"))
        mode_card = CouiCard()

        r_auto = Gtk.CheckButton()
        r_os = Gtk.CheckButton(group=r_auto)
        self._backend_radios = {"auto": r_auto, "opensource": r_os}

        row_auto, _, _ = make_preference_row(
            "自动双层（推荐）",
            "无厂商库时用内置开源 C99；检测到提取固件后自动升级为 Native AOT 完整层",
            trailing=r_auto,
            clickable=True,
            on_click=lambda: self._on_switch_backend_mode("auto"),
        )
        row_os, _, _ = make_preference_row(
            "强制纯开源 C99（零专有固件）",
            "仅使用内置 Apache-2.0 LHDC V5 有损编码器，限制能力在开源范围内",
            trailing=r_os,
            clickable=True,
            on_click=lambda: self._on_switch_backend_mode("opensource"),
        )
        mode_card.add_row(row_auto)
        mode_card.add_row(row_os)
        page.append(mode_card)

        page.append(make_small_title("当前生效能力矩阵"))
        cap_card = CouiCard()
        caps = [
            ("v5_lossy", "LHDC V5 有损编码", "44.1 / 48 / 96 / 192 kHz · 16/24-bit · ≤1000 kbps · ABR"),
            ("v5_s32", "LHDC V5 32-bit PCM 输入", "需 Native AOT（已提取手机固件库）"),
            ("v5_ext", "LHDC V5 AR / JAS / META 扩展", "需 Native AOT 且耳机支持对应能力位"),
            ("v3_v4", "LHDC V3 / V4 / LLAC", "需 Native AOT（AOSP 未开源 V3/V4）"),
        ]
        for key, title, sub in caps:
            pill = make_pill("检测中", "neutral")
            self._cap_pills[key] = pill
            row, _, _ = make_preference_row(title, sub, trailing=pill)
            cap_card.add_row(row)
        page.append(cap_card)

        page.append(make_small_title("手机厂商固件加载（已通过 OnePlus 16 固件测试）"))
        fw_card = CouiCard()
        self._fw_status_pill = make_pill("未提取", "neutral")
        row_fw, _, self._fw_sub_lbl = make_preference_row(
            "Android ROM 提取库与 Native AOT 状态",
            "支持 OTA ZIP (payload.bin)、super.img、system.img 或已解包目录",
            trailing=self._fw_status_pill,
        )
        fw_card.add_row(row_fw)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_box.add_css_class("coui-row")
        btn_file = Gtk.Button(label="选择固件文件 (ZIP / IMG)")
        btn_file.add_css_class("coui-btn-primary")
        btn_file.set_hexpand(True)
        btn_file.connect("clicked", self._on_pick_firmware_file)

        btn_dir = Gtk.Button(label="选择已解包固件目录")
        btn_dir.add_css_class("coui-btn-secondary")
        btn_dir.set_hexpand(True)
        btn_dir.connect("clicked", self._on_pick_firmware_dir)

        btn_box.append(btn_file)
        btn_box.append(btn_dir)
        fw_card.add_row(btn_box)
        page.append(fw_card)

        return page

    # ==================== Page 3: Install & Services ====================

    def _build_install_page(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        page.append(make_small_title("PipeWire 与系统服务状态"))
        svc_card = CouiCard()
        self._pw_ver_pill = make_pill("—", "neutral")
        r1, _, _ = make_preference_row("系统 PipeWire 版本", "自动匹配多架构 SPA 插件目录", trailing=self._pw_ver_pill)
        svc_card.add_row(r1)

        self._spa_pill = make_pill("未安装", "warn")
        r2, _, _ = make_preference_row("用户态 SPA 覆盖层", "~/.local/lib/lhdc4pc/spa-0.2", trailing=self._spa_pill)
        svc_card.add_row(r2)

        self._svc_pw_pill = make_pill("—", "neutral")
        r3, _, _ = make_preference_row("pipewire & wireplumber 服务", "用户级 systemd 音频服务", trailing=self._svc_pw_pill)
        svc_card.add_row(r3)

        svc_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        svc_btn_row.add_css_class("coui-row")
        btn_restart = Gtk.Button(label="重启 PipeWire / WirePlumber")
        btn_restart.add_css_class("coui-btn-secondary")
        btn_restart.set_hexpand(True)
        btn_restart.connect("clicked", self._on_restart_services)
        svc_btn_row.append(btn_restart)
        svc_card.add_row(svc_btn_row)
        page.append(svc_card)

        page.append(make_small_title("一键构建、安装与卸载"))
        inst_card = CouiCard()

        mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mode_row.add_css_class("coui-row")
        mode_lbl = Gtk.Label(label="构建目标模式", xalign=0.0)
        mode_lbl.add_css_class("coui-row-title")
        mode_lbl.set_hexpand(True)
        mode_row.append(mode_lbl)

        self._build_mode_btns: dict[str, Gtk.Button] = {}
        for m, ml in [("auto", "自动双层"), ("opensource", "纯开源"), ("ipc", "IPC")]:
            b = Gtk.Button(label=ml)
            b.add_css_class("coui-chip")
            if m == self._build_mode:
                b.add_css_class("selected")
            b.connect("clicked", lambda _b, mm=m: self._on_select_build_mode(mm))
            mode_row.append(b)
            self._build_mode_btns[m] = b
        inst_card.add_row(mode_row)

        act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        act_row.add_css_class("coui-row")
        btn_install = Gtk.Button(label="一键构建并安装 PipeWire 插件")
        btn_install.add_css_class("coui-btn-primary")
        btn_install.set_hexpand(True)
        btn_install.connect("clicked", self._on_build_install_spa)
        act_row.append(btn_install)
        inst_card.add_row(act_row)

        desk_row, _, _ = make_preference_row(
            "添加到桌面应用菜单",
            "生成 ~/.local/share/applications/lhdc4pc-manager.desktop 与图标",
            trailing=make_pill("快捷方式", "primary"),
            clickable=True,
            on_click=self._on_install_desktop,
        )
        inst_card.add_row(desk_row)

        uninst_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        uninst_box.add_css_class("coui-row")
        btn_uninst = Gtk.Button(label="卸载用户态插件覆盖层")
        btn_uninst.add_css_class("coui-btn-danger")
        btn_uninst.set_hexpand(True)
        btn_uninst.connect("clicked", self._on_confirm_uninstall)
        uninst_box.append(btn_uninst)
        inst_card.add_row(uninst_box)

        page.append(inst_card)
        return page

    # ==================== Page 4: Logs ====================

    def _build_logs_page(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        page.append(make_small_title("任务执行与诊断日志"))

        card = CouiCard()
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top.add_css_class("coui-row")
        self._task_pill = make_pill("空闲", "neutral")
        top.append(self._task_pill)
        sp = Gtk.Box()
        sp.set_hexpand(True)
        top.append(sp)

        btn_copy = Gtk.Button(label="复制日志")
        btn_copy.add_css_class("coui-btn-secondary")
        btn_copy.connect("clicked", self._on_copy_logs)
        btn_clear = Gtk.Button(label="清空")
        btn_clear.add_css_class("coui-btn-secondary")
        btn_clear.connect("clicked", lambda _b: self._log_buf.set_text(""))
        top.append(btn_copy)
        top.append(btn_clear)
        card.add_row(top)

        self._progress = Gtk.ProgressBar()
        self._progress.set_margin_start(18)
        self._progress.set_margin_end(18)
        self._progress.set_margin_bottom(8)
        self._progress.set_visible(False)
        card.append(self._progress)

        self._log_buf = Gtk.TextBuffer()
        tv = Gtk.TextView(buffer=self._log_buf)
        tv.set_editable(False)
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.add_css_class("coui-log-view")

        sw = Gtk.ScrolledWindow()
        sw.set_min_content_height(380)
        sw.set_vexpand(True)
        sw.set_margin_start(14)
        sw.set_margin_end(14)
        sw.set_margin_bottom(14)
        sw.set_child(tv)
        self._log_view = tv
        card.add_row(sw)

        page.append(card)
        return page

    # ==================== Refresh & Actions ====================

    def _toast(self, msg: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast.new(msg))

    def _append_log(self, line: str) -> None:
        end = self._log_buf.get_end_iter()
        self._log_buf.insert(end, line + "\n")
        mark = self._log_buf.create_mark(None, self._log_buf.get_end_iter(), False)
        self._log_view.scroll_to_mark(mark, 0.0, False, 0.0, 0.0)

    def _on_timer_tick(self) -> bool:
        self.refresh_state(force=False)
        if self._busy:
            self._progress.pulse()
        return True

    def refresh_state(self, force: bool = False) -> None:
        st = self.ctrl.get_system_state(query_pw=True)
        self._last_state = st

        # Tier pills
        tier_map = {
            "native-aot": ("Native AOT 完整层", "success"),
            "opensource-c99": ("开源 C99 基础层", "primary"),
            "ipc-daemon": ("IPC 守护进程", "warn"),
            "not-installed": ("未安装插件", "error"),
        }
        t_lbl, t_tone = tier_map.get(st.active_tier, ("未知", "neutral"))
        set_pill_tone(self._sidebar_tier_pill, t_lbl, t_tone)
        set_pill_tone(self._hero_tier_pill, f"后端: {t_lbl}", t_tone)
        self._not_installed_card.set_visible(not st.spa_installed)

        # Radio sync
        if st.forced_backend == "opensource":
            self._backend_radios["opensource"].set_active(True)
        else:
            self._backend_radios["auto"].set_active(True)

        # Capabilities matrix
        has_full = st.active_tier in ("native-aot", "ipc-daemon")
        set_pill_tone(self._cap_pills["v5_lossy"], "已启用", "success" if st.spa_installed else "neutral")
        set_pill_tone(self._cap_pills["v5_s32"], "已解锁" if has_full else "需固件", "success" if has_full else "neutral")
        set_pill_tone(self._cap_pills["v5_ext"], "已解锁" if has_full else "需固件", "success" if has_full else "neutral")
        set_pill_tone(self._cap_pills["v3_v4"], "已解锁" if has_full else "需固件", "success" if has_full else "neutral")

        # Firmware & service status
        if st.native_so_installed:
            set_pill_tone(self._fw_status_pill, "已编译安装", "success")
            self._fw_sub_lbl.set_text(f"已加载 liblhdc_native.so | 源码目录: {st.extracted_libs_dir or '已构建'}")
        elif st.extracted_libs_present:
            set_pill_tone(self._fw_status_pill, "已提取待构建", "warn")
            self._fw_sub_lbl.set_text(f"检测到固件库: {st.extracted_libs_dir}")
        else:
            set_pill_tone(self._fw_status_pill, "未提取 (纯开源运行中)", "neutral")

        set_pill_tone(self._pw_ver_pill, st.pipewire_version, "primary")
        set_pill_tone(self._spa_pill, "已安装" if st.spa_installed else "未安装", "success" if st.spa_installed else "warn")
        pw_ok = st.services.get("pipewire") == "active" and st.services.get("wireplumber") == "active"
        set_pill_tone(
            self._svc_pw_pill,
            "运行中" if pw_ok else f"pw:{st.services.get('pipewire')}",
            "success" if pw_ok else "warn",
        )

        # Device + Telemetry hero
        dev = st.device
        tel = st.telemetry
        if dev is None:
            self._hero_dev_name.set_text("未检测到蓝牙音频设备")
            self._hero_dev_sub.set_text("请在系统蓝牙中连接支持 LHDC 的耳机")
            set_pill_tone(self._hero_status_pill, "未连接", "neutral")
            self._metric_codec[1].set_text("—")
            self._metric_fmt[1].set_text("—")
            self._metric_br[1].set_text("—")
            self._metric_lat[1].set_text("—")
            set_pill_tone(self._hero_feat_pill, "扩展特性: —", "neutral")
            self._rebuild_profile_chips(None)
        else:
            self._hero_dev_name.set_text(dev.device_name)
            self._hero_dev_sub.set_text(f"{dev.address}  ·  节点状态: {dev.node_state}")
            if tel.active:
                set_pill_tone(self._hero_status_pill, f"{tel.codec} 传输中", "success")
                sr_khz = f"{tel.sample_rate / 1000:g} kHz" if tel.sample_rate else "—"
                self._metric_codec[1].set_text(f"{tel.codec} · {sr_khz}")
                mode_s = "ABR 自动" if tel.abr_enabled else "固定码率"
                self._metric_fmt[1].set_text(f"{tel.bits_per_sample}-bit · {mode_s}")
                self._metric_br[1].set_text(f"{tel.bitrate_kbps} kbps")
                self._metric_lat[1].set_text(f"{tel.avg_encode_us:.1f} µs")
                active_feats = [k.upper() for k, v in (tel.features or {}).items() if v]
                set_pill_tone(
                    self._hero_feat_pill,
                    f"扩展特性: {', '.join(active_feats) if active_feats else '标准'}",
                    "primary" if active_feats else "neutral",
                )
            else:
                set_pill_tone(self._hero_status_pill, "已连接空闲", "primary")
                sr_khz = f"{dev.sample_rate / 1000:g} kHz" if dev.sample_rate else "—"
                self._metric_codec[1].set_text(f"{dev.codec or dev.active_profile} · {sr_khz}")
                self._metric_fmt[1].set_text(dev.audio_format or "—")
                self._metric_br[1].set_text("待机")
                self._metric_lat[1].set_text("—")
                set_pill_tone(self._hero_feat_pill, "扩展特性: 播放时显示", "neutral")

            if force or len(self._profile_buttons) != len(dev.profiles) or any(
                p.name != bname for p, (bname, _) in zip(dev.profiles, self._profile_buttons)
            ):
                self._rebuild_profile_chips(dev)
            else:
                for p, (_n, btn) in zip(dev.profiles, self._profile_buttons):
                    if p.active:
                        btn.add_css_class("selected")
                    else:
                        btn.remove_css_class("selected")

        # Bitrate chips highlight
        active_q = (
            dev.quality_inx
            if (dev is not None and dev.node_id is not None)
            else QUALITY_STRING_TO_INX.get(st.persistent_quality, 9)
        )
        for inx, _qstr, btn in self._bitrate_buttons:
            if inx == active_q:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def _rebuild_profile_chips(self, dev) -> None:
        while True:
            child = self._profile_flow.get_first_child()
            if child is None:
                break
            self._profile_flow.remove(child)
        self._profile_buttons.clear()

        if dev is None or not dev.profiles:
            self._profile_flow.set_visible(False)
            self._profile_empty_lbl.set_visible(True)
            return

        self._profile_empty_lbl.set_visible(False)
        self._profile_flow.set_visible(True)
        for prof in dev.profiles:
            btn = Gtk.Button(label=prof.description)
            btn.add_css_class("coui-chip")
            if prof.active:
                btn.add_css_class("selected")
            btn.connect(
                "clicked",
                lambda _b, c=dev.card_name, pn=prof.name: self._on_select_profile(c, pn),
            )
            self._profile_flow.append(btn)
            self._profile_buttons.append((prof.name, btn))

    def _on_select_profile(self, card_name: str, profile_name: str) -> None:
        ok, msg = self.ctrl.set_card_profile(card_name, profile_name)
        self._toast(msg if ok else f"切换失败: {msg}")
        self.refresh_state(force=True)

    def _on_select_bitrate(self, inx: int, qstr: str) -> None:
        if self._persist_switch.get_active():
            self.ctrl.set_persistent_quality(qstr)
        dev = self._last_state.device if self._last_state else None
        if dev is not None and dev.node_id is not None:
            ok, msg = self.ctrl.set_runtime_quality(dev.node_id, inx)
            self._toast(f"码率已切换为 {QUALITY_LABELS.get(inx, qstr)}" if ok else msg)
        elif self._persist_switch.get_active():
            self._toast(f"已保存默认码率: {qstr}")
        else:
            self._toast("当前无活跃蓝牙输出节点")
        self.refresh_state(force=False)

    def _on_switch_backend_mode(self, mode: str) -> None:
        st = self._last_state
        if st and ((mode == "opensource" and st.forced_backend == "opensource") or (mode == "auto" and not st.forced_backend)):
            return
        ok, msg = self.ctrl.set_backend_mode(mode, restart_services=True)
        self._toast(msg if ok else f"切换失败: {msg}")
        self.refresh_state(force=True)

    def _on_select_build_mode(self, mode: str) -> None:
        self._build_mode = mode
        for m, btn in self._build_mode_btns.items():
            if m == mode:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def _start_async_task(self, title: str, starter) -> None:
        if self._busy:
            self._toast("已有后台任务正在执行，请稍候")
            return
        self._busy = True
        self._progress.set_visible(True)
        set_pill_tone(self._task_pill, f"执行中: {title}", "primary")
        self._append_log(f"=== {title} ===")
        self._switch_page("logs")

        def on_line(line: str) -> None:
            GLib.idle_add(self._append_log, line)

        def on_done(rc: int) -> None:
            def _finish() -> None:
                self._busy = False
                self._progress.set_visible(False)
                if rc == 0:
                    set_pill_tone(self._task_pill, f"完成: {title}", "success")
                    self._toast(f"{title} 完成")
                else:
                    set_pill_tone(self._task_pill, f"失败 (rc={rc})", "error")
                    self._toast(f"{title} 失败，请查看日志")
                self.refresh_state(force=True)

            GLib.idle_add(_finish)

        starter(on_line, on_done)

    def _on_pick_firmware_file(self, _btn: Gtk.Button) -> None:
        dlg = Gtk.FileDialog(title="选择手机官方固件文件 (OTA ZIP / super.img / system.img)")
        dlg.open(self, None, self._on_firmware_file_chosen)

    def _on_firmware_file_chosen(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            f = dlg.open_finish(res)
        except Exception:
            return
        if f and f.get_path():
            path = f.get_path()
            self._start_async_task(
                "提取固件并编译 Native AOT",
                lambda on_l, on_d: self.ctrl.extract_and_compile_firmware(path, on_l, on_d),
            )

    def _on_pick_firmware_dir(self, _btn: Gtk.Button) -> None:
        dlg = Gtk.FileDialog(title="选择已解包固件目录")
        dlg.select_folder(self, None, self._on_firmware_dir_chosen)

    def _on_firmware_dir_chosen(self, dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            f = dlg.select_folder_finish(res)
        except Exception:
            return
        if f and f.get_path():
            path = f.get_path()
            self._start_async_task(
                "从目录加载固件并编译 Native AOT",
                lambda on_l, on_d: self.ctrl.extract_and_compile_firmware(path, on_l, on_d),
            )

    def _on_build_install_spa(self, _btn: Gtk.Button) -> None:
        self._start_async_task(
            f"构建并安装 PipeWire 插件 ({self._build_mode})",
            lambda on_l, on_d: self.ctrl.build_and_install_spa(self._build_mode, "", on_l, on_d),
        )

    def _on_restart_services(self, _btn: Gtk.Button) -> None:
        self._start_async_task(
            "重启 PipeWire / WirePlumber 服务",
            lambda on_l, on_d: self.ctrl.restart_audio_services(on_l, on_d),
        )

    def _on_install_desktop(self) -> None:
        try:
            out = self.ctrl.install_desktop_entry()
            self._toast(f"已添加桌面快捷方式: {out.name}")
        except Exception as exc:
            self._toast(f"安装快捷方式失败: {exc}")

    def _on_confirm_uninstall(self, _btn: Gtk.Button) -> None:
        dlg = Adw.AlertDialog(
            heading="确认卸载用户态 LHDC 插件？",
            body="将移除 ~/.local/lib/lhdc4pc 及相关 WirePlumber / PipeWire 用户配置，并重启音频服务恢复系统默认蓝牙栈。",
        )
        dlg.add_response("cancel", "取消")
        dlg.add_response("uninstall", "确认卸载")
        dlg.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", self._on_uninstall_response)
        dlg.present(self)

    def _on_uninstall_response(self, _dlg: Adw.AlertDialog, resp: str) -> None:
        if resp == "uninstall":
            self._start_async_task(
                "卸载 LHDC 用户态插件",
                lambda on_l, on_d: self.ctrl.uninstall_overlay(on_l, on_d),
            )

    def _on_copy_logs(self, _btn: Gtk.Button) -> None:
        txt = self._log_buf.get_text(
            self._log_buf.get_start_iter(), self._log_buf.get_end_iter(), True
        )
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(txt)
            self._toast("日志已复制到剪贴板")


class LhdcManagerApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id="io.github.lhdc4pc.Manager",
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self._ctrl = LhdcController()

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = LhdcManagerWindow(self, self._ctrl)
        win.present()


def main() -> int:
    app = LhdcManagerApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
