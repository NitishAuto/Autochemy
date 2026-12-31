"""
Window frame of AutoChemy: the navigation sidebar and its icons.

The sidebar lists every section directly. It shrinks to an icon rail on small windows and
scrolls when the window is too short for all entries, so no section can drop off the end.
"""
from __future__ import annotations

import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Callable, Dict, List, Optional, Tuple

from modules import app_theme
from modules.modern_style import mix, px
from modules.ui_kit import wheel_steps

try:
    from PIL import Image, ImageDraw, ImageTk
    _HAS_PIL = True
except Exception:
    _HAS_PIL = False

# Line icons on a 24 x 24 grid: ("line", points) / ("oval", x0, y0, x1, y1) / ("dot", x, y, r)
ICONS: Dict[str, List[tuple]] = {
    "Input Creator": [("line", 13, 4, 5, 4, 5, 20, 19, 20, 19, 12), ("line", 10, 14, 20, 4), ("line", 10, 14, 9, 16)],
    "Molecule Editor": [("line", 8, 8, 15, 6), ("line", 8, 10, 14, 17), ("oval", 3, 5, 9, 11),
                        ("oval", 15, 3, 20, 8), ("oval", 13, 15, 19, 21)],
    "Output Viewer": [("line", 4, 4, 4, 20, 20, 20), ("line", 7, 15, 11, 10, 14, 13, 19, 6)],
    "Orbitals": [("oval", 3, 8, 12, 16), ("oval", 12, 8, 21, 16), ("dot", 12, 12, 1.6)],
    "Excited State": [("line", 4, 19, 20, 19), ("line", 4, 5, 20, 5), ("line", 12, 16, 12, 8),
                      ("line", 9, 11, 12, 8, 15, 11)],
    "PES Plot": [("line", 3, 16, 7, 16, 10, 6, 13, 6, 16, 19, 21, 19)],
    "Publication Studio": [("line", 4, 5, 20, 5, 20, 19, 4, 19, 4, 5), ("line", 4, 16, 9, 11, 13, 15, 16, 12, 20, 16),
                           ("dot", 15.5, 9, 1.5)],
    "DIA": [("line", 9, 5, 4, 12, 9, 19), ("line", 15, 5, 20, 12, 15, 19), ("line", 11, 12, 13, 12)],
    "Orbital Creator": [("oval", 5, 5, 19, 19), ("line", 12, 9, 12, 15), ("line", 9, 12, 15, 12)],
    "ML": [("oval", 3, 4, 7, 8), ("oval", 3, 16, 7, 20), ("oval", 17, 10, 21, 14), ("line", 7, 7, 17, 11),
           ("line", 7, 17, 17, 13)],
    "xtb & Conformational Analysis": [("line", 13, 3, 6, 13, 11, 13, 10, 21, 18, 10, 13, 10, 13, 3)],
    "Periodic": [("line", 4, 8, 12, 4, 20, 8, 20, 16, 12, 20, 4, 16, 4, 8, 12, 12, 20, 8), ("line", 12, 12, 12, 20)],
    "Job Manager": [("line", 4, 5, 20, 5, 20, 10, 4, 10, 4, 5), ("line", 4, 14, 20, 14, 20, 19, 4, 19, 4, 14),
                    ("dot", 7.5, 7.5, 1.1), ("dot", 7.5, 16.5, 1.1)],
    "About us": [("oval", 4, 4, 20, 20), ("line", 12, 11, 12, 16), ("dot", 12, 8, 1.2)],
    "menu": [("line", 4, 7, 20, 7), ("line", 4, 12, 20, 12), ("line", 4, 17, 20, 17)],
    "moon": [("line", 19, 14, 16, 15, 12, 14, 9.5, 11, 9, 7.5, 10, 4, 6.5, 6, 4.5, 9.5, 4.5, 13.5, 6.5, 17.5, 10, 19.5,
              14, 19.5, 17, 17.8, 19, 14)],
    "sun": [("oval", 8, 8, 16, 16), ("line", 12, 3, 12, 5), ("line", 12, 19, 12, 21), ("line", 3, 12, 5, 12),
            ("line", 19, 12, 21, 12), ("line", 5.6, 5.6, 7, 7), ("line", 17, 17, 18.4, 18.4),
            ("line", 5.6, 18.4, 7, 17), ("line", 17, 7, 18.4, 5.6)],
}

