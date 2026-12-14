import os
import sys
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, messagebox


def _run_pip(args):
    return subprocess.run(
        [sys.executable, "-m", "pip", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )


def install_packages(req_file, window):
    success = False
    error_output = ""
    try:
        # Ensure pip exists if Python was installed without it
        chk = _run_pip(["--version"])
        if chk.returncode != 0:
            subprocess.run(
                [sys.executable, "-m", "ensurepip", "--upgrade"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )

        # Only upgrade pip inside a virtual environment; ignore failures on system pip
        if sys.prefix != sys.base_prefix:
            _run_pip(["install", "--upgrade", "pip"])

        result = _run_pip(["install", "-r", req_file])
        if result.returncode != 0:
            out = result.stdout or ""
            # Handle PEP 668 externally-managed-environment on modern Linux/macOS
            if "externally-managed-environment" in out:
                result = _run_pip(["install", "--user", "--break-system-packages", "-r", req_file])
                if result.returncode != 0:
                    result = _run_pip(["install", "--break-system-packages", "-r", req_file])

        if result.returncode == 0:
            success = True
        else:
            error_output = (result.stdout or "Unknown pip installation error.").strip()
    except Exception as exc:
        error_output = str(exc)

    window.after(0, lambda: finish(window, success, error_output))


def finish(window, success, error_output=""):
    if not success and error_output:
        tail = "\n".join(error_output.splitlines()[-20:])
        try:
            messagebox.showerror(
                "AutoChemy Setup Failed",
                f"Failed to install dependencies:\n\n{tail}",
                parent=window,
            )
        except Exception:
            print(error_output, file=sys.stderr)
    window.destroy()
    sys.exit(0 if success else 1)


def main():
    req_file = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "requirements.txt"
    )

    root = tk.Tk()
    root.title("AutoChemy Setup")

    try:
        from modules import app_theme
        app_theme.configure_default_fonts(root)
        ui_font = app_theme.DEFAULT_FONT_FAMILY
    except Exception:
        ui_font = "TkDefaultFont"

    # Calculate screen center for window
    w, h = 480, 220
    ws = root.winfo_screenwidth()
    hs = root.winfo_screenheight()
    x = int((ws / 2) - (w / 2))
    y = int((hs / 2) - (h / 2))
    root.geometry(f"{w}x{h}+{x}+{y}")

    # Borderless window for a splash screen look
    root.overrideredirect(True)

    # Main container with a blue border
    frame = tk.Frame(root, bg="#ffffff", highlightbackground="#0b5cab", highlightthickness=2)
    frame.pack(fill=tk.BOTH, expand=True)

    style = ttk.Style()
    if "clam" in style.theme_names():
        style.theme_use("clam")

    content = tk.Frame(frame, bg="#ffffff")
    content.pack(expand=True, fill=tk.BOTH, padx=30, pady=25)

    lbl_title = tk.Label(content, text="AutoChemy Setup", fg="#0b5cab", bg="#ffffff", font=(ui_font, 14, "bold"))
    lbl_title.pack(pady=(0, 10))

    lbl_desc = tk.Label(
        content,
        text="Installing required libraries (Pandas, Numpy, Matplotlib, Pillow, ASE)\n"
             "This may take a few minutes depending on your internet speed.",
        bg="#ffffff",
        fg="#555555",
        font=(ui_font, 10),
        justify=tk.CENTER,
    )
    lbl_desc.pack(pady=(0, 15))

    # Animated text frames mimicking a GIF
    frames = [
        "Synthesizing packages .  ",
        "Synthesizing packages .. ",
        "Synthesizing packages ...",
        "Synthesizing packages  . ",
    ]
    lbl_anim = tk.Label(content, text=frames[0], bg="#ffffff", fg="#e67e22", font=(ui_font, 10, "bold"))
    lbl_anim.pack(pady=(0, 15))

    def update_anim(index):
        lbl_anim.config(text=frames[index % len(frames)])
        root.after(400, update_anim, index + 1)

    update_anim(0)

    progress = ttk.Progressbar(content, mode="indeterminate", length=350)
    progress.pack()
    progress.start(10)

    # Start the installation in a background thread so UI stays responsive
    t = threading.Thread(target=install_packages, args=(req_file, root))
    t.daemon = True
    t.start()

    root.mainloop()


if __name__ == "__main__":
    main()
