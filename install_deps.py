"""
Cross-platform dependency installer for AutoChemy.

Installs packages from requirements.txt with --prefer-binary, PEP 668 and
non-admin (--user) fallbacks, full setup logging, real-time progress display,
and strict verification of core imports before returning exit code 0.
"""

import os
import subprocess
import sys
import threading
import time

APP_ROOT = os.path.dirname(os.path.abspath(__file__))
CORE_REQUIREMENTS = [
    "pandas>=2.0",
    "numpy>=1.24",
    "matplotlib>=3.7",
    "pillow>=10.0",
    "ase>=3.26",
]
OPTIONAL_REQUIREMENTS = ["paramiko>=3.4"]


def _log_path():
    user_data = os.path.join(APP_ROOT, "AutoChemy_User_Data")
    try:
        if not os.path.isdir(user_data):
            os.makedirs(user_data)
    except OSError:
        pass
    return os.path.join(user_data, "autochemy_setup.log")


def _run_pip_logged(args, log_fh, on_line=None):
    cmd = [sys.executable, "-m", "pip"] + list(args)
    header = "$ " + " ".join(cmd)
    log_fh.write(header + "\n")
    log_fh.flush()
    if on_line:
        on_line(header)

    kw = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "universal_newlines": True,
        "errors": "replace",
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = subprocess.Popen(cmd, **kw)
    lines = []
    if proc.stdout is not None:
        for line in proc.stdout:
            s = line.rstrip("\r\n")
            lines.append(s)
            log_fh.write(s + "\n")
            log_fh.flush()
            if on_line and s:
                on_line(s)
    rc = proc.wait()
    return rc, "\n".join(lines)


def _verify_core_imports():
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "universal_newlines": True}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run(
        [sys.executable, "-c", "import pandas, numpy, matplotlib, PIL, ase"],
        **kw
    )
    return proc.returncode == 0, (proc.stdout or "").strip()


def _pip_install_with_fallbacks(pip_targets, log_fh, on_line=None):
    rc, out = _run_pip_logged(["install", "--prefer-binary"] + pip_targets, log_fh, on_line)
    if rc == 0:
        return True, out

    low = out.lower()
    if "externally-managed-environment" in low:
        rc, out = _run_pip_logged(
            ["install", "--user", "--break-system-packages", "--prefer-binary"] + pip_targets,
            log_fh, on_line,
        )
        if rc == 0:
            return True, out
        rc, out = _run_pip_logged(
            ["install", "--break-system-packages", "--prefer-binary"] + pip_targets,
            log_fh, on_line,
        )
        if rc == 0:
            return True, out

    if any(k in low for k in ("permissionerror", "access is denied", "winerror 5", "permission denied", "could not install packages due to an oserror")):
        rc, out = _run_pip_logged(
            ["install", "--user", "--prefer-binary"] + pip_targets,
            log_fh, on_line,
        )
        if rc == 0:
            return True, out

    return False, out


