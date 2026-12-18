"""CYLview26-class publication molecular renderer (C++17 accelerated + NumPy fallback).

Produces publication-grade 3D molecular figures with:
- 3-light studio shading & analytic soft cast shadows
- Depth-buffer screen-space ambient occlusion (SSAO)
- Crisp silhouette & depth-jump outlines
- Depth fog & depth-of-field focal blur (with atom focus lock)
- All 10 chemical bond styles (single, double, triple, dashed TS, dotted NCI,
  dative coordination arrow, haptic eta-n centroid, thin, dynamic tapered, Newman)
- Automatic H-bond & short NCI contact detection
- Smart C-H / spectator cleanup, shareable .style files, and 300/600 DPI PNG export
"""

from __future__ import annotations

import ctypes as ct
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import platform
import sys
import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from modules.cylview_bridge import _format_element_symbol, rotation_matrix_from_acv

SCENE_SCHEMA_VERSION = 1
STYLE_SCHEMA_VERSION = "autochemy-style-v1"

EXPORT_FORMATS: dict[str, tuple[str, str]] = {
    "PNG (.png)": ("png", ".png"),
    "TIFF LZW (.tif)": ("tiff_lzw", ".tif"),
    "TIFF Uncompressed (.tif)": ("tiff_raw", ".tif"),
    "PDF Print (.pdf)": ("pdf", ".pdf"),
    "JPEG High (.jpg)": ("jpeg", ".jpg"),
}

CYLVIEW_ELEMENT_COLORS: dict[str, str] = {
    "H": "#f8fafc",
    "C": "#cfd6de",
    "N": "#3b66f5",
    "O": "#e11d48",
    "S": "#f2cf33",
    "P": "#f59231",
    "F": "#7ee068",
    "CL": "#34cf56",
    "BR": "#b84a39",
    "I": "#9333ea",
    "B": "#f5a9a9",
    "SI": "#deb085",
    "LI": "#b980f2",
    "NA": "#d8b4fe",
    "K": "#8f5ce6",
    "MG": "#6fdc68",
    "CA": "#68d460",
    "TI": "#9fa6b2",
    "V": "#9ca0ab",
    "CR": "#7d99cc",
    "MN": "#9678c4",
    "FE": "#df7d46",
    "CO": "#e48697",
    "NI": "#4ec756",
    "CU": "#d28b45",
    "ZN": "#848fc9",
    "RU": "#2e8b8b",
    "RH": "#1f7d8c",
    "PD": "#14b8d4",
    "AG": "#c6ccd4",
    "IR": "#306a99",
    "PT": "#cbd1dc",
    "AU": "#f6c933",
    "HG": "#b4b7c7",
}

COVALENT_RADII: dict[str, float] = {
    "H": 0.31, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57,
    "P": 1.07, "S": 1.05, "CL": 1.02, "BR": 1.20, "I": 1.39,
    "B": 0.84, "SI": 1.11, "LI": 1.28, "NA": 1.66, "K": 2.03,
    "MG": 1.41, "CA": 1.76, "TI": 1.60, "V": 1.22, "CR": 1.18,
    "MN": 1.17, "FE": 1.16, "CO": 1.11, "NI": 1.10, "CU": 1.12,
    "ZN": 1.18, "RU": 1.25, "RH": 1.25, "PD": 1.39, "AG": 1.45,
    "CD": 1.44, "IR": 1.36, "PT": 1.36, "AU": 1.36, "HG": 1.32,
}

VDW_RADII: dict[str, float] = {
    "H": 1.20, "C": 1.70, "N": 1.55, "O": 1.52, "F": 1.47,
    "P": 1.80, "S": 1.80, "CL": 1.75, "BR": 1.85, "I": 1.98,
    "B": 1.92, "SI": 2.10, "FE": 2.05, "CO": 2.00, "NI": 1.97,
    "CU": 1.96, "ZN": 2.01, "RU": 2.05, "RH": 2.00, "PD": 2.05,
    "IR": 2.05, "PT": 2.05, "AU": 2.10,
}

DISPLAY_RADII: dict[str, float] = {
    "H": 5.2, "C": 9.6, "N": 9.4, "O": 9.2, "F": 9.0,
    "P": 10.6, "S": 10.4, "CL": 10.2, "BR": 10.8, "I": 11.2,
    "B": 9.2, "SI": 10.6, "MN": 11.2, "FE": 11.5, "CO": 11.3,
    "NI": 1.3 if False else 11.3, "CU": 11.5, "ZN": 11.3, "RU": 11.8, "RH": 11.8,
    "PD": 12.1, "AG": 12.1, "CD": 12.1, "IR": 12.2, "PT": 12.3,
    "AU": 12.5, "HG": 12.3,
}

METALS = {
    "LI", "NA", "K", "MG", "CA", "TI", "V", "CR", "MN", "FE", "CO", "NI",
    "CU", "ZN", "RU", "RH", "PD", "AG", "CD", "IR", "PT", "AU", "HG", "PB", "BI",
}

BOND_KIND_LABELS: dict[str, str] = {
    "single": "Full (Single)",
    "double": "Double",
    "triple": "Triple",
    "ts": "TS (Dashed)",
    "nci": "Interaction (Dotted)",
    "dative": "Dative (Arrow)",
    "haptic": "Haptic (ηⁿ Centroid)",
    "thin": "Thin",
    "dynamic": "Dynamic (Tapered)",
    "newman": "Newman",
}

STYLE_PRESETS: dict[str, dict] = {
    "journal_pearl": {
        "label": "Journal Publication (CYLview Pearl)",
        "ambient": 0.60,
        "key": 0.46,
        "fill": 0.22,
        "spec_strength": 0.44,
        "spec_power": 36.0,
        "rim_dark": 0.18,
        "ao_strength": 0.26,
        "outline_strength": 0.30,
        "outline_width_px": 0.9,
        "shadow_strength": 0.18,
        "shadow_softness": 0.75,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#64748b",
        "bg_color": "#ffffff",
        "label_color": "#0f172a",
        "bond_tint": 0.14,
        "saturation": 0.96,
        "bond_color_mode": "metallic_grey",
        "hydrogen_mode": "frosted_ch",
        "label_style": "journal_arrow",
    },
    "cylview_classic": {
        "label": "Publication Classic (CYLview-inspired)",
        "ambient": 0.56,
        "key": 0.50,
        "fill": 0.18,
        "spec_strength": 0.34,
        "spec_power": 28.0,
        "rim_dark": 0.28,
        "ao_strength": 0.44,
        "outline_strength": 0.85,
        "outline_width_px": 1.2,
        "shadow_strength": 0.32,
        "shadow_softness": 0.55,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#111827",
        "bg_color": "#ffffff",
        "label_color": "#111827",
        "bond_tint": 0.14,
        "saturation": 0.94,
    },
    "houk_matte": {
        "label": "Houk-Style Matte",
        "ambient": 0.64,
        "key": 0.42,
        "fill": 0.22,
        "spec_strength": 0.08,
        "spec_power": 12.0,
        "rim_dark": 0.22,
        "ao_strength": 0.54,
        "outline_strength": 0.92,
        "outline_width_px": 1.4,
        "shadow_strength": 0.22,
        "shadow_softness": 0.70,
        "fog_density": 0.22,
        "dof_strength": 0.0,
        "outline_color": "#0f172a",
        "bg_color": "#ffffff",
        "label_color": "#0f172a",
        "bond_tint": 0.10,
        "saturation": 0.84,
    },
    "soft_studio": {
        "label": "Soft Studio Shadows",
        "ambient": 0.50,
        "key": 0.56,
        "fill": 0.22,
        "spec_strength": 0.38,
        "spec_power": 30.0,
        "rim_dark": 0.26,
        "ao_strength": 0.42,
        "outline_strength": 0.78,
        "outline_width_px": 1.1,
        "shadow_strength": 0.52,
        "shadow_softness": 0.60,
        "fog_density": 0.14,
        "dof_strength": 0.25,
        "outline_color": "#111827",
        "bg_color": "#ffffff",
        "label_color": "#111827",
        "bond_tint": 0.14,
        "saturation": 0.95,
    },
    "cylview_matte": {
        "label": "CYLview Matte",
        "ambient": 0.62,
        "key": 0.44,
        "fill": 0.20,
        "spec_strength": 0.10,
        "spec_power": 14.0,
        "rim_dark": 0.22,
        "ao_strength": 0.50,
        "outline_strength": 0.90,
        "outline_width_px": 1.3,
        "shadow_strength": 0.26,
        "shadow_softness": 0.65,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#0f172a",
        "bg_color": "#ffffff",
        "label_color": "#0f172a",
        "bond_tint": 0.12,
        "saturation": 0.88,
    },
    "glossy_studio": {
        "label": "Glossy Studio",
        "ambient": 0.48,
        "key": 0.56,
        "fill": 0.22,
        "spec_strength": 0.58,
        "spec_power": 42.0,
        "rim_dark": 0.34,
        "ao_strength": 0.38,
        "outline_strength": 0.72,
        "outline_width_px": 1.0,
        "shadow_strength": 0.42,
        "shadow_softness": 0.45,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#111827",
        "bg_color": "#ffffff",
        "label_color": "#111827",
        "bond_tint": 0.16,
        "saturation": 1.0,
    },
    "pastel_journal": {
        "label": "Pastel Journal",
        "ambient": 0.66,
        "key": 0.38,
        "fill": 0.22,
        "spec_strength": 0.18,
        "spec_power": 18.0,
        "rim_dark": 0.16,
        "ao_strength": 0.36,
        "outline_strength": 0.82,
        "outline_width_px": 1.2,
        "shadow_strength": 0.20,
        "shadow_softness": 0.75,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#1e293b",
        "bg_color": "#ffffff",
        "label_color": "#1e293b",
        "bond_tint": 0.10,
        "saturation": 0.76,
    },
    "dark_slide": {
        "label": "Dark Slide",
        "ambient": 0.54,
        "key": 0.52,
        "fill": 0.20,
        "spec_strength": 0.38,
        "spec_power": 28.0,
        "rim_dark": 0.20,
        "ao_strength": 0.40,
        "outline_strength": 0.65,
        "outline_width_px": 1.1,
        "shadow_strength": 0.40,
        "shadow_softness": 0.55,
        "fog_density": 0.0,
        "dof_strength": 0.0,
        "outline_color": "#020617",
        "bg_color": "#0f172a",
        "label_color": "#f8fafc",
        "bond_tint": 0.14,
        "saturation": 0.96,
    },
}

JOURNAL_PRESETS: dict[str, float] = {
    "ACS Single Column (3.25 in)": 3.25,
    "ACS Double Column (7.00 in)": 7.00,
    "RSC Single Column (3.27 in)": 3.27,
    "Square Figure (4.00 in)": 4.00,
    "Presentation Wide (6.00 in)": 6.00,
}


# ------------------------------------------------------------------
# C++17 Native Engine Loader
# ------------------------------------------------------------------
_CPP_RENDER_FN = None
_CPP_LOAD_ATTEMPTED = False


