"""ChemDraw-class 2D skeletal converter, CDXML/SVG/PNG exporter, PowerPoint clipboard, and Slide compositor.

Provides:
- Zero-dependency XYZ / ORCA -> ACS 1996 / JACS 2D skeletal conversion (works on organic
  molecules, transition states with dashed bonds, and organometallic complexes).
- Optional RDKit (rdDetermineBonds + CoordGen) flat 2D organic layout when installed.
- Native ACS Document 1996 .cdxml exporter (editable in ChemDraw & ReShiki).
- True vector .svg and supersampled 600 DPI .png/.tif renderers with label-halo bond trimming.
- Cross-platform PowerPoint image Copy/Paste (macOS, Windows, Linux) + ReShiki bridge.
- PowerPoint-style 2D Slide Composer (combine pasted PPT figures, 2D ChemDraw, 3D renders,
  reaction arrows, and annotations on a 16:9 / 4:3 slide canvas).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import webbrowser
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from modules.cylview_bridge import _format_element_symbol, rotation_matrix_from_acv
from modules.publication_renderer import (
    COVALENT_RADII,
    CYLVIEW_ELEMENT_COLORS,
    METALS,
    PublicationScene,
    _load_font,
    detect_bonds,
    detect_noncovalent_contacts,
)
from modules.software_manager import SoftwareManager

try:
    from PIL import ImageGrab
except Exception:
    ImageGrab = None


SUBSCRIPT_DIGITS = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")

CHEMDRAW_PRESETS: dict[str, dict] = {
    "acs_1996": {
        "label": "ACS 1996 / JACS (B&W)",
        "bg": "#ffffff",
        "fg": "#0f172a",
        "bond_color": "#0f172a",
        "ts_color": "#1d4ed8",
        "nci_color": "#7c3aed",
        "color_heteroatoms": False,
        "line_width_pt": 1.6,
        "font_pt": 11.0,
    },
    "acs_color": {
        "label": "ACS Color Heteroatoms",
        "bg": "#ffffff",
        "fg": "#0f172a",
        "bond_color": "#0f172a",
        "ts_color": "#dc2626",
        "nci_color": "#7c3aed",
        "color_heteroatoms": True,
        "line_width_pt": 1.65,
        "font_pt": 11.0,
    },
    "rsc_clean": {
        "label": "RSC Clean",
        "bg": "#ffffff",
        "fg": "#111827",
        "bond_color": "#1f2937",
        "ts_color": "#0284c7",
        "nci_color": "#6d28d9",
        "color_heteroatoms": True,
        "line_width_pt": 1.45,
        "font_pt": 10.5,
    },
    "dark_slide": {
        "label": "Dark Slide",
        "bg": "#0f172a",
        "fg": "#f8fafc",
        "bond_color": "#e2e8f0",
        "ts_color": "#38bdf8",
        "nci_color": "#c084fc",
        "color_heteroatoms": True,
        "line_width_pt": 1.75,
        "font_pt": 11.5,
    },
}

_DARK_TEXT_ELEMENTS: dict[str, str] = {
    "N": "#1d4ed8",
    "O": "#dc2626",
    "S": "#b45309",
    "P": "#c2410c",
    "F": "#15803d",
    "CL": "#15803d",
    "BR": "#991b1b",
    "I": "#7e22ce",
    "PD": "#0e7490",
    "NI": "#15803d",
    "FE": "#b45309",
    "CU": "#b45309",
    "RU": "#0f766e",
    "RH": "#0f766e",
    "IR": "#1d4ed8",
    "PT": "#334155",
    "AU": "#a16207",
    "NA": "#6d28d9",
    "K": "#6d28d9",
    "LI": "#6d28d9",
}

ATOMIC_NUMBERS: dict[str, int] = {
    "H": 1, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9, "NA": 11, "MG": 12,
    "SI": 14, "P": 15, "S": 16, "CL": 17, "K": 19, "CA": 20, "TI": 22,
    "V": 23, "CR": 24, "MN": 25, "FE": 26, "CO": 27, "NI": 28, "CU": 29,
    "ZN": 30, "BR": 35, "RU": 44, "RH": 45, "PD": 46, "AG": 47, "I": 53,
    "IR": 77, "PT": 78, "AU": 79,
}


def has_rdkit_available() -> bool:
    try:
        import rdkit  # noqa: F401
        from rdkit.Chem import rdDetermineBonds  # noqa: F401
        return True
    except Exception:
        return False


@dataclass
class Atom2D:
    idx: int
    element: str
    x: float
    y: float
    z: float = 0.0
    label: str = ""
    visible: bool = True
    charge: int = 0
    num_hydrogens: int = 0
    is_ts_protected: bool = False
    color: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Atom2D":
        return cls(
            idx=int(data["idx"]),
            element=str(data["element"]),
            x=float(data["x"]),
            y=float(data["y"]),
            z=float(data.get("z", 0.0)),
            label=str(data.get("label", "")),
            visible=bool(data.get("visible", True)),
            charge=int(data.get("charge", 0)),
            num_hydrogens=int(data.get("num_hydrogens", 0)),
            is_ts_protected=bool(data.get("is_ts_protected", False)),
            color=str(data.get("color", "")),
        )


@dataclass
class Bond2D:
    i: int
    j: int
    order: int = 1
    style: str = "single"  # single|double|triple|ts|wedge|hash|dative|nci|haptic
    color: str = ""
    distance_text: str = ""
    dashes: int = 6

    @classmethod
    def from_dict(cls, data: dict) -> "Bond2D":
        return cls(
            i=int(data["i"]),
            j=int(data["j"]),
            order=int(data.get("order", 1)),
            style=str(data.get("style", "single")),
            color=str(data.get("color", "")),
            distance_text=str(data.get("distance_text", "")),
            dashes=max(2, int(data.get("dashes", 6))),
        )


@dataclass
class ChemDrawStyle:
    preset: str = "acs_1996"
    bond_width_scale: float = 1.0
    font_scale: float = 1.0
    show_terminal_ch3: bool = True
    condense_groups: bool = True
    auto_stereo_wedges: bool = True
    show_ts_distances: bool = True
    aromatic_circles: bool = False
    relax_overlaps: bool = True
    transparent_bg: bool = False

    @classmethod
    def from_dict(cls, data: dict | None) -> "ChemDrawStyle":
        if not isinstance(data, dict):
            return cls()
        return cls(
            preset=str(data.get("preset", "acs_1996")),
            bond_width_scale=float(data.get("bond_width_scale", 1.0)),
            font_scale=float(data.get("font_scale", 1.0)),
            show_terminal_ch3=bool(data.get("show_terminal_ch3", True)),
            condense_groups=bool(data.get("condense_groups", True)),
            auto_stereo_wedges=bool(data.get("auto_stereo_wedges", True)),
            show_ts_distances=bool(data.get("show_ts_distances", True)),
            aromatic_circles=bool(data.get("aromatic_circles", False)),
            relax_overlaps=bool(data.get("relax_overlaps", True)),
            transparent_bg=bool(data.get("transparent_bg", False)),
        )


@dataclass
class Structure2D:
    title: str = "Untitled Structure"
    atoms: list[Atom2D] = field(default_factory=list)
    bonds: list[Bond2D] = field(default_factory=list)
    rings: list[list[int]] = field(default_factory=list)
    raw_rows: list[tuple[str, float, float, float]] = field(default_factory=list)
    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0
    layout_engine: str = "3d_proj"
    source_path: str = ""

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "atoms": [asdict(a) for a in self.atoms],
            "bonds": [asdict(b) for b in self.bonds],
            "rings": [list(r) for r in self.rings],
            "raw_rows": [[s, x, y, z] for s, x, y, z in self.raw_rows],
            "yaw": float(self.yaw),
            "pitch": float(self.pitch),
            "roll": float(self.roll),
            "layout_engine": self.layout_engine,
            "source_path": self.source_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Structure2D":
        return cls(
            title=str(data.get("title", "Untitled Structure")),
            atoms=[Atom2D.from_dict(a) for a in (data.get("atoms") or [])],
            bonds=[Bond2D.from_dict(b) for b in (data.get("bonds") or [])],
            rings=[[int(x) for x in r] for r in (data.get("rings") or [])],
            raw_rows=[(str(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in (data.get("raw_rows") or [])],
            yaw=float(data.get("yaw", 0.0)),
            pitch=float(data.get("pitch", 0.0)),
            roll=float(data.get("roll", 0.0)),
            layout_engine=str(data.get("layout_engine", "3d_proj")),
            source_path=str(data.get("source_path", "")),
        )


@dataclass
class SlideItem:
    item_id: str
    kind: str  # "image" | "structure_2d" | "arrow" | "text"
    x: float = 0.1
    y: float = 0.1
    w: float = 0.32
    h: float = 0.32
    label: str = "Item"
    text: str = ""
    subtext: str = ""
    arrow_style: str = "single"  # "single" | "equilibrium" | "retro" | "plus"
    font_pt: int = 20
    color: str = "#0f172a"
    structure_dict: dict | None = None
    style_dict: dict | None = None
    image_png_bytes: bytes | None = None
    _cached_image: Image.Image | None = field(default=None, repr=False)

    def get_image(self) -> Image.Image | None:
        if self._cached_image is not None:
            return self._cached_image
        if self.image_png_bytes:
            try:
                im = Image.open(io.BytesIO(self.image_png_bytes)).convert("RGBA")
                self._cached_image = im
                return im
            except Exception:
                return None
        return None

    def set_image(self, im: Image.Image) -> None:
        rgba = im.convert("RGBA")
        self._cached_image = rgba
        bio = io.BytesIO()
        rgba.save(bio, format="PNG")
        self.image_png_bytes = bio.getvalue()


@dataclass
class SlideDocument:
    aspect: str = "16:9"  # "16:9" | "4:3"
    bg_color: str = "#ffffff"
    items: list[SlideItem] = field(default_factory=list)

    def clone_metadata(self) -> "SlideDocument":
        # Lightweight clone sharing immutable png_bytes and structure dicts for Undo/Redo
        cloned_items = []
        for it in self.items:
            c = SlideItem(
                item_id=it.item_id,
                kind=it.kind,
                x=it.x,
                y=it.y,
                w=it.w,
                h=it.h,
                label=it.label,
                text=it.text,
                subtext=it.subtext,
                arrow_style=it.arrow_style,
                font_pt=it.font_pt,
                color=it.color,
                structure_dict=it.structure_dict,
                style_dict=it.style_dict,
                image_png_bytes=it.image_png_bytes,
                _cached_image=it._cached_image,
            )
            cloned_items.append(c)
        return SlideDocument(aspect=self.aspect, bg_color=self.bg_color, items=cloned_items)


def _euler_from_rotation_matrix(rot: np.ndarray) -> tuple[float, float, float]:
    """Decompose SO(3) matrix matching rotation_matrix_from_acv(yaw, pitch, roll)."""
    # Bottom row of rotation_matrix_from_acv is invariant to roll: [-sy*cp, sp, cy*cp]
    sp = float(np.clip(rot[2, 1], -1.0, 1.0))
    pitch = math.asin(sp)
    cp = math.cos(pitch)
    if abs(cp) > 1.0e-5:
        yaw = math.atan2(-float(rot[2, 0]), float(rot[2, 2]))
        roll = math.atan2(-float(rot[0, 1]), float(rot[1, 1]))
    else:
        yaw = 0.0
        roll = math.atan2(float(rot[1, 0]), float(rot[0, 0]))
    return yaw, pitch, roll


def auto_align_orientation(
    rows: list[tuple[str, float, float, float]],
    priority_atoms: set[int] | None = None,
) -> tuple[float, float, float]:
    """Compute PCA best-plane orientation (yaw, pitch, roll) maximizing 2D molecular spread."""
    if not rows or len(rows) < 2:
        return 0.0, 0.0, 0.0
    coords = np.array([[float(x), float(y), float(z)] for _, x, y, z in rows], dtype=np.float64)
    elems = [str(r[0]).upper() for r in rows]
    weights = np.array([0.25 if el == "H" else 1.0 for el in elems], dtype=np.float64)
    if priority_atoms:
        for idx in priority_atoms:
            if 0 <= idx < len(weights):
                weights[idx] *= 2.0

    wsum = float(np.sum(weights))
    mean = np.sum(coords * weights[:, None], axis=0) / max(1.0e-9, wsum)
    centered = (coords - mean) * np.sqrt(weights)[:, None]
    _u, _s, vt = np.linalg.svd(centered, full_matrices=False)
    # Rows of vt are principal axes sorted descending; ensure right-handed basis (det = +1)
    if float(np.linalg.det(vt)) < 0.0:
        vt[2, :] *= -1.0
    return _euler_from_rotation_matrix(vt)


def _detect_planar_rings(
    coords: np.ndarray,
    elems: list[str],
    adj: dict[int, list[int]],
) -> list[list[int]]:
    """Detect simple planar 5- and 6-membered rings for inner-ring double bonds / aromaticity."""
    n = len(elems)
    found: list[list[int]] = []
    seen_sets: set[frozenset[int]] = set()

    def _dfs(start: int, cur: int, path: list[int], target_len: int) -> None:
        if len(path) == target_len:
            if start in adj[cur]:
                fset = frozenset(path)
                if fset not in seen_sets:
                    ring_pts = coords[path]
                    c_pts = ring_pts - ring_pts.mean(axis=0)
                    _u, s, _vt = np.linalg.svd(c_pts, full_matrices=False)
                    if s[-1] < 0.14:
                        seen_sets.add(fset)
                        found.append(list(path))
            return
        for nxt in adj[cur]:
            if nxt < start or nxt in path:
                continue
            _dfs(start, nxt, path + [nxt], target_len)

    for length in (6, 5):
        for s_idx in range(n):
            if elems[s_idx] == "H":
                continue
            _dfs(s_idx, s_idx, [s_idx], length)
    return found


def _assign_kekule_orders(
    rings: list[list[int]],
    coords: np.ndarray,
    elems: list[str],
    bond_orders: dict[tuple[int, int], int],
    ts_pairs: set[tuple[int, int]],
) -> list[list[int]]:
    """Detect aromatic rings by bond lengths and upgrade alternating bonds to double (order=2)."""
    aromatic_rings: list[list[int]] = []
    arom_elems = {"C", "N", "O", "S"}
    used_double_atoms: set[int] = set()
    for (i, j), ord_v in bond_orders.items():
        if ord_v >= 2:
            used_double_atoms.add(i)
            used_double_atoms.add(j)

    for ring in rings:
        k = len(ring)
        if not all(elems[idx] in arom_elems for idx in ring):
            continue
        ring_pairs = [(ring[m], ring[(m + 1) % k]) for m in range(k)]
        if any((min(a, b), max(a, b)) in ts_pairs for a, b in ring_pairs):
            continue
        dists = [float(np.linalg.norm(coords[a] - coords[b])) for a, b in ring_pairs]
        # Typical aromatic C-C / C-N bonds lie in 1.30..1.47 A and don't vary wildly
        if min(dists) < 1.24 or max(dists) > 1.50:
            continue
        # Only assign alternating Kekule bonds if k==6 (or cyclopentadienyl-like 5-ring) and sp2-like planar
        ring_pts = coords[ring]
        c_pts = ring_pts - ring_pts.mean(axis=0)
        _u, s, _vt = np.linalg.svd(c_pts, full_matrices=False)
        if s[-1] > 0.08:
            continue
        aromatic_rings.append(ring)
        if k == 6 and not any((a in used_double_atoms) for a in ring):
            # Assign alternating 2, 1, 2, 1, 2, 1 starting from shortest edge
            start_e = int(np.argmin(dists))
            for step in range(0, 6, 2):
                a, b = ring_pairs[(start_e + step) % 6]
                key = (min(a, b), max(a, b))
                bond_orders[key] = 2
                used_double_atoms.add(a)
                used_double_atoms.add(b)
    return aromatic_rings


def _relax_2d_overlaps(
    xy: np.ndarray,
    visible: list[bool],
    bond_pairs: list[tuple[int, int]],
    min_dist_frac: float = 0.48,
    iterations: int = 24,
) -> np.ndarray:
    """Gently separate overlapping visible 2D atoms without breaking skeletal proportions."""
    vis_idxs = [idx for idx, v in enumerate(visible) if v]
    if len(vis_idxs) < 2:
        return xy

    edge_lens = [
        float(np.linalg.norm(xy[j] - xy[i]))
        for i, j in bond_pairs
        if visible[i] and visible[j]
    ]
    median_len = float(np.median(edge_lens)) if edge_lens else 1.5
    if median_len < 1.0e-5:
        median_len = 1.5
    target_min = max(0.35, min_dist_frac * median_len)

    pts = xy.copy()
    anchor = xy.copy()
    for _ in range(iterations):
        disp = np.zeros_like(pts)
        moved = False
        for a_pos in range(len(vis_idxs)):
            i = vis_idxs[a_pos]
            for b_pos in range(a_pos + 1, len(vis_idxs)):
                j = vis_idxs[b_pos]
                dv = pts[j] - pts[i]
                d = float(np.linalg.norm(dv))
                if d < target_min:
                    moved = True
                    if d < 1.0e-6:
                        dir_v = np.array([1.0, 0.35], dtype=np.float64)
                        dir_v /= np.linalg.norm(dir_v)
                    else:
                        dir_v = dv / d
                    push = 0.35 * (target_min - d)
                    disp[i] -= dir_v * push
                    disp[j] += dir_v * push
        if not moved:
            break
        # Soft tether back toward original 2D projection keeps orientation recognizable
        pts += disp - 0.12 * (pts - anchor)
    return pts


def _try_rdkit_flat_coords(
    rows: list[tuple[str, float, float, float]],
    bonds: list[tuple[int, int]],
    bond_orders: dict[tuple[int, int], int],
    protected: set[int],
    style: ChemDrawStyle,
    title: str,
    source_path: str,
) -> Structure2D | None:
    """Optional RDKit CoordGen 2D layout when user selects rdkit_flat on compatible organic molecules."""
    if not has_rdkit_available():
        return None
    if any(str(sym).upper() in METALS for sym, *_ in rows):
        return None
    try:
        from rdkit import Chem
        from rdkit.Chem import AllChem, rdDetermineBonds

        lines = [str(len(rows)), title]
        for sym, x, y, z in rows:
            lines.append(f"{_format_element_symbol(sym)} {x:.6f} {y:.6f} {z:.6f}")
        mol = Chem.MolFromXYZBlock("\n".join(lines))
        if mol is None:
            return None
        rdDetermineBonds.DetermineBonds(mol, charge=0)
        mol_2d = Chem.RemoveHs(mol)
        try:
            from rdkit.Chem import rdCoordGen
            rdCoordGen.AddCoords(mol_2d)
        except Exception:
            AllChem.Compute2DCoords(mol_2d)

        conf = mol_2d.GetConformer()
        atoms: list[Atom2D] = []
        for idx, at in enumerate(mol_2d.GetAtoms()):
            pos = conf.GetAtomPosition(idx)
            el = at.GetSymbol().upper()
            nh = int(at.GetTotalNumHs())
            deg = int(at.GetDegree())
            lbl = ""
            if el == "C":
                if style.show_terminal_ch3 and deg <= 1:
                    lbl = _format_hydro_group("C", nh, left_side=False) if style.condense_groups else "C"
            else:
                lbl = _format_hydro_group(_format_element_symbol(el), nh, left_side=False) if style.condense_groups else _format_element_symbol(el)
            atoms.append(Atom2D(
                idx=idx,
                element=el,
                x=float(pos.x),
                y=float(pos.y),
                z=0.0,
                label=lbl,
                visible=True,
                charge=int(at.GetFormalCharge()),
                num_hydrogens=nh,
            ))

        # Flip left-facing terminal group text
        adj_2d: dict[int, list[int]] = {i: [] for i in range(len(atoms))}
        bonds_2d: list[Bond2D] = []
        for b in mol_2d.GetBonds():
            i, j = int(b.GetBeginAtomIdx()), int(b.GetEndAtomIdx())
            adj_2d[i].append(j)
            adj_2d[j].append(i)
            bo_float = b.GetBondTypeAsDouble()
            order = 3 if bo_float >= 2.8 else (2 if bo_float >= 1.4 else 1)
            bstyle = "triple" if order == 3 else ("double" if order == 2 else "single")
            dir_v = b.GetBondDir()
            if order == 1:
                if dir_v == Chem.BondDir.BEGINWEDGE:
                    bstyle = "wedge"
                elif dir_v == Chem.BondDir.BEGINDASH:
                    bstyle = "hash"
            bonds_2d.append(Bond2D(i=i, j=j, order=order, style=bstyle))

        for a in atoms:
            if a.label and a.num_hydrogens > 0 and len(adj_2d[a.idx]) == 1:
                nb = atoms[adj_2d[a.idx][0]]
                if a.x < nb.x - 0.12:
                    sym = _format_element_symbol(a.element)
                    a.label = _format_hydro_group(sym, a.num_hydrogens, left_side=True)

        rings = [list(r) for r in Chem.GetSymmSSSR(mol_2d)]
        return Structure2D(
            title=title,
            atoms=atoms,
            bonds=bonds_2d,
            rings=rings,
            raw_rows=list(rows),
            layout_engine="rdkit_flat",
            source_path=source_path,
        )
    except Exception:
        return None


def _format_hydro_group(sym_fmt: str, nh: int, left_side: bool = False) -> str:
    if nh <= 0:
        return sym_fmt
    sub = "" if nh == 1 else str(nh).translate(SUBSCRIPT_DIGITS)
    if left_side:
        return f"H{sub}{sym_fmt}"
    return f"{sym_fmt}H{sub}"


def xyz_to_structure_2d(
    rows: list[tuple[str, float, float, float]],
    *,
    ts_bonds: list | None = None,
    styled_bonds: list | None = None,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    auto_align: bool = False,
    layout_engine: str = "3d_proj",
    style: ChemDrawStyle | None = None,
    title: str = "Untitled Structure",
    source_path: str = "",
) -> Structure2D:
    """Convert 3D XYZ coordinates + optional TS/styled bonds into a clean ChemDraw Structure2D."""
    clean_rows = [(str(s), float(x), float(y), float(z)) for s, x, y, z in (rows or [])]
    if not clean_rows:
        return Structure2D(title=title, source_path=source_path)

    st = style or ChemDrawStyle()
    n = len(clean_rows)
    elems = [str(r[0]).upper() for r in clean_rows]
    coords_3d = np.array([[x, y, z] for _, x, y, z in clean_rows], dtype=np.float64)

    bonds, bond_orders = detect_bonds(clean_rows)
    bond_orders = dict(bond_orders)

    protected: set[int] = set()
    ts_pairs: set[tuple[int, int]] = set()
    override_map: dict[tuple[int, int], dict] = {}

    for ts in ts_bonds or []:
        i, j = int(ts.i), int(ts.j)
        if 0 <= i < n and 0 <= j < n:
            protected.update((i, j))
            pair = (min(i, j), max(i, j))
            ts_pairs.add(pair)
            override_map[pair] = {"style": "ts", "order": 1, "dashes": max(3, int(ts.dashes)), "color": getattr(ts, "color", "")}

    for sb in styled_bonds or []:
        i, j = int(sb.i), int(sb.j)
        if 0 <= i < n and 0 <= j < n:
            kind = str(getattr(sb, "kind", "ts")).lower()
            if kind == "newman":
                continue
            protected.update((i, j))
            h_atoms = [int(a) for a in (getattr(sb, "haptic_atoms", None) or []) if 0 <= int(a) < n]
            protected.update(h_atoms)
            if kind == "haptic" and h_atoms:
                pair = (min(i, h_atoms[0]), max(i, h_atoms[0]))
                ts_pairs.add(pair)
                override_map[pair] = {"style": "haptic", "order": 1, "dashes": max(4, int(sb.dashes)), "haptic_atoms": h_atoms, "color": getattr(sb, "color", "")}
            else:
                pair = (min(i, j), max(i, j))
                if kind in ("ts", "nci", "dative"):
                    ts_pairs.add(pair)
                b_ord = 3 if kind == "triple" else (2 if kind == "double" else 1)
                b_sty = kind if kind in ("double", "triple", "ts", "nci", "dative") else "single"
                override_map[pair] = {"style": b_sty, "order": b_ord, "dashes": max(3, int(sb.dashes)), "color": getattr(sb, "color", "")}

    if layout_engine == "rdkit_flat":
        rd_res = _try_rdkit_flat_coords(clean_rows, bonds, bond_orders, protected, st, title, source_path)
        if rd_res is not None:
            return rd_res

    if auto_align:
        yaw, pitch, roll = auto_align_orientation(clean_rows, priority_atoms=protected)

    centroid = coords_3d.mean(axis=0)
    rot = rotation_matrix_from_acv(yaw, pitch, roll)
    proj = (coords_3d - centroid) @ rot.T

    # Build adjacency from covalent bonds
    adj: dict[int, list[int]] = {i: [] for i in range(n)}
    for i, j in bonds:
        adj[i].append(j)
        adj[j].append(i)

    raw_rings = _detect_planar_rings(coords_3d, elems, adj)
    aromatic_rings = _assign_kekule_orders(raw_rings, coords_3d, elems, bond_orders, ts_pairs)

    # Condense non-protected hydrogens onto parent atoms (or hide C-H hydrogens)
    hidden_h: set[int] = set()
    condensed_h_count: dict[int, int] = {i: 0 for i in range(n)}
    for h_idx in range(n):
        if elems[h_idx] != "H" or h_idx in protected:
            continue
        nbrs = adj.get(h_idx, [])
        if not nbrs:
            continue
        # Only hide/condense H bonded to a single parent heavy atom
        if len(nbrs) == 1:
            parent = nbrs[0]
            if elems[parent] in ("N", "O", "S", "P", "C"):
                hidden_h.add(h_idx)
                condensed_h_count[parent] += 1

    visible = [i not in hidden_h for i in range(n)]
    heavy_deg: dict[int, int] = {
        i: sum(1 for nb in adj[i] if visible[nb])
        for i in range(n)
    }

    xy = proj[:, :2].copy()
    all_pairs = list(bonds) + [p for p in override_map if p not in set((min(a, b), max(a, b)) for a, b in bonds)]
    if st.relax_overlaps:
        xy = _relax_2d_overlaps(xy, visible, all_pairs)

    # Create Atom2D objects with ChemDraw smart labels (OH, HO, CH3, H3C, NH2, Pd, etc.)
    atoms: list[Atom2D] = []
    for i in range(n):
        el = elems[i]
        sym_fmt = _format_element_symbol(clean_rows[i][0])
        nh = condensed_h_count[i]
        deg = heavy_deg[i]
        lbl = ""
        if visible[i]:
            if el == "C":
                if st.show_terminal_ch3 and deg <= 1 and nh > 0:
                    left_side = False
                    vis_nbrs = [nb for nb in adj[i] if visible[nb]]
                    if vis_nbrs and xy[i, 0] < xy[vis_nbrs[0], 0] - 0.12:
                        left_side = True
                    lbl = _format_hydro_group("C", nh, left_side=left_side) if st.condense_groups else "C"
                elif deg == 0:
                    lbl = _format_hydro_group("C", nh, left_side=False) if st.condense_groups else "C"
            elif el == "H":
                lbl = "H"
            else:
                left_side = False
                vis_nbrs = [nb for nb in adj[i] if visible[nb]]
                if nh > 0 and len(vis_nbrs) == 1 and xy[i, 0] < xy[vis_nbrs[0], 0] - 0.12:
                    left_side = True
                lbl = _format_hydro_group(sym_fmt, nh, left_side=left_side) if (st.condense_groups and nh > 0) else sym_fmt

        atoms.append(Atom2D(
            idx=i,
            element=el,
            x=float(xy[i, 0]),
            y=float(xy[i, 1]),
            z=float(proj[i, 2]),
            label=lbl,
            visible=bool(visible[i]),
            num_hydrogens=nh,
            is_ts_protected=(i in protected),
        ))

    # Build Bond2D list (overrides first, then standard covalent)
    bonds_2d: list[Bond2D] = []
    emitted_pairs: set[tuple[int, int]] = set()

    for pair, ov in override_map.items():
        i, j = pair
        if not (visible[i] and visible[j]):
            continue
        emitted_pairs.add(pair)
        dist = float(np.linalg.norm(coords_3d[j] - coords_3d[i]))
        d_txt = f"{dist:.2f} Å" if (ov["style"] == "ts" and st.show_ts_distances) else ""
        bonds_2d.append(Bond2D(
            i=i, j=j,
            order=ov["order"],
            style=ov["style"],
            color=ov.get("color", ""),
            distance_text=d_txt,
            dashes=ov.get("dashes", 6),
        ))

    for i, j in bonds:
        pair = (min(i, j), max(i, j))
        if pair in emitted_pairs or not (visible[i] and visible[j]):
            continue
        emitted_pairs.add(pair)
        bo = int(bond_orders.get((i, j), bond_orders.get((j, i), 1)))
        bstyle = "triple" if bo >= 3 else ("double" if bo == 2 else "single")

        # Orient stereo wedges/hashes from interior stereocenter -> terminal/peripheral atom
        bi, bj = i, j
        if bstyle == "single" and st.auto_stereo_wedges:
            if heavy_deg[bj] > heavy_deg[bi]:
                bi, bj = bj, bi
            dz = proj[bj, 2] - proj[bi, 2]
            d3 = max(1.0e-5, float(np.linalg.norm(proj[bj] - proj[bi])))
            slope = dz / d3
            in_ring = any(bi in r and bj in r for r in raw_rings)
            if not in_ring and (heavy_deg[bi] >= 3 or elems[bi] in METALS):
                if slope >= 0.48:
                    bstyle = "wedge"
                elif slope <= -0.48:
                    bstyle = "hash"

        bonds_2d.append(Bond2D(i=bi, j=bj, order=bo, style=bstyle))

    return Structure2D(
        title=title,
        atoms=atoms,
        bonds=bonds_2d,
        rings=aromatic_rings if st.aromatic_circles else raw_rings,
        raw_rows=clean_rows,
        yaw=float(yaw),
        pitch=float(pitch),
        roll=float(roll),
        layout_engine="3d_proj",
        source_path=source_path,
    )


def publication_scene_to_structure_2d(
    scene: PublicationScene,
    *,
    auto_align: bool = False,
    layout_engine: str = "3d_proj",
    style: ChemDrawStyle | None = None,
) -> Structure2D:
    return xyz_to_structure_2d(
        scene.rows,
        ts_bonds=scene.ts_bonds,
        styled_bonds=scene.styled_bonds,
        yaw=scene.camera.yaw,
        pitch=scene.camera.pitch,
        roll=scene.camera.roll,
        auto_align=auto_align,
        layout_engine=layout_engine,
        style=style,
        title=scene.title,
        source_path=scene.source_path,
    )


def _compute_2d_transform(
    struct: Structure2D,
    width: float,
    height: float,
    margin_frac: float = 0.14,
) -> tuple[np.ndarray, float, float]:
    """Map Structure2D (X right, Y up) to pixel coordinates (X right, Y down)."""
    vis = [a for a in struct.atoms if a.visible]
    if not vis:
        return np.zeros((len(struct.atoms), 2)), 1.0, 20.0
    xs = [a.x for a in vis]
    ys = [a.y for a in vis]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(1.2, max_x - min_x)
    span_y = max(1.2, max_y - min_y)

    avail_w = width * (1.0 - 2.0 * margin_frac)
    avail_h = height * (1.0 - 2.0 * margin_frac)
    scale = min(avail_w / span_x, avail_h / span_y)

    cx = 0.5 * (min_x + max_x)
    cy = 0.5 * (min_y + max_y)

    pts = np.zeros((len(struct.atoms), 2), dtype=np.float64)
    for a in struct.atoms:
        pts[a.idx, 0] = width * 0.5 + (a.x - cx) * scale
        pts[a.idx, 1] = height * 0.5 - (a.y - cy) * scale

    bond_px_lens = [
        float(np.linalg.norm(pts[b.j] - pts[b.i]))
        for b in struct.bonds
        if struct.atoms[b.i].visible and struct.atoms[b.j].visible
    ]
    med_bond_px = float(np.median(bond_px_lens)) if bond_px_lens else min(width, height) * 0.14
    return pts, scale, max(16.0, med_bond_px)


def _trim_endpoints_for_labels(
    p1: np.ndarray,
    p2: np.ndarray,
    label_a: str,
    label_b: str,
    font_px: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Shorten bond endpoints so lines cleanly stop outside heteroatom/group text halos."""
    d = p2 - p1
    dist = float(np.linalg.norm(d))
    if dist < 1.0e-3:
        return p1.copy(), p2.copy()
    u = d / dist

    def _halo_t(lbl: str) -> float:
        if not lbl:
            return 0.0
        half_w = font_px * (0.50 + 0.32 * max(0, len(lbl) - 1))
        half_h = font_px * 0.72
        denom = math.hypot(u[0] / max(1.0, half_w), u[1] / max(1.0, half_h))
        return 1.0 / max(1.0e-5, denom) + font_px * 0.14

    ta = _halo_t(label_a)
    tb = _halo_t(label_b)
    if ta + tb >= dist * 0.85:
        ta = min(ta, dist * 0.35)
        tb = min(tb, dist * 0.35)
    return p1 + u * ta, p2 - u * tb


