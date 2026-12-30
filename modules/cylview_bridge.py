"""Legal CYLview bridge: ACV orientation sync, external launcher, and citations.

This module never bundles or copies CYLview code or binaries. It launches only
the user's locally installed CYLview executable with a pre-rotated temporary
``.xyz`` file matching AutoChemyViewer's camera orientation, and provides
explicit academic attribution for Claude Y. Legault's CYLview.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import time
import webbrowser
import numpy as np

from modules.software_manager import SoftwareManager, SoftwarePathDialog


CYLVIEW_CREDITS = {
    "key": "cylview",
    "name": "CYLview (CYLview20 / CYLview26)",
    "author": "Claude Y. Legault, Université de Sherbrooke",
    "url": "https://www.cylview.org",
    "acs": (
        "Legault, C. Y. CYLview20 / CYLview26; Université de Sherbrooke, "
        "2020–2026 (https://www.cylview.org)."
    ),
    "bibtex": (
        "@misc{cylview,\n"
        "  author = {Legault, Claude Y.},\n"
        "  title = {{CYLview20 / CYLview26}},\n"
        "  institution = {Universit{\\'e} de Sherbrooke},\n"
        "  year = {2026},\n"
        "  url = {https://www.cylview.org}\n"
        "}"
    ),
}

AUTOCHEMY_CREDITS = {
    "key": "autochemy",
    "name": "AutoChemy — Computational Chemistry Suite",
    "author": "Nitish Kumar Singh, Saurabh Singh Negi, Anson Thomas",
    "url": "https://github.com/NitishAuto/Autochemy",
    "acs": (
        "Singh, N. K.; Negi, S. S.; Thomas, A. AutoChemy: Computational Chemistry Suite, 2026 "
        "(https://github.com/NitishAuto/Autochemy)."
    ),
    "bibtex": (
        "@software{autochemy,\n"
        "  author = {Singh, Nitish Kumar and Negi, Saurabh Singh and Thomas, Anson},\n"
        "  year = {2026},\n"
        "  title = {{AutoChemy: Computational Chemistry Suite}},\n"
        "  url = {https://github.com/NitishAuto/Autochemy}\n"
        "}"
    ),
}

RESHIKI_CREDITS = {
    "key": "reshiki",
    "name": "ReShiki — Open-Source Chemical Structure Editor",
    "author": "Ryuichi Shimogawa (MIT / Apache-2.0)",
    "url": "https://reshiki.com",
    "acs": (
        "Shimogawa, R. ReShiki: Open-Source Chemical Structure Editor "
        "(https://reshiki.com; https://github.com/Ameyanagi/ReShiki)."
    ),
    "bibtex": (
        "@software{reshiki,\n"
        "  author = {Shimogawa, Ryuichi},\n"
        "  title = {{ReShiki: Publication-Quality Chemical Structure Editor}},\n"
        "  url = {https://github.com/Ameyanagi/ReShiki}\n"
        "}"
    ),
}

_CREDIT_REGISTRY = {
    "cylview": CYLVIEW_CREDITS,
    "reshiki": RESHIKI_CREDITS,
    "autochemy": AUTOCHEMY_CREDITS,
}

_UNICODE_MINUSES = ("\u2212", "\u2013", "\u2014", "\u2012", "\u2010", "\uff0d")
LAST_EXPORTED_XYZ: str = ""


def _format_element_symbol(sym: str) -> str:
    """Format element symbol in standard chemical casing (e.g. 'CL' -> 'Cl')."""
    cleaned = re.sub(r"[^A-Za-z]", "", str(sym or "").strip())
    if not cleaned:
        return "X"
    return cleaned[0].upper() + cleaned[1:].lower()


def _normalize_numeric_text(text: str) -> str:
    for ch in _UNICODE_MINUSES:
        if ch in text:
            text = text.replace(ch, "-")
    return text


def rotation_matrix_from_acv(yaw: float, pitch: float, roll: float = 0.0) -> np.ndarray:
    """Return the exact right-handed 3x3 rotation matrix matching AutoChemyViewer._project."""
    cy, sy = math.cos(float(yaw)), math.sin(float(yaw))
    cp, sp = math.cos(float(pitch)), math.sin(float(pitch))
    rot = np.array(
        [
            [cy, 0.0, sy],
            [sy * sp, cp, -cy * sp],
            [-sy * cp, sp, cy * cp],
        ],
        dtype=float,
    )
    if abs(float(roll)) > 1.0e-12:
        cr, sr = math.cos(float(roll)), math.sin(float(roll))
        rz = np.array(
            [
                [cr, -sr, 0.0],
                [sr, cr, 0.0],
                [0.0, 0.0, 1.0],
            ],
            dtype=float,
        )
        rot = rz @ rot
    return rot


def apply_acv_orientation(
    rows,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
) -> list[tuple[str, float, float, float]]:
    """Center coordinates at their centroid and rotate to match ACV's camera view."""
    clean_rows = [(str(sym), float(x), float(y), float(z)) for sym, x, y, z in (rows or [])]
    if not clean_rows:
        return []
    coords = np.array([[x, y, z] for _, x, y, z in clean_rows], dtype=float)
    centroid = coords.mean(axis=0)
    rot = rotation_matrix_from_acv(yaw, pitch, roll)
    rotated = (coords - centroid) @ rot.T
    return [
        (sym, float(rotated[idx, 0]), float(rotated[idx, 1]), float(rotated[idx, 2]))
        for idx, (sym, _, _, _) in enumerate(clean_rows)
    ]


