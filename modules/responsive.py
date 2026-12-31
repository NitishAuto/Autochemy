"""
Adaptive layout for every AutoChemy window.

``install(root)`` watches the whole application, so sections and dialogs do not need
their own small-screen code:

* Toolbars (children packed side by side) wrap onto more lines when they do not fit.
* Notebook tabs wrap onto more lines instead of shrinking until they are unreadable.
* Long labels wrap to the width they are given.
* Split panes stay usable when the window gets narrower.
* Dialogs never open larger than the screen.

``PageViewport`` gives a section a minimum height and scrolls when the window is shorter.
"""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Dict, List, Optional, Tuple

from modules.modern_style import px
from modules.ui_kit import wheel_steps

_FRAMES = {"Frame", "TFrame", "Labelframe", "TLabelframe"}
_LABELS = {"Label", "TLabel"}
_FIELDS = {"TEntry", "Entry", "TCombobox", "TSpinbox", "Spinbox", "TScale", "Scale", "Menubutton",
           "TMenubutton"}
# A row that holds one of these is a content area with columns, not a toolbar.
_CONTENT = {"Text", "Canvas", "Treeview", "Listbox", "TNotebook", "TPanedwindow", "Panedwindow",
            "TScrollbar", "Scrollbar"}
_MAX_TOOL_HEIGHT = 90
_SCREEN_MARGIN = 80
# A timer, not after_idle: update_idletasks() would otherwise wait for layout to settle.
_DELAY_MS = 12


def _pixels(widget: tk.Misc, value) -> Tuple[int, int]:
    """Tk padding ('4', 4, (4, 8), '4 8') as (before, after) pixels."""
    if isinstance(value, str):
        value = value.split()
    if not isinstance(value, (tuple, list)):
        value = (value,)
    parts = [int(widget.winfo_fpixels(str(v))) for v in value] or [0]
    return parts[0], parts[-1]


def _outer_width(child: tk.Misc, info: dict) -> int:
    left, right = _pixels(child, info.get("padx", 0))
    return child.winfo_reqwidth() + left + right + 2 * _pixels(child, info.get("ipadx", 0))[0]


def _hide_from_children(owner: tk.Misc, helper: tk.Misc) -> None:
    """Keep layout helpers out of owner.winfo_children(), which modules loop over."""
    helpers = getattr(owner, "_ac_helpers", None)
    if helpers is None:
        helpers = owner._ac_helpers = set()
        original = owner.winfo_children
        owner.winfo_children = lambda: [w for w in original() if str(w) not in helpers]
    helpers.add(str(helper))