def _ring_centroid_side(
    i: int,
    j: int,
    pts: np.ndarray,
    rings: list[list[int]],
) -> np.ndarray | None:
    """Return unit normal pointing toward the ring interior if (i,j) belongs to a ring."""
    for ring in rings:
        if i in ring and j in ring:
            center = np.mean(pts[ring], axis=0)
            mid = 0.5 * (pts[i] + pts[j])
            dv = pts[j] - pts[i]
            ln = float(np.linalg.norm(dv))
            if ln < 1.0e-5:
                return None
            perp = np.array([-dv[1] / ln, dv[0] / ln], dtype=np.float64)
            if float(np.dot(center - mid, perp)) < 0.0:
                perp = -perp
            return perp
    return None


def _atom_text_color(atom: Atom2D, style: ChemDrawStyle, preset: dict) -> str:
    if atom.color:
        return atom.color
    if preset.get("color_heteroatoms") and atom.element not in ("C", "H"):
        if style.preset == "dark_slide":
            return CYLVIEW_ELEMENT_COLORS.get(atom.element, preset["fg"])
        return _DARK_TEXT_ELEMENTS.get(atom.element, preset["fg"])
    return preset["fg"]


def _bond_stroke_color(bond: Bond2D, preset: dict) -> str:
    if bond.style == "ts":
        return bond.color if (bond.color and bond.color != "#111827") else preset["ts_color"]
    if bond.style in ("nci", "haptic"):
        return bond.color if bond.color else preset["nci_color"]
    if bond.style == "dative":
        return bond.color if bond.color else preset["ts_color"]
    return preset["bond_color"]


