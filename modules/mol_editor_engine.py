"""Pure computational geometry, fragment, symmetry, Kabsch diff, and I/O engine
for AutoChemy's Molecule Editor.

No GUI / Tkinter code lives here so every algorithm can be tested standalone.
Coordinates are always stored internally in Angstrom as
``List[Tuple[str, float, float, float]]`` = ``[(Element, x, y, z), ...]``.
"""
from __future__ import annotations

from collections import deque
import math
from pathlib import Path
import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

BOHR_TO_ANG = 0.529177210903
_NUM_RE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DdEe][+-]?\d+)?"

AtomRow = Tuple[str, float, float, float]
BondEdge = Tuple[int, int]

# Covalent radii (Angstrom, Alvarez / Pyykko averages)
COV_RADII: Dict[str, float] = {
    "H": 0.31, "HE": 0.28, "LI": 1.28, "BE": 0.96, "B": 0.84, "C": 0.76,
    "N": 0.71, "O": 0.66, "F": 0.57, "NE": 0.58, "NA": 1.66, "MG": 1.41,
    "AL": 1.21, "SI": 1.11, "P": 1.07, "S": 1.05, "CL": 1.02, "AR": 1.06,
    "K": 2.03, "CA": 1.76, "SC": 1.70, "TI": 1.60, "V": 1.53, "CR": 1.39,
    "MN": 1.39, "FE": 1.32, "CO": 1.26, "NI": 1.24, "CU": 1.32, "ZN": 1.22,
    "GA": 1.22, "GE": 1.20, "AS": 1.19, "SE": 1.20, "BR": 1.20, "KR": 1.16,
    "RB": 2.20, "SR": 1.95, "Y": 1.90, "ZR": 1.75, "NB": 1.64, "MO": 1.54,
    "TC": 1.47, "RU": 1.46, "RH": 1.42, "PD": 1.39, "AG": 1.45, "CD": 1.44,
    "IN": 1.42, "SN": 1.39, "SB": 1.39, "TE": 1.38, "I": 1.39, "XE": 1.40,
    "CS": 2.44, "BA": 2.15, "LA": 2.07, "HF": 1.75, "TA": 1.70, "W": 1.62,
    "RE": 1.51, "OS": 1.44, "IR": 1.41, "PT": 1.36, "AU": 1.36, "HG": 1.32,
    "TL": 1.45, "PB": 1.46, "BI": 1.48,
}

ATOMIC_MASS: Dict[str, float] = {
    "H": 1.008, "HE": 4.003, "LI": 6.94, "BE": 9.012, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999,
    "F": 18.998, "NE": 20.18, "NA": 22.99, "MG": 24.305, "AL": 26.982, "SI": 28.085, "P": 30.974, "S": 32.06,
    "CL": 35.45, "AR": 39.948, "K": 39.098, "CA": 40.078, "SC": 44.956, "TI": 47.867, "V": 50.941, "CR": 51.996,
    "MN": 54.938, "FE": 55.845, "CO": 58.933, "NI": 58.693, "CU": 63.546, "ZN": 65.38, "GA": 69.723,
    "GE": 72.63, "AS": 74.922, "SE": 78.971, "BR": 79.904, "KR": 83.798, "RB": 85.468, "SR": 87.62, "Y": 88.906,
    "ZR": 91.224, "NB": 92.906, "MO": 95.95, "TC": 97.907, "RU": 101.07, "RH": 102.906, "PD": 106.42,
    "AG": 107.868, "CD": 112.414, "IN": 114.818, "SN": 118.71, "SB": 121.76, "TE": 127.6, "I": 126.904,
    "XE": 131.293, "CS": 132.905, "BA": 137.327, "LA": 138.905, "CE": 140.116, "PR": 140.908, "ND": 144.242,
    "PM": 144.913, "SM": 150.36, "EU": 151.964, "GD": 157.25, "TB": 158.925, "DY": 162.5, "HO": 164.93,
    "ER": 167.259, "TM": 168.934, "YB": 173.054, "LU": 174.967, "HF": 178.49, "TA": 180.948, "W": 183.84,
    "RE": 186.207, "OS": 190.23, "IR": 192.217, "PT": 195.084, "AU": 196.967, "HG": 200.592, "TL": 204.38,
    "PB": 207.2, "BI": 208.98, "PO": 208.982, "AT": 209.987, "RN": 222.018, "FR": 223.02, "RA": 226.025,
    "AC": 227.028, "TH": 232.038, "PA": 231.036, "U": 238.029, "NP": 237.048, "PU": 244.064, "AM": 243.061,
    "CM": 247.07, "BK": 247.07, "CF": 251.08, "ES": 252.083, "FM": 257.095, "MD": 258.098, "NO": 259.101,
    "LR": 262.11, "RF": 267.122, "DB": 268.126, "SG": 271.134, "BH": 270.133, "HS": 269.134, "MT": 278.156,
    "DS": 281.165, "RG": 281.166, "CN": 285.177, "NH": 286.182, "FL": 289.19, "MC": 289.194, "LV": 293.204,
    "TS": 293.208, "OG": 294.214,
}

ATOMIC_NUM_TO_SYM: Dict[int, str] = dict(enumerate((
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu "
    "Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr "
    "Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og").split(), 1))

DEFAULT_VALENCE: Dict[str, int] = {
    "H": 1, "F": 1, "CL": 1, "BR": 1, "I": 1,
    "O": 2, "S": 2, "SE": 2,
    "N": 3, "P": 3, "B": 3,
    "C": 4, "SI": 4, "GE": 4,
}


def cap_elem(sym: str) -> str:
    s = re.sub(r"[^A-Za-z]", "", (sym or "").strip())
    if not s:
        return "C"
    return s[0].upper() + s[1:].lower()


def cov_radius(sym: str) -> float:
    return COV_RADII.get(cap_elem(sym).upper(), 1.35)


def atomic_mass(sym: str) -> float:
    return ATOMIC_MASS.get(cap_elem(sym).upper(), 12.0)


def formula_string(atoms: Sequence[AtomRow]) -> str:
    counts: Dict[str, int] = {}
    for el, *_ in atoms:
        e = cap_elem(el)
        counts[e] = counts.get(e, 0) + 1
    order = sorted(counts, key=lambda a: (0 if a == "C" else (1 if a == "H" else 2), a))
    return "".join(f"{e}{counts[e] if counts[e] > 1 else ''}" for e in order)


def coords_array(atoms: Sequence[AtomRow]) -> np.ndarray:
    if not atoms:
        return np.zeros((0, 3), dtype=float)
    return np.array([[x, y, z] for _, x, y, z in atoms], dtype=float)


def atoms_from_array(elems: Sequence[str], xyz: np.ndarray) -> List[AtomRow]:
    return [(cap_elem(e), float(xyz[i, 0]), float(xyz[i, 1]), float(xyz[i, 2])) for i, e in enumerate(elems)]


# ======================================================================
# Multi-Format Molecular I/O
# ======================================================================

def _f(tok: str) -> float:
    return float(tok.replace("D", "E").replace("d", "e"))


class GeometryTextError(ValueError):
    """The text holds a geometry in a form that would be misread, so it is refused."""


_LABEL_RE = re.compile(r"([A-Za-z]{1,2})(?:[-(\d].*)?")
_ELEMENTS = {s.upper() for s in ATOMIC_NUM_TO_SYM.values()} | set(COV_RADII) | {"X"}
_CHARGE_MULT_RE = re.compile(r"\s*[+-]?\d+[\s,]+\d+(?:[\s,]+[+-]?\d+[\s,]+\d+)*\s*")


def _tokens(line: str) -> List[str]:
    return [t for t in re.split(r"[\s,]+", line.strip()) if t]


def _label(tok: str) -> str:
    """Element of an atom label such as C, C1, 6 or C(Iso=13). Empty if it is not one."""
    if tok.isdigit():
        return ATOMIC_NUM_TO_SYM.get(int(tok), "")
    m = _LABEL_RE.fullmatch(tok)
    return cap_elem(m.group(1)) if m and m.group(1).upper() in _ELEMENTS else ""


def _is_num(tok: str) -> bool:
    return bool(re.fullmatch(_NUM_RE, tok))


def bare_freeze_code(p: Sequence[str]) -> bool:
    """True for a Gaussian row such as ``O -1 0.0 0.0 0.1`` that stands without its Gaussian header.
    The coordinates must have decimal points, so that ``H 0 0 1 0.5`` keeps its first three numbers."""
    return (len(p) in (5, 6) and bool(re.fullmatch(r"0|-\d+", p[1])) and all(_is_num(t) and "." in t for t in p[2:5])
            and (len(p) == 5 or p[5].upper() in ("H", "M", "L")))


def orca_units_bohr(text: str) -> bool:
    return bool(re.search(r"^\s*!.*\bbohrs?\b|^[^#\n]*\bunits\s*=?\s*bohrs?\b", text, re.I | re.M))


def gaussian_units_bohr(text: str) -> bool:
    route = re.search(r"^[ \t]*#.*?(?=\n[ \t]*\n|\Z)", text, re.S | re.M)
    return bool(route and re.search(r"\bunits\s*(?:=\s*\(?|\()\s*(?:[a-z]+\s*,\s*)*(?:au|bohr)\b", route.group(0), re.I))


def looks_like_gaussian(text: str) -> bool:
    """A charge and multiplicity line with an atom row under it, and no XYZ atom count on top."""
    lines = text.splitlines()
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    if first.isdigit():
        return False
    for a, b in zip(lines, lines[1:]):
        if _CHARGE_MULT_RE.fullmatch(a):
            p = _tokens(b)
            if len(p) >= 4 and _label(p[0]) and all(_is_num(t) for t in p[1:4]):
                return True
    return False


def unreadable_geometry(text: str) -> str:
    """Why this text must not be read as Cartesian coordinates. Empty if nothing speaks against it."""
    fix = " Convert it to Cartesian coordinates in Angstrom first, for example as XYZ."
    if re.search(r"^\s*\$coord\b.*\bfrac", text, re.I | re.M):
        return "This TURBOMOLE file has fractional coordinates, which cannot be read here." + fix
    if "CARTESIAN COORDINATES (ANGSTR" in text.upper() or "Standard orientation:" in text or "Input orientation:" in text:
        return ""  # program output: the Cartesian tables are used
    if re.search(r"^\s*\*\s*(?:int|internal|gzmt)\b|^\s*ctyp\s*=?\s*(?:int|internal|gzmt)\b", text, re.I | re.M):
        return "This ORCA input has internal coordinates, which cannot be read here." + fix
    rows = [_tokens(ln) for ln in text.splitlines()]
    for a, b in zip(rows, rows[1:]):
        # Z-matrix: a single atom, then an atom with a partner and a distance
        if len(a) == 1 and not a[0].isdigit() and _label(a[0]) and len(b) == 3 and _label(b[0]) and b[1] in ("1", a[0]):
            return "This is a Z-matrix (internal coordinates), which cannot be read here." + fix
        # The same in ORCA's layout: O 0 0 0 0.0 0.0 0.0 and then H 1 0 0 0.96 0.0 0.0
        if (len(a) == len(b) == 7 and _label(a[0]) and _label(b[0]) and a[1:4] == ["0", "0", "0"]
                and b[1:4] == ["1", "0", "0"] and all(_is_num(t) for t in a[4:] + b[4:])):
            return "These are ORCA internal coordinates, which cannot be read here." + fix
    return ""