def _sanitize_filename_stem(title: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", (title or "structure").strip()).strip("._-")
    return stem[:64] or "structure"


def _default_export_dir() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo_root, "AutoChemy_User_Data", "cylview_exports")


def write_oriented_xyz(
    rows,
    *,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    title: str = "structure",
    out_dir: str | None = None,
    clean_dir: bool = False,
) -> str:
    """Write an .xyz file pre-rotated to match ACV's camera orientation."""
    clean_rows = [(str(sym), float(x), float(y), float(z)) for sym, x, y, z in (rows or [])]
    if not clean_rows:
        raise ValueError("Cannot write XYZ export from empty coordinates.")

    if abs(float(yaw)) > 1.0e-9 or abs(float(pitch)) > 1.0e-9 or abs(float(roll)) > 1.0e-9:
        out_rows = apply_acv_orientation(clean_rows, yaw=yaw, pitch=pitch, roll=roll)
    else:
        out_rows = clean_rows

    target_dir = out_dir or _default_export_dir()
    os.makedirs(target_dir, exist_ok=True)
    if clean_dir:
        for fn in os.listdir(target_dir):
            if fn.lower().endswith(".xyz"):
                try:
                    os.remove(os.path.join(target_dir, fn))
                except OSError:
                    pass
    stem = _sanitize_filename_stem(title)
    if clean_dir:
        out_path = os.path.join(target_dir, f"{stem}_acv.xyz")
    else:
        stamp = int(time.time() * 1000) % 1000000
        out_path = os.path.join(target_dir, f"{stem}_acv_{stamp}.xyz")

    lines = [
        str(len(out_rows)),
        f"AutoChemy ACV-oriented export | source={title or 'structure'} | yaw={yaw:.4f} pitch={pitch:.4f}",
    ]
    for sym, x, y, z in out_rows:
        lines.append(f"{_format_element_symbol(sym):<4s} {x:16.8f} {y:16.8f} {z:16.8f}")

    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    global LAST_EXPORTED_XYZ
    LAST_EXPORTED_XYZ = out_path
    return out_path


def parse_xyz_text(text: str) -> list[tuple[str, float, float, float]]:
    """Parse standard XYZ text or bare 'Elem x y z' coordinate lines."""
    norm = _normalize_numeric_text(text or "")
    lines = [ln.strip() for ln in norm.splitlines() if ln.strip()]
    if not lines:
        return []

    coord_lines = lines
    try:
        natoms = int(lines[0].split()[0])
        if len(lines) >= 2 + natoms:
            # Skip atom count and comment line in standard XYZ format.
            coord_lines = lines[2 : 2 + natoms]
    except (ValueError, IndexError):
        pass

    rows: list[tuple[str, float, float, float]] = []
    for ln in coord_lines:
        parts = ln.split()
        if len(parts) < 4:
            continue
        sym = re.sub(r"[^A-Za-z]", "", parts[0])
        if not sym:
            continue
        try:
            x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
        except ValueError:
            continue
        rows.append((sym, x, y, z))
    return rows