def _split_subscripts(text: str) -> list[tuple[str, bool]]:
    """Split text into [(segment, is_subscript)] supporting Unicode subscripts & digits in formulas."""
    rev = {ord("₀"): "0", ord("₁"): "1", ord("₂"): "2", ord("₃"): "3", ord("₄"): "4",
           ord("₅"): "5", ord("₆"): "6", ord("₇"): "7", ord("₈"): "8", ord("₉"): "9"}
    chunks: list[tuple[str, bool]] = []
    cur = []
    cur_sub = False
    for ch in text:
        is_sub = ord(ch) in rev
        out_ch = chr(ord(rev[ord(ch)])) if is_sub else ch
        if not cur:
            cur = [out_ch]
            cur_sub = is_sub
        elif is_sub == cur_sub:
            cur.append(out_ch)
        else:
            chunks.append(("".join(cur), cur_sub))
            cur = [out_ch]
            cur_sub = is_sub
    if cur:
        chunks.append(("".join(cur), cur_sub))
    return chunks


def render_structure_2d_svg(
    struct: Structure2D,
    style: ChemDrawStyle | None = None,
    width_px: int = 800,
    height_px: int = 600,
) -> str:
    """Render Structure2D to a crisp ACS 1996 / JACS vector SVG string."""
    st = style or ChemDrawStyle()
    preset = CHEMDRAW_PRESETS.get(st.preset, CHEMDRAW_PRESETS["acs_1996"])
    pts, _scale, med_bond = _compute_2d_transform(struct, float(width_px), float(height_px))

    line_w = max(1.2, (med_bond / 26.0) * float(preset["line_width_pt"]) * float(st.bond_width_scale))
    font_px = max(11.0, min(28.0, med_bond * 0.40 * float(st.font_scale)))
    dbl_gap = max(3.6, med_bond * 0.145)
    wedge_half = max(3.5, med_bond * 0.13)

    svg = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg",
        "width": str(int(width_px)),
        "height": str(int(height_px)),
        "viewBox": f"0 0 {int(width_px)} {int(height_px)}",
    })

    if not st.transparent_bg:
        ET.SubElement(svg, "rect", {
            "x": "0", "y": "0", "width": str(int(width_px)), "height": str(int(height_px)),
            "fill": preset["bg"],
        })

    # Aromatic inner dashed/solid circle if requested
    if st.aromatic_circles and struct.rings:
        for ring in struct.rings:
            if len(ring) >= 5 and all(struct.atoms[idx].visible for idx in ring):
                c = np.mean(pts[ring], axis=0)
                rad = float(np.mean(np.linalg.norm(pts[ring] - c, axis=1))) * 0.56
                ET.SubElement(svg, "circle", {
                    "cx": f"{c[0]:.2f}", "cy": f"{c[1]:.2f}", "r": f"{rad:.2f}",
                    "fill": "none", "stroke": preset["bond_color"], "stroke-width": f"{line_w * 0.85:.2f}",
                })

    # Draw bonds
    for b in struct.bonds:
        ai, aj = struct.atoms[b.i], struct.atoms[b.j]
        if not (ai.visible and aj.visible):
            continue
        p1_raw, p2_raw = pts[b.i], pts[b.j]
        p1, p2 = _trim_endpoints_for_labels(p1_raw, p2_raw, ai.label, aj.label, font_px)
        dv = p2 - p1
        ln = float(np.linalg.norm(dv))
        if ln < 1.5:
            continue
        u = dv / ln
        perp = np.array([-u[1], u[0]], dtype=np.float64)
        col = _bond_stroke_color(b, preset)

        if b.style == "ts" or b.style == "nci" or b.style == "haptic":
            dash = max(3.5, ln / (2.0 * max(3, b.dashes)))
            gap = dash * 0.85
            attrs = {
                "x1": f"{p1[0]:.2f}", "y1": f"{p1[1]:.2f}",
                "x2": f"{p2[0]:.2f}", "y2": f"{p2[1]:.2f}",
                "stroke": col, "stroke-width": f"{line_w * (0.95 if b.style == 'ts' else 0.80):.2f}",
                "stroke-dasharray": f"{dash:.2f},{gap:.2f}",
                "stroke-linecap": "round",
            }
            ET.SubElement(svg, "line", attrs)
            if b.distance_text and st.show_ts_distances:
                mid = 0.5 * (p1 + p2)
                dist_off = abs(perp[0]) * (font_px * 1.85) + abs(perp[1]) * (font_px * 1.05)
                off = perp * dist_off
                if abs(off[1]) > abs(off[0]) and off[1] > 0:
                    off = -off
                elif abs(off[0]) >= abs(off[1]) and off[0] > 0:
                    off = -off
                t_el = ET.SubElement(svg, "text", {
                    "x": f"{mid[0] + off[0]:.2f}", "y": f"{mid[1] + off[1]:.2f}",
                    "fill": col, "font-family": "Arial, Helvetica, sans-serif",
                    "font-size": f"{font_px * 0.78:.1f}", "font-style": "italic",
                    "font-weight": "bold", "text-anchor": "middle", "dominant-baseline": "central",
                })
                t_el.text = b.distance_text

        elif b.style == "wedge":
            tip = p1 if not ai.label else p1_raw + (p2_raw - p1_raw) * 0.14
            base_l = p2 + perp * wedge_half
            base_r = p2 - perp * wedge_half
            ET.SubElement(svg, "polygon", {
                "points": f"{tip[0]:.2f},{tip[1]:.2f} {base_l[0]:.2f},{base_l[1]:.2f} {base_r[0]:.2f},{base_r[1]:.2f}",
                "fill": col,
            })

        elif b.style == "hash":
            n_bars = 6
            for k in range(1, n_bars + 1):
                frac = k / n_bars
                c_pt = p1 + dv * frac
                hw = wedge_half * frac
                q0, q1 = c_pt - perp * hw, c_pt + perp * hw
                ET.SubElement(svg, "line", {
                    "x1": f"{q0[0]:.2f}", "y1": f"{q0[1]:.2f}",
                    "x2": f"{q1[0]:.2f}", "y2": f"{q1[1]:.2f}",
                    "stroke": col, "stroke-width": f"{max(1.0, line_w * 0.72):.2f}", "stroke-linecap": "round",
                })

        elif b.style == "double" and not (st.aromatic_circles and _ring_centroid_side(b.i, b.j, pts, struct.rings) is not None):
            inward = _ring_centroid_side(b.i, b.j, pts, struct.rings)
            if inward is not None:
                ET.SubElement(svg, "line", {
                    "x1": f"{p1[0]:.2f}", "y1": f"{p1[1]:.2f}",
                    "x2": f"{p2[0]:.2f}", "y2": f"{p2[1]:.2f}",
                    "stroke": col, "stroke-width": f"{line_w:.2f}", "stroke-linecap": "round",
                })
                q1 = p1 + inward * dbl_gap + u * (ln * 0.10)
                q2 = p2 + inward * dbl_gap - u * (ln * 0.10)
                ET.SubElement(svg, "line", {
                    "x1": f"{q1[0]:.2f}", "y1": f"{q1[1]:.2f}",
                    "x2": f"{q2[0]:.2f}", "y2": f"{q2[1]:.2f}",
                    "stroke": col, "stroke-width": f"{line_w * 0.90:.2f}", "stroke-linecap": "round",
                })
            else:
                half = perp * (0.52 * dbl_gap)
                for sgn in (-1.0, 1.0):
                    q1, q2 = p1 + half * sgn, p2 + half * sgn
                    ET.SubElement(svg, "line", {
                        "x1": f"{q1[0]:.2f}", "y1": f"{q1[1]:.2f}",
                        "x2": f"{q2[0]:.2f}", "y2": f"{q2[1]:.2f}",
                        "stroke": col, "stroke-width": f"{line_w * 0.92:.2f}", "stroke-linecap": "round",
                    })

        elif b.style == "triple":
            gap = dbl_gap * 0.92
            for sgn in (-1.0, 0.0, 1.0):
                q1, q2 = p1 + perp * (gap * sgn), p2 + perp * (gap * sgn)
                ET.SubElement(svg, "line", {
                    "x1": f"{q1[0]:.2f}", "y1": f"{q1[1]:.2f}",
                    "x2": f"{q2[0]:.2f}", "y2": f"{q2[1]:.2f}",
                    "stroke": col, "stroke-width": f"{line_w * 0.85:.2f}", "stroke-linecap": "round",
                })

        elif b.style == "dative":
            ah_len = max(7.0, line_w * 4.5)
            neck = p2 - u * ah_len
            ET.SubElement(svg, "line", {
                "x1": f"{p1[0]:.2f}", "y1": f"{p1[1]:.2f}",
                "x2": f"{neck[0]:.2f}", "y2": f"{neck[1]:.2f}",
                "stroke": col, "stroke-width": f"{line_w:.2f}", "stroke-linecap": "round",
            })
            w_l = neck + perp * (ah_len * 0.48)
            w_r = neck - perp * (ah_len * 0.48)
            ET.SubElement(svg, "polygon", {
                "points": f"{p2[0]:.2f},{p2[1]:.2f} {w_l[0]:.2f},{w_l[1]:.2f} {w_r[0]:.2f},{w_r[1]:.2f}",
                "fill": col,
            })

        else:
            ET.SubElement(svg, "line", {
                "x1": f"{p1[0]:.2f}", "y1": f"{p1[1]:.2f}",
                "x2": f"{p2[0]:.2f}", "y2": f"{p2[1]:.2f}",
                "stroke": col, "stroke-width": f"{line_w:.2f}", "stroke-linecap": "round",
            })

    # Draw atom labels
    for a in struct.atoms:
        if not a.visible or not a.label:
            continue
        x, y = pts[a.idx]
        tcol = _atom_text_color(a, st, preset)
        t_el = ET.SubElement(svg, "text", {
            "x": f"{x:.2f}", "y": f"{y:.2f}",
            "fill": tcol,
            "font-family": "Arial, Helvetica, sans-serif",
            "font-size": f"{font_px:.1f}",
            "font-weight": "bold",
            "text-anchor": "middle",
            "dominant-baseline": "central",
        })
        parts = _split_subscripts(a.label)
        if len(parts) == 1 and not parts[0][1]:
            t_el.text = parts[0][0]
        else:
            for seg, is_sub in parts:
                ts = ET.SubElement(t_el, "tspan")
                if is_sub:
                    ts.set("dy", f"{font_px * 0.24:.1f}")
                    ts.set("font-size", f"{font_px * 0.72:.1f}")
                else:
                    ts.set("dy", f"{-font_px * 0.12:.1f}" if len(t_el) > 1 else "0")
                ts.text = seg

    return ET.tostring(svg, encoding="unicode")


