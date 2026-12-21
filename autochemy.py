"""
AutoChemy — modular software for computational chemistry workflows.

Windows: double-click "Start AutoChemy.bat" to run.
"""

import tkinter as tk
from tkinter import ttk
import json
import os
import sys
import math
import traceback

# Add modules to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules import app_theme
from modules.base_module import BaseModule
from modules.software_manager import SoftwarePathDialog


class ModernSwitch(tk.Canvas):
    def __init__(self, parent, width=44, height=24, bg_off="#cbd5e1", bg_on="#22c55e",
                 fg="#ffffff", command=None, default_state=False, *args, **kwargs):
        try:
            bg_col = ttk.Style().lookup("TFrame", "background")
            if not bg_col:
                bg_col = "#f5f5f5"
        except Exception:
            bg_col = "#f5f5f5"
        super().__init__(parent, width=width, height=height, highlightthickness=0, bg=bg_col, *args, **kwargs)
        self.command = command
        self.bg_off = bg_off
        self.bg_on = bg_on
        self.fg = fg
        self.is_on = bool(default_state)
        self.width = width
        self.height = height
        self.radius = height // 2
        self._draw()
        self.bind("<Button-1>", self.toggle)

    def _rounded(self, x1, y1, x2, y2, r):
        return [
            x1+r, y1, x1+r, y1, x2-r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y1+r,
            x2, y2-r, x2, y2-r, x2, y2, x2-r, y2, x2-r, y2, x1+r, y2, x1+r, y2,
            x1, y2, x1, y2-r, x1, y2-r, x1, y1+r, x1, y1+r, x1, y1
        ]

    def _draw(self):
        self.delete("all")
        bg = self.bg_on if self.is_on else self.bg_off
        self.create_polygon(self._rounded(0, 0, self.width, self.height, self.radius), fill=bg, smooth=True, outline="")
        x = self.width - self.height + 2 if self.is_on else 2
        self.create_oval(x, 2, x + self.height - 4, self.height - 4, fill=self.fg, outline="")

    def toggle(self, _event=None):
        self.is_on = not self.is_on
        self._draw()
        if self.command:
            self.command()

    def set_state(self, state: bool):
        s = bool(state)
        if self.is_on != s:
            self.is_on = s
            self._draw()


class PeriodicPlaceholderModule(BaseModule):
    """Temporary placeholder for the future Periodic workspace."""

    def get_name(self) -> str:
        return "Periodic"

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame)
        card = ttk.Frame(self.main_frame)
        card.pack(expand=True)
        ttk.Label(card, text="Periodic").pack(pady=(24, 8))
        ttk.Label(
            card,
            text="Periodic tools will be added here later.",
            
        ).pack(pady=(0, 24))


class JobManagerPlaceholderModule(BaseModule):
    """Temporary placeholder for the future Job Manager workspace."""

    def get_name(self) -> str:
        return "Job Manager"

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame)
        card = ttk.Frame(self.main_frame)
        card.pack(expand=True)
        ttk.Label(card, text="Job Manager").pack(pady=(24, 8))
        ttk.Label(
            card,
            text="Job management tools will be added here later.",
            
        ).pack(pady=(0, 24))