def parse_xyz_frames(text: str) -> List[Tuple[str, List[AtomRow]]]:
    """Parse single or multi-frame XYZ text -> [(comment, atoms), ...]."""
    lines = text.splitlines()
    frames: List[Tuple[str, List[AtomRow]]] = []
    i = 0
    n_lines = len(lines)
    while i < n_lines:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.isdigit():
            n = int(s)
            if n <= 0 or i + 1 + n > n_lines:
                break
            comment = lines[i + 1].strip()
            atoms: List[AtomRow] = []
            ok = True
            for k in range(n):
                p = lines[i + 2 + k].split()
                if len(p) < 4:
                    ok = False
                    break
                try:
                    el = ATOMIC_NUM_TO_SYM.get(int(p[0]), p[0]) if p[0].isdigit() else p[0]
                    atoms.append((cap_elem(el), _f(p[1]), _f(p[2]), _f(p[3])))
                except ValueError:
                    ok = False
                    break
            if ok and atoms:
                frames.append((comment, atoms))
                i += 2 + n
                continue
        # Fallback: raw coordinate lines without XYZ header
        raw_atoms: List[AtomRow] = []
        for ln in lines[i:]:
            p = ln.split()
            if len(p) >= 4:
                try:
                    el = ATOMIC_NUM_TO_SYM.get(int(p[0]), p[0]) if p[0].isdigit() else p[0]
                    if re.fullmatch(r"[A-Za-z]{1,2}", el):
                        if bare_freeze_code(p):
                            p = p[:1] + p[2:]
                        raw_atoms.append((cap_elem(el), _f(p[1]), _f(p[2]), _f(p[3])))
                except ValueError:
                    pass
        if raw_atoms:
            frames.append(("", raw_atoms))
        break
    return frames


def parse_turbomole_coord(text: str) -> List[AtomRow]:
    lines = text.splitlines()
    inside = False
    scale = BOHR_TO_ANG
    atoms: List[AtomRow] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("$"):
            if inside:
                break
            if s.lower().startswith("$coord"):
                inside = True
                scale = 1.0 if "angs" in s.lower() else BOHR_TO_ANG
            continue
        if not inside or not s or s.startswith("#"):
            continue
        p = s.split()
        if len(p) >= 4:
            try:
                atoms.append((cap_elem(p[3]), _f(p[0]) * scale, _f(p[1]) * scale, _f(p[2]) * scale))
            except ValueError:
                pass
    return atoms


def parse_orca_inp(text: str) -> List[AtomRow]:
    lines = text.splitlines()
    inside = False
    scale = 1.0
    atoms: List[AtomRow] = []
    for ln in lines:
        s = ln.strip()
        if not inside:
            if re.match(r"^\*\s*xyz\b", s, re.I):
                inside = True
                scale = BOHR_TO_ANG if orca_units_bohr(text) else 1.0
            continue
        if s.startswith("*"):
            break
        if not s or s.startswith("#"):
            continue
        p = s.split()
        if len(p) >= 4:
            try:
                atoms.append((cap_elem(p[0]), _f(p[1]) * scale, _f(p[2]) * scale, _f(p[3]) * scale))
            except ValueError:
                pass
    return atoms


def parse_orca_out_frames(text: str) -> List[Tuple[str, List[AtomRow]]]:
    lines = text.splitlines()
    frames: List[Tuple[str, List[AtomRow]]] = []
    i = 0
    while i < len(lines):
        if "CARTESIAN COORDINATES (ANGSTROEM)" in lines[i]:
            j = i + 2
            atoms: List[AtomRow] = []
            while j < len(lines):
                s = lines[j].strip()
                if not s:
                    break
                p = s.split()
                if len(p) >= 4:
                    try:
                        atoms.append((cap_elem(p[0]), _f(p[1]), _f(p[2]), _f(p[3])))
                    except ValueError:
                        break
                else:
                    break
                j += 1
            if atoms:
                frames.append((f"Step {len(frames) + 1}", atoms))
            i = j
        else:
            i += 1
    return frames


def parse_gaussian_gjf(text: str) -> List[AtomRow]:
    lines = text.splitlines()
    scale = BOHR_TO_ANG if gaussian_units_bohr(text) else 1.0
    atoms: List[AtomRow] = []
    for i, ln in enumerate(lines):
        if _CHARGE_MULT_RE.fullmatch(ln):
            for row in lines[i + 1:]:
                if not row.strip():
                    break
                p = _tokens(row)
                el = _label(p[0]) or (cap_elem(p[0]) if re.fullmatch(r"[A-Za-z]{1,2}", p[0]) else "")
                if len(p) < 4 or not el:
                    continue
                # Element, then maybe a freeze code (0 or -1), then x y z, then maybe an ONIOM layer
                at = 2 if len(p) >= 5 and re.fullmatch(r"[+-]?\d+", p[1]) and all(_is_num(t) for t in p[2:5]) else 1
                if not all(_is_num(t) for t in p[at:at + 3]):
                    raise GeometryTextError(f"This Gaussian atom line could not be read: {row.strip()[:60]}")
                atoms.append((el, *(_f(t) * scale for t in p[at:at + 3])))
            if atoms:
                return atoms
    return atoms


def parse_gaussian_log_frames(text: str) -> List[Tuple[str, List[AtomRow]]]:
    lines = text.splitlines()
    frames: List[Tuple[str, List[AtomRow]]] = []
    i = 0
    while i < len(lines):
        if "Standard orientation:" in lines[i] or "Input orientation:" in lines[i]:
            j = i + 5
            atoms: List[AtomRow] = []
            while j < len(lines):
                s = lines[j].strip()
                if s.startswith("---"):
                    break
                p = s.split()
                if len(p) >= 6 and p[0].isdigit() and p[1].isdigit():
                    try:
                        el = ATOMIC_NUM_TO_SYM.get(int(p[1]), "X")
                        atoms.append((cap_elem(el), _f(p[3]), _f(p[4]), _f(p[5])))
                    except ValueError:
                        pass
                j += 1
            if atoms:
                frames.append((f"Orientation {len(frames) + 1}", atoms))
            i = j
        else:
            i += 1
    return frames


def parse_mol_v2000(text: str) -> Tuple[List[AtomRow], List[BondEdge], Dict[BondEdge, int]]:
    lines = text.splitlines()
    if len(lines) < 5:
        return [], [], {}
    counts = lines[3]
    try:
        n_atoms = int(counts[0:3].strip())
        n_bonds = int(counts[3:6].strip())
    except ValueError:
        p = counts.split()
        if len(p) < 2:
            return [], [], {}
        n_atoms, n_bonds = int(p[0]), int(p[1])
    atoms: List[AtomRow] = []
    for k in range(n_atoms):
        if 4 + k >= len(lines):
            break
        p = lines[4 + k].split()
        if len(p) >= 4:
            atoms.append((cap_elem(p[3]), _f(p[0]), _f(p[1]), _f(p[2])))
    bonds: List[BondEdge] = []
    bo: Dict[BondEdge, int] = {}
    base = 4 + n_atoms
    for k in range(n_bonds):
        if base + k >= len(lines):
            break
        ln = lines[base + k]
        try:
            a1 = int(ln[0:3].strip()) - 1
            a2 = int(ln[3:6].strip()) - 1
            order = int(ln[6:9].strip())
        except ValueError:
            p = ln.split()
            if len(p) < 3:
                continue
            a1, a2, order = int(p[0]) - 1, int(p[1]) - 1, int(p[2])
        if 0 <= a1 < len(atoms) and 0 <= a2 < len(atoms) and a1 != a2:
            edge = (min(a1, a2), max(a1, a2))
            bonds.append(edge)
            bo[edge] = max(1, min(3, order if order <= 3 else 1))
    return atoms, bonds, bo


def parse_structure_text(text: str, hint_ext: str = "") -> Tuple[List[Tuple[str, List[AtomRow]]], str]:
    """Auto-detect and parse text -> (frames, detected_format)."""
    ext = (hint_ext or "").lower().lstrip(".")
    why = unreadable_geometry(text)
    if why:
        raise GeometryTextError(why)
    if "$coord" in text.lower() or ext == "coord":
        a = parse_turbomole_coord(text)
        if a:
            return [("TURBOMOLE coord", a)], "coord"
    if "CARTESIAN COORDINATES (ANGSTROEM)" in text:
        fr = parse_orca_out_frames(text)
        if fr:
            return fr, "orca_out"
    if re.search(r"^\*\s*xyz\b", text, re.I | re.M) or ext == "inp":
        a = parse_orca_inp(text)
        if a:
            return [("ORCA input", a)], "orca_inp"
    if "Standard orientation:" in text or "Input orientation:" in text:
        fr = parse_gaussian_log_frames(text)
        if fr:
            return fr, "gaussian_log"
    if ext in ("gjf", "com") or ("V2000" not in text and looks_like_gaussian(text)):
        a = parse_gaussian_gjf(text)
        if a:
            return [("Gaussian input", a)], "gjf"
    if "V2000" in text or ext in ("mol", "sdf"):
        a, _b, _bo = parse_mol_v2000(text)
        if a:
            return [("MOL/SDF", a)], "mol"
    fr = parse_xyz_frames(text)
    if fr:
        return fr, "xyz"
    a = parse_gaussian_gjf(text)
    if a:
        return [("Gaussian input", a)], "gjf"
    return [], "unknown"


