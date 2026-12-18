"""Zero-dependency Python + NumPy glTF 2.0 (.glb) 3D exporter for Publication Studio.

Exports CYLview-style static molecular scenes AND smooth looping animated
trajectories (IRC / NEB / optimization / ORCA imaginary TS modes) directly as
standard binary ``.glb`` files ready for Microsoft PowerPoint
(Insert -> 3D Models -> This Device).
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
from typing import Iterable

import numpy as np

from modules.cylview_bridge import _format_element_symbol, rotation_matrix_from_acv
from modules.publication_renderer import (
    CYLVIEW_ELEMENT_COLORS,
    DISPLAY_RADII,
    PublicationScene,
    STYLE_PRESETS,
    _adjust_saturation,
    _ch_hydrogen_mask,
    _rgb_tuple,
    _visible_atom_mask,
    detect_bonds,
    detect_noncovalent_contacts,
)

GLB_MAGIC = 0x46546C67  # "glTF"
GLB_VERSION = 2
CHUNK_JSON = 0x4E4F534A  # "JSON"
CHUNK_BIN = 0x004E4942   # "BIN\0"

ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963
FLOAT_COMPONENT = 5126
USHORT_COMPONENT = 5123
UINT_COMPONENT = 5125

QUALITY_PRESETS: dict[str, dict[str, int]] = {
    "compact": {"lat": 12, "lon": 16, "cyl": 12, "cone": 12},
    "standard": {"lat": 18, "lon": 24, "cyl": 18, "cone": 16},
    "high": {"lat": 24, "lon": 32, "cyl": 24, "cone": 20},
}

_UNICODE_MINUSES = ("\u2212", "\u2013", "\u2014", "\u2012", "\u2010", "\uff0d")


def _srgb_channel_to_linear(c_255: float) -> float:
    c = max(0.0, min(1.0, float(c_255) / 255.0))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _rgba_linear(rgb_255: np.ndarray, alpha: float = 1.0) -> list[float]:
    return [
        round(_srgb_channel_to_linear(rgb_255[0]), 6),
        round(_srgb_channel_to_linear(rgb_255[1]), 6),
        round(_srgb_channel_to_linear(rgb_255[2]), 6),
        round(max(0.0, min(1.0, float(alpha))), 6),
    ]


def _effective_lod(quality: str, n_atoms: int) -> dict[str, int]:
    key = str(quality or "standard").strip().lower()
    if "high" in key:
        lod = dict(QUALITY_PRESETS["high"])
    elif "compact" in key:
        lod = dict(QUALITY_PRESETS["compact"])
    else:
        lod = dict(QUALITY_PRESETS["standard"])

    if n_atoms > 180:
        lod["lat"] = min(lod["lat"], 10)
        lod["lon"] = min(lod["lon"], 14)
        lod["cyl"] = min(lod["cyl"], 10)
        lod["cone"] = min(lod["cone"], 10)
    elif n_atoms > 80:
        lod["lat"] = min(lod["lat"], 14)
        lod["lon"] = min(lod["lon"], 18)
        lod["cyl"] = min(lod["cyl"], 14)
        lod["cone"] = min(lod["cone"], 12)
    return lod


def _make_unit_sphere(lat_rings: int, lon_segs: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build outward-facing CCW unit sphere (radius=1) with exact normals."""
    lat_rings = max(6, int(lat_rings))
    lon_segs = max(8, int(lon_segs))

    verts: list[list[float]] = []
    for i in range(lat_rings + 1):
        theta = math.pi * i / lat_rings
        st = math.sin(theta)
        ct = math.cos(theta)
        for j in range(lon_segs + 1):
            phi = 2.0 * math.pi * j / lon_segs
            x = st * math.cos(phi)
            y = ct
            z = st * math.sin(phi)
            verts.append([x, y, z])

    indices: list[int] = []
    stride = lon_segs + 1
    for i in range(lat_rings):
        for j in range(lon_segs):
            v00 = i * stride + j
            v01 = v00 + 1
            v10 = (i + 1) * stride + j
            v11 = v10 + 1
            if i != 0:
                indices.extend((v00, v01, v10))
            if i != lat_rings - 1:
                indices.extend((v01, v11, v10))

    pos = np.asarray(verts, dtype=np.float32)
    norms = pos.copy()
    idx = np.asarray(indices, dtype=np.uint32)
    return pos, norms, idx