class _Flow:
    """Wrap one frame's side-by-side children onto as many rows as its width needs.

    The children stay under ``pack``: only the frame they are packed in changes. Code that
    hides, shows or re-packs a child later keeps working.
    """

    def __init__(self, frame: tk.Misc):
        self.frame = frame
        self.rows: List[ttk.Frame] = []
        self.spacer: Optional[ttk.Frame] = None
        self.sides: Dict[str, str] = {}
        self.signature = None
        self.inset = 0
        if frame.winfo_class() == "Frame":
            self._follow_colour()

    def _follow_colour(self) -> None:
        """Classic frames are coloured one by one, so pass each new colour on to the rows."""
        original = self.frame.configure

        def configure(*args, **options):
            result = original(*args, **options)
            for row in self.rows:
                if row.winfo_exists():
                    row.configure(bg=self.frame.cget("bg"))
            return result
        self.frame.configure = self.frame.config = configure

    @staticmethod
    def suits(frame: tk.Misc) -> bool:
        children = frame.pack_slaves()
        if len(children) < 2 or frame.grid_slaves():
            return False
        for child in children:
            if child.winfo_class() in _CONTENT:
                return False
            info = child.pack_info()
            if info["side"] not in ("left", "right"):
                return False
            if child.winfo_class() in _FRAMES and child.winfo_reqheight() > px(_MAX_TOOL_HEIGHT):
                return False
        return True

    def _children(self) -> List[tk.Misc]:
        own = {str(w) for w in self.rows}
        own.add(str(self.spacer))
        found = []
        for row in self.rows:
            slaves = row.pack_slaves()
            found += reversed(slaves) if getattr(row, "_ac_reversed", False) else slaves
        return found + [c for c in self.frame.pack_slaves() if str(c) not in own]

    def update(self) -> None:
        if any(not row.winfo_exists() for row in self.rows):
            self.rows = [row for row in self.rows if row.winfo_exists()]
            self.signature = None
        children = self._children()
        infos = {str(c): c.pack_info() for c in children}
        for child in children:
            if str(infos[str(child)]["in"]) == str(self.frame) or str(child) not in self.sides:
                self.sides[str(child)] = infos[str(child)]["side"]
        natural = sum(_outer_width(c, infos[str(c)]) for c in children)
        if not self.rows:
            self.inset = max(0, min(80, self.frame.winfo_reqwidth() - natural))
        available = self.frame.winfo_width() - self.inset
        if available <= 1:
            return
        if natural <= available or not children:
            self._unwrap(children, infos)
        else:
            self._wrap(children, infos, natural, available)

    def _groups(self, children, infos) -> List[List[tk.Misc]]:
        """Keep a caption on the same line as the field it names."""
        groups: List[List[tk.Misc]] = []
        for child in children:
            previous = groups[-1][-1] if groups else None
            if (previous is not None and len(groups[-1]) == 1
                    and previous.winfo_class() in _LABELS and child.winfo_class() in _FIELDS
                    and self.sides.get(str(previous)) == self.sides.get(str(child)) == "left"):
                groups[-1].append(child)
            else:
                groups.append([child])
        return groups

    def _wrap(self, children, infos, natural, available) -> None:
        lines: List[List[tk.Misc]] = [[]]
        used = 0
        for group in self._groups(children, infos):
            width = sum(_outer_width(c, infos[str(c)]) for c in group)
            if lines[-1] and used + width > available:
                lines.append([])
                used = 0
            lines[-1].extend(group)
            used += width
        lines = [line for line in lines
                 if any(c.winfo_class() not in ("TSeparator",) for c in line)] or lines
        shown = {str(c) for line in lines for c in line}
        lines[-1].extend(c for c in children if str(c) not in shown)
        signature = tuple(tuple(str(c) for c in line) for line in lines)
        stray = any(str(infos[str(c)]["in"]) == str(self.frame) for c in children)
        if self.spacer is None or not self.spacer.winfo_exists():
            self.spacer = ttk.Frame(self.frame, height=1)
            _hide_from_children(self.frame, self.spacer)
        # Keep asking the parent for the one-line width, so the row can unwrap again.
        self.spacer.configure(width=natural)
        if signature != self.signature or stray:
            self.signature = signature
            while len(self.rows) < len(lines):
                if self.frame.winfo_class() == "Frame":
                    row = tk.Frame(self.frame, bg=self.frame.cget("bg"))
                else:
                    row = ttk.Frame(self.frame, style=self._style())
                row._ac_fixed_layout = True
                _hide_from_children(self.frame, row)
                row.lower()
                self.rows.append(row)
            self.spacer.pack_forget()
            self.spacer.pack(side="top", anchor="w")
            for index, row in enumerate(self.rows):
                row.pack_forget()
                if index >= len(lines):
                    continue
                row.pack(side="top", fill="x", pady=(0 if index == 0 else 3, 0))
                line = lines[index]
                # Right-hand children are packed from the edge inwards, so on a line of their own they
                # go in back to front. _children() has to know, or it would see a new order each time.
                only_right = row._ac_reversed = all(self.sides.get(str(c)) == "right" for c in line)
                for child in (reversed(line) if only_right else line):
                    options = dict(infos[str(child)])
                    options.pop("in", None)
                    options["side"] = "left" if only_right else self.sides.get(str(child), "left")
                    child.pack(in_=row, **options)
        for line in lines:
            if len(line) == 1 and line[0].winfo_class() in _LABELS:
                left, right = _pixels(line[0], infos[str(line[0])].get("padx", 0))
                _fit_label(line[0], available - left - right)

    def _style(self) -> str:
        try:
            return str(self.frame.cget("style")).replace("TLabelframe", "TFrame") or "TFrame"
        except tk.TclError:
            return "TFrame"

    def _unwrap(self, children, infos) -> None:
        if not self.rows and self.spacer is None:
            return
        for child in children:
            options = dict(infos[str(child)])
            options.pop("in", None)
            options["side"] = self.sides.get(str(child), options["side"])
            child.pack(in_=self.frame, **options)
        for helper in self.rows + [self.spacer]:
            if helper is not None and helper.winfo_exists():
                helper.destroy()
        self.rows, self.spacer, self.signature = [], None, None


