"""
Rounded, flat ttk element set for AutoChemy.

ttk has no rounded corners of its own, so buttons, fields, tabs, check marks and
scrollbars are drawn with Pillow as small nine-slice images. The images are created
once per Tk root and repainted in place when the theme changes, which updates every
widget that is already on screen. Without Pillow the plain "clam" look is kept.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Dict

try:
    from PIL import Image, ImageDraw, ImageTk
    _HAS_PIL = True
except Exception:  # pragma: no cover - Pillow is a hard dependency of the figures
    _HAS_PIL = False

_SCALE = 4

# How much larger than on a 96 DPI screen the pixel-sized parts are drawn; set by app_theme.
ui_scale = 1.0


def px(*values):
    """Pixel sizes for this screen: one number, or a tuple for several."""
    scaled = tuple(int(round(v * ui_scale)) for v in values)
    return scaled[0] if len(scaled) == 1 else scaled


def mix(a: str, b: str, t: float) -> str:
    """Blend two #rrggbb colours; t=0 gives a, t=1 gives b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _finish(im, w, h):
    return im.resize(px(w, h), Image.Resampling.LANCZOS)


def _canvas(w, h, base):
    # Transparent pixels carry the fill colour so that resampling leaves no dark fringe.
    rgb = tuple(int(base[i:i + 2], 16) for i in (1, 3, 5))
    im = Image.new("RGBA", (w * _SCALE, h * _SCALE), rgb + (0,))
    return im, ImageDraw.Draw(im)


def rounded(w, h, radius, fill, outline=None, width=1):
    im, d = _canvas(w, h, outline or fill)
    s = _SCALE
    d.rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=radius * s, fill=fill,
                        outline=outline, width=width * s if outline else 0)
    return _finish(im, w, h)


def _bar(w, h, x0, y0, x1, y1, fill):
    im, d = _canvas(w, h, fill)
    s = _SCALE
    d.rounded_rectangle([x0 * s, y0 * s, x1 * s - 1, y1 * s - 1],
                        radius=min(x1 - x0, y1 - y0) * s / 2, fill=fill)
    return _finish(im, w, h)


def _check(fill, outline, mark=None, round_=False):
    im, d = _canvas(16, 16, outline)
    s = _SCALE
    box = [s, s, 15 * s - 1, 15 * s - 1]
    if round_:
        d.ellipse(box, fill=fill, outline=outline, width=int(1.3 * s))
        if mark:
            d.ellipse([5.2 * s, 5.2 * s, 10.8 * s, 10.8 * s], fill=mark)
    else:
        d.rounded_rectangle(box, radius=4 * s, fill=fill, outline=outline, width=int(1.3 * s))
        if mark:
            d.line([(4.6 * s, 8.2 * s), (7 * s, 10.7 * s), (11.6 * s, 5.4 * s)],
                   fill=mark, width=int(1.8 * s), joint="curve")
    return _finish(im, 16, 16)


def _chevron(color):
    im, d = _canvas(18, 10, color)
    s = _SCALE
    d.line([(4 * s, 3 * s), (8 * s, 7 * s), (12 * s, 3 * s)], fill=color,
           width=int(1.7 * s), joint="curve")
    return _finish(im, 18, 10)


def _knob(fill, outline):
    im, d = _canvas(16, 16, outline)
    s = _SCALE
    d.ellipse([s, s, 15 * s - 1, 15 * s - 1], fill=fill, outline=outline, width=2 * s)
    return _finish(im, 16, 16)


def _paint(p: Dict[str, str]) -> Dict[str, "Image.Image"]:
    bg, fg, acc = p["bg_main"], p["fg"], p["accent"]
    btn, line, field = p["button_bg"], p["border"], p["entry_bg"]
    on_acc = p["on_accent"]
    faint = mix(bg, line, 0.5)
    tint = mix(bg, acc, 0.14)
    thumb = mix(bg, fg, 0.24)

    # ttk fills an element by repeating the middle of its image. A long image keeps that to a
    # few copies; small ones make wide fields and long scrollbars visibly slow to draw.
    def box(fill, outline=None, width=1):
        return rounded(180, 40, 6, fill, outline, width)

    return {
        "button": box(btn, line),
        "button_hover": box(mix(btn, acc, 0.10), mix(line, acc, 0.45)),
        "button_down": box(mix(btn, acc, 0.22), acc),
        "button_focus": box(btn, acc),
        "button_off": box(mix(bg, btn, 0.4), faint),
        "accent": box(acc),
        "accent_hover": box(mix(acc, "#000000", 0.14)),
        "accent_focus": box(acc, mix(acc, fg, 0.5), 2),
        "accent_off": box(mix(bg, line, 0.8)),
        "tool": box(bg),
        "tool_hover": box(mix(bg, fg, 0.07)),
        "tool_on": box(tint, mix(bg, acc, 0.45)),
        "field": box(field, line),
        "field_hover": box(field, mix(line, fg, 0.25)),
        "field_focus": box(field, acc, 2),
        "field_off": box(mix(bg, line, 0.3), faint),
        "chevron": _chevron(p["fg_muted"]),
        "check": _check(field, mix(line, fg, 0.3)),
        "check_on": _check(acc, acc, on_acc),
        "check_off": _check(mix(bg, line, 0.4), line),
        "check_on_off": _check(mix(bg, line, 0.9), line, p["fg_muted"]),
        "radio": _check(field, mix(line, fg, 0.3), round_=True),
        "radio_on": _check(acc, acc, on_acc, round_=True),
        "radio_off": _check(mix(bg, line, 0.4), line, round_=True),
        "radio_on_off": _check(mix(bg, line, 0.9), line, p["fg_muted"], round_=True),
        "vthumb": _bar(12, 240, 3, 0, 9, 240, thumb),
        "vthumb_hover": _bar(12, 240, 2, 0, 10, 240, mix(bg, fg, 0.42)),
        "hthumb": _bar(240, 12, 0, 3, 240, 9, thumb),
        "hthumb_hover": _bar(240, 12, 0, 2, 240, 10, mix(bg, fg, 0.42)),
        "htrough": _bar(240, 16, 0, 6, 240, 10, mix(bg, line, 0.9)),
        "vtrough": _bar(16, 240, 6, 0, 10, 240, mix(bg, line, 0.9)),
        "knob": _knob(field, acc),
        "knob_hover": _knob(mix(field, acc, 0.25), acc),
        "knob_off": _knob(bg, line),
    }