def load_cpp_engine():
    """Load the compiled C++17 publication_engine shared library if present."""
    global _CPP_RENDER_FN, _CPP_LOAD_ATTEMPTED
    if _CPP_LOAD_ATTEMPTED:
        return _CPP_RENDER_FN
    _CPP_LOAD_ATTEMPTED = True

    plat = sys.platform
    if plat.startswith("linux"):
        plat = "linux"
    arch = (platform.machine() or "x86_64").lower()
    ext = ".dylib" if plat == "darwin" else (".dll" if os.name == "nt" else ".so")
    here = Path(__file__).resolve().parent

    candidates = [
        here / f"publication_engine_{plat}_{arch}{ext}",
        here / f"publication_engine{ext}",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            lib = ct.CDLL(str(path))
            fn = lib.render_scene_cpp
            vp = ct.c_void_p
            ci = ct.c_int
            fn.argtypes = [vp, ci, vp, ci, vp, ci, vp, ci, ci, vp]
            fn.restype = ci
            _CPP_RENDER_FN = fn
            break
        except (OSError, AttributeError):
            continue
    return _CPP_RENDER_FN


def get_active_engine_name() -> str:
    return "C++17 Fast" if load_cpp_engine() is not None else "NumPy"


# ------------------------------------------------------------------
# Data Model & Scene Persistence
# ------------------------------------------------------------------
@dataclass
class CameraState:
    yaw: float = 0.35
    pitch: float = 0.25
    roll: float = 0.0
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0

    @classmethod
    def from_dict(cls, data: dict | None) -> "CameraState":
        if not isinstance(data, dict):
            return cls()
        return cls(
            yaw=float(data.get("yaw", 0.35)),
            pitch=float(data.get("pitch", 0.25)),
            roll=float(data.get("roll", 0.0)),
            zoom=float(data.get("zoom", 1.0)),
            pan_x=float(data.get("pan_x", 0.0)),
            pan_y=float(data.get("pan_y", 0.0)),
        )


@dataclass
class LightSource:
    enabled: bool = True
    azimuth: float = -38.0
    elevation: float = 45.0
    intensity: float = 0.58
    color: str = "#ffffff"
    cast_shadow: bool = True

    def direction_vec(self) -> tuple[float, float, float]:
        az = math.radians(float(self.azimuth))
        el = math.radians(float(self.elevation))
        ce = math.cos(el)
        lx = ce * math.sin(az)
        ly = math.sin(el)
        lz = ce * math.cos(az)
        norm = math.sqrt(lx * lx + ly * ly + lz * lz) or 1.0
        return (lx / norm, ly / norm, lz / norm)

    @classmethod
    def from_dict(cls, data: dict | None) -> "LightSource":
        if not isinstance(data, dict):
            return cls()
        return cls(
            enabled=bool(data.get("enabled", True)),
            azimuth=float(data.get("azimuth", -38.0)),
            elevation=float(data.get("elevation", 45.0)),
            intensity=float(data.get("intensity", 0.58)),
            color=str(data.get("color", "#ffffff")),
            cast_shadow=bool(data.get("cast_shadow", True)),
        )


def default_lights() -> list[LightSource]:
    return [
        LightSource(enabled=True, azimuth=-38.0, elevation=45.0, intensity=0.58, color="#ffffff", cast_shadow=True),
        LightSource(enabled=True, azimuth=62.0, elevation=-22.0, intensity=0.22, color="#e0f2fe", cast_shadow=False),
        LightSource(enabled=True, azimuth=135.0, elevation=32.0, intensity=0.14, color="#fff7ed", cast_shadow=False),
    ]


@dataclass
class TSBond:
    i: int
    j: int
    color: str = "#e11d48"
    dashes: int = 6
    radius_scale: float = 0.52

    @classmethod
    def from_dict(cls, data: dict) -> "TSBond":
        return cls(
            i=int(data["i"]),
            j=int(data["j"]),
            color=str(data.get("color", "#e11d48")),
            dashes=max(2, int(data.get("dashes", 6))),
            radius_scale=float(data.get("radius_scale", 0.52)),
        )


@dataclass
class StyledBond:
    i: int
    j: int
    kind: str = "ts"
    color: str = "#e11d48"
    dashes: int = 6
    radius_scale: float = 0.55
    haptic_atoms: list[int] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "StyledBond":
        return cls(
            i=int(data["i"]),
            j=int(data.get("j", data["i"])),
            kind=str(data.get("kind", "ts")),
            color=str(data.get("color", "#e11d48")),
            dashes=max(2, int(data.get("dashes", 6))),
            radius_scale=float(data.get("radius_scale", 0.55)),
            haptic_atoms=[int(a) for a in (data.get("haptic_atoms") or [])],
        )


@dataclass
class MeasurementLabel:
    kind: str  # "distance" | "angle" | "dihedral"
    atoms: list[int]
    offset_x: float = 0.0
    offset_y: float = -0.06
    custom_text: str = ""
    show_leader: bool = True
    color: str = "#111827"

    @classmethod
    def from_dict(cls, data: dict) -> "MeasurementLabel":
        return cls(
            kind=str(data.get("kind", "distance")),
            atoms=[int(a) for a in data.get("atoms", [])],
            offset_x=float(data.get("offset_x", 0.0)),
            offset_y=float(data.get("offset_y", -0.06)),
            custom_text=str(data.get("custom_text", "")),
            show_leader=bool(data.get("show_leader", True)),
            color=str(data.get("color", "#111827")),
        )


@dataclass
class RenderStyle:
    preset: str = "cylview_classic"
    atom_scale: float = 1.0
    bond_radius_scale: float = 1.0
    h_scale: float = 0.65
    hydrogen_mode: str = "all"  # "all" | "hide_ch" | "hide_all"
    spectator_atoms: list[int] = field(default_factory=list)
    spectator_mode: str = "fade"  # "fade" | "wireframe"
    spectator_opacity: float = 0.28
    ao_strength: float = 0.44
    outline_strength: float = 0.85
    outline_width_px: float = 1.2
    transparent_bg: bool = False
    bg_color: str = "#ffffff"
    element_colors: dict[str, str] = field(default_factory=dict)
    label_font_pt: int = 13
    show_atom_labels: bool = False
    show_atom_numbers: bool = False
    # Phase 2A additions
    lights: list[LightSource] = field(default_factory=default_lights)
    shadow_strength: float = 0.32
    shadow_softness: float = 0.55
    fog_density: float = 0.0
    fog_focus_offset: float = 0.0
    dof_strength: float = 0.0
    focus_atom: int | None = None
    perspective: float = 0.0
    auto_hbonds: bool = False
    hbond_color: str = "#0284c7"
    auto_nci: bool = False
    nci_color: str = "#9333ea"
    bond_color_mode: str = "metallic_grey"  # "metallic_grey" | "split_atom"
    atom_label_mode: str = "essential"  # "off" | "essential" | "highlighted" | "all" | "all_numbers" | "custom"
    custom_labeled_atoms: list[int] = field(default_factory=list)
    label_style: str = "journal_arrow"  # "journal_arrow" | "pill_badge" | "clean_text"
    arrow_color: str = "#1d5f8a"

    def apply_preset(self, preset_key: str) -> None:
        cfg = STYLE_PRESETS.get(preset_key)
        if not cfg:
            return
        self.preset = preset_key
        self.ao_strength = float(cfg["ao_strength"])
        self.outline_strength = float(cfg["outline_strength"])
        self.outline_width_px = float(cfg["outline_width_px"])
        self.shadow_strength = float(cfg.get("shadow_strength", 0.32))
        self.shadow_softness = float(cfg.get("shadow_softness", 0.55))
        self.fog_density = float(cfg.get("fog_density", 0.0))
        self.dof_strength = float(cfg.get("dof_strength", 0.0))
        self.bg_color = str(cfg["bg_color"])
        if "bond_color_mode" in cfg:
            self.bond_color_mode = str(cfg["bond_color_mode"])
        if "hydrogen_mode" in cfg:
            self.hydrogen_mode = str(cfg["hydrogen_mode"])
        if "label_style" in cfg:
            self.label_style = str(cfg["label_style"])

    def to_style_dict(self) -> dict:
        data = asdict(self)
        data["format"] = STYLE_SCHEMA_VERSION
        return data

    def save_style_file(self, path: str) -> str:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_style_dict(), handle, indent=2, ensure_ascii=False)
        return path

    @classmethod
    def load_style_file(cls, path: str) -> "RenderStyle":
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict | None) -> "RenderStyle":
        if not isinstance(data, dict):
            return cls()
        raw_lights = data.get("lights")
        lights = (
            [LightSource.from_dict(item) for item in raw_lights[:3]]
            if isinstance(raw_lights, list) and raw_lights
            else default_lights()
        )
        while len(lights) < 3:
            lights.append(default_lights()[len(lights)])
        focus_atom_raw = data.get("focus_atom")
        focus_atom = int(focus_atom_raw) if focus_atom_raw is not None else None
        show_lbl = bool(data.get("show_atom_labels", False))
        show_num = bool(data.get("show_atom_numbers", False))
        if "atom_label_mode" in data:
            atom_label_mode = str(data.get("atom_label_mode", "essential"))
        elif show_lbl and show_num:
            atom_label_mode = "all_numbers"
        elif show_lbl:
            atom_label_mode = "all"
        else:
            atom_label_mode = "off"
        return cls(
            preset=str(data.get("preset", "cylview_classic")),
            atom_scale=float(data.get("atom_scale", 1.0)),
            bond_radius_scale=float(data.get("bond_radius_scale", 1.0)),
            h_scale=float(data.get("h_scale", 0.65)),
            hydrogen_mode=str(data.get("hydrogen_mode", "all")),
            spectator_atoms=[int(a) for a in data.get("spectator_atoms", [])],
            spectator_mode=str(data.get("spectator_mode", "fade")),
            spectator_opacity=float(data.get("spectator_opacity", 0.28)),
            ao_strength=float(data.get("ao_strength", 0.44)),
            outline_strength=float(data.get("outline_strength", 0.85)),
            outline_width_px=float(data.get("outline_width_px", 1.2)),
            transparent_bg=bool(data.get("transparent_bg", False)),
            bg_color=str(data.get("bg_color", "#ffffff")),
            element_colors={str(k).upper(): str(v) for k, v in (data.get("element_colors") or {}).items()},
            label_font_pt=int(data.get("label_font_pt", 13)),
            show_atom_labels=show_lbl,
            show_atom_numbers=show_num,
            lights=lights,
            shadow_strength=float(data.get("shadow_strength", 0.32)),
            shadow_softness=float(data.get("shadow_softness", 0.55)),
            fog_density=float(data.get("fog_density", 0.0)),
            fog_focus_offset=float(data.get("fog_focus_offset", 0.0)),
            dof_strength=float(data.get("dof_strength", 0.0)),
            focus_atom=focus_atom,
            perspective=float(data.get("perspective", 0.0)),
            auto_hbonds=bool(data.get("auto_hbonds", False)),
            hbond_color=str(data.get("hbond_color", "#0284c7")),
            auto_nci=bool(data.get("auto_nci", False)),
            nci_color=str(data.get("nci_color", "#9333ea")),
            bond_color_mode=str(data.get("bond_color_mode", "metallic_grey")),
            atom_label_mode=atom_label_mode,
            custom_labeled_atoms=[int(a) for a in (data.get("custom_labeled_atoms") or [])],
            label_style=str(data.get("label_style", "journal_arrow")),
            arrow_color=str(data.get("arrow_color", "#1d5f8a")),
        )