def parse_xyz_file(path: str) -> list[tuple[str, float, float, float]]:
    """Read coordinates from an XYZ file or via ASE for .out/.log/.mol/.sdf files."""
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(f"Structure file not found: {path}")

    ext = os.path.splitext(path)[1].lower()
    if ext in (".xyz", ".coord", ".txt", ""):
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            rows = parse_xyz_text(handle.read())
        if rows:
            return rows

    try:
        from ase.io import read as ase_read

        atoms = ase_read(path, index=-1)
        syms = atoms.get_chemical_symbols()
        pos = atoms.get_positions()
        return [(str(s), float(p[0]), float(p[1]), float(p[2])) for s, p in zip(syms, pos)]
    except Exception:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            rows = parse_xyz_text(handle.read())
        if rows:
            return rows
        raise


def _macos_app_bundle_for(exe_path: str) -> str | None:
    norm = os.path.abspath(exe_path)
    marker = ".app" + os.sep
    idx = norm.lower().find(marker.lower())
    if idx != -1:
        return norm[: idx + 4]
    if norm.lower().endswith(".app") and os.path.isdir(norm):
        return norm
    return None


def _show_cylview_missing_dialog(parent=None, on_fallback_studio=None):
    import tkinter as tk
    from tkinter import ttk

    win = tk.Toplevel(parent)
    win.title("CYLview Not Found")
    win.geometry("540x300")
    win.resizable(False, False)
    if parent is not None:
        try:
            win.transient(parent.winfo_toplevel())
        except Exception:
            pass
    win.grab_set()

    frame = ttk.Frame(win, padding=18)
    frame.pack(fill=tk.BOTH, expand=True)

    ttk.Label(
        frame,
        text="CYLview Executable Not Found",
        font=("TkDefaultFont", 12, "bold"),
    ).pack(anchor="w", pady=(0, 8))

    msg = (
        "AutoChemy does not bundle CYLview (by Claude Y. Legault, Université de Sherbrooke) "
        "in order to respect its distribution license.\n\n"
        "You can either:\n"
        "1. Download CYLview from cylview.org and configure its path in Software Paths.\n"
        "2. Render the exact same orientation directly inside AutoChemy's Publication Studio."
    )
    ttk.Label(frame, text=msg, wraplength=500, justify=tk.LEFT).pack(fill=tk.X, pady=(0, 16))

    btns = ttk.Frame(frame)
    btns.pack(fill=tk.X, pady=(8, 0))

    ttk.Button(
        btns,
        text="Open cylview.org",
        command=lambda: webbrowser.open(CYLVIEW_CREDITS["url"]),
    ).pack(side=tk.LEFT, padx=(0, 6))

    def _configure_path():
        win.destroy()
        SoftwarePathDialog(parent)

    ttk.Button(btns, text="Configure CYLview Path...", command=_configure_path).pack(
        side=tk.LEFT, padx=6
    )

    if callable(on_fallback_studio):
        def _use_studio():
            win.destroy()
            on_fallback_studio()

        ttk.Button(
            btns,
            text="Render in Publication Studio",
            command=_use_studio,
        ).pack(side=tk.LEFT, padx=6)

    ttk.Button(btns, text="Close", command=win.destroy).pack(side=tk.RIGHT)


def _is_cylview26(exe_path: str) -> bool:
    return "cylview26" in (exe_path or "").lower()


