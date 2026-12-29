"""Interactive 3D Molecule Editor module for AutoChemy.

Provides Chemcraft/GaussView-class 3D editing (Undo/Redo, exact bond/angle/dihedral
fragment sliders, periodic table atom editing, bond cycling, H addition/removal,
3D fragment substitution library, rigid transforms, stereocenter inversion)
integrated directly with AutoChemy's multi-hop SSH file browser, remote save with
backup, docked SSH terminal, point-group symmetry detect/symmetrize/break, live
steric clash radar, built-in L-BFGS + xTB cleanup, S0/S1 Kabsch overlay & diff,
TS guess interpolation, batch R-group generator, and live bidirectional text sync.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from modules import app_theme, responsive, ui_level
from modules import mol_build
from modules import mol_editor_engine as eng
from modules import mol_sketch_engine as ske
from modules import safe_store
from modules import ssh_key_manager as skm
from modules.app_shell import Tooltip
from modules.autochemy_viewer import AutoChemyViewer
from modules.base_module import BaseModule
from modules.edit_bar import EditBar, ELEMENTS, MORE_ELEMENTS
from modules.embedded_terminal import EmbeddedTerminal
from modules.molecule_library import LibraryPanel, Molecule
from modules.symmetry_view import SymmetryBar, analyse

_MAX_UNDO = 80
_QUICK_ELEMS_ROW1 = ("H", "C", "N", "O", "F", "P", "S", "Cl", "Br", "I")
_QUICK_ELEMS_ROW2 = ("B", "Si", "Fe", "Co", "Ni", "Cu", "Zn", "Ru", "Pd", "Pt")
_ELECTRONIC_PRESET = (
    "Hydrogen (-H)",
    "Methyl (-CH3)",
    "Methoxy (-OMe)",
    "Dimethylamino (-NMe2)",
    "Fluoro (-F)",
    "Trifluoromethyl (-CF3)",
    "Cyano (-CN)",
    "Nitro (-NO2)",
)


class MoleculeEditorModule(BaseModule):
    """Native 3D Molecule Editor with SSH, docked terminal, and modern QC tools."""

    def __init__(self, parent_frame):
        super().__init__(parent_frame)
        self.atoms: List[eng.AtomRow] = []
        self.bonds: List[eng.BondEdge] = []
        self.bond_order: Dict[eng.BondEdge, int] = {}
        self.custom_bonds_active: bool = False
        self.frames: List[Tuple[str, List[eng.AtomRow]]] = []
        self.frame_idx: int = 0
        self.current_path: str = ""
        self.current_fmt: str = "xyz"
        self.remote_origin: Optional[Tuple[str, str]] = None  # (host_name, remote_path)
        self._save_here: bool = False  # Save may write to current_path without asking
        self._built_from: Optional[ske.Sketch2D] = None  # the drawing that the structure on screen was made from
        self.dirty: bool = False
        self._library_mol: Optional[Molecule] = None  # last one picked in the Library tab
        self._library_atoms: List[eng.AtomRow] = []
        self._sent_charge: Optional[Tuple[str, str]] = None
        self._expanded: bool = False
        self._sidebar_was_compact: bool = False
        self._panes_before: Optional[Tuple[int, int]] = None  # sash position and total width before Expand
        self._page_minimum: Tuple[int, int] = (0, 0)

        self._undo_stack: List[Tuple[List[eng.AtomRow], Optional[List[eng.BondEdge]], Optional[Dict[eng.BondEdge, int]], bool, Optional[Molecule], tuple]] = []
        self._redo_stack: List[Tuple[List[eng.AtomRow], Optional[List[eng.BondEdge]], Optional[Dict[eng.BondEdge, int]], bool, Optional[Molecule], tuple]] = []
        self._suppress_frame_slider: bool = False
        self._suppress_ts_slider: bool = False

        # Compare / TS state
        self.struct_b_name: str = ""
        self.struct_b_atoms: List[eng.AtomRow] = []
        self.last_diff: Optional[dict] = None
        self._ts_base_a: List[eng.AtomRow] = []

        # R-group batch state
        self.rgroup_variants: List[Tuple[str, List[eng.AtomRow]]] = []
        self._rgroup_vars: Dict[str, tk.BooleanVar] = {}
        self._rgroup_target_idx: Optional[int] = None

        # Clash / symmetry cache
        self._clashes: List[Tuple[int, int, float, float]] = []
        self._last_pg: str = "C1"

        # Terminal state
        self._term_visible: bool = False
        self._ssh_host_map: Dict[str, skm.SSHHostEntry] = {}

        # 2D Draw / ChemDraw sketch state
        self.sketch: ske.Sketch2D = ske.Sketch2D()
        self._copied_sketch: Optional[ske.Sketch2D] = None
        self._sketch_scale: float = 34.0
        self._sketch_center: Tuple[float, float] = (0.0, 0.0)
        self._sketch_drag_start_id: Optional[int] = None
        self._sketch_pen_pts: List[Tuple[float, float]] = []
        self._sketch_hover_node: Optional[int] = None
        self._sketch_hover_bond: Optional[Tuple[int, int]] = None
        self._inline_3d_popup = None
        self._inline_2d_popup = None
        self._drag_state: Optional[dict] = None

        # Theme context
        self.ctx = app_theme.build_context("light")
        self._xtb_busy: bool = False
        self._upload_busy: bool = False
        self._shortcuts_bound: bool = False

    def get_name(self) -> str:
        return "Molecule Editor"

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame, padding=6)
        self.main_frame.columnconfigure(0, weight=1)
        self.main_frame.rowconfigure(2, weight=1)

        self._build_top_bar()
        self._build_status_strip()

        # Horizontal split: left viewport+terminal | right 5-tab inspector
        self.main_paned = ttk.PanedWindow(self.main_frame, orient=tk.HORIZONTAL)
        self.main_paned.grid(row=2, column=0, sticky="nsew")

        self._build_left_pane()
        self._build_right_inspector()

        self._bind_shortcuts()
        self._load_template("Quinoline (C9H7N)", push_undo=False)
        self._refresh_ssh_hosts()
        self.apply_app_theme(self.ctx)

    def _build_top_bar(self):
        bar = self.top_bar = ttk.Frame(self.main_frame)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 3))

        ttk.Button(bar, text="Open…", command=self.open_file_dialog).pack(side="left", padx=2)
        ttk.Button(bar, text="Paste ChemDraw", command=self.action_paste_chemdraw).pack(side="left", padx=2)
        self.btn_save = ttk.Button(bar, text="Save", command=self.save_current)
        self.btn_save.pack(side="left", padx=2)
        ttk.Button(bar, text="Save As…", command=self.save_as_dialog).pack(side="left", padx=2)

        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6, pady=2)
        self.btn_tmpl = ttk.Menubutton(bar, text="Template")
        tmpl_menu = tk.Menu(self.btn_tmpl, tearoff=False)
        for tname in eng.TEMPLATES:
            tmpl_menu.add_command(label=tname, command=lambda n=tname: self._load_template(n))
        self.btn_tmpl.configure(menu=tmpl_menu)
        self.btn_tmpl.pack(side="left", padx=2)
        ttk.Button(bar, text="Clear All", command=self.action_clear_all).pack(side="left", padx=2)

        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6, pady=2)
        self.btn_undo = ttk.Button(bar, text="↶ Undo", command=self.undo)
        self.btn_undo.pack(side="left", padx=2)
        self.btn_redo = ttk.Button(bar, text="↷ Redo", command=self.redo)
        self.btn_redo.pack(side="left", padx=2)
        self.btn_library = ttk.Button(bar, text="Library", command=self.toggle_library)
        self.btn_library.pack(side="left", padx=2)

        ttk.Button(bar, text="→ Excited State", command=self.send_to_excited_state).pack(side="right", padx=2)
        ttk.Button(bar, text="→ Input Creator", command=self.send_to_input_creator).pack(side="right", padx=2)

        ui_level.advanced_by_text(bar, "Save As…", "Clear All", "→ Excited State")

    def _build_status_strip(self):
        strip = self.status_strip = ttk.Frame(self.main_frame)
        strip.grid(row=1, column=0, sticky="ew", pady=(0, 5))

        self.v_formula = tk.StringVar(value="—")
        self.v_pg_badge = tk.StringVar(value="PG: —")
        self.v_clash_badge = tk.StringVar(value="0 clashes")
        self.v_path_badge = tk.StringVar(value="Template: Quinoline")
        self.v_feedback = tk.StringVar(value="Ready.")

        ttk.Label(strip, textvariable=self.v_formula, font=("TkDefaultFont", 9, "bold")).pack(side="left", padx=(0, 10))
        self.pg_lbl = ttk.Label(strip, textvariable=self.v_pg_badge, font=("TkDefaultFont", 9, "bold"))
        self.pg_lbl.pack(side="left", padx=(0, 10))
        self.clash_lbl = ttk.Label(strip, textvariable=self.v_clash_badge, font=("TkDefaultFont", 9, "bold"))
        self.clash_lbl.pack(side="left", padx=(0, 12))
        ttk.Label(strip, textvariable=self.v_path_badge).pack(side="left", padx=(0, 12))
        ttk.Label(strip, textvariable=self.v_feedback, anchor="e").pack(side="right")

    def _build_left_pane(self):
        left_wrap = ttk.Frame(self.main_paned, padding=(0, 0, 5, 0))
        self.main_paned.add(left_wrap, weight=3)
        left_wrap.columnconfigure(0, weight=1)
        left_wrap.rowconfigure(0, weight=1)

        self.left_vpaned = ttk.PanedWindow(left_wrap, orient=tk.VERTICAL)
        self.left_vpaned.grid(row=0, column=0, sticky="nsew")

        # ---- Top: viewer + toolbar + mouse modes + optional multi-frame bar ----
        self.viewer_panel = ttk.Frame(self.left_vpaned)
        self.left_vpaned.add(self.viewer_panel, weight=3)
        self.viewer_panel.columnconfigure(0, weight=1)
        self.viewer_panel.rowconfigure(3, weight=1)

        vbar = ttk.Frame(self.viewer_panel)
        vbar.grid(row=0, column=0, sticky="ew", pady=(0, 3))
        self.v_show_labels = tk.BooleanVar(value=False)
        self.v_show_numbers = tk.BooleanVar(value=False)
        self.v_show_clashes = tk.BooleanVar(value=True)
        self.v_show_ghost = tk.BooleanVar(value=False)
        self.v_show_symmetry = tk.BooleanVar(value=False)

        ttk.Checkbutton(vbar, text="Labels", variable=self.v_show_labels, command=self._sync_viewer_flags).pack(side="left", padx=3)
        ttk.Checkbutton(vbar, text="Numbers", variable=self.v_show_numbers, command=self._sync_viewer_flags).pack(side="left", padx=3)
        ttk.Checkbutton(vbar, text="Symmetry", variable=self.v_show_symmetry, command=self._refresh_symmetry).pack(side="left", padx=3)
        ttk.Checkbutton(vbar, text="Clash Radar", variable=self.v_show_clashes, command=self._sync_viewer_flags).pack(side="left", padx=3)
        ttk.Checkbutton(vbar, text="Ghost Overlay", variable=self.v_show_ghost, command=self._sync_viewer_flags).pack(side="left", padx=3)

        self.btn_term_toggle = ttk.Button(vbar, text=">_ SSH Terminal", command=self.toggle_terminal)
        self.btn_term_toggle.pack(side="right", padx=2)
        self.btn_expand = ttk.Button(vbar, text="Expand", command=self.toggle_expand)
        self.btn_expand.pack(side="right", padx=2)
        ttk.Button(vbar, text="Reset View", command=lambda: self.viewer.reset_view()).pack(side="right", padx=2)
        ttk.Button(vbar, text="Center", command=self.action_center).pack(side="right", padx=2)
        ttk.Button(vbar, text="Type Group (T)", command=self._open_inline_3d_for_selection).pack(side="right", padx=2)

        # ChemCraft-style mouse mode & group selection toolbar
        mbar = ttk.Frame(self.viewer_panel)
        mbar.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.v_mouse_mode = tk.StringVar(value="orbit")
        for mode_key, mode_lbl, tip in (
            ("orbit", "Orbit", "Drag to turn the molecule, click to select (key 1)"),
            ("box_select", "Box", "Drag a box around atoms to select them (key 2)"),
            ("move", "Move", "Drag the selected atoms (key 3)"),
            ("rotate_group", "Rotate", "Drag to rotate the selected atoms (key 4)"),
            ("stretch", "Stretch", "Drag a bond to make it longer or shorter (key 5)"),
            ("build", "Build", "Click and drag to add atoms, change elements and bonds (key 6)"),
        ):
            button = ttk.Radiobutton(
                mbar,
                text=mode_lbl,
                variable=self.v_mouse_mode,
                value=mode_key,
                style="Toolbutton",
                command=lambda m=mode_key: self._set_mouse_mode(m),
            )
            button.pack(side="left", padx=1)
            Tooltip(button, tip)

        ttk.Separator(mbar, orient="vertical").pack(side="left", fill="y", padx=6, pady=2)
        self.btn_select_menu = ttk.Menubutton(mbar, text="Select")
        sel_menu = tk.Menu(self.btn_select_menu, tearoff=False)
        sel_menu.add_command(label="Select Fragment / Group", command=self.action_select_fragment)
        sel_menu.add_command(label="Select Connected Molecule", command=self.action_select_connected)
        sel_menu.add_command(label="Expand Selection (+1 Bond)", command=self.action_expand_selection)
        sel_menu.add_command(label="Select Same Element", command=self.action_select_same_element)
        sel_menu.add_separator()
        sel_menu.add_command(label="Select All (Ctrl+A)", command=self.action_select_all)
        sel_menu.add_command(label="Invert Selection", command=self.action_invert_selection)
        sel_menu.add_command(label="Clear Selection (Esc)", command=self.action_clear_selection)
        self.btn_select_menu.configure(menu=sel_menu)
        self.btn_select_menu.pack(side="left", padx=2)

        ui_level.advanced_by_text(vbar, "Clash Radar", "Ghost Overlay", ">_ SSH Terminal", "Center", "Type Group (T)")
        ui_level.advanced_by_text(mbar, "Move", "Rotate", "Stretch")

        host = ttk.Frame(self.viewer_panel)
        host.grid(row=3, column=0, sticky="nsew")
        self.viewer = AutoChemyViewer(
            host,
            [],
            max_selection=None,
            on_selection_change=self._on_viewer_selection,
            on_atom_double_click=self._open_inline_3d_label_editor,
            enable_editor_modes=True,
            on_interactive_drag_start=self._on_viewer_drag_start,
            on_interactive_drag_update=self._on_viewer_drag_update,
            on_interactive_drag_end=self._on_viewer_drag_end,
            show_publication_actions=True,
        )
        self.viewer.canvas.configure(width=460, height=340)
        self.viewer.show_clashes = True
        self.viewer.empty_hint = (
            "Canvas cleared.\n"
            "Draw in 2D, choose a Template, open the Library or a file,\nor choose Build and click here."
        )

        self.viewer.on_build = self._on_build
        self.viewer.on_context = self._open_context_menu
        self.viewer.canvas.bind("<ButtonPress-1>", lambda _e: self.viewer.canvas.focus_set(), add="+")

        self.edit_bar = EditBar(self.viewer_panel, self)
        self.edit_bar.grid(row=2, column=0, sticky="ew")  # above the view, so that small windows show it too

        # Multi-frame slider (hidden until a multi-frame file is loaded)
        self.frame_bar = ttk.Frame(self.viewer_panel, padding=(2, 4, 2, 0))
        self.frame_bar.columnconfigure(1, weight=1)
        self.v_frame_lbl = tk.StringVar(value="Frame 1/1")
        ttk.Label(self.frame_bar, textvariable=self.v_frame_lbl, width=16).grid(row=0, column=0, sticky="w")
        self.v_frame_pos = tk.DoubleVar(value=0.0)
        self.frame_scale = ttk.Scale(self.frame_bar, variable=self.v_frame_pos, from_=0, to=1, command=self._on_frame_slide)
        self.frame_scale.grid(row=0, column=1, sticky="ew", padx=6)

        self.symmetry_bar = SymmetryBar(self.viewer_panel, self.viewer)  # shown by the Symmetry check box

        # ---- Bottom: collapsible docked SSH terminal ----
        self.term_panel = ttk.LabelFrame(self.left_vpaned, text="Docked SSH Terminal", padding=(6, 4))
        self.term_panel.columnconfigure(0, weight=1)
        self.term_panel.rowconfigure(1, weight=1)

        tbar = ttk.Frame(self.term_panel)
        tbar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(tbar, text="Host:").pack(side="left", padx=(0, 4))
        self.v_ssh_host = tk.StringVar(value="")
        self.ssh_combo = ttk.Combobox(tbar, textvariable=self.v_ssh_host, state="readonly", width=34)
        self.ssh_combo.pack(side="left", padx=(0, 4))
        ttk.Button(tbar, text="↻", width=3, command=self._refresh_ssh_hosts).pack(side="left", padx=2)
        self.btn_ssh_conn = ttk.Button(tbar, text="Connect", command=self._connect_dock_ssh)
        self.btn_ssh_conn.pack(side="left", padx=2)
        self.btn_ssh_disc = ttk.Button(tbar, text="Disconnect", command=self._disconnect_dock_ssh, state="disabled")
        self.btn_ssh_disc.pack(side="left", padx=2)
        ttk.Button(tbar, text="cd File Dir", command=self._terminal_cd_file_dir).pack(side="left", padx=4)
        ttk.Button(tbar, text="Hide", command=self.toggle_terminal).pack(side="right", padx=2)

        self.dock_terminal = EmbeddedTerminal(
            self.term_panel,
            height=9,
            placeholder=(
                "Select an SSH host (including multi-hop targets like oxyflame [D2: kiel -> oxyflame]) "
                "and click Connect.\nUse 'cd File Dir' to jump straight to the currently opened remote file's folder.\n"
            ),
        )
        self.dock_terminal.grid(row=1, column=0, sticky="nsew")
        self.dock_terminal.bind("<<TerminalExited>>", lambda _e: self._sync_term_buttons(False))

    def _build_right_inspector(self):
        right = self.inspector = ttk.Frame(self.main_paned, padding=(5, 0, 0, 0))
        self.main_paned.add(right, weight=2)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)

        self.nb = ttk.Notebook(right)
        self.nb.grid(row=0, column=0, sticky="nsew")

        # The library takes the place of the tabs while it is open
        self.main_paned.bind("<Map>", self._first_split)
        self.library_box = ttk.Frame(right)
        self.library_box.columnconfigure(0, weight=1)
        self.library_box.rowconfigure(1, weight=1)
        head = ttk.Frame(self.library_box, padding=(6, 0))
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Library", font=("TkDefaultFont", 12, "bold")).pack(side="left")
        ttk.Button(head, text="Close", command=self.close_library).pack(side="right")
        self.library = LibraryPanel(self.library_box, self.load_library_molecule, self._library_shown)
        self.library.grid(row=1, column=0, sticky="nsew")
        self._build_tab_2d_draw()
        self._build_tab_edit()
        self._build_tab_symmetry()
        self._build_tab_compare()
        self._build_tab_rgroup()
        self._build_tab_live_text()
        ui_level.advanced(*(self.nb.nametowidget(t) for t in self.nb.tabs()[2:]))

    # ---- Tab 0: 2D Draw & ChemDraw ----
    def _build_tab_2d_draw(self):
        tab = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab, text="2D Draw & ChemDraw")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)

        # Action strip
        act = ttk.Frame(tab)
        act.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Button(act, text="3D → 2D", command=self.action_3d_to_2d).pack(side="left", padx=1)
        ttk.Button(act, text="2D → 3D", command=self.action_2d_to_3d).pack(side="left", padx=1)
        self.v_auto_sync_3d = tk.BooleanVar(value=True)
        ttk.Checkbutton(act, text="Auto-sync 3D", variable=self.v_auto_sync_3d).pack(side="left", padx=4)
        ttk.Button(act, text="Open .cdxml/.cdx…", command=self.open_file_dialog).pack(side="left", padx=1)
        ttk.Button(act, text="Paste ChemDraw", command=self.action_paste_chemdraw).pack(side="left", padx=1)
        ttk.Button(act, text="Export .cdxml…", command=self.action_export_cdxml).pack(side="right", padx=1)
        ttk.Button(act, text="Clear", command=self.action_clear_2d).pack(side="right", padx=1)

        ui_level.advanced_by_text(act, "Open .cdxml/.cdx…", "Export .cdxml…")

        # Tool palette
        pal_row = ttk.Frame(tab)
        pal_row.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.v_draw_tool = tk.StringVar(value="bond")
        for key, label in (
            ("bond", "Bond"),
            ("pen", "Freehand Pen"),
            ("benzene", "Benzene"),
            ("ring6", "6-Ring"),
            ("ring5", "5-Ring"),
            ("ring3", "3-Ring"),
            ("label", "Type Label"),
            ("erase", "Cut / Erase"),
        ):
            ttk.Radiobutton(
                pal_row,
                text=label,
                variable=self.v_draw_tool,
                value=key,
                style="Toolbutton",
            ).pack(side="left", padx=1)

        # Drawing canvas
        cwrap = ttk.Frame(tab)
        cwrap.grid(row=2, column=0, sticky="nsew")
        cwrap.columnconfigure(0, weight=1)
        cwrap.rowconfigure(0, weight=1)
        self.sketch_canvas = tk.Canvas(cwrap, bg="#ffffff", highlightthickness=1, highlightbackground="#cbd5e1", height=280)
        self.sketch_canvas.grid(row=0, column=0, sticky="nsew")
        self.sketch_canvas.bind("<Configure>", lambda _e: self._draw_sketch_canvas())
        self.sketch_canvas.bind("<ButtonPress-1>", self._on_sketch_press)
        self.sketch_canvas.bind("<B1-Motion>", self._on_sketch_drag)
        self.sketch_canvas.bind("<ButtonRelease-1>", self._on_sketch_release)
        self.sketch_canvas.bind("<Motion>", self._on_sketch_motion)
        self.sketch_canvas.bind("<Double-Button-1>", self._on_sketch_double_click)

        # Hint strip
        hint_row = ttk.Frame(tab)
        hint_row.grid(row=3, column=0, sticky="ew", pady=(3, 0))
        self.v_sketch_hint = tk.StringVar(
            value="Bond: click/drag or click bond to cycle 1/2/3  ·  Ring: click bond to fuse  ·  Double-click vertex to type CH3, OMe, NO2, Ph, N…"
        )
        ttk.Label(hint_row, textvariable=self.v_sketch_hint, font=("TkDefaultFont", 8), wraplength=460).pack(side="left")
        ttk.Button(hint_row, text="Fit", width=4, command=self._fit_sketch_view).pack(side="right")

    # ---- Tab 1: Edit & Build ----
    def _build_tab_edit(self):
        page = responsive.ScrollPage(self.nb)
        self.nb.add(page, text="Edit & Build")
        tab = page.body
        tab.columnconfigure(0, weight=1)

        # Atom & Bond Tools
        ab_box = ttk.LabelFrame(tab, text="Atom & Bond Tools", padding=(8, 6))
        ab_box.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ab_box.columnconfigure(1, weight=1)

        el_row = ttk.Frame(ab_box)
        el_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Label(el_row, text="Element:").pack(side="left", padx=(0, 4))
        self.v_elem = tk.StringVar(value="C")
        ttk.Entry(el_row, textvariable=self.v_elem, width=5).pack(side="left", padx=(0, 6))
        ttk.Button(el_row, text="Replace", command=self.action_replace_element).pack(side="left", padx=2)
        ttk.Button(el_row, text="Add Bonded", command=self.action_add_bonded_atom).pack(side="left", padx=2)
        ttk.Button(el_row, text="Delete", command=self.action_delete_selected).pack(side="left", padx=2)

        for r_idx, elems in enumerate((_QUICK_ELEMS_ROW1, _QUICK_ELEMS_ROW2), start=1):
            prow = ttk.Frame(ab_box)
            prow.grid(row=r_idx, column=0, columnspan=2, sticky="ew", pady=1)
            for sym in elems:
                ttk.Button(prow, text=sym, width=3, command=lambda s=sym: self.v_elem.set(s)).pack(side="left", padx=1)

        bh_row = ttk.Frame(ab_box)
        bh_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        ttk.Button(bh_row, text="Add H", command=self.action_add_hydrogens).pack(side="left", padx=2)
        ttk.Button(bh_row, text="Remove H", command=self.action_remove_hydrogens).pack(side="left", padx=2)
        ttk.Button(bh_row, text="Cycle Bond (1/2/3/Del)", command=self.action_cycle_bond).pack(side="left", padx=2)
        ttk.Button(bh_row, text="Bonds from Distances", command=self.action_guess_bonds).pack(side="left", padx=2)

        # Fragment Substituent Library
        frag_box = ttk.LabelFrame(tab, text="Fragment Substitution Library", padding=(8, 6))
        frag_box.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        frag_box.columnconfigure(0, weight=1)

        self.v_frag = tk.StringVar(value="Methyl (-CH3)")
        ttk.Combobox(frag_box, textvariable=self.v_frag, values=list(eng.FRAGMENTS.keys()), state="readonly").grid(
            row=0, column=0, sticky="ew", padx=(0, 6)
        )
        ttk.Button(frag_box, text="Attach / Substitute", command=self.action_attach_fragment).grid(row=0, column=1)
        self.v_replace_term = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frag_box,
            text="Replace the selected terminal atom (such as H)",
            variable=self.v_replace_term,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # Transforms & Cleanup
        tr_box = ttk.LabelFrame(tab, text="Cleanup & Transforms", padding=(8, 6))
        tr_box.grid(row=3, column=0, sticky="ew")

        row_c = ttk.Frame(tr_box)
        row_c.pack(fill="x", pady=(0, 4))
        ttk.Button(row_c, text="Quick Clean (FF)", command=self.action_quick_clean).pack(side="left", padx=2)
        self.btn_xtb = ttk.Button(row_c, text="xTB Clean", command=self.action_xtb_clean)
        self.btn_xtb.pack(side="left", padx=2)
        ttk.Button(row_c, text="Align Axes", command=self.action_align_axes).pack(side="left", padx=2)
        ttk.Button(row_c, text="Invert Stereocenter", command=self.action_invert_stereo).pack(side="left", padx=2)

        row_m = ttk.Frame(tr_box)
        row_m.pack(fill="x", pady=(0, 4))
        ttk.Label(row_m, text="Mirror:").pack(side="left", padx=(2, 4))
        for pl in ("XY", "XZ", "YZ"):
            ttk.Button(row_m, text=pl, width=4, command=lambda p=pl: self.action_mirror(p)).pack(side="left", padx=2)
        ttk.Button(row_m, text="Center", command=self.action_center).pack(side="left", padx=(10, 2))

        row_tr = ttk.Frame(tr_box)
        row_tr.pack(fill="x", pady=(2, 0))
        ttk.Label(row_tr, text="Move Å (dx,dy,dz):").pack(side="left", padx=(2, 3))
        self.v_dx = tk.StringVar(value="0.0")
        self.v_dy = tk.StringVar(value="0.0")
        self.v_dz = tk.StringVar(value="0.5")
        for var in (self.v_dx, self.v_dy, self.v_dz):
            ttk.Entry(row_tr, textvariable=var, width=5).pack(side="left", padx=1)
        ttk.Button(row_tr, text="Shift", width=5, command=self.action_translate).pack(side="left", padx=(4, 0))

        row_rot = ttk.Frame(tr_box)
        row_rot.pack(fill="x", pady=(4, 0))
        ttk.Label(row_rot, text="Rotate (axis, deg):").pack(side="left", padx=(2, 3))
        self.v_rot_axis = tk.StringVar(value="Z")
        ttk.Combobox(row_rot, textvariable=self.v_rot_axis, values=["X", "Y", "Z"], state="readonly", width=3).pack(side="left", padx=2)
        self.v_rot_deg = tk.StringVar(value="15")
        ttk.Entry(row_rot, textvariable=self.v_rot_deg, width=6).pack(side="left", padx=2)
        ttk.Button(row_rot, text="Rotate", width=6, command=self.action_rotate).pack(side="left", padx=(4, 0))

    # ---- Tab 2: Symmetry & Clash ----
    def _build_tab_symmetry(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="Symmetry & Clash")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)

        sym_box = ttk.LabelFrame(tab, text="Point-Group Symmetry", padding=(8, 6))
        sym_box.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        sym_box.columnconfigure(1, weight=1)

        tol_row = ttk.Frame(sym_box)
        tol_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Label(tol_row, text="Tolerance (Å):").pack(side="left", padx=(0, 4))
        self.v_sym_tol = tk.DoubleVar(value=0.12)
        ttk.Scale(tol_row, variable=self.v_sym_tol, from_=0.02, to=0.50, command=lambda _v: self.v_sym_tol_lbl.set(f"{self.v_sym_tol.get():.2f}")).pack(side="left", fill="x", expand=True, padx=4)
        self.v_sym_tol_lbl = tk.StringVar(value="0.12")
        ttk.Label(tol_row, textvariable=self.v_sym_tol_lbl, width=5).pack(side="left")

        btn_row = ttk.Frame(sym_box)
        btn_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Button(btn_row, text="Detect Symmetry", command=self.action_detect_symmetry).pack(side="left", padx=2)
        ttk.Button(btn_row, text="Symmetrize (Snap)", command=self.action_symmetrize).pack(side="left", padx=2)

        self.v_sym_detail = tk.StringVar(value="Point group: —")
        ttk.Label(sym_box, textvariable=self.v_sym_detail, wraplength=380).grid(row=2, column=0, columnspan=2, sticky="w")

        brk_box = ttk.LabelFrame(tab, text="Controlled Symmetry Breaking (e.g. Cs → C1)", padding=(8, 6))
        brk_box.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        row_b = ttk.Frame(brk_box)
        row_b.pack(fill="x")
        ttk.Label(row_b, text="Amplitude (Å):").pack(side="left", padx=(0, 4))
        self.v_break_amp = tk.StringVar(value="0.10")
        ttk.Entry(row_b, textvariable=self.v_break_amp, width=6).pack(side="left", padx=(0, 8))
        ttk.Button(row_b, text="Out-of-Plane", command=lambda: self.action_break_symmetry("out_of_plane")).pack(side="left", padx=2)
        ttk.Button(row_b, text="3D Nudge", command=lambda: self.action_break_symmetry("random_3d")).pack(side="left", padx=2)

        cl_box = ttk.LabelFrame(tab, text="Live Steric Clash Radar (click row to highlight)", padding=(6, 6))
        cl_box.grid(row=2, column=0, sticky="nsew")
        cl_box.columnconfigure(0, weight=1)
        cl_box.rowconfigure(0, weight=1)
        self.clash_tree = ttk.Treeview(cl_box, columns=("pair", "dist", "min_ok"), show="headings", height=10)
        for c, h, w in (("pair", "Atom Pair", 140), ("dist", "Distance (Å)", 100), ("min_ok", "Min OK (Å)", 100)):
            self.clash_tree.heading(c, text=h)
            self.clash_tree.column(c, width=w, anchor="center")
        ysb = ttk.Scrollbar(cl_box, orient="vertical", command=self.clash_tree.yview)
        self.clash_tree.configure(yscrollcommand=ysb.set)
        self.clash_tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        self.clash_tree.bind("<<TreeviewSelect>>", self._on_clash_row_select)

    # ---- Tab 3: Compare & TS ----
    def _build_tab_compare(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="Compare & TS")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)

        top = ttk.LabelFrame(tab, text="Overlay & Diff (e.g., S₀ vs S₁)", padding=(8, 6))
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        r1 = ttk.Frame(top)
        r1.pack(fill="x", pady=(0, 4))
        ttk.Button(r1, text="Load Structure B (Local/SSH)…", command=self.action_load_struct_b).pack(side="left", padx=(0, 4))
        ttk.Button(r1, text="Clear Overlay", command=self.action_clear_struct_b).pack(side="left", padx=2)
        self.v_diff_summary = tk.StringVar(value="No Structure B loaded.")
        ttk.Label(top, textvariable=self.v_diff_summary, wraplength=380).pack(anchor="w")

        ts_box = ttk.LabelFrame(tab, text="TS Guess Interpolator (A → B)", padding=(8, 6))
        ts_box.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ts_box.columnconfigure(1, weight=1)
        ttk.Label(ts_box, text="t:").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.v_ts_t = tk.DoubleVar(value=0.5)
        ttk.Scale(ts_box, variable=self.v_ts_t, from_=0.0, to=1.0, command=self._on_ts_slide).grid(row=0, column=1, sticky="ew", padx=4)
        self.v_ts_lbl = tk.StringVar(value="0.50")
        ttk.Label(ts_box, textvariable=self.v_ts_lbl, width=5).grid(row=0, column=2)
        ts_btns = ttk.Frame(ts_box)
        ts_btns.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Button(ts_btns, text="Preview Frame", command=self.action_ts_preview).pack(side="left", padx=2)
        ttk.Button(ts_btns, text="Apply to Editor", command=self.action_ts_apply).pack(side="left", padx=2)
        ttk.Button(ts_btns, text="Export Path (15 frames)…", command=self.action_ts_export).pack(side="left", padx=2)

        bd_box = ttk.LabelFrame(tab, text="Largest Bond-Length Changes (Δ = B − A)", padding=(6, 6))
        bd_box.grid(row=2, column=0, sticky="nsew")
        bd_box.columnconfigure(0, weight=1)
        bd_box.rowconfigure(0, weight=1)
        self.diff_tree = ttk.Treeview(bd_box, columns=("bond", "a", "b", "d"), show="headings", height=10)
        for c, h, w in (("bond", "Bond", 110), ("a", "A (Å)", 80), ("b", "B (Å)", 80), ("d", "Δ (Å)", 80)):
            self.diff_tree.heading(c, text=h)
            self.diff_tree.column(c, width=w, anchor="center")
        ysb = ttk.Scrollbar(bd_box, orient="vertical", command=self.diff_tree.yview)
        self.diff_tree.configure(yscrollcommand=ysb.set)
        self.diff_tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")

    # ---- Tab 4: R-Group Batch ----
    def _build_tab_rgroup(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="R-Group Batch")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        tab.rowconfigure(3, weight=1)

        top = ttk.Frame(tab)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.v_rg_target = tk.StringVar(value="Attachment atom: select 1 atom (e.g. H) in 3D")
        ttk.Label(top, textvariable=self.v_rg_target, font=("TkDefaultFont", 9, "bold")).pack(side="left")
        ttk.Button(top, text="Electronic Preset", command=self._select_electronic_preset).pack(side="right", padx=2)
        ttk.Button(top, text="Clear", command=self._clear_rgroup_checks).pack(side="right", padx=2)

        chk_wrap = ttk.LabelFrame(tab, text="Select Substituents", padding=(4, 4))
        chk_wrap.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        chk_wrap.columnconfigure(0, weight=1)
        chk_wrap.rowconfigure(0, weight=1)
        sc = tk.Canvas(chk_wrap, height=160, highlightthickness=0)
        sb = ttk.Scrollbar(chk_wrap, orient="vertical", command=sc.yview)
        inner = ttk.Frame(sc)
        inner.bind("<Configure>", lambda _e: sc.configure(scrollregion=sc.bbox("all")))
        sc.create_window((0, 0), window=inner, anchor="nw")
        sc.configure(yscrollcommand=sb.set)
        sc.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self._rgroup_canvas = sc
        for idx, fname in enumerate(eng.FRAGMENTS.keys()):
            v = tk.BooleanVar(value=(fname in _ELECTRONIC_PRESET))
            self._rgroup_vars[fname] = v
            ttk.Checkbutton(inner, text=fname, variable=v).grid(row=idx // 2, column=idx % 2, sticky="w", padx=4, pady=1)

        ctrl = ttk.Frame(tab)
        ctrl.grid(row=2, column=0, sticky="ew", pady=4)
        self.v_rg_clean = tk.BooleanVar(value=True)
        ttk.Checkbutton(ctrl, text="Auto Quick-Clean each", variable=self.v_rg_clean).pack(side="left")
        ttk.Button(ctrl, text="Generate Preview List", command=self.action_generate_rgroups).pack(side="left", padx=6)
        ttk.Button(ctrl, text="Export All…", command=self.action_export_rgroups).pack(side="right", padx=2)

        prev_box = ttk.LabelFrame(tab, text="Generated Variants (click to preview in 3D)", padding=(6, 4))
        prev_box.grid(row=3, column=0, sticky="nsew")
        prev_box.columnconfigure(0, weight=1)
        prev_box.rowconfigure(0, weight=1)
        self.rg_tree = ttk.Treeview(prev_box, columns=("name", "formula", "nat"), show="headings", height=7)
        for c, h, w in (("name", "Variant", 140), ("formula", "Formula", 110), ("nat", "Atoms", 60)):
            self.rg_tree.heading(c, text=h)
            self.rg_tree.column(c, width=w, anchor="center")
        ysb = ttk.Scrollbar(prev_box, orient="vertical", command=self.rg_tree.yview)
        self.rg_tree.configure(yscrollcommand=ysb.set)
        self.rg_tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        self.rg_tree.bind("<<TreeviewSelect>>", self._on_rgroup_preview)

    # ---- Tab 5: Live Text ----
    def _build_tab_live_text(self):
        tab = ttk.Frame(self.nb, padding=8)
        self.nb.add(tab, text="Live Text")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        tbar = ttk.Frame(tab)
        tbar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(tbar, text="Format:").pack(side="left", padx=(0, 4))
        self.v_text_fmt = tk.StringVar(value="XYZ (Å)")
        cb = ttk.Combobox(
            tbar,
            textvariable=self.v_text_fmt,
            values=["XYZ (Å)", "TURBOMOLE $coord (Bohr)", "ORCA * xyz"],
            state="readonly",
            width=24,
        )
        cb.pack(side="left", padx=(0, 6))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_live_text())
        ttk.Button(tbar, text="Apply Text → 3D", command=self.action_apply_live_text).pack(side="left", padx=2)
        ttk.Button(tbar, text="Copy All", command=self._copy_live_text).pack(side="right", padx=2)

        wrap = ttk.Frame(tab)
        wrap.grid(row=1, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.live_text = tk.Text(wrap, wrap="none", font=("DejaVu Sans Mono", 9), undo=True)
        ysb = ttk.Scrollbar(wrap, orient="vertical", command=self.live_text.yview)
        xsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.live_text.xview)
        self.live_text.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.live_text.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")

    # ------------------------------------------------------------------
    # Shortcuts, Undo/Redo, & Core State Sync
    # ------------------------------------------------------------------

    def _bind_shortcuts(self):
        if self._shortcuts_bound:
            return
        self._shortcuts_bound = True
        top = self.main_frame.winfo_toplevel()
        for seq, fn in (
            ("<Control-z>", self._shortcut_undo),
            ("<Control-y>", self._shortcut_redo),
            ("<Control-Shift-Z>", self._shortcut_redo),
            ("<Control-v>", self._shortcut_paste),
            ("<Control-a>", self._shortcut_select_all),
            ("<Escape>", self._shortcut_escape),
            ("<Delete>", self._shortcut_delete),
            ("<BackSpace>", self._shortcut_delete),
            ("<Key-t>", self._shortcut_type_group),
            ("<Key-T>", self._shortcut_type_group),
            ("<Key-1>", lambda _e: self._shortcut_mode("orbit")),
            ("<Key-2>", lambda _e: self._shortcut_mode("box_select")),
            ("<Key-3>", lambda _e: self._shortcut_mode("move")),
            ("<Key-4>", lambda _e: self._shortcut_mode("rotate_group")),
            ("<Key-5>", lambda _e: self._shortcut_mode("stretch")),
            ("<Key-6>", lambda _e: self._shortcut_mode("build")),
        ):
            try:
                top.bind(seq, fn, add="+")
            except Exception:
                pass

    def _is_text_focus(self) -> bool:
        try:
            w = self.main_frame.focus_get()
            if w is None:
                return False
            cls = w.winfo_class()
            if cls in ("Text", "Entry", "TEntry", "Spinbox", "TSpinbox"):
                return True
            if w is getattr(self.dock_terminal, "text", None):
                return True
        except Exception:
            pass
        return False

    def _shortcut_undo(self, _ev=None):
        if self.is_active and not self._is_text_focus():
            self.undo()

    def _shortcut_redo(self, _ev=None):
        if self.is_active and not self._is_text_focus():
            self.redo()

    def _shortcut_paste(self, _ev=None):
        if self.is_active and not self._is_text_focus():
            self.action_paste_chemdraw()

    def _shortcut_type_group(self, _ev=None):
        if self.is_active and not self._is_text_focus():
            self._open_inline_3d_for_selection()

    def _shortcut_select_all(self, _ev=None):
        if self.is_active and not self._is_text_focus():
            self.action_select_all()

    def _shortcut_escape(self, _ev=None):
        if not self.is_active:
            return
        if self._inline_3d_popup is not None or self._inline_2d_popup is not None:
            self._dismiss_inline_3d_popup()
            self._dismiss_inline_2d_popup()
            return
        if self._expanded:
            self.toggle_expand()
        elif not self._is_text_focus():
            self.action_clear_selection()

    def _shortcut_delete(self, _ev=None):
        if self.is_active and not self._is_text_focus() and self._ordered_selection():
            self.action_delete_selected()

    def _shortcut_mode(self, mode: str):
        if self.is_active and not self._is_text_focus():
            self._set_mouse_mode(mode)

    def _snapshot(self):
        return (
            list(self.atoms),
            list(self.bonds) if self.custom_bonds_active else None,
            dict(self.bond_order) if self.custom_bonds_active else None,
            bool(self.custom_bonds_active),
            self._library_mol,
            self._source(),
        )

    def _source(self) -> tuple:
        return self.current_path, self.remote_origin, self._save_here, self._built_from

    def _forget_file(self):
        """The structure on screen no longer comes from the opened file, so Save must ask for a name."""
        self.current_path = ""
        self.remote_origin = None
        self._save_here = False
        self._built_from = None

    def _push_undo(self):
        self._undo_stack.append(self._snapshot())
        if len(self._undo_stack) > _MAX_UNDO:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._update_undo_buttons()

    def _apply_snapshot(self, snap):
        atoms, cb, cbo, active, self._library_mol, source = snap
        self.current_path, self.remote_origin, self._save_here, self._built_from = source
        if [a[0] for a in atoms] != [a[0] for a in self.atoms]:
            self.viewer.measures = []
        self.atoms = list(atoms)
        self.custom_bonds_active = bool(active and cb is not None)
        if self.custom_bonds_active:
            self.bonds = list(cb)
            self.bond_order = dict(cbo or {})
        else:
            self.bonds, self.bond_order = eng.infer_bonds(self.atoms)
        self.dirty = True
        self._refresh_all()

    def undo(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self._apply_snapshot(self._undo_stack.pop())
        self._update_undo_buttons()
        self.v_feedback.set("Undid last edit.")

    def redo(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self._apply_snapshot(self._redo_stack.pop())
        self._update_undo_buttons()
        self.v_feedback.set("Redid edit.")

    def _update_undo_buttons(self):
        try:
            self.btn_undo.configure(state="normal" if self._undo_stack else "disabled")
            self.btn_redo.configure(state="normal" if self._redo_stack else "disabled")
        except tk.TclError:
            pass

    def _freeze_bonds(self):
        """From now on bonds change only when the user changes them, not because atoms move apart."""
        self.bonds = [mol_build.edge(*b) for b in self.bonds]
        self.bond_order = {mol_build.edge(*b): o for b, o in self.bond_order.items()}
        self.custom_bonds_active = True
        self.viewer.custom_bonds = list(self.bonds)
        self.viewer.custom_bond_order = dict(self.bond_order)

    def _set_structure(self, structure: mol_build.Structure, feedback: str = "", select: Optional[Sequence[int]] = None):
        """Show an edited structure as one undo step. Selection and kept labels follow their atoms."""
        old = list(self.atoms)
        if old:
            self._push_undo()
        self.atoms, self.bonds, self.bond_order = list(structure[0]), list(structure[1]), dict(structure[2])
        where = mol_build.same_places(old, self.atoms)
        if len(old) == len(self.atoms) and all(i == j for i, j in where.items()):
            where = {i: i for i in range(len(old))}  # some atoms moved, none came or went
        self.viewer.measures = [[where[i] for i in m] for m in self.viewer.measures if all(i in where for i in m)]
        keep = select if select is not None else [where[i] for i in self._ordered_selection() if i in where]
        self.viewer.selected_order = list(keep)
        self.viewer.selected = set(keep)
        self._freeze_bonds()
        self.dirty = True
        if feedback:
            self.v_feedback.set(feedback)
        self._refresh_all()

    def _set_atoms(
        self,
        new_atoms: Sequence[eng.AtomRow],
        *,
        push_undo: bool = True,
        reset_custom_bonds: bool = True,
        feedback: str = "",
    ):
        if push_undo and self.atoms:
            self._push_undo()
        if [a[0] for a in new_atoms] != [a[0] for a in self.atoms]:
            self.viewer.measures = []
        self.atoms = list(new_atoms)
        if reset_custom_bonds:
            self.custom_bonds_active = False
            self.bonds, self.bond_order = eng.infer_bonds(self.atoms)
        else:
            n = len(self.atoms)
            self.bonds = [(i, j) for i, j in self.bonds if 0 <= i < n and 0 <= j < n and i != j]
            self.bond_order = {e: o for e, o in self.bond_order.items() if e in set(self.bonds)}
        self.dirty = True
        if feedback:
            self.v_feedback.set(feedback)
        self._refresh_all()

    def _set_new_molecule(self, atoms: Sequence[eng.AtomRow], feedback: str = "", sketch: Optional[ske.Sketch2D] = None):
        """Another structure takes the place of the present one, as one undo step."""
        self._set_atoms(atoms, push_undo=True, feedback=feedback)
        if sketch is None or sketch is not self._built_from:  # not just a change in the same drawing
            self._forget_file()
            self._built_from = sketch
        self._update_path_badge()

    def _refresh_all(self, *, update_text: bool = True, update_pg: bool = True):
        # 1) Viewer geometry + bonds + clashes
        self.viewer.rows = list(self.atoms)
        if self.custom_bonds_active:
            self.viewer.custom_bonds = list(self.bonds)
            self.viewer.custom_bond_order = dict(self.bond_order)
        else:
            self.viewer.custom_bonds = None
            self.viewer.custom_bond_order = None
        self.viewer._prepare_geometry()
        if not self.custom_bonds_active:
            self.bonds = list(self.viewer.bonds)
            self.bond_order = dict(self.viewer.bond_order)

        # 2) Clash Radar
        self._clashes = eng.detect_clashes(self.atoms, self.bonds)
        self.viewer.clashes = [(i, j, d) for i, j, d, _m in self._clashes]
        self.viewer.show_clashes = bool(self.v_show_clashes.get())

        # 3) Ghost overlay (if Structure B loaded and atom count matches)
        self._update_ghost_coords()
        self.viewer.request_draw(force=True)

        # 4) Badges
        formula = eng.formula_string(self.atoms) if self.atoms else ""
        self.v_formula.set(f"{formula}  ({len(self.atoms)} atoms)" if self.atoms else "Empty (0 atoms)")
        n_cl = len(self._clashes)
        dark = self.ctx.get("mode") == "dark"
        self.v_clash_badge.set("0 clashes" if n_cl == 0 else f"⚠ {n_cl} clash{'es' if n_cl != 1 else ''}!")
        self.clash_lbl.configure(
            foreground=("#4ade80" if dark else "#15803d") if n_cl == 0 else ("#f87171" if dark else "#dc2626")
        )
        if update_pg:
            self._refresh_symmetry()
        else:
            self.symmetry_bar.hide()
        self._update_path_badge()
        self._refresh_clash_tree()
        self._refresh_selection_ui()
        if update_text:
            self._sync_live_text()
        self._update_undo_buttons()

    def _update_path_badge(self):
        mark = " *" if self.dirty else ""
        if self.remote_origin:
            hname, rpath = self.remote_origin
            self.v_path_badge.set(f"SSH {hname}:{rpath}{mark}")
        elif self.current_path:
            self.v_path_badge.set(f"{self.current_path}{mark}")
        elif self._library_mol is not None and self._library_shown(self._library_mol):
            self.v_path_badge.set(f"Library: {self._library_mol.title}")
        else:
            self.v_path_badge.set(f"Unsaved{mark}")

    def _refresh_symmetry(self):
        """Point group of the structure on screen, and its elements in the 3D view if they are wanted."""
        if not self.atoms:
            self._last_pg = "—"
            self.v_pg_badge.set("PG: —")
            self.v_sym_detail.set("Point group: —")
            self.symmetry_bar.hide()
            self.symmetry_bar.grid_remove()
            return
        skip = None
        if self._library_mol is not None and self._library_shown(self._library_mol):
            skip = "without H" in self._library_mol.group
        symmetry, no_h = analyse(self.atoms, float(self.v_sym_tol.get()), skip)
        note = "(without H)" if no_h else ""
        self._last_pg = symmetry.point_group
        self.v_pg_badge.set(f"PG: {self._last_pg} {note}".rstrip())
        kinds = ", ".join(f"{len(e)} {name}" if len(e) > 1 else name for name, e in symmetry.groups().items())
        self.v_sym_detail.set(f"Point group: {self._last_pg} {note}\nSymmetry elements: {kinds or 'none'}")
        if self.v_show_symmetry.get():
            self.symmetry_bar.show(symmetry, note)
            self.symmetry_bar.grid(row=5, column=0, sticky="ew")
        else:
            self.symmetry_bar.hide()
            self.symmetry_bar.grid_remove()
            self.viewer.request_draw(force=True)

    def toggle_expand(self):
        """Give the 3D view the whole page, or bring the tools back."""
        self._expanded = not self._expanded
        app = getattr(self.main_frame.winfo_toplevel(), "_orca_app", None)
        sidebar, page = getattr(app, "sidebar", None), getattr(app, "page", None)
        if self._expanded:
            self.top_bar.grid_remove()
            self.status_strip.grid_remove()
            if self._panes_before is None:
                self._panes_before = (self.main_paned.sashpos(0), max(1, self.main_paned.winfo_width()))
            self.main_paned.forget(self.inspector)
            if sidebar is not None:
                self._sidebar_was_compact = bool(sidebar.compact)
                sidebar.set_compact(True)
            if page is not None:  # without the tools the page also fits in a small window
                self._page_minimum = (page.min_width, page.min_height)
                page.set_minimum(420, 300)
        else:
            self.top_bar.grid()
            self.status_strip.grid()
            self.main_paned.add(self.inspector, weight=2)
            if sidebar is not None:
                sidebar.set_compact(self._sidebar_was_compact)
            if page is not None:
                page.set_minimum(*self._page_minimum)
            self.main_paned.after(40, self._restore_sash)
        self.btn_expand.configure(text="Close big view" if self._expanded else "Expand")

    def _first_split(self, _event=None, tries: int = 20):
        """Start with a little more than half of the width for the 3D view."""
        self.main_paned.unbind("<Map>")
        width = self.main_paned.winfo_width()
        if width > 300 and not self._expanded:
            self.main_paned.sashpos(0, round(0.56 * width))
        elif tries:
            self.main_paned.after(30, self._first_split, None, tries - 1)

    def _restore_sash(self, tries: int = 10):
        """Give the 3D view its old width, once the page itself is as wide as before."""
        if self._expanded or self._panes_before is None:
            return
        position, total = self._panes_before
        width = self.main_paned.winfo_width()
        if not self.main_paned.winfo_ismapped():  # the user went to another section
            self.main_paned.after(300, self._restore_sash)
        elif width != total and tries:  # still changing, or the window has a new size
            self.main_paned.after(40, self._restore_sash, tries - 1)
        else:
            self.main_paned.sashpos(0, round(position * width / total))
            self._panes_before = None

    def deactivate(self):
        if self._expanded:
            self.toggle_expand()
        super().deactivate()

    def _refresh_clash_tree(self):
        for iid in self.clash_tree.get_children():
            self.clash_tree.delete(iid)
        for idx, (i, j, d, min_ok) in enumerate(self._clashes):
            e1 = eng.cap_elem(self.atoms[i][0])
            e2 = eng.cap_elem(self.atoms[j][0])
            self.clash_tree.insert("", "end", iid=f"c_{i}_{j}_{idx}", values=(f"{e1}{i + 1} – {e2}{j + 1}", f"{d:.3f}", f"{min_ok:.3f}"))

    def _on_clash_row_select(self, _ev=None):
        sel = self.clash_tree.selection()
        if not sel:
            return
        parts = sel[0].split("_")
        if len(parts) >= 3:
            try:
                i, j = int(parts[1]), int(parts[2])
                self.viewer.set_selected_indices([i, j])
            except ValueError:
                pass

    def _sync_viewer_flags(self):
        self.viewer.show_labels = bool(self.v_show_labels.get())
        self.viewer.show_numbers = bool(self.v_show_numbers.get())
        self.viewer.show_clashes = bool(self.v_show_clashes.get())
        self.viewer.show_ghost = bool(self.v_show_ghost.get())
        self.viewer.request_draw(force=True)

    # ------------------------------------------------------------------
    # Selection & Adaptive Internal Coordinate Controls
    # ------------------------------------------------------------------

    def _ordered_selection(self) -> List[int]:
        return [i for i in self.viewer.selected_order if 0 <= i < len(self.atoms)]

    def _on_viewer_selection(self, _idxs):
        order = self.viewer.selected_order
        if self.viewer.picked_by_box and 3 <= len(order) <= 4:
            self.viewer.selected_order = mol_build.bonded_order(order, self.bonds)
        self._refresh_selection_ui()

    def _refresh_selection_ui(self):
        sel = self._ordered_selection()
        if len(sel) == 1:
            self.v_rg_target.set(f"Attachment atom: {self.atoms[sel[0]][0]}{sel[0] + 1}")
            self._rgroup_target_idx = sel[0]
        elif len(sel) > 4:
            self.v_rg_target.set(f"Attachment atom: select 1 atom ({len(sel)} selected)")
        self.edit_bar.show(sel)

    def begin_value_drag(self):
        self._push_undo()
        self._freeze_bonds()
        self.viewer.lock_frame()

    def end_value_drag(self):
        self.viewer.unlock_frame()
        self._refresh_all()

    def set_value(self, value: float, *, live: bool = False):
        """Change the bond length, angle or dihedral of the 2, 3 or 4 selected atoms."""
        sel = self._ordered_selection()
        if not 2 <= len(sel) <= 4:
            return
        if len(sel) == 4:
            value = (value + 180.0) % 360.0 - 180.0
        if not live:
            self._push_undo()
            self._freeze_bonds()
        self.atoms = mol_build.set_value(self.atoms, self.bonds, sel, value, self.edit_bar.moves_for(len(sel)))
        self.dirty = True
        self._refresh_all(update_text=not live, update_pg=not live)

    def keep_label(self, on: bool):
        sel = self._ordered_selection()
        self.viewer.measures = [m for m in self.viewer.measures if m != sel] + ([sel] if on else [])
        self.viewer.request_draw(force=True)

    # ------------------------------------------------------------------
    # File I/O & Multi-Hop Remote SSH Save
    # ------------------------------------------------------------------

    def _load_template(self, name: str, *, push_undo: bool = True):
        tmpl = eng.TEMPLATES.get(name)
        if not tmpl:
            return
        self.frames = [(name, list(tmpl))]
        self.frame_idx = 0
        self.frame_bar.grid_remove()
        self._set_atoms(list(tmpl), push_undo=push_undo, feedback=f"Loaded template: {name}")
        self._forget_file()
        self._leave_library()
        self.dirty = False
        self._update_path_badge()

    def load_library_molecule(self, mol: Molecule):
        """Show a molecule from the Library tab, with the bonds stored for it."""
        # Browsing leaves one undo step, so Undo returns to the user's own structure.
        browsing = self._library_mol is not None and self.atoms == self._library_atoms
        if self.atoms and not browsing:
            self._push_undo()
        self._library_mol = mol
        self._library_atoms = list(mol.atoms)
        self.frames = [(mol.name, list(mol.atoms))]
        self.frame_idx = 0
        self._forget_file()
        self.frame_bar.grid_remove()
        self.viewer.selected.clear()
        self.viewer.selected_order.clear()
        self.viewer.measures = []
        self.atoms = list(mol.atoms)
        self.custom_bonds_active = True
        self.bonds = [(i, j) for i, j, _order in mol.bonds]
        self.bond_order = {(i, j): order for i, j, order in mol.bonds}
        self.dirty = False
        self.v_feedback.set(f"Loaded {mol.title} from the library.")
        self._refresh_all()

    def toggle_library(self):
        if self.library_box.winfo_manager():
            self.close_library()
        else:
            self.show_library()

    def show_library(self, category: str = ""):
        """Open the library in place of the tabs, ready for a search."""
        self.nb.grid_remove()
        self.library_box.grid(row=0, column=0, sticky="nsew")
        self.btn_library.configure(text="Close Library")
        self.library.open_search(category)

    def close_library(self):
        """Bring the 2D drawing and the other tabs back."""
        self.library_box.grid_forget()
        self.nb.grid()
        self.btn_library.configure(text="Library")
        mol = self._library_mol
        drawable = mol is not None and self._library_shown(mol) and not mol.is_crystal and len(self.atoms) <= 80
        if drawable and self._sketch_is_copy(self.sketch) and not any(mol_build.is_metal(a[0]) for a in self.atoms):
            self.action_3d_to_2d()
            self._copied_sketch = self.sketch

    def _sketch_is_copy(self, sketch) -> bool:
        """Whether the 2D drawing may be replaced: it is empty, or was made from the 3D structure."""
        return not sketch.nodes or sketch is self._copied_sketch

    def _leave_library(self):
        """A file, template or text has replaced what the Library tab loaded."""
        self._library_mol = None
        self._library_atoms = []
        self.library.forget_current()

    def _library_shown(self, mol: Molecule) -> bool:
        return self._library_mol is mol and self.atoms == self._library_atoms

    def _library_state(self) -> Optional[Molecule]:
        """The library molecule on screen, as long as its atoms have not been changed."""
        mol = self._library_mol
        if mol is None or [a[0] for a in self.atoms] != [a[0] for a in mol.atoms]:
            return None
        return mol

    def open_file_dialog(self):
        path = filedialog.askopenfilename(
            parent=self.main_frame,
            title="Open Molecular Structure or ChemDraw File (Local or SSH)",
            filetypes=[
                ("ChemDraw & Quantum Chemistry", ("*.cdxml", "*.cdx", "*.xyz", "coord", "*.inp", "*.out", "*.gjf", "*.com", "*.log", "*.mol", "*.sdf", "*.cif", "*.pdb")),
                ("ChemDraw XML / CDX", ("*.cdxml", "*.cdx")),
                ("XYZ", "*.xyz"),
                ("TURBOMOLE coord", "*coord*"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self.load_path(path)

    def load_path(self, path: str) -> bool:
        try:
            frames, fmt = eng.load_structure_file(path)
        except Exception as exc:
            messagebox.showerror("Open Structure", str(exc), parent=self.main_frame)
            return False
        self.frames = frames
        self.frame_idx = len(frames) - 1 if fmt in ("orca_out", "gaussian_log") else 0
        self.viewer.selected.clear()
        self.viewer.selected_order.clear()
        self._set_atoms(frames[self.frame_idx][1], push_undo=True, feedback=f"Loaded {os.path.basename(path)} ({fmt})")
        self.current_path = path
        self._built_from = None
        self.current_fmt = fmt
        # Only files that hold nothing but this one geometry are written back. Save would otherwise replace
        # an output, a complete input or a list of structures by a few coordinates.
        is_coord = os.path.basename(path).lower().startswith("coord")
        self._save_here = len(frames) == 1 and ((fmt == "xyz" and not is_coord and not path.lower().endswith(".inp"))
                                                or (fmt == "coord" and is_coord))
        try:
            self.remote_origin = skm.get_remote_file_manager().origin_for(path)
        except Exception:
            self.remote_origin = None
        self._leave_library()
        if fmt in ("cdxml", "cdx"):
            try:
                p_obj = Path(path)
                sk = ske.parse_cdx(p_obj.read_bytes()) if fmt == "cdx" else ske.parse_cdxml(p_obj.read_text(encoding="utf-8", errors="replace"))
                self.sketch = sk
                self._fit_sketch_view()
            except Exception:
                pass
        elif fmt == "mol":
            try:
                self.sketch = ske.parse_mol_to_sketch2d(Path(path).read_text(encoding="utf-8", errors="replace"))
                self._fit_sketch_view()
            except Exception:
                pass
        self.dirty = False
        self._update_path_badge()

        if len(frames) > 1:
            self._suppress_frame_slider = True
            try:
                self.frame_scale.configure(from_=0, to=len(frames) - 1)
                self.v_frame_pos.set(self.frame_idx)
                self.v_frame_lbl.set(f"Frame {self.frame_idx + 1}/{len(frames)}")
            finally:
                self._suppress_frame_slider = False
            self.frame_bar.grid(row=4, column=0, sticky="ew")
        else:
            self.frame_bar.grid_remove()
        return True

    def _on_frame_slide(self, val_str: str):
        if self._suppress_frame_slider or not self.frames:
            return
        idx = max(0, min(len(self.frames) - 1, int(round(float(val_str)))))
        if idx == self.frame_idx:
            return
        self.frame_idx = idx
        self.v_frame_lbl.set(f"Frame {idx + 1}/{len(self.frames)}")
        self._set_atoms(self.frames[idx][1], push_undo=False)

    def _format_for_path(self, path: str) -> str:
        low = os.path.basename(path).lower()
        if low == "coord" or low.startswith("coord"):
            return eng.format_turbomole_coord(self.atoms)
        mol = self._library_state()
        if low.endswith(".inp"):
            if mol is not None:
                return eng.format_orca_xyz_block(self.atoms, mol.charge, mol.multiplicity)
            return eng.format_orca_xyz_block(self.atoms)
        if mol is not None:
            return eng.format_xyz(self.atoms, f"{mol.name} charge={mol.charge} mult={mol.multiplicity} (AutoChemy library)")
        return eng.format_xyz(self.atoms)

    def save_current(self):
        if not self.atoms:
            return
        if not self.current_path or not self._save_here:
            self.save_as_dialog()
            return
        content = self._format_for_path(self.current_path)
        try:
            safe_store.write_text(self.current_path, content)
        except OSError as exc:
            messagebox.showerror("Save Error", str(exc), parent=self.main_frame)
            return
        if self.remote_origin is not None:
            self._upload_to_remote(self.remote_origin[0], self.remote_origin[1], content.encode("utf-8"))
        else:
            self.dirty = False
            self._update_path_badge()
            self.v_feedback.set(f"Saved {os.path.basename(self.current_path)}")

    def save_as_dialog(self):
        if not self.atoms:
            return
        default_name = f"{eng.formula_string(self.atoms)}.xyz"
        path = filedialog.asksaveasfilename(
            parent=self.main_frame,
            title="Save Structure As (.xyz, coord, or .inp)",
            defaultextension=".xyz",
            initialfile=default_name,
            filetypes=[("XYZ geometry", "*.xyz"), ("TURBOMOLE coord", "*"), ("ORCA xyz block", "*.inp"), ("All files", "*.*")],
        )
        if not path:
            return
        content = self._format_for_path(path)
        try:
            safe_store.write_text(path, content)
        except OSError as exc:
            messagebox.showerror("Save Error", str(exc), parent=self.main_frame)
            return
        # Undo within this structure stays with the new file, not with the one it was opened from
        old, new = self._source(), (path, None, True, self._built_from)
        for stack in (self._undo_stack, self._redo_stack):
            stack[:] = [(*snap[:-1], new) if snap[-1] == old and old[0] else snap for snap in stack]
        self.current_path, self.remote_origin, self._save_here, _drawing = new
        self.dirty = False
        self._update_path_badge()
        self.v_feedback.set(f"Saved {os.path.basename(path)}")

    def _upload_to_remote(self, host_name: str, remote_path: str, data: bytes):
        if self._upload_busy:
            return
        store = skm.get_ssh_store()
        entry = next((h for h in store.all_hosts() if h.name == host_name), None)
        if entry is None:
            messagebox.showwarning("Remote Save", f"Saved locally, but SSH host '{host_name}' was not found.", parent=self.main_frame)
            return
        self._upload_busy = True
        self.v_feedback.set(f"Uploading to {host_name}:{remote_path} (creating .bak backup)…")
        pool = skm.get_ssh_pool()

        def _worker():
            err = None
            try:
                def _op(conn):
                    exp = conn.expand(remote_path)
                    # Automatic backup of existing remote file before overwriting
                    bak = f"{exp}.bak"
                    try:
                        conn.run(f"[ -f {shlex.quote(exp)} ] && cp -f {shlex.quote(exp)} {shlex.quote(bak)} || true", timeout=15)
                    except Exception:
                        pass
                    conn.put_bytes(exp, data)
                    return exp

                pool.run_with_reconnect(entry.to_cluster_profile(), _op, connect_timeout=10.0)
            except Exception as exc:
                err = exc

            def _done():
                self._upload_busy = False
                if err is not None:
                    self.v_feedback.set(f"Remote upload failed: {err}")
                    messagebox.showerror("Remote Save Failed", f"Local copy saved, remote upload failed:\n{err}", parent=self.main_frame)
                else:
                    self.dirty = False
                    self._update_path_badge()
                    self.v_feedback.set(f"Saved & backed up to {host_name}:{remote_path}")

            try:
                self.main_frame.after(0, _done)
            except tk.TclError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Atom, Bond, Fragment, Cleanup & Transform Actions
    # ------------------------------------------------------------------

    def _hydrogens(self) -> bool:
        return bool(self.edit_bar.v_hydrogens.get())

    def change_element(self, symbol: str):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select 1 or more atoms first.")
            return
        new = mol_build.change_element(self.atoms, self.bonds, self.bond_order, sel, symbol, self._hydrogens())
        self._set_structure(new, f"Changed {len(sel)} atom(s) to {symbol}.",
                            select=self._find_again([self.atoms[i] for i in sel], new[0]))

    @staticmethod
    def _find_again(rows: Sequence[eng.AtomRow], atoms: Sequence[eng.AtomRow]) -> List[int]:
        """Numbers of these atoms after an edit that may have moved or renumbered them."""
        places = eng.coords_array(atoms)
        found = [int(np.argmin(np.linalg.norm(places - np.array(a[1:4]), axis=1))) for a in rows]
        return found if len(set(found)) == len(found) else []

    def add_atom(self, symbol: str):
        sel = self._ordered_selection()
        anchor = sel[-1] if sel else len(self.atoms) - 1 if self.atoms else None
        new, index = mol_build.add_atom(self.atoms, self.bonds, self.bond_order, anchor, symbol, self._hydrogens())
        self._set_structure(new, f"Added {symbol}.", select=[index])

    def add_group(self, name: str):
        self.v_frag.set(name)
        self.action_attach_fragment()

    def set_bond_kind(self, kind: int):
        """Single, double, triple or no bond between the 2 selected atoms."""
        sel = self._ordered_selection()
        if len(sel) != 2:
            return
        old = [self.atoms[i] for i in sel]  # their numbers may change with the hydrogens
        new = mol_build.set_bond(self.atoms, self.bonds, self.bond_order, *sel, kind, self._hydrogens())
        text = {0: "Removed the bond.", 1: "Single bond.", 2: "Double bond.", 3: "Triple bond."}[kind]
        self._set_structure(new, text, select=self._find_again(old, new[0]))

    def action_guess_bonds(self):
        if self.atoms:
            self._set_atoms(self.atoms, feedback="Bonds worked out again from the distances.")

    # ---- Build mode and the right-click menu ----

    def _on_build(self, kind: str, info: dict):
        symbol, hydrogens = self.edit_bar.v_element.get(), self._hydrogens()
        parts = (self.atoms, self.bonds, self.bond_order)
        start, atom, bond = info["start"], info["atom"], info["bond"]
        right, up, _forward = (np.array(v) for v in self.viewer.camera_basis())
        if kind == "drag" and start is not None:
            if atom == start:
                return
            if atom is not None:
                now = self.bond_order.get(mol_build.edge(start, atom), 0)
                self._set_structure(mol_build.set_bond(*parts, start, atom, now % 3 + 1, hydrogens), "Changed the bond.", select=[])
                return
            x, y, _z = self.viewer.last[start]
            way = (info["x"] - x) * right - (info["y"] - y) * up
            new, _index = mol_build.add_atom(*parts, start, symbol, hydrogens, way / max(1e-9, float(np.linalg.norm(way))))
            self._set_structure(new, f"Added {symbol}.", select=[])
        elif kind == "drag":
            return
        elif atom is not None:
            if eng.cap_elem(self.atoms[atom][0]) == symbol:
                self.v_feedback.set(f"This is already {symbol}. Drag from it to add another atom.")
                return
            self._set_structure(mol_build.change_element(*parts, [atom], symbol, hydrogens), f"Changed to {symbol}.", select=[])
        elif bond is not None:
            now = self.bond_order.get(mol_build.edge(*bond), 1)
            self._set_structure(mol_build.set_bond(*parts, *bond, now % 3 + 1, hydrogens), "Changed the bond.", select=[])
        else:
            canvas, scale = self.viewer.canvas, self.viewer.angstroms_per_pixel()
            place = np.array(self.viewer._center) if self.atoms else np.zeros(3)
            if self.atoms:
                place = place + ((info["x"] - canvas.winfo_width() / 2) * right - (info["y"] - canvas.winfo_height() / 2) * up) * scale
            new, _index = mol_build.add_atom(*parts, None, symbol, hydrogens, place=place)
            self._set_structure(new, f"Added {symbol}.", select=[])

    def _open_context_menu(self, x: int, y: int, atom: Optional[int], bond):
        menu = tk.Menu(self.viewer.canvas, tearoff=False)
        if bond is not None:
            self._select(list(bond))
            for kind, text in ((1, "Single bond"), (2, "Double bond"), (3, "Triple bond"), (0, "Remove bond")):
                menu.add_command(label=text, command=lambda k=kind: self.set_bond_kind(k))
        elif atom is not None:
            if atom not in self.viewer.selected:
                self._select([atom])
            elements = [*ELEMENTS, *MORE_ELEMENTS]
            for text, items, command, other in (("Change to", elements, self.change_element, True),
                                                ("Add atom", elements, self.add_atom, True),
                                                ("Add group", list(eng.FRAGMENTS), self.add_group, False)):
                sub = tk.Menu(menu, tearoff=False)
                self.edit_bar.fill_menu(sub, items, command, other)
                menu.add_cascade(label=text, menu=sub)
            menu.add_separator()
            menu.add_command(label="Select group", command=self.action_select_fragment)
            menu.add_command(label="Select molecule", command=self.action_select_connected)
            menu.add_separator()
            menu.add_command(label="Delete", command=self.action_delete_selected)
        else:
            menu.add_command(label="Select all", command=self.action_select_all)
            menu.add_command(label="Add hydrogens", command=self.action_add_hydrogens)
            menu.add_command(label="Clean up geometry", command=self.action_quick_clean)
            menu.add_command(label="Bonds from distances", command=self.action_guess_bonds)
            menu.add_separator()
            menu.add_command(label="Remove kept labels", command=self._remove_labels,
                             state="normal" if self.viewer.measures else "disabled")
            menu.add_command(label="Reset view", command=self.viewer.reset_view)
        self._context_menu = menu
        canvas = self.viewer.canvas
        try:
            menu.tk_popup(canvas.winfo_rootx() + x, canvas.winfo_rooty() + y)
        finally:
            menu.grab_release()

    def _select(self, atoms: List[int]):
        self.viewer.selected_order = list(atoms)
        self.viewer.set_selected_indices(atoms)

    def _remove_labels(self):
        self.viewer.measures = []
        self.edit_bar.show(self._ordered_selection())
        self.viewer.request_draw(force=True)

    def action_replace_element(self):
        self.change_element(eng.cap_elem(self.v_elem.get()))

    def action_add_bonded_atom(self):
        self.add_atom(eng.cap_elem(self.v_elem.get()))

    def action_clear_all(self):
        self._dismiss_inline_3d_popup()
        self._dismiss_inline_2d_popup()
        if self.atoms:
            self._push_undo()
        self.atoms = []
        self.bonds = []
        self.bond_order = {}
        self.custom_bonds_active = False
        self.frames = []
        self.frame_idx = 0
        self.frame_bar.grid_remove()
        self.viewer.selected.clear()
        self.viewer.selected_order.clear()
        self._forget_file()
        self.sketch = ske.Sketch2D()
        self._sketch_hover_node = None
        self._sketch_hover_bond = None
        self._draw_sketch_canvas()
        self.action_clear_struct_b()
        self.dirty = True
        self.v_feedback.set("Cleared all atoms (Ctrl+Z to undo).")
        self._refresh_all()

    # ------------------------------------------------------------------
    # Mouse Modes, Group Selection & Interactive 3D Drag Editing
    # ------------------------------------------------------------------

    def _set_mouse_mode(self, mode: str):
        if mode not in ("orbit", "box_select", "move", "rotate_group", "stretch", "build"):
            return
        self.v_mouse_mode.set(mode)
        self.viewer.set_interaction_mode(mode)
        labels = {
            "orbit": "Orbit mode: left-drag rotates, right-drag box-selects.",
            "box_select": "Box Select mode: drag to select a group (Shift adds).",
            "move": "Move Group mode: drag selected atoms (Shift+drag moves in depth).",
            "rotate_group": "Rotate Group mode: drag to rotate group (Shift+drag twists bridge bond).",
            "stretch": "Stretch Bond mode: drag to stretch/compress a bond or bridged group.",
            "build": "Build mode: click an atom to change it, drag from an atom to add one.",
        }
        self.v_feedback.set(labels.get(mode, ""))
        self.edit_bar.show(self._ordered_selection())

    def action_select_fragment(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select 1 atom (or 2 atoms across a bond) first.")
            return
        if len(sel) >= 2:
            frag, _is_ring = eng.downstream_fragment(len(self.atoms), self.bonds, sel[0], sel[1])
            self.viewer.set_selected_indices(sorted(frag))
            self.v_feedback.set(f"Selected fragment: {len(frag)} atom(s).")
            return
        i = sel[0]
        adj = eng.build_adjacency(len(self.atoms), self.bonds)
        if not adj[i]:
            self.viewer.set_selected_indices([i])
            self.v_feedback.set("Selected isolated atom.")
            return
        if len(adj[i]) == 1:
            frag, _ = eng.downstream_fragment(len(self.atoms), self.bonds, adj[i][0], i)
            self.viewer.set_selected_indices(sorted(frag))
            self.v_feedback.set(f"Selected fragment: {len(frag)} atom(s).")
            return
        # Pick smallest non-ring substituent on the clicked atom
        best = None
        for nb in adj[i]:
            fset, is_ring = eng.downstream_fragment(len(self.atoms), self.bonds, i, nb)
            if not is_ring and (best is None or len(fset) < len(best)):
                best = fset
        if best is not None:
            chosen = sorted(best | {i})
            self.viewer.set_selected_indices(chosen)
            self.v_feedback.set(f"Selected substituent group: {len(chosen)} atom(s).")
        else:
            comp = eng.connected_component(len(self.atoms), self.bonds, [i])
            self.viewer.set_selected_indices(sorted(comp))
            self.v_feedback.set(f"Ring atom: selected connected group ({len(comp)} atoms).")

    def action_select_connected(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select at least 1 atom first.")
            return
        comp = eng.connected_component(len(self.atoms), self.bonds, sel)
        self.viewer.set_selected_indices(sorted(comp))
        self.v_feedback.set(f"Selected connected molecule: {len(comp)} atom(s).")

    def action_expand_selection(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select at least 1 atom first.")
            return
        exp = eng.expand_selection(len(self.atoms), self.bonds, sel)
        self.viewer.set_selected_indices(sorted(exp))
        self.v_feedback.set(f"Expanded selection to {len(exp)} atom(s).")

    def action_select_same_element(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select an atom first to match its element.")
            return
        elems = {eng.cap_elem(self.atoms[i][0]).upper() for i in sel}
        matches = [idx for idx, a in enumerate(self.atoms) if eng.cap_elem(a[0]).upper() in elems]
        self.viewer.set_selected_indices(matches)
        self.v_feedback.set(f"Selected {len(matches)} atom(s) matching {', '.join(sorted(elems))}.")

    def action_select_all(self):
        if not self.atoms:
            return
        self.viewer.set_selected_indices(list(range(len(self.atoms))))
        self.v_feedback.set(f"Selected all {len(self.atoms)} atoms.")

    def action_invert_selection(self):
        if not self.atoms:
            return
        cur = set(self._ordered_selection())
        inv = [i for i in range(len(self.atoms)) if i not in cur]
        self.viewer.set_selected_indices(inv)
        self.v_feedback.set(f"Inverted selection ({len(inv)} atoms).")

    def action_clear_selection(self):
        self.viewer.set_selected_indices([])
        self.v_feedback.set("Selection cleared.")

    def _on_viewer_drag_start(self, mode: str, info: dict):
        if not self.atoms:
            self._drag_state = None
            return
        sel = self._ordered_selection()
        if mode == "move":
            if not sel:
                hit_a = info.get("hit_atom")
                if hit_a is not None:
                    self.viewer.set_selected_indices([hit_a])
                    sel = [hit_a]
            if not sel:
                self._drag_state = None
                self.v_feedback.set("Select atom(s) or right-drag a box first.")
                return
        elif mode == "rotate_group":
            if not sel:
                hit_a = info.get("hit_atom")
                if hit_a is not None:
                    comp = eng.connected_component(len(self.atoms), self.bonds, [hit_a])
                    if len(comp) < len(self.atoms):
                        self.viewer.set_selected_indices(sorted(comp))
                    else:
                        self.viewer.set_selected_indices(list(range(len(self.atoms))))
                    sel = self._ordered_selection()
            if not sel:
                self._drag_state = None
                self.v_feedback.set("Select a group or atom to rotate.")
                return
        elif mode == "stretch":
            if len(sel) < 2:
                hit_a = info.get("hit_atom")
                hit_b = info.get("hit_bond")
                if hit_a is not None:
                    adj = eng.build_adjacency(len(self.atoms), self.bonds)
                    if adj[hit_a]:
                        nb = adj[hit_a][0]
                        self.viewer.set_selected_indices([nb, hit_a])
                        sel = [nb, hit_a]
                elif hit_b is not None:
                    a, b = hit_b
                    x0, y0 = info.get("x", 0), info.get("y", 0)
                    da = math.hypot(self.viewer.last[a][0] - x0, self.viewer.last[a][1] - y0) if a in self.viewer.last else 1e9
                    db = math.hypot(self.viewer.last[b][0] - x0, self.viewer.last[b][1] - y0) if b in self.viewer.last else 1e9
                    pair = [b, a] if da < db else [a, b]
                    self.viewer.set_selected_indices(pair)
                    sel = pair
            if len(sel) < 2:
                self._drag_state = None
                self.v_feedback.set("Select 2 atoms, a group, or drag a bond to stretch.")
                return
        else:
            self._drag_state = None
            return

        base_atoms = list(self.atoms)
        base_bonds = list(self.bonds)
        xyz = eng.coords_array(base_atoms)
        cam_right, cam_up, cam_fwd = self.viewer.camera_basis()
        ang_per_px = self.viewer.angstroms_per_pixel()

        state: dict = {
            "mode": mode,
            "sel": list(sel),
            "base_atoms": base_atoms,
            "base_bonds": base_bonds,
            "cam_right": np.asarray(cam_right, dtype=float),
            "cam_up": np.asarray(cam_up, dtype=float),
            "cam_fwd": np.asarray(cam_fwd, dtype=float),
            "ang_per_px": float(ang_per_px),
        }

        if mode == "rotate_group":
            bridges = eng.find_bridge_bonds(base_bonds, set(sel))
            if len(bridges) == 1:
                anchor, start = bridges[0]
                pivot = xyz[anchor].copy()
                vec = xyz[start] - xyz[anchor]
                nv = float(np.linalg.norm(vec))
                twist_axis = vec / nv if nv > 1e-9 else np.asarray(cam_fwd, dtype=float)
                state["bridge"] = (anchor, start)
                state["anchor_xyz"] = xyz[anchor].copy()
                state["start_xyz"] = xyz[start].copy()
            else:
                pivot = xyz[sel].mean(axis=0)
                twist_axis = np.asarray(cam_fwd, dtype=float)
                state["bridge"] = None
            state["pivot"] = pivot
            state["twist_axis"] = twist_axis
            self.viewer.drag_pivot_3d = (float(pivot[0]), float(pivot[1]), float(pivot[2]))
            if state["bridge"] is not None:
                a_p, s_p = state["anchor_xyz"], state["start_xyz"]
                self.viewer.drag_axis_3d = (
                    (float(a_p[0]), float(a_p[1]), float(a_p[2])),
                    (float(s_p[0]), float(s_p[1]), float(s_p[2])),
                )
        elif mode == "stretch":
            if len(sel) == 2:
                i, j = sel[0], sel[1]
                vec = xyz[j] - xyz[i]
                d0 = float(np.linalg.norm(vec))
                u = vec / d0 if d0 > 1e-9 else np.asarray(cam_right, dtype=float)
                state.update({
                    "stretch_kind": "bond",
                    "i": i,
                    "j": j,
                    "d0": d0,
                    "u": u,
                    "moves": self.edit_bar.moves_for(2),
                    "anchor_xyz": xyz[i].copy(),
                })
            else:
                bridges = eng.find_bridge_bonds(base_bonds, set(sel))
                if len(bridges) == 1:
                    anchor, start = bridges[0]
                    vec = xyz[start] - xyz[anchor]
                    d0 = float(np.linalg.norm(vec))
                    u = vec / d0 if d0 > 1e-9 else np.asarray(cam_right, dtype=float)
                    state.update({
                        "stretch_kind": "group_bridge",
                        "i": anchor,
                        "j": start,
                        "d0": d0,
                        "u": u,
                        "anchor_xyz": xyz[anchor].copy(),
                    })
                elif len(sel) < len(base_atoms):
                    sel_set = set(sel)
                    other = [k for k in range(len(base_atoms)) if k not in sel_set]
                    c_sel = xyz[sel].mean(axis=0)
                    c_oth = xyz[other].mean(axis=0)
                    vec = c_sel - c_oth
                    d0 = float(np.linalg.norm(vec))
                    u = vec / d0 if d0 > 1e-9 else np.asarray(cam_right, dtype=float)
                    state.update({
                        "stretch_kind": "group_inter",
                        "d0": d0,
                        "u": u,
                        "c_oth": c_oth.copy(),
                        "c_sel": c_sel.copy(),
                    })
                else:
                    self._drag_state = None
                    self.v_feedback.set("Select a subgroup (not all atoms) to stretch against the rest.")
                    return

        self._push_undo()
        self._freeze_bonds()
        self._drag_state = state

    def _on_viewer_drag_update(self, mode: str, info: dict):
        st = self._drag_state
        if not st:
            return
        dx = float(info.get("dx", 0.0))
        dy = float(info.get("dy", 0.0))
        shift = bool(info.get("shift", False))
        base = st["base_atoms"]
        sel = st["sel"]
        cam_r = st["cam_right"]
        cam_u = st["cam_up"]
        cam_f = st["cam_fwd"]
        app = st["ang_per_px"]

        if mode == "move":
            if shift:
                delta = -dy * app * cam_f
                self.viewer.drag_hud_text = f"Move depth: {float(np.dot(delta, cam_f)):+.3f} Å"
            else:
                delta = (dx * cam_r - dy * cam_u) * app
                self.viewer.drag_hud_text = f"Move: {float(np.linalg.norm(delta)):.3f} Å"
            new_atoms = eng.translate_atoms(base, sel, float(delta[0]), float(delta[1]), float(delta[2]))
        elif mode == "rotate_group":
            pivot = st["pivot"]
            if shift:
                ang = (dx if st["bridge"] is not None else -dx) * 0.015
                new_atoms = eng.rotate_atoms_around_axis(base, sel, pivot, st["twist_axis"], ang)
                lbl = "Twist bond" if st["bridge"] is not None else "Spin group"
                self.viewer.drag_hud_text = f"{lbl}: {math.degrees(ang):+.1f}°"
            else:
                ay = dx * 0.013
                ax = dy * 0.013
                tmp = eng.rotate_atoms_around_axis(base, sel, pivot, cam_u, ay)
                new_atoms = eng.rotate_atoms_around_axis(tmp, sel, pivot, cam_r, ax)
                self.viewer.drag_hud_text = f"Rotate: yaw {math.degrees(ay):+.1f}°  pitch {math.degrees(ax):+.1f}°"
        elif mode == "stretch":
            u = st["u"]
            ux = float(np.dot(u, cam_r))
            uy = -float(np.dot(u, cam_u))
            ul = math.hypot(ux, uy)
            d_px = (dx * ux + dy * uy) / ul if ul >= 0.20 else dx
            d0 = st["d0"]
            new_d = max(0.35, d0 + d_px * app)
            delta_ang = new_d - d0
            kind = st["stretch_kind"]
            if kind == "bond":
                new_atoms = mol_build.set_value(base, st["base_bonds"], [st["i"], st["j"]], new_d, st["moves"])
                p1 = new_atoms[st["i"]][1:4]
                p2 = new_atoms[st["j"]][1:4]
                self.viewer.drag_axis_3d = (p1, p2)
                self.viewer.drag_hud_text = f"Bond: {new_d:.3f} Å ({delta_ang:+.3f} Å)"
            elif kind == "group_bridge":
                shift_v = u * delta_ang
                new_atoms = eng.translate_atoms(base, sel, float(shift_v[0]), float(shift_v[1]), float(shift_v[2]))
                p1 = new_atoms[st["i"]][1:4]
                p2 = new_atoms[st["j"]][1:4]
                self.viewer.drag_axis_3d = (p1, p2)
                self.viewer.drag_hud_text = f"Bridge: {new_d:.3f} Å ({delta_ang:+.3f} Å)"
            else:
                shift_v = u * delta_ang
                new_atoms = eng.translate_atoms(base, sel, float(shift_v[0]), float(shift_v[1]), float(shift_v[2]))
                c_o = st["c_oth"]
                c_s = st["c_sel"] + shift_v
                self.viewer.drag_axis_3d = ((float(c_o[0]), float(c_o[1]), float(c_o[2])), (float(c_s[0]), float(c_s[1]), float(c_s[2])))
                self.viewer.drag_hud_text = f"Group sep: {new_d:.3f} Å ({delta_ang:+.3f} Å)"
        else:
            return

        self.atoms = new_atoms
        self.dirty = True
        self.viewer.rows = list(new_atoms)
        self.viewer._prepare_geometry()
        self._update_ghost_coords()
        self.viewer.request_draw(force=False)

    def _on_viewer_drag_end(self, _mode: str):
        had_drag = self._drag_state is not None
        self._drag_state = None
        self.viewer.drag_hud_text = ""
        self.viewer.drag_pivot_3d = None
        self.viewer.drag_axis_3d = None
        if had_drag:
            self._refresh_all(update_text=True, update_pg=True)
        else:
            self.viewer.request_draw(force=True)

    def action_delete_selected(self):
        sel = set(self._ordered_selection())
        if not sel:
            self.v_feedback.set("Select atom(s) to delete.")
            return
        new = mol_build.delete(self.atoms, self.bonds, self.bond_order, sel, self._hydrogens())
        self._set_structure(new, f"Deleted {len(sel)} atom(s).", select=[])

    def action_add_hydrogens(self):
        if not self.atoms:
            self.v_feedback.set("Add or load an atom first.")
            return
        sel = self._ordered_selection() or range(len(self.atoms))
        new = mol_build.fix_hydrogens(self.atoms, self.bonds, self.bond_order, sel, remove=False)
        self._set_structure(new, f"Added {len(new[0]) - len(self.atoms)} hydrogen(s).")

    def action_remove_hydrogens(self):
        if not self.atoms:
            return
        sel = self._ordered_selection() or None
        before = len(self.atoms)
        new_a = eng.remove_hydrogens(self.atoms, self.bonds, target_indices=sel)
        self._set_structure(mol_build.carry_bonds(self.atoms, self.bonds, self.bond_order, new_a),
                            f"Removed {before - len(new_a)} hydrogen(s).", select=[])

    def action_cycle_bond(self):
        sel = self._ordered_selection()
        if len(sel) != 2:
            self.v_feedback.set("Select exactly 2 atoms to add/cycle/delete a bond.")
            return
        edge = (min(sel[0], sel[1]), max(sel[0], sel[1]))
        self._push_undo()
        self.custom_bonds_active = True
        if edge in self.bond_order:
            cur = int(self.bond_order[edge])
            if cur >= 3:
                self.bonds = [e for e in self.bonds if e != edge]
                self.bond_order.pop(edge, None)
                msg = f"Removed bond {edge[0] + 1}-{edge[1] + 1}."
            else:
                self.bond_order[edge] = cur + 1
                msg = f"Set bond {edge[0] + 1}-{edge[1] + 1} order to {cur + 1}."
        else:
            self.bonds.append(edge)
            self.bond_order[edge] = 1
            msg = f"Added single bond {edge[0] + 1}-{edge[1] + 1}."
        self.dirty = True
        self.v_feedback.set(msg)
        self._refresh_all()

    def action_attach_fragment(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Select an attachment atom (e.g. an H atom) first.")
            return
        fname, target = self.v_frag.get(), sel[-1]
        own = [j for b in self.bonds if target in b for j in b if eng.cap_elem(self.atoms[j][0]) == "H"]
        if self._hydrogens() and self.v_replace_term.get() and own and eng.cap_elem(self.atoms[target][0]) != "H":
            target = own[-1]  # the group takes the place of a hydrogen on the chosen atom
        try:
            new_a = eng.attach_fragment(
                self.atoms, self.bonds, target, fname, replace_terminal=bool(self.v_replace_term.get())
            )
        except Exception as exc:
            messagebox.showerror("Attach Fragment", str(exc), parent=self.main_frame)
            return
        self._set_structure(mol_build.carry_bonds(self.atoms, self.bonds, self.bond_order, new_a),
                            f"Attached {fname}.", select=[])

    def action_quick_clean(self):
        if len(self.atoms) < 2:
            return
        try:
            opt, rmsd = eng.quick_forcefield_cleanup(self.atoms, self.bonds, self.bond_order, max_iter=150)
        except Exception as exc:
            messagebox.showerror("Quick Clean", str(exc), parent=self.main_frame)
            return
        self._set_atoms(opt, reset_custom_bonds=not self.custom_bonds_active, feedback=f"Quick Clean (FF) done (RMSD: {rmsd:.3f} Å).")

    def action_xtb_clean(self):
        if self._xtb_busy or len(self.atoms) < 2:
            return
        try:
            from modules import xtb_support
            exe = xtb_support.find_xtb_exe()
        except Exception:
            exe = None
        if not exe:
            messagebox.showinfo(
                "xTB Not Found",
                "Local xTB executable was not found on this computer.\n"
                "Using Quick Clean (built-in FF) instead, or install xTB via the xtb module.",
                parent=self.main_frame,
            )
            self.action_quick_clean()
            return
        self._xtb_busy = True
        self.btn_xtb.configure(state="disabled")
        self.v_feedback.set("Running xTB optimization…")
        xyz_txt = eng.format_xyz(self.atoms)

        def _worker():
            err = None
            new_a = None
            try:
                with tempfile.TemporaryDirectory(prefix="autochemy_ed_xtb_") as td:
                    in_p = os.path.join(td, "in.xyz")
                    Path(in_p).write_text(xyz_txt, encoding="utf-8")
                    res = subprocess.run([exe, in_p, "--opt", "normal", "--gfnff"], cwd=td, capture_output=True, text=True, timeout=90)
                    opt_p = os.path.join(td, "xtbopt.xyz")
                    if res.returncode != 0 or not os.path.isfile(opt_p):
                        res = subprocess.run([exe, in_p, "--opt", "normal"], cwd=td, capture_output=True, text=True, timeout=90)
                    if os.path.isfile(opt_p):
                        fr = eng.parse_xyz_frames(Path(opt_p).read_text(encoding="utf-8", errors="replace"))
                        if fr:
                            new_a = fr[-1][1]
                    if new_a is None:
                        raise RuntimeError((res.stderr or res.stdout or "xTB did not produce xtbopt.xyz").strip()[:300])
            except Exception as exc:
                err = exc

            def _done():
                self._xtb_busy = False
                self.btn_xtb.configure(state="normal")
                if err is not None:
                    self.v_feedback.set(f"xTB failed: {err}")
                    messagebox.showerror("xTB Clean", str(err), parent=self.main_frame)
                elif new_a is not None:
                    self._set_atoms(new_a, feedback="xTB optimization complete.")

            try:
                self.main_frame.after(0, _done)
            except tk.TclError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def action_center(self):
        if self.atoms:
            self._set_atoms(eng.center_molecule(self.atoms), reset_custom_bonds=False, feedback="Centered at origin.")

    def action_align_axes(self):
        if len(self.atoms) >= 2:
            self._set_atoms(eng.align_to_principal_axes(self.atoms, self._ordered_selection()), reset_custom_bonds=False, feedback="Aligned axes.")

    def action_mirror(self, plane: str):
        if self.atoms:
            self._set_atoms(eng.mirror_atoms(self.atoms, plane), reset_custom_bonds=False, feedback=f"Mirrored across {plane} plane.")

    def action_invert_stereo(self):
        sel = self._ordered_selection()
        if len(sel) != 1:
            self.v_feedback.set("Select 1 tetrahedral center atom to invert.")
            return
        try:
            new_a = eng.invert_stereocenter(self.atoms, self.bonds, sel[0])
        except Exception as exc:
            messagebox.showwarning("Invert Stereocenter", str(exc), parent=self.main_frame)
            return
        self._set_atoms(new_a, reset_custom_bonds=False, feedback=f"Inverted stereocenter at atom {sel[0] + 1}.")

    def action_translate(self):
        if not self.atoms:
            return
        try:
            dx, dy, dz = float(self.v_dx.get()), float(self.v_dy.get()), float(self.v_dz.get())
        except ValueError:
            self.v_feedback.set("Enter valid dx, dy, dz numbers.")
            return
        sel = self._ordered_selection()
        self._set_atoms(eng.translate_atoms(self.atoms, sel, dx, dy, dz), reset_custom_bonds=False, feedback=f"Shifted by ({dx}, {dy}, {dz}) Å.")

    def action_rotate(self):
        if not self.atoms:
            return
        try:
            deg = float(self.v_rot_deg.get())
        except ValueError:
            self.v_feedback.set("Enter a valid rotation angle.")
            return
        sel = self._ordered_selection()
        ax = self.v_rot_axis.get()
        self._set_atoms(eng.rotate_atoms(self.atoms, sel, ax, deg), reset_custom_bonds=False, feedback=f"Rotated {deg:+.1f}° around {ax}.")

    # ------------------------------------------------------------------
    # Symmetry & Break Actions
    # ------------------------------------------------------------------

    def action_detect_symmetry(self):
        if not self.atoms:
            return
        self._refresh_symmetry()
        self.v_feedback.set(f"Detected point group: {self._last_pg}")

    def action_symmetrize(self):
        if not self.atoms:
            return
        sym_a, pg = eng.symmetrize_molecule(self.atoms, tol=max(0.15, float(self.v_sym_tol.get()) * 1.4))
        self._set_atoms(sym_a, reset_custom_bonds=False, feedback=f"Symmetrized to {pg}.")

    def action_break_symmetry(self, mode: str):
        if not self.atoms:
            return
        try:
            amp = float(self.v_break_amp.get())
        except ValueError:
            amp = 0.10
        brk = eng.break_symmetry(self.atoms, amount_ang=amp, mode=mode)
        self._set_atoms(brk, reset_custom_bonds=False, feedback=f"Symmetry broken ({mode}, ±{amp:.2f} Å).")

    # ------------------------------------------------------------------
    # Compare & TS Interpolator
    # ------------------------------------------------------------------

    def action_load_struct_b(self):
        path = filedialog.askopenfilename(
            parent=self.main_frame,
            title="Load Structure B for Overlay / Diff / TS (Local or SSH)",
            filetypes=[("Quantum Chemistry", ("*.xyz", "coord", "*.inp", "*.out", "*.gjf", "*.log", "*.mol")), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            frames, _fmt = eng.load_structure_file(path)
            b_atoms = frames[-1][1]
            diff = eng.kabsch_align_and_diff(self.atoms, b_atoms, bonds_a=self.bonds)
        except Exception as exc:
            messagebox.showerror("Compare Structures", str(exc), parent=self.main_frame)
            return
        self.struct_b_name = os.path.basename(path)
        self.struct_b_atoms = b_atoms
        self._ts_base_a = list(self.atoms)
        self.last_diff = diff
        self.v_show_ghost.set(True)
        self.viewer.show_ghost = True
        self._update_ghost_coords()
        self.viewer.request_draw(force=True)

        mi, mel, ms = diff["max_shift_atom"]
        self.v_diff_summary.set(
            f"B: {self.struct_b_name}  |  RMSD (all): {diff['rmsd_all']:.4f} Å  |  "
            f"Heavy: {diff['rmsd_heavy']:.4f} Å  |  Max shift: {mel}{mi + 1} ({ms:.3f} Å)"
        )
        for iid in self.diff_tree.get_children():
            self.diff_tree.delete(iid)
        for idx, (blbl, d1, d2, dd) in enumerate(diff["bond_diffs"][:30]):
            self.diff_tree.insert("", "end", iid=f"bd_{idx}", values=(blbl, f"{d1:.4f}", f"{d2:.4f}", f"{dd:+.4f}"))
        self.v_feedback.set(f"Overlay active: RMSD {diff['rmsd_all']:.4f} Å")

    def action_clear_struct_b(self):
        self.struct_b_name = ""
        self.struct_b_atoms = []
        self.last_diff = None
        self._ts_base_a = []
        self.v_show_ghost.set(False)
        self.viewer.show_ghost = False
        self.viewer.ghost_norm = []
        self.viewer.ghost_bonds = []
        self.v_diff_summary.set("No Structure B loaded.")
        for iid in self.diff_tree.get_children():
            self.diff_tree.delete(iid)
        self.viewer.request_draw(force=True)

    def _update_ghost_coords(self):
        if not self.last_diff or not self.atoms:
            self.viewer.ghost_norm = []
            self.viewer.ghost_bonds = []
            return
        aligned_b = self.last_diff["aligned_b"]
        if len(aligned_b) != len(self.atoms):
            return
        cx = sum(p[0] for p in self.viewer.coords) / max(1, len(self.viewer.coords))
        cy = sum(p[1] for p in self.viewer.coords) / max(1, len(self.viewer.coords))
        cz = sum(p[2] for p in self.viewer.coords) / max(1, len(self.viewer.coords))
        r = max(1e-9, self.viewer.extent)
        self.viewer.ghost_norm = [((x - cx) / r, (y - cy) / r, (z - cz) / r) for _, x, y, z in aligned_b]
        self.viewer.ghost_bonds = list(self.bonds)

    def _on_ts_slide(self, val_str: str):
        if self._suppress_ts_slider:
            return
        try:
            self.v_ts_lbl.set(f"{float(val_str):.2f}")
        except ValueError:
            pass

    def action_ts_preview(self):
        if not self._ts_base_a or not self.struct_b_atoms:
            self.v_feedback.set("Load Structure B first.")
            return
        t = float(self.v_ts_t.get())
        try:
            mid = eng.interpolate_geometries(self._ts_base_a, self.struct_b_atoms, t, cleanup=False)
        except Exception as exc:
            messagebox.showerror("TS Interpolator", str(exc), parent=self.main_frame)
            return
        self.atoms = mid
        self.viewer.rows = list(mid)
        self.viewer._prepare_geometry()
        self._update_ghost_coords()
        self.viewer.request_draw(force=True)
        self.v_feedback.set(f"Previewing interpolation t={t:.2f} (click 'Apply to Editor' to commit).")

    def action_ts_apply(self):
        if not self._ts_base_a or not self.struct_b_atoms:
            self.v_feedback.set("Load Structure B first.")
            return
        t = float(self.v_ts_t.get())
        mid = eng.interpolate_geometries(self._ts_base_a, self.struct_b_atoms, t, cleanup=False)
        self._set_atoms(mid, push_undo=True, feedback=f"Applied interpolated geometry at t={t:.2f}.")

    def action_ts_export(self):
        if not self._ts_base_a or not self.struct_b_atoms:
            self.v_feedback.set("Load Structure B first.")
            return
        path = filedialog.asksaveasfilename(
            parent=self.main_frame,
            title="Export Interpolated Path (.xyz)",
            defaultextension=".xyz",
            initialfile="ts_guess_path.xyz",
            filetypes=[("XYZ trajectory", "*.xyz")],
        )
        if not path:
            return
        n_frames = 15
        chunks = []
        for k in range(n_frames):
            t = k / (n_frames - 1)
            fr = eng.interpolate_geometries(self._ts_base_a, self.struct_b_atoms, t, cleanup=False)
            chunks.append(eng.format_xyz(fr, f"Interpolated frame {k + 1}/{n_frames} (t={t:.3f})"))
        Path(path).write_text("".join(chunks), encoding="utf-8")
        messagebox.showinfo("Exported Path", f"Saved {n_frames}-frame path to:\n{path}", parent=self.main_frame)

    # ------------------------------------------------------------------
    # R-Group Batch Generator
    # ------------------------------------------------------------------

    def _select_electronic_preset(self):
        for fname, var in self._rgroup_vars.items():
            var.set(fname in _ELECTRONIC_PRESET)

    def _clear_rgroup_checks(self):
        for var in self._rgroup_vars.values():
            var.set(False)

    def action_generate_rgroups(self):
        sel = self._ordered_selection()
        target = sel[0] if sel else self._rgroup_target_idx
        if target is None or not (0 <= target < len(self.atoms)):
            messagebox.showinfo("R-Group Batch", "Select 1 attachment atom (e.g. H) in the 3D viewer first.", parent=self.main_frame)
            return
        chosen = [f for f, v in self._rgroup_vars.items() if v.get()]
        if not chosen:
            messagebox.showinfo("R-Group Batch", "Check at least one substituent.", parent=self.main_frame)
            return
        self._rgroup_target_idx = target
        self.rgroup_variants = eng.generate_rgroup_variants(
            self.atoms, self.bonds, target, chosen, quick_clean=bool(self.v_rg_clean.get())
        )
        for iid in self.rg_tree.get_children():
            self.rg_tree.delete(iid)
        for idx, (slug, var_atoms) in enumerate(self.rgroup_variants):
            self.rg_tree.insert("", "end", iid=f"rg_{idx}", values=(slug, eng.formula_string(var_atoms), len(var_atoms)))
        self.v_feedback.set(f"Generated {len(self.rgroup_variants)} R-group variant(s). Click any row to preview.")

    def _on_rgroup_preview(self, _ev=None):
        sel = self.rg_tree.selection()
        if not sel:
            return
        idx = int(sel[0].split("_")[1])
        if 0 <= idx < len(self.rgroup_variants):
            slug, var_atoms = self.rgroup_variants[idx]
            self.viewer.rows = list(var_atoms)
            self.viewer.custom_bonds = None
            self.viewer._prepare_geometry()
            self.viewer.request_draw(force=True)
            self.v_feedback.set(f"Previewing variant: {slug} ({eng.formula_string(var_atoms)})")

    def action_export_rgroups(self):
        if not self.rgroup_variants:
            self.action_generate_rgroups()
        if not self.rgroup_variants:
            return
        dest = filedialog.askdirectory(parent=self.main_frame, title="Choose Folder to Export R-Group Variants")
        if not dest:
            return
        as_tm = messagebox.askyesno(
            "Export Format",
            "Create TURBOMOLE subfolders with `coord` files (Yes)?\nChoose No to export flat `.xyz` files.",
            parent=self.main_frame,
        )
        base = re.sub(r"[^A-Za-z0-9._-]+", "_", eng.formula_string(self.atoms) or "mol")
        for slug, var_atoms in self.rgroup_variants:
            if as_tm:
                sub = Path(dest) / f"{base}_{slug}"
                sub.mkdir(parents=True, exist_ok=True)
                (sub / "coord").write_text(eng.format_turbomole_coord(var_atoms), encoding="utf-8")
            else:
                (Path(dest) / f"{base}_{slug}.xyz").write_text(eng.format_xyz(var_atoms, f"{base} - {slug}"), encoding="utf-8")
        messagebox.showinfo("Export Complete", f"Exported {len(self.rgroup_variants)} variant(s) to:\n{dest}", parent=self.main_frame)

    # ------------------------------------------------------------------
    # Live Bidirectional Text Editor
    # ------------------------------------------------------------------

    def _sync_live_text(self):
        fmt = self.v_text_fmt.get()
        if "TURBOMOLE" in fmt:
            txt = eng.format_turbomole_coord(self.atoms)
        elif "ORCA" in fmt:
            txt = eng.format_orca_xyz_block(self.atoms)
        else:
            txt = eng.format_xyz(self.atoms)
        try:
            self.live_text.delete("1.0", tk.END)
            self.live_text.insert("1.0", txt)
        except tk.TclError:
            pass

    def action_apply_live_text(self):
        raw = self.live_text.get("1.0", tk.END).strip()
        if not raw:
            return
        try:
            frames, fmt = eng.parse_structure_text(raw)
        except ValueError as e:
            messagebox.showerror("Live Text", str(e), parent=self.main_frame)
            return
        if not frames:
            messagebox.showerror("Live Text", "Could not parse coordinates from the text box.", parent=self.main_frame)
            return
        same = [eng.cap_elem(a[0]) for a in frames[-1][1]] == [eng.cap_elem(a[0]) for a in self.atoms]
        (self._set_atoms if same else self._set_new_molecule)(frames[-1][1], feedback=f"Updated 3D from {fmt} text.")
        self._leave_library()

    def _copy_live_text(self):
        txt = self.live_text.get("1.0", tk.END)
        self.main_frame.clipboard_clear()
        self.main_frame.clipboard_append(txt)
        self.v_feedback.set("Copied coordinates to clipboard.")

    # ------------------------------------------------------------------
    # Docked Multi-Hop SSH Terminal
    # ------------------------------------------------------------------

    def toggle_terminal(self):
        if self._term_visible:
            try:
                self.left_vpaned.forget(self.term_panel)
            except tk.TclError:
                pass
            self._term_visible = False
            self.btn_term_toggle.configure(text=">_ SSH Terminal")
        else:
            self.left_vpaned.add(self.term_panel, weight=1)
            self._term_visible = True
            self.btn_term_toggle.configure(text="Hide Terminal")
            self._refresh_ssh_hosts()

    def _refresh_ssh_hosts(self):
        self._ssh_host_map = {}
        labels = []
        try:
            for h in skm.get_ssh_store().all_hosts():
                lbl = f"{h.name}  [{h.route_label()}]"
                self._ssh_host_map[lbl] = h
                labels.append(lbl)
        except Exception:
            pass
        self.ssh_combo.configure(values=labels)
        if labels and self.v_ssh_host.get() not in self._ssh_host_map:
            pick = labels[0]
            if self.remote_origin:
                for lbl, h in self._ssh_host_map.items():
                    if h.name == self.remote_origin[0]:
                        pick = lbl
                        break
            self.v_ssh_host.set(pick)

    def _sync_term_buttons(self, connected: bool):
        try:
            self.btn_ssh_conn.configure(state="disabled" if connected else "normal")
            self.btn_ssh_disc.configure(state="normal" if connected else "disabled")
        except tk.TclError:
            pass

    def _connect_dock_ssh(self):
        entry = self._ssh_host_map.get(self.v_ssh_host.get())
        if entry is None:
            messagebox.showinfo("SSH Terminal", "Select an SSH host first.", parent=self.main_frame)
            return
        try:
            status = self.dock_terminal.open_ssh(
                host=entry.host,
                username=entry.username,
                port=entry.port,
                key_filename=entry.key_path,
                proxy_jump=entry.proxy_jump,
                jump_mode=entry.jump_mode,
                remote_alias=entry.remote_alias,
                prefer_system_ssh=True,
            )
            self._sync_term_buttons(True)
            self.v_feedback.set(status)
        except Exception as exc:
            self._sync_term_buttons(False)
            messagebox.showerror("SSH Terminal", str(exc), parent=self.main_frame)

    def _disconnect_dock_ssh(self):
        self.dock_terminal.close()
        self._sync_term_buttons(False)
        self.v_feedback.set("SSH terminal disconnected.")

    def _terminal_cd_file_dir(self):
        if not self.dock_terminal.is_live() or self.dock_terminal.session is None:
            self.v_feedback.set("Connect the SSH terminal first.")
            return
        if self.remote_origin:
            target_dir = posixpath.dirname(self.remote_origin[1]) or "~"
        elif self.current_path and os.path.isdir(os.path.dirname(self.current_path)):
            target_dir = os.path.dirname(self.current_path)
        else:
            self.v_feedback.set("Open a file first to jump to its folder.")
            return
        try:
            self.dock_terminal.session.write(f"cd {shlex.quote(target_dir)}\n".encode("utf-8"))
            self.dock_terminal.text.focus_set()
        except Exception as exc:
            self.v_feedback.set(f"Terminal send failed: {exc}")

    # ------------------------------------------------------------------
    # Cross-Module Handoffs
    # ------------------------------------------------------------------

    def _get_app(self):
        try:
            return getattr(self.main_frame.winfo_toplevel(), "_orca_app", None)
        except Exception:
            return None

    def send_to_input_creator(self):
        if not self.atoms:
            return
        app = self._get_app()
        if app is None or "Input Creator" not in app.modules:
            messagebox.showinfo("Input Creator", "Input Creator module is not available.", parent=self.main_frame)
            return
        app._switch_module("Input Creator")
        mod = app.modules["Input Creator"]
        stem = Path(self.current_path).stem if self.current_path else eng.formula_string(self.atoms)
        if hasattr(mod, "_apply_geometry_rows"):
            mod._apply_geometry_rows(self.atoms, filename_base=stem)
            self._send_charge(mod)

    def _send_charge(self, creator):
        """Fill in charge and multiplicity of a library molecule, and undo that for the next structure."""
        if not (hasattr(creator, "charge") and hasattr(creator, "mult")):
            return
        mol = self._library_state()
        if mol is not None:
            self._sent_charge = (str(mol.charge), str(mol.multiplicity))
            creator.charge.set(self._sent_charge[0])
            creator.mult.set(self._sent_charge[1])
        elif self._sent_charge == (creator.charge.get(), creator.mult.get()):
            self._sent_charge = None
            creator.charge.set("0")
            creator.mult.set("1")

    def send_to_excited_state(self):
        if not self.atoms:
            return
        app = self._get_app()
        if app is None or "Excited State" not in app.modules:
            messagebox.showinfo("Excited State", "Excited State module is not available.", parent=self.main_frame)
            return
        app._switch_module("Excited State")
        mod = app.modules["Excited State"]
        if getattr(mod, "creator", None) is not None:
            mod.creator.set_geometry(eng.format_xyz(self.atoms))
            mod.main_frame.select(mod.creator)

    # ------------------------------------------------------------------
    # Theme, Session & Cleanup
    # ------------------------------------------------------------------

    def apply_app_theme(self, ctx: dict):
        self.ctx = ctx
        if self.main_frame is None:
            return
        pal = ctx.get("palette") or {}
        dark = ctx.get("mode") == "dark"
        bg = pal.get("tree_bg", "#0f172a" if dark else "#ffffff")
        edge = pal.get("border", "#334155" if dark else "#cbd5e1")
        fg = pal.get("fg", "#e2e8f0" if dark else "#0f172a")
        btn_bg = pal.get("button_bg", bg)
        btn_fg = pal.get("button_fg", fg)

        self.viewer.is_dark = dark
        self.viewer.hint = pal.get("fg_muted", "#9ca3af" if dark else "#475569")
        try:
            self.viewer.canvas.configure(bg=bg, highlightbackground=edge, highlightcolor=edge)
            self.viewer.btn_frame.configure(bg=bg)
            for b in self.viewer.btn_frame.winfo_children():
                b.configure(bg=btn_bg, fg=btn_fg, activebackground=edge, activeforeground=fg)
            self.live_text.configure(bg=bg, fg=fg, insertbackground=fg)
            self._rgroup_canvas.configure(bg=pal.get("bg_root", bg))
            if hasattr(self, "sketch_canvas"):
                self.sketch_canvas.configure(bg=bg, highlightbackground=edge)
                self._draw_sketch_canvas()
            n_cl = len(self._clashes)
            self.clash_lbl.configure(
                foreground=("#4ade80" if dark else "#15803d") if n_cl == 0 else ("#f87171" if dark else "#dc2626")
            )
            self.viewer.request_draw(force=True)
        except tk.TclError:
            pass

    def get_session_state(self) -> dict:
        """Everything needed to go on after a crash, also for a structure that was never saved to a file."""
        sketch = self.sketch
        return {
            "version": 2,
            "current_path": self.current_path,
            "current_fmt": self.current_fmt,
            "remote_origin": list(self.remote_origin) if self.remote_origin else None,
            "save_here": self._save_here,
            "dirty": self.dirty,
            "text_fmt": self.v_text_fmt.get() if hasattr(self, "v_text_fmt") else "XYZ (Å)",
            "atoms": [[a[0], *map(float, a[1:4])] for a in self.atoms],
            "bonds": [[int(i), int(j), int(self.bond_order.get((i, j), 1))] for i, j in self.bonds] if self.custom_bonds_active else None,
            "sketch": {
                "title": sketch.title,
                "stereo_lost": sketch.stereo_lost,
                "nodes": [[n.id, float(n.x), float(n.y), n.label, n.hydrogens] for n in sketch.nodes],
                "bonds": [[b.a, b.b, b.order] for b in sketch.bonds],
            },
            "struct_b": {"name": self.struct_b_name, "atoms": [[a[0], *map(float, a[1:4])] for a in self.struct_b_atoms]},
        }

    def apply_session_state(self, state: dict):
        if not isinstance(state, dict):
            return
        if state.get("text_fmt") and hasattr(self, "v_text_fmt"):
            self.v_text_fmt.set(state["text_fmt"])
        p = state.get("current_path")
        if p and os.path.isfile(p):
            try:
                self.load_path(p)  # also brings back the frames of a trajectory
            except Exception:
                pass
        if state.get("version") != 2:
            return
        rows = lambda atoms: [(str(a[0]), float(a[1]), float(a[2]), float(a[3])) for a in atoms or []]
        atoms = rows(state.get("atoms"))
        bonds = state.get("bonds")
        # The file can be older than the work on screen, or gone
        if atoms != [(a[0], *map(float, a[1:4])) for a in self.atoms] or bonds is not None:
            self._set_atoms(atoms, push_undo=True)
            if bonds is not None:
                self.bonds = [(int(i), int(j)) for i, j, _o in bonds]
                self.bond_order = {(int(i), int(j)): int(o) for i, j, o in bonds}
                self._freeze_bonds()
        self._library_mol = None
        self._built_from = None
        self.current_path = str(p or "")
        self.current_fmt = str(state.get("current_fmt") or "xyz")
        origin = state.get("remote_origin")
        self.remote_origin = (str(origin[0]), str(origin[1])) if origin else None
        # A file that is gone, or a copy of a remote one in a temporary folder, must not be written without asking
        self._save_here = bool(state.get("save_here")) and os.path.isfile(self.current_path)
        drawing = state.get("sketch") or {}
        if drawing.get("nodes"):
            self.sketch = ske.Sketch2D(
                nodes=[ske.SketchNode(int(n[0]), float(n[1]), float(n[2]), str(n[3]), n[4]) for n in drawing["nodes"]],
                bonds=[ske.SketchBond(int(a), int(b), int(o)) for a, b, o in drawing.get("bonds") or []],
                title=str(drawing.get("title") or ""),
                stereo_lost=bool(drawing.get("stereo_lost")),
            )
            self._fit_sketch_view()
        other = state.get("struct_b") or {}
        if other.get("atoms"):
            self.struct_b_name, self.struct_b_atoms = str(other.get("name") or ""), rows(other["atoms"])
        self.dirty = bool(state.get("dirty"))
        self._refresh_all()

    # ------------------------------------------------------------------
    # Inline 3D Click-and-Type Group Editor (e.g. type "CH3", "OMe", "NO2")
    # ------------------------------------------------------------------

    def _dismiss_inline_3d_popup(self):
        pop = self._inline_3d_popup
        self._inline_3d_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except tk.TclError:
                pass

    def _open_inline_3d_for_selection(self):
        sel = self._ordered_selection()
        if not sel:
            self.v_feedback.set("Click an atom in 3D first (or double-click it directly) to type a group like CH3.")
            return
        idx = sel[-1]
        sx, sy = None, None
        if idx in self.viewer.last:
            sx, sy, _ = self.viewer.last[idx]
        self._open_inline_3d_label_editor(idx, sx, sy)

    def _open_inline_3d_label_editor(self, atom_idx: int, sx=None, sy=None):
        self._dismiss_inline_3d_popup()
        if not (0 <= atom_idx < len(self.atoms)):
            return
        cw = max(120, self.viewer.canvas.winfo_width())
        ch = max(120, self.viewer.canvas.winfo_height())
        px = int(sx) if sx is not None else cw // 2
        py = int(sy) if sy is not None else ch // 2
        px = max(8, min(cw - 175, px + 8))
        py = max(8, min(ch - 52, py - 14))

        el = self.atoms[atom_idx][0]
        frame = ttk.Frame(self.viewer.canvas, padding=(4, 3), relief="solid", borderwidth=1)
        frame.place(x=px, y=py)
        self._inline_3d_popup = frame

        ttk.Label(frame, text=f"{el}{atom_idx + 1} →", font=("TkDefaultFont", 8, "bold")).pack(side="left", padx=(0, 3))
        var = tk.StringVar(value="")
        ent = ttk.Entry(frame, textvariable=var, width=10)
        ent.pack(side="left")

        def _commit(_ev=None):
            txt = var.get().strip()
            self._dismiss_inline_3d_popup()
            if txt:
                self._apply_inline_3d_label(atom_idx, txt)

        ent.bind("<Return>", _commit)
        ent.bind("<Escape>", lambda _e: self._dismiss_inline_3d_popup())
        ent.bind("<FocusOut>", lambda _e: self.main_frame.after(120, self._dismiss_inline_3d_popup))
        ent.focus_set()

    def _apply_inline_3d_label(self, atom_idx: int, label_text: str) -> bool:
        try:
            new_a, msg = ske.apply_typed_label_to_3d(self.atoms, self.bonds, atom_idx, label_text)
        except Exception as exc:
            self.v_feedback.set(str(exc))
            messagebox.showwarning("Type Group", str(exc), parent=self.main_frame)
            return False
        self._set_structure(mol_build.carry_bonds(self.atoms, self.bonds, self.bond_order, new_a), msg, select=[])
        return True

    # ------------------------------------------------------------------
    # ChemDraw Clipboard Paste & 2D Draw Canvas Actions
    # ------------------------------------------------------------------

    def action_paste_chemdraw(self):
        try:
            sk, info = ske.read_chemdraw_clipboard(self.main_frame.winfo_toplevel())
        except Exception as exc:
            messagebox.showerror("Paste ChemDraw", str(exc), parent=self.main_frame)
            return
        if sk is None:
            self.v_feedback.set(info)
            messagebox.showinfo("Paste ChemDraw", info, parent=self.main_frame)
            return
        self.sketch = sk
        self._fit_sketch_view()
        self.close_library()
        self.nb.select(self.nb.tabs()[0])  # 2D Draw & ChemDraw
        try:
            atoms_3d = ske.sketch2d_to_3d(sk, add_h=True, relax=True, max_iter=100)
            if atoms_3d:
                self._set_new_molecule(atoms_3d, feedback=f"Pasted {info} → {eng.formula_string(atoms_3d)}", sketch=sk)
                self._tell_shape_note(sk, "Paste ChemDraw")
        except Exception as exc:
            self.v_feedback.set(f"Parsed {info}, 3D build failed: {exc}")

    def action_export_cdxml(self):
        if not self.sketch.nodes and self.atoms:
            self.action_3d_to_2d()
        if not self.sketch.nodes:
            messagebox.showinfo("Export CDXML", "Draw or load a structure first.", parent=self.main_frame)
            return
        path = filedialog.asksaveasfilename(
            parent=self.main_frame,
            title="Export ChemDraw XML (.cdxml)",
            defaultextension=".cdxml",
            initialfile=f"{eng.formula_string(self.atoms) or 'structure'}.cdxml",
            filetypes=[("ChemDraw XML", "*.cdxml"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            from modules import chemdraw_2d_engine as cd2
            atoms_2d = []
            id_to_i = {}
            for idx, nd in enumerate(self.sketch.nodes):
                id_to_i[nd.id] = idx
                lbl = (nd.label or "C").strip()
                kind, value = ske.resolve_group_label(lbl)
                element = eng.FRAGMENTS[value][0][0] if kind == "fragment" else value
                atoms_2d.append(cd2.Atom2D(idx=idx, element=element, x=nd.x, y=nd.y, label=("" if lbl == "C" else lbl)))
            bonds_2d = [
                cd2.Bond2D(i=id_to_i[b.a], j=id_to_i[b.b], order=b.order,
                           style={2: "double", 3: "triple"}.get(b.order, "single"))
                for b in self.sketch.bonds
                if b.a in id_to_i and b.b in id_to_i
            ]
            s2 = cd2.Structure2D(atoms=atoms_2d, bonds=bonds_2d, title=self.sketch.title or "AutoChemy")
            xml_txt = cd2.export_structure_2d_cdxml(s2)
            Path(path).write_text(xml_txt, encoding="utf-8")
            self.v_feedback.set(f"Exported {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("Export CDXML", str(exc), parent=self.main_frame)

    def action_3d_to_2d(self):
        if not self.atoms:
            return
        self.sketch = ske.project_3d_to_sketch2d(self.atoms, self.bonds, self.bond_order)
        self._fit_sketch_view()
        self.v_feedback.set(f"Projected 3D → 2D ({len(self.sketch.nodes)} nodes, {len(self.sketch.bonds)} bonds).")

    def action_2d_to_3d(self, *, max_iter: int = 100):
        if not self.sketch.nodes:
            self.v_feedback.set("Draw on the 2D canvas first.")
            return
        try:
            atoms_3d = ske.sketch2d_to_3d(self.sketch, add_h=True, relax=True, max_iter=max_iter)
        except Exception as exc:
            messagebox.showerror("2D → 3D", str(exc), parent=self.main_frame)
            return
        if atoms_3d:
            self._set_new_molecule(atoms_3d, feedback=f"2D → 3D: {eng.formula_string(atoms_3d)} ({len(atoms_3d)} atoms)", sketch=self.sketch)
            self._tell_shape_note(self.sketch, "2D → 3D")

    def _tell_shape_note(self, sketch: ske.Sketch2D, title: str):
        """Say it if the new 3D shape needs a check."""
        if sketch.note:
            self.v_feedback.set(sketch.note)
            messagebox.showwarning(title, sketch.note, parent=self.main_frame)
        sketch.stereo_lost = False  # said once is enough

    def action_clear_2d(self):
        self._dismiss_inline_2d_popup()
        self.sketch = ske.Sketch2D()
        self._sketch_hover_node = None
        self._sketch_hover_bond = None
        self._draw_sketch_canvas()
        if getattr(self, "v_auto_sync_3d", None) is not None and self.v_auto_sync_3d.get() and self.atoms:
            self.viewer.selected.clear()
            self.viewer.selected_order.clear()
            self._set_new_molecule([], feedback="Cleared 2D & 3D canvases (Ctrl+Z to undo).")
        else:
            self.v_feedback.set("Cleared 2D canvas.")

    def _on_sketch_changed(self, msg: str = ""):
        self._copied_sketch = None
        self._draw_sketch_canvas()
        if msg:
            self.v_feedback.set(msg)
        if getattr(self, "v_auto_sync_3d", None) is not None and self.v_auto_sync_3d.get() and self.sketch.nodes:
            try:
                atoms_3d = ske.sketch2d_to_3d(self.sketch, add_h=True, relax=True, max_iter=60)
                if atoms_3d:
                    self._set_new_molecule(atoms_3d, feedback=self.sketch.note or msg or f"2D → 3D: {eng.formula_string(atoms_3d)}", sketch=self.sketch)
            except Exception:
                pass

    def _sketch_to_px(self, x: float, y: float) -> Tuple[float, float]:
        w = max(100, self.sketch_canvas.winfo_width())
        h = max(100, self.sketch_canvas.winfo_height())
        cx, cy = self._sketch_center
        sc = self._sketch_scale
        return w * 0.5 + (x - cx) * sc, h * 0.5 - (y - cy) * sc

    def _px_to_sketch(self, px: float, py: float) -> Tuple[float, float]:
        w = max(100, self.sketch_canvas.winfo_width())
        h = max(100, self.sketch_canvas.winfo_height())
        cx, cy = self._sketch_center
        sc = max(1.0, self._sketch_scale)
        return cx + (px - w * 0.5) / sc, cy - (py - h * 0.5) / sc

    def _fit_sketch_view(self):
        if not self.sketch.nodes:
            self._sketch_center = (0.0, 0.0)
            self._sketch_scale = 34.0
            self._draw_sketch_canvas()
            return
        xs = [n.x for n in self.sketch.nodes]
        ys = [n.y for n in self.sketch.nodes]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        self._sketch_center = (0.5 * (min_x + max_x), 0.5 * (min_y + max_y))
        w = max(180, self.sketch_canvas.winfo_width())
        h = max(180, self.sketch_canvas.winfo_height())
        span_x = max(2.2, max_x - min_x + 2.2)
        span_y = max(2.2, max_y - min_y + 2.2)
        self._sketch_scale = max(14.0, min(58.0, min((w - 36) / span_x, (h - 36) / span_y)))
        self._draw_sketch_canvas()

    def _draw_sketch_canvas(self):
        c = getattr(self, "sketch_canvas", None)
        if c is None:
            return
        c.delete("all")
        dark = self.ctx.get("mode") == "dark"
        bg = "#0f172a" if dark else "#ffffff"
        fg = "#e2e8f0" if dark else "#0f172a"
        muted = "#64748b" if dark else "#94a3b8"
        hover_col = "#06b6d4" if dark else "#0284c7"

        w, h = c.winfo_width(), c.winfo_height()
        if not self.sketch.nodes:
            c.create_text(
                max(80, w / 2), max(60, h / 2),
                text="Click with Bond / Benzene / Freehand Pen\nor press '3D → 2D' / 'Paste ChemDraw'",
                fill=muted, justify="center", font=("TkDefaultFont", 9),
            )

        elem_colors = {
            "N": "#60a5fa" if dark else "#1d4ed8",
            "O": "#f87171" if dark else "#dc2626",
            "S": "#facc15" if dark else "#ca8a04",
            "P": "#fb923c" if dark else "#ea580c",
            "F": "#4ade80" if dark else "#16a34a",
            "Cl": "#4ade80" if dark else "#15803d",
            "Br": "#f87171" if dark else "#991b1b",
            "I": "#c084fc" if dark else "#7e22ce",
        }

        # Draw bonds (single, double, triple)
        for b in self.sketch.bonds:
            na = self.sketch.node_by_id(b.a)
            nb = self.sketch.node_by_id(b.b)
            if na is None or nb is None:
                continue
            x1, y1 = self._sketch_to_px(na.x, na.y)
            x2, y2 = self._sketch_to_px(nb.x, nb.y)
            vx, vy = x2 - x1, y2 - y1
            ln = max(1e-5, math.hypot(vx, vy))
            nx, ny = -vy / ln, vx / ln
            is_hov = (self._sketch_hover_bond in ((b.a, b.b), (b.b, b.a)))
            col = hover_col if is_hov else fg
            lw = 3.0 if is_hov else 1.8

            if b.order == 1:
                c.create_line(x1, y1, x2, y2, fill=col, width=lw, capstyle="round")
            elif b.order == 2:
                off = 2.8
                c.create_line(x1 + nx * off, y1 + ny * off, x2 + nx * off, y2 + ny * off, fill=col, width=lw, capstyle="round")
                c.create_line(x1 - nx * off, y1 - ny * off, x2 - nx * off, y2 - ny * off, fill=col, width=lw, capstyle="round")
            else:
                off = 4.0
                c.create_line(x1, y1, x2, y2, fill=col, width=lw, capstyle="round")
                c.create_line(x1 + nx * off, y1 + ny * off, x2 + nx * off, y2 + ny * off, fill=col, width=lw, capstyle="round")
                c.create_line(x1 - nx * off, y1 - ny * off, x2 - nx * off, y2 - ny * off, fill=col, width=lw, capstyle="round")

        # Draw nodes / labels with background halo
        for nd in self.sketch.nodes:
            px, py = self._sketch_to_px(nd.x, nd.y)
            is_hov = (self._sketch_hover_node == nd.id)
            if is_hov:
                c.create_oval(px - 8, py - 8, px + 8, py + 8, outline=hover_col, width=2.0)
            if not nd.is_carbon_plain:
                lbl = nd.label
                tcol = elem_colors.get(lbl, fg)
                pad_x = max(8, len(lbl) * 4 + 3)
                c.create_rectangle(px - pad_x, py - 8, px + pad_x, py + 8, fill=bg, outline="")
                c.create_text(px, py, text=lbl, fill=tcol, font=("TkDefaultFont", 9, "bold"))
            elif not self.sketch.neighbors(nd.id):
                c.create_oval(px - 3, py - 3, px + 3, py + 3, fill=fg, outline="")

        # Draw active freehand trail while dragging
        if len(self._sketch_pen_pts) >= 2:
            pts = []
            for x, y in self._sketch_pen_pts:
                px, py = self._sketch_to_px(x, y)
                pts.extend([px, py])
            c.create_line(*pts, fill=hover_col, width=2.0, smooth=True, tags="trail")

    def _on_sketch_motion(self, ev):
        sx, sy = self._px_to_sketch(ev.x, ev.y)
        nd = self.sketch.find_nearest_node(sx, sy, max_dist=0.45)
        bd = None if nd is not None else self.sketch.find_nearest_bond(sx, sy, max_dist=0.35)
        new_hn = nd.id if nd else None
        new_hb = (bd.a, bd.b) if bd else None
        if new_hn != self._sketch_hover_node or new_hb != self._sketch_hover_bond:
            self._sketch_hover_node = new_hn
            self._sketch_hover_bond = new_hb
            self._draw_sketch_canvas()

    def _on_sketch_double_click(self, ev):
        sx, sy = self._px_to_sketch(ev.x, ev.y)
        nd = self.sketch.find_nearest_node(sx, sy, max_dist=0.50)
        if nd is not None:
            self._open_inline_2d_label_editor(nd, ev.x, ev.y)

    def _dismiss_inline_2d_popup(self):
        pop = self._inline_2d_popup
        self._inline_2d_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except tk.TclError:
                pass

    def _open_inline_2d_label_editor(self, node: ske.SketchNode, px: int, py: int):
        self._dismiss_inline_2d_popup()
        cw = max(120, self.sketch_canvas.winfo_width())
        ch = max(120, self.sketch_canvas.winfo_height())
        fx = max(6, min(cw - 130, int(px) + 6))
        fy = max(6, min(ch - 36, int(py) - 12))

        frame = ttk.Frame(self.sketch_canvas, padding=(2, 2), relief="solid", borderwidth=1)
        frame.place(x=fx, y=fy)
        self._inline_2d_popup = frame
        var = tk.StringVar(value=node.label)
        ent = ttk.Entry(frame, textvariable=var, width=9)
        ent.pack(side="left")
        ent.select_range(0, tk.END)

        def _commit(_ev=None):
            txt = var.get().strip()
            self._dismiss_inline_2d_popup()
            if not txt:
                return
            try:
                ske.resolve_group_label(txt)
            except ValueError as exc:
                self.v_feedback.set(str(exc))
                return
            node.label = txt
            self._on_sketch_changed(f"Set 2D vertex label to {txt}.")

        ent.bind("<Return>", _commit)
        ent.bind("<Escape>", lambda _e: self._dismiss_inline_2d_popup())
        ent.bind("<FocusOut>", lambda _e: self.main_frame.after(120, self._dismiss_inline_2d_popup))
        ent.focus_set()

    def _on_sketch_press(self, ev):
        self._dismiss_inline_2d_popup()
        tool = self.v_draw_tool.get()
        sx, sy = self._px_to_sketch(ev.x, ev.y)
        hit_n = self.sketch.find_nearest_node(sx, sy, max_dist=0.45)
        hit_b = None if hit_n is not None else self.sketch.find_nearest_bond(sx, sy, max_dist=0.36)

        if tool == "pen":
            self._sketch_pen_pts = [(sx, sy)]
            return

        if tool == "erase":
            if hit_n is not None:
                self.sketch.delete_node(hit_n.id)
                self._sketch_hover_node = None
                self._on_sketch_changed("Deleted atom.")
            elif hit_b is not None:
                self.sketch.delete_bond(hit_b.a, hit_b.b)
                self._sketch_hover_bond = None
                self._on_sketch_changed("Cut bond.")
            return

        if tool == "label":
            if hit_n is not None:
                self._open_inline_2d_label_editor(hit_n, ev.x, ev.y)
            return

        if tool in ("benzene", "ring6", "ring5", "ring3"):
            spec = {"benzene": (6, True), "ring6": (6, False), "ring5": (5, False), "ring3": (3, False)}[tool]
            ske.stamp_ring(
                self.sketch,
                ring_size=spec[0],
                aromatic=spec[1],
                center_xy=(sx, sy),
                target_bond=hit_b,
                target_node=hit_n,
            )
            if len(self.sketch.nodes) <= spec[0]:
                self._fit_sketch_view()
            self._on_sketch_changed(f"Added {tool}.")
            return

        # "bond" tool: remember start node (or create one)
        if hit_b is not None:
            hit_b.order = 1 if hit_b.order >= 3 else hit_b.order + 1
            self._sketch_drag_start_id = None
            self._on_sketch_changed(f"Bond order set to {hit_b.order}.")
            return
        if hit_n is not None:
            self._sketch_drag_start_id = hit_n.id
        else:
            nd = self.sketch.add_node(sx, sy, label="C")
            self._sketch_drag_start_id = nd.id
            self._draw_sketch_canvas()

    def _on_sketch_drag(self, ev):
        tool = self.v_draw_tool.get()
        sx, sy = self._px_to_sketch(ev.x, ev.y)
        if tool == "pen":
            if not self._sketch_pen_pts or math.hypot(sx - self._sketch_pen_pts[-1][0], sy - self._sketch_pen_pts[-1][1]) >= 0.10:
                self._sketch_pen_pts.append((sx, sy))
                self._draw_sketch_canvas()
        elif tool == "bond" and self._sketch_drag_start_id is not None:
            na = self.sketch.node_by_id(self._sketch_drag_start_id)
            if na is not None:
                self._draw_sketch_canvas()
                x1, y1 = self._sketch_to_px(na.x, na.y)
                self.sketch_canvas.create_line(x1, y1, ev.x, ev.y, fill="#0284c7", width=2.0, dash=(4, 2))

    def _on_sketch_release(self, ev):
        tool = self.v_draw_tool.get()
        sx, sy = self._px_to_sketch(ev.x, ev.y)
        if tool == "pen":
            pts = self._sketch_pen_pts
            self._sketch_pen_pts = []
            if len(pts) >= 2:
                msg = ske.recognize_freehand_stroke(pts, self.sketch)
                self._on_sketch_changed(msg)
            else:
                self._draw_sketch_canvas()
            return

        if tool == "bond" and self._sketch_drag_start_id is not None:
            start_n = self.sketch.node_by_id(self._sketch_drag_start_id)
            self._sketch_drag_start_id = None
            if start_n is None:
                return
            dist = math.hypot(sx - start_n.x, sy - start_n.y)
            if dist < 0.35:
                # Single click on a vertex -> sprout bond at 120 deg in cleanest open direction
                nbs = [self.sketch.node_by_id(nid) for nid in self.sketch.neighbors(start_n.id)]
                nbs = [x for x in nbs if x is not None]
                if not nbs:
                    ang = math.radians(30.0)
                elif len(nbs) == 1:
                    base = math.atan2(start_n.y - nbs[0].y, start_n.x - nbs[0].x)
                    ang = base + math.radians(60.0)
                else:
                    vx = sum(x.x - start_n.x for x in nbs)
                    vy = sum(x.y - start_n.y for x in nbs)
                    ang = math.atan2(-vy, -vx)
                nx = start_n.x + ske.STANDARD_BOND_LEN * math.cos(ang)
                ny = start_n.y + ske.STANDARD_BOND_LEN * math.sin(ang)
                end_n = self.sketch.find_nearest_node(nx, ny, max_dist=0.35) or self.sketch.add_node(nx, ny, label="C")
            else:
                hit_end = self.sketch.find_nearest_node(sx, sy, max_dist=0.45)
                if hit_end is not None and hit_end.id != start_n.id:
                    end_n = hit_end
                else:
                    dx, dy = (sx - start_n.x) / dist, (sy - start_n.y) / dist
                    end_n = self.sketch.add_node(start_n.x + dx * ske.STANDARD_BOND_LEN, start_n.y + dy * ske.STANDARD_BOND_LEN, label="C")
            self.sketch.add_or_cycle_bond(start_n.id, end_n.id, order=1)
            self._on_sketch_changed("Added bond.")

    def cleanup(self):
        try:
            if getattr(self, "dock_terminal", None) is not None:
                self.dock_terminal.close(show_placeholder=False)
        except Exception:
            pass
        super().cleanup()