class ORCASoftwareSuite:
    """Main application shell for AutoChemy."""

    SESSION_VERSION = 1
    SESSION_AUTOSAVE_MS = 15000
    SESSION_FILENAME = os.path.join("AutoChemy_User_Data", ".orca_last_session.json")
    MOLECULAR_MODULE_NAMES = (
        "Input Creator",
        "Molecule Editor",
        "Output Viewer",
        "Orbitals",
        "Excited State",
        "PES Plot",
        "Publication Studio",
        "DIA",
        "Orbital Creator",
        "ML",
        "xtb & Conformational Analysis",
    )

    def __init__(self, root):
        """Initialize the main application."""
        self.root = root
        root._orca_app = self
        self.root.title("AutoChemy")
        sw = max(900, self.root.winfo_screenwidth())
        sh = max(500, self.root.winfo_screenheight())
        w = min(1680, max(900, sw - 40))
        h = min(960, max(500, sh - 80))
        self.root.geometry(f"{w}x{h}")
        self.root.minsize(900, 500)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.theme_mode = "light"
        self.editor_font_pt = 12
        self.beginner_mode = True
        app_theme.configure_default_fonts(self.root)
        self.style = ttk.Style()
        self._dark_mode_var = None
        self._beginner_mode_var = None
        self._session_autosave_job = None
        self._is_closing = False
        self._save_session_enabled = True
        self._current_module_name = None
        self._pending_module_sessions = {}
        self._sidebar_mode = "top"
        self._last_molecular_module_name = None
        self._session_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), self.SESSION_FILENAME)

        self._configure_style()

        self.modules = {}
        self.current_module = None

        self._create_ui()
        self._install_ssh_integration()
        self._load_modules()
        startup_module = self._restore_app_session()

        if self.modules:
            first_module = list(self.modules.keys())[0]
            target_module = startup_module if startup_module in self.modules else first_module
            self._switch_module(target_module)
        self._broadcast_theme()
        self._schedule_session_autosave()

    def _configure_style(self):
        p = app_theme.configure_ttk_style(self.style, self.theme_mode)
        self._palette = p
        self.root.configure(bg=p["bg_root"])

    def _create_ui(self):
        top_bar = ttk.Frame(self.root)
        top_bar.pack(fill=tk.X, padx=10, pady=(8, 4))
        top_inner = ttk.Frame(top_bar)
        top_inner.pack(fill=tk.X, expand=True)
        self._ssh_btn = ttk.Button(
            top_inner,
            text="SSH / Remote",
            command=self._open_ssh_settings,
        )
        self._ssh_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._remote_files_btn = ttk.Button(
            top_inner,
            text="Remote Files",
            command=self._open_remote_file_browser,
        )
        self._remote_files_btn.pack(side=tk.LEFT, padx=(0, 8))
        self._ssh_status_var = tk.StringVar(value="Passwordless SSH: Checking...")
        self._ssh_status_lbl = tk.Label(
            top_inner,
            textvariable=self._ssh_status_var,
            font=(app_theme.DEFAULT_FONT_FAMILY, 9),
            bg=self._palette.get("bg_root", "#f5f5f5"),
            fg="#64748b",
        )
        self._ssh_status_lbl.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Frame(top_inner).pack(side=tk.LEFT, expand=True)
        self._beginner_mode_var = tk.BooleanVar(value=self.beginner_mode)
        ttk.Label(top_inner, text="Beginner").pack(side=tk.RIGHT, padx=(0, 4))
        self._beginner_mode_switch = ModernSwitch(
            top_inner,
            bg_off="#0b5cab",
            bg_on="#16a34a",
            default_state=self.beginner_mode,
            command=self._on_beginner_mode_toggle,
        )
        self._beginner_mode_switch.pack(side=tk.RIGHT, padx=(0, 12))
        ttk.Label(top_inner, text="Experienced").pack(side=tk.RIGHT, padx=(4, 0))
        self._dark_mode_var = tk.BooleanVar(value=(self.theme_mode == "dark"))
        ttk.Label(top_inner, text="Dark").pack(side=tk.RIGHT, padx=(0, 4))
        self._dark_mode_switch = ModernSwitch(
            top_inner,
            bg_off="#cbd5e1",
            bg_on="#1f2937",
            default_state=(self.theme_mode == "dark"),
            command=self._on_dark_mode_toggle,
        )
        self._dark_mode_switch.pack(side=tk.RIGHT, padx=(0, 12))
        ttk.Label(top_inner, text="Light").pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=(0, 4))

        main_container = ttk.Frame(self.root)
        main_container.pack(fill=tk.BOTH, expand=True)

        self.sidebar = ttk.Frame(main_container, width=220)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y, padx=6, pady=6)
        self.sidebar.pack_propagate(False)

        # user_name = ""
        # user_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "AutoChemy_User_Data", "user_name.txt")
        # if os.path.exists(user_file):
        #     try:
        #         with open(user_file, "r") as f:
        #             user_name = f.read().strip()
        #     except Exception:
        #         pass
        # else:
        #     from tkinter import simpledialog
        #     # Only ask if we are actually rendering the main window to avoid breaking automated tests if any
        #     name = simpledialog.askstring("Welcome to AutoChemy", "Please enter your name (optional):", parent=self.root)
        #     if name:
        #         user_name = name.strip()
        #         try:
        #             os.makedirs(os.path.dirname(user_file), exist_ok=True)
        #             with open(user_file, "w") as f:
        #                 f.write(user_name)
        #         except Exception:
        #             pass
        # self.header_text_base = f"{user_name}'s Auto" if user_name else "Auto"
        self.header_text_base = "Auto"
        self._sidebar_logo_cache = None
        self.sidebar_header = tk.Canvas(self.sidebar, height=118, highlightthickness=0, bd=0)
        self.sidebar_header.pack(fill=tk.X, pady=(0, 8), padx=4)
        self.sidebar_header.bind("<Configure>", lambda e: self._draw_sidebar_header())

        self._sidebar_top_frame = ttk.Frame(self.sidebar)
        self._sidebar_top_frame.pack(fill=tk.X, padx=4)

        self._sidebar_group_frame = ttk.Frame(self.sidebar)
        self._sidebar_group_header = ttk.Frame(self._sidebar_group_frame)
        self._sidebar_group_header.pack(fill=tk.X, pady=(8, 4))
        self._sidebar_back_button = ttk.Button(
            self._sidebar_group_header,
            text="Back",
            command=self._show_top_sidebar,
            style="Sidebar.TButton",
            width=10,
        )
        self._sidebar_back_button.pack(side=tk.LEFT)
        self._sidebar_group_title = ttk.Label(self._sidebar_group_header, text="")
        self._sidebar_group_title.pack(side=tk.LEFT, padx=(8, 0))

        self._sidebar_group_body = ttk.Frame(self._sidebar_group_frame)
        self._sidebar_group_body.pack(fill=tk.BOTH, expand=True)
        self._molecular_buttons_frame = ttk.Frame(self._sidebar_group_body)
        self._molecular_buttons_frame.pack(fill=tk.BOTH, expand=True)
        self._periodic_placeholder_frame = ttk.Frame(self._sidebar_group_body)
        ttk.Label(
            self._periodic_placeholder_frame,
            text="Structure Generator\n\nOpen a structure to use the embedded ASE GUI.",
            wraplength=180,
            justify=tk.CENTER,
        ).pack(expand=True, fill=tk.BOTH, padx=12, pady=12)

        self.module_container = ttk.Frame(main_container)
        self.module_container.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)

        self._create_menu_bar()

    def _create_menu_bar(self):
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)

        self._file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=self._file_menu)
        self._file_menu.add_command(label="Forget Last Session", command=self._forget_last_session)
        self._file_menu.add_separator()
        self._file_menu.add_command(label="Exit", command=self._on_close)
        self._view_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="View", menu=self._view_menu)
        self._view_menu.add_command(label="Dark theme", command=lambda: self._set_theme("dark"))
        self._view_menu.add_command(label="Light theme", command=lambda: self._set_theme("light"))

        self._modules_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Modules", menu=self._modules_menu)

        self._paths_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Paths", menu=self._paths_menu)
        self._paths_menu.add_command(label="Manage Software Paths...", command=self._manage_paths)
        self._paths_menu.add_command(label="Passwordless SSH & Remote Files...", command=self._open_ssh_settings)

        self._help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Help", menu=self._help_menu)
        self._help_menu.add_command(label="About", command=self._show_about)

        self._style_all_menus()

    def _style_all_menus(self):
        menus = [self._file_menu, self._view_menu, self._modules_menu, self._paths_menu, self._help_menu]
        p = self._palette
        if self.theme_mode == "dark":
            for m in menus:
                app_theme.style_menubar_dark(m, p)
        else:
            for m in menus:
                try:
                    m.configure(
                        bg="#f5f5f5",
                        fg="#1a1a1a",
                        activebackground="#0b5cab",
                        activeforeground="#ffffff",
                    )
                except tk.TclError:
                    pass

    def _clear_frame_children(self, frame):
        for child in frame.winfo_children():
            child.destroy()

    def _set_sidebar_mode(self, mode: str):
        mode = mode if mode in {"top", "molecular", "periodic"} else "top"
        self._sidebar_mode = mode

        if mode == "top":
            self._sidebar_group_frame.pack_forget()
            return

        self._sidebar_group_title.config(text="Molecular" if mode == "molecular" else "Periodic")
        self._sidebar_group_frame.pack(fill=tk.BOTH, expand=True, padx=4, pady=(6, 0))

        if mode == "molecular":
            self._periodic_placeholder_frame.pack_forget()
            if not self._molecular_buttons_frame.winfo_ismapped():
                self._molecular_buttons_frame.pack(fill=tk.BOTH, expand=True)
        elif mode == "periodic":
            self._molecular_buttons_frame.pack_forget()
            if not self._periodic_placeholder_frame.winfo_ismapped():
                self._periodic_placeholder_frame.pack(fill=tk.BOTH, expand=True)

    def _show_top_sidebar(self):
        self._set_sidebar_mode("top")

    def _show_molecular_sidebar(self):
        self._set_sidebar_mode("molecular")
        if self._last_molecular_module_name in self.modules:
            if self._current_module_name != self._last_molecular_module_name:
                self._switch_module(self._last_molecular_module_name)
            return
        if self._current_module_name not in self.MOLECULAR_MODULE_NAMES:
            for module_name in self.MOLECULAR_MODULE_NAMES:
                if module_name in self.modules:
                    self._switch_module(module_name)
                    return

    def _show_periodic_sidebar(self):
        self._set_sidebar_mode("periodic")
        if "Periodic" in self.modules and self._current_module_name != "Periodic":
            self._switch_module("Periodic")

    def _show_job_manager_sidebar(self):
        self._set_sidebar_mode("top")
        if "Job Manager" in self.modules and self._current_module_name != "Job Manager":
            self._switch_module("Job Manager")

    def _build_sidebar_navigation(self):
        self._clear_frame_children(self._sidebar_top_frame)
        self._clear_frame_children(self._molecular_buttons_frame)

        molecular_btn = ttk.Button(
            self._sidebar_top_frame,
            text="Molecular",
            command=self._show_molecular_sidebar,
            style="Sidebar.TButton",
        )
        molecular_btn.pack(fill=tk.X, pady=(0, 3))

        periodic_btn = ttk.Button(
            self._sidebar_top_frame,
            text="Periodic",
            command=self._show_periodic_sidebar,
            style="Sidebar.TButton",
        )
        periodic_btn.pack(fill=tk.X, pady=3)

        job_manager_btn = ttk.Button(
            self._sidebar_top_frame,
            text="Job Manager",
            command=self._show_job_manager_sidebar,
            style="Sidebar.TButton",
        )
        job_manager_btn.pack(fill=tk.X, pady=3)

        about_btn = ttk.Button(
            self._sidebar_top_frame,
            text="About us",
            command=lambda: self._switch_module("About us"),
            style="Sidebar.TButton",
        )
        about_btn.pack(fill=tk.X, pady=(3, 0))

        for module_name in self.MOLECULAR_MODULE_NAMES:
            module = self.modules.get(module_name)
            if not module:
                continue
            btn = ttk.Button(
                self._molecular_buttons_frame,
                text=module_name,
                command=lambda name=module_name: self._switch_module(name),
                style="Sidebar.TButton",
            )
            btn.pack(fill=tk.X, pady=3)

    def _on_dark_mode_toggle(self):
        if hasattr(self, "_dark_mode_switch"):
            self._dark_mode_var.set(bool(self._dark_mode_switch.is_on))
        self._set_theme("dark" if self._dark_mode_var.get() else "light")

    def _on_beginner_mode_toggle(self):
        if hasattr(self, "_beginner_mode_switch"):
            self._beginner_mode_var.set(bool(self._beginner_mode_switch.is_on))
        self.beginner_mode = bool(self._beginner_mode_var.get())
        self._broadcast_theme()



    def _sync_dark_mode_toggle(self):
        if self._dark_mode_var is not None:
            self._dark_mode_var.set(self.theme_mode == "dark")
        if hasattr(self, "_dark_mode_switch"):
            self._dark_mode_switch.set_state(self.theme_mode == "dark")

    def _set_theme(self, mode: str):
        self.theme_mode = mode if mode in app_theme.PALETTES else "light"
        self._configure_style()
        self._style_all_menus()
        self._sync_dark_mode_toggle()
        self._broadcast_theme()

    def _manage_paths(self):
        SoftwarePathDialog(self.root)

    def _install_ssh_integration(self):
        try:
            from modules.ssh_file_dialogs import install_filedialog_hook
            install_filedialog_hook(root=self.root, status_cb=self._on_ssh_transfer_status)
        except Exception:
            pass
        self._refresh_ssh_topbar()

    def _refresh_ssh_topbar(self):
        try:
            from modules import ssh_key_manager as skm
            store = skm.get_ssh_store()
            hosts = store.all_hosts()
            n_hosts = len(hosts)
            n_verified = sum(1 for h in hosts if h.passwordless_verified)
            has_keys = bool(skm.discover_local_ssh_keys())
            if n_hosts > 0:
                if n_verified > 0:
                    label = f"● SSH: {n_hosts} host{'s' if n_hosts != 1 else ''} ({n_verified} passwordless)"
                    col = "#16a34a" if self.theme_mode == "light" else "#4ade80"
                elif has_keys:
                    label = f"● SSH: {n_hosts} host{'s' if n_hosts != 1 else ''} (key ready)"
                    col = "#0284c7" if self.theme_mode == "light" else "#38bdf8"
                else:
                    label = f"○ SSH: {n_hosts} host{'s' if n_hosts != 1 else ''} (setup key)"
                    col = "#b45309" if self.theme_mode == "light" else "#fbbf24"
                btn_state = tk.NORMAL
            else:
                label = "Passwordless SSH: Not set up"
                col = "#64748b" if self.theme_mode == "light" else "#94a3b8"
                btn_state = tk.DISABLED
            if hasattr(self, "_ssh_status_var"):
                self._ssh_status_var.set(label)
            if hasattr(self, "_ssh_status_lbl"):
                self._ssh_status_lbl.configure(
                    bg=self._palette.get("bg_root", "#f5f5f5"),
                    fg=col,
                )
            if hasattr(self, "_remote_files_btn"):
                self._remote_files_btn.configure(state=btn_state)
        except Exception:
            pass

    def _on_ssh_transfer_status(self, msg: str):
        def _apply():
            if self._is_closing:
                return
            try:
                if hasattr(self, "_ssh_status_var"):
                    self._ssh_status_var.set(msg[:80])
                self.root.after(6000, self._refresh_ssh_topbar)
            except Exception:
                pass
        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    def _open_ssh_settings(self):
        try:
            from modules.ssh_file_dialogs import SSHSetupDialog
            SSHSetupDialog(self.root, on_changed=self._refresh_ssh_topbar)
        except Exception as exc:
            from tkinter import messagebox
            messagebox.showerror("SSH Settings", f"Could not open SSH settings:\n{exc}", parent=self.root)

    def _open_remote_file_browser(self):
        try:
            existing = getattr(self, "_remote_browser_dlg", None)
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                        return
                except Exception:
                    pass
            from modules import ssh_key_manager as skm
            from modules.ssh_file_dialogs import SmartFileDialog
            hosts = skm.get_ssh_store().all_hosts()
            if not hosts:
                self._open_ssh_settings()
                return
            pool = skm.get_ssh_pool()
            initial_host = hosts[0].name
            for h in hosts:
                if pool.is_connected(h.name):
                    initial_host = h.name
                    break
            else:
                for h in hosts:
                    if h.passwordless_verified:
                        initial_host = h.name
                        break
            self._remote_browser_dlg = SmartFileDialog(
                self.root,
                mode="browse",
                title="Remote Files (SSH)",
                initial_host=initial_host,
            )
        except Exception as exc:
            from tkinter import messagebox
            messagebox.showerror("Remote Files", f"Could not open remote file browser:\n{exc}", parent=self.root)

    def _broadcast_theme(self):
        ctx = app_theme.build_context(self.theme_mode, self.editor_font_pt)
        ctx["beginner_mode"] = self.beginner_mode
        self._draw_sidebar_header()
        self._refresh_ssh_topbar()
        for mod in self.modules.values():
            fn = getattr(mod, "apply_app_theme", None)
            if callable(fn):
                try:
                    fn(ctx)
                except Exception:
                    pass

    def _draw_sidebar_header(self):
        try:
            self.sidebar_header.delete("all")
            bg_col = self._palette.get("bg_sidebar", self._palette["bg_sidebar_header"])
            self.sidebar_header.configure(bg=bg_col)
            w = max(208, self.sidebar_header.winfo_width())

            logo_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "modules",
                "data",
                "autochemy_logo.png",
            )
            if os.path.isfile(logo_path):
                target_w = max(140, min(208, w - 6))
                cached = getattr(self, "_sidebar_logo_cache", None)
                photo = None
                if cached and cached[0] == target_w:
                    photo = cached[1]
                else:
                    try:
                        from PIL import Image, ImageTk
                        im = Image.open(logo_path).convert("RGBA")
                        iw, ih = im.size
                        target_h = max(48, int(round(ih * (target_w / float(iw)))))
                        resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
                        im = im.resize((target_w, target_h), resample)
                        photo = ImageTk.PhotoImage(im, master=self.sidebar_header)
                        self._sidebar_logo_cache = (target_w, photo, target_h)
                    except Exception:
                        try:
                            raw = tk.PhotoImage(file=logo_path, master=self.sidebar_header)
                            sub = max(1, raw.width() // target_w)
                            photo = raw.subsample(sub, sub) if sub > 1 else raw
                            self._sidebar_logo_cache = (target_w, photo, photo.height())
                        except Exception:
                            photo = None

                if photo is not None:
                    h = photo.height() + 4
                    if int(self.sidebar_header.cget("height")) != h:
                        self.sidebar_header.configure(height=h)
                    self._sidebar_logo_img = photo
                    self.sidebar_header.create_image(w / 2.0, h / 2.0, image=photo, anchor="center")
                    return

            # Text fallback if logo asset could not be loaded
            if int(self.sidebar_header.cget("height")) != 40:
                self.sidebar_header.configure(height=40)
            self.sidebar_header.configure(bg=self._palette["bg_sidebar_header"])
            fg_col = self._palette.get("fg_sidebar_header", "#1a1c23")
            ui_font = app_theme.DEFAULT_FONT_FAMILY
            title_font = (ui_font, 14, "bold")
            base_id = self.sidebar_header.create_text(
                0, 20, text=getattr(self, "header_text_base", "Auto"), font=title_font, fill=fg_col, anchor="w"
            )
            x_offset = self.sidebar_header.bbox(base_id)[2]
            colors = ["#ef4444", "#f97316", "#eab308", "#22c55e", "#0b5cab"]
            chars = ["C", "h", "e", "m", "y"]
            ids = [base_id]
            for ch, col in zip(chars, colors):
                tid = self.sidebar_header.create_text(x_offset, 20, text=ch, font=title_font, fill=col, anchor="w")
                x_offset = self.sidebar_header.bbox(tid)[2]
                ids.append(tid)
            shift = max(0.0, (w - x_offset) / 2.0)
            for tid in ids:
                self.sidebar_header.move(tid, shift, 0)
        except Exception:
            pass

    def _load_modules(self):
        module_classes = []
        skipped_modules = []
        try:
            from modules.input_creator import InputCreatorModule5
            module_classes.append((InputCreatorModule5, "Input Creator"))
        except Exception as exc:
            msg = f"Skipping module Input Creator: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.mol_editor import MoleculeEditorModule
            module_classes.append((MoleculeEditorModule, "Molecule Editor"))
        except Exception as exc:
            msg = f"Skipping module Molecule Editor: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.output_viewer import OutputViewerModule
            module_classes.append((OutputViewerModule, "Output Viewer"))
        except Exception as exc:
            msg = f"Skipping module Output Viewer: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.orbitals_module import OrbitalsModule
            module_classes.append((OrbitalsModule, "Orbitals"))
        except Exception as exc:
            msg = f"Skipping module Orbitals: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.turbomole import TurbomoleModule
            module_classes.append((TurbomoleModule, "Excited State"))
        except Exception as exc:
            msg = f"Skipping module Excited State: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.pes_plot import PESPlotModule
            module_classes.append((PESPlotModule, "PES Plot"))
        except Exception as exc:
            msg = f"Skipping module PES Plot: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.publication_studio import PublicationStudioModule
            module_classes.append((PublicationStudioModule, "Publication Studio"))
        except Exception as exc:
            msg = f"Skipping module Publication Studio: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.dia_analysis import DIAAnalysisModule
            module_classes.append((DIAAnalysisModule, "DIA"))
        except Exception as exc:
            msg = f"Skipping module DIA: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.orbital_creator import OrbitalCreatorModule
            module_classes.append((OrbitalCreatorModule, "Orbital Creator"))
        except Exception as exc:
            msg = f"Skipping module Orbital Creator: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.ml_analysis import MLAnalysisModule
            module_classes.append((MLAnalysisModule, "ML"))
        except Exception as exc:
            msg = f"Skipping module ML: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.xtb_hub import XTBHubModule
            module_classes.append((XTBHubModule, "xtb & Conformational Analysis"))
        except Exception as exc:
            msg = f"Skipping module xtb & Conformational Analysis: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.about_us import AboutUsModule
            module_classes.append((AboutUsModule, "About us"))
        except Exception as exc:
            msg = f"Skipping module About us: {exc}"
            print(msg)
            skipped_modules.append(msg)

        try:
            from modules.structure_generator import StructureGeneratorModule
            module_classes.append((StructureGeneratorModule, "Periodic"))
        except Exception as exc:
            msg = f"Skipping module Structure Generator: {exc}"
            print(msg)
            skipped_modules.append(msg)
            module_classes.append((PeriodicPlaceholderModule, "Periodic"))

        try:
            from modules.job_manager import JobManagerModule
            module_classes.append((JobManagerModule, "Job Manager"))
        except Exception as exc:
            msg = f"Skipping module Job Manager: {exc}"
            print(msg)
            skipped_modules.append(msg)
            module_classes.append((JobManagerPlaceholderModule, "Job Manager"))

        for module_class, module_name in module_classes:
            try:
                module = module_class(self.module_container)
                self.modules[module_name] = module

            except Exception as e:
                print(f"Error loading module {module_name}: {e}")

        if "Excited State" in self.modules:
            self._modules_menu.add_command(
                label="Excited State", command=lambda: self._switch_module("Excited State")
            )
        self._build_sidebar_navigation()
        self._skipped_modules = list(skipped_modules)

    def show_startup_warnings(self):
        skipped = getattr(self, "_skipped_modules", None) or []
        if not skipped:
            return
        self._skipped_modules = []
        try:
            from tkinter import messagebox
            details = "\n".join(skipped[:6])
            if len(skipped) > 6:
                details += f"\n... and {len(skipped) - 6} more"
            messagebox.showwarning(
                "Some modules were not loaded",
                "AutoChemy started, but a few modules could not be loaded.\n\n"
                f"{details}",
                parent=self.root,
            )
        except Exception:
            pass

    def open_in_publication_studio(self, payload: dict) -> bool:
        """Switch to Publication Studio and load geometry + camera orientation."""
        if "Publication Studio" not in self.modules:
            return False
        self._switch_module("Publication Studio")
        mod = self.modules.get("Publication Studio")
        loader = getattr(mod, "load_from_viewer_payload", None)
        if callable(loader):
            loader(payload)
            return True
        return False

    def _switch_module(self, module_name):
        if module_name not in self.modules:
            return

        if self.current_module:
            try:
                self.current_module.deactivate()
            except Exception as e:
                print(f"Error deactivating {self.current_module.get_name()}: {e}")

        new_module = self.modules[module_name]

        if module_name == "Periodic":
            self._set_sidebar_mode("periodic")
        elif module_name in self.MOLECULAR_MODULE_NAMES:
            self._last_molecular_module_name = module_name
            self._set_sidebar_mode("molecular")
        else:
            self._set_sidebar_mode("top")
        
        # Show loading cursor to prevent "freeze" feeling
        self.root.config(cursor="watch")
        self.root.update_idletasks()
        
        try:
            new_module.activate()
            self._apply_pending_module_session(module_name, new_module)
        except Exception as e:
            self.root.config(cursor="")
            from tkinter import messagebox
            messagebox.showerror("Module Error", f"Failed to load module '{module_name}'.\n\nError: {e}")
            return
            
        self.current_module = new_module
        self._current_module_name = module_name
        self.root.title(f"AutoChemy — {module_name}")
        
        self.root.config(cursor="")
        
        # Defer the heavy session saving so UI unfreezes immediately
        self.root.after(100, self._save_session_file)

    def _restore_app_session(self):
        data = self._load_session_file()
        if not isinstance(data, dict):
            return None

        app_state = data.get("app")
        if not isinstance(app_state, dict):
            app_state = {}

        modules_state = data.get("modules")
        if isinstance(modules_state, dict):
            self._pending_module_sessions = dict(modules_state)

        beginner_mode = app_state.get("beginner_mode")
        editor_font_pt = app_state.get("editor_font_pt")
        if isinstance(editor_font_pt, int):
            self.editor_font_pt = max(8, min(24, editor_font_pt))
        if isinstance(beginner_mode, bool):
            self.beginner_mode = beginner_mode
            if self._beginner_mode_var is not None:
                self._beginner_mode_var.set(beginner_mode)
            if hasattr(self, "_beginner_mode_switch"):
                self._beginner_mode_switch.set_state(beginner_mode)

        self._set_theme(app_state.get("theme_mode", self.theme_mode))

        geometry = app_state.get("window_geometry")
        window_state = app_state.get("window_state")
        if isinstance(geometry, str) or isinstance(window_state, str):
            self.root.after_idle(lambda g=geometry, s=window_state: self._restore_window_state(g, s))

        requested_module = app_state.get("current_module")
        return requested_module if isinstance(requested_module, str) else None

    def _restore_window_state(self, geometry, window_state):
        try:
            if isinstance(window_state, str) and window_state == "zoomed":
                try:
                    self.root.state("zoomed")
                except tk.TclError:
                    try:
                        self.root.attributes("-zoomed", True)
                    except tk.TclError:
                        pass
                return
            if isinstance(geometry, str) and geometry:
                self.root.geometry(geometry)
            if isinstance(window_state, str) and window_state in ("normal",):
                self.root.state(window_state)
        except tk.TclError:
            pass

    def _schedule_session_autosave(self):
        if self._is_closing:
            return
        if self._session_autosave_job is not None:
            try:
                self.root.after_cancel(self._session_autosave_job)
            except tk.TclError:
                pass
        self._session_autosave_job = self.root.after(self.SESSION_AUTOSAVE_MS, self._autosave_session)

    def _autosave_session(self):
        self._session_autosave_job = None
        if self._is_closing:
            return
        self._save_session_file()
        self._schedule_session_autosave()

    def _on_close(self):
        if self._is_closing:
            return
        self._is_closing = True
        if self._session_autosave_job is not None:
            try:
                self.root.after_cancel(self._session_autosave_job)
            except tk.TclError:
                pass
            self._session_autosave_job = None
        self._save_session_file()
        job_manager = self.modules.get("Job Manager") if hasattr(self, "modules") else None
        pool = getattr(job_manager, "pool", None)
        if pool is not None:
            try:
                pool.close_all()
            except Exception:
                pass
        try:
            from modules.ssh_file_dialogs import uninstall_filedialog_hook
            uninstall_filedialog_hook()
        except Exception:
            pass
        try:
            from modules.ssh_key_manager import get_ssh_pool
            get_ssh_pool().close_all()
        except Exception:
            pass
        self.root.destroy()

    def _forget_last_session(self):
        self._save_session_enabled = False
        self._pending_module_sessions = {}
        try:
            if os.path.isfile(self._session_file):
                os.remove(self._session_file)
        except OSError:
            pass


    def _load_session_file(self):
        # Cleanup old root level session file if it exists
        old_session = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".orca_last_session.json")
        if os.path.exists(old_session) and old_session != self._session_file:
            try:
                os.remove(old_session)
            except OSError:
                pass

        if not os.path.isfile(self._session_file):

            return {}
        try:
            with open(self._session_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict) or data.get("version") != self.SESSION_VERSION:
            return {}
        return data

    def _save_session_file(self):
        if not self._save_session_enabled:
            return
        payload = self._build_session_payload()
        if not payload:
            return
        tmp_path = f"{self._session_file}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self._session_file)
        except OSError:
            try:
                if os.path.isfile(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass

    def _build_session_payload(self):
        modules_state = {}
        for module_name, module in self.modules.items():
            try:
                state = self._capture_module_session(module)
            except Exception:
                state = None
            if state:
                modules_state[module_name] = state

        try:
            window_state = self.root.state()
        except tk.TclError:
            window_state = "normal"
        if window_state == "normal":
            try:
                if self.root.attributes("-zoomed"):
                    window_state = "zoomed"
            except tk.TclError:
                pass
        if window_state == "iconic":
            window_state = "normal"

        return {
            "version": self.SESSION_VERSION,
            "app": {
                "theme_mode": self.theme_mode,
                "editor_font_pt": self.editor_font_pt,
                "beginner_mode": self.beginner_mode,
                "current_module": self._current_module_name,
                "window_geometry": self.root.geometry(),
                "window_state": window_state,
            },
            "modules": modules_state,
        }

    def _apply_pending_module_session(self, module_name, module):
        if module_name not in self._pending_module_sessions:
            return
        state = self._pending_module_sessions.pop(module_name)
        self._apply_module_session(module, state)

    def _capture_module_session(self, module):
        getter = getattr(module, "get_session_state", None)
        if callable(getter):
            try:
                state = getter()
            except Exception:
                state = None
            if state:
                return state
        return self._capture_generic_module_session(module)

    def _apply_module_session(self, module, state):
        applier = getattr(module, "apply_session_state", None)
        if callable(applier):
            try:
                applier(state)
                return
            except Exception:
                pass
        self._apply_generic_module_session(module, state)

    def _capture_generic_module_session(self, module):
        variables = {}
        texts = {}
        labels = {}
        notebooks = {}
        panes = {}
        treeviews = {}
        raw_attrs = {}

        for name, value in vars(module).items():
            if isinstance(value, tk.Variable):
                try:
                    variables[name] = value.get()
                except Exception:
                    pass
                continue

            if isinstance(value, tk.Text):
                try:
                    texts[name] = value.get("1.0", "end-1c")
                except Exception:
                    pass
                continue

            if isinstance(value, (ttk.Label, tk.Label)):
                try:
                    labels[name] = value.cget("text")
                except tk.TclError:
                    pass
                continue

            if isinstance(value, ttk.Notebook):
                try:
                    notebooks[name] = value.index(value.select())
                except tk.TclError:
                    pass
                continue

            if isinstance(value, ttk.PanedWindow):
                try:
                    panes[name] = [value.sashpos(idx) for idx in range(max(len(value.panes()) - 1, 0))]
                except tk.TclError:
                    pass
                continue

            if isinstance(value, ttk.Treeview):
                rows = []
                try:
                    for item_id in value.get_children(""):
                        row_payload = value.item(item_id)
                        rows.append(
                            {
                                "text": row_payload.get("text", ""),
                                "values": list(row_payload.get("values", ())),
                                "open": bool(row_payload.get("open", False)),
                            }
                        )
                except tk.TclError:
                    rows = []
                if rows:
                    treeviews[name] = rows
                continue

            if self._should_capture_raw_attr(name, value):
                try:
                    raw_attrs[name] = self._json_copy(value)
                except Exception:
                    pass

        if not any((variables, texts, labels, notebooks, panes, treeviews, raw_attrs)):
            return None
        return {
            "version": 1,
            "format": "generic",
            "variables": variables,
            "texts": texts,
            "labels": labels,
            "notebooks": notebooks,
            "panes": panes,
            "treeviews": treeviews,
            "raw_attrs": raw_attrs,
        }

    def _apply_generic_module_session(self, module, state):
        if not isinstance(state, dict):
            return

        for name, value in (state.get("raw_attrs") or {}).items():
            if name == "is_active" or name.startswith("_session_"):
                continue
            if hasattr(module, name):
                try:
                    setattr(module, name, value)
                except Exception:
                    pass

        for name, value in (state.get("variables") or {}).items():
            target = getattr(module, name, None)
            if target is not None and hasattr(target, "set"):
                try:
                    target.set(value)
                except Exception:
                    pass

        for name, value in (state.get("texts") or {}).items():
            widget = getattr(module, name, None)
            if isinstance(widget, tk.Text):
                self._set_text_widget_value(widget, value)

        for name, value in (state.get("labels") or {}).items():
            widget = getattr(module, name, None)
            if isinstance(widget, (ttk.Label, tk.Label)):
                try:
                    widget.config(text=value)
                except tk.TclError:
                    pass

        for name, rows in (state.get("treeviews") or {}).items():
            widget = getattr(module, name, None)
            if isinstance(widget, ttk.Treeview):
                try:
                    for item_id in widget.get_children(""):
                        widget.delete(item_id)
                    for row in rows:
                        widget.insert(
                            "",
                            tk.END,
                            text=row.get("text", ""),
                            values=row.get("values", ()),
                            open=bool(row.get("open", False)),
                        )
                except tk.TclError:
                    pass

        for name, index in (state.get("notebooks") or {}).items():
            widget = getattr(module, name, None)
            if isinstance(widget, ttk.Notebook):
                try:
                    tab_count = len(widget.tabs())
                    if tab_count:
                        widget.select(max(0, min(int(index), tab_count - 1)))
                except (tk.TclError, TypeError, ValueError):
                    pass

        for name, positions in (state.get("panes") or {}).items():
            widget = getattr(module, name, None)
            if isinstance(widget, ttk.PanedWindow) and isinstance(positions, list):
                try:
                    widget.after_idle(lambda w=widget, pos=list(positions): self._restore_pane_positions(w, pos))
                except tk.TclError:
                    pass

    def _restore_pane_positions(self, widget, positions):
        try:
            for idx, pos in enumerate(positions):
                widget.sashpos(idx, int(pos))
        except (tk.TclError, TypeError, ValueError):
            pass

    def _set_text_widget_value(self, widget, text):
        try:
            prior_state = widget.cget("state")
        except tk.TclError:
            prior_state = None
        if str(prior_state) == "disabled":
            try:
                widget.config(state=tk.NORMAL)
            except tk.TclError:
                pass
        try:
            widget.delete("1.0", tk.END)
            if text:
                widget.insert("1.0", text)
        except tk.TclError:
            pass
        if str(prior_state) == "disabled":
            try:
                widget.config(state=tk.DISABLED)
            except tk.TclError:
                pass

    def _json_copy(self, value):
        return json.loads(json.dumps(value))

    def _should_capture_raw_attr(self, name, value):
        if name.startswith("_session_") or name == "is_active":
            return False
        lowered = name.lower()
        ignored_tokens = (
            "frame",
            "parent",
            "root",
            "style",
            "menu",
            "button",
            "label",
            "tree",
            "text",
            "canvas",
            "scroll",
            "combo",
            "notebook",
            "switch",
            "parser",
            "processor",
        )
        if any(token in lowered for token in ignored_tokens):
            return False
        if callable(value):
            return False
        try:
            encoded = json.dumps(value)
        except TypeError:
            return False
        return len(encoded) <= 5000

    def _show_about(self):
        about_text = """AutoChemy

A comprehensive modular software for computational chemistry workflows.

Modules:
- Input Creator: Create ORCA input files
- Output Viewer: Parse and analyze ORCA output files
- Excited State: Inspect excited-state / CC2 / TURBOMOLE runs, spectra, and NTOs
- PES Plot: Build reaction coordinate energy profiles from ORCA outputs
- DIA: Distortion Interaction Analysis
- Orbital Creator: Create and manipulate molecular orbitals
- ML: Machine Learning Analysis
- xtb & Conformational Analysis: Combined workspace for xTB tools plus conformational sampling (GOAT/CREST)
- About us: CCL IIT Roorkee — credits and group website

Use the Dark mode switch (top-right) or View menu for theme; editor font: Ctrl+/Ctrl-.

Version: 1.0.0
"""
        from tkinter import messagebox
        messagebox.showinfo("About AutoChemy", about_text)


class SplashScreen(tk.Toplevel):
    @staticmethod
    def _fit_pil_image(pil_img, target_w, target_h):
        from PIL import Image

        img_w, img_h = pil_img.size
        ratio = min(target_w / img_w, target_h / img_h)
        new_size = (max(1, int(img_w * ratio)), max(1, int(img_h * ratio)))
        if new_size == pil_img.size:
            return pil_img
        return pil_img.resize(new_size, Image.Resampling.LANCZOS)

    def _load_splash_frames(self, base_dir, target_w, target_h, master):
        """Alternating PNG frames (visible swap); GIF used only if PNG pair is missing."""
        from PIL import Image, ImageTk

        frames = []
        delays = []

        for name in ("autochemy_logo.png", "autochemy_logo_2.png"):
            path = os.path.join(base_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                pil_img = Image.open(path).convert("RGBA")
                pil_img = self._fit_pil_image(pil_img, target_w, target_h)
                frames.append(ImageTk.PhotoImage(pil_img, master=master))
                delays.append(320)
            except Exception:
                pass
        if len(frames) >= 2:
            return frames, delays

        gif_path = os.path.join(base_dir, "AutoChemy.gif")
        if os.path.isfile(gif_path):
            try:
                im = Image.open(gif_path)
                seen = []
                frames = []
                delays = []
                n_frames = getattr(im, "n_frames", 1)
                for i in range(n_frames):
                    im.seek(i)
                    frame = im.convert("RGBA")
                    key = frame.tobytes()
                    if key in seen:
                        continue
                    seen.append(key)
                    frame = self._fit_pil_image(frame, target_w, target_h)
                    frames.append(ImageTk.PhotoImage(frame, master=master))
                    delays.append(max(120, int(im.info.get("duration", 200) or 200)))
                if len(frames) >= 2:
                    return frames, delays
            except Exception:
                pass

        return frames, delays

    def __init__(self, parent, on_load, on_finish):
        super().__init__(parent)
        self.parent = parent
        self.on_load = on_load
        self.on_finish = on_finish
        
        self.overrideredirect(True)
        splash_bg = "#010101"
        self.config(bg=splash_bg)
        try:
            self.attributes("-transparentcolor", "#010101")
        except Exception:
            splash_bg = "#f8fafc"
            self.config(bg=splash_bg)
            
        self._splash_logo_img = None
        self.frames = []
        self._frame_delays = [400]
        self.frame_idx = 0
        self.image_id = None
        self.start_time = __import__('time').time()
        self.min_splash_time = 6.0

        base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules", "data")
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        scale = 0.7  # 0.3× smaller than previous splash size
        target_w = int(min(int(sw * 0.78), 1400) * scale)
        target_h = int(min(int(sh * 0.72), 820) * scale)

        self._anim_job = None
        try:
            self.frames, self._frame_delays = self._load_splash_frames(
                base_dir, target_w, target_h, self
            )
        except Exception:
            self.frames = []
            self._frame_delays = [320]

        if self.frames:
            self._splash_logo_img = self.frames[0]
            width = self._splash_logo_img.width()
            height = self._splash_logo_img.height()
            logo_loaded = True
        else:
            self._splash_logo_img = None
            width = 600
            height = 360
            logo_loaded = False

        x = (sw // 2) - (width // 2)
        y = (sh // 2) - (height // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        
        self.label = tk.Label(self, bg=splash_bg)
        self.label.pack(fill=tk.BOTH, expand=True)

        if logo_loaded and self._splash_logo_img is not None:
            self._set_splash_frame(0)
            if len(self.frames) > 1:
                self.after_idle(self._animate_gif)
        else:
            self.label.config(text="AUTOCHEMY",  fg="#1f2937")
        
        self.progress = 0
        self.messages = [
            "Initializing workspace...",
            "Loading basis sets...",
            "Preparing geometry parser...",
            "Calibrating potential energy surface...",
            "Initializing xTB hub..."
        ]
        # Delay the real loading by 2.5 seconds to allow the splash animation to play freely
        self.after(2500, self._trigger_real_load)
        
    def _set_splash_frame(self, idx):
        if not self.frames:
            return
        idx = idx % len(self.frames)
        self.frame_idx = idx
        img = self.frames[idx]
        self.label.config(image=img)
        self.label.image = img

    def _animate_gif(self):
        if not self.winfo_exists() or not self.frames or len(self.frames) < 2:
            return
        nxt = (self.frame_idx + 1) % len(self.frames)
        self._set_splash_frame(nxt)
        delay = 320
        if self._frame_delays:
            delay = self._frame_delays[nxt % len(self._frame_delays)]
        self._anim_job = self.after(max(120, int(delay)), self._animate_gif)
        
    def _draw_gradient_border(self, width, height, r=20, bw=6):
        import math
        # 1. Outer full rectangle of lines (gradient)
        for x in range(width):
            if x < r:
                dy = r - math.sqrt(max(0, r**2 - (r-x)**2))
            elif x > width - r:
                dx = x - (width - r)
                dy = r - math.sqrt(max(0, r**2 - dx**2))
            else:
                dy = 0
                
            en = float(x) / width
            if en <= 0.55:
                f = en / 0.55
                cr = int(22 + (253 - 22) * f)
                cg = int(163 + (224 - 163) * f)
                cb = int(74 + (71 - 74) * f)
            else:
                f = (en - 0.55) / 0.45
                cr = int(253 + (239 - 253) * f)
                cg = int(224 + (68 - 224) * f)
                cb = int(71 + (68 - 71) * f)
                
            color = "#{:02x}{:02x}{:02x}".format(cr, cg, cb)
            self.canvas.create_line(x, dy, x, height - dy, fill=color)

        # 2. Inner flat color
        ix1, iy1 = bw, bw
        ix2, iy2 = width - bw, height - bw
        ir = r - bw

        bg_col = "#f8fafc"
        self.canvas.create_oval(ix1, iy1, ix1+2*ir, iy1+2*ir, fill=bg_col, outline="")
        self.canvas.create_oval(ix2-2*ir, iy1, ix2, iy1+2*ir, fill=bg_col, outline="")
        self.canvas.create_oval(ix1, iy2-2*ir, ix1+2*ir, iy2, fill=bg_col, outline="")
        self.canvas.create_oval(ix2-2*ir, iy2-2*ir, ix2, iy2, fill=bg_col, outline="")
        self.canvas.create_rectangle(ix1+ir, iy1, ix2-ir, iy2, fill=bg_col, outline="")
        self.canvas.create_rectangle(ix1, iy1+ir, ix2, iy2-ir, fill=bg_col, outline="")

    def _update_loading(self):
        self.progress += 2.5
        msg_idx = min(int((self.progress / 100) * len(self.messages)), len(self.messages)-1)
        
        if self.progress < 90:
            self.after(20, self._update_loading)
        else:
            self.after(50, self._trigger_real_load)
            
    def _trigger_real_load(self):
        self.update_idletasks()
        self._do_load()

    def _do_load(self):
        try:
            self.on_load() # Block and instantiate modules
        except Exception as e:
            try:
                from tkinter import messagebox
                messagebox.showerror("AutoChemy", f"Startup failed:\n{e}")
            except Exception:
                pass
            traceback.print_exc()
            self._finish_splash()
            return
            
        elapsed = __import__('time').time() - self.start_time
        remaining = self.min_splash_time - elapsed
        if remaining > 0:
            self.after(int(remaining * 1000), self._finish_splash)
        else:
            self._finish_splash()
            
    def _finish_splash(self):
        self.update_idletasks()
        self.destroy_splash()
        
    def destroy_splash(self):
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        self.destroy()
        self.on_finish()


def main():
    root = tk.Tk()
    root.withdraw()

    app_holder = [None]

    def do_load():
        app_holder[0] = ORCASoftwareSuite(root)

    def do_finish():
        try:
            root.deiconify()
            root.lift()
            root.focus_force()
            if app_holder[0] is not None:
                root.after(150, app_holder[0].show_startup_warnings)
        except Exception:
            pass

    try:
        SplashScreen(root, do_load, do_finish)
        root.mainloop()
    except Exception:
        traceback.print_exc()
        try:
            root.deiconify()
            ORCASoftwareSuite(root)
            root.mainloop()
        except Exception:
            traceback.print_exc()



if __name__ == "__main__":
    main()
