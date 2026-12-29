"""Clean, TURBOMOLE-inspired HOMO-LUMO Visualizer inside Publication Studio.

Design goals:
- Zero duplicate Input Creator forms in the main tab: full viewport width is
  dedicated to the clickable Energy Level Diagram + synchronized 3D Orbital Boxes.
- Clean 6-button top action bar (`Open .out / .cube...`, `Run from Input Creator...`,
  `Critical Numbers`, `Writing Help`, `HD Preview`, `Save Image...`).
- Slim single-row TURBOMOLE-NTO visual controls strip (`Isovalue ±`, `Opacity`,
  `Colors`, `Layout`, camera presets, `Sync Cameras`, `Hide C–H`, `Demo`).
- Compact 1-line Critical Summary bar along the bottom with `Details...` popup.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Callable, Optional
from PIL import Image, ImageTk

from modules import app_theme, ui_level
from modules.homo_lumo_engine import (
    CALC_TYPES,
    EXPORT_FORMATS,
    FIGURE_LAYOUTS,
    FRONTIER_ORBITAL_CHOICES,
    LOBE_COLOR_SCHEMES,
    RENDER_ENGINES,
    BoxCamera,
    OrbitalGrid,
    OrbitalLevel,
    OrbitalRenderStyle,
    OrbitalSceneRenderer,
    build_demo_homo_lumo_workspace,
    compose_homo_lumo_figure,
    export_external_viewer_bundle,
    export_homo_lumo_figure,
    export_hpc_bundle,
    extract_settings_from_input_creator,
    find_external_orbital_renderer,
    find_orca_binaries,
    generate_ai_writing_prompt,
    generate_computational_details,
    get_orbital_engine_name,
    launch_orbital_external,
    parse_gaussian_cube,
    parse_orca_homo_lumo_output,
    parse_turbomole_plt,
    parse_xyz_or_inp_text,
    render_energy_diagram,
    render_orbital_external,
    resolve_relative_orbital_names,
    run_homo_lumo_orca_workflow,
    run_orca_plot_for_orbitals,
)
from modules.publication_renderer import JOURNAL_PRESETS

_LAYOUT_LABEL_TO_KEY = {v: k for k, v in FIGURE_LAYOUTS.items()}
_LAYOUT_KEY_TO_LABEL = dict(FIGURE_LAYOUTS)
_ENGINE_LABEL_TO_KEY = {v: k for k, v in RENDER_ENGINES.items()}
_ENGINE_KEY_TO_LABEL = dict(RENDER_ENGINES)
_QUALITY_LABEL_TO_SS = {"Ultra HD (3×)": 3, "Standard (2×)": 2}
_MOL_SIZE_MAP = {"Compact": 0.90, "Normal": 1.15, "Large": 1.35, "XL": 1.55}
_METHODS_MODE_LABEL_TO_KEY = {
    "Journal Paper (Methods)": "journal",
    "Supporting Information (SI)": "si",
    "Figure Caption": "caption",
}
_IS_SSH_SESSION = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT"))


def _to_tk_photo(img: Image.Image, bg_hex: str, master) -> ImageTk.PhotoImage:
    """Convert PIL images to opaque RGB before sending to Tk (saves X11/SSH bandwidth)."""
    if img.mode == "RGBA":
        a_min, _a_max = img.getextrema()[3]
        if a_min < 255:
            backdrop = Image.new("RGBA", img.size, bg_hex)
            backdrop.alpha_composite(img)
            img = backdrop.convert("RGB")
        else:
            img = img.convert("RGB")
    elif img.mode != "RGB":
        img = img.convert("RGB")
    return ImageTk.PhotoImage(img, master=master)


class HomoLumoStudioPanel:
    """Clean, uncluttered TURBOMOLE-style HOMO-LUMO visualizer tab."""

    def __init__(
        self,
        parent: ttk.Frame,
        *,
        hstrip_cls,
        scrollframe_cls,
        app_getter: Optional[Callable[[], object]] = None,
        theme_getter: Optional[Callable[[], str]] = None,
        status_cb: Optional[Callable[[str], None]] = None,
    ):
        self.parent = parent
        self._HScrollStrip = hstrip_cls
        self._ScrollableFrame = scrollframe_cls
        self._app_getter = app_getter or (lambda: None)
        self._theme_getter = theme_getter or (lambda: "light")
        self._status_cb = status_cb or (lambda _msg: None)

        self.renderer = OrbitalSceneRenderer()
        self.config, self.levels, self.metrics = build_demo_homo_lumo_workspace()
        self.style = OrbitalRenderStyle()
        self.cam_a = BoxCamera(rx=22.0, ry=-24.0, zoom=1.16)
        self.cam_b = BoxCamera(rx=22.0, ry=-24.0, zoom=1.16)

        self.box_orb: list[Optional[OrbitalLevel]] = [None, None]
        self._assign_default_boxes()

        self.current_gbw_path = ""
        self.current_qro_path = ""
        self.current_out_path = ""
        self._worker_stop = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self._scroll_containers: list = []
        self._themed_text_widgets: list[tk.Text] = []
        self._open_popups: list[tk.Toplevel] = []
        self._diagram_photo = None
        self._diagram_meta: dict = {"level_rects": []}
        self._box_photos: list[Optional[ImageTk.PhotoImage]] = [None, None]
        self._box_render_gen: list[int] = [0, 0]
        self._ext_paths: dict[str, str] = {"jmol": "", "chimerax": ""}
        self._drag_state: dict = {}
        self._fast_job: Optional[str] = None
        self._redraw_job: Optional[str] = None
        self._combo_map: dict[str, OrbitalLevel] = {}

        # Popup state vars (persist across popup open/close)
        self._orb_check_vars = {
            nm: tk.BooleanVar(value=nm in self.config.selected_orbitals)
            for nm in FRONTIER_ORBITAL_CHOICES
        }
        self.var_calc_type = tk.StringVar(value=self.config.calc_type)
        self.var_cube_grid = tk.StringVar(value=str(self.config.cube_grid))
        self.var_spin_chan = tk.StringVar(value=self.config.spin_channel)
        self.var_orca_dir = tk.StringVar(value=self.config.orca_dir)
        self.var_run_summary = tk.StringVar()
        self.var_orca_status = tk.StringVar()

        self.var_exp_fmt = tk.StringVar(value="PNG (.png)")
        self.var_exp_preset = tk.StringVar(value="ACS Double Column (7.00 in)")
        self.var_exp_width = tk.StringVar(value="7.00")
        self.var_exp_dpi = tk.StringVar(value="600")
        self.var_exp_qual = tk.StringVar(value="Ultra HD (3×)")
        self.var_methods_mode = tk.StringVar(value="Journal Paper (Methods)")

        self._run_log_widget: Optional[tk.Text] = None
        self._run_btn_widget: Optional[ttk.Button] = None
        self._stop_btn_widget: Optional[ttk.Button] = None
        self._methods_text_widget: Optional[tk.Text] = None

        self._build_ui()
        self._refresh_orbital_dropdowns()
        self._refresh_summary_strip()
        self.apply_app_theme({"mode": self._theme_getter()})

    def _assign_default_boxes(self) -> None:
        picks_lumo = resolve_relative_orbital_names(self.levels, ["LUMO"])
        picks_homo = resolve_relative_orbital_names(self.levels, ["HOMO"])
        self.box_orb[0] = picks_lumo[0] if picks_lumo else (self.levels[-1] if self.levels else None)
        self.box_orb[1] = picks_homo[0] if picks_homo else (self.levels[0] if self.levels else None)

    def _set_status(self, text: str) -> None:
        self._status_cb(text)
        if hasattr(self, "_local_status_var"):
            self._local_status_var.set(text)

    def _bg_hex(self) -> str:
        mode = self._theme_getter()
        pal = app_theme.get_palette(mode) if hasattr(app_theme, "get_palette") else {}
        return pal.get("bg_main", pal.get("bg", "#10141b" if mode == "dark" else "#f7f9fc"))

    # ------------------------------------------------------------------
    # Uncluttered Main Workspace UI
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        bg_main = self._bg_hex()

        # 1. Top Action Bar (6 clean actions)
        top_strip = self._HScrollStrip(self.parent, bg=bg_main)
        top_strip.pack(fill=tk.X, pady=(0, 4))
        self._scroll_containers.append(top_strip)
        tb = top_strip.inner

        ttk.Button(tb, text="Open .out / .cube...", command=self._open_file_dialog).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(tb, text="Run from Input Creator...", command=self.open_run_dialog).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(tb, text="Critical Numbers", command=self.open_critical_numbers_dialog).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(tb, text="Writing Help (AI)", command=self.open_writing_help_dialog).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(tb, text="HD Preview", command=self.render_hd_popout).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(tb, text="Save Image...", command=self.open_export_dialog).pack(side=tk.LEFT, padx=(0, 5))

        self._local_status_var = tk.StringVar(value=f"Engine: {get_orbital_engine_name()}")
        ttk.Label(tb, textvariable=self._local_status_var).pack(side=tk.RIGHT, padx=(10, 4))

        # 2. Slim Visual Controls Strip (TURBOMOLE NTO style)
        ctrl_strip = self._HScrollStrip(self.parent, bg=bg_main)
        ctrl_strip.pack(fill=tk.X, pady=(0, 6))
        self._scroll_containers.append(ctrl_strip)
        ci = ctrl_strip.inner

        self.var_render_engine = tk.StringVar(value=_ENGINE_KEY_TO_LABEL[self.style.render_engine])
        self.var_iso_txt = tk.StringVar(value=f"{self.style.isovalue:.3f}")
        self.var_opacity_pct = tk.StringVar(value=f"{int(round(self.style.opacity * 100))}")
        self.var_mol_size = tk.StringVar(value="Normal")
        self.var_scheme = tk.StringVar(value=self.style.color_scheme)
        self.var_layout = tk.StringVar(value=_LAYOUT_KEY_TO_LABEL[self.style.layout])
        self.var_sync_cams = tk.BooleanVar(value=True)
        self.var_hide_ch = tk.BooleanVar(value=self.style.hide_ch)

        ttk.Label(ci, text="Render").pack(side=tk.LEFT, padx=(0, 3))
        cb_eng = ttk.Combobox(ci, textvariable=self.var_render_engine, values=list(RENDER_ENGINES.values()), state="readonly", width=12)
        cb_eng.pack(side=tk.LEFT, padx=(0, 8))
        cb_eng.bind("<<ComboboxSelected>>", lambda _e: self._on_controls_changed())

        ttk.Label(ci, text="Isovalue ±").pack(side=tk.LEFT, padx=(0, 3))
        ent_iso = ttk.Entry(ci, textvariable=self.var_iso_txt, width=6)
        ent_iso.pack(side=tk.LEFT)
        ent_iso.bind("<Return>", lambda _e: self._apply_iso_text())
        ttk.Button(ci, text="Apply", width=5, command=self._apply_iso_text).pack(side=tk.LEFT, padx=(2, 8))

        ttk.Label(ci, text="Opacity %").pack(side=tk.LEFT, padx=(0, 3))
        cb_op = ttk.Combobox(ci, textvariable=self.var_opacity_pct, values=["25", "40", "55", "68", "80", "90", "100"], state="readonly", width=4)
        cb_op.pack(side=tk.LEFT, padx=(0, 8))
        cb_op.bind("<<ComboboxSelected>>", lambda _e: self._on_controls_changed())

        ttk.Label(ci, text="Mol Size").pack(side=tk.LEFT, padx=(0, 3))
        cb_ms = ttk.Combobox(ci, textvariable=self.var_mol_size, values=list(_MOL_SIZE_MAP.keys()), state="readonly", width=8)
        cb_ms.pack(side=tk.LEFT, padx=(0, 8))
        cb_ms.bind("<<ComboboxSelected>>", lambda _e: self._on_controls_changed())

        ttk.Label(ci, text="Colors").pack(side=tk.LEFT, padx=(0, 3))
        cb_sch = ttk.Combobox(ci, textvariable=self.var_scheme, values=list(LOBE_COLOR_SCHEMES.keys()), state="readonly", width=18)
        cb_sch.pack(side=tk.LEFT, padx=(0, 2))
        cb_sch.bind("<<ComboboxSelected>>", lambda _e: self._on_scheme_selected())
        ttk.Button(ci, text="+", width=2, command=lambda: self._pick_lobe_color(True)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="−", width=2, command=lambda: self._pick_lobe_color(False)).pack(side=tk.LEFT, padx=(1, 8))

        ttk.Label(ci, text="Layout").pack(side=tk.LEFT, padx=(0, 3))
        cb_lay = ttk.Combobox(ci, textvariable=self.var_layout, values=list(FIGURE_LAYOUTS.values()), state="readonly", width=30)
        cb_lay.pack(side=tk.LEFT, padx=(0, 8))
        cb_lay.bind("<<ComboboxSelected>>", lambda _e: self._on_controls_changed())

        ttk.Button(ci, text="Front", command=lambda: self.set_camera_preset(0.0, 0.0)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="Side", command=lambda: self.set_camera_preset(0.0, 90.0)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="Top", command=lambda: self.set_camera_preset(90.0, 0.0)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="Tilt", command=lambda: self.set_camera_preset(22.0, -24.0)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="−", width=2, command=lambda: self._zoom_box(0, 0.86, force_sync=True)).pack(side=tk.LEFT, padx=1)
        ttk.Button(ci, text="+", width=2, command=lambda: self._zoom_box(0, 1.16, force_sync=True)).pack(side=tk.LEFT, padx=(1, 6))
        ttk.Button(ci, text="Swap", width=5, command=self.swap_boxes).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(ci, text="Sync", variable=self.var_sync_cams).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Checkbutton(ci, text="Hide C–H", variable=self.var_hide_ch, command=self._on_controls_changed).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(ci, text="Demo", width=5, command=self.load_demo).pack(side=tk.LEFT)
        basic = {str(ent_iso), str(cb_sch)}
        for child in ci.winfo_children():
            if str(child.cget("text") if child.winfo_class() in ("TLabel", "TButton") else "") in (
                    "Isovalue ±", "Apply", "Colors", "Front", "Side", "Top", "Demo"):
                basic.add(str(child))

        ui_level.advanced_by_text(tb, "Critical Numbers", "Writing Help (AI)", "HD Preview")
        # Beginners keep the isovalue, the colours and the camera presets.
        ui_level.advanced(*(w for w in ci.winfo_children() if str(w) not in basic))

        # 3. Full-Width Visualizer (Left: Energy Diagram | Right: Side-by-Side TURBOMOLE Dual 3D Boxes)
        vis_paned = ttk.PanedWindow(self.parent, orient=tk.HORIZONTAL)
        vis_paned.pack(fill=tk.BOTH, expand=True)

        diag_frame = ttk.LabelFrame(vis_paned, text="MO energy diagram (click a level)", padding=4)
        vis_paned.add(diag_frame, weight=1)
        self.diag_canvas = tk.Canvas(diag_frame, bg="#ffffff", highlightthickness=0, cursor="hand2", width=310, height=520)
        self.diag_canvas.pack(fill=tk.BOTH, expand=True)
        self.diag_canvas.bind("<Configure>", lambda _e: self._schedule_redraw())
        self.diag_canvas.bind("<Button-1>", self._on_diagram_click)

        boxes_frame = ttk.Frame(vis_paned)
        vis_paned.add(boxes_frame, weight=2)
        boxes_frame.rowconfigure(0, weight=1)
        boxes_frame.columnconfigure(0, weight=1, uniform="orbbox")
        boxes_frame.columnconfigure(1, weight=1, uniform="orbbox")

        self.box_canvases: list[tk.Canvas] = [None, None]
        self.box_combo_vars = [tk.StringVar(), tk.StringVar()]
        self.box_energy_vars = [tk.StringVar(), tk.StringVar()]
        self.box_combos: list[ttk.Combobox] = [None, None]

        # TURBOMOLE side-by-side convention: Occupied (HOMO, Box B) Left, Virtual (LUMO, Box A) Right
        slot_defs = (
            (1, 0, "Occupied  ·  Box B (HOMO)"),
            (0, 1, "Virtual  ·  Box A (LUMO)"),
        )
        for idx, grid_col, slot_title in slot_defs:
            card = ttk.LabelFrame(boxes_frame, text=slot_title, padding=4)
            card.grid(row=0, column=grid_col, sticky="nsew", padx=(6 if grid_col == 0 else 4, 0), pady=0)
            hdr = ttk.Frame(card)
            hdr.pack(fill=tk.X, pady=(0, 2))
            cb = ttk.Combobox(hdr, textvariable=self.box_combo_vars[idx], state="readonly", width=18)
            cb.pack(side=tk.LEFT, padx=(0, 6))
            cb.bind("<<ComboboxSelected>>", lambda _e, b=idx: self._on_box_combo_selected(b))
            self.box_combos[idx] = cb
            ttk.Label(hdr, textvariable=self.box_energy_vars[idx], font=("TkDefaultFont", 10, "bold")).pack(side=tk.LEFT, padx=4)
            imp_mb = ttk.Menubutton(hdr, text="Import / Open")
            imp_menu = tk.Menu(imp_mb, tearoff=0)
            imp_menu.add_command(label="Load .cube / .plt Grid...", command=lambda b=idx: self._load_cube_into_box(b))
            imp_menu.add_command(label="Import ChimeraX / Jmol Image (PNG/TIF)...", command=lambda b=idx: self._import_custom_image_into_box(b))
            imp_menu.add_command(label="Clear Imported Image", command=lambda b=idx: self._clear_custom_image_from_box(b))
            imp_menu.add_separator()
            imp_menu.add_command(label="Open in ChimeraX", command=lambda b=idx: self._open_box_in_external(b, "chimerax"))
            imp_menu.add_command(label="Open in Jmol", command=lambda b=idx: self._open_box_in_external(b, "jmol"))
            imp_menu.add_command(label="Export ChimeraX (.cxc) / Jmol (.spt) Script...", command=lambda b=idx: self._export_box_external_script(b))
            imp_menu.add_command(label="Set ChimeraX / Jmol Path...", command=self._configure_external_paths_dialog)
            imp_mb["menu"] = imp_menu
            imp_mb.pack(side=tk.RIGHT)

            cv = tk.Canvas(card, bg="#ffffff", highlightthickness=0, cursor="fleur", width=340, height=480)
            cv.pack(fill=tk.BOTH, expand=True)
            cv.bind("<Configure>", lambda _e: self._schedule_redraw())
            cv.bind("<ButtonPress-1>", lambda e, b=idx: self._on_box_press(e, b, pan=False))
            cv.bind("<B1-Motion>", lambda e, b=idx: self._on_box_motion(e, b))
            cv.bind("<ButtonRelease-1>", lambda e, b=idx: self._on_box_release(e, b))
            cv.bind("<Shift-ButtonPress-1>", lambda e, b=idx: self._on_box_press(e, b, pan=True))
            cv.bind("<ButtonPress-2>", lambda e, b=idx: self._on_box_press(e, b, pan=True))
            cv.bind("<B2-Motion>", lambda e, b=idx: self._on_box_motion(e, b))
            cv.bind("<ButtonRelease-2>", lambda e, b=idx: self._on_box_release(e, b))
            cv.bind("<ButtonPress-3>", lambda e, b=idx: self._on_box_press(e, b, pan=True))
            cv.bind("<B3-Motion>", lambda e, b=idx: self._on_box_motion(e, b))
            cv.bind("<ButtonRelease-3>", lambda e, b=idx: self._on_box_release(e, b))
            cv.bind("<MouseWheel>", lambda e, b=idx: self._on_box_wheel(e, b))
            cv.bind("<Button-4>", lambda e, b=idx: self._zoom_box(b, 1.12))
            cv.bind("<Button-5>", lambda e, b=idx: self._zoom_box(b, 0.89))
            cv.bind("<Double-Button-1>", lambda _e: self.render_hd_popout())
            self.box_canvases[idx] = cv

        # 4. Compact 1-Line Critical Numbers Bottom Strip
        foot_strip = self._HScrollStrip(self.parent, bg=bg_main)
        foot_strip.pack(fill=tk.X, pady=(6, 0))
        self._scroll_containers.append(foot_strip)
        fi = foot_strip.inner

        self.var_bottom_summary = tk.StringVar(value="")
        ttk.Label(fi, textvariable=self.var_bottom_summary, font=("TkDefaultFont", 10, "bold")).pack(side=tk.LEFT, padx=(2, 10))
        ttk.Button(fi, text="All Critical Numbers...", command=self.open_critical_numbers_dialog).pack(side=tk.RIGHT)

    # ------------------------------------------------------------------
    # Input Creator Import + Dedicated Popups
    # ------------------------------------------------------------------
    def _update_run_summary_var(self) -> None:
        c = self.config
        solv = f"CPCM({c.solvent})" if c.use_solvent else "Gas Phase"
        disp = f" {c.dispersion}" if c.dispersion and c.dispersion != "None" else ""
        self.var_run_summary.set(
            f"Source: {len(c.rows)} atoms  ·  {c.functional}/{c.basis}{disp}  ·  {solv}  ·  "
            f"Charge {c.charge}, Mult {c.multiplicity}  ·  {c.nprocs} cores"
        )
        bins = find_orca_binaries(self.var_orca_dir.get())
        self.var_orca_status.set(
            f"ORCA binary: {'✓' if bins.get('orca') else '✕'}   ·   "
            f"orca_plot: {'✓' if bins.get('orca_plot') else '✕'}"
        )

    def import_from_input_creator(self, ic_module=None, quiet: bool = False) -> bool:
        """Pull coordinates and QC settings directly from Input Creator without duplicating forms."""
        if ic_module is None:
            app = self._app_getter()
            modules = getattr(app, "modules", {}) if app is not None else {}
            ic_module = modules.get("Input Creator") if isinstance(modules, dict) else None
        if ic_module is None:
            if not quiet:
                messagebox.showinfo(
                    "Input Creator",
                    "Input Creator module is not loaded in this session. You can pick an .xyz or .out file instead.",
                    parent=self.parent,
                )
            return False

        cfg = extract_settings_from_input_creator(ic_module)
        cfg.selected_orbitals = [nm for nm, v in self._orb_check_vars.items() if v.get()] or ["HOMO-1", "HOMO", "LUMO", "LUMO+1"]
        self.config = cfg
        self.var_calc_type.set(cfg.calc_type)
        self.var_orca_dir.set(cfg.orca_dir)
        self._update_run_summary_var()
        self._set_status(f"Synced {len(cfg.rows)} atom(s) & {cfg.functional}/{cfg.basis} from Input Creator.")
        return True

    def _register_popup(self, win: tk.Toplevel) -> None:
        self._open_popups = [w for w in self._open_popups if w.winfo_exists()]
        self._open_popups.append(win)

    def _style_text_widget(self, txt: tk.Text) -> None:
        mode = self._theme_getter()
        pal = app_theme.get_palette(mode) if hasattr(app_theme, "get_palette") else {}
        bg = pal.get("text_bg", "#161b22" if mode == "dark" else "#ffffff")
        fg = pal.get("text_fg", "#e6edf3" if mode == "dark" else "#1f2328")
        try:
            txt.configure(bg=bg, fg=fg, insertbackground=fg)
        except tk.TclError:
            pass

    def open_run_dialog(self) -> tk.Toplevel:
        """Open compact Run Calculation popup backed by Input Creator settings."""
        # Auto-refresh silently from Input Creator if available
        self.import_from_input_creator(quiet=True)
        self._update_run_summary_var()

        win = tk.Toplevel(self.parent.winfo_toplevel())
        win.title("Run HOMO–LUMO Calculation (Synced with Input Creator)")
        win.geometry("620x470")
        self._register_popup(win)

        body = ttk.Frame(win, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        src_f = ttk.LabelFrame(body, text="Settings Imported from Input Creator", padding=8)
        src_f.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(src_f, textvariable=self.var_run_summary, wraplength=570).pack(anchor="w", pady=(0, 6))
        sbtns = ttk.Frame(src_f)
        sbtns.pack(fill=tk.X)
        ttk.Button(sbtns, text="Refresh from Input Creator", command=lambda: self.import_from_input_creator(quiet=False)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(sbtns, text="Select .xyz File Instead...", command=lambda: self._pick_xyz_for_run(win)).pack(side=tk.LEFT)

        opt_f = ttk.LabelFrame(body, text="Calculation & Visual Orbital Selection", padding=8)
        opt_f.pack(fill=tk.X, pady=(0, 8))

        r0 = ttk.Frame(opt_f)
        r0.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(r0, text="Calculation Type:").pack(side=tk.LEFT)
        ttk.Combobox(r0, textvariable=self.var_calc_type, values=list(CALC_TYPES), state="readonly", width=24).pack(side=tk.LEFT, padx=(6, 12))
        ttk.Label(r0, text="Grid N³:").pack(side=tk.LEFT)
        ttk.Spinbox(r0, from_=32, to=160, increment=8, textvariable=self.var_cube_grid, width=5).pack(side=tk.LEFT, padx=(4, 10))
        ttk.Label(r0, text="Spin:").pack(side=tk.LEFT)
        ttk.Combobox(r0, textvariable=self.var_spin_chan, values=["auto", "restricted", "alpha", "beta"], state="readonly", width=9).pack(side=tk.LEFT, padx=4)

        chk_f = ttk.Frame(opt_f)
        chk_f.pack(fill=tk.X)
        for i, nm in enumerate(FRONTIER_ORBITAL_CHOICES):
            ttk.Checkbutton(chk_f, text=nm, variable=self._orb_check_vars[nm]).grid(row=i // 4, column=i % 4, sticky="w", padx=6, pady=2)

        orca_f = ttk.Frame(body)
        orca_f.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(orca_f, text="ORCA Folder:").pack(side=tk.LEFT)
        ttk.Entry(orca_f, textvariable=self.var_orca_dir).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(orca_f, text="Browse...", command=lambda: self._browse_orca_dir(win)).pack(side=tk.LEFT)
        ttk.Label(body, textvariable=self.var_orca_status).pack(anchor="w", pady=(0, 6))

        act = ttk.Frame(body)
        act.pack(fill=tk.X, pady=(0, 6))
        self._run_btn_widget = ttk.Button(act, text="Run ORCA + Plot Orbitals", command=lambda: self._start_orca_from_dialog(win))
        self._run_btn_widget.pack(side=tk.LEFT, padx=(0, 6))
        self._stop_btn_widget = ttk.Button(act, text="Stop", command=self._stop_orca_job, state=tk.DISABLED)
        self._stop_btn_widget.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(act, text="Plot Cubes from .gbw...", command=lambda: self._generate_cubes_from_gbw(win)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(act, text="Export HPC Bundle...", command=lambda: self._export_hpc_bundle_dialog(win)).pack(side=tk.LEFT)

        log_w = tk.Text(body, height=8, font=("Consolas", 9), wrap=tk.WORD)
        log_w.pack(fill=tk.BOTH, expand=True)
        self._style_text_widget(log_w)
        self._themed_text_widgets.append(log_w)
        self._run_log_widget = log_w
        self._append_run_log("Ready. Settings will use Input Creator setup above.")
        return win

    def _pick_xyz_for_run(self, parent_win: tk.Toplevel) -> None:
        path = filedialog.askopenfilename(
            parent=parent_win,
            title="Select Coordinates (.xyz or .inp)",
            filetypes=[("Coordinates", "*.xyz *.inp *.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        rows = parse_xyz_or_inp_text(Path(path).read_text(encoding="utf-8", errors="replace"))
        if not rows:
            messagebox.showwarning("No Coordinates", "Could not parse coordinates from that file.", parent=parent_win)
            return
        self.config.rows = rows
        self.config.title = Path(path).stem
        self._update_run_summary_var()
        self._append_run_log(f"Loaded {len(rows)} atoms from {Path(path).name}.")

    def _browse_orca_dir(self, parent_win: tk.Toplevel) -> None:
        d = filedialog.askdirectory(parent=parent_win, title="Select ORCA bin folder")
        if d:
            self.var_orca_dir.set(d)
            self._update_run_summary_var()

    def _append_run_log(self, msg: str) -> None:
        w = self._run_log_widget
        if w is not None and w.winfo_exists():
            w.insert(tk.END, msg + "\n")
            w.see(tk.END)

    def _sync_run_options_into_config(self):
        cfg = self.config
        cfg.calc_type = self.var_calc_type.get() or cfg.calc_type
        cfg.spin_channel = self.var_spin_chan.get() or "auto"
        cfg.orca_dir = (self.var_orca_dir.get() or "").strip()
        try:
            cfg.cube_grid = max(32, min(180, int((self.var_cube_grid.get() or "64").strip())))
        except ValueError:
            cfg.cube_grid = 64
        cfg.selected_orbitals = [nm for nm, v in self._orb_check_vars.items() if v.get()] or ["HOMO", "LUMO"]
        return cfg

    def _start_orca_from_dialog(self, parent_win: tk.Toplevel) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        cfg = self._sync_run_options_into_config()
        if not cfg.rows:
            messagebox.showwarning("No Geometry", "No coordinates found. Sync from Input Creator or select an .xyz file.", parent=parent_win)
            return
        work_dir = filedialog.askdirectory(parent=parent_win, title="Select Working Folder for ORCA Run")
        if not work_dir:
            return

        self._worker_stop.clear()
        if self._run_btn_widget and self._run_btn_widget.winfo_exists():
            self._run_btn_widget.config(state=tk.DISABLED)
        if self._stop_btn_widget and self._stop_btn_widget.winfo_exists():
            self._stop_btn_widget.config(state=tk.NORMAL)
        self._append_run_log(f"Running ORCA ({cfg.calc_type}) in {work_dir} ...")
        self._set_status("Running ORCA HOMO–LUMO calculation...")

        def _worker():
            def _ui_log(txt: str):
                if self.parent.winfo_exists():
                    self.parent.after(0, lambda t=txt: self._append_run_log(t))
            try:
                res = run_homo_lumo_orca_workflow(cfg, work_dir, log_cb=_ui_log, stop_event=self._worker_stop)
                if self.parent.winfo_exists():
                    self.parent.after(0, lambda r=res: self._on_workflow_done(r))
            except Exception as exc:
                if self.parent.winfo_exists():
                    self.parent.after(0, lambda e=exc: self._on_workflow_error(e, parent_win))

        self._worker_thread = threading.Thread(target=_worker, daemon=True)
        self._worker_thread.start()

    def _stop_orca_job(self) -> None:
        self._worker_stop.set()
        self._append_run_log("Stop requested...")

    def _on_workflow_done(self, res: dict) -> None:
        if self._run_btn_widget and self._run_btn_widget.winfo_exists():
            self._run_btn_widget.config(state=tk.NORMAL)
        if self._stop_btn_widget and self._stop_btn_widget.winfo_exists():
            self._stop_btn_widget.config(state=tk.DISABLED)
        self.levels = res.get("levels") or []
        self.metrics = res.get("metrics")
        if res.get("rows"):
            self.config.rows = res["rows"]
        extra = res.get("extra") or {}
        self.current_out_path = res.get("out_path", "")
        self.current_gbw_path = extra.get("gbw_path", "")
        self.current_qro_path = extra.get("qro_path", "")
        self._assign_default_boxes()
        self._refresh_orbital_dropdowns()
        self._refresh_summary_strip()
        self._redraw_all()
        self._append_run_log("Done! Orbitals and critical numbers loaded into visualizer.")
        self._set_status("ORCA calculation & orbital plotting complete.")

    def _on_workflow_error(self, exc: Exception, parent_win: Optional[tk.Toplevel] = None) -> None:
        if self._run_btn_widget and self._run_btn_widget.winfo_exists():
            self._run_btn_widget.config(state=tk.NORMAL)
        if self._stop_btn_widget and self._stop_btn_widget.winfo_exists():
            self._stop_btn_widget.config(state=tk.DISABLED)
        self._append_run_log(f"ERROR: {exc}")
        self._set_status("ORCA run failed.")
        target = parent_win if (parent_win and parent_win.winfo_exists()) else self.parent
        messagebox.showerror("ORCA Workflow", str(exc), parent=target)

    def _generate_cubes_from_gbw(self, parent_win: tk.Toplevel) -> None:
        cfg = self._sync_run_options_into_config()
        orb_file = self.current_qro_path or self.current_gbw_path
        if not orb_file or not os.path.isfile(orb_file):
            orb_file = filedialog.askopenfilename(
                parent=parent_win,
                title="Select .gbw or .qro file",
                filetypes=[("ORCA Orbitals", "*.qro *.gbw"), ("All files", "*.*")],
            )
            if not orb_file:
                return
        plot_exe = find_orca_binaries(cfg.orca_dir).get("orca_plot")
        if not plot_exe:
            messagebox.showerror("orca_plot Not Found", "Specify ORCA folder first, or export an HPC bundle.", parent=parent_win)
            return
        targets = resolve_relative_orbital_names(self.levels, cfg.selected_orbitals, spin=cfg.spin_channel)
        if not targets:
            messagebox.showinfo("Open .out First", "Open the matching ORCA .out file first so MO indices are known.", parent=parent_win)
            return
        specs = [(lv.index, 1 if lv.spin == "beta" else 0) for lv in targets]
        try:
            cubes = run_orca_plot_for_orbitals(orb_file, specs, cfg.cube_grid, plot_exe, Path(orb_file).parent, log_cb=self._append_run_log)
            for lv in targets:
                cpath = cubes.get((lv.index, 1 if lv.spin == "beta" else 0))
                if cpath:
                    lv.cube_path = cpath
                    lv.grid = parse_gaussian_cube(cpath, label=lv.label)
            self._assign_default_boxes()
            self._refresh_orbital_dropdowns()
            self._redraw_all()
            self._set_status(f"Generated {len(cubes)} cube file(s) via orca_plot.")
        except Exception as exc:
            messagebox.showerror("orca_plot Error", str(exc), parent=parent_win)

    def _export_hpc_bundle_dialog(self, parent_win: tk.Toplevel) -> None:
        cfg = self._sync_run_options_into_config()
        if not cfg.rows:
            messagebox.showwarning("No Geometry", "Import coordinates from Input Creator or select an .xyz file first.", parent=parent_win)
            return
        dest = filedialog.askdirectory(parent=parent_win, title="Select Folder for HPC Bundle (.inp + .sh)")
        if not dest:
            return
        paths = export_hpc_bundle(cfg, dest)
        self._append_run_log(f"Exported HPC bundle: {', '.join(Path(p).name for p in paths)}")
        self._set_status(f"Exported HPC ORCA bundle to {dest}")

    def open_critical_numbers_dialog(self) -> tk.Toplevel:
        """Open clean Output-Viewer-style popup showing all energetics & DFT descriptors."""
        win = tk.Toplevel(self.parent.winfo_toplevel())
        win.title("Critical Numbers — Energetics & Electronic Properties")
        win.geometry("620x520")
        self._register_popup(win)

        body = ttk.Frame(win, padding=10)
        body.pack(fill=tk.BOTH, expand=True)

        rows = self._critical_metric_rows()
        cols = ("category", "param", "value", "units")
        tree = ttk.Treeview(body, columns=cols, show="headings", height=18)
        for col, txt, w in (("category", "Category", 110), ("param", "Parameter", 200), ("value", "Value", 150), ("units", "Units", 100)):
            tree.heading(col, text=txt)
            tree.column(col, width=w, anchor="w" if col in ("category", "param") else "center")
        for r in rows:
            tree.insert("", tk.END, values=r)
        sb = ttk.Scrollbar(body, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        sb.place(in_=tree, relx=1.0, rely=0.0, relheight=1.0, anchor="ne")

        btn_row = ttk.Frame(body)
        btn_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            btn_row,
            text="Copy Table to Clipboard",
            command=lambda: self._copy_to_clipboard(
                "\n".join(["Category\tParameter\tValue\tUnits"] + ["\t".join(map(str, r)) for r in rows]),
                "Copied critical numbers table.",
            ),
        ).pack(side=tk.LEFT)
        ttk.Button(btn_row, text="Close", command=win.destroy).pack(side=tk.RIGHT)
        return win

    def generate_methods_text(self, mode: Optional[str] = None) -> str:
        key = mode or _METHODS_MODE_LABEL_TO_KEY.get(self.var_methods_mode.get(), "journal")
        return generate_computational_details(self.config, self.metrics, self.style, detail_level=key)

    def open_writing_help_dialog(self) -> tk.Toplevel:
        """Open AI Writing Help popup with 1-click Gemini, ChatGPT, and Claude prompts."""
        win = tk.Toplevel(self.parent.winfo_toplevel())
        win.title("AI Writing Help — Prompts for Gemini, ChatGPT & Claude")
        win.geometry("760x580")
        self._register_popup(win)

        body = ttk.Frame(win, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            body,
            text="Prompts with the settings and numbers read from your ORCA output. Check every sentence before you publish it:",
        ).pack(anchor="w", pady=(0, 6))

        top_copy = ttk.Frame(body)
        top_copy.pack(fill=tk.X, pady=(0, 8))

        nb = ttk.Notebook(body)
        nb.pack(fill=tk.BOTH, expand=True)

        prompt_boxes: dict[str, tk.Text] = {}
        for key, tab_label in (
            ("gemini", "Gemini Prompt"),
            ("chatgpt", "ChatGPT Prompt"),
            ("claude", "Claude Prompt"),
        ):
            tab_f = ttk.Frame(nb, padding=6)
            nb.add(tab_f, text=tab_label)
            tw = tk.Text(tab_f, wrap=tk.WORD, font=("Consolas", 10), padx=8, pady=8)
            tw.pack(fill=tk.BOTH, expand=True)
            self._style_text_widget(tw)
            self._themed_text_widgets.append(tw)
            prompt_boxes[key] = tw

        # Direct Offline Draft tab
        direct_f = ttk.Frame(nb, padding=6)
        nb.add(direct_f, text="Direct Methods Draft")
        d_top = ttk.Frame(direct_f)
        d_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(d_top, text="Template:").pack(side=tk.LEFT, padx=(0, 6))
        cb_mode = ttk.Combobox(
            d_top, textvariable=self.var_methods_mode,
            values=list(_METHODS_MODE_LABEL_TO_KEY.keys()), state="readonly", width=26,
        )
        cb_mode.pack(side=tk.LEFT)
        direct_tw = tk.Text(direct_f, wrap=tk.WORD, font=("TkDefaultFont", 11), padx=8, pady=8)
        direct_tw.pack(fill=tk.BOTH, expand=True)
        self._style_text_widget(direct_tw)
        self._themed_text_widgets.append(direct_tw)
        self._methods_text_widget = direct_tw

        def _populate_all(_ev=None):
            for key, tw in prompt_boxes.items():
                tw.delete("1.0", tk.END)
                tw.insert("1.0", generate_ai_writing_prompt(key, self.config, self.levels, self.metrics, self.style))
            direct_tw.delete("1.0", tk.END)
            direct_tw.insert("1.0", self.generate_methods_text())

        cb_mode.bind("<<ComboboxSelected>>", _populate_all)
        _populate_all()

        def _copy_tab(key: str, label: str):
            nb.select({"gemini": 0, "chatgpt": 1, "claude": 2}[key])
            self._copy_to_clipboard(prompt_boxes[key].get("1.0", tk.END).strip(), f"Copied {label} prompt to clipboard.")

        ttk.Button(top_copy, text="Copy Gemini Prompt", command=lambda: _copy_tab("gemini", "Gemini")).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(top_copy, text="Copy ChatGPT Prompt", command=lambda: _copy_tab("chatgpt", "ChatGPT")).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(top_copy, text="Copy Claude Prompt", command=lambda: _copy_tab("claude", "Claude")).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(top_copy, text="Regenerate", command=_populate_all).pack(side=tk.RIGHT)

        def _active_text() -> str:
            idx = nb.index(nb.select())
            order = [prompt_boxes["gemini"], prompt_boxes["chatgpt"], prompt_boxes["claude"], direct_tw]
            return order[idx].get("1.0", tk.END)

        bot = ttk.Frame(body)
        bot.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            bot,
            text="Copy Active Tab",
            command=lambda: self._copy_to_clipboard(_active_text().strip(), "Copied active Writing Help text."),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bot, text="Save .txt...", command=lambda: self._save_text_file(_active_text(), win)).pack(side=tk.LEFT)
        ttk.Button(bot, text="Close", command=win.destroy).pack(side=tk.RIGHT)
        return win

    def _save_text_file(self, content: str, parent_win: tk.Toplevel) -> None:
        path = filedialog.asksaveasfilename(
            parent=parent_win,
            title="Save Computational Details",
            initialfile=f"{self.config.title or 'computational'}_methods.txt",
            defaultextension=".txt",
            filetypes=[("Text file", "*.txt"), ("All files", "*.*")],
        )
        if path:
            Path(path).write_text(content, encoding="utf-8")
            self._set_status(f"Saved {Path(path).name}.")

    def open_export_dialog(self) -> tk.Toplevel:
        """Open Publication Image Export popup (PNG / TIFF / PDF / JPEG + Layout + Grid Orbitals)."""
        win = tk.Toplevel(self.parent.winfo_toplevel())
        win.title("Save Publication HOMO–LUMO Figure")
        win.geometry("540x430")
        self._register_popup(win)

        body = ttk.Frame(win, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        self.var_trans_bg = tk.BooleanVar(value=self.style.transparent_bg)
        self.var_fig_title = tk.StringVar(value=self.style.figure_title or "")
        self.var_show_bar_e = tk.BooleanVar(value=self.style.show_bar_energies)
        self.var_grid_orb_picks = {
            nm: tk.BooleanVar(value=nm in (self.style.grid_orbitals or ["HOMO-1", "HOMO", "LUMO", "LUMO+1"]))
            for nm in ("HOMO-2", "HOMO-1", "HOMO", "LUMO", "LUMO+1", "LUMO+2")
        }

        def _sync_export_opts(*_args):
            self.style.figure_title = self.var_fig_title.get().strip()
            self.style.show_bar_energies = bool(self.var_show_bar_e.get())
            self.style.transparent_bg = bool(self.var_trans_bg.get())
            self.style.layout = _LAYOUT_LABEL_TO_KEY.get(self.var_layout.get(), "journal_sandwich")
            picks = [nm for nm, v in self.var_grid_orb_picks.items() if v.get()]
            if picks:
                self.style.grid_orbitals = picks

        rt = ttk.Frame(body)
        rt.pack(fill=tk.X, pady=4)
        ttk.Label(rt, text="Figure Title:", width=14).pack(side=tk.LEFT)
        ent_t = ttk.Entry(rt, textvariable=self.var_fig_title)
        ent_t.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ent_t.bind("<KeyRelease>", _sync_export_opts)

        rl = ttk.Frame(body)
        rl.pack(fill=tk.X, pady=4)
        ttk.Label(rl, text="Figure Layout:", width=14).pack(side=tk.LEFT)
        cb_l = ttk.Combobox(rl, textvariable=self.var_layout, values=list(FIGURE_LAYOUTS.values()), state="readonly")
        cb_l.pack(side=tk.LEFT, fill=tk.X, expand=True)
        cb_l.bind("<<ComboboxSelected>>", lambda _e: (_sync_export_opts(), self._on_controls_changed()))

        r0 = ttk.Frame(body)
        r0.pack(fill=tk.X, pady=4)
        ttk.Label(r0, text="Format:", width=14).pack(side=tk.LEFT)
        ttk.Combobox(r0, textvariable=self.var_exp_fmt, values=list(EXPORT_FORMATS.keys()), state="readonly", width=22).pack(side=tk.LEFT, fill=tk.X, expand=True)

        r1 = ttk.Frame(body)
        r1.pack(fill=tk.X, pady=4)
        ttk.Label(r1, text="Journal Width:", width=14).pack(side=tk.LEFT)
        cb_p = ttk.Combobox(r1, textvariable=self.var_exp_preset, values=list(JOURNAL_PRESETS.keys()), state="readonly", width=20)
        cb_p.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        cb_p.bind("<<ComboboxSelected>>", self._on_export_preset_changed)
        ttk.Entry(r1, textvariable=self.var_exp_width, width=6).pack(side=tk.LEFT)
        ttk.Label(r1, text="in").pack(side=tk.LEFT, padx=(2, 0))

        r2 = ttk.Frame(body)
        r2.pack(fill=tk.X, pady=4)
        ttk.Label(r2, text="DPI / Quality:", width=14).pack(side=tk.LEFT)
        ttk.Combobox(r2, textvariable=self.var_exp_dpi, values=["300", "600", "1200"], state="readonly", width=7).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Combobox(r2, textvariable=self.var_exp_qual, values=list(_QUALITY_LABEL_TO_SS.keys()), state="readonly", width=16).pack(side=tk.LEFT)

        grid_box = ttk.LabelFrame(body, text="Orbitals to Plot (for Multi-Orbital Grid Layout)", padding=6)
        grid_box.pack(fill=tk.X, pady=(6, 6))
        for nm, var in self.var_grid_orb_picks.items():
            ttk.Checkbutton(grid_box, text=nm, variable=var, command=_sync_export_opts).pack(side=tk.LEFT, padx=4)

        chk_row = ttk.Frame(body)
        chk_row.pack(fill=tk.X, pady=(2, 10))
        ttk.Checkbutton(chk_row, text="Show eV on Bars", variable=self.var_show_bar_e, command=_sync_export_opts).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(chk_row, text="Transparent Background (PNG / TIFF)", variable=self.var_trans_bg, command=_sync_export_opts).pack(side=tk.LEFT)

        b_row = ttk.Frame(body)
        b_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(b_row, text="Save Combined Figure...", command=lambda: (_sync_export_opts(), self._export_combined_with_parent(win))).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(b_row, text="Save Boxes Only...", command=lambda: (_sync_export_opts(), self._export_boxes_with_parent(win))).pack(side=tk.LEFT)
        ttk.Button(b_row, text="Close", command=win.destroy).pack(side=tk.RIGHT)
        return win

    # ------------------------------------------------------------------
    # File Opening (.out / .cube / .xyz)
    # ------------------------------------------------------------------
    def _open_file_dialog(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.parent,
            title="Open ORCA Output (.out), Orbital Cube (.cube), or Geometry (.xyz)",
            filetypes=[
                ("Quantum Files", "*.out *.log *.cube *.xyz"),
                ("ORCA Output", "*.out *.log"),
                ("Gaussian Cube", "*.cube"),
                ("XYZ Geometry", "*.xyz"),
            ],
        )
        if not path:
            return
        low = path.lower()
        if low.endswith(".cube"):
            self._load_cube_file(path, box_idx=0)
        elif low.endswith(".xyz"):
            rows = parse_xyz_or_inp_text(Path(path).read_text(encoding="utf-8", errors="replace"))
            if rows:
                self.config.rows = rows
                self.config.title = Path(path).stem
                self.open_run_dialog()
            else:
                messagebox.showwarning("Invalid XYZ", "Could not parse coordinates from that .xyz file.", parent=self.parent)
        else:
            self.load_orca_output_file(path)

    def load_orca_output_file(self, out_path: str | Path) -> None:
        try:
            levels, metrics, rows, extra = parse_orca_homo_lumo_output(out_path, spin_pref=self.var_spin_chan.get())
        except Exception as exc:
            messagebox.showerror("Parse Error", f"Failed to parse ORCA output:\n{exc}", parent=self.parent)
            return

        for lv in levels:
            if lv.cube_path and os.path.isfile(lv.cube_path) and lv.grid is None:
                try:
                    lv.grid = parse_gaussian_cube(lv.cube_path, label=lv.label)
                except Exception:
                    pass

        self.levels = levels
        self.metrics = metrics
        if rows:
            self.config.rows = rows
        self.current_out_path = str(out_path)
        self.current_gbw_path = extra.get("gbw_path", "")
        self.current_qro_path = extra.get("qro_path", "")

        self._assign_default_boxes()
        self._refresh_orbital_dropdowns()
        self._refresh_summary_strip()
        self._redraw_all()
        self._set_status(f"Loaded {Path(out_path).name} ({len(levels)} MOs).")

    def session_state(self) -> dict:
        """What to open again after a crash: the paths of the files, the look and the views. The files stay where they are."""
        place = lambda lv: self.levels.index(lv) if lv is not None and lv in self.levels else None
        own = []  # cube files and pictures that somebody added to single orbitals
        for k, lv in enumerate(self.levels):
            if lv.cube_path or lv.custom_image_path:
                own.append({"at": k, "index": lv.index, "label": lv.label, "occupation": lv.occupation,
                            "cube": str(lv.cube_path or ""), "image": str(lv.custom_image_path or "")})
        return {
            "format": "orbitals",
            "output": self.current_out_path,
            "spin": self.var_spin_chan.get(),
            "own": own,
            "boxes": [place(lv) for lv in self.box_orb],
            "style": dict(self.style.__dict__),
            "cameras": [dict(self.cam_a.__dict__), dict(self.cam_b.__dict__)],
        }

    def restore_session(self, state: dict) -> None:
        known = lambda cls, data: cls(**{k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__})
        self.style = known(OrbitalRenderStyle, state.get("style"))
        cameras = state.get("cameras") or [None, None]
        self.cam_a, self.cam_b = known(BoxCamera, cameras[0]), known(BoxCamera, cameras[1])
        self.var_render_engine.set(_ENGINE_KEY_TO_LABEL.get(self.style.render_engine, self.var_render_engine.get()))
        self.var_iso_txt.set(f"{self.style.isovalue:.3f}")
        self.var_opacity_pct.set(f"{int(round(self.style.opacity * 100))}")
        self.var_scheme.set(self.style.color_scheme)
        self.var_layout.set(_LAYOUT_KEY_TO_LABEL.get(self.style.layout, self.var_layout.get()))
        self.var_hide_ch.set(self.style.hide_ch)
        self.var_mol_size.set(next((k for k, v in _MOL_SIZE_MAP.items() if abs(v - self.style.atom_scale) < 1e-6), self.var_mol_size.get()))
        self.var_spin_chan.set(state.get("spin") or self.var_spin_chan.get())
        gone = []
        output = state.get("output") or ""
        if output and os.path.isfile(output):
            self.load_orca_output_file(output)
        elif output:
            gone.append(output)
        for own in state.get("own") or []:
            level = self.levels[own["at"]] if own["at"] < len(self.levels) else None
            if level is None or level.index != own["index"]:
                level = OrbitalLevel(index=own["index"], label=own["label"], occupation=own["occupation"])
                self.levels.append(level)
            try:
                if own["cube"] and level.grid is None:
                    level.grid = parse_turbomole_plt(own["cube"], self.config.rows) if own["cube"].lower().endswith(".plt") else parse_gaussian_cube(own["cube"])
                    level.cube_path = own["cube"]
                if own["image"]:
                    with Image.open(own["image"]) as im:
                        level.custom_image, level.custom_image_path = im.convert("RGBA"), own["image"]
            except Exception:
                gone.append(own["cube"] or own["image"])
        for k, at in enumerate(state.get("boxes") or []):
            if at is not None and at < len(self.levels) and not gone:
                self.box_orb[k] = self.levels[at]
        self._refresh_orbital_dropdowns()
        self._refresh_summary_strip()
        self._redraw_all()
        if gone:
            self._set_status(f"{Path(gone[0]).name} was moved or deleted, so it could not be opened again.")

    def _load_cube_into_box(self, box_idx: int) -> None:
        path = filedialog.askopenfilename(
            parent=self.parent,
            title=f"Load Orbital Grid (.cube or .plt) into Box {'A' if box_idx == 0 else 'B'}",
            filetypes=[("Orbital Grids", "*.cube *.plt"), ("Gaussian Cube", "*.cube"), ("TURBOMOLE PLT", "*.plt"), ("All files", "*.*")],
        )
        if path:
            self._load_cube_file(path, box_idx=box_idx)

    def _load_cube_file(self, path: str, box_idx: int = 0) -> None:
        try:
            if path.lower().endswith(".plt"):
                if not self.config.rows:
                    raise ValueError("Load geometry (.out / .xyz) before loading a binary TURBOMOLE .plt grid.")
                grid = parse_turbomole_plt(path, self.config.rows)
            else:
                grid = parse_gaussian_cube(path)
        except Exception as exc:
            messagebox.showerror("Grid Load Error", f"Could not read orbital grid:\n{exc}", parent=self.parent)
            return

        m = re.search(r"(?:mo|orb)[_-]?(\d+)", Path(path).stem, re.I)
        matched = None
        if m:
            idx_num = int(m.group(1))
            matched = next((lv for lv in self.levels if lv.index == idx_num), None)
        if matched is not None:
            matched.cube_path = path
            matched.grid = grid
            matched.custom_image = None
            target = matched
        else:
            target = OrbitalLevel(
                index=len(self.levels),
                label=Path(path).stem,
                occupation=2.0 if box_idx == 1 else 0.0,
                energy_eh=0.0,
                energy_ev=0.0,
                cube_path=path,
                grid=grid,
            )
            self.levels.append(target)

        self.box_orb[box_idx] = target
        self._refresh_orbital_dropdowns()
        self._redraw_all()
        self._set_status(f"Loaded {Path(path).name} into Box {'A' if box_idx == 0 else 'B'}.")

    def _import_custom_image_into_box(self, box_idx: int) -> None:
        path = filedialog.askopenfilename(
            parent=self.parent,
            title=f"Import ChimeraX / Jmol / GaussView Orbital Image for Box {'A' if box_idx == 0 else 'B'}",
            filetypes=[("Image Files", "*.png *.tif *.tiff *.jpg *.jpeg"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with Image.open(path) as im:
                im.load()
                rgba = im.convert("RGBA")
        except Exception as exc:
            messagebox.showerror("Import Error", f"Could not read image:\n{exc}", parent=self.parent)
            return

        lv = self.box_orb[box_idx]
        if lv is None:
            lv = OrbitalLevel(
                index=len(self.levels),
                label=Path(path).stem,
                occupation=2.0 if box_idx == 1 else 0.0,
            )
            self.levels.append(lv)
            self.box_orb[box_idx] = lv
        lv.custom_image = rgba
        lv.custom_image_path = str(path)
        self._refresh_orbital_dropdowns()
        self._redraw_all()
        self._set_status(f"Imported '{Path(path).name}' into {lv.label} (ready for HD publication export).")

    def _clear_custom_image_from_box(self, box_idx: int) -> None:
        lv = self.box_orb[box_idx]
        if lv is None:
            return
        lv.custom_image = None
        lv.custom_image_path = ""
        self._refresh_orbital_dropdowns()
        self._redraw_all()
        self._set_status(f"Restored 3D orbital view for {lv.label}.")

    def _open_box_in_external(self, box_idx: int, engine: str) -> None:
        lv = self.box_orb[box_idx]
        grid = self._ensure_orb_grid(lv)
        if grid is None:
            messagebox.showinfo("No Orbital Grid", "Load or compute a 3D orbital (.cube / demo) first.", parent=self.parent)
            return
        cam = self.cam_a if box_idx == 0 else self.cam_b
        custom = self._ext_paths.get(engine, "")
        if not find_external_orbital_renderer(engine, custom):
            label = "ChimeraX" if engine == "chimerax" else "Jmol"
            if messagebox.askyesno(
                f"{label} Not Found",
                f"{label} was not found automatically.\nWould you like to locate its executable / .app now?",
                parent=self.parent,
            ):
                if not self._pick_external_exe(engine):
                    return
                custom = self._ext_paths.get(engine, "")
            else:
                return
        try:
            script_path = launch_orbital_external(engine, grid, cam, self.style, custom_path=custom)
            self._set_status(f"Launched {engine.upper()} with {script_path.name}.")
        except Exception as exc:
            messagebox.showerror("Launch Error", str(exc), parent=self.parent)

    def _export_box_external_script(self, box_idx: int) -> None:
        lv = self.box_orb[box_idx]
        grid = self._ensure_orb_grid(lv)
        if grid is None:
            messagebox.showinfo("No Orbital Grid", "Load or compute a 3D orbital (.cube / demo) first.", parent=self.parent)
            return
        dest = filedialog.askdirectory(parent=self.parent, title="Select Folder for ChimeraX & Jmol Scripts + Cube")
        if not dest:
            return
        cam = self.cam_a if box_idx == 0 else self.cam_b
        files_cx = export_external_viewer_bundle("chimerax", grid, cam, self.style, dest)
        files_jm = export_external_viewer_bundle("jmol", grid, cam, self.style, dest)
        all_names = sorted({Path(p).name for p in files_cx + files_jm})
        self._set_status(f"Exported {', '.join(all_names)} to {dest}.")
        messagebox.showinfo("Scripts Exported", "Saved ChimeraX & Jmol scripts + .cube/.xyz:\n" + "\n".join(all_names), parent=self.parent)

    def _pick_external_exe(self, engine: str, parent_win=None) -> bool:
        label = "ChimeraX" if engine == "chimerax" else "Jmol"
        path = filedialog.askopenfilename(
            parent=parent_win or self.parent,
            title=f"Select {label} executable or Jmol.jar",
        )
        if not path:
            return False
        self._ext_paths[engine] = path
        self.renderer.clear_cache()
        return True

    def _configure_external_paths_dialog(self) -> None:
        win = tk.Toplevel(self.parent.winfo_toplevel())
        win.title("External Orbital Renderers (ChimeraX / Jmol)")
        win.geometry("540x170")
        self._register_popup(win)
        body = ttk.Frame(win, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        v_cx = tk.StringVar(value=self._ext_paths.get("chimerax", ""))
        v_jm = tk.StringVar(value=self._ext_paths.get("jmol", ""))
        for r, (eng, lbl, var) in enumerate((
            ("chimerax", "ChimeraX:", v_cx),
            ("jmol", "Jmol / .jar:", v_jm),
        )):
            ttk.Label(body, text=lbl, width=12).grid(row=r, column=0, sticky="w", pady=4)
            ttk.Entry(body, textvariable=var).grid(row=r, column=1, sticky="ew", padx=6, pady=4)
            ttk.Button(
                body,
                text="Browse...",
                command=lambda e=eng, v=var: v.set(self._ext_paths.get(e, "")) if self._pick_external_exe(e, win) else None,
            ).grid(row=r, column=2, pady=4)
        body.columnconfigure(1, weight=1)

        def _save():
            self._ext_paths["chimerax"] = v_cx.get().strip()
            self._ext_paths["jmol"] = v_jm.get().strip()
            self.renderer.clear_cache()
            win.destroy()
            self._redraw_all()

        btns = ttk.Frame(body)
        btns.grid(row=2, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Save & Refresh", command=_save).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side=tk.LEFT)

    def load_demo(self) -> None:
        self.config, self.levels, self.metrics = build_demo_homo_lumo_workspace()
        self.current_gbw_path = ""
        self.current_qro_path = ""
        self.current_out_path = ""
        self._assign_default_boxes()
        self._refresh_orbital_dropdowns()
        self._refresh_summary_strip()
        self._redraw_all()
        self._set_status("Example: trans-1,3-butadiene, calculated with GFN2-xTB. Drag to turn it, click a level to see another orbital.")

    # ------------------------------------------------------------------
    # Summary & Orbital Selectors
    # ------------------------------------------------------------------
    def _format_combo_label(self, lv: OrbitalLevel) -> str:
        tag = f"{lv.label} (MO {lv.index})"
        if lv.custom_image is not None:
            tag += " ★ Img"
        elif lv.grid is not None or (lv.cube_path and os.path.isfile(lv.cube_path)):
            tag += " ★"
        return tag

    def _refresh_orbital_dropdowns(self) -> None:
        occ = [lv for lv in self.levels if lv.is_occupied]
        vir = [lv for lv in self.levels if not lv.is_occupied]
        frontier = list(reversed(vir[:12])) + list(reversed(occ[-12:]))
        seen = {(lv.index, lv.spin) for lv in frontier}
        ordered = frontier + [lv for lv in self.levels if (lv.index, lv.spin) not in seen]

        self._combo_map = {}
        labels = []
        for lv in ordered:
            lbl = self._format_combo_label(lv)
            self._combo_map[lbl] = lv
            labels.append(lbl)

        for idx in (0, 1):
            self.box_combos[idx].configure(values=labels)
            cur = self.box_orb[idx]
            if cur is not None:
                self.box_combo_vars[idx].set(self._format_combo_label(cur))
                self.box_energy_vars[idx].set(f"{cur.energy_ev:+.3f} eV")
            else:
                self.box_combo_vars[idx].set("")
                self.box_energy_vars[idx].set("—")

    def _critical_metric_rows(self) -> list[tuple[str, str, str, str]]:
        m = self.metrics
        if m is None:
            return []
        return [
            ("Frontier MOs", "HOMO Energy", f"{m.homo_ev:+.4f}" if m.homo_ev is not None else "—", "eV"),
            ("Frontier MOs", "LUMO Energy", f"{m.lumo_ev:+.4f}" if m.lumo_ev is not None else "—", "eV"),
            ("Frontier MOs", "HOMO–LUMO Gap (ΔE)", f"{m.gap_ev:.4f}" if m.gap_ev is not None else "—", "eV"),
            ("Frontier MOs", "HOMO–LUMO Gap (ΔE)", f"{m.gap_kcal:.2f}" if m.gap_kcal is not None else "—", "kcal/mol"),
            ("Frontier MOs", "Gap Wavelength", f"{m.gap_nm:.1f}" if m.gap_nm is not None else "—", "nm"),
            ("Reactivity", "Chemical Potential (μ)", f"{m.chemical_potential_ev:+.4f}" if m.chemical_potential_ev is not None else "—", "eV"),
            ("Reactivity", "Chemical Hardness (η = ΔE/2)", f"{m.chemical_hardness_ev:.4f}" if m.chemical_hardness_ev is not None else "—", "eV"),
            ("Reactivity", "Electrophilicity (ω = μ²/2η)", f"{m.electrophilicity_ev:.4f}" if m.electrophilicity_ev is not None else "—", "eV"),
            ("Energetics", "Electronic Energy E(el)", f"{m.electronic_energy:.8f}" if m.electronic_energy is not None else "—", "Eh"),
            ("Energetics", "Zero-Point Energy (ZPE)", f"{m.zpe:.6f}" if m.zpe is not None else "—", "Eh"),
            ("Energetics", "Total Thermal Energy", f"{m.total_thermal_energy:.6f}" if m.total_thermal_energy is not None else "—", "Eh"),
            ("Energetics", "Total Enthalpy (H)", f"{m.total_enthalpy:.8f}" if m.total_enthalpy is not None else "—", "Eh"),
            ("Energetics", "Entropy Term (T·S)", f"{m.entropy_term:.6f}" if m.entropy_term is not None else "—", "Eh"),
            ("Energetics", "Gibbs Free Energy (G)", f"{m.gibbs_energy:.8f}" if m.gibbs_energy is not None else "—", "Eh"),
            ("Energetics", "Thermal Corr. G - E(el)", f"{m.g_minus_eel:.6f}" if m.g_minus_eel is not None else "—", "Eh"),
            ("Vibrations", "Imaginary Modes", str(m.imaginary_modes) if m.imaginary_modes is not None else "—", "count"),
            ("Vibrations", "Lowest Frequency", f"{m.lowest_freq_cm1:.2f}" if m.lowest_freq_cm1 is not None else "—", "cm⁻¹"),
            ("Properties", "Dipole Moment", f"{m.dipole_debye:.4f}" if m.dipole_debye is not None else "—", "Debye"),
            ("Electronic", "<S²> / Ideal", f"{m.s2_expectation:.4f} / {m.s2_ideal:.4f}" if m.s2_expectation is not None and m.s2_ideal is not None else "—", "spin"),
            ("Run Info", "SCF / Opt Converged", f"{m.scf_converged} / {m.opt_converged}", "status"),
            ("Run Info", "Basis Functions / Electrons", f"{m.n_basis or '—'} / {m.n_electrons or '—'}", "count"),
        ]

    def _refresh_summary_strip(self) -> None:
        m = self.metrics
        if m is None:
            self.var_bottom_summary.set("No calculation loaded yet — click 'Open .out / .cube...' or 'Run from Input Creator...'")
            return
        parts = []
        if m.gap_ev is not None:
            parts.append(f"ΔE(HOMO–LUMO): {m.gap_ev:.2f} eV ({m.gap_kcal:.1f} kcal/mol)")
        if m.homo_ev is not None and m.lumo_ev is not None:
            parts.append(f"HOMO: {m.homo_ev:+.2f} eV  |  LUMO: {m.lumo_ev:+.2f} eV")
        if m.electronic_energy is not None:
            parts.append(f"E(el): {m.electronic_energy:.5f} Eh")
        if m.gibbs_energy is not None:
            parts.append(f"G: {m.gibbs_energy:.5f} Eh")
        if m.dipole_debye is not None:
            parts.append(f"μ: {m.dipole_debye:.2f} D")
        if m.imaginary_modes is not None:
            parts.append(f"Imag: {m.imaginary_modes}")
        self.var_bottom_summary.set("   ·   ".join(parts))

    # ------------------------------------------------------------------
    # Interactive Diagram & 3D Box Rendering
    # ------------------------------------------------------------------
    def _ensure_orb_grid(self, lv: Optional[OrbitalLevel]) -> Optional[OrbitalGrid]:
        if lv is None:
            return None
        if lv.grid is None and lv.cube_path and os.path.isfile(lv.cube_path):
            try:
                lv.grid = parse_gaussian_cube(lv.cube_path, label=lv.label)
            except Exception:
                return None
        return lv.grid

    def _schedule_redraw(self) -> None:
        if self._redraw_job is not None:
            self.parent.after_cancel(self._redraw_job)
        self._redraw_job = self.parent.after(30, self._redraw_all)

    def on_tab_shown(self) -> None:
        for cont in self._scroll_containers:
            if hasattr(cont, "_schedule_sync"):
                cont._schedule_sync()
        self.parent.after(20, self._redraw_all)

    def _redraw_all(self, quick: bool = False) -> None:
        self._redraw_job = None
        if not self.parent.winfo_exists():
            return
        self._draw_diagram()
        self._draw_box(0, quick=quick)
        self._draw_box(1, quick=quick)

    def _draw_diagram(self) -> None:
        c = self.diag_canvas
        w = max(80, c.winfo_width())
        h = max(80, c.winfo_height())
        if w < 100 or h < 100:
            return
        dark = self._theme_getter() == "dark"
        prev_style = OrbitalRenderStyle(**{**self.style.__dict__, "transparent_bg": False})
        img, meta = render_energy_diagram(
            self.levels,
            self.metrics,
            prev_style,
            w,
            h,
            active_box_a=self.box_orb[0],
            active_box_b=self.box_orb[1],
            dark_mode=dark,
        )
        self._diagram_meta = meta
        self._diagram_photo = _to_tk_photo(img, "#131922" if dark else "#ffffff", c)
        c.delete("all")
        c.create_image(w // 2, h // 2, image=self._diagram_photo)

    def _draw_box(self, box_idx: int, quick: bool = False) -> None:
        c = self.box_canvases[box_idx]
        w = max(80, c.winfo_width())
        h = max(80, c.winfo_height())
        if w < 100 or h < 100:
            return
        c.delete("all")
        lv = self.box_orb[box_idx]
        grid = self._ensure_orb_grid(lv)
        if lv is None or (lv.custom_image is None and grid is None):
            msg = (
                f"{lv.label} ({lv.energy_ev:+.3f} eV)\nNo 3D .cube or image loaded — use 'Import / Open'"
                if lv is not None
                else "No orbital selected"
            )
            c.create_text(w // 2, h // 2, text=msg, fill="#64748b", justify="center", width=max(120, w - 24))
            return

        cam = self.cam_a if box_idx == 0 else self.cam_b
        dark = self._theme_getter() == "dark"
        render_style = OrbitalRenderStyle(
            **{
                **self.style.__dict__,
                "transparent_bg": False,
                "bg_color": "#131922" if dark else "#ffffff",
            }
        )

        self._box_render_gen[box_idx] += 1
        gen_id = self._box_render_gen[box_idx]
        eng = (render_style.render_engine or "live").lower().strip()

        # Imported image or live C++17 frame renders immediately
        if lv.custom_image is not None or quick or eng == "live":
            img = self.renderer.render_orbital_level(
                lv,
                cam,
                render_style,
                w,
                h,
                quick=quick,
                supersample=1 if quick else 2,
            )
            if img is not None:
                photo = _to_tk_photo(img, render_style.bg_color, c)
                self._box_photos[box_idx] = photo
                c.create_image(w // 2, h // 2, image=photo)
            return

        # External Jmol / ChimeraX render on worker thread so UI stays responsive
        custom_exe = self._ext_paths.get(eng, "")
        if not find_external_orbital_renderer(eng, custom_exe):
            eng_name = _ENGINE_KEY_TO_LABEL.get(eng, eng)
            c.create_text(
                w // 2,
                h // 2,
                text=f"{eng_name} was not found.\nUse 'Import / Open ▾ → Set ChimeraX / Jmol Path...'\nor switch Render back to 'Live (C++17)'.",
                fill="#64748b",
                justify="center",
                width=max(160, w - 32),
            )
            return

        c.create_text(w // 2, h // 2, text=f"Rendering {lv.label} with {_ENGINE_KEY_TO_LABEL.get(eng, eng)}…", fill="#64748b")

        def _ext_worker():
            try:
                im = self.renderer.render_orbital_level(
                    lv, cam, render_style, w, h, quick=False, custom_exe_path=custom_exe
                )
            except Exception as exc:
                if self.parent.winfo_exists():
                    self.parent.after(
                        0,
                        lambda msg=str(exc): self._on_ext_box_error(box_idx, gen_id, msg) if self.parent.winfo_exists() else None,
                    )
                return

            def _apply():
                if not self.parent.winfo_exists() or self._box_render_gen[box_idx] != gen_id or im is None:
                    return
                c.delete("all")
                photo = _to_tk_photo(im, render_style.bg_color, c)
                self._box_photos[box_idx] = photo
                c.create_image(w // 2, h // 2, image=photo)

            if self.parent.winfo_exists():
                self.parent.after(0, _apply)

        threading.Thread(target=_ext_worker, daemon=True).start()

    def _on_ext_box_error(self, box_idx: int, gen_id: int, msg: str) -> None:
        if self._box_render_gen[box_idx] != gen_id:
            return
        c = self.box_canvases[box_idx]
        w = max(80, c.winfo_width())
        h = max(80, c.winfo_height())
        c.delete("all")
        c.create_text(w // 2, h // 2, text=msg, fill="#b91c1c", justify="center", width=max(160, w - 32))
        self._set_status("External orbital render failed (check ChimeraX / Jmol path).")

    def _on_diagram_click(self, ev) -> None:
        x, y = ev.x, ev.y
        for rect in self._diagram_meta.get("level_rects", []):
            x0, y0, x1, y1 = rect["bbox"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                idx, spin = rect["index"], rect["spin"]
                lv = next((o for o in self.levels if o.index == idx and o.spin == spin), None)
                if lv is not None:
                    box_idx = 1 if lv.is_occupied else 0
                    self.box_orb[box_idx] = lv
                    self.box_combo_vars[box_idx].set(self._format_combo_label(lv))
                    self.box_energy_vars[box_idx].set(f"{lv.energy_ev:+.3f} eV")
                    self._redraw_all()
                    self._set_status(f"Loaded {lv.label} ({lv.energy_ev:+.3f} eV) into Box {'A' if box_idx == 0 else 'B'}." + (f"  {lv.note}." if lv.note else ""))
                break

    def _on_box_combo_selected(self, box_idx: int) -> None:
        lbl = self.box_combo_vars[box_idx].get()
        lv = self._combo_map.get(lbl)
        if lv is not None:
            self.box_orb[box_idx] = lv
            self.box_energy_vars[box_idx].set(f"{lv.energy_ev:+.3f} eV")
            self._redraw_all()
            if lv.note:
                self._set_status(f"{lv.label}: {lv.note}.")

    def _on_box_press(self, ev, box_idx: int, pan: bool = False) -> None:
        cam = self.cam_a if box_idx == 0 else self.cam_b
        self._drag_state = {
            "box": box_idx,
            "pan": pan,
            "x0": ev.x,
            "y0": ev.y,
            "rx": cam.rx,
            "ry": cam.ry,
            "px": cam.pan_x,
            "py": cam.pan_y,
        }

    def _on_box_motion(self, ev, box_idx: int) -> None:
        st = self._drag_state
        if not st or st.get("box") != box_idx:
            return
        dx = ev.x - st["x0"]
        dy = ev.y - st["y0"]
        targets = (self.cam_a, self.cam_b) if self.var_sync_cams.get() else (self.cam_a if box_idx == 0 else self.cam_b,)
        for cam in targets:
            if st["pan"]:
                cam.pan_x = st["px"] + dx / 220.0
                cam.pan_y = st["py"] + dy / 220.0
            else:
                cam.rx = (st["rx"] + dy * 0.65) % 360.0
                cam.ry = (st["ry"] + dx * 0.65) % 360.0

        if self._fast_job is None:
            self._fast_job = self.parent.after(45 if _IS_SSH_SESSION else 12, self._draw_fast_drag)

    def _draw_fast_drag(self) -> None:
        self._fast_job = None
        if self.var_sync_cams.get():
            self._draw_box(0, quick=True)
            self._draw_box(1, quick=True)
        elif self._drag_state:
            self._draw_box(self._drag_state["box"], quick=True)

    def _on_box_release(self, _ev, box_idx: int) -> None:
        if self._fast_job is not None:
            self.parent.after_cancel(self._fast_job)
            self._fast_job = None
        self._drag_state = {}
        if self.var_sync_cams.get():
            self._draw_box(0, quick=False)
            self._draw_box(1, quick=False)
        else:
            self._draw_box(box_idx, quick=False)

    def _on_box_wheel(self, ev, box_idx: int) -> None:
        delta = getattr(ev, "delta", 0) or 0
        if delta != 0:
            self._zoom_box(box_idx, 1.10 if delta > 0 else 0.90)

    def _zoom_box(self, box_idx: int, factor: float, force_sync: bool = False) -> None:
        targets = (self.cam_a, self.cam_b) if (force_sync or self.var_sync_cams.get()) else (self.cam_a if box_idx == 0 else self.cam_b,)
        for cam in targets:
            cam.zoom = max(0.35, min(3.2, cam.zoom * factor))
        self._draw_box(0, quick=False)
        self._draw_box(1, quick=False)

    def set_camera_preset(self, rx: float, ry: float) -> None:
        for cam in (self.cam_a, self.cam_b):
            cam.rx = rx
            cam.ry = ry
            cam.pan_x = 0.0
            cam.pan_y = 0.0
        self._draw_box(0, quick=False)
        self._draw_box(1, quick=False)

    def swap_boxes(self) -> None:
        self.box_orb[0], self.box_orb[1] = self.box_orb[1], self.box_orb[0]
        self._refresh_orbital_dropdowns()
        self._redraw_all()

    # ------------------------------------------------------------------
    # Toolbar Control Handlers
    # ------------------------------------------------------------------
    def _apply_iso_text(self) -> None:
        try:
            val = max(0.001, min(1.0, float(self.var_iso_txt.get())))
        except ValueError:
            return
        self.var_iso_txt.set(f"{val:.3f}")
        self.style.isovalue = val
        self._redraw_all()

    def _on_scheme_selected(self) -> None:
        name = self.var_scheme.get()
        if name in LOBE_COLOR_SCHEMES:
            self.style.color_scheme = name
            self.style.pos_color, self.style.neg_color = LOBE_COLOR_SCHEMES[name]
            self._redraw_all()

    def _pick_lobe_color(self, positive: bool) -> None:
        initial = self.style.pos_color if positive else self.style.neg_color
        rgb_hx = colorchooser.askcolor(initialcolor=initial, title="Choose Orbital Lobe Color", parent=self.parent)
        if rgb_hx and rgb_hx[1]:
            if positive:
                self.style.pos_color = rgb_hx[1]
            else:
                self.style.neg_color = rgb_hx[1]
            self._redraw_all()

    def _on_controls_changed(self) -> None:
        self.style.render_engine = _ENGINE_LABEL_TO_KEY.get(self.var_render_engine.get(), "live")
        try:
            self.style.opacity = max(0.15, min(1.0, float(self.var_opacity_pct.get()) / 100.0))
        except ValueError:
            pass
        self.style.atom_scale = _MOL_SIZE_MAP.get(self.var_mol_size.get(), 1.15)
        self.style.hide_ch = bool(self.var_hide_ch.get())
        self.style.layout = _LAYOUT_LABEL_TO_KEY.get(self.var_layout.get(), "journal_sandwich")
        self._redraw_all()

    # ------------------------------------------------------------------
    # HD Pop-out & Export Actions
    # ------------------------------------------------------------------
    def _gather_4_orbitals_and_cams(self) -> tuple[list[Optional[OrbitalLevel]], list[BoxCamera]]:
        four = [self.box_orb[0], self.box_orb[1]]
        extras = resolve_relative_orbital_names(self.levels, ["LUMO+1", "LUMO", "HOMO", "HOMO-1"])
        for ex in extras:
            if ex not in four:
                four.append(ex)
        return four, [self.cam_a, self.cam_b, self.cam_a, self.cam_b]

    def _layout_aspect(self) -> float:
        return {
            "journal_sandwich": 0.78,
            "side_by_side": 1.48,
            "multi_orbital_grid": 1.24,
            "diagram_two_stacked": 1.42,
            "compact_gap_card": 1.38,
        }.get(self.style.layout, 1.40)

    def render_hd_popout(self) -> None:
        orbs, cams = self._gather_4_orbitals_and_cams()
        style_hd = OrbitalRenderStyle(**{**self.style.__dict__, "transparent_bg": False})
        aspect = self._layout_aspect()
        w_px = 960 if aspect < 1.0 else 1380
        h_px = int(round(w_px / aspect))
        self._set_status("Rendering 3× supersampled HD publication figure...")

        def _worker():
            img = compose_homo_lumo_figure(
                self.levels,
                self.metrics,
                orbs,
                cams,
                style_hd,
                width_px=w_px,
                height_px=h_px,
                supersample=3,
                renderer=self.renderer,
            )

            def _show():
                if not self.parent.winfo_exists():
                    return
                win = tk.Toplevel(self.parent.winfo_toplevel())
                win.title("HD HOMO–LUMO Publication Preview (3× Supersampled)")
                win.geometry("1100x780")
                self._register_popup(win)
                disp = img.copy()
                disp.thumbnail((1080, 720), Image.Resampling.LANCZOS)
                photo = _to_tk_photo(disp, style_hd.bg_color, win)
                lbl = ttk.Label(win, image=photo)
                lbl._photo_ref = photo
                lbl.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
                self._set_status("HD preview ready.")

            if self.parent.winfo_exists():
                self.parent.after(0, _show)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_preset_changed(self, _ev=None) -> None:
        preset = JOURNAL_PRESETS.get(self.var_exp_preset.get())
        if preset is not None and preset[0] is not None:
            self.var_exp_width.set(f"{preset[0]:.2f}")

    def _export_combined_with_parent(self, parent_win: tk.Toplevel) -> None:
        fmt_key, ext = EXPORT_FORMATS.get(self.var_exp_fmt.get(), ("png", ".png"))
        path = filedialog.asksaveasfilename(
            parent=parent_win,
            title="Save Publication HOMO–LUMO Figure",
            initialfile=f"{self.config.title or 'homo_lumo'}_figure{ext}",
            defaultextension=ext,
            filetypes=[(self.var_exp_fmt.get(), f"*{ext}"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            width_in = max(1.5, float(self.var_exp_width.get()))
        except ValueError:
            width_in = 7.0
        dpi = int(self.var_exp_dpi.get() or "600")
        ss = _QUALITY_LABEL_TO_SS.get(self.var_exp_qual.get(), 3)
        orbs, cams = self._gather_4_orbitals_and_cams()
        self._set_status(f"Exporting {dpi} DPI ({ss}×) {ext.upper()} figure...")
        try:
            out = export_homo_lumo_figure(
                self.levels,
                self.metrics,
                orbs,
                cams,
                self.style,
                path,
                fmt=fmt_key,
                width_in=width_in,
                dpi=dpi,
                aspect=self._layout_aspect(),
                supersample=ss,
                renderer=self.renderer,
            )
            self._set_status(f"Exported {Path(out).name} ({dpi} DPI).")
            messagebox.showinfo("Export Complete", f"Saved publication figure to:\n{out}", parent=parent_win)
        except Exception as exc:
            messagebox.showerror("Export Error", str(exc), parent=parent_win)

    def _export_boxes_with_parent(self, parent_win: tk.Toplevel) -> None:
        out_dir = filedialog.askdirectory(parent=parent_win, title="Select Folder for Individual Box Images")
        if not out_dir:
            return
        fmt_key, ext = EXPORT_FORMATS.get(self.var_exp_fmt.get(), ("png", ".png"))
        dpi = int(self.var_exp_dpi.get() or "600")
        ss = _QUALITY_LABEL_TO_SS.get(self.var_exp_qual.get(), 3)
        px = max(600, int(round(3.5 * dpi)))
        py = int(round(px * 0.85))
        saved = []
        for lv, cam in ((self.box_orb[0], self.cam_a), (self.box_orb[1], self.cam_b)):
            grid = self._ensure_orb_grid(lv)
            if grid is None:
                continue
            im = self.renderer.render_orbital_box(grid, cam, self.style, px, py, quick=False, supersample=ss)
            safe_lbl = lv.label.replace(" ", "_").replace("+", "plus").replace("-", "minus")
            out = Path(out_dir) / f"{self.config.title or 'orb'}_{safe_lbl}{ext}"
            if fmt_key == "png":
                im.save(str(out), format="PNG", dpi=(float(dpi), float(dpi)))
            elif fmt_key in ("tiff_lzw", "tiff_raw"):
                comp = "tiff_lzw" if fmt_key == "tiff_lzw" else "raw"
                im.convert("RGB").save(str(out), format="TIFF", compression=comp, dpi=(float(dpi), float(dpi)))
            elif fmt_key == "pdf":
                im.convert("RGB").save(str(out), format="PDF", resolution=float(dpi))
            else:
                im.convert("RGB").save(str(out), format="JPEG", quality=98, subsampling=0, dpi=(float(dpi), float(dpi)))
            saved.append(str(out))
        self._set_status(f"Exported {len(saved)} individual orbital image(s).")
        messagebox.showinfo("Export Complete", "Saved:\n" + "\n".join(saved), parent=parent_win)

    def _copy_to_clipboard(self, text: str, status_msg: str) -> None:
        try:
            top = self.parent.winfo_toplevel()
            top.clipboard_clear()
            top.clipboard_append(text)
        except Exception:
            pass
        self._set_status(status_msg)

    # ------------------------------------------------------------------
    # Theme & Lifecycle
    # ------------------------------------------------------------------
    def apply_app_theme(self, ctx: dict | None = None) -> None:
        mode = (ctx or {}).get("mode", "light")
        bg_main = self._bg_hex()
        c_bg = "#131922" if mode == "dark" else "#ffffff"

        for cont in self._scroll_containers:
            if hasattr(cont, "set_bg"):
                cont.set_bg(bg_main)
        for cv in [getattr(self, "diag_canvas", None)] + list(getattr(self, "box_canvases", [])):
            if cv is not None:
                try:
                    cv.configure(bg=c_bg)
                except tk.TclError:
                    pass

        alive_texts = []
        for tw in self._themed_text_widgets:
            if tw is not None and tw.winfo_exists():
                self._style_text_widget(tw)
                alive_texts.append(tw)
        self._themed_text_widgets = alive_texts

        self._redraw_all()

    def cleanup(self) -> None:
        self._worker_stop.set()
        for attr in ("_redraw_job", "_fast_job"):
            jid = getattr(self, attr, None)
            if jid is not None:
                try:
                    self.parent.after_cancel(jid)
                except Exception:
                    pass
                setattr(self, attr, None)
        for win in self._open_popups:
            try:
                if win.winfo_exists():
                    win.destroy()
            except Exception:
                pass
        self._open_popups.clear()
        self.renderer.clear_cache()
