"""HOMO-LUMO & Frontier Molecular Orbital Engine for AutoChemy Publication Studio.

Provides:
- Compiled C++17 smooth Surface-Nets orbital renderer (+ pure-NumPy fallback)
- Gaussian .cube & TURBOMOLE .plt volumetric grid parsers and writer
- Example orbitals calculated with GFN2-xTB (trans-1,3-butadiene)
- Direct settings & coordinates import from InputCreatorModule5
- ORCA single-point / opt+freq / TD-DFT / UKS+QRO input builder & local runner
- orca_plot Gaussian cube generator & HPC bundle exporter
- Full thermochemical + electronic + conceptual DFT critical numbers extraction
- Publication-grade combined Energy Diagram + 3D Orbital Box figure compositor
- Multi-format 300/600/1200 DPI export (PNG, TIFF LZW/Raw, PDF, JPEG)
- Automatic journal-ready Computational Details (Methods) text generator
"""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable, Optional
import weakref

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from modules.orca_parser import CM1_PER_EV, HARTREE_TO_EV, HARTREE_TO_KCAL, ORCAParser
from modules.publication_renderer import (
    COVALENT_RADII,
    CYLVIEW_ELEMENT_COLORS,
    DISPLAY_RADII,
    EXPORT_FORMATS,
    _format_element_symbol,
    detect_bonds,
)

BOHR_TO_ANGSTROM = 0.529177210903
ANGSTROM_TO_BOHR = 1.0 / BOHR_TO_ANGSTROM

PERIODIC_TABLE: tuple[str, ...] = (
    "",
    "H", "He", "Li", "Be", "B", "C", "N", "O", "F", "Ne",
    "Na", "Mg", "Al", "Si", "P", "S", "Cl", "Ar",
    "K", "Ca", "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn",
    "Ga", "Ge", "As", "Se", "Br", "Kr",
    "Rb", "Sr", "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag", "Cd",
    "In", "Sn", "Sb", "Te", "I", "Xe",
    "Cs", "Ba", "La", "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy",
    "Ho", "Er", "Tm", "Yb", "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt",
    "Au", "Hg", "Tl", "Pb", "Bi", "Po", "At", "Rn",
    "Fr", "Ra", "Ac", "Th", "Pa", "U", "Np", "Pu", "Am", "Cm", "Bk", "Cf",
    "Es", "Fm", "Md", "No", "Lr", "Rf", "Db", "Sg", "Bh", "Hs", "Mt", "Ds",
    "Rg", "Cn", "Nh", "Fl", "Mc", "Lv", "Ts", "Og",
)
SYMBOL_TO_Z: dict[str, int] = {sym.upper(): idx for idx, sym in enumerate(PERIODIC_TABLE) if sym}

LOBE_COLOR_SCHEMES: dict[str, tuple[str, str]] = {
    "GaussView Forest / Burgundy": ("#2f6f3e", "#7c2d2d"),
    "Classic Blue / Red": ("#2563eb", "#dc2626"),
    "TURBOMOLE Teal / Coral": ("#0d9488", "#e11d48"),
    "Royal Indigo / Amber": ("#4338ca", "#d97706"),
    "Cyan / Rose": ("#0891b2", "#db2777"),
    "Forest / Tangerine": ("#059669", "#ea580c"),
}

FIGURE_LAYOUTS: dict[str, str] = {
    "journal_sandwich": "Journal Vertical (LUMO ↕ Gap ↕ HOMO)",
    "side_by_side": "Side-by-Side (HOMO | Gap | LUMO)",
    "multi_orbital_grid": "Multi-Orbital Grid (HOMO-1, HOMO, LUMO, LUMO+1)",
    "diagram_two_stacked": "Energy Ladder + 2 Orbitals (TURBOMOLE)",
    "compact_gap_card": "Compact Gap Bar Only (NiL₂ / CuL₂ Card)",
}

RENDER_ENGINES: dict[str, str] = {
    "live": "Live (C++17)",
    "jmol": "Jmol",
    "chimerax": "ChimeraX",
}

CALC_TYPES: tuple[str, ...] = (
    "Single Point (SP)",
    "Opt + Single Point",
    "Opt + Freq + SP",
    "TD-DFT (Excited States)",
    "Unrestricted (UKS + QRO)",
)

FRONTIER_ORBITAL_CHOICES: tuple[str, ...] = (
    "HOMO-3",
    "HOMO-2",
    "HOMO-1",
    "HOMO",
    "LUMO",
    "LUMO+1",
    "LUMO+2",
    "LUMO+3",
)

DISPERSION_KEYWORDS: dict[str, str] = {
    "None": "",
    "Grimme D3": "D3",
    "Grimme D3 (BJ)": "D3BJ",
    "Grimme D4": "D4",
}

RI_KEYWORDS: dict[str, str] = {
    "None": "",
    "RI": "RI",
    "RIJK": "RIJK",
    "RIJCOSX": "RIJCOSX",
}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class OrbitalGrid:
    atoms: list[tuple[str, float, float, float]]  # (Element, x, y, z) in Angstrom
    origin: np.ndarray                             # shape (3,), float32 in Angstrom
    axes: np.ndarray                               # shape (3, 3), float32 in Angstrom/voxel
    data: np.ndarray                               # shape (nx, ny, nz), float32
    source_path: str = ""
    label: str = ""

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(int(v) for v in self.data.shape)


@dataclass
class OrbitalLevel:
    index: int
    label: str                    # e.g. "HOMO", "HOMO-1", "LUMO", "LUMO+1", or "MO 14"
    spin: str = "restricted"      # "restricted", "alpha", "beta", "qro"
    occupation: float = 2.0
    energy_eh: float = 0.0
    energy_ev: float = 0.0
    cube_path: Optional[str] = None
    grid: Optional[OrbitalGrid] = None
    custom_image: Optional[Image.Image] = None
    custom_image_path: str = ""
    note: str = ""                # what to look at (example orbitals)

    @property
    def is_occupied(self) -> bool:
        return self.occupation > 0.1


@dataclass
class CriticalMetrics:
    electronic_energy: Optional[float] = None
    zpe: Optional[float] = None
    total_thermal_energy: Optional[float] = None
    total_enthalpy: Optional[float] = None
    entropy_term: Optional[float] = None
    gibbs_energy: Optional[float] = None
    g_minus_eel: Optional[float] = None
    temperature_k: Optional[float] = None
    pressure_atm: Optional[float] = None
    homo_ev: Optional[float] = None
    homo_eh: Optional[float] = None
    homo_idx: Optional[int] = None
    lumo_ev: Optional[float] = None
    lumo_eh: Optional[float] = None
    lumo_idx: Optional[int] = None
    gap_ev: Optional[float] = None
    gap_kcal: Optional[float] = None
    gap_eh: Optional[float] = None
    gap_nm: Optional[float] = None
    chemical_potential_ev: Optional[float] = None
    chemical_hardness_ev: Optional[float] = None
    electrophilicity_ev: Optional[float] = None
    dipole_debye: Optional[float] = None
    imaginary_modes: Optional[int] = None
    lowest_freq_cm1: Optional[float] = None
    s2_expectation: Optional[float] = None
    s2_ideal: Optional[float] = None
    scf_converged: Optional[bool] = None
    opt_converged: Optional[bool] = None
    n_basis: Optional[int] = None
    n_electrons: Optional[int] = None
    charge: Optional[int] = None
    multiplicity: Optional[int] = None
    orca_version: Optional[str] = None
    keywords: str = ""
    input_text: str = ""            # the input that ORCA repeats in its output
    job_type: str = ""
    source_path: str = ""
    n_tddft_states: int = 0
    first_tddft_ev: Optional[float] = None
    first_tddft_nm: Optional[float] = None
    first_tddft_fosc: Optional[float] = None


@dataclass
class CalculationConfig:
    title: str = "homo_lumo_job"
    rows: list[tuple[str, float, float, float]] = field(default_factory=list)
    calc_type: str = "Single Point (SP)"
    method_type: str = "DFT"
    functional: str = "B3LYP"
    basis: str = "def2-TZVP"
    dispersion: str = "Grimme D3 (BJ)"
    ri_approx: str = "RIJCOSX"
    aux_basis: str = "def2/J"
    grid_size: str = "Default"
    scf_acc: str = "TightSCF"
    use_solvent: bool = False
    solvent: str = "Dichloromethane"
    charge: int = 0
    multiplicity: int = 1
    nprocs: int = 8
    maxcore: int = 2000
    selected_orbitals: list[str] = field(
        default_factory=lambda: ["HOMO-1", "HOMO", "LUMO", "LUMO+1"]
    )
    cube_grid: int = 64
    spin_channel: str = "auto"
    orca_dir: str = ""
    tddft_nroots: int = 10


@dataclass
class OrbitalRenderStyle:
    isovalue: float = 0.04
    opacity: float = 0.68
    atom_scale: float = 1.15
    color_scheme: str = "GaussView Forest / Burgundy"
    pos_color: str = "#2f6f3e"
    neg_color: str = "#7c2d2d"
    bg_color: str = "#ffffff"
    transparent_bg: bool = False
    hide_ch: bool = False
    energy_unit: str = "eV"          # "eV", "kcal/mol", "Eh"
    show_gap_kcal: bool = False
    show_electron_arrows: bool = True
    show_bar_energies: bool = False
    figure_title: str = ""
    grid_orbitals: list[str] = field(default_factory=lambda: ["HOMO-1", "HOMO", "LUMO", "LUMO+1"])
    layout: str = "journal_sandwich"
    render_engine: str = "live"      # "live", "jmol", "chimerax"
    font_scale: float = 1.0


@dataclass
class BoxCamera:
    rx: float = 20.0
    ry: float = -24.0
    roll: float = 0.0
    zoom: float = 1.16
    pan_x: float = 0.0
    pan_y: float = 0.0


# ---------------------------------------------------------------------------
# Font & Geometry helpers
# ---------------------------------------------------------------------------


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    px = max(9, int(round(size)))
    if bold:
        candidates = (
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "DejaVuSans-Bold.ttf",
        )
    else:
        candidates = (
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "DejaVuSans.ttf",
        )
    for path in candidates:
        try:
            return ImageFont.truetype(path, px)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def parse_xyz_or_inp_text(text: str) -> list[tuple[str, float, float, float]]:
    """Parse raw XYZ lines, full .xyz files, or ORCA '* xyz q m ... *' blocks."""
    raw = (text or "").replace("\ufeff", "").replace("\u2212", "-").replace("\u2013", "-")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return []

    # Check for ORCA * xyz block
    xyz_rows: list[tuple[str, float, float, float]] = []
    in_xyz_block = False
    has_orca_block = any(re.match(r"^\*\s*xyz\b", ln, re.I) for ln in lines)
    if has_orca_block:
        for ln in lines:
            if re.match(r"^\*\s*xyz\b", ln, re.I):
                in_xyz_block = True
                continue
            if in_xyz_block:
                if ln.startswith("*"):
                    break
                row = _parse_single_coord_line(ln)
                if row is not None:
                    xyz_rows.append(row)
        if xyz_rows:
            return xyz_rows

    # Standard .xyz header check (first line = atom count integer)
    start_idx = 0
    if re.fullmatch(r"\d+", lines[0]) and len(lines) >= 3:
        start_idx = 2

    for ln in lines[start_idx:]:
        if ln.startswith("#") or ln.startswith("!"):
            continue
        row = _parse_single_coord_line(ln)
        if row is not None:
            xyz_rows.append(row)
    return xyz_rows


def _parse_single_coord_line(line: str) -> Optional[tuple[str, float, float, float]]:
    parts = line.split("#", 1)[0].replace(",", " ").split()
    if len(parts) < 4:
        return None
    elem_tok = parts[0]
    # Handle InputCreator optional atom-index prefix (e.g. "0 C 0.0 0.0 0.0")
    if elem_tok.isdigit() and len(parts) >= 5 and re.fullmatch(r"[A-Za-z]{1,3}", parts[1]):
        elem_tok, x_s, y_s, z_s = parts[1], parts[2], parts[3], parts[4]
    else:
        if elem_tok.isdigit():
            z_num = int(elem_tok)
            if 1 <= z_num < len(PERIODIC_TABLE):
                elem_tok = PERIODIC_TABLE[z_num]
            else:
                return None
        x_s, y_s, z_s = parts[1], parts[2], parts[3]

    clean_el = re.sub(r"\d+$", "", elem_tok)
    if not re.fullmatch(r"[A-Za-z]{1,3}", clean_el):
        return None
    try:
        x, y, z = float(x_s), float(y_s), float(z_s)
    except ValueError:
        return None
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    return (_format_element_symbol(clean_el), x, y, z)


def format_rows_as_xyz(rows: list[tuple[str, float, float, float]]) -> str:
    return "\n".join(f"{el:<3s} {x:13.8f} {y:13.8f} {z:13.8f}" for el, x, y, z in rows)


def _detect_covalent_bonds(rows: list[tuple[str, float, float, float]]) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    if len(rows) < 2:
        return [], {}
    return detect_bonds(rows)


# ---------------------------------------------------------------------------
# Cube / PLT Parsers & Writer
# ---------------------------------------------------------------------------


