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
import re
import traceback

# Add modules to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules import app_shell, app_theme, credits, modern_style, recovery, responsive, safe_store, tutorials, ui_level
from modules.base_module import BaseModule
from modules.modern_style import px
from modules.software_manager import SoftwarePathDialog


SECRET = re.compile(r"passw|passphrase|otp|secret|token|api_?key", re.I)  # never written to the session file


def _as_plain(value):
    """NumPy numbers and arrays, sets and paths as JSON types."""
    if hasattr(value, "tolist"):
        return value.tolist()
    return sorted(value, key=str) if isinstance(value, (set, frozenset)) else str(value)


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
    SESSION_AUTOSAVE_MS = 2000  # changes are looked for this often; only a change is written
    SESSION_FILENAME = os.path.join("AutoChemy_User_Data", ".orca_last_session.json")
    MIN_WINDOW = (760, 480)
    SIDEBAR_BREAKPOINT = 1060  # narrower windows start with the icon rail
    # Smallest page each section still works in; below that the page scrolls.
    PAGE_MINIMUM_DEFAULT = (640, 560)
    PAGE_MINIMUM = {
        "Input Creator": (800, 740),
        "Molecule Editor": (700, 640),
        "Output Viewer": (800, 700),
        "PES Plot": (640, 680),
        "ML": (800, 680),
        "Orbital Creator": (800, 560),
        "Periodic": (800, 560),
        "Publication Studio": (700, 680),
        "xtb & Conformational Analysis": (700, 800),
        "Job Manager": (640, 740),
    }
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
        self.root.title("AutoChemy 2.0")
        app_theme.configure_default_fonts(self.root)  # also finds the scale that px() uses
        screen_w, screen_h = self.root.winfo_screenwidth() - 40, self.root.winfo_screenheight() - 80
        w = min(px(1680), max(self.MIN_WINDOW[0], screen_w))
        h = min(px(960), max(self.MIN_WINDOW[1], screen_h))
        self.root.geometry(f"{w}x{h}")
        min_w, min_h = px(*self.MIN_WINDOW)
        self.root.minsize(max(self.MIN_WINDOW[0], min(min_w, screen_w)),
                          max(self.MIN_WINDOW[1], min(min_h, screen_h)))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.theme_mode = "light"
        self.editor_font_pt = 12
        self.beginner_mode = True
        self.style = ttk.Style()
        self._beginner_mode_var = None
        self._session_autosave_job = None
        self._is_closing = False
        self._save_session_enabled = True
        self._current_module_name = None
        self._pending_module_sessions = {}
        self._sidebar_choice = None
        self._window_width = 0
        self._window_narrow = None
        self._session_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), self.SESSION_FILENAME)

        self._configure_style()

        self.modules = {}
        self.current_module = None

        self._create_ui()
        self._install_ssh_integration()
        self._load_modules()
        self._recovery = recovery.Recovery(os.path.dirname(self._session_file))
        self._recovery.open()
        self._saved_text = ""
        startup_module = self._restore_app_session()

        if self.modules:
            first_module = list(self.modules.keys())[0]
            target_module = startup_module if startup_module in self.modules else first_module
            self._switch_module(target_module)
        self._broadcast_theme()
        if self._recovery.cut_off and startup_module:
            self.root.after(1500, self._say_it_is_back)
        self._schedule_session_autosave()
        self._look_for_programs()

    def _configure_style(self):
        p = app_theme.configure_ttk_style(self.style, self.theme_mode)
        self._palette = p
        self.root.configure(bg=p["bg_root"])

    def _create_ui(self):
        self.sidebar = app_shell.Sidebar(
            self.root,
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "modules", "data", "autochemy_logo.png"),
            self._switch_module,
        )
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)

        workspace = ttk.Frame(self.root)
        workspace.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._create_top_bar(workspace)
        self.page = responsive.PageViewport(workspace)
        self.page.pack(fill=tk.BOTH, expand=True, padx=(12, 8), pady=(6, 8))
        self.module_container = self.page.body

        self.root.bind("<Configure>", self._on_window_resize, add="+")
        responsive.install(self.root)
        self._create_menu_bar()

    def _create_top_bar(self, parent):
        bar = ttk.Frame(parent)
        bar._ac_fixed_layout = True  # one line at every size; see _fit_top_bar
        bar.pack(fill=tk.X, padx=(8, 12), pady=(8, 4))
        self._top_bar = bar
        self._menu_button = app_shell.IconButton(
            bar, "menu", self._toggle_sidebar,
            lambda: "Show section names" if self.sidebar.compact else "Show icons only")
        self._menu_button.pack(side=tk.LEFT, padx=(0, 8))
        self._page_title = ttk.Label(bar, text="AutoChemy", font=(app_theme.DEFAULT_FONT_FAMILY, 14, "bold"))
        self._page_title.pack(side=tk.LEFT)
        self._credits_btn = ttk.Button(bar, text="Developers & citations", command=self._show_credits)
        app_shell.Tooltip(self._credits_btn, "Who makes the programs behind this page, and what to cite")

        self._theme_button = app_shell.IconButton(
            bar, "moon", lambda: self._set_theme("light" if self.theme_mode == "dark" else "dark"),
            lambda: "Light theme" if self.theme_mode == "dark" else "Dark theme")
        self._theme_button.pack(side=tk.RIGHT, padx=(8, 0))
        self._beginner_mode_var = tk.BooleanVar(value=self.beginner_mode)
        modes = ttk.Frame(bar)
        modes.pack(side=tk.RIGHT, padx=(8, 0))
        for label, value, hint in (
            ("Beginner", True, "Only the essential controls"),
            ("Experienced", False, "Every feature"),
        ):
            button = ttk.Radiobutton(modes, text=label, value=value, variable=self._beginner_mode_var,
                                     style="Tab.Toolbutton", command=self._on_beginner_mode_toggle)
            button.pack(side=tk.LEFT)
            app_shell.Tooltip(button, hint)
        self._remote_files_btn = ttk.Button(bar, text="Remote Files", command=self._open_remote_file_browser)
        self._remote_files_btn.pack(side=tk.RIGHT, padx=(6, 0))
        self._programs_btn = ttk.Button(bar, text="Programs", command=self._open_programs)
        self._programs_btn.pack(side=tk.RIGHT, padx=(6, 0))
        app_shell.Tooltip(self._programs_btn, "Find, set up or install TURBOMOLE, ORCA and Gaussian")
        self._tutorials_btn = ttk.Menubutton(bar, text="Tutorials")
        self._tutorials_menu = self._tutorials_btn["menu"] = tutorials.fill(tk.Menu(self._tutorials_btn, tearoff=0))
        self._tutorials_btn.pack(side=tk.RIGHT, padx=(6, 0))
        app_shell.Tooltip(self._tutorials_btn, "Short videos on YouTube, also on how to make your own module")
        self._ssh_btn = ttk.Button(bar, text="SSH", command=self._open_ssh_settings)
        self._ssh_btn.pack(side=tk.RIGHT, padx=(6, 0))
        self._ssh_status_var = tk.StringVar(value="Passwordless SSH: Checking...")
        self._ssh_status_lbl = tk.Label(bar, textvariable=self._ssh_status_var,
                                        font=(app_theme.DEFAULT_FONT_FAMILY, 9), bg=self._palette["bg_root"])
        app_shell.Tooltip(self._ssh_btn, self._ssh_status_var.get)
        bar.bind("<Configure>", self._fit_top_bar, add="+")

    def _show_credits(self):
        credits.show(self.root, *credits.keys_for(self._current_module_name))

    def _fit_top_bar(self, _event=None):
        """In a narrow window the SSH status goes first (it is also the SSH button's tooltip), then the credits (Help menu)."""
        status, cite = self._ssh_status_lbl, self._credits_btn
        room = self._top_bar.winfo_width() - sum(
            w.winfo_reqwidth() + 16 for w in self._top_bar.pack_slaves() if w not in (status, cite))
        show_cite = self._current_module_name in credits.MODULES and room >= cite.winfo_reqwidth()
        show_status = room >= status.winfo_reqwidth() + 16 + (cite.winfo_reqwidth() + 16 if show_cite else 0)
        for widget, show, how in ((cite, show_cite, dict(side=tk.LEFT, padx=(10, 0), after=self._page_title)),
                                  (status, show_status, dict(side=tk.RIGHT, padx=(8, 2)))):
            if show and not widget.winfo_manager():
                widget.pack(**how)
            elif not show and widget.winfo_manager():
                widget.pack_forget()

    def _on_window_resize(self, event):
        if event.widget is self.root and event.width != self._window_width:
            self._window_width = event.width
            self._apply_sidebar_width()

    def _apply_sidebar_width(self):
        narrow = self._window_width < px(self.SIDEBAR_BREAKPOINT)
        if narrow != self._window_narrow:
            # A manual choice holds until the window crosses the breakpoint.
            self._window_narrow = narrow
            self._sidebar_choice = None
        self.sidebar.set_compact(narrow if self._sidebar_choice is None else self._sidebar_choice)

    def _toggle_sidebar(self):
        self._sidebar_choice = not self.sidebar.compact
        self.sidebar.set_compact(self._sidebar_choice)

    def _create_menu_bar(self):
        menubar = self._menubar = tk.Menu(self.root, relief="flat", borderwidth=0)
        self.root.config(menu=menubar)

        self._file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=self._file_menu)
        self._file_menu.add_command(label="Earlier Versions...", command=self._open_earlier)
        self._file_menu.add_command(label="Forget Last Session", command=self._forget_last_session)
        self._file_menu.add_separator()
        self._file_menu.add_command(label="Exit", command=self._on_close)
        self._view_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="View", menu=self._view_menu)
        self._view_menu.add_command(label="Dark theme", command=lambda: self._set_theme("dark"))
        self._view_menu.add_command(label="Light theme", command=lambda: self._set_theme("light"))
        self._view_menu.add_separator()
        self._text_size_var = tk.DoubleVar(value=app_theme.text_size())
        self._text_size_menu = tk.Menu(self._view_menu, tearoff=0)
        for label, value in app_theme.TEXT_SIZES:
            self._text_size_menu.add_radiobutton(label=label, value=value, variable=self._text_size_var,
                                                 command=self._on_text_size)
        self._view_menu.add_cascade(label="Text size", menu=self._text_size_menu)

        self._modules_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Modules", menu=self._modules_menu)

        self._paths_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Paths", menu=self._paths_menu)
        self._paths_menu.add_command(label="TURBOMOLE, ORCA and Gaussian...", command=self._open_programs)
        self._paths_menu.add_command(label="Manage Software Paths...", command=self._manage_paths)
        self._paths_menu.add_command(label="Passwordless SSH & Remote Files...", command=self._open_ssh_settings)

        self._help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Help", menu=self._help_menu)
        self._help_tutorials_menu = tutorials.fill(tk.Menu(self._help_menu, tearoff=0))
        self._help_menu.add_cascade(label="Video Tutorials", menu=self._help_tutorials_menu)
        self._help_menu.add_command(label="About", command=self._show_about)
        self._help_menu.add_command(label="Developers and Citations", command=lambda: credits.show(self.root))

        self._style_all_menus()

    def _style_all_menus(self):
        for menu in (self._menubar, self._file_menu, self._view_menu, self._text_size_menu, self._modules_menu,
                     self._paths_menu, self._help_menu, self._help_tutorials_menu, self._tutorials_menu):
            app_theme.style_menu(menu, self._palette)

    def _show_job_manager_sidebar(self):
        if self._current_module_name != "Job Manager":
            self._switch_module("Job Manager")

    def _on_beginner_mode_toggle(self):
        self.beginner_mode = bool(self._beginner_mode_var.get())
        self._broadcast_theme()

    def _set_theme(self, mode: str):
        self.theme_mode = mode if mode in app_theme.PALETTES else "light"
        self._configure_style()
        self._style_all_menus()
        self._broadcast_theme()

    def _on_text_size(self):
        from tkinter import messagebox
        try:
            app_theme.save_text_size(self._text_size_var.get())
        except OSError as exc:
            messagebox.showerror("Text size", f"Could not save the text size:\n{exc}", parent=self.root)
            return
        messagebox.showinfo("Text size", "The new text size is used the next time you start AutoChemy.",
                            parent=self.root)

    def _manage_paths(self):
        SoftwarePathDialog(self.root)

    def _open_programs(self, key=""):
        from modules.qc_programs_dialog import open_programs
        open_programs(self.root, key, on_change=self._programs_changed)

    def _look_for_programs(self):
        """Search once after the start, in the background."""
        from modules.qc_programs_dialog import look_in_background
        look_in_background(self.root, done=self._programs_changed)

    def _programs_changed(self):
        creator = self.modules.get("Input Creator")
        if hasattr(creator, "_update_local_orca_status"):
            creator._update_local_orca_status()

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

    def _recolor_shell(self):
        p = self._palette
        self.sidebar.recolor(p)
        self.page.set_bg(p["bg_main"])
        self._menu_button.set(palette=p)
        self._theme_button.set(icon="sun" if self.theme_mode == "dark" else "moon", palette=p)

    def _broadcast_theme(self):
        ctx = app_theme.build_context(self.theme_mode, self.editor_font_pt)
        ctx["beginner_mode"] = self.beginner_mode
        self._recolor_shell()
        app_theme.recolor_classic_borders(self.root, self._palette)
        ui_level.set_beginner(self.root, self.beginner_mode)
        self._refresh_ssh_topbar()
        for mod in self.modules.values():
            fn = getattr(mod, "apply_app_theme", None)
            if callable(fn):
                try:
                    fn(ctx)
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
        self.sidebar.build(self.modules)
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
        self.sidebar.select(module_name)
        self._page_title.configure(text=app_shell.DISPLAY_NAMES.get(module_name, module_name))
        self.root.after_idle(self._fit_top_bar)
        self.page.set_minimum(*px(*self.PAGE_MINIMUM.get(module_name, self.PAGE_MINIMUM_DEFAULT)))
        self.root.title(f"AutoChemy 2.0 — {module_name}")
        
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

        self._set_theme(app_state.get("theme_mode", self.theme_mode))

        geometry = app_state.get("window_geometry")
        window_state = app_state.get("window_state")
        if isinstance(geometry, str) or isinstance(window_state, str):
            geometry = self._geometry_for_scale(geometry, app_state.get("window_scale"))
            self.root.after_idle(lambda g=geometry, s=window_state: self._restore_window_state(g, s))

        requested_module = app_state.get("current_module")
        return requested_module if isinstance(requested_module, str) else None

    def _geometry_for_scale(self, geometry, saved_scale):
        """The saved window size, enlarged or reduced when text and controls now have another scale."""
        match = re.match(r"(\d+)x(\d+)(.*)$", geometry) if isinstance(geometry, str) else None
        old = float(saved_scale) if isinstance(saved_scale, (int, float)) and saved_scale > 0 else 1.0
        if not match or abs(modern_style.ui_scale - old) < 0.01:
            return geometry
        ratio = modern_style.ui_scale / old
        width = min(int(int(match[1]) * ratio), self.root.winfo_screenwidth() - 40)
        height = min(int(int(match[2]) * ratio), self.root.winfo_screenheight() - 80)
        return f"{width}x{height}"  # without the old place, which could put the larger window off the screen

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
        try:
            self._save_session_file()
        finally:
            # One failure must never end the saving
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
        try:
            self._save_session_file()
        except Exception:
            traceback.print_exc()
        self._recovery.close()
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
        safe_store.remove(self._session_file)
        self._recovery.forget()

    def _load_session_file(self):
        # Cleanup old root level session file if it exists
        old_session = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".orca_last_session.json")
        if os.path.exists(old_session) and old_session != self._session_file:
            try:
                os.remove(old_session)
            except OSError:
                pass

        data = safe_store.read_json(self._session_file, {})
        if not isinstance(data, dict) or data.get("version") != self.SESSION_VERSION:
            return {}
        # What was open at the start stays available, whatever happens to it in this session
        if self._recovery.owner:
            self._recovery.keep(data, now=True)
        return data

    def _save_session_file(self):
        if not self._save_session_enabled:
            return
        payload = self._build_session_payload()
        if not payload:
            return
        # A value that JSON does not know must not stop everything else from being saved
        for name in list(payload["modules"]):
            try:
                json.dumps(payload["modules"][name])
            except (TypeError, ValueError):
                payload["modules"][name] = json.loads(json.dumps(payload["modules"][name], default=_as_plain, skipkeys=True))
        text = json.dumps(payload["modules"], sort_keys=True) + json.dumps(payload["app"], sort_keys=True)
        if text == self._saved_text:
            return
        try:
            # With two windows open, only the first one owns the session file. The other one is under Earlier Versions.
            if self._recovery.owner:
                safe_store.write_json(self._session_file, payload)
                self._recovery.keep(payload)
            else:
                safe_store.write_json(self._recovery.own, payload, indent=None, backup=False)
        except OSError as exc:
            self._cannot_save(exc)
            return
        self._saved_text = text
        self._save_problem_shown = False

    _save_problem_shown = False

    def _cannot_save(self, exc):
        """Say once that saving does not work, for example because the disk is full."""
        if self._save_problem_shown or self._is_closing:
            return
        self._save_problem_shown = True
        from tkinter import messagebox
        self.root.after_idle(lambda: messagebox.showwarning(
            "Your work is not being saved",
            f"AutoChemy could not save what you have open:\n{exc}\n\nFree some space on the disk, or save your work "
            "somewhere else. AutoChemy keeps trying."))

    def _say_it_is_back(self):
        """One quiet line after a crash or an empty battery. It goes away by itself."""
        note = ttk.Frame(self.root, padding=10, relief="solid", borderwidth=1)
        ttk.Label(note, text="AutoChemy was closed unexpectedly. Your work is back as it was last saved.").pack(side=tk.LEFT)
        ttk.Button(note, text="Earlier versions", command=lambda: (note.destroy(), self._open_earlier())).pack(side=tk.LEFT, padx=(12, 4))
        ttk.Button(note, text="Close", command=note.destroy).pack(side=tk.LEFT)
        note.place(relx=1.0, rely=1.0, x=-16, y=-16, anchor="se")
        self.root.after(15000, lambda: note.winfo_exists() and note.destroy())

    def _open_earlier(self):
        """Earlier versions of everything that was open, newest first."""
        win = tk.Toplevel(self.root)
        win.title("Earlier versions")
        win.transient(self.root)
        win.geometry("640x420")
        box = ttk.Frame(win, padding=12)
        box.pack(fill=tk.BOTH, expand=True)
        ttk.Label(box, wraplength=600, justify=tk.LEFT, text=(
            "AutoChemy saves your open work every two seconds and keeps an earlier version every ten minutes. "
            "Choose one to bring it back. What is open now is kept as an earlier version first.")).pack(anchor="w", pady=(0, 8))
        listing = ttk.Treeview(box, columns=("what",), show="tree headings", selectmode="browse")
        listing.heading("#0", text="Saved")
        listing.heading("what", text="Contains")
        listing.column("#0", width=170, stretch=False)
        listing.column("what", width=430)
        listing.pack(fill=tk.BOTH, expand=True)
        for path in self._recovery.list():
            data = safe_store.read_json(path)
            if isinstance(data, dict):
                stamp = os.path.basename(path)[:-5]
                listing.insert("", tk.END, iid=path, text=stamp[:10] + " " + stamp[11:].replace(".", ":"), values=(recovery.describe(data),))

        def bring_back():
            chosen = listing.selection()
            data = safe_store.read_json(chosen[0]) if chosen else None
            if isinstance(data, dict):
                win.destroy()
                self._bring_back(data)

        row = ttk.Frame(box)
        row.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(row, text="Bring back", command=bring_back).pack(side=tk.RIGHT)
        ttk.Button(row, text="Cancel", command=win.destroy).pack(side=tk.RIGHT, padx=(0, 8))
        listing.bind("<Double-1>", lambda _e: bring_back())

    def _bring_back(self, data):
        self._recovery.keep(self._build_session_payload(), now=True)
        self._pending_module_sessions = dict(data.get("modules") or {})
        self._save_session_enabled = True
        if self.current_module is not None:
            self._apply_pending_module_session(self._current_module_name, self.current_module)
        wanted = (data.get("app") or {}).get("current_module")
        if wanted in self.modules:
            self._switch_module(wanted)

    def _build_session_payload(self):
        modules_state = {}
        for module_name, module in self.modules.items():
            # A tool that was not opened yet in this session still has its work waiting. It must not be replaced by an empty one.
            if module_name in self._pending_module_sessions:
                modules_state[module_name] = self._pending_module_sessions[module_name]
                continue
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
                "window_scale": modern_style.ui_scale,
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
            if SECRET.search(name):
                continue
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

Use the sun/moon button (top-right) or View menu for theme; editor font: Ctrl+/Ctrl-.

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
