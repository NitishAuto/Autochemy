"""
Cross-platform environment setup helper for AutoChemy.

Written using Python 3.6+ compatible standard-library syntax so it can run on
older system Python versions (e.g. Python 3.8 / 3.9) to ask whether the user
has sudo/admin access, offer one-click command-line Python + module setup OR
a no-sudo Miniforge conda 'autochemy' environment, or open python.org.
"""

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import webbrowser
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk


def _conda_packages():
    tk_spec = "tk=*=xft_*" if platform.system() == "Linux" else "tk"
    return [
        "python=3.12",
        tk_spec,
        "pandas",
        "numpy",
        "matplotlib",
        "pillow",
        "ase",
        "paramiko",
    ]

PYTHON_ORG_URL = "https://www.python.org/downloads/"
APP_ROOT = os.path.dirname(os.path.abspath(__file__))
REQ_FILE = os.path.join(APP_ROOT, "requirements.txt")


def _detect_ui_and_mono_fonts(root):
    try:
        available = list(tkfont.families(root))
    except tk.TclError:
        return "TkDefaultFont", "TkFixedFont"
    avail_map = dict((f.lower(), f) for f in available if f)

    sys_name = platform.system()
    if sys_name == "Linux":
        ui_cands = ("Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans", "FreeSans")
        mono_cands = ("Ubuntu Mono", "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono")
    elif sys_name == "Darwin":
        ui_cands = (".AppleSystemUIFont", "SF Pro Text", "Helvetica Neue", "Helvetica")
        mono_cands = ("SF Mono", "Menlo", "Monaco", "Courier New")
    else:
        ui_cands = ("Segoe UI", "Calibri", "Arial")
        mono_cands = ("Consolas", "Cascadia Mono", "Courier New")

    ui_font = "TkDefaultFont"
    for c in ui_cands:
        if c.lower() in avail_map:
            ui_font = avail_map[c.lower()]
            break

    mono_font = "TkFixedFont"
    for c in mono_cands:
        if c.lower() in avail_map:
            mono_font = avail_map[c.lower()]
            break

    if sys_name == "Linux":
        try:
            cur_scale = float(root.tk.call("tk", "scaling"))
            if cur_scale < 1.25:
                root.tk.call("tk", "scaling", 96.0 / 72.0)
        except Exception:
            pass

    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkCaptionFont"):
        try:
            f = tkfont.nametofont(name)
            if ui_font != "TkDefaultFont":
                f.configure(family=ui_font, size=10)
            else:
                f.configure(size=10)
        except tk.TclError:
            pass
    try:
        if mono_font != "TkFixedFont":
            tkfont.nametofont("TkFixedFont").configure(family=mono_font, size=9)
    except tk.TclError:
        pass
    return ui_font, mono_font