def launch_cylview(
    rows,
    *,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    title: str = "structure",
    parent=None,
    on_fallback_studio=None,
) -> bool:
    """Export an ACV-oriented .xyz and launch the user's local CYLview installation."""
    if not rows:
        return False

    exe_path = SoftwareManager.get_cylview_path()
    if not exe_path:
        if parent is not None:
            _show_cylview_missing_dialog(parent=parent, on_fallback_studio=on_fallback_studio)
        return False

    is_v26 = _is_cylview26(exe_path)
    if is_v26:
        # CYLview26 accepts a working directory as argv[1] for its File Browser, not an .xyz file.
        active_dir = os.path.join(_default_export_dir(), "active")
        xyz_path = write_oriented_xyz(
            rows, yaw=yaw, pitch=pitch, roll=roll, title=title, out_dir=active_dir, clean_dir=True
        )
        launch_target = active_dir
        work_dir = active_dir
    else:
        xyz_path = write_oriented_xyz(rows, yaw=yaw, pitch=pitch, roll=roll, title=title)
        launch_target = xyz_path
        work_dir = os.path.dirname(xyz_path)

    if sys.platform == "darwin":
        if os.path.isfile(exe_path):
            subprocess.Popen([exe_path, launch_target], cwd=work_dir)
            return True
        bundle = _macos_app_bundle_for(exe_path)
        if bundle:
            subprocess.Popen(["open", "-n", "-a", bundle, "--args", launch_target], cwd=work_dir)
            return True

    subprocess.Popen([exe_path, launch_target], cwd=work_dir)
    return True


def show_publication_citations_dialog(parent=None, active_tools=("cylview", "reshiki", "autochemy")):
    """Display attribution & copy-ready ACS/BibTeX citations for CYLview, ReShiki, and AutoChemy."""
    import tkinter as tk
    from tkinter import ttk

    win = tk.Toplevel(parent)
    win.title("Publication Studio — Credits & Citations")
    win.geometry("680x560")
    win.minsize(580, 360)
    if parent is not None:
        try:
            win.transient(parent.winfo_toplevel())
        except Exception:
            pass

    outer = ttk.Frame(win, padding=16)
    outer.pack(fill=tk.BOTH, expand=True)

    ttk.Label(
        outer,
        text="Software Attribution & Citations",
        font=("TkDefaultFont", 13, "bold"),
    ).pack(anchor="w", pady=(0, 4))
    ttk.Label(
        outer,
        text="Please credit the authors below when publishing figures generated or exported with Publication Studio.",
        wraplength=630,
    ).pack(anchor="w", pady=(0, 10))

    status_var = tk.StringVar(value="")

    def _copy_to_clipboard(text: str, label: str):
        try:
            win.clipboard_clear()
            win.clipboard_append(text)
            win.update_idletasks()
            status_var.set(f"Copied {label} to clipboard.")
        except Exception:
            status_var.set("Could not access clipboard.")

    for key in active_tools:
        entry = _CREDIT_REGISTRY.get(key)
        if not entry:
            continue
        card = ttk.LabelFrame(outer, text=entry["name"], padding=10)
        card.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(card, text=f"Author / Group: {entry['author']}").pack(anchor="w")
        ttk.Label(card, text=entry["acs"], wraplength=610, justify=tk.LEFT).pack(
            anchor="w", pady=(4, 8)
        )

        row = ttk.Frame(card)
        row.pack(fill=tk.X)
        ttk.Button(
            row,
            text="Copy ACS Citation",
            command=lambda t=entry["acs"], n=entry["name"]: _copy_to_clipboard(t, f"{n} ACS citation"),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            row,
            text="Copy BibTeX",
            command=lambda t=entry["bibtex"], n=entry["name"]: _copy_to_clipboard(t, f"{n} BibTeX"),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            row,
            text="Open Website",
            command=lambda u=entry["url"]: webbrowser.open(u),
        ).pack(side=tk.RIGHT)

    footer = ttk.Frame(outer)
    footer.pack(fill=tk.X, side=tk.BOTTOM, pady=(6, 0))
    ttk.Label(footer, textvariable=status_var).pack(side=tk.LEFT)
    ttk.Button(footer, text="Close", command=win.destroy).pack(side=tk.RIGHT)
    return win