def _draw_formula_text_pil(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    fill,
    font_main: ImageFont.ImageFont,
    font_sub: ImageFont.ImageFont,
) -> None:
    """Draw centered chemical text with true vertical centering and baseline-lowered subscripts in PIL."""
    parts = _split_subscripts(text)
    total_w = 0.0
    widths = []
    for seg, is_sub in parts:
        f = font_sub if is_sub else font_main
        bb = draw.textbbox((0, 0), seg, font=f)
        w = max(1, bb[2] - bb[0])
        widths.append(w)
        total_w += w
    bb0 = draw.textbbox((0, 0), "H", font=font_main)
    h_main = max(8, bb0[3] - bb0[1])
    mid_offset = 0.5 * (bb0[1] + bb0[3])

    cur_x = x - 0.5 * total_w
    base_y = y - mid_offset
    sub_shift = 0.28 * h_main
    for (seg, is_sub), seg_w in zip(parts, widths):
        f = font_sub if is_sub else font_main
        yy = base_y + (sub_shift if is_sub else 0.0)
        draw.text((cur_x, yy), seg, fill=fill, font=f)
        cur_x += seg_w


def render_structure_2d_image(
    struct: Structure2D,
    style: ChemDrawStyle | None = None,
    width_px: int = 900,
    height_px: int = 680,
    supersample: int = 2,
) -> Image.Image:
    """Render Structure2D at crisp supersampled resolution to PIL RGBA."""
    st = style or ChemDrawStyle()
    preset = CHEMDRAW_PRESETS.get(st.preset, CHEMDRAW_PRESETS["acs_1996"])
    ss = max(1, min(4, int(supersample)))
    rw, rh = int(width_px * ss), int(height_px * ss)

    bg_col = (0, 0, 0, 0) if st.transparent_bg else ImageColor.getrgb(preset["bg"]) + (255,)
    img = Image.new("RGBA", (rw, rh), bg_col)
    draw = ImageDraw.Draw(img)

    pts, _scale, med_bond = _compute_2d_transform(struct, float(rw), float(rh))
    line_w = max(2, int(round((med_bond / 26.0) * float(preset["line_width_pt"]) * float(st.bond_width_scale))))
    font_px = max(12.0, min(64.0, med_bond * 0.40 * float(st.font_scale)))
    dbl_gap = max(4.0, med_bond * 0.145)
    wedge_half = max(4.0, med_bond * 0.13)

    font_main = _load_font(int(round(font_px)), bold=True)
    font_sub = _load_font(max(8, int(round(font_px * 0.72))), bold=True)
    font_dist = _load_font(max(9, int(round(font_px * 0.78))), bold=True)

    def _cap_line(a_pt, b_pt, col_rgba, width_i: int):
        draw.line([(float(a_pt[0]), float(a_pt[1])), (float(b_pt[0]), float(b_pt[1]))], fill=col_rgba, width=max(1, width_i))
        r_cap = 0.48 * width_i
        if r_cap >= 1.0:
            for pt in (a_pt, b_pt):
                draw.ellipse((pt[0] - r_cap, pt[1] - r_cap, pt[0] + r_cap, pt[1] + r_cap), fill=col_rgba)

    if st.aromatic_circles and struct.rings:
        c_rgba = ImageColor.getrgb(preset["bond_color"]) + (255,)
        for ring in struct.rings:
            if len(ring) >= 5 and all(struct.atoms[idx].visible for idx in ring):
                c = np.mean(pts[ring], axis=0)
                rad = float(np.mean(np.linalg.norm(pts[ring] - c, axis=1))) * 0.56
                draw.ellipse((c[0] - rad, c[1] - rad, c[0] + rad, c[1] + rad), outline=c_rgba, width=max(1, int(round(line_w * 0.85))))

    for b in struct.bonds:
        ai, aj = struct.atoms[b.i], struct.atoms[b.j]
        if not (ai.visible and aj.visible):
            continue
        p1_raw, p2_raw = pts[b.i], pts[b.j]
        p1, p2 = _trim_endpoints_for_labels(p1_raw, p2_raw, ai.label, aj.label, font_px)
        dv = p2 - p1
        ln = float(np.linalg.norm(dv))
        if ln < 2.0:
            continue
        u = dv / ln
        perp = np.array([-u[1], u[0]], dtype=np.float64)
        col_hex = _bond_stroke_color(b, preset)
        col_rgba = ImageColor.getrgb(col_hex) + (255,)

        if b.style in ("ts", "nci", "haptic"):
            nd = max(3, int(b.dashes))
            for k in range(nd):
                u0 = k / nd
                u1 = (k + (0.45 if b.style == "ts" else 0.32)) / nd
                _cap_line(p1 + dv * u0, p1 + dv * u1, col_rgba, max(1, int(round(line_w * 0.90))))
            if b.distance_text and st.show_ts_distances:
                mid = 0.5 * (p1 + p2)
                dist_off = abs(perp[0]) * (font_px * 1.85) + abs(perp[1]) * (font_px * 1.05)
                off = perp * dist_off
                if abs(off[1]) > abs(off[0]) and off[1] > 0:
                    off = -off
                elif abs(off[0]) >= abs(off[1]) and off[0] > 0:
                    off = -off
                _draw_formula_text_pil(draw, mid[0] + off[0], mid[1] + off[1], b.distance_text, col_rgba, font_dist, font_sub)

        elif b.style == "wedge":
            tip = p1 if not ai.label else p1_raw + (p2_raw - p1_raw) * 0.14
            b_l = p2 + perp * wedge_half
            b_r = p2 - perp * wedge_half
            draw.polygon([(tip[0], tip[1]), (b_l[0], b_l[1]), (b_r[0], b_r[1])], fill=col_rgba)

        elif b.style == "hash":
            n_bars = 6
            bw = max(1, int(round(line_w * 0.72)))
            for k in range(1, n_bars + 1):
                frac = k / n_bars
                c_pt = p1 + dv * frac
                hw = wedge_half * frac
                _cap_line(c_pt - perp * hw, c_pt + perp * hw, col_rgba, bw)

        elif b.style == "double" and not (st.aromatic_circles and _ring_centroid_side(b.i, b.j, pts, struct.rings) is not None):
            inward = _ring_centroid_side(b.i, b.j, pts, struct.rings)
            if inward is not None:
                _cap_line(p1, p2, col_rgba, line_w)
                q1 = p1 + inward * dbl_gap + u * (ln * 0.10)
                q2 = p2 + inward * dbl_gap - u * (ln * 0.10)
                _cap_line(q1, q2, col_rgba, max(1, int(round(line_w * 0.90))))
            else:
                half = perp * (0.52 * dbl_gap)
                w2 = max(1, int(round(line_w * 0.92)))
                _cap_line(p1 - half, p2 - half, col_rgba, w2)
                _cap_line(p1 + half, p2 + half, col_rgba, w2)

        elif b.style == "triple":
            gap = dbl_gap * 0.92
            w3 = max(1, int(round(line_w * 0.85)))
            for sgn in (-1.0, 0.0, 1.0):
                _cap_line(p1 + perp * (gap * sgn), p2 + perp * (gap * sgn), col_rgba, w3)

        elif b.style == "dative":
            ah_len = max(10.0, line_w * 4.5)
            neck = p2 - u * ah_len
            _cap_line(p1, neck, col_rgba, line_w)
            w_l = neck + perp * (ah_len * 0.48)
            w_r = neck - perp * (ah_len * 0.48)
            draw.polygon([(p2[0], p2[1]), (w_l[0], w_l[1]), (w_r[0], w_r[1])], fill=col_rgba)

        else:
            _cap_line(p1, p2, col_rgba, line_w)

    for a in struct.atoms:
        if not a.visible or not a.label:
            continue
        x, y = pts[a.idx]
        t_rgba = ImageColor.getrgb(_atom_text_color(a, st, preset)) + (255,)
        _draw_formula_text_pil(draw, x, y, a.label, t_rgba, font_main, font_sub)

    if ss > 1:
        img = img.resize((int(width_px), int(height_px)), Image.Resampling.LANCZOS)
    return img