def _make_unit_cylinder(segs: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build outward-facing CCW capped cylinder along Y in [-0.5, +0.5], radius=1."""
    segs = max(6, int(segs))
    pos_list: list[list[float]] = []
    norm_list: list[list[float]] = []
    idx_list: list[int] = []

    # Side wall (ring of bottom & top vertices with radial normals)
    side_base = 0
    for j in range(segs + 1):
        phi = 2.0 * math.pi * j / segs
        cx, cz = math.cos(phi), math.sin(phi)
        pos_list.append([cx, -0.5, cz])
        norm_list.append([cx, 0.0, cz])
        pos_list.append([cx, +0.5, cz])
        norm_list.append([cx, 0.0, cz])

    for j in range(segs):
        b0 = side_base + 2 * j
        t0 = b0 + 1
        b1 = b0 + 2
        t1 = b0 + 3
        idx_list.extend((b0, t0, t1, b0, t1, b1))

    # Top cap (+Y)
    top_center = len(pos_list)
    pos_list.append([0.0, +0.5, 0.0])
    norm_list.append([0.0, +1.0, 0.0])
    top_ring = len(pos_list)
    for j in range(segs + 1):
        phi = 2.0 * math.pi * j / segs
        pos_list.append([math.cos(phi), +0.5, math.sin(phi)])
        norm_list.append([0.0, +1.0, 0.0])
    for j in range(segs):
        idx_list.extend((top_center, top_ring + j + 1, top_ring + j))

    # Bottom cap (-Y)
    bot_center = len(pos_list)
    pos_list.append([0.0, -0.5, 0.0])
    norm_list.append([0.0, -1.0, 0.0])
    bot_ring = len(pos_list)
    for j in range(segs + 1):
        phi = 2.0 * math.pi * j / segs
        pos_list.append([math.cos(phi), -0.5, math.sin(phi)])
        norm_list.append([0.0, -1.0, 0.0])
    for j in range(segs):
        idx_list.extend((bot_center, bot_ring + j, bot_ring + j + 1))

    return (
        np.asarray(pos_list, dtype=np.float32),
        np.asarray(norm_list, dtype=np.float32),
        np.asarray(idx_list, dtype=np.uint32),
    )


def _make_unit_cone(segs: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build outward-facing CCW cone along Y in [0.0, 1.0], base radius=1."""
    segs = max(6, int(segs))
    pos_list: list[list[float]] = []
    norm_list: list[list[float]] = []
    idx_list: list[int] = []

    inv_s2 = 1.0 / math.sqrt(2.0)
    # Apex vertex repeated per wedge for crisp cone slope normals
    for j in range(segs):
        phi0 = 2.0 * math.pi * j / segs
        phi1 = 2.0 * math.pi * (j + 1) / segs
        phim = 0.5 * (phi0 + phi1)

        base_i = len(pos_list)
        pos_list.append([0.0, 1.0, 0.0])
        norm_list.append([math.cos(phim) * inv_s2, inv_s2, math.sin(phim) * inv_s2])

        pos_list.append([math.cos(phi0), 0.0, math.sin(phi0)])
        norm_list.append([math.cos(phi0) * inv_s2, inv_s2, math.sin(phi0) * inv_s2])

        pos_list.append([math.cos(phi1), 0.0, math.sin(phi1)])
        norm_list.append([math.cos(phi1) * inv_s2, inv_s2, math.sin(phi1) * inv_s2])

        idx_list.extend((base_i, base_i + 2, base_i + 1))

    # Bottom cap (-Y)
    bot_center = len(pos_list)
    pos_list.append([0.0, 0.0, 0.0])
    norm_list.append([0.0, -1.0, 0.0])
    bot_ring = len(pos_list)
    for j in range(segs + 1):
        phi = 2.0 * math.pi * j / segs
        pos_list.append([math.cos(phi), 0.0, math.sin(phi)])
        norm_list.append([0.0, -1.0, 0.0])
    for j in range(segs):
        idx_list.extend((bot_center, bot_ring + j, bot_ring + j + 1))

    return (
        np.asarray(pos_list, dtype=np.float32),
        np.asarray(norm_list, dtype=np.float32),
        np.asarray(idx_list, dtype=np.uint32),
    )


def _quat_from_y_to_vec(vec: np.ndarray) -> np.ndarray:
    """Return unit quaternion [x, y, z, w] rotating +Y=(0,1,0) onto vec."""
    n = float(np.linalg.norm(vec))
    if n < 1.0e-9:
        return np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32)
    u = vec / n
    dot = float(u[1])
    if dot > 0.999999:
        return np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32)
    if dot < -0.999999:
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)

    # +Y x u = (u_z, 0, -u_x)
    qx = float(u[2])
    qy = 0.0
    qz = -float(u[0])
    qw = 1.0 + dot
    q = np.array([qx, qy, qz, qw], dtype=np.float64)
    q /= max(1.0e-12, float(np.linalg.norm(q)))
    return q.astype(np.float32)


def _align_quat_sequence(quats: np.ndarray) -> np.ndarray:
    """Ensure dot(q[t], q[t-1]) >= 0 across frames so glTF SLERP never flips 360 deg."""
    out = np.asarray(quats, dtype=np.float32).copy()
    for t in range(1, len(out)):
        if float(np.dot(out[t], out[t - 1])) < 0.0:
            out[t] = -out[t]
    return out


def _perpendicular_unit(u: np.ndarray) -> np.ndarray:
    """Return a deterministic unit vector orthogonal to unit vector u."""
    ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(float(np.dot(u, ref))) > 0.90:
        ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    perp = np.cross(ref, u)
    norm = float(np.linalg.norm(perp))
    if norm < 1.0e-9:
        return np.array([1.0, 0.0, 0.0], dtype=np.float64)
    return perp / norm


