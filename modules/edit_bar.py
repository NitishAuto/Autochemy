"""The strip above the 3D view of the Molecule Editor. It shows what can be done with the selected atoms."""
from __future__ import annotations

import tkinter as tk
from tkinter import simpledialog, ttk
from typing import Callable, Dict, List

from modules import mol_build
from modules import mol_editor_engine as eng
from modules.app_shell import Tooltip

ELEMENTS = ("H", "C", "N", "O", "F", "S", "P", "Cl", "Br")
MORE_ELEMENTS = ("I", "B", "Si", "Se", "Li", "Na", "Mg", "Al", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn",
                 "Mo", "Ru", "Rh", "Pd", "Ag", "W", "Ir", "Pt", "Au")
KINDS = {2: ("Bond", 0.6, 4.0, 0.01, "Å"), 3: ("Angle", 15.0, 179.0, 1.0, "°"), 4: ("Dihedral", -180.0, 180.0, 5.0, "°")}
BOND_KINDS = {1: "Single bond", 2: "Double bond", 3: "Triple bond", 0: "No bond"}


class EditBar(ttk.Frame):
    """Title line, and below it the controls for no atom, one atom, 2 to 4 atoms, a group, or Build mode."""

    def __init__(self, parent, editor):
        super().__init__(parent, padding=(2, 0, 2, 4))
        self.editor = editor
        self.v_title = tk.StringVar()
        self.v_hint = tk.StringVar()
        self.v_value = tk.StringVar()
        self.v_slider = tk.DoubleVar()
        self.v_moves = tk.StringVar()
        self.v_keep = tk.BooleanVar(value=False)
        self.v_bond = tk.StringVar()
        self.v_element = tk.StringVar(value="C")
        self.v_hydrogens = tk.BooleanVar(value=True)
        self._moves: Dict[int, int] = {2: 0, 3: 0, 4: 0}
        self._quiet = False
        self._dragging = False
        self._shown = ""

        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, textvariable=self.v_title, font=("TkDefaultFont", 10, "bold")).pack(side="left")
        self.keep = ttk.Checkbutton(head, text="Keep label", variable=self.v_keep, command=self._keep)
        Tooltip(self.keep, "Leave this value on the molecule when you select something else")
        self.hydrogens = ttk.Checkbutton(head, text="Adjust H", variable=self.v_hydrogens)
        Tooltip(self.hydrogens, "Add and remove hydrogens so that every atom keeps its usual valence")

        self.bond = ttk.Combobox(head, textvariable=self.v_bond, state="readonly", width=11, values=list(BOND_KINDS.values()))
        self.bond.bind("<<ComboboxSelected>>", self._set_bond)

        self.pages: Dict[str, ttk.Frame] = {
            "none": self._page_none(), "atom": self._page_atom(), "value": self._page_value(),
            "group": self._page_group(), "build": self._page_build()}
        # One height for all pages, so that the molecule stays where it is when the selection changes
        self._one_line = max(head.winfo_reqheight(), self.bond.winfo_reqheight()) + 8 + max(
            w.winfo_reqheight() for page in self.pages.values() for w in page.winfo_children())
        self._height, self._width = self._one_line, 0
        self.bind("<Configure>", self._keep_height)
        parent.after_idle(self._keep_height)
        self.show([])

    def _keep_height(self, _event=None) -> None:
        """In a narrow window the controls need another line. Keep the room once it was needed."""
        if self.winfo_width() != self._width:
            self._width, self._height = self.winfo_width(), self._one_line
        self._height = max(self._height, self.winfo_reqheight())
        info = self.grid_info()
        if info and self.master.grid_rowconfigure(info["row"])["minsize"] != self._height:
            self.master.rowconfigure(info["row"], minsize=self._height)

    # ---- pages ------------------------------------------------------------

    def _page_none(self) -> ttk.Frame:
        page = ttk.Frame(self)
        ttk.Label(page, textvariable=self.v_hint).pack(side="top", anchor="w", pady=4)
        return page

    def _menu(self, page, text: str, items: List[str], command: Callable[[str], None], other: bool = False):
        button = ttk.Menubutton(page, text=text)
        menu = tk.Menu(button, tearoff=False)
        self.fill_menu(menu, items, command, other)
        button.configure(menu=menu)
        button.pack(side="left", padx=2)

    def fill_menu(self, menu: tk.Menu, items, command: Callable[[str], None], other: bool = False) -> None:
        for k, item in enumerate(items):
            menu.add_command(label=item, command=lambda i=item: command(i), columnbreak=int(k > 0 and k % 18 == 0))
        if other:
            menu.add_separator()
            menu.add_command(label="Other…", command=lambda: self._other(command))

    def _other(self, command: Callable[[str], None]) -> None:
        text = simpledialog.askstring("Element", "Element symbol:", parent=self)
        if text and text.strip().capitalize().upper() in eng.COV_RADII:
            command(eng.cap_elem(text))
        elif text:
            self.editor.v_feedback.set(f"“{text}” is not an element that the editor knows.")

    def _page_atom(self) -> ttk.Frame:
        page = ttk.Frame(self)
        elements = [*ELEMENTS, *MORE_ELEMENTS]
        self._menu(page, "Change to", elements, self.editor.change_element, True)
        self._menu(page, "Add atom", elements, self.editor.add_atom, True)
        self._menu(page, "Add group", list(eng.FRAGMENTS), self.editor.add_group)
        ttk.Button(page, text="Delete", command=self.editor.action_delete_selected).pack(side="left", padx=2)
        return page

    def _page_value(self) -> ttk.Frame:
        page = ttk.Frame(self)
        self.scale = ttk.Scale(page, variable=self.v_slider, command=self._slide, length=110)
        self.scale.pack(side="left", fill="x", expand=True, padx=(2, 6))
        self.scale.bind("<ButtonPress-1>", self._slide_start)
        self.scale.bind("<ButtonRelease-1>", self._slide_end)
        self.entry = ttk.Spinbox(page, textvariable=self.v_value, width=8, command=self._apply)
        self.entry.pack(side="left")
        self.entry.bind("<Return>", self._apply)
        self.entry.bind("<KP_Enter>", self._apply)
        self.unit = ttk.Label(page, width=2)
        self.unit.pack(side="left", padx=(3, 4))
        self.moves = ttk.Combobox(page, textvariable=self.v_moves, state="readonly", width=15)
        self.moves.pack(side="left", padx=2)
        self.moves.bind("<<ComboboxSelected>>", self._choose_moves)
        Tooltip(self.moves, "What moves. These atoms have a dashed ring in the 3D view")
        return page

    def _page_group(self) -> ttk.Frame:
        page = ttk.Frame(self)
        for text, mode in (("Move", "move"), ("Rotate", "rotate_group")):
            ttk.Radiobutton(page, text=text, value=mode, variable=self.editor.v_mouse_mode, style="Toolbutton",
                            command=lambda m=mode: self.editor._set_mouse_mode(m)).pack(side="left", padx=1)
        ttk.Radiobutton(page, text="Turn the view", value="orbit", variable=self.editor.v_mouse_mode, style="Toolbutton",
                        command=lambda: self.editor._set_mouse_mode("orbit")).pack(side="left", padx=1)
        self._menu(page, "Change to", [*ELEMENTS, *MORE_ELEMENTS], self.editor.change_element, True)
        ttk.Button(page, text="Delete", command=self.editor.action_delete_selected).pack(side="left", padx=2)
        return page

    def _page_build(self) -> ttk.Frame:
        page = ttk.Frame(self)
        for symbol in ELEMENTS:
            ttk.Radiobutton(page, text=symbol, value=symbol, variable=self.v_element, style="Toolbutton",
                            command=self._titles).pack(side="left", padx=1)
        self._menu(page, "More", list(MORE_ELEMENTS), self._choose_element, True)
        return page

    def _choose_element(self, symbol: str) -> None:
        self.v_element.set(symbol)
        self._titles()

    def _titles(self) -> None:
        self.v_title.set(f"Build with {self.v_element.get()}")

    # ---- showing the selection --------------------------------------------

    def show(self, sel: List[int]) -> None:
        atoms = self.editor.atoms
        viewer = getattr(self.editor, "viewer", None)
        name = [f"{atoms[i][0]}{i + 1}" for i in sel]
        moving: set = set()
        if self.editor.v_mouse_mode.get() == "build":
            page = "build"
            self._titles()
        elif not sel:
            page = "none"
            self.v_title.set("Click atoms or a bond to edit" if atoms else "Nothing here yet")
            self.v_hint.set("2 atoms: bond length  ·  3: angle  ·  4: dihedral" if atoms
                            else "Draw in 2D, open the Library, or choose Build and click in the 3D view.")
        elif len(sel) == 1:
            page = "atom"
            self.v_title.set("Atom {}   ({:.3f}, {:.3f}, {:.3f}) Å".format(name[0], *atoms[sel[0]][1:4]))
        elif len(sel) <= 4:
            page = "value"
            moving = self._show_value(sel, name)
        else:
            page = "group"
            self.v_title.set(f"{len(sel)} atoms selected   {eng.formula_string([atoms[i] for i in sel])}")
        if page != self._shown:
            for key, frame in self.pages.items():
                if key != page:
                    frame.pack_forget()
            self.pages[page].pack(fill="x", pady=(3, 0))
            self._shown = page
        for widget, wanted in ((self.keep, page == "value"), (self.bond, page == "value" and len(sel) == 2), (self.hydrogens, page in ("atom", "build"))):
            if wanted and not widget.winfo_manager():
                widget.pack(side="right", padx=(8, 0))
            elif not wanted:
                widget.pack_forget()
        if viewer is not None and viewer.moving != moving:
            viewer.moving = moving
            viewer.request_draw(force=True)

    def _show_value(self, sel: List[int], name: List[str]) -> set:
        atoms, bonds, n = self.editor.atoms, self.editor.bonds, len(sel)
        kind, low, high, step, unit = KINDS[n]
        value = mol_build.measure(atoms, sel)
        pair = mol_build.edge(*sel[:2])
        bonded = n == 2 and pair in {mol_build.edge(*b) for b in bonds}
        if n == 2 and not bonded:
            kind = "Distance"
        moving = mol_build.moving_atoms(atoms, bonds, sel, self._moves[n]) if not self._dragging else []
        self.v_title.set(f"{kind} {'–'.join(name)}")
        self._quiet = True
        try:
            self.scale.configure(from_=low, to=max(high, value + 1.0) if n == 2 else high)
            self.v_slider.set(value)
            if not self._dragging:
                self.entry.configure(from_=0.3 if n == 2 else 5 if n == 3 else -360, to=99 if n == 2 else 179.9 if n == 3 else 360,
                                     increment=step, format="%.3f" if n == 2 else "%.1f")
                self.v_value.set(f"{value:.3f}" if n == 2 else f"{value:.1f}")
                self.unit.configure(text=unit)
                options = [f"Move {name[-1]} side", f"Move {name[-1]} only", f"Move {name[0]} side",
                           f"Move {name[0]} only", "Move both sides"]
                self.moves.configure(values=options)
                self.v_moves.set(options[self._moves[n]])
                self.v_keep.set(list(sel) in self.editor.viewer.measures)
        finally:
            self._quiet = False
        if n == 2:
            self.v_bond.set(BOND_KINDS.get(self.editor.bond_order.get(pair, 1) if bonded else 0, BOND_KINDS[1]))
        return set(moving) if not self._dragging else self.editor.viewer.moving

    # ---- changing the value -----------------------------------------------

    def moves_for(self, count: int) -> int:
        return self._moves[count]

    def _choose_moves(self, _event=None) -> None:
        sel = self.editor._ordered_selection()
        if 2 <= len(sel) <= 4:
            self._moves[len(sel)] = max(0, self.moves.current())
            self.show(sel)
        self.moves.selection_clear()

    def _slide_start(self, _event=None) -> None:
        self._dragging = True
        self.editor.begin_value_drag()

    def _slide(self, text: str) -> None:
        if self._quiet:
            return
        value = float(text)
        self.v_value.set(f"{value:.3f}" if len(self.editor._ordered_selection()) == 2 else f"{value:.1f}")
        if self._dragging:
            self.editor.set_value(value, live=True)
        else:
            self.editor.set_value(value)

    def _slide_end(self, _event=None) -> None:
        if self._dragging:
            self._dragging = False
            self.editor.end_value_drag()

    def _apply(self, _event=None):
        try:
            value = float(self.v_value.get().replace(",", ".").rstrip("°Å "))
        except ValueError:
            self.editor.v_feedback.set("Type a number, for example 1.54.")
            return "break"
        self.editor.set_value(value)
        return "break"

    def _keep(self) -> None:
        self.editor.keep_label(self.v_keep.get())

    def _set_bond(self, _event=None) -> None:
        self.bond.selection_clear()
        self.editor.set_bond_kind(next(k for k, text in BOND_KINDS.items() if text == self.v_bond.get()))