def export_structure_2d_cdxml(struct: Structure2D, style: ChemDrawStyle | None = None) -> str:
    """Export Structure2D as valid ACS Document 1996 .cdxml (ChemDraw & ReShiki editable)."""
    st = style or ChemDrawStyle()
    vis_atoms = [a for a in struct.atoms if a.visible]
    if not vis_atoms:
        return '<?xml version="1.0" encoding="UTF-8"?>\n<CDXML BondLength="14.4"><page/></CDXML>'

    edge_lens = [
        math.hypot(struct.atoms[b.j].x - struct.atoms[b.i].x, struct.atoms[b.j].y - struct.atoms[b.i].y)
        for b in struct.bonds
        if struct.atoms[b.i].visible and struct.atoms[b.j].visible
    ]
    med_len = float(np.median(edge_lens)) if edge_lens else 1.5
    if med_len < 1.0e-5:
        med_len = 1.5
    # ACS 1996 standard: 14.4 pt per typical covalent bond
    pt_per_unit = 14.4 / med_len

    xs = [a.x for a in vis_atoms]
    ys = [a.y for a in vis_atoms]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    pad_pt = 40.0
    # Note: CDXML Y-axis increases DOWNWARD, whereas Structure2D Y increases UPWARD
    xy_pt: dict[int, tuple[float, float]] = {}
    for a in vis_atoms:
        px = pad_pt + (a.x - min_x) * pt_per_unit
        py = pad_pt + (max_y - a.y) * pt_per_unit
        xy_pt[a.idx] = (px, py)

    w_pt = pad_pt * 2.0 + (max_x - min_x) * pt_per_unit
    h_pt = pad_pt * 2.0 + (max_y - min_y) * pt_per_unit

    root = ET.Element("CDXML", {
        "BoundingBox": f"0 0 {w_pt:.2f} {h_pt:.2f}",
        "BondLength": "14.4000",
        "BondSpacing": "18",
        "ChainAngle": "120",
        "LabelFont": "3",
        "LabelSize": "10",
        "LabelFace": "96",
        "CaptionFont": "3",
        "CaptionSize": "10",
        "HashSpacing": "2.50",
        "LineWidth": "0.60",
        "BoldWidth": "2.00",
        "LabelJustification": "Auto",
    })
    col_tbl = ET.SubElement(root, "colortable")
    ET.SubElement(col_tbl, "color", {"r": "1", "g": "1", "b": "1"})
    ET.SubElement(col_tbl, "color", {"r": "0", "g": "0", "b": "0"})
    ET.SubElement(col_tbl, "color", {"r": "1", "g": "0", "b": "0"})
    ET.SubElement(col_tbl, "color", {"r": "0", "g": "0", "b": "1"})

    font_tbl = ET.SubElement(root, "fonttable")
    ET.SubElement(font_tbl, "font", {"id": "3", "charset": "iso-8859-1", "name": "Arial"})

    page = ET.SubElement(root, "page", {"id": "1", "BoundingBox": f"0 0 {w_pt:.2f} {h_pt:.2f}"})
    frag = ET.SubElement(page, "fragment", {"id": "2", "BoundingBox": f"0 0 {w_pt:.2f} {h_pt:.2f}"})

    next_id = 10
    atom_node_ids: dict[int, int] = {}
    for a in vis_atoms:
        nid = next_id
        next_id += 1
        atom_node_ids[a.idx] = nid
        px, py = xy_pt[a.idx]
        attrs = {
            "id": str(nid),
            "p": f"{px:.2f} {py:.2f}",
            "Element": str(ATOMIC_NUMBERS.get(a.element, 6)),
        }
        if a.num_hydrogens > 0:
            attrs["NumHydrogens"] = str(a.num_hydrogens)
        if a.charge:
            attrs["Charge"] = str(a.charge)
        n_el = ET.SubElement(frag, "n", attrs)
        if a.label:
            t_el = ET.SubElement(n_el, "t", {"p": f"{px:.2f} {py:.2f}", "Justification": "Center", "LabelJustification": "Auto"})
            s_el = ET.SubElement(t_el, "s", {"font": "3", "size": "10", "color": "0"})
            s_el.text = a.label

    for b in struct.bonds:
        if b.i not in atom_node_ids or b.j not in atom_node_ids:
            continue
        bid = next_id
        next_id += 1
        attrs = {
            "id": str(bid),
            "B": str(atom_node_ids[b.i]),
            "E": str(atom_node_ids[b.j]),
        }
        if b.style == "double":
            attrs["Order"] = "2"
        elif b.style == "triple":
            attrs["Order"] = "3"
        elif b.style == "wedge":
            attrs["Display"] = "WedgeBegin"
        elif b.style == "hash":
            attrs["Display"] = "WedgedHashBegin"
        elif b.style in ("ts", "haptic"):
            attrs["Order"] = "0" if b.style == "haptic" else "1"
            attrs["Display"] = "Dash"
        elif b.style == "nci":
            attrs["Order"] = "0"
            attrs["Display"] = "Dot"
        elif b.style == "dative":
            attrs["Order"] = "0.5"
            attrs["Display"] = "Arrow"

        b_el = ET.SubElement(frag, "b", attrs)
        if b.distance_text and st.show_ts_distances and b.style == "ts":
            mx = 0.5 * (xy_pt[b.i][0] + xy_pt[b.j][0])
            my = 0.5 * (xy_pt[b.i][1] + xy_pt[b.j][1]) - 6.0
            t_el = ET.SubElement(page, "t", {"id": str(next_id), "p": f"{mx:.2f} {my:.2f}", "Justification": "Center"})
            next_id += 1
            s_el = ET.SubElement(t_el, "s", {"font": "3", "size": "8", "face": "2"})
            s_el.text = b.distance_text

    xml_body = ET.tostring(root, encoding="unicode")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE CDXML SYSTEM "http://www.cambridgesoft.com/xml/cdxml.dtd">\n'
        + xml_body
    )


