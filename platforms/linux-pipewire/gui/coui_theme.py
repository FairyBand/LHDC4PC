#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""COUI 17 (ColorOS 17 / suqi8/coui) design tokens and GTK4 widget helpers."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


# Exact tokens calibrated from suqi8/coui (Colors.kt & COUIRoundCorner.kt)
COUI_LIGHT = {
    "bg_canvas": "#F0F1F2",         # backgroundWithCard
    "bg_bar": "#FAFAFA",            # bar / bottomBar
    "card_bg": "#FFFFFF",           # cardBackground
    "card_pressed": "#E6E6E6",      # cardPressed
    "card_hover": "#F7F8FA",
    "primary": "#0080FF",           # COUIThemeColors.Blue.light.primary
    "primary_hover": "#0073E6",
    "primary_pressed": "#0066CC",
    "on_primary": "#FFFFFF",
    "secondary_tint": "rgba(0, 128, 255, 0.15)",  # 0x260080FF
    "secondary_btn": "#EBEBEB",     # secondaryButton
    "secondary_btn_hover": "#E0E0E0",
    "label_primary": "rgba(0, 0, 0, 0.90)",       # 0xE6000000
    "label_secondary": "rgba(0, 0, 0, 0.54)",     # 0x8A000000
    "label_tertiary": "rgba(0, 0, 0, 0.30)",
    "divider": "rgba(0, 0, 0, 0.10)",
    "container_thin": "rgba(0, 0, 0, 0.04)",      # container4
    "success": "#00BD13",
    "success_bg": "#D9F5DD",
    "error": "#DB382C",
    "error_bg": "#FBE3E1",
    "orange": "#FF7700",
    "orange_bg": "#FFF0E0",
    "shadow": "0 2px 10px rgba(0, 0, 0, 0.04)",
}

COUI_DARK = {
    "bg_canvas": "#000000",         # backgroundWithCard
    "bg_bar": "#141414",            # bar / bottomBar
    "card_bg": "#1A1A1A",           # 0x1AFFFFFF over #000000
    "card_pressed": "#2E2E2E",
    "card_hover": "#232323",
    "primary": "#1A8CFF",           # COUIThemeColors.Blue.dark.primary
    "primary_text": "#5C9DFF",
    "primary_hover": "#3399FF",
    "primary_pressed": "#0F78E6",
    "on_primary": "#FFFFFF",
    "secondary_tint": "rgba(26, 140, 255, 0.25)", # 0x401A8CFF
    "secondary_btn": "#2C2C2C",
    "secondary_btn_hover": "#383838",
    "label_primary": "rgba(255, 255, 255, 0.90)",
    "label_secondary": "rgba(255, 255, 255, 0.58)",
    "label_tertiary": "rgba(255, 255, 255, 0.34)",
    "divider": "rgba(255, 255, 255, 0.12)",
    "container_thin": "rgba(255, 255, 255, 0.06)",
    "success": "#24B232",
    "success_bg": "#1D3620",
    "error": "#FF6C61",
    "error_bg": "#3A2220",
    "orange": "#F08222",
    "orange_bg": "#392B1E",
    "shadow": "none",
}