def _find_existing_conda():
    candidates = []
    which_conda = shutil.which("conda")
    if which_conda:
        candidates.append(which_conda)
    home = os.path.expanduser("~")
    if os.name == "nt":
        roots = []
        for base in (home, os.environ.get("LocalAppData", ""), os.environ.get("ProgramData", ""), "C:\\", "D:\\"):
            if not base:
                continue
            for name in ("miniforge3", "Miniforge3", "mambaforge", "Mambaforge", "miniconda3", "Miniconda3", "anaconda3", "Anaconda3"):
                roots.append(os.path.join(base, name))
        for r in roots:
            candidates.append(os.path.join(r, "Scripts", "conda.exe"))
            candidates.append(os.path.join(r, "condabin", "conda.bat"))
    else:
        roots = [
            os.path.join(home, "miniforge3"),
            os.path.join(home, "mambaforge"),
            os.path.join(home, "miniconda3"),
            os.path.join(home, "anaconda3"),
            "/opt/conda",
            "/opt/miniforge3",
            "/opt/miniconda3",
            "/opt/anaconda3",
            "/opt/homebrew/Caskroom/miniforge/base",
            "/opt/homebrew/Caskroom/miniconda/base",
            "/opt/homebrew/Caskroom/anaconda/base",
        ]
        for r in roots:
            candidates.append(os.path.join(r, "bin", "conda"))

    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _conda_env_python(conda_exe, env_name="autochemy"):
    conda_dir = os.path.dirname(os.path.dirname(os.path.abspath(conda_exe)))
    if os.name == "nt":
        cand = os.path.join(conda_dir, "envs", env_name, "python.exe")
    else:
        cand = os.path.join(conda_dir, "envs", env_name, "bin", "python")
    if os.path.isfile(cand):
        return cand
    home = os.path.expanduser("~")
    for base in ("miniforge3", "mambaforge", "miniconda3", "anaconda3", ".conda"):
        if os.name == "nt":
            p = os.path.join(home, base, "envs", env_name, "python.exe")
        else:
            p = os.path.join(home, base, "envs", env_name, "bin", "python")
        if os.path.isfile(p):
            return p
    if conda_exe and os.path.isfile(conda_exe):
        try:
            out = subprocess.check_output(
                [conda_exe, "run", "-n", env_name, "python", "-c", "import sys; print(sys.executable)"],
                stderr=subprocess.DEVNULL,
                universal_newlines=True,
                timeout=15,
            ).strip().splitlines()
            if out and os.path.isfile(out[-1].strip()):
                return out[-1].strip()
        except Exception:
            pass
    return None


def _miniforge_url():
    sys_name = platform.system()
    mach = platform.machine().lower()
    if sys_name == "Windows":
        return "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe"
    if sys_name == "Darwin":
        if mach in ("arm64", "aarch64"):
            return "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-MacOSX-arm64.sh"
        return "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-MacOSX-x86_64.sh"
    if mach in ("arm64", "aarch64"):
        return "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Linux-aarch64.sh"
    return "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Linux-x86_64.sh"


def _sudo_instructions():
    sys_name = platform.system()
    if sys_name == "Darwin":
        return (
            "macOS (Homebrew or python.org):\n"
            "  brew install python@3.12 python-tk@3.12\n"
            "  # Or download from https://www.python.org/downloads/macos/"
        )
    if sys_name == "Windows":
        return (
            "Windows (Command line with winget, or python.org installer):\n"
            "  winget install -e --id Python.Python.3.12\n"
            "  # Or download from https://www.python.org/downloads/ (check 'Add python.exe to PATH')"
        )
    if os.path.isfile("/etc/debian_version"):
        return (
            "Ubuntu / Debian / Mint (with sudo):\n"
            "  sudo apt update && sudo apt install -y python3 python3-tk python3-venv python3-pip\n"
            "  # If python3 is older than 3.10 on Ubuntu: add ppa:deadsnakes/ppa & install python3.12 python3.12-tk python3.12-venv"
        )
    if os.path.isfile("/etc/fedora-release") or os.path.isfile("/etc/redhat-release"):
        return (
            "Fedora / RHEL / Rocky / Alma (with sudo):\n"
            "  sudo dnf install -y python3 python3-tkinter python3-pip"
        )
    if os.path.isfile("/etc/arch-release"):
        return (
            "Arch / Manjaro (with sudo):\n"
            "  sudo pacman -S --needed python tk python-pip"
        )
    return (
        "Linux (with sudo / package manager):\n"
        "  Install Python 3.10+ with tkinter + venv + pip, or use the Conda/Miniforge route below."
    )


def _env_for_python(py_exe):
    try:
        sys.path.insert(0, APP_ROOT)
        import launch_autochemy
        return launch_autochemy.build_env_for_python(py_exe)
    except Exception:
        return dict(os.environ)