def parse_gaussian_cube(path: str | Path, label: str = "") -> OrbitalGrid:
    """Parse an ASCII Gaussian .cube file into an Angstrom-unit OrbitalGrid."""
    p = Path(path)
    with p.open("r", encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
    if len(lines) < 7:
        raise ValueError(f"Incomplete cube file: {p.name}")

    def _hdr_row(line: str) -> tuple[int, np.ndarray]:
        toks = line.split()
        if len(toks) < 4:
            raise ValueError(f"Invalid cube header line: {line!r}")
        return int(toks[0]), np.array([float(toks[1]), float(toks[2]), float(toks[3])], dtype=np.float64)

    n_atoms_raw, origin_raw = _hdr_row(lines[2])
    # Gaussian cube convention: negative n_atoms indicates orbital metadata line before values,
    # while sign of voxel counts controls units (positive = Bohr, negative = Angstrom).
    has_mo_header = n_atoms_raw < 0
    n_atoms = abs(n_atoms_raw)

    nx_raw, vx = _hdr_row(lines[3])
    ny_raw, vy = _hdr_row(lines[4])
    nz_raw, vz = _hdr_row(lines[5])

    def _scale_vec(count: int, vec: np.ndarray) -> tuple[int, np.ndarray]:
        n = abs(count)
        return n, (vec * BOHR_TO_ANGSTROM if count > 0 else vec)

    nx, vx_a = _scale_vec(nx_raw, vx)
    ny, vy_a = _scale_vec(ny_raw, vy)
    nz, vz_a = _scale_vec(nz_raw, vz)
    if min(nx, ny, nz) < 2:
        raise ValueError(f"Invalid cube grid dimensions: {(nx, ny, nz)}")

    # Origin uses Bohr unless all voxel counts are negative (Angstrom)
    use_bohr = (nx_raw > 0) or (ny_raw > 0) or (nz_raw > 0)
    origin_a = (origin_raw * BOHR_TO_ANGSTROM if use_bohr else origin_raw).astype(np.float32)

    atoms: list[tuple[str, float, float, float]] = []
    idx = 6
    for _ in range(n_atoms):
        if idx >= len(lines):
            raise ValueError("Unexpected EOF while reading cube atoms.")
        toks = lines[idx].split()
        idx += 1
        if len(toks) < 5:
            raise ValueError(f"Invalid atom line in cube: {lines[idx - 1]!r}")
        z_num = abs(int(float(toks[0])))
        sym = PERIODIC_TABLE[z_num] if 0 < z_num < len(PERIODIC_TABLE) else "C"
        scale = BOHR_TO_ANGSTROM if use_bohr else 1.0
        atoms.append((sym, float(toks[2]) * scale, float(toks[3]) * scale, float(toks[4]) * scale))

    if has_mo_header and idx < len(lines):
        # Optional MO list header line(s): <n_mo> <mo_1> ...
        mo_toks = lines[idx].split()
        try:
            n_mo = int(float(mo_toks[0]))
            # Consume tokens covering 1 + n_mo integers
            needed = 1 + max(0, n_mo)
            consumed = len(mo_toks)
            idx += 1
            while consumed < needed and idx < len(lines):
                consumed += len(lines[idx].split())
                idx += 1
        except (ValueError, IndexError):
            pass

    val_text = " ".join(lines[idx:])
    vals = np.fromstring(val_text, sep=" ", dtype=np.float32)
    expected = nx * ny * nz
    if vals.size < expected:
        raise ValueError(f"Cube file {p.name} has {vals.size} grid values; expected {expected}.")
    data = np.ascontiguousarray(vals[:expected].reshape((nx, ny, nz)), dtype=np.float32)
    axes = np.vstack([vx_a, vy_a, vz_a]).astype(np.float32)

    return OrbitalGrid(
        atoms=atoms,
        origin=origin_a,
        axes=axes,
        data=data,
        source_path=str(p),
        label=label or p.stem,
    )


def write_gaussian_cube(grid: OrbitalGrid, out_path: str | Path, title: str = "AutoChemy MO Cube") -> str:
    """Write an OrbitalGrid to Gaussian ASCII .cube format (in Bohr)."""
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    nx, ny, nz = grid.shape
    origin_bohr = grid.origin.astype(np.float64) * ANGSTROM_TO_BOHR
    axes_bohr = grid.axes.astype(np.float64) * ANGSTROM_TO_BOHR

    lines: list[str] = [
        f"{title}",
        "Generated by AutoChemy Publication Studio",
        f"{len(grid.atoms):5d} {origin_bohr[0]:12.6f} {origin_bohr[1]:12.6f} {origin_bohr[2]:12.6f}",
        f"{nx:5d} {axes_bohr[0, 0]:12.6f} {axes_bohr[0, 1]:12.6f} {axes_bohr[0, 2]:12.6f}",
        f"{ny:5d} {axes_bohr[1, 0]:12.6f} {axes_bohr[1, 1]:12.6f} {axes_bohr[1, 2]:12.6f}",
        f"{nz:5d} {axes_bohr[2, 0]:12.6f} {axes_bohr[2, 1]:12.6f} {axes_bohr[2, 2]:12.6f}",
    ]
    for el, x, y, z in grid.atoms:
        z_num = SYMBOL_TO_Z.get(el.upper(), 6)
        lines.append(
            f"{z_num:5d} {float(z_num):12.6f} "
            f"{x * ANGSTROM_TO_BOHR:12.6f} {y * ANGSTROM_TO_BOHR:12.6f} {z * ANGSTROM_TO_BOHR:12.6f}"
        )

    flat = np.ascontiguousarray(grid.data, dtype=np.float64).reshape(-1)
    chunk_lines: list[str] = []
    # 6 values per row across each z pencil
    for ix in range(nx):
        for iy in range(ny):
            row = grid.data[ix, iy, :]
            for k in range(0, nz, 6):
                chunk_lines.append(" ".join(f"{float(v):13.5E}" for v in row[k : k + 6]))
    del flat
    p.write_text("\n".join(lines + chunk_lines) + "\n", encoding="utf-8")
    return str(p)


def parse_turbomole_plt(plt_path: str | Path, atoms: list[tuple[str, float, float, float]], label: str = "") -> OrbitalGrid:
    """Parse a binary TURBOMOLE gOpenMol .plt grid into an OrbitalGrid (Angstrom)."""
    p = Path(plt_path)
    with p.open("rb") as f:
        header = f.read(44)
        if len(header) != 44:
            raise ValueError(f"Incomplete PLT header: {p.name}")
        endian = "<" if header[:4] == b"\x03\x00\x00\x00" else ">"
        rank, _kind, nz, ny, nx = np.frombuffer(header[:20], endian + "i4").tolist()
        bounds = np.frombuffer(header[20:], endian + "f4").astype(np.float64).reshape(3, 2)[::-1] * BOHR_TO_ANGSTROM
        if rank != 3 or min(nx, ny, nz) < 2:
            raise ValueError("Invalid TURBOMOLE 3D PLT grid.")
        size = nx * ny * nz
        if size * 4 != p.stat().st_size - 44:
            raise ValueError("PLT file byte count does not match dimensions.")
        raw = np.fromfile(f, endian + "f4", count=size).reshape((nz, ny, nx))
    data = np.ascontiguousarray(raw.transpose(2, 1, 0), dtype=np.float32)
    origin = bounds[:, 0].astype(np.float32)
    axes = np.diag([
        (bounds[0, 1] - bounds[0, 0]) / max(1, nx - 1),
        (bounds[1, 1] - bounds[1, 0]) / max(1, ny - 1),
        (bounds[2, 1] - bounds[2, 0]) / max(1, nz - 1),
    ]).astype(np.float32)
    return OrbitalGrid(
        atoms=list(atoms),
        origin=origin,
        axes=axes,
        data=data,
        source_path=str(p),
        label=label or p.stem,
    )


# ---------------------------------------------------------------------------
# Example orbitals: trans-1,3-butadiene, really calculated with GFN2-xTB
# ---------------------------------------------------------------------------
# xTB 6.8.0, gas phase:  xtb butadiene.xyz --ohess vtight --gfn 2
#                        xtb xtbopt.xyz --gfn 2 --molden
# The numbers below are the geometry, the basis functions and the orbital coefficients of
# that calculation, so the orbitals are computed on a grid here and no cube file is needed.
# xTB describes the valence electrons only: 22 electrons, HOMO = orbital 11.

_DEMO_SOURCE = "Demo: trans-1,3-Butadiene (GFN2-xTB)"

_DEMO_ATOMS: list[tuple[str, float, float, float]] = [
    ("C", -1.786075, -0.404375, 0.0),
    ("C", -0.658869, 0.298679, 0.0),
    ("C", 0.658869, -0.298679, 0.0),
    ("C", 1.786075, 0.404375, 0.0),
    ("H", -2.754210, 0.066239, 0.0),
    ("H", -1.777970, -1.482368, 0.0),
    ("H", -0.690683, 1.380772, 0.0),
    ("H", 0.690683, -1.380772, 0.0),
    ("H", 1.777970, 1.482368, 0.0),
    ("H", 2.754210, -0.066239, 0.0),
]

# (exponent in bohr^-2, coefficient including the normalisation of the Gaussian)
_DEMO_BASIS = {
    ("C", "s"): ((51.049363096, -0.163120632), (8.791122741, -0.199110246), (0.706404222, 0.318820478), (0.269228134, 0.127065042)),
    ("C", "p"): ((5.826365614, 0.737164515), (1.510689602, 0.682163716), (0.532564833, 0.357830539), (0.212023237, 0.053983030)),
    ("H", "s"): ((3.370227698, 0.273591106), (0.613891182, 0.264605407), (0.166142911, 0.082465948)),
}

# number, label, occupation, energy (Eh), coefficients (C: s px py pz, H: s, in the order of the atoms), what to see
_DEMO_ORBITALS = (
    (9, "HOMO-2", 2.0, -0.449403011,
     (0, 0, 0, 0.344943, 0, 0, 0, 0.505388, 0, 0, 0, 0.505388, 0, 0, 0, 0.344945, 0, 0, 0, 0, 0, 0),
     "lowest π orbital: all four carbons in phase, no node along the chain"),
    (10, "HOMO-1", 2.0, -0.425570590,
     (0.018726, -0.139170, 0.196419, 0, 0.063883, 0.231700, -0.287773, 0, 0.063884, -0.231700, 0.287772, 0, 0.018726, 0.139169, -0.196417, 0, 0.249690, -0.229017, -0.310262, -0.310261, -0.229015, 0.249688),
     "σ orbital: lies in the plane of the molecule, along the bonds"),
    (11, "HOMO", 2.0, -0.386874727,
     (0, 0, 0, 0.552894, 0, 0, 0, 0.370008, 0, 0, 0, -0.370005, 0, 0, 0, -0.552895, 0, 0, 0, 0, 0, 0),
     "π orbital: one node, in the middle of the chain. The two outer C-C bonds are bonding"),
    (12, "LUMO", 0.0, -0.247835973,
     (0, 0, 0, -0.636600, 0, 0, 0, 0.438508, 0, 0, 0, 0.438511, 0, 0, 0, -0.636599, 0, 0, 0, 0, 0, 0),
     "empty π* orbital: two nodes, across the outer C-C bonds. The middle bond is bonding"),
    (13, "LUMO+1", 0.0, -0.141692492,
     (0, 0, 0, -0.468535, 0, 0, 0, 0.704819, 0, 0, 0, -0.704819, 0, 0, 0, 0.468533, 0, 0, 0, 0, 0, 0),
     "empty π* orbital: three nodes, one across every C-C bond"),
    (14, "LUMO+2", 0.0, 0.115901558,
     (0.492072, -0.033210, -0.183873, 0, -0.570690, -0.076917, -0.239341, 0, 0.570690, -0.076916, -0.239340, 0, -0.492073, -0.033211, -0.183873, 0, -0.230589, -0.440040, 0.584306, -0.584306, 0.440042, 0.230590),
     "empty σ* orbital: symmetric above and below the plane of the molecule"),
)


def _demo_orbital_values(points_bohr: np.ndarray, coefficients) -> np.ndarray:
    """Value of one example orbital (atomic units) at points (..., 3) in bohr."""
    psi = np.zeros(points_bohr.shape[:-1])
    c = iter(coefficients)
    for el, *xyz in _DEMO_ATOMS:
        d = points_bohr - np.array(xyz) * ANGSTROM_TO_BOHR
        r2 = (d * d).sum(-1)
        for kind in ("s", "p") if el == "C" else ("s",):
            radial = sum(k * np.exp(-a * r2) for a, k in _DEMO_BASIS[el, kind])
            if kind == "s":
                psi += next(c) * radial
            else:
                psi += (next(c) * d[..., 0] + next(c) * d[..., 1] + next(c) * d[..., 2]) * radial
    return psi


def _is_demo(metrics: Optional[CriticalMetrics]) -> bool:
    return bool(metrics and str(metrics.source_path).startswith("Demo:"))


def build_demo_homo_lumo_workspace() -> tuple[CalculationConfig, list[OrbitalLevel], CriticalMetrics]:
    """Example to play with: six calculated orbitals of trans-1,3-butadiene (GFN2-xTB)."""
    atoms = list(_DEMO_ATOMS)
    step = 0.2
    half = np.array([5.2, 4.2, 3.4])
    shape = np.round(2 * half / step).astype(int) + 1
    axis = [-h + step * np.arange(n) for h, n in zip(half, shape)]
    points = np.stack(np.meshgrid(*axis, indexing="ij"), axis=-1) * ANGSTROM_TO_BOHR
    levels = [
        OrbitalLevel(
            index=number,
            label=label,
            spin="restricted",
            occupation=occupation,
            energy_eh=eh,
            energy_ev=eh * HARTREE_TO_EV,
            grid=OrbitalGrid(
                atoms=atoms,
                origin=(-half).astype(np.float32),
                axes=(np.eye(3) * step).astype(np.float32),
                data=np.ascontiguousarray(_demo_orbital_values(points, coefficients), dtype=np.float32),
                label=label,
            ),
            note=note,
        )
        for number, label, occupation, eh, coefficients, note in _DEMO_ORBITALS
    ]
    homo = next(v for v in levels if v.label == "HOMO")
    lumo = next(v for v in levels if v.label == "LUMO")
    gap_ev = lumo.energy_ev - homo.energy_ev
    mu_ev = 0.5 * (homo.energy_ev + lumo.energy_ev)
    metrics = CriticalMetrics(
        electronic_energy=-11.552702196,
        zpe=0.082837556,
        total_enthalpy=-11.464135712,
        entropy_term=0.0316576,
        gibbs_energy=-11.495793289,
        g_minus_eel=0.056908907,
        temperature_k=298.15,
        homo_ev=homo.energy_ev,
        homo_eh=homo.energy_eh,
        homo_idx=homo.index,
        lumo_ev=lumo.energy_ev,
        lumo_eh=lumo.energy_eh,
        lumo_idx=lumo.index,
        gap_ev=gap_ev,
        gap_kcal=gap_ev * (HARTREE_TO_KCAL / HARTREE_TO_EV),
        gap_eh=gap_ev / HARTREE_TO_EV,
        gap_nm=1239.841984 / gap_ev,
        chemical_potential_ev=mu_ev,
        chemical_hardness_ev=0.5 * gap_ev,
        electrophilicity_ev=mu_ev * mu_ev / gap_ev,
        dipole_debye=0.0,
        imaginary_modes=0,
        lowest_freq_cm1=144.43,
        scf_converged=True,
        opt_converged=True,
        n_basis=22,
        n_electrons=22,
        charge=0,
        multiplicity=1,
        job_type="Optimisation + Frequency",
        source_path=_DEMO_SOURCE,
    )
    # Settings for an ORCA run that the user may start with this molecule. They do not describe the example.
    cfg = CalculationConfig(
        title="butadiene_homo_lumo_demo",
        rows=atoms,
        calc_type="Opt + Freq + SP",
    )
    return cfg, levels, metrics


# ---------------------------------------------------------------------------
# Input Creator Bridge & ORCA Input / Runner / Parser
# ---------------------------------------------------------------------------


def _read_var(obj, name: str, default=None):
    val = getattr(obj, name, default)
    if hasattr(val, "get"):
        try:
            return val.get()
        except Exception:
            return default
    return default if val is None else val


def extract_settings_from_input_creator(input_creator) -> CalculationConfig:
    """Import geometry and quantum chemistry settings from InputCreatorModule5."""
    rows: list[tuple[str, float, float, float]] = []
    geom_widget = getattr(input_creator, "geom", None)
    if geom_widget is not None:
        if hasattr(geom_widget, "get"):
            try:
                geom_txt = geom_widget.get("1.0", "end")
            except TypeError:
                geom_txt = str(geom_widget.get())
        else:
            geom_txt = str(geom_widget)
        rows = parse_xyz_or_inp_text(geom_txt)
    elif hasattr(input_creator, "rows"):
        rows = [
            (_format_element_symbol(str(r[0])), float(r[1]), float(r[2]), float(r[3]))
            for r in (getattr(input_creator, "rows") or [])
        ]

    task_str = str(_read_var(input_creator, "task", "Single Point") or "").lower()
    if "opt" in task_str and "freq" in task_str:
        calc_type = "Opt + Freq + SP"
    elif "opt" in task_str:
        calc_type = "Opt + Single Point"
    elif "td" in task_str:
        calc_type = "TD-DFT (Excited States)"
    else:
        calc_type = "Single Point (SP)"

    try:
        charge = int(str(_read_var(input_creator, "charge", "0")).strip() or "0")
    except ValueError:
        charge = 0
    try:
        mult = max(1, int(str(_read_var(input_creator, "mult", "1")).strip() or "1"))
    except ValueError:
        mult = 1
    if mult > 1 and calc_type == "Single Point (SP)":
        calc_type = "Unrestricted (UKS + QRO)"

    try:
        nprocs = max(1, int(str(_read_var(input_creator, "nprocs", "8")).strip() or "8"))
    except ValueError:
        nprocs = 8
    try:
        maxcore = max(256, int(str(_read_var(input_creator, "memory", "2000")).strip() or "2000"))
    except ValueError:
        maxcore = 2000

    title = str(_read_var(input_creator, "filename", "homo_lumo_job") or "homo_lumo_job").strip()
    method_type = str(_read_var(input_creator, "method_type", "DFT") or "DFT").strip()
    functional = str(_read_var(input_creator, "method", "B3LYP") or "B3LYP").strip()
    if method_type.upper() == "HF":
        functional = "HF"
    basis = str(_read_var(input_creator, "basis", "def2-SVP") or "def2-SVP").strip()
    dispersion = str(_read_var(input_creator, "dispersion", "Grimme D3 (BJ)") or "None").strip()
    ri_approx = str(_read_var(input_creator, "ri_approx", "RI") or "None").strip()
    aux_basis = str(_read_var(input_creator, "aux_basis", "def2/J") or "").strip()
    grid_size = str(_read_var(input_creator, "grid_size", "Default") or "Default").strip()
    scf_acc = str(_read_var(input_creator, "scf_acc", "TightSCF") or "TightSCF").strip()
    use_solvent = bool(_read_var(input_creator, "use_solvent", False))
    solvent = str(_read_var(input_creator, "solvent", "Dichloromethane") or "Dichloromethane").strip()
    orca_dir = str(_read_var(input_creator, "orca_path", "") or "").strip()

    return CalculationConfig(
        title=re.sub(r"[^A-Za-z0-9_.-]+", "_", title) or "homo_lumo_job",
        rows=rows,
        calc_type=calc_type,
        method_type=method_type,
        functional=functional,
        basis=basis,
        dispersion=dispersion,
        ri_approx=ri_approx,
        aux_basis=aux_basis,
        grid_size=grid_size,
        scf_acc=scf_acc,
        use_solvent=use_solvent,
        solvent=solvent,
        charge=charge,
        multiplicity=mult,
        nprocs=nprocs,
        maxcore=maxcore,
        orca_dir=orca_dir,
    )


def build_orca_input(cfg: CalculationConfig) -> str:
    """Build a complete ORCA input file tailored for orbital/HOMO-LUMO visualization."""
    if not cfg.rows:
        raise ValueError("No atomic coordinates provided.")

    parts: list[str] = []
    if cfg.multiplicity > 1 or cfg.calc_type == "Unrestricted (UKS + QRO)":
        parts.append("UKS" if cfg.method_type.upper() != "HF" else "UHF")

    func = cfg.functional.strip() or "B3LYP"
    parts.append(func)

    basis = cfg.basis.strip() or "def2-SVP"
    parts.append(basis)

    disp_kw = DISPERSION_KEYWORDS.get(cfg.dispersion, cfg.dispersion if cfg.dispersion not in ("", "None") else "")
    if disp_kw:
        parts.append(disp_kw)

    ri_kw = RI_KEYWORDS.get(cfg.ri_approx, cfg.ri_approx if cfg.ri_approx not in ("", "None") else "")
    if ri_kw:
        parts.append(ri_kw)
        if cfg.aux_basis.strip():
            parts.append(cfg.aux_basis.strip())

    if cfg.scf_acc.strip():
        parts.append(cfg.scf_acc.strip())

    if cfg.grid_size.strip() and cfg.grid_size.strip().lower() != "default":
        parts.append(cfg.grid_size.strip())

    if cfg.calc_type == "Opt + Single Point":
        parts.append("Opt")
    elif cfg.calc_type == "Opt + Freq + SP":
        parts.extend(["Opt", "Freq"])

    if cfg.use_solvent and cfg.solvent.strip():
        solv_clean = cfg.solvent.strip().replace(" ", "")
        parts.append(f"CPCM({solv_clean})")

    lines = [
        f"# Generated by AutoChemy HOMO-LUMO Studio — {cfg.title}",
        "! " + " ".join(parts),
        "",
        f"%pal nprocs {max(1, int(cfg.nprocs))} end",
        f"%maxcore {max(256, int(cfg.maxcore))}",
        "",
        "%output",
        "  Print[P_Basis] 2",
        "  Print[P_MOs] 1",
        "end",
    ]

    if cfg.multiplicity > 1 or cfg.calc_type == "Unrestricted (UKS + QRO)":
        lines += ["", "%scf", "  UHFNO true", "end"]

    if cfg.calc_type == "TD-DFT (Excited States)":
        lines += ["", "%tddft", f"  nroots {max(1, int(cfg.tddft_nroots))}", "  tda true", "end"]

    lines += ["", f"* xyz {int(cfg.charge)} {max(1, int(cfg.multiplicity))}"]
    for el, x, y, z in cfg.rows:
        lines.append(f"  {el:<3s} {x:14.8f} {y:14.8f} {z:14.8f}")
    lines += ["*", ""]
    return "\n".join(lines)


def find_orca_binaries(extra_dir: str = "") -> dict[str, Optional[str]]:
    """Locate 'orca' and 'orca_plot' executables locally."""
    dirs: list[str] = []
    if extra_dir:
        cleaned = os.path.expandvars(os.path.expanduser(extra_dir.strip()))
        if os.path.isdir(cleaned):
            dirs.append(cleaned)
        elif os.path.isfile(cleaned):
            dirs.append(os.path.dirname(cleaned))
    try:
        from modules.software_manager import SoftwareManager

        saved = SoftwareManager.get_software_path("ORCA")
        if saved:
            dirs.append(os.path.dirname(saved) if os.path.isfile(saved) else saved)
    except Exception:
        pass

    result: dict[str, Optional[str]] = {}
    for exe_name in ("orca", "orca_plot"):
        hit: Optional[str] = None
        for d in dirs:
            for cand_name in (exe_name + ".exe", exe_name) if os.name == "nt" else (exe_name,):
                cand = os.path.join(d, cand_name)
                if os.path.isfile(cand) and (os.name == "nt" or os.access(cand, os.X_OK)):
                    hit = cand
                    break
            if hit:
                break
        result[exe_name] = hit or shutil.which(exe_name)
    return result


def _label_orbitals_from_orca(
    raw_orbs: list,
    spin: str,
) -> tuple[list[OrbitalLevel], Optional[OrbitalLevel], Optional[OrbitalLevel]]:
    occ = [o for o in raw_orbs if o.occupation > 0.1]
    virt = [o for o in raw_orbs if o.occupation <= 0.1]
    homo = occ[-1] if occ else None
    lumo = virt[0] if virt else None

    out: list[OrbitalLevel] = []
    prefix = "" if spin == "restricted" else ("α " if spin == "alpha" else ("β " if spin == "beta" else "QRO "))

    for o in raw_orbs:
        if homo is not None and o.index == homo.index:
            rel = f"{prefix}HOMO"
        elif homo is not None and 0 < (homo.index - o.index) <= 9 and o.occupation > 0.1:
            rel = f"{prefix}HOMO-{homo.index - o.index}"
        elif lumo is not None and o.index == lumo.index:
            rel = f"{prefix}LUMO"
        elif lumo is not None and 0 < (o.index - lumo.index) <= 9 and o.occupation <= 0.1:
            rel = f"{prefix}LUMO+{o.index - lumo.index}"
        else:
            rel = f"{prefix}MO {o.index}"
        out.append(
            OrbitalLevel(
                index=int(o.index),
                label=rel,
                spin=spin,
                occupation=float(o.occupation),
                energy_eh=float(o.energy_eh),
                energy_ev=float(o.energy_ev),
            )
        )

    homo_lvl = next((lv for lv in out if homo is not None and lv.index == homo.index), None)
    lumo_lvl = next((lv for lv in out if lumo is not None and lv.index == lumo.index), None)
    return out, homo_lvl, lumo_lvl


def parse_orca_homo_lumo_output(
    out_path: str | Path,
    spin_pref: str = "auto",
) -> tuple[list[OrbitalLevel], CriticalMetrics, list[tuple[str, float, float, float]], dict]:
    """Parse an ORCA .out file into orbital levels, critical metrics, geometry, and file discovery."""
    p = Path(out_path)
    parser = ORCAParser(str(p))
    rep = parser.get_full_report()

    orbs_dict = rep.get("orbitals") or {}
    alpha_raw = orbs_dict.get("alpha") or []
    beta_raw = orbs_dict.get("beta") or []

    all_levels: list[OrbitalLevel] = []
    if alpha_raw and not beta_raw:
        lvls_a, homo_lvl, lumo_lvl = _label_orbitals_from_orca(alpha_raw, "restricted")
        all_levels.extend(lvls_a)
    else:
        lvls_a, homo_a, lumo_a = _label_orbitals_from_orca(alpha_raw, "alpha")
        lvls_b, homo_b, lumo_b = _label_orbitals_from_orca(beta_raw, "beta")
        all_levels.extend(lvls_a)
        all_levels.extend(lvls_b)
        if spin_pref == "beta" and homo_b is not None:
            homo_lvl, lumo_lvl = homo_b, lumo_b
        else:
            homo_lvl, lumo_lvl = homo_a, lumo_a

    # Prefer frontier metrics from chosen channel or ORCAParser summary
    fr = rep.get("frontier") or {}
    homo_ev = homo_lvl.energy_ev if homo_lvl else fr.get("homo_ev")
    lumo_ev = lumo_lvl.energy_ev if lumo_lvl else fr.get("lumo_ev")
    homo_eh = homo_lvl.energy_eh if homo_lvl else (homo_ev / HARTREE_TO_EV if homo_ev is not None else None)
    lumo_eh = lumo_lvl.energy_eh if lumo_lvl else (lumo_ev / HARTREE_TO_EV if lumo_ev is not None else None)
    homo_idx = homo_lvl.index if homo_lvl else fr.get("homo_idx")
    lumo_idx = lumo_lvl.index if lumo_lvl else fr.get("lumo_idx")

    gap_ev = (lumo_ev - homo_ev) if (homo_ev is not None and lumo_ev is not None) else fr.get("gap_ev")
    gap_kcal = (gap_ev * (HARTREE_TO_KCAL / HARTREE_TO_EV)) if gap_ev is not None else None
    gap_eh = (gap_ev / HARTREE_TO_EV) if gap_ev is not None else None
    gap_nm = (1239.841984 / gap_ev) if (gap_ev is not None and gap_ev > 1e-6) else None

    if homo_ev is not None and lumo_ev is not None and gap_ev is not None and gap_ev > 1e-6:
        mu_ev = 0.5 * (homo_ev + lumo_ev)
        eta_ev = 0.5 * (lumo_ev - homo_ev)
        omega_ev = (mu_ev * mu_ev) / (2.0 * eta_ev) if eta_ev > 1e-9 else None
    else:
        mu_ev = eta_ev = omega_ev = None

    thermo = rep.get("thermo") or {}
    freqs = rep.get("frequencies") or []
    lowest_freq = min((f.frequency for f in freqs), default=None) if freqs else None
    dipole = rep.get("dipole") or {}
    job = rep.get("job") or {}
    scf = rep.get("scf") or {}
    excited = rep.get("excited_states") or []

    elec_e = rep.get("electronic_energy")
    if elec_e is None:
        elec_e = thermo.get("electronic_energy")
    if elec_e is None:
        elec_e = rep.get("final_energy")

    metrics = CriticalMetrics(
        electronic_energy=elec_e,
        zpe=thermo.get("zpe"),
        total_thermal_energy=thermo.get("total_thermal_energy"),
        total_enthalpy=rep.get("total_enthalpy") if rep.get("total_enthalpy") is not None else thermo.get("total_enthalpy"),
        entropy_term=thermo.get("entropy_term"),
        gibbs_energy=rep.get("gibbs_energy") if rep.get("gibbs_energy") is not None else thermo.get("gibbs_energy"),
        g_minus_eel=rep.get("thermal_correction") if rep.get("thermal_correction") is not None else thermo.get("g_minus_eel"),
        temperature_k=thermo.get("temperature"),
        pressure_atm=thermo.get("pressure"),
        homo_ev=homo_ev,
        homo_eh=homo_eh,
        homo_idx=homo_idx,
        lumo_ev=lumo_ev,
        lumo_eh=lumo_eh,
        lumo_idx=lumo_idx,
        gap_ev=gap_ev,
        gap_kcal=gap_kcal,
        gap_eh=gap_eh,
        gap_nm=gap_nm,
        chemical_potential_ev=mu_ev,
        chemical_hardness_ev=eta_ev,
        electrophilicity_ev=omega_ev,
        dipole_debye=dipole.get("debye"),
        # Without a frequency section there is no statement about imaginary modes
        imaginary_modes=rep.get("imaginary_modes") if freqs else None,
        lowest_freq_cm1=lowest_freq,
        s2_expectation=rep.get("s2_expectation"),
        s2_ideal=rep.get("s2_ideal"),
        scf_converged=(scf.get("not_converged", 0) == 0 and bool(scf.get("cycles"))) if scf else None,
        opt_converged=rep.get("geo_opt_converged"),
        n_basis=job.get("n_basis"),
        n_electrons=job.get("n_electrons"),
        charge=job.get("charge"),
        multiplicity=job.get("multiplicity"),
        orca_version=job.get("version"),
        keywords=str(job.get("keywords") or ""),
        input_text="\n".join(parser.get_input_lines()),
        job_type=str(rep.get("job_type") or ""),
        source_path=str(p),
        n_tddft_states=len(excited),
        first_tddft_ev=excited[0].energy_ev if excited else None,
        first_tddft_nm=excited[0].wavelength_nm if excited else None,
        first_tddft_fosc=excited[0].fosc if excited else None,
    )

    geom_objs = rep.get("geometry") or []
    rows = [(_format_element_symbol(g.atom), float(g.x), float(g.y), float(g.z)) for g in geom_objs]

    # Discover .gbw, .qro, and matching .cube files next to .out
    stem = p.with_suffix("")
    gbw_path = str(stem.with_suffix(".gbw")) if stem.with_suffix(".gbw").is_file() else ""
    qro_path = str(stem.with_suffix(".qro")) if stem.with_suffix(".qro").is_file() else ""

    cube_map: dict[int, str] = {}
    for cube_file in sorted(p.parent.glob("*.cube")):
        m = re.search(r"(?:mo|orb)[_-]?(\d+)", cube_file.stem, re.I)
        if m:
            cube_map[int(m.group(1))] = str(cube_file)
    for lv in all_levels:
        if lv.index in cube_map and not lv.cube_path:
            lv.cube_path = cube_map[lv.index]

    extra = {"gbw_path": gbw_path, "qro_path": qro_path, "cube_map": cube_map, "status": rep.get("status", "")}
    return all_levels, metrics, rows, extra


def resolve_relative_orbital_names(
    levels: list[OrbitalLevel],
    requested: list[str],
    spin: str = "auto",
) -> list[OrbitalLevel]:
    """Resolve names like ['HOMO-1', 'HOMO', 'LUMO', 'LUMO+1'] to matching OrbitalLevels."""
    if not levels:
        return []
    pref_spin = spin
    if pref_spin == "auto":
        spins = {lv.spin for lv in levels}
        pref_spin = "restricted" if "restricted" in spins else ("alpha" if "alpha" in spins else next(iter(spins)))

    chan = [lv for lv in levels if lv.spin == pref_spin] or list(levels)
    occ = [lv for lv in chan if lv.is_occupied]
    virt = [lv for lv in chan if not lv.is_occupied]

    chosen: list[OrbitalLevel] = []
    seen_ids: set[tuple[int, str]] = set()
    for token in requested:
        tok = token.strip().upper()
        match_lv: Optional[OrbitalLevel] = None
        if tok == "HOMO" and occ:
            match_lv = occ[-1]
        elif tok.startswith("HOMO-") and occ:
            try:
                off = int(tok.split("-", 1)[1])
                if len(occ) > off:
                    match_lv = occ[-1 - off]
            except ValueError:
                pass
        elif tok == "LUMO" and virt:
            match_lv = virt[0]
        elif tok.startswith("LUMO+") and virt:
            try:
                off = int(tok.split("+", 1)[1])
                if len(virt) > off:
                    match_lv = virt[off]
            except ValueError:
                pass
        else:
            for lv in chan:
                if lv.label.upper() == tok or f"MO {lv.index}" == tok:
                    match_lv = lv
                    break
        if match_lv is not None and (match_lv.index, match_lv.spin) not in seen_ids:
            seen_ids.add((match_lv.index, match_lv.spin))
            chosen.append(match_lv)
    return chosen


def run_orca_plot_for_orbitals(
    orb_file: str | Path,
    mo_specs: list[tuple[int, int]],
    grid_n: int,
    orca_plot_exe: str,
    out_dir: str | Path,
    log_cb: Optional[Callable[[str], None]] = None,
) -> dict[tuple[int, int], str]:
    """Generate Gaussian .cube files via 'orca_plot <orb_file> -i' for (mo_idx, spin_op)."""
    src = Path(orb_file)
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    if not src.is_file():
        raise FileNotFoundError(f"Orbital file not found: {src}")
    if not orca_plot_exe or not os.path.isfile(orca_plot_exe):
        raise FileNotFoundError("orca_plot executable was not found.")

    from modules import orca_plot_run     # not part of the website's copy, which cannot start programs

    written: dict[tuple[int, int], str] = {}
    grid_val = max(24, min(200, int(grid_n)))

    # Group by spin operator (0=alpha/restricted, 1=beta)
    by_op: dict[int, list[int]] = {}
    for mo_idx, spin_op in mo_specs:
        by_op.setdefault(int(spin_op), []).append(int(mo_idx))

    for spin_op, indices in by_op.items():
        orca_plot_run.copy_with_densities(str(src), str(dest / src.name))
        if log_cb:
            log_cb(f"Running orca_plot on {src.name} (operator={spin_op}, grid={grid_val}^3, MOs={indices})...")
        found = orca_plot_run.write_cubes(orca_plot_exe, src.name, str(dest), indices, grid_val, spin_op)
        for mo_idx in indices:
            if mo_idx in found:
                written[(mo_idx, spin_op)] = found[mo_idx]
                if log_cb:
                    log_cb(f"  Generated {os.path.basename(found[mo_idx])}")
            elif log_cb:
                log_cb(f"  No cube file for orbital {mo_idx}")
    return written


def run_homo_lumo_orca_workflow(
    cfg: CalculationConfig,
    work_dir: str | Path,
    log_cb: Optional[Callable[[str], None]] = None,
    stop_event=None,
) -> dict:
    """Execute ORCA calculation locally, parse metrics/MOs, and generate .cube files."""
    bins = find_orca_binaries(cfg.orca_dir)
    orca_exe = bins.get("orca")
    orca_plot_exe = bins.get("orca_plot")
    if not orca_exe:
        raise FileNotFoundError(
            "Local 'orca' executable was not found. Configure ORCA in Settings/Software Manager or use 'Export HPC Bundle...'."
        )

    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    inp_path = wdir / f"{cfg.title}.inp"
    out_path = wdir / f"{cfg.title}.out"
    inp_path.write_text(build_orca_input(cfg), encoding="utf-8")

    if log_cb:
        log_cb(f"Wrote ORCA input: {inp_path}")
        log_cb(f"Starting ORCA: {orca_exe} {inp_path.name}")

    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with out_path.open("w", encoding="utf-8") as fout:
        proc = subprocess.Popen(
            [orca_exe, str(inp_path.name)],
            cwd=str(wdir),
            stdout=fout,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=flags,
        )
        while proc.poll() is None:
            if stop_event is not None and stop_event.is_set():
                proc.terminate()
                raise InterruptedError("ORCA calculation stopped by user.")
            time.sleep(0.2)

    # ORCA can end with code 0 although it failed, so its own last words count.
    text = out_path.read_text(errors="replace") if out_path.is_file() else ""
    if "ORCA TERMINATED NORMALLY" not in text:
        raise RuntimeError(f"ORCA did not end normally (exit code {proc.returncode}).\n{text[-800:]}")

    if log_cb:
        log_cb("ORCA calculation finished cleanly. Parsing output & orbitals...")

    levels, metrics, rows, extra = parse_orca_homo_lumo_output(out_path, spin_pref=cfg.spin_channel)
    orb_file = extra.get("qro_path") or extra.get("gbw_path")
    target_levels = resolve_relative_orbital_names(levels, cfg.selected_orbitals, spin=cfg.spin_channel)

    if orb_file and orca_plot_exe and target_levels:
        specs = [(lv.index, 1 if lv.spin == "beta" else 0) for lv in target_levels]
        cube_paths = run_orca_plot_for_orbitals(
            orb_file, specs, cfg.cube_grid, orca_plot_exe, wdir, log_cb=log_cb
        )
        for lv in target_levels:
            op = 1 if lv.spin == "beta" else 0
            cpath = cube_paths.get((lv.index, op))
            if cpath:
                lv.cube_path = cpath
                lv.grid = parse_gaussian_cube(cpath, label=lv.label)
    elif not orca_plot_exe and log_cb:
        log_cb("Warning: orca_plot not found — loaded orbital energies only (no 3D cubes generated).")

    return {
        "levels": levels,
        "metrics": metrics,
        "rows": rows,
        "extra": extra,
        "out_path": str(out_path),
    }


def export_hpc_bundle(cfg: CalculationConfig, dest_dir: str | Path) -> list[str]:
    """Export a self-contained ORCA + orca_plot HPC bundle (.inp + .sh + .bat)."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    stem = cfg.title or "homo_lumo_job"
    inp_path = dest / f"{stem}.inp"
    sh_path = dest / f"run_{stem}.sh"
    bat_path = dest / f"run_{stem}.bat"

    inp_path.write_text(build_orca_input(cfg), encoding="utf-8")

    sh_lines = [
        "#!/bin/bash",
        "# AutoChemy HOMO-LUMO Workflow Bundle (ORCA + orca_plot)",
        "set -e",
        'cd "$(dirname "$0")"',
        f'ORCA_EXE="${{ORCA_EXE:-$(command -v orca)}}"',
        'ORCA_DIR="$(dirname "$ORCA_EXE")"',
        f'"$ORCA_EXE" "{stem}.inp" > "{stem}.out" 2>&1',
        f'echo "ORCA finished: {stem}.out"',
        'python3 - "$ORCA_DIR" << \'PY\'',
        'import os, re, subprocess, sys',
        f'txt = open("{stem}.out", errors="ignore").read()',
        'm = re.search(r"ORBITAL ENERGIES\\s*\\n[- ]+\\n\\s*NO\\s+OCC[\\s\\S]+?(?=\\n\\s*\\n)", txt)',
        'if m:',
        '    occ, vir = [], []',
        '    for ln in m.group(0).splitlines():',
        '        mm = re.match(r"^\\s*(\\d+)\\s+([012]\\.\\d+)\\s+", ln)',
        '        if mm:',
        '            (occ if float(mm.group(2)) > 0.1 else vir).append(int(mm.group(1)))',
        '    picks = [x for x in (occ[-2:] + vir[:2])]',
        f'    subprocess.run(["python3", "orca_plot_run.py", os.path.join(sys.argv[1], "orca_plot"), "{stem}.gbw", "{int(cfg.cube_grid)}", "0"] + [str(p) for p in picks], check=True)',
        'PY',
    ]
    from modules import orca_plot_run

    shutil.copy2(orca_plot_run.__file__, dest / "orca_plot_run.py")
    sh_path.write_text("\n".join(sh_lines) + "\n", encoding="utf-8")

    bat_lines = [
        "@echo off",
        "rem AutoChemy HOMO-LUMO Workflow Bundle",
        "cd /d %~dp0",
        f'orca "{stem}.inp" > "{stem}.out" 2>&1',
        f'echo Done. Open "{stem}.out" and any generated .cube files in AutoChemy HOMO-LUMO Studio.',
    ]
    bat_path.write_text("\r\n".join(bat_lines) + "\r\n", encoding="utf-8")
    return [str(inp_path), str(sh_path), str(bat_path)]


# ---------------------------------------------------------------------------
# C++17 Orbital Renderer + Pure-NumPy Fallback
# ---------------------------------------------------------------------------


def _load_orbital_cpp_lib():
    from modules.native_engine import _platform_info, load_or_build_cpp_library

    plat, arch, ext, _abi = _platform_info()
    prebuilt: list[str] = [f"orbital_surface_engine_{plat}_{arch}{ext}"]
    if plat == "darwin":
        legacy = "orbital_surface_engine.dylib"
    elif plat == "windows":
        legacy = "orbital_surface_engine.dll"
    else:
        legacy = "orbital_surface_engine.so"
    prebuilt.append(legacy)

    def _bind(lib):
        P, I, F = ct.c_void_p, ct.c_int, ct.c_float
        lib.extract_isosurface.argtypes = [P, I, I, I, P, P, F, I]
        lib.extract_isosurface.restype = P
        lib.drop_isosurface.argtypes = [P]
        lib.drop_isosurface.restype = None
        lib.render_orbital_scene.argtypes = [
            P, P, I, P, I, P, P, F, I, I, F, P, P, P, I, P
        ]
        lib.render_orbital_scene.restype = I
        return lib

    return load_or_build_cpp_library(
        "orbital_surface_engine",
        "orbital_surface_engine.cpp",
        prebuilt_names=tuple(prebuilt),
        bind_fn=_bind,
    )


_ORB_CPP_LIB = _load_orbital_cpp_lib()


def get_orbital_engine_name() -> str:
    return "C++17 SurfaceNets" if _ORB_CPP_LIB is not None else "NumPy Fallback"


def _rotation_matrix_euler(rx_deg: float, ry_deg: float, roll_deg: float = 0.0) -> np.ndarray:
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(roll_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float32)
    rot_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    rot_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    return np.ascontiguousarray(rot_z @ rot_x @ rot_y, dtype=np.float32)


def _visible_atom_mask(rows: list[tuple[str, float, float, float]], bonds: list[tuple[int, int]], hide_ch: bool) -> list[bool]:
    if not hide_ch:
        return [True] * len(rows)
    adj: dict[int, list[int]] = {i: [] for i in range(len(rows))}
    for a, b in bonds:
        adj[a].append(b)
        adj[b].append(a)
    vis = [True] * len(rows)
    for i, (el, *_xyz) in enumerate(rows):
        if el.upper() == "H":
            nbrs = adj.get(i, [])
            if nbrs and all(rows[j][0].upper() == "C" for j in nbrs):
                vis[i] = False
    return vis


class _MeshHandle:
    def __init__(self, ptr: int):
        self.ptr = ptr
        self._finalizer = weakref.finalize(self, _ORB_CPP_LIB.drop_isosurface, ptr) if (_ORB_CPP_LIB and ptr) else None


class OrbitalSceneRenderer:
    """Thread-safe C++17 / NumPy + Jmol/ChimeraX renderer with LRU caching."""

    def __init__(self, max_cached_meshes: int = 32):
        self._max_cache = max(4, max_cached_meshes)
        self._mesh_cache: dict[tuple[int, float], _MeshHandle] = {}
        self._ext_cache: dict[tuple, Image.Image] = {}

    def clear_cache(self) -> None:
        self._mesh_cache.clear()
        self._ext_cache.clear()

    def _get_mesh(self, grid: OrbitalGrid, isovalue: float) -> Optional[_MeshHandle]:
        if _ORB_CPP_LIB is None:
            return None
        iso = float(max(1e-4, min(5.0, abs(isovalue))))
        key = (id(grid.data), round(iso, 5))
        handle = self._mesh_cache.get(key)
        if handle is not None:
            return handle

        data = np.ascontiguousarray(grid.data, dtype=np.float32)
        origin = np.ascontiguousarray(grid.origin, dtype=np.float32)
        axes = np.ascontiguousarray(grid.axes, dtype=np.float32)
        nx, ny, nz = data.shape
        ptr = _ORB_CPP_LIB.extract_isosurface(
            data.ctypes.data,
            int(nx),
            int(ny),
            int(nz),
            origin.ctypes.data,
            axes.ctypes.data,
            ct.c_float(iso),
            3,
        )
        if not ptr:
            return None
        if len(self._mesh_cache) >= self._max_cache:
            oldest_key = next(iter(self._mesh_cache))
            self._mesh_cache.pop(oldest_key, None)
        handle = _MeshHandle(ptr)
        self._mesh_cache[key] = handle
        return handle

    def render_orbital_box(
        self,
        grid: OrbitalGrid,
        camera: BoxCamera,
        style: OrbitalRenderStyle,
        width: int,
        height: int,
        *,
        quick: bool = False,
        force_numpy: bool = False,
        supersample: int = 1,
    ) -> Image.Image:
        """Render a molecular orbital 3D view as a crisp PIL RGBA Image."""
        w = max(40, int(width))
        h = max(40, int(height))
        ss = 1 if quick else max(1, min(3, int(supersample)))
        while ss > 1 and (w * ss > 6400 or h * ss > 6400 or (w * ss) * (h * ss) > 28000000):
            ss -= 1
        rw, rh = w * ss, h * ss

        rows = grid.atoms
        all_bonds, bond_orders = _detect_covalent_bonds(rows)
        vis = _visible_atom_mask(rows, all_bonds, style.hide_ch)
        vis_map = {}
        vis_rows = []
        for idx, ok in enumerate(vis):
            if ok:
                vis_map[idx] = len(vis_rows)
                vis_rows.append(rows[idx])
        vis_bonds: list[tuple[int, int, int]] = []
        for a, b in all_bonds:
            if a in vis_map and b in vis_map:
                order = int(bond_orders.get((min(a, b), max(a, b)), 1))
                vis_bonds.append((vis_map[a], vis_map[b], max(1, min(3, order))))

        if rows:
            pts_all = np.array([[r[1], r[2], r[3]] for r in rows], dtype=np.float32)
            center = ((pts_all.min(axis=0) + pts_all.max(axis=0)) * 0.5).astype(np.float32)
            span = float(np.linalg.norm(pts_all - center, axis=1).max() + 1.15) * 2.0
        else:
            center = (grid.origin + 0.5 * (grid.axes @ np.array(grid.shape, dtype=np.float32))).astype(np.float32)
            span = 8.0

        # Shift center opposite to camera pan in world units
        rot = _rotation_matrix_euler(camera.rx, camera.ry, camera.roll)
        scale = (min(rw, rh) / max(1.0, span)) * max(0.25, float(camera.zoom))
        if abs(camera.pan_x) > 1e-6 or abs(camera.pan_y) > 1e-6:
            shift_cam = np.array([-camera.pan_x * span * 0.5, camera.pan_y * span * 0.5, 0.0], dtype=np.float32)
            center = (center + rot.T @ shift_cam).astype(np.float32)

        pos_rgb = np.array(ImageColor.getrgb(style.pos_color), dtype=np.float32)
        neg_rgb = np.array(ImageColor.getrgb(style.neg_color), dtype=np.float32)
        bg_rgb = np.array(ImageColor.getrgb(style.bg_color), dtype=np.float32)

        if not force_numpy and _ORB_CPP_LIB is not None:
            mesh_handle = self._get_mesh(grid, style.isovalue)
            atom_arr = np.zeros((len(vis_rows), 7), dtype=np.float32)
            atom_scale = max(0.4, min(2.5, float(getattr(style, "atom_scale", 1.15))))
            for k, (el, x, y, z) in enumerate(vis_rows):
                col = ImageColor.getrgb(CYLVIEW_ELEMENT_COLORS.get(el.upper(), "#ba95de"))
                rad = (DISPLAY_RADII.get(el.upper(), 9.6) / 28.0) * atom_scale
                atom_arr[k] = [x, y, z, rad, float(col[0]), float(col[1]), float(col[2])]
            bond_arr = np.array(vis_bonds, dtype=np.int32) if vis_bonds else np.zeros((0, 3), dtype=np.int32)
            buf = np.empty((rh, rw, 4), dtype=np.uint8)
            ok = _ORB_CPP_LIB.render_orbital_scene(
                ct.c_void_p(mesh_handle.ptr if mesh_handle else 0),
                atom_arr.ctypes.data if len(atom_arr) else 0,
                int(len(atom_arr)),
                bond_arr.ctypes.data if len(bond_arr) else 0,
                int(len(bond_arr)),
                rot.ctypes.data,
                center.ctypes.data,
                ct.c_float(scale),
                int(rw),
                int(rh),
                ct.c_float(float(style.opacity)),
                pos_rgb.ctypes.data,
                neg_rgb.ctypes.data,
                bg_rgb.ctypes.data,
                1 if style.transparent_bg else 0,
                buf.ctypes.data,
            )
            if not ok:
                raise RuntimeError(f"C++17 orbital renderer failed for size {rw}x{rh}")
            img = Image.fromarray(buf, mode="RGBA")
            if ss > 1:
                img = img.resize((w, h), Image.Resampling.LANCZOS)
            return img

        # Pure-NumPy fallback renderer (only when C++ library unavailable or force_numpy=True)
        return _numpy_render_orbital(
            grid,
            vis_rows,
            vis_bonds,
            rot,
            center,
            span,
            camera.zoom,
            w,
            h,
            style,
            pos_rgb,
            neg_rgb,
            bg_rgb,
            quick=quick,
        )

    def render_orbital_level(
        self,
        lv: Optional[OrbitalLevel],
        camera: BoxCamera,
        style: OrbitalRenderStyle,
        width: int,
        height: int,
        *,
        quick: bool = False,
        supersample: int = 1,
        custom_exe_path: str = "",
    ) -> Optional[Image.Image]:
        """Render an OrbitalLevel using imported image, external Jmol/ChimeraX, or Live C++17."""
        if lv is None:
            return None
        w = max(40, int(width))
        h = max(40, int(height))

        if lv.custom_image is not None:
            return _fit_custom_orbital_image(lv.custom_image, w, h, style)

        if lv.grid is None:
            return None

        eng = (style.render_engine or "live").lower().strip()
        if not quick and eng in ("jmol", "chimerax"):
            key = (
                eng,
                id(lv.grid.data),
                round(float(style.isovalue), 4),
                round(float(style.opacity), 3),
                style.pos_color,
                style.neg_color,
                style.bg_color,
                round(float(camera.rx), 1),
                round(float(camera.ry), 1),
                round(float(camera.zoom), 2),
                w,
                h,
                custom_exe_path,
            )
            cached = self._ext_cache.get(key)
            if cached is not None:
                return cached
            rendered = render_orbital_external(
                eng,
                lv.grid,
                camera,
                style,
                w,
                h,
                custom_path=custom_exe_path,
            )
            if len(self._ext_cache) >= 16:
                self._ext_cache.pop(next(iter(self._ext_cache)), None)
            self._ext_cache[key] = rendered
            return rendered

        return self.render_orbital_box(
            lv.grid,
            camera,
            style,
            w,
            h,
            quick=quick,
            supersample=supersample,
        )


def _shade_molecule_vec(base_rgb: np.ndarray, nx: np.ndarray, ny: np.ndarray, nz: np.ndarray) -> np.ndarray:
    """Vectorized pearl molecule shading matching orbital_surface_engine.cpp."""
    key_dir = np.array([-0.40, 0.54, 0.74], dtype=np.float32)
    key_dir /= np.linalg.norm(key_dir)
    fill_dir = np.array([0.72, -0.32, 0.52], dtype=np.float32)
    fill_dir /= np.linalg.norm(fill_dir)
    half_dir = np.array([-0.22, 0.30, 0.928], dtype=np.float32)
    half_dir /= np.linalg.norm(half_dir)

    diff_key = np.maximum(0.0, nx * key_dir[0] + ny * key_dir[1] + nz * key_dir[2])
    diff_fill = np.maximum(0.0, nx * fill_dir[0] + ny * fill_dir[1] + nz * fill_dir[2])
    spec = np.maximum(0.0, nx * half_dir[0] + ny * half_dir[1] + nz * half_dir[2])
    spec32 = spec ** 32

    rim = 1.0 - np.maximum(0.0, nz)
    light = (0.54 + 0.52 * diff_key + 0.17 * diff_fill) * (1.0 - 0.32 * rim * rim)
    shaded = (
        base_rgb * light[..., None]
        + (102.0 * spec32)[..., None]
        + np.array([12.0, 16.0, 22.0], dtype=np.float32) * (diff_fill * rim)[..., None]
    )
    return np.clip(shaded, 0.0, 255.0)


def _shade_lobe_vec(base_rgb: np.ndarray, nx: np.ndarray, ny: np.ndarray, nz: np.ndarray) -> np.ndarray:
    """Vectorized glossy Fresnel lobe shading matching orbital_surface_engine.cpp."""
    flip = np.where(nz < 0.0, np.float32(-1.0), np.float32(1.0))
    nx = nx * flip
    ny = ny * flip
    nz = nz * flip

    key_dir = np.array([-0.38, 0.55, 0.74], dtype=np.float32)
    key_dir /= np.linalg.norm(key_dir)
    fill_dir = np.array([0.62, -0.38, 0.60], dtype=np.float32)
    fill_dir /= np.linalg.norm(fill_dir)
    half_dir = np.array([-0.20, 0.30, 0.933], dtype=np.float32)
    half_dir /= np.linalg.norm(half_dir)

    key = np.maximum(0.0, nx * key_dir[0] + ny * key_dir[1] + nz * key_dir[2])
    fill = np.maximum(0.0, nx * fill_dir[0] + ny * fill_dir[1] + nz * fill_dir[2])
    sp = np.maximum(0.0, nx * half_dir[0] + ny * half_dir[1] + nz * half_dir[2])
    sp24 = sp ** 24

    fresnel = 1.0 - np.maximum(0.0, nz)
    f2 = fresnel * fresnel
    shaded = (
        base_rgb * (0.48 + 0.48 * key + 0.16 * fill)[..., None]
        + np.array([255.0, 255.0, 255.0], dtype=np.float32) * (0.28 * sp24)[..., None]
        + base_rgb * (0.12 * f2)[..., None]
        + np.array([245.0, 248.0, 255.0], dtype=np.float32) * (0.08 * f2 * fresnel)[..., None]
    )
    return np.clip(shaded, 0.0, 255.0)


def _trilinear_sample(flat: np.ndarray, nx: int, ny: int, nz: int, pts_ijk: np.ndarray) -> np.ndarray:
    px = np.clip(pts_ijk[:, 0], 0.0, nx - 1.0001)
    py = np.clip(pts_ijk[:, 1], 0.0, ny - 1.0001)
    pz = np.clip(pts_ijk[:, 2], 0.0, nz - 1.0001)
    i0 = px.astype(np.int32)
    j0 = py.astype(np.int32)
    k0 = pz.astype(np.int32)
    fx = px - i0
    fy = py - j0
    fz = pz - k0
    sy = ny * nz
    sz = nz
    base = i0 * sy + j0 * sz + k0
    c00 = flat[base] * (1.0 - fx) + flat[base + sy] * fx
    c10 = flat[base + sz] * (1.0 - fx) + flat[base + sy + sz] * fx
    c01 = flat[base + 1] * (1.0 - fx) + flat[base + sy + 1] * fx
    c11 = flat[base + sz + 1] * (1.0 - fx) + flat[base + sy + sz + 1] * fx
    return (c00 * (1.0 - fy) + c10 * fy) * (1.0 - fz) + (c01 * (1.0 - fy) + c11 * fy) * fz


def _numpy_render_orbital(
    grid: OrbitalGrid,
    rows: list[tuple[str, float, float, float]],
    bonds: list[tuple[int, int, int]],
    rot: np.ndarray,
    center: np.ndarray,
    span: float,
    zoom: float,
    w: int,
    h: int,
    style: OrbitalRenderStyle,
    pos_rgb: np.ndarray,
    neg_rgb: np.ndarray,
    bg_rgb: np.ndarray,
    *,
    quick: bool = False,
) -> Image.Image:
    """Vectorized 3D ray-marched orbital + shaded ball-and-stick fallback renderer."""
    # Scale internal render size for responsive drags and fast high-DPI exports
    if quick:
        tw = max(80, int(round(w * 0.55)))
        th = max(80, int(round(h * 0.55)))
    elif max(w, h) > 960:
        cap = 960.0 / float(max(w, h))
        tw = max(80, int(round(w * cap)))
        th = max(80, int(round(h * cap)))
    else:
        tw, th = w, h

    scale = (min(tw, th) / max(1.0, span)) * max(0.25, float(zoom))
    mol_z = np.full((th, tw), -1.0e10, dtype=np.float32)
    mol_rgb = np.zeros((th, tw, 3), dtype=np.float32)

    def _draw_capsule(pa: np.ndarray, pb: np.ndarray, r: float, c1: np.ndarray, c2: np.ndarray) -> None:
        if not (r > 0.0):
            return
        d = pb - pa
        dxy2 = max(1.0e-8, float(d[0] * d[0] + d[1] * d[1]))
        x0 = max(0, int(math.floor(min(float(pa[0]), float(pb[0])) - r - 1.0)))
        x1 = min(tw - 1, int(math.ceil(max(float(pa[0]), float(pb[0])) + r + 1.0)))
        y0 = max(0, int(math.floor(min(float(pa[1]), float(pb[1])) - r - 1.0)))
        y1 = min(th - 1, int(math.ceil(max(float(pa[1]), float(pb[1])) + r + 1.0)))
        if x1 < x0 or y1 < y0:
            return
        xs = np.arange(x0, x1 + 1, dtype=np.float32)[None, :]
        ys = np.arange(y0, y1 + 1, dtype=np.float32)[:, None]
        if float(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) < 1.0e-8:
            dx = xs - pa[0]
            dy = pa[1] - ys
            z2 = r * r - dx * dx - dy * dy
            hit = z2 >= 0.0
            if not np.any(hit):
                return
            z = np.sqrt(np.maximum(0.0, z2))
            z_hit = pa[2] + z
            t_val = np.zeros_like(z)
            dx = np.broadcast_to(dx, z.shape)
            dy = np.broadcast_to(dy, z.shape)
        else:
            t_val = np.clip(((xs - pa[0]) * d[0] + (ys - pa[1]) * d[1]) / dxy2, 0.0, 1.0)
            px = pa[0] + d[0] * t_val
            py = pa[1] + d[1] * t_val
            pz = pa[2] + d[2] * t_val
            dx = xs - px
            dy = py - ys
            z2 = r * r - dx * dx - dy * dy
            hit = z2 >= 0.0
            if not np.any(hit):
                return
            z = np.sqrt(np.maximum(0.0, z2))
            z_hit = pz + z

        sub_z = mol_z[y0 : y1 + 1, x0 : x1 + 1]
        upd = hit & (z_hit > sub_z)
        if not np.any(upd):
            return
        inv_r = np.float32(1.0 / r)
        uy, ux = np.nonzero(upd)
        nx_u = dx[uy, ux] * inv_r
        ny_u = dy[uy, ux] * inv_r
        nz_u = z[uy, ux] * inv_r
        t_u = t_val[uy, ux]
        base_u = np.where((t_u < 0.5)[:, None], c1, c2).astype(np.float32)
        shaded_u = _shade_molecule_vec(base_u, nx_u, ny_u, nz_u)
        sub_z[uy, ux] = z_hit[uy, ux]
        mol_rgb[y0 : y1 + 1, x0 : x1 + 1][uy, ux] = shaded_u

    # 1. Vectorized 3D shaded ball-and-stick molecule pass
    if rows:
        pts_world = np.array([[r[1], r[2], r[3]] for r in rows], dtype=np.float32)
        p_cam = (pts_world - center) @ rot.T * scale
        proj_pos = np.column_stack([tw * 0.5 + p_cam[:, 0], th * 0.5 - p_cam[:, 1], p_cam[:, 2]]).astype(np.float32)
        atom_scale = max(0.4, min(2.5, float(getattr(style, "atom_scale", 1.15))))
        atom_cols = [
            np.array(ImageColor.getrgb(CYLVIEW_ELEMENT_COLORS.get(el.upper(), "#ba95de")), dtype=np.float32)
            for el, *_xyz in rows
        ]
        for i, (el, *_xyz) in enumerate(rows):
            rad_px = (DISPLAY_RADII.get(el.upper(), 9.6) / 28.0) * atom_scale * scale
            _draw_capsule(proj_pos[i], proj_pos[i], rad_px, atom_cols[i], atom_cols[i])

        base_bond_rad = 0.135 * scale
        metallic_silver = np.array([194.0, 200.0, 208.0], dtype=np.float32)
        for b_item in bonds:
            i, j = int(b_item[0]), int(b_item[1])
            order = max(1, min(3, int(b_item[2]) if len(b_item) > 2 else 1))
            if i < 0 or j < 0 or i >= len(rows) or j >= len(rows):
                continue
            c1 = atom_cols[i] * 0.18 + metallic_silver * 0.82
            c2 = atom_cols[j] * 0.18 + metallic_silver * 0.82
            pa, pb = proj_pos[i], proj_pos[j]
            if order == 1:
                _draw_capsule(pa, pb, base_bond_rad, c1, c2)
            else:
                rad = base_bond_rad * (0.62 if order == 2 else 0.48)
                d = pb - pa
                perp_raw = np.array([-d[1], d[0], 0.0], dtype=np.float32)
                plen = float(np.linalg.norm(perp_raw))
                perp = (perp_raw / max(1.0e-6, plen)) * (2.35 * rad)
                for q in range(order):
                    off = perp * (float(q) - 0.5 * float(order - 1))
                    _draw_capsule(pa + off, pb + off, rad, c1, c2)

        # Crisp silhouette / depth-jump outline matching orbital_surface_engine.cpp
        has_mol_mask = mol_z > -1.0e9
        if np.any(has_mol_mask):
            pad_z = np.pad(mol_z, 1, mode="constant", constant_values=-1.0e10)
            nbrs = np.stack([pad_z[1:-1, :-2], pad_z[1:-1, 2:], pad_z[:-2, 1:-1], pad_z[2:, 1:-1]], axis=0)
            bg_nbr = np.any(nbrs < -1.0e9, axis=0)
            max_dz = np.max(nbrs - mol_z[None, :, :], axis=0)
            edge = has_mol_mask & (bg_nbr | (max_dz > 0.32 * scale))
            mol_rgb[edge] = mol_rgb[edge] * 0.64 + np.array([24.0, 30.0, 40.0], dtype=np.float32) * 0.36

    # 2. Vectorized trilinear ray-marched orbital isosurface pass (front + opposite-sign back lobe)
    orb_z1 = np.full((th, tw), -1.0e10, dtype=np.float32)
    orb_col1 = np.zeros((th, tw, 3), dtype=np.float32)
    orb_s1 = np.zeros((th, tw), dtype=np.int8)
    orb_ndv1 = np.ones((th, tw), dtype=np.float32)

    orb_z2 = np.full((th, tw), -1.0e10, dtype=np.float32)
    orb_col2 = np.zeros((th, tw, 3), dtype=np.float32)
    orb_s2 = np.zeros((th, tw), dtype=np.int8)
    orb_ndv2 = np.ones((th, tw), dtype=np.float32)

    data = np.ascontiguousarray(grid.data, dtype=np.float32)
    if not np.all(np.isfinite(data)):
        data = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
    nx, ny, nz = data.shape
    iso = float(max(1.0e-4, abs(style.isovalue)))

    inv_axes: Optional[np.ndarray] = None
    try:
        inv_axes = np.linalg.inv(grid.axes.astype(np.float64)).astype(np.float32)
    except np.linalg.LinAlgError:
        inv_axes = None

    act_mask = np.abs(data) >= (iso * 0.85)
    if inv_axes is not None and min(nx, ny, nz) >= 2 and np.any(act_mask):
        ai, aj, ak = np.nonzero(act_mask)
        bmin = np.array([max(0, int(ai.min()) - 1), max(0, int(aj.min()) - 1), max(0, int(ak.min()) - 1)], dtype=np.float32)
        bmax = np.array(
            [min(nx - 1.001, int(ai.max()) + 1), min(ny - 1.001, int(aj.max()) + 1), min(nz - 1.001, int(ak.max()) + 1)],
            dtype=np.float32,
        )

        # World = center + cam @ rot  =>  ijk = (center - origin) @ inv_axes + cam @ (rot @ inv_axes)
        M = (rot @ inv_axes).astype(np.float32)
        base_ijk = ((center - grid.origin) @ inv_axes).astype(np.float32)

        corners_ijk = np.array(
            [[i, j, k] for i in (bmin[0], bmax[0]) for j in (bmin[1], bmax[1]) for k in (bmin[2], bmax[2])],
            dtype=np.float32,
        )
        corners_world = grid.origin + corners_ijk @ grid.axes
        corners_cam = (corners_world - center) @ rot.T
        px_c = tw * 0.5 + corners_cam[:, 0] * scale
        py_c = th * 0.5 - corners_cam[:, 1] * scale
        x0 = max(0, int(math.floor(float(px_c.min()))))
        x1 = min(tw, int(math.ceil(float(px_c.max()))) + 1)
        y0 = max(0, int(math.floor(float(py_c.min()))))
        y1 = min(th, int(math.ceil(float(py_c.max()))) + 1)
        z_front = float(corners_cam[:, 2].max())
        z_back = float(corners_cam[:, 2].min())

        if x1 > x0 and y1 > y0 and z_front > z_back:
            xs = (np.arange(x0, x1, dtype=np.float32) - tw * 0.5) / scale
            ys = (th * 0.5 - np.arange(y0, y1, dtype=np.float32)) / scale
            X, Y = np.meshgrid(xs, ys)
            orig = (base_ijk + z_front * M[2]) + X[..., None] * M[0] + Y[..., None] * M[1]
            d = (-M[2]).astype(np.float32)

            t_min = np.zeros(X.shape, dtype=np.float32)
            t_max = np.full(X.shape, z_front - z_back, dtype=np.float32)
            for ax in range(3):
                da = float(d[ax])
                if abs(da) < 1.0e-7:
                    bad = (orig[..., ax] < bmin[ax]) | (orig[..., ax] > bmax[ax])
                    t_max[bad] = -1.0
                else:
                    t1 = (bmin[ax] - orig[..., ax]) / da
                    t2 = (bmax[ax] - orig[..., ax]) / da
                    t_min = np.maximum(t_min, np.minimum(t1, t2))
                    t_max = np.minimum(t_max, np.maximum(t1, t2))

            valid = t_max > t_min
            vy_loc, vx_loc = np.nonzero(valid)
            if vy_loc.size > 0:
                py_idx = vy_loc + y0
                px_idx = vx_loc + x0
                mol_z_ray = mol_z[py_idx, px_idx]

                orig_v = orig[vy_loc, vx_loc]
                tmin_v = t_min[vy_loc, vx_loc]
                tmax_v = t_max[vy_loc, vx_loc]
                vox_per_unit = float(np.linalg.norm(d))
                max_vox_len = float((tmax_v - tmin_v).max()) * vox_per_unit
                if quick:
                    n_steps = max(16, min(40, int(math.ceil(max_vox_len / 0.75))))
                else:
                    n_steps = max(18, min(64, int(math.ceil(max_vox_len / 0.55))))
                dt = (tmax_v - tmin_v) / float(n_steps)

                n_rays = vy_loc.size
                flat = data.ravel()
                sy, sz = ny * nz, nz

                hit1 = np.zeros(n_rays, dtype=bool)
                t_prev1 = np.zeros(n_rays, dtype=np.float32)
                t_hit1 = np.zeros(n_rays, dtype=np.float32)
                s_hit1 = np.zeros(n_rays, dtype=np.int8)

                hit2 = np.zeros(n_rays, dtype=bool)
                t_prev2 = np.zeros(n_rays, dtype=np.float32)
                t_hit2 = np.zeros(n_rays, dtype=np.float32)
                s_hit2 = np.zeros(n_rays, dtype=np.int8)

                idx_act = np.arange(n_rays, dtype=np.int32)
                t_cur = tmin_v.copy()
                p_cur = orig_v + t_cur[:, None] * d
                dp = dt[:, None] * d

                for _step in range(n_steps + 1):
                    if idx_act.size == 0:
                        break
                    z_cur_px = (z_front - t_cur) * scale
                    in_front_mol = z_cur_px > mol_z_ray[idx_act]
                    if not np.any(in_front_mol):
                        break
                    if not np.all(in_front_mol):
                        idx_act = idx_act[in_front_mol]
                        t_cur = t_cur[in_front_mol]
                        p_cur = p_cur[in_front_mol]
                        dp = dp[in_front_mol]

                    ii = np.clip(np.rint(p_cur[:, 0]).astype(np.int32), 0, nx - 1)
                    jj = np.clip(np.rint(p_cur[:, 1]).astype(np.int32), 0, ny - 1)
                    kk = np.clip(np.rint(p_cur[:, 2]).astype(np.int32), 0, nz - 1)
                    val = flat[ii * sy + jj * sz + kk]

                    h1_now = hit1[idx_act]
                    new_h1 = (~h1_now) & ((val >= iso) | (val <= -iso))
                    if np.any(new_h1):
                        hi_idx = idx_act[new_h1]
                        hit1[hi_idx] = True
                        t_hit1[hi_idx] = t_cur[new_h1]
                        t_prev1[hi_idx] = np.maximum(tmin_v[hi_idx], t_cur[new_h1] - dt[hi_idx])
                        s_hit1[hi_idx] = np.where(val[new_h1] >= 0.0, 1, -1).astype(np.int8)

                    # Once first lobe hit, keep marching only to find an opposite-sign lobe
                    need_h2 = h1_now & ((val * (-s_hit1[idx_act].astype(np.float32))) >= iso)
                    keep = np.ones(idx_act.size, dtype=bool)
                    if np.any(need_h2):
                        hi2_idx = idx_act[need_h2]
                        hit2[hi2_idx] = True
                        t_hit2[hi2_idx] = t_cur[need_h2]
                        t_prev2[hi2_idx] = np.maximum(tmin_v[hi2_idx], t_cur[need_h2] - dt[hi2_idx])
                        s_hit2[hi2_idx] = (-s_hit1[hi2_idx]).astype(np.int8)
                        keep[need_h2] = False

                    if not np.all(keep):
                        idx_act = idx_act[keep]
                        t_cur = t_cur[keep]
                        p_cur = p_cur[keep]
                        dp = dp[keep]

                    t_cur += dt[idx_act]
                    p_cur += dp

                def _resolve_hits(h_mask: np.ndarray, t_prev: np.ndarray, t_hit: np.ndarray, s_hit: np.ndarray,
                                  out_z: np.ndarray, out_col: np.ndarray, out_s: np.ndarray, out_ndv: np.ndarray) -> None:
                    h_all = np.flatnonzero(h_mask)
                    if h_all.size == 0:
                        return
                    lo = t_prev[h_all]
                    hi = t_hit[h_all]
                    sgn_i8 = s_hit[h_all]
                    sgn_f = sgn_i8.astype(np.float32)
                    o_h = orig_v[h_all]
                    for _ in range(4):
                        mid = 0.5 * (lo + hi)
                        vm = _trilinear_sample(flat, nx, ny, nz, o_h + mid[:, None] * d) * sgn_f
                        inside = vm >= iso
                        hi = np.where(inside, mid, hi)
                        lo = np.where(inside, lo, mid)

                    z_px = (z_front - hi) * scale
                    vis = z_px > mol_z_ray[h_all]
                    if not np.any(vis):
                        return
                    h_all = h_all[vis]
                    hi = hi[vis]
                    z_px = z_px[vis]
                    sgn_i8 = sgn_i8[vis]
                    sgn_f = sgn_f[vis]
                    p_hit = orig_v[h_all] + hi[:, None] * d

                    eps = np.float32(0.45)
                    gx = (
                        _trilinear_sample(flat, nx, ny, nz, p_hit + np.array([eps, 0.0, 0.0], dtype=np.float32))
                        - _trilinear_sample(flat, nx, ny, nz, p_hit - np.array([eps, 0.0, 0.0], dtype=np.float32))
                    )
                    gy = (
                        _trilinear_sample(flat, nx, ny, nz, p_hit + np.array([0.0, eps, 0.0], dtype=np.float32))
                        - _trilinear_sample(flat, nx, ny, nz, p_hit - np.array([0.0, eps, 0.0], dtype=np.float32))
                    )
                    gz = (
                        _trilinear_sample(flat, nx, ny, nz, p_hit + np.array([0.0, 0.0, eps], dtype=np.float32))
                        - _trilinear_sample(flat, nx, ny, nz, p_hit - np.array([0.0, 0.0, eps], dtype=np.float32))
                    )
                    g_ijk = np.column_stack([gx, gy, gz]).astype(np.float32)
                    g_world = g_ijk @ inv_axes.T
                    n_world = -sgn_f[:, None] * g_world
                    n_cam = n_world @ rot.T
                    norms = np.linalg.norm(n_cam, axis=1, keepdims=True)
                    bad_n = norms[:, 0] < 1.0e-8
                    n_cam = np.where(bad_n[:, None], np.array([[0.0, 0.0, 1.0]], dtype=np.float32), n_cam / np.maximum(norms, 1.0e-8))
                    flip = n_cam[:, 2] < 0.0
                    n_cam = np.where(flip[:, None], -n_cam, n_cam)

                    base_c = np.where((sgn_i8 > 0)[:, None], pos_rgb, neg_rgb).astype(np.float32)
                    shaded_c = _shade_lobe_vec(base_c, n_cam[:, 0], n_cam[:, 1], n_cam[:, 2])
                    ndv = np.clip(np.abs(n_cam[:, 2]), 0.0, 1.0)

                    gy_i = py_idx[h_all]
                    gx_i = px_idx[h_all]
                    out_z[gy_i, gx_i] = z_px
                    out_col[gy_i, gx_i] = shaded_c
                    out_s[gy_i, gx_i] = sgn_i8
                    out_ndv[gy_i, gx_i] = ndv

                _resolve_hits(hit1, t_prev1, t_hit1, s_hit1, orb_z1, orb_col1, orb_s1, orb_ndv1)
                _resolve_hits(hit2, t_prev2, t_hit2, s_hit2, orb_z2, orb_col2, orb_s2, orb_ndv2)

    # 3. Exact straight-alpha compositing matching orbital_surface_engine.cpp
    a_orb = float(np.clip(style.opacity, 0.02, 1.0))
    has_mol = mol_z > -1.0e9
    has_o1 = (orb_s1 != 0) & (orb_z1 > mol_z)
    has_o2 = (orb_s2 != 0) & (orb_z2 > mol_z)

    a1 = np.where(has_o1, np.clip(a_orb * (0.56 + 0.44 * ((1.0 - orb_ndv1) ** 1.6)), 0.02, 0.96), 0.0).astype(np.float32)
    a2 = np.where(has_o2, np.clip(a_orb * 0.55 * (0.56 + 0.44 * ((1.0 - orb_ndv2) ** 1.6)), 0.02, 0.96), 0.0).astype(np.float32)

    rgba = np.zeros((th, tw, 4), dtype=np.uint8)
    if style.transparent_bg:
        rgb = np.zeros((th, tw, 3), dtype=np.float32)
        out_a = np.zeros((th, tw), dtype=np.float32)

        if np.any(has_mol):
            m_rgb = mol_rgb.copy()
            m2 = has_mol & has_o2
            if np.any(m2):
                f2 = (a2[m2] * 0.85)[:, None]
                m_rgb[m2] = m_rgb[m2] * (1.0 - f2) + orb_col2[m2] * f2
            m1 = has_mol & has_o1
            if np.any(m1):
                f1 = a1[m1][:, None]
                m_rgb[m1] = m_rgb[m1] * (1.0 - f1) + orb_col1[m1] * f1
            rgb[has_mol] = m_rgb[has_mol]
            out_a[has_mol] = 1.0

        only_o = (~has_mol) & (has_o1 | has_o2)
        both_o = only_o & has_o1 & has_o2
        if np.any(both_o):
            comb_a = a1[both_o] + a2[both_o] * (1.0 - a1[both_o])
            rgb[both_o] = (
                orb_col1[both_o] * a1[both_o][:, None]
                + orb_col2[both_o] * (a2[both_o] * (1.0 - a1[both_o]))[:, None]
            ) / np.maximum(1.0e-5, comb_a)[:, None]
            out_a[both_o] = comb_a
        one_o1 = only_o & has_o1 & (~has_o2)
        if np.any(one_o1):
            rgb[one_o1] = orb_col1[one_o1]
            out_a[one_o1] = a1[one_o1]
        one_o2 = only_o & has_o2 & (~has_o1)
        if np.any(one_o2):
            rgb[one_o2] = orb_col2[one_o2]
            out_a[one_o2] = a2[one_o2]

        rgba[..., :3] = np.rint(np.clip(rgb, 0.0, 255.0)).astype(np.uint8)
        rgba[..., 3] = np.rint(np.clip(out_a * 255.0, 0.0, 255.0)).astype(np.uint8)
    else:
        rgb = np.where(has_mol[..., None], mol_rgb, bg_rgb[None, None, :]).astype(np.float32)
        if np.any(has_o2):
            f2 = a2[has_o2][:, None]
            rgb[has_o2] = rgb[has_o2] * (1.0 - f2) + orb_col2[has_o2] * f2
        if np.any(has_o1):
            f1 = a1[has_o1][:, None]
            rgb[has_o1] = rgb[has_o1] * (1.0 - f1) + orb_col1[has_o1] * f1
        rgba[..., :3] = np.rint(np.clip(rgb, 0.0, 255.0)).astype(np.uint8)
        rgba[..., 3] = 255

    img = Image.fromarray(rgba, mode="RGBA")
    if (tw, th) != (w, h):
        img = img.resize((w, h), Image.Resampling.BILINEAR if quick else Image.Resampling.LANCZOS)
    return img


# ---------------------------------------------------------------------------
# Energy Level Diagram + Combined Publication Figure Compositor
# ---------------------------------------------------------------------------


def _format_energy_value(ev_val: float, unit: str) -> str:
    if unit == "Eh":
        return f"{ev_val / HARTREE_TO_EV:+.5f}"
    if unit == "kcal/mol":
        return f"{ev_val * (HARTREE_TO_KCAL / HARTREE_TO_EV):+.2f}"
    return f"{ev_val:+.3f}"


def _pick_diagram_levels(
    levels: list[OrbitalLevel],
    box_a: Optional[OrbitalLevel],
    box_b: Optional[OrbitalLevel],
) -> list[OrbitalLevel]:
    """Select the frontier window (HOMO-2..LUMO+2 plus active box orbitals)."""
    if not levels:
        return []
    pref_spin = "restricted" if any(lv.spin == "restricted" for lv in levels) else (
        box_a.spin if box_a else levels[0].spin
    )
    chan = [lv for lv in levels if lv.spin == pref_spin] or list(levels)
    occ = [lv for lv in chan if lv.is_occupied]
    virt = [lv for lv in chan if not lv.is_occupied]
    picks = occ[-3:] + virt[:3]
    for active in (box_a, box_b):
        if active is not None and active.spin == pref_spin and all(lv.index != active.index for lv in picks):
            picks.append(active)
    return sorted(picks, key=lambda lv: (-lv.energy_ev, -lv.index))


def render_energy_diagram(
    levels: list[OrbitalLevel],
    metrics: Optional[CriticalMetrics],
    style: OrbitalRenderStyle,
    width: int,
    height: int,
    active_box_a: Optional[OrbitalLevel] = None,
    active_box_b: Optional[OrbitalLevel] = None,
    dark_mode: bool = False,
) -> tuple[Image.Image, dict]:
    """Draw a publication-grade frontier MO energy level diagram with hit rects."""
    w = max(240, int(width))
    h = max(200, int(height))

    if style.transparent_bg:
        bg = (0, 0, 0, 0)
    elif dark_mode:
        bg = (19, 25, 34, 255)
    else:
        bg = (255, 255, 255, 255)

    img = Image.new("RGBA", (w, h), bg)
    draw = ImageDraw.Draw(img, "RGBA")

    ink = (229, 236, 245, 255) if dark_mode else (18, 35, 58, 255)
    muted = (148, 163, 184, 255) if dark_mode else (86, 102, 120, 255)
    teal = (45, 212, 191, 255) if dark_mode else (13, 118, 110, 255)
    blue = (96, 165, 250, 255) if dark_mode else (29, 78, 216, 255)
    gap_col = (245, 158, 11, 255) if dark_mode else (180, 83, 9, 255)
    guide_col = (56, 70, 90, 220) if dark_mode else (188, 202, 218, 230)
    badge_a = (37, 99, 235, 255)
    badge_b = (15, 118, 110, 255)

    sc = min(w / 460.0, h / 520.0) * max(0.75, style.font_scale)
    f_title = _load_font(int(round(20 * sc)), bold=True)
    f_lbl = _load_font(int(round(14 * sc)), bold=True)
    f_val = _load_font(int(round(14 * sc)), bold=False)
    f_gap = _load_font(int(round(15 * sc)), bold=True)
    f_sub = _load_font(int(round(12 * sc)), bold=False)

    pad_x = max(16, int(0.05 * w))
    top_y = max(44, int(0.11 * h))
    bot_y = h - max(28, int(0.07 * h))

    draw.text((pad_x, int(0.04 * h)), "Frontier MO Energy Diagram", font=f_title, fill=ink, anchor="lm")
    draw.text((w - pad_x, int(0.04 * h)), style.energy_unit, font=f_sub, fill=muted, anchor="rm")

    rows = _pick_diagram_levels(levels, active_box_a, active_box_b)
    if not rows:
        draw.text((w // 2, h // 2), "No orbital eigenvalues loaded.", font=f_lbl, fill=muted, anchor="mm")
        return img, {"level_rects": []}

    energies = [lv.energy_ev for lv in rows]
    emin, emax = min(energies), max(energies)
    erange = max(1e-4, emax - emin)

    # Bar coordinates
    bar_x0 = int(w * 0.28)
    bar_x1 = int(w * 0.68)
    bar_w = max(4, int(round(5.0 * sc)))
    min_sep = max(24, int(round(32.0 * sc)))

    # Proportional raw Y positions, gently pushed apart if near-degenerate
    raw_y = [top_y + 18 + (bot_y - top_y - 36) * (emax - lv.energy_ev) / erange for lv in rows]
    spread_y = list(raw_y)
    for i in range(1, len(spread_y)):
        if spread_y[i] - spread_y[i - 1] < min_sep:
            spread_y[i] = spread_y[i - 1] + min_sep
    if spread_y[-1] > bot_y - 8:
        overflow = spread_y[-1] - (bot_y - 8)
        spread_y = [y - overflow * (i / max(1, len(spread_y) - 1)) for i, y in enumerate(spread_y)]

    level_rects: list[dict] = []
    bar_positions: dict[tuple[int, str], tuple[float, float]] = {}

    for lv, y_bar, y_txt in zip(rows, raw_y, spread_y):
        is_occ = lv.is_occupied
        bar_col = teal if is_occ else blue
        is_a = active_box_a is not None and lv.index == active_box_a.index and lv.spin == active_box_a.spin
        is_b = active_box_b is not None and lv.index == active_box_b.index and lv.spin == active_box_b.spin

        # Subtle highlight halo if shown in Box A or Box B
        if is_a or is_b:
            pill_col = (37, 99, 235, 34) if is_a else (15, 118, 110, 34)
            draw.rounded_rectangle(
                (pad_x - 4, y_txt - min_sep * 0.42, w - pad_x + 4, y_txt + min_sep * 0.42),
                radius=max(4, int(6 * sc)),
                fill=pill_col,
            )

        # Diagonal leader if label shifted away from true energy y_bar
        if abs(y_txt - y_bar) > 2.0:
            draw.line((bar_x0 - int(18 * sc), y_txt, bar_x0, y_bar), fill=guide_col, width=max(1, int(round(1.5 * sc))))
            draw.line((bar_x1, y_bar, bar_x1 + int(18 * sc), y_txt), fill=guide_col, width=max(1, int(round(1.5 * sc))))

        # Horizontal orbital bar
        draw.line((bar_x0, y_bar, bar_x1, y_bar), fill=bar_col, width=bar_w)
        bar_positions[(lv.index, lv.spin)] = (0.5 * (bar_x0 + bar_x1), y_bar)

        # Electron arrows for occupied orbitals
        if style.show_electron_arrows and is_occ:
            arr_h = max(8, int(round(12 * sc)))
            arr_dx = max(4, int(round(6 * sc)))
            cx_arr = 0.5 * (bar_x0 + bar_x1)
            aw = max(1, int(round(2.0 * sc)))
            # Spin-up arrow
            draw.line((cx_arr - arr_dx, y_bar + arr_h * 0.45, cx_arr - arr_dx, y_bar - arr_h * 0.65), fill=ink, width=aw)
            draw.polygon(
                [
                    (cx_arr - arr_dx, y_bar - arr_h * 0.78),
                    (cx_arr - arr_dx - aw * 2, y_bar - arr_h * 0.35),
                    (cx_arr - arr_dx + aw * 1.4, y_bar - arr_h * 0.35),
                ],
                fill=ink,
            )
            # Spin-down arrow if doubly occupied
            if lv.occupation > 1.2:
                draw.line((cx_arr + arr_dx, y_bar - arr_h * 0.65, cx_arr + arr_dx, y_bar + arr_h * 0.45), fill=ink, width=aw)
                draw.polygon(
                    [
                        (cx_arr + arr_dx, y_bar + arr_h * 0.58),
                        (cx_arr + arr_dx - aw * 1.4, y_bar + arr_h * 0.15),
                        (cx_arr + arr_dx + aw * 2, y_bar + arr_h * 0.15),
                    ],
                    fill=ink,
                )

        # Left label + crisp vector active indicator triangle (avoids missing-glyph boxes in Arial)
        lbl_x = pad_x
        if is_a or is_b:
            tri_sz = max(4, int(round(5.0 * sc)))
            draw.polygon(
                [
                    (pad_x, y_txt - tri_sz),
                    (pad_x, y_txt + tri_sz),
                    (pad_x + int(tri_sz * 1.5), y_txt),
                ],
                fill=bar_col,
            )
            lbl_x = pad_x + int(tri_sz * 2.2)
        draw.text((lbl_x, y_txt), lv.label, font=f_lbl, fill=bar_col, anchor="lm")

        # Right energy readout
        val_txt = _format_energy_value(lv.energy_ev, style.energy_unit)
        draw.text((w - pad_x, y_txt), val_txt, font=f_val, fill=ink, anchor="rm")

        if is_a or is_b:
            tag = "A" if is_a else "B"
            bx_tag = bar_x1 + int(8 * sc)
            # Small subtle letter badge near right end of bar
            draw.text((bx_tag, y_bar - int(8 * sc)), f"[{tag}]", font=f_sub, fill=badge_a if is_a else badge_b, anchor="lm")

        level_rects.append(
            {
                "index": lv.index,
                "spin": lv.spin,
                "label": lv.label,
                "is_occupied": is_occ,
                "bbox": (pad_x, int(y_txt - min_sep * 0.45), w - pad_x, int(y_txt + min_sep * 0.45)),
                "anchor_right": (w - 4, int(y_bar)),
            }
        )

    # HOMO-LUMO separation arrow
    occ_rows = [lv for lv in rows if lv.is_occupied]
    vir_rows = [lv for lv in rows if not lv.is_occupied]
    if occ_rows and vir_rows:
        homo_lv = occ_rows[0]   # highest occupied
        lumo_lv = vir_rows[-1]  # lowest virtual
        gap_ev = lumo_lv.energy_ev - homo_lv.energy_ev
        gap_kcal = gap_ev * (HARTREE_TO_KCAL / HARTREE_TO_EV)
        _, y_h = bar_positions[(homo_lv.index, homo_lv.spin)]
        _, y_l = bar_positions[(lumo_lv.index, lumo_lv.spin)]
        if y_h - y_l > 16:
            ax_x = bar_x0 + int((bar_x1 - bar_x0) * 0.16)
            aw = max(2, int(round(2.4 * sc)))
            ah = max(5, int(round(7.5 * sc)))
            draw.line((ax_x, y_l + 4, ax_x, y_h - 4), fill=gap_col, width=aw)
            draw.polygon([(ax_x, y_l + 2), (ax_x - ah * 0.65, y_l + ah + 2), (ax_x + ah * 0.65, y_l + ah + 2)], fill=gap_col)
            draw.polygon([(ax_x, y_h - 2), (ax_x - ah * 0.65, y_h - ah - 2), (ax_x + ah * 0.65, y_h - ah - 2)], fill=gap_col)

            mid_y = 0.5 * (y_l + y_h)
            gap_str = f"ΔE = {gap_ev:.2f} eV"
            if style.show_gap_kcal:
                gap_str += f" ({gap_kcal:.1f} kcal/mol)"
            # White/dark pill behind gap text so it stays legible over arrow
            pill_bg = (22, 29, 39, 230) if dark_mode else (255, 250, 240, 240)
            tb = draw.textbbox((0, 0), gap_str, font=f_gap)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            tx = max(bar_x0 + int(10 * sc), int(0.5 * (bar_x0 + bar_x1) - tw * 0.42))
            draw.rounded_rectangle(
                (tx - 6, mid_y - th * 0.65 - 2, tx + tw + 6, mid_y + th * 0.65 + 2),
                radius=4,
                fill=pill_bg,
                outline=gap_col,
                width=max(1, int(round(1.2 * sc))),
            )
            draw.text((tx, mid_y), gap_str, font=f_gap, fill=gap_col, anchor="lm")

    return img, {"level_rects": level_rects}


def _render_orbital_card(
    renderer: OrbitalSceneRenderer,
    orb: Optional[OrbitalLevel],
    cam: BoxCamera,
    style: OrbitalRenderStyle,
    card_w: int,
    card_h: int,
    badge_title: str,
    accent_rgb: tuple[int, int, int],
    supersample: int = 2,
) -> Image.Image:
    card_bg = (0, 0, 0, 0) if style.transparent_bg else (255, 255, 255, 255)
    card = Image.new("RGBA", (card_w, card_h), card_bg)
    draw = ImageDraw.Draw(card, "RGBA")

    hdr_h = max(28, int(round(34 * (card_w / 460.0) * style.font_scale)))
    f_hdr = _load_font(max(11, int(round(hdr_h * 0.50))), bold=True)
    f_sub = _load_font(max(10, int(round(hdr_h * 0.42))), bold=False)

    if orb is not None and (orb.custom_image is not None or orb.grid is not None):
        mol_img = renderer.render_orbital_level(
            orb,
            cam,
            style,
            card_w - 4,
            max(40, card_h - hdr_h - 4),
            quick=False,
            supersample=supersample,
        )
        if mol_img is not None:
            card.alpha_composite(mol_img, (2, hdr_h + 2))
        title_txt = orb.label
        e_txt = f"{_format_energy_value(orb.energy_ev, style.energy_unit)} {style.energy_unit}"
    else:
        title_txt = badge_title
        e_txt = "No 3D .cube loaded"
        draw.text((card_w // 2, card_h // 2), "Load .cube or Run ORCA", font=f_sub, fill=(100, 116, 139, 255), anchor="mm")

    if not style.transparent_bg:
        draw.rounded_rectangle((1, 1, card_w - 2, card_h - 2), radius=10, outline=(208, 218, 229, 255), width=2)
    draw.text((14, hdr_h // 2 + 2), title_txt, font=f_hdr, fill=(*accent_rgb, 255), anchor="lm")
    draw.text((card_w - 14, hdr_h // 2 + 2), e_txt, font=f_sub, fill=(30, 41, 59, 255), anchor="rm")
    return card


def _orbital_display_label(lv: Optional[OrbitalLevel], fallback: str) -> str:
    if lv is None:
        return fallback
    lbl = lv.label
    if abs(lv.occupation - 1.0) <= 0.25 and "HOMO" in lbl:
        return lbl.replace("HOMO", "SOMO")
    return lbl


def _draw_teal_bar(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *,
    bar_fill=(27, 101, 136, 255),
    border_col=(18, 70, 96, 255),
    border_w: int = 2,
) -> None:
    draw.rectangle((x0, y0, x1, y1), fill=bar_fill, outline=border_col, width=max(1, border_w))
    draw.text(((x0 + x1) // 2, (y0 + y1) // 2), text, font=font, fill=(255, 255, 255, 255), anchor="mm")


def _draw_vertical_double_arrow(
    draw: ImageDraw.ImageDraw,
    x: int,
    y_top: int,
    y_bot: int,
    *,
    color=(46, 110, 148, 255),
    line_w: int = 3,
    head_sz: int = 10,
) -> None:
    if y_bot <= y_top + 6:
        return
    hw = max(4, int(round(head_sz * 0.72)))
    hl = max(6, int(head_sz))
    draw.line((x, y_top + hl // 2, x, y_bot - hl // 2), fill=color, width=max(2, line_w))
    draw.polygon([(x, y_top), (x - hw, y_top + hl), (x + hw, y_top + hl)], fill=color)
    draw.polygon([(x, y_bot), (x - hw, y_bot - hl), (x + hw, y_bot - hl)], fill=color)


def _gap_text(metrics: Optional[CriticalMetrics], orb_a: Optional[OrbitalLevel], orb_b: Optional[OrbitalLevel], style: OrbitalRenderStyle) -> str:
    if metrics and metrics.gap_ev is not None:
        gap_ev = metrics.gap_ev
        gap_kcal = metrics.gap_kcal if metrics.gap_kcal is not None else gap_ev * (HARTREE_TO_KCAL / HARTREE_TO_EV)
    elif orb_a is not None and orb_b is not None:
        gap_ev = abs(orb_a.energy_ev - orb_b.energy_ev)
        gap_kcal = gap_ev * (HARTREE_TO_KCAL / HARTREE_TO_EV)
    else:
        return ""
    if style.energy_unit == "kcal/mol":
        return f"{gap_kcal:.1f} kcal/mol"
    if style.energy_unit == "Eh":
        return f"{gap_ev / HARTREE_TO_EV:.4f} Eh"
    txt = f"{gap_ev:.2f} eV"
    if style.show_gap_kcal:
        txt += f" ({gap_kcal:.1f} kcal/mol)"
    return txt


def compose_homo_lumo_figure(
    levels: list[OrbitalLevel],
    metrics: Optional[CriticalMetrics],
    box_orbs: list[Optional[OrbitalLevel]],
    cameras: list[BoxCamera],
    style: OrbitalRenderStyle,
    width_px: int,
    height_px: int,
    *,
    supersample: int = 2,
    renderer: Optional[OrbitalSceneRenderer] = None,
) -> Image.Image:
    """Compose a unified publication-grade HOMO-LUMO figure according to style.layout."""
    ren = renderer or OrbitalSceneRenderer()
    w = max(480, int(width_px))
    h = max(360, int(height_px))

    bg = (0, 0, 0, 0) if style.transparent_bg else (255, 255, 255, 255)
    canvas = Image.new("RGBA", (w, h), bg)
    draw = ImageDraw.Draw(canvas, "RGBA")

    sc = min(w / 1000.0, h / 820.0) * max(0.75, style.font_scale)
    frame_col = (27, 94, 131, 255)     # Clean journal navy-teal border matching reference
    ink = (18, 24, 34, 255)
    muted = (82, 96, 114, 255)

    pad = max(12, int(round(20 * sc)))
    border_w = max(2, int(round(4.0 * sc)))
    orb_a = box_orbs[0] if len(box_orbs) > 0 else None   # Virtual (LUMO)
    orb_b = box_orbs[1] if len(box_orbs) > 1 else None   # Occupied (HOMO)
    cam_a = cameras[0] if len(cameras) > 0 else BoxCamera()
    cam_b = cameras[1] if len(cameras) > 1 else cam_a

    fig_title = (style.figure_title or "").strip()
    if not fig_title and metrics and metrics.source_path and not str(metrics.source_path).startswith("Demo:"):
        fig_title = Path(metrics.source_path).stem

    layout = style.layout if style.layout in FIGURE_LAYOUTS else "journal_sandwich"

    f_title = _load_font(int(round(30 * sc)), bold=True)
    f_bar = _load_font(int(round(24 * sc)), bold=True)
    f_gap = _load_font(int(round(26 * sc)), bold=True)
    f_sub = _load_font(int(round(16 * sc)), bold=False)

    def _bar_txt(lv: Optional[OrbitalLevel], default_name: str) -> str:
        lbl = _orbital_display_label(lv, default_name)
        if lv is not None and style.show_bar_energies:
            return f"{lbl}  ({_format_energy_value(lv.energy_ev, style.energy_unit)} {style.energy_unit})"
        return lbl

    if layout == "journal_sandwich":
        # Exact Journal Vertical style: Bordered panel with Top Title + LUMO 3D / LUMO bar / ↕ gap / HOMO bar / HOMO 3D
        fx0, fy0, fx1, fy1 = pad, pad, w - pad, h - pad
        if not style.transparent_bg:
            draw.rectangle((fx0, fy0, fx1, fy1), outline=frame_col, width=border_w)

        inner_pad = max(12, int(round(18 * sc)))
        top_cursor = fy0 + inner_pad
        if fig_title:
            draw.text((fx0 + inner_pad, top_cursor), fig_title, font=f_title, fill=ink, anchor="lt")

        gap_str = _gap_text(metrics, orb_a, orb_b, style)
        bar_h = max(28, int(round(40 * sc)))
        bar_w = min(fx1 - fx0 - 2 * inner_pad, max(240, int((fx1 - fx0) * 0.56)))
        bar_x0 = (fx0 + fx1 - bar_w) // 2
        bar_x1 = bar_x0 + bar_w
        gap_arrow_h = max(44, int(round(78 * sc)))

        # Center stack coordinates
        mid_y = (fy0 + fy1) // 2
        lumo_bar_y0 = mid_y - gap_arrow_h // 2 - bar_h
        lumo_bar_y1 = lumo_bar_y0 + bar_h
        homo_bar_y0 = mid_y + gap_arrow_h // 2
        homo_bar_y1 = homo_bar_y0 + bar_h

        # Render LUMO above lumo_bar and HOMO below homo_bar
        mol_w = max(120, fx1 - fx0 - 2 * inner_pad)
        top_y_avail = fy0 + (int(round(44 * sc)) if fig_title else inner_pad // 2)
        upper_h = max(80, lumo_bar_y0 - top_y_avail - max(4, inner_pad // 3))
        lower_h = max(80, fy1 - inner_pad // 2 - homo_bar_y1 - max(4, inner_pad // 3))

        if orb_a is not None and (orb_a.custom_image is not None or orb_a.grid is not None):
            im_up = ren.render_orbital_level(orb_a, cam_a, style, mol_w, upper_h, quick=False, supersample=supersample)
            if im_up is not None:
                canvas.alpha_composite(im_up, (fx0 + inner_pad, top_y_avail))
        if orb_b is not None and (orb_b.custom_image is not None or orb_b.grid is not None):
            im_dn = ren.render_orbital_level(orb_b, cam_b, style, mol_w, lower_h, quick=False, supersample=supersample)
            if im_dn is not None:
                canvas.alpha_composite(im_dn, (fx0 + inner_pad, homo_bar_y1 + max(4, inner_pad // 3)))

        _draw_teal_bar(draw, bar_x0, lumo_bar_y0, bar_x1, lumo_bar_y1, _bar_txt(orb_a, "LUMO"), f_bar, border_w=max(1, border_w // 2))
        _draw_teal_bar(draw, bar_x0, homo_bar_y0, bar_x1, homo_bar_y1, _bar_txt(orb_b, "HOMO"), f_bar, border_w=max(1, border_w // 2))

        arr_x = (fx0 + fx1) // 2 - max(55, int(round(88 * sc))) if gap_str else (fx0 + fx1) // 2
        _draw_vertical_double_arrow(
            draw,
            arr_x,
            lumo_bar_y1 + max(3, int(round(4 * sc))),
            homo_bar_y0 - max(3, int(round(4 * sc))),
            line_w=max(2, int(round(3.2 * sc))),
            head_sz=max(8, int(round(12 * sc))),
        )
        if gap_str:
            draw.text((arr_x + max(14, int(round(18 * sc))), mid_y), gap_str, font=f_gap, fill=ink, anchor="lm")

    elif layout == "side_by_side":
        fx0, fy0, fx1, fy1 = pad, pad, w - pad, h - pad
        if not style.transparent_bg:
            draw.rectangle((fx0, fy0, fx1, fy1), outline=frame_col, width=border_w)
        inner_pad = max(12, int(round(18 * sc)))
        hdr_off = int(round(46 * sc)) if fig_title else inner_pad
        if fig_title:
            draw.text((fx0 + inner_pad, fy0 + inner_pad), fig_title, font=f_title, fill=ink, anchor="lt")

        gap_str = _gap_text(metrics, orb_b, orb_a, style)
        center_gap_w = max(90, int(w * 0.14))
        half_w = (fx1 - fx0 - 2 * inner_pad - center_gap_w) // 2
        bar_h = max(28, int(round(40 * sc)))
        mol_h = max(100, fy1 - fy0 - hdr_off - inner_pad - bar_h - max(8, int(round(12 * sc))))

        left_x = fx0 + inner_pad
        right_x = left_x + half_w + center_gap_w
        mol_y = fy0 + hdr_off
        bar_y0 = mol_y + mol_h + max(6, int(round(8 * sc)))
        bar_y1 = bar_y0 + bar_h

        if orb_b is not None and (orb_b.custom_image is not None or orb_b.grid is not None):
            im_l = ren.render_orbital_level(orb_b, cam_b, style, half_w, mol_h, quick=False, supersample=supersample)
            if im_l is not None:
                canvas.alpha_composite(im_l, (left_x, mol_y))
        if orb_a is not None and (orb_a.custom_image is not None or orb_a.grid is not None):
            im_r = ren.render_orbital_level(orb_a, cam_a, style, half_w, mol_h, quick=False, supersample=supersample)
            if im_r is not None:
                canvas.alpha_composite(im_r, (right_x, mol_y))

        _draw_teal_bar(draw, left_x, bar_y0, left_x + half_w, bar_y1, _bar_txt(orb_b, "HOMO"), f_bar, border_w=max(1, border_w // 2))
        _draw_teal_bar(draw, right_x, bar_y0, right_x + half_w, bar_y1, _bar_txt(orb_a, "LUMO"), f_bar, border_w=max(1, border_w // 2))

        if gap_str:
            cx = (left_x + half_w + right_x) // 2
            top_a = mol_y + int(mol_h * 0.25)
            bot_a = mol_y + int(mol_h * 0.72)
            _draw_vertical_double_arrow(draw, cx, top_a, bot_a, line_w=max(2, int(round(3.0 * sc))), head_sz=max(8, int(round(11 * sc))))
            pill_f = _load_font(int(round(20 * sc)), bold=True)
            tb = draw.textbbox((0, 0), gap_str, font=pill_f)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            my = (top_a + bot_a) // 2
            if not style.transparent_bg:
                draw.rounded_rectangle((cx - tw // 2 - 8, my - th // 2 - 5, cx + tw // 2 + 8, my + th // 2 + 5), radius=5, fill=(255, 255, 255, 240), outline=frame_col, width=max(1, border_w // 2))
            draw.text((cx, my), gap_str, font=pill_f, fill=ink, anchor="mm")

    elif layout == "multi_orbital_grid":
        fx0, fy0, fx1, fy1 = pad, pad, w - pad, h - pad
        if not style.transparent_bg:
            draw.rectangle((fx0, fy0, fx1, fy1), outline=frame_col, width=border_w)
        inner_pad = max(12, int(round(18 * sc)))
        hdr_h = max(36, int(round(48 * sc)))
        title_str = fig_title or "Frontier Molecular Orbitals"
        draw.text((fx0 + inner_pad, fy0 + hdr_h // 2 + 2), title_str, font=f_title, fill=ink, anchor="lm")
        gap_str = _gap_text(metrics, orb_a, orb_b, style)
        if gap_str:
            draw.text((fx1 - inner_pad, fy0 + hdr_h // 2 + 2), f"ΔE(H–L) = {gap_str}", font=_load_font(int(round(22 * sc)), bold=True), fill=frame_col, anchor="rm")

        grid_names = list(style.grid_orbitals or ["HOMO-1", "HOMO", "LUMO", "LUMO+1"])
        resolved = resolve_relative_orbital_names(levels, grid_names)
        if not resolved:
            resolved = [o for o in (orb_b, orb_a) if o is not None]
        # Arrange virtual higher orbitals cleanly at top or user sequence; up to 6 tiles
        n_tiles = min(6, max(2, len(resolved)))
        cols = 3 if n_tiles > 4 else 2
        rows_cnt = (n_tiles + cols - 1) // cols

        gx0 = fx0 + inner_pad
        gy0 = fy0 + hdr_h + 4
        avail_w = fx1 - fx0 - 2 * inner_pad
        avail_h = fy1 - gy0 - inner_pad
        cell_gap = max(8, int(round(12 * sc)))
        cw = (avail_w - (cols - 1) * cell_gap) // cols
        ch = (avail_h - (rows_cnt - 1) * cell_gap) // rows_cnt
        bar_h = max(24, int(round(32 * sc)))
        f_cell_bar = _load_font(int(round(19 * sc)), bold=True)

        for idx_t in range(n_tiles):
            lv = resolved[idx_t] if idx_t < len(resolved) else None
            r_i, c_i = divmod(idx_t, cols)
            bx0 = gx0 + c_i * (cw + cell_gap)
            by0 = gy0 + r_i * (ch + cell_gap)
            bx1, by1 = bx0 + cw, by0 + ch
            if not style.transparent_bg:
                draw.rectangle((bx0, by0, bx1, by1), outline=(186, 204, 218, 255), width=max(1, border_w // 2))
            if lv is not None and (lv.custom_image is not None or lv.grid is not None):
                im_c = ren.render_orbital_level(lv, cam_a if not lv.is_occupied else cam_b, style, cw - 4, max(40, ch - bar_h - 6), quick=False, supersample=supersample)
                if im_c is not None:
                    canvas.alpha_composite(im_c, (bx0 + 2, by0 + 2))
            bar_txt = _orbital_display_label(lv, f"MO {idx_t + 1}")
            if lv is not None:
                bar_txt += f"  ({_format_energy_value(lv.energy_ev, style.energy_unit)} {style.energy_unit})"
            _draw_teal_bar(draw, bx0, by1 - bar_h, bx1, by1, bar_txt, f_cell_bar, border_w=max(1, border_w // 2))

    elif layout == "compact_gap_card":
        # Exact right-hand NiL2 / CuL2 / ZnL2 compact gap bar card style
        fx0, fy0, fx1, fy1 = pad, pad, w - pad, h - pad
        if not style.transparent_bg:
            draw.rectangle((fx0, fy0, fx1, fy1), outline=frame_col, width=border_w)
        inner_pad = max(14, int(round(22 * sc)))
        if fig_title:
            draw.text((fx0 + inner_pad, fy0 + inner_pad), fig_title, font=f_title, fill=ink, anchor="lt")

        gap_str = _gap_text(metrics, orb_a, orb_b, style)
        bar_h = max(34, int(round(48 * sc)))
        bar_w = int((fx1 - fx0) * 0.64)
        bar_x0 = (fx0 + fx1 - bar_w) // 2
        bar_x1 = bar_x0 + bar_w
        gap_arrow_h = max(60, int((fy1 - fy0) * 0.28))
        mid_y = (fy0 + fy1) // 2 + (int(round(10 * sc)) if fig_title else 0)

        lumo_y0 = mid_y - gap_arrow_h // 2 - bar_h
        homo_y0 = mid_y + gap_arrow_h // 2

        _draw_teal_bar(draw, bar_x0, lumo_y0, bar_x1, lumo_y0 + bar_h, _bar_txt(orb_a, "LUMO"), f_bar, border_w=max(1, border_w // 2))
        _draw_teal_bar(draw, bar_x0, homo_y0, bar_x1, homo_y0 + bar_h, _bar_txt(orb_b, "HOMO"), f_bar, border_w=max(1, border_w // 2))

        arr_x = (fx0 + fx1) // 2 - (max(60, int(round(92 * sc))) if gap_str else 0)
        _draw_vertical_double_arrow(
            draw,
            arr_x,
            lumo_y0 + bar_h + max(4, int(round(5 * sc))),
            homo_y0 - max(4, int(round(5 * sc))),
            line_w=max(2, int(round(3.5 * sc))),
            head_sz=max(9, int(round(13 * sc))),
        )
        if gap_str:
            draw.text((arr_x + max(16, int(round(20 * sc))), mid_y), gap_str, font=f_gap, fill=ink, anchor="lm")

    else:  # "diagram_two_stacked" (TURBOMOLE Frontier + NTO dual-box style)
        footer_h = max(20, int(0.04 * h))
        body_h = h - 2 * pad - footer_h
        diag_w = int(w * 0.44)
        box_w = w - diag_w - 3 * pad
        box_h = (body_h - pad) // 2

        diag_img, diag_meta = render_energy_diagram(levels, metrics, style, diag_w, body_h, orb_a, orb_b)
        canvas.alpha_composite(diag_img, (pad, pad))

        bx = 2 * pad + diag_w
        c_top = _render_orbital_card(ren, orb_a, cam_a, style, box_w, box_h, "LUMO", (29, 78, 216), supersample)
        c_bot = _render_orbital_card(ren, orb_b, cam_b, style, box_w, box_h, "HOMO", (13, 118, 110), supersample)
        canvas.alpha_composite(c_top, (bx, pad))
        canvas.alpha_composite(c_bot, (bx, pad + box_h + pad))

        rect_map = {(r["index"], r["spin"]): r["anchor_right"] for r in diag_meta.get("level_rects", [])}
        for target_orb, card_mid_y, line_col in (
            (orb_a, pad + box_h // 2, (37, 99, 235, 165)),
            (orb_b, pad + box_h + pad + box_h // 2, (13, 118, 110, 165)),
        ):
            if target_orb and (target_orb.index, target_orb.spin) in rect_map:
                rx0, ry0 = rect_map[(target_orb.index, target_orb.spin)]
                _draw_dashed_line(draw, (pad + rx0, pad + ry0), (bx, card_mid_y), fill=line_col, width=max(1, int(round(2 * w / 1200))))

        draw.text((w - pad, h - footer_h // 2 - 2), f"Isovalue = ±{style.isovalue:.3f} a.u.   ·   AutoChemy Orbitals", font=f_sub, fill=muted, anchor="rm")

    return canvas


def _draw_dashed_line(draw: ImageDraw.ImageDraw, p0: tuple[float, float], p1: tuple[float, float], fill, width: int = 2) -> None:
    x0, y0 = p0
    x1, y1 = p1
    dist = math.hypot(x1 - x0, y1 - y0)
    if dist < 4:
        return
    dash = max(6.0, width * 3.5)
    n = max(1, int(dist / (dash * 1.8)))
    for i in range(n):
        t0 = i / n
        t1 = min(1.0, (i + 0.55) / n)
        draw.line((x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0, x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1), fill=fill, width=width)


def export_homo_lumo_figure(
    levels: list[OrbitalLevel],
    metrics: Optional[CriticalMetrics],
    box_orbs: list[Optional[OrbitalLevel]],
    cameras: list[BoxCamera],
    style: OrbitalRenderStyle,
    out_path: str | Path,
    *,
    fmt: str = "png",
    width_in: float = 6.5,
    dpi: int = 600,
    aspect: float = 1.45,
    supersample: int = 3,
    renderer: Optional[OrbitalSceneRenderer] = None,
) -> str:
    """Export combined HOMO-LUMO figure at publication DPI in PNG, TIFF, PDF, or JPEG."""
    w_px = max(400, int(round(float(width_in) * int(dpi))))
    h_px = max(300, int(round(w_px / max(0.4, float(aspect)))))
    img = compose_homo_lumo_figure(
        levels,
        metrics,
        box_orbs,
        cameras,
        style,
        w_px,
        h_px,
        supersample=supersample,
        renderer=renderer,
    )

    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fmt_key = (fmt or "png").lower().strip()
    dpi_tuple = (float(dpi), float(dpi))

    def _flatten_white(im: Image.Image) -> Image.Image:
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[3])
        return bg

    if fmt_key == "png":
        img.save(str(p), format="PNG", dpi=dpi_tuple)
    elif fmt_key == "tiff_lzw":
        im_out = img if style.transparent_bg else _flatten_white(img)
        im_out.save(str(p), format="TIFF", compression="tiff_lzw", dpi=dpi_tuple)
    elif fmt_key == "tiff_raw":
        im_out = img if style.transparent_bg else _flatten_white(img)
        im_out.save(str(p), format="TIFF", compression="raw", dpi=dpi_tuple)
    elif fmt_key == "pdf":
        _flatten_white(img).save(str(p), format="PDF", resolution=float(dpi))
    elif fmt_key == "jpeg":
        _flatten_white(img).save(str(p), format="JPEG", quality=98, subsampling=0, dpi=dpi_tuple)
    else:
        raise ValueError(f"Unsupported export format: {fmt}")
    return str(p)


# ---------------------------------------------------------------------------
# Automatic Computational Details (Methods Text) Generator
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Method settings, read from the input that ORCA repeats at the top of its output
# ---------------------------------------------------------------------------

CHECK = "[CHECK: {}]"

# Reference texts. Only papers whose details are known go here; everything else is marked for the author.
_REFERENCES: dict[str, str] = {
    "orca6": "Neese, F. Software Update: The ORCA Program System—Version 6.0. WIREs Comput. Mol. Sci. 2025, 15, e70019.",
    "orca5": "Neese, F. Software Update: The ORCA Program System—Version 5.0. WIREs Comput. Mol. Sci. 2022, 12, e1606.",
    "orca4": "Neese, F. Software Update: The ORCA Program System, Version 4.0. WIREs Comput. Mol. Sci. 2018, 8, e1327.",
    "orca": "Neese, F. The ORCA Program System. WIREs Comput. Mol. Sci. 2012, 2, 73–78.",
    "becke93": "Becke, A. D. J. Chem. Phys. 1993, 98, 5648–5652.",
    "lyp": "Lee, C.; Yang, W.; Parr, R. G. Phys. Rev. B 1988, 37, 785–789.",
    "camb3lyp": "Yanai, T.; Tew, D. P.; Handy, N. C. Chem. Phys. Lett. 2004, 393, 51–57.",
    "pbe": "Perdew, J. P.; Burke, K.; Ernzerhof, M. Phys. Rev. Lett. 1996, 77, 3865–3868.",
    "pbe0": "Adamo, C.; Barone, V. J. Chem. Phys. 1999, 110, 6158–6170.",
    "becke88": "Becke, A. D. Phys. Rev. A 1988, 38, 3098–3100.",
    "p86": "Perdew, J. P. Phys. Rev. B 1986, 33, 8822–8824.",
    "tpss": "Tao, J.; Perdew, J. P.; Staroverov, V. N.; Scuseria, G. E. Phys. Rev. Lett. 2003, 91, 146401.",
    "tpssh": "Staroverov, V. N.; Scuseria, G. E.; Tao, J.; Perdew, J. P. J. Chem. Phys. 2003, 119, 12129–12137.",
    "m06": "Zhao, Y.; Truhlar, D. G. Theor. Chem. Acc. 2008, 120, 215–241.",
    "r2scan": "Furness, J. W.; Kaplan, A. D.; Ning, J.; Perdew, J. P.; Sun, J. J. Phys. Chem. Lett. 2020, 11, 8208–8215.",
    "wb97xd3": "Lin, Y.-S.; Li, G.-D.; Mao, S.-P.; Chai, J.-D. J. Chem. Theory Comput. 2013, 9, 263–272.",
    "wb97xv": "Mardirossian, N.; Head-Gordon, M. Phys. Chem. Chem. Phys. 2014, 16, 9904–9924.",
    "wb97mv": "Mardirossian, N.; Head-Gordon, M. J. Chem. Phys. 2016, 144, 214110.",
    "wb97xd4": "Najibi, A.; Goerigk, L. J. Comput. Chem. 2020, 41, 2562–2572.",
    "hf3c": "Sure, R.; Grimme, S. J. Comput. Chem. 2013, 34, 1672–1685.",
    "pbeh3c": "Grimme, S.; Brandenburg, J. G.; Bannwarth, C.; Hansen, A. J. Chem. Phys. 2015, 143, 054107.",
    "b973c": "Brandenburg, J. G.; Bannwarth, C.; Hansen, A.; Grimme, S. J. Chem. Phys. 2018, 148, 064104.",
    "r2scan3c": "Grimme, S.; Hansen, A.; Ehlert, S.; Mewes, J.-M. J. Chem. Phys. 2021, 154, 064103.",
    "wb97x3c": "Müller, M.; Hansen, A.; Grimme, S. J. Chem. Phys. 2023, 158, 014103.",
    "gfn2": "Bannwarth, C.; Ehlert, S.; Grimme, S. J. Chem. Theory Comput. 2019, 15, 1652–1671.",
    "gfn1": "Grimme, S.; Bannwarth, C.; Shushkov, P. J. Chem. Theory Comput. 2017, 13, 1989–2009.",
    "d3": "Grimme, S.; Antony, J.; Ehrlich, S.; Krieg, H. J. Chem. Phys. 2010, 132, 154104.",
    "d3bj": "Grimme, S.; Ehrlich, S.; Goerigk, L. J. Comput. Chem. 2011, 32, 1456–1465.",
    "d4": "Caldeweyher, E.; Ehlert, S.; Hansen, A.; Neugebauer, H.; Spicher, S.; Bannwarth, C.; Grimme, S. J. Chem. Phys. 2019, 150, 154122.",
    "def2": "Weigend, F.; Ahlrichs, R. Phys. Chem. Chem. Phys. 2005, 7, 3297–3305.",
    "def2j": "Weigend, F. Phys. Chem. Chem. Phys. 2006, 8, 1057–1065.",
    "cosx": "Neese, F.; Wennmohs, F.; Hansen, A.; Becker, U. Chem. Phys. 2009, 356, 98–109.",
    "cpcm": "Barone, V.; Cossi, M. J. Phys. Chem. A 1998, 102, 1995–2001.",
    "smd": "Marenich, A. V.; Cramer, C. J.; Truhlar, D. G. J. Phys. Chem. B 2009, 113, 6378–6396.",
}

# Methods that AutoChemy recognises: keyword -> (name to print, references). None means that the author adds the reference.
_FUNCTIONALS: dict[str, tuple[str, Optional[tuple[str, ...]]]] = {
    "B3LYP": ("B3LYP", ("becke93", "lyp")), "B3LYP/G": ("B3LYP (VWN3, as in Gaussian)", ("becke93", "lyp")),
    "CAM-B3LYP": ("CAM-B3LYP", ("camb3lyp",)), "PBE": ("PBE", ("pbe",)), "PBE0": ("PBE0", ("pbe0",)),
    "BP86": ("BP86", ("becke88", "p86")), "BP": ("BP86", ("becke88", "p86")), "BLYP": ("BLYP", ("becke88", "lyp")),
    "TPSS": ("TPSS", ("tpss",)), "TPSSH": ("TPSSh", ("tpssh",)), "M06": ("M06", ("m06",)), "M062X": ("M06-2X", ("m06",)),
    "M06-2X": ("M06-2X", ("m06",)), "R2SCAN": ("r2SCAN", ("r2scan",)), "WB97X-D3": ("ωB97X-D3", ("wb97xd3",)),
    "WB97X-V": ("ωB97X-V", ("wb97xv",)), "WB97M-V": ("ωB97M-V", ("wb97mv",)), "WB97X-D4": ("ωB97X-D4", ("wb97xd4",)),
    **{k.upper(): (k.replace("wB97", "ωB97"), None) for k in (
        "HFS", "LDA", "LSD", "SVWN", "VWN", "VWN5", "VWN3", "PW91", "PW6B95", "PWLDA", "mPWPW", "mPWLYP", "OLYP", "OPBE", "GLYP", "XLYP", "PWP", "revPBE",
        "RPBE", "RPW86PBE", "B97-D", "B97-D3", "B97-D4", "B97M-V", "B97M-D3BJ", "B97M-D4", "M06L", "M06-L", "revTPSS", "SCANfunc", "rSCAN", "TPSS0", "r2SCANh",
        "r2SCAN0", "r2SCAN50", "B1LYP", "B1P", "B3P", "B3PW", "B3P86", "O3LYP", "X3LYP", "G1LYP", "G3LYP", "PW1PW", "mPW1PW", "mPW1LYP", "revPBE0", "revPBE38", "BHANDHLYP",
        "wB97", "wB97X", "wB97X-D3BJ", "wB97X-D4rev", "wB97M-D3BJ", "wB97M-D4", "wB97M-D4rev", "LC-BLYP", "LC-PBE", "wr2SCAN", "B2PLYP", "mPW2PLYP", "B2GP-PLYP",
        "PWPB95", "revDSD-PBEP86/2021", "revDSD-PBEP86-D4/2021", "DSD-BLYP", "DSD-PBEP86", "DSD-PBEB95", "Pr2SCAN50", "wPr2SCAN50", "wB97X-2", "wB97M(2)", "wB2PLYP", "wB2GP-PLYP", "RSX-QIDH", "PBE-QIDH", "PBE0-DH")},
}
# These carry their own basis set and corrections.
_COMPOSITES: dict[str, tuple[str, Optional[tuple[str, ...]]]] = {
    "HF-3C": ("HF-3c", ("hf3c",)), "PBEH-3C": ("PBEh-3c", ("pbeh3c",)), "B97-3C": ("B97-3c", ("b973c",)),
    "R2SCAN-3C": ("r2SCAN-3c", ("r2scan3c",)), "WB97X-3C": ("ωB97X-3c", ("wb97x3c",)), "B3LYP-3C": ("B3LYP-3c", None),
    "XTB": ("GFN2-xTB", ("gfn2",)), "XTB2": ("GFN2-xTB", ("gfn2",)), "GFN2-XTB": ("GFN2-xTB", ("gfn2",)),
    "XTB1": ("GFN1-xTB", ("gfn1",)), "GFN1-XTB": ("GFN1-xTB", ("gfn1",)), "XTBFF": ("GFN-FF", None), "GFN-FF": ("GFN-FF", None),
    "AM1": ("AM1", None), "PM3": ("PM3", None), "MNDO": ("MNDO", None),
}
_WAVEFUNCTION_RE = re.compile(
    r"^(HF|RHF|UHF|ROHF|(RI-|DLPNO-)?(SCS-|OO-|SOS-)?(MP2|MP3|MP2\.5)|(DLPNO-|LPNO-)?(CCSD|QCISD)(\(T1?\)|-F12.*)?|"
    r"(DLPNO-)?(STEOM|EOM)-CCSD|HFLD|CASSCF|NEVPT2|CIS|CIS\(D\)|ADC2|CC2)$", re.I)
_BASIS_RE = re.compile(
    r"^((ma-|x2c-|zora-|dkh-|sarc\d?-|old-)*(def2-|def-|dkh-def2-|zora-def2-)?(m?sv\(?p?\)?|svpp?d?|tzvpp?d?|tzvp\(-f\)|mtzvpp?|qzvpp?d?)(-f)?(all|all-s|all-2c)?|"
    r"(def2-|ma-def2-|zora-def2-|dkh-def2-|x2c-)\S+|(aug-|jul-|jun-|may-|apr-|heavy-aug-)?cc-p[wc]*v\S+|"
    r"(m?6-31|6-311|3-21|4-22)\+{0,2}g\S*|sto-3g|(aug-)?pc(seg|sseg|j)?-\d|epr-ii+|iglo-ii+|lanl\S+|sdd|vdzp|ano-\S+|sapporo-\S+|sarc\S+|minix|sv)$", re.I)
_DISPERSION: dict[str, tuple[str, tuple[str, ...]]] = {
    "D2": ("D2 dispersion correction", ()), "D3": ("D3 dispersion correction", ("d3",)),
    "D3BJ": ("D3 dispersion correction with Becke–Johnson damping", ("d3", "d3bj")),
    "D3ZERO": ("D3 dispersion correction with zero damping", ("d3",)), "D4": ("D4 dispersion correction", ("d4",)),
    "NL": ("non-local VV10 correction", ()), "SCNL": ("self-consistent non-local VV10 correction", ()),
}
_RI = {"RI": "RI", "RI-J": "RI-J", "SPLIT-RI-J": "Split-RI-J", "RIJCOSX": "RIJCOSX", "RIJK": "RI-JK", "RI-JK": "RI-JK", "RIJONX": "RIJONX", "RIJDX": "RIJONX"}
_SCF = {k.upper(): k for k in ("SloppySCF", "LooseSCF", "NormalSCF", "StrongSCF", "TightSCF", "VeryTightSCF", "ExtremeSCF")}
_SOLVENT_RE = re.compile(r"^(CPCM|CPCMC|C-PCM|SMD|COSMO|DDCOSMO|CPCMX|ALPB|GBSA|COSMORS|DRACO)(?:\((.*)\))?$", re.I)


@dataclass
class MethodSettings:
    """What the repeated ORCA input states. An empty value means that it was not found there."""
    found: bool = False
    method: str = ""
    basis: str = ""
    aux_basis: list[str] = field(default_factory=list)
    dispersion: str = ""
    ri: str = ""
    scf: str = ""
    solvent_model: str = ""
    solvent: str = ""
    optimised: bool = False
    transition_state: bool = False
    frequency: str = ""              # "", "analytical", "numerical" or "default"
    built_in_basis: bool = False
    references: dict[str, Optional[tuple[str, ...]]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def read_method_settings(input_text: str) -> MethodSettings:
    """Read the method from an ORCA input. Nothing is guessed: what is missing or unclear goes to `problems`."""
    s = MethodSettings()
    # A comment runs from # to the next # or to the end of the line
    lines = [re.sub(r"#[^#]*(#|$)", " ", line).strip() for line in (input_text or "").splitlines()]
    words = [w for line in lines if line.startswith("!") for w in line[1:].split()]
    text = "\n".join(lines)
    s.found = bool(words)
    if not words:
        s.problems.append("the ORCA input was not found in the output, so add the method, basis set and solvent yourself")
        return s

    methods: list[str] = []
    bases: list[str] = []
    for word in words:
        up = word.upper()
        known = _COMPOSITES.get(up) or _FUNCTIONALS.get(up)
        solvent = _SOLVENT_RE.match(word)
        if known:
            methods.append(known[0])
            s.references["method"] = known[1]
            s.built_in_basis = s.built_in_basis or up in _COMPOSITES
        elif _WAVEFUNCTION_RE.match(up):
            methods.append(word)
            s.references["method"] = None
        elif re.search(r"/(J|JK|C)$", up) or up == "AUTOAUX" or up.endswith("-CABS"):
            s.aux_basis.append(word)
        elif _BASIS_RE.match(word):
            bases.append(word)
        elif up in _DISPERSION:
            s.dispersion, s.references["dispersion"] = _DISPERSION[up][0], _DISPERSION[up][1] or None
        elif up in _RI:
            s.ri = _RI[up]
        elif up in _SCF:
            s.scf = _SCF[up]
        elif solvent:
            s.solvent_model, s.solvent = solvent.group(1).upper(), (solvent.group(2) or "").strip()
        elif re.fullmatch(r"(LOOSE|NORMAL|TIGHT|VERYTIGHT)?(C|Z|L-|GDIIS-)?OPT(H)?", up):
            s.optimised = True
        elif up in ("OPTTS", "NEB-TS"):
            s.optimised = s.transition_state = True
        elif up in ("FREQ", "ANFREQ", "NUMFREQ"):
            s.frequency = {"FREQ": "default", "ANFREQ": "analytical", "NUMFREQ": "numerical"}[up]

    if re.search(r"^\s*\$new_job", text, re.I | re.M) or re.search(r"^%compound", text, re.I | re.M):
        s.problems.append("the input contains several jobs, so check which settings belong to which step")
    unique = list(dict.fromkeys(methods))
    if len(unique) > 1:
        # HF next to a correlated method only names its reference state
        unique = [m for m in unique if m.upper() not in ("HF", "RHF", "UHF", "ROHF")] or unique
    if len(unique) > 1:
        s.problems.append("several methods were found in the input: " + ", ".join(unique))
        s.references["method"] = None
    elif unique:
        s.method = unique[0]
    if re.search(r"^%(method|xtb)\b", text, re.I | re.M):
        s.problems.append("the input also changes the method in a %method or %xtb block")
    if not unique:
        s.problems.append("the method was not recognised in the input keywords")

    unique = list(dict.fromkeys(bases))
    if len(unique) > 1:
        s.problems.append("several basis sets were found in the input: " + ", ".join(unique))
    elif unique:
        s.basis = unique[0]
    elif methods and not s.built_in_basis:
        s.problems.append("the basis set was not recognised in the input keywords")
    if re.search(r"^%basis\b", text, re.I | re.M) or re.search(r"\bnewgto\b", text, re.I):
        s.problems.append("the input also sets basis functions in a %basis block or for single atoms")

    block = re.search(r"^%(cpcm|cosmors)\b(.*?)^\s*end\b", text, re.I | re.M | re.S)
    if block or re.search(r"^%(cpcm|cosmors)\b", text, re.I | re.M):
        body = block.group(2) if block else ""
        smd = re.search(r"\bsmd\s+true\b", body, re.I)
        name = re.search(r"\b(?:smd)?solvent\s+\"?([^\"\n]+)\"?", body, re.I)
        s.solvent_model = "SMD" if smd else (s.solvent_model or ("CPCM" if block and block.group(1).lower() == "cpcm" else "COSMO-RS"))
        if name:
            s.solvent = name.group(1).strip()
    if s.solvent_model and not s.solvent:
        s.problems.append("the solvent name was not found in the input")
    if s.solvent_model in ("SMD", "CPCM", "CPCMC", "C-PCM"):
        s.references["solvent"] = ("smd",) if s.solvent_model == "SMD" else ("cpcm",)
    elif s.solvent_model:
        s.references["solvent"] = None
    if s.basis:
        s.references["basis"] = ("def2",) if re.match(r"^def2-(sv|tz|qz)", s.basis, re.I) else None
    if s.ri == "RIJCOSX":
        s.references["ri"] = ("cosx",)
    if any(a.lower() == "def2/j" for a in s.aux_basis):
        s.references["aux"] = ("def2j",)
    return s


def _orca_reference(version: Optional[str]) -> str:
    major = re.match(r"\d+", version or "")
    n = int(major.group()) if major else 0
    return "orca6" if n >= 6 else "orca5" if n == 5 else "orca4" if n == 4 else "orca"


def generate_computational_details(
    cfg: CalculationConfig,
    metrics: Optional[CriticalMetrics],
    style: OrbitalRenderStyle,
    detail_level: str = "journal",
) -> str:
    """Draft of the Computational Details, SI text or figure caption.

    Method settings come only from the opened ORCA output, never from `cfg`, which holds the plan for the next run.
    What the output does not state is left out or marked with [CHECK: ...].
    """
    mode = (detail_level or "journal").lower().strip()
    if _is_demo(metrics):
        gap = f"HOMO {metrics.homo_ev:.2f} eV, LUMO {metrics.lumo_ev:.2f} eV, gap {metrics.gap_ev:.2f} eV ({metrics.gap_kcal:.1f} kcal/mol)"
        if mode == "caption":
            return (f"Frontier molecular orbitals of trans-1,3-butadiene calculated with GFN2-xTB in the gas phase "
                    f"(isovalue = ±{style.isovalue:.3f} a.u.). {gap}.")
        return (
            "Example: trans-1,3-butadiene\n\n"
            "The structure was optimised with GFN2-xTB in the gas phase using xTB 6.8.0 [1]. A frequency calculation at the "
            f"same level gave no imaginary modes. {gap}. xTB describes the valence electrons only, so the total energy "
            "cannot be compared with DFT energies.\n\n"
            "Open your own ORCA output to get the text for your calculation.\n\n"
            "Reference:\n[1] Bannwarth, C.; Ehlert, S.; Grimme, S. J. Chem. Theory Comput. 2019, 15, 1652–1671."
        )
    if metrics is None or not metrics.source_path:
        return "Open an ORCA output first. The text is written from the settings and results in that file."

    s = read_method_settings(metrics.input_text)
    refs: list[str] = []

    def cite(kind: str) -> str:
        """Number the references for one part of the method, or ask the author for one."""
        keys = s.references.get(kind)
        if not keys:
            return " " + CHECK.format("add the reference")
        for key in keys:
            if key not in refs:
                refs.append(key)
        return " [" + ",".join(str(refs.index(key) + 1) for key in keys) + "]"

    s.references["orca"] = (_orca_reference(metrics.orca_version),)
    gap_text = ""
    if metrics.gap_ev is not None and metrics.gap_kcal is not None and metrics.homo_ev is not None and metrics.lumo_ev is not None:
        gap_text = (f"ε(HOMO) = {metrics.homo_ev:.3f} eV, ε(LUMO) = {metrics.lumo_ev:.3f} eV and a HOMO–LUMO gap of "
                    f"{metrics.gap_ev:.2f} eV ({metrics.gap_kcal:.1f} kcal/mol)")

    if mode == "caption":
        level = s.method + (f"/{s.basis}" if s.basis else "")
        if s.dispersion:
            level += f" with {s.dispersion}"
        if s.solvent_model:
            level += f", {s.solvent_model}({s.solvent or CHECK.format('solvent')})"
        txt = (f"Frontier molecular orbitals and orbital energies calculated with {level if s.method else CHECK.format('level of theory')} "
               f"(isovalue = ±{style.isovalue:.3f} a.u.; positive phase: {style.pos_color}, negative phase: {style.neg_color}).")
        if gap_text:
            txt += f" ΔE(HOMO–LUMO) = {metrics.gap_ev:.2f} eV ({metrics.gap_kcal:.1f} kcal/mol)."
        return txt + _open_points(s.problems)

    version = f"ORCA {metrics.orca_version}" if metrics.orca_version else "ORCA " + CHECK.format("version")
    sentences = [f"The calculations were performed with {version}{cite('orca')}."]
    if s.method:
        text = f"The {s.method} method{cite('method')} was used"
        if s.basis:
            text += f" with the {s.basis} basis set{cite('basis')}"
        if s.dispersion:
            text += f"{' and' if s.basis else ' with'} the {s.dispersion}{cite('dispersion')}"
        sentences.append(text + ".")
    elif s.basis:
        sentences.append(f"The basis set was {s.basis}{cite('basis')}. " + CHECK.format("add the method"))
    if s.ri:
        sentences.append(f"The {s.ri} approximation was used{cite('ri') if 'ri' in s.references else ''}.")
    if s.aux_basis:
        sentences.append(f"Auxiliary basis: {', '.join(s.aux_basis)}{cite('aux') if 'aux' in s.references else ''}.")
    if s.scf:
        sentences.append(f"The SCF convergence setting was {s.scf}.")
    if s.solvent_model:
        sentences.append(f"Solvation was described with the {s.solvent_model} model{cite('solvent')} (solvent: {s.solvent or CHECK.format('solvent')}).")
    elif s.found:
        sentences.append("No solvent model was used.")
    if metrics.charge is not None and metrics.multiplicity is not None:
        sentences.append(f"The charge was {metrics.charge} and the spin multiplicity {metrics.multiplicity}.")

    optimised = s.optimised or metrics.opt_converged is not None and "Optimisation" in metrics.job_type
    if optimised:
        kind = "optimised to a transition state" if s.transition_state else "optimised"
        if metrics.opt_converged:
            sentences.append(f"The geometry was {kind}.")
        else:
            sentences.append(CHECK.format("the output does not show that the geometry optimisation converged"))
    if metrics.lowest_freq_cm1 is not None and metrics.imaginary_modes is not None:
        n = metrics.imaginary_modes
        how = {"analytical": "analytical ", "numerical": "numerical "}.get(s.frequency, "")
        text = f"The {how}harmonic frequency calculation gave {'no imaginary frequencies' if n == 0 else f'{n} imaginary ' + ('frequency' if n == 1 else 'frequencies')}"
        if optimised and metrics.opt_converged and n == 0:
            text += ", as expected for a local minimum"
        elif optimised and metrics.opt_converged and n == 1 and s.transition_state:
            text += ", as expected for a transition state"
        if metrics.temperature_k is not None and metrics.gibbs_energy is not None:
            text += f". Thermal corrections were calculated at {metrics.temperature_k:.2f} K"
        sentences.append(text + ".")
    elif s.frequency:
        sentences.append(CHECK.format("the input asks for frequencies, but none were found in the output"))
    elif optimised:
        sentences.append(CHECK.format("no frequency calculation in this file, so it does not show that the structure is a minimum"))
    if metrics.n_tddft_states:
        sentences.append(f"The output also contains {metrics.n_tddft_states} excited states. " + CHECK.format("describe the excited-state method"))

    para2 = f"The orbitals were drawn with AutoChemy at an isovalue of ±{style.isovalue:.3f} a.u."
    if gap_text:
        para2 += f" The calculation gave {gap_text}."

    extra_stats = ""
    if mode == "si":
        parts = [f"{name} = {value:{spec}} {unit}" for name, value, spec, unit in (
            ("E(el)", metrics.electronic_energy, ".6f", "Eh"), ("H", metrics.total_enthalpy, ".6f", "Eh"), ("G", metrics.gibbs_energy, ".6f", "Eh"),
            ("|μ|", metrics.dipole_debye, ".3f", "Debye"), ("η", metrics.chemical_hardness_ev, ".3f", "eV"), ("ω", metrics.electrophilicity_ev, ".3f", "eV"),
        ) if value is not None]
        if parts:
            extra_stats = "\n\nCalculated values:\n" + "; ".join(parts) + "."
        if s.found:
            extra_stats += f"\n\nORCA keywords in this file:\n! {metrics.keywords}"

    header = "Supporting Information — Computational Details" if mode == "si" else "Computational Methods"
    ref_text = "\n\nReferences:\n" + "\n".join(f"[{i}] {_REFERENCES[key]}" for i, key in enumerate(refs, 1))
    note = "\n\nDraft: read it against your output. ORCA lists the papers to cite for this run near the end of the file."
    return f"{header}\n\n{' '.join(sentences)}\n\n{para2}{extra_stats}{ref_text}{_open_points(s.problems)}{note}"


def _open_points(problems: list[str]) -> str:
    return "\n\nPlease check:\n" + "\n".join(f"- {p[0].upper()}{p[1:]}." for p in problems) if problems else ""


def compute_chemical_formula(rows: list[tuple[str, float, float, float]]) -> str:
    """Return molecular formula in standard Hill order (C first, H second, alphabetical)."""
    if not rows:
        return "Unknown"
    counts: dict[str, int] = {}
    for row in rows:
        el = _format_element_symbol(str(row[0]))
        counts[el] = counts.get(el, 0) + 1
    parts: list[str] = []
    if "C" in counts:
        c = counts.pop("C")
        parts.append(f"C{c if c > 1 else ''}")
        if "H" in counts:
            h = counts.pop("H")
            parts.append(f"H{h if h > 1 else ''}")
    for el in sorted(counts):
        n = counts[el]
        parts.append(f"{el}{n if n > 1 else ''}")
    return "".join(parts)


def generate_ai_writing_prompt(
    ai_target: str,
    cfg: CalculationConfig,
    levels: list[OrbitalLevel],
    metrics: Optional[CriticalMetrics],
    style: OrbitalRenderStyle,
) -> str:
    """Generate a rich copy-paste prompt for Gemini, ChatGPT, or Claude with all QM data."""
    target = (ai_target or "gemini").lower().strip()
    formula = compute_chemical_formula(cfg.rows)
    n_atoms = len(cfg.rows)
    s = read_method_settings(metrics.input_text if metrics else "")
    unknown = "Not found in the output"
    solv_txt = f"{s.solvent_model}({s.solvent or 'solvent not found'})" if s.solvent_model else ("None" if s.found else unknown)
    charge = metrics.charge if metrics and metrics.charge is not None else unknown
    mult = metrics.multiplicity if metrics and metrics.multiplicity is not None else unknown
    keys = [_orca_reference(metrics.orca_version if metrics else None)]
    for part in ("method", "basis", "dispersion", "ri", "aux", "solvent"):
        keys += [k for k in s.references.get(part) or () if k not in keys]
    known_refs = [_REFERENCES[k] for k in keys]

    setup_lines = [
        f"- System Title: {cfg.title or 'Molecule'}",
        f"- Chemical Formula / Atoms: {formula} ({n_atoms} atoms)",
        f"- Charge / Spin Multiplicity: {charge} / {mult}",
        f"- Software & Version: ORCA {(metrics.orca_version if metrics else None) or '(version not found)'}; orbitals drawn with AutoChemy",
        f"- Calculation Type: {(metrics.job_type if metrics else '') or unknown}",
        f"- Functional / Method: {s.method or unknown}",
        f"- Basis Set: {s.basis or ('part of the method' if s.built_in_basis else unknown)}",
        f"- Dispersion Correction: {s.dispersion or 'No separate keyword in the input'}",
        f"- RI / Auxiliary Basis: {' '.join([s.ri, *s.aux_basis]).strip() or 'No keyword in the input'}",
        f"- SCF Convergence: {s.scf or 'No keyword in the input'}",
        f"- Solvation Model: {solv_txt}",
        *(f"- CHECK: {p}" for p in s.problems),
        f"- Isosurface Contour & Colors: +/-{style.isovalue:.3f} a.u. (+ phase: {style.pos_color}, - phase: {style.neg_color})",
    ]
    if _is_demo(metrics):
        setup_lines = setup_lines[:3] + [
            "- Software & Version: xTB 6.8.0 + AutoChemy Publication Studio",
            "- Calculation Type: Optimisation + Frequency",
            "- Method: GFN2-xTB (semiempirical tight binding, valence electrons only)",
            "- Solvation Model: Gas phase",
            setup_lines[-1],
        ]
        known_refs = [_REFERENCES["gfn2"]]
    if metrics and metrics.keywords:
        setup_lines.append(f"- Echoed ORCA Keywords: ! {metrics.keywords}")

    def _fmt(val: Optional[float], spec: str = ".6f", suffix: str = "") -> str:
        return f"{val:{spec}}{suffix}" if val is not None else "Not computed"

    m = metrics
    results_lines = [
        f"- Electronic Energy E(el): {_fmt(m.electronic_energy if m else None, '.8f', ' Eh')}",
        f"- Zero-Point Energy (ZPE): {_fmt(m.zpe if m else None, '.6f', ' Eh')}",
        f"- Total Thermal Energy: {_fmt(m.total_thermal_energy if m else None, '.6f', ' Eh')}",
        f"- Total Enthalpy (H): {_fmt(m.total_enthalpy if m else None, '.8f', ' Eh')}",
        f"- Entropy Term (T*S): {_fmt(m.entropy_term if m else None, '.6f', ' Eh')}",
        f"- Gibbs Free Energy (G): {_fmt(m.gibbs_energy if m else None, '.8f', ' Eh')}",
        f"- Thermal Correction G - E(el): {_fmt(m.g_minus_eel if m else None, '.6f', ' Eh')}",
        f"- Thermochemistry T / P: {_fmt(m.temperature_k if m else None, '.2f', ' K')} / {_fmt(m.pressure_atm if m else None, '.2f', ' atm')}",
        f"- HOMO Energy: {_fmt(m.homo_ev if m else None, '+.4f', ' eV')} ({_fmt(m.homo_eh if m else None, '+.6f', ' Eh')})",
        f"- LUMO Energy: {_fmt(m.lumo_ev if m else None, '+.4f', ' eV')} ({_fmt(m.lumo_eh if m else None, '+.6f', ' Eh')})",
        f"- HOMO-LUMO Gap (Delta E): {_fmt(m.gap_ev if m else None, '.4f', ' eV')} | {_fmt(m.gap_kcal if m else None, '.2f', ' kcal/mol')} | {_fmt(m.gap_nm if m else None, '.1f', ' nm')}",
        f"- Chemical Potential (mu): {_fmt(m.chemical_potential_ev if m else None, '+.4f', ' eV')}",
        f"- Chemical Hardness (eta = Delta E / 2): {_fmt(m.chemical_hardness_ev if m else None, '.4f', ' eV')}",
        f"- Global Electrophilicity (omega = mu^2 / 2*eta): {_fmt(m.electrophilicity_ev if m else None, '.4f', ' eV')}",
        f"- Dipole Moment |mu|: {_fmt(m.dipole_debye if m else None, '.4f', ' Debye')}",
        f"- Imaginary Vibrational Modes: {m.imaginary_modes if (m and m.imaginary_modes is not None) else 'Not computed'}",
        f"- Lowest Vibrational Frequency: {_fmt(m.lowest_freq_cm1 if m else None, '.2f', ' cm^-1')}",
    ]
    if m and m.s2_expectation is not None and m.s2_ideal is not None:
        results_lines.append(f"- Spin Contamination <S^2> / Ideal: {m.s2_expectation:.4f} / {m.s2_ideal:.4f}")
    if m and m.n_basis is not None:
        results_lines.append(f"- Basis Functions / Electrons: {m.n_basis} / {m.n_electrons}")

    orb_lines: list[str] = []
    if levels:
        occ = [lv for lv in levels if lv.is_occupied][-4:]
        vir = [lv for lv in levels if not lv.is_occupied][:4]
        for lv in list(reversed(vir)) + list(reversed(occ)):
            orb_lines.append(
                f"  * {lv.label:<10s} (MO {lv.index:>3d}, spin={lv.spin}, occ={lv.occupation:.1f}): "
                f"{lv.energy_ev:+.4f} eV  ({lv.energy_eh:+.6f} Eh)"
            )
    else:
        orb_lines.append("  * No orbital table loaded.")

    deliverables = (
        "Write a draft with the following 4 sections, which I will check against my output:\n"
        "1. **Computational Details (Methods Section)**: Concise ACS/RSC journal prose describing the software, method, basis set, corrections, solvation model and visualization that are listed above.\n"
        "2. **Frontier Orbital & Energetics Analysis (Results & Discussion)**: Clear scientific interpretation of the HOMO and LUMO energies, HOMO-LUMO separation (Delta E in eV and kcal/mol), kinetic stability / chemical hardness (eta), electrophilicity (omega), dipole moment, and thermochemistry (E_el, H, G).\n"
        "3. **Critical Parameters Summary Table**: Provide both a clean Markdown table (for pasting into Word/Docs) and a LaTeX tabular snippet containing only the values that are present.\n"
        "4. **Figure Caption**: One crisp publication figure caption for the HOMO/LUMO diagram including level of theory, solvent, isovalue contour, and phase colors.\n\n"
        "Strict accuracy rule: Use ONLY the numerical values provided above. Never invent, round excessively, or alter any digits; omit fields marked 'Not computed'. "
        "Do not state a setting that is not listed above, and do not call the structure a minimum unless frequencies were calculated and none is imaginary. "
        "Keep every CHECK line as an open question for me.\n"
        "Cite only the references below. Where another one is needed, write [add reference] instead of supplying one from memory.\n"
        + "\n".join(f"- {r}" for r in known_refs)
    )

    if target == "claude":
        return (
            "<role>\n"
            "You are an expert computational chemist and scientific editor writing for ACS/RSC catalysis and physical organic chemistry journals.\n"
            "</role>\n\n"
            "<calculation_setup>\n" + "\n".join(setup_lines) + "\n</calculation_setup>\n\n"
            "<critical_results>\n" + "\n".join(results_lines) + "\n</critical_results>\n\n"
            "<frontier_orbitals>\n" + "\n".join(orb_lines) + "\n</frontier_orbitals>\n\n"
            "<instructions>\n" + deliverables + "\n</instructions>"
        )

    if target == "chatgpt":
        return (
            "Act as an expert computational organic/organometallic chemist and ACS journal manuscript editor.\n\n"
            "Using ONLY the quantum chemistry setup and output values below, which AutoChemy read from my output file, write a draft for my paper and Supporting Information.\n\n"
            "=== CALCULATION SETUP ===\n" + "\n".join(setup_lines) + "\n\n"
            "=== CRITICAL NUMBERS & THERMOCHEMISTRY ===\n" + "\n".join(results_lines) + "\n\n"
            "=== FRONTIER MOLECULAR ORBITALS ===\n" + "\n".join(orb_lines) + "\n\n"
            "=== REQUIRED OUTPUT ===\n" + deliverables
        )

    # Default: Gemini
    return (
        "## Role\n"
        "You are an expert computational chemist preparing manuscript text for a high-impact chemistry journal (e.g., JACS, Angew. Chem., Org. Lett.).\n\n"
        "## Calculation Setup (read from the output file)\n" + "\n".join(setup_lines) + "\n\n"
        "## Critical Energetics & Descriptors\n" + "\n".join(results_lines) + "\n\n"
        "## Frontier Molecular Orbital Ladder\n" + "\n".join(orb_lines) + "\n\n"
        "## Task & Deliverable Format\n" + deliverables
    )


# ---------------------------------------------------------------------------
# Jmol / ChimeraX Offscreen Rendering, Script Export & Imported Image Fitting
# ---------------------------------------------------------------------------


def _fit_custom_orbital_image(src: Image.Image, width: int, height: int, style: OrbitalRenderStyle) -> Image.Image:
    """Aspect-fit and center an imported ChimeraX/Jmol/GaussView image onto an RGBA canvas."""
    bg_rgb = ImageColor.getrgb(style.bg_color)
    base_rgba = (0, 0, 0, 0) if style.transparent_bg else (bg_rgb[0], bg_rgb[1], bg_rgb[2], 255)
    canvas = Image.new("RGBA", (width, height), base_rgba)
    im = src.convert("RGBA")
    if im.width < 1 or im.height < 1:
        return canvas
    pad = max(2, int(round(min(width, height) * 0.02)))
    avail_w = max(16, width - 2 * pad)
    avail_h = max(16, height - 2 * pad)
    scale = min(avail_w / im.width, avail_h / im.height)
    nw = max(1, int(round(im.width * scale)))
    nh = max(1, int(round(im.height * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas.alpha_composite(resized, ((width - nw) // 2, (height - nh) // 2))
    return canvas


def _wrap_command_for_exe(exe_path: str) -> list[str]:
    if exe_path.lower().endswith(".jar"):
        java_exe = shutil.which("java") or "java"
        return [java_exe, "-jar", exe_path]
    return [exe_path]


def find_external_orbital_renderer(engine: str, custom_path: str = "") -> Optional[list[str]]:
    """Locate Jmol (script / .jar) or ChimeraX executable across PATH, SoftwareManager & /Applications."""
    eng = (engine or "").lower().strip()
    if eng not in ("jmol", "chimerax"):
        return None

    if custom_path:
        cleaned = os.path.expandvars(os.path.expanduser(custom_path.strip()))
        if os.path.isfile(cleaned):
            return _wrap_command_for_exe(cleaned)
        if os.path.isdir(cleaned):
            try:
                from modules.software_manager import SoftwareManager

                resolved = SoftwareManager.resolve_launchable_path(cleaned, eng)
                if resolved:
                    return _wrap_command_for_exe(resolved)
            except Exception:
                pass

    try:
        from modules.software_manager import SoftwareManager

        for lookup in (("Jmol",) if eng == "jmol" else ("ChimeraX", "Chimera")):
            saved = SoftwareManager.get_software_path(lookup)
            if saved:
                return _wrap_command_for_exe(saved)
    except Exception:
        pass

    if eng == "jmol":
        for name in ("jmol", "Jmol", "jmoldata", "JmolData.jar"):
            hit = shutil.which(name)
            if hit:
                return _wrap_command_for_exe(hit)
        for cand in (
            "/usr/local/bin/jmol",
            "/opt/homebrew/bin/jmol",
            "/Applications/Jmol/Jmol.jar",
            "/Applications/Jmol.app/Contents/Resources/Java/Jmol.jar",
        ):
            if os.path.isfile(cand):
                return _wrap_command_for_exe(cand)
        return None

    # ChimeraX / Chimera
    for name in ("chimerax", "ChimeraX", "chimera"):
        hit = shutil.which(name)
        if hit:
            return [hit]
    if sys.platform == "darwin":
        apps = Path("/Applications")
        if apps.is_dir():
            for app_dir in sorted(apps.glob("ChimeraX*.app")) + sorted(apps.glob("Chimera*.app")):
                macos_bin = app_dir / "Contents" / "MacOS"
                if macos_bin.is_dir():
                    for bin_name in ("ChimeraX", "chimerax", "chimera"):
                        cand = macos_bin / bin_name
                        if cand.is_file() and os.access(cand, os.X_OK):
                            return [str(cand)]
    return None


def sanitize_jmol_png_bytes(raw: bytes) -> bytes:
    """Strip Jmol invalid pHYs chunks / appended session trailer while keeping valid PNG chunks."""
    from io import BytesIO

    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("External renderer output is not a valid PNG image.")
    chunks = [raw[:8]]
    offset = 8
    while offset + 12 <= len(raw):
        length = int.from_bytes(raw[offset : offset + 4], "big")
        end = offset + 12 + length
        if end > len(raw):
            break
        kind = raw[offset + 4 : offset + 8]
        if kind in (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"):
            chunks.append(raw[offset:end])
        offset = end
        if kind == b"IEND":
            break
    data = b"".join(chunks)
    with Image.open(BytesIO(data)) as im:
        im.load()
    return data


def _hex_to_jmol_bracket(hex_col: str) -> str:
    r, g, b = ImageColor.getrgb(hex_col)
    return f"[{r},{g},{b}]"


def build_jmol_orbital_script(
    xyz_name: str,
    cube_name: str,
    out_png: str,
    style: OrbitalRenderStyle,
    camera: BoxCamera,
    width: int,
    height: int,
    interactive: bool = False,
) -> str:
    """Build Jmol .spt orbital script matching turbomole_nto style with custom isovalue & colors."""
    bg = "white" if (style.transparent_bg or style.bg_color.lower() == "#ffffff") else _hex_to_jmol_bracket(style.bg_color)
    iso = float(max(1e-4, abs(style.isovalue)))
    translucency = max(0.0, min(0.95, 1.0 - float(style.opacity)))
    neg_c = _hex_to_jmol_bracket(style.neg_color)
    pos_c = _hex_to_jmol_bracket(style.pos_color)
    zoom_pct = int(round(max(30.0, min(300.0, float(camera.zoom) * 88.0))))

    lines = [
        f'load "{xyz_name}"',
        f"background {bg}",
        "set frank off",
        "spacefill 20%",
        "wireframe 0.11",
        f"rotate x {camera.rx:.1f}",
        f"rotate y {camera.ry:.1f}",
        f"zoom {zoom_pct}",
        "isosurface delete",
        f'isosurface ID orbital sign {neg_c} {pos_c} cutoff {iso:.5f} "{cube_name}"',
        f"color isosurface translucent {translucency:.3f}",
    ]
    if not interactive:
        lines.append(f'write IMAGE {int(width)} {int(height)} PNG "{out_png}"')
        lines.append("exit")
    return ";\n".join(lines) + ";\n"


def build_chimerax_orbital_script(
    xyz_name: str,
    cube_name: str,
    out_png: str,
    style: OrbitalRenderStyle,
    camera: BoxCamera,
    width: int,
    height: int,
    interactive: bool = False,
) -> str:
    """Build ChimeraX .cxc orbital script matching turbomole_nto style."""
    bg = "white" if (style.transparent_bg or style.bg_color.lower() == "#ffffff") else style.bg_color
    iso = float(max(1e-4, abs(style.isovalue)))
    trans_pct = int(round(max(0.0, min(95.0, (1.0 - float(style.opacity)) * 100.0))))

    lines = [
        f"open {xyz_name}",
        f"set bgColor {bg}",
        "style ball",
        "color byelement",
        "color @H* lightgray",
        "lighting soft",
        f"open {cube_name}",
        f"volume #2 level -{iso:.5f} level {iso:.5f} color {style.neg_color} color {style.pos_color} step 1",
        f"transparency #2 {trans_pct} target s",
        f"turn x {camera.rx:.1f}",
        f"turn y {camera.ry:.1f}",
        "view",
        f"zoom {float(camera.zoom):.2f}",
    ]
    if not interactive:
        lines.append(f"save {out_png} width {int(width)} height {int(height)} supersample 3")
        lines.append("exit")
    return "\n".join(lines) + "\n"


def _write_grid_xyz(atoms: list[tuple[str, float, float, float]], out_xyz: Path, title: str = "Orbital") -> None:
    lines = [str(len(atoms)), title]
    for el, x, y, z in atoms:
        lines.append(f"{el:<3s} {x:14.8f} {y:14.8f} {z:14.8f}")
    out_xyz.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_orbital_external(
    engine: str,
    grid: OrbitalGrid,
    camera: BoxCamera,
    style: OrbitalRenderStyle,
    width: int,
    height: int,
    *,
    custom_path: str = "",
    timeout: int = 120,
) -> Image.Image:
    """Render an orbital offscreen using local Jmol or ChimeraX and return an RGBA PIL.Image."""
    from io import BytesIO

    eng = (engine or "").lower().strip()
    cmd_prefix = find_external_orbital_renderer(eng, custom_path=custom_path)
    if not cmd_prefix:
        label = "Jmol" if eng == "jmol" else "ChimeraX"
        raise FileNotFoundError(
            f"Could not find {label}. Configure {label} in Software Manager or use Import / Set Path."
        )

    w = max(120, int(width))
    h = max(120, int(height))
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    with tempfile.TemporaryDirectory(prefix="autochemy_orb_") as tmp:
        d = Path(tmp)
        xyz_name = "mol.xyz"
        cube_name = "orbital.cube"
        out_name = "orbital.png"
        _write_grid_xyz(grid.atoms, d / xyz_name, title=grid.label or "AutoChemy Orbital")
        write_gaussian_cube(grid, d / cube_name, title=grid.label or "AutoChemy Orbital")

        if eng == "jmol":
            script_path = d / "view.spt"
            script_path.write_text(
                build_jmol_orbital_script(xyz_name, cube_name, out_name, style, camera, w, h, interactive=False),
                encoding="utf-8",
            )
            args = cmd_prefix + ["-n", "-s", script_path.name]
        else:
            script_path = d / "view.cxc"
            script_path.write_text(
                build_chimerax_orbital_script(xyz_name, cube_name, out_name, style, camera, w, h, interactive=False),
                encoding="utf-8",
            )
            args = cmd_prefix + ["--offscreen", "--nostatus", "--exit", script_path.name]

        proc = subprocess.run(
            args,
            cwd=str(d),
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=flags,
            timeout=timeout,
        )
        out_file = d / out_name
        log = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0 or not out_file.is_file() or "script ERROR" in log:
            raise RuntimeError(f"{eng} could not render orbital:\n{log[-600:]}")

        clean_bytes = sanitize_jmol_png_bytes(out_file.read_bytes()) if eng == "jmol" else out_file.read_bytes()
        with Image.open(BytesIO(clean_bytes)) as im:
            im.load()
            return im.convert("RGBA")


def launch_orbital_external(
    engine: str,
    grid: OrbitalGrid,
    camera: BoxCamera,
    style: OrbitalRenderStyle,
    *,
    custom_path: str = "",
) -> Path:
    """Export mol.xyz + orbital.cube + interactive script and launch Jmol or ChimeraX."""
    eng = (engine or "").lower().strip()
    cmd_prefix = find_external_orbital_renderer(eng, custom_path=custom_path)
    if not cmd_prefix:
        label = "Jmol" if eng == "jmol" else "ChimeraX"
        raise FileNotFoundError(f"Could not find {label} executable.")

    tmp_dir = Path(tempfile.mkdtemp(prefix=f"autochemy_{eng}_"))
    xyz_name = "mol.xyz"
    cube_name = "orbital.cube"
    _write_grid_xyz(grid.atoms, tmp_dir / xyz_name, title=grid.label or "AutoChemy Orbital")
    write_gaussian_cube(grid, tmp_dir / cube_name, title=grid.label or "AutoChemy Orbital")

    if eng == "jmol":
        script_path = tmp_dir / "view.spt"
        script_path.write_text(
            build_jmol_orbital_script(xyz_name, cube_name, "orbital.png", style, camera, 1200, 960, interactive=True),
            encoding="utf-8",
        )
        args = cmd_prefix + ["-s", str(script_path)]
    else:
        script_path = tmp_dir / "view.cxc"
        script_path.write_text(
            build_chimerax_orbital_script(xyz_name, cube_name, "orbital.png", style, camera, 1200, 960, interactive=True),
            encoding="utf-8",
        )
        args = cmd_prefix + [str(script_path)]

    subprocess.Popen(args, cwd=str(tmp_dir))
    return script_path


def export_external_viewer_bundle(
    engine: str,
    grid: OrbitalGrid,
    camera: BoxCamera,
    style: OrbitalRenderStyle,
    dest_dir: str | Path,
) -> list[str]:
    """Write mol.xyz, orbital.cube, and Jmol (.spt) or ChimeraX (.cxc) script into dest_dir."""
    eng = (engine or "chimerax").lower().strip()
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    xyz_path = dest / "mol.xyz"
    cube_path = dest / "orbital.cube"
    _write_grid_xyz(grid.atoms, xyz_path, title=grid.label or "AutoChemy Orbital")
    write_gaussian_cube(grid, cube_path, title=grid.label or "AutoChemy Orbital")

    if eng == "jmol":
        sc_path = dest / "view_jmol.spt"
        sc_path.write_text(
            build_jmol_orbital_script("mol.xyz", "orbital.cube", "orbital_jmol.png", style, camera, 1600, 1200, interactive=True),
            encoding="utf-8",
        )
    else:
        sc_path = dest / "view_chimerax.cxc"
        sc_path.write_text(
            build_chimerax_orbital_script("mol.xyz", "orbital.cube", "orbital_chimerax.png", style, camera, 1600, 1200, interactive=True),
            encoding="utf-8",
        )
    return [str(xyz_path), str(cube_path), str(sc_path)]
