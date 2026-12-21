"""Interactive TURBOMOLE & Molden excited-state vibrational frequency viewer.

Supports native TURBOMOLE frequency outputs (vibspectrum, vib_normal_modes,
aoforce.out, NumForce.out, control, coord — including BACK/ and BACK/numforce/)
as well as Molden (.molden / molden.input) files, with interactive 3D playback,
rotation while animating, freeze/phase scrubbing, normal-mode arrows, and
distorted geometry export (.xyz, TURBOMOLE coord, +/- pair, and Input Creator).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from modules import app_theme
from modules import turbomole_dialogs as filedialog
from modules.autochemy_viewer import AutoChemyViewer

BOHR_TO_ANG = 0.529177210903
_NUM_RE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DdEe][+-]?\d+)?"


# ======================================================================
# Data model & pure geometry helpers
# ======================================================================

@dataclass
class VibMode:
    index: int                                 # 1-based mode index
    frequency: float                           # cm^-1 (negative = imaginary)
    symmetry: str = ""                         # e.g. "a", "a'", "a''"
    ir_intensity: float = 0.0                  # km/mol
    ir_active: str = ""                        # YES / NO / -
    raman_active: str = ""                     # YES / NO / -
    vector: List[Tuple[float, float, float]] = field(default_factory=list)
    is_tr_rot: bool = False                    # ~0 cm^-1 translational/rotational mode

    @property
    def is_imaginary(self) -> bool:
        return (not self.is_tr_rot) and (self.frequency < -1e-2)

    @property
    def has_vector(self) -> bool:
        return bool(self.vector) and any(
            dx * dx + dy * dy + dz * dz > 1e-14 for dx, dy, dz in self.vector
        )


@dataclass
class FreqDataset:
    source_path: str
    title: str
    atoms: List[Tuple[str, float, float, float]]   # (Element, x_ang, y_ang, z_ang)
    modes: List[VibMode]
    zpe_hartree: Optional[float] = None
    source_kind: str = "turbomole"                 # "turbomole" | "molden"
    notes: List[str] = field(default_factory=list)

    @property
    def imaginary_modes(self) -> List[VibMode]:
        return [m for m in self.modes if m.is_imaginary]

    @property
    def vibrational_modes(self) -> List[VibMode]:
        return [m for m in self.modes if not m.is_tr_rot]


def _cap_elem(sym: str) -> str:
    s = re.sub(r"[^A-Za-z]", "", (sym or "").strip())
    if not s:
        return "X"
    return s[0].upper() + s[1:].lower()


def _parse_float(tok: str) -> float:
    return float(tok.replace("D", "E").replace("d", "e"))


def _max_atom_vec_norm(vector: Sequence[Tuple[float, float, float]]) -> float:
    best = 0.0
    for dx, dy, dz in vector:
        n = math.sqrt(dx * dx + dy * dy + dz * dz)
        if n > best:
            best = n
    return best


def compute_distorted_atoms(
    atoms: Sequence[Tuple[str, float, float, float]],
    vector: Sequence[Tuple[float, float, float]],
    phase: float,
    amplitude_ang: float,
) -> Tuple[List[Tuple[str, float, float, float]], float, float]:
    """Return (distorted_atoms, max_shift_ang, rmsd_ang).

    ``amplitude_ang`` sets the maximum single-atom displacement (in Angstrom) at
    ``|phase| == 1.0``, making distortions intuitive and consistent across any
    molecule size.
    """
    n_atoms = len(atoms)
    if not vector or len(vector) != n_atoms or n_atoms == 0:
        return list(atoms), 0.0, 0.0
    max_v = _max_atom_vec_norm(vector)
    if max_v < 1e-12:
        return list(atoms), 0.0, 0.0
    scale = (float(phase) * float(amplitude_ang)) / max_v
    out: List[Tuple[str, float, float, float]] = []
    max_shift = 0.0
    sq_sum = 0.0
    for (el, x, y, z), (vx, vy, vz) in zip(atoms, vector):
        dx, dy, dz = scale * vx, scale * vy, scale * vz
        d2 = dx * dx + dy * dy + dz * dz
        sq_sum += d2
        shift = math.sqrt(d2)
        if shift > max_shift:
            max_shift = shift
        out.append((el, x + dx, y + dy, z + dz))
    rmsd = math.sqrt(sq_sum / n_atoms)
    return out, max_shift, rmsd


def scaled_display_vectors(
    vector: Sequence[Tuple[float, float, float]],
    amplitude_ang: float,
    sign: float = 1.0,
) -> List[Tuple[float, float, float]]:
    """Return display vectors in Angstrom scaled cleanly for the 3D viewer."""
    if not vector:
        return []
    max_v = _max_atom_vec_norm(vector)
    if max_v < 1e-12:
        return [(0.0, 0.0, 0.0)] * len(vector)
    # Keep arrows clearly visible (~0.9 A max length at default 0.4 A amplitude)
    arrow_max = max(0.45, float(amplitude_ang) * 2.2) * (1.0 if sign >= 0 else -1.0)
    k = arrow_max / max_v
    return [(vx * k, vy * k, vz * k) for vx, vy, vz in vector]


def format_xyz(atoms: Sequence[Tuple[str, float, float, float]], comment: str = "") -> str:
    lines = [str(len(atoms)), comment or "AutoChemy distorted geometry"]
    for el, x, y, z in atoms:
        lines.append(f"{el:<3s} {x:15.8f} {y:15.8f} {z:15.8f}")
    return "\n".join(lines) + "\n"


def format_turbomole_coord(atoms: Sequence[Tuple[str, float, float, float]]) -> str:
    """Format geometry in standard TURBOMOLE $coord (Bohr) format."""
    lines = [f"$coord  natoms= {len(atoms):5d}"]
    for el, x, y, z in atoms:
        xb, yb, zb = x / BOHR_TO_ANG, y / BOHR_TO_ANG, z / BOHR_TO_ANG
        lines.append(f"{xb:22.14f} {yb:22.14f} {zb:22.14f}      {el.lower()}")
    lines.append("$end")
    return "\n".join(lines) + "\n"


def format_mode_trajectory_xyz(
    atoms: Sequence[Tuple[str, float, float, float]],
    mode: VibMode,
    amplitude_ang: float,
    n_frames: int = 24,
) -> str:
    chunks: List[str] = []
    n_frames = max(8, int(n_frames))
    for k in range(n_frames):
        phi = math.sin(2.0 * math.pi * k / n_frames)
        dist, max_s, rmsd = compute_distorted_atoms(atoms, mode.vector, phi, amplitude_ang)
        comment = (
            f"Mode {mode.index} ({mode.frequency:.2f} cm-1) | "
            f"frame {k + 1}/{n_frames} | phase={phi:+.3f} | max_shift={max_s:.4f} A | RMSD={rmsd:.4f} A"
        )
        chunks.append(format_xyz(dist, comment))
    return "".join(chunks)


# ======================================================================
# TURBOMOLE & Molden Parsers
# ======================================================================

def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _extract_tm_section(text: str, section_prefix: str) -> str:
    """Extract lines following a TURBOMOLE `$<section_prefix>` header until the next `$`."""
    lines = text.splitlines()
    out: List[str] = []
    inside = False
    prefix_l = section_prefix.lower()
    for ln in lines:
        s = ln.strip()
        if s.startswith("$"):
            if inside:
                break
            if s.lower().startswith(prefix_l):
                inside = True
                # Keep header line so unit tags like "angs" are preserved
                out.append(ln)
                continue
        elif inside:
            out.append(ln)
    return "\n".join(out)


def _resolve_control_file(base_dir: Path, control_text: str, section_name: str, default_name: str) -> Optional[Path]:
    """Resolve `file=...` inside control (e.g. `$vibrational spectrum file=vibspectrum`)."""
    m = re.search(
        r"^\$" + re.escape(section_name) + r"[^\n]*\bfile\s*=\s*(\S+)",
        control_text,
        re.I | re.M,
    )
    if m:
        cand = base_dir / m.group(1).strip()
        if cand.is_file():
            return cand
    cand = base_dir / default_name
    return cand if cand.is_file() else None


def parse_turbomole_coord(text: str) -> List[Tuple[str, float, float, float]]:
    """Parse TURBOMOLE `$coord` block (Bohr by default, or Angstrom if `angs` in header)."""
    block = _extract_tm_section(text, "$coord")
    if not block:
        return []
    lines = block.splitlines()
    header = lines[0].lower()
    in_angs = "angs" in header
    scale = 1.0 if in_angs else BOHR_TO_ANG
    atoms: List[Tuple[str, float, float, float]] = []
    for ln in lines[1:]:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("$"):
            break
        parts = s.split()
        if len(parts) < 4:
            continue
        try:
            x = _parse_float(parts[0]) * scale
            y = _parse_float(parts[1]) * scale
            z = _parse_float(parts[2]) * scale
        except ValueError:
            continue
        atoms.append((_cap_elem(parts[3]), x, y, z))
    return atoms


def parse_turbomole_vibspectrum(text: str) -> List[VibMode]:
    """Parse TURBOMOLE `$vibrational spectrum` / `vibspectrum` table."""
    block = _extract_tm_section(text, "$vibrational spectrum") or text
    modes: List[VibMode] = []
    for ln in block.splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("$"):
            continue
        parts = s.split()
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        idx = int(parts[0])
        # Symmetry column is blank for translational/rotational modes:
        #   "1  a  -545.20  0.00000  YES  YES"  (6 cols)
        #   "2     -0.00    0.00000  -    -"    (5 cols)
        sym = ""
        rest = parts[1:]
        if rest and not re.fullmatch(r"i?" + _NUM_RE, rest[0]):
            sym = rest[0]
            rest = rest[1:]
        if not rest:
            continue
        freq_tok = rest[0]
        try:
            if freq_tok.lower().startswith("i"):
                freq = -abs(_parse_float(freq_tok[1:]))
            else:
                freq = _parse_float(freq_tok)
        except ValueError:
            continue
        ir_int = 0.0
        if len(rest) >= 2:
            try:
                ir_int = _parse_float(rest[1])
            except ValueError:
                ir_int = 0.0
        ir_act = rest[2] if len(rest) >= 3 else ""
        raman_act = rest[3] if len(rest) >= 4 else ""
        is_tr = (abs(freq) < 1e-2) and (not sym) and (ir_act in ("", "-"))
        modes.append(VibMode(
            index=idx,
            frequency=freq,
            symmetry=sym,
            ir_intensity=ir_int,
            ir_active=ir_act,
            raman_active=raman_act,
            is_tr_rot=is_tr,
        ))
    return modes


def parse_turbomole_normal_modes(text: str, n_atoms: int) -> Dict[int, List[Tuple[float, float, float]]]:
    """Parse TURBOMOLE `$vibrational normal modes` / `vib_normal_modes`.

    TURBOMOLE writes rows = Cartesian coordinates 1..3N and columns = modes 1..M
    (5 floating-point numbers per continuation line: `<coord_idx> <chunk_idx> v1 v2 ...`).
    """
    block = _extract_tm_section(text, "$vibrational normal modes") or text
    rows: Dict[int, List[float]] = {}
    for ln in block.splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("$"):
            continue
        parts = s.split()
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        coord_idx = int(parts[0])
        vals: List[float] = []
        for tok in parts[2:]:
            try:
                vals.append(_parse_float(tok))
            except ValueError:
                # Handle tightly packed Fortran numbers without spaces (e.g. "0.1234567890-0.1234567890")
                for sub in re.findall(_NUM_RE, tok):
                    try:
                        vals.append(_parse_float(sub))
                    except ValueError:
                        pass
        rows.setdefault(coord_idx, []).extend(vals)

    n_coords = 3 * n_atoms
    if not rows or n_atoms <= 0:
        return {}
    if len(rows) < n_coords:
        return {}
    n_modes = min(len(rows.get(c, ())) for c in range(1, n_coords + 1))
    if n_modes <= 0:
        return {}

    vectors: Dict[int, List[Tuple[float, float, float]]] = {}
    for m in range(1, n_modes + 1):
        col = m - 1
        vec: List[Tuple[float, float, float]] = []
        for a in range(n_atoms):
            dx = rows[3 * a + 1][col]
            dy = rows[3 * a + 2][col]
            dz = rows[3 * a + 3][col]
            vec.append((dx, dy, dz))
        vectors[m] = vec
    return vectors


def parse_aoforce_output(text: str, n_atoms: int) -> Tuple[List[VibMode], Dict[int, List[Tuple[float, float, float]]], Optional[float]]:
    """Fallback parser for TURBOMOLE `aoforce.out` / `NumForce.out` mode tables."""
    zpe: Optional[float] = None
    m_zpe = re.search(r"zero point VIBRATIONAL energy\s*:\s*(" + _NUM_RE + r")\s*Hartree", text, re.I)
    if m_zpe:
        try:
            zpe = _parse_float(m_zpe.group(1))
        except ValueError:
            zpe = None

    lines = text.splitlines()
    modes_by_idx: Dict[int, VibMode] = {}
    vecs: Dict[int, List[List[float]]] = {}

    i = 0
    while i < len(lines):
        ln = lines[i]
        m_hdr = re.match(r"^\s*mode\s+((?:\d+\s*)+)$", ln)
        if not m_hdr:
            i += 1
            continue
        mode_nums = [int(t) for t in m_hdr.group(1).split()]
        k = len(mode_nums)
        freqs: List[float] = [0.0] * k
        syms: List[str] = [""] * k
        ir_ints: List[float] = [0.0] * k
        ir_acts: List[str] = [""] * k
        ram_acts: List[str] = [""] * k

        j = i + 1
        while j < len(lines) and j < i + 20:
            s = lines[j].strip()
            if s.startswith("frequency"):
                toks = s.split()[1:]
                for idx_c, tok in enumerate(toks[:k]):
                    try:
                        freqs[idx_c] = -abs(_parse_float(tok[1:])) if tok.lower().startswith("i") else _parse_float(tok)
                    except ValueError:
                        pass
            elif s.startswith("symmetry"):
                # Positional symmetry tokens may be blank for TR modes; only assign when count matches
                toks = s.split()[1:]
                if len(toks) == k:
                    syms = toks
            elif s.startswith("IR") and not s.startswith("IR "):
                pass
            elif re.match(r"^IR\s+", s):
                toks = s.split()[1:]
                for idx_c, tok in enumerate(toks[:k]):
                    ir_acts[idx_c] = tok
            elif s.startswith("intensity (km/mol)"):
                toks = s.split()[2:]
                for idx_c, tok in enumerate(toks[:k]):
                    try:
                        ir_ints[idx_c] = _parse_float(tok)
                    except ValueError:
                        pass
            elif re.match(r"^RAMAN\s+", s):
                toks = s.split()[1:]
                for idx_c, tok in enumerate(toks[:k]):
                    ram_acts[idx_c] = tok
            elif re.match(r"^\d+\s+[A-Za-z]+\s+x\s+", s):
                break
            j += 1

        for idx_c, mnum in enumerate(mode_nums):
            is_tr = abs(freqs[idx_c]) < 1e-2 and ir_acts[idx_c] in ("", "-")
            modes_by_idx[mnum] = VibMode(
                index=mnum,
                frequency=freqs[idx_c],
                symmetry=syms[idx_c],
                ir_intensity=ir_ints[idx_c],
                ir_active=ir_acts[idx_c],
                raman_active=ram_acts[idx_c],
                is_tr_rot=is_tr,
            )
            if n_atoms > 0:
                vecs.setdefault(mnum, [[0.0, 0.0, 0.0] for _ in range(n_atoms)])

        # Parse Cartesian displacement rows: "  1   c   x  v1 v2 ..." followed by "y ..." and "z ..."
        cur_atom = -1
        while j < len(lines):
            s = lines[j].strip()
            if not s:
                j += 1
                continue
            m_x = re.match(r"^(\d+)\s+[A-Za-z]+\s+x\s+(.+)$", s)
            if m_x:
                cur_atom = int(m_x.group(1)) - 1
                vals = m_x.group(2).split()
                if 0 <= cur_atom < n_atoms:
                    for idx_c, tok in enumerate(vals[:k]):
                        try:
                            vecs[mode_nums[idx_c]][cur_atom][0] = _parse_float(tok)
                        except ValueError:
                            pass
                j += 1
                continue
            m_yz = re.match(r"^([yz])\s+(.+)$", s)
            if m_yz and 0 <= cur_atom < n_atoms:
                axis = 1 if m_yz.group(1) == "y" else 2
                vals = m_yz.group(2).split()
                for idx_c, tok in enumerate(vals[:k]):
                    try:
                        vecs[mode_nums[idx_c]][cur_atom][axis] = _parse_float(tok)
                    except ValueError:
                        pass
                j += 1
                continue
            break
        i = j

    ordered = [modes_by_idx[m] for m in sorted(modes_by_idx)]
    out_vecs: Dict[int, List[Tuple[float, float, float]]] = {}
    for mnum, arr in vecs.items():
        out_vecs[mnum] = [(r[0], r[1], r[2]) for r in arr]
    return ordered, out_vecs, zpe


def parse_molden_file(path: Path) -> FreqDataset:
    """Parse a Molden frequency file ([Atoms]/[FR-COORD], [FREQ], [INT], [FR-NORM-COORD])."""
    text = _read_text(path)
    if not text:
        raise ValueError(f"Could not read {path}")

    sections: Dict[str, Tuple[str, List[str]]] = {}
    cur_sec = ""
    for ln in text.splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]\s*(.*)$", ln)
        if m:
            cur_sec = m.group(1).strip().upper()
            sections[cur_sec] = (m.group(2).strip(), [])
        elif cur_sec:
            sections[cur_sec][1].append(ln)

    atoms: List[Tuple[str, float, float, float]] = []
    if "FR-COORD" in sections:
        # Molden specification: [FR-COORD] is always in atomic units (Bohr)
        hdr, lns = sections["FR-COORD"]
        scale = 1.0 if "angs" in hdr.lower() else BOHR_TO_ANG
        for ln in lns:
            p = ln.split()
            if len(p) >= 4:
                try:
                    atoms.append((_cap_elem(p[0]), _parse_float(p[1]) * scale,
                                  _parse_float(p[2]) * scale, _parse_float(p[3]) * scale))
                except ValueError:
                    pass
    elif "ATOMS" in sections:
        hdr, lns = sections["ATOMS"]
        scale = BOHR_TO_ANG if "au" in hdr.lower() else 1.0
        for ln in lns:
            p = ln.split()
            if len(p) >= 6:
                try:
                    atoms.append((_cap_elem(p[0]), _parse_float(p[3]) * scale,
                                  _parse_float(p[4]) * scale, _parse_float(p[5]) * scale))
                except ValueError:
                    pass

    if not atoms:
        raise ValueError("No atomic coordinates found in Molden file ([FR-COORD] or [Atoms]).")

    freqs: List[float] = []
    if "FREQ" in sections:
        for ln in sections["FREQ"][1]:
            s = ln.strip()
            if s:
                try:
                    freqs.append(_parse_float(s.split()[0]))
                except ValueError:
                    pass

    ints: List[float] = []
    if "INT" in sections:
        for ln in sections["INT"][1]:
            s = ln.strip()
            if s:
                try:
                    ints.append(_parse_float(s.split()[0]))
                except ValueError:
                    pass

    norm_vecs: Dict[int, List[Tuple[float, float, float]]] = {}
    if "FR-NORM-COORD" in sections:
        cur_vib = 0
        for ln in sections["FR-NORM-COORD"][1]:
            s = ln.strip()
            if not s:
                continue
            m_v = re.match(r"^vibration\s+(\d+)", s, re.I)
            if m_v:
                cur_vib = int(m_v.group(1))
                norm_vecs[cur_vib] = []
                continue
            if cur_vib > 0:
                p = s.split()
                if len(p) >= 3:
                    try:
                        norm_vecs[cur_vib].append((_parse_float(p[0]), _parse_float(p[1]), _parse_float(p[2])))
                    except ValueError:
                        pass

    if not freqs:
        raise ValueError("No [FREQ] section found in Molden file.")

    modes: List[VibMode] = []
    for idx, fr in enumerate(freqs, start=1):
        ir = ints[idx - 1] if idx - 1 < len(ints) else 0.0
        vec = norm_vecs.get(idx, [])
        if len(vec) != len(atoms):
            vec = []
        is_tr = abs(fr) < 1e-2
        modes.append(VibMode(
            index=idx,
            frequency=fr,
            ir_intensity=ir,
            vector=vec,
            is_tr_rot=is_tr,
        ))

    return FreqDataset(
        source_path=str(path),
        title=path.name,
        atoms=atoms,
        modes=modes,
        source_kind="molden",
    )


def has_turbomole_freq_data(folder: Path) -> bool:
    """Quick check whether a folder (or its BACK/numforce subfolder) holds TURBOMOLE frequencies."""
    return resolve_turbomole_freq_dir(folder) is not None


def resolve_turbomole_freq_dir(path: Path) -> Optional[Path]:
    """Locate the directory containing TURBOMOLE frequency files (vibspectrum / aoforce.out)."""
    p = Path(path).expanduser().resolve()
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        return None
    candidates = [
        p,
        p / "BACK",
        p / "BACK" / "numforce",
        p / "numforce",
    ]
    for cand in candidates:
        if not cand.is_dir():
            continue
        if any((cand / f).is_file() for f in ("vibspectrum", "vib_normal_modes", "aoforce.out")):
            return cand
        ctrl = cand / "control"
        if ctrl.is_file():
            txt = _read_text(ctrl)
            if "$vibrational spectrum" in txt.lower() or "$vibrational normal modes" in txt.lower():
                return cand
    # Check for NumForce.out directly in p
    if (p / "NumForce.out").is_file():
        return p
    return None


def load_frequency_data(path: str | Path) -> FreqDataset:
    """Load vibrational modes from a TURBOMOLE folder/file or a Molden file."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Path not found: {p}")

    # 1) Molden file detection
    if p.is_file():
        low = p.name.lower()
        if low.endswith((".molden", ".mld", ".molden.input")) or "molden" in low:
            return parse_molden_file(p)
        head = _read_text(p)[:512]
        if "[Molden Format]" in head or ("[FREQ]" in head and "[FR-NORM-COORD]" in head):
            return parse_molden_file(p)

    # 2) TURBOMOLE folder (or file inside a TURBOMOLE folder)
    base = resolve_turbomole_freq_dir(p)
    if base is None:
        raise ValueError(
            "No TURBOMOLE frequency files found here.\n"
            "Expected vibspectrum + vib_normal_modes (or aoforce.out / NumForce.out / Molden file), "
            "either directly in the folder or inside BACK/ or BACK/numforce/."
        )

    notes: List[str] = []
    control_path = base / "control"
    control_text = _read_text(control_path) if control_path.is_file() else ""

    # Geometry: coord in base, or control $coord, or parent/coord
    atoms: List[Tuple[str, float, float, float]] = []
    coord_candidates = [
        _resolve_control_file(base, control_text, "coord", "coord"),
        base / "coord",
        base.parent / "coord",
        base.parent.parent / "coord",
    ]
    for cpath in coord_candidates:
        if cpath is not None and cpath.is_file():
            atoms = parse_turbomole_coord(_read_text(cpath))
            if atoms:
                break
    if not atoms and control_text:
        atoms = parse_turbomole_coord(control_text)
    if not atoms:
        raise ValueError(f"Could not find a valid TURBOMOLE 'coord' geometry in {base}.")

    # Spectrum: vibspectrum or $vibrational spectrum in control
    modes: List[VibMode] = []
    vibspec_path = _resolve_control_file(base, control_text, "vibrational spectrum", "vibspectrum")
    if vibspec_path is not None and vibspec_path.is_file():
        modes = parse_turbomole_vibspectrum(_read_text(vibspec_path))
    if not modes and control_text:
        modes = parse_turbomole_vibspectrum(control_text)

    # Normal modes: vib_normal_modes or $vibrational normal modes in control
    vectors: Dict[int, List[Tuple[float, float, float]]] = {}
    vibnm_path = _resolve_control_file(base, control_text, "vibrational normal modes", "vib_normal_modes")
    if vibnm_path is not None and vibnm_path.is_file():
        vectors = parse_turbomole_normal_modes(_read_text(vibnm_path), len(atoms))
    if not vectors and control_text:
        vectors = parse_turbomole_normal_modes(control_text, len(atoms))

    # ZPE + fallback normal modes / spectrum from aoforce.out or NumForce.out
    zpe: Optional[float] = None
    out_candidates = [
        base / "aoforce.out",
        base / "numforce" / "aoforce.out",
        base / "NumForce.out",
        base.parent / "NumForce.out",
        base.parent / "aoforce.out",
    ]
    for opath in out_candidates:
        if not opath.is_file():
            continue
        otxt = _read_text(opath)
        if zpe is None:
            m_zpe = re.search(r"zero point VIBRATIONAL energy\s*:\s*(" + _NUM_RE + r")\s*Hartree", otxt, re.I)
            if m_zpe:
                try:
                    zpe = _parse_float(m_zpe.group(1))
                except ValueError:
                    pass
        if (not modes) or (not vectors):
            ao_modes, ao_vecs, ao_zpe = parse_aoforce_output(otxt, len(atoms))
            if zpe is None and ao_zpe is not None:
                zpe = ao_zpe
            if not modes and ao_modes:
                modes = ao_modes
            if not vectors and ao_vecs:
                vectors = ao_vecs
        if modes and vectors and zpe is not None:
            break

    if not modes:
        raise ValueError(f"No vibrational frequencies found in {base}.")

    for m in modes:
        v = vectors.get(m.index)
        if v and len(v) == len(atoms):
            m.vector = v

    if not any(m.has_vector for m in modes):
        notes.append("Normal-mode displacement vectors were not found (only frequencies/intensities loaded).")

    # Build a friendly title using the meaningful run folder name (skipping generic BACK/numforce)
    title_dir = base
    while title_dir.name.lower() in ("back", "numforce") and title_dir.parent != title_dir:
        title_dir = title_dir.parent

    return FreqDataset(
        source_path=str(base),
        title=title_dir.name or base.name,
        atoms=atoms,
        modes=modes,
        zpe_hartree=zpe,
        source_kind="turbomole",
        notes=notes,
    )