def _create_elements(style: ttk.Style, im: Dict[str, "ImageTk.PhotoImage"]) -> None:
    # ttk looks up the moving part by the end of its name, so ".thumb" and ".slider" matter.
    def make(name, base, *states, border=8, sticky="nsew", **kw):
        if border == 8:
            border = px(8)
            kw.setdefault("width", px(18))
            kw.setdefault("height", px(18))
            kw.setdefault("padding", px(2, 1))
        style.element_create(name, "image", im[base],
                             *[tuple(s[:-1]) + (im[s[-1]],) for s in states],
                             border=border, sticky=sticky, **kw)

    make("AC.button", "button", ("disabled", "button_off"), ("pressed", "button_down"),
         ("active", "button_hover"), ("focus", "button_focus"))
    make("AC.accent", "accent", ("disabled", "accent_off"), ("pressed", "accent_hover"),
         ("active", "accent_hover"), ("focus", "accent_focus"))
    make("AC.tool", "tool", ("selected", "tool_on"), ("pressed", "tool_on"), ("active", "tool_hover"))
    make("AC.field", "field", ("disabled", "field_off"), ("focus", "field_focus"),
         ("active", "field_hover"))
    make("AC.chevron", "chevron", border=0, sticky="")
    for kind in ("check", "radio"):
        make(f"AC.{kind}", kind, ("disabled", "selected", f"{kind}_on_off"),
             ("disabled", f"{kind}_off"), ("selected", f"{kind}_on"),
             border=0, width=px(22), sticky="w")
    make("AC.Vertical.Scrollbar.thumb", "vthumb", ("disabled", "vtrough"), ("pressed", "vthumb_hover"),
         ("active", "vthumb_hover"), border=px(0, 6), height=px(24))
    make("AC.Horizontal.Scrollbar.thumb", "hthumb", ("disabled", "htrough"), ("pressed", "hthumb_hover"),
         ("active", "hthumb_hover"), border=px(6, 0), width=px(24))
    make("AC.Horizontal.Scale.trough", "htrough", border=px(6, 0), width=px(24), sticky="ew")
    make("AC.Vertical.Scale.trough", "vtrough", border=px(0, 6), height=px(24), sticky="ns")
    make("AC.Scale.slider", "knob", ("disabled", "knob_off"), ("pressed", "knob_hover"),
         ("active", "knob_hover"), border=0, sticky="")


def _create_layouts(style: ttk.Style) -> None:
    def push(element):
        return [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})]})]

    style.layout("TButton", push("AC.button"))
    style.layout("Accent.TButton", push("AC.accent"))
    style.layout("Kit.Accent.TButton", push("AC.accent"))
    style.layout("Toolbutton", push("AC.tool"))
    style.layout("Tab.Toolbutton", push("AC.tool"))
    style.layout("TMenubutton", [("AC.button", {"sticky": "nsew", "children": [
        ("AC.chevron", {"side": "right", "sticky": ""}),
        ("Menubutton.padding", {"sticky": "nsew", "children": [
            ("Menubutton.label", {"side": "left", "sticky": ""})]})]})])
    style.layout("TEntry", [("AC.field", {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [
            ("Entry.textarea", {"sticky": "nsew"})]})]})])
    style.layout("TCombobox", [("AC.field", {"sticky": "nsew", "children": [
        ("AC.chevron", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nsew", "children": [
            ("Combobox.textarea", {"sticky": "nsew"})]})]})])
    for kind, cls in (("check", "Checkbutton"), ("radio", "Radiobutton")):
        style.layout(f"T{cls}", [(f"{cls}.padding", {"sticky": "nsew", "children": [
            (f"AC.{kind}", {"side": "left", "sticky": ""}),
            (f"{cls}.label", {"side": "left", "sticky": "nsew"})]})])
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("AC.Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
    style.layout("Horizontal.TScrollbar", [("Horizontal.Scrollbar.trough", {"sticky": "ew", "children": [
        ("AC.Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
    style.layout("Horizontal.TScale", [("AC.Horizontal.Scale.trough", {"sticky": "ew", "children": [
        ("AC.Scale.slider", {"side": "left", "sticky": ""})]})])
    style.layout("Vertical.TScale", [("AC.Vertical.Scale.trough", {"sticky": "ns", "children": [
        ("AC.Scale.slider", {"side": "top", "sticky": ""})]})])


def apply(style: ttk.Style, palette: Dict[str, str]) -> bool:
    """Create (first call) or repaint the rounded elements. Returns False without Pillow."""
    if not _HAS_PIL:
        return False
    root = style.master
    pictures = _paint(palette)
    images = getattr(root, "_ac_style_images", None)
    if images is not None:
        for key, picture in pictures.items():
            images[key].paste(picture)
        return True
    try:
        images = {key: ImageTk.PhotoImage(pic, master=root) for key, pic in pictures.items()}
        _create_elements(style, images)
        _create_layouts(style)
    except tk.TclError:
        return False
    root._ac_style_images = images
    return True