def build_coui_css(dark: bool) -> str:
    t = COUI_DARK if dark else COUI_LIGHT
    primary_txt = t.get("primary_text", t["primary"])
    return f"""
    window.coui-window {{
        background-color: {t["bg_canvas"]};
        color: {t["label_primary"]};
    }}
    .coui-sidebar, .coui-bottom-bar {{
        background-color: {t["bg_bar"]};
        border-color: {t["divider"]};
    }}
    .coui-sidebar {{
        border-right: 1px solid {t["divider"]};
        padding: 16px 12px;
    }}
    .coui-bottom-bar {{
        border-top: 1px solid {t["divider"]};
        padding: 8px 12px;
    }}
    .coui-headerbar {{
        background-color: {t["bg_canvas"]};
        box-shadow: none;
        border: none;
        padding: 4px 10px;
    }}
    button.coui-header-btn {{
        background-color: {t["secondary_btn"]};
        color: {t["label_primary"]};
        border: none;
        box-shadow: none;
        border-radius: 999px;
        min-height: 36px;
        padding: 6px 14px;
        font-weight: 600;
        font-size: 13px;
        transition: background-color 120ms ease;
    }}
    button.coui-header-btn:hover {{
        background-color: {t["secondary_btn_hover"]};
    }}
    .coui-guide-card {{
        background-color: {t["orange_bg"]};
        border: 1px solid {t["orange"]};
        border-radius: 22px;
        padding: 16px 18px;
    }}
    .coui-page-title {{
        font-size: 26px;
        font-weight: 700;
        color: {t["label_primary"]};
    }}
    .coui-brand-title {{
        font-size: 18px;
        font-weight: 700;
        color: {t["label_primary"]};
    }}
    .coui-brand-sub {{
        font-size: 12px;
        color: {t["label_secondary"]};
    }}
    .coui-small-title {{
        font-size: 13px;
        font-weight: 600;
        color: {t["label_secondary"]};
        margin: 14px 6px 8px 6px;
    }}
    .coui-card {{
        background-color: {t["card_bg"]};
        border-radius: 22px;
        padding: 6px 0px;
        box-shadow: {t["shadow"]};
    }}
    .coui-hero-card {{
        background-color: {t["card_bg"]};
        border-radius: 24px;
        padding: 20px;
        box-shadow: {t["shadow"]};
    }}
    .coui-row {{
        min-height: 58px;
        padding: 10px 18px;
        border-radius: 16px;
        margin: 2px 6px;
        transition: background-color 140ms ease;
    }}
    button.coui-row-btn {{
        background: transparent;
        border: none;
        box-shadow: none;
        min-height: 58px;
        padding: 10px 18px;
        border-radius: 16px;
        margin: 2px 6px;
        transition: background-color 140ms ease;
    }}
    button.coui-row-btn:hover {{
        background-color: {t["card_hover"]};
    }}
    button.coui-row-btn:active {{
        background-color: {t["card_pressed"]};
    }}
    .coui-divider {{
        background-color: {t["divider"]};
        min-height: 1px;
        margin: 0px 22px;
    }}
    .coui-row-title {{
        font-size: 15px;
        font-weight: 600;
        color: {t["label_primary"]};
    }}
    .coui-row-sub {{
        font-size: 13px;
        color: {t["label_secondary"]};
    }}
    .coui-row-value {{
        font-size: 13px;
        font-weight: 600;
        color: {primary_txt};
    }}
    .coui-metric-tile {{
        background-color: {t["container_thin"]};
        border-radius: 16px;
        padding: 12px 14px;
    }}
    .coui-metric-label {{
        font-size: 12px;
        color: {t["label_secondary"]};
    }}
    .coui-metric-val {{
        font-size: 17px;
        font-weight: 700;
        color: {t["label_primary"]};
    }}
    .coui-pill {{
        border-radius: 999px;
        padding: 4px 12px;
        font-size: 12px;
        font-weight: 600;
    }}
    .coui-pill-success {{
        background-color: {t["success_bg"]};
        color: {t["success"]};
    }}
    .coui-pill-primary {{
        background-color: {t["secondary_tint"]};
        color: {primary_txt};
    }}
    .coui-pill-warn {{
        background-color: {t["orange_bg"]};
        color: {t["orange"]};
    }}
    .coui-pill-error {{
        background-color: {t["error_bg"]};
        color: {t["error"]};
    }}
    .coui-pill-neutral {{
        background-color: {t["container_thin"]};
        color: {t["label_secondary"]};
    }}
    button.coui-nav-btn {{
        background: transparent;
        border: none;
        box-shadow: none;
        border-radius: 16px;
        min-height: 48px;
        padding: 10px 14px;
        color: {t["label_secondary"]};
        font-weight: 600;
        font-size: 14px;
        transition: background-color 140ms ease, color 140ms ease;
    }}
    button.coui-nav-btn:hover {{
        background-color: {t["container_thin"]};
        color: {t["label_primary"]};
    }}
    button.coui-nav-btn.active {{
        background-color: {t["secondary_tint"]};
        color: {primary_txt};
    }}
    button.coui-btn-primary {{
        background-color: {t["primary"]};
        color: {t["on_primary"]};
        border: none;
        box-shadow: none;
        border-radius: 999px;
        min-height: 44px;
        padding: 8px 20px;
        font-weight: 600;
        font-size: 14px;
        transition: background-color 120ms ease;
    }}
    button.coui-btn-primary:hover {{
        background-color: {t["primary_hover"]};
    }}
    button.coui-btn-primary:active {{
        background-color: {t["primary_pressed"]};
    }}
    button.coui-btn-secondary {{
        background-color: {t["secondary_btn"]};
        color: {t["label_primary"]};
        border: none;
        box-shadow: none;
        border-radius: 999px;
        min-height: 44px;
        padding: 8px 18px;
        font-weight: 600;
        font-size: 14px;
        transition: background-color 120ms ease;
    }}
    button.coui-btn-secondary:hover {{
        background-color: {t["secondary_btn_hover"]};
    }}
    button.coui-btn-danger {{
        background-color: {t["error_bg"]};
        color: {t["error"]};
        border: none;
        box-shadow: none;
        border-radius: 999px;
        min-height: 44px;
        padding: 8px 18px;
        font-weight: 600;
        font-size: 14px;
    }}
    button.coui-chip {{
        background-color: {t["container_thin"]};
        color: {t["label_primary"]};
        border: 1.5px solid transparent;
        box-shadow: none;
        border-radius: 16px;
        min-height: 48px;
        padding: 8px 14px;
        font-weight: 600;
        font-size: 13px;
        transition: background-color 120ms ease, border-color 120ms ease;
    }}
    button.coui-chip:hover {{
        background-color: {t["secondary_btn"]};
    }}
    button.coui-chip.selected {{
        background-color: {t["secondary_tint"]};
        color: {primary_txt};
        border-color: {t["primary"]};
    }}
    .coui-log-view {{
        background-color: {t["container_thin"]};
        border-radius: 16px;
        padding: 12px;
        font-family: monospace;
        font-size: 12px;
        color: {t["label_primary"]};
    }}
    """