def _fit_label(label: tk.Misc, available: int) -> None:
    """Wrap a text label at the available width, but never wider than its author asked."""
    text = str(label.cget("text"))
    if hasattr(label, "invoke"):
        return
    if not text or available < 60 or str(label.cget("image")):
        return
    if str(label.cget("width")) not in ("", "0"):
        return
    current = int(float(str(label.cget("wraplength")) or 0))
    if getattr(label, "_ac_wrap", None) != current:
        label._ac_author_wrap = current
    author = getattr(label, "_ac_author_wrap", 0)
    font_name = str(label.cget("font")) or "TkDefaultFont"
    cache = label.winfo_toplevel().__dict__.setdefault("_ac_fonts", {})
    font = cache.get(font_name)
    if font is None:
        try:
            font = cache[font_name] = tkfont.Font(root=label, font=font_name)
        except tk.TclError:
            return
    natural = max(font.measure(line) for line in text.split("\n")) + 8
    wanted = author
    if natural > available and (author == 0 or author > available):
        # A column sized by its own content would otherwise shrink to one word per line.
        wanted = max(available - 6, 110)
    if wanted != current:
        label.configure(wraplength=wanted)
    label._ac_wrap = wanted


def _protect_footers(frame: tk.Misc) -> None:
    """Give rows below a stretching area their space first, so that the area shrinks and not they.

    ``pack`` hands out space in order. A status line packed after a large table is therefore the
    first thing to vanish in a short window, although it is the table that could give way.
    """
    children = frame.pack_slaves()
    infos = [c.pack_info() for c in children]
    for index, (child, info) in enumerate(zip(children, infos)):
        if "Scrollbar" in child.winfo_class() and info["side"] in ("left", "right"):
            area = next((c for c, i in zip(children[:index], infos) if i["side"] == "left" and i["expand"]), None)
            if area is not None:  # same idea sideways: a scrollbar packed after its table
                info.pop("in", None)
                child.pack(before=area, **dict(info, side="right"))
                return
    stretch = [i for i, info in enumerate(infos)
               if info["side"] == "top" and info["expand"] and info["fill"] in ("y", "both")]
    if not stretch or stretch[-1] == len(children) - 1:
        return
    main = children[stretch[-1]]
    below = list(zip(children, infos))[stretch[-1] + 1:]
    if any(info["side"] not in ("top", "bottom") or (info["expand"] and info["fill"] in ("y", "both"))
           or child.winfo_reqheight() > 160 for child, info in below):
        return
    bottom = [(c, i) for c, i in below if i["side"] == "bottom"]
    top = [(c, i) for c, i in below if i["side"] == "top"]
    for child, info in bottom + top[::-1]:
        info = dict(info, side="bottom")
        info.pop("in", None)
        child.pack(before=main, **info)


def _fit_placed(frame: tk.Misc) -> None:
    """Wrap the text of a centred notice that is wider than the area it sits in."""
    width = frame.master.winfo_width()
    if width > 1 and frame.winfo_reqwidth() > width - 24:
        for child in frame.pack_slaves():
            if child.winfo_class() in _LABELS:
                _fit_label(child, width - 72)


def _fit_stacked_labels(frame: tk.Misc) -> None:
    children = [c for c in frame.pack_slaves() if c.winfo_class() in _LABELS]
    if not children:
        return
    try:
        padding = frame.cget("padding")
    except tk.TclError:
        padding = 0
    if isinstance(padding, (tuple, list)) and len(padding) >= 3:
        inset = _pixels(frame, str(padding[0]))[0] + _pixels(frame, str(padding[2]))[0]
    else:
        inset = 2 * _pixels(frame, str(padding[0]) if isinstance(padding, (tuple, list)) and padding
                            else padding or 0)[0]
    for label in children:
        info = label.pack_info()
        if info["side"] in ("top", "bottom"):
            _fit_label(label, frame.winfo_width() - inset - sum(_pixels(label, info.get("padx", 0))))


