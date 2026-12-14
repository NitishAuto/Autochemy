"""
Crisp vector-rendered UI icons using Pillow + ImageTk.PhotoImage.

Avoids Linux/Tcl 8.6 non-BMP emoji bugs and missing symbol glyphs by rendering
antialiased 4x-supersampled RGBA icons directly into PhotoImage objects.
"""
from __future__ import annotations

import tkinter as tk
from typing import Dict, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageTk
    _HAS_PIL = True
except Exception:
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]
    _HAS_PIL = False

_ICON_CACHE: Dict[Tuple[int, str, int], "ImageTk.PhotoImage"] = {}


def _resample_lanczos():
    if hasattr(Image, "Resampling"):
        return Image.Resampling.LANCZOS
    return Image.LANCZOS  # type: ignore[attr-defined]


def _root_key(widget: Optional[tk.Misc]) -> int:
    try:
        top = widget.winfo_toplevel() if widget is not None else tk._get_default_root()
        return id(top) if top is not None else 0
    except Exception:
        return 0


def get_icon(name: str, widget: Optional[tk.Misc] = None, size: int = 16):
    """Return a cached PhotoImage icon for *name*, or None if Pillow is unavailable."""
    if not _HAS_PIL:
        return None
    key = (_root_key(widget), name, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    s = max(12, int(size))
    scale = 4
    w = s * scale
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if name == "tutorial":
        # Rounded red badge with white play triangle
        pad = 3
        d.rounded_rectangle([pad, w * 0.16, w - pad, w * 0.84], radius=int(w * 0.18), fill=(220, 38, 38, 255))
        d.polygon([(w * 0.40, w * 0.32), (w * 0.40, w * 0.68), (w * 0.70, w * 0.50)], fill=(255, 255, 255, 255))
    elif name == "bulb":
        # Warm golden lightbulb
        d.ellipse([w * 0.22, w * 0.10, w * 0.78, w * 0.66], fill=(245, 158, 11, 255), outline=(180, 83, 9, 255), width=scale)
        d.rectangle([w * 0.36, w * 0.60, w * 0.64, w * 0.78], fill=(217, 119, 6, 255))
        d.rounded_rectangle([w * 0.36, w * 0.78, w * 0.64, w * 0.90], radius=2 * scale, fill=(100, 116, 139, 255))
    elif name == "search":
        # Blue magnifying glass
        stroke = max(3, int(1.8 * scale))
        d.ellipse([w * 0.14, w * 0.14, w * 0.66, w * 0.66], outline=(37, 99, 235, 255), width=stroke)
        d.line([(w * 0.60, w * 0.60), (w * 0.88, w * 0.88)], fill=(37, 99, 235, 255), width=stroke)
    elif name == "folder":
        # Amber folder icon
        d.polygon(
            [(w * 0.10, w * 0.22), (w * 0.40, w * 0.22), (w * 0.48, w * 0.32), (w * 0.90, w * 0.32),
             (w * 0.90, w * 0.82), (w * 0.10, w * 0.82)],
            fill=(245, 158, 11, 255),
            outline=(180, 83, 9, 255),
        )
        d.rectangle([w * 0.12, w * 0.36, w * 0.88, w * 0.80], fill=(251, 191, 36, 255))
    elif name == "history":
        # Slate clock badge
        stroke = max(3, int(1.6 * scale))
        d.ellipse([w * 0.12, w * 0.12, w * 0.88, w * 0.88], outline=(51, 65, 85, 255), width=stroke, fill=(241, 245, 249, 255))
        d.line([(w * 0.50, w * 0.26), (w * 0.50, w * 0.52), (w * 0.70, w * 0.62)], fill=(37, 99, 235, 255), width=stroke)
    elif name == "rocket":
        # Indigo upward launch arrow/rocket
        d.polygon([(w * 0.50, w * 0.08), (w * 0.76, w * 0.56), (w * 0.58, w * 0.56), (w * 0.58, w * 0.88),
                   (w * 0.42, w * 0.88), (w * 0.42, w * 0.56), (w * 0.24, w * 0.56)],
                  fill=(11, 92, 171, 255))
    elif name == "list":
        # Job Manager checklist bars
        d.rounded_rectangle([w * 0.16, w * 0.14, w * 0.84, w * 0.88], radius=2 * scale, fill=(248, 250, 252, 255), outline=(71, 85, 105, 255), width=scale)
        for y in (0.34, 0.52, 0.70):
            d.line([(w * 0.28, w * y), (w * 0.72, w * y)], fill=(11, 92, 171, 255), width=max(2, int(1.4 * scale)))
    elif name == "info":
        # Crisp blue circled 'i'
        d.ellipse([w * 0.10, w * 0.10, w * 0.90, w * 0.90], fill=(2, 132, 199, 255))
        d.ellipse([w * 0.43, w * 0.23, w * 0.57, w * 0.37], fill=(255, 255, 255, 255))
        d.rounded_rectangle([w * 0.43, w * 0.44, w * 0.57, w * 0.77], radius=scale, fill=(255, 255, 255, 255))
    elif name in ("dot_green", "dot_red", "dot_gray"):
        colors = {
            "dot_green": ((22, 163, 74, 255), (21, 128, 61, 255)),
            "dot_red": ((220, 38, 38, 255), (185, 28, 28, 255)),
            "dot_gray": ((148, 163, 184, 255), (100, 116, 139, 255)),
        }
        fill_c, out_c = colors[name]
        d.ellipse([w * 0.16, w * 0.16, w * 0.84, w * 0.84], fill=fill_c, outline=out_c, width=scale)
    elif name == "shield":
        # Stylized emerald/blue emblem fallback
        d.polygon([(w * 0.50, w * 0.08), (w * 0.86, w * 0.24), (w * 0.78, w * 0.68), (w * 0.50, w * 0.92),
                   (w * 0.22, w * 0.68), (w * 0.14, w * 0.24)],
                  fill=(11, 92, 171, 255))
    else:
        return None

    resized = img.resize((s, s), _resample_lanczos())
    try:
        photo = ImageTk.PhotoImage(resized, master=widget)
    except Exception:
        photo = ImageTk.PhotoImage(resized)
    _ICON_CACHE[key] = photo
    return photo


def attach_icon(widget: tk.Misc, name: str, size: int = 15, *, compound: str = tk.LEFT) -> bool:
    """Attach a crisp Pillow icon to a Tk/ttk widget if available."""
    ico = get_icon(name, widget, size=size)
    if ico is None:
        return False
    try:
        cur_text = str(widget.cget("text") or "").strip()
        # Strip plain ASCII/unicode fallback prefix when rendering image icon
        for prefix in ("▶ ", "★ ", "☰ ", "• "):
            if cur_text.startswith(prefix):
                cur_text = cur_text[len(prefix):]
                break
        if cur_text:
            widget.configure(image=ico, text=" " + cur_text, compound=compound)
        else:
            widget.configure(image=ico)
        widget._ui_icon = ico  # type: ignore[attr-defined]
        return True
    except Exception:
        return False
