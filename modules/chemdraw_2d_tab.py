"""Clean, minimal 2D ChemDraw Preview, ReShiki/CDXML Export & Slide Canvas for Publication Studio."""

from __future__ import annotations

import base64
import copy
import os
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import numpy as np
from PIL import Image, ImageTk

from modules import cylview_bridge
from modules.chemdraw_2d_engine import (
    CHEMDRAW_PRESETS,
    ChemDrawStyle,
    SlideDocument,
    SlideItem,
    Structure2D,
    _compute_2d_transform,
    copy_image_to_clipboard,
    export_structure_2d_cdxml,
    has_rdkit_available,
    launch_in_reshiki,
    new_item_id,
    paste_from_clipboard,
    publication_scene_to_structure_2d,
    render_slide_image,
    render_structure_2d_image,
    render_structure_2d_svg,
    xyz_to_structure_2d,
)
from modules.publication_renderer import PublicationScene, render_publication_image

_CD_PRESET_KEY_TO_LABEL = {k: v["label"] for k, v in CHEMDRAW_PRESETS.items()}
_CD_PRESET_LABEL_TO_KEY = {v["label"]: k for k, v in CHEMDRAW_PRESETS.items()}


class _CollapsibleSection(ttk.Frame):
    """Clickable collapsible accordion drawer (`▸ Title` / `▾ Title`)."""

    def __init__(
        self,
        parent,
        title: str,
        *,
        expanded: bool = False,
        on_toggle=None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self.is_open = bool(expanded)
        self._on_toggle = on_toggle

        self.header_btn = ttk.Button(
            self,
            text=self._label_text(),
            command=self.toggle,
        )
        self.header_btn.pack(fill=tk.X)

        self.body = ttk.Frame(self, padding=(8, 6, 4, 8))
        if self.is_open:
            self.body.pack(fill=tk.X, expand=True)

    def _label_text(self) -> str:
        arrow = "▾" if self.is_open else "▸"
        return f" {arrow}  {self._title}"

    def set_open(self, state: bool) -> None:
        state = bool(state)
        if state == self.is_open:
            return
        self.is_open = state
        self.header_btn.configure(text=self._label_text())
        if self.is_open:
            self.body.pack(fill=tk.X, expand=True)
        else:
            self.body.pack_forget()
        if callable(self._on_toggle):
            self._on_toggle()

    def toggle(self) -> None:
        self.set_open(not self.is_open)


class ChemDraw2DTab:
    """Clean 2D ChemDraw conversion preview + ReShiki/PPT clipboard + Slide Canvas."""

    MAX_UNDO = 60

    def __init__(
        self,
        parent: ttk.Frame,
        *,
        studio,
        scroll_h_cls,
        scroll_v_cls,
    ) -> None:
        self.parent = parent
        self.studio = studio
        self._scroll_h_cls = scroll_h_cls
        self._scroll_v_cls = scroll_v_cls

        self.style = ChemDrawStyle()
        self.struct = Structure2D(title="Untitled Structure")
        self.slide = SlideDocument()

        self.view_mode = "2d"  # "2d" | "slide"
        self._selected_slide_id: str | None = None
        self._slide_rect_px: tuple[int, int, int, int] = (0, 0, 100, 100)

        self._drag_mode: str | None = None
        self._drag_atom_idx: int | None = None
        self._hover_atom_idx: int | None = None
        self._drag_last: tuple[int, int] | None = None
        self._slide_drag_origin: tuple[float, float, float, float] | None = None
        self._pending_undo: tuple[str, dict] | None = None
        self._undo_stack: list[tuple[str, dict]] = []
        self._redo_stack: list[tuple[str, dict]] = []

        self._2d_pts_cache: np.ndarray | None = None
        self._photo_ref = None
        self._syncing_vars = False
        self._synced_once = False
        self._is_dark = False
        self._status_var = tk.StringVar(value="Ready — Sync from 3D or Load .xyz / .out.")

        self._build_ui()

    # ------------------------------------------------------------------
    # Undo / Redo Snapshot Helpers
    # ------------------------------------------------------------------
    def _snapshot(self) -> dict:
        return {
            "struct": self.struct.to_dict(),
            "style": {
                "preset": self.style.preset,
                "bond_width_scale": self.style.bond_width_scale,
                "font_scale": self.style.font_scale,
                "show_terminal_ch3": self.style.show_terminal_ch3,
                "condense_groups": self.style.condense_groups,
                "auto_stereo_wedges": self.style.auto_stereo_wedges,
                "show_ts_distances": self.style.show_ts_distances,
                "aromatic_circles": self.style.aromatic_circles,
                "relax_overlaps": self.style.relax_overlaps,
                "transparent_bg": self.style.transparent_bg,
            },
            "slide": self.slide.clone_metadata(),
            "view_mode": self.view_mode,
        }

    def _restore(self, snap: dict) -> None:
        self.struct = Structure2D.from_dict(snap["struct"])
        self.style = ChemDrawStyle.from_dict(snap["style"])
        self.slide = snap["slide"].clone_metadata()
        self.view_mode = snap.get("view_mode", self.view_mode)
        self._sync_vars_from_state()
        self._update_mode_buttons()
        self._redraw_canvas()

    def session_state(self) -> dict:
        """The drawing and the slide as JSON types, for the saved session."""
        snap = self._snapshot()
        items = []
        for it in self.slide.items:
            row = {k: v for k, v in vars(it).items() if not k.startswith("_") and k != "image_png_bytes"}
            if it.image_png_bytes:
                # Pictures do not change, so each one is only turned into text once
                if getattr(it, "_as_text", (None,))[0] is not it.image_png_bytes:
                    it._as_text = (it.image_png_bytes, base64.b64encode(it.image_png_bytes).decode("ascii"))
                row["image"] = it._as_text[1]
            items.append(row)
        snap["slide"] = {"aspect": self.slide.aspect, "bg_color": self.slide.bg_color, "items": items}
        snap["synced"] = self._synced_once
        return snap

    def restore_session(self, snap: dict) -> None:
        slide = SlideDocument(aspect=snap["slide"]["aspect"], bg_color=snap["slide"]["bg_color"])
        for row in snap["slide"]["items"]:
            row = dict(row)
            image = row.pop("image", None)
            slide.items.append(SlideItem(**row, image_png_bytes=base64.b64decode(image) if image else None))
        self._restore({**snap, "slide": slide})
        self._synced_once = bool(snap.get("synced"))

    def _push_undo(self, label: str) -> None:
        self._undo_stack.append((label, self._snapshot()))
        if len(self._undo_stack) > self.MAX_UNDO:
            self._undo_stack = self._undo_stack[-self.MAX_UNDO :]
        self._redo_stack.clear()
        self._update_undo_buttons()

    def _begin_gesture_undo(self, label: str) -> None:
        if self._pending_undo is None:
            self._pending_undo = (label, self._snapshot())

    def _commit_gesture_undo(self) -> None:
        if self._pending_undo is None:
            return
        label, snap = self._pending_undo
        self._pending_undo = None
        if snap != self._snapshot():
            self._undo_stack.append((label, snap))
            if len(self._undo_stack) > self.MAX_UNDO:
                self._undo_stack = self._undo_stack[-self.MAX_UNDO :]
            self._redo_stack.clear()
            self._update_undo_buttons()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        label, prev = self._undo_stack.pop()
        self._redo_stack.append((label, self._snapshot()))
        self._restore(prev)
        self._update_undo_buttons()
        self._status_var.set(f"Undid: {label}")
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        label, nxt = self._redo_stack.pop()
        self._undo_stack.append((label, self._snapshot()))
        self._restore(nxt)
        self._update_undo_buttons()
        self._status_var.set(f"Redid: {label}")
        return True

    def _update_undo_buttons(self) -> None:
        if hasattr(self, "btn_cd_undo"):
            self.btn_cd_undo.config(state=tk.NORMAL if self._undo_stack else tk.DISABLED)
        if hasattr(self, "btn_cd_redo"):
            self.btn_cd_redo.config(state=tk.NORMAL if self._redo_stack else tk.DISABLED)

    # ------------------------------------------------------------------
    # Clean Essential UI + Expandable Drawers
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        bg_main = self.studio._current_bg_hex()

        # Single compact top toolbar (essentials only; menus for Load & Export)
        top_strip = self._scroll_h_cls(self.parent, bg=bg_main)
        top_strip.pack(fill=tk.X, pady=(0, 6))
        self.studio._scroll_containers.append(top_strip)
        bar = top_strip.inner

        # Load dropdown
        mb_load = ttk.Menubutton(bar, text="Load")
        m_load = tk.Menu(mb_load, tearoff=False)
        m_load.add_command(label="Load .xyz / ORCA .out...", command=self._load_file_dialog)
        m_load.add_command(label="Sync from 3D Tab", command=lambda: self.sync_from_3d(push_undo=True))
        m_load.add_command(label="Auto-Align Flat", command=self._auto_align_flat)
        mb_load["menu"] = m_load
        mb_load.pack(side=tk.LEFT, padx=(0, 8))

        # Mode switch (2D Preview | Slide)
        self.btn_mode_2d = ttk.Button(bar, text="2D Preview", command=lambda: self.set_view_mode("2d"))
        self.btn_mode_2d.pack(side=tk.LEFT, padx=(0, 2))
        self.btn_mode_slide = ttk.Button(bar, text="Slide", command=lambda: self.set_view_mode("slide"))
        self.btn_mode_slide.pack(side=tk.LEFT, padx=(0, 10))

        # Core PPT Copy / Paste
        ttk.Button(bar, text="Copy to PPT", command=self.copy_active_to_ppt).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="Paste from PPT", command=self.paste_from_ppt_or_clipboard).pack(side=tk.LEFT, padx=(0, 8))

        # Export dropdown
        mb_exp = ttk.Menubutton(bar, text="Export")
        m_exp = tk.Menu(mb_exp, tearoff=False)
        m_exp.add_command(label="ChemDraw XML (.cdxml)...", command=self._export_cdxml_dialog)
        m_exp.add_command(label="Vector SVG (.svg)...", command=self._export_svg_dialog)
        m_exp.add_command(label="600 DPI PNG / TIFF / PDF...", command=self._export_raster_dialog)
        m_exp.add_separator()
        m_exp.add_command(label="Copy .cdxml XML", command=self._copy_cdxml_text)
        m_exp.add_command(label="Open in ReShiki...", command=self._open_in_reshiki)
        mb_exp["menu"] = m_exp
        mb_exp.pack(side=tk.LEFT)

        # Right-aligned Undo / Redo
        self.btn_cd_redo = ttk.Button(bar, text="Redo", command=self.redo, state=tk.DISABLED, width=6)
        self.btn_cd_redo.pack(side=tk.RIGHT, padx=(2, 0))
        self.btn_cd_undo = ttk.Button(bar, text="Undo", command=self.undo, state=tk.DISABLED, width=6)
        self.btn_cd_undo.pack(side=tk.RIGHT)

        # Main Split: Spacious Preview Canvas (~78%) + Slim Sidebar (~280px)
        paned = ttk.PanedWindow(self.parent, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(paned, padding=(0, 0, 6, 0))
        right_wrap = ttk.Frame(paned, width=285)
        paned.add(left, weight=4)
        paned.add(right_wrap, weight=1)

        # Interactive Canvas
        canvas_frame = ttk.Frame(left)
        canvas_frame.pack(fill=tk.BOTH, expand=True)
        self.canvas = tk.Canvas(canvas_frame, bg="#e2e8f0", highlightthickness=1, highlightbackground="#94a3b8")
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)
        self.canvas.bind("<Leave>", self._on_canvas_leave)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind("<Configure>", lambda _e: self._redraw_canvas())

        # Contextual Slide Quick Strip (ONLY packed when Slide mode is active)
        self._slide_quick_bar = ttk.Frame(left, padding=(0, 4, 0, 0))
        ttk.Button(self._slide_quick_bar, text="+ 2D", command=self.add_current_2d_to_slide, width=6).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(self._slide_quick_bar, text="+ 3D", command=self.add_current_3d_to_slide, width=6).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(self._slide_quick_bar, text="+ Arrow", command=self._add_arrow_dialog, width=8).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(self._slide_quick_bar, text="+ Text", command=self._add_text_dialog, width=7).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(self._slide_quick_bar, text="Front", command=self._bring_selected_front, width=6).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(self._slide_quick_bar, text="Delete", command=self.delete_selected_slide_item, width=7).pack(side=tk.LEFT)

        ttk.Label(left, textvariable=self._status_var, foreground="#64748b").pack(anchor="w", pady=(4, 0))

        # Slim Scrollable Right Sidebar
        self._scroll_right = self._scroll_v_cls(right_wrap, bg=bg_main, padding=(2, 0, 6, 4))
        self._scroll_right.pack(fill=tk.BOTH, expand=True)
        self.studio._scroll_containers.append(self._scroll_right)
        insp = self._scroll_right.inner

        # 1) Essential Quick Panel (always visible, max 4 actions)
        ess = ttk.LabelFrame(insp, text="Quick Controls", padding=8)
        ess.pack(fill=tk.X, pady=(0, 8))

        r_sty = ttk.Frame(ess)
        r_sty.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r_sty, text="Style:").pack(side=tk.LEFT)
        self.var_cd_preset = tk.StringVar(value=CHEMDRAW_PRESETS["acs_1996"]["label"])
        cb_p = ttk.Combobox(
            r_sty, textvariable=self.var_cd_preset,
            values=[v["label"] for v in CHEMDRAW_PRESETS.values()], state="readonly",
        )
        cb_p.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_p.bind("<<ComboboxSelected>>", lambda _e: self._on_style_option_changed("Change 2D Preset"))

        ess_row = ttk.Frame(ess)
        ess_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(ess_row, text="Auto-Align", command=self._auto_align_flat).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        ttk.Button(ess_row, text="+ Add to Slide", command=self.add_current_2d_to_slide).pack(side=tk.LEFT, expand=True, fill=tk.X)

        ttk.Button(ess, text="Open in ReShiki", command=self._open_in_reshiki).pack(fill=tk.X)

        # 2) Expandable Drawers (all collapsed by default so UI stays ultra-clean)
        self.sec_options = _CollapsibleSection(
            insp, "2D Style & Options", expanded=False, on_toggle=self._scroll_right._schedule_sync,
        )
        self.sec_options.pack(fill=tk.X, pady=(0, 6))
        self._populate_options_drawer(self.sec_options.body)

        self.sec_slide = _CollapsibleSection(
            insp, "Slide Controls", expanded=False, on_toggle=self._scroll_right._schedule_sync,
        )
        self.sec_slide.pack(fill=tk.X, pady=(0, 6))
        self._populate_slide_drawer(self.sec_slide.body)

        self.sec_export = _CollapsibleSection(
            insp, "Export & Formats", expanded=False, on_toggle=self._scroll_right._schedule_sync,
        )
        self.sec_export.pack(fill=tk.X, pady=(0, 6))
        self._populate_export_drawer(self.sec_export.body)

        self._sync_vars_from_state()
        self._update_mode_buttons()

    def _populate_options_drawer(self, box: ttk.Frame) -> None:
        r1 = ttk.Frame(box)
        r1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(r1, text="Layout:").pack(side=tk.LEFT)
        engines = ["3D Projection (TS/Metal)"]
        if has_rdkit_available():
            engines.append("RDKit Flat 2D")
        self.var_layout_engine = tk.StringVar(value=engines[0])
        cb_e = ttk.Combobox(r1, textvariable=self.var_layout_engine, values=engines, state="readonly")
        cb_e.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_e.bind("<<ComboboxSelected>>", lambda _e: self.reconvert_from_raw(push_undo=True))

        self.var_wedges = tk.BooleanVar(value=True)
        self.var_condense = tk.BooleanVar(value=True)
        self.var_ch3 = tk.BooleanVar(value=True)
        self.var_ts_dist = tk.BooleanVar(value=True)
        self.var_relax = tk.BooleanVar(value=True)
        self.var_arom = tk.BooleanVar(value=False)
        self.var_trans = tk.BooleanVar(value=False)

        for var, txt, need_reconvert in (
            (self.var_wedges, "Auto 3D Wedges & Hashes", True),
            (self.var_condense, "Condense OH / NH₂ Groups", True),
            (self.var_ch3, "Show Terminal CH₃", True),
            (self.var_ts_dist, "Show TS Distances (Å)", True),
            (self.var_relax, "Relax Label Overlaps", True),
            (self.var_arom, "Aromatic Ring Circles", True),
            (self.var_trans, "Transparent PNG Bg", False),
        ):
            cmd = (lambda nr=need_reconvert: self._on_check_changed(nr))
            ttk.Checkbutton(box, text=txt, variable=var, command=cmd).pack(anchor="w", pady=1)

        s1 = ttk.Frame(box)
        s1.pack(fill=tk.X, pady=(6, 2))
        ttk.Label(s1, text="Bond Width", width=10).pack(side=tk.LEFT)
        self.var_bond_w = tk.DoubleVar(value=1.0)
        sc1 = ttk.Scale(s1, from_=0.6, to=1.8, variable=self.var_bond_w, command=lambda _v: self._on_slider_drag())
        sc1.pack(side=tk.LEFT, fill=tk.X, expand=True)
        sc1.bind("<ButtonPress-1>", lambda _e: self._begin_gesture_undo("Adjust 2D Bond Width"))
        sc1.bind("<ButtonRelease-1>", lambda _e: self._commit_gesture_undo())

        s2 = ttk.Frame(box)
        s2.pack(fill=tk.X, pady=2)
        ttk.Label(s2, text="Label Size", width=10).pack(side=tk.LEFT)
        self.var_font_s = tk.DoubleVar(value=1.0)
        sc2 = ttk.Scale(s2, from_=0.7, to=1.5, variable=self.var_font_s, command=lambda _v: self._on_slider_drag())
        sc2.pack(side=tk.LEFT, fill=tk.X, expand=True)
        sc2.bind("<ButtonPress-1>", lambda _e: self._begin_gesture_undo("Adjust 2D Label Size"))
        sc2.bind("<ButtonRelease-1>", lambda _e: self._commit_gesture_undo())

    def _populate_slide_drawer(self, box: ttk.Frame) -> None:
        r0 = ttk.Frame(box)
        r0.pack(fill=tk.X, pady=2)
        ttk.Label(r0, text="Aspect:").pack(side=tk.LEFT)
        self.var_slide_aspect = tk.StringVar(value="16:9 Widescreen")
        cb_a = ttk.Combobox(
            r0, textvariable=self.var_slide_aspect,
            values=["16:9 Widescreen", "4:3 Standard"], state="readonly",
        )
        cb_a.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_a.bind("<<ComboboxSelected>>", lambda _e: self._on_slide_opt_changed())

        r1 = ttk.Frame(box)
        r1.pack(fill=tk.X, pady=2)
        ttk.Label(r1, text="Slide Bg:").pack(side=tk.LEFT)
        self.var_slide_bg = tk.StringVar(value="White Slide")
        cb_b = ttk.Combobox(
            r1, textvariable=self.var_slide_bg,
            values=["White Slide", "Dark Slide (#0f172a)"], state="readonly",
        )
        cb_b.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_b.bind("<<ComboboxSelected>>", lambda _e: self._on_slide_opt_changed())

        g1 = ttk.Frame(box)
        g1.pack(fill=tk.X, pady=(6, 3))
        ttk.Button(g1, text="+ 3D Render", command=self.add_current_3d_to_slide).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        ttk.Button(g1, text="+ Arrow", command=self._add_arrow_dialog).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        ttk.Button(g1, text="+ Text", command=self._add_text_dialog).pack(side=tk.LEFT, expand=True, fill=tk.X)

        g2 = ttk.Frame(box)
        g2.pack(fill=tk.X)
        ttk.Button(g2, text="Bring Front", command=self._bring_selected_front).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        ttk.Button(g2, text="Delete Item", command=self.delete_selected_slide_item).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        ttk.Button(g2, text="Clear Slide", command=self._clear_slide).pack(side=tk.LEFT, expand=True, fill=tk.X)

    def _populate_export_drawer(self, box: ttk.Frame) -> None:
        ttk.Button(box, text="Export ChemDraw (.cdxml)...", command=self._export_cdxml_dialog).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(box, text="Export Vector (.svg)...", command=self._export_svg_dialog).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(box, text="Export 600 DPI PNG / TIFF...", command=self._export_raster_dialog).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(box, text="Copy ChemDraw XML (.cdxml)", command=self._copy_cdxml_text).pack(fill=tk.X)

    # ------------------------------------------------------------------
    # State Sync & Conversions
    # ------------------------------------------------------------------
    def _sync_vars_from_state(self) -> None:
        self._syncing_vars = True
        try:
            self.var_cd_preset.set(_CD_PRESET_KEY_TO_LABEL.get(self.style.preset, CHEMDRAW_PRESETS["acs_1996"]["label"]))
            self.var_wedges.set(self.style.auto_stereo_wedges)
            self.var_condense.set(self.style.condense_groups)
            self.var_ch3.set(self.style.show_terminal_ch3)
            self.var_ts_dist.set(self.style.show_ts_distances)
            self.var_relax.set(self.style.relax_overlaps)
            self.var_arom.set(self.style.aromatic_circles)
            self.var_trans.set(self.style.transparent_bg)
            self.var_bond_w.set(self.style.bond_width_scale)
            self.var_font_s.set(self.style.font_scale)
            self.var_slide_aspect.set("4:3 Standard" if self.slide.aspect == "4:3" else "16:9 Widescreen")
            self.var_slide_bg.set("Dark Slide (#0f172a)" if self.slide.bg_color == "#0f172a" else "White Slide")
        finally:
            self._syncing_vars = False

    def _read_style_from_vars(self) -> None:
        if self._syncing_vars:
            return
        self.style.preset = _CD_PRESET_LABEL_TO_KEY.get(self.var_cd_preset.get(), "acs_1996")
        self.style.auto_stereo_wedges = bool(self.var_wedges.get())
        self.style.condense_groups = bool(self.var_condense.get())
        self.style.show_terminal_ch3 = bool(self.var_ch3.get())
        self.style.show_ts_distances = bool(self.var_ts_dist.get())
        self.style.relax_overlaps = bool(self.var_relax.get())
        self.style.aromatic_circles = bool(self.var_arom.get())
        self.style.transparent_bg = bool(self.var_trans.get())
        self.style.bond_width_scale = float(self.var_bond_w.get())
        self.style.font_scale = float(self.var_font_s.get())

    def sync_from_3d(self, *, push_undo: bool = True) -> None:
        scene = self.studio.scene
        if not scene.rows:
            return
        if push_undo and self._synced_once:
            self._push_undo("Sync from 3D Tab")
        self._read_style_from_vars()
        eng = "rdkit_flat" if "RDKit" in self.var_layout_engine.get() else "3d_proj"
        self.struct = publication_scene_to_structure_2d(
            scene, auto_align=False, layout_engine=eng, style=self.style,
        )
        self._synced_once = True
        vis_n = sum(1 for a in self.struct.atoms if a.visible)
        self._status_var.set(f"{self.struct.title}: {vis_n} skeletal atoms, {len(self.struct.bonds)} bonds — drag empty canvas to rotate, hover atom to move.")
        self._redraw_canvas()

    def ensure_initial_sync(self) -> None:
        if not self._synced_once and self.studio.scene.rows:
            self.sync_from_3d(push_undo=False)

    def reconvert_from_raw(self, *, push_undo: bool = True) -> None:
        if not self.struct.raw_rows:
            self.sync_from_3d(push_undo=push_undo)
            return
        if push_undo:
            self._push_undo("Reconvert 2D Structure")
        self._read_style_from_vars()
        eng = "rdkit_flat" if "RDKit" in self.var_layout_engine.get() else "3d_proj"
        scene = self.studio.scene
        use_scene_bonds = (len(scene.rows) == len(self.struct.raw_rows))
        self.struct = xyz_to_structure_2d(
            self.struct.raw_rows,
            ts_bonds=scene.ts_bonds if use_scene_bonds else None,
            styled_bonds=scene.styled_bonds if use_scene_bonds else None,
            yaw=self.struct.yaw,
            pitch=self.struct.pitch,
            roll=self.struct.roll,
            auto_align=False,
            layout_engine=eng,
            style=self.style,
            title=self.struct.title,
            source_path=self.struct.source_path,
        )
        self._redraw_canvas()

    def _auto_align_flat(self) -> None:
        if not self.struct.raw_rows:
            self.ensure_initial_sync()
        if not self.struct.raw_rows:
            return
        self._push_undo("Auto-Align Best 2D Plane")
        self._read_style_from_vars()
        eng = "rdkit_flat" if "RDKit" in self.var_layout_engine.get() else "3d_proj"
        scene = self.studio.scene
        use_scene_bonds = (len(scene.rows) == len(self.struct.raw_rows))
        self.struct = xyz_to_structure_2d(
            self.struct.raw_rows,
            ts_bonds=scene.ts_bonds if use_scene_bonds else None,
            styled_bonds=scene.styled_bonds if use_scene_bonds else None,
            auto_align=True,
            layout_engine=eng,
            style=self.style,
            title=self.struct.title,
            source_path=self.struct.source_path,
        )
        self.set_view_mode("2d")
        self._status_var.set("Auto-aligned structure to optimal 2D plane.")

    def _load_file_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Load Structure (.xyz or ORCA .out) for 2D ChemDraw",
            filetypes=[("Chemistry Structures", "*.xyz *.out *.log *.mol *.sdf"), ("All Files", "*.*")],
            parent=self.parent,
        )
        if not path:
            return
        try:
            rows = cylview_bridge.parse_xyz_file(path)
        except Exception as exc:
            messagebox.showerror("Load Error", str(exc), parent=self.parent)
            return
        if not rows:
            messagebox.showerror("Load Error", f"No atomic coordinates found in:\n{os.path.basename(path)}", parent=self.parent)
            return

        self._push_undo("Load Structure for 2D")
        self._read_style_from_vars()
        title = os.path.splitext(os.path.basename(path))[0]
        eng = "rdkit_flat" if "RDKit" in self.var_layout_engine.get() else "3d_proj"
        self.struct = xyz_to_structure_2d(
            rows,
            auto_align=True,
            layout_engine=eng,
            style=self.style,
            title=title,
            source_path=path,
        )
        self._synced_once = True
        self.set_view_mode("2d")
        vis_n = sum(1 for a in self.struct.atoms if a.visible)
        self._status_var.set(f"Loaded & converted {title} ({vis_n} skeletal atoms, {len(self.struct.bonds)} bonds).")

    def _on_style_option_changed(self, label: str) -> None:
        self._push_undo(label)
        self._read_style_from_vars()
        self._redraw_canvas()

    def _on_check_changed(self, need_reconvert: bool) -> None:
        if need_reconvert:
            self.reconvert_from_raw(push_undo=True)
        else:
            self._push_undo("Toggle Transparent Background")
            self._read_style_from_vars()
            self._redraw_canvas()

    def _on_slider_drag(self) -> None:
        self._read_style_from_vars()
        self._redraw_canvas()

    def _on_slide_opt_changed(self) -> None:
        self._push_undo("Change Slide Layout")
        self.slide.aspect = "4:3" if "4:3" in self.var_slide_aspect.get() else "16:9"
        self.slide.bg_color = "#0f172a" if "Dark" in self.var_slide_bg.get() else "#ffffff"
        self._redraw_canvas()

    # ------------------------------------------------------------------
    # View Mode & Clean Spotless Canvas Rendering
    # ------------------------------------------------------------------
    def set_view_mode(self, mode: str) -> None:
        self.view_mode = "slide" if mode == "slide" else "2d"
        self._update_mode_buttons()
        self._redraw_canvas()

    def _update_mode_buttons(self) -> None:
        if not hasattr(self, "btn_mode_2d"):
            return
        self.btn_mode_2d.state(["pressed"] if self.view_mode == "2d" else ["!pressed"])
        self.btn_mode_slide.state(["pressed"] if self.view_mode == "slide" else ["!pressed"])
        if hasattr(self, "_slide_quick_bar"):
            if self.view_mode == "slide":
                self._slide_quick_bar.pack(fill=tk.X)
            else:
                self._slide_quick_bar.pack_forget()

    def apply_app_theme(self, theme: dict | None) -> None:
        self._is_dark = bool(theme and str(theme.get("mode", "")).lower() == "dark")
        self._redraw_canvas()

    def _draw_hover_ring(self) -> None:
        """Draw only ONE subtle highlight ring around the hovered/dragged atom (no clutter dots!)."""
        self.canvas.delete("hover_ring")
        if self.view_mode != "2d" or self._2d_pts_cache is None:
            return
        idx = self._drag_atom_idx if self._drag_atom_idx is not None else self._hover_atom_idx
        if idx is None or not (0 <= idx < len(self.struct.atoms)):
            return
        a = self.struct.atoms[idx]
        if not a.visible:
            return
        ax, ay = float(self._2d_pts_cache[idx, 0]), float(self._2d_pts_cache[idx, 1])
        col = "#dc2626" if a.is_ts_protected else "#2563eb"
        self.canvas.create_oval(
            ax - 9, ay - 9, ax + 9, ay + 9,
            outline=col, width=2, tags=("hover_ring",),
        )

    def _redraw_canvas(self) -> None:
        if not hasattr(self, "canvas") or not self.canvas.winfo_exists():
            return
        w = max(240, int(self.canvas.winfo_width() or 760))
        h = max(200, int(self.canvas.winfo_height() or 540))

        self.canvas.delete("all")
        if self.view_mode == "2d":
            self.canvas.configure(bg="#1e293b" if self._is_dark else "#e2e8f0")
            pad = 14
            pw, ph = max(120, w - 2 * pad), max(120, h - 2 * pad)
            st_vis = copy.copy(self.style)
            st_vis.transparent_bg = False
            img = render_structure_2d_image(self.struct, st_vis, width_px=pw, height_px=ph, supersample=2)
            self._photo_ref = ImageTk.PhotoImage(img)
            self.canvas.create_image(pad, pad, anchor="nw", image=self._photo_ref)
            self.canvas.create_rectangle(pad, pad, pad + pw, pad + ph, outline="#cbd5e1", width=1)

            pts, _sc, _mb = _compute_2d_transform(self.struct, float(pw), float(ph))
            self._2d_pts_cache = pts + np.array([pad, pad], dtype=np.float64)
            self._draw_hover_ring()
        else:
            self.canvas.configure(bg="#0f172a" if self._is_dark else "#cbd5e1")
            target_ratio = (4.0 / 3.0) if self.slide.aspect == "4:3" else (16.0 / 9.0)
            avail_w, avail_h = max(160, w - 36), max(120, h - 36)
            if avail_w / avail_h > target_ratio:
                sh = avail_h
                sw = int(round(sh * target_ratio))
            else:
                sw = avail_w
                sh = int(round(sw / target_ratio))
            sx0 = (w - sw) // 2
            sy0 = (h - sh) // 2
            self._slide_rect_px = (sx0, sy0, sw, sh)

            self.canvas.create_rectangle(sx0 + 6, sy0 + 6, sx0 + sw + 6, sy0 + sh + 6, fill="#64748b", outline="")
            slide_img = render_slide_image(self.slide, width_px=sw, height_px=sh, transparent_bg=False)
            self._photo_ref = ImageTk.PhotoImage(slide_img)
            self.canvas.create_image(sx0, sy0, anchor="nw", image=self._photo_ref)
            self.canvas.create_rectangle(sx0, sy0, sx0 + sw, sy0 + sh, outline="#475569", width=1)

            if not self.slide.items:
                self.canvas.create_text(
                    sx0 + sw // 2, sy0 + sh // 2,
                    text="PowerPoint Slide Canvas\n\nClick '+ 2D', '+ 3D', '+ Arrow', or press Cmd/Ctrl+V to paste from PowerPoint",
                    fill="#64748b" if self.slide.bg_color == "#ffffff" else "#94a3b8",
                    font=("TkDefaultFont", 12), justify=tk.CENTER,
                )

            sel = self._get_selected_slide_item()
            if sel is not None:
                ix0 = sx0 + sel.x * sw
                iy0 = sy0 + sel.y * sh
                ix1 = ix0 + sel.w * sw
                iy1 = iy0 + sel.h * sh
                self.canvas.create_rectangle(ix0, iy0, ix1, iy1, outline="#2563eb", width=2, dash=(5, 3))
                self.canvas.create_rectangle(ix1 - 6, iy1 - 6, ix1 + 6, iy1 + 6, fill="#2563eb", outline="#ffffff", width=1)

    # ------------------------------------------------------------------
    # Mouse Interactions (Hover Atom Highlight + Rotate/Move + Slide Drag)
    # ------------------------------------------------------------------
    def _find_atom_under_cursor(self, x: float, y: float, max_r: float = 13.0) -> int | None:
        if self._2d_pts_cache is None or not self.struct.atoms:
            return None
        best_idx, best_d = None, max_r
        for a in self.struct.atoms:
            if not a.visible:
                continue
            d = float(np.hypot(x - self._2d_pts_cache[a.idx, 0], y - self._2d_pts_cache[a.idx, 1]))
            if d < best_d:
                best_d = d
                best_idx = a.idx
        return best_idx

    def _on_canvas_motion(self, ev) -> None:
        if self.view_mode != "2d" or self._drag_mode is not None:
            return
        idx = self._find_atom_under_cursor(ev.x, ev.y)
        if idx != self._hover_atom_idx:
            self._hover_atom_idx = idx
            self._draw_hover_ring()

    def _on_canvas_leave(self, _ev) -> None:
        if self._hover_atom_idx is not None:
            self._hover_atom_idx = None
            self._draw_hover_ring()

    def _on_canvas_press(self, ev) -> None:
        self._drag_last = (ev.x, ev.y)
        if self.view_mode == "2d":
            best_idx = self._find_atom_under_cursor(ev.x, ev.y)
            if best_idx is not None:
                self._drag_mode = "atom_2d"
                self._drag_atom_idx = best_idx
                self._begin_gesture_undo("Move 2D Atom")
                return
            if self.struct.raw_rows:
                self._drag_mode = "rotate_2d"
                self._begin_gesture_undo("Rotate 2D Projection")
        else:
            sx0, sy0, sw, sh = self._slide_rect_px
            sel = self._get_selected_slide_item()
            if sel is not None:
                hx, hy = sx0 + (sel.x + sel.w) * sw, sy0 + (sel.y + sel.h) * sh
                if abs(ev.x - hx) <= 10 and abs(ev.y - hy) <= 10:
                    self._drag_mode = "slide_resize"
                    self._slide_drag_origin = (sel.x, sel.y, sel.w, sel.h)
                    self._begin_gesture_undo("Resize Slide Item")
                    return

            clicked_id = None
            for it in reversed(self.slide.items):
                ix0, iy0 = sx0 + it.x * sw, sy0 + it.y * sh
                ix1, iy1 = ix0 + it.w * sw, iy0 + it.h * sh
                if ix0 <= ev.x <= ix1 and iy0 <= ev.y <= iy1:
                    clicked_id = it.item_id
                    break
            self._selected_slide_id = clicked_id
            if clicked_id is not None:
                it = self._get_selected_slide_item()
                self._drag_mode = "slide_move"
                self._slide_drag_origin = (it.x, it.y, it.w, it.h)
                self._begin_gesture_undo("Move Slide Item")
            else:
                self._drag_mode = None
            self._redraw_canvas()

    def _on_canvas_drag(self, ev) -> None:
        if self._drag_last is None or self._drag_mode is None:
            return
        dx = ev.x - self._drag_last[0]
        dy = ev.y - self._drag_last[1]

        if self._drag_mode == "atom_2d" and self._drag_atom_idx is not None:
            self._drag_last = (ev.x, ev.y)
            w = max(120, self.canvas.winfo_width() - 28)
            h = max(120, self.canvas.winfo_height() - 28)
            _pts, scale, _mb = _compute_2d_transform(self.struct, float(w), float(h))
            scale = max(1.0, scale)
            a = self.struct.atoms[self._drag_atom_idx]
            a.x += dx / scale
            a.y -= dy / scale
            self._redraw_canvas()

        elif self._drag_mode == "rotate_2d":
            self._drag_last = (ev.x, ev.y)
            self.struct.yaw += dx * 0.008
            self.struct.pitch = max(-1.55, min(1.55, self.struct.pitch + dy * 0.008))
            self.reconvert_from_raw(push_undo=False)

        elif self._drag_mode == "slide_move" and self._slide_drag_origin is not None:
            sel = self._get_selected_slide_item()
            if sel is None:
                return
            _sx0, _sy0, sw, sh = self._slide_rect_px
            ox, oy, _ow, _oh = self._slide_drag_origin
            sel.x = max(-0.2, min(0.95, ox + dx / max(1.0, float(sw))))
            sel.y = max(-0.2, min(0.95, oy + dy / max(1.0, float(sh))))
            self._redraw_canvas()

        elif self._drag_mode == "slide_resize" and self._slide_drag_origin is not None:
            sel = self._get_selected_slide_item()
            if sel is None:
                return
            _sx0, _sy0, sw, sh = self._slide_rect_px
            ox, oy, ow, oh = self._slide_drag_origin
            sel.w = max(0.06, min(1.2, ow + dx / max(1.0, float(sw))))
            sel.h = max(0.06, min(1.2, oh + dy / max(1.0, float(sh))))
            self._redraw_canvas()

    def _on_canvas_release(self, _ev) -> None:
        self._drag_mode = None
        self._drag_atom_idx = None
        self._drag_last = None
        self._slide_drag_origin = None
        self._commit_gesture_undo()
        self._draw_hover_ring()

    def _on_canvas_double_click(self, _ev) -> None:
        if self.view_mode != "slide":
            return
        sel = self._get_selected_slide_item()
        if sel is None:
            return
        if sel.kind in ("arrow", "text"):
            new_top = simpledialog.askstring("Edit Text", "Top / main text:", initialvalue=sel.text, parent=self.parent)
            if new_top is None:
                return
            self._push_undo("Edit Slide Text")
            sel.text = new_top
            if sel.kind == "arrow":
                new_bot = simpledialog.askstring("Edit Subtext", "Bottom condition / ΔG text:", initialvalue=sel.subtext, parent=self.parent)
                if new_bot is not None:
                    sel.subtext = new_bot
            self._redraw_canvas()

    # ------------------------------------------------------------------
    # Slide Composition & Clipboard Actions
    # ------------------------------------------------------------------
    def _get_selected_slide_item(self) -> SlideItem | None:
        if not self._selected_slide_id:
            return None
        for it in self.slide.items:
            if it.item_id == self._selected_slide_id:
                return it
        return None

    def _next_slide_slot(self, w: float = 0.32, h: float = 0.42) -> tuple[float, float]:
        count = len(self.slide.items)
        x = 0.06 + (count % 3) * 0.30
        y = 0.14 + ((count // 3) % 2) * 0.38
        return min(0.95 - w, x), min(0.95 - h, y)

    def add_current_2d_to_slide(self) -> None:
        self.ensure_initial_sync()
        if not self.struct.atoms:
            return
        self._push_undo("Add 2D Structure to Slide")
        self._read_style_from_vars()
        x, y = self._next_slide_slot(0.32, 0.46)
        item = SlideItem(
            item_id=new_item_id(),
            kind="structure_2d",
            x=x, y=y, w=0.32, h=0.46,
            label=self.struct.title,
            structure_dict=self.struct.to_dict(),
            style_dict={
                "preset": self.style.preset,
                "bond_width_scale": self.style.bond_width_scale,
                "font_scale": self.style.font_scale,
                "show_terminal_ch3": self.style.show_terminal_ch3,
                "condense_groups": self.style.condense_groups,
                "auto_stereo_wedges": self.style.auto_stereo_wedges,
                "show_ts_distances": self.style.show_ts_distances,
                "aromatic_circles": self.style.aromatic_circles,
                "relax_overlaps": self.style.relax_overlaps,
                "transparent_bg": True,
            },
        )
        self.slide.items.append(item)
        self._selected_slide_id = item.item_id
        self.set_view_mode("slide")
        self._status_var.set(f"Added 2D '{self.struct.title}' to Slide Canvas.")

    def add_current_3d_to_slide(self) -> None:
        scene = self.studio.scene
        if not scene.rows:
            messagebox.showwarning("No 3D Structure", "Load a molecule in 3D Molecular Figures first.", parent=self.parent)
            return
        self._push_undo("Add 3D Render to Slide")
        snap = PublicationScene.from_dict(scene.to_dict())
        snap.style.transparent_bg = True
        rgba, _meta = render_publication_image(snap, 900, 680, supersample=2)
        x, y = self._next_slide_slot(0.34, 0.48)
        item = SlideItem(
            item_id=new_item_id(),
            kind="image",
            x=x, y=y, w=0.34, h=0.48,
            label=f"3D: {snap.title}",
        )
        item.set_image(rgba)
        self.slide.items.append(item)
        self._selected_slide_id = item.item_id
        self.set_view_mode("slide")
        self._status_var.set(f"Added transparent 3D render '{snap.title}' to Slide Canvas.")

    def _add_arrow_dialog(self) -> None:
        win = tk.Toplevel(self.parent)
        win.title("Add Reaction Arrow / Plus to Slide")
        win.geometry("360x210")
        win.resizable(False, False)
        win.transient(self.parent.winfo_toplevel())

        f = ttk.Frame(win, padding=12)
        f.pack(fill=tk.BOTH, expand=True)

        ttk.Label(f, text="Arrow Type:").grid(row=0, column=0, sticky="w", pady=4)
        var_kind = tk.StringVar(value="Reaction Arrow (→)")
        ttk.Combobox(
            f, textvariable=var_kind,
            values=["Reaction Arrow (→)", "Equilibrium (⇌)", "Plus (+)"], state="readonly", width=22,
        ).grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(f, text="Text Above:").grid(row=1, column=0, sticky="w", pady=4)
        var_top = tk.StringVar(value="Pd(OAc)₂, Δ")
        ttk.Entry(f, textvariable=var_top).grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(f, text="Text Below:").grid(row=2, column=0, sticky="w", pady=4)
        var_bot = tk.StringVar(value="ΔG‡ = 21.4 kcal/mol")
        ttk.Entry(f, textvariable=var_bot).grid(row=2, column=1, sticky="ew", pady=4)
        f.grid_columnconfigure(1, weight=1)

        def _insert() -> None:
            k_str = var_kind.get()
            astyle = "equilibrium" if "⇌" in k_str else ("plus" if "+" in k_str else "single")
            self._push_undo("Add Reaction Arrow")
            col = "#f8fafc" if self.slide.bg_color == "#0f172a" else "#0f172a"
            item = SlideItem(
                item_id=new_item_id(),
                kind="arrow",
                x=0.38, y=0.32, w=0.22, h=0.22,
                text=var_top.get().strip(),
                subtext=var_bot.get().strip(),
                arrow_style=astyle,
                font_pt=20,
                color=col,
                label="Arrow",
            )
            self.slide.items.append(item)
            self._selected_slide_id = item.item_id
            self.set_view_mode("slide")
            win.destroy()

        bf = ttk.Frame(f)
        bf.grid(row=3, column=0, columnspan=2, pady=(14, 0), sticky="e")
        ttk.Button(bf, text="Cancel", command=win.destroy).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bf, text="Add to Slide", command=_insert).pack(side=tk.LEFT)

    def _add_text_dialog(self) -> None:
        txt = simpledialog.askstring(
            "Add Text Label to Slide",
            "Enter caption / energy label (e.g. TS1, ΔG‡ = 21.4 kcal/mol):",
            initialvalue="ΔG‡ = 21.4 kcal/mol",
            parent=self.parent,
        )
        if not txt or not txt.strip():
            return
        self._push_undo("Add Text Label")
        col = "#f8fafc" if self.slide.bg_color == "#0f172a" else "#0f172a"
        item = SlideItem(
            item_id=new_item_id(),
            kind="text",
            x=0.32, y=0.76, w=0.34, h=0.10,
            text=txt.strip(),
            font_pt=24,
            color=col,
            label=txt.strip(),
        )
        self.slide.items.append(item)
        self._selected_slide_id = item.item_id
        self.set_view_mode("slide")

    def _bring_selected_front(self) -> None:
        sel = self._get_selected_slide_item()
        if sel is None:
            return
        self._push_undo("Bring Item to Front")
        self.slide.items.remove(sel)
        self.slide.items.append(sel)
        self._redraw_canvas()

    def delete_selected_slide_item(self) -> None:
        sel = self._get_selected_slide_item()
        if sel is None:
            return
        self._push_undo("Delete Slide Item")
        self.slide.items.remove(sel)
        self._selected_slide_id = self.slide.items[-1].item_id if self.slide.items else None
        self._redraw_canvas()

    def _clear_slide(self) -> None:
        if not self.slide.items:
            return
        self._push_undo("Clear Slide")
        self.slide.items.clear()
        self._selected_slide_id = None
        self._redraw_canvas()

    # ------------------------------------------------------------------
    # Copy / Paste with PowerPoint + ReShiki + File Exports
    # ------------------------------------------------------------------
    def _render_active_hd(self) -> Image.Image:
        self._read_style_from_vars()
        if self.view_mode == "slide" and self.slide.items:
            rw, rh = (1600, 1200) if self.slide.aspect == "4:3" else (1920, 1080)
            return render_slide_image(self.slide, width_px=rw, height_px=rh, transparent_bg=False)
        self.ensure_initial_sync()
        return render_structure_2d_image(self.struct, self.style, width_px=1400, height_px=1050, supersample=3)

    def copy_active_to_ppt(self) -> None:
        img = self._render_active_hd()
        ok, msg = copy_image_to_clipboard(img)
        self._status_var.set(msg)
        if not ok:
            messagebox.showwarning("Clipboard Copy", msg, parent=self.parent)

    def paste_from_ppt_or_clipboard(self) -> None:
        payload = paste_from_clipboard(self.parent.winfo_toplevel())
        if not payload:
            messagebox.showinfo(
                "Clipboard Empty",
                "No image or XYZ coordinates found on clipboard.\n\n"
                "Tip: In PowerPoint, copy a shape/figure/slide (Cmd/Ctrl+C), then click here and press Cmd/Ctrl+V!",
                parent=self.parent,
            )
            return

        if payload["kind"] == "image":
            im = payload["image"]
            self._push_undo("Paste Image from Clipboard/PPT")
            aspect = im.width / max(1.0, float(im.height))
            slide_h = 0.56
            slide_w = max(0.14, min(0.84, slide_h * aspect * (9.0 / 16.0 if self.slide.aspect == "16:9" else 3.0 / 4.0)))
            item = SlideItem(
                item_id=new_item_id(),
                kind="image",
                x=0.5 - 0.5 * slide_w,
                y=0.5 - 0.5 * slide_h,
                w=slide_w,
                h=slide_h,
                label=payload.get("label", "Pasted from PPT"),
            )
            item.set_image(im)
            self.slide.items.append(item)
            self._selected_slide_id = item.item_id
            self.set_view_mode("slide")
            self._status_var.set(f"Pasted '{item.label}' ({im.width}×{im.height}) onto Slide Canvas.")
            return

        txt = payload.get("text", "")
        parsed = []
        for ln in txt.splitlines():
            parts = ln.strip().split()
            if len(parts) >= 4:
                try:
                    parsed.append((parts[0], float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    pass

        if len(parsed) >= 2:
            self._push_undo("Paste XYZ Text as 2D")
            self._read_style_from_vars()
            self.struct = xyz_to_structure_2d(parsed, auto_align=True, style=self.style, title="Clipboard_Structure")
            self._synced_once = True
            self.set_view_mode("2d")
            self._status_var.set(f"Converted pasted XYZ text ({len(parsed)} atoms) into 2D ChemDraw.")
        else:
            messagebox.showinfo(
                "Clipboard Text",
                "Clipboard contains text, not an image or XYZ coordinates.\n"
                "Copy a PowerPoint object/slide or XYZ coordinates and try again.",
                parent=self.parent,
            )

    def _open_in_reshiki(self) -> None:
        self.ensure_initial_sync()
        if not self.struct.atoms:
            messagebox.showwarning("No Structure", "Load or sync a structure first.", parent=self.parent)
            return
        self._read_style_from_vars()
        _ok, msg = launch_in_reshiki(self.struct, self.style, parent=self.parent)
        self._status_var.set(msg)

    def _copy_cdxml_text(self) -> None:
        self.ensure_initial_sync()
        self._read_style_from_vars()
        cdxml = export_structure_2d_cdxml(self.struct, self.style)
        top = self.parent.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(cdxml)
        self._status_var.set("Copied editable ACS 1996 .cdxml XML to clipboard.")

    def _export_cdxml_dialog(self) -> None:
        self.ensure_initial_sync()
        self._read_style_from_vars()
        default_name = cylview_bridge._sanitize_filename_stem(self.struct.title) + ".cdxml"
        out = filedialog.asksaveasfilename(
            title="Export Editable ChemDraw XML (.cdxml)",
            defaultextension=".cdxml",
            initialfile=default_name,
            filetypes=[("ChemDraw XML (.cdxml)", "*.cdxml"), ("All Files", "*.*")],
            parent=self.parent,
        )
        if not out:
            return
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(export_structure_2d_cdxml(self.struct, self.style))
        self._status_var.set(f"Exported ChemDraw .cdxml -> {os.path.basename(out)}")

    def _export_svg_dialog(self) -> None:
        self.ensure_initial_sync()
        self._read_style_from_vars()
        default_name = cylview_bridge._sanitize_filename_stem(self.struct.title) + "_2d.svg"
        out = filedialog.asksaveasfilename(
            title="Export Vector SVG",
            defaultextension=".svg",
            initialfile=default_name,
            filetypes=[("Scalable Vector Graphics (.svg)", "*.svg"), ("All Files", "*.*")],
            parent=self.parent,
        )
        if not out:
            return
        svg = render_structure_2d_svg(self.struct, self.style, width_px=900, height_px=680)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(svg)
        self._status_var.set(f"Exported vector SVG -> {os.path.basename(out)}")

    def _export_raster_dialog(self) -> None:
        stem = cylview_bridge._sanitize_filename_stem(self.struct.title) + ("_slide" if self.view_mode == "slide" else "_2d")
        out = filedialog.asksaveasfilename(
            title="Export 600 DPI Image",
            defaultextension=".png",
            initialfile=stem + ".png",
            filetypes=[("PNG (.png)", "*.png"), ("TIFF LZW (.tif)", "*.tif"), ("PDF Print (.pdf)", "*.pdf")],
            parent=self.parent,
        )
        if not out:
            return
        self._read_style_from_vars()
        if self.view_mode == "slide" and self.slide.items:
            rw, rh = (2400, 1800) if self.slide.aspect == "4:3" else (2880, 1620)
            img = render_slide_image(self.slide, width_px=rw, height_px=rh, transparent_bg=False)
        else:
            img = render_structure_2d_image(self.struct, self.style, width_px=2400, height_px=1800, supersample=2)

        ext = os.path.splitext(out)[1].lower()
        if ext in (".tif", ".tiff"):
            img.save(out, format="TIFF", compression="tiff_lzw", dpi=(600, 600))
        elif ext == ".pdf":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[3])
            bg.save(out, format="PDF", resolution=600.0)
        else:
            img.save(out, format="PNG", dpi=(600, 600))
        self._status_var.set(f"Exported 600 DPI {ext.upper()} -> {os.path.basename(out)}")