def _draw_slide_arrow_pil(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    w: float,
    h: float,
    item: SlideItem,
) -> None:
    col = ImageColor.getrgb(item.color or "#0f172a") + (255,)
    cy = y0 + 0.5 * h
    pad = max(12.0, w * 0.08)
    ax0, ax1 = x0 + pad, x0 + w - pad
    lw = max(2, int(round(max(2.0, min(w, h) * 0.032))))
    head = max(10.0, min(28.0, w * 0.09))

    font_main = _load_font(max(12, int(round(item.font_pt * (h / 140.0)))), bold=True)
    font_sub = _load_font(max(10, int(round(item.font_pt * (h / 170.0)))), bold=False)

    astyle = (item.arrow_style or "single").lower()
    if astyle == "plus":
        cx = x0 + 0.5 * w
        arm = min(w, h) * 0.24
        draw.line([(cx - arm, cy), (cx + arm, cy)], fill=col, width=lw + 1)
        draw.line([(cx, cy - arm), (cx, cy + arm)], fill=col, width=lw + 1)
    elif astyle == "equilibrium":
        gap = max(6.0, lw * 2.5)
        draw.line([(ax0, cy - gap), (ax1, cy - gap)], fill=col, width=lw)
        draw.polygon([(ax1, cy - gap), (ax1 - head, cy - gap - head * 0.45), (ax1 - head * 0.7, cy - gap)], fill=col)
        draw.line([(ax0, cy + gap), (ax1, cy + gap)], fill=col, width=lw)
        draw.polygon([(ax0, cy + gap), (ax0 + head, cy + gap + head * 0.45), (ax0 + head * 0.7, cy + gap)], fill=col)
    else:
        neck = ax1 - head
        draw.line([(ax0, cy), (neck, cy)], fill=col, width=lw)
        draw.polygon([(ax1, cy), (neck, cy - head * 0.42), (neck, cy + head * 0.42)], fill=col)

    cx = x0 + 0.5 * w
    if item.text:
        bb = draw.textbbox((0, 0), item.text, font=font_main)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        draw.text((cx - 0.5 * tw, cy - th - max(10.0, lw * 3.2)), item.text, fill=col, font=font_main)
    if item.subtext:
        bb = draw.textbbox((0, 0), item.subtext, font=font_sub)
        tw = bb[2] - bb[0]
        draw.text((cx - 0.5 * tw, cy + max(10.0, lw * 3.2)), item.subtext, fill=col, font=font_sub)