def _is_valid_python310_tk(py_exe, require_xft=True):
    if not py_exe or not os.path.isfile(py_exe):
        return False
    check_code = "import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)"
    if require_xft and platform.system() == "Linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        check_code = (
            "import sys, tkinter as tk; "
            "raise SystemExit(1) if sys.version_info[:2] < (3, 10) else None; "
            "r=tk.Tk(); r.withdraw(); "
            "fs=str(r.tk.call('::tk::pkgconfig', 'get', 'fontsystem') or '').lower(); "
            "r.destroy(); raise SystemExit(1 if fs in ('no-xft', 'x11', 'none', '') else 0)"
        )
    try:
        rc = subprocess.call(
            [py_exe, "-c", check_code],
            env=_env_for_python(py_exe),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return rc == 0
    except Exception:
        return False


def _has_required_modules(py_exe):
    if not _is_valid_python310_tk(py_exe):
        return False
    try:
        rc = subprocess.call(
            [py_exe, "-c", "import pandas, numpy, matplotlib, PIL, ase"],
            env=_env_for_python(py_exe),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return rc == 0
    except Exception:
        return False


def _refresh_windows_path():
    if os.name != "nt":
        return
    try:
        import winreg
        parts = []
        for hive, sub in (
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ):
            try:
                k = winreg.OpenKey(hive, sub)
                val, _ = winreg.QueryValueEx(k, "Path")
                winreg.CloseKey(k)
                if val:
                    parts.extend([os.path.expandvars(p) for p in val.split(";") if p.strip()])
            except OSError:
                pass
        if parts:
            existing = [p for p in os.environ.get("PATH", "").split(";") if p.strip()]
            merged = []
            seen = set()
            for p in parts + existing:
                low = p.lower()
                if low not in seen:
                    seen.add(low)
                    merged.append(p)
            os.environ["PATH"] = ";".join(merged)
    except Exception:
        pass


def _find_python310_on_system():
    _refresh_windows_path()
    try:
        sys.path.insert(0, APP_ROOT)
        import launch_autochemy
        cands = launch_autochemy.discover_all_pythons(APP_ROOT)
        probes = []
        for cand_exe, tag in cands:
            pr = launch_autochemy.probe_python(cand_exe, tag=tag)
            if pr:
                probes.append(pr)
        sel, mode, _diag = launch_autochemy.select_best_candidate(probes)
        if sel and mode in ("ready", "needs_deps"):
            return sel["exe"]
    except Exception:
        pass

    cands = []
    if os.name == "nt":
        for ver in ("314", "313", "312", "311", "310"):
            local_py = os.path.join(os.environ.get("LocalAppData", ""), "Programs", "Python", "Python" + ver, "python.exe")
            prog_py = os.path.join(os.environ.get("ProgramFiles", ""), "Python" + ver, "python.exe")
            cands.extend([local_py, prog_py])
        for cmd in ("python", "python3"):
            w = shutil.which(cmd)
            if w:
                cands.append(w)
    else:
        for cmd in ("python3.14", "python3.13", "python3.12", "python3.11", "python3.10", "python3", "python"):
            w = shutil.which(cmd)
            if w:
                cands.append(w)
        for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/home/linuxbrew/.linuxbrew/bin"):
            for cmd in ("python3.14", "python3.13", "python3.12", "python3.11", "python3.10", "python3"):
                cands.append(os.path.join(prefix, cmd))
        if platform.system() == "Darwin":
            fw = "/Library/Frameworks/Python.framework/Versions"
            if os.path.isdir(fw):
                for entry in sorted(os.listdir(fw), reverse=True):
                    cands.append(os.path.join(fw, entry, "bin", "python3"))

    seen = set()
    for c in cands:
        if not c or c in seen:
            continue
        seen.add(c)
        if _is_valid_python310_tk(c):
            return c
    return None


class SetupAssistantApp(object):
    def __init__(self, root, reason_text, out_path_file):
        self.root = root
        self.reason_text = reason_text
        self.out_path_file = out_path_file
        self.installing = False
        self.result_python = None

        self.ui_font, self.mono_font = _detect_ui_and_mono_fonts(self.root)

        self.root.title("AutoChemy - Environment Setup")
        self.root.geometry("740x640")
        self.root.minsize(640, 560)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(".", font=(self.ui_font, 10))
        style.configure("TLabelframe.Label", font=(self.ui_font, 10, "bold"))

        main = ttk.Frame(self.root, padding=16)
        main.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            main,
            text="Python 3.10+ with Tkinter is required to run AutoChemy",
            font=(self.ui_font, 13, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        ttk.Label(
            main,
            text=self.reason_text,
            wraplength=690,
            justify=tk.LEFT,
            foreground="#b91c1c",
            font=(self.ui_font, 10),
        ).pack(anchor="w", pady=(0, 10))

        # Route 1: sudo / Admin rights -> system Python + modules
        sudo_frame = ttk.LabelFrame(
            main,
            text="Route 1 — I Have sudo / Admin Rights (Install System Python + All Modules)",
            padding=10,
        )
        sudo_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(
            sudo_frame,
            text=(
                "Uses your OS command-line package manager (pkexec/sudo on Linux, Homebrew on macOS, winget on Windows)\n"
                "or lets you install Python from python.org, then automatically installs all missing AutoChemy libraries."
            ),
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        self.cmd_text = tk.Text(sudo_frame, height=4, wrap="word", font=(self.mono_font, 9))
        self.cmd_text.insert("1.0", _sudo_instructions())
        self.cmd_text.configure(state=tk.DISABLED)
        self.cmd_text.pack(fill=tk.X, pady=(0, 8))

        sudo_btns = ttk.Frame(sudo_frame)
        sudo_btns.pack(fill=tk.X)

        self.btn_admin_install = ttk.Button(
            sudo_btns,
            text="One-Click Install Python + Modules (sudo/Admin)",
            command=self._start_admin_install,
        )
        self.btn_admin_install.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_web = ttk.Button(
            sudo_btns,
            text="Open python.org Website",
            command=self._open_python_org,
        )
        self.btn_web.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_rescan = ttk.Button(
            sudo_btns,
            text="Re-scan Python & Install Modules",
            command=self._start_rescan_install,
        )
        self.btn_rescan.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            sudo_btns,
            text="Copy Commands",
            command=self._copy_commands,
        ).pack(side=tk.LEFT)

        # Route 2: No sudo / Admin rights -> Conda / Miniforge
        conda_frame = ttk.LabelFrame(
            main,
            text="Route 2 — No sudo / Admin Rights (Recommended User-Space Conda / Miniforge Route)",
            padding=10,
        )
        conda_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(
            conda_frame,
            text=(
                "Installs Miniforge (conda) in your user directory (or reuses an existing conda installation) and\n"
                "creates an isolated 'autochemy' environment with Python 3.12, Tkinter, and all required libraries."
            ),
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 8))

        self.btn_conda_install = ttk.Button(
            conda_frame,
            text="One-Click Install Miniforge + Conda 'autochemy' Env & Launch",
            command=self._start_miniforge_install,
        )
        self.btn_conda_install.pack(anchor="w")

        self.progress = ttk.Progressbar(main, mode="indeterminate")
        self.progress.pack(fill=tk.X, pady=(0, 8))

        log_frame = ttk.LabelFrame(main, text="Setup Log", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log = tk.Text(log_frame, height=8, wrap="word", font=(self.mono_font, 9))
        scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        bottom = ttk.Frame(main)
        bottom.pack(fill=tk.X, pady=(8, 0))
        self.btn_cancel = ttk.Button(bottom, text="Close", command=self._on_close)
        self.btn_cancel.pack(side=tk.RIGHT)

    def _set_busy(self, busy):
        self.installing = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in (self.btn_admin_install, self.btn_conda_install, self.btn_rescan):
            btn.configure(state=state)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _append_log(self, msg):
        def _do():
            self.log.insert(tk.END, msg.rstrip() + "\n")
            self.log.see(tk.END)
        self.root.after(0, _do)

    def _copy_commands(self):
        txt = _sudo_instructions()
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        messagebox.showinfo("Copied", "Install instructions copied to clipboard.", parent=self.root)

    def _open_python_org(self):
        self._append_log("Opening " + PYTHON_ORG_URL + " in browser...")
        try:
            webbrowser.open(PYTHON_ORG_URL)
        except Exception as exc:
            self._append_log("Could not open browser automatically: " + str(exc))
            messagebox.showinfo(
                "Python Website",
                "Please open this URL in your browser:\n\n" + PYTHON_ORG_URL,
                parent=self.root,
            )

    def _on_close(self):
        if self.installing:
            if not messagebox.askyesno(
                "Setup Running",
                "Environment setup is still running. Cancel and close?",
                parent=self.root,
            ):
                return
        self.root.destroy()

    def _run_logged(self, cmd, env=None):
        self._append_log("$ " + " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            errors="replace",
        )
        if proc.stdout is not None:
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    self._append_log(line)
        return proc.wait()

    def _install_modules_with_python(self, py_exe):
        if _has_required_modules(py_exe):
            self._append_log("All required libraries are already installed for: " + py_exe)
            return py_exe

        target_py = py_exe
        in_env = False
        try:
            out = subprocess.check_output(
                [py_exe, "-c", "import os, sys; print(1 if (sys.prefix != sys.base_prefix or os.environ.get('CONDA_PREFIX') or os.path.isdir(os.path.join(sys.prefix, 'conda-meta'))) else 0)"],
                env=_env_for_python(py_exe),
                universal_newlines=True,
            ).strip()
            in_env = (out == "1")
        except Exception:
            in_env = False

        if not in_env:
            venv_dir = os.path.join(APP_ROOT, ".venv")
            venv_py = os.path.join(venv_dir, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv_dir, "bin", "python")
            if not _is_valid_python310_tk(venv_py):
                self._append_log("Creating virtual environment in: " + venv_dir)
                rc = self._run_logged([py_exe, "-m", "venv", venv_dir], env=_env_for_python(py_exe))
                if rc == 0 and _is_valid_python310_tk(venv_py):
                    target_py = venv_py
            else:
                target_py = venv_py

        target_env = _env_for_python(target_py)
        install_script = os.path.join(APP_ROOT, "install_deps.py")
        if os.path.isfile(REQ_FILE):
            self._append_log("Installing AutoChemy dependencies using: " + target_py)
            if os.path.isfile(install_script):
                rc = self._run_logged([target_py, install_script, REQ_FILE, "--no-gui"], env=target_env)
            else:
                rc = self._run_logged([target_py, "-m", "pip", "install", "--prefer-binary", "-r", REQ_FILE], env=target_env)
            if rc != 0:
                rc = self._run_logged([target_py, "-m", "pip", "install", "--prefer-binary", "-r", REQ_FILE], env=target_env)
            if rc != 0 and not in_env:
                rc = self._run_logged([target_py, "-m", "pip", "install", "--user", "--prefer-binary", "-r", REQ_FILE], env=target_env)

        if not _has_required_modules(target_py):
            raise RuntimeError("Some AutoChemy libraries are still missing after pip installation.")
        return target_py

    def _finish_with_python(self, py_exe):
        self.result_python = py_exe
        if self.out_path_file:
            with open(self.out_path_file, "w", encoding="utf-8") as fh:
                fh.write(py_exe + "\n")
        self._append_log("Setup complete! Launching AutoChemy with:\n  " + py_exe)
        self.root.after(0, self._on_success)

    def _start_rescan_install(self):
        if self.installing:
            return
        self._set_busy(True)
        t = threading.Thread(target=self._worker_rescan_install)
        t.daemon = True
        t.start()

    def _worker_rescan_install(self):
        try:
            self._append_log("Scanning system for Python 3.10+ with Tkinter...")
            py_exe = _find_python310_on_system()
            if not py_exe:
                raise RuntimeError(
                    "Python 3.10+ with Tkinter was still not found.\n"
                    "Please complete installation from python.org / command line, or use Route 2 (Miniforge)."
                )
            self._append_log("Found compatible Python: " + py_exe)
            final_py = self._install_modules_with_python(py_exe)
            self._finish_with_python(final_py)
        except Exception as exc:
            self._append_log("ERROR: " + str(exc))
            self.root.after(0, lambda err=str(exc): self._on_error(err))

    def _start_admin_install(self):
        if self.installing:
            return
        self._set_busy(True)
        t = threading.Thread(target=self._worker_admin_install)
        t.daemon = True
        t.start()

    def _worker_admin_install(self):
        try:
            sys_name = platform.system()
            if sys_name == "Linux":
                elevate = shutil.which("pkexec")
                if not elevate and os.geteuid() != 0:
                    elevate = shutil.which("sudo") if sys.stdin and sys.stdin.isatty() else None
                if os.path.isfile("/etc/debian_version"):
                    pkg_script = (
                        "apt-get update && "
                        "apt-get install -y python3 python3-tk python3-venv python3-pip && "
                        "if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)'; then "
                        "apt-get install -y software-properties-common && "
                        "add-apt-repository -y ppa:deadsnakes/ppa && "
                        "apt-get update && "
                        "apt-get install -y python3.12 python3.12-tk python3.12-venv; "
                        "fi"
                    )
                elif os.path.isfile("/etc/fedora-release") or os.path.isfile("/etc/redhat-release"):
                    pkg_script = "dnf install -y python3 python3-tkinter python3-pip"
                elif os.path.isfile("/etc/arch-release"):
                    pkg_script = "pacman -S --noconfirm --needed python tk python-pip"
                else:
                    raise RuntimeError(
                        "Unsupported Linux package manager for automatic sudo install.\n"
                        "Use Route 2 (One-Click Miniforge) — it works on all Linux distributions without sudo."
                    )

                if os.geteuid() == 0:
                    cmd = ["sh", "-c", pkg_script]
                elif elevate:
                    cmd = [elevate, "sh", "-c", pkg_script]
                else:
                    raise RuntimeError(
                        "Neither pkexec (graphical sudo) nor an interactive sudo terminal is available.\n"
                        "Run the copied commands in a terminal, or use Route 2 (Miniforge)."
                    )
                self._append_log("Installing system Python + Tkinter + venv (sudo/pkexec)...")
                rc = self._run_logged(cmd)
                if rc != 0:
                    raise RuntimeError("System Python installation failed (exit code %s)." % rc)

            elif sys_name == "Darwin":
                brew = shutil.which("brew")
                if not brew:
                    self.root.after(0, self._open_python_org)
                    raise RuntimeError(
                        "Homebrew was not found. Opened python.org in your browser — install macOS Python 3.12, then click 'Re-scan Python & Install Modules'."
                    )
                self._append_log("Installing Python 3.12 + Tkinter via Homebrew...")
                rc = self._run_logged([brew, "install", "python@3.12", "python-tk@3.12"])
                if rc != 0:
                    raise RuntimeError("Homebrew installation failed (exit code %s)." % rc)

            elif sys_name == "Windows":
                installed_ok = False
                winget = shutil.which("winget")
                if winget:
                    self._append_log("Installing Python 3.12 via winget...")
                    rc = self._run_logged([
                        winget, "install", "-e", "--id", "Python.Python.3.12",
                        "--accept-package-agreements", "--accept-source-agreements",
                    ])
                    installed_ok = (rc == 0)

                if not installed_ok:
                    url = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe"
                    self._append_log("Downloading official Python 3.12 installer from:\n  " + url)
                    fd, inst_exe = tempfile.mkstemp(prefix="python312_", suffix=".exe")
                    os.close(fd)
                    try:
                        urllib.request.urlretrieve(url, inst_exe)
                        self._append_log("Running Python 3.12 installer...")
                        rc = self._run_logged([inst_exe, "/passive", "PrependPath=1", "Include_test=0"])
                        if rc != 0:
                            raise RuntimeError("Python 3.12 installer failed (exit code %s)." % rc)
                    finally:
                        try:
                            os.remove(inst_exe)
                        except OSError:
                            pass

            py_exe = _find_python310_on_system()
            if not py_exe:
                raise RuntimeError(
                    "Python installation finished, but Python 3.10+ with Tkinter could not be located."
                )
            final_py = self._install_modules_with_python(py_exe)
            self._finish_with_python(final_py)
        except Exception as exc:
            self._append_log("ERROR: " + str(exc))
            self.root.after(0, lambda err=str(exc): self._on_error(err))

    def _start_miniforge_install(self):
        if self.installing:
            return
        self._set_busy(True)
        t = threading.Thread(target=self._worker_miniforge_install)
        t.daemon = True
        t.start()

    def _worker_miniforge_install(self):
        try:
            conda_exe = _find_existing_conda()
            if conda_exe:
                self._append_log("Found existing conda: " + conda_exe)
            else:
                url = _miniforge_url()
                home = os.path.expanduser("~")
                prefix = os.path.join(home, "miniforge3")
                self._append_log("Downloading Miniforge from:\n  " + url)
                suffix = ".exe" if os.name == "nt" else ".sh"
                fd, installer_path = tempfile.mkstemp(prefix="miniforge_", suffix=suffix)
                os.close(fd)
                try:
                    urllib.request.urlretrieve(url, installer_path)
                    self._append_log("Installing Miniforge into: " + prefix)
                    if os.name == "nt":
                        rc = self._run_logged([
                            installer_path,
                            "/InstallationType=JustMe",
                            "/AddToPath=0",
                            "/RegisterPython=0",
                            "/S",
                            "/D=" + prefix,
                        ])
                        conda_exe = os.path.join(prefix, "Scripts", "conda.exe")
                    else:
                        os.chmod(installer_path, 0o755)
                        rc = self._run_logged(["sh", installer_path, "-b", "-u", "-p", prefix])
                        conda_exe = os.path.join(prefix, "bin", "conda")
                    if rc != 0 or not os.path.isfile(conda_exe):
                        raise RuntimeError("Miniforge installation failed (exit code %s)." % rc)
                finally:
                    try:
                        os.remove(installer_path)
                    except OSError:
                        pass

            pkgs = _conda_packages()
            env_py = _conda_env_python(conda_exe, "autochemy")
            if env_py:
                self._append_log("Found existing 'autochemy' environment: " + env_py)
                cmd = [
                    conda_exe, "install", "-n", "autochemy", "--override-channels", "-c", "conda-forge", "-y",
                ] + pkgs
            else:
                self._append_log("Creating 'autochemy' conda environment (Python 3.12 + conda-forge Xft Tk)...")
                cmd = [
                    conda_exe, "create", "-n", "autochemy", "--override-channels", "-c", "conda-forge", "-y",
                ] + pkgs

            rc = self._run_logged(cmd)
            env_py = _conda_env_python(conda_exe, "autochemy")
            if rc != 0 or not env_py or not os.path.isfile(env_py):
                raise RuntimeError("Failed to create 'autochemy' conda environment (exit code %s)." % rc)

            self._finish_with_python(env_py)
        except Exception as exc:
            self._append_log("ERROR: " + str(exc))
            self.root.after(0, lambda err=str(exc): self._on_error(err))

    def _on_success(self):
        self._set_busy(False)
        messagebox.showinfo(
            "Setup Complete",
            "Environment setup succeeded!\n\nAutoChemy will open now.",
            parent=self.root,
        )
        self.root.destroy()

    def _on_error(self, err):
        self._set_busy(False)
        messagebox.showerror(
            "Setup Failed",
            err,
            parent=self.root,
        )


def main():
    reason = "AutoChemy needs Python 3.10+ with Tkinter."
    out_file = ""
    if len(sys.argv) >= 2 and sys.argv[1].strip():
        reason = sys.argv[1].strip()
    if len(sys.argv) >= 3 and sys.argv[2].strip():
        out_file = sys.argv[2].strip()

    root = tk.Tk()
    app = SetupAssistantApp(root, reason, out_file)
    root.mainloop()
    if app.result_python:
        print("AUTOCHEMY_PYTHON=" + app.result_python)
        sys.exit(0)
    sys.exit(1)


if __name__ == "__main__":
    main()