DISPLAY_NAMES = {"Periodic": "Structure Generator", "xtb & Conformational Analysis": "xTB & Conformers",
                 "ML": "Machine Learning", "DIA": "Distortion (DIA)"}

GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("MOLECULAR", ("Input Creator", "Molecule Editor", "Output Viewer", "Orbitals", "Excited State", "PES Plot",
                   "Publication Studio", "DIA", "Orbital Creator", "ML", "xtb & Conformational Analysis")),
    ("PERIODIC", ("Periodic",)),
    ("CLUSTER", ("Job Manager",)),
    ("", ("About us",)),
)

WIDE, RAIL = 214, 60  # at 96 DPI; WIDE grows when a section name needs more


def _points(canvas_scale: float, values, dx=0.0, dy=0.0):
    return [v * canvas_scale + (dx if i % 2 == 0 else dy) for i, v in enumerate(values)]


def draw_icon(canvas: tk.Canvas, name: str, x: float, y: float, size: int, color: str, tag: str) -> None:
    """Draw an icon with its top-left corner at x, y."""
    shapes = ICONS.get(name, ())
    if sys.platform == "darwin" or not _HAS_PIL:
        # macOS smooths canvas lines and draws them at full Retina resolution.
        k = size / 24
        for shape in shapes:
            kind, values = shape[0], shape[1:]
            if kind == "line":
                canvas.create_line(*_points(k, values, x, y), fill=color, width=1.6 * size / 20, capstyle="round",
                                   joinstyle="round", tags=tag)
            elif kind == "oval":
                canvas.create_oval(*_points(k, values, x, y), outline=color, width=1.6 * size / 20, tags=tag)
            else:
                cx, cy, r = values
                canvas.create_oval(*_points(k, (cx - r, cy - r, cx + r, cy + r), x, y), fill=color, outline=color,
                                   tags=tag)
        return
    cache = canvas.winfo_toplevel().__dict__.setdefault("_ac_icon_cache", {})
    photo = cache.get((name, size, color))
    if photo is None:
        s = 4
        k = size * s / 24
        rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        im = Image.new("RGBA", (size * s, size * s), rgb + (0,))
        d = ImageDraw.Draw(im)
        w = round(1.6 * s)
        for shape in shapes:
            kind, values = shape[0], shape[1:]
            if kind == "line":
                pts = _points(k, values)
                d.line(pts, fill=color, width=w, joint="curve")
                for px, py in (pts[:2], pts[-2:]):
                    d.ellipse([px - w / 2, py - w / 2, px + w / 2, py + w / 2], fill=color)
            elif kind == "oval":
                d.ellipse(_points(k, values), outline=color, width=w)
            else:
                cx, cy, r = values
                d.ellipse(_points(k, (cx - r, cy - r, cx + r, cy + r)), fill=color)
        photo = cache[(name, size, color)] = ImageTk.PhotoImage(im.resize((size, size), Image.Resampling.LANCZOS),
                                                                master=canvas)
    canvas.create_image(x, y, image=photo, anchor="nw", tags=tag)


def draw_rounded(canvas: tk.Canvas, x0, y0, x1, y1, r, fill, tag="") -> None:
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
           x0, y1 - r, x0, y0 + r, x0, y0]
    canvas.create_polygon(pts, smooth=True, fill=fill, outline="", tags=tag)