def render_slide_image(
    doc: SlideDocument,
    width_px: int = 1600,
    height_px: int = 900,
    *,
    transparent_bg: bool = False,
) -> Image.Image:
    """Composite all SlideDocument items (2D ChemDraw, 3D renders, pasted PPT images, arrows, text)."""
    rw = max(100, int(width_px))
    rh = max(100, int(height_px))
    bg_rgba = (0, 0, 0, 0) if transparent_bg else ImageColor.getrgb(doc.bg_color or "#ffffff") + (255,)
    canvas = Image.new("RGBA", (rw, rh), bg_rgba)
    draw = ImageDraw.Draw(canvas)

    for it in doc.items:
        x0 = it.x * rw
        y0 = it.y * rh
        iw = max(8, int(round(it.w * rw)))
        ih = max(8, int(round(it.h * rh)))

        if it.kind == "structure_2d" and it.structure_dict:
            struct = Structure2D.from_dict(it.structure_dict)
            st = ChemDrawStyle.from_dict(it.style_dict)
            st.transparent_bg = True
            rendered = render_structure_2d_image(struct, st, width_px=iw, height_px=ih, supersample=2)
            canvas.alpha_composite(rendered, (int(round(x0)), int(round(y0))))

        elif it.kind == "image":
            im = it.get_image()
            if im is not None:
                src_w, src_h = max(1, im.width), max(1, im.height)
                scale = min(iw / src_w, ih / src_h)
                nw, nh = max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))
                resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
                px = int(round(x0 + 0.5 * (iw - nw)))
                py = int(round(y0 + 0.5 * (ih - nh)))
                canvas.alpha_composite(resized, (px, py))

        elif it.kind == "arrow":
            _draw_slide_arrow_pil(draw, x0, y0, float(iw), float(ih), it)

        elif it.kind == "text" and it.text:
            scale_f = max(10, int(round(it.font_pt * (rh / 720.0))))
            f = _load_font(scale_f, bold=True)
            col = ImageColor.getrgb(it.color or "#0f172a") + (255,)
            bb = draw.textbbox((0, 0), it.text, font=f)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            draw.text((x0 + 0.5 * (iw - tw), y0 + 0.5 * (ih - th)), it.text, fill=col, font=f)

    return canvas


