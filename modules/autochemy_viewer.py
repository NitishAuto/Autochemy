import math
import time
import tkinter as tk


class AutoChemyViewer:
    """Reusable high-quality lightweight molecular canvas viewer."""

    def __init__(
        self,
        parent,
        rows,
        *,
        is_dark=False,
        max_selection=None,
        on_selection_change=None,
        on_atom_double_click=None,
        enable_editor_modes=False,
        on_interactive_drag_start=None,
        on_interactive_drag_update=None,
        on_interactive_drag_end=None,
        show_publication_actions=True,
        source_title="",
        source_path="",
    ):
        self.rows = list(rows or [])
        self.is_dark = bool(is_dark)
        self.max_selection = max_selection
        self.on_selection_change = on_selection_change
        self.on_atom_double_click = on_atom_double_click
        self.enable_editor_modes = bool(enable_editor_modes)
        self.interaction_mode = "orbit"  # orbit, box_select, move, rotate_group, stretch
        self.on_interactive_drag_start = on_interactive_drag_start
        self.on_interactive_drag_update = on_interactive_drag_update
        self.on_interactive_drag_end = on_interactive_drag_end
        self.show_publication_actions = bool(show_publication_actions)
        self.source_title = str(source_title or "")
        self.source_path = str(source_path or "")
        self.selected = set()
        self.selected_order = []
        self.last = {}
        self.view = {"yaw": 0.35, "pitch": 0.25, "zoom": 1.0, "last": None}
        self._center = (0.0, 0.0, 0.0)
        self._frame_lock = None
        self._drag_kind = None
        self._marquee_start = None
        self._marquee_cur = None
        self._marquee_shift = False
        self._edit_press = None
        self._edit_started = False
        self._press = (0, 0)
        self._moved = False
        self._img_ref = None
        self._draw_state = {"scheduled": False, "last_ms": 0.0}

        bg = "#0b1220" if self.is_dark else "#ffffff"
        edge = "#374151" if self.is_dark else "#cbd5e1"
        self.hint = "#9ca3af" if self.is_dark else "#475569"
        self.canvas = tk.Canvas(parent, bg=bg, highlightthickness=1, highlightbackground=edge)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.show_labels = False
        self.show_numbers = False
        self.show_vectors = False
        self.vectors = None          # Optional list of (dx, dy, dz) in Angstrom per atom
        self.vector_scale = 1.0
        self.vector_color = "#f97316"
        # Optional editor overlays (all strictly opt-in; no impact on existing viewers)
        self.custom_bonds = None
        self.custom_bond_order = None
        self.show_clashes = False
        self.clashes = []            # Optional list of (i, j, dist_ang)
        self.show_ghost = False
        self.ghost_norm = []         # Optional normalized coords matching self.norm frame
        self.ghost_bonds = []        # Optional list of (i, j)
        self.ghost_color = "#06b6d4"
        self.empty_hint = ""
        self.drag_hud_text = ""
        self.drag_pivot_3d = None    # Optional (x, y, z) in Angstrom
        self.drag_axis_3d = None     # Optional ((x1, y1, z1), (x2, y2, z2)) in Angstrom

        self.btn_frame = tk.Frame(self.canvas, bg=bg)
        self.btn_frame.place(relx=1.0, rely=0.0, anchor="ne", x=-8, y=8)

        def toggle_labels():
            self.show_labels = not self.show_labels
            self.btn_labels.config(relief="sunken" if self.show_labels else "flat")
            self.request_draw(force=True)

        def toggle_numbers():
            self.show_numbers = not self.show_numbers
            self.btn_numbers.config(relief="sunken" if self.show_numbers else "flat")
            self.request_draw(force=True)

        fg = "#ffffff" if self.is_dark else "#000000"
        self.btn_labels = tk.Button(self.btn_frame, text="Labels", bg=bg, fg=fg, relief="flat", borderwidth=0, padx=7, pady=3, font=("TkDefaultFont",8), command=toggle_labels)
        self.btn_labels.pack(side=tk.LEFT, padx=2)
        
        self.btn_numbers = tk.Button(self.btn_frame, text="Numbers", bg=bg, fg=fg, relief="flat", borderwidth=0, padx=7, pady=3, font=("TkDefaultFont",8), command=toggle_numbers)
        self.btn_numbers.pack(side=tk.LEFT, padx=2)

        if self.show_publication_actions:
            self.btn_pub_studio = tk.Button(
                self.btn_frame,
                text="Pub Studio",
                bg=bg,
                fg=fg,
                relief="flat",
                borderwidth=0,
                padx=7,
                pady=3,
                font=("TkDefaultFont", 8),
                command=self.open_in_publication_studio,
            )
            self.btn_pub_studio.pack(side=tk.LEFT, padx=2)

            self.btn_cylview = tk.Button(
                self.btn_frame,
                text="CYLview",
                bg=bg,
                fg=fg,
                relief="flat",
                borderwidth=0,
                padx=7,
                pady=3,
                font=("TkDefaultFont", 8),
                command=self.open_in_cylview,
            )
            self.btn_cylview.pack(side=tk.LEFT, padx=2)

        self._prepare_geometry()
        self._bind_events()
        self.request_draw(force=True)

    def _prepare_geometry(self):
        self.coords = [(float(x), float(y), float(z)) for _, x, y, z in self.rows]
        if self._frame_lock is not None:
            cx, cy, cz, max_r = self._frame_lock
            max_r = max(1.0e-9, float(max_r))
            norm = [(x - cx, y - cy, z - cz) for x, y, z in self.coords]
        else:
            cx = sum(p[0] for p in self.coords) / max(1, len(self.coords))
            cy = sum(p[1] for p in self.coords) / max(1, len(self.coords))
            cz = sum(p[2] for p in self.coords) / max(1, len(self.coords))
            norm = [(x - cx, y - cy, z - cz) for x, y, z in self.coords]
            max_r = max((x * x + y * y + z * z) ** 0.5 for x, y, z in norm) if norm else 1.0
            max_r = max(1.0e-9, max_r)
        self._center = (cx, cy, cz)
        self.norm = [(x / max_r, y / max_r, z / max_r) for x, y, z in norm]

        self.extent = max_r
        self.hit_radius = {}
        self.project_scale = 1.0
        self.selected.intersection_update(range(len(self.rows)))
        self.selected_order = [i for i in self.selected_order if i in self.selected]
        self.elems = [str(sym).upper() for sym, *_ in self.rows]
        self.metals = {"LI", "NA", "K", "MG", "CA", "V", "CR", "MN", "FE", "CO", "NI", "CU", "ZN", "RU", "RH", "PD", "AG", "CD", "PT", "AU", "HG", "PB", "BI"}
        self.color = {
            "H": "#ffffff", "C": "#808080", "N": "#3050f8", "O": "#ff0d0d", "S": "#ffff30", "P": "#ff8000",
            "F": "#90e050", "CL": "#1ff01f", "BR": "#a62929", "I": "#940094", "FE": "#e06633", "MN": "#9c7ac7",
            "CO": "#f090a0", "NI": "#50d050", "CU": "#c88033", "ZN": "#7d80b0", "RU": "#248f8f", "RH": "#0a7d8c",
            "PD": "#006985", "AG": "#c0c0c0", "CD": "#ffd98f", "PT": "#d0d0e0", "AU": "#ffd123", "HG": "#b8b8d0",
        }
        from modules.molecular_style import COLORS
        self.color.update(COLORS)
        self.cov = {
            "H": 0.31, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "P": 1.07, "S": 1.05, "CL": 1.02, "BR": 1.20, "I": 1.39,
            "V": 1.22, "CR": 1.18, "MN": 1.17, "FE": 1.16, "CO": 1.11, "NI": 1.10, "CU": 1.12, "ZN": 1.18, "RU": 1.25,
            "RH": 1.25, "PD": 1.39, "AG": 1.45, "CD": 1.44, "PT": 1.36, "AU": 1.36, "HG": 1.32,
        }
        self.rad = {
            "H": 5.2, "C": 9.6, "N": 9.4, "O": 9.2, "F": 9.0, "P": 10.6, "S": 10.4, "CL": 10.2, "BR": 10.8, "I": 11.2,
            "MN": 11.2, "FE": 11.5, "CO": 11.3, "NI": 11.3, "CU": 11.5, "ZN": 11.3, "RU": 11.8, "RH": 11.8, "PD": 12.1,
            "AG": 12.1, "CD": 12.1, "PT": 12.3, "AU": 12.5, "HG": 12.3,
        }
        self.bonds = []
        self.bond_order = {}
        n_coords = len(self.coords)
        if self.custom_bonds is not None:
            c_bo = self.custom_bond_order or {}
            seen_e = set()
            for edge in self.custom_bonds:
                i, j = int(edge[0]), int(edge[1])
                if 0 <= i < n_coords and 0 <= j < n_coords and i != j:
                    e = (min(i, j), max(i, j))
                    if e not in seen_e:
                        seen_e.add(e)
                        self.bonds.append(e)
                        self.bond_order[e] = int(c_bo.get(e, c_bo.get((i, j), 1)))
        else:
            for i in range(n_coords):
                xi, yi, zi = self.coords[i]
                ei = self.elems[i]
                ri = self.cov.get(ei, 0.77)
                for j in range(i + 1, n_coords):
                    xj, yj, zj = self.coords[j]
                    ej = self.elems[j]
                    rj = self.cov.get(ej, 0.77)
                    d = ((xi - xj) ** 2 + (yi - yj) ** 2 + (zi - zj) ** 2) ** 0.5
                    if (ei in self.metals) and (ej in self.metals):
                        f, cap = 1.18, 3.00
                    elif (ei in self.metals) or (ej in self.metals):
                        f, cap = 1.22, 2.45
                    else:
                        f, cap = 1.13, 1.90
                    if ei == "H" or ej == "H":
                        f, cap = min(f, 1.08), min(cap, 1.25)
                    if 0.45 < d <= min(cap, f * (ri + rj)):
                        self.bonds.append((i, j))
                        bo = 1
                        if (ei not in self.metals and ej not in self.metals and ei != "H" and ej != "H"):
                            ref = max(0.8, (ri + rj))
                            ratio = d / ref
                            if ratio <= 0.80:
                                bo = 3
                            elif ratio <= 0.90:
                                bo = 2
                        self.bond_order[(i, j)] = bo

    def _bind_events(self):
        self.canvas.bind("<ButtonPress-3>", self._on_press)
        self.canvas.bind("<B3-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-3>", self._on_release)
        # macOS Control-click / two-button mice often arrive as Button-2.
        self.canvas.bind("<ButtonPress-2>", self._on_press)
        self.canvas.bind("<B2-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-2>", self._on_release)
        self.canvas.bind("<ButtonPress-1>", self._on_press, add="+")
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<Double-Button-3>",lambda _:self.reset_view())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<Configure>", lambda _e: self.request_draw(force=True))
        self.canvas.bind("<Visibility>", lambda _e: self.request_draw(force=True))
        self.canvas.bind("<Expose>", lambda _e: self.request_draw(force=True))

    def _project(self, p):
        x, y, z = p
        cyaw, syaw = math.cos(self.view["yaw"]), math.sin(self.view["yaw"])
        x1, z1 = x * cyaw + z * syaw, -x * syaw + z * cyaw
        cp, sp = math.cos(self.view["pitch"]), math.sin(self.view["pitch"])
        y2, z2 = y * cp - z1 * sp, y * sp + z1 * cp
        return x1, y2, z2

    def request_draw(self, force=False):
        now_ms = time.perf_counter() * 1000.0
        if force or (now_ms - self._draw_state["last_ms"] >= 16.0):
            self._draw_state["last_ms"] = now_ms
            self.draw()
            return
        if self._draw_state["scheduled"]:
            return
        self._draw_state["scheduled"] = True

        def _flush():
            self._draw_state["scheduled"] = False
            self._draw_state["last_ms"] = time.perf_counter() * 1000.0
            self.draw()

        self.canvas.after(8, _flush)

    def reset_view(self):
        self.view["yaw"] = 0.35
        self.view["pitch"] = 0.25
        self.view["zoom"] = 1.0
        self.request_draw(force=True)

    def lock_frame(self):
        cx, cy, cz = self._center
        self._frame_lock = (float(cx), float(cy), float(cz), max(1.0e-9, float(self.extent)))

    def unlock_frame(self):
        self._frame_lock = None

    def camera_basis(self):
        """Return orthonormal (cam_right, cam_up, cam_fwd) basis matching ``_project``."""
        yaw = float(self.view.get("yaw", 0.35))
        pitch = float(self.view.get("pitch", 0.25))
        cyaw, syaw = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cam_right = (cyaw, 0.0, syaw)
        cam_up = (sp * syaw, cp, -sp * cyaw)
        cam_fwd = (-cp * syaw, sp, cp * cyaw)
        return cam_right, cam_up, cam_fwd

    def angstroms_per_pixel(self) -> float:
        return float(self.extent) / max(1.0e-6, float(self.project_scale))

    def set_interaction_mode(self, mode: str):
        valid = ("orbit", "box_select", "move", "rotate_group", "stretch")
        if mode not in valid:
            return
        self.interaction_mode = mode
        cursor_map = {
            "orbit": "",
            "box_select": "crosshair",
            "move": "fleur",
            "rotate_group": "exchange",
            "stretch": "sb_h_double_arrow",
        }
        try:
            self.canvas.configure(cursor=cursor_map.get(mode, ""))
        except tk.TclError:
            pass
        self.request_draw(force=True)

    def hit_test_bond(self, x, y, max_dist: float = 10.0):
        best_e = None
        best_d = float(max_dist)
        for i, j in self.bonds:
            if i not in self.last or j not in self.last:
                continue
            x1, y1, _ = self.last[i]
            x2, y2, _ = self.last[j]
            vx, vy = x2 - x1, y2 - y1
            l2 = vx * vx + vy * vy
            if l2 < 1e-6:
                continue
            t = max(0.0, min(1.0, ((x - x1) * vx + (y - y1) * vy) / l2))
            px, py = x1 + t * vx, y1 + t * vy
            d = math.hypot(x - px, y - py)
            if d < best_d:
                best_d = d
                best_e = (i, j)
        return best_e

    def _atoms_in_rect(self, x0, y0, x1, y1):
        lx, rx = min(x0, x1), max(x0, x1)
        ty, by = min(y0, y1), max(y0, y1)
        return sorted(
            i for i, (sx, sy, _z) in self.last.items()
            if lx <= sx <= rx and ty <= sy <= by
        )

    def _draw_marquee_overlay(self):
        self.canvas.delete("marquee")
        if self._marquee_start is None or self._marquee_cur is None:
            return
        x0, y0 = self._marquee_start
        x1, y1 = self._marquee_cur
        col = "#06b6d4" if self.is_dark else "#0284c7"
        self.canvas.create_rectangle(
            x0, y0, x1, y1,
            outline=col, width=1.6, dash=(4, 3), tags="marquee",
        )
        for i in self._atoms_in_rect(x0, y0, x1, y1):
            if i not in self.last:
                continue
            sx, sy, _ = self.last[i]
            r = self.hit_radius.get(i, 10) + 4
            self.canvas.create_oval(
                sx - r, sy - r, sx + r, sy + r,
                outline=col, width=2.0, tags="marquee",
            )

    def export_scene_payload(self) -> dict:
        """Return geometry, bonds, exact ACV camera orientation, and selection."""
        return {
            "rows": list(self.rows),
            "bonds": list(self.bonds),
            "bond_order": dict(self.bond_order),
            "view": {
                "yaw": float(self.view.get("yaw", 0.35)),
                "pitch": float(self.view.get("pitch", 0.25)),
                "zoom": float(self.view.get("zoom", 1.0)),
            },
            "selected_order": list(self.selected_order),
            "source_title": self.source_title,
            "source_path": self.source_path,
        }

    def open_in_publication_studio(self) -> bool:
        """Send the current structure and exact ACV orientation to Publication Studio."""
        if not self.rows:
            return False
        try:
            top = self.canvas.winfo_toplevel()
            app = getattr(top, "_orca_app", None)
            opener = getattr(app, "open_in_publication_studio", None)
            if callable(opener):
                return bool(opener(self.export_scene_payload()))
        except Exception:
            pass
        return False

    def open_in_cylview(self) -> bool:
        """Launch external CYLview pre-rotated to match the current ACV view."""
        if not self.rows:
            return False
        from modules import cylview_bridge

        return cylview_bridge.launch_cylview(
            self.rows,
            yaw=float(self.view.get("yaw", 0.35)),
            pitch=float(self.view.get("pitch", 0.25)),
            title=self.source_title or "acv_structure",
            parent=self.canvas,
            on_fallback_studio=self.open_in_publication_studio,
        )

    def set_selected_indices(self, idxs):
        self.selected = {int(i) for i in idxs if 0 <= int(i) < len(self.rows)}
        self.selected_order = [i for i in self.selected_order if i in self.selected]
        for i in sorted(self.selected):
            if i not in self.selected_order:
                self.selected_order.append(i)
        if self.max_selection and len(self.selected_order) > int(self.max_selection):
            self.selected_order = self.selected_order[-int(self.max_selection):]
            self.selected = set(self.selected_order)
        self._emit_selection()
        self.request_draw(force=True)

    def get_selected_indices(self):
        return sorted(self.selected)

    def _emit_selection(self):
        if callable(self.on_selection_change):
            try:
                self.on_selection_change(self.get_selected_indices())
            except Exception:
                pass

    def _hit_test_atom(self, x, y):
        best_i, best_d = None, float('inf')
        front = -float('inf')
        for i, (sx, sy, z) in self.last.items():
            d2 = (sx - x) ** 2 + (sy - y) ** 2
            r = self.hit_radius.get(i, 10)
            if d2 <= r * r:
                surface = z * self.project_scale + (r * r - d2) ** .5
                if surface > front:
                    best_i, best_d, front = i, d2, surface
            elif front == -float('inf') and d2 < best_d and d2 <= max(10, r + 2) ** 2:
                best_i, best_d = i, d2
        return best_i

    def _on_double_click(self, ev):
        if not callable(self.on_atom_double_click):
            return
        idx = self._hit_test_atom(ev.x, ev.y)
        if idx is not None:
            self.selected.add(idx)
            if idx not in self.selected_order:
                self.selected_order.append(idx)
            self._emit_selection()
            self.request_draw(force=True)
            try:
                self.on_atom_double_click(idx, ev.x, ev.y)
            except Exception:
                pass

    def _on_click(self, ev):
        best_i = self._hit_test_atom(ev.x, ev.y)
        if best_i is None:
            self.selected.clear()
            self.selected_order = []
        else:
            if best_i in self.selected:
                self.selected.remove(best_i)
                self.selected_order = [i for i in self.selected_order if i != best_i]
            else:
                if self.max_selection and len(self.selected) >= int(self.max_selection):
                    return
                self.selected.add(best_i)
                self.selected_order = [i for i in self.selected_order if i != best_i] + [best_i]
                if not self.enable_editor_modes and len(self.selected_order) > 4:
                    self.selected_order = self.selected_order[-4:]
        self._emit_selection()
        self.request_draw(force=True)

    def _on_press(self, ev):
        self._press = (ev.x, ev.y)
        self._moved = False
        if not self.enable_editor_modes:
            self.view["last"] = (ev.x, ev.y)
            self._drag_kind = "orbit"
            return
        btn = int(getattr(ev, "num", 1) or 1)
        shift = bool(getattr(ev, "state", 0) & 0x0001)
        if btn == 3:
            self._drag_kind = "marquee"
            self._marquee_start = (ev.x, ev.y)
            self._marquee_cur = (ev.x, ev.y)
            self._marquee_shift = shift
            self.view["last"] = None
            return
        if btn == 2:
            self._drag_kind = "orbit"
            self.view["last"] = (ev.x, ev.y)
            return
        # Left button (btn == 1)
        if self.interaction_mode == "box_select":
            self._drag_kind = "marquee"
            self._marquee_start = (ev.x, ev.y)
            self._marquee_cur = (ev.x, ev.y)
            self._marquee_shift = shift
            self.view["last"] = None
        elif self.interaction_mode in ("move", "rotate_group", "stretch"):
            self._drag_kind = "edit"
            self._edit_press = (ev.x, ev.y, shift)
            self._edit_started = False
            self.view["last"] = None
        else:
            self._drag_kind = "orbit"
            self.view["last"] = (ev.x, ev.y)

    def _on_drag(self, ev):
        if not self.enable_editor_modes:
            if not self.view["last"]:
                return
            lx, ly = self.view["last"]
            if not self._moved and abs(ev.x - lx) + abs(ev.y - ly) < 4:
                return
            self._moved = True
            dx = (ev.x - lx) * 0.013
            dy = (ev.y - ly) * 0.013
            self.view["pitch"] += dy
            p = self.view["pitch"] % (2 * math.pi)
            if math.pi / 2 < p < 3 * math.pi / 2:
                self.view["yaw"] -= dx
            else:
                self.view["yaw"] += dx
            self.view["last"] = (ev.x, ev.y)
            self.request_draw(force=False)
            return

        kind = self._drag_kind
        if kind == "marquee":
            if self._marquee_start is None:
                return
            if not self._moved and abs(ev.x - self._press[0]) + abs(ev.y - self._press[1]) < 4:
                return
            self._moved = True
            self._marquee_cur = (ev.x, ev.y)
            self._draw_marquee_overlay()
            return

        if kind == "edit":
            if self._edit_press is None:
                return
            x0, y0, shift0 = self._edit_press
            if not self._moved and abs(ev.x - x0) + abs(ev.y - y0) < 4:
                return
            self._moved = True
            if not self._edit_started:
                self._edit_started = True
                self.lock_frame()
                if callable(self.on_interactive_drag_start):
                    self.on_interactive_drag_start(
                        self.interaction_mode,
                        {
                            "x": x0,
                            "y": y0,
                            "shift": shift0,
                            "hit_atom": self._hit_test_atom(x0, y0),
                            "hit_bond": self.hit_test_bond(x0, y0),
                        },
                    )
            if callable(self.on_interactive_drag_update):
                self.on_interactive_drag_update(
                    self.interaction_mode,
                    {
                        "dx": ev.x - x0,
                        "dy": ev.y - y0,
                        "x": ev.x,
                        "y": ev.y,
                        "shift": bool(getattr(ev, "state", 0) & 0x0001),
                    },
                )
            return

        # orbit
        if not self.view["last"]:
            return
        lx, ly = self.view["last"]
        if not self._moved and abs(ev.x - lx) + abs(ev.y - ly) < 4:
            return
        self._moved = True
        dx = (ev.x - lx) * 0.013
        dy = (ev.y - ly) * 0.013
        self.view["pitch"] += dy
        p = self.view["pitch"] % (2 * math.pi)
        if math.pi / 2 < p < 3 * math.pi / 2:
            self.view["yaw"] -= dx
        else:
            self.view["yaw"] += dx
        self.view["last"] = (ev.x, ev.y)
        self.request_draw(force=False)

    def _on_release(self, _ev):
        if not self.enable_editor_modes:
            pressed = self.view["last"] is not None
            self.view["last"] = None
            self._drag_kind = None
            if pressed and _ev.num == 1 and not self._moved and abs(_ev.x - self._press[0]) + abs(_ev.y - self._press[1]) < 4:
                self._on_click(_ev)
            else:
                self.request_draw(force=True)
            return

        kind = self._drag_kind
        self._drag_kind = None
        btn = int(getattr(_ev, "num", 1) or 1)
        if kind == "marquee":
            self.canvas.delete("marquee")
            ms = self._marquee_start
            self._marquee_start = None
            self._marquee_cur = None
            if self._moved and ms is not None:
                hits = self._atoms_in_rect(ms[0], ms[1], _ev.x, _ev.y)
                if self._marquee_shift:
                    for i in hits:
                        if i not in self.selected:
                            self.selected.add(i)
                            self.selected_order.append(i)
                else:
                    self.selected = set(hits)
                    self.selected_order = list(hits)
                self._emit_selection()
                self.request_draw(force=True)
            elif btn == 1 and not self._moved and abs(_ev.x - self._press[0]) + abs(_ev.y - self._press[1]) < 4:
                self._on_click(_ev)
            return

        if kind == "edit":
            started = self._edit_started
            self._edit_started = False
            self._edit_press = None
            if started:
                try:
                    self.unlock_frame()
                finally:
                    if callable(self.on_interactive_drag_end):
                        self.on_interactive_drag_end(self.interaction_mode)
            elif btn == 1 and not self._moved and abs(_ev.x - self._press[0]) + abs(_ev.y - self._press[1]) < 4:
                self._on_click(_ev)
            return

        pressed = self.view["last"] is not None
        self.view["last"] = None
        if pressed and btn == 1 and not self._moved and abs(_ev.x - self._press[0]) + abs(_ev.y - self._press[1]) < 4:
            self._on_click(_ev)
        else:
            self.request_draw(force=True)

    def _on_wheel(self, ev):
        num = getattr(ev, "num", None)
        if num == 4:
            zoom_in = True
        elif num == 5:
            zoom_in = False
        else:
            zoom_in = (getattr(ev, "delta", 0) or 0) > 0
        step = 1.12 if zoom_in else 0.89
        self.view["zoom"] = max(0.35, min(4.0, self.view["zoom"] * step))
        self.request_draw(force=True)

    def draw(self):
        from PIL import ImageTk
        from modules import molecular_style as style
        w,h = self.canvas.winfo_width(),self.canvas.winfo_height()
        self.canvas.delete("all")
        self.last.clear()
        self.hit_radius = {}
        if min(w,h)<3 or not self.norm:
            self._img_ref = None
            if not self.norm and self.empty_hint and w >= 100 and h >= 60:
                self.canvas.create_text(
                    w * 0.5, h * 0.5,
                    text=self.empty_hint,
                    fill=self.hint,
                    justify="center",
                    font=("TkDefaultFont", 10),
                )
            return
        zoom = self.view["zoom"]
        sc = min(w,h)*.395*zoom
        # Camera-space radii follow the same scale as projected coordinates.
        unit = min(sc/max(.95,self.extent),min(w,h)*.38*zoom)
        radius = max(3.2,min(.30*unit,38*zoom))
        self.project_scale = sc
        depth,atoms = [],[]
        for i,p in enumerate(self.norm):
            x,y,z = self._project(p)
            sx,sy = w*.5+x*sc,h*.5-y*sc
            self.last[i] = (sx,sy,z)
            depth.append((z,i))
            el = self.elems[i]
            r = radius*(.65 if el=="H" else self.rad.get(el,10.5)/9.6)
            self.hit_radius[i] = r
            col = style.rgb(self.color.get(el,"#ba95de"))
            atoms.append((sx,sy,z*sc,r,*col))
        depth.sort()
        edges = [(i,j,self.bond_order.get((i,j),1)) for i,j in self.bonds]
        image = style.molecule(self.canvas,atoms,edges,max(1.1,radius*.365),self.view["last"] is not None)
        self._img_ref = ImageTk.PhotoImage(image,master=self.canvas)
        self.canvas.create_image(0,0,image=self._img_ref,anchor="nw")
        if getattr(self, "show_ghost", False) and self.ghost_norm:
            gcol = getattr(self, "ghost_color", "#06b6d4")
            gpts = []
            for gp in self.ghost_norm:
                gx, gy, _gz = self._project(gp)
                gpts.append((w * 0.5 + gx * sc, h * 0.5 - gy * sc))
            for gi, gj in (self.ghost_bonds or ()):
                if 0 <= gi < len(gpts) and 0 <= gj < len(gpts):
                    self.canvas.create_line(
                        gpts[gi][0], gpts[gi][1], gpts[gj][0], gpts[gj][1],
                        fill=gcol, width=1.8, dash=(4, 2),
                    )
            gr = max(2.2, min(4.5, radius * 0.28))
            for gx, gy in gpts:
                self.canvas.create_oval(gx - gr, gy - gr, gx + gr, gy + gr, outline=gcol, fill="", width=1.3)
        if getattr(self, "show_clashes", False) and self.clashes:
            for item in self.clashes:
                ci, cj, cdist = int(item[0]), int(item[1]), float(item[2])
                if ci in self.last and cj in self.last:
                    x1, y1, _ = self.last[ci]
                    x2, y2, _ = self.last[cj]
                    self.canvas.create_line(
                        x1, y1, x2, y2,
                        fill="#ef4444", width=2.5, dash=(4, 3),
                    )
                    mx, my = (x1 + x2) * 0.5, (y1 + y2) * 0.5
                    lbl = f"{cdist:.2f} Å!"
                    self.canvas.create_rectangle(
                        mx - 24, my - 8, mx + 24, my + 8,
                        fill="#7f1d1d" if self.is_dark else "#fee2e2",
                        outline="#ef4444", width=1,
                    )
                    self.canvas.create_text(
                        mx, my, text=lbl,
                        fill="#fecaca" if self.is_dark else "#b91c1c",
                        font=("TkDefaultFont", 7, "bold"),
                    )
        for i in self.selected:
            if i not in self.last:
                continue
            x,y,_ = self.last[i]
            r = self.hit_radius[i]+3
            self.canvas.create_oval(x-r,y-r,x+r,y+r,outline="#16cbb4" if self.is_dark else "#00897e",width=2)
        if self.drag_axis_3d is not None:
            cx, cy, cz = self._center
            ex_r = max(1e-9, self.extent)
            p_a, p_b = self.drag_axis_3d
            ax1, ay1, _ = self._project(((p_a[0] - cx) / ex_r, (p_a[1] - cy) / ex_r, (p_a[2] - cz) / ex_r))
            ax2, ay2, _ = self._project(((p_b[0] - cx) / ex_r, (p_b[1] - cy) / ex_r, (p_b[2] - cz) / ex_r))
            self.canvas.create_line(
                w * 0.5 + ax1 * sc, h * 0.5 - ay1 * sc,
                w * 0.5 + ax2 * sc, h * 0.5 - ay2 * sc,
                fill="#f59e0b" if self.is_dark else "#d97706",
                width=2.2, dash=(5, 3),
            )
        if self.drag_pivot_3d is not None:
            cx, cy, cz = self._center
            ex_r = max(1e-9, self.extent)
            pv = self.drag_pivot_3d
            px, py, _ = self._project(((pv[0] - cx) / ex_r, (pv[1] - cy) / ex_r, (pv[2] - cz) / ex_r))
            spx, spy = w * 0.5 + px * sc, h * 0.5 - py * sc
            pcol = "#f59e0b" if self.is_dark else "#d97706"
            self.canvas.create_oval(spx - 6, spy - 6, spx + 6, spy + 6, outline=pcol, width=2)
            self.canvas.create_line(spx - 9, spy, spx + 9, spy, fill=pcol, width=1.5)
            self.canvas.create_line(spx, spy - 9, spx, spy + 9, fill=pcol, width=1.5)
        if self.drag_hud_text:
            hud_bg = "#1e293b" if self.is_dark else "#f1f5f9"
            hud_fg = "#f8fafc" if self.is_dark else "#0f172a"
            hud_edge = "#06b6d4" if self.is_dark else "#0284c7"
            tid = self.canvas.create_text(
                16, 56, anchor="w", text=self.drag_hud_text,
                fill=hud_fg, font=("TkDefaultFont", 8, "bold"),
            )
            bb = self.canvas.bbox(tid)
            if bb:
                rect_id = self.canvas.create_rectangle(
                    bb[0] - 6, bb[1] - 3, bb[2] + 6, bb[3] + 3,
                    fill=hud_bg, outline=hud_edge, width=1.2,
                )
                self.canvas.tag_lower(rect_id, tid)
        if getattr(self, "show_vectors", False) and self.vectors and len(self.vectors) == len(self.norm):
            vscale = float(getattr(self, "vector_scale", 1.0)) / max(1e-9, self.extent)
            vcol = getattr(self, "vector_color", "#f97316")
            for _z, i in depth:
                dx, dy, dz = self.vectors[i]
                if dx * dx + dy * dy + dz * dz < 1e-6:
                    continue
                px, py, pz = self.norm[i]
                tx, ty, _ = self._project((px + dx * vscale, py + dy * vscale, pz + dz * vscale))
                sx, sy, _ = self.last[i]
                ex, ey = w * 0.5 + tx * sc, h * 0.5 - ty * sc
                if (ex - sx) ** 2 + (ey - sy) ** 2 >= 9.0:
                    self.canvas.create_line(
                        sx, sy, ex, ey,
                        fill=vcol, width=2.2, arrow=tk.LAST, arrowshape=(8, 10, 4),
                    )
        if w>=345 and h>=170:
            if self.enable_editor_modes:
                hints = {
                    "orbit": "Mode: Orbit  ·  Left-drag: rotate  ·  Right-drag: box-select  ·  Scroll: zoom  ·  Click: select",
                    "box_select": "Mode: Box Select  ·  Drag: box-select (Shift adds)  ·  Middle-drag: orbit  ·  Scroll: zoom",
                    "move": "Mode: Move Group  ·  Left-drag: move  ·  Shift+drag: depth  ·  Right-drag: box-select",
                    "rotate_group": "Mode: Rotate Group  ·  Left-drag: rotate  ·  Shift+drag: twist bond  ·  Right-drag: box-select",
                    "stretch": "Mode: Stretch Bond  ·  Left-drag: stretch/compress bond or group  ·  Right-drag: box-select",
                }
                hint_txt = hints.get(self.interaction_mode, hints["orbit"])
            else:
                hint_txt = "Drag to rotate   ·   Scroll to zoom   ·   Click to select"
            self.canvas.create_text(10,h-10,anchor="sw",fill=self.hint,
                                    font=("TkDefaultFont",8),text=hint_txt)

        if getattr(self, "show_labels", False) or getattr(self, "show_numbers", False):
            for _z, i in depth:
                sx, sy, _ = self.last[i]
                text = ""
                if self.show_labels:
                    text += self.elems[i]
                if self.show_numbers:
                    text += str(i + 1)
                
                outline_color = "#ffffff" if not self.is_dark else "#0b1220"
                text_color = "#000000" if not self.is_dark else "#ffffff"
                
                self.canvas.create_text(sx-1, sy-1, text=text, fill=outline_color)
                self.canvas.create_text(sx+1, sy-1, text=text, fill=outline_color)
                self.canvas.create_text(sx-1, sy+1, text=text, fill=outline_color)
                self.canvas.create_text(sx+1, sy+1, text=text, fill=outline_color)
                self.canvas.create_text(sx, sy, text=text, fill=text_color)

        if len(self.selected_order) == 2:
            i, j = self.selected_order
            x1, y1, z1 = self.coords[i]
            x2, y2, z2 = self.coords[j]
            dist = ((x2 - x1)**2 + (y2 - y1)**2 + (z2 - z1)**2)**0.5
            self.canvas.create_text(8, 28, anchor="nw", fill=self.hint,  text=f"Distance: {dist:.3f} Å")
        elif len(self.selected_order) == 3:
            import math
            i, j, k = self.selected_order
            x1, y1, z1 = self.coords[i]
            x2, y2, z2 = self.coords[j]
            x3, y3, z3 = self.coords[k]
            v1 = (x1 - x2, y1 - y2, z1 - z2)
            v2 = (x3 - x2, y3 - y2, z3 - z2)
            L1 = (v1[0]**2 + v1[1]**2 + v1[2]**2)**0.5
            L2 = (v2[0]**2 + v2[1]**2 + v2[2]**2)**0.5
            if L1 > 0 and L2 > 0:
                dot_val = v1[0]*v2[0] + v1[1]*v2[1] + v1[2]*v2[2]
                dot_val = max(-1.0, min(1.0, dot_val / (L1 * L2)))
                angle = math.degrees(math.acos(dot_val))
                self.canvas.create_text(8, 28, anchor="nw", fill=self.hint,  text=f"Angle: {angle:.2f}°")
        elif len(self.selected_order) == 4:
            import math
            i, j, k, l = self.selected_order
            p1, p2, p3, p4 = self.coords[i], self.coords[j], self.coords[k], self.coords[l]
            b1 = (p2[0]-p1[0], p2[1]-p1[1], p2[2]-p1[2])
            b2 = (p3[0]-p2[0], p3[1]-p2[1], p3[2]-p2[2])
            b3 = (p4[0]-p3[0], p4[1]-p3[1], p4[2]-p3[2])
            
            def cross(a, b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
            def dot(a, b): return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]
            def norm(a): return (a[0]**2 + a[1]**2 + a[2]**2)**0.5
            
            n1 = cross(b1, b2)
            n2 = cross(b2, b3)
            n1_L = norm(n1)
            n2_L = norm(n2)
            if n1_L > 0 and n2_L > 0:
                n1 = (n1[0]/n1_L, n1[1]/n1_L, n1[2]/n1_L)
                n2 = (n2[0]/n2_L, n2[1]/n2_L, n2[2]/n2_L)
                b2_norm = norm(b2)
                b2_unit = (b2[0]/b2_norm, b2[1]/b2_norm, b2[2]/b2_norm)
                m1 = cross(n1, b2_unit)
                x = dot(n1, n2)
                y = dot(m1, n2)
                dih = math.degrees(math.atan2(y, x))
                self.canvas.create_text(8, 28, anchor="nw", fill=self.hint,  text=f"Dihedral: {dih:.2f}°")
        elif len(self.selected_order) > 4:
            self.canvas.create_text(8, 28, anchor="nw", fill=self.hint, text=f"Selected: {len(self.selected)} atoms")