class TabStrip:
    """A notebook tab row that wraps. It fills the notebook's own top padding."""

    def __init__(self, notebook: ttk.Notebook):
        self.notebook = notebook
        self.buttons: Dict[str, ttk.Radiobutton] = {}
        self.current = tk.StringVar(master=notebook)
        self.height = 0
        self.trailing: Optional[tk.Misc] = None
        self._job = None
        self._wrap_methods()
        notebook.configure(style="Strip.TNotebook")
        self.bar = ttk.Frame(notebook)
        _hide_from_children(notebook, self.bar)
        self.bar.place(x=0, y=0, relwidth=1.0)
        self.bar.bind("<Configure>", self.schedule)
        notebook.bind("<<NotebookTabChanged>>", self.schedule, add="+")
        self.refresh()

    def _wrap_methods(self) -> None:
        # Tabs are added and renamed at any time, and ttk has no event for that.
        for name in ("add", "insert", "forget", "hide", "tab"):
            original = getattr(self.notebook, name)

            def call(*args, _original=original, **kw):
                result = _original(*args, **kw)
                self.schedule()
                return result
            setattr(self.notebook, name, call)
        self._tab = type(self.notebook).tab

    def schedule(self, _event=None) -> None:
        if self._job is None:
            self._job = self.notebook.after(_DELAY_MS, self.refresh)

    def refresh(self) -> None:
        self._job = None
        if not self.bar.winfo_exists():
            return
        tabs = [str(t) for t in self.notebook.tabs()]
        for gone in set(self.buttons) - set(tabs):
            self.buttons.pop(gone).destroy()
        shown = []
        for tab in tabs:
            options = self._tab(self.notebook, tab)
            button = self.buttons.get(tab)
            if button is None:
                button = self.buttons[tab] = ttk.Radiobutton(
                    self.bar, style="Tab.Toolbutton", variable=self.current, value=tab,
                    command=lambda t=tab: self.notebook.select(t))
            state = str(options.get("state", "normal"))
            if state == "hidden":
                button.place_forget()
                continue
            label = str(options.get("text", "")).strip()
            if str(button.cget("text")) != label:
                button.configure(text=label)
            image = options.get("image") or ""
            if image:
                button.configure(image=image, compound=options.get("compound") or "left")
            button.state(["disabled" if state == "disabled" else "!disabled"])
            shown.append(button)
        self.current.set(self.notebook.select())
        width = self.bar.winfo_width()
        if width <= 1:
            width = 10 ** 6
        elif self.trailing is not None and self.trailing.winfo_exists():
            width -= self.trailing.winfo_reqwidth() + 8
        x = y = 0
        line = 0
        for button in shown:
            w, h = button.winfo_reqwidth(), button.winfo_reqheight()
            if x and x + w > width:
                x, y = 0, y + line + 2
                line = 0
            button.place(x=x, y=y)
            x += w + 2
            line = max(line, h)
        height = y + line + 6 if shown else 0
        if self.trailing is not None and self.trailing.winfo_exists():
            height = max(height, self.trailing.winfo_reqheight() + 4)
        if height != self.height:
            self.height = height
            self.bar.place_configure(height=height)
            self.notebook.configure(padding=(0, height, 0, 0))


def tab_strip(notebook: ttk.Notebook) -> TabStrip:
    strip = getattr(notebook, "_ac_strip", None)
    if strip is None:
        strip = notebook._ac_strip = TabStrip(notebook)
    return strip


def set_tab_trailing(notebook: ttk.Notebook, widget: tk.Misc) -> None:
    """Reserve room at the right end of the tab row for a widget placed there."""
    strip = tab_strip(notebook)
    strip.trailing = widget
    widget.bind("<Configure>", strip.schedule, add="+")
    strip.schedule()