def detect_bonds(rows) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    """Detect covalent bonds and approximate bond orders matching AutoChemyViewer."""
    coords = [(float(x), float(y), float(z)) for _, x, y, z in (rows or [])]
    elems = [str(sym).upper() for sym, *_ in (rows or [])]
    bonds: list[tuple[int, int]] = []
    bond_orders: dict[tuple[int, int], int] = {}

    for i in range(len(coords)):
        xi, yi, zi = coords[i]
        ei = elems[i]
        ri = COVALENT_RADII.get(ei, 0.77)
        for j in range(i + 1, len(coords)):
            xj, yj, zj = coords[j]
            ej = elems[j]
            rj = COVALENT_RADII.get(ej, 0.77)
            d = math.sqrt((xi - xj) ** 2 + (yi - yj) ** 2 + (zi - zj) ** 2)
            if ei in METALS and ej in METALS:
                f, cap = 1.18, 3.00
            elif ei in METALS or ej in METALS:
                f, cap = 1.22, 2.45
            else:
                f, cap = 1.13, 1.90
            if ei == "H" or ej == "H":
                f, cap = min(f, 1.08), min(cap, 1.25)
            if 0.45 < d <= min(cap, f * (ri + rj)):
                bonds.append((i, j))
                bo = 1
                if ei not in METALS and ej not in METALS and ei != "H" and ej != "H":
                    ref = max(0.8, ri + rj)
                    ratio = d / ref
                    if ratio <= 0.80:
                        bo = 3
                    elif ratio <= 0.90:
                        bo = 2
                bond_orders[(i, j)] = bo
    return bonds, bond_orders