class _GlbBuilder:
    """Minimal, strict glTF 2.0 binary writer with shared instanced meshes."""

    def __init__(self, generator: str = "AutoChemy Publication Studio GLB Exporter") -> None:
        self.generator = generator
        self.buf = bytearray()
        self.buffer_views: list[dict] = []
        self.accessors: list[dict] = []
        self.materials: list[dict] = []
        self.meshes: list[dict] = []
        self.nodes: list[dict] = []
        self.root_nodes: list[int] = []
        self.anim_channels: list[dict] = []
        self.anim_samplers: list[dict] = []
        self._mat_cache: dict[tuple, int] = {}
        self._mesh_cache: dict[tuple[str, int], int] = {}
        self._base_geom_cache: dict[str, tuple[int, int, int, int]] = {}

    def _align4(self) -> None:
        rem = len(self.buf) & 3
        if rem:
            self.buf.extend(b"\x00" * (4 - rem))

    def add_buffer_view(self, raw_bytes: bytes, target: int | None = None) -> int:
        self._align4()
        offset = len(self.buf)
        self.buf.extend(raw_bytes)
        bv = {"buffer": 0, "byteOffset": offset, "byteLength": len(raw_bytes)}
        if target is not None:
            bv["target"] = int(target)
        idx = len(self.buffer_views)
        self.buffer_views.append(bv)
        return idx

    def add_accessor(
        self,
        arr: np.ndarray,
        acc_type: str,
        component_type: int,
        *,
        target: int | None = None,
        with_minmax: bool = False,
    ) -> int:
        arr = np.ascontiguousarray(arr)
        bv = self.add_buffer_view(arr.tobytes(), target=target)
        acc: dict = {
            "bufferView": bv,
            "byteOffset": 0,
            "componentType": int(component_type),
            "count": int(arr.shape[0]),
            "type": acc_type,
        }
        if with_minmax and arr.shape[0] > 0:
            if arr.ndim == 1:
                acc["min"] = [float(np.min(arr))]
                acc["max"] = [float(np.max(arr))]
            else:
                acc["min"] = [float(x) for x in np.min(arr, axis=0)]
                acc["max"] = [float(x) for x in np.max(arr, axis=0)]
        idx = len(self.accessors)
        self.accessors.append(acc)
        return idx

    def get_or_create_material(
        self,
        name: str,
        rgb_255: np.ndarray,
        *,
        alpha: float = 1.0,
        metallic: float = 0.08,
        roughness: float = 0.34,
    ) -> int:
        key = (
            int(round(float(rgb_255[0]))),
            int(round(float(rgb_255[1]))),
            int(round(float(rgb_255[2]))),
            round(float(alpha), 3),
            round(float(metallic), 3),
            round(float(roughness), 3),
        )
        if key in self._mat_cache:
            return self._mat_cache[key]

        mat: dict = {
            "name": name,
            "pbrMetallicRoughness": {
                "baseColorFactor": _rgba_linear(rgb_255, alpha=alpha),
                "metallicFactor": round(max(0.0, min(1.0, float(metallic))), 4),
                "roughnessFactor": round(max(0.04, min(1.0, float(roughness))), 4),
            },
        }
        if alpha < 0.995:
            mat["alphaMode"] = "BLEND"
            mat["doubleSided"] = False
        idx = len(self.materials)
        self.materials.append(mat)
        self._mat_cache[key] = idx
        return idx

    def register_unit_geometry(
        self,
        geom_name: str,
        pos: np.ndarray,
        norms: np.ndarray,
        indices: np.ndarray,
    ) -> tuple[int, int, int, int]:
        if geom_name in self._base_geom_cache:
            return self._base_geom_cache[geom_name]
        pos_acc = self.add_accessor(
            pos.astype(np.float32), "VEC3", FLOAT_COMPONENT, target=ARRAY_BUFFER, with_minmax=True
        )
        norm_acc = self.add_accessor(
            norms.astype(np.float32), "VEC3", FLOAT_COMPONENT, target=ARRAY_BUFFER, with_minmax=False
        )
        max_idx = int(np.max(indices)) if indices.size else 0
        if max_idx < 65535:
            idx_acc = self.add_accessor(
                indices.astype(np.uint16), "SCALAR", USHORT_COMPONENT, target=ELEMENT_ARRAY_BUFFER
            )
        else:
            idx_acc = self.add_accessor(
                indices.astype(np.uint32), "SCALAR", UINT_COMPONENT, target=ELEMENT_ARRAY_BUFFER
            )
        entry = (pos_acc, norm_acc, idx_acc, 4)  # mode 4 = TRIANGLES
        self._base_geom_cache[geom_name] = entry
        return entry

    def get_or_create_mesh(self, geom_name: str, mat_idx: int) -> int:
        key = (geom_name, int(mat_idx))
        if key in self._mesh_cache:
            return self._mesh_cache[key]
        pos_acc, norm_acc, idx_acc, mode = self._base_geom_cache[geom_name]
        mesh = {
            "name": f"{geom_name}_m{mat_idx}",
            "primitives": [
                {
                    "attributes": {"POSITION": pos_acc, "NORMAL": norm_acc},
                    "indices": idx_acc,
                    "material": int(mat_idx),
                    "mode": mode,
                }
            ],
        }
        idx = len(self.meshes)
        self.meshes.append(mesh)
        self._mesh_cache[key] = idx
        return idx

    def add_node(
        self,
        name: str,
        *,
        mesh_idx: int | None = None,
        translation: Iterable[float] | None = None,
        rotation: Iterable[float] | None = None,
        scale: Iterable[float] | None = None,
        parent: int | None = None,
    ) -> int:
        node: dict = {"name": name}
        if mesh_idx is not None:
            node["mesh"] = int(mesh_idx)
        if translation is not None:
            node["translation"] = [float(x) for x in translation]
        if rotation is not None:
            node["rotation"] = [float(x) for x in rotation]
        if scale is not None:
            node["scale"] = [float(x) for x in scale]
        idx = len(self.nodes)
        self.nodes.append(node)
        if parent is None:
            self.root_nodes.append(idx)
        else:
            self.nodes[parent].setdefault("children", []).append(idx)
        return idx

    def add_animation_track(self, node_idx: int, path: str, time_acc: int, values: np.ndarray) -> None:
        acc_type = "VEC4" if path == "rotation" else "VEC3"
        out_acc = self.add_accessor(values.astype(np.float32), acc_type, FLOAT_COMPONENT, with_minmax=False)
        sampler_idx = len(self.anim_samplers)
        self.anim_samplers.append({
            "input": int(time_acc),
            "output": int(out_acc),
            "interpolation": "LINEAR",
        })
        self.anim_channels.append({
            "sampler": sampler_idx,
            "target": {"node": int(node_idx), "path": path},
        })

    def to_glb_bytes(self, anim_name: str = "Trajectory") -> bytes:
        self._align4()
        bin_bytes = bytes(self.buf)

        gltf: dict = {
            "asset": {"version": "2.0", "generator": self.generator},
            "scene": 0,
            "scenes": [{"name": "AutoChemyScene", "nodes": self.root_nodes}],
            "nodes": self.nodes,
            "meshes": self.meshes,
            "materials": self.materials,
            "accessors": self.accessors,
            "bufferViews": self.buffer_views,
            "buffers": [{"byteLength": len(bin_bytes)}],
        }
        if self.anim_channels and self.anim_samplers:
            gltf["animations"] = [
                {
                    "name": anim_name,
                    "samplers": self.anim_samplers,
                    "channels": self.anim_channels,
                }
            ]

        json_bytes = json.dumps(gltf, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        json_pad = (4 - (len(json_bytes) & 3)) & 3
        if json_pad:
            json_bytes += b" " * json_pad

        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
        header = struct.pack("<III", GLB_MAGIC, GLB_VERSION, total_len)
        json_hdr = struct.pack("<II", len(json_bytes), CHUNK_JSON)
        bin_hdr = struct.pack("<II", len(bin_bytes), CHUNK_BIN)
        return header + json_hdr + json_bytes + bin_hdr + bin_bytes


def _pbr_params_for_style(scene: PublicationScene) -> tuple[float, float, float, float]:
    """Return (atom_metallic, atom_roughness, bond_metallic, bond_roughness) from RenderStyle."""
    st = scene.style
    preset_cfg = STYLE_PRESETS.get(st.preset, STYLE_PRESETS["cylview_classic"])
    spec_s = float(preset_cfg.get("spec_strength", 0.35))
    spec_p = float(preset_cfg.get("spec_power", 28.0))
    rough = max(0.16, min(0.78, 0.68 - 0.55 * spec_s - 0.004 * max(0.0, spec_p - 12.0)))
    atom_metal = 0.06 if spec_s < 0.30 else 0.14
    bond_metal = 0.30 if (st.bond_color_mode or "metallic_grey").lower() == "metallic_grey" else 0.12
    bond_rough = max(0.16, rough - 0.06)
    return atom_metal, rough, bond_metal, bond_rough


def _atom_visual_props(
    scene: PublicationScene,
    angstrom_scale: float,
) -> tuple[list[bool], np.ndarray, list[np.ndarray], np.ndarray, np.ndarray]:
    """Compute per-atom visibility, 3D radius (m), RGB colors, opacity, and metallic flag."""
    n = len(scene.rows)
    st = scene.style
    preset_cfg = STYLE_PRESETS.get(st.preset, STYLE_PRESETS["cylview_classic"])
    sat = float(preset_cfg.get("saturation", 1.0))

    visible = _visible_atom_mask(scene)
    frosted_ch = (
        _ch_hydrogen_mask(scene)
        if (st.hydrogen_mode or "").lower() == "frosted_ch"
        else [False] * n
    )
    spectator_set = set(st.spectator_atoms or [])
    fade_active = st.spectator_mode == "fade" and bool(spectator_set)

    # Physical covalent-balanced display radius in Angstroms (scales consistently across all molecules)
    base_unit = 0.24 * max(0.4, float(st.atom_scale))
    h_scale = max(0.3, float(st.h_scale))
    frosted_white = np.array([236.0, 240.0, 245.0], dtype=np.float32)

    radii = np.zeros(n, dtype=np.float64)
    colors: list[np.ndarray] = []
    alphas = np.ones(n, dtype=np.float64)
    is_faded = np.zeros(n, dtype=bool)

    for i, (sym, *_xyz) in enumerate(scene.rows):
        el = str(sym).upper()
        if el == "H":
            r_ang = base_unit * h_scale
        else:
            r_ang = base_unit * (DISPLAY_RADII.get(el, 10.5) / 9.6)
        if frosted_ch[i]:
            r_ang *= 0.68
        if i in spectator_set and st.spectator_mode == "wireframe":
            r_ang *= 0.34
        radii[i] = r_ang * angstrom_scale

        hex_col = st.element_colors.get(el) or CYLVIEW_ELEMENT_COLORS.get(el, "#ba95de")
        rgb = _adjust_saturation(_rgb_tuple(hex_col), sat)

        fade_atom = (fade_active and i in spectator_set) or frosted_ch[i]
        if frosted_ch[i]:
            colors.append(frosted_white.copy())
            alphas[i] = max(0.24, min(0.55, float(st.spectator_opacity) + 0.14))
            is_faded[i] = True
        elif fade_atom:
            colors.append(rgb * 0.55 + np.float32(235.0 * 0.45))
            alphas[i] = max(0.14, min(0.85, float(st.spectator_opacity)))
            is_faded[i] = True
        else:
            colors.append(rgb)

    return visible, radii, colors, alphas, is_faded


def _collect_bond_descriptors(
    scene: PublicationScene,
    visible: list[bool],
    atom_colors: list[np.ndarray],
    alphas: np.ndarray,
    is_faded: np.ndarray,
    angstrom_scale: float,
) -> list[dict]:
    """Collect unified dynamic bond descriptors referencing endpoint atom indices (or haptic centroid)."""
    n = len(scene.rows)
    st = scene.style
    preset_cfg = STYLE_PRESETS.get(st.preset, STYLE_PRESETS["cylview_classic"])
    bond_tint = float(preset_cfg.get("bond_tint", 0.14))
    bond_tint_target = np.array([150.0, 155.0, 162.0], dtype=np.float32)
    metallic_grey = np.array([196.0, 203.0, 212.0], dtype=np.float32)
    frosted_white = np.array([232.0, 237.0, 243.0], dtype=np.float32)
    use_metallic = (st.bond_color_mode or "metallic_grey").lower() == "metallic_grey"

    base_bond_r = 0.088 * max(0.4, float(st.atom_scale)) * max(0.3, float(st.bond_radius_scale)) * angstrom_scale
    spectator_set = set(st.spectator_atoms or [])
    wire_fade = st.spectator_mode == "wireframe"

    descriptors: list[dict] = []
    overridden: set[tuple[int, int]] = set()

    def _pair_style(i: int, j: int):
        faded = bool(is_faded[i] or is_faded[j])
        alpha = min(float(alphas[i]), float(alphas[j])) if faded else 1.0
        r_b = base_bond_r * (0.48 if (wire_fade and (i in spectator_set or j in spectator_set)) else 1.0)
        if use_metallic:
            col_a = frosted_white if faded else metallic_grey
            col_b = col_a
        else:
            col_a = atom_colors[i] * (1.0 - bond_tint) + bond_tint_target * bond_tint
            col_b = atom_colors[j] * (1.0 - bond_tint) + bond_tint_target * bond_tint
        return r_b, col_a, col_b, alpha

    # 1) Explicit StyledBond overrides (TS, NCI, dative, haptic, thin, dynamic, double, triple)
    for sb in scene.styled_bonds:
        i, j = int(sb.i), int(sb.j)
        if not (0 <= i < n and 0 <= j < n and visible[i] and visible[j]):
            continue
        overridden.add((min(i, j), max(i, j)))
        kind = (sb.kind or "ts").lower()
        if kind == "newman":
            continue
        faded = bool(is_faded[i] or is_faded[j])
        alpha = min(float(alphas[i]), float(alphas[j])) if faded else 1.0
        col = _rgb_tuple(sb.color, fallback=(225, 29, 72))
        r_b = base_bond_r * max(0.25, float(sb.radius_scale))
        col_a, col_b = col, col

        if kind in ("single", "double", "triple"):
            order = 1 if kind == "single" else (2 if kind == "double" else 3)
            descriptors.append({
                "mode": "multi", "i": i, "j": j, "order": order,
                "radius": r_b, "col_a": col_a, "col_b": col_b, "alpha": alpha, "split": False,
            })
        elif kind == "thin":
            descriptors.append({
                "mode": "multi", "i": i, "j": j, "order": 1,
                "radius": base_bond_r * 0.42, "col_a": col_a, "col_b": col_b, "alpha": alpha, "split": False,
            })
        elif kind == "dynamic":
            descriptors.append({
                "mode": "multi", "i": i, "j": j, "order": 1,
                "radius": base_bond_r * max(0.25, float(sb.radius_scale) * 0.85),
                "col_a": col_a, "col_b": col_b, "alpha": alpha, "split": False,
            })
        elif kind == "nci":
            descriptors.append({
                "mode": "dashed", "i": i, "j": j, "dashes": max(5, int(sb.dashes)),
                "dot_style": True, "radius": max(r_b * 0.72, base_bond_r * 0.34),
                "col": col, "alpha": alpha,
            })
        elif kind == "dative":
            descriptors.append({
                "mode": "dative", "i": i, "j": j, "radius": max(r_b * 0.88, base_bond_r * 0.56),
                "col": col, "alpha": alpha,
            })
        elif kind == "haptic":
            h_atoms = [int(a) for a in (sb.haptic_atoms or []) if 0 <= int(a) < n and visible[int(a)]]
            if h_atoms:
                for a in h_atoms:
                    overridden.add((min(i, a), max(i, a)))
                descriptors.append({
                    "mode": "haptic", "i": i, "haptic_atoms": h_atoms,
                    "dashes": max(4, int(sb.dashes)), "radius": max(r_b * 0.82, base_bond_r * 0.44),
                    "col": col, "alpha": alpha,
                })
        else:  # ts
            descriptors.append({
                "mode": "dashed", "i": i, "j": j, "dashes": max(3, int(sb.dashes)),
                "dot_style": False, "radius": max(r_b * 0.90, base_bond_r * 0.48),
                "col": col, "alpha": alpha,
            })

    # 2) Legacy TSBond overlays
    for ts in scene.ts_bonds:
        i, j = int(ts.i), int(ts.j)
        if not (0 <= i < n and 0 <= j < n and visible[i] and visible[j]):
            continue
        pair = (min(i, j), max(i, j))
        if pair in overridden:
            continue
        overridden.add(pair)
        col = _rgb_tuple(ts.color, fallback=(225, 29, 72))
        descriptors.append({
            "mode": "dashed", "i": i, "j": j, "dashes": max(3, int(ts.dashes)),
            "dot_style": False, "radius": base_bond_r * max(0.30, float(ts.radius_scale) * 0.85),
            "col": col, "alpha": 1.0,
        })

    # 3) Standard covalent bonds
    for i, j in scene.bonds:
        if not (0 <= i < n and 0 <= j < n and visible[i] and visible[j]):
            continue
        pair = (min(i, j), max(i, j))
        if pair in overridden:
            continue
        r_b, col_a, col_b, alpha = _pair_style(i, j)
        order = int(scene.bond_orders.get((i, j), scene.bond_orders.get((j, i), 1)))
        split = (not use_metallic) and (float(np.linalg.norm(col_a - col_b)) > 2.0)
        descriptors.append({
            "mode": "multi", "i": i, "j": j, "order": order,
            "radius": r_b, "col_a": col_a, "col_b": col_b, "alpha": alpha, "split": split,
        })

    # 4) Auto H-bonds & NCI contacts
    if st.auto_hbonds or st.auto_nci:
        hbonds, nci_pairs = detect_noncovalent_contacts(
            scene.rows, scene.bonds, include_hbonds=bool(st.auto_hbonds), include_nci=bool(st.auto_nci)
        )
        hb_col = _rgb_tuple(st.hbond_color, fallback=(2, 132, 199))
        for i, j in hbonds:
            if visible[i] and visible[j] and (min(i, j), max(i, j)) not in overridden:
                overridden.add((min(i, j), max(i, j)))
                descriptors.append({
                    "mode": "dashed", "i": i, "j": j, "dashes": 6,
                    "dot_style": True, "radius": base_bond_r * 0.36, "col": hb_col, "alpha": 1.0,
                })
        nc_col = _rgb_tuple(st.nci_color, fallback=(147, 51, 234))
        for i, j in nci_pairs:
            if visible[i] and visible[j] and (min(i, j), max(i, j)) not in overridden:
                overridden.add((min(i, j), max(i, j)))
                descriptors.append({
                    "mode": "dashed", "i": i, "j": j, "dashes": 7,
                    "dot_style": True, "radius": base_bond_r * 0.33, "col": nc_col, "alpha": 1.0,
                })

    return descriptors


def _transform_coords_sequence(
    frames_ang: list[np.ndarray],
    scene: PublicationScene,
    apply_camera: bool,
    angstrom_scale: float,
) -> list[np.ndarray]:
    """Center around frame-0 centroid, apply ACV camera rotation, and convert Å -> glTF meters."""
    if not frames_ang:
        return []
    centroid = frames_ang[0].mean(axis=0)
    if apply_camera:
        rot = rotation_matrix_from_acv(scene.camera.yaw, scene.camera.pitch, scene.camera.roll)
    else:
        rot = np.eye(3, dtype=np.float64)
    out = []
    for arr in frames_ang:
        centered = arr - centroid
        rotated = centered @ rot.T
        out.append((rotated * angstrom_scale).astype(np.float64))
    return out


def _cylinder_trs(pa: np.ndarray, pb: np.ndarray, radius: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (translation, quaternion, scale) placing unit Y-cylinder between pa and pb."""
    diff = pb - pa
    dist = float(np.linalg.norm(diff))
    if dist < 1.0e-7:
        return pa.astype(np.float32), np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32), np.array([1e-5, 1e-5, 1e-5], dtype=np.float32)
    mid = 0.5 * (pa + pb)
    quat = _quat_from_y_to_vec(diff)
    sc = np.array([radius, dist, radius], dtype=np.float32)
    return mid.astype(np.float32), quat, sc


def _cone_trs(base_pos: np.ndarray, tip_dir: np.ndarray, radius: float, length: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    quat = _quat_from_y_to_vec(tip_dir)
    sc = np.array([radius, length, radius], dtype=np.float32)
    return base_pos.astype(np.float32), quat, sc


def _populate_glb_scene(
    scene: PublicationScene,
    frames_m: list[np.ndarray],
    *,
    fps: float = 15.0,
    quality: str = "standard",
    animated: bool = False,
) -> tuple[_GlbBuilder, dict]:
    """Build complete static or animated glTF 2.0 builder from transformed coordinate frames."""
    n_atoms = len(scene.rows)
    n_frames = len(frames_m)
    lod = _effective_lod(quality, n_atoms)

    builder = _GlbBuilder()
    s_pos, s_norm, s_idx = _make_unit_sphere(lod["lat"], lod["lon"])
    c_pos, c_norm, c_idx = _make_unit_cylinder(lod["cyl"])
    k_pos, k_norm, k_idx = _make_unit_cone(lod["cone"])
    builder.register_unit_geometry("sphere", s_pos, s_norm, s_idx)
    builder.register_unit_geometry("cylinder", c_pos, c_norm, c_idx)
    builder.register_unit_geometry("cone", k_pos, k_norm, k_idx)

    ang_scale = 0.1  # 10 Å = 1.0 m in PowerPoint
    visible, radii, atom_colors, alphas, is_faded = _atom_visual_props(scene, ang_scale)
    descriptors = _collect_bond_descriptors(scene, visible, atom_colors, alphas, is_faded, ang_scale)
    atom_metal, atom_rough, bond_metal, bond_rough = _pbr_params_for_style(scene)

    time_acc = None
    if animated and n_frames > 1:
        dt = 1.0 / max(1.0, float(fps))
        times = np.arange(n_frames, dtype=np.float32) * np.float32(dt)
        time_acc = builder.add_accessor(times, "SCALAR", FLOAT_COMPONENT, with_minmax=True)

    root_idx = builder.add_node("Molecule")

    # 1) Atom sphere nodes
    vis_atom_count = 0
    for i in range(n_atoms):
        if not visible[i]:
            continue
        vis_atom_count += 1
        sym = _format_element_symbol(scene.rows[i][0])
        mat_idx = builder.get_or_create_material(
            f"Atom_{sym}",
            atom_colors[i],
            alpha=float(alphas[i]),
            metallic=atom_metal,
            roughness=atom_rough,
        )
        mesh_idx = builder.get_or_create_mesh("sphere", mat_idx)
        r = float(radii[i])
        p0 = frames_m[0][i]
        node_idx = builder.add_node(
            f"{sym}{i + 1}",
            mesh_idx=mesh_idx,
            translation=p0.astype(np.float32),
            scale=[r, r, r],
            parent=root_idx,
        )
        if time_acc is not None:
            trans_track = np.asarray([frames_m[t][i] for t in range(n_frames)], dtype=np.float32)
            builder.add_animation_track(node_idx, "translation", time_acc, trans_track)

    # 2) Bond nodes (static or animated keyframe tracks)
    bond_instance_count = 0

    def _emit_segment_series(
        name: str,
        geom_name: str,
        mat_idx: int,
        trs_list: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
    ) -> None:
        nonlocal bond_instance_count
        bond_instance_count += 1
        t0, q0, s0 = trs_list[0]
        node_idx = builder.add_node(
            name,
            mesh_idx=builder.get_or_create_mesh(geom_name, mat_idx),
            translation=t0,
            rotation=q0,
            scale=s0,
            parent=root_idx,
        )
        if time_acc is not None:
            ts = np.asarray([x[0] for x in trs_list], dtype=np.float32)
            qs = _align_quat_sequence(np.asarray([x[1] for x in trs_list], dtype=np.float32))
            ss = np.asarray([x[2] for x in trs_list], dtype=np.float32)
            builder.add_animation_track(node_idx, "translation", time_acc, ts)
            builder.add_animation_track(node_idx, "rotation", time_acc, qs)
            builder.add_animation_track(node_idx, "scale", time_acc, ss)

    for b_idx, desc in enumerate(descriptors):
        mode = desc["mode"]
        if mode == "multi":
            i, j = desc["i"], desc["j"]
            order = max(1, min(3, int(desc["order"])))
            r_sub = float(desc["radius"]) * (1.0 if order == 1 else (0.63 if order == 2 else 0.49))
            alpha = float(desc["alpha"])
            mat_a = builder.get_or_create_material(
                f"BondA_{b_idx}", desc["col_a"], alpha=alpha, metallic=bond_metal, roughness=bond_rough
            )
            mat_b = builder.get_or_create_material(
                f"BondB_{b_idx}", desc["col_b"], alpha=alpha, metallic=bond_metal, roughness=bond_rough
            )
            split = bool(desc.get("split"))

            # Lock perpendicular offset direction across frames so double/triple bonds don't twist arbitrarily
            d0 = frames_m[0][j] - frames_m[0][i]
            n0 = float(np.linalg.norm(d0))
            perp0 = _perpendicular_unit(d0 / n0) if n0 > 1.0e-7 else np.array([1.0, 0.0, 0.0], dtype=np.float64)

            for q in range(order):
                shift = (q - 0.5 * (order - 1)) * 2.55 * r_sub
                if not split:
                    trs = []
                    for t in range(n_frames):
                        pa = frames_m[t][i]
                        pb = frames_m[t][j]
                        diff = pb - pa
                        ln = float(np.linalg.norm(diff))
                        if ln > 1.0e-7 and order > 1:
                            u = diff / ln
                            perp = perp0 - u * float(np.dot(perp0, u))
                            pn = float(np.linalg.norm(perp))
                            perp = perp / pn if pn > 1.0e-6 else _perpendicular_unit(u)
                            pa = pa + perp * shift
                            pb = pb + perp * shift
                        trs.append(_cylinder_trs(pa, pb, r_sub))
                    _emit_segment_series(f"Bond_{b_idx}_{q}", "cylinder", mat_a, trs)
                else:
                    trs_a, trs_b = [], []
                    for t in range(n_frames):
                        pa = frames_m[t][i]
                        pb = frames_m[t][j]
                        diff = pb - pa
                        ln = float(np.linalg.norm(diff))
                        if ln > 1.0e-7 and order > 1:
                            u = diff / ln
                            perp = perp0 - u * float(np.dot(perp0, u))
                            pn = float(np.linalg.norm(perp))
                            perp = perp / pn if pn > 1.0e-6 else _perpendicular_unit(u)
                            pa = pa + perp * shift
                            pb = pb + perp * shift
                        mid = 0.5 * (pa + pb)
                        trs_a.append(_cylinder_trs(pa, mid, r_sub))
                        trs_b.append(_cylinder_trs(mid, pb, r_sub))
                    _emit_segment_series(f"Bond_{b_idx}_{q}_a", "cylinder", mat_a, trs_a)
                    _emit_segment_series(f"Bond_{b_idx}_{q}_b", "cylinder", mat_b, trs_b)

        elif mode in ("dashed", "haptic"):
            i = desc["i"]
            dashes = max(2, int(desc["dashes"]))
            r_d = float(desc["radius"])
            dot_style = bool(desc.get("dot_style", False))
            mat_d = builder.get_or_create_material(
                f"Dashed_{b_idx}", desc["col"], alpha=float(desc["alpha"]), metallic=0.14, roughness=0.35
            )
            r_i_atom = float(radii[i])
            if mode == "haptic":
                h_atoms = desc["haptic_atoms"]
                r_j_atom = r_i_atom * 0.25
            else:
                j = desc["j"]
                r_j_atom = float(radii[j])

            for d_idx in range(dashes):
                trs = []
                for t in range(n_frames):
                    pa = frames_m[t][i]
                    pb = (
                        np.mean([frames_m[t][a] for a in desc["haptic_atoms"]], axis=0)
                        if mode == "haptic"
                        else frames_m[t][desc["j"]]
                    )
                    dist = float(np.linalg.norm(pb - pa))
                    if dist < 1.0e-6:
                        trs.append(_cylinder_trs(pa, pa, r_d))
                        continue
                    trim_a = min(0.32, 0.70 * r_i_atom / dist)
                    trim_b = min(0.32, 0.70 * r_j_atom / dist)
                    if trim_a + trim_b >= 0.84:
                        trim_a = trim_b = 0.20
                    span = 1.0 - trim_a - trim_b
                    if dot_style:
                        u_mid = trim_a + span * ((d_idx + 0.5) / dashes)
                        pt = pa + (pb - pa) * u_mid
                        trs.append((
                            pt.astype(np.float32),
                            np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32),
                            np.array([r_d, r_d, r_d], dtype=np.float32),
                        ))
                    else:
                        u0 = trim_a + span * (d_idx / dashes)
                        u1 = trim_a + span * ((d_idx + 0.44) / dashes)
                        trs.append(_cylinder_trs(pa + (pb - pa) * u0, pa + (pb - pa) * u1, r_d))
                geom = "sphere" if dot_style else "cylinder"
                _emit_segment_series(f"Dash_{b_idx}_{d_idx}", geom, mat_d, trs)

        elif mode == "dative":
            i, j = desc["i"], desc["j"]
            r_b = float(desc["radius"])
            mat_d = builder.get_or_create_material(
                f"Dative_{b_idx}", desc["col"], alpha=float(desc["alpha"]), metallic=0.18, roughness=0.32
            )
            r_a_atom = float(radii[i])
            r_b_atom = float(radii[j])
            trs_shaft, trs_head = [], []
            for t in range(n_frames):
                pa = frames_m[t][i]
                pb = frames_m[t][j]
                diff = pb - pa
                dist = float(np.linalg.norm(diff))
                if dist < 1.0e-6:
                    trs_shaft.append(_cylinder_trs(pa, pa, r_b))
                    trs_head.append(_cone_trs(pa, np.array([0.0, 1.0, 0.0]), r_b, 1e-5))
                    continue
                u = diff / dist
                start_pt = pa + u * min(dist * 0.28, r_a_atom * 0.65)
                tip_pt = pb - u * min(dist * 0.36, r_b_atom * 0.92)
                head_len = min(float(np.linalg.norm(tip_pt - start_pt)) * 0.45, r_b * 3.8)
                neck_pt = tip_pt - u * head_len
                trs_shaft.append(_cylinder_trs(start_pt, neck_pt, r_b))
                trs_head.append(_cone_trs(neck_pt, u, r_b * 2.15, max(1e-5, head_len)))
            _emit_segment_series(f"DativeShaft_{b_idx}", "cylinder", mat_d, trs_shaft)
            _emit_segment_series(f"DativeHead_{b_idx}", "cone", mat_d, trs_head)

    summary = {
        "atoms": vis_atom_count,
        "bonds": bond_instance_count,
        "frames": n_frames,
        "animated": bool(animated and n_frames > 1),
        "duration_s": round((n_frames - 1) / max(1.0, float(fps)), 3) if animated and n_frames > 1 else 0.0,
    }
    return builder, summary


def export_scene_to_glb(
    scene: PublicationScene,
    out_path: str,
    *,
    quality: str = "standard",
    apply_camera: bool = True,
    scale_angstrom_to_m: float = 0.1,
) -> dict:
    """Export a static PublicationScene to a PowerPoint-ready binary .glb file."""
    if not scene.rows:
        raise ValueError("Cannot export an empty scene to .glb")

    coords = np.array([[float(x), float(y), float(z)] for _, x, y, z in scene.rows], dtype=np.float64)
    frames_m = _transform_coords_sequence([coords], scene, apply_camera=apply_camera, angstrom_scale=scale_angstrom_to_m)
    builder, summary = _populate_glb_scene(scene, frames_m, quality=quality, animated=False)
    glb_bytes = builder.to_glb_bytes()

    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(glb_bytes)

    summary["path"] = out_path
    summary["bytes"] = len(glb_bytes)
    return summary


def _norm_num_str(s: str) -> float:
    for ch in _UNICODE_MINUSES:
        if ch in s:
            s = s.replace(ch, "-")
    return float(s)


def parse_xyz_trajectory(path: str) -> list[list[tuple[str, float, float, float]]]:
    """Parse a single- or multi-frame .xyz trajectory file into frames of (elem, x, y, z)."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()

    frames: list[list[tuple[str, float, float, float]]] = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx].strip()
        if not line:
            idx += 1
            continue
        try:
            nat = int(line.split()[0])
        except ValueError:
            idx += 1
            continue
        if nat <= 0 or idx + 1 + nat >= total + 1:
            break
        # Skip comment line at idx + 1
        atom_lines = lines[idx + 2 : idx + 2 + nat]
        if len(atom_lines) < nat:
            break
        rows: list[tuple[str, float, float, float]] = []
        valid = True
        for al in atom_lines:
            parts = al.strip().split()
            if len(parts) < 4:
                valid = False
                break
            try:
                sym = _format_element_symbol(parts[0])
                x, y, z = _norm_num_str(parts[1]), _norm_num_str(parts[2]), _norm_num_str(parts[3])
                rows.append((sym, x, y, z))
            except ValueError:
                valid = False
                break
        if valid and len(rows) == nat:
            if not frames or len(rows) == len(frames[0]):
                frames.append(rows)
        idx += 2 + nat

    if not frames:
        raise ValueError(f"No valid XYZ frames found in {os.path.basename(path)}")
    return frames


def generate_mode_frames(
    base_rows: list[tuple[str, float, float, float]],
    disp_vectors: list[float],
    *,
    n_frames: int = 24,
    amplitude: float = 0.65,
) -> list[list[tuple[str, float, float, float]]]:
    """Generate a smooth closed sinusoidal vibrational loop for a normal mode."""
    n_atoms = len(base_rows)
    if len(disp_vectors) < 3 * n_atoms:
        raise ValueError("Displacement vector length does not match atom count")
    disp = np.asarray(disp_vectors[: 3 * n_atoms], dtype=np.float64).reshape((n_atoms, 3))
    max_norm = float(np.max(np.linalg.norm(disp, axis=1)))
    if max_norm > 1.0e-9:
        disp = disp / max_norm
    base_coords = np.array([[float(x), float(y), float(z)] for _, x, y, z in base_rows], dtype=np.float64)
    elems = [str(r[0]) for r in base_rows]

    steps = max(8, int(n_frames))
    frames: list[list[tuple[str, float, float, float]]] = []
    # 0..steps inclusive returns exact start pose at the final frame for seamless glTF loop
    for k in range(steps + 1):
        phase = math.sin(2.0 * math.pi * k / steps) * float(amplitude)
        c_k = base_coords + disp * phase
        frames.append([
            (elems[a], float(c_k[a, 0]), float(c_k[a, 1]), float(c_k[a, 2]))
            for a in range(n_atoms)
        ])
    return frames


def parse_orca_animation_sources(path: str) -> dict:
    """Inspect an ORCA output file for optimization/IRC frames and vibrational modes."""
    from modules.orca_parser import ORCAParser

    parser = ORCAParser(path)
    traj_raw = parser.get_trajectory()
    opt_frames = [
        [(_format_element_symbol(g.atom), float(g.x), float(g.y), float(g.z)) for g in fr]
        for fr in traj_raw
        if fr
    ]
    base_raw = parser.get_geometry()
    base_rows = [(_format_element_symbol(g.atom), float(g.x), float(g.y), float(g.z)) for g in base_raw]

    freqs = parser.get_frequencies()
    normal_modes = parser.get_normal_modes()
    modes = []
    for f in freqs:
        vec = normal_modes.get(int(f.mode))
        if vec and base_rows and len(vec) >= 3 * len(base_rows):
            modes.append({
                "mode": int(f.mode),
                "freq_cm1": float(f.frequency),
                "intensity": float(f.intensity),
                "is_imag": float(f.frequency) < 0.0,
                "disp": vec,
            })
    # Show imaginary TS modes first
    modes.sort(key=lambda m: (0 if m["is_imag"] else 1, m["freq_cm1"], m["mode"]))
    return {
        "base_rows": base_rows,
        "opt_frames": opt_frames,
        "modes": modes,
    }


def export_trajectory_to_glb(
    frames: list[list[tuple[str, float, float, float]]],
    out_path: str,
    *,
    base_scene: PublicationScene | None = None,
    fps: float = 15.0,
    loop_mode: str = "pingpong",
    quality: str = "standard",
    apply_camera: bool = True,
    max_frames: int = 80,
    scale_angstrom_to_m: float = 0.1,
) -> dict:
    """Export a multi-frame trajectory or vibration loop to an animated .glb file."""
    if not frames or not frames[0]:
        raise ValueError("Trajectory contains no coordinate frames")

    n_atoms = len(frames[0])
    for idx, fr in enumerate(frames):
        if len(fr) != n_atoms:
            raise ValueError(f"Frame {idx} has {len(fr)} atoms, expected {n_atoms}")

    # Subsample cleanly if trajectory has very many frames
    work_frames = list(frames)
    if max_frames >= 4 and len(work_frames) > max_frames:
        picks = np.linspace(0, len(work_frames) - 1, max_frames).round().astype(int).tolist()
        work_frames = [work_frames[p] for p in picks]

    # Build closed loop for seamless PowerPoint playback
    mode = (loop_mode or "pingpong").strip().lower()
    if mode == "pingpong" and len(work_frames) >= 2:
        looped = work_frames + work_frames[-2:0:-1] + [work_frames[0]]
    elif len(work_frames) >= 2 and mode == "forward_closed":
        looped = work_frames + [work_frames[0]]
    else:
        looped = work_frames

    if base_scene is not None and len(base_scene.rows) == n_atoms:
        scene_tpl = PublicationScene.from_dict(base_scene.to_dict())
        scene_tpl.rows = [(str(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in work_frames[0]]
    else:
        scene_tpl = PublicationScene(
            title=os.path.splitext(os.path.basename(out_path))[0],
            rows=work_frames[0],
        )
        if base_scene is not None:
            scene_tpl.camera = base_scene.camera
            scene_tpl.style = base_scene.style

    coords_ang = [
        np.array([[float(x), float(y), float(z)] for _, x, y, z in fr], dtype=np.float64)
        for fr in looped
    ]
    frames_m = _transform_coords_sequence(
        coords_ang, scene_tpl, apply_camera=apply_camera, angstrom_scale=scale_angstrom_to_m
    )

    builder, summary = _populate_glb_scene(
        scene_tpl, frames_m, fps=fps, quality=quality, animated=len(frames_m) > 1
    )
    glb_bytes = builder.to_glb_bytes(anim_name="AutoChemy_3D_Animation")

    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(glb_bytes)

    summary["path"] = out_path
    summary["bytes"] = len(glb_bytes)
    return summary
