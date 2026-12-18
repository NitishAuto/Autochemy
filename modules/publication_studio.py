"""Publication Studio module for AutoChemy.

Provides an extensible hub for publication-quality computational chemistry
figures. Phase 2A delivers CYLview26-class native 3D visualization powered by a
C++17 accelerated engine (with NumPy fallback): universal multi-step Undo/Redo
for every setting and gesture, scrollable non-clipping toolbars and inspector
panels, 3-light studio & soft cast shadows, depth fog & depth-of-field focal
blur, all 10 bond styles, auto H-bond and NCI detection, shareable .style
files, smart C-H / spectator cleanup, reproducible .autochemy-pub.json scene
persistence, and 300/600 DPI batch PNG export.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from PIL import Image, ImageDraw, ImageTk

from modules import app_theme
from modules.base_module import BaseModule
from modules import cylview_bridge
from modules.chemdraw_2d_tab import ChemDraw2DTab
from modules.glb_exporter import (
    export_scene_to_glb,
    export_trajectory_to_glb,
    generate_mode_frames,
    parse_orca_animation_sources,
    parse_xyz_trajectory,
)
from modules.publication_renderer import (
    BOND_KIND_LABELS,
    CYLVIEW_ELEMENT_COLORS,
    EXPORT_FORMATS,
    JOURNAL_PRESETS,
    STYLE_PRESETS,
    CameraState,
    MeasurementLabel,
    PublicationScene,
    RenderStyle,
    StyledBond,
    TSBond,
    align_camera_newman,
    compute_measurement_value,
    default_lights,
    detect_bonds,
    export_publication_image,
    export_publication_png,
    get_active_engine_name,
    render_publication_image,
)

_PRESET_KEY_TO_LABEL = {k: v["label"] for k, v in STYLE_PRESETS.items()}
_PRESET_LABEL_TO_KEY = {v["label"]: k for k, v in STYLE_PRESETS.items()}

_BOND_KEY_TO_LABEL = dict(BOND_KIND_LABELS)
_BOND_LABEL_TO_KEY = {v: k for k, v in BOND_KIND_LABELS.items()}

_H_MODE_LABEL_TO_KEY = {
    "Frosted C–H (Journal)": "frosted_ch",
    "All H": "all",
    "Hide C–H (Keep Polar/TS)": "hide_ch",
    "Hide All H": "hide_all",
}
_H_MODE_KEY_TO_LABEL = {v: k for k, v in _H_MODE_LABEL_TO_KEY.items()}

_ATOM_LABEL_MODE_TO_LABEL = {
    "essential": "Essential (1 per element)",
    "off": "Off",
    "highlighted": "Highlighted Atoms Only",
    "all": "All Symbols",
    "all_numbers": "All Symbols + Numbers",
    "custom": "Pinned Atoms Only",
}
_ATOM_LABEL_TO_MODE = {v: k for k, v in _ATOM_LABEL_MODE_TO_LABEL.items()}

_CALLOUT_STYLE_TO_LABEL = {
    "journal_arrow": "Journal Arrow (Clean)",
    "pill_badge": "Rounded Badge",
    "clean_text": "Plain Text + Line",
}
_CALLOUT_LABEL_TO_STYLE = {v: k for k, v in _CALLOUT_STYLE_TO_LABEL.items()}

_BOND_COLOR_TO_LABEL = {
    "metallic_grey": "Metallic Silver-Grey",
    "split_atom": "Split Atom Colors",
}
_BOND_COLOR_LABEL_TO_MODE = {v: k for k, v in _BOND_COLOR_TO_LABEL.items()}


class _HScrollStrip(ttk.Frame):
    """Single-strip horizontal container with an auto-hiding scrollbar."""

    def __init__(self, parent, bg="#f7f9fc"):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, height=34, bg=bg)
        self.inner = ttk.Frame(self.canvas)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.hbar = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=self.hbar.set)

        self.canvas.grid(row=0, column=0, sticky="ew")
        self.grid_columnconfigure(0, weight=1)

        self._sync_pending = False
        self._hbar_shown = False
        self._last_win_w = -1
        self._last_h = 34

        self.inner.bind("<Configure>", self._schedule_sync)
        self.canvas.bind("<Configure>", self._schedule_sync)
        self.canvas.bind("<Shift-MouseWheel>", self._on_shift_wheel)
        self.inner.bind("<Shift-MouseWheel>", self._on_shift_wheel)

    def _on_shift_wheel(self, ev):
        delta = getattr(ev, "delta", 0) or 0
        if delta:
            step = -1 if delta > 0 else 1
            self.canvas.xview_scroll(step * 2, "units")
        return "break"

    def set_bg(self, bg: str) -> None:
        try:
            self.canvas.configure(bg=bg)
        except tk.TclError:
            pass

    def _schedule_sync(self, _event=None) -> None:
        if self._sync_pending:
            return
        self._sync_pending = True
        self.after_idle(self._sync)

    def _sync(self) -> None:
        self._sync_pending = False
        if not self.winfo_exists():
            return
        req_w = max(1, self.inner.winfo_reqwidth())
        req_h = max(24, self.inner.winfo_reqheight())
        avail_w = self.canvas.winfo_width()

        if req_h != self._last_h:
            self._last_h = req_h
            self.canvas.configure(height=req_h)

        target_w = max(req_w, avail_w) if avail_w > 4 else req_w
        if target_w != self._last_win_w:
            self._last_win_w = target_w
            self.canvas.itemconfigure(self._win_id, width=target_w)

        self.canvas.configure(scrollregion=(0, 0, target_w, req_h))

        need_bar = avail_w > 12 and req_w > avail_w + 2
        if need_bar and not self._hbar_shown:
            self.hbar.grid(row=1, column=0, sticky="ew")
            self._hbar_shown = True
        elif not need_bar and self._hbar_shown:
            self.hbar.grid_forget()
            self._hbar_shown = False


class _ScrollableFrame(ttk.Frame):
    """Scrollable container with auto-hiding vertical and horizontal scrollbars."""

    def __init__(self, parent, bg="#f7f9fc", padding=6):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=bg)
        self.inner = ttk.Frame(self.canvas, padding=padding)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.vbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.hbar = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._sync_pending = False
        self._vbar_shown = False
        self._hbar_shown = False
        self._last_win_w = -1

        self.inner.bind("<Configure>", self._schedule_sync)
        self.canvas.bind("<Configure>", self._schedule_sync)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)
        self.inner.bind("<Enter>", self._bind_wheel)
        self.inner.bind("<Leave>", self._unbind_wheel)

    def set_bg(self, bg: str) -> None:
        try:
            self.canvas.configure(bg=bg)
        except tk.TclError:
            pass

    def _bind_wheel(self, _event=None) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", self._on_wheel)
        self.canvas.bind_all("<Button-5>", self._on_wheel)

    def _unbind_wheel(self, _event=None) -> None:
        try:
            self.canvas.unbind_all("<MouseWheel>")
            self.canvas.unbind_all("<Button-4>")
            self.canvas.unbind_all("<Button-5>")
        except tk.TclError:
            pass

    def _on_wheel(self, ev):
        if not self.winfo_exists() or not self._vbar_shown:
            return
        num = getattr(ev, "num", None)
        if num == 4:
            self.canvas.yview_scroll(-2, "units")
        elif num == 5:
            self.canvas.yview_scroll(2, "units")
        else:
            delta = getattr(ev, "delta", 0) or 0
            if delta:
                step = -1 if delta > 0 else 1
                self.canvas.yview_scroll(step, "units")

    def _schedule_sync(self, _event=None) -> None:
        if self._sync_pending:
            return
        self._sync_pending = True
        self.after_idle(self._sync)

    def _sync(self) -> None:
        self._sync_pending = False
        if not self.winfo_exists():
            return
        req_w = max(1, self.inner.winfo_reqwidth())
        req_h = max(1, self.inner.winfo_reqheight())
        avail_w = self.canvas.winfo_width()
        avail_h = self.canvas.winfo_height()

        target_w = max(req_w, avail_w) if avail_w > 4 else req_w
        if target_w != self._last_win_w:
            self._last_win_w = target_w
            self.canvas.itemconfigure(self._win_id, width=target_w)

        self.canvas.configure(scrollregion=(0, 0, target_w, max(req_h, avail_h)))

        need_v = avail_h > 12 and req_h > avail_h + 2
        if need_v and not self._vbar_shown:
            self.vbar.grid(row=0, column=1, sticky="ns")
            self._vbar_shown = True
        elif not need_v and self._vbar_shown:
            self.vbar.grid_forget()
            self._vbar_shown = False

        need_h = avail_w > 12 and req_w > avail_w + 2
        if need_h and not self._hbar_shown:
            self.hbar.grid(row=1, column=0, sticky="ew")
            self._hbar_shown = True
        elif not need_h and self._hbar_shown:
            self.hbar.grid_forget()
            self._hbar_shown = False


class PublicationStudioModule(BaseModule):
    """Dedicated hub for generating publication-quality figures."""

    MAX_UNDO = 100

    def __init__(self, parent_frame):
        super().__init__(parent_frame)
        self.scene = PublicationScene(title="Sample Transition State (Demo)")
        self._load_demo_scene()

        self._active_hub_tab = "3d"
        self._selected_order: list[int] = []
        self._hit_meta: dict = {"atoms": {}, "labels": {}}
        self._preview_photo = None
        self._checker_cache: dict[tuple[int, int, str], Image.Image] = {}

        self._drag_mode: str | None = None
        self._drag_label_idx: int | None = None
        self._drag_last: tuple[int, int] | None = None
        self._press_pos: tuple[int, int] | None = None
        self._moved = False
        self._draw_scheduled = False
        self._last_draw_ms = 0.0
        self._finalize_job = None

        self._undo_stack: list[tuple[str, dict]] = []
        self._redo_stack: list[tuple[str, dict]] = []
        self._pending_gesture_snapshot: tuple[str, dict] | None = None

        self._batch_paths: list[str] = []
        self._export_busy = False
        self._is_dark = False
        self._theme_ctx: dict | None = None
        self._syncing_vars = False
        self._active_light_idx = 0

        self._scroll_containers: list = []
        self._shortcut_bindings: list[str] = []

    def get_name(self) -> str:
        return "Publication Studio"

    def _load_demo_scene(self) -> None:
        rows = [
            ("C", 0.000, 0.000, 0.000),
            ("O", 0.000, 1.220, 0.000),
            ("O", 1.150, -0.580, 0.120),
            ("H", 1.780, -0.100, 0.680),
            ("CL", 0.000, 0.000, 2.250),
            ("N", -0.250, -0.200, -2.100),
            ("H", -0.950, 0.450, -2.450),
            ("C", -0.500, -1.550, -2.550),
            ("H", -1.480, -1.850, -2.180),
            ("H", 0.250, -2.250, -2.180),
            ("H", -0.500, -1.580, -3.650),
            ("C", -1.280, -0.680, 0.250),
            ("H", -2.140, -0.020, 0.150),
            ("H", -1.360, -1.480, -0.490),
            ("H", -1.290, -1.120, 1.250),
        ]
        bonds, orders = detect_bonds(rows)
        bonds = [(i, j) for (i, j) in bonds if {i, j} not in ({0, 4}, {0, 5})]
        demo_style = RenderStyle()
        demo_style.apply_preset("journal_pearl")
        self.scene = PublicationScene(
            title="Demo TS (Cl···CH3CO2H···NH2Me)",
            rows=rows,
            bonds=bonds,
            bond_orders=orders,
            styled_bonds=[
                StyledBond(0, 4, kind="nci", color="#1e293b", dashes=6),
                StyledBond(0, 5, kind="nci", color="#1e293b", dashes=6),
            ],
            measurements=[
                MeasurementLabel("distance", [0, 4], offset_x=0.15, offset_y=-0.06),
                MeasurementLabel("distance", [0, 5], offset_x=-0.16, offset_y=0.07),
            ],
            camera=CameraState(yaw=0.68, pitch=0.28, zoom=1.0),
            style=demo_style,
        )

    # ------------------------------------------------------------------
    # Universal Multi-Step Undo / Redo Engine
    # ------------------------------------------------------------------
    def _push_undo(self, label: str = "Change") -> None:
        snap = self.scene.to_dict()
        if self._undo_stack and self._undo_stack[-1][1] == snap:
            return
        self._undo_stack.append((label, snap))
        if len(self._undo_stack) > self.MAX_UNDO:
            self._undo_stack = self._undo_stack[-self.MAX_UNDO :]
        self._redo_stack.clear()
        self._update_undo_redo_buttons()

    def _begin_gesture_undo(self, label: str) -> None:
        if self._pending_gesture_snapshot is None:
            self._pending_gesture_snapshot = (label, self.scene.to_dict())

    def _commit_gesture_undo(self) -> None:
        if self._pending_gesture_snapshot is None:
            return
        label, snap = self._pending_gesture_snapshot
        self._pending_gesture_snapshot = None
        if self.scene.to_dict() == snap:
            return
        if not self._undo_stack or self._undo_stack[-1][1] != snap:
            self._undo_stack.append((label, snap))
            if len(self._undo_stack) > self.MAX_UNDO:
                self._undo_stack = self._undo_stack[-self.MAX_UNDO :]
            self._redo_stack.clear()
        self._update_undo_redo_buttons()

    def _update_undo_redo_buttons(self) -> None:
        if hasattr(self, "btn_undo"):
            n_u = len(self._undo_stack)
            self.btn_undo.config(
                text=f"Undo ({n_u})" if n_u else "Undo",
                state=tk.NORMAL if n_u else tk.DISABLED,
            )
        if hasattr(self, "btn_redo"):
            n_r = len(self._redo_stack)
            self.btn_redo.config(
                text=f"Redo ({n_r})" if n_r else "Redo",
                state=tk.NORMAL if n_r else tk.DISABLED,
            )

    def _restore_scene_snapshot(self, snap: dict) -> None:
        self.scene = PublicationScene.from_dict(snap)
        n_atoms = len(self.scene.rows)
        self._selected_order = [i for i in self._selected_order if 0 <= i < n_atoms][-8:]
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    def undo(self, _event=None) -> bool:
        """Undo the most recent setting, bond, annotation, camera, or scene change."""
        self._commit_gesture_undo()
        if not self._undo_stack:
            return False
        label, prev_snap = self._undo_stack.pop()
        self._redo_stack.append((label, self.scene.to_dict()))
        if len(self._redo_stack) > self.MAX_UNDO:
            self._redo_stack = self._redo_stack[-self.MAX_UNDO :]
        self._restore_scene_snapshot(prev_snap)
        self._update_undo_redo_buttons()
        if hasattr(self, "_status_var"):
            self._status_var.set(f"Undid: {label} ({len(self._undo_stack)} undo steps left)")
        return True

    def redo(self, _event=None) -> bool:
        """Redo a previously undone change."""
        if not self._redo_stack:
            return False
        label, next_snap = self._redo_stack.pop()
        self._undo_stack.append((label, self.scene.to_dict()))
        if len(self._undo_stack) > self.MAX_UNDO:
            self._undo_stack = self._undo_stack[-self.MAX_UNDO :]
        self._restore_scene_snapshot(next_snap)
        self._update_undo_redo_buttons()
        if hasattr(self, "_status_var"):
            self._status_var.set(f"Redid: {label} ({len(self._redo_stack)} redo steps left)")
        return True

    def _bind_shortcuts(self) -> None:
        if self.main_frame is None:
            return
        try:
            top = self.main_frame.winfo_toplevel()
        except Exception:
            return
        self._unbind_shortcuts()

        def _is_text_input(widget) -> bool:
            return isinstance(widget, (tk.Entry, ttk.Entry, tk.Text, ttk.Spinbox))

        def _handle_undo(ev):
            if not self.is_active or _is_text_input(ev.widget):
                return None
            if self._active_hub_tab == "pes_2d" and hasattr(self, "chemdraw_tab"):
                if self.chemdraw_tab.undo():
                    return "break"
                return None
            if self.undo():
                return "break"
            return None

        def _handle_redo(ev):
            if not self.is_active or _is_text_input(ev.widget):
                return None
            if self._active_hub_tab == "pes_2d" and hasattr(self, "chemdraw_tab"):
                if self.chemdraw_tab.redo():
                    return "break"
                return None
            if self.redo():
                return "break"
            return None

        def _handle_copy(ev):
            if not self.is_active or _is_text_input(ev.widget):
                return None
            if self._active_hub_tab == "pes_2d" and hasattr(self, "chemdraw_tab"):
                self.chemdraw_tab.copy_active_to_ppt()
                return "break"
            return None

        def _handle_paste(ev):
            if not self.is_active or _is_text_input(ev.widget):
                return None
            if self._active_hub_tab == "pes_2d" and hasattr(self, "chemdraw_tab"):
                self.chemdraw_tab.paste_from_ppt_or_clipboard()
                return "break"
            return None

        def _handle_delete(ev):
            if not self.is_active or _is_text_input(ev.widget):
                return None
            if self._active_hub_tab == "pes_2d" and hasattr(self, "chemdraw_tab"):
                if self.chemdraw_tab.view_mode == "slide":
                    self.chemdraw_tab.delete_selected_slide_item()
                    return "break"
            return None

        undo_seqs = ("<Command-z>", "<Control-z>")
        redo_seqs = ("<Command-Shift-Z>", "<Command-Shift-z>", "<Command-y>", "<Control-Shift-Z>", "<Control-Shift-z>", "<Control-y>")
        for seq in undo_seqs:
            try:
                top.bind(seq, _handle_undo, add="+")
                self._shortcut_bindings.append(seq)
            except tk.TclError:
                pass
        for seq in redo_seqs:
            try:
                top.bind(seq, _handle_redo, add="+")
                self._shortcut_bindings.append(seq)
            except tk.TclError:
                pass
        for seq, fn in (
            ("<Command-c>", _handle_copy), ("<Control-c>", _handle_copy),
            ("<Command-v>", _handle_paste), ("<Control-v>", _handle_paste),
            ("<Delete>", _handle_delete), ("<BackSpace>", _handle_delete),
        ):
            try:
                top.bind(seq, fn, add="+")
                self._shortcut_bindings.append(seq)
            except tk.TclError:
                pass

    def _unbind_shortcuts(self) -> None:
        if not self._shortcut_bindings or self.main_frame is None:
            self._shortcut_bindings = []
            return
        try:
            top = self.main_frame.winfo_toplevel()
            for seq in self._shortcut_bindings:
                try:
                    top.unbind(seq)
                except tk.TclError:
                    pass
        except Exception:
            pass
        self._shortcut_bindings = []

    def activate(self):
        super().activate()
        self._bind_shortcuts()

    def deactivate(self):
        self._commit_gesture_undo()
        self._unbind_shortcuts()
        super().deactivate()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _current_bg_hex(self) -> str:
        pal = app_theme.PALETTES["dark" if self._is_dark else "light"]
        return pal["bg_main"]

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame, padding=8)
        bg_main = self._current_bg_hex()

        # Top Hub Header (horizontally scrollable so tabs/actions never clip)
        header_strip = _HScrollStrip(self.main_frame, bg=bg_main)
        header_strip.pack(fill=tk.X, pady=(0, 6))
        self._scroll_containers.append(header_strip)
        header = header_strip.inner

        tab_strip = ttk.Frame(header)
        tab_strip.pack(side=tk.LEFT)
        self._hub_buttons: dict[str, ttk.Button] = {}
        for key, title in (
            ("3d", "3D Molecular Figures"),
            ("pes_2d", "2D ChemDraw & Slide"),
        ):
            btn = ttk.Button(
                tab_strip,
                text=title,
                command=lambda k=key: self._switch_hub_tab(k),
            )
            btn.pack(side=tk.LEFT, padx=(0, 4))
            self._hub_buttons[key] = btn

        right_actions = ttk.Frame(header)
        right_actions.pack(side=tk.RIGHT, padx=(12, 0))
        ttk.Button(
            right_actions,
            text="Export Oriented .xyz...",
            command=self._export_oriented_xyz_dialog,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            right_actions,
            text="Open in CYLview",
            command=self._open_current_in_cylview,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            right_actions,
            text="(i) Credits & Citations",
            command=lambda: cylview_bridge.show_publication_citations_dialog(
                self.main_frame.winfo_toplevel()
            ),
        ).pack(side=tk.LEFT)

        # Hub Body
        self._hub_body = ttk.Frame(self.main_frame)
        self._hub_body.pack(fill=tk.BOTH, expand=True)

        self._view_3d = ttk.Frame(self._hub_body)
        self._view_pes = ttk.Frame(self._hub_body)

        self._build_3d_workspace(self._view_3d)
        self.chemdraw_tab = ChemDraw2DTab(
            self._view_pes,
            studio=self,
            scroll_h_cls=_HScrollStrip,
            scroll_v_cls=_ScrollableFrame,
        )
        self._switch_hub_tab("3d")

        # Footer Attribution & Engine Strip
        footer = ttk.Frame(self.main_frame)
        footer.pack(fill=tk.X, pady=(6, 0))
        self._status_var = tk.StringVar(value=f"Ready. (Engine: {get_active_engine_name()})")
        ttk.Label(footer, textvariable=self._status_var).pack(side=tk.LEFT)
        attr = ttk.Label(
            footer,
            text=f"Engine: {get_active_engine_name()}  ·  Inspired by CYLview (C. Y. Legault) — Click (i) Credits & Citations",
            cursor="hand2",
        )
        attr.pack(side=tk.RIGHT)
        attr.bind(
            "<Button-1>",
            lambda _e: cylview_bridge.show_publication_citations_dialog(
                self.main_frame.winfo_toplevel()
            ),
        )

        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._update_undo_redo_buttons()
        self._apply_listbox_theme()

    def _build_placeholder_view(self, title: str, desc: str) -> ttk.Frame:
        frame = ttk.Frame(self._hub_body)
        card = ttk.LabelFrame(frame, text=title, padding=24)
        card.pack(expand=True, padx=40, pady=40)
        ttk.Label(card, text=desc, wraplength=540, justify=tk.LEFT).pack(anchor="w", pady=(0, 12))
        ttk.Button(
            card,
            text="Back to 3D Molecular Figures",
            command=lambda: self._switch_hub_tab("3d"),
        ).pack(anchor="w")
        return frame

    def _switch_hub_tab(self, tab_key: str) -> None:
        self._active_hub_tab = tab_key
        for f in (self._view_3d, self._view_pes):
            f.pack_forget()
        target = {
            "3d": self._view_3d,
            "pes_2d": self._view_pes,
        }.get(tab_key, self._view_3d)
        target.pack(fill=tk.BOTH, expand=True)
        for k, btn in self._hub_buttons.items():
            btn.state(["pressed"] if k == tab_key else ["!pressed"])
        if tab_key == "pes_2d" and hasattr(self, "chemdraw_tab"):
            self.chemdraw_tab.ensure_initial_sync()

    def _build_3d_workspace(self, parent: ttk.Frame) -> None:
        paned = ttk.PanedWindow(parent, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)
        bg_main = self._current_bg_hex()

        # ---- LEFT PANE: Interactive Preview + Scrollable Toolbars ----
        left_pane = ttk.Frame(paned)
        paned.add(left_pane, weight=3)

        top_strip = _HScrollStrip(left_pane, bg=bg_main)
        top_strip.pack(fill=tk.X, pady=(0, 6))
        self._scroll_containers.append(top_strip)
        top_bar = top_strip.inner

        self.btn_undo = ttk.Button(top_bar, text="Undo", command=self.undo, state=tk.DISABLED)
        self.btn_undo.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_redo = ttk.Button(top_bar, text="Redo", command=self.redo, state=tk.DISABLED)
        self.btn_redo.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_hd_preview = ttk.Button(top_bar, text="Render HD Preview", command=self.render_hd_preview)
        self.btn_hd_preview.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(top_bar, text="Pop-out HD View", command=self._popout_hd_preview).pack(
            side=tk.LEFT, padx=(0, 8)
        )

        ttk.Button(top_bar, text="Load Structure...", command=self._load_structure_dialog).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(top_bar, text="Save Scene (.json)", command=self._save_scene_dialog).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(top_bar, text="Load Scene (.json)", command=self._load_scene_dialog).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(top_bar, text="Reset View", command=self._reset_view).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(top_bar, text="Zoom Fit", command=self._zoom_fit).pack(side=tk.LEFT)

        self._scene_title_var = tk.StringVar(value=self.scene.title)
        ttk.Label(top_bar, textvariable=self._scene_title_var).pack(side=tk.RIGHT, padx=(12, 0))

        self.canvas = tk.Canvas(
            left_pane,
            bg="#ffffff",
            highlightthickness=1,
            highlightbackground="#cbd5e1",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self._bind_canvas_events()

        # Selection Action Strip (scrollable horizontally so buttons are NEVER hidden/clipped!)
        sel_bar = ttk.LabelFrame(left_pane, text="Selection, Bond Styles & Annotations", padding=6)
        sel_bar.pack(fill=tk.X, pady=(6, 0))

        self._sel_info_var = tk.StringVar(
            value="Click 1–4 atoms to annotate TS bonds, distances, angles, bond styles, or focus."
        )
        ttk.Label(sel_bar, textvariable=self._sel_info_var).pack(anchor="w", pady=(0, 4))

        sel_scroll = _HScrollStrip(sel_bar, bg=bg_main)
        sel_scroll.pack(fill=tk.X)
        self._scroll_containers.append(sel_scroll)
        sel_inner = sel_scroll.inner

        row_a = ttk.Frame(sel_inner)
        row_a.pack(fill=tk.X, pady=(0, 4))
        self.btn_highlight_only = ttk.Button(
            row_a, text="Highlight Only (Fog Others)", command=self.highlight_only_fog_others
        )
        self.btn_highlight_only.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_invert_sel = ttk.Button(row_a, text="Invert Selection", command=self.invert_selection)
        self.btn_invert_sel.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_fade_sel = ttk.Button(row_a, text="Fog Selected", command=self._mark_selected_spectators)
        self.btn_fade_sel.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_unfog_all = ttk.Button(row_a, text="Unfog All", command=self._restore_all_spectators)
        self.btn_unfog_all.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_pin_label = ttk.Button(row_a, text="Label Atom", command=self.toggle_custom_label_on_sel)
        self.btn_pin_label.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_clear_sel = ttk.Button(row_a, text="Clear", command=self._clear_selection)
        self.btn_clear_sel.pack(side=tk.LEFT, padx=(0, 4))

        row_b = ttk.Frame(sel_inner)
        row_b.pack(fill=tk.X)
        self.btn_add_ts = ttk.Button(row_b, text="+ Dashed TS", command=self._add_ts_bond_from_sel)
        self.btn_add_ts.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_add_dist = ttk.Button(row_b, text="+ Distance", command=lambda: self._add_measurement_from_sel("distance"))
        self.btn_add_dist.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_add_ang = ttk.Button(row_b, text="+ Angle", command=lambda: self._add_measurement_from_sel("angle"))
        self.btn_add_ang.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_add_dih = ttk.Button(row_b, text="+ Dihedral", command=lambda: self._add_measurement_from_sel("dihedral"))
        self.btn_add_dih.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(row_b, text="Bond Style:").pack(side=tk.LEFT, padx=(4, 4))
        self.var_bond_kind = tk.StringVar(value=BOND_KIND_LABELS["nci"])
        self.cb_bond_kind = ttk.Combobox(
            row_b,
            textvariable=self.var_bond_kind,
            values=list(BOND_KIND_LABELS.values()),
            state="readonly",
            width=19,
        )
        self.cb_bond_kind.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_apply_bond = ttk.Button(row_b, text="Apply", command=self._apply_bond_style_from_sel)
        self.btn_apply_bond.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_haptic = ttk.Button(row_b, text="+ Haptic (ηⁿ)", command=self._add_haptic_from_sel)
        self.btn_haptic.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_newman = ttk.Button(row_b, text="Newman View", command=self._align_newman_from_sel)
        self.btn_newman.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_focus_atom = ttk.Button(row_b, text="Focus Here", command=self._focus_selected_atom)
        self.btn_focus_atom.pack(side=tk.LEFT)

        # ---- RIGHT PANE: Scrollable Inspector Notebook (4 tabs) ----
        right_pane = ttk.Frame(paned, width=420)
        paned.add(right_pane, weight=1)

        notebook = ttk.Notebook(right_pane)
        notebook.pack(fill=tk.BOTH, expand=True)

        tab_style_sf = _ScrollableFrame(notebook, bg=bg_main, padding=8)
        tab_lights_sf = _ScrollableFrame(notebook, bg=bg_main, padding=8)
        tab_cleanup_sf = _ScrollableFrame(notebook, bg=bg_main, padding=8)
        tab_export_sf = _ScrollableFrame(notebook, bg=bg_main, padding=8)
        self._scroll_containers.extend([tab_style_sf, tab_lights_sf, tab_cleanup_sf, tab_export_sf])

        notebook.add(tab_style_sf, text="Style & Themes")
        notebook.add(tab_lights_sf, text="Lights & Focus")
        notebook.add(tab_cleanup_sf, text="Bonds & Labels")
        notebook.add(tab_export_sf, text="Batch & Export")

        self._build_style_tab(tab_style_sf.inner)
        self._build_lights_tab(tab_lights_sf.inner)
        self._build_cleanup_tab(tab_cleanup_sf.inner)
        self._build_export_tab(tab_export_sf.inner)

    def _bind_slider_undo(self, scale: ttk.Scale, undo_label: str, on_release_fn=None) -> None:
        scale.bind("<ButtonPress-1>", lambda _e, lbl=undo_label: self._begin_gesture_undo(lbl), add="+")
        if callable(on_release_fn):
            scale.bind("<ButtonRelease-1>", on_release_fn, add="+")
        else:
            def _release(_e):
                self._request_draw(force=True, quick=False)
                self._commit_gesture_undo()
            scale.bind("<ButtonRelease-1>", _release, add="+")

    def _build_style_tab(self, parent: ttk.Frame) -> None:
        row_p = ttk.Frame(parent)
        row_p.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row_p, text="Preset:").pack(side=tk.LEFT)
        self.var_preset = tk.StringVar(value=_PRESET_KEY_TO_LABEL["cylview_classic"])
        cb_preset = ttk.Combobox(
            row_p,
            textvariable=self.var_preset,
            values=list(_PRESET_KEY_TO_LABEL.values()),
            state="readonly",
            width=26,
        )
        cb_preset.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_preset.bind("<<ComboboxSelected>>", self._on_preset_selected)

        style_io = ttk.Frame(parent)
        style_io.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(style_io, text="Import .style...", command=self._import_style_dialog).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4)
        )
        ttk.Button(style_io, text="Export .style...", command=self._export_style_dialog).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0)
        )

        self.var_atom_scale = tk.DoubleVar(value=1.0)
        self.var_bond_scale = tk.DoubleVar(value=1.0)
        self.var_ao = tk.DoubleVar(value=0.44)
        self.var_outline = tk.DoubleVar(value=0.85)
        self.var_perspective = tk.DoubleVar(value=0.0)

        for label, var, lo, hi in (
            ("Atom Scale", self.var_atom_scale, 0.5, 1.6),
            ("Bond Thickness", self.var_bond_scale, 0.4, 1.6),
            ("Ambient Occlusion", self.var_ao, 0.0, 1.0),
            ("Silhouette Outline", self.var_outline, 0.0, 1.0),
            ("Perspective", self.var_perspective, 0.0, 0.35),
        ):
            frm = ttk.Frame(parent)
            frm.pack(fill=tk.X, pady=3)
            ttk.Label(frm, text=label, width=17).pack(side=tk.LEFT)
            sc = ttk.Scale(
                frm,
                from_=lo,
                to=hi,
                variable=var,
                orient=tk.HORIZONTAL,
                command=lambda _v: self._on_style_slider_changed(),
            )
            sc.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 4))
            self._bind_slider_undo(sc, f"Adjust {label}")

        toggles = ttk.LabelFrame(parent, text="Journal Labeling, Bonds & Background", padding=8)
        toggles.pack(fill=tk.X, pady=(8, 8))

        bc_row = ttk.Frame(toggles)
        bc_row.pack(fill=tk.X, pady=2)
        ttk.Label(bc_row, text="Bond Color:").pack(side=tk.LEFT)
        self.var_bond_color_mode = tk.StringVar(value="Metallic Silver-Grey")
        cb_bc = ttk.Combobox(
            bc_row, textvariable=self.var_bond_color_mode,
            values=list(_BOND_COLOR_LABEL_TO_MODE.keys()), state="readonly", width=20,
        )
        cb_bc.pack(side=tk.RIGHT)
        cb_bc.bind("<<ComboboxSelected>>", lambda _e: self._on_style_var_changed())

        al_row = ttk.Frame(toggles)
        al_row.pack(fill=tk.X, pady=2)
        ttk.Label(al_row, text="Atom Labels:").pack(side=tk.LEFT)
        self.var_atom_label_mode = tk.StringVar(value="Essential (1 per element)")
        cb_al = ttk.Combobox(
            al_row, textvariable=self.var_atom_label_mode,
            values=list(_ATOM_LABEL_TO_MODE.keys()), state="readonly", width=22,
        )
        cb_al.pack(side=tk.RIGHT)
        cb_al.bind("<<ComboboxSelected>>", lambda _e: self._on_style_var_changed())

        cs_row = ttk.Frame(toggles)
        cs_row.pack(fill=tk.X, pady=2)
        ttk.Label(cs_row, text="Callout Style:").pack(side=tk.LEFT)
        self.var_label_style = tk.StringVar(value="Journal Arrow (Clean)")
        cb_cs = ttk.Combobox(
            cs_row, textvariable=self.var_label_style,
            values=list(_CALLOUT_LABEL_TO_STYLE.keys()), state="readonly", width=20,
        )
        cb_cs.pack(side=tk.RIGHT)
        cb_cs.bind("<<ComboboxSelected>>", lambda _e: self._on_style_var_changed())

        self.var_transparent_bg = tk.BooleanVar(value=False)
        self.var_show_labels = tk.BooleanVar(value=False)
        self.var_show_numbers = tk.BooleanVar(value=False)

        ttk.Checkbutton(
            toggles, text="Transparent Background (RGBA PNG / TIFF)",
            variable=self.var_transparent_bg, command=self._on_style_var_changed,
        ).pack(anchor="w", pady=(4, 2))

        bg_row = ttk.Frame(toggles)
        bg_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(bg_row, text="Arrow Color...", command=self._choose_arrow_color).pack(side=tk.LEFT)
        ttk.Button(bg_row, text="Background Color...", command=self._choose_bg_color).pack(side=tk.RIGHT)

        el_frame = ttk.LabelFrame(parent, text="Custom Element Colors", padding=8)
        el_frame.pack(fill=tk.X, pady=(4, 0))
        el_row = ttk.Frame(el_frame)
        el_row.pack(fill=tk.X)
        self.var_elem_pick = tk.StringVar(value="C")
        ttk.Combobox(
            el_row, textvariable=self.var_elem_pick,
            values=sorted(CYLVIEW_ELEMENT_COLORS.keys()), state="readonly", width=8,
        ).pack(side=tk.LEFT)
        ttk.Button(el_row, text="Set Color...", command=self._choose_element_color).pack(side=tk.LEFT, padx=6)
        ttk.Button(el_row, text="Reset Colors", command=self._reset_element_colors).pack(side=tk.RIGHT)

    def _build_lights_tab(self, parent: ttk.Frame) -> None:
        sh_box = ttk.LabelFrame(parent, text="Soft Cast Shadows", padding=8)
        sh_box.pack(fill=tk.X, pady=(0, 8))

        self.var_shadow_strength = tk.DoubleVar(value=0.32)
        self.var_shadow_softness = tk.DoubleVar(value=0.55)
        for label, var, lo, hi in (
            ("Shadow Strength", self.var_shadow_strength, 0.0, 0.85),
            ("Shadow Softness", self.var_shadow_softness, 0.1, 1.5),
        ):
            frm = ttk.Frame(sh_box)
            frm.pack(fill=tk.X, pady=2)
            ttk.Label(frm, text=label, width=16).pack(side=tk.LEFT)
            sc = ttk.Scale(
                frm, from_=lo, to=hi, variable=var, orient=tk.HORIZONTAL,
                command=lambda _v: self._on_lights_slider_changed(),
            )
            sc.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
            self._bind_slider_undo(sc, f"Adjust {label}")

        l_box = ttk.LabelFrame(parent, text="3-Light Studio Rig", padding=8)
        l_box.pack(fill=tk.X, pady=(0, 8))

        sel_row = ttk.Frame(l_box)
        sel_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(sel_row, text="Light:").pack(side=tk.LEFT)
        self.var_light_pick = tk.StringVar(value="Light 1 (Key)")
        cb_l = ttk.Combobox(
            sel_row, textvariable=self.var_light_pick,
            values=["Light 1 (Key)", "Light 2 (Fill)", "Light 3 (Rim)"],
            state="readonly", width=16,
        )
        cb_l.pack(side=tk.LEFT, padx=(6, 6))
        cb_l.bind("<<ComboboxSelected>>", self._on_light_slot_changed)
        ttk.Button(sel_row, text="Reset Studio", command=self._reset_lights).pack(side=tk.RIGHT)

        chk_row = ttk.Frame(l_box)
        chk_row.pack(fill=tk.X, pady=2)
        self.var_light_enabled = tk.BooleanVar(value=True)
        self.var_light_shadow = tk.BooleanVar(value=True)
        ttk.Checkbutton(chk_row, text="Enabled", variable=self.var_light_enabled, command=self._on_light_edited).pack(side=tk.LEFT)
        ttk.Checkbutton(chk_row, text="Casts Shadows", variable=self.var_light_shadow, command=self._on_light_edited).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Button(chk_row, text="Color...", command=self._choose_light_color).pack(side=tk.RIGHT)

        self.var_light_az = tk.DoubleVar(value=-38.0)
        self.var_light_el = tk.DoubleVar(value=45.0)
        self.var_light_int = tk.DoubleVar(value=0.58)
        for label, var, lo, hi in (
            ("Azimuth (°)", self.var_light_az, -180.0, 180.0),
            ("Elevation (°)", self.var_light_el, -85.0, 85.0),
            ("Intensity", self.var_light_int, 0.0, 1.0),
        ):
            frm = ttk.Frame(l_box)
            frm.pack(fill=tk.X, pady=2)
            ttk.Label(frm, text=label, width=14).pack(side=tk.LEFT)
            sc = ttk.Scale(
                frm, from_=lo, to=hi, variable=var, orient=tk.HORIZONTAL,
                command=lambda _v: self._on_light_edited(quick=True),
            )
            sc.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
            self._bind_slider_undo(
                sc,
                f"Adjust Light {label}",
                on_release_fn=lambda _e: (self._on_light_edited(quick=False), self._commit_gesture_undo()),
            )

        foc_box = ttk.LabelFrame(parent, text="Depth Fog & Depth-of-Field (Focus)", padding=8)
        foc_box.pack(fill=tk.X)

        self.var_fog_density = tk.DoubleVar(value=0.0)
        self.var_dof_strength = tk.DoubleVar(value=0.0)
        for label, var, lo, hi in (
            ("Depth Fog", self.var_fog_density, 0.0, 1.5),
            ("Focal Blur (DoF)", self.var_dof_strength, 0.0, 1.5),
        ):
            frm = ttk.Frame(foc_box)
            frm.pack(fill=tk.X, pady=2)
            ttk.Label(frm, text=label, width=16).pack(side=tk.LEFT)
            sc = ttk.Scale(
                frm, from_=lo, to=hi, variable=var, orient=tk.HORIZONTAL,
                command=lambda _v: self._on_lights_slider_changed(),
            )
            sc.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
            self._bind_slider_undo(sc, f"Adjust {label}")

        self._focus_target_var = tk.StringVar(value="Focus Plane: Molecule Center")
        ttk.Label(foc_box, textvariable=self._focus_target_var).pack(anchor="w", pady=(6, 4))
        f_btns = ttk.Frame(foc_box)
        f_btns.pack(fill=tk.X)
        ttk.Button(f_btns, text="Focus on Selected Atom", command=self._focus_selected_atom).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(f_btns, text="Reset to Center", command=self._reset_focus_atom).pack(side=tk.RIGHT)

    def _build_cleanup_tab(self, parent: ttk.Frame) -> None:
        nci_box = ttk.LabelFrame(parent, text="Automatic Interactions", padding=8)
        nci_box.pack(fill=tk.X, pady=(0, 6))
        self.var_auto_hbonds = tk.BooleanVar(value=False)
        self.var_auto_nci = tk.BooleanVar(value=False)
        hb_row = ttk.Frame(nci_box)
        hb_row.pack(fill=tk.X, pady=1)
        ttk.Checkbutton(
            hb_row, text="Auto-Detect H-Bonds (D–H···A)",
            variable=self.var_auto_hbonds, command=self._on_cleanup_changed,
        ).pack(side=tk.LEFT)
        ttk.Button(hb_row, text="Color...", command=self._choose_hbond_color).pack(side=tk.RIGHT)

        nci_row = ttk.Frame(nci_box)
        nci_row.pack(fill=tk.X, pady=1)
        ttk.Checkbutton(
            nci_row, text="Auto-Detect Short NCI Contacts",
            variable=self.var_auto_nci, command=self._on_cleanup_changed,
        ).pack(side=tk.LEFT)
        ttk.Button(nci_row, text="Color...", command=self._choose_nci_color).pack(side=tk.RIGHT)

        h_box = ttk.LabelFrame(parent, text="Hydrogen Cleanup", padding=8)
        h_box.pack(fill=tk.X, pady=(0, 6))
        self.var_h_mode = tk.StringVar(value="All H")
        cb_h = ttk.Combobox(
            h_box, textvariable=self.var_h_mode,
            values=list(_H_MODE_LABEL_TO_KEY.keys()), state="readonly",
        )
        cb_h.pack(fill=tk.X)
        cb_h.bind("<<ComboboxSelected>>", lambda _e: self._on_cleanup_changed())

        spec_box = ttk.LabelFrame(parent, text="Spectator Ligands / Atoms", padding=8)
        spec_box.pack(fill=tk.X, pady=(0, 6))

        mode_row = ttk.Frame(spec_box)
        mode_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(mode_row, text="Mode:").pack(side=tk.LEFT)
        self.var_spec_mode = tk.StringVar(value="fade")
        ttk.Radiobutton(
            mode_row, text="Fade (Ghost)", value="fade", variable=self.var_spec_mode,
            command=self._on_cleanup_changed,
        ).pack(side=tk.LEFT, padx=6)
        ttk.Radiobutton(
            mode_row, text="Wireframe", value="wireframe", variable=self.var_spec_mode,
            command=self._on_cleanup_changed,
        ).pack(side=tk.LEFT)

        op_row = ttk.Frame(spec_box)
        op_row.pack(fill=tk.X, pady=(2, 4))
        ttk.Label(op_row, text="Fade Opacity:").pack(side=tk.LEFT)
        self.var_spec_opacity = tk.DoubleVar(value=0.28)
        sc_op = ttk.Scale(
            op_row, from_=0.10, to=0.75, variable=self.var_spec_opacity,
            command=lambda _v: self._on_cleanup_slider_changed(),
        )
        sc_op.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))
        self._bind_slider_undo(sc_op, "Spectator Fade Opacity")

        spec_btns = ttk.Frame(spec_box)
        spec_btns.pack(fill=tk.X, pady=(0, 3))
        ttk.Button(spec_btns, text="Highlight Only (Fog Others)", command=self.highlight_only_fog_others).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(spec_btns, text="Invert Selection", command=self.invert_selection).pack(side=tk.RIGHT)

        spec_btns2 = ttk.Frame(spec_box)
        spec_btns2.pack(fill=tk.X)
        ttk.Button(spec_btns2, text="Fog Selected", command=self._mark_selected_spectators).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(spec_btns2, text="Unmark Selected", command=self._unmark_selected_spectators).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(spec_btns2, text="Unfog All", command=self._restore_all_spectators).pack(side=tk.RIGHT)

        ts_box = ttk.LabelFrame(parent, text="Styled & Transition-State Bonds", padding=8)
        ts_box.pack(fill=tk.X, pady=(0, 6))
        self.ts_listbox = tk.Listbox(ts_box, height=3, exportselection=False, highlightthickness=1)
        self.ts_listbox.pack(fill=tk.X, pady=(0, 4))
        ts_ctrl = ttk.Frame(ts_box)
        ts_ctrl.pack(fill=tk.X)
        ttk.Button(ts_ctrl, text="Color...", command=self._change_ts_color).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(ts_ctrl, text="Dashes:").pack(side=tk.LEFT)
        self.var_ts_dashes = tk.IntVar(value=6)
        ttk.Spinbox(ts_ctrl, from_=3, to=14, width=4, textvariable=self.var_ts_dashes, command=self._update_selected_ts_dashes).pack(side=tk.LEFT, padx=4)
        ttk.Button(ts_ctrl, text="Delete", command=self._delete_selected_ts_bond).pack(side=tk.RIGHT)

        lbl_box = ttk.LabelFrame(parent, text="Measurement Labels (Drag on Canvas)", padding=8)
        lbl_box.pack(fill=tk.BOTH, expand=True)
        self.meas_listbox = tk.Listbox(lbl_box, height=3, exportselection=False, highlightthickness=1)
        self.meas_listbox.pack(fill=tk.BOTH, expand=True, pady=(0, 4))
        lbl_ctrl = ttk.Frame(lbl_box)
        lbl_ctrl.pack(fill=tk.X)
        ttk.Label(lbl_ctrl, text="Font pt:").pack(side=tk.LEFT)
        self.var_label_pt = tk.IntVar(value=13)
        ttk.Spinbox(lbl_ctrl, from_=8, to=28, width=4, textvariable=self.var_label_pt, command=self._on_style_var_changed).pack(side=tk.LEFT, padx=(4, 8))
        self.var_show_leader = tk.BooleanVar(value=True)
        ttk.Checkbutton(lbl_ctrl, text="Leader", variable=self.var_show_leader, command=self._toggle_selected_meas_leader).pack(side=tk.LEFT)
        ttk.Button(lbl_ctrl, text="Delete", command=self._delete_selected_measurement).pack(side=tk.RIGHT)

    def _build_export_tab(self, parent: ttk.Frame) -> None:
        exp_box = ttk.LabelFrame(parent, text="High-Definition Publication Export", padding=8)
        exp_box.pack(fill=tk.X, pady=(0, 10))

        row0 = ttk.Frame(exp_box)
        row0.pack(fill=tk.X, pady=3)
        ttk.Label(row0, text="Format:").pack(side=tk.LEFT)
        self.var_export_format = tk.StringVar(value="PNG (.png)")
        ttk.Combobox(
            row0, textvariable=self.var_export_format,
            values=list(EXPORT_FORMATS.keys()), state="readonly",
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))

        row1 = ttk.Frame(exp_box)
        row1.pack(fill=tk.X, pady=3)
        ttk.Label(row1, text="Journal Preset:").pack(side=tk.LEFT)
        self.var_journal_preset = tk.StringVar(value="ACS Single Column (3.25 in)")
        cb_j = ttk.Combobox(
            row1, textvariable=self.var_journal_preset,
            values=list(JOURNAL_PRESETS.keys()) + ["Custom"], state="readonly",
        )
        cb_j.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))
        cb_j.bind("<<ComboboxSelected>>", self._on_journal_preset_changed)

        row2 = ttk.Frame(exp_box)
        row2.pack(fill=tk.X, pady=3)
        ttk.Label(row2, text="Width (in):").pack(side=tk.LEFT)
        self.var_export_width_in = tk.DoubleVar(value=3.25)
        ttk.Entry(row2, textvariable=self.var_export_width_in, width=7).pack(side=tk.LEFT, padx=(6, 12))
        ttk.Label(row2, text="DPI:").pack(side=tk.LEFT)
        self.var_export_dpi = tk.IntVar(value=600)
        ttk.Combobox(row2, textvariable=self.var_export_dpi, values=[300, 600, 1200], state="readonly", width=6).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        row3 = ttk.Frame(exp_box)
        row3.pack(fill=tk.X, pady=3)
        ttk.Label(row3, text="Aspect Ratio:").pack(side=tk.LEFT)
        self.var_aspect = tk.StringVar(value="Canvas")
        ttk.Combobox(
            row3, textvariable=self.var_aspect,
            values=["Canvas", "4:3", "1:1", "16:9"], state="readonly", width=9,
        ).pack(side=tk.LEFT, padx=(6, 10))
        ttk.Label(row3, text="Quality:").pack(side=tk.LEFT)
        self.var_export_quality = tk.StringVar(value="Ultra HD (3×)")
        ttk.Combobox(
            row3, textvariable=self.var_export_quality,
            values=["Ultra HD (3×)", "Standard (2×)"], state="readonly", width=13,
        ).pack(side=tk.LEFT, padx=(6, 0))

        self.btn_export_png = ttk.Button(
            exp_box, text="Export Publication Image...", command=self._export_single_png,
        )
        self.btn_export_png.pack(fill=tk.X, pady=(8, 0))

        glb_box = ttk.LabelFrame(parent, text="PowerPoint 3D Export (.glb)", padding=8)
        glb_box.pack(fill=tk.X, pady=(0, 10))

        glb_r0 = ttk.Frame(glb_box)
        glb_r0.pack(fill=tk.X, pady=2)
        ttk.Label(glb_r0, text="Mesh Quality:").pack(side=tk.LEFT)
        self.var_glb_quality = tk.StringVar(value="Standard")
        ttk.Combobox(
            glb_r0, textvariable=self.var_glb_quality,
            values=["Standard", "High", "Compact (Large Mol)"], state="readonly", width=18,
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(8, 0))

        self.var_glb_apply_cam = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            glb_box, text="Match current camera view & Publication style",
            variable=self.var_glb_apply_cam,
        ).pack(anchor="w", pady=(2, 4))

        glb_btns = ttk.Frame(glb_box)
        glb_btns.pack(fill=tk.X)
        self.btn_export_glb = ttk.Button(
            glb_btns, text="Export 3D (.glb)...", command=self._export_single_glb,
        )
        self.btn_export_glb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.btn_export_anim_glb = ttk.Button(
            glb_btns, text="Export Animated (.glb)...", command=self._open_animated_glb_dialog,
        )
        self.btn_export_anim_glb.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Label(
            glb_box, text="PowerPoint: Insert -> 3D Models -> This Device", foreground="#64748b",
        ).pack(anchor="w", pady=(4, 0))

        batch_box = ttk.LabelFrame(parent, text="Batch Orientation Queue", padding=8)
        batch_box.pack(fill=tk.BOTH, expand=True)

        self.var_lock_batch_cam = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            batch_box, text="Lock current camera & style across all queued structures",
            variable=self.var_lock_batch_cam,
        ).pack(anchor="w", pady=(0, 4))

        self.batch_listbox = tk.Listbox(batch_box, height=6, exportselection=False, highlightthickness=1)
        self.batch_listbox.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self.batch_listbox.bind("<Double-Button-1>", self._preview_queued_structure)

        b_btns = ttk.Frame(batch_box)
        b_btns.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(b_btns, text="Add Files...", command=self._add_batch_files).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(b_btns, text="Remove", command=self._remove_batch_selected).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(b_btns, text="Clear", command=self._clear_batch_queue).pack(side=tk.RIGHT)

        self.btn_batch_export = ttk.Button(
            batch_box, text="Batch Export All...", command=self._batch_export_pngs,
        )
        self.btn_batch_export.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # Canvas Interaction (Rotate, Pan, Zoom, Select, Drag Labels)
    # ------------------------------------------------------------------
    def _bind_canvas_events(self) -> None:
        self.canvas.bind("<ButtonPress-1>", self._on_press_left)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

        self.canvas.bind("<ButtonPress-3>", self._on_press_right)
        self.canvas.bind("<B3-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-3>", self._on_release)

        self.canvas.bind("<ButtonPress-2>", self._on_press_right)
        self.canvas.bind("<B2-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-2>", self._on_release)

        self.canvas.bind("<Double-Button-3>", lambda _e: self._reset_view())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<Configure>", lambda _e: self._request_draw(force=True, quick=False))
        self.canvas.bind("<Expose>", lambda _e: self._request_draw(force=True, quick=False))

    def _hit_test_label(self, x: float, y: float) -> int | None:
        for idx, (x0, y0, x1, y1, _ax, _ay) in (self._hit_meta.get("labels") or {}).items():
            if (x0 - 4) <= x <= (x1 + 4) and (y0 - 4) <= y <= (y1 + 4):
                return int(idx)
        return None

    def _on_press_left(self, ev) -> None:
        self._press_pos = (ev.x, ev.y)
        self._drag_last = (ev.x, ev.y)
        self._moved = False

        if ev.state & 0x0001:
            self._drag_mode = "pan"
            self._drag_label_idx = None
            self._begin_gesture_undo("Pan View")
            return

        lbl_idx = self._hit_test_label(ev.x, ev.y)
        if lbl_idx is not None:
            self._drag_mode = "label"
            self._drag_label_idx = lbl_idx
            self._begin_gesture_undo("Move Label")
            return

        self._drag_mode = "rotate"
        self._drag_label_idx = None
        self._begin_gesture_undo("Rotate View")

    def _on_press_right(self, ev) -> None:
        self._press_pos = (ev.x, ev.y)
        self._drag_last = (ev.x, ev.y)
        self._moved = False
        self._drag_mode = "pan"
        self._drag_label_idx = None
        self._begin_gesture_undo("Pan View")

    def _on_drag(self, ev) -> None:
        if self._drag_last is None or self._drag_mode is None:
            return
        lx, ly = self._drag_last
        if not self._moved and abs(ev.x - lx) + abs(ev.y - ly) < 3:
            return
        self._moved = True
        dx = ev.x - lx
        dy = ev.y - ly
        self._drag_last = (ev.x, ev.y)

        if self._drag_mode == "label" and self._drag_label_idx is not None:
            w = max(1, self.canvas.winfo_width())
            h = max(1, self.canvas.winfo_height())
            min_dim = float(min(w, h))
            if 0 <= self._drag_label_idx < len(self.scene.measurements):
                m = self.scene.measurements[self._drag_label_idx]
                m.offset_x += dx / min_dim
                m.offset_y += dy / min_dim
                self._request_draw(force=False, quick=True)
            return

        if self._drag_mode == "pan":
            w = max(1, self.canvas.winfo_width())
            h = max(1, self.canvas.winfo_height())
            min_dim = float(min(w, h))
            self.scene.camera.pan_x += dx / min_dim
            self.scene.camera.pan_y += dy / min_dim
            self._request_draw(force=False, quick=True)
            return

        if self._drag_mode == "rotate":
            self.scene.camera.pitch += dy * 0.012
            p = self.scene.camera.pitch % (2.0 * math.pi)
            if math.pi / 2.0 < p < 3.0 * math.pi / 2.0:
                self.scene.camera.yaw -= dx * 0.012
            else:
                self.scene.camera.yaw += dx * 0.012
            self._request_draw(force=False, quick=True)

    def _on_release(self, ev) -> None:
        was_click = (
            self._press_pos is not None
            and not self._moved
            and abs(ev.x - self._press_pos[0]) + abs(ev.y - self._press_pos[1]) < 4
            and getattr(ev, "num", 1) == 1
        )
        self._drag_mode = None
        self._drag_label_idx = None
        self._drag_last = None
        self._press_pos = None

        if was_click:
            self._pending_gesture_snapshot = None
            self._handle_atom_click(ev.x, ev.y)
        else:
            self._commit_gesture_undo()
            self._request_draw(force=True, quick=False)

    def _on_wheel(self, ev) -> None:
        self._begin_gesture_undo("Zoom View")
        num = getattr(ev, "num", None)
        if num == 4:
            zoom_in = True
        elif num == 5:
            zoom_in = False
        else:
            zoom_in = (getattr(ev, "delta", 0) or 0) > 0
        step = 1.10 if zoom_in else 0.90
        self.scene.camera.zoom = max(0.30, min(5.0, self.scene.camera.zoom * step))
        self._request_draw(force=False, quick=True)
        if self._finalize_job is not None:
            try:
                self.canvas.after_cancel(self._finalize_job)
            except Exception:
                pass

        def _finish_zoom():
            self._finalize_job = None
            self._commit_gesture_undo()
            self._request_draw(force=True, quick=False)

        self._finalize_job = self.canvas.after(200, _finish_zoom)

    def _handle_atom_click(self, x: float, y: float) -> None:
        atoms_meta = self._hit_meta.get("atoms") or {}
        best_i = None
        best_d = float("inf")
        front = -float("inf")
        for i, (sx, sy, sz, r) in atoms_meta.items():
            d2 = (sx - x) ** 2 + (sy - y) ** 2
            if d2 <= r * r:
                surf = sz + math.sqrt(max(0.0, r * r - d2))
                if surf > front:
                    best_i, best_d, front = i, d2, surf
            elif front == -float("inf") and d2 < best_d and d2 <= max(10.0, r + 3.0) ** 2:
                best_i, best_d = i, d2

        if best_i is None:
            self._selected_order = []
        else:
            if best_i in self._selected_order:
                self._selected_order = [i for i in self._selected_order if i != best_i]
            else:
                self._selected_order = self._selected_order + [best_i]

        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    # ------------------------------------------------------------------
    # Rendering Pipeline Dispatch
    # ------------------------------------------------------------------
    def _request_draw(self, *, force: bool = False, quick: bool = False) -> None:
        if not hasattr(self, "canvas") or not self.canvas.winfo_exists():
            return
        now_ms = time.perf_counter() * 1000.0
        if force or (now_ms - self._last_draw_ms >= 22.0):
            self._last_draw_ms = now_ms
            self._draw_canvas(quick=quick)
            return
        if self._draw_scheduled:
            return
        self._draw_scheduled = True

        def _flush():
            self._draw_scheduled = False
            self._last_draw_ms = time.perf_counter() * 1000.0
            self._draw_canvas(quick=quick)

        self.canvas.after(12, _flush)

    def _get_checker_backdrop(self, w: int, h: int) -> Image.Image:
        key = (w, h, "dark" if self._is_dark else "light")
        cached = self._checker_cache.get(key)
        if cached is not None:
            return cached
        c1 = (42, 48, 58) if self._is_dark else (241, 245, 249)
        c2 = (30, 36, 44) if self._is_dark else (226, 232, 240)
        tile = 16
        img = Image.new("RGBA", (w, h), c1 + (255,))
        draw = ImageDraw.Draw(img)
        for yy in range(0, h, tile):
            for xx in range((yy // tile) % 2 * tile, w, tile * 2):
                draw.rectangle([xx, yy, xx + tile - 1, yy + tile - 1], fill=c2 + (255,))
        self._checker_cache = {key: img}
        return img

    def _draw_canvas(self, *, quick: bool = False, supersample_override: int | None = None) -> None:
        w = max(2, self.canvas.winfo_width())
        h = max(2, self.canvas.winfo_height())
        if w < 16 or h < 16:
            return

        if supersample_override is not None:
            ss = int(supersample_override)
        else:
            ss = 1 if quick else (1 if w * h > 900_000 else 2)
        rgba, hit_meta = render_publication_image(self.scene, w, h, supersample=ss, quick=quick)
        self._present_rendered_image(rgba, hit_meta, w, h)

    def _present_rendered_image(self, rgba: Image.Image, hit_meta: dict, w: int, h: int) -> None:
        self._hit_meta = hit_meta
        if self.scene.style.transparent_bg:
            backdrop = self._get_checker_backdrop(w, h).copy()
            backdrop.alpha_composite(rgba)
            display_img = backdrop.convert("RGB")
        else:
            display_img = rgba.convert("RGB")

        self.canvas.delete("all")
        self._preview_photo = ImageTk.PhotoImage(display_img, master=self.canvas)
        self.canvas.create_image(0, 0, image=self._preview_photo, anchor="nw")

        atoms_meta = hit_meta.get("atoms") or {}
        for idx, i in enumerate(self._selected_order):
            if i not in atoms_meta:
                continue
            sx, sy, _sz, r = atoms_meta[i]
            ring = r + 4
            col = "#14b8a6" if not self._is_dark else "#2dd4bf"
            self.canvas.create_oval(sx - ring, sy - ring, sx + ring, sy + ring, outline=col, width=2.5)
            self.canvas.create_text(
                sx + ring + 4, sy - ring, text=str(idx + 1), fill=col, font=("TkDefaultFont", 8, "bold"),
            )

        if w >= 360 and h >= 180:
            hint_col = "#94a3b8" if self._is_dark else "#64748b"
            undo_key = "Cmd+Z" if sys.platform == "darwin" else "Ctrl+Z"
            self.canvas.create_text(
                10, h - 10, anchor="sw", fill=hint_col, font=("TkDefaultFont", 8),
                text=f"Drag: rotate  ·  Shift/Right-drag: pan  ·  Scroll: zoom  ·  Drag labels  ·  {undo_key}: Undo",
            )

    def render_hd_preview(self) -> None:
        """Render a 3x supersampled Ultra-HD preview of the current scene on a background thread."""
        if not hasattr(self, "canvas") or not self.canvas.winfo_exists() or self._export_busy:
            return
        w = max(200, self.canvas.winfo_width())
        h = max(200, self.canvas.winfo_height())
        snapshot = PublicationScene.from_dict(self.scene.to_dict())
        self.btn_hd_preview.config(state=tk.DISABLED)
        self._status_var.set("Rendering Ultra-HD Preview (3× supersampled)...")

        def _worker():
            t0 = time.perf_counter()
            rgba, meta = render_publication_image(snapshot, w, h, supersample=3, quick=False)
            dt = time.perf_counter() - t0

            def _done():
                if not self.main_frame.winfo_exists():
                    return
                self.btn_hd_preview.config(state=tk.NORMAL)
                self._present_rendered_image(rgba, meta, w, h)
                self._status_var.set(f"HD Preview ready (3× supersampled, {dt:.2f}s).")

            if self.main_frame.winfo_exists():
                self.main_frame.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _popout_hd_preview(self) -> None:
        """Render a crisp 1400px-wide preview in a pop-out inspection window."""
        if not self.scene.rows:
            return
        snapshot = PublicationScene.from_dict(self.scene.to_dict())
        aspect = self._resolve_aspect_ratio()
        pw = 1350
        ph = max(400, int(round(pw / max(0.4, aspect))))
        self._status_var.set("Rendering Pop-out HD Preview...")

        def _worker():
            t0 = time.perf_counter()
            rgba, _ = render_publication_image(snapshot, pw, ph, supersample=2, quick=False)
            dt = time.perf_counter() - t0

            def _show():
                if not self.main_frame.winfo_exists():
                    return
                self._status_var.set(f"Pop-out HD view ready ({pw}×{ph}, {dt:.2f}s).")
                win = tk.Toplevel(self.main_frame)
                win.title(f"HD Preview — {snapshot.title} ({pw}×{ph})")
                win.geometry("980x740")
                disp = rgba.convert("RGB") if not snapshot.style.transparent_bg else rgba
                if snapshot.style.transparent_bg:
                    bg = self._get_checker_backdrop(pw, ph).copy()
                    bg.alpha_composite(rgba)
                    disp = bg.convert("RGB")
                # Scale to fit window cleanly while keeping sharp LANCZOS downscale
                fit = disp.copy()
                fit.thumbnail((940, 680), Image.Resampling.LANCZOS)
                lbl = ttk.Label(win)
                lbl.pack(expand=True, padx=10, pady=10)
                photo = ImageTk.PhotoImage(fit, master=win)
                lbl._photo_ref = photo
                lbl.configure(image=photo)

            if self.main_frame.winfo_exists():
                self.main_frame.after(0, _show)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Selection, Bond Styles & Annotation Actions
    # ------------------------------------------------------------------
    def _update_selection_controls(self) -> None:
        n = len(self._selected_order)
        if n == 0:
            self._sel_info_var.set("Click 1–4 atoms to annotate TS bonds, distances, angles, bond styles, or focus.")
        elif n == 1:
            i = self._selected_order[0]
            sym = self.scene.rows[i][0] if i < len(self.scene.rows) else "?"
            self._sel_info_var.set(f"1 atom selected: {sym}{i + 1}")
        elif n == 2:
            i, j = self._selected_order
            _, txt = compute_measurement_value(self.scene.rows, "distance", [i, j])
            s1 = f"{self.scene.rows[i][0]}{i + 1}"
            s2 = f"{self.scene.rows[j][0]}{j + 1}"
            self._sel_info_var.set(f"2 atoms selected: {s1}–{s2} = {txt}")
        elif n == 3:
            _, txt = compute_measurement_value(self.scene.rows, "angle", self._selected_order)
            self._sel_info_var.set(f"3 atoms selected: Angle = {txt}")
        elif n == 4:
            _, txt = compute_measurement_value(self.scene.rows, "dihedral", self._selected_order)
            self._sel_info_var.set(f"4 atoms selected: Dihedral = {txt}")
        else:
            self._sel_info_var.set(f"{n} atoms selected — click 'Highlight Only (Fog Others)' or '+ Haptic (ηⁿ)'")

        has_rows = bool(self.scene.rows)
        self.btn_highlight_only.config(state=tk.NORMAL if n >= 1 else tk.DISABLED)
        self.btn_invert_sel.config(state=tk.NORMAL if has_rows else tk.DISABLED)
        self.btn_unfog_all.config(state=tk.NORMAL if self.scene.style.spectator_atoms else tk.DISABLED)
        self.btn_pin_label.config(state=tk.NORMAL if n >= 1 else tk.DISABLED)
        self.btn_add_ts.config(state=tk.NORMAL if n == 2 else tk.DISABLED)
        self.btn_add_dist.config(state=tk.NORMAL if n == 2 else tk.DISABLED)
        self.btn_add_ang.config(state=tk.NORMAL if n == 3 else tk.DISABLED)
        self.btn_add_dih.config(state=tk.NORMAL if n == 4 else tk.DISABLED)
        self.btn_apply_bond.config(state=tk.NORMAL if n == 2 else tk.DISABLED)
        self.btn_newman.config(state=tk.NORMAL if n == 2 else tk.DISABLED)
        self.btn_haptic.config(state=tk.NORMAL if n >= 3 else tk.DISABLED)
        self.btn_focus_atom.config(state=tk.NORMAL if n == 1 else tk.DISABLED)
        self.btn_fade_sel.config(state=tk.NORMAL if n >= 1 else tk.DISABLED)
        self.btn_clear_sel.config(state=tk.NORMAL if n >= 1 else tk.DISABLED)

    def invert_selection(self) -> None:
        """Select all visible atoms other than the currently selected ones."""
        if not self.scene.rows:
            return
        sel = set(self._selected_order)
        atoms_meta = self._hit_meta.get("atoms") or {}
        if atoms_meta:
            candidates = sorted(atoms_meta.keys())
        else:
            candidates = list(range(len(self.scene.rows)))
        self._selected_order = [i for i in candidates if i not in sel]
        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    def highlight_only_fog_others(self) -> None:
        """Keep selected atoms crisp and fog all other atoms in one click."""
        if not self._selected_order:
            return
        self._push_undo("Highlight Selected (Fog Others)")
        keep = set(self._selected_order)
        self.scene.style.spectator_mode = "fade"
        self.scene.style.spectator_atoms = [i for i in range(len(self.scene.rows)) if i not in keep]
        self._selected_order = []
        self._sync_vars_from_scene()
        self._update_selection_controls()
        self._status_var.set(f"Highlighted {len(keep)} atom(s); fogged {len(self.scene.style.spectator_atoms)} others.")
        self._request_draw(force=True, quick=False)

    def toggle_custom_label_on_sel(self) -> None:
        """Pin or unpin explicit element labels on the selected atoms."""
        if not self._selected_order:
            return
        self._push_undo("Toggle Atom Label")
        pinned = set(self.scene.style.custom_labeled_atoms or [])
        sel = set(self._selected_order)
        if sel.issubset(pinned):
            pinned -= sel
        else:
            pinned |= sel
        self.scene.style.custom_labeled_atoms = sorted(pinned)
        if self.scene.style.atom_label_mode == "off":
            self.scene.style.atom_label_mode = "essential"
        self._sync_vars_from_scene()
        self._request_draw(force=True, quick=False)

    def _clear_selection(self) -> None:
        self._selected_order = []
        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    def _add_ts_bond_from_sel(self) -> None:
        if len(self._selected_order) != 2:
            return
        self._push_undo("Add Dashed TS Bond")
        i, j = sorted(self._selected_order)
        self.scene.bonds = [(a, b) for (a, b) in self.scene.bonds if {a, b} != {i, j}]
        self.scene.styled_bonds = [sb for sb in self.scene.styled_bonds if {sb.i, sb.j} != {i, j} or sb.kind == "haptic"]
        if not any({ts.i, ts.j} == {i, j} for ts in self.scene.ts_bonds):
            self.scene.ts_bonds.append(TSBond(i=i, j=j, dashes=max(2, int(self.var_ts_dashes.get()))))
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _apply_bond_style_from_sel(self) -> None:
        if len(self._selected_order) != 2:
            return
        kind = _BOND_LABEL_TO_KEY.get(self.var_bond_kind.get(), "ts")
        if kind == "haptic":
            self._add_haptic_from_sel()
            return
        self._push_undo(f"Bond Style ({BOND_KIND_LABELS.get(kind, kind)})")
        i, j = self._selected_order[0], self._selected_order[1]
        pair = {i, j}
        self.scene.ts_bonds = [ts for ts in self.scene.ts_bonds if {ts.i, ts.j} != pair]
        self.scene.styled_bonds = [sb for sb in self.scene.styled_bonds if {sb.i, sb.j} != pair or sb.kind == "haptic"]

        default_col = {"ts": "#e11d48", "nci": self.scene.style.hbond_color}.get(kind, "#e11d48")
        self.scene.styled_bonds.append(
            StyledBond(i=i, j=j, kind=kind, color=default_col, dashes=max(2, int(self.var_ts_dashes.get())))
        )
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _add_haptic_from_sel(self) -> None:
        if len(self._selected_order) < 2:
            return
        self._push_undo("Add Haptic Bond")
        center = self._selected_order[0]
        ring = list(self._selected_order[1:])
        self.scene.styled_bonds.append(
            StyledBond(i=center, j=ring[0], kind="haptic", color="#d97706", dashes=6, haptic_atoms=ring)
        )
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _align_newman_from_sel(self) -> None:
        if len(self._selected_order) != 2:
            return
        self._push_undo("Newman Projection View")
        i, j = self._selected_order[0], self._selected_order[1]
        self.scene.camera = align_camera_newman(self.scene.rows, i, j, zoom=self.scene.camera.zoom)
        if not any(sb.kind == "newman" and {sb.i, sb.j} == {i, j} for sb in self.scene.styled_bonds):
            self.scene.styled_bonds.append(StyledBond(i=i, j=j, kind="newman"))
        self._refresh_annotation_lists()
        self._status_var.set(f"Aligned Newman view along {self._atom_tag(i)} → {self._atom_tag(j)}.")
        self._request_draw(force=True, quick=False)

    def _focus_selected_atom(self) -> None:
        if len(self._selected_order) != 1:
            return
        self._push_undo("Focus Atom")
        idx = self._selected_order[0]
        self.scene.style.focus_atom = idx
        self._focus_target_var.set(f"Focus Plane: {self._atom_tag(idx)}")
        if self.scene.style.dof_strength < 0.05:
            self.scene.style.dof_strength = 0.45
            self._syncing_vars = True
            self.var_dof_strength.set(0.45)
            self._syncing_vars = False
        self._request_draw(force=True, quick=False)

    def _reset_focus_atom(self) -> None:
        self._push_undo("Reset Focus Plane")
        self.scene.style.focus_atom = None
        self._focus_target_var.set("Focus Plane: Molecule Center")
        self._request_draw(force=True, quick=False)

    def _add_measurement_from_sel(self, kind: str) -> None:
        req = {"distance": 2, "angle": 3, "dihedral": 4}[kind]
        if len(self._selected_order) != req:
            return
        self._push_undo(f"Add {kind.title()} Label")
        atoms = list(self._selected_order)
        self.scene.measurements.append(MeasurementLabel(kind=kind, atoms=atoms))
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _toggle_spectator_from_sel(self) -> None:
        if not self._selected_order:
            return
        self._push_undo("Toggle Spectator")
        spec = set(self.scene.style.spectator_atoms)
        sel = set(self._selected_order)
        if sel.issubset(spec):
            spec -= sel
        else:
            spec |= sel
        self.scene.style.spectator_atoms = sorted(spec)
        self._request_draw(force=True, quick=False)

    def _mark_selected_spectators(self) -> None:
        if not self._selected_order:
            return
        self._push_undo("Mark Spectators")
        self.scene.style.spectator_atoms = sorted(set(self.scene.style.spectator_atoms) | set(self._selected_order))
        self._request_draw(force=True, quick=False)

    def _unmark_selected_spectators(self) -> None:
        if not self._selected_order:
            return
        self._push_undo("Unmark Spectators")
        self.scene.style.spectator_atoms = sorted(set(self.scene.style.spectator_atoms) - set(self._selected_order))
        self._request_draw(force=True, quick=False)

    def _restore_all_spectators(self) -> None:
        if not self.scene.style.spectator_atoms:
            return
        self._push_undo("Unfog All Spectators")
        self.scene.style.spectator_atoms = []
        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    def _atom_tag(self, idx: int) -> str:
        if 0 <= idx < len(self.scene.rows):
            return f"{self.scene.rows[idx][0]}{idx + 1}"
        return str(idx + 1)

    def _refresh_annotation_lists(self) -> None:
        if hasattr(self, "ts_listbox"):
            self.ts_listbox.delete(0, tk.END)
            self._bond_list_refs: list[tuple[str, int]] = []
            for idx, ts in enumerate(self.scene.ts_bonds):
                self._bond_list_refs.append(("ts", idx))
                self.ts_listbox.insert(
                    tk.END, f"[TS] {self._atom_tag(ts.i)} ··· {self._atom_tag(ts.j)} ({ts.dashes} dashes)"
                )
            for idx, sb in enumerate(self.scene.styled_bonds):
                self._bond_list_refs.append(("styled", idx))
                kind_lbl = BOND_KIND_LABELS.get(sb.kind, sb.kind)
                if sb.kind == "haptic":
                    tgt = f"η{len(sb.haptic_atoms)}({','.join(self._atom_tag(a) for a in sb.haptic_atoms[:3])})"
                else:
                    tgt = self._atom_tag(sb.j)
                self.ts_listbox.insert(tk.END, f"[{kind_lbl}] {self._atom_tag(sb.i)} → {tgt}")

        if hasattr(self, "meas_listbox"):
            self.meas_listbox.delete(0, tk.END)
            for m in self.scene.measurements:
                _, txt = compute_measurement_value(self.scene.rows, m.kind, m.atoms)
                names = "-".join(self._atom_tag(a) for a in m.atoms)
                self.meas_listbox.insert(tk.END, f"{m.kind.title()}: {names} ({m.custom_text or txt})")

    def _change_ts_color(self) -> None:
        sel = self.ts_listbox.curselection()
        if not sel:
            if self.scene.ts_bonds:
                ref = ("ts", 0)
            elif self.scene.styled_bonds:
                ref = ("styled", 0)
            else:
                return
        else:
            ref = self._bond_list_refs[int(sel[0])]
        kind_ref, idx = ref
        target = self.scene.ts_bonds[idx] if kind_ref == "ts" else self.scene.styled_bonds[idx]
        _, hex_col = colorchooser.askcolor(color=target.color, title="Select Bond Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("Change Bond Color")
            target.color = hex_col
            self._refresh_annotation_lists()
            self._request_draw(force=True, quick=False)

    def _update_selected_ts_dashes(self) -> None:
        dashes = max(2, int(self.var_ts_dashes.get()))
        self._push_undo("Change Bond Dashes")
        sel = self.ts_listbox.curselection()
        refs = [self._bond_list_refs[int(sel[0])]] if sel else list(getattr(self, "_bond_list_refs", []))
        for kind_ref, idx in refs:
            if kind_ref == "ts" and idx < len(self.scene.ts_bonds):
                self.scene.ts_bonds[idx].dashes = dashes
            elif kind_ref == "styled" and idx < len(self.scene.styled_bonds):
                self.scene.styled_bonds[idx].dashes = dashes
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _delete_selected_ts_bond(self) -> None:
        sel = self.ts_listbox.curselection()
        if not sel:
            return
        self._push_undo("Delete Styled Bond")
        kind_ref, idx = self._bond_list_refs[int(sel[0])]
        if kind_ref == "ts" and idx < len(self.scene.ts_bonds):
            del self.scene.ts_bonds[idx]
        elif kind_ref == "styled" and idx < len(self.scene.styled_bonds):
            del self.scene.styled_bonds[idx]
        self._refresh_annotation_lists()
        self._request_draw(force=True, quick=False)

    def _toggle_selected_meas_leader(self) -> None:
        self._push_undo("Toggle Label Leader")
        show = bool(self.var_show_leader.get())
        sel = self.meas_listbox.curselection()
        targets = [int(sel[0])] if sel else list(range(len(self.scene.measurements)))
        for idx in targets:
            if 0 <= idx < len(self.scene.measurements):
                self.scene.measurements[idx].show_leader = show
        self._request_draw(force=True, quick=False)

    def _delete_selected_measurement(self) -> None:
        sel = self.meas_listbox.curselection()
        if not sel:
            return
        self._push_undo("Delete Label")
        idx = int(sel[0])
        if 0 <= idx < len(self.scene.measurements):
            del self.scene.measurements[idx]
            self._refresh_annotation_lists()
            self._request_draw(force=True, quick=False)

    # ------------------------------------------------------------------
    # Style, Lights & Focus Sync
    # ------------------------------------------------------------------
    def _sync_vars_from_scene(self) -> None:
        self._syncing_vars = True
        try:
            st = self.scene.style
            self.var_preset.set(_PRESET_KEY_TO_LABEL.get(st.preset, STYLE_PRESETS["cylview_classic"]["label"]))
            self.var_atom_scale.set(st.atom_scale)
            self.var_bond_scale.set(st.bond_radius_scale)
            self.var_ao.set(st.ao_strength)
            self.var_outline.set(st.outline_strength)
            self.var_perspective.set(st.perspective)
            self.var_transparent_bg.set(st.transparent_bg)
            self.var_show_labels.set(st.show_atom_labels)
            self.var_show_numbers.set(st.show_atom_numbers)
            self.var_bond_color_mode.set(_BOND_COLOR_TO_LABEL.get(st.bond_color_mode, "Metallic Silver-Grey"))
            self.var_atom_label_mode.set(_ATOM_LABEL_MODE_TO_LABEL.get(st.atom_label_mode, "Essential (1 per element)"))
            self.var_label_style.set(_CALLOUT_STYLE_TO_LABEL.get(st.label_style, "Journal Arrow (Clean)"))
            self.var_h_mode.set(_H_MODE_KEY_TO_LABEL.get(st.hydrogen_mode, "Frosted C–H (Journal)"))
            self.var_spec_mode.set(st.spectator_mode)
            self.var_spec_opacity.set(st.spectator_opacity)
            self.var_label_pt.set(st.label_font_pt)
            self.var_shadow_strength.set(st.shadow_strength)
            self.var_shadow_softness.set(st.shadow_softness)
            self.var_fog_density.set(st.fog_density)
            self.var_dof_strength.set(st.dof_strength)
            self.var_auto_hbonds.set(st.auto_hbonds)
            self.var_auto_nci.set(st.auto_nci)
            if st.focus_atom is not None and 0 <= st.focus_atom < len(self.scene.rows):
                self._focus_target_var.set(f"Focus Plane: {self._atom_tag(st.focus_atom)}")
            else:
                self._focus_target_var.set("Focus Plane: Molecule Center")
            self._sync_light_vars()
            self._scene_title_var.set(self.scene.title or "Untitled Structure")
        finally:
            self._syncing_vars = False

    def _sync_light_vars(self) -> None:
        lights = self.scene.style.lights or default_lights()
        idx = max(0, min(len(lights) - 1, self._active_light_idx))
        lgt = lights[idx]
        self.var_light_enabled.set(lgt.enabled)
        self.var_light_shadow.set(lgt.cast_shadow)
        self.var_light_az.set(lgt.azimuth)
        self.var_light_el.set(lgt.elevation)
        self.var_light_int.set(lgt.intensity)

    def _on_light_slot_changed(self, _event=None) -> None:
        slot = self.var_light_pick.get()
        self._active_light_idx = 0 if "1" in slot else (1 if "2" in slot else 2)
        self._syncing_vars = True
        try:
            self._sync_light_vars()
        finally:
            self._syncing_vars = False

    def _on_light_edited(self, *, quick: bool = False) -> None:
        if self._syncing_vars:
            return
        if not quick and self._pending_gesture_snapshot is None:
            self._push_undo("Light Setting")
        if not self.scene.style.lights:
            self.scene.style.lights = default_lights()
        lgt = self.scene.style.lights[self._active_light_idx]
        lgt.enabled = bool(self.var_light_enabled.get())
        lgt.cast_shadow = bool(self.var_light_shadow.get())
        lgt.azimuth = float(self.var_light_az.get())
        lgt.elevation = float(self.var_light_el.get())
        lgt.intensity = float(self.var_light_int.get())
        self._request_draw(force=not quick, quick=quick)

    def _choose_light_color(self) -> None:
        if not self.scene.style.lights:
            self.scene.style.lights = default_lights()
        lgt = self.scene.style.lights[self._active_light_idx]
        _, hex_col = colorchooser.askcolor(color=lgt.color, title="Select Light Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("Light Color")
            lgt.color = hex_col
            self._request_draw(force=True, quick=False)

    def _reset_lights(self) -> None:
        self._push_undo("Reset 3-Light Studio")
        self.scene.style.lights = default_lights()
        self._syncing_vars = True
        try:
            self._sync_light_vars()
        finally:
            self._syncing_vars = False
        self._request_draw(force=True, quick=False)

    def _on_lights_slider_changed(self) -> None:
        if self._syncing_vars:
            return
        st = self.scene.style
        st.shadow_strength = float(self.var_shadow_strength.get())
        st.shadow_softness = float(self.var_shadow_softness.get())
        st.fog_density = float(self.var_fog_density.get())
        st.dof_strength = float(self.var_dof_strength.get())
        self._request_draw(force=False, quick=True)

    def _on_preset_selected(self, _event=None) -> None:
        if self._syncing_vars:
            return
        key = _PRESET_LABEL_TO_KEY.get(self.var_preset.get(), "cylview_classic")
        self._push_undo(f"Preset: {self.var_preset.get()}")
        self.scene.style.apply_preset(key)
        self._sync_vars_from_scene()
        self._request_draw(force=True, quick=False)

    def _import_style_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Import Style File",
            filetypes=[("AutoChemy Style", "*.style *.json"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        if not path:
            return
        try:
            loaded = RenderStyle.load_style_file(path)
            self._push_undo("Import Style")
            loaded.spectator_atoms = list(self.scene.style.spectator_atoms)
            loaded.focus_atom = self.scene.style.focus_atom
            self.scene.style = loaded
            self._sync_vars_from_scene()
            self._status_var.set(f"Imported style: {os.path.basename(path)}")
            self._request_draw(force=True, quick=False)
        except Exception as exc:
            messagebox.showerror("Import Style Error", str(exc), parent=self.main_frame)

    def _export_style_dialog(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Export Shareable Style File",
            defaultextension=".style",
            initialfile="autochemy_house.style",
            filetypes=[("AutoChemy Style", "*.style"), ("JSON", "*.json")],
            parent=self.main_frame,
        )
        if not path:
            return
        try:
            self.scene.style.save_style_file(path)
            self._status_var.set(f"Exported style: {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("Export Style Error", str(exc), parent=self.main_frame)

    def _on_style_slider_changed(self) -> None:
        if self._syncing_vars:
            return
        st = self.scene.style
        st.atom_scale = float(self.var_atom_scale.get())
        st.bond_radius_scale = float(self.var_bond_scale.get())
        st.ao_strength = float(self.var_ao.get())
        st.outline_strength = float(self.var_outline.get())
        st.perspective = float(self.var_perspective.get())
        self._request_draw(force=False, quick=True)

    def _on_style_var_changed(self) -> None:
        if self._syncing_vars:
            return
        self._push_undo("Display Setting")
        st = self.scene.style
        st.transparent_bg = bool(self.var_transparent_bg.get())
        st.bond_color_mode = _BOND_COLOR_LABEL_TO_MODE.get(self.var_bond_color_mode.get(), "metallic_grey")
        st.atom_label_mode = _ATOM_LABEL_TO_MODE.get(self.var_atom_label_mode.get(), "essential")
        st.label_style = _CALLOUT_LABEL_TO_STYLE.get(self.var_label_style.get(), "journal_arrow")
        st.show_atom_labels = st.atom_label_mode in ("all", "all_numbers")
        st.show_atom_numbers = st.atom_label_mode == "all_numbers"
        try:
            st.label_font_pt = max(8, min(28, int(self.var_label_pt.get())))
        except Exception:
            pass
        self._request_draw(force=True, quick=False)

    def _choose_arrow_color(self) -> None:
        _, hex_col = colorchooser.askcolor(color=self.scene.style.arrow_color, title="Callout Arrow Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("Callout Arrow Color")
            self.scene.style.arrow_color = hex_col
            self._request_draw(force=True, quick=False)

    def _on_cleanup_changed(self) -> None:
        if self._syncing_vars:
            return
        self._push_undo("Cleanup / Interaction Setting")
        st = self.scene.style
        st.hydrogen_mode = _H_MODE_LABEL_TO_KEY.get(self.var_h_mode.get(), "all")
        st.spectator_mode = self.var_spec_mode.get()
        st.spectator_opacity = float(self.var_spec_opacity.get())
        st.auto_hbonds = bool(self.var_auto_hbonds.get())
        st.auto_nci = bool(self.var_auto_nci.get())
        self._request_draw(force=True, quick=False)

    def _on_cleanup_slider_changed(self) -> None:
        if self._syncing_vars:
            return
        self.scene.style.spectator_opacity = float(self.var_spec_opacity.get())
        self._request_draw(force=False, quick=True)

    def _choose_hbond_color(self) -> None:
        _, hex_col = colorchooser.askcolor(color=self.scene.style.hbond_color, title="H-Bond Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("H-Bond Color")
            self.scene.style.hbond_color = hex_col
            self._request_draw(force=True, quick=False)

    def _choose_nci_color(self) -> None:
        _, hex_col = colorchooser.askcolor(color=self.scene.style.nci_color, title="NCI Contact Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("NCI Color")
            self.scene.style.nci_color = hex_col
            self._request_draw(force=True, quick=False)

    def _choose_bg_color(self) -> None:
        _, hex_col = colorchooser.askcolor(color=self.scene.style.bg_color, title="Select Background Color", parent=self.main_frame)
        if hex_col:
            self._push_undo("Background Color")
            self.scene.style.bg_color = hex_col
            self.scene.style.transparent_bg = False
            self._syncing_vars = True
            self.var_transparent_bg.set(False)
            self._syncing_vars = False
            self._request_draw(force=True, quick=False)

    def _choose_element_color(self) -> None:
        el = (self.var_elem_pick.get() or "C").upper()
        cur = self.scene.style.element_colors.get(el) or CYLVIEW_ELEMENT_COLORS.get(el, "#9aa3ad")
        _, hex_col = colorchooser.askcolor(color=cur, title=f"Select Color for {el}", parent=self.main_frame)
        if hex_col:
            self._push_undo(f"Element Color ({el})")
            self.scene.style.element_colors[el] = hex_col
            self._request_draw(force=True, quick=False)

    def _reset_element_colors(self) -> None:
        if not self.scene.style.element_colors:
            return
        self._push_undo("Reset Element Colors")
        self.scene.style.element_colors.clear()
        self._request_draw(force=True, quick=False)

    def _reset_view(self) -> None:
        self._push_undo("Reset Camera")
        self.scene.camera = CameraState(yaw=0.35, pitch=0.25, roll=0.0, zoom=1.0, pan_x=0.0, pan_y=0.0)
        self._request_draw(force=True, quick=False)

    def _zoom_fit(self) -> None:
        self._push_undo("Zoom Fit")
        self.scene.camera.zoom = 1.0
        self.scene.camera.pan_x = 0.0
        self.scene.camera.pan_y = 0.0
        self._request_draw(force=True, quick=False)

    # ------------------------------------------------------------------
    # File I/O, Scene Persistence, Export & Batch Queue
    # ------------------------------------------------------------------
    def _load_structure_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Open Molecular Structure",
            filetypes=[
                ("Structure Files", "*.xyz *.out *.log *.mol *.sdf *.cif"),
                ("XYZ Files", "*.xyz"),
                ("All Files", "*.*"),
            ],
            parent=self.main_frame,
        )
        if not path:
            return
        try:
            rows = cylview_bridge.parse_xyz_file(path)
        except Exception as exc:
            messagebox.showerror("Load Error", f"Could not parse structure:\n{exc}", parent=self.main_frame)
            return
        if not rows:
            messagebox.showwarning("Empty Structure", "No atomic coordinates found in file.", parent=self.main_frame)
            return

        self._push_undo("Load Structure")
        title = os.path.splitext(os.path.basename(path))[0]
        style = RenderStyle.from_dict(self.scene.to_dict()["style"])
        style.spectator_atoms = []
        style.focus_atom = None
        self.scene = PublicationScene(
            title=title,
            source_path=path,
            rows=rows,
            camera=CameraState(
                yaw=self.scene.camera.yaw,
                pitch=self.scene.camera.pitch,
                roll=self.scene.camera.roll,
                zoom=1.0,
            ),
            style=style,
        )
        self._selected_order = []
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._status_var.set(f"Loaded {title} ({len(rows)} atoms).")
        self._request_draw(force=True, quick=False)

    def _export_oriented_xyz_dialog(self) -> None:
        if not self.scene.rows:
            return
        default_name = cylview_bridge._sanitize_filename_stem(self.scene.title) + "_oriented.xyz"
        out_path = filedialog.asksaveasfilename(
            title="Export Camera-Oriented XYZ",
            defaultextension=".xyz",
            initialfile=default_name,
            filetypes=[("XYZ Files", "*.xyz")],
            parent=self.main_frame,
        )
        if not out_path:
            return
        tmp = cylview_bridge.write_oriented_xyz(
            self.scene.rows,
            yaw=self.scene.camera.yaw,
            pitch=self.scene.camera.pitch,
            roll=self.scene.camera.roll,
            title=self.scene.title,
            out_dir=os.path.dirname(out_path),
        )
        try:
            os.replace(tmp, out_path)
            self._status_var.set(f"Exported oriented XYZ: {os.path.basename(out_path)}")
        except OSError as exc:
            messagebox.showerror("Export Error", str(exc), parent=self.main_frame)

    def _save_scene_dialog(self) -> None:
        default_name = cylview_bridge._sanitize_filename_stem(self.scene.title) + ".autochemy-pub.json"
        path = filedialog.asksaveasfilename(
            title="Save Publication Scene",
            defaultextension=".autochemy-pub.json",
            initialfile=default_name,
            filetypes=[("AutoChemy Publication Scene", "*.autochemy-pub.json *.json"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        if not path:
            return
        try:
            self.scene.save_json(path)
            self._status_var.set(f"Saved scene: {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("Save Error", f"Failed to save scene:\n{exc}", parent=self.main_frame)

    def _load_scene_dialog(self) -> None:
        path = filedialog.askopenfilename(
            title="Load Publication Scene",
            filetypes=[("AutoChemy Publication Scene", "*.autochemy-pub.json *.json"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        if not path:
            return
        try:
            loaded = PublicationScene.load_json(path)
        except Exception as exc:
            messagebox.showerror("Load Error", f"Failed to load scene:\n{exc}", parent=self.main_frame)
            return
        self._push_undo("Load Scene")
        self.scene = loaded
        self._selected_order = []
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._status_var.set(f"Loaded scene: {os.path.basename(path)}")
        self._request_draw(force=True, quick=False)

    def _on_journal_preset_changed(self, _event=None) -> None:
        name = self.var_journal_preset.get()
        if name in JOURNAL_PRESETS:
            self.var_export_width_in.set(JOURNAL_PRESETS[name])

    def _resolve_aspect_ratio(self) -> float:
        choice = self.var_aspect.get()
        if choice == "4:3":
            return 4.0 / 3.0
        if choice == "1:1":
            return 1.0
        if choice == "16:9":
            return 16.0 / 9.0
        w = max(1, self.canvas.winfo_width())
        h = max(1, self.canvas.winfo_height())
        return w / float(h)

    def _export_single_png(self) -> None:
        if self._export_busy:
            return
        if not self.scene.rows:
            messagebox.showwarning("Nothing to Export", "Load a molecular structure first.", parent=self.main_frame)
            return

        fmt_label = self.var_export_format.get() if hasattr(self, "var_export_format") else "PNG (.png)"
        fmt_key, ext = EXPORT_FORMATS.get(fmt_label, ("png", ".png"))
        default_name = cylview_bridge._sanitize_filename_stem(self.scene.title) + ext
        out_path = filedialog.asksaveasfilename(
            title=f"Export Publication {fmt_label}",
            defaultextension=ext,
            initialfile=default_name,
            filetypes=[(fmt_label, f"*{ext}"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        if not out_path:
            return

        try:
            width_in = max(1.0, min(20.0, float(self.var_export_width_in.get())))
            dpi = int(self.var_export_dpi.get())
        except Exception:
            width_in, dpi = 3.25, 600
        ss = 3 if "Ultra" in (self.var_export_quality.get() if hasattr(self, "var_export_quality") else "") else 2
        aspect = self._resolve_aspect_ratio()
        scene_snapshot = PublicationScene.from_dict(self.scene.to_dict())

        self._export_busy = True
        self.btn_export_png.config(state=tk.DISABLED)
        self._status_var.set(f"Rendering {dpi} DPI {fmt_label} ({ss}×)...")

        def _worker():
            try:
                export_publication_image(
                    scene_snapshot, out_path, fmt=fmt_key, width_in=width_in, dpi=dpi, aspect=aspect, supersample=ss,
                )
                err = None
            except Exception as exc:
                err = str(exc)

            def _done():
                self._export_busy = False
                self.btn_export_png.config(state=tk.NORMAL)
                if err:
                    self._status_var.set("Export failed.")
                    messagebox.showerror("Export Error", err, parent=self.main_frame)
                else:
                    self._status_var.set(f"Exported {dpi} DPI {ext.upper()} -> {os.path.basename(out_path)}")

            if self.main_frame.winfo_exists():
                self.main_frame.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _glb_quality_key(self) -> str:
        val = (self.var_glb_quality.get() if hasattr(self, "var_glb_quality") else "Standard").lower()
        if "high" in val:
            return "high"
        if "compact" in val:
            return "compact"
        return "standard"

    def _export_single_glb(self) -> None:
        if self._export_busy:
            return
        if not self.scene.rows:
            messagebox.showwarning("Nothing to Export", "Load a molecular structure first.", parent=self.main_frame)
            return

        default_name = cylview_bridge._sanitize_filename_stem(self.scene.title) + ".glb"
        out_path = filedialog.asksaveasfilename(
            title="Export PowerPoint 3D Model (.glb)",
            defaultextension=".glb",
            initialfile=default_name,
            filetypes=[("glTF Binary (.glb)", "*.glb"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        if not out_path:
            return

        quality = self._glb_quality_key()
        apply_cam = bool(self.var_glb_apply_cam.get()) if hasattr(self, "var_glb_apply_cam") else True
        scene_snapshot = PublicationScene.from_dict(self.scene.to_dict())

        self._export_busy = True
        self.btn_export_glb.config(state=tk.DISABLED)
        self.btn_export_anim_glb.config(state=tk.DISABLED)
        self._status_var.set("Building PowerPoint 3D (.glb)...")

        def _worker():
            info = None
            err = None
            try:
                info = export_scene_to_glb(
                    scene_snapshot, out_path, quality=quality, apply_camera=apply_cam
                )
            except Exception as exc:
                err = str(exc)

            def _done():
                self._export_busy = False
                self.btn_export_glb.config(state=tk.NORMAL)
                self.btn_export_anim_glb.config(state=tk.NORMAL)
                if err:
                    self._status_var.set("3D GLB export failed.")
                    messagebox.showerror("3D GLB Export Error", err, parent=self.main_frame)
                else:
                    kb = (info.get("bytes", 0) if info else 0) / 1024.0
                    self._status_var.set(
                        f"Exported 3D .glb ({kb:.1f} KB, {info['atoms']} atoms) -> {os.path.basename(out_path)}"
                    )

            if self.main_frame.winfo_exists():
                self.main_frame.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_animated_glb_dialog(self) -> None:
        win = tk.Toplevel(self.main_frame)
        win.title("Export Animated 3D Model (.glb) for PowerPoint")
        win.geometry("560x390")
        win.resizable(False, False)
        win.transient(self.main_frame.winfo_toplevel())

        body = ttk.Frame(win, padding=14)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            body,
            text="Export looping TS vibrations, IRC paths, or multi-frame XYZ trajectories for PowerPoint.",
            wraplength=520,
        ).pack(anchor="w", pady=(0, 8))

        src_row = ttk.Frame(body)
        src_row.pack(fill=tk.X, pady=4)
        ttk.Label(src_row, text="Source File:", width=14).pack(side=tk.LEFT)
        var_src_path = tk.StringVar(value=self.scene.source_path if os.path.isfile(self.scene.source_path or "") else "")
        ttk.Entry(src_row, textvariable=var_src_path).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        mode_row = ttk.Frame(body)
        mode_row.pack(fill=tk.X, pady=4)
        ttk.Label(mode_row, text="Sequence / Mode:", width=14).pack(side=tk.LEFT)
        var_seq_choice = tk.StringVar(value="")
        cb_seq = ttk.Combobox(mode_row, textvariable=var_seq_choice, state="readonly")
        cb_seq.pack(side=tk.LEFT, fill=tk.X, expand=True)

        source_payload: dict = {"items": {}}

        def _inspect_source(path_str: str) -> None:
            path_str = (path_str or "").strip()
            source_payload["items"] = {}
            if not path_str or not os.path.isfile(path_str):
                cb_seq["values"] = []
                var_seq_choice.set("")
                return
            ext = os.path.splitext(path_str)[1].lower()
            try:
                if ext == ".xyz":
                    frames = parse_xyz_trajectory(path_str)
                    label = f"XYZ Trajectory ({len(frames)} frames, {len(frames[0])} atoms)"
                    source_payload["items"][label] = {"type": "frames", "frames": frames}
                else:
                    orca_info = parse_orca_animation_sources(path_str)
                    for m in orca_info.get("modes", []):
                        tag = "IMAGINARY TS" if m["is_imag"] else "Vibration"
                        label = f"Mode {m['mode']}: {m['freq_cm1']:.2f} cm⁻¹ ({tag})"
                        source_payload["items"][label] = {
                            "type": "mode",
                            "base_rows": orca_info["base_rows"],
                            "disp": m["disp"],
                        }
                    opt_fr = orca_info.get("opt_frames") or []
                    if len(opt_fr) >= 2:
                        label = f"Optimization / IRC Trajectory ({len(opt_fr)} frames)"
                        source_payload["items"][label] = {"type": "frames", "frames": opt_fr}
            except Exception as exc:
                messagebox.showwarning("Inspect File", f"Could not parse trajectory/modes:\n{exc}", parent=win)
                cb_seq["values"] = []
                var_seq_choice.set("")
                return

            keys = list(source_payload["items"].keys())
            cb_seq["values"] = keys
            var_seq_choice.set(keys[0] if keys else "")

        def _browse_src() -> None:
            p = filedialog.askopenfilename(
                title="Select Multi-Frame XYZ or ORCA Output",
                filetypes=[
                    ("Trajectory / ORCA Output", "*.xyz *.out *.log"),
                    ("XYZ Files", "*.xyz"),
                    ("ORCA Output", "*.out *.log"),
                    ("All Files", "*.*"),
                ],
                parent=win,
            )
            if p:
                var_src_path.set(p)
                _inspect_source(p)

        ttk.Button(src_row, text="Browse...", command=_browse_src).pack(side=tk.RIGHT)

        opts = ttk.LabelFrame(body, text="Animation Settings", padding=10)
        opts.pack(fill=tk.X, pady=(10, 8))

        r1 = ttk.Frame(opts)
        r1.pack(fill=tk.X, pady=3)
        ttk.Label(r1, text="FPS:").pack(side=tk.LEFT)
        var_fps = tk.DoubleVar(value=15.0)
        ttk.Spinbox(r1, from_=4, to=30, increment=1, textvariable=var_fps, width=6).pack(side=tk.LEFT, padx=(6, 16))
        ttk.Label(r1, text="Loop:").pack(side=tk.LEFT)
        var_loop = tk.StringVar(value="Ping-Pong (Smooth TS)")
        ttk.Combobox(
            r1, textvariable=var_loop,
            values=["Ping-Pong (Smooth TS)", "Forward Loop"], state="readonly", width=22,
        ).pack(side=tk.LEFT, padx=(6, 0))

        r2 = ttk.Frame(opts)
        r2.pack(fill=tk.X, pady=3)
        ttk.Label(r2, text="Max Frames:").pack(side=tk.LEFT)
        var_max_frames = tk.IntVar(value=60)
        ttk.Spinbox(r2, from_=8, to=150, increment=4, textvariable=var_max_frames, width=6).pack(side=tk.LEFT, padx=(6, 16))
        ttk.Label(r2, text="Mode Amplitude (Å):").pack(side=tk.LEFT)
        var_amp = tk.DoubleVar(value=0.65)
        ttk.Spinbox(r2, from_=0.15, to=1.50, increment=0.05, textvariable=var_amp, width=6).pack(side=tk.LEFT, padx=(6, 0))

        var_use_style = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opts, text="Apply current Publication Studio style, spectator fades, TS bonds & camera",
            variable=var_use_style,
        ).pack(anchor="w", pady=(6, 0))

        var_dlg_status = tk.StringVar(value="Pick a multi-frame .xyz or ORCA .out file to preview available sequences.")
        ttk.Label(body, textvariable=var_dlg_status, foreground="#64748b").pack(anchor="w", pady=(4, 8))

        btn_bar = ttk.Frame(body)
        btn_bar.pack(fill=tk.X, side=tk.BOTTOM)

        def _run_anim_export() -> None:
            choice = var_seq_choice.get()
            item = source_payload["items"].get(choice)
            if not item:
                messagebox.showwarning("No Sequence", "Select a valid XYZ trajectory or ORCA mode first.", parent=win)
                return

            stem = cylview_bridge._sanitize_filename_stem(
                os.path.splitext(os.path.basename(var_src_path.get() or self.scene.title))[0]
            )
            out_path = filedialog.asksaveasfilename(
                title="Save Animated PowerPoint 3D (.glb)",
                defaultextension=".glb",
                initialfile=f"{stem}_animated.glb",
                filetypes=[("glTF Binary (.glb)", "*.glb")],
                parent=win,
            )
            if not out_path:
                return

            fps = max(4.0, min(60.0, float(var_fps.get() or 15.0)))
            max_fr = max(8, min(200, int(var_max_frames.get() or 60)))
            amp = max(0.05, min(2.0, float(var_amp.get() or 0.65)))
            loop_key = "pingpong" if "Ping" in var_loop.get() else "forward_closed"
            quality = self._glb_quality_key()
            apply_cam = bool(self.var_glb_apply_cam.get()) if hasattr(self, "var_glb_apply_cam") else True
            base_scene = PublicationScene.from_dict(self.scene.to_dict()) if var_use_style.get() else None

            btn_do.config(state=tk.DISABLED)
            var_dlg_status.set("Generating animated PowerPoint .glb...")

            def _worker():
                info = None
                err = None
                try:
                    if item["type"] == "mode":
                        frames = generate_mode_frames(
                            item["base_rows"], item["disp"], n_frames=min(36, max_fr), amplitude=amp
                        )
                        loop_eff = "as_is"
                    else:
                        frames = item["frames"]
                        loop_eff = loop_key
                    info = export_trajectory_to_glb(
                        frames,
                        out_path,
                        base_scene=base_scene,
                        fps=fps,
                        loop_mode=loop_eff,
                        quality=quality,
                        apply_camera=apply_cam,
                        max_frames=max_fr,
                    )
                except Exception as exc:
                    err = str(exc)

                def _done():
                    if not win.winfo_exists():
                        return
                    btn_do.config(state=tk.NORMAL)
                    if err:
                        var_dlg_status.set("Export failed.")
                        messagebox.showerror("Animated GLB Error", err, parent=win)
                    else:
                        kb = info["bytes"] / 1024.0
                        msg = (
                            f"Saved animated .glb ({info['frames']} frames, "
                            f"{info['duration_s']:.1f}s, {kb:.1f} KB)."
                        )
                        var_dlg_status.set(msg)
                        if self.main_frame.winfo_exists():
                            self._status_var.set(f"{msg} -> {os.path.basename(out_path)}")
                        messagebox.showinfo("PowerPoint 3D Export Complete", f"{msg}\n\n{out_path}", parent=win)

                if win.winfo_exists():
                    win.after(0, _done)

            threading.Thread(target=_worker, daemon=True).start()

        btn_do = ttk.Button(btn_bar, text="Export Animated .glb...", command=_run_anim_export)
        btn_do.pack(side=tk.RIGHT)
        ttk.Button(btn_bar, text="Close", command=win.destroy).pack(side=tk.RIGHT, padx=(0, 8))

        if var_src_path.get():
            _inspect_source(var_src_path.get())

    def _add_batch_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Add Structures to Batch Queue",
            filetypes=[("Structure Files", "*.xyz *.out *.log *.mol *.sdf"), ("All Files", "*.*")],
            parent=self.main_frame,
        )
        for p in paths:
            if p not in self._batch_paths:
                self._batch_paths.append(p)
                self.batch_listbox.insert(tk.END, os.path.basename(p))

    def _remove_batch_selected(self) -> None:
        sel = list(self.batch_listbox.curselection())
        for idx in reversed(sel):
            self.batch_listbox.delete(idx)
            del self._batch_paths[idx]

    def _clear_batch_queue(self) -> None:
        self.batch_listbox.delete(0, tk.END)
        self._batch_paths.clear()

    def _preview_queued_structure(self, _event=None) -> None:
        sel = self.batch_listbox.curselection()
        if not sel:
            return
        path = self._batch_paths[int(sel[0])]
        try:
            rows = cylview_bridge.parse_xyz_file(path)
        except Exception as exc:
            messagebox.showerror("Load Error", str(exc), parent=self.main_frame)
            return
        if not rows:
            return
        self._push_undo("Preview Queued Structure")
        cam = CameraState.from_dict(self.scene.to_dict()["camera"]) if self.var_lock_batch_cam.get() else CameraState()
        style = RenderStyle.from_dict(self.scene.to_dict()["style"])
        style.spectator_atoms = []
        style.focus_atom = None
        self.scene = PublicationScene(
            title=os.path.splitext(os.path.basename(path))[0],
            source_path=path,
            rows=rows,
            camera=cam,
            style=style,
        )
        self._selected_order = []
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._request_draw(force=True, quick=False)

    def _batch_export_pngs(self) -> None:
        if self._export_busy:
            return
        if not self._batch_paths:
            messagebox.showinfo("Batch Queue Empty", "Add one or more structure files to the batch queue first.", parent=self.main_frame)
            return

        out_dir = filedialog.askdirectory(title="Select Output Folder for Batch PNGs", parent=self.main_frame)
        if not out_dir:
            return

        try:
            width_in = max(1.0, min(20.0, float(self.var_export_width_in.get())))
            dpi = int(self.var_export_dpi.get())
        except Exception:
            width_in, dpi = 3.25, 600
        fmt_label = self.var_export_format.get() if hasattr(self, "var_export_format") else "PNG (.png)"
        fmt_key, ext = EXPORT_FORMATS.get(fmt_label, ("png", ".png"))
        ss = 3 if "Ultra" in (self.var_export_quality.get() if hasattr(self, "var_export_quality") else "") else 2
        aspect = self._resolve_aspect_ratio()
        lock_cam = bool(self.var_lock_batch_cam.get())
        base_cam = self.scene.to_dict()["camera"]
        base_style = self.scene.to_dict()["style"]
        paths = list(self._batch_paths)

        self._export_busy = True
        self.btn_batch_export.config(state=tk.DISABLED)
        self._status_var.set(f"Batch rendering 0/{len(paths)}...")

        def _worker():
            ok_count = 0
            failures: list[str] = []
            for idx, p in enumerate(paths, start=1):
                try:
                    rows = cylview_bridge.parse_xyz_file(p)
                    if not rows:
                        raise ValueError("No coordinates found")
                    st = RenderStyle.from_dict(base_style)
                    st.spectator_atoms = []
                    st.focus_atom = None
                    cam = CameraState.from_dict(base_cam) if lock_cam else CameraState()
                    title = os.path.splitext(os.path.basename(p))[0]
                    sc = PublicationScene(title=title, source_path=p, rows=rows, camera=cam, style=st)
                    out_file = os.path.join(out_dir, f"{cylview_bridge._sanitize_filename_stem(title)}{ext}")
                    export_publication_image(
                        sc, out_file, fmt=fmt_key, width_in=width_in, dpi=dpi, aspect=aspect, supersample=ss,
                    )
                    ok_count += 1
                except Exception as exc:
                    failures.append(f"{os.path.basename(p)}: {exc}")

                if self.main_frame.winfo_exists():
                    self.main_frame.after(0, lambda i=idx: self._status_var.set(f"Batch rendering {i}/{len(paths)}..."))

            def _done():
                self._export_busy = False
                self.btn_batch_export.config(state=tk.NORMAL)
                self._status_var.set(f"Batch complete: {ok_count}/{len(paths)} {ext.upper()} files exported.")
                if failures:
                    messagebox.showwarning(
                        "Batch Export Completed with Warnings",
                        f"Exported {ok_count}/{len(paths)} files.\n\nFailures:\n" + "\n".join(failures[:8]),
                        parent=self.main_frame,
                    )

            if self.main_frame.winfo_exists():
                self.main_frame.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # App Integration Hooks (ACV Handoff, CYLview Launch, Theme, Session)
    # ------------------------------------------------------------------
    def _open_current_in_cylview(self) -> None:
        if not self.scene.rows:
            messagebox.showwarning("No Structure", "Load a molecular structure first.", parent=self.main_frame)
            return
        launched = cylview_bridge.launch_cylview(
            self.scene.rows,
            yaw=self.scene.camera.yaw,
            pitch=self.scene.camera.pitch,
            roll=self.scene.camera.roll,
            title=self.scene.title or "publication_studio",
            parent=self.main_frame,
        )
        if launched and cylview_bridge.LAST_EXPORTED_XYZ:
            exe_path = cylview_bridge.SoftwareManager.get_cylview_path() or ""
            fname = os.path.basename(cylview_bridge.LAST_EXPORTED_XYZ)
            if "cylview26" in exe_path.lower():
                self._status_var.set(
                    f"Opened CYLview26 in export folder — click {fname} in CYLview's Files tab."
                )
            else:
                self._status_var.set(f"Launched CYLview with {fname}")

    def load_from_viewer_payload(self, payload: dict) -> None:
        """Load geometry, bonds, exact ACV camera orientation, and selection."""
        if not isinstance(payload, dict) or not payload.get("rows"):
            return
        if self.main_frame is None:
            self.create_ui()

        self._push_undo("Import from ACV")
        self._switch_hub_tab("3d")
        view = payload.get("view") or {}
        st = RenderStyle.from_dict(self.scene.to_dict()["style"])
        st.spectator_atoms = []
        st.focus_atom = None

        self.scene = PublicationScene(
            title=str(payload.get("source_title") or "ACV Structure"),
            source_path=str(payload.get("source_path") or ""),
            rows=payload["rows"],
            bonds=payload.get("bonds") or [],
            bond_orders=payload.get("bond_order") or {},
            camera=CameraState(
                yaw=float(view.get("yaw", 0.35)),
                pitch=float(view.get("pitch", 0.25)),
                roll=0.0,
                zoom=float(view.get("zoom", 1.0)),
            ),
            style=st,
        )
        self._selected_order = [
            int(i) for i in (payload.get("selected_order") or []) if 0 <= int(i) < len(self.scene.rows)
        ][-8:]
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        self._status_var.set(f"Imported '{self.scene.title}' with exact ACV camera orientation.")
        self._request_draw(force=True, quick=False)

    def _apply_listbox_theme(self) -> None:
        pal = app_theme.PALETTES["dark" if self._is_dark else "light"]
        bg = pal["tree_bg"]
        fg = pal["tree_fg"]
        sel_bg = pal["tree_sel_bg"]
        sel_fg = pal["tree_sel_fg"]
        border = pal["border"]
        for lb_name in ("ts_listbox", "meas_listbox", "batch_listbox"):
            lb = getattr(self, lb_name, None)
            if lb is not None and lb.winfo_exists():
                try:
                    lb.configure(
                        bg=bg,
                        fg=fg,
                        selectbackground=sel_bg,
                        selectforeground=sel_fg,
                        highlightbackground=border,
                        highlightcolor=pal["accent"],
                    )
                except tk.TclError:
                    pass

    def apply_app_theme(self, ctx: dict) -> None:
        self._theme_ctx = ctx
        mode = str((ctx or {}).get("mode", "light")).lower()
        self._is_dark = mode == "dark"
        self._checker_cache.clear()
        bg_main = self._current_bg_hex()
        for sc in self._scroll_containers:
            if sc.winfo_exists():
                sc.set_bg(bg_main)
        self._apply_listbox_theme()
        if hasattr(self, "chemdraw_tab"):
            self.chemdraw_tab.apply_app_theme(ctx)
        if hasattr(self, "canvas") and self.canvas.winfo_exists():
            edge = "#334155" if self._is_dark else "#cbd5e1"
            bg = "#0f172a" if self._is_dark else "#ffffff"
            self.canvas.configure(highlightbackground=edge, bg=bg)
            self._request_draw(force=True, quick=False)

    def get_session_state(self) -> dict:
        state = {
            "version": 1,
            "active_hub_tab": self._active_hub_tab,
            "export_width_in": float(self.var_export_width_in.get()) if hasattr(self, "var_export_width_in") else 3.25,
            "export_dpi": int(self.var_export_dpi.get()) if hasattr(self, "var_export_dpi") else 600,
        }
        if len(self.scene.rows) <= 2000:
            state["scene"] = self.scene.to_dict()
        return state

    def apply_session_state(self, state: dict) -> None:
        if not isinstance(state, dict):
            return
        if isinstance(state.get("scene"), dict) and state["scene"].get("rows"):
            try:
                self.scene = PublicationScene.from_dict(state["scene"])
            except Exception:
                pass
        if hasattr(self, "var_export_width_in") and state.get("export_width_in"):
            try:
                self.var_export_width_in.set(float(state["export_width_in"]))
            except Exception:
                pass
        if hasattr(self, "var_export_dpi") and state.get("export_dpi"):
            try:
                self.var_export_dpi.set(int(state["export_dpi"]))
            except Exception:
                pass
        self._sync_vars_from_scene()
        self._refresh_annotation_lists()
        self._update_selection_controls()
        tab = state.get("active_hub_tab", "3d")
        if tab in ("3d", "pes_2d"):
            self._switch_hub_tab(tab)
        self._request_draw(force=True, quick=False)