def load_structure_file(path: str | Path) -> Tuple[List[Tuple[str, List[AtomRow]]], str]:
    """Load one or more frames from any common quantum chemistry format."""
    p = Path(path).expanduser()
    if p.is_dir():
        for cand in ("coord", "BACK/coord"):
            cp = p / cand
            if cp.is_file():
                p = cp
                break
    # ChemDraw binary (.cdx) and XML (.cdxml) support
    suffix_l = p.suffix.lower()
    if suffix_l == ".cdx":
        from modules import mol_sketch_engine as ske
        raw_bytes = p.read_bytes()
        sk = ske.parse_cdx(raw_bytes)
        atoms_3d = ske.sketch2d_to_3d(sk, add_h=True, relax=True)
        return [(sk.title or p.name, atoms_3d)], "cdx"
    raw_bytes = p.read_bytes()
    if raw_bytes.startswith(b"VjCD0100"):
        from modules import mol_sketch_engine as ske
        sk = ske.parse_cdx(raw_bytes)
        atoms_3d = ske.sketch2d_to_3d(sk, add_h=True, relax=True)
        return [(sk.title or p.name, atoms_3d)], "cdx"
    text = raw_bytes.decode("utf-8", errors="replace")
    if suffix_l == ".cdxml" or "<CDXML" in text[:4096]:
        from modules import mol_sketch_engine as ske
        sk = ske.parse_cdxml(text)
        atoms_3d = ske.sketch2d_to_3d(sk, add_h=True, relax=True)
        return [(sk.title or p.name, atoms_3d)], "cdxml"
    hint = "coord" if p.name.lower() == "coord" else p.suffix.lstrip(".")
    frames, fmt = parse_structure_text(text, hint_ext=hint)
    if frames:
        return frames, fmt
    # ASE fallback (.cif, .pdb, .traj, .poscar, etc.)
    try:
        from ase.io import read as ase_read
        objs = ase_read(str(p), index=":")
        if not isinstance(objs, list):
            objs = [objs]
        out: List[Tuple[str, List[AtomRow]]] = []
        for idx, ao in enumerate(objs):
            syms = ao.get_chemical_symbols()
            pos = ao.get_positions()
            out.append((f"Frame {idx + 1}", atoms_from_array(syms, pos)))
        if out:
            return out, p.suffix.lstrip(".") or "ase"
    except Exception:
        pass
    raise ValueError(f"Could not parse molecular geometry from {p.name}.")


def format_xyz(atoms: Sequence[AtomRow], comment: str = "") -> str:
    lines = [str(len(atoms)), comment or f"{formula_string(atoms)} (AutoChemy Molecule Editor)"]
    for el, x, y, z in atoms:
        lines.append(f"{cap_elem(el):<3s} {x:15.8f} {y:15.8f} {z:15.8f}")
    return "\n".join(lines) + "\n"


def format_turbomole_coord(atoms: Sequence[AtomRow]) -> str:
    lines = [f"$coord  natoms= {len(atoms):5d}"]
    for el, x, y, z in atoms:
        lines.append(
            f"{x / BOHR_TO_ANG:22.14f} {y / BOHR_TO_ANG:22.14f} {z / BOHR_TO_ANG:22.14f}      {cap_elem(el).lower()}"
        )
    lines.append("$end")
    return "\n".join(lines) + "\n"


def format_orca_xyz_block(atoms: Sequence[AtomRow], charge: int = 0, mult: int = 1) -> str:
    lines = [f"* xyz {int(charge)} {int(mult)}"]
    for el, x, y, z in atoms:
        lines.append(f"  {cap_elem(el):<3s} {x:15.8f} {y:15.8f} {z:15.8f}")
    lines.append("*")
    return "\n".join(lines) + "\n"


# ======================================================================
# Connectivity, Fragment Splitting, Clashes & Internal Coordinates
# ======================================================================

def infer_bonds(
    atoms: Sequence[AtomRow],
    scale: float = 1.22,
) -> Tuple[List[BondEdge], Dict[BondEdge, int]]:
    """Infer covalent bonds and approximate bond orders from 3D coordinates."""
    n = len(atoms)
    if n < 2:
        return [], {}
    xyz = coords_array(atoms)
    radii = np.array([cov_radius(e) for e, *_ in atoms], dtype=float)
    elems = [cap_elem(e).upper() for e, *_ in atoms]
    bonds: List[BondEdge] = []
    bond_order: Dict[BondEdge, int] = {}

    for i in range(n):
        diff = xyz[i + 1:] - xyz[i]
        dists = np.linalg.norm(diff, axis=1)
        cut = (radii[i] + radii[i + 1:]) * scale
        for offset in np.where((dists > 0.35) & (dists <= cut))[0]:
            j = i + 1 + int(offset)
            d = float(dists[offset])
            e1, e2 = elems[i], elems[j]
            if e1 == "H" and e2 == "H" and d > 0.95:
                continue
            edge = (i, j)
            bonds.append(edge)
            bo = 1
            pair = {e1, e2}
            if pair == {"C"}:
                if d < 1.26:
                    bo = 3
                elif d < 1.38:
                    bo = 2
            elif pair == {"C", "N"}:
                if d < 1.20:
                    bo = 3
                elif d < 1.34:
                    bo = 2
            elif pair == {"C", "O"} and d < 1.27:
                bo = 2
            elif pair == {"N", "O"} and d < 1.26:
                bo = 2
            elif pair == {"N"}:
                if d < 1.15:
                    bo = 3
                elif d < 1.30:
                    bo = 2
            elif pair == {"O"} and d < 1.28:
                bo = 2
            bond_order[edge] = bo
    return bonds, bond_order


def build_adjacency(n_atoms: int, bonds: Sequence[BondEdge]) -> List[List[int]]:
    adj: List[List[int]] = [[] for _ in range(n_atoms)]
    for i, j in bonds:
        if 0 <= i < n_atoms and 0 <= j < n_atoms and i != j:
            if j not in adj[i]:
                adj[i].append(j)
            if i not in adj[j]:
                adj[j].append(i)
    return adj


def downstream_fragment(n_atoms: int, bonds: Sequence[BondEdge], anchor: int, start: int) -> Tuple[Set[int], bool]:
    """Return (atom_indices_on_start_side, is_ring_bond).

    Walks the bond graph starting at ``start`` without crossing edge ``(anchor, start)``.
    If ``anchor`` is still reachable via another path, ``(anchor, start)`` is in a ring
    and ``({start}, True)`` is returned so callers never drag the entire ring unexpectedly.
    """
    adj = build_adjacency(n_atoms, bonds)
    visited: Set[int] = {start}
    q = deque([start])
    while q:
        u = q.popleft()
        for v in adj[u]:
            if u == start and v == anchor:
                continue
            if v == anchor:
                return {start}, True
            if v not in visited:
                visited.add(v)
                q.append(v)
    return visited, False


def connected_component(n_atoms: int, bonds: Sequence[BondEdge], seeds: Sequence[int]) -> Set[int]:
    """Return all atom indices reachable via bonds from any valid seed atom."""
    valid = [int(s) for s in seeds if 0 <= int(s) < n_atoms]
    if not valid:
        return set()
    adj = build_adjacency(n_atoms, bonds)
    visited: Set[int] = set(valid)
    q = deque(valid)
    while q:
        u = q.popleft()
        for v in adj[u]:
            if v not in visited:
                visited.add(v)
                q.append(v)
    return visited


def expand_selection(n_atoms: int, bonds: Sequence[BondEdge], selected: Sequence[int]) -> Set[int]:
    """Return valid selected atom indices union all directly bonded (1-hop) neighbors."""
    out: Set[int] = {int(i) for i in selected if 0 <= int(i) < n_atoms}
    if not out:
        return out
    adj = build_adjacency(n_atoms, bonds)
    neighbors: Set[int] = set()
    for u in out:
        neighbors.update(adj[u])
    out.update(neighbors)
    return out


def find_bridge_bonds(bonds: Sequence[BondEdge], selected: Set[int]) -> List[Tuple[int, int]]:
    """Return ``[(outside_idx, inside_idx), ...]`` for bonds crossing the selection boundary."""
    bridges: List[Tuple[int, int]] = []
    for i, j in bonds:
        i_in = i in selected
        j_in = j in selected
        if i_in and not j_in:
            bridges.append((j, i))
        elif j_in and not i_in:
            bridges.append((i, j))
    return bridges


def detect_clashes(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    nonbonded_factor: float = 0.78,
) -> List[Tuple[int, int, float, float]]:
    """Return [(i, j, dist_ang, min_ok_ang), ...] for severe steric clashes."""
    n = len(atoms)
    if n < 2:
        return []
    xyz = coords_array(atoms)
    radii = np.array([cov_radius(e) for e, *_ in atoms], dtype=float)
    bond_set = {(min(i, j), max(i, j)) for i, j in bonds}
    clashes: List[Tuple[int, int, float, float]] = []
    for i in range(n):
        diff = xyz[i + 1:] - xyz[i]
        dists = np.linalg.norm(diff, axis=1)
        for offset in range(len(dists)):
            j = i + 1 + offset
            d = float(dists[offset])
            r_sum = float(radii[i] + radii[j])
            if (i, j) in bond_set:
                min_ok = 0.55 * r_sum
            else:
                min_ok = nonbonded_factor * r_sum
            if d < min_ok:
                clashes.append((i, j, d, min_ok))
    clashes.sort(key=lambda t: t[2] / max(1e-6, t[3]))
    return clashes


def measure_distance(atoms: Sequence[AtomRow], i: int, j: int) -> float:
    p1 = np.array(atoms[i][1:4], dtype=float)
    p2 = np.array(atoms[j][1:4], dtype=float)
    return float(np.linalg.norm(p2 - p1))


def measure_angle(atoms: Sequence[AtomRow], i: int, j: int, k: int) -> float:
    v1 = np.array(atoms[i][1:4], dtype=float) - np.array(atoms[j][1:4], dtype=float)
    v2 = np.array(atoms[k][1:4], dtype=float) - np.array(atoms[j][1:4], dtype=float)
    n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
    if n1 < 1e-12 or n2 < 1e-12:
        return 0.0
    cos_a = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
    return math.degrees(math.acos(cos_a))


def measure_dihedral(atoms: Sequence[AtomRow], i: int, j: int, k: int, l: int) -> float:
    p0 = np.array(atoms[i][1:4], dtype=float)
    p1 = np.array(atoms[j][1:4], dtype=float)
    p2 = np.array(atoms[k][1:4], dtype=float)
    p3 = np.array(atoms[l][1:4], dtype=float)
    b0 = -1.0 * (p1 - p0)
    b1 = p2 - p1
    b2 = p3 - p2
    nb1 = np.linalg.norm(b1)
    if nb1 < 1e-12:
        return 0.0
    b1 = b1 / nb1
    v = b0 - np.dot(b0, b1) * b1
    w = b2 - np.dot(b2, b1) * b1
    x = float(np.dot(v, w))
    y = float(np.dot(np.cross(b1, v), w))
    return math.degrees(math.atan2(y, x))


def _rodrigues(pts: np.ndarray, origin: np.ndarray, axis: np.ndarray, angle_rad: float) -> np.ndarray:
    norm = np.linalg.norm(axis)
    if norm < 1e-12 or abs(angle_rad) < 1e-12:
        return pts.copy()
    k = axis / norm
    rel = pts - origin
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    cross = np.cross(k, rel)
    dot = np.dot(rel, k)[:, None]
    return origin + rel * c + cross * s + k[None, :] * dot * (1.0 - c)