def make_small_title(text: str) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=0.0)
    lbl.add_css_class("coui-small-title")
    return lbl


def make_pill(text: str, tone: str = "neutral") -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.add_css_class("coui-pill")
    lbl.add_css_class(f"coui-pill-{tone}")
    lbl.set_valign(Gtk.Align.CENTER)
    return lbl


def set_pill_tone(lbl: Gtk.Label, text: str, tone: str) -> None:
    for c in ("success", "primary", "warn", "error", "neutral"):
        lbl.remove_css_class(f"coui-pill-{c}")
    lbl.add_css_class(f"coui-pill-{tone}")
    lbl.set_text(text)


class CouiCard(Gtk.Box):
    """COUI grouped card container with automatic hairline dividers."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("coui-card")
        self._row_count = 0

    def add_row(self, widget: Gtk.Widget) -> None:
        if self._row_count > 0:
            sep = Gtk.Box()
            sep.add_css_class("coui-divider")
            self.append(sep)
        self.append(widget)
        self._row_count += 1


def make_preference_row(
    title: str,
    subtitle: str = "",
    trailing: Optional[Gtk.Widget] = None,
    clickable: bool = False,
    on_click=None,
) -> tuple[Gtk.Widget, Gtk.Label, Gtk.Label]:
    outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    outer.set_hexpand(True)

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    text_box.set_hexpand(True)
    text_box.set_valign(Gtk.Align.CENTER)

    t_lbl = Gtk.Label(label=title, xalign=0.0, wrap=True)
    t_lbl.add_css_class("coui-row-title")
    text_box.append(t_lbl)

    s_lbl = Gtk.Label(label=subtitle, xalign=0.0, wrap=True)
    s_lbl.add_css_class("coui-row-sub")
    if not subtitle:
        s_lbl.set_visible(False)
    text_box.append(s_lbl)

    outer.append(text_box)
    if trailing is not None:
        trailing.set_valign(Gtk.Align.CENTER)
        outer.append(trailing)

    if clickable:
        btn = Gtk.Button()
        btn.set_child(outer)
        btn.add_css_class("coui-row-btn")
        if on_click is not None:
            btn.connect("clicked", lambda _b: on_click())
        return btn, t_lbl, s_lbl

    outer.add_css_class("coui-row")
    return outer, t_lbl, s_lbl
