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
from typing import Any, Dict, Optional, Tuple

from modules import modern_style, safe_store
from modules.modern_style import mix, px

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
        "bg_root": "#0f1319",
        "bg_sidebar": "#0b0e13",
        "bg_sidebar_header": "#171d26",
        "fg_sidebar_header": "#e6ebf2",
        "bg_main": "#141922",
        "fg": "#e6ebf2",
        "fg_muted": "#97a3b6",
        "accent": "#5b9dff",
        "on_accent": "#08111f",
        "entry_bg": "#1b222d",
        "entry_fg": "#f0f3f8",
        "entry_insert": "#5b9dff",
        "editor_bg": "#0d1117",
        "editor_fg": "#e6edf3",
        "editor_insert": "#79c0ff",
        "editor_select_bg": "#264f78",
        "editor_select_fg": "#ffffff",
        "border": "#2c3543",
        "tree_bg": "#181e28",
        "tree_fg": "#e6ebf2",
        "tree_sel_bg": "#24497f",
        "tree_sel_fg": "#ffffff",
        "tab_selected": "#1e2632",
        "tab_unselected": "#141922",
        "button_bg": "#1e2632",
        "button_fg": "#e6ebf2",
        "trough": "#1b222d",
        "panel_embed": "#1a1f28",
    },
    "light": {
        "bg_root": "#f6f8fb",
        "bg_sidebar": "#ffffff",
        "bg_sidebar_header": "#eef2f8",
        "fg_sidebar_header": "#0f172a",
        "bg_main": "#f6f8fb",
        "fg": "#0f172a",
        "fg_muted": "#56637a",
        "accent": "#2563eb",
        "on_accent": "#ffffff",
        "entry_bg": "#ffffff",
        "entry_fg": "#0f172a",
        "entry_insert": "#2563eb",
        "editor_bg": "#ffffff",
        "editor_fg": "#0f172a",
        "editor_insert": "#2563eb",
        "editor_select_bg": "#bfdbfe",
        "editor_select_fg": "#0f172a",
        "border": "#d5dce7",
        "tree_bg": "#ffffff",
        "tree_fg": "#0f172a",
        "tree_sel_bg": "#dbe8ff",
        "tree_sel_fg": "#12306b",
        "tab_selected": "#ffffff",
        "tab_unselected": "#eef2f8",
        "button_bg": "#ffffff",
        "button_fg": "#1b2537",
        "trough": "#e6ebf3",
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


TEXT_SIZES = (("Small", 0.9), ("Normal", 1.0), ("Large", 1.2), ("Very large", 1.45))
_DISPLAY_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "AutoChemy_User_Data", ".autochemy_display.json")
_LINUX_TEXT = 1.1  # point sizes look smaller on Linux than the same sizes on Windows and macOS


def text_size() -> float:
    """The factor chosen under View > Text size."""
    try:
        value = float((safe_store.read_json(_DISPLAY_FILE) or {}).get("text_size", 1.0))
    except Exception:
        return 1.0
    return value if 0.5 <= value <= 3.0 else 1.0


def save_text_size(value: float) -> None:
    safe_store.write_json(_DISPLAY_FILE, {"text_size": float(value)})


def _desktop_dpi() -> Optional[float]:
    """The DPI that the Linux desktop publishes for its scaling (Xft.dpi), or None."""
    value = ""
    try:
        out = subprocess.check_output(["xrdb", "-query"], stderr=subprocess.DEVNULL, text=True, timeout=0.5)
        for line in out.splitlines():
            if line.lower().startswith("xft.dpi:"):
                value = line.split(":", 1)[1].strip()
                break
    except Exception:
        # xrdb is not installed everywhere. Tk reads the same resources for a window of class Xft.
        try:
            probe = tk.Tk(className="Xft")
            probe.withdraw()
            value = probe.option_get("dpi", "Dpi")
            probe.destroy()
        except Exception:
            pass
    try:
        dpi = float(value)
    except ValueError:
        return None
    return dpi if 72.0 <= dpi <= 300.0 else None


def linux_dpi(desktop: Optional[float], tk_scaling: float, width: int, height: int) -> float:
    """DPI to draw with. A desktop that asks for more than 96 is followed.

    Without desktop scaling a 4K screen still says 96, and everything would be tiny there. The
    smaller side counts, so that two ordinary screens side by side are not taken for a large one.
    """
    dpi = desktop if desktop else max(96.0, tk_scaling * 72.0)
    if dpi < 110 and min(height, width * 9 / 16) >= 1800:
        dpi = 144.0
    return max(96.0, min(240.0, dpi))