def set_bond_length(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    i: int,
    j: int,
    new_dist: float,
    mode: str = "fragment_j",
) -> List[AtomRow]:
    """Set distance(i, j) to ``new_dist`` (Angstrom).

    mode: "fragment_j" (default), "atom_j", or "both".
    """
    new_dist = max(0.3, float(new_dist))
    xyz = coords_array(atoms)
    elems = [a[0] for a in atoms]
    vec = xyz[j] - xyz[i]
    cur = float(np.linalg.norm(vec))
    u = vec / cur if cur > 1e-9 else np.array([1.0, 0.0, 0.0])
    delta = new_dist - cur

    if mode == "atom_j":
        xyz[j] = xyz[j] + u * delta
    elif mode == "both":
        frag_j, ring_j = downstream_fragment(len(atoms), bonds, i, j)
        frag_i, ring_i = downstream_fragment(len(atoms), bonds, j, i)
        if ring_j or ring_i:
            xyz[i] -= u * (0.5 * delta)
            xyz[j] += u * (0.5 * delta)
        else:
            for idx in frag_i:
                xyz[idx] -= u * (0.5 * delta)
            for idx in frag_j:
                xyz[idx] += u * (0.5 * delta)
    else:
        frag_j, _is_ring = downstream_fragment(len(atoms), bonds, i, j)
        for idx in frag_j:
            xyz[idx] += u * delta
    return atoms_from_array(elems, xyz)


def set_bond_angle(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    i: int,
    j: int,
    k: int,
    new_deg: float,
    mode: str = "fragment_k",
) -> List[AtomRow]:
    """Set angle(i-j-k) to ``new_deg`` (degrees) by rotating k (and its fragment) around j."""
    new_deg = max(5.0, min(179.9, float(new_deg)))
    cur_deg = measure_angle(atoms, i, j, k)
    d_rad = math.radians(new_deg - cur_deg)
    xyz = coords_array(atoms)
    elems = [a[0] for a in atoms]
    v1 = xyz[i] - xyz[j]
    v2 = xyz[k] - xyz[j]
    axis = np.cross(v1, v2)
    if np.linalg.norm(axis) < 1e-9:
        ref = np.array([1.0, 0.0, 0.0]) if abs(v1[0]) < 0.9 * max(1e-9, np.linalg.norm(v1)) else np.array([0.0, 1.0, 0.0])
        axis = np.cross(v1, ref)
    test_k = _rodrigues(xyz[k:k + 1], xyz[j], axis, d_rad)[0]
    v2_t = test_k - xyz[j]
    ang_t = math.degrees(math.acos(float(np.clip(
        np.dot(v1, v2_t) / max(1e-12, np.linalg.norm(v1) * np.linalg.norm(v2_t)), -1.0, 1.0
    ))))
    if abs(ang_t - new_deg) > abs(cur_deg - new_deg):
        d_rad = -d_rad

    if mode == "atom_k":
        move_idxs = [k]
    else:
        frag_k, _is_ring = downstream_fragment(len(atoms), bonds, j, k)
        move_idxs = sorted(frag_k)

    xyz[move_idxs] = _rodrigues(xyz[move_idxs], xyz[j], axis, d_rad)
    return atoms_from_array(elems, xyz)


def set_dihedral_angle(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    i: int,
    j: int,
    k: int,
    l: int,
    new_deg: float,
    mode: str = "fragment_l",
) -> List[AtomRow]:
    """Set dihedral(i-j-k-l) to ``new_deg`` (degrees) by rotating fragment around bond j->k."""
    cur_deg = measure_dihedral(atoms, i, j, k, l)
    d_rad = math.radians(float(new_deg) - cur_deg)
    xyz = coords_array(atoms)
    elems = [a[0] for a in atoms]
    axis = xyz[k] - xyz[j]
    if np.linalg.norm(axis) < 1e-9:
        return list(atoms)

    if mode == "atom_l":
        move_idxs = [l]
    else:
        frag_k, is_ring = downstream_fragment(len(atoms), bonds, j, k)
        if is_ring or l not in frag_k or i in frag_k:  # a ring, or not a plain chain: turn only the branch of l
            hub = k if (min(k, l), max(k, l)) in bonds or (max(k, l), min(k, l)) in bonds else j
            frag_l, _r2 = downstream_fragment(len(atoms), bonds, hub, l)
            move_idxs = sorted(frag_l - {i, j, k}) if l in frag_l and not frag_l & {i, j, k} else [l]
        else:
            frag_k.discard(k)
            move_idxs = sorted(frag_k) if frag_k else [l]

    test_xyz = xyz.copy()
    test_xyz[l:l + 1] = _rodrigues(xyz[l:l + 1], xyz[k], axis, d_rad)
    test_deg = measure_dihedral(atoms_from_array(elems, test_xyz), i, j, k, l)
    err_pos = abs(((test_deg - new_deg + 180.0) % 360.0) - 180.0)
    if err_pos > 1e-3:
        d_rad = -d_rad

    xyz[move_idxs] = _rodrigues(xyz[move_idxs], xyz[k], axis, d_rad)
    return atoms_from_array(elems, xyz)


# ======================================================================
# Atom Editing, Smart H Addition, and 3D Fragment / Substituent Library
# ======================================================================

