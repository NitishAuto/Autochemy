"""
Shared appearance: high-contrast light/dark themes and editor styling for ORCA Suite.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Any, Dict, Tuple

DEFAULT_FONT_FAMILY = "Noto Sans"
DEFAULT_MONO_FAMILY = "DejaVu Sans Mono"
DEFAULT_FONT_SIZE = 10
HEADING_FONT_SIZE = 12

_FONT_MAPPER_INSTALLED = False
_DETECTED_UI_FONT = DEFAULT_FONT_FAMILY
_DETECTED_MONO_FONT = DEFAULT_MONO_FAMILY
_FONT_SYSTEM = "unknown"
_ALLOW_NON_BMP = True
_NON_XFT_SAFE_TEXT = False

_NON_BMP_FALLBACKS = {
    "🔍": "",
    "📺": "▶",
    "💡": "★",
    "📜": "",
    "🚀": "▶",
    "📋": "☰",
    "🔴": "●",
    "🟢": "●",
    "⚪": "○",
    "📂": "",
    "📁": "▸",
    "📄": "•",
    "🔹": "•",
    "🛡": "◈",
    "🛡️": "◈",
    "⚙": "Settings",
    "⚙️": "Settings",
    "🔬": "",
    "📊": "",
    "⚠": "!",
    "⚠️": "!",
}

_NON_XFT_ASCII_MAP = {
    "ⓘ": "[i]",
    "▶": ">",
    "▸": ">",
    "▾": "v",
    "◀": "<",
    "★": "*",
    "●": "*",
    "○": "o",
    "•": "-",
    "◦": "-",
    "◈": "*",
    "☰": "=",
    "⟳": "R",
    "↺": "<-",
    "…": "...",
    "—": "--",
    "–": "-",
    "→": "->",
    "←": "<-",
    "↔": "<->",
    "×": "x",
    "⚠": "!",
    "✓": "OK",
    "✔": "OK",
    "✘": "X",
    "Δ": "d",
}

_UI_REMAP_FAMILIES = {
    "segoe ui",
    "segoe ui semibold",
    "segoe ui light",
    "calibri",
    "tahoma",
    "microsoft sans serif",
    "arial",
    "helvetica",
    "sans-serif",
}
_MONO_REMAP_FAMILIES = {
    "consolas",
    "cascadia mono",
    "lucida console",
    "courier new",
    "courier",
    "monospace",
}


PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg_root": "#12141a",
        "bg_sidebar": "#0e1015",
        "bg_sidebar_header": "#1c2230",
        "fg_sidebar_header": "#e8edf5",
        "bg_main": "#161b22",
        "fg": "#e8edf5",
        "fg_muted": "#9da7b8",
        "accent": "#58a6ff",
        "entry_bg": "#21262d",
        "entry_fg": "#f0f3f8",
        "entry_insert": "#58a6ff",
        "editor_bg": "#0d1117",
        "editor_fg": "#e6edf3",
        "editor_insert": "#79c0ff",
        "editor_select_bg": "#264f78",
        "editor_select_fg": "#ffffff",
        "border": "#30363d",
        "tree_bg": "#161b22",
        "tree_fg": "#e8edf5",
        "tree_sel_bg": "#1f6feb",
        "tree_sel_fg": "#ffffff",
        "tab_selected": "#21262d",
        "tab_unselected": "#161b22",
        "button_bg": "#21262d",
        "button_fg": "#e8edf5",
        "trough": "#21262d",
        "panel_embed": "#1a1f28",
    },
    "light": {
        "bg_root": "#eef1f6",
        "bg_sidebar": "#e2e7f0",
        "bg_sidebar_header": "#d8dee9",
        "fg_sidebar_header": "#1a1c23",
        "bg_main": "#f7f9fc",
        "fg": "#14161c",
        "fg_muted": "#4a5568",
        "accent": "#0b5cab",
        "entry_bg": "#ffffff",
        "entry_fg": "#0d1117",
        "entry_insert": "#0969da",
        "editor_bg": "#eef2f7",
        "editor_fg": "#070b12",
        "editor_insert": "#0969da",
        "editor_select_bg": "#b6d7ff",
        "editor_select_fg": "#0d1117",
        "border": "#c5cdd8",
        "tree_bg": "#ffffff",
        "tree_fg": "#0d1117",
        "tree_sel_bg": "#0b5cab",
        "tree_sel_fg": "#ffffff",
        "tab_selected": "#ffffff",
        "tab_unselected": "#e8ecf2",
        "button_bg": "#e8ecf2",
        "button_fg": "#14161c",
        "trough": "#dde3ec",
        "panel_embed": "#2b2b2b",
    },
}


def _pick_first_available(candidates: Tuple[str, ...], avail_map: Dict[str, str], fallback: str) -> str:
    for cand in candidates:
        found = avail_map.get(cand.lower())
        if found:
            return found
    return fallback


def _detect_tk_font_system(root: tk.Misc) -> Tuple[str, bool]:
    """Return Tk fontsystem ('xft', 'x11', 'cocoa', 'win32') and whether Tcl supports non-BMP."""
    fontsystem = "unknown"
    try:
        fontsystem = str(root.tk.call("::tk::pkgconfig", "get", "fontsystem") or "unknown").lower()
    except Exception:
        pass
    allow_non_bmp = True
    try:
        patch = str(root.tk.eval("info patchlevel") or "")
        major = int(patch.split(".")[0]) if patch else 8
        if sys.platform.startswith("linux") and major < 9:
            allow_non_bmp = False
    except Exception:
        if sys.platform.startswith("linux"):
            allow_non_bmp = False
    if fontsystem in ("no-xft", "x11", "none"):
        allow_non_bmp = False
    return fontsystem, allow_non_bmp


def sanitize_ui_text(text: Any) -> Any:
    """Replace emojis/symbols that fail under Linux Tcl 8.6 or non-Xft X11 builds."""
    if not isinstance(text, str) or text.isascii():
        return text
    out = text
    if not _ALLOW_NON_BMP or _NON_XFT_SAFE_TEXT:
        for src, dst in _NON_BMP_FALLBACKS.items():
            if src in out:
                out = out.replace(src, dst)
        # Strip any remaining non-BMP characters (> U+FFFF) or variation selectors (FE0F)
        out = "".join(
            ch for ch in out
            if ord(ch) <= 0xFFFF and ord(ch) != 0xFE0F
        )
        out = out.replace("  ", " ").lstrip() if text != out and out.startswith(" ") and not text.startswith(" ") else out
    if _NON_XFT_SAFE_TEXT:
        for src, dst in _NON_XFT_ASCII_MAP.items():
            if src in out:
                out = out.replace(src, dst)
        # Prevent Tk core X11 from printing literal \uXXXX escapes for unmapped >0xFF glyphs
        out = "".join(ch if ord(ch) <= 0xFF else "?" for ch in out)
    return out


def detect_platform_fonts(root: tk.Misc) -> Tuple[str, str]:
    """Detect crisp native UI and monospace fonts available on the current OS."""
    global DEFAULT_FONT_FAMILY, DEFAULT_MONO_FAMILY, _DETECTED_UI_FONT, _DETECTED_MONO_FONT
    global _FONT_SYSTEM, _ALLOW_NON_BMP, _NON_XFT_SAFE_TEXT
    _FONT_SYSTEM, _ALLOW_NON_BMP = _detect_tk_font_system(root)
    _NON_XFT_SAFE_TEXT = (sys.platform.startswith("linux") and _FONT_SYSTEM in ("no-xft", "x11", "none"))

    try:
        available = list(tkfont.families(root))
    except tk.TclError:
        return DEFAULT_FONT_FAMILY, DEFAULT_MONO_FAMILY

    avail_map = {fam.lower(): fam for fam in available if fam}

    try:
        tk_def_family = str(tkfont.nametofont("TkDefaultFont").actual("family") or DEFAULT_FONT_FAMILY)
    except tk.TclError:
        tk_def_family = DEFAULT_FONT_FAMILY
    try:
        tk_fix_family = str(tkfont.nametofont("TkFixedFont").actual("family") or DEFAULT_MONO_FAMILY)
    except tk.TclError:
        tk_fix_family = DEFAULT_MONO_FAMILY

    if sys.platform.startswith("linux"):
        ui_candidates = (
            "Ubuntu",
            "Cantarell",
            "Noto Sans",
            "DejaVu Sans",
            "Liberation Sans",
            "FreeSans",
            "Nimbus Sans",
        )
        mono_candidates = (
            "Ubuntu Mono",
            "JetBrains Mono",
            "Fira Code",
            "DejaVu Sans Mono",
            "Noto Sans Mono",
            "Liberation Mono",
        )
    elif sys.platform == "darwin":
        ui_candidates = (
            ".AppleSystemUIFont",
            "SF Pro Text",
            "Helvetica Neue",
            "Helvetica",
        )
        mono_candidates = (
            "SF Mono",
            "Menlo",
            "Monaco",
            "Courier New",
        )
    else:
        ui_candidates = (
            "Segoe UI",
            "Calibri",
            "Arial",
        )
        mono_candidates = (
            "Consolas",
            "Cascadia Mono",
            "Courier New",
        )

    ui_font = _pick_first_available(ui_candidates, avail_map, tk_def_family)
    mono_font = _pick_first_available(mono_candidates, avail_map, tk_fix_family)

    DEFAULT_FONT_FAMILY = ui_font
    DEFAULT_MONO_FAMILY = mono_font
    _DETECTED_UI_FONT = ui_font
    _DETECTED_MONO_FONT = mono_font
    return ui_font, mono_font


def _calibrate_linux_dpi(root: tk.Misc) -> None:
    """Calibrate Tk X11 scaling on Linux so fonts are neither tiny (72 DPI) nor clipped."""
    if not sys.platform.startswith("linux"):
        return
    try:
        cur_scale = float(root.tk.call("tk", "scaling"))
    except Exception:
        cur_scale = 1.0

    dpi = None
    try:
        out = subprocess.check_output(
            ["xrdb", "-query"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=0.5,
        )
        for line in out.splitlines():
            if line.lower().startswith("xft.dpi:"):
                val = line.split(":", 1)[1].strip()
                parsed = float(val)
                if 72.0 <= parsed <= 300.0:
                    dpi = parsed
                break
    except Exception:
        pass

    if dpi is not None:
        target = dpi / 72.0
    else:
        # Many X11 setups leave Tk at 72 DPI (scaling ~1.0), making point fonts 25% too small.
        target = max(cur_scale, 96.0 / 72.0)

    target = max(1.0, min(2.5, target))
    if abs(target - cur_scale) > 0.08:
        try:
            root.tk.call("tk", "scaling", target)
        except Exception:
            pass


def _remap_font_value(value: Any, ui_font: str, mono_font: str) -> Any:
    if value is None or isinstance(value, tkfont.Font):
        return value
    if isinstance(value, (tuple, list)) and value:
        fam = value[0]
        if isinstance(fam, str):
            low = fam.strip().lower()
            # Keep Tk logical font names intact (they are already configured natively).
            if low.startswith("tk"):
                return value
            new_fam = fam
            if low in _MONO_REMAP_FAMILIES:
                new_fam = mono_font
            elif low in _UI_REMAP_FAMILIES:
                new_fam = ui_font
            if new_fam != fam:
                if isinstance(value, tuple):
                    return (new_fam,) + value[1:]
                return [new_fam] + list(value[1:])
        return value
    if isinstance(value, str):
        stripped = value.strip()
        low = stripped.lower()
        for src in _MONO_REMAP_FAMILIES:
            if low == src or low.startswith(src + " "):
                rest = stripped[len(src):]
                return ("{" + mono_font + "}" + rest) if " " in mono_font else (mono_font + rest)
        for src in _UI_REMAP_FAMILIES:
            if low == src or low.startswith(src + " "):
                rest = stripped[len(src):]
                return ("{" + ui_font + "}" + rest) if " " in ui_font else (ui_font + rest)
    return value


def install_font_mapper(ui_font: str, mono_font: str) -> None:
    """Remap legacy Windows/macOS hardcoded widget fonts cleanly on non-Windows platforms."""
    global _FONT_MAPPER_INSTALLED
    if _FONT_MAPPER_INSTALLED or os.name == "nt":
        return
    _FONT_MAPPER_INSTALLED = True

    orig_options = tk.Misc._options
    orig_font_init = tkfont.Font.__init__
    orig_style_configure = ttk.Style.configure

    def _mapped_options(self, cnf, kw=None):
        try:
            if kw and ("font" in kw or "text" in kw or "label" in kw):
                kw = dict(kw)
                if "font" in kw:
                    kw["font"] = _remap_font_value(kw["font"], _DETECTED_UI_FONT, _DETECTED_MONO_FONT)
                if "text" in kw:
                    kw["text"] = sanitize_ui_text(kw["text"])
                if "label" in kw:
                    kw["label"] = sanitize_ui_text(kw["label"])
            elif isinstance(cnf, dict) and ("font" in cnf or "text" in cnf or "label" in cnf):
                cnf = dict(cnf)
                if "font" in cnf:
                    cnf["font"] = _remap_font_value(cnf["font"], _DETECTED_UI_FONT, _DETECTED_MONO_FONT)
                if "text" in cnf:
                    cnf["text"] = sanitize_ui_text(cnf["text"])
                if "label" in cnf:
                    cnf["label"] = sanitize_ui_text(cnf["label"])
        except Exception:
            pass
        return orig_options(self, cnf, kw)

    def _mapped_font_init(self, root=None, font=None, name=None, exists=False, **options):
        try:
            if "family" in options and isinstance(options["family"], str):
                remapped = _remap_font_value((options["family"],), _DETECTED_UI_FONT, _DETECTED_MONO_FONT)
                if isinstance(remapped, tuple) and remapped:
                    options["family"] = remapped[0]
            if font is not None:
                font = _remap_font_value(font, _DETECTED_UI_FONT, _DETECTED_MONO_FONT)
        except Exception:
            pass
        return orig_font_init(self, root=root, font=font, name=name, exists=exists, **options)

    orig_var_set = tk.Variable.set
    orig_tree_insert = ttk.Treeview.insert
    orig_text_insert = tk.Text.insert

    def _mapped_style_configure(self, style, query_opt=None, **kw):
        try:
            if "font" in kw:
                kw["font"] = _remap_font_value(kw["font"], _DETECTED_UI_FONT, _DETECTED_MONO_FONT)
        except Exception:
            pass
        return orig_style_configure(self, style, query_opt=query_opt, **kw)

    def _mapped_var_set(self, value):
        try:
            if isinstance(value, str):
                value = sanitize_ui_text(value)
        except Exception:
            pass
        return orig_var_set(self, value)

    def _mapped_tree_insert(self, parent, index, iid=None, **kw):
        try:
            if "text" in kw:
                kw["text"] = sanitize_ui_text(kw["text"])
            if "values" in kw and isinstance(kw["values"], (tuple, list)):
                kw["values"] = tuple(sanitize_ui_text(v) if isinstance(v, str) else v for v in kw["values"])
        except Exception:
            pass
        return orig_tree_insert(self, parent, index, iid=iid, **kw)

    def _mapped_text_insert(self, index, chars, *args):
        try:
            if isinstance(chars, str):
                chars = sanitize_ui_text(chars)
        except Exception:
            pass
        return orig_text_insert(self, index, chars, *args)

    tk.Misc._options = _mapped_options  # type: ignore[method-assign]
    tkfont.Font.__init__ = _mapped_font_init  # type: ignore[method-assign]
    ttk.Style.configure = _mapped_style_configure  # type: ignore[method-assign]
    tk.Variable.set = _mapped_var_set  # type: ignore[method-assign]
    ttk.Treeview.insert = _mapped_tree_insert  # type: ignore[method-assign]
    tk.Text.insert = _mapped_text_insert  # type: ignore[method-assign]


def configure_default_fonts(root: tk.Misc) -> None:
    _calibrate_linux_dpi(root)
    ui_font, mono_font = detect_platform_fonts(root)
    install_font_mapper(ui_font, mono_font)

    base_size = 10 if sys.platform.startswith("linux") else DEFAULT_FONT_SIZE
    head_size = 11 if sys.platform.startswith("linux") else HEADING_FONT_SIZE

    font_sizes = {
        "TkDefaultFont": base_size,
        "TkMenuFont": base_size,
        "TkTextFont": base_size,
        "TkHeadingFont": head_size,
        "TkCaptionFont": base_size,
        "TkSmallCaptionFont": max(9, base_size - 1),
        "TkIconFont": base_size,
        "TkTooltipFont": max(9, base_size - 1),
    }
    for font_name, size in font_sizes.items():
        try:
            named_font = tkfont.nametofont(font_name)
            options: Dict[str, Any] = {"size": size, "family": ui_font}
            if font_name == "TkHeadingFont":
                options["weight"] = "bold"
            named_font.configure(**options)
        except tk.TclError:
            pass

    try:
        fixed_font = tkfont.nametofont("TkFixedFont")
        fixed_font.configure(family=mono_font, size=base_size)
    except tk.TclError:
        pass


def build_context(mode: str, font_pt: int = 12) -> Dict[str, Any]:
    mode = "dark" if mode not in PALETTES else mode
    p = PALETTES[mode]
    font_pt = max(8, min(24, int(font_pt)))
    return {
        "mode": mode,
        "palette": p,
        "font_family": DEFAULT_FONT_FAMILY,
        "font_pt": font_pt,
        "editor_bg": p["editor_bg"],
        "editor_fg": p["editor_fg"],
        "editor_insert": p["editor_insert"],
        "editor_select_bg": p["editor_select_bg"],
        "editor_select_fg": p["editor_select_fg"],
        "accent": p["accent"],
        "fg_muted": p["fg_muted"],
        "panel_embed": p["panel_embed"],
    }


def apply_editor_style(widget: tk.Widget, ctx: Dict[str, Any]) -> None:
    if widget is None:
        return
    try:
        widget.configure(
            background=ctx["editor_bg"],
            foreground=ctx["editor_fg"],
            insertbackground=ctx["editor_insert"],
            selectbackground=ctx["editor_select_bg"],
            selectforeground=ctx["editor_select_fg"],
        )
    except tk.TclError:
        pass


def configure_ttk_style(style: ttk.Style, mode: str) -> Dict[str, str]:
    mode = "dark" if mode not in PALETTES else mode
    p = PALETTES[mode]
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    bg = p["bg_main"]
    fg = p["fg"]
    ui_font = _DETECTED_UI_FONT or DEFAULT_FONT_FAMILY
    base_pt = 10 if sys.platform.startswith("linux") else DEFAULT_FONT_SIZE
    style.configure(".", background=bg, foreground=fg, fieldbackground=p["entry_bg"], font=(ui_font, base_pt))
    style.configure("TFrame", background=bg)
    style.configure("TPanedwindow", background=bg)
    style.configure("TLabel", background=bg, foreground=fg, font=(ui_font, base_pt))
    style.configure("TButton", background=p["button_bg"], foreground=p["button_fg"], padding=(10, 6), font=(ui_font, base_pt))
    style.map(
        "TButton",
        background=[("active", p["border"]), ("pressed", p["border"])],
        foreground=[("disabled", p["fg_muted"])],
    )
    style.configure("TCheckbutton", background=bg, foreground=fg)
    style.configure("TRadiobutton", background=bg, foreground=fg)
    style.configure("TEntry", fieldbackground=p["entry_bg"], foreground=p["entry_fg"], insertcolor=p["entry_insert"], padding=4)
    style.configure("TCombobox", fieldbackground=p["entry_bg"], foreground=p["entry_fg"], padding=4)
    style.map("TCombobox",
        fieldbackground=[("readonly", p["entry_bg"])],
        foreground=[("readonly", p["entry_fg"]), ("!disabled", p["entry_fg"])],
        selectbackground=[("readonly", p["entry_bg"]), ("focus", p["tree_sel_bg"])],
        selectforeground=[("readonly", p["entry_fg"]), ("focus", p["tree_sel_fg"])]
    )
    style.configure("Horizontal.TScale", background=bg, troughcolor=p["trough"])
    style.configure("Vertical.TScale", background=bg, troughcolor=p["trough"])
    style.configure("Horizontal.TScrollbar", background=p["button_bg"], troughcolor=p["trough"], arrowcolor=fg)
    style.configure("Vertical.TScrollbar", background=p["button_bg"], troughcolor=p["trough"], arrowcolor=fg)

    style.configure("TNotebook", background=bg, borderwidth=0)
    style.configure(
        "TNotebook.Tab",
        background=p["tab_unselected"],
        foreground=fg,
        padding=[14, 8],
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", p["tab_selected"])],
        foreground=[("selected", fg)],
        expand=[("selected", [1, 1, 1, 0])],
    )

    style.configure("TLabelframe", background=bg, foreground=fg, bordercolor=p["border"])
    style.configure("TLabelframe.Label", background=bg, foreground=p["accent"], font=(ui_font, base_pt, "bold"))

    style.configure(
        "Treeview",
        background=p["tree_bg"],
        foreground=p["tree_fg"],
        fieldbackground=p["tree_bg"],
        rowheight=max(26, int(base_pt * 2.5)),
        font=(ui_font, base_pt),
    )
    style.configure("Treeview.Heading", background=p["tab_unselected"], foreground=fg, font=(ui_font, base_pt, "bold"))
    style.map(
        "Treeview",
        background=[("selected", p["tree_sel_bg"])],
        foreground=[("selected", p["tree_sel_fg"])],
    )

    style.configure("TMenubutton", background=p["button_bg"], foreground=p["button_fg"], padding=(8, 4))
    style.configure("Sidebar.TButton", padding=10, width=22, background=p["button_bg"], foreground=p["button_fg"])
    style.map("Sidebar.TButton", background=[("active", p["border"])])

    style.configure("SidebarHeader.TLabel", background=p["bg_sidebar_header"], foreground=p["fg_sidebar_header"])
    return p


def style_menubar_dark(menu: tk.Menu, p: Dict[str, str]) -> None:
    """Optional dark styling for tk.Menu (Windows)."""
    try:
        bg = p["bg_sidebar_header"]
        fg = p["fg_sidebar_header"]
        menu.configure(bg=bg, fg=fg, activebackground=p["tree_sel_bg"], activeforeground=p["tree_sel_fg"], tearoff=0)
    except tk.TclError:
        pass