def configure_scale(root: tk.Misc) -> None:
    """Set the size of text (tk scaling) and of everything measured in pixels (modern_style.px)."""
    chosen = text_size()
    try:
        current = float(root.tk.call("tk", "scaling"))
        if sys.platform.startswith("linux"):
            dpi = linux_dpi(_desktop_dpi(), current, root.winfo_screenwidth(), root.winfo_screenheight())
            root.tk.call("tk", "scaling", dpi / 72.0 * _LINUX_TEXT * chosen)
            modern_style.ui_scale = dpi / 96.0 * chosen
        else:
            if chosen != 1.0:
                root.tk.call("tk", "scaling", current * chosen)
            modern_style.ui_scale = chosen
    except tk.TclError:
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
    configure_scale(root)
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
    rounded = modern_style.apply(style, p)

    bg = p["bg_main"]
    fg = p["fg"]
    muted = p["fg_muted"]
    line = p["border"]
    ui_font = _DETECTED_UI_FONT or DEFAULT_FONT_FAMILY
    base_pt = 10 if sys.platform.startswith("linux") else DEFAULT_FONT_SIZE
    # The rounded images are transparent at the corners, so the widget behind them has
    # to stay in the page colour in every state.
    button_bg = bg if rounded else p["button_bg"]
    flat = {"bordercolor": bg, "lightcolor": bg, "darkcolor": bg}

    style.configure(".", background=bg, foreground=fg, fieldbackground=p["entry_bg"],
                    troughcolor=p["trough"], font=(ui_font, base_pt),
                    selectbackground=p["editor_select_bg"], selectforeground=p["editor_select_fg"],
                    insertcolor=p["entry_insert"], bordercolor=line, lightcolor=bg, darkcolor=bg,
                    focuscolor=p["accent"])
    style.map(".", foreground=[("disabled", muted)])
    style.configure("TFrame", background=bg)
    style.configure("TPanedwindow", background=bg)
    style.configure("Sash", sashthickness=px(8), gripcount=0, **flat)
    style.configure("TSeparator", background=line)
    style.configure("TLabel", background=bg, foreground=fg, font=(ui_font, base_pt))
    style.map("TLabel", background=[("disabled", bg)], foreground=[("disabled", muted)])

    for name in ("TButton", "TMenubutton"):
        style.configure(name, background=button_bg, foreground=p["button_fg"], padding=px(10, 5),
                        width="", anchor="center", font=(ui_font, base_pt),
                        **({"borderwidth": 0} if rounded else {}))
        style.map(name, background=[("active", button_bg if rounded else line)],
                  foreground=[("disabled", mix(bg, muted, 0.65))])
    style.configure("TMenubutton", padding=px(10, 5, 2, 5))
    style.configure("Accent.TButton", background=bg if rounded else p["accent"],
                    foreground=p["on_accent"], padding=px(14, 6), font=(ui_font, base_pt, "bold"))
    style.map("Accent.TButton", background=[("active", bg if rounded else p["accent"])],
              foreground=[("disabled", muted)])
    for name in ("Toolbutton", "Tab.Toolbutton"):
        style.configure(name, background=bg, foreground=muted, padding=px(8, 5), anchor="center",
                        font=(ui_font, base_pt), borderwidth=0)
        style.map(name, background=[("active", bg)],
                  foreground=[("selected", p["accent"]), ("disabled", mix(bg, muted, 0.5)), ("active", fg)])
    style.configure("Tab.Toolbutton", padding=px(11, 5))

    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, background=bg, foreground=fg, padding=px(2, 3))
        style.map(name, background=[("active", bg)], foreground=[("disabled", muted)])

    field = p["entry_bg"]
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=field, background=bg, foreground=p["entry_fg"],
                        insertcolor=p["entry_insert"], padding=px(7, 4), arrowcolor=muted,
                        selectbackground=p["editor_select_bg"], selectforeground=p["editor_select_fg"])
        style.map(name, foreground=[("disabled", muted)], fieldbackground=[("readonly", field)],
                  bordercolor=[("focus", p["accent"])])
    style.configure("TSpinbox", lightcolor=field, darkcolor=field, bordercolor=line, arrowsize=px(11))
    style.map("TCombobox", background=[("active", bg)],
              fieldbackground=[("readonly", field)],
              foreground=[("disabled", muted), ("readonly", p["entry_fg"])],
              selectbackground=[("readonly", field)],
              selectforeground=[("readonly", p["entry_fg"])])
    style.configure("Choice.TButton", foreground=p["accent"], font=(ui_font, base_pt + 3, "bold"), padding=px(12, 7))
    root = style.master
    # Classic Tk widgets (editors, lists, plain dialogs) created from now on. Colours that a
    # section sets itself still win.
    for cls in ("Text", "Listbox"):
        for option, value in (("relief", "flat"), ("borderWidth", 0), ("highlightThickness", 1),
                              ("highlightBackground", line), ("highlightColor", p["accent"]),
                              ("background", field), ("foreground", p["entry_fg"]),
                              ("insertBackground", p["entry_insert"]),
                              ("selectBackground", p["editor_select_bg"]),
                              ("selectForeground", p["editor_select_fg"])):
            root.option_add(f"*{cls}.{option}", value)
    for cls in ("Toplevel", "Frame", "Panedwindow", "Label", "Canvas"):
        root.option_add(f"*{cls}.background", bg)
    root.option_add("*Label.foreground", fg)
    for option, value in (("background", field), ("foreground", p["entry_fg"]),
                          ("selectBackground", p["tree_sel_bg"]), ("selectForeground", p["tree_sel_fg"]),
                          ("borderWidth", 0)):
        root.option_add(f"*TCombobox*Listbox.{option}", value)

    for orient in ("Horizontal", "Vertical"):
        style.configure(f"{orient}.TScale", background=bg, troughcolor=p["trough"], **flat)
        style.map(f"{orient}.TScale", background=[("active", bg)])
        style.configure(f"{orient}.TScrollbar", background=bg if rounded else p["button_bg"],
                        troughcolor=bg, arrowcolor=muted, **flat)
        style.map(f"{orient}.TScrollbar", background=[("active", bg if rounded else line)])
        style.configure(f"{orient}.TProgressbar", background=p["accent"], troughcolor=p["trough"],
                        bordercolor=p["trough"], lightcolor=p["accent"], darkcolor=p["accent"],
                        thickness=px(8))

    style.configure("TNotebook", background=bg, borderwidth=0, **flat)
    style.configure("TNotebook.Tab", background=bg, foreground=muted, padding=px(12, 6), **flat)
    style.map("TNotebook.Tab", background=[("selected", p["tab_selected"])],
              foreground=[("selected", p["accent"])])
    # Notebooks that use responsive.TabStrip draw their own wrapping tab row.
    style.layout("Strip.TNotebook", [("Notebook.client", {"sticky": "nsew"})])
    style.layout("Strip.TNotebook.Tab", [])
    style.configure("Strip.TNotebook", background=bg, borderwidth=0, tabmargins=0, **flat)

    style.configure("TLabelframe", background=bg, foreground=fg, bordercolor=line, lightcolor=bg,
                    darkcolor=bg)
    style.configure("TLabelframe.Label", background=bg, foreground=fg, font=(ui_font, base_pt, "bold"))

    style.configure("Treeview", background=p["tree_bg"], foreground=p["tree_fg"],
                    fieldbackground=p["tree_bg"], rowheight=max(px(26), tkfont.Font(root=style.master, font=(ui_font, base_pt)).metrics("linespace") + px(8)),
                    font=(ui_font, base_pt), bordercolor=line, lightcolor=p["tree_bg"],
                    darkcolor=p["tree_bg"], borderwidth=1)
    style.configure("Treeview.Heading", background=p["bg_sidebar_header"], foreground=muted,
                    font=(ui_font, base_pt, "bold"), relief="flat", padding=px(6, 5),
                    bordercolor=line, lightcolor=p["bg_sidebar_header"], darkcolor=p["bg_sidebar_header"])
    style.map("Treeview.Heading", background=[("active", line)], foreground=[("active", fg)])
    style.map("Treeview", background=[("selected", p["tree_sel_bg"])],
              foreground=[("selected", p["tree_sel_fg"])])
    return p


def recolor_classic_borders(widget: tk.Misc, p: Dict[str, str]) -> None:
    """Follow a theme change on editors and lists that already exist."""
    for child in widget.winfo_children():
        if child.winfo_class() in ("Text", "Listbox"):
            child.configure(highlightbackground=p["border"], highlightcolor=p["accent"])
        recolor_classic_borders(child, p)


def style_menu(menu: tk.Menu, p: Dict[str, str]) -> None:
    """Colour a tk.Menu; macOS draws its own menu bar and ignores this."""
    try:
        bg = p["bg_sidebar_header"]
        fg = p["fg_sidebar_header"]
        menu.configure(bg=bg, fg=fg, activebackground=p["tree_sel_bg"], activeforeground=p["tree_sel_fg"], tearoff=0)
    except tk.TclError:
        pass