def _open_direction(xyz: np.ndarray, anchor: int, neighbors: Sequence[int]) -> np.ndarray:
    """Compute the cleanest open 3D unit vector radiating away from existing neighbors."""
    p0 = xyz[anchor]
    if not neighbors:
        return np.array([1.0, 0.0, 0.0])
    vecs = []
    for nb in neighbors:
        v = xyz[nb] - p0
        nv = np.linalg.norm(v)
        if nv > 1e-9:
            vecs.append(v / nv)
    if not vecs:
        return np.array([1.0, 0.0, 0.0])
    if len(vecs) == 1:
        u = vecs[0]
        ref = np.array([0.0, 0.0, 1.0]) if abs(u[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        perp = np.cross(u, ref)
        perp /= max(1e-9, np.linalg.norm(perp))
        ang = math.radians(109.5)
        d = math.cos(ang) * u + math.sin(ang) * perp
        return d / np.linalg.norm(d)
    if len(vecs) == 2:
        s = vecs[0] + vecs[1]
        ns = np.linalg.norm(s)
        if ns > 1e-6:
            return -s / ns
        ref = np.array([0.0, 0.0, 1.0]) if abs(vecs[0][2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        p = np.cross(vecs[0], ref)
        return p / max(1e-9, np.linalg.norm(p))
    s = np.sum(vecs, axis=0)
    ns = np.linalg.norm(s)
    if ns > 1e-4:
        return -s / ns
    nrm = np.cross(vecs[0], vecs[1])
    nn = np.linalg.norm(nrm)
    if nn > 1e-6:
        return nrm / nn
    return np.array([0.0, 0.0, 1.0])


def add_bonded_atom(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    anchor_idx: int,
    element: str,
    bond_length: Optional[float] = None,
) -> List[AtomRow]:
    el = cap_elem(element)
    out = list(atoms)
    if not out or anchor_idx < 0 or anchor_idx >= len(out):
        out.append((el, 0.0, 0.0, 0.0))
        return out
    xyz = coords_array(out)
    adj = build_adjacency(len(out), bonds)
    direction = _open_direction(xyz, anchor_idx, adj[anchor_idx])
    bl = float(bond_length) if bond_length else (cov_radius(out[anchor_idx][0]) + cov_radius(el))
    pos = xyz[anchor_idx] + direction * bl
    out.append((el, float(pos[0]), float(pos[1]), float(pos[2])))
    return out


def _free_directions(atoms, bonds, idx: int, count: int, shape: int) -> List[np.ndarray]:
    from modules import mol_build  # it imports this file
    return mol_build._free_directions(list(atoms), list(bonds), idx, count, shape)


def add_hydrogens(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    bond_order: Optional[Dict[BondEdge, int]] = None,
    target_indices: Optional[Sequence[int]] = None,
) -> List[AtomRow]:
    """Complete open standard valences with geometrically placed hydrogens."""
    return add_hydrogens_with_bonds(atoms, bonds, bond_order, target_indices)[0]


def add_hydrogens_with_bonds(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    bond_order: Optional[Dict[BondEdge, int]] = None,
    target_indices: Optional[Sequence[int]] = None,
    counts: Optional[Dict[int, int]] = None,
) -> Tuple[List[AtomRow], List[BondEdge], Dict[BondEdge, int]]:
    """Like add_hydrogens, together with the bonds. ``counts`` overrides the usual valence for single atoms."""
    out = list(atoms)
    cur_bonds = list(bonds)
    bo = dict(bond_order or {})
    targets = list(target_indices) if target_indices else list(range(len(out)))

    for idx in targets:
        if idx < 0 or idx >= len(out):
            continue
        el = cap_elem(out[idx][0]).upper()
        val = DEFAULT_VALENCE.get(el)
        if not val or el == "H":
            continue
        adj = build_adjacency(len(out), cur_bonds)
        used = sum(bo.get((min(idx, nb), max(idx, nb)), 1) for nb in adj[idx])
        missing = max(0, val - used) if idx not in (counts or {}) else counts[idx]
        if not missing:
            continue
        # All hydrogens of one atom are placed together, so that no two of them share a direction
        near = [bo.get((min(idx, nb), max(idx, nb)), 1) for nb in adj[idx]]
        shape = 2 if max(near, default=1) >= 3 or near.count(2) > 1 else 3 if 2 in near else 4
        bl = cov_radius(el) + cov_radius("H")
        here = coords_array(out)[idx]
        for d in _free_directions(out, cur_bonds, idx, missing, shape):
            pos = here + d * bl
            new_i = len(out)
            out.append(("H", float(pos[0]), float(pos[1]), float(pos[2])))
            cur_bonds.append((idx, new_i))
            bo[(idx, new_i)] = 1
    return out, cur_bonds, bo


def remove_hydrogens(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    target_indices: Optional[Sequence[int]] = None,
) -> List[AtomRow]:
    if not target_indices:
        return [a for a in atoms if cap_elem(a[0]).upper() != "H"]
    tset = set(target_indices)
    adj = build_adjacency(len(atoms), bonds)
    drop: Set[int] = set()
    for i in tset:
        if 0 <= i < len(atoms):
            if cap_elem(atoms[i][0]).upper() == "H":
                drop.add(i)
            else:
                for nb in adj[i]:
                    if cap_elem(atoms[nb][0]).upper() == "H":
                        drop.add(nb)
    return [a for idx, a in enumerate(atoms) if idx not in drop]


# ---- 3D Substituent Fragment Library ----
# Every fragment is defined with atom 0 at the origin (0,0,0) and its attachment
# vector pointing along -X (so the fragment body extends along +X).

def _build_fragment_library() -> Dict[str, List[AtomRow]]:
    c_ch = 1.09
    c_cc = 1.53
    c_ar = 1.395
    c_ah = 1.085

    def _ring6(atoms_ring: Sequence[str], subs_h: Sequence[bool]) -> List[AtomRow]:
        pts: List[AtomRow] = []
        r = c_ar
        for k, el in enumerate(atoms_ring):
            ang = math.pi - k * math.pi / 3.0
            x = r + r * math.cos(ang)
            y = r * math.sin(ang)
            pts.append((el, x, y, 0.0))
        for k, add_h in enumerate(subs_h):
            if not add_h:
                continue
            ang = math.pi - k * math.pi / 3.0
            x = r + (r + c_ah) * math.cos(ang)
            y = (r + c_ah) * math.sin(ang)
            pts.append(("H", x, y, 0.0))
        return pts

    tet_a = math.radians(109.4712)
    tx = -math.cos(tet_a)
    tr = math.sin(tet_a)

    def _cx3(center: str, x_el: str, bl: float) -> List[AtomRow]:
        out: List[AtomRow] = [(center, 0.0, 0.0, 0.0)]
        for k in range(3):
            phi = k * 2.0 * math.pi / 3.0
            out.append((x_el, bl * tx, bl * tr * math.cos(phi), bl * tr * math.sin(phi)))
        return out

    frags: Dict[str, List[AtomRow]] = {}
    frags["Hydrogen (-H)"] = [("H", 0.0, 0.0, 0.0)]
    frags["Fluoro (-F)"] = [("F", 0.0, 0.0, 0.0)]
    frags["Chloro (-Cl)"] = [("Cl", 0.0, 0.0, 0.0)]
    frags["Bromo (-Br)"] = [("Br", 0.0, 0.0, 0.0)]
    frags["Iodo (-I)"] = [("I", 0.0, 0.0, 0.0)]

    frags["Methyl (-CH3)"] = _cx3("C", "H", c_ch)
    frags["Trifluoromethyl (-CF3)"] = _cx3("C", "F", 1.34)
    frags["Ethyl (-CH2CH3)"] = [
        ("C", 0.0, 0.0, 0.0),
        ("C", c_cc * tx, c_cc * tr, 0.0),
        ("H", c_ch * tx, c_ch * tr * math.cos(2 * math.pi / 3), c_ch * tr * math.sin(2 * math.pi / 3)),
        ("H", c_ch * tx, c_ch * tr * math.cos(4 * math.pi / 3), c_ch * tr * math.sin(4 * math.pi / 3)),
        ("H", c_cc * tx + c_ch, c_cc * tr, 0.0),
        ("H", c_cc * tx - c_ch * 0.33, c_cc * tr + c_ch * 0.47, c_ch * 0.82),
        ("H", c_cc * tx - c_ch * 0.33, c_cc * tr + c_ch * 0.47, -c_ch * 0.82),
    ]
    tbu: List[AtomRow] = [("C", 0.0, 0.0, 0.0)]
    for k in range(3):
        phi = k * 2.0 * math.pi / 3.0
        cx, cy, cz = c_cc * tx, c_cc * tr * math.cos(phi), c_cc * tr * math.sin(phi)
        tbu.append(("C", cx, cy, cz))
        u = np.array([cx, cy, cz])
        u /= np.linalg.norm(u)
        ref = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        e1 = np.cross(u, ref)
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(u, e1)
        for m in range(3):
            th = m * 2.0 * math.pi / 3.0
            hv = u * tx + tr * (math.cos(th) * e1 + math.sin(th) * e2)
            tbu.append(("H", cx + c_ch * hv[0], cy + c_ch * hv[1], cz + c_ch * hv[2]))
    frags["tert-Butyl (-tBu)"] = tbu

    frags["Hydroxyl (-OH)"] = [
        ("O", 0.0, 0.0, 0.0),
        ("H", 0.97 * math.cos(math.radians(72.0)), 0.97 * math.sin(math.radians(72.0)), 0.0),
    ]
    frags["Methoxy (-OMe)"] = [
        ("O", 0.0, 0.0, 0.0),
        ("C", 1.42 * 0.37, 1.42 * 0.93, 0.0),
        ("H", 1.42 * 0.37 + 1.09, 1.42 * 0.93, 0.0),
        ("H", 1.42 * 0.37 - 0.36, 1.42 * 0.93 + 0.51, 0.89),
        ("H", 1.42 * 0.37 - 0.36, 1.42 * 0.93 + 0.51, -0.89),
    ]
    frags["Amino (-NH2)"] = [
        ("N", 0.0, 0.0, 0.0),
        ("H", 1.01 * 0.35, 1.01 * 0.81, 1.01 * 0.47),
        ("H", 1.01 * 0.35, -1.01 * 0.81, 1.01 * 0.47),
    ]
    frags["Dimethylamino (-NMe2)"] = [
        ("N", 0.0, 0.0, 0.0),
        ("C", 1.45 * 0.45, 1.45 * 0.89, 0.0),
        ("C", 1.45 * 0.45, -1.45 * 0.89, 0.0),
        ("H", 1.45 * 0.45 + 1.09, 1.45 * 0.89, 0.0),
        ("H", 1.45 * 0.45 - 0.35, 1.45 * 0.89 + 0.55, 0.88),
        ("H", 1.45 * 0.45 - 0.35, 1.45 * 0.89 + 0.55, -0.88),
        ("H", 1.45 * 0.45 + 1.09, -1.45 * 0.89, 0.0),
        ("H", 1.45 * 0.45 - 0.35, -1.45 * 0.89 - 0.55, 0.88),
        ("H", 1.45 * 0.45 - 0.35, -1.45 * 0.89 - 0.55, -0.88),
    ]
    frags["Cyano (-CN)"] = [("C", 0.0, 0.0, 0.0), ("N", 1.16, 0.0, 0.0)]
    frags["Nitro (-NO2)"] = [
        ("N", 0.0, 0.0, 0.0),
        ("O", 1.22 * 0.50, 1.22 * 0.866, 0.0),
        ("O", 1.22 * 0.50, -1.22 * 0.866, 0.0),
    ]
    frags["Formyl (-CHO)"] = [
        ("C", 0.0, 0.0, 0.0),
        ("O", 1.22 * 0.50, 1.22 * 0.866, 0.0),
        ("H", 1.10 * 0.50, -1.10 * 0.866, 0.0),
    ]
    frags["Carboxyl (-COOH)"] = [
        ("C", 0.0, 0.0, 0.0),
        ("O", 1.22 * 0.50, 1.22 * 0.866, 0.0),
        ("O", 1.35 * 0.50, -1.35 * 0.866, 0.0),
        ("H", 1.35 * 0.50 + 0.97, -1.35 * 0.866, 0.0),
    ]
    frags["Vinyl (-CH=CH2)"] = [
        ("C", 0.0, 0.0, 0.0),
        ("H", 1.08 * 0.50, -1.08 * 0.866, 0.0),
        ("C", 1.34 * 0.50, 1.34 * 0.866, 0.0),
        ("H", 1.34 * 0.50 + 1.08, 1.34 * 0.866, 0.0),
        ("H", 1.34 * 0.50 - 0.54, 1.34 * 0.866 + 0.94, 0.0),
    ]
    frags["Ethynyl (-C≡CH)"] = [("C", 0.0, 0.0, 0.0), ("C", 1.20, 0.0, 0.0), ("H", 2.26, 0.0, 0.0)]
    frags["Phenyl (-Ph)"] = _ring6(["C", "C", "C", "C", "C", "C"], [False, True, True, True, True, True])
    frags["4-Pyridyl (-4-Py)"] = _ring6(["C", "C", "C", "N", "C", "C"], [False, True, True, False, True, True])
    frags["2-Pyridyl (-2-Py)"] = _ring6(["C", "N", "C", "C", "C", "C"], [False, False, True, True, True, True])
    frags["Carbonyl (-CO)"] = [("C", 0.0, 0.0, 0.0), ("O", 1.13, 0.0, 0.0)]
    frags["Phosphine (-PH2)"] = [
        ("P", 0.0, 0.0, 0.0),
        ("H", 1.42 * 0.30, 1.42 * 0.85, 1.42 * 0.43),
        ("H", 1.42 * 0.30, -1.42 * 0.85, 1.42 * 0.43),
    ]
    return frags


FRAGMENTS: Dict[str, List[AtomRow]] = _build_fragment_library()


def _build_starter_templates() -> Dict[str, List[AtomRow]]:
    c_ar = 1.395
    c_ah = 1.085
    benzene = []
    for k in range(6):
        a = k * math.pi / 3.0
        benzene.append(("C", c_ar * math.cos(a), c_ar * math.sin(a), 0.0))
    for k in range(6):
        a = k * math.pi / 3.0
        benzene.append(("H", (c_ar + c_ah) * math.cos(a), (c_ar + c_ah) * math.sin(a), 0.0))

    pyridine = list(benzene)
    pyridine[0] = ("N", pyridine[0][1], pyridine[0][2], 0.0)
    pyridine.pop(6)

    quinoline: List[AtomRow] = [
        ("C", 1.312, -1.319, 0.0), ("C", 2.499, -0.566, 0.0), ("C", 2.427, 0.856, 0.0),
        ("N", 1.274, 1.568, 0.0), ("C", 0.114, 0.856, 0.0), ("C", 0.078, -0.638, 0.0),
        ("C", -1.173, -1.284, 0.0), ("C", -2.372, -0.546, 0.0), ("C", -2.339, 0.877, 0.0),
        ("C", -1.107, 1.558, 0.0), ("H", 1.331, -2.402, 0.0), ("H", 3.467, -1.050, 0.0),
        ("H", 3.339, 1.441, 0.0), ("H", -1.202, -2.367, 0.0), ("H", -3.322, -1.062, 0.0),
        ("H", -3.265, 1.436, 0.0), ("H", -1.061, 2.639, 0.0),
    ]
    water: List[AtomRow] = [
        ("O", 0.0, 0.0, 0.0),
        ("H", 0.757, 0.586, 0.0),
        ("H", -0.757, 0.586, 0.0),
    ]
    methane: List[AtomRow] = [
        ("C", 0.0, 0.0, 0.0),
        ("H", 0.629, 0.629, 0.629), ("H", -0.629, -0.629, 0.629),
        ("H", -0.629, 0.629, -0.629), ("H", 0.629, -0.629, -0.629),
    ]
    return {
        "Benzene (C6H6)": benzene,
        "Pyridine (C5H5N)": pyridine,
        "Quinoline (C9H7N)": quinoline,
        "Methane (CH4)": methane,
        "Water (H2O)": water,
    }


TEMPLATES: Dict[str, List[AtomRow]] = _build_starter_templates()


def _orthonormal_frame(u: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    e1 = u / max(1e-12, float(np.linalg.norm(u)))
    ref = np.array([0.0, 0.0, 1.0]) if abs(e1[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e2 = np.cross(e1, ref)
    e2 /= max(1e-12, float(np.linalg.norm(e2)))
    e3 = np.cross(e1, e2)
    return e1, e2, e3


def attach_fragment(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    target_idx: int,
    frag_name: str,
    replace_terminal: bool = True,
) -> List[AtomRow]:
    """Attach or substitute a 3D fragment at ``target_idx``, automatically choosing
    the torsion orientation with minimum steric clash against the host molecule."""
    frag = FRAGMENTS.get(frag_name)
    if not frag:
        raise ValueError(f"Unknown fragment: {frag_name}")
    if not atoms:
        return list(frag)
    if target_idx < 0 or target_idx >= len(atoms):
        raise ValueError("Select an atom first.")

    xyz = coords_array(atoms)
    adj = build_adjacency(len(atoms), bonds)
    nbs = adj[target_idx]

    if replace_terminal and len(nbs) == 1:
        parent = nbs[0]
        direction = xyz[target_idx] - xyz[parent]
        if np.linalg.norm(direction) < 1e-6:
            direction = np.array([1.0, 0.0, 0.0])
        direction = direction / np.linalg.norm(direction)
        bl = cov_radius(atoms[parent][0]) + cov_radius(frag[0][0])
        anchor_pos = xyz[parent] + direction * bl
        base_atoms = [a for idx, a in enumerate(atoms) if idx != target_idx]
        host_xyz = coords_array(base_atoms)
    else:
        direction = _open_direction(xyz, target_idx, nbs)
        bl = cov_radius(atoms[target_idx][0]) + cov_radius(frag[0][0])
        anchor_pos = xyz[target_idx] + direction * bl
        base_atoms = list(atoms)
        host_xyz = xyz

    e1, e2, e3 = _orthonormal_frame(direction)
    frag_xyz = coords_array(frag)
    frag_els = [a[0] for a in frag]

    best_pts = None
    best_score = -1.0
    n_angles = 1 if len(frag) == 1 else 12
    for k in range(n_angles):
        ang = k * (2.0 * math.pi / n_angles)
        c, s = math.cos(ang), math.sin(ang)
        u2 = c * e2 + s * e3
        u3 = -s * e2 + c * e3
        pts = anchor_pos[None, :] + frag_xyz[:, 0:1] * e1[None, :] + frag_xyz[:, 1:2] * u2[None, :] + frag_xyz[:, 2:3] * u3[None, :]
        if len(host_xyz) == 0 or len(pts) <= 1:
            best_pts = pts
            break
        diff = pts[1:, None, :] - host_xyz[None, :, :]
        min_d = float(np.min(np.linalg.norm(diff, axis=2)))
        if min_d > best_score:
            best_score = min_d
            best_pts = pts

    assert best_pts is not None
    return base_atoms + atoms_from_array(frag_els, best_pts)


# ======================================================================
# Rigid-Body & Stereochemistry Transforms
# ======================================================================

def center_molecule(atoms: Sequence[AtomRow]) -> List[AtomRow]:
    if not atoms:
        return []
    xyz = coords_array(atoms)
    xyz -= xyz.mean(axis=0, keepdims=True)
    return atoms_from_array([a[0] for a in atoms], xyz)


def align_to_principal_axes(atoms: Sequence[AtomRow], selected: Optional[Sequence[int]] = None) -> List[AtomRow]:
    """Align 2 atoms along X, 3 atoms to XY plane, or whole molecule to principal inertia axes."""
    if len(atoms) < 2:
        return list(atoms)
    xyz = coords_array(atoms)
    elems = [a[0] for a in atoms]
    sel = list(selected or [])

    if len(sel) >= 2:
        p0, p1 = xyz[sel[0]], xyz[sel[1]]
        e1 = p1 - p0
        if np.linalg.norm(e1) > 1e-8:
            e1 /= np.linalg.norm(e1)
            if len(sel) >= 3:
                v2 = xyz[sel[2]] - p0
                e3 = np.cross(e1, v2)
                if np.linalg.norm(e3) > 1e-8:
                    e3 /= np.linalg.norm(e3)
                    e2 = np.cross(e3, e1)
                else:
                    e1, e2, e3 = _orthonormal_frame(e1)
            else:
                e1, e2, e3 = _orthonormal_frame(e1)
            R = np.vstack([e1, e2, e3])
            xyz = (xyz - p0) @ R.T
            return atoms_from_array(elems, xyz)

    masses = np.array([atomic_mass(e) for e in elems], dtype=float)
    com = np.average(xyz, axis=0, weights=masses)
    rel = xyz - com
    cov = (rel.T * masses) @ rel
    evals, evecs = np.linalg.eigh(cov)
    order = np.argsort(evals)[::-1]
    R = evecs[:, order].T
    if np.linalg.det(R) < 0:
        R[2] = -R[2]
    xyz_new = rel @ R.T
    return atoms_from_array(elems, xyz_new)


def mirror_atoms(atoms: Sequence[AtomRow], plane: str = "xy") -> List[AtomRow]:
    xyz = coords_array(atoms)
    axis = {"xy": 2, "xz": 1, "yz": 0}.get(plane.lower(), 2)
    xyz[:, axis] = -xyz[:, axis]
    return atoms_from_array([a[0] for a in atoms], xyz)


def translate_atoms(atoms: Sequence[AtomRow], indices: Sequence[int], dx: float, dy: float, dz: float) -> List[AtomRow]:
    xyz = coords_array(atoms)
    idxs = list(indices) if indices else list(range(len(atoms)))
    xyz[idxs] += np.array([dx, dy, dz], dtype=float)
    return atoms_from_array([a[0] for a in atoms], xyz)


def rotate_atoms(atoms: Sequence[AtomRow], indices: Sequence[int], axis_name: str, angle_deg: float) -> List[AtomRow]:
    xyz = coords_array(atoms)
    idxs = list(indices) if indices else list(range(len(atoms)))
    if not idxs:
        return list(atoms)
    origin = xyz[idxs].mean(axis=0)
    axis = {"x": np.array([1.0, 0.0, 0.0]), "y": np.array([0.0, 1.0, 0.0]), "z": np.array([0.0, 0.0, 1.0])}.get(
        axis_name.lower(), np.array([0.0, 0.0, 1.0])
    )
    xyz[idxs] = _rodrigues(xyz[idxs], origin, axis, math.radians(angle_deg))
    return atoms_from_array([a[0] for a in atoms], xyz)


def rotate_atoms_around_axis(
    atoms: Sequence[AtomRow],
    indices: Sequence[int],
    origin: Sequence[float],
    axis: Sequence[float],
    angle_rad: float,
) -> List[AtomRow]:
    """Rotate selected atom indices around an arbitrary 3D origin and axis (radians)."""
    idxs = [int(i) for i in indices if 0 <= int(i) < len(atoms)]
    if not idxs:
        return list(atoms)
    ax = np.asarray(axis, dtype=float)
    if float(np.linalg.norm(ax)) < 1e-12 or abs(float(angle_rad)) < 1e-12:
        return list(atoms)
    orig = np.asarray(origin, dtype=float)
    xyz = coords_array(atoms)
    xyz[idxs] = _rodrigues(xyz[idxs], orig, ax, float(angle_rad))
    return atoms_from_array([a[0] for a in atoms], xyz)


def invert_stereocenter(atoms: Sequence[AtomRow], bonds: Sequence[BondEdge], center_idx: int) -> List[AtomRow]:
    """Invert a tetrahedral stereocenter by reflecting its two smallest acyclic substituents."""
    adj = build_adjacency(len(atoms), bonds)
    nbs = adj[center_idx]
    if len(nbs) < 3:
        raise ValueError("Select a center atom with at least 3 bonded neighbors to invert.")
    frags = []
    for nb in nbs:
        fset, is_ring = downstream_fragment(len(atoms), bonds, center_idx, nb)
        if not is_ring:
            frags.append((len(fset), nb, sorted(fset)))
    if len(frags) < 2:
        raise ValueError("Cannot invert: need at least 2 non-ring substituents on the selected center.")
    frags.sort(key=lambda t: t[0])
    _, nb1, f1 = frags[0]
    _, nb2, f2 = frags[1]

    xyz = coords_array(atoms)
    p0 = xyz[center_idx]
    v1 = xyz[nb1] - p0
    v2 = xyz[nb2] - p0
    u1 = v1 / max(1e-9, np.linalg.norm(v1))
    u2 = v2 / max(1e-9, np.linalg.norm(v2))
    n_vec = u1 - u2
    nn = np.linalg.norm(n_vec)
    if nn < 1e-6:
        raise ValueError("Substituents are collinear; cannot invert.")
    n_vec /= nn
    for idx in f1 + f2:
        rel = xyz[idx] - p0
        xyz[idx] = p0 + rel - 2.0 * float(np.dot(rel, n_vec)) * n_vec
    return atoms_from_array([a[0] for a in atoms], xyz)


# ======================================================================
# Symmetry Detection, Symmetrization & Controlled Symmetry Breaking
# ======================================================================

def _symmetry_rms(elems: Sequence[str], xyz: np.ndarray, op_mat: np.ndarray) -> Tuple[float, List[int]]:
    """Return (max_pair_error_ang, mapping) for orthogonal symmetry operation ``op_mat``."""
    transformed = xyz @ op_mat.T
    n = len(elems)
    used = [False] * n
    mapping = [-1] * n
    max_err = 0.0
    for i in range(n):
        best_j = -1
        best_d = 1e9
        for j in range(n):
            if used[j] or elems[j] != elems[i]:
                continue
            d = float(np.linalg.norm(transformed[i] - xyz[j]))
            if d < best_d:
                best_d = d
                best_j = j
        if best_j < 0:
            return 1e9, mapping
        used[best_j] = True
        mapping[i] = best_j
        if best_d > max_err:
            max_err = best_d
    return max_err, mapping


def _build_sym_ops() -> Dict[str, np.ndarray]:
    ops = {
        "i": -np.eye(3),
        "sigma_xy": np.diag([1.0, 1.0, -1.0]),
        "sigma_xz": np.diag([1.0, -1.0, 1.0]),
        "sigma_yz": np.diag([-1.0, 1.0, 1.0]),
        "C2_x": np.diag([1.0, -1.0, -1.0]),
        "C2_y": np.diag([-1.0, 1.0, -1.0]),
        "C2_z": np.diag([-1.0, -1.0, 1.0]),
    }
    for n_fold in (3, 4, 6):
        th = 2.0 * math.pi / n_fold
        c, s = math.cos(th), math.sin(th)
        ops[f"C{n_fold}_z"] = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    return ops


def detect_point_group(atoms: Sequence[AtomRow], tol: float = 0.15) -> dict:
    """Detect approximate point group using principal-axes symmetry elements."""
    if len(atoms) < 2:
        return {"point_group": "C1", "error": 0.0, "elements": [], "element_errors": {}}
    aligned = align_to_principal_axes(atoms)
    elems = [cap_elem(a[0]) for a in aligned]
    xyz = coords_array(aligned)
    ops = _build_sym_ops()

    found: Dict[str, float] = {}
    for name, mat in ops.items():
        err, _ = _symmetry_rms(elems, xyz, mat)
        if err <= tol:
            found[name] = err

    has_i = "i" in found
    sigmas = [k for k in ("sigma_xy", "sigma_xz", "sigma_yz") if k in found]
    c2s = [k for k in ("C2_x", "C2_y", "C2_z") if k in found]
    has_c6 = "C6_z" in found
    has_c4 = "C4_z" in found
    has_c3 = "C3_z" in found

    if has_c6 and "sigma_xy" in found and (len(c2s) >= 2 or has_i):
        pg = "D6h"
    elif has_c4 and "sigma_xy" in found and (len(c2s) >= 2 or has_i):
        pg = "D4h"
    elif has_c3 and "sigma_xy" in found and len(c2s) >= 1:
        pg = "D3h"
    elif has_c3 and len(sigmas) >= 1:
        pg = "C3v"
    elif len(c2s) == 3 and len(sigmas) == 3 and has_i:
        pg = "D2h"
    elif len(c2s) == 3:
        pg = "D2"
    elif len(c2s) >= 1 and len(sigmas) >= 2:
        pg = "C2v"
    elif len(c2s) >= 1 and has_i and len(sigmas) >= 1:
        pg = "C2h"
    elif len(c2s) >= 1:
        pg = "C2"
    elif len(sigmas) >= 1:
        pg = "Cs"
    elif has_i:
        pg = "Ci"
    else:
        pg = "C1"

    max_e = max(found.values()) if found else 0.0
    return {"point_group": pg, "error": max_e, "elements": sorted(found.keys()), "element_errors": found}


def symmetrize_molecule(atoms: Sequence[AtomRow], tol: float = 0.25) -> Tuple[List[AtomRow], str]:
    """Snap coordinates onto exact detected symmetry elements in the principal-axes frame."""
    aligned = align_to_principal_axes(atoms)
    elems = [cap_elem(a[0]) for a in aligned]
    xyz = coords_array(aligned)
    info = detect_point_group(aligned, tol=tol)
    pg = info["point_group"]
    if pg == "C1":
        return aligned, "C1"

    op_mats = _build_sym_ops()
    # Include inverse rotations for C3/C4/C6 so Reynolds projection is exact
    active_mats: List[np.ndarray] = [np.eye(3)]
    for k in info["elements"]:
        mat = op_mats.get(k)
        if mat is not None:
            active_mats.append(mat)
            if k in ("C3_z", "C4_z", "C6_z"):
                active_mats.append(mat.T)

    for _ in range(5):
        acc = np.zeros_like(xyz)
        count = 0
        for mat in active_mats:
            err, mp = _symmetry_rms(elems, xyz, mat)
            if err <= tol * 1.5 and all(m >= 0 for m in mp):
                # Since mat @ xyz[i] ~ xyz[mp[i]], we have mat.T @ xyz[mp[i]] ~ xyz[i]
                mapped = xyz[mp] @ mat
                acc += mapped
                count += 1
        if count > 0:
            xyz = acc / count

    return atoms_from_array(elems, xyz), pg


def break_symmetry(
    atoms: Sequence[AtomRow],
    amount_ang: float = 0.12,
    mode: str = "out_of_plane",
) -> List[AtomRow]:
    """Deterministically perturb coordinates to break symmetry (e.g. Cs -> C1 for saddle points)."""
    if not atoms:
        return []
    aligned = align_to_principal_axes(atoms)
    xyz = coords_array(aligned)
    elems = [a[0] for a in aligned]
    amp = max(0.01, float(amount_ang))
    rng = np.random.default_rng(42)

    if mode == "out_of_plane":
        n = len(atoms)
        angles = np.linspace(0.3, 2.0 * math.pi * 1.37, n)
        dz = amp * np.sin(angles)
        dz -= dz.mean()
        xyz[:, 2] += dz
    else:
        pert = rng.uniform(-1.0, 1.0, size=xyz.shape)
        pert -= pert.mean(axis=0, keepdims=True)
        norms = np.linalg.norm(pert, axis=1)
        scale = amp / max(1e-9, float(np.max(norms)))
        xyz += pert * scale
    return atoms_from_array(elems, xyz)


# ======================================================================
# Fast Built-in Geometry Cleanup (Pure NumPy/SciPy L-BFGS)
# ======================================================================

def _is_metal(elem: str) -> bool:
    return elem.upper() not in DEFAULT_VALENCE


def small_rings(adj: Sequence[Sequence[int]], largest: int = 6) -> List[Tuple[int, ...]]:
    """Rings of 3 to ``largest`` atoms without a shortcut, each once, in the order around the ring."""
    found: Dict[frozenset, Tuple[int, ...]] = {}
    near = [set(a) for a in adj]
    for start in range(len(adj)):
        stack = [(start,)]
        while stack:
            path = stack.pop()
            for nb in adj[path[-1]]:
                if nb == start and len(path) >= 3:
                    chords = sum(1 for a in path for b in path if a < b and b in near[a])
                    if chords == len(path):
                        found.setdefault(frozenset(path), path)
                elif nb > start and nb not in path and len(path) < largest:
                    stack.append(path + (nb,))
    return list(found.values())


# Usual lengths in aromatic rings (Å); other pairs get 0.92 of a single bond
_AROMATIC_LENGTH = {
    frozenset(("C",)): 1.395, frozenset(("C", "N")): 1.35, frozenset(("C", "O")): 1.37,
    frozenset(("C", "S")): 1.71, frozenset(("N",)): 1.33, frozenset(("N", "O")): 1.39,
}


def aromatic_rings(
    atoms: Sequence[AtomRow],
    adj: Sequence[Sequence[int]],
    bond_order: Optional[Dict[BondEdge, int]] = None,
) -> List[Tuple[int, ...]]:
    """Aromatic 5- and 6-membered rings, from the drawn double bonds or from the shape.

    Structures read from coordinates often have no double bonds in their rings, so a flat ring
    with bond lengths between those of single and double bonds counts as well.
    """
    bo = bond_order or {}
    elems = [cap_elem(a[0]) for a in atoms]
    organic = [[j for j in nbs if not _is_metal(elems[j])] for nbs in adj]
    rings = [r for r in small_rings(organic) if len(r) >= 5
             and all(elems[i] in ("C", "N", "O", "S", "B", "P") and len(organic[i]) <= 3 for i in r)]
    xyz = coords_array(atoms)
    shaped: List[Tuple[int, ...]] = []
    drawn = []
    for r in rings:
        pts = xyz[list(r)]
        flat = float(np.linalg.svd(pts - pts.mean(axis=0))[1][-1]) < 0.12 * math.sqrt(len(r))
        lengths_ok = True
        for a, b in zip(r, r[1:] + r[:1]):
            usual = _AROMATIC_LENGTH.get(frozenset((elems[a], elems[b])), 0.92 * (cov_radius(elems[a]) + cov_radius(elems[b])))
            lengths_ok = lengths_ok and abs(float(np.linalg.norm(xyz[a] - xyz[b])) - usual) < 0.055
        (shaped if flat and lengths_ok else drawn).append(r)
    # Drawn double bonds: every ring atom has one inside the ring system, or gives a lone pair
    while True:
        system = {i for r in shaped + drawn for i in r}
        good = []
        for r in drawn:
            without = [i for i in r if not any(bo.get((min(i, j), max(i, j)), 1) == 2 and j in system for j in organic[i])]
            pair = len(r) == 5 and len(without) == 1 and elems[without[0]] in ("N", "O", "S")
            if not without or pair:
                good.append(r)
        if len(good) == len(drawn):
            return shaped + good
        drawn = good


def quick_forcefield_cleanup(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    bond_order: Optional[Dict[BondEdge, int]] = None,
    max_iter: int = 120,
    new_structure: bool = False,
) -> Tuple[List[AtomRow], float]:
    """Fast built-in spring + angle + steric-repulsion cleanup (<0.2s, no external binaries).

    ``new_structure`` also pulls aromatic rings and double bonds with their neighbours into one plane and keeps
    atoms without a bond farther apart. An existing structure may be twisted or crowded on purpose.
    """
    from scipy.optimize import minimize

    n = len(atoms)
    if n < 2:
        return list(atoms), 0.0
    xyz0 = coords_array(atoms)
    elems = [cap_elem(a[0]) for a in atoms]
    radii = np.array([cov_radius(e) for e in elems], dtype=float)
    bo = bond_order or {}
    adj = build_adjacency(n, bonds)

    def order_of(i: int, j: int) -> int:
        return bo.get((min(i, j), max(i, j)), 1)

    metal = [_is_metal(e) for e in elems]
    organic = [[j for j in nbs if not metal[j]] for nbs in adj]
    aromatic = aromatic_rings(atoms, adj, bo)
    in_ring: Dict[BondEdge, int] = {}
    for ring in aromatic:
        for a, b in zip(ring, ring[1:] + ring[:1]):
            in_ring[(min(a, b), max(a, b))] = len(ring)
    flat_atoms = {i for ring in aromatic for i in ring}
    sp2 = [i in flat_atoms or any(order_of(i, j) == 2 for j in organic[i]) for i in range(n)]
    # Carbon between a metal and one O, N or S: carbonyl, cyanide, isocyanide end
    linear = [elems[i] == "C" and len(adj[i]) == 2 and len(organic[i]) == 1
              and elems[organic[i][0]] in ("O", "N", "S")
              and (order_of(i, organic[i][0]) >= 2 or measure_distance(atoms, i, organic[i][0]) < 1.32) for i in range(n)]

    nitro = [elems[i] == "N" and len(adj[i]) == 3
             and sum(1 for j in organic[i] if elems[j] == "O" and len(adj[j]) == 1) == 2 for i in range(n)]

    bond_pairs: List[Tuple[int, int, float]] = []
    bond_set: Set[BondEdge] = set()
    for i, j in bonds:
        e = (min(i, j), max(i, j))
        bond_set.add(e)
        r0 = radii[i] + radii[j]
        order = bo.get(e, 1)
        pair = {elems[i], elems[j]}
        if metal[i] or metal[j]:
            # Bonds to a metal differ too much for one rule, so a sensible length is kept
            now = float(np.linalg.norm(xyz0[i] - xyz0[j]))
            low, high = (r0 - 0.42, r0 - 0.12) if linear[i] or linear[j] else (0.78 * r0, 1.12 * r0)
            usual = r0 - 0.26 if linear[i] or linear[j] else r0
            r0 = now if low <= now <= high else usual
        elif e in in_ring:
            r0 = _AROMATIC_LENGTH.get(frozenset(pair), 0.92 * r0)
        elif (linear[i] or linear[j]) and pair == {"C", "O"}:
            r0 = 1.14
        elif (linear[i] or linear[j]) and pair == {"C", "N"}:
            r0 = 1.16
        elif pair == {"N", "O"} and nitro[i if elems[i] == "N" else j]:
            r0 = 1.23
        elif order == 2:
            r0 *= 0.88
        elif order >= 3:
            r0 *= 0.79
        elif pair == {"C"} and sp2[i] and sp2[j]:
            r0 = 1.48
        elif pair in ({"C", "O"}, {"C", "N"}) and sp2[i] != sp2[j] and sp2[i if elems[i] == "C" else j]:
            r0 *= 0.95
        bond_pairs.append((i, j, float(r0)))

    # Angle inside the smallest ring that holds both bonds
    ring_angle: Dict[Tuple[int, int, int], float] = {}
    for ring in sorted(small_rings(organic), key=len, reverse=True):
        size = len(ring)
        for k in range(size):
            u, j, v = ring[k - 1], ring[k], ring[(k + 1) % size]
            if size <= 4:
                inside = 60.0 if size == 3 else 90.0
            elif size == 5:
                inside = 108.0 if sp2[j] else 105.0
            else:
                continue
            ring_angle[(min(u, v), j, max(u, v))] = inside
    five = {j: inside for (_u, j, _v), inside in ring_angle.items() if inside == 108.0}

    triplets: List[Tuple[int, int, int, float]] = []
    pair_13: Set[BondEdge] = set()
    for j in range(n):
        nbs = adj[j]
        if len(nbs) < 2:
            continue
        near = organic[j]
        deg = len(near)
        orders = [order_of(j, nb) for nb in near]
        if deg == 2:
            straight = max(orders) >= 3 or orders.count(2) == 2
            ideal = 180.0 if straight else (120.0 if sp2[j] else 109.5)
        elif deg == 3:
            flat = sp2[j] or elems[j] in ("C", "B")
            if nitro[j]:
                flat = True
            elif not flat and elems[j] == "N":
                flat = sum(measure_angle(atoms, near[a], j, near[b]) for a, b in ((0, 1), (1, 2), (0, 2))) > 350.0
            ideal = 120.0 if flat else 109.5
        else:
            ideal = 109.5
        for a in range(len(nbs)):
            for b in range(a + 1, len(nbs)):
                u, v = nbs[a], nbs[b]
                key = (min(u, v), j, max(u, v))
                if metal[j] or metal[u] or metal[v]:
                    # The shape around a metal is kept as it is
                    angle = 180.0 if linear[j] else measure_angle(atoms, u, j, v)
                elif key in ring_angle:
                    angle = ring_angle[key]
                elif deg == 3 and j in five:
                    angle = (360.0 - five[j]) / 2.0
                else:
                    angle = ideal
                triplets.append((u, j, v, math.cos(math.radians(angle))))
                pair_13.add((min(u, v), max(u, v)))

    nb_i, nb_j, nb_cut = [], [], []
    for i in range(n):
        for j in range(i + 1, n):
            if (i, j) in bond_set or (i, j) in pair_13:
                continue
            nb_i.append(i)
            nb_j.append(j)
            cut = 1.15 * (radii[i] + radii[j])
            if new_structure and not (metal[i] or metal[j]):
                cut = max(cut, (2.5, 2.25, 2.0)[(elems[i] == "H") + (elems[j] == "H")])
            nb_cut.append(cut)
    nb_i_arr = np.array(nb_i, dtype=int)
    nb_j_arr = np.array(nb_j, dtype=int)
    nb_cut_arr = np.array(nb_cut, dtype=float)

    planes: List[List[int]] = []
    if new_structure:
        planes = [sorted({*ring, *(k for i in ring for k in organic[i])}) for ring in aromatic]
        planes += [sorted({i, j, *organic[i], *organic[j]}) for i, j in bond_set
                   if (i, j) not in in_ring and order_of(i, j) == 2 and len(adj[i]) == 3 and len(adj[j]) == 3]
    b_i = np.array([p[0] for p in bond_pairs], dtype=int)
    b_j = np.array([p[1] for p in bond_pairs], dtype=int)
    b_r = np.array([p[2] for p in bond_pairs], dtype=float)
    t_i = np.array([p[0] for p in triplets], dtype=int)
    t_j = np.array([p[1] for p in triplets], dtype=int)
    t_k = np.array([p[2] for p in triplets], dtype=int)
    t_c = np.array([p[3] for p in triplets], dtype=float)

    def energy_and_grad(x_flat: np.ndarray) -> Tuple[float, np.ndarray]:
        X = x_flat.reshape((n, 3))
        E = 0.0
        G = np.zeros_like(X)

        k_bond = 240.0
        d = X[b_j] - X[b_i]
        r = np.linalg.norm(d, axis=1) + 1e-9
        dr = r - b_r
        E += 0.5 * k_bond * float(np.sum(dr * dr))
        f = (k_bond * dr / r)[:, None] * d
        np.add.at(G, b_j, f)
        np.add.at(G, b_i, -f)

        if len(t_i) > 0:
            k_ang = 35.0
            v1 = X[t_i] - X[t_j]
            v2 = X[t_k] - X[t_j]
            r1 = np.linalg.norm(v1, axis=1)[:, None] + 1e-9
            r2 = np.linalg.norm(v2, axis=1)[:, None] + 1e-9
            u1 = v1 / r1
            u2 = v2 / r2
            c = np.sum(u1 * u2, axis=1)
            dc = c - t_c
            E += 0.5 * k_ang * float(np.sum(dc * dc))
            g1 = (k_ang * dc)[:, None] / r1 * (u2 - c[:, None] * u1)
            g2 = (k_ang * dc)[:, None] / r2 * (u1 - c[:, None] * u2)
            np.add.at(G, t_i, g1)
            np.add.at(G, t_k, g2)
            np.add.at(G, t_j, -(g1 + g2))

        for group in planes:
            part = X[group] - X[group].mean(axis=0)
            normal = np.linalg.eigh(part.T @ part)[1][:, 0]
            off = part @ normal
            E += 0.5 * 30.0 * float(off @ off)
            G[group] += 30.0 * off[:, None] * normal

        if len(nb_i_arr) > 0:
            diff = X[nb_j_arr] - X[nb_i_arr]
            dists = np.linalg.norm(diff, axis=1) + 1e-9
            mask = dists < nb_cut_arr
            if np.any(mask):
                dr = nb_cut_arr[mask] - dists[mask]
                k_rep = 140.0
                E += float(0.5 * k_rep * np.sum(dr * dr))
                coef = -(k_rep * dr / dists[mask])[:, None] * diff[mask]
                np.add.at(G, nb_j_arr[mask], coef)
                np.add.at(G, nb_i_arr[mask], -coef)

        E += 0.02 * float(np.sum((X - xyz0) ** 2))
        G += 0.04 * (X - xyz0)
        return E, G.ravel()

    res = minimize(energy_and_grad, xyz0.ravel(), method="L-BFGS-B", jac=True, options={"maxiter": max_iter})
    xyz_opt = res.x.reshape((n, 3))
    rmsd = float(np.sqrt(np.mean(np.sum((xyz_opt - xyz0) ** 2, axis=1))))
    return atoms_from_array(elems, xyz_opt), rmsd


# ======================================================================
# Structure Diff / Overlay (Kabsch Alignment) & TS Interpolator
# ======================================================================

def kabsch_align_and_diff(
    atoms_a: Sequence[AtomRow],
    atoms_b: Sequence[AtomRow],
    bonds_a: Optional[Sequence[BondEdge]] = None,
) -> dict:
    """Align structure B onto A via Kabsch SVD and compute RMSD & internal-coord diffs."""
    if len(atoms_a) != len(atoms_b) or not atoms_a:
        raise ValueError(
            f"Both structures must have the same number of atoms to align/compare "
            f"(A has {len(atoms_a)}, B has {len(atoms_b)})."
        )
    el_a = [cap_elem(a[0]) for a in atoms_a]
    el_b = [cap_elem(b[0]) for b in atoms_b]
    P = coords_array(atoms_a)
    Q = coords_array(atoms_b)

    heavy = [i for i, e in enumerate(el_a) if e.upper() != "H"]
    fit_idx = heavy if len(heavy) >= 3 else list(range(len(el_a)))

    p_mean = P[fit_idx].mean(axis=0)
    q_mean = Q[fit_idx].mean(axis=0)
    P0 = P[fit_idx] - p_mean
    Q0 = Q[fit_idx] - q_mean

    H = Q0.T @ P0
    U, _S, Vt = np.linalg.svd(H)
    d = np.linalg.det(Vt.T @ U.T)
    D = np.diag([1.0, 1.0, -1.0 if d < 0 else 1.0])
    R = Vt.T @ D @ U.T
    Q_aligned = (Q - q_mean) @ R.T + p_mean

    shifts = np.linalg.norm(Q_aligned - P, axis=1)
    rmsd_all = float(np.sqrt(np.mean(shifts ** 2)))
    rmsd_heavy = float(np.sqrt(np.mean(shifts[heavy] ** 2))) if heavy else rmsd_all
    max_i = int(np.argmax(shifts))

    if bonds_a is None:
        bonds_a, _ = infer_bonds(atoms_a)
    aligned_b = atoms_from_array(el_b, Q_aligned)

    bond_diffs: List[Tuple[str, float, float, float]] = []
    for i, j in bonds_a:
        d1 = measure_distance(atoms_a, i, j)
        d2 = measure_distance(aligned_b, i, j)
        bond_diffs.append((f"{el_a[i]}{i + 1}-{el_a[j]}{j + 1}", d1, d2, d2 - d1))
    bond_diffs.sort(key=lambda t: abs(t[3]), reverse=True)

    return {
        "aligned_b": aligned_b,
        "rmsd_all": rmsd_all,
        "rmsd_heavy": rmsd_heavy,
        "max_shift_atom": (max_i, el_a[max_i], float(shifts[max_i])),
        "per_atom_shifts": shifts.tolist(),
        "bond_diffs": bond_diffs,
        "elements_match": (el_a == el_b),
    }


def interpolate_geometries(
    atoms_a: Sequence[AtomRow],
    atoms_b: Sequence[AtomRow],
    t: float,
    *,
    cleanup: bool = False,
) -> List[AtomRow]:
    """Kabsch-aligned interpolation between A (t=0) and B (t=1) for TS guesses."""
    t = max(0.0, min(1.0, float(t)))
    diff = kabsch_align_and_diff(atoms_a, atoms_b)
    P = coords_array(atoms_a)
    Q = coords_array(diff["aligned_b"])
    X = (1.0 - t) * P + t * Q
    out = atoms_from_array([a[0] for a in atoms_a], X)
    if cleanup and 0.05 < t < 0.95:
        b, bo = infer_bonds(out)
        out, _ = quick_forcefield_cleanup(out, b, bo, max_iter=30)
    return out


# ======================================================================
# Batch R-Group Substituent Generator
# ======================================================================

def generate_rgroup_variants(
    atoms: Sequence[AtomRow],
    bonds: Sequence[BondEdge],
    target_idx: int,
    frag_names: Sequence[str],
    *,
    quick_clean: bool = True,
) -> List[Tuple[str, List[AtomRow]]]:
    """Generate a list of (slug_name, atoms) variants substituting each fragment at target_idx."""
    variants: List[Tuple[str, List[AtomRow]]] = []
    for fname in frag_names:
        if fname not in FRAGMENTS:
            continue
        mod = attach_fragment(atoms, bonds, target_idx, fname, replace_terminal=True)
        if quick_clean:
            b2, bo2 = infer_bonds(mod)
            mod, _ = quick_forcefield_cleanup(mod, b2, bo2, max_iter=80)
        slug = re.sub(r"[^A-Za-z0-9]+", "_", fname.split("(")[0].strip()).strip("_").lower() or "var"
        variants.append((slug, mod))
    return variants