def detect_noncovalent_contacts(
    rows,
    bonds: list[tuple[int, int]],
    *,
    include_hbonds: bool = True,
    include_nci: bool = True,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Detect hydrogen bonds (D-H...A) and short non-covalent heavy-atom contacts."""
    n = len(rows or [])
    if n < 2:
        return [], []

    coords = np.array([[float(x), float(y), float(z)] for _, x, y, z in rows], dtype=float)
    elems = [str(r[0]).upper() for r in rows]

    adj: list[set[int]] = [set() for _ in range(n)]
    bonded_pairs: set[tuple[int, int]] = set()
    for i, j in bonds:
        if 0 <= i < n and 0 <= j < n:
            adj[i].add(j)
            adj[j].add(i)
            bonded_pairs.add((min(i, j), max(i, j)))

    hbonds: list[tuple[int, int]] = []
    nci_pairs: list[tuple[int, int]] = []
    h_acceptors = {"N", "O", "F", "S", "CL"}

    if include_hbonds:
        h_seen: set[tuple[int, int]] = set()
        for h_idx in range(n):
            if elems[h_idx] != "H":
                continue
            donors = [d for d in adj[h_idx] if elems[d] in h_acceptors]
            if not donors:
                continue
            p_h = coords[h_idx]
            for d_idx in donors:
                v_hd = coords[d_idx] - p_h
                len_hd = float(np.linalg.norm(v_hd))
                if len_hd < 1.0e-6:
                    continue
                for a_idx in range(n):
                    if a_idx == d_idx or a_idx == h_idx or elems[a_idx] not in h_acceptors:
                        continue
                    pair = (min(h_idx, a_idx), max(h_idx, a_idx))
                    if pair in bonded_pairs or pair in h_seen:
                        continue
                    v_ha = coords[a_idx] - p_h
                    dist_ha = float(np.linalg.norm(v_ha))
                    if not (1.40 <= dist_ha <= 2.65):
                        continue
                    cos_ang = float(np.clip(np.dot(v_hd, v_ha) / (len_hd * dist_ha), -1.0, 1.0))
                    ang = math.degrees(math.acos(cos_ang))
                    if ang >= 115.0:
                        h_seen.add(pair)
                        hbonds.append(pair)

    if include_nci:
        # Exclude 1-2 and 1-3 pairs (separated by <= 2 covalent hops)
        near_cov: set[tuple[int, int]] = set(bonded_pairs)
        for center in range(n):
            nbrs = list(adj[center])
            for a_i in range(len(nbrs)):
                for b_i in range(a_i + 1, len(nbrs)):
                    u, v = nbrs[a_i], nbrs[b_i]
                    near_cov.add((min(u, v), max(u, v)))

        for i in range(n):
            if elems[i] == "H":
                continue
            ri = VDW_RADII.get(elems[i], 1.75)
            for j in range(i + 1, n):
                if elems[j] == "H":
                    continue
                if (i, j) in near_cov:
                    continue
                rj = VDW_RADII.get(elems[j], 1.75)
                dist = float(np.linalg.norm(coords[j] - coords[i]))
                if 1.80 <= dist <= 0.88 * (ri + rj):
                    nci_pairs.append((i, j))

    return hbonds, nci_pairs


def align_camera_newman(rows, i: int, j: int, *, zoom: float = 1.0) -> CameraState:
    """Compute CameraState looking down the i -> j bond vector (Newman projection)."""
    if not rows or i < 0 or j < 0 or i >= len(rows) or j >= len(rows) or i == j:
        return CameraState(zoom=zoom)
    pi = np.array(rows[i][1:], dtype=float)
    pj = np.array(rows[j][1:], dtype=float)
    # Direction from front atom i toward rear atom j should map to -Z in camera space,
    # so vector u = (pi - pj) / ||pi - pj|| maps to +Z.
    u = pi - pj
    norm = float(np.linalg.norm(u))
    if norm < 1.0e-9:
        return CameraState(zoom=zoom)
    ux, uy, uz = u / norm
    pitch = math.asin(float(np.clip(uy, -1.0, 1.0)))
    yaw = math.atan2(-ux, uz)
    return CameraState(yaw=yaw, pitch=pitch, roll=0.0, zoom=zoom)


def compute_measurement_value(rows, kind: str, atoms: list[int]) -> tuple[float, str]:
    """Compute geometric measurement value and formatted label text."""
    coords = [(float(x), float(y), float(z)) for _, x, y, z in (rows or [])]
    if kind == "distance" and len(atoms) >= 2:
        p1 = np.array(coords[atoms[0]], dtype=float)
        p2 = np.array(coords[atoms[1]], dtype=float)
        val = float(np.linalg.norm(p2 - p1))
        return val, f"{val:.2f} Å"

    if kind == "angle" and len(atoms) >= 3:
        p1 = np.array(coords[atoms[0]], dtype=float)
        p2 = np.array(coords[atoms[1]], dtype=float)
        p3 = np.array(coords[atoms[2]], dtype=float)
        v1 = p1 - p2
        v2 = p3 - p2
        n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if n1 > 1.0e-9 and n2 > 1.0e-9:
            cos_a = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
            val = math.degrees(math.acos(cos_a))
            return val, f"{val:.1f}°"
        return 0.0, "0.0°"

    if kind == "dihedral" and len(atoms) >= 4:
        p1 = np.array(coords[atoms[0]], dtype=float)
        p2 = np.array(coords[atoms[1]], dtype=float)
        p3 = np.array(coords[atoms[2]], dtype=float)
        p4 = np.array(coords[atoms[3]], dtype=float)
        b1 = p2 - p1
        b2 = p3 - p2
        b3 = p4 - p3
        n1 = np.cross(b1, b2)
        n2 = np.cross(b2, b3)
        l1, l2, lb = np.linalg.norm(n1), np.linalg.norm(n2), np.linalg.norm(b2)
        if l1 > 1.0e-9 and l2 > 1.0e-9 and lb > 1.0e-9:
            n1 /= l1
            n2 /= l2
            b2u = b2 / lb
            m1 = np.cross(n1, b2u)
            val = math.degrees(math.atan2(float(np.dot(m1, n2)), float(np.dot(n1, n2))))
            return val, f"{val:.1f}°"
        return 0.0, "0.0°"

    return 0.0, ""


@dataclass
class PublicationScene:
    title: str = "Untitled Structure"
    source_path: str = ""
    rows: list[tuple[str, float, float, float]] = field(default_factory=list)
    bonds: list[tuple[int, int]] = field(default_factory=list)
    bond_orders: dict[tuple[int, int], int] = field(default_factory=dict)
    ts_bonds: list[TSBond] = field(default_factory=list)
    styled_bonds: list[StyledBond] = field(default_factory=list)
    measurements: list[MeasurementLabel] = field(default_factory=list)
    camera: CameraState = field(default_factory=CameraState)
    style: RenderStyle = field(default_factory=RenderStyle)

    def __post_init__(self) -> None:
        self.rows = [(str(s), float(x), float(y), float(z)) for s, x, y, z in (self.rows or [])]
        if self.rows and not self.bonds and not self.styled_bonds:
            self.bonds, auto_orders = detect_bonds(self.rows)
            if not self.bond_orders:
                self.bond_orders = auto_orders
        else:
            self.bonds = [(int(i), int(j)) for i, j in (self.bonds or [])]
            norm_orders: dict[tuple[int, int], int] = {}
            for k, v in (self.bond_orders or {}).items():
                norm_orders[(int(k[0]), int(k[1]))] = int(v)
            self.bond_orders = norm_orders

    def to_dict(self) -> dict:
        return {
            "version": SCENE_SCHEMA_VERSION,
            "title": self.title,
            "source_path": self.source_path,
            "rows": [[s, x, y, z] for s, x, y, z in self.rows],
            "bonds": [[int(i), int(j)] for i, j in self.bonds],
            "bond_orders": [
                [int(i), int(j), int(order)] for (i, j), order in self.bond_orders.items()
            ],
            "ts_bonds": [asdict(ts) for ts in self.ts_bonds],
            "styled_bonds": [asdict(sb) for sb in self.styled_bonds],
            "measurements": [asdict(m) for m in self.measurements],
            "camera": asdict(self.camera),
            "style": asdict(self.style),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PublicationScene":
        rows = [(str(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in (data.get("rows") or [])]
        bonds = [(int(b[0]), int(b[1])) for b in (data.get("bonds") or [])]
        bond_orders: dict[tuple[int, int], int] = {}
        raw_orders = data.get("bond_orders") or []
        if isinstance(raw_orders, list):
            for entry in raw_orders:
                bond_orders[(int(entry[0]), int(entry[1]))] = int(entry[2])
        elif isinstance(raw_orders, dict):
            for k, v in raw_orders.items():
                parts = str(k).split(",")
                if len(parts) == 2:
                    bond_orders[(int(parts[0]), int(parts[1]))] = int(v)

        ts_bonds = [TSBond.from_dict(item) for item in (data.get("ts_bonds") or [])]
        styled_bonds = [StyledBond.from_dict(item) for item in (data.get("styled_bonds") or [])]
        measurements = [MeasurementLabel.from_dict(item) for item in (data.get("measurements") or [])]
        camera = CameraState.from_dict(data.get("camera"))
        style = RenderStyle.from_dict(data.get("style"))
        return cls(
            title=str(data.get("title", "Untitled Structure")),
            source_path=str(data.get("source_path", "")),
            rows=rows,
            bonds=bonds,
            bond_orders=bond_orders,
            ts_bonds=ts_bonds,
            styled_bonds=styled_bonds,
            measurements=measurements,
            camera=camera,
            style=style,
        )

    def save_json(self, path: str) -> str:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, ensure_ascii=False)
        return path

    @classmethod
    def load_json(cls, path: str) -> "PublicationScene":
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls.from_dict(data)


# ------------------------------------------------------------------
# Helpers & Geometry Buffers
# ------------------------------------------------------------------
def _rgb_tuple(color_str: str, fallback: tuple[int, int, int] = (160, 168, 178)) -> np.ndarray:
    try:
        rgb = ImageColor.getrgb(color_str)[:3]
        return np.array(rgb, dtype=np.float32)
    except Exception:
        return np.array(fallback, dtype=np.float32)


def _adjust_saturation(rgb: np.ndarray, sat: float) -> np.ndarray:
    if abs(sat - 1.0) < 1.0e-3:
        return rgb
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return np.clip(lum + (rgb - lum) * sat, 0.0, 255.0)


def _load_font(size_px: int, bold: bool = False) -> ImageFont.ImageFont:
    size_px = max(8, int(size_px))
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold else "C:\\Windows\\Fonts\\arial.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path) or os.sep not in path:
            try:
                return ImageFont.truetype(path, size=size_px)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size_px)
    except TypeError:
        return ImageFont.load_default()


def _protected_atom_set(scene: PublicationScene) -> set[int]:
    protected: set[int] = set()
    for ts in scene.ts_bonds:
        protected.add(ts.i)
        protected.add(ts.j)
    for sb in scene.styled_bonds:
        protected.add(sb.i)
        protected.add(sb.j)
        protected.update(sb.haptic_atoms)
    for m in scene.measurements:
        protected.update(m.atoms)
    if scene.style.focus_atom is not None:
        protected.add(scene.style.focus_atom)
    for a in scene.style.custom_labeled_atoms or []:
        protected.add(int(a))
    return protected


def _ch_hydrogen_mask(scene: PublicationScene) -> list[bool]:
    """Return True for non-polar C-H hydrogens that are not protected by TS/labels."""
    n = len(scene.rows)
    ch_h = [False] * n
    protected = _protected_atom_set(scene)
    neighbors: dict[int, list[int]] = {i: [] for i in range(n)}
    for i, j in scene.bonds:
        if 0 <= i < n and 0 <= j < n:
            neighbors[i].append(j)
            neighbors[j].append(i)
    elems = [str(r[0]).upper() for r in scene.rows]
    for i in range(n):
        if elems[i] != "H" or i in protected:
            continue
        nbrs = neighbors.get(i, [])
        if nbrs and all(elems[k] == "C" for k in nbrs):
            ch_h[i] = True
    return ch_h


def _visible_atom_mask(scene: PublicationScene) -> list[bool]:
    n = len(scene.rows)
    visible = [True] * n
    mode = (scene.style.hydrogen_mode or "all").lower()
    if mode in ("all", "frosted_ch"):
        return visible

    protected = _protected_atom_set(scene)
    ch_h = _ch_hydrogen_mask(scene)
    elems = [str(r[0]).upper() for r in scene.rows]
    for i in range(n):
        if elems[i] != "H" or i in protected:
            continue
        if mode == "hide_all":
            visible[i] = False
        elif mode == "hide_ch" and ch_h[i]:
            visible[i] = False
    return visible


def select_essential_label_atoms(
    scene: PublicationScene,
    sz: np.ndarray | list[float] | None = None,
    visible: list[bool] | None = None,
    frosted_ch: list[bool] | None = None,
) -> dict[int, str]:
    """Choose atom indices and formatted labels according to style.atom_label_mode."""
    n = len(scene.rows)
    if n == 0:
        return {}
    if visible is None:
        visible = _visible_atom_mask(scene)
    if frosted_ch is None:
        frosted_ch = _ch_hydrogen_mask(scene) if (scene.style.hydrogen_mode or "").lower() == "frosted_ch" else [False] * n

    st = scene.style
    mode = (st.atom_label_mode or "essential").lower()
    # Backward compatibility if legacy boolean flags were explicitly toggled
    if mode == "off" and (st.show_atom_labels or st.show_atom_numbers):
        mode = "all_numbers" if (st.show_atom_labels and st.show_atom_numbers) else "all"
    if mode == "off":
        return {}

    elems_fmt = [_format_element_symbol(r[0]) for r in scene.rows]
    spectator_set = set(st.spectator_atoms or [])
    reactive = _protected_atom_set(scene)

    if mode in ("all", "all_numbers"):
        show_sym = st.show_atom_labels or mode in ("all", "all_numbers")
        show_num = st.show_atom_numbers or mode == "all_numbers"
        out: dict[int, str] = {}
        for i in range(n):
            if not visible[i]:
                continue
            lbl = (elems_fmt[i] if show_sym else "") + (str(i + 1) if show_num else "")
            if lbl:
                out[i] = lbl
        return out

    if mode == "highlighted":
        return {
            i: elems_fmt[i]
            for i in range(n)
            if visible[i] and i not in spectator_set and not frosted_ch[i]
        }

    if mode == "custom":
        return {
            int(i): elems_fmt[int(i)]
            for i in (st.custom_labeled_atoms or [])
            if 0 <= int(i) < n and visible[int(i)]
        }

    # "essential": pick 1 representative atom per unique element (plus any custom overrides)
    z_vals = [float(sz[i]) if sz is not None and i < len(sz) else 0.0 for i in range(n)]
    z_min = min(z_vals) if z_vals else 0.0
    z_span = max(1.0e-6, (max(z_vals) - z_min) if z_vals else 1.0)

    custom_by_elem: dict[str, list[int]] = {}
    for raw_i in (st.custom_labeled_atoms or []):
        idx = int(raw_i)
        if 0 <= idx < n and visible[idx]:
            custom_by_elem.setdefault(elems_fmt[idx], []).append(idx)

    best_by_elem: dict[str, tuple[float, int]] = {}
    for i in range(n):
        if not visible[i]:
            continue
        el = elems_fmt[i]
        if el in custom_by_elem:
            continue
        score = 0.0
        if i not in spectator_set:
            score += 1000.0
        if i in reactive:
            score += 250.0
        if not frosted_ch[i]:
            score += 100.0
        score += ((z_vals[i] - z_min) / z_span) * 40.0
        prev = best_by_elem.get(el)
        if prev is None or score > prev[0]:
            best_by_elem[el] = (score, i)

    chosen: dict[int, str] = {}
    for el, idxs in custom_by_elem.items():
        for idx in idxs:
            chosen[idx] = el
    for el, (_sc, idx) in best_by_elem.items():
        chosen[idx] = el
    return chosen


def _append_multi_bond_capsules(
    cap_list: list[list[float]],
    ax: float, ay: float, az: float,
    bx: float, by: float, bz: float,
    r_base: float,
    order: int,
    ca: np.ndarray,
    cb: np.ndarray,
    fade_flag: float,
    *,
    solid: bool = False,
) -> None:
    order = max(1, min(3, int(order)))
    r_b = r_base * (1.0 if order == 1 else (0.63 if order == 2 else 0.49))
    dx_b, dy_b = bx - ax, by - ay
    seg_len = math.hypot(dx_b, dy_b)
    px_u, py_u = (-dy_b / seg_len, dx_b / seg_len) if seg_len > 1.0e-5 else (0.0, 0.0)
    sf = 1.0 if solid else 0.0
    for q in range(order):
        shift = (q - 0.5 * (order - 1)) * 2.55 * r_b
        cap_list.append([
            ax + px_u * shift, ay + py_u * shift, az, r_b,
            bx + px_u * shift, by + py_u * shift, bz, r_b,
            float(ca[0]), float(ca[1]), float(ca[2]),
            float(cb[0]), float(cb[1]), float(cb[2]),
            sf, fade_flag,
        ])


def _append_dashed_capsules(
    cap_list: list[list[float]],
    ax: float, ay: float, az: float, r_a_atom: float,
    bx: float, by: float, bz: float, r_b_atom: float,
    r_dash: float,
    n_dash: int,
    col: np.ndarray,
    fade_flag: float,
) -> None:
    dist_3d = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
    if dist_3d < 1.0e-4:
        return
    trim_a = min(0.34, 0.65 * r_a_atom / dist_3d)
    trim_b = min(0.34, 0.65 * r_b_atom / dist_3d)
    if trim_a + trim_b >= 0.85:
        trim_a = trim_b = 0.20
    n_dash = max(2, int(n_dash))
    span = 1.0 - trim_a - trim_b
    for d_idx in range(n_dash):
        u0 = trim_a + span * (d_idx / n_dash)
        u1 = trim_a + span * ((d_idx + 0.40) / n_dash)
        cap_list.append([
            ax + (bx - ax) * u0, ay + (by - ay) * u0, az + (bz - az) * u0, r_dash,
            ax + (bx - ax) * u1, ay + (by - ay) * u1, az + (bz - az) * u1, r_dash,
            float(col[0]), float(col[1]), float(col[2]),
            float(col[0]), float(col[1]), float(col[2]),
            1.0, fade_flag,
        ])


def _append_dotted_spheres(
    sphere_list: list[list[float]],
    ax: float, ay: float, az: float, r_a_atom: float,
    bx: float, by: float, bz: float, r_b_atom: float,
    r_dot: float,
    n_dots: int,
    col: np.ndarray,
    fade_flag: float,
) -> None:
    dist_3d = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
    if dist_3d < 1.0e-4:
        return
    trim_a = min(0.34, 0.72 * r_a_atom / dist_3d)
    trim_b = min(0.34, 0.72 * r_b_atom / dist_3d)
    if trim_a + trim_b >= 0.85:
        trim_a = trim_b = 0.20
    n_dots = max(3, int(n_dots))
    span = 1.0 - trim_a - trim_b
    for k in range(n_dots):
        u = trim_a + span * (k / max(1, n_dots - 1))
        sphere_list.append([
            ax + (bx - ax) * u, ay + (by - ay) * u, az + (bz - az) * u, r_dot,
            float(col[0]), float(col[1]), float(col[2]), fade_flag,
        ])


def _build_scene_primitives(
    scene: PublicationScene,
    rw: int,
    rh: int,
    ss: int,
) -> dict:
    """Project coordinates and build unified sphere & tapered-capsule primitive arrays."""
    style = scene.style
    preset_cfg = STYLE_PRESETS.get(style.preset, STYLE_PRESETS["cylview_classic"])

    coords = np.array([[x, y, z] for _, x, y, z in scene.rows], dtype=float)
    centroid = coords.mean(axis=0)
    centered = coords - centroid
    max_r = max(1.0e-9, float(np.max(np.linalg.norm(centered, axis=1))))
    norm = centered / max_r

    cam = scene.camera
    rot = rotation_matrix_from_acv(cam.yaw, cam.pitch, cam.roll)
    proj = norm @ rot.T

    zoom = max(0.25, min(6.0, float(cam.zoom)))
    sc = min(rw, rh) * 0.395 * zoom
    unit = min(sc / max(0.95, max_r), min(rw, rh) * 0.38 * zoom)
    base_radius = max(3.2 * ss, min(0.30 * unit, 44.0 * zoom * ss)) * max(0.4, float(style.atom_scale))
    bond_r = max(1.1 * ss, base_radius * 0.365 * max(0.3, float(style.bond_radius_scale)))

    # Optional gentle perspective scaling
    persp = float(np.clip(style.perspective, 0.0, 0.45))
    if persp > 1.0e-4:
        p_scale = 1.0 / np.maximum(0.45, 1.0 - (persp * 0.32) * proj[:, 2])
    else:
        p_scale = np.ones(len(scene.rows), dtype=float)

    pan_px_x = float(cam.pan_x) * min(rw, rh)
    pan_px_y = float(cam.pan_y) * min(rw, rh)

    sx = rw * 0.5 + proj[:, 0] * sc * p_scale + pan_px_x
    sy = rh * 0.5 - proj[:, 1] * sc * p_scale + pan_px_y
    sz = proj[:, 2] * sc

    visible = _visible_atom_mask(scene)
    frosted_ch = (
        _ch_hydrogen_mask(scene)
        if (style.hydrogen_mode or "").lower() == "frosted_ch"
        else [False] * len(scene.rows)
    )
    spectator_set = set(style.spectator_atoms or [])
    fade_active = style.spectator_mode == "fade" and bool(spectator_set)
    elems = [str(r[0]).upper() for r in scene.rows]

    radii = np.empty(len(scene.rows), dtype=np.float32)
    atom_colors: list[np.ndarray] = []
    sat = float(preset_cfg.get("saturation", 1.0))

    for i, el in enumerate(elems):
        r_i = base_radius * float(style.h_scale) if el == "H" else base_radius * (DISPLAY_RADII.get(el, 10.5) / 9.6)
        r_i *= float(p_scale[i])
        if frosted_ch[i]:
            r_i *= 0.68
        if i in spectator_set and style.spectator_mode == "wireframe":
            r_i *= 0.34
        radii[i] = r_i
        hex_col = style.element_colors.get(el) or CYLVIEW_ELEMENT_COLORS.get(el, "#ba95de")
        atom_colors.append(_adjust_saturation(_rgb_tuple(hex_col), sat))

    bond_tint = float(preset_cfg.get("bond_tint", 0.14))
    bond_tint_target = np.array([150.0, 155.0, 162.0], dtype=np.float32)
    metallic_grey = np.array([196.0, 203.0, 212.0], dtype=np.float32)
    frosted_white = np.array([236.0, 240.0, 245.0], dtype=np.float32)
    use_metallic = (style.bond_color_mode or "metallic_grey").lower() == "metallic_grey"

    spheres: list[list[float]] = []
    capsules: list[list[float]] = []
    newman_pairs: list[tuple[int, int]] = []

    for i in range(len(scene.rows)):
        if not visible[i]:
            continue
        is_fade = 1.0 if ((fade_active and i in spectator_set) or frosted_ch[i]) else 0.0
        if frosted_ch[i]:
            col = frosted_white
        elif is_fade > 0.5:
            col = atom_colors[i] * 0.65 + np.float32(225.0 * 0.35)
        else:
            col = atom_colors[i]
        spheres.append([
            float(sx[i]), float(sy[i]), float(sz[i]), float(radii[i]),
            float(col[0]), float(col[1]), float(col[2]), is_fade,
        ])

    # Track pairs overridden by styled_bonds or ts_bonds so we don't double-draw
    overridden_pairs: set[tuple[int, int]] = set()
    for ts in scene.ts_bonds:
        overridden_pairs.add((min(ts.i, ts.j), max(ts.i, ts.j)))
    for sb in scene.styled_bonds:
        if sb.kind != "haptic":
            overridden_pairs.add((min(sb.i, sb.j), max(sb.i, sb.j)))

    for i, j in scene.bonds:
        if i < 0 or j < 0 or i >= len(scene.rows) or j >= len(scene.rows):
            continue
        if not (visible[i] and visible[j]):
            continue
        if (min(i, j), max(i, j)) in overridden_pairs:
            continue
        is_frosted_bond = frosted_ch[i] or frosted_ch[j]
        is_fade = 1.0 if ((fade_active and (i in spectator_set or j in spectator_set)) or is_frosted_bond) else 0.0
        is_wire = style.spectator_mode == "wireframe" and (i in spectator_set or j in spectator_set)
        order = 1 if (is_wire or is_fade > 0.5) else max(1, min(3, int(scene.bond_orders.get((i, j), 1))))
        r_b = bond_r * (0.42 if is_wire else (0.72 if is_frosted_bond else (0.85 if is_fade > 0.5 else 1.0))) * float(0.5 * (p_scale[i] + p_scale[j]))

        if is_frosted_bond:
            ca = cb = frosted_white
        elif is_fade > 0.5:
            if use_metallic:
                ca = cb = np.array([218.0, 223.0, 229.0], dtype=np.float32)
            else:
                ca = atom_colors[i] * 0.65 + np.float32(225.0 * 0.35)
                cb = atom_colors[j] * 0.65 + np.float32(225.0 * 0.35)
        elif use_metallic:
            ca = cb = metallic_grey
        else:
            ca = atom_colors[i] * (1.0 - bond_tint) + bond_tint_target * bond_tint
            cb = atom_colors[j] * (1.0 - bond_tint) + bond_tint_target * bond_tint

        _append_multi_bond_capsules(
            capsules,
            float(sx[i]), float(sy[i]), float(sz[i]),
            float(sx[j]), float(sy[j]), float(sz[j]),
            r_b, order, ca, cb, is_fade,
            solid=use_metallic or is_frosted_bond,
        )

    # Combine legacy ts_bonds with general styled_bonds
    all_styled: list[StyledBond] = [
        StyledBond(i=ts.i, j=ts.j, kind="ts", color=ts.color, dashes=ts.dashes, radius_scale=ts.radius_scale)
        for ts in scene.ts_bonds
    ] + list(scene.styled_bonds)

    for sb in all_styled:
        if sb.i < 0 or sb.i >= len(scene.rows) or not visible[sb.i]:
            continue
        kind = (sb.kind or "ts").lower()

        if kind == "haptic":
            targets = [a for a in (sb.haptic_atoms or [sb.j]) if 0 <= a < len(scene.rows) and visible[a]]
            if not targets:
                continue
            cx_h = float(np.mean([sx[a] for a in targets]))
            cy_h = float(np.mean([sy[a] for a in targets]))
            cz_h = float(np.mean([sz[a] for a in targets]))
            col = _rgb_tuple(sb.color, (217, 119, 6))
            # Small centroid marker sphere
            spheres.append([cx_h, cy_h, cz_h, max(1.2 * ss, bond_r * 0.72), float(col[0]), float(col[1]), float(col[2]), 0.0])
            _append_dashed_capsules(
                capsules,
                float(sx[sb.i]), float(sy[sb.i]), float(sz[sb.i]), float(radii[sb.i]),
                cx_h, cy_h, cz_h, bond_r * 0.5,
                max(1.0 * ss, bond_r * float(sb.radius_scale)),
                max(4, int(sb.dashes)), col, 0.0,
            )
            continue

        if sb.j < 0 or sb.j >= len(scene.rows) or not visible[sb.j]:
            continue
        ax, ay, az = float(sx[sb.i]), float(sy[sb.i]), float(sz[sb.i])
        bx, by, bz = float(sx[sb.j]), float(sy[sb.j]), float(sz[sb.j])
        ca = atom_colors[sb.i] * (1.0 - bond_tint) + bond_tint_target * bond_tint
        cb = atom_colors[sb.j] * (1.0 - bond_tint) + bond_tint_target * bond_tint
        custom_col = _rgb_tuple(sb.color, (225, 29, 72))

        if kind in ("single", "double", "triple"):
            ord_n = {"single": 1, "double": 2, "triple": 3}[kind]
            _append_multi_bond_capsules(capsules, ax, ay, az, bx, by, bz, bond_r, ord_n, ca, cb, 0.0)
        elif kind == "ts":
            _append_dashed_capsules(
                capsules, ax, ay, az, float(radii[sb.i]), bx, by, bz, float(radii[sb.j]),
                max(1.0 * ss, bond_r * float(sb.radius_scale)), sb.dashes, custom_col, 0.0,
            )
        elif kind == "nci":
            _append_dotted_spheres(
                spheres, ax, ay, az, float(radii[sb.i]), bx, by, bz, float(radii[sb.j]),
                max(1.2 * ss, bond_r * 0.44), max(4, sb.dashes + 2), custom_col, 0.0,
            )
        elif kind == "dative":
            dist_3d = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2 + (bz - az) ** 2)
            if dist_3d > 1.0e-4:
                u_tip = max(0.55, 1.0 - 0.72 * float(radii[sb.j]) / dist_3d)
                u_base = min(u_tip - 0.08, 0.66)
                r_shaft = max(0.9 * ss, bond_r * 0.68)
                mx = ax + (bx - ax) * u_base
                my = ay + (by - ay) * u_base
                mz = az + (bz - az) * u_base
                tx = ax + (bx - ax) * u_tip
                ty = ay + (by - ay) * u_tip
                tz = az + (bz - az) * u_tip
                capsules.append([
                    ax, ay, az, r_shaft, mx, my, mz, r_shaft,
                    float(ca[0]), float(ca[1]), float(ca[2]),
                    float(cb[0]), float(cb[1]), float(cb[2]), 0.0, 0.0,
                ])
                capsules.append([
                    mx, my, mz, bond_r * 2.15, tx, ty, tz, 0.0,
                    float(cb[0]), float(cb[1]), float(cb[2]),
                    float(cb[0]), float(cb[1]), float(cb[2]), 1.0, 0.0,
                ])
        elif kind == "thin":
            r_thin = max(0.8 * ss, bond_r * 0.38)
            capsules.append([
                ax, ay, az, r_thin, bx, by, bz, r_thin,
                float(ca[0]), float(ca[1]), float(ca[2]),
                float(cb[0]), float(cb[1]), float(cb[2]), 0.0, 0.0,
            ])
        elif kind == "dynamic":
            z_span = max(1.0, base_radius * 4.0)
            da = float(np.clip((az - bz) / z_span, -1.0, 1.0))
            ra_dyn = bond_r * (0.92 + 0.42 * da)
            rb_dyn = bond_r * (0.92 - 0.42 * da)
            capsules.append([
                ax, ay, az, max(0.8 * ss, ra_dyn), bx, by, bz, max(0.8 * ss, rb_dyn),
                float(ca[0]), float(ca[1]), float(ca[2]),
                float(cb[0]), float(cb[1]), float(cb[2]), 0.0, 0.0,
            ])
        elif kind == "newman":
            _append_multi_bond_capsules(capsules, ax, ay, az, bx, by, bz, bond_r, 1, ca, cb, 0.0)
            newman_pairs.append((sb.i, sb.j))

    # Auto-detected H-bonds and short NCI contacts
    if style.auto_hbonds or style.auto_nci:
        hbonds, nci_pairs = detect_noncovalent_contacts(
            scene.rows, scene.bonds, include_hbonds=style.auto_hbonds, include_nci=style.auto_nci
        )
        hb_col = _rgb_tuple(style.hbond_color, (2, 132, 199))
        for i, j in hbonds:
            if visible[i] and visible[j] and (i, j) not in overridden_pairs:
                _append_dotted_spheres(
                    spheres,
                    float(sx[i]), float(sy[i]), float(sz[i]), float(radii[i]),
                    float(sx[j]), float(sy[j]), float(sz[j]), float(radii[j]),
                    max(1.1 * ss, bond_r * 0.40), 7, hb_col, 0.0,
                )
        nci_col = _rgb_tuple(style.nci_color, (147, 51, 234))
        for i, j in nci_pairs:
            if visible[i] and visible[j] and (i, j) not in overridden_pairs:
                _append_dotted_spheres(
                    spheres,
                    float(sx[i]), float(sy[i]), float(sz[i]), float(radii[i]),
                    float(sx[j]), float(sy[j]), float(sz[j]), float(radii[j]),
                    max(1.0 * ss, bond_r * 0.36), 8, nci_col, 0.0,
                )

    return {
        "spheres": np.array(spheres, dtype=np.float32) if spheres else np.zeros((0, 8), dtype=np.float32),
        "capsules": np.array(capsules, dtype=np.float32) if capsules else np.zeros((0, 16), dtype=np.float32),
        "sx": sx, "sy": sy, "sz": sz,
        "radii": radii,
        "visible": visible,
        "frosted_ch": frosted_ch,
        "atom_colors": atom_colors,
        "base_radius": float(base_radius),
        "newman_pairs": newman_pairs,
    }


# ------------------------------------------------------------------
# NumPy Fallback Rasterizer (Parity with C++17 Engine)
# ------------------------------------------------------------------
def _shade_normals_numpy(
    nx: np.ndarray, ny: np.ndarray, nz: np.ndarray,
    base_rgb: np.ndarray, lights: list[LightSource], mat: dict,
) -> np.ndarray:
    rim = 1.0 - np.maximum(0.0, nz)
    rim_factor = 1.0 - mat["rim_dark"] * rim * rim
    diff = np.full(nx.shape + (3,), float(mat["ambient"]), dtype=np.float32)
    spec = np.zeros(nx.shape + (3,), dtype=np.float32)
    spec_s = float(mat["spec_strength"])
    spec_p = float(mat["spec_power"])

    for lgt in lights:
        if not lgt.enabled or lgt.intensity <= 1.0e-4:
            continue
        lx, ly, lz = lgt.direction_vec()
        l_col = _rgb_tuple(lgt.color, (255, 255, 255)) / np.float32(255.0)
        ndotl = np.maximum(0.0, lx * nx + ly * ny + lz * nz)
        diff += (float(lgt.intensity) * ndotl)[..., None] * l_col
        if spec_s > 1.0e-4:
            hx, hy, hz = lx, ly, lz + 1.0
            hlen = math.sqrt(hx * hx + hy * hy + hz * hz) or 1.0
            ndoth = np.maximum(0.0, (hx * nx + hy * ny + hz * nz) / hlen)
            sp = (ndoth ** spec_p) * spec_s * (float(lgt.intensity) / 0.58)
            spec += (255.0 * sp)[..., None] * l_col

    out = diff * rim_factor[..., None] * base_rgb + spec
    return np.clip(out, 0.0, 255.0)


def _rasterize_sphere_numpy(zbuf, cbuf, mask, sp, lights, mat):
    cx, cy, cz, r = float(sp[0]), float(sp[1]), float(sp[2]), float(sp[3])
    if r <= 0.4:
        return
    h, w = zbuf.shape
    x0 = max(0, int(math.floor(cx - r - 0.5)))
    x1 = min(w, int(math.ceil(cx + r + 1.5)))
    y0 = max(0, int(math.floor(cy - r - 0.5)))
    y1 = min(h, int(math.ceil(cy + r + 1.5)))
    if x1 <= x0 or y1 <= y0:
        return
    yg, xg = np.ogrid[y0:y1, x0:x1]
    dx = xg.astype(np.float32) - np.float32(cx)
    dy = np.float32(cy) - yg.astype(np.float32)
    z2 = np.float32(r * r) - dx * dx - dy * dy
    hit = z2 >= 0.0
    if not np.any(hit):
        return
    z_surf = np.sqrt(np.where(hit, z2, 0.0))
    depth = np.float32(cz) + z_surf
    sub_z = zbuf[y0:y1, x0:x1]
    upd = hit & (depth > sub_z)
    if not np.any(upd):
        return
    inv_r = np.float32(1.0 / r)
    ry, rx = np.nonzero(upd)
    nx = dx[0, rx] * inv_r
    ny = dy[ry, 0] * inv_r
    nz = z_surf[ry, rx] * inv_r
    col = sp[4:7].astype(np.float32)
    shaded = _shade_normals_numpy(nx, ny, nz, col, lights, mat)
    sub_z[ry, rx] = depth[ry, rx]
    cbuf[y0:y1, x0:x1][ry, rx] = shaded
    mask[y0:y1, x0:x1][ry, rx] = True


def _rasterize_capsule_numpy(zbuf, cbuf, mask, cap, lights, mat):
    ax, ay, az, ra = float(cap[0]), float(cap[1]), float(cap[2]), float(cap[3])
    bx, by, bz, rb = float(cap[4]), float(cap[5]), float(cap[6]), float(cap[7])
    max_r = max(ra, rb)
    if max_r <= 0.25:
        return
    vx, vy, vz = bx - ax, by - ay, bz - az
    len2 = vx * vx + vy * vy
    if len2 < 1.0e-5:
        if az >= bz:
            _rasterize_sphere_numpy(zbuf, cbuf, mask, np.array([ax, ay, az, ra, cap[8], cap[9], cap[10], cap[15]], dtype=np.float32), lights, mat)
        else:
            _rasterize_sphere_numpy(zbuf, cbuf, mask, np.array([bx, by, bz, rb, cap[11], cap[12], cap[13], cap[15]], dtype=np.float32), lights, mat)
        return
    h, w = zbuf.shape
    x0 = max(0, int(math.floor(min(ax, bx) - max_r - 0.5)))
    x1 = min(w, int(math.ceil(max(ax, bx) + max_r + 1.5)))
    y0 = max(0, int(math.floor(min(ay, by) - max_r - 0.5)))
    y1 = min(h, int(math.ceil(max(ay, by) + max_r + 1.5)))
    if x1 <= x0 or y1 <= y0:
        return
    yg, xg = np.ogrid[y0:y1, x0:x1]
    xf, yf = xg.astype(np.float32), yg.astype(np.float32)
    t = np.clip(((xf - np.float32(ax)) * np.float32(vx) + (yf - np.float32(ay)) * np.float32(vy)) / np.float32(len2), 0.0, 1.0)
    r = np.float32(ra) + t * np.float32(rb - ra)
    px = np.float32(ax) + t * np.float32(vx)
    py = np.float32(ay) + t * np.float32(vy)
    pz = np.float32(az) + t * np.float32(vz)
    dx = xf - px
    dy = py - yf
    z2 = r * r - dx * dx - dy * dy
    hit = (r > 0.15) & (z2 >= 0.0)
    if not np.any(hit):
        return
    z_surf = np.sqrt(np.where(hit, z2, 0.0))
    depth = pz + z_surf
    sub_z = zbuf[y0:y1, x0:x1]
    upd = hit & (depth > sub_z)
    if not np.any(upd):
        return
    r_upd = np.maximum(np.float32(1.0e-4), r[upd])
    nx, ny, nz = dx[upd] / r_upd, dy[upd] / r_upd, z_surf[upd] / r_upd
    col_a = cap[8:11].astype(np.float32)
    col_b = cap[11:14].astype(np.float32)
    if cap[14] > 0.5:
        pix_col = np.broadcast_to(col_a, (nx.shape[0], 3))
    else:
        blend = np.clip((t[upd] - 0.48) / 0.04, 0.0, 1.0)[:, None]
        pix_col = col_a * (1.0 - blend) + col_b * blend
    shaded = _shade_normals_numpy(nx, ny, nz, pix_col, lights, mat)
    sub_z[upd] = depth[upd]
    cbuf[y0:y1, x0:x1][upd] = shaded
    mask[y0:y1, x0:x1][upd] = True


def _render_numpy_fallback(
    prims: dict,
    style: RenderStyle,
    preset_cfg: dict,
    rw: int,
    rh: int,
    bg_rgb: np.ndarray,
    fog_start_z: float,
    focus_z: float,
    quick: bool,
) -> Image.Image:
    spheres = prims["spheres"]
    capsules = prims["capsules"]
    base_radius = prims["base_radius"]
    lights = style.lights or default_lights()

    z1 = np.full((rh, rw), -1.0e9, dtype=np.float32)
    c1 = np.zeros((rh, rw, 3), dtype=np.float32)
    m1 = np.zeros((rh, rw), dtype=bool)
    z2 = np.full((rh, rw), -1.0e9, dtype=np.float32)
    c2 = np.zeros((rh, rw, 3), dtype=np.float32)
    m2 = np.zeros((rh, rw), dtype=bool)

    for sp in spheres:
        if sp[7] > 0.5:
            _rasterize_sphere_numpy(z2, c2, m2, sp, lights, preset_cfg)
        else:
            _rasterize_sphere_numpy(z1, c1, m1, sp, lights, preset_cfg)
    for cap in capsules:
        if cap[15] > 0.5:
            _rasterize_capsule_numpy(z2, c2, m2, cap, lights, preset_cfg)
        else:
            _rasterize_capsule_numpy(z1, c1, m1, cap, lights, preset_cfg)

    if not quick and style.ao_strength > 1.0e-3 and np.any(m1):
        r1 = max(2, min(14, int(round(0.48 * base_radius))))
        r2 = max(r1 + 2, min(28, int(round(1.15 * base_radius))))
        pad = r2
        pz = np.pad(z1, pad, mode="constant", constant_values=-1.0e9)
        pm = np.pad(m1, pad, mode="constant", constant_values=False)
        occ = np.zeros((rh, rw), dtype=np.float32)
        samples = 0
        for rad in (r1, r2):
            for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)):
                dx = int(round(ox * rad / (1.414 if ox and oy else 1.0)))
                dy = int(round(oy * rad / (1.414 if ox and oy else 1.0)))
                nz = pz[pad + dy : pad + dy + rh, pad + dx : pad + dx + rw]
                nm = pm[pad + dy : pad + dy + rh, pad + dx : pad + dx + rw]
                dz = nz - z1
                valid = m1 & nm & (dz > 0.35) & (dz < max(2.0, 2.8 * base_radius))
                occ += np.where(valid, np.minimum(1.0, dz / max(1.5, 1.45 * base_radius)), 0.0)
                samples += 1
        if samples > 0:
            c1 *= (1.0 - np.clip(style.ao_strength * 1.15 * (occ / samples), 0.0, 0.68))[..., None]

    if style.outline_strength > 1.0e-3 and np.any(m1):
        pad = max(1, min(4, int(round(style.outline_width_px))))
        pz = np.pad(z1, pad, mode="constant", constant_values=-1.0e9)
        pm = np.pad(m1, pad, mode="constant", constant_values=False)
        ext = np.zeros((rh, rw), dtype=bool)
        mnz = np.full((rh, rw), -1.0e9, dtype=np.float32)
        for dy in range(-pad, pad + 1):
            for dx in range(-pad, pad + 1):
                if dx == 0 and dy == 0 or dx * dx + dy * dy > (pad + 0.35) ** 2:
                    continue
                nm = pm[pad + dy : pad + dy + rh, pad + dx : pad + dx + rw]
                nz = pz[pad + dy : pad + dy + rh, pad + dx : pad + dx + rw]
                ext |= m1 & (~nm)
                if abs(dx) <= 1 and abs(dy) <= 1:
                    mnz = np.maximum(mnz, np.where(nm, nz, -1.0e9))
        edge = ext | (m1 & ((mnz - z1) > max(2.0, 0.42 * base_radius)))
        oa = np.where(edge, np.float32(min(1.0, 0.92 * style.outline_strength)), np.float32(0.0))
        out_rgb = _rgb_tuple(preset_cfg.get("outline_color", "#111827"), (17, 24, 39))
        c1 = c1 * (1.0 - oa[..., None]) + out_rgb * oa[..., None]

    if style.fog_density > 1.0e-3 and np.any(m1):
        dz_fog = np.maximum(0.0, (np.float32(fog_start_z) - z1) / np.float32(max(1.0, 2.8 * base_radius)))
        ff = (1.0 - np.exp(-np.float32(style.fog_density) * dz_fog)) * (0.55 if style.transparent_bg else 1.0)
        c1[m1] = c1[m1] * (1.0 - ff[m1, None]) + bg_rgb * ff[m1, None]

    rgba = np.zeros((rh, rw, 4), dtype=np.float32)
    if style.transparent_bg:
        rgba[m1, :3] = c1[m1]
        rgba[m1, 3] = 255.0
    else:
        rgba[:, :, :3] = bg_rgb
        rgba[:, :, 3] = 255.0
        rgba[m1, :3] = c1[m1]

    if np.any(m2):
        op = float(np.clip(style.spectator_opacity, 0.05, 0.95))
        front = m2 & m1 & (z2 > z1)
        over_bg = m2 & (~m1)
        if np.any(front):
            rgba[front, :3] = (1.0 - op) * c1[front] + op * c2[front]
            rgba[front, 3] = 255.0
        if np.any(over_bg):
            if style.transparent_bg:
                rgba[over_bg, :3] = c2[over_bg]
                rgba[over_bg, 3] = 255.0 * op
            else:
                rgba[over_bg, :3] = (1.0 - op) * bg_rgb + op * c2[over_bg]
                rgba[over_bg, 3] = 255.0

    img = Image.fromarray(np.clip(rgba, 0.0, 255.0).astype(np.uint8), mode="RGBA")
    if not quick and style.dof_strength > 1.0e-3 and np.any(m1):
        blur_rad = max(1.0, min(6.0, style.dof_strength * 2.5))
        blurred_img = img.filter(ImageFilter.GaussianBlur(radius=blur_rad))
        coc = np.clip(np.abs(z1 - np.float32(focus_z)) / np.float32(max(1.0, 3.0 * base_radius)) * np.float32(style.dof_strength) * 2.2, 0.0, 1.0)
        coc = np.where(m1, coc, 0.0)[..., None]
        arr_sharp = np.asarray(img, dtype=np.float32)
        arr_blur = np.asarray(blurred_img, dtype=np.float32)
        img = Image.fromarray(np.clip(arr_sharp * (1.0 - coc) + arr_blur * coc, 0.0, 255.0).astype(np.uint8), mode="RGBA")
    return img


# ------------------------------------------------------------------
# Main Render Entry Point & PNG Export
# ------------------------------------------------------------------
def render_publication_image(
    scene: PublicationScene,
    width: int,
    height: int,
    *,
    supersample: int = 2,
    quick: bool = False,
    force_numpy: bool = False,
) -> tuple[Image.Image, dict]:
    """Render a PublicationScene to an RGBA PIL Image and hit-test metadata."""
    width = max(16, int(width))
    height = max(16, int(height))

    style = scene.style
    preset_cfg = STYLE_PRESETS.get(style.preset, STYLE_PRESETS["cylview_classic"])

    if quick:
        ss = 1
    else:
        ss = max(1, min(3, int(supersample)))
        while ss > 1 and (width * ss) * (height * ss) > 25_000_000:
            ss -= 1

    rw, rh = width * ss, height * ss
    bg_rgb = _rgb_tuple(style.bg_color or preset_cfg["bg_color"], (255, 255, 255))

    if not scene.rows:
        alpha = 0 if style.transparent_bg else 255
        img = Image.new("RGBA", (width, height), (int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2]), alpha))
        return img, {"atoms": {}, "labels": {}}

    prims = _build_scene_primitives(scene, rw, rh, ss)
    sx, sy, sz = prims["sx"], prims["sy"], prims["sz"]
    radii = prims["radii"]
    visible = prims["visible"]
    base_radius = prims["base_radius"]

    if style.focus_atom is not None and 0 <= style.focus_atom < len(scene.rows):
        focus_z = float(sz[style.focus_atom])
    else:
        focus_z = float(np.mean(sz)) if len(sz) else 0.0
    fog_start_z = focus_z + float(style.fog_focus_offset) * base_radius

    cpp_fn = None if force_numpy else load_cpp_engine()
    if cpp_fn is not None:
        lights_src = (style.lights or default_lights())[:3]
        lights_arr = np.zeros((3, 8), dtype=np.float32)
        for li, lgt in enumerate(lights_src):
            lx, ly, lz = lgt.direction_vec()
            l_rgb = _rgb_tuple(lgt.color, (255, 255, 255))
            lights_arr[li] = [
                lx, ly, lz,
                float(lgt.intensity) if lgt.enabled else 0.0,
                float(l_rgb[0]), float(l_rgb[1]), float(l_rgb[2]),
                1.0 if lgt.cast_shadow else 0.0,
            ]

        out_rgb = _rgb_tuple(preset_cfg.get("outline_color", "#111827"), (17, 24, 39))
        params_arr = np.array([
            float(preset_cfg["ambient"]),
            float(preset_cfg["spec_strength"]),
            float(preset_cfg["spec_power"]),
            float(preset_cfg["rim_dark"]),
            float(style.ao_strength),
            float(style.outline_strength),
            float(style.outline_width_px) * ss,
            float(style.shadow_strength),
            float(style.shadow_softness),
            float(style.fog_density),
            float(fog_start_z),
            float(style.dof_strength),
            float(focus_z),
            float(style.spectator_opacity),
            float(base_radius),
            1.0 if style.transparent_bg else 0.0,
            float(bg_rgb[0]), float(bg_rgb[1]), float(bg_rgb[2]),
            float(out_rgb[0]), float(out_rgb[1]), float(out_rgb[2]),
            1.0 if quick else 0.0,
        ], dtype=np.float32)

        sph_arr = np.ascontiguousarray(prims["spheres"], dtype=np.float32)
        cap_arr = np.ascontiguousarray(prims["capsules"], dtype=np.float32)
        out_buf = np.empty((rh, rw, 4), dtype=np.uint8)

        ok = cpp_fn(
            sph_arr.ctypes.data if len(sph_arr) else 0, len(sph_arr),
            cap_arr.ctypes.data if len(cap_arr) else 0, len(cap_arr),
            lights_arr.ctypes.data, len(lights_arr),
            params_arr.ctypes.data,
            rw, rh, out_buf.ctypes.data,
        )
        if ok:
            out_img = Image.fromarray(out_buf, mode="RGBA")
        else:
            out_img = _render_numpy_fallback(prims, style, preset_cfg, rw, rh, bg_rgb, fog_start_z, focus_z, quick)
    else:
        out_img = _render_numpy_fallback(prims, style, preset_cfg, rw, rh, bg_rgb, fog_start_z, focus_z, quick)

    if ss > 1:
        out_img = out_img.resize((width, height), Image.Resampling.LANCZOS)

    atoms_meta: dict[int, tuple[float, float, float, float]] = {}
    for i in range(len(scene.rows)):
        if visible[i]:
            atoms_meta[i] = (
                float(sx[i] / ss),
                float(sy[i] / ss),
                float(sz[i] / ss),
                float(radii[i] / ss),
            )

    labels_meta: dict[int, tuple[float, float, float, float, float, float]] = {}
    ov_scale = 1 if quick else 2
    if ov_scale > 1 and (width * ov_scale) * (height * ov_scale) > 36_000_000:
        ov_scale = 1
    ov_img = Image.new("RGBA", (width * ov_scale, height * ov_scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov_img, "RGBA")
    min_dim = float(min(width, height))
    ui_scale = max(0.75, min_dim / 600.0)
    sc_ov = ui_scale * ov_scale
    is_dark_bg = (0.299 * bg_rgb[0] + 0.587 * bg_rgb[1] + 0.114 * bg_rgb[2]) < 128

    # Newman projection circles
    for ni, nj in prims.get("newman_pairs") or []:
        if ni in atoms_meta and nj in atoms_meta:
            cx_n, cy_n, _, r_j = atoms_meta[nj]
            cx_o, cy_o = cx_n * ov_scale, cy_n * ov_scale
            ring_r = max(16.0 * sc_ov, r_j * 1.95 * ov_scale)
            ring_col = (248, 250, 252, 235) if (is_dark_bg and not style.transparent_bg) else (15, 23, 42, 235)
            draw.ellipse(
                [cx_o - ring_r, cy_o - ring_r, cx_o + ring_r, cy_o + ring_r],
                fill=None,
                outline=ring_col,
                width=max(2, int(round(2.4 * sc_ov))),
            )

    # Atom labels (essential / highlighted / all / custom)
    label_map = select_essential_label_atoms(
        scene, sz=sz, visible=visible, frosted_ch=prims.get("frosted_ch")
    )
    if label_map:
        order_idx = sorted([i for i in label_map if i in atoms_meta], key=lambda idx: sz[idx])
        atom_colors_list = prims.get("atom_colors") or []
        for i in order_idx:
            ax_p, ay_p, _, r_px = atoms_meta[i]
            lbl = label_map[i]
            font_px = max(9, int(round(max(10.0 * ui_scale, min(20.0 * ui_scale, r_px * (0.95 if len(lbl) == 1 else 0.78))))))
            atom_font = _load_font(font_px * ov_scale, bold=True)
            if i < len(atom_colors_list):
                col_a = atom_colors_list[i]
                lum = 0.299 * float(col_a[0]) + 0.587 * float(col_a[1]) + 0.114 * float(col_a[2])
            else:
                lum = 180.0
            if lum < 95.0:
                txt_col = (248, 250, 252, 250)
                halo_col = (15, 23, 42, 180)
            else:
                txt_col = (15, 23, 42, 250)
                halo_col = (255, 255, 255, 165)
            draw.text(
                (ax_p * ov_scale, ay_p * ov_scale),
                lbl,
                font=atom_font,
                fill=txt_col,
                anchor="mm",
                stroke_width=max(1, int(round(1.1 * sc_ov))),
                stroke_fill=halo_col,
            )

    # Measurement callout labels ("journal_arrow" | "pill_badge" | "clean_text")
    if scene.measurements:
        lbl_font = _load_font(max(10, int(round(style.label_font_pt * sc_ov))), bold=True)
        lbl_style_mode = (style.label_style or "journal_arrow").lower()
        arrow_rgb = _rgb_tuple(style.arrow_color or "#1d5f8a", (29, 95, 138))
        arrow_rgba = (int(arrow_rgb[0]), int(arrow_rgb[1]), int(arrow_rgb[2]), 245)

        for m_idx, meas in enumerate(scene.measurements):
            if any(a < 0 or a >= len(scene.rows) for a in meas.atoms):
                continue
            pts = [(float(sx[a] / ss), float(sy[a] / ss)) for a in meas.atoms]
            if meas.kind == "distance" and len(pts) >= 2:
                anchor_x = 0.5 * (pts[0][0] + pts[1][0])
                anchor_y = 0.5 * (pts[0][1] + pts[1][1])
            elif meas.kind == "angle" and len(pts) >= 3:
                anchor_x, anchor_y = pts[1][0], pts[1][1]
            elif meas.kind == "dihedral" and len(pts) >= 4:
                anchor_x = 0.5 * (pts[1][0] + pts[2][0])
                anchor_y = 0.5 * (pts[1][1] + pts[2][1])
            else:
                continue

            _, auto_text = compute_measurement_value(scene.rows, meas.kind, meas.atoms)
            text = meas.custom_text.strip() or auto_text
            if not text:
                continue

            cx_lbl = anchor_x + meas.offset_x * min_dim
            cy_lbl = anchor_y + meas.offset_y * min_dim
            cx_o, cy_o = cx_lbl * ov_scale, cy_lbl * ov_scale
            ax_o, ay_o = anchor_x * ov_scale, anchor_y * ov_scale

            bbox_o = draw.textbbox((cx_o, cy_o), text, font=lbl_font, anchor="mm")
            pad_x = max(5, int(round(6 * ui_scale)))
            pad_y = max(3, int(round(3 * ui_scale)))
            box_target = (
                bbox_o[0] / ov_scale - pad_x,
                bbox_o[1] / ov_scale - pad_y,
                bbox_o[2] / ov_scale + pad_x,
                bbox_o[3] / ov_scale + pad_y,
            )

            fg_rgb = _rgb_tuple(meas.color or preset_cfg["label_color"], (15, 23, 42))
            if is_dark_bg and not style.transparent_bg and meas.color == "#111827":
                fg_rgb = np.array([248.0, 250.0, 252.0], dtype=np.float32)

            if lbl_style_mode == "journal_arrow":
                if meas.show_leader:
                    dx_a = ax_o - cx_o
                    dy_a = ay_o - cy_o
                    dist_a = math.hypot(dx_a, dy_a)
                    if dist_a > 14.0 * sc_ov:
                        ux, uy = dx_a / dist_a, dy_a / dist_a
                        hw = 0.5 * (bbox_o[2] - bbox_o[0]) + 4.0 * sc_ov
                        hh = 0.5 * (bbox_o[3] - bbox_o[1]) + 4.0 * sc_ov
                        t_edge_x = hw / max(1.0e-4, abs(ux)) if abs(ux) > 1.0e-4 else 1.0e9
                        t_edge_y = hh / max(1.0e-4, abs(uy)) if abs(uy) > 1.0e-4 else 1.0e9
                        start_dist = min(t_edge_x, t_edge_y) + 2.0 * sc_ov
                        tip_gap = 7.0 * sc_ov
                        if dist_a - start_dist - tip_gap > 6.0 * sc_ov:
                            sx_arr = cx_o + ux * start_dist
                            sy_arr = cy_o + uy * start_dist
                            ex_arr = ax_o - ux * tip_gap
                            ey_arr = ay_o - uy * tip_gap
                            head_len = 9.0 * sc_ov
                            head_hw = 4.2 * sc_ov
                            bx_head = ex_arr - ux * head_len
                            by_head = ey_arr - uy * head_len
                            px_head, py_head = -uy * head_hw, ux * head_hw
                            draw.line(
                                [(sx_arr, sy_arr), (bx_head, by_head)],
                                fill=arrow_rgba,
                                width=max(2, int(round(2.3 * sc_ov))),
                            )
                            draw.polygon(
                                [
                                    (ex_arr, ey_arr),
                                    (bx_head + px_head, by_head + py_head),
                                    (bx_head - px_head, by_head - py_head),
                                ],
                                fill=arrow_rgba,
                            )

                halo_lbl = (15, 23, 42, 210) if (is_dark_bg and not style.transparent_bg) else (255, 255, 255, 225)
                draw.text(
                    (cx_o, cy_o),
                    text,
                    font=lbl_font,
                    fill=(int(fg_rgb[0]), int(fg_rgb[1]), int(fg_rgb[2]), 255),
                    anchor="mm",
                    stroke_width=max(1, int(round(2.0 * sc_ov))),
                    stroke_fill=halo_lbl,
                )
            else:
                if meas.show_leader:
                    line_col = (int(fg_rgb[0]), int(fg_rgb[1]), int(fg_rgb[2]), 185)
                    draw.line(
                        [(ax_o, ay_o), (cx_o, cy_o)],
                        fill=line_col,
                        width=max(1, int(round(1.5 * sc_ov))),
                    )
                if lbl_style_mode == "pill_badge":
                    box_o = (
                        bbox_o[0] - pad_x * ov_scale,
                        bbox_o[1] - pad_y * ov_scale,
                        bbox_o[2] + pad_x * ov_scale,
                        bbox_o[3] + pad_y * ov_scale,
                    )
                    pill_fill = (15, 23, 42, 215) if (is_dark_bg and not style.transparent_bg) else (255, 255, 255, 232)
                    pill_outline = (int(fg_rgb[0]), int(fg_rgb[1]), int(fg_rgb[2]), 140)
                    draw.rounded_rectangle(
                        box_o,
                        radius=max(4, int(round(5 * sc_ov))),
                        fill=pill_fill,
                        outline=pill_outline,
                        width=max(1, int(round(1.1 * sc_ov))),
                    )
                halo_lbl = (15, 23, 42, 210) if (is_dark_bg and not style.transparent_bg) else (255, 255, 255, 220)
                draw.text(
                    (cx_o, cy_o),
                    text,
                    font=lbl_font,
                    fill=(int(fg_rgb[0]), int(fg_rgb[1]), int(fg_rgb[2]), 255),
                    anchor="mm",
                    stroke_width=0 if lbl_style_mode == "pill_badge" else max(1, int(round(1.8 * sc_ov))),
                    stroke_fill=halo_lbl,
                )

            labels_meta[m_idx] = (
                float(box_target[0]), float(box_target[1]),
                float(box_target[2]), float(box_target[3]),
                float(anchor_x), float(anchor_y),
            )

    if ov_scale > 1:
        ov_img = ov_img.resize((width, height), Image.Resampling.LANCZOS)
    out_img.alpha_composite(ov_img)

    return out_img, {"atoms": atoms_meta, "labels": labels_meta}


def export_publication_image(
    scene: PublicationScene,
    out_path: str,
    *,
    fmt: str = "png",
    width_in: float = 3.25,
    dpi: int = 600,
    aspect: float = 4.0 / 3.0,
    supersample: int = 3,
) -> str:
    """Render and save a high-DPI figure in PNG, TIFF (LZW/raw), PDF, or JPEG."""
    dpi = max(72, int(dpi))
    width_px = max(200, int(round(float(width_in) * dpi)))
    height_px = max(200, int(round(width_px / max(0.3, float(aspect)))))
    ss = max(1, min(3, int(supersample)))
    while ss > 1 and (width_px * ss) * (height_px * ss) > 36_000_000:
        ss -= 1

    image, _ = render_publication_image(scene, width_px, height_px, supersample=ss, quick=False)
    parent_dir = os.path.dirname(os.path.abspath(out_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    fmt_norm = (fmt or "png").strip().lower()
    if fmt_norm == "png":
        image.save(out_path, format="PNG", dpi=(dpi, dpi))
    elif fmt_norm in ("tiff", "tif", "tiff_lzw"):
        try:
            image.save(out_path, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
        except Exception:
            image.save(out_path, format="TIFF", compression="raw", dpi=(dpi, dpi))
    elif fmt_norm == "tiff_raw":
        image.save(out_path, format="TIFF", compression="raw", dpi=(dpi, dpi))
    elif fmt_norm in ("pdf", "jpeg", "jpg"):
        preset_cfg = STYLE_PRESETS.get(scene.style.preset, STYLE_PRESETS["cylview_classic"])
        bg_rgb = _rgb_tuple(scene.style.bg_color or preset_cfg["bg_color"], (255, 255, 255))
        backdrop = Image.new("RGBA", image.size, (int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2]), 255))
        backdrop.alpha_composite(image)
        rgb = backdrop.convert("RGB")
        if fmt_norm == "pdf":
            rgb.save(out_path, format="PDF", resolution=float(dpi))
        else:
            rgb.save(out_path, format="JPEG", quality=98, subsampling=0, dpi=(dpi, dpi))
    else:
        image.save(out_path, format="PNG", dpi=(dpi, dpi))
    return out_path


def export_publication_png(
    scene: PublicationScene,
    out_path: str,
    *,
    width_in: float = 3.25,
    dpi: int = 600,
    aspect: float = 4.0 / 3.0,
    supersample: int = 2,
) -> str:
    """Render and save a high-DPI PNG with embedded physical DPI metadata."""
    return export_publication_image(
        scene, out_path, fmt="png", width_in=width_in, dpi=dpi, aspect=aspect, supersample=supersample,
    )