def balance_panes(pane: ttk.PanedWindow) -> None:
    """Give a pane that was squeezed by a smaller window a usable share again."""
    children = pane.panes()
    if len(children) != 2:
        return
    horizontal = str(pane.cget("orient")) == "horizontal"
    total = pane.winfo_width() if horizontal else pane.winfo_height()
    if total < 120:
        return
    limits = []
    for child in children:
        if horizontal:
            limits.append(min(280, int(total * 0.33)))
        else:
            wanted = pane.nametowidget(child).winfo_reqheight()
            limits.append(min(130, int(total * 0.28), wanted))
    position = pane.sashpos(0)
    fixed = max(limits[0], min(position, total - limits[1] - 8))
    if fixed != position:
        pane.sashpos(0, fixed)


def fit_dialog(window: tk.Toplevel) -> None:
    """Open a dialog large enough for its contents, and keep it inside the screen."""
    if window.overrideredirect():
        return
    max_w = window.winfo_screenwidth() - 20
    max_h = window.winfo_screenheight() - _SCREEN_MARGIN
    min_w, min_h = window.minsize()
    if min_w > max_w or min_h > max_h:
        window.minsize(min(min_w, max_w), min(min_h, max_h))
    current = width, height = window.winfo_width(), window.winfo_height()
    if not getattr(window, "_ac_fitted", False):
        # Only on opening, so that a size the user drags later stays. Text boxes and tables ask for
        # far more than they need, hence the limit.
        window._ac_fitted = True
        # Their sizes are written for a 96 DPI screen; px() follows larger ones.
        width = max(width, min(window.winfo_reqwidth(), px(width * 1.3)))
        height = max(height, min(window.winfo_reqheight(), px(height * 1.3)))
    if (width, height) == current and width <= max_w and height <= max_h:
        return
    width, height = min(width, max_w), min(height, max_h)
    x = max(0, min(window.winfo_rootx(), window.winfo_screenwidth() - width - 10))
    y = max(10, min(window.winfo_rooty(), window.winfo_screenheight() - _SCREEN_MARGIN - height))
    window.geometry(f"{width}x{height}+{x}+{y}")


class _Watcher:
    def __init__(self, root: tk.Misc):
        self.root = root
        self.pending: Dict[str, tk.Misc] = {}
        self.job = None
        root.bind_all("<Map>", self.on_map, add="+")
        root.bind_all("<Configure>", self.on_configure, add="+")

    def queue(self, widget) -> None:
        self.pending[str(widget)] = widget
        if self.job is None:
            self.job = self.root.after(_DELAY_MS, self.flush)

    def on_map(self, event) -> None:
        widget = event.widget
        if isinstance(widget, str):
            return
        if isinstance(widget, tk.Toplevel):
            self.root.after_idle(self._fit, widget)
        self.on_configure(event)

    def _fit(self, window) -> None:
        try:
            if window.winfo_exists():
                fit_dialog(window)
        except tk.TclError:
            pass

    def on_configure(self, event) -> None:
        widget = event.widget
        if isinstance(widget, str):  # e.g. a combobox drop-down, unknown to tkinter
            return
        if widget.winfo_class() in _FRAMES or isinstance(widget, (ttk.Notebook, ttk.PanedWindow)):
            self.queue(widget)
        master = widget.master
        if master is not None and master.winfo_class() in _FRAMES:
            self.queue(master)

    def flush(self) -> None:
        self.job = None
        batch, self.pending = self.pending, {}
        for widget in batch.values():
            try:
                if widget.winfo_exists():
                    self.update(widget)
            except tk.TclError:
                continue  # destroyed or re-managed while we were looking at it

    @staticmethod
    def update(widget) -> None:
        if isinstance(widget, ttk.Notebook):
            tab_strip(widget)
            return
        if isinstance(widget, ttk.PanedWindow):
            size = (widget.winfo_width(), widget.winfo_height())
            if getattr(widget, "_ac_size", None) != size:
                widget._ac_size = size
                balance_panes(widget)
            return
        if getattr(widget, "_ac_fixed_layout", False) or type(widget).__name__.startswith("NavigationToolbar"):
            return
        flow = getattr(widget, "_ac_flow", None)
        if flow is None and _Flow.suits(widget):
            flow = widget._ac_flow = _Flow(widget)
        if flow is not None:
            flow.update()
        elif widget.winfo_manager() == "place":
            _fit_placed(widget)
        else:
            _protect_footers(widget)
            _fit_stacked_labels(widget)