class Tooltip:
    """Small delayed hint next to a widget. ``text`` may be a function that returns ''."""

    def __init__(self, widget: tk.Misc, text):
        self.widget, self.text = widget, text
        self.window: Optional[tk.Toplevel] = None
        self.job = None
        widget.bind("<Enter>", self._enter, add="+")
        for sequence in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            widget.bind(sequence, self.hide, add="+")

    def _enter(self, _event=None):
        self.hide()
        self.job = self.widget.after(350, self._show)

    def _show(self):
        self.job = None
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        w = self.window = tk.Toplevel(self.widget)
        w.overrideredirect(True)
        try:
            w.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(w, text=text, bg="#0f172a", fg="#f8fafc", padx=9, pady=5,
                 font=(app_theme.DEFAULT_FONT_FAMILY, 10)).pack()
        w.update_idletasks()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() + 6
        y = self.widget.winfo_rooty() + (self.widget.winfo_height() - w.winfo_reqheight()) // 2
        if x + w.winfo_reqwidth() > w.winfo_screenwidth():
            x = w.winfo_screenwidth() - w.winfo_reqwidth() - 4
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        w.geometry(f"+{x}+{y}")

    def hide(self, _event=None):
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class IconButton(tk.Canvas):
    """Borderless square icon button."""

    def __init__(self, parent, icon: str, command: Callable[[], None], tooltip, size: int = 32):
        size = px(size)
        super().__init__(parent, width=size, height=size, highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self.icon, self.command, self.size = icon, command, size
        self.palette = app_theme.PALETTES["light"]
        self.hover = False
        Tooltip(self, tooltip)
        self.bind("<Enter>", lambda e: self._hover(True), add="+")
        self.bind("<Leave>", lambda e: self._hover(False), add="+")
        self.bind("<FocusIn>", lambda e: self._hover(True))
        self.bind("<FocusOut>", lambda e: self._hover(False))
        self.bind("<ButtonRelease-1>", lambda e: self.command())
        self.bind("<Return>", lambda e: self.command())
        self.bind("<space>", lambda e: self.command())

    def _hover(self, on):
        self.hover = on
        self.draw()

    def set(self, icon: Optional[str] = None, palette: Optional[dict] = None):
        self.icon = icon or self.icon
        self.palette = palette or self.palette
        self.draw()

    def draw(self):
        p = self.palette
        self.configure(bg=p["bg_root"])
        self.delete("all")
        if self.hover:
            draw_rounded(self, 0, 0, self.size, self.size, px(8), mix(p["bg_root"], p["fg"], 0.08))
        icon = px(20)
        pad = (self.size - icon) // 2
        draw_icon(self, self.icon, pad, pad, icon, p["fg"], "icon")


class NavItem(tk.Canvas):
    def __init__(self, parent, name: str, command: Callable[[str], None]):
        size = 13 if sys.platform == "darwin" else 10
        self.fonts = {bold: tkfont.Font(root=parent, family=app_theme.DEFAULT_FONT_FAMILY, size=size,
                                        weight="bold" if bold else "normal") for bold in (False, True)}
        height = max(px(34), self.fonts[True].metrics("linespace") + px(12))
        super().__init__(parent, height=height, highlightthickness=0, bd=0, takefocus=1, cursor="hand2")
        self.name, self.command = name, command
        self.label = DISPLAY_NAMES.get(name, name)
        self.selected = self.hover = self.compact = False
        self.palette = app_theme.PALETTES["light"]
        Tooltip(self, lambda: self.label if self.compact else "")
        self.bind("<Enter>", lambda e: self._set(hover=True), add="+")
        self.bind("<Leave>", lambda e: self._set(hover=False), add="+")
        self.bind("<FocusIn>", lambda e: self._set(hover=True))
        self.bind("<FocusOut>", lambda e: self._set(hover=False))
        self.bind("<ButtonRelease-1>", lambda e: self.command(self.name))
        self.bind("<Return>", lambda e: self.command(self.name))
        self.bind("<space>", lambda e: self.command(self.name))
        self.bind("<Configure>", lambda e: self.draw())

    def wanted_width(self) -> int:
        """Width that shows the whole name, also in bold."""
        return px(40) + self.fonts[True].measure(self.label) + px(10)

    def _set(self, **kw):
        self.__dict__.update(kw)
        self.draw()

    def draw(self):
        p = self.palette
        base = p["bg_sidebar"]
        self.configure(bg=base)
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1:
            return
        color = p["fg"]
        if self.selected:
            draw_rounded(self, 0, 1, w, h - 1, px(8), mix(base, p["accent"], 0.15))
            color = p["accent"]
        elif self.hover:
            draw_rounded(self, 0, 1, w, h - 1, px(8), mix(base, p["fg"], 0.06))
        icon_color = color if self.selected else mix(base, p["fg"], 0.66)
        size = px(20)
        x = (w - size) // 2 if self.compact else px(10)
        draw_icon(self, self.name, x, (h - size) // 2, size, icon_color, "icon")
        if not self.compact:
            self.create_text(px(40), h // 2, text=self.label, anchor="w", fill=color,
                             font=self.fonts[bool(self.selected)])


class Sidebar(tk.Frame):
    """Grouped navigation: full width with names, or a narrow icon rail."""

    def __init__(self, parent, logo_path: str, on_select: Callable[[str], None]):
        super().__init__(parent, width=px(WIDE), bd=0, highlightthickness=0)
        self.pack_propagate(False)
        self.on_select = on_select
        self.logo_path = logo_path
        self.palette = app_theme.PALETTES["light"]
        self.compact = False
        self.items: Dict[str, NavItem] = {}
        self.headings: List[tk.Label] = []
        self.rules: List[tk.Frame] = []
        self._logos: Dict[bool, "ImageTk.PhotoImage"] = {}

        self.edge = tk.Frame(self, width=1)
        self.edge.pack(side="right", fill="y")
        self.logo = tk.Label(self, bd=0)
        self.logo.pack(side="top", fill="x", pady=(12, 8))
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, yscrollincrement=12)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bd=0)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.bind("<Configure>", self._sync)
        self.body.bind("<Configure>", self._sync)
        top = self.winfo_toplevel()
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            top.bind(sequence, self._on_wheel, add="+")

    def build(self, available) -> None:
        for child in self.body.winfo_children():
            child.destroy()
        self.items, self.headings, self.rules = {}, [], []
        for title, names in GROUPS:
            names = [n for n in names if n in available]
            if not names:
                continue
            rule = tk.Frame(self.body, height=1)
            self.rules.append(rule)
            heading = tk.Label(self.body, text=title, anchor="w", bd=0,
                               font=(app_theme.DEFAULT_FONT_FAMILY, 8 if sys.platform != "darwin" else 10, "bold"))
            self.headings.append(heading)
            for name in names:
                item = self.items[name] = NavItem(self.body, name, self.on_select)
                item.bind("<FocusIn>", lambda e, i=item: self.reveal(i), add="+")
        self._arrange()
        self.configure(width=self.wanted_width())
        self.recolor(self.palette)

    def wanted_width(self) -> int:
        if self.compact:
            return px(RAIL)
        # 2 x 8 around the entries, 9 for the scrollbar and 1 for the edge
        return max([px(WIDE)] + [item.wanted_width() + px(26) for item in self.items.values()])

    def _arrange(self) -> None:
        for child in self.body.pack_slaves():
            child.pack_forget()
        headings, rules = iter(self.headings), iter(self.rules)
        first = True
        for title, names in GROUPS:
            names = [n for n in names if n in self.items]
            if not names:
                continue
            heading, rule = next(headings), next(rules)
            if self.compact or not title:
                if not first:
                    rule.pack(fill="x", padx=px(12), pady=px(6))
            else:
                heading.pack(fill="x", padx=px(18), pady=px(0 if first else 10, 3))
            for name in names:
                item = self.items[name]
                item.compact = self.compact
                item.pack(fill="x", padx=px(8), pady=1)
                item.draw()
            first = False

    def set_compact(self, compact: bool) -> None:
        if compact == self.compact:
            return
        self.compact = compact
        self.configure(width=self.wanted_width())
        self._arrange()
        self._draw_logo()

    def select(self, name: str) -> None:
        for key, item in self.items.items():
            if item.selected != (key == name):
                item.selected = key == name
                item.draw()
        if name in self.items:
            self.after_idle(self.reveal, self.items[name])

    def reveal(self, item: NavItem) -> None:
        """Scroll so that the entry is visible."""
        if not item.winfo_exists():
            return
        total, view = self.body.winfo_reqheight(), self.canvas.winfo_height()
        if total <= view or view <= 1:
            return
        top, bottom = item.winfo_y() - 6, item.winfo_y() + item.winfo_height() + 6
        offset = self.canvas.canvasy(0)
        if top < offset:
            self.canvas.yview_moveto(max(0, top) / total)
        elif bottom > offset + view:
            self.canvas.yview_moveto((bottom - view) / total)

    def recolor(self, palette: Dict[str, str]) -> None:
        self.palette = p = palette
        base = p["bg_sidebar"]
        for widget in (self, self.canvas, self.body, self.logo):
            widget.configure(bg=base)
        for widget in [self.edge] + self.rules:
            widget.configure(bg=p["border"])
        for heading in self.headings:
            heading.configure(bg=base, fg=p["fg_muted"])
        for item in self.items.values():
            item.palette = p
            item.draw()
        self._draw_logo()

    def _draw_logo(self) -> None:
        if not (_HAS_PIL and os.path.isfile(self.logo_path)):
            self.logo.configure(text="AC" if self.compact else "AutoChemy", fg=self.palette["fg"],
                                font=(app_theme.DEFAULT_FONT_FAMILY, 14, "bold"))
            return
        photo = self._logos.get(self.compact)
        if photo is None:
            im = Image.open(self.logo_path).convert("RGBA")
            if self.compact:
                # Only the "AC" mark; the lettering is unreadable at rail width.
                w, h = im.size
                mark = im.crop((int(w * .232), int(h * .06), int(w * .732), int(h * .61)))
                tile = Image.new("RGBA", (176, 144), (255, 255, 255, 0))
                ImageDraw.Draw(tile).rounded_rectangle([0, 0, 175, 143], radius=30, fill="#ffffff")
                mark.thumbnail((152, 120), Image.Resampling.LANCZOS)
                tile.alpha_composite(mark, ((176 - mark.width) // 2, (144 - mark.height) // 2))
                im = tile.resize(px(44, 36), Image.Resampling.LANCZOS)
            else:
                im.thumbnail(px(144, 90), Image.Resampling.LANCZOS)
            photo = self._logos[self.compact] = ImageTk.PhotoImage(im, master=self)
        self.logo.configure(image=photo)

    def _sync(self, _event=None) -> None:
        view = self.canvas.winfo_height()
        total = self.body.winfo_reqheight()
        self.canvas.itemconfigure(self._window, width=self.canvas.winfo_width())
        self.canvas.configure(scrollregion=(0, 0, 1, max(total, view)))
        overflow = total > view > 1
        if overflow and not self.bar.winfo_ismapped():
            self.bar.place(relx=1.0, x=-1, y=self.canvas.winfo_y(), height=view, anchor="ne", width=px(9))
        elif overflow:
            self.bar.place_configure(y=self.canvas.winfo_y(), height=view)
        else:
            self.bar.place_forget()

    def _on_wheel(self, event) -> None:
        if isinstance(event.widget, str) or not str(event.widget).startswith(str(self) + "."):
            return
        if self.body.winfo_reqheight() > self.canvas.winfo_height():
            steps = wheel_steps(event)
            if steps:
                self.canvas.yview_scroll(steps * 2, "units")