def copy_image_to_clipboard(pil_image: Image.Image) -> tuple[bool, str]:
    """Copy a PIL RGBA image onto the OS clipboard (ready to Cmd/Ctrl+V into PowerPoint)."""
    rgba = pil_image.convert("RGBA")
    fd, tmp_png = tempfile.mkstemp(prefix="autochemy_clip_", suffix=".png")
    os.close(fd)
    try:
        rgba.save(tmp_png, format="PNG")
        if sys.platform == "darwin":
            proc = subprocess.run(
                [
                    "osascript",
                    "-e", "on run argv",
                    "-e", "set the clipboard to (read (POSIX file (item 1 of argv)) as «class PNGf»)",
                    "-e", "end run",
                    tmp_png,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=10,
            )
            if proc.returncode == 0:
                return True, "Copied image to macOS clipboard — paste into PowerPoint with Cmd+V."
            return False, (proc.stderr or "osascript clipboard error").strip()

        if os.name == "nt":
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                "$bytes = [System.IO.File]::ReadAllBytes($args[0]); "
                "$msPng = New-Object System.IO.MemoryStream(,$bytes); "
                "$bmp = [System.Drawing.Image]::FromStream((New-Object System.IO.MemoryStream(,$bytes))); "
                "$data = New-Object System.Windows.Forms.DataObject; "
                "$data.SetData('PNG', $false, $msPng); "
                "$data.SetImage($bmp); "
                "[System.Windows.Forms.Clipboard]::SetDataObject($data, $true)"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script, tmp_png],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=10,
            )
            if proc.returncode == 0:
                return True, "Copied transparent PNG to Windows clipboard — paste into PowerPoint with Ctrl+V."
            return False, (proc.stderr or "PowerShell clipboard error").strip()

        # Linux Wayland / X11
        if shutil.which("wl-copy"):
            with open(tmp_png, "rb") as rf:
                proc = subprocess.run(["wl-copy", "--type", "image/png"], stdin=rf, timeout=8)
            if proc.returncode == 0:
                return True, "Copied PNG to Wayland clipboard — paste with Ctrl+V."
        if shutil.which("xclip"):
            proc = subprocess.run(
                ["xclip", "-selection", "clipboard", "-t", "image/png", "-i", tmp_png],
                timeout=8,
            )
            if proc.returncode == 0:
                return True, "Copied PNG to X11 clipboard — paste with Ctrl+V."
        return False, "Install xclip or wl-clipboard on Linux to copy PNG images to clipboard."
    except Exception as exc:
        return False, str(exc)
    finally:
        try:
            os.remove(tmp_png)
        except OSError:
            pass


def paste_from_clipboard(tk_root=None) -> dict | None:
    """Read image (from PowerPoint/screenshot/file) or XYZ text from OS clipboard."""
    if ImageGrab is not None:
        try:
            grabbed = ImageGrab.grabclipboard()
            if isinstance(grabbed, Image.Image):
                return {"kind": "image", "image": grabbed.convert("RGBA"), "label": "Pasted Image"}
            if isinstance(grabbed, list):
                for p in grabbed:
                    if isinstance(p, str) and os.path.isfile(p):
                        try:
                            im = Image.open(p).convert("RGBA")
                            return {"kind": "image", "image": im, "label": os.path.basename(p)}
                        except Exception:
                            pass
        except Exception:
            pass

    # Linux fallback via xclip / wl-paste
    if sys.platform.startswith("linux"):
        for cmd in (["wl-paste", "--type", "image/png"], ["xclip", "-selection", "clipboard", "-t", "image/png", "-o"]):
            if shutil.which(cmd[0]):
                try:
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
                    if proc.returncode == 0 and proc.stdout:
                        im = Image.open(io.BytesIO(proc.stdout)).convert("RGBA")
                        return {"kind": "image", "image": im, "label": "Pasted Image"}
                except Exception:
                    pass

    if tk_root is not None:
        try:
            txt = tk_root.clipboard_get()
            if txt and txt.strip():
                return {"kind": "text", "text": txt.strip()}
        except Exception:
            pass
    return None


def launch_in_reshiki(struct: Structure2D, style: ChemDrawStyle | None = None, parent=None) -> tuple[bool, str]:
    """Export ACS 1996 .cdxml and open in user's installed ReShiki desktop app."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(repo_root, "AutoChemy_User_Data", "chemdraw_exports")
    os.makedirs(out_dir, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", (struct.title or "molecule").strip()).strip("._") or "molecule"
    cdxml_path = os.path.join(out_dir, f"{safe_stem}.cdxml")

    cdxml_str = export_structure_2d_cdxml(struct, style)
    with open(cdxml_path, "w", encoding="utf-8") as fh:
        fh.write(cdxml_str)

    exe = SoftwareManager.get_reshiki_path()
    if exe:
        try:
            subprocess.Popen([exe, cdxml_path], cwd=out_dir)
            return True, f"Opened {os.path.basename(cdxml_path)} in ReShiki."
        except Exception as exc:
            return False, f"Saved {cdxml_path}, but failed to launch ReShiki: {exc}"

    if parent is not None:
        try:
            import tkinter as tk
            from tkinter import filedialog, messagebox

            ans = messagebox.askyesnocancel(
                "ReShiki Not Found",
                f"Saved editable ChemDraw XML to:\n{cdxml_path}\n\n"
                "ReShiki (free, MIT/Apache-2.0 ChemDraw alternative) was not detected on this PC.\n\n"
                "• Click YES to locate ReShiki executable manually\n"
                "• Click NO to open https://reshiki.com to download it",
                parent=parent,
            )
            if ans is True:
                picked = filedialog.askopenfilename(title="Locate ReShiki Executable", parent=parent)
                if picked:
                    resolved = SoftwareManager.set_reshiki_path(picked)
                    if resolved:
                        subprocess.Popen([resolved, cdxml_path], cwd=out_dir)
                        return True, f"Opened {os.path.basename(cdxml_path)} in ReShiki."
            elif ans is False:
                webbrowser.open("https://reshiki.com")
        except Exception:
            pass
    return False, f"Saved editable .cdxml to {cdxml_path}"


def new_item_id() -> str:
    return uuid.uuid4().hex[:10]