def perform_install(req_file, on_line=None):
    """Run pip install and verify core AutoChemy imports. Returns (success, error_message)."""
    log_file = _log_path()
    error_output = ""
    try:
        with open(log_file, "w", encoding="utf-8", errors="replace") as log_fh:
            log_fh.write("=== AutoChemy Dependency Setup ===\n")
            log_fh.write("Timestamp: %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            log_fh.write("Python:    %s\n" % sys.executable)
            log_fh.write("Req file:  %s\n\n" % req_file)
            log_fh.flush()

            rc, _ = _run_pip_logged(["--version"], log_fh, on_line)
            if rc != 0:
                if on_line:
                    on_line("Bootstrapping pip via ensurepip...")
                subprocess.call(
                    [sys.executable, "-m", "ensurepip", "--upgrade"],
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                )

            if sys.prefix != sys.base_prefix:
                _run_pip_logged(["install", "--upgrade", "pip"], log_fh, on_line)

            targets = ["-r", req_file] if os.path.isfile(req_file) else list(CORE_REQUIREMENTS + OPTIONAL_REQUIREMENTS)
            ok, out = _pip_install_with_fallbacks(targets, log_fh, on_line)

            if not ok:
                # Fallback: install the 5 core requirements first so an optional wheel (e.g. paramiko) doesn't block launch.
                if on_line:
                    on_line("Retrying core libraries individually...")
                ok_core, out_core = _pip_install_with_fallbacks(CORE_REQUIREMENTS, log_fh, on_line)
                if ok_core:
                    _pip_install_with_fallbacks(OPTIONAL_REQUIREMENTS, log_fh, on_line)
                out = out_core if out_core else out

            verified, verify_err = _verify_core_imports()
            log_fh.write("\nVerification passed: %s\n" % verified)
            if verify_err:
                log_fh.write(verify_err + "\n")

            if verified:
                return True, ""

            tail = "\n".join((out or verify_err or "Unknown installation error.").splitlines()[-18:])
            error_output = "%s\n\nFull log saved to:\n%s" % (tail, log_file)
            return False, error_output
    except Exception as exc:
        return False, "%s\n\nLog: %s" % (exc, log_file)


def main():
    args = [a for a in sys.argv[1:] if a != "--no-gui"]
    no_gui = ("--no-gui" in sys.argv[1:])
    req_file = args[0] if args else os.path.join(APP_ROOT, "requirements.txt")

    if no_gui:
        ok, err = perform_install(req_file, on_line=lambda ln: print(ln, flush=True))
        if not ok:
            print(err, file=sys.stderr)
        sys.exit(0 if ok else 1)

    try:
        import tkinter as tk
        from tkinter import ttk, messagebox
    except Exception:
        ok, err = perform_install(req_file, on_line=lambda ln: print(ln, flush=True))
        if not ok:
            print(err, file=sys.stderr)
        sys.exit(0 if ok else 1)

    root = tk.Tk()
    root.title("AutoChemy Setup")

    try:
        sys.path.insert(0, APP_ROOT)
        from modules import app_theme
        app_theme.configure_default_fonts(root)
        ui_font = app_theme.DEFAULT_FONT_FAMILY
    except Exception:
        ui_font = "TkDefaultFont"

    w, h = 560, 320
    ws = root.winfo_screenwidth()
    hs = root.winfo_screenheight()
    x = max(0, int((ws / 2) - (w / 2)))
    y = max(0, int((hs / 2) - (h / 2)))
    root.geometry("%dx%d+%d+%d" % (w, h, x, y))
    root.resizable(False, False)

    style = ttk.Style()
    if "clam" in style.theme_names():
        style.theme_use("clam")

    content = ttk.Frame(root, padding=20)
    content.pack(expand=True, fill=tk.BOTH)

    ttk.Label(
        content,
        text="AutoChemy — Installing Required Libraries",
        foreground="#0b5cab",
        font=(ui_font, 13, "bold"),
    ).pack(anchor="w", pady=(0, 6))

    ttk.Label(
        content,
        text="Installing Pandas, NumPy, Matplotlib, Pillow, ASE, and Paramiko using:\n" + sys.executable,
        font=(ui_font, 9),
        justify=tk.LEFT,
        wraplength=510,
    ).pack(anchor="w", pady=(0, 10))

    progress = ttk.Progressbar(content, mode="indeterminate", length=510)
    progress.pack(fill=tk.X, pady=(0, 10))
    progress.start(12)

    log_box = tk.Text(content, height=7, wrap="word", font=("TkFixedFont", 8))
    log_box.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

    lbl_status = ttk.Label(content, text="Preparing pip installer...", font=(ui_font, 9, "italic"))
    lbl_status.pack(anchor="w")

    state = {"exit_code": 1}

    def append_line(line):
        def _ui():
            try:
                log_box.insert(tk.END, line + "\n")
                log_box.see(tk.END)
                lbl_status.config(text=line[:85])
            except Exception:
                pass
        try:
            root.after(0, _ui)
        except Exception:
            pass

    def finish(success, error_output=""):
        state["exit_code"] = 0 if success else 1
        try:
            progress.stop()
        except Exception:
            pass
        if not success and error_output:
            try:
                messagebox.showerror(
                    "AutoChemy Setup Failed",
                    "Failed to install required Python libraries:\n\n" + error_output,
                    parent=root,
                )
            except Exception:
                print(error_output, file=sys.stderr)
        try:
            root.quit()
            root.destroy()
        except Exception:
            pass

    def worker():
        ok, err = perform_install(req_file, on_line=append_line)
        try:
            root.after(0, lambda: finish(ok, err))
        except Exception:
            state["exit_code"] = 0 if ok else 1

    t = threading.Thread(target=worker)
    t.daemon = True
    t.start()

    root.mainloop()
    sys.exit(state["exit_code"])


if __name__ == "__main__":
    main()