# ======================================================================
# Interactive Frequencies Tab UI
# ======================================================================

class FrequenciesView(ttk.Frame):
    """Interactive excited-state vibrational frequency analyzer with 3D playback & freeze."""

    def __init__(self, parent, on_transfer: Optional[Callable[[str], None]] = None):
        super().__init__(parent, padding=6)
        self.on_transfer = on_transfer
        self.dataset: Optional[FreqDataset] = None
        self.current_mode: Optional[VibMode] = None
        self.source_input_path: str = ""
        self.ctx = app_theme.build_context("light")

        # Playback / freeze state
        self._playing: bool = False
        self._anim_job: Optional[str] = None
        self._theta: float = 0.0           # angle in radians; phase = sin(theta)
        self._phase: float = 0.0           # [-1.0, +1.0]
        self._updating_phase_scale: bool = False
        self._ref_center: Tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._ref_extent: float = 1.0
        self._shown_modes: Dict[str, VibMode] = {}
        self._spec_peaks: List[Tuple[float, VibMode]] = []

        self._build_ui()
        self.apply_app_theme(self.ctx)
        self.bind("<Destroy>", lambda _e: self.pause())

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        # ---- Top toolbar ----
        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="Frequencies", font=("TkDefaultFont", 13, "bold")).pack(side="left", padx=(0, 10))
        ttk.Button(top, text="Open freq folder…", command=self.open_folder).pack(side="left", padx=2)
        ttk.Button(top, text="Open file…", command=self.open_file).pack(side="left", padx=2)
        self.reload_btn = ttk.Button(top, text="Reload", command=self.reload)
        self.reload_btn.pack(side="left", padx=2)
        self.reload_btn.state(["disabled"])
        self.export_csv_btn = ttk.Button(top, text="Export CSV…", command=self.export_csv)
        self.export_csv_btn.pack(side="right", padx=2)
        self.export_csv_btn.state(["disabled"])

        self.summary_lbl = ttk.Label(
            self,
            anchor="w",
            text="Open a TURBOMOLE NumForce/aoforce folder (or Molden file) to animate modes, freeze, and save distorted geometries.",
        )
        self.summary_lbl.grid(row=1, column=0, sticky="ew", pady=(4, 6))
        self.summary_lbl.bind("<Configure>", lambda e: self.summary_lbl.configure(wraplength=max(220, e.width - 12)))

        # ---- Empty state card ----
        self.empty = ttk.Frame(self)
        self.empty.grid(row=2, column=0, sticky="nsew")
        card = ttk.Frame(self.empty, padding=18)
        card.place(relx=0.5, rely=0.45, anchor="center")
        ttk.Label(card, text="Excited-State Vibrational Analysis", font=("TkDefaultFont", 15, "bold")).pack(pady=(0, 8))
        ttk.Label(
            card,
            justify="center",
            wraplength=540,
            text=(
                "Click 'Open freq folder…' on a TURBOMOLE NumForce / aoforce directory "
                "(local or over SSH — no Molden export needed) or open any .molden file.\n\n"
                "Click any frequency to animate it in 3D while rotating freely, "
                "click Freeze (or drag Phase) to lock any distorted geometry, "
                "and save it directly as .xyz or TURBOMOLE coord."
            ),
        ).pack(pady=4)

        # ---- Main split body ----
        self.body = ttk.PanedWindow(self, orient=tk.HORIZONTAL)

        # Left pane: 3D Viewer + Playback/Freeze + Distorted Geometry Export
        left = ttk.Frame(self.body, padding=(0, 0, 6, 0))
        self.body.add(left, weight=3)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)

        self.mode_banner = ttk.Label(left, text="Select a frequency mode to animate", font=("TkDefaultFont", 11, "bold"))
        self.mode_banner.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        viewer_host = ttk.Frame(left)
        viewer_host.grid(row=1, column=0, sticky="nsew")
        self.viewer = AutoChemyViewer(viewer_host, [], max_selection=4)
        self.viewer.canvas.configure(width=320, height=260)
        self.viewer.canvas.bind("<space>", lambda _e: self.toggle_play())

        # Playback & Freeze panel
        ctrl = ttk.LabelFrame(left, text="Vibration Playback & Freeze", padding=(8, 6))
        ctrl.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        ctrl.columnconfigure(1, weight=1)

        row_play = ttk.Frame(ctrl)
        row_play.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 5))
        self.play_btn = ttk.Button(row_play, text="▶ Play", width=11, command=self.toggle_play)
        self.play_btn.pack(side="left", padx=(0, 6))
        ttk.Button(row_play, text="−Max", width=6, command=lambda: self.freeze_at(-1.0)).pack(side="left", padx=2)
        ttk.Button(row_play, text="Eq (0)", width=6, command=lambda: self.freeze_at(0.0)).pack(side="left", padx=2)
        ttk.Button(row_play, text="+Max", width=6, command=lambda: self.freeze_at(1.0)).pack(side="left", padx=2)

        self.v_show_vectors = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row_play,
            text="Show vectors",
            variable=self.v_show_vectors,
            command=self._on_vectors_toggle,
        ).pack(side="right")

        # Phase slider
        ttk.Label(ctrl, text="Phase:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=2)
        self.v_phase = tk.DoubleVar(value=0.0)
        self.phase_scale = ttk.Scale(
            ctrl,
            variable=self.v_phase,
            from_=-1.0,
            to=1.0,
            command=self._on_phase_drag,
        )
        self.phase_scale.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        self.phase_val_lbl = ttk.Label(ctrl, text="+0.00", width=7, anchor="e")
        self.phase_val_lbl.grid(row=1, column=3, sticky="e", padx=(6, 0), pady=2)

        # Amplitude & Speed sliders
        row_tune = ttk.Frame(ctrl)
        row_tune.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(2, 2))
        row_tune.columnconfigure(1, weight=1)
        row_tune.columnconfigure(4, weight=1)

        ttk.Label(row_tune, text="Amp (Å):").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.v_amp = tk.DoubleVar(value=0.40)
        ttk.Scale(
            row_tune,
            variable=self.v_amp,
            from_=0.05,
            to=1.50,
            command=lambda _v: self._on_amp_change(),
        ).grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.amp_val_lbl = ttk.Label(row_tune, text="0.40 Å", width=7, anchor="e")
        self.amp_val_lbl.grid(row=0, column=2, sticky="e", padx=(0, 12))

        ttk.Label(row_tune, text="Speed:").grid(row=0, column=3, sticky="w", padx=(0, 4))
        self.v_speed = tk.DoubleVar(value=1.0)
        ttk.Scale(
            row_tune,
            variable=self.v_speed,
            from_=0.3,
            to=2.5,
            command=lambda _v: self._update_speed_label(),
        ).grid(row=0, column=4, sticky="ew", padx=(0, 4))
        self.speed_val_lbl = ttk.Label(row_tune, text="1.0×", width=5, anchor="e")
        self.speed_val_lbl.grid(row=0, column=5, sticky="e")

        self.distort_lbl = ttk.Label(
            ctrl,
            text="Status: Equilibrium  |  Max Δr: 0.000 Å  |  RMSD: 0.000 Å",
            font=("TkDefaultFont", 8),
        )
        self.distort_lbl.grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # Distorted Geometry Export panel
        exp = ttk.LabelFrame(left, text="Save Distorted Geometry (at current / frozen phase)", padding=(8, 6))
        exp.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(exp, text="Save Distorted .xyz…", command=self.save_distorted_xyz).pack(side="left", padx=(0, 4))
        ttk.Button(exp, text="Save TURBOMOLE coord…", command=self.save_distorted_coord).pack(side="left", padx=2)
        ttk.Button(exp, text="Save ± Pair…", command=self.save_plus_minus_pair).pack(side="left", padx=2)
        ttk.Button(exp, text="Trajectory .xyz…", command=self.save_trajectory_xyz).pack(side="left", padx=2)
        if callable(self.on_transfer):
            ttk.Button(exp, text="→ Input Creator", command=self.send_to_input_creator).pack(side="right", padx=(4, 0))

        # ---- Right pane: Mode Table + Interactive IR Spectrum ----
        right = ttk.Frame(self.body, padding=(6, 0, 0, 0))
        self.body.add(right, weight=2)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=3)
        right.rowconfigure(2, weight=2)

        flt = ttk.Frame(right)
        flt.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.v_hide_tr = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            flt,
            text="Hide trans/rot (0 cm⁻¹)",
            variable=self.v_hide_tr,
            command=self._refresh_mode_tree,
        ).pack(side="left", padx=(0, 10))
        self.v_imag_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            flt,
            text="Imaginary only",
            variable=self.v_imag_only,
            command=self._refresh_mode_tree,
        ).pack(side="left")

        twrap = ttk.Frame(right)
        twrap.grid(row=1, column=0, sticky="nsew")
        cols = ("mode", "freq", "sym", "ir", "note")
        self.mode_tree = ttk.Treeview(twrap, columns=cols, show="headings", selectmode="browse", height=12)
        for c, h, w, anc in (
            ("mode", "Mode", 52, "e"),
            ("freq", "Freq (cm⁻¹)", 98, "e"),
            ("sym", "Sym", 48, "center"),
            ("ir", "IR (km/mol)", 86, "e"),
            ("note", "Character", 92, "w"),
        ):
            self.mode_tree.heading(c, text=h)
            self.mode_tree.column(c, width=w, minwidth=40, anchor=anc, stretch=(c in ("freq", "note")))
        ysb = ttk.Scrollbar(twrap, orient="vertical", command=self.mode_tree.yview)
        self.mode_tree.configure(yscrollcommand=ysb.set)
        self.mode_tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="left", fill="y")
        self.mode_tree.bind("<<TreeviewSelect>>", self._on_mode_selected)
        self.mode_tree.bind("<Double-1>", lambda _e: self.toggle_play())

        # Interactive IR Spectrum canvas
        spec_box = ttk.LabelFrame(right, text="Vibrational / IR Spectrum (click peak to select mode)", padding=(4, 4))
        spec_box.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        spec_box.columnconfigure(0, weight=1)
        spec_box.rowconfigure(0, weight=1)
        self.spec_canvas = tk.Canvas(spec_box, height=150, highlightthickness=1)
        self.spec_canvas.grid(row=0, column=0, sticky="nsew")
        self.spec_canvas.bind("<Configure>", lambda _e: self._draw_spectrum())
        self.spec_canvas.bind("<Button-1>", self._on_spectrum_click)

    # ------------------------------------------------------------------
    # Theme & Session State
    # ------------------------------------------------------------------

    def apply_app_theme(self, ctx: dict) -> None:
        self.ctx = ctx
        dark = ctx.get("mode") == "dark"
        pal = ctx.get("palette") or {}
        bg = pal.get("tree_bg", "#0f172a" if dark else "#ffffff")
        edge = pal.get("border", "#334155" if dark else "#cbd5e1")
        fg = pal.get("fg", "#e2e8f0" if dark else "#0f172a")
        btn_bg = pal.get("button_bg", bg)
        btn_fg = pal.get("button_fg", fg)
        self.viewer.is_dark = dark
        self.viewer.hint = pal.get("fg_muted", "#9ca3af" if dark else "#475569")
        self.viewer.vector_color = "#fb923c" if dark else "#ea580c"
        try:
            self.viewer.canvas.configure(bg=bg, highlightbackground=edge)
            self.viewer.btn_frame.configure(bg=bg)
            for b in (self.viewer.btn_labels, self.viewer.btn_numbers):
                b.configure(bg=btn_bg, fg=btn_fg, activebackground=edge, activeforeground=fg)
            self.viewer.request_draw(force=True)
            self.spec_canvas.configure(bg=bg, highlightbackground=edge)
            self.mode_tree.tag_configure("imaginary", foreground="#f87171" if dark else "#dc2626")
            self.mode_tree.tag_configure("tr_rot", foreground="#64748b" if dark else "#94a3b8")
        except tk.TclError:
            pass
        self._draw_spectrum()

    def get_session_state(self) -> dict:
        return {
            "source_path": self.source_input_path,
            "mode_index": self.current_mode.index if self.current_mode else None,
            "amp": float(self.v_amp.get()),
            "hide_tr": bool(self.v_hide_tr.get()),
        }

    def restore_session_state(self, state: dict) -> None:
        if not isinstance(state, dict):
            return
        if "amp" in state:
            try:
                self.v_amp.set(max(0.05, min(1.50, float(state["amp"]))))
                self.amp_val_lbl.configure(text=f"{self.v_amp.get():.2f} Å")
            except (TypeError, ValueError):
                pass
        if "hide_tr" in state:
            self.v_hide_tr.set(bool(state["hide_tr"]))
        src = state.get("source_path")
        if src and os.path.exists(src):
            try:
                self.load(src, select_mode=state.get("mode_index"), auto_play=False)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def open_folder(self) -> None:
        folder = filedialog.askdirectory(
            parent=self,
            mustexist=True,
            title="Open a TURBOMOLE frequency folder (NumForce / aoforce / BACK)",
        )
        if folder:
            self.load(folder, auto_play=True)

    def open_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Open frequency file (vibspectrum, aoforce.out, NumForce.out, or .molden)",
            filetypes=[
                ("Frequency files", ("vibspectrum", "vib_normal_modes", "*.molden", "*.mld", "*.input", "*.out", "control")),
                ("Molden files", ("*.molden", "*.mld", "*molden*")),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.load(path, auto_play=True)

    def reload(self) -> None:
        if self.source_input_path:
            cur_idx = self.current_mode.index if self.current_mode else None
            self.load(self.source_input_path, select_mode=cur_idx, auto_play=False)

    def load(self, path: str | Path, *, select_mode: Optional[int] = None, auto_play: bool = True) -> bool:
        self.pause()
        try:
            ds = load_frequency_data(path)
        except Exception as exc:
            messagebox.showerror("Frequencies", str(exc), parent=self)
            return False

        self.dataset = ds
        self.source_input_path = str(path)
        self.current_mode = None
        self.reload_btn.state(["!disabled"])
        self.export_csv_btn.state(["!disabled"])

        # Initialize 3D viewer with equilibrium coordinates
        self.viewer.rows = list(ds.atoms)
        self.viewer.source_title = ds.title
        self.viewer.source_path = ds.source_path
        self.viewer._prepare_geometry()
        coords = self.viewer.coords
        n = max(1, len(coords))
        cx = sum(p[0] for p in coords) / n
        cy = sum(p[1] for p in coords) / n
        cz = sum(p[2] for p in coords) / n
        self._ref_center = (cx, cy, cz)
        self._ref_extent = max(1e-9, self.viewer.extent)
        self.viewer.show_vectors = bool(self.v_show_vectors.get())
        self.viewer.vectors = None
        self.viewer.request_draw(force=True)

        # Header summary
        n_imag = len(ds.imaginary_modes)
        n_vib = len(ds.vibrational_modes)
        parts = [f"{ds.title}", f"{len(ds.atoms)} atoms", f"{n_vib} vib modes"]
        if n_imag:
            lowest = min(m.frequency for m in ds.imaginary_modes)
            parts.append(f"{n_imag} IMAGINARY (lowest {lowest:.1f} cm⁻¹)")
        else:
            parts.append("0 imaginary (minimum)")
        if ds.zpe_hartree is not None:
            parts.append(f"ZPE {ds.zpe_hartree:.6f} Eh")
        if ds.notes:
            parts.append(ds.notes[0])
        self.summary_lbl.configure(
            text="  ·  ".join(parts),
            foreground="#dc2626" if n_imag else ("#16a34a" if self.ctx.get("mode") != "dark" else "#4ade80"),
        )

        # Show body instead of empty state
        self.empty.grid_remove()
        self.body.grid(row=2, column=0, sticky="nsew")

        self._refresh_mode_tree()

        # Auto-select requested mode, or first imaginary mode, or first real vibrational mode
        pick: Optional[VibMode] = None
        if select_mode is not None:
            pick = next((m for m in ds.modes if m.index == select_mode), None)
        if pick is None and ds.imaginary_modes:
            pick = ds.imaginary_modes[0]
        if pick is None and ds.vibrational_modes:
            pick = ds.vibrational_modes[0]
        if pick is None and ds.modes:
            pick = ds.modes[0]

        if pick is not None:
            iid = f"m_{pick.index}"
            if self.mode_tree.exists(iid):
                self.mode_tree.selection_set(iid)
                self.mode_tree.see(iid)
            self._select_mode(pick, start_playing=(auto_play and pick.has_vector))
        self._draw_spectrum()
        return True

    def _refresh_mode_tree(self) -> None:
        for item in self.mode_tree.get_children():
            self.mode_tree.delete(item)
        self._shown_modes = {}
        if not self.dataset:
            return
        hide_tr = bool(self.v_hide_tr.get())
        imag_only = bool(self.v_imag_only.get())
        for m in self.dataset.modes:
            if hide_tr and m.is_tr_rot:
                continue
            if imag_only and not m.is_imaginary:
                continue
            iid = f"m_{m.index}"
            self._shown_modes[iid] = m
            if m.is_imaginary:
                note = "IMAGINARY"
                tags = ("imaginary",)
            elif m.is_tr_rot:
                note = "trans/rot"
                tags = ("tr_rot",)
            else:
                note = "IR" if m.ir_intensity >= 1.0 else ""
                tags = ()
            freq_s = f"{m.frequency:8.2f}"
            ir_s = f"{m.ir_intensity:7.2f}"
            self.mode_tree.insert("", "end", iid=iid, values=(m.index, freq_s, m.symmetry or "—", ir_s, note), tags=tags)

    # ------------------------------------------------------------------
    # Mode selection, playback, freeze & phase scrubbing
    # ------------------------------------------------------------------

    def _on_mode_selected(self, _event=None) -> None:
        sel = self.mode_tree.selection()
        if not sel:
            return
        mode = self._shown_modes.get(sel[0])
        if mode is None:
            return
        if self.current_mode is not None and self.current_mode.index == mode.index:
            return
        self._select_mode(mode, start_playing=mode.has_vector)

    def _select_mode(self, mode: VibMode, *, start_playing: bool = True) -> None:
        self.pause()
        self.current_mode = mode
        tag = " (IMAGINARY)" if mode.is_imaginary else (" (trans/rot)" if mode.is_tr_rot else "")
        sym_part = f"  ·  sym: {mode.symmetry}" if mode.symmetry else ""
        self.mode_banner.configure(
            text=f"Mode {mode.index}  ·  {mode.frequency:.2f} cm⁻¹{tag}{sym_part}  ·  IR: {mode.ir_intensity:.2f} km/mol",
            foreground="#dc2626" if mode.is_imaginary else "",
        )
        self._theta = 0.0
        self._apply_phase(0.0, status="Equilibrium")
        self._draw_spectrum()
        if start_playing and mode.has_vector:
            self.play()

    def _apply_phase(self, phase: float, *, status: Optional[str] = None) -> None:
        if not self.dataset:
            return
        phase = max(-1.0, min(1.0, float(phase)))
        self._phase = phase
        self._updating_phase_scale = True
        try:
            self.v_phase.set(phase)
            self.phase_val_lbl.configure(text=f"{phase:+.2f}")
        finally:
            self._updating_phase_scale = False

        mode = self.current_mode
        amp = float(self.v_amp.get())
        if mode is not None and mode.has_vector:
            dist, max_shift, rmsd = compute_distorted_atoms(self.dataset.atoms, mode.vector, phase, amp)
            self.viewer.vectors = scaled_display_vectors(mode.vector, amp, sign=(1.0 if phase >= 0 else -1.0))
        else:
            dist, max_shift, rmsd = list(self.dataset.atoms), 0.0, 0.0
            self.viewer.vectors = None

        self.viewer.show_vectors = bool(self.v_show_vectors.get())
        # Keep equilibrium framing center/extent stable while atoms vibrate so the molecule never jumps
        cx, cy, cz = self._ref_center
        r = self._ref_extent
        self.viewer.rows = dist
        self.viewer.coords = [(x, y, z) for _, x, y, z in dist]
        self.viewer.norm = [((x - cx) / r, (y - cy) / r, (z - cz) / r) for _, x, y, z in dist]
        self.viewer.request_draw(force=True)

        st_text = status or ("Playing" if self._playing else ("Equilibrium" if abs(phase) < 1e-4 else "Frozen"))
        self.distort_lbl.configure(
            text=f"Status: {st_text}  |  Phase: {phase:+.2f}  |  Max Δr: {max_shift:.3f} Å  |  RMSD: {rmsd:.3f} Å"
        )

    def toggle_play(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if not self.dataset or self.current_mode is None:
            return
        if not self.current_mode.has_vector:
            messagebox.showinfo("Frequencies", "This mode has no normal-mode displacement vectors.", parent=self)
            return
        if self._playing:
            return
        # Resume smoothly from the current frozen phase
        self._theta = math.asin(max(-1.0, min(1.0, self._phase)))
        self._playing = True
        self.play_btn.configure(text="⏸ Freeze")
        self._anim_tick()

    def pause(self) -> None:
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None
        was_playing = self._playing
        self._playing = False
        try:
            self.play_btn.configure(text="▶ Play")
        except tk.TclError:
            pass
        if was_playing and self.dataset is not None:
            self._apply_phase(self._phase, status="Frozen")

    def freeze_at(self, phase: float) -> None:
        self.pause()
        self._apply_phase(phase, status=("Equilibrium" if abs(phase) < 1e-4 else "Frozen"))

    def _anim_tick(self) -> None:
        if not self._playing:
            return
        try:
            if not self.winfo_exists() or not self.viewer.canvas.winfo_exists():
                self.pause()
                return
        except tk.TclError:
            self.pause()
            return
        speed = float(self.v_speed.get())
        self._theta = (self._theta + 0.22 * speed) % (2.0 * math.pi)
        self._apply_phase(math.sin(self._theta), status="Playing")
        self._anim_job = self.after(40, self._anim_tick)

    def _on_phase_drag(self, val_str: str) -> None:
        if self._updating_phase_scale:
            return
        try:
            val = float(val_str)
        except ValueError:
            return
        # Dragging the phase slider freezes playback at the exact chosen distortion!
        if self._playing:
            self.pause()
        self._apply_phase(val, status=("Equilibrium" if abs(val) < 1e-4 else "Frozen"))

    def _on_amp_change(self) -> None:
        amp = float(self.v_amp.get())
        self.amp_val_lbl.configure(text=f"{amp:.2f} Å")
        if self.dataset is not None:
            self._apply_phase(self._phase)

    def _update_speed_label(self) -> None:
        self.speed_val_lbl.configure(text=f"{float(self.v_speed.get()):.1f}×")

    def _on_vectors_toggle(self) -> None:
        if self.dataset is not None:
            self._apply_phase(self._phase)

    # ------------------------------------------------------------------
    # Interactive IR Spectrum Plot
    # ------------------------------------------------------------------

    def _draw_spectrum(self) -> None:
        c = self.spec_canvas
        try:
            w, h = c.winfo_width(), c.winfo_height()
        except tk.TclError:
            return
        c.delete("all")
        self._spec_peaks = []
        if w < 40 or h < 40:
            return
        dark = self.ctx.get("mode") == "dark"
        fg = "#e2e8f0" if dark else "#1e293b"
        muted = "#64748b" if dark else "#94a3b8"
        line_col = "#38bdf8" if dark else "#0284c7"
        imag_col = "#f87171" if dark else "#dc2626"
        sel_col = "#fbbf24" if dark else "#ea580c"

        if not self.dataset or not self.dataset.vibrational_modes:
            c.create_text(w / 2, h / 2, text="No vibrational spectrum loaded", fill=muted, font=("TkDefaultFont", 9))
            return

        vmodes = self.dataset.vibrational_modes
        freqs = [m.frequency for m in vmodes]
        f_min = min(0.0, min(freqs) - 80.0)
        f_max = max(4000.0, max(freqs) + 150.0)
        pad_l, pad_r, pad_t, pad_b = 36, 12, 14, 24
        pw = max(10, w - pad_l - pad_r)
        ph = max(10, h - pad_t - pad_b)

        def x_of(f: float) -> float:
            return pad_l + (f - f_min) / max(1e-6, (f_max - f_min)) * pw

        # Axes
        c.create_line(pad_l, pad_t + ph, pad_l + pw, pad_t + ph, fill=muted)
        c.create_line(pad_l, pad_t, pad_l, pad_t + ph, fill=muted)
        if f_min < 0.0:
            x0 = x_of(0.0)
            c.create_line(x0, pad_t, x0, pad_t + ph, fill=imag_col, dash=(3, 3))

        # Lorentzian curve for real IR intensities
        max_ir = max((m.ir_intensity for m in vmodes if m.frequency > 0), default=0.0)
        if max_ir > 1e-6:
            gamma = 24.0
            n_pts = min(280, max(120, pw // 2))
            xs = [f_min + (f_max - f_min) * k / (n_pts - 1) for k in range(n_pts)]
            ys = [0.0] * n_pts
            for m in vmodes:
                if m.frequency <= 0 or m.ir_intensity <= 0:
                    continue
                f0, inten = m.frequency, m.ir_intensity
                for k, xval in enumerate(xs):
                    d = xval - f0
                    ys[k] += inten * (gamma * gamma) / (d * d + gamma * gamma)
            y_max = max(max(ys), 1e-9)
            pts: List[float] = []
            for xval, yval in zip(xs, ys):
                pts.extend([x_of(xval), pad_t + ph - (yval / y_max) * (ph - 4)])
            c.create_line(*pts, fill=line_col, width=1.6, smooth=True)
        else:
            y_max = 1.0

        # Mode sticks (every mode clickable, imaginary highlighted prominently!)
        cur_idx = self.current_mode.index if self.current_mode else -1
        for m in vmodes:
            xm = x_of(m.frequency)
            self._spec_peaks.append((xm, m))
            is_sel = (m.index == cur_idx)
            if m.is_imaginary:
                h_bar = ph * 0.78
                col = sel_col if is_sel else imag_col
                c.create_line(xm, pad_t + ph, xm, pad_t + ph - h_bar, fill=col, width=3.0 if is_sel else 2.2)
                c.create_text(xm, pad_t + ph - h_bar - 6, text=f"{m.frequency:.0f}", fill=col, font=("TkDefaultFont", 7, "bold"))
            else:
                frac = (m.ir_intensity / y_max) if max_ir > 1e-6 else 0.35
                h_bar = max(6.0, frac * (ph - 6))
                col = sel_col if is_sel else (fg if m.ir_intensity > 0 else muted)
                c.create_line(xm, pad_t + ph, xm, pad_t + ph - h_bar, fill=col, width=2.5 if is_sel else 1.0)

        # X ticks
        span = f_max - f_min
        step = 500.0 if span <= 4500 else 1000.0
        tick = math.ceil(f_min / step) * step
        while tick <= f_max:
            xt = x_of(tick)
            c.create_line(xt, pad_t + ph, xt, pad_t + ph + 4, fill=muted)
            c.create_text(xt, pad_t + ph + 12, text=f"{int(tick)}", fill=muted, font=("TkDefaultFont", 7))
            tick += step
        c.create_text(pad_l + pw - 2, pad_t + 4, anchor="ne", text="cm⁻¹", fill=muted, font=("TkDefaultFont", 7))

    def _on_spectrum_click(self, ev) -> None:
        if not self._spec_peaks:
            return
        best_m: Optional[VibMode] = None
        best_d = 18.0
        for xm, m in self._spec_peaks:
            d = abs(ev.x - xm)
            if d < best_d:
                best_d = d
                best_m = m
        if best_m is not None:
            iid = f"m_{best_m.index}"
            if self.mode_tree.exists(iid):
                self.mode_tree.selection_set(iid)
                self.mode_tree.see(iid)
            self._select_mode(best_m, start_playing=best_m.has_vector)

    # ------------------------------------------------------------------
    # Distorted geometry exports & Input Creator handoff
    # ------------------------------------------------------------------

    def _current_distorted(self) -> Optional[Tuple[List[Tuple[str, float, float, float]], str]]:
        if not self.dataset:
            messagebox.showinfo("Frequencies", "Load a frequency calculation first.", parent=self)
            return None
        mode = self.current_mode
        amp = float(self.v_amp.get())
        if mode is not None and mode.has_vector:
            dist, max_s, rmsd = compute_distorted_atoms(self.dataset.atoms, mode.vector, self._phase, amp)
            comment = (
                f"{self.dataset.title} | Mode {mode.index} ({mode.frequency:.2f} cm-1) | "
                f"phase={self._phase:+.3f} | amp={amp:.2f} A | max_shift={max_s:.4f} A | RMSD={rmsd:.4f} A"
            )
            return dist, comment
        return list(self.dataset.atoms), f"{self.dataset.title} | equilibrium"

    def _default_stem(self) -> str:
        base = re.sub(r"[^A-Za-z0-9._-]+", "_", (self.dataset.title if self.dataset else "freq"))
        if self.current_mode is not None:
            p_tag = f"p{self._phase:+.2f}".replace("+", "pos").replace("-", "neg").replace(".", "p")
            return f"{base}_mode{self.current_mode.index}_{p_tag}"
        return f"{base}_distorted"

    def save_distorted_xyz(self) -> None:
        self.pause()
        res = self._current_distorted()
        if res is None:
            return
        dist, comment = res
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Distorted Geometry (.xyz)",
            defaultextension=".xyz",
            initialfile=f"{self._default_stem()}.xyz",
            filetypes=[("XYZ geometry", "*.xyz"), ("All files", "*.*")],
        )
        if not path:
            return
        Path(path).write_text(format_xyz(dist, comment), encoding="utf-8")
        messagebox.showinfo("Saved Distorted Geometry", f"Saved XYZ geometry to:\n{path}", parent=self)

    def save_distorted_coord(self) -> None:
        self.pause()
        res = self._current_distorted()
        if res is None:
            return
        dist, _comment = res
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Distorted TURBOMOLE coord (Bohr)",
            initialfile="coord",
            filetypes=[("TURBOMOLE coord", "*"), ("All files", "*.*")],
        )
        if not path:
            return
        Path(path).write_text(format_turbomole_coord(dist), encoding="utf-8")
        messagebox.showinfo("Saved TURBOMOLE coord", f"Saved TURBOMOLE $coord (Bohr) to:\n{path}", parent=self)

    def save_plus_minus_pair(self) -> None:
        self.pause()
        if not self.dataset or self.current_mode is None or not self.current_mode.has_vector:
            messagebox.showinfo("Frequencies", "Select a vibrational mode with displacement vectors first.", parent=self)
            return
        mode = self.current_mode
        amp = float(self.v_amp.get())
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Choose base filename for +/- distorted geometries (.xyz or coord)",
            defaultextension=".xyz",
            initialfile=f"{re.sub(r'[^A-Za-z0-9._-]+', '_', self.dataset.title)}_mode{mode.index}.xyz",
            filetypes=[("XYZ pair (+ and -)", "*.xyz"), ("TURBOMOLE coord pair", "*")],
        )
        if not path:
            return
        p = Path(path)
        is_xyz = p.suffix.lower() == ".xyz"
        stem = p.stem if is_xyz else p.name
        ext = ".xyz" if is_xyz else ""
        p_plus = p.with_name(f"{stem}_plus{ext}")
        p_minus = p.with_name(f"{stem}_minus{ext}")

        d_plus, s_p, r_p = compute_distorted_atoms(self.dataset.atoms, mode.vector, +1.0, amp)
        d_minus, s_m, r_m = compute_distorted_atoms(self.dataset.atoms, mode.vector, -1.0, amp)
        if is_xyz:
            p_plus.write_text(
                format_xyz(d_plus, f"{self.dataset.title} | Mode {mode.index} ({mode.frequency:.2f} cm-1) | +amp={amp:.2f} A | max={s_p:.4f} A | RMSD={r_p:.4f} A"),
                encoding="utf-8",
            )
            p_minus.write_text(
                format_xyz(d_minus, f"{self.dataset.title} | Mode {mode.index} ({mode.frequency:.2f} cm-1) | -amp={amp:.2f} A | max={s_m:.4f} A | RMSD={r_m:.4f} A"),
                encoding="utf-8",
            )
        else:
            p_plus.write_text(format_turbomole_coord(d_plus), encoding="utf-8")
            p_minus.write_text(format_turbomole_coord(d_minus), encoding="utf-8")
        messagebox.showinfo(
            "Saved ± Distorted Pair",
            f"Saved positive & negative displaced geometries:\n  • {p_plus}\n  • {p_minus}",
            parent=self,
        )

    def save_trajectory_xyz(self) -> None:
        self.pause()
        if not self.dataset or self.current_mode is None or not self.current_mode.has_vector:
            messagebox.showinfo("Frequencies", "Select a vibrational mode with displacement vectors first.", parent=self)
            return
        mode = self.current_mode
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Mode Animation Trajectory (.xyz)",
            defaultextension=".xyz",
            initialfile=f"{re.sub(r'[^A-Za-z0-9._-]+', '_', self.dataset.title)}_mode{mode.index}_traj.xyz",
            filetypes=[("XYZ trajectory", "*.xyz"), ("All files", "*.*")],
        )
        if not path:
            return
        text = format_mode_trajectory_xyz(self.dataset.atoms, mode, float(self.v_amp.get()), n_frames=24)
        Path(path).write_text(text, encoding="utf-8")
        messagebox.showinfo("Saved Trajectory", f"Saved 24-frame mode animation to:\n{path}", parent=self)

    def send_to_input_creator(self) -> None:
        if not callable(self.on_transfer):
            return
        self.pause()
        res = self._current_distorted()
        if res is None:
            return
        dist, comment = res
        self.on_transfer(format_xyz(dist, comment))

    def export_csv(self) -> None:
        if not self.dataset:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Vibrational Frequencies (.csv)",
            defaultextension=".csv",
            initialfile=f"{re.sub(r'[^A-Za-z0-9._-]+', '_', self.dataset.title)}_frequencies.csv",
            filetypes=[("CSV", "*.csv"), ("All files", "*.*")],
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["mode", "frequency_cm-1", "symmetry", "ir_intensity_km/mol", "ir_active", "raman_active", "imaginary", "trans_rot"])
            for m in self.dataset.modes:
                w.writerow([m.index, f"{m.frequency:.2f}", m.symmetry, f"{m.ir_intensity:.5f}",
                            m.ir_active, m.raman_active, int(m.is_imaginary), int(m.is_tr_rot)])
        messagebox.showinfo("Exported CSV", f"Saved {len(self.dataset.modes)} modes to:\n{path}", parent=self)
