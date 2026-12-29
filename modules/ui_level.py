"""
Beginner / Experienced mode.

A section marks the controls that beginners can do without. Beginner mode hides them and
Experienced mode puts them back where they were; nothing is removed from the application.
"""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk
from typing import List


class _Hidden:
    """One advanced widget (packed or gridded) or notebook tab."""

    def __init__(self, widget: tk.Misc):
        self.widget = widget
        self.manager = widget.winfo_manager()
        self.notebook = widget.master if isinstance(widget.master, ttk.Notebook) else None
        self.info = widget.pack_info() if self.manager == "pack" else {}
        self.info.pop("in", None)
        siblings = widget.master.winfo_children()
        self.after = siblings[siblings.index(widget) + 1:]
        self.hidden = False

    def apply(self, beginner: bool) -> None:
        if beginner == self.hidden or not self.widget.winfo_exists():
            return
        self.hidden = beginner
        if self.notebook is not None:
            if beginner:
                self.notebook.hide(self.widget)
            else:
                self.notebook.add(self.widget)
        elif self.manager == "grid":
            (self.widget.grid_remove if beginner else self.widget.grid)()
        elif beginner:
            self.widget.pack_forget()
        else:
            place = next((w for w in self.after if w.winfo_exists() and w.winfo_manager() == "pack"), None)
            self.widget.pack(**self.info, **({"before": place} if place is not None else {}))


def _registry(widget: tk.Misc) -> tk.Misc:
    root = widget._root()
    if not hasattr(root, "_ac_advanced"):
        root._ac_advanced = []
        root._ac_beginner = True
    return root


def advanced(*widgets: tk.Misc) -> None:
    """Show these widgets or notebook tabs only in Experienced mode."""
    if not widgets:
        return
    root = _registry(widgets[0])
    entries: List[_Hidden] = [_Hidden(w) for w in widgets]
    root._ac_advanced.extend(entries)
    # Restoring goes last to first, so each widget finds its right-hand neighbour in place.
    for entry in reversed(entries):
        entry.apply(root._ac_beginner)


def advanced_by_text(parent: tk.Misc, *texts: str) -> None:
    """Like ``advanced`` for the children of ``parent`` that show one of these captions."""
    found = {}
    for child in parent.winfo_children():
        try:
            found.setdefault(str(child.cget("text")).strip(), child)
        except tk.TclError:
            continue
    missing = [t for t in texts if t not in found]
    if missing:
        print(f"ui_level: no control named {missing} in {parent}", file=sys.stderr)
    order = list(found)
    advanced(*(found[t] for t in sorted((t for t in texts if t in found), key=order.index)))


def set_beginner(root: tk.Misc, beginner: bool) -> None:
    root = _registry(root)
    root._ac_beginner = beginner
    for entry in reversed(root._ac_advanced):
        try:
            entry.apply(beginner)
        except tk.TclError:
            continue