def install(root: tk.Misc) -> None:
    if getattr(root, "_ac_responsive", None) is None:
        root._ac_responsive = _Watcher(root)


class ScrollPage(ttk.Frame):
    """A notebook page that scrolls vertically. Put content in ``body``."""

    def __init__(self, parent, padding=8):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=ttk.Style().lookup("TFrame", "background"))
        self.vbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.body = ttk.Frame(self.canvas, padding=padding)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._sync)
        self.bind("<Configure>", self._sync)
        top = self.winfo_toplevel()
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            top.bind(sequence, self._on_wheel, add="+")

    def _sync(self, _event=None) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        wanted = self.body.winfo_reqheight()
        bar = self.vbar.winfo_reqwidth()
        self.canvas.configure(bg=ttk.Style().lookup("TFrame", "background"))
        if wanted > height:
            self.vbar.place(relx=1.0, y=0, relheight=1.0, anchor="ne")
        else:
            self.vbar.place_forget()
        # The bar's strip is always reserved: text that re-wraps must not toggle it forever.
        self.canvas.itemconfigure(self._window, width=max(1, width - bar))
        self.canvas.configure(scrollregion=(0, 0, width, max(wanted, height)))

    def _on_wheel(self, event) -> None:
        widget = event.widget
        if isinstance(widget, str) or not str(widget).startswith(str(self.canvas)):
            return
        if widget.winfo_class() in ("Text", "Treeview", "Listbox", "TCombobox"):
            return
        steps = wheel_steps(event)
        if steps and self.vbar.winfo_ismapped():
            self.canvas.yview_scroll(steps * 2, "units")


class PageViewport(ttk.Frame):
    """Holds the sections. ``body`` fills the window, and scrolls once it would get too small."""

    def __init__(self, parent, min_width: int = 560, min_height: int = 560):
        super().__init__(parent)
        self.min_width, self.min_height = min_width, min_height
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.hbar = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.bind("<Configure>", self._sync)
        top = self.winfo_toplevel()
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            top.bind(sequence, self._on_wheel, add="+")

    def set_minimum(self, width: int, height: int) -> None:
        self.min_width, self.min_height = width, height
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self._sync()

    def set_bg(self, color: str) -> None:
        self.canvas.configure(bg=color)

    def _sync(self, _event=None) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        if width <= 1 or height <= 1:
            return
        bar = self.vbar.winfo_reqwidth()
        tall = self.min_height > height
        wide = self.min_width > width - (bar if tall else 0)
        tall = self.min_height > height - (bar if wide else 0)
        width -= bar if tall else 0
        height -= bar if wide else 0
        for shown, scrollbar, cell in ((tall, self.vbar, {"row": 0, "column": 1, "sticky": "ns"}),
                                       (wide, self.hbar, {"row": 1, "column": 0, "sticky": "ew"})):
            if shown:
                scrollbar.grid(**cell)
            else:
                scrollbar.grid_remove()
        width, height = max(width, self.min_width), max(height, self.min_height)
        self.canvas.itemconfigure(self._window, width=width, height=height)
        self.canvas.configure(scrollregion=(0, 0, width, height))

    def _on_wheel(self, event) -> None:
        widget = event.widget
        if isinstance(widget, str) or not str(widget).startswith(str(self.body)):
            return
        if not self.vbar.winfo_ismapped() or getattr(event, "state", 0) & 0x0005:
            return
        # Lists, editors, 3D views and inner scroll areas keep the wheel for themselves.
        while str(widget) != str(self.body):
            if widget.winfo_class() in ("Text", "Treeview", "Listbox", "Canvas", "TCombobox"):
                return
            widget = widget.master
        steps = wheel_steps(event)
        if steps:
            self.canvas.yview_scroll(steps * 2, "units")
