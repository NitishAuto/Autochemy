"""ChemDraw-style 2D sketch engine, inline shorthand label resolver,
CDXML/CDX/MOL/SMILES parsers, clipboard reader, freehand stroke recognizer,
and bidirectional 2D <-> 3D converter for AutoChemy's Molecule Editor.

Pure Python + NumPy (no Tkinter required) so every function can be unit tested.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Sequence, Set, Tuple
import xml.etree.ElementTree as ET

import numpy as np

from modules import mol_editor_engine as eng

STANDARD_BOND_LEN = 1.45

# Shorthand chemical labels -> mol_editor_engine.FRAGMENTS keys (case-insensitive)
GROUP_ALIASES: Dict[str, str] = {
    "h": "Hydrogen (-H)",
    "f": "Fluoro (-F)",
    "cl": "Chloro (-Cl)",
    "br": "Bromo (-Br)",
    "i": "Iodo (-I)",
    "ch3": "Methyl (-CH3)",
    "me": "Methyl (-CH3)",
    "h3c": "Methyl (-CH3)",
    "cf3": "Trifluoromethyl (-CF3)",
    "f3c": "Trifluoromethyl (-CF3)",
    "et": "Ethyl (-CH2CH3)",
    "ch2ch3": "Ethyl (-CH2CH3)",
    "c2h5": "Ethyl (-CH2CH3)",
    "tbu": "tert-Butyl (-tBu)",
    "t-bu": "tert-Butyl (-tBu)",
    "c(ch3)3": "tert-Butyl (-tBu)",
    "cme3": "tert-Butyl (-tBu)",
    "oh": "Hydroxyl (-OH)",
    "ho": "Hydroxyl (-OH)",
    "ome": "Methoxy (-OMe)",
    "och3": "Methoxy (-OMe)",
    "meo": "Methoxy (-OMe)",
    "ch3o": "Methoxy (-CH3O)".replace("CH3O", "OMe"),
    "nh2": "Amino (-NH2)",
    "h2n": "Amino (-NH2)",
    "nme2": "Dimethylamino (-NMe2)",
    "n(ch3)2": "Dimethylamino (-NMe2)",
    "cn": "Cyano (-CN)",
    "nc": "Cyano (-CN)",
    "no2": "Nitro (-NO2)",
    "o2n": "Nitro (-NO2)",
    "cho": "Formyl (-CHO)",
    "ohc": "Formyl (-CHO)",
    "cooh": "Carboxyl (-COOH)",
    "co2h": "Carboxyl (-COOH)",
    "hooc": "Carboxyl (-COOH)",
    "ch=ch2": "Vinyl (-CH=CH2)",
    "vinyl": "Vinyl (-CH=CH2)",
    "cch": "Ethynyl (-C≡CH)",
    "c#ch": "Ethynyl (-C≡CH)",
    "ph": "Phenyl (-Ph)",
    "c6h5": "Phenyl (-Ph)",
    "phenyl": "Phenyl (-Ph)",
    "4-py": "4-Pyridyl (-4-Py)",
    "py": "4-Pyridyl (-4-Py)",
    "2-py": "2-Pyridyl (-2-Py)",
    "co": "Carbonyl (-CO)",
    "ph2": "Phosphine (-PH2)",
}
# Ensure exact key mapping for ch3o
GROUP_ALIASES["ch3o"] = "Methoxy (-OMe)"

_SINGLE_ELEM_FRAGS = {"H", "F", "Cl", "Br", "I"}


# ======================================================================
# 2D Sketch Data Model
# ======================================================================

@dataclass
class SketchNode:
    id: int
    x: float
    y: float
    label: str = "C"
    hydrogens: Optional[int] = None  # as written in a SMILES bracket; None: from the usual valence

    @property
    def is_carbon_plain(self) -> bool:
        return (self.label or "C").strip() in ("", "C", "c")


@dataclass
class SketchBond:
    a: int
    b: int
    order: int = 1


@dataclass
class Sketch2D:
    nodes: List[SketchNode] = field(default_factory=list)
    bonds: List[SketchBond] = field(default_factory=list)
    title: str = ""
    note: str = ""  # what the person must know about the 3D shape built from this drawing
    stereo_lost: bool = False  # the SMILES names an isomer, which the builder does not follow

    def next_id(self) -> int:
        return (max((n.id for n in self.nodes), default=0)) + 1

    def node_by_id(self, nid: int) -> Optional[SketchNode]:
        for n in self.nodes:
            if n.id == nid:
                return n
        return None

    def copy(self) -> "Sketch2D":
        return Sketch2D(
            nodes=[SketchNode(n.id, n.x, n.y, n.label, n.hydrogens) for n in self.nodes],
            bonds=[SketchBond(b.a, b.b, b.order) for b in self.bonds],
            title=self.title,
            stereo_lost=self.stereo_lost,
        )

    def add_node(self, x: float, y: float, label: str = "C") -> SketchNode:
        n = SketchNode(self.next_id(), float(x), float(y), (label or "C").strip())
        self.nodes.append(n)
        return n

    def find_bond(self, a_id: int, b_id: int) -> Optional[SketchBond]:
        for b in self.bonds:
            if (b.a == a_id and b.b == b_id) or (b.a == b_id and b.b == a_id):
                return b
        return None

    def add_or_cycle_bond(self, a_id: int, b_id: int, order: Optional[int] = None) -> Optional[SketchBond]:
        if a_id == b_id:
            return None
        if self.node_by_id(a_id) is None or self.node_by_id(b_id) is None:
            return None
        existing = self.find_bond(a_id, b_id)
        if existing is not None:
            if order is not None:
                existing.order = max(1, min(3, int(order)))
            else:
                existing.order = 1 if existing.order >= 3 else existing.order + 1
            return existing
        nb = SketchBond(a_id, b_id, max(1, min(3, int(order or 1))))
        self.bonds.append(nb)
        return nb

    def delete_node(self, nid: int) -> bool:
        before = len(self.nodes)
        self.nodes = [n for n in self.nodes if n.id != nid]
        self.bonds = [b for b in self.bonds if b.a != nid and b.b != nid]
        return len(self.nodes) < before

    def delete_bond(self, a_id: int, b_id: int) -> bool:
        before = len(self.bonds)
        self.bonds = [b for b in self.bonds if not ((b.a == a_id and b.b == b_id) or (b.a == b_id and b.b == a_id))]
        return len(self.bonds) < before

    def neighbors(self, nid: int) -> List[int]:
        out: List[int] = []
        for b in self.bonds:
            if b.a == nid:
                out.append(b.b)
            elif b.b == nid:
                out.append(b.a)
        return out

    def find_nearest_node(self, x: float, y: float, max_dist: float = 0.55) -> Optional[SketchNode]:
        best_n = None
        best_d2 = max_dist * max_dist
        for n in self.nodes:
            d2 = (n.x - x) ** 2 + (n.y - y) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_n = n
        return best_n

    def find_nearest_bond(self, x: float, y: float, max_dist: float = 0.42) -> Optional[SketchBond]:
        best_b = None
        best_d = max_dist
        for b in self.bonds:
            na = self.node_by_id(b.a)
            nb = self.node_by_id(b.b)
            if na is None or nb is None:
                continue
            vx, vy = nb.x - na.x, nb.y - na.y
            l2 = vx * vx + vy * vy
            if l2 < 1e-12:
                continue
            t = max(0.0, min(1.0, ((x - na.x) * vx + (y - na.y) * vy) / l2))
            px, py = na.x + t * vx, na.y + t * vy
            d = math.hypot(x - px, y - py)
            if d <= best_d:
                best_d = d
                best_b = b
        return best_b

    def median_bond_length(self) -> float:
        lens = []
        for b in self.bonds:
            na = self.node_by_id(b.a)
            nb = self.node_by_id(b.b)
            if na is not None and nb is not None:
                d = math.hypot(nb.x - na.x, nb.y - na.y)
                if d > 1e-4:
                    lens.append(d)
        if not lens:
            return STANDARD_BOND_LEN
        lens.sort()
        return lens[len(lens) // 2]

    def normalize_bond_length(self, target: float = STANDARD_BOND_LEN, center: bool = True) -> None:
        if not self.nodes:
            return
        if self.bonds:
            med = self.median_bond_length()
            scale = (target / med) if med > 1e-5 else 1.0
        else:
            scale = 1.0
        if center:
            cx = sum(n.x for n in self.nodes) / len(self.nodes)
            cy = sum(n.y for n in self.nodes) / len(self.nodes)
        else:
            cx, cy = 0.0, 0.0
        for n in self.nodes:
            n.x = (n.x - cx) * scale
            n.y = (n.y - cy) * scale


# ======================================================================
# Chemical Shorthand Label Resolver & Direct 3D Mutation
# ======================================================================

def _clean_label_key(text: str) -> str:
    s = (text or "").strip()
    # Convert Unicode subscripts if pasted from ChemDraw/docs
    s = s.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
    s = re.sub(r"\s+", "", s)
    return s


def resolve_group_label(text: str) -> Tuple[str, str]:
    """Resolve a typed label like 'CH3', 'OMe', 'NO2', 'N', 'Cl', 'Ph'.

    Returns ``("fragment", frag_name)`` or ``("element", elem_sym)``.
    """
    cleaned = _clean_label_key(text)
    if not cleaned:
        raise ValueError("Enter an element or group label (e.g. CH3, OMe, NO2, N, Cl).")
    low = cleaned.lower()
    if text.strip() in eng.FRAGMENTS:  # the full name of a group
        return ("fragment", text.strip())

    # Exact single element in periodic table takes priority when unambiguous
    # (except H/F/Cl/Br/I which also act cleanly as elements).
    if low in GROUP_ALIASES:
        frag_name = GROUP_ALIASES[low]
        # Single-atom aliases return ("element", sym) so replacing a ring C with N/Cl works naturally
        if cleaned.capitalize() in _SINGLE_ELEM_FRAGS:
            return ("element", cleaned.capitalize())
        return ("fragment", frag_name)

    cap = eng.cap_elem(cleaned)
    if re.fullmatch(r"[A-Za-z]{1,2}", cleaned) and cap.upper() in eng.COV_RADII:
        return ("element", cap)

    raise ValueError(
        f"Unrecognized label '{text}'. Try an element (N, O, S, F, Cl, Br, Pd…) "
        "or group (CH3, CF3, Et, tBu, OH, OMe, NH2, NMe2, CN, NO2, CHO, COOH, Ph, Py)."
    )


def apply_typed_label_to_3d(
    atoms: Sequence[eng.AtomRow],
    bonds: Sequence[eng.BondEdge],
    target_idx: int,
    label_text: str,
) -> Tuple[List[eng.AtomRow], str]:
    """Apply a typed label (e.g. 'CH3', 'OMe', 'N', 'Cl') directly to 3D atom target_idx."""
    if not atoms or target_idx < 0 or target_idx >= len(atoms):
        raise ValueError("Select a valid atom first.")
    kind, val = resolve_group_label(label_text)

    if kind == "fragment":
        new_atoms = eng.attach_fragment(atoms, bonds, target_idx, val, replace_terminal=True)
        return new_atoms, f"Applied {val} at atom {target_idx + 1}."

    # Single element replacement
    el = val
    out = list(atoms)
    old_el, x, y, z = out[target_idx]
    adj = eng.build_adjacency(len(out), bonds)
    nbs = adj[target_idx]
    # If replacing a terminal H (or halogen) with a different atom, adjust bond length smoothly
    if len(nbs) == 1 and (eng.cap_elem(old_el).upper() == "H" or el.upper() in ("H", "F", "CL", "BR", "I")):
        parent = nbs[0]
        p_el, px, py, pz = out[parent]
        v = np.array([x - px, y - py, z - pz], dtype=float)
        nv = float(np.linalg.norm(v))
        if nv > 1e-6:
            bl = eng.cov_radius(p_el) + eng.cov_radius(el)
            pos = np.array([px, py, pz], dtype=float) + (v / nv) * bl
            x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    out[target_idx] = (el, x, y, z)
    return out, f"Changed atom {target_idx + 1} ({old_el}) → {el}."


# ======================================================================
# ChemDraw .cdxml (XML), .cdx (Binary), MOL, and SMILES Parsers
# ======================================================================

def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _element_num_to_sym(z: int) -> str:
    return eng.ATOMIC_NUM_TO_SYM.get(int(z), "C")


def _extract_cdxml_text(node_el: ET.Element) -> str:
    parts: List[str] = []
    for child in node_el.iter():
        if _strip_ns(child.tag) == "s" and child.text:
            parts.append(child.text)
    return "".join(parts).strip()


def parse_cdxml(text: str) -> Sketch2D:
    """Parse ChemDraw XML (.cdxml) including shorthand group labels & nested fragments."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty CDXML content.")
    # Strip any stray leading garbage before <?xml or <CDXML
    idx_xml = raw.find("<?xml")
    idx_cd = raw.find("<CDXML")
    starts = [i for i in (idx_xml, idx_cd) if i >= 0]
    if starts and min(starts) > 0:
        raw = raw[min(starts):]

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid CDXML XML: {exc}") from exc

    sketch = Sketch2D(title="ChemDraw CDXML")
    id_map: Dict[str, int] = {}

    def _walk_fragment(frag_el: ET.Element, parent_attach_id: Optional[str] = None) -> None:
        # Collect direct <n> and <b> children; handle nested <fragment> carefully
        for child in list(frag_el):
            tag = _strip_ns(child.tag)
            if tag == "n":
                cd_id = child.attrib.get("id", "")
                p_str = child.attrib.get("p", "")
                if p_str:
                    toks = p_str.split()
                    if len(toks) >= 2:
                        try:
                            px, py = float(toks[0]), -float(toks[1])  # flip Y up
                        except ValueError:
                            px, py = 0.0, 0.0
                    else:
                        px, py = 0.0, 0.0
                else:
                    px, py = 0.0, 0.0

                label = "C"
                ntype = child.attrib.get("NodeType", "")
                if "Element" in child.attrib:
                    try:
                        label = _element_num_to_sym(int(child.attrib["Element"]))
                    except ValueError:
                        label = "C"

                # Check for text label inside <t><s>...</s></t> (e.g. "CH3", "OMe", "NO2", "Ph")
                for sub in list(child):
                    stag = _strip_ns(sub.tag)
                    if stag == "t":
                        t_str = _extract_cdxml_text(sub)
                        if t_str:
                            label = t_str
                    elif stag == "fragment" and ntype == "Fragment":
                        # Expand nested ChemDraw superatom fragment directly
                        _walk_fragment(sub)
                        label = ""
                if label == "" and ntype == "Fragment":
                    continue
                if ntype == "ExternalConnectionPoint" and parent_attach_id:
                    id_map[cd_id] = id_map.get(parent_attach_id, -1)
                    continue
                sn = sketch.add_node(px, py, label=label)
                if cd_id:
                    id_map[cd_id] = sn.id
            elif tag == "b":
                b_ref = child.attrib.get("B", "")
                e_ref = child.attrib.get("E", "")
                ord_str = str(child.attrib.get("Order", "1")).strip().lower()
                if ord_str in ("2", "2.0"):
                    order = 2
                elif ord_str in ("3", "3.0"):
                    order = 3
                elif ord_str in ("1.5",):
                    order = 2
                else:
                    order = 1
                a_id = id_map.get(b_ref)
                b_id = id_map.get(e_ref)
                if a_id and b_id and a_id > 0 and b_id > 0:
                    sketch.add_or_cycle_bond(a_id, b_id, order=order)
            elif tag == "fragment":
                _walk_fragment(child)

    # First pass: collect top-level fragments (handling recursive nesting)
    found_any = False
    for el in root.iter():
        if _strip_ns(el.tag) == "page":
            for ch in list(el):
                if _strip_ns(ch.tag) == "fragment":
                    found_any = True
                    _walk_fragment(ch)
    if not found_any:
        for el in root.iter():
            if _strip_ns(el.tag) == "fragment":
                _walk_fragment(el)
                break

    if not sketch.nodes:
        raise ValueError("No chemical structure atoms found in CDXML.")
    sketch.normalize_bond_length(STANDARD_BOND_LEN)
    return sketch


def parse_cdx(data: bytes) -> Sketch2D:
    """Parse binary ChemDraw (.cdx) buffer (`VjCD0100` header + TLV object tree)."""
    if not data or len(data) < 22 or not data.startswith(b"VjCD0100"):
        raise ValueError("Not a valid binary ChemDraw (.cdx) file (missing VjCD0100 header).")

    # CDX 22-byte header: 8-byte magic + 4-byte reserved + 10-byte reserved -> TLV stream starts at byte 22
    pos = 22
    n_bytes = len(data)

    raw_nodes: Dict[int, Dict[str, object]] = {}
    raw_bonds: List[Dict[str, object]] = []
    obj_stack: List[Tuple[int, int, Dict[str, object]]] = []

    while pos + 2 <= n_bytes:
        tag = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if tag == 0:
            # EndObject
            if obj_stack:
                o_tag, o_id, props = obj_stack.pop()
                if o_tag == 0x8004:  # Node
                    raw_nodes[o_id] = props
                elif o_tag == 0x8005:  # Bond
                    raw_bonds.append(props)
                elif o_tag == 0x8006 and obj_stack:  # Text inside Node
                    parent_tag, _pid, p_props = obj_stack[-1]
                    if parent_tag == 0x8004 and props.get("text"):
                        p_props["text"] = props["text"]
            continue

        if tag & 0x8000:
            # Object header: uint32 object ID
            if pos + 4 > n_bytes:
                break
            obj_id = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            obj_stack.append((tag, obj_id, {}))
            continue

        # Property header: uint16 length (0xFFFF => uint32 extended length)
        if pos + 2 > n_bytes:
            break
        plen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if plen == 0xFFFF:
            if pos + 4 > n_bytes:
                break
            plen = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        if pos + plen > n_bytes:
            break
        val = data[pos:pos + plen]
        pos += plen

        if not obj_stack:
            continue
        _ot, _oid, props = obj_stack[-1]

        if tag == 0x0200 and plen == 8:
            # kCDXProp_2DPosition: (y, x) signed 32-bit fixed-point (1/65536 pt)
            y_fp, x_fp = struct.unpack("<ii", val)
            props["x"] = x_fp / 65536.0
            props["y"] = -y_fp / 65536.0  # flip Y up
        elif tag == 0x0400 and plen >= 2:
            # kCDXProp_Atom_Element: uint16 atomic number
            props["element"] = struct.unpack_from("<H", data, pos - plen)[0]
        elif tag == 0x0600 and plen == 4:
            # kCDXProp_Bond_Begin
            props["begin"] = struct.unpack("<I", val)[0]
        elif tag == 0x0601 and plen == 4:
            # kCDXProp_Bond_End
            props["end"] = struct.unpack("<I", val)[0]
        elif tag == 0x0604 and plen >= 2:
            # kCDXProp_Bond_Order (bitmask: 1=single, 2=double, 4=triple)
            props["order_mask"] = struct.unpack_from("<H", val, 0)[0]
        elif tag == 0x0700 and plen >= 2:
            # kCDXProp_Text: uint16 style_run_count + style_run_count * 10 bytes + text
            run_cnt = struct.unpack_from("<H", val, 0)[0]
            txt_off = 2 + run_cnt * 10
            if txt_off <= plen:
                txt = val[txt_off:].decode("utf-8", errors="ignore").strip("\x00 \r\n\t")
                if txt:
                    props["text"] = txt

    sketch = Sketch2D(title="ChemDraw CDX")
    id_map: Dict[int, int] = {}
    for cd_id, props in raw_nodes.items():
        if "x" not in props or "y" not in props:
            continue
        label = str(props.get("text") or "").strip()
        if not label:
            z_num = props.get("element", 6)
            label = _element_num_to_sym(int(z_num))
        sn = sketch.add_node(float(props["x"]), float(props["y"]), label=label)
        id_map[cd_id] = sn.id

    for bprops in raw_bonds:
        a_id = id_map.get(int(bprops.get("begin", -1)))
        b_id = id_map.get(int(bprops.get("end", -1)))
        if not a_id or not b_id:
            continue
        mask = int(bprops.get("order_mask", 1))
        if mask & 0x0004:
            order = 3
        elif mask & 0x0002:
            order = 2
        else:
            order = 1
        sketch.add_or_cycle_bond(a_id, b_id, order=order)

    if not sketch.nodes:
        raise ValueError("No atoms found in binary CDX file.")
    sketch.normalize_bond_length(STANDARD_BOND_LEN)
    return sketch


def parse_mol_to_sketch2d(text: str) -> Sketch2D:
    atoms, bonds, bo = eng.parse_mol_v2000(text)
    if not atoms:
        raise ValueError("No atoms found in MOL/SDF text.")
    sketch = Sketch2D(title="MOL/SDF")
    for el, x, y, _z in atoms:
        sketch.add_node(x, y, label=el)
    for i, j in bonds:
        sketch.add_or_cycle_bond(i + 1, j + 1, order=bo.get((i, j), 1))
    sketch.normalize_bond_length(STANDARD_BOND_LEN)
    return sketch


def parse_smiles_to_2d(smiles: str) -> Sketch2D:
    """Pure-Python SMILES parser + clean 2D layout (zero RDKit dependency)."""
    s = (smiles or "").strip().split()[0] if (smiles or "").strip() else ""
    if not s:
        raise ValueError("Empty SMILES string.")

    sketch = Sketch2D(title=s, stereo_lost=bool(re.search(r"[@/\\]", s)))
    stack: List[int] = []
    ring_open: Dict[str, Tuple[int, int]] = {}
    prev_id: Optional[int] = None
    pending_order: Optional[int] = None
    i = 0
    n = len(s)
    aromatic_ids: Set[int] = set()
    cations: Set[int] = set()

    while i < n:
        ch = s[i]
        if ch in " \t\r\n":
            break
        if ch == "(":
            if prev_id is not None:
                stack.append(prev_id)
            i += 1
            continue
        if ch == ")":
            if stack:
                prev_id = stack.pop()
            i += 1
            continue
        if ch in "-=#:.":
            pending_order = {"-": 1, "=": 2, "#": 3, ":": 2, ".": 0}.get(ch, 1)
            if ch == ".":
                prev_id = None
            i += 1
            continue
        if ch in "/\\":
            i += 1
            continue
        if ch.isdigit() or ch == "%":
            if ch == "%" and i + 2 < n:
                rkey = s[i + 1:i + 3]
                i += 3
            else:
                rkey = ch
                i += 1
            if prev_id is None:
                continue
            if rkey in ring_open:
                o_id, o_ord = ring_open.pop(rkey)
                ord_val = pending_order if (pending_order and pending_order > 0) else (o_ord if o_ord > 0 else 1)
                sketch.add_or_cycle_bond(prev_id, o_id, order=ord_val)
            else:
                ring_open[rkey] = (prev_id, pending_order or 0)
            pending_order = None
            continue

        # Atom token
        aromatic = False
        hydrogens: Optional[int] = None
        if ch == "[":
            end = s.find("]", i + 1)
            if end < 0:
                raise ValueError(f"Unclosed bracket in SMILES: {s}")
            inner = s[i + 1:end]
            # "nH" is nitrogen with a hydrogen, not an element with two letters
            m = re.match(r"^\d*([A-Z][a-z]?|se|as|[bcnops])(?:@{0,2})(H\d*)?", inner)
            if not m:
                raise ValueError(f"Bad bracket atom '[{inner}]' in SMILES.")
            raw_sym = m.group(1)
            aromatic = raw_sym[0].islower()
            label = eng.cap_elem(raw_sym)
            hydrogens = int(m.group(2)[1:] or 1) if m.group(2) else 0
            i = end + 1
        elif ch in "BCNOPSFI" or (ch == "C" and i + 1 < n and s[i + 1] == "l") or (ch == "B" and i + 1 < n and s[i + 1] == "r"):
            if s[i:i + 2] in ("Cl", "Br"):
                label = s[i:i + 2]
                i += 2
            else:
                label = ch
                i += 1
        elif ch in "cnospb":
            aromatic = True
            label = ch.upper()
            i += 1
        else:
            raise ValueError(f"Unsupported SMILES character '{ch}' in '{s}'.")

        node = sketch.add_node(0.0, 0.0, label=label)
        node.hydrogens = hydrogens
        if aromatic:
            aromatic_ids.add(node.id)
            if ch == "[" and "+" in inner:
                cations.add(node.id)
        if prev_id is not None:
            ord_val = pending_order if pending_order is not None else 1
            if ord_val > 0:
                sketch.add_or_cycle_bond(prev_id, node.id, order=ord_val)
        prev_id = node.id
        pending_order = None

    if not sketch.nodes:
        raise ValueError("No atoms parsed from SMILES.")

    if aromatic_ids:
        _kekulize_sketch(sketch, aromatic_ids, cations)

    # 2D layout: place cycles as regular polygons + Kamada/spring relaxation
    _layout_sketch_2d(sketch, bond_len=STANDARD_BOND_LEN)
    return sketch


def _kekulize_sketch(sketch: Sketch2D, aromatic_ids: Set[int], cations: Set[int] = frozenset()) -> None:
    """Assign an exact maximum Kekulé matching of double bonds on aromatic atoms."""
    aro_edges = [
        b for b in sketch.bonds
        if b.a in aromatic_ids and b.b in aromatic_ids and b.order == 1
    ]
    if not aro_edges:
        return

    # Exclude heteroatoms already satisfied by degree (e.g. pyrrole n, furan o, thiophene s)
    deg: Dict[int, int] = {}
    for b in sketch.bonds:
        deg[b.a] = deg.get(b.a, 0) + b.order
        deg[b.b] = deg.get(b.b, 0) + b.order

    # A ring atom that already has a double bond, such as the C=O of quinacridone, takes no second one
    target_atoms = aromatic_ids - {i for b in sketch.bonds if b.order >= 2 for i in (b.a, b.b)}
    for nd in sketch.nodes:
        if nd.id in target_atoms and nd.id not in cations and nd.label in ("O", "S", "Se") and deg.get(nd.id, 0) >= 2:
            target_atoms.discard(nd.id)
        elif nd.id in target_atoms and nd.label in ("N", "P") and (nd.hydrogens or (deg.get(nd.id, 0) >= 3 and nd.id not in cations)):
            target_atoms.discard(nd.id)  # its lone pair belongs to the ring, as in pyrrole

    adj: Dict[int, List[int]] = {aid: [] for aid in target_atoms}
    for b in aro_edges:
        if b.a in target_atoms and b.b in target_atoms:
            adj[b.a].append(b.b)
            adj[b.b].append(b.a)

    # Exact backtracking maximum matching (capped safely for very large PAHs)
    ordered = sorted(target_atoms, key=lambda aid: len(adj[aid]))
    best: Dict[int, int] = {}
    cur: Dict[int, int] = {}
    nodes_explored = [0]

    def _bt(idx: int) -> None:
        if nodes_explored[0] > 20000:
            return
        nodes_explored[0] += 1
        while idx < len(ordered) and ordered[idx] in cur:
            idx += 1
        if idx >= len(ordered):
            if len(cur) > len(best):
                best.clear()
                best.update(cur)
            return
        u = ordered[idx]
        # Prune if even matching all remaining cannot beat best
        if len(cur) + (len(ordered) - idx) <= len(best):
            return
        for v in adj[u]:
            if v in cur:
                continue
            cur[u] = v
            cur[v] = u
            _bt(idx + 1)
            del cur[u]
            del cur[v]
            if len(best) == len(ordered):
                return
        # Option: leave u unmatched (handles odd-membered aromatic rings like pyrrole)
        _bt(idx + 1)

    _bt(0)
    seen_pairs: Set[Tuple[int, int]] = set()
    for u, v in best.items():
        pair = (min(u, v), max(u, v))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        bd = sketch.find_bond(u, v)
        if bd is not None:
            bd.order = 2


def _layout_sketch_2d(sketch: Sketch2D, bond_len: float = STANDARD_BOND_LEN) -> None:
    """Clean 2D layout: rings as regular polygons, everything else as far apart as the bonds between them allow.

    Every pair of atoms gets a target distance (stress majorization). The best of several starts is taken,
    because one start can fold two parts of a molecule over each other.
    """
    n = len(sketch.nodes)
    if n <= 1:
        return
    id_to_i = {nd.id: idx for idx, nd in enumerate(sketch.nodes)}
    edges = [(id_to_i[b.a], id_to_i[b.b]) for b in sketch.bonds if b.a in id_to_i and b.b in id_to_i]
    adj = eng.build_adjacency(n, edges)

    # Target distances in bond lengths: number of bonds, shortened for the usual zigzag
    steps = np.full((n, n), np.inf)
    for start in range(n):
        steps[start, start] = 0
        queue = [start]
        for i in queue:
            for j in adj[i]:
                if steps[start, j] == np.inf:
                    steps[start, j] = steps[start, i] + 1
                    queue.append(j)
    parts: List[List[int]] = []
    for i in range(n):
        if not any(i in part for part in parts):
            parts.append([j for j in range(n) if steps[i, j] < np.inf])
    zigzag = math.sqrt(3.0) / 2.0
    target = np.where(steps <= 1, steps, steps * zigzag + (steps % 2) * 0.1)
    weight = np.where(steps > 0, 1.0 / np.maximum(steps, 1) ** 2, 0.0)
    weight[steps == 1] = 4.0
    for ring in sorted(eng.small_rings(adj, largest=8), key=len, reverse=True):
        size = len(ring)
        for a in range(size):
            for b in range(a + 1, size):
                chord = math.sin(math.pi * (b - a) / size) / math.sin(math.pi / size)
                i, j = ring[a], ring[b]
                target[i, j] = target[j, i] = chord
                weight[i, j] = weight[j, i] = 4.0

    pos = np.zeros((n, 2))
    offset = 0.0
    for part in parts:
        xy = _stress_layout(target[np.ix_(part, part)], weight[np.ix_(part, part)], steps[np.ix_(part, part)])
        xy[:, 0] += offset - xy[:, 0].min()
        offset = xy[:, 0].max() + 2.0
        pos[part] = xy

    for idx, nd in enumerate(sketch.nodes):
        nd.x = float(pos[idx, 0] * bond_len)
        nd.y = float(pos[idx, 1] * bond_len)
    sketch.normalize_bond_length(bond_len)


def _majorize(xy: np.ndarray, target: np.ndarray, w: np.ndarray, turns: int) -> np.ndarray:
    """Move points, in the plane or in space, until their distances fit the targets."""
    inverse = np.linalg.pinv(np.diag(w.sum(axis=1)) - w)
    for _ in range(turns):
        now = np.sqrt(((xy[:, None] - xy[None]) ** 2).sum(axis=2)) + 1e-6
        pull = -w * target / now
        np.fill_diagonal(pull, 0.0)
        np.fill_diagonal(pull, -pull.sum(axis=1))
        new = inverse @ (pull @ xy)
        done = np.abs(new - xy).max() < 1e-4
        xy = new
        if done:
            break
    return xy


def _stress_layout(target: np.ndarray, weight: np.ndarray, steps: np.ndarray) -> np.ndarray:
    """Positions of one connected molecule in units of a bond length."""
    n = len(target)
    if n == 1:
        return np.zeros((1, 2))
    centre = np.eye(n) - 1.0 / n
    values, vectors = np.linalg.eigh(-0.5 * centre @ target ** 2 @ centre)
    flat = vectors[:, -2:] * np.sqrt(np.maximum(values[-2:], 0.01))
    rng = np.random.default_rng(7)
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n) if steps[i, j] == 1]
    ends = np.array(pairs, dtype=int)
    apart = np.triu(steps > 1, 1)

    def faults(xy: np.ndarray) -> float:
        """Crossing bonds and atoms that lie on each other count most, then the remaining stress."""
        now = np.sqrt(((xy[:, None] - xy[None]) ** 2).sum(axis=2))
        close = np.maximum(0.0, 0.75 - now)[apart].sum()
        p, q = xy[ends[:, 0]], xy[ends[:, 1]]

        def side(a, b, c):
            return (b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0])

        s1, s2 = side(p[:, None], q[:, None], p[None]), side(p[:, None], q[:, None], q[None])
        cross = (s1 * s2 < -1e-9) & (s1.T * s2.T < -1e-9)
        shared = (ends[:, None, :, None] == ends[None, :, None, :]).any(axis=(2, 3))
        return 20.0 * np.count_nonzero(np.triu(cross & ~shared, 1)) + 40.0 * close + float((weight * (now - target) ** 2).sum())

    # Loose weights find the right arrangement, the real ones make the rings regular
    loose = np.where(steps > 0, 1.0 / np.maximum(steps, 1) ** 2, 0.0)
    best, best_score = flat, math.inf
    for attempt in range(12):
        start = flat + rng.normal(0.0, 0.05 + 0.25 * attempt, flat.shape)
        xy = _majorize(_majorize(start, target, loose, 60), target, weight, 200)
        score = faults(xy)
        if score < best_score - 1e-6:
            best, best_score = xy, score
        if best_score < 20.0 and attempt >= 2:
            break
    return best


def read_chemdraw_clipboard(tk_root=None) -> Tuple[Optional[Sketch2D], str]:
    """Read a chemical structure from the OS clipboard (CDXML, CDX, MOL, or SMILES)."""
    # 1) Linux clipboard target probing (xclip / wl-paste)
    if sys.platform.startswith("linux"):
        if shutil.which("wl-paste"):
            try:
                t_res = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=2)
                types = set(t_res.stdout.splitlines())
                for mime in ("chemical/x-cdxml", "text/xml"):
                    if mime in types:
                        d = subprocess.run(["wl-paste", "--type", mime], capture_output=True, timeout=2)
                        txt = d.stdout.decode("utf-8", errors="replace")
                        if "<CDXML" in txt:
                            return parse_cdxml(txt), "CDXML (clipboard)"
                if "chemical/x-cdx" in types:
                    d = subprocess.run(["wl-paste", "--type", "chemical/x-cdx"], capture_output=True, timeout=2)
                    if d.stdout.startswith(b"VjCD0100"):
                        return parse_cdx(d.stdout), "CDX (clipboard)"
                if "chemical/x-mdl-molfile" in types:
                    d = subprocess.run(["wl-paste", "--type", "chemical/x-mdl-molfile"], capture_output=True, timeout=2)
                    txt = d.stdout.decode("utf-8", errors="replace")
                    if "V2000" in txt:
                        return parse_mol_to_sketch2d(txt), "MOL (clipboard)"
            except Exception:
                pass
        if shutil.which("xclip"):
            try:
                t_res = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"], capture_output=True, text=True, timeout=2)
                types = set(t_res.stdout.splitlines())
                for mime in ("chemical/x-cdxml", "text/xml"):
                    if mime in types:
                        d = subprocess.run(["xclip", "-selection", "clipboard", "-t", mime, "-o"], capture_output=True, timeout=2)
                        txt = d.stdout.decode("utf-8", errors="replace")
                        if "<CDXML" in txt:
                            return parse_cdxml(txt), "CDXML (clipboard)"
                if "chemical/x-cdx" in types:
                    d = subprocess.run(["xclip", "-selection", "clipboard", "-t", "chemical/x-cdx", "-o"], capture_output=True, timeout=2)
                    if d.stdout.startswith(b"VjCD0100"):
                        return parse_cdx(d.stdout), "CDX (clipboard)"
                if "chemical/x-mdl-molfile" in types:
                    d = subprocess.run(["xclip", "-selection", "clipboard", "-t", "chemical/x-mdl-molfile", "-o"], capture_output=True, timeout=2)
                    txt = d.stdout.decode("utf-8", errors="replace")
                    if "V2000" in txt:
                        return parse_mol_to_sketch2d(txt), "MOL (clipboard)"
            except Exception:
                pass

    # 2) Windows native clipboard formats (ChemDraw Desktop copies CDXML / CDX / MDLCT)
    if os.name == "nt":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            if user32.OpenClipboard(None):
                try:
                    for fmt_name, parser_kind in (
                        ("CDXML", "cdxml"),
                        ("ChemDraw Interchange Format", "cdx"),
                        ("MDLCT", "mol"),
                    ):
                        fmt_id = user32.RegisterClipboardFormatW(fmt_name)
                        if fmt_id and user32.IsClipboardFormatAvailable(fmt_id):
                            handle = user32.GetClipboardData(fmt_id)
                            if handle:
                                size = kernel32.GlobalSize(handle)
                                ptr = kernel32.GlobalLock(handle)
                                try:
                                    raw = ctypes.string_at(ptr, size)
                                finally:
                                    kernel32.GlobalUnlock(handle)
                                if parser_kind == "cdxml":
                                    txt = raw.decode("utf-8", errors="ignore").strip("\x00")
                                    if "<CDXML" in txt:
                                        return parse_cdxml(txt), "ChemDraw CDXML (clipboard)"
                                elif parser_kind == "cdx" and raw.startswith(b"VjCD0100"):
                                    return parse_cdx(raw), "ChemDraw CDX (clipboard)"
                                elif parser_kind == "mol":
                                    txt = raw.decode("utf-8", errors="ignore").strip("\x00")
                                    if "V2000" in txt:
                                        return parse_mol_to_sketch2d(txt), "MOL (clipboard)"
                finally:
                    user32.CloseClipboard()
        except Exception:
            pass

    # 3) Plain-text fallback via Tkinter clipboard (CDXML, MOL, XYZ/coord, or SMILES)
    if tk_root is not None:
        try:
            txt = (tk_root.clipboard_get() or "").strip()
        except Exception:
            txt = ""
        if txt:
            if "<CDXML" in txt:
                return parse_cdxml(txt), "CDXML (clipboard)"
            if "V2000" in txt:
                return parse_mol_to_sketch2d(txt), "MOL (clipboard)"
            if re.fullmatch(r"[A-Za-z0-9@+\-\[\]\(\)=#$:/\\.%]+", txt) and len(txt) <= 250:
                try:
                    return parse_smiles_to_2d(txt), f"SMILES ({txt[:24]})"
                except Exception:
                    pass
    return None, "No ChemDraw / CDXML / MOL / SMILES structure found on clipboard."


# ======================================================================
# 2D Ring Stamping / Fusing & Freehand Stroke Recognition
# ======================================================================

def stamp_ring(
    sketch: Sketch2D,
    *,
    ring_size: int = 6,
    aromatic: bool = False,
    center_xy: Tuple[float, float] = (0.0, 0.0),
    target_bond: Optional[SketchBond] = None,
    target_node: Optional[SketchNode] = None,
    bond_len: float = STANDARD_BOND_LEN,
) -> List[int]:
    """Stamp a regular polygon ring (or fuse onto target_bond / attach to target_node)."""
    m = max(3, min(8, int(ring_size)))
    radius = bond_len / (2.0 * math.sin(math.pi / m))
    created_ids: List[int] = []

    if target_bond is not None:
        na = sketch.node_by_id(target_bond.a)
        nb = sketch.node_by_id(target_bond.b)
        if na is not None and nb is not None:
            mx, my = 0.5 * (na.x + nb.x), 0.5 * (na.y + nb.y)
            vx, vy = nb.x - na.x, nb.y - na.y
            elen = max(1e-6, math.hypot(vx, vy))
            ux, uy = vx / elen, vy / elen
            nx, ny = -uy, ux  # left normal
            # Flip normal to point AWAY from existing neighbors centroid
            nbr_pts = []
            for nid in sketch.neighbors(na.id) + sketch.neighbors(nb.id):
                if nid not in (na.id, nb.id):
                    nd = sketch.node_by_id(nid)
                    if nd is not None:
                        nbr_pts.append((nd.x, nd.y))
            if nbr_pts:
                cx_n = sum(p[0] for p in nbr_pts) / len(nbr_pts)
                cy_n = sum(p[1] for p in nbr_pts) / len(nbr_pts)
                if (cx_n - mx) * nx + (cy_n - my) * ny > 0:
                    nx, ny = -nx, -ny
            apothem = (elen * 0.5) / math.tan(math.pi / m)
            rcx, rcy = mx + nx * apothem, my + ny * apothem
            r_use = math.hypot(na.x - rcx, na.y - rcy)
            a_ang = math.atan2(na.y - rcy, na.x - rcx)
            b_ang = math.atan2(nb.y - rcy, nb.x - rcx)
            # Determine angular step direction from a -> b along the short arc
            diff = ((b_ang - a_ang + math.pi) % (2.0 * math.pi)) - math.pi
            step = -2.0 * math.pi / m if diff > 0 else 2.0 * math.pi / m

            ring_ids = [na.id]
            for k in range(1, m - 1):
                ang = a_ang + k * step
                px, py = rcx + r_use * math.cos(ang), rcy + r_use * math.sin(ang)
                existing = sketch.find_nearest_node(px, py, max_dist=0.35 * bond_len)
                if existing is not None:
                    ring_ids.append(existing.id)
                else:
                    nd = sketch.add_node(px, py, label="C")
                    ring_ids.append(nd.id)
                    created_ids.append(nd.id)
            ring_ids.append(nb.id)
            for k in range(m):
                u, v = ring_ids[k], ring_ids[(k + 1) % m]
                if sketch.find_bond(u, v) is None:
                    sketch.add_or_cycle_bond(u, v, order=1)
            if aromatic and m == 6:
                # Set alternating double bonds on new edges only (avoid double-double conflicts)
                used_dbl = set()
                for b_ex in sketch.bonds:
                    if b_ex.order >= 2:
                        used_dbl.add(b_ex.a)
                        used_dbl.add(b_ex.b)
                for k in range(m - 1):
                    u, v = ring_ids[k], ring_ids[(k + 1) % m]
                    if u in used_dbl or v in used_dbl:
                        continue
                    bd = sketch.find_bond(u, v)
                    if bd is not None and bd is not target_bond:
                        bd.order = 2
                        used_dbl.add(u)
                        used_dbl.add(v)
            return created_ids

    if target_node is not None:
        # Attach outward from target_node along open direction
        nbs = [sketch.node_by_id(nid) for nid in sketch.neighbors(target_node.id)]
        nbs = [x for x in nbs if x is not None]
        if nbs:
            sx = sum(x.x - target_node.x for x in nbs)
            sy = sum(x.y - target_node.y for x in nbs)
            ln = math.hypot(sx, sy)
            dx, dy = (-sx / ln, -sy / ln) if ln > 1e-5 else (1.0, 0.0)
        else:
            dx, dy = 1.0, 0.0
        attach_x = target_node.x + dx * bond_len
        attach_y = target_node.y + dy * bond_len
        rcx = attach_x + dx * radius
        rcy = attach_y + dy * radius
        base_ang = math.atan2(-dy, -dx)
        ring_ids = []
        for k in range(m):
            ang = base_ang + k * (2.0 * math.pi / m)
            nd = sketch.add_node(rcx + radius * math.cos(ang), rcy + radius * math.sin(ang), label="C")
            ring_ids.append(nd.id)
            created_ids.append(nd.id)
        sketch.add_or_cycle_bond(target_node.id, ring_ids[0], order=1)
        for k in range(m):
            ord_v = 2 if (aromatic and m == 6 and k % 2 == 0) else 1
            sketch.add_or_cycle_bond(ring_ids[k], ring_ids[(k + 1) % m], order=ord_v)
        return created_ids

    # Free stamp centered at center_xy
    cx, cy = center_xy
    ring_ids = []
    for k in range(m):
        ang = math.pi / 2.0 + k * (2.0 * math.pi / m)
        nd = sketch.add_node(cx + radius * math.cos(ang), cy + radius * math.sin(ang), label="C")
        ring_ids.append(nd.id)
        created_ids.append(nd.id)
    for k in range(m):
        ord_v = 2 if (aromatic and m == 6 and k % 2 == 0) else 1
        sketch.add_or_cycle_bond(ring_ids[k], ring_ids[(k + 1) % m], order=ord_v)
    return created_ids


def _rdp_simplify(pts: Sequence[Tuple[float, float]], eps: float) -> List[Tuple[float, float]]:
    if len(pts) <= 2:
        return list(pts)
    x1, y1 = pts[0]
    x2, y2 = pts[-1]
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    max_d = -1.0
    idx = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if l2 < 1e-12:
            d = math.hypot(px - x1, py - y1)
        else:
            t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / l2))
            d = math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))
        if d > max_d:
            max_d = d
            idx = i
    if max_d > eps:
        left = _rdp_simplify(pts[:idx + 1], eps)
        right = _rdp_simplify(pts[idx:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def recognize_freehand_stroke(
    points: Sequence[Tuple[float, float]],
    sketch: Sketch2D,
    bond_len: float = STANDARD_BOND_LEN,
) -> str:
    """Interpret a mouse freehand stroke as a bond cycle, ring, or snapped bond chain."""
    if len(points) < 2:
        return "Stroke too short."
    path_len = sum(math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1]) for i in range(len(points) - 1))
    if path_len < 0.18 * bond_len:
        # Treat tiny tap near a bond as cycle bond order
        mx, my = points[0]
        bd = sketch.find_nearest_bond(mx, my, max_dist=0.45 * bond_len)
        if bd is not None:
            bd.order = 1 if bd.order >= 3 else bd.order + 1
            return f"Bond order set to {bd.order}."
        return "Tap too short."

    simp = _rdp_simplify(points, eps=0.26 * bond_len)
    sx, sy = points[0]
    ex, ey = points[-1]
    close_dist = math.hypot(ex - sx, ey - sy)

    # Check closed loop -> snap to 5- or 6-membered ring
    if len(points) >= 10 and close_dist <= 0.95 * bond_len and path_len >= 2.2 * bond_len:
        cx = sum(p[0] for p in points) / len(points)
        cy = sum(p[1] for p in points) / len(points)
        # Shoelace area
        area = 0.5 * abs(sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1] for i in range(len(points))))
        if area > 0.25 * bond_len * bond_len:
            n_verts = len(simp) - 1 if len(simp) > 3 else 6
            rsize = 5 if n_verts <= 5 else 6
            # Auto-fuse if a bond lies near the loop edge
            fuse_bond = None
            for b in sketch.bonds:
                na, nb = sketch.node_by_id(b.a), sketch.node_by_id(b.b)
                if na and nb:
                    bmx, bmy = 0.5 * (na.x + nb.x), 0.5 * (na.y + nb.y)
                    r_est = math.sqrt(area / math.pi)
                    if abs(math.hypot(bmx - cx, bmy - cy) - r_est) < 0.75 * bond_len:
                        fuse_bond = b
                        break
            stamp_ring(sketch, ring_size=rsize, aromatic=(rsize == 6), center_xy=(cx, cy), target_bond=fuse_bond, bond_len=bond_len)
            return f"Snapped loop to {rsize}-membered ring" + (" (fused)." if fuse_bond else ".")

    # Short straight stroke near a bond midpoint -> cycle bond order (double/triple)
    if len(simp) == 2 and path_len < 1.35 * bond_len:
        mx, my = 0.5 * (sx + ex), 0.5 * (sy + ey)
        bd = sketch.find_nearest_bond(mx, my, max_dist=0.36 * bond_len)
        if bd is not None:
            na, nb = sketch.node_by_id(bd.a), sketch.node_by_id(bd.b)
            if na and nb:
                dot = abs((ex - sx) * (nb.x - na.x) + (ey - sy) * (nb.y - na.y))
                denom = max(1e-6, path_len * math.hypot(nb.x - na.x, nb.y - na.y))
                if dot / denom > 0.75:
                    bd.order = 1 if bd.order >= 3 else bd.order + 1
                    return f"Bond order set to {bd.order}."

    # Open polyline -> snapped bond chain
    prev_node: Optional[SketchNode] = None
    added_bonds = 0
    for idx, (px, py) in enumerate(simp):
        hit = sketch.find_nearest_node(px, py, max_dist=0.45 * bond_len)
        if hit is not None:
            cur = hit
        elif prev_node is not None and idx > 0:
            # Keep bond length clean along drawn direction
            dx, dy = px - prev_node.x, py - prev_node.y
            ln = math.hypot(dx, dy)
            if ln < 0.35 * bond_len:
                continue
            cur = sketch.add_node(prev_node.x + (dx / ln) * bond_len, prev_node.y + (dy / ln) * bond_len, label="C")
        else:
            cur = sketch.add_node(px, py, label="C")
        if prev_node is not None and prev_node.id != cur.id:
            sketch.add_or_cycle_bond(prev_node.id, cur.id, order=1)
            added_bonds += 1
        prev_node = cur
    return f"Added {added_bonds} bond(s)."


# ======================================================================
# Bidirectional 3D <-> 2D Conversions
# ======================================================================

def project_3d_to_sketch2d(
    atoms: Sequence[eng.AtomRow],
    bonds: Sequence[eng.BondEdge],
    bond_order: Optional[Dict[eng.BondEdge, int]] = None,
) -> Sketch2D:
    """Project a 3D molecule onto its best 2D plane (PCA), hiding implicit C–H hydrogens."""
    sketch = Sketch2D(title=eng.formula_string(atoms))
    if not atoms:
        return sketch
    adj = eng.build_adjacency(len(atoms), bonds)
    bo = bond_order or {}

    # Keep all heavy atoms + any H NOT bonded to C
    keep: List[int] = []
    for i, (el, *_c) in enumerate(atoms):
        e_up = eng.cap_elem(el).upper()
        if e_up != "H":
            keep.append(i)
        else:
            nbs = adj[i]
            if not nbs or any(eng.cap_elem(atoms[nb][0]).upper() != "C" for nb in nbs):
                keep.append(i)
    if not keep:
        keep = list(range(len(atoms)))

    xyz = eng.coords_array([atoms[i] for i in keep])
    center = xyz.mean(axis=0, keepdims=True)
    rel = xyz - center
    if len(keep) >= 3:
        cov = rel.T @ rel
        evals, evecs = np.linalg.eigh(cov)
        order = np.argsort(evals)[::-1]
        proj = rel @ evecs[:, order[:2]]
    else:
        proj = rel[:, :2]

    idx_to_nid: Dict[int, int] = {}
    for k, orig_i in enumerate(keep):
        el = eng.cap_elem(atoms[orig_i][0])
        nd = sketch.add_node(float(proj[k, 0]), float(proj[k, 1]), label=el)
        idx_to_nid[orig_i] = nd.id

    for i, j in bonds:
        if i in idx_to_nid and j in idx_to_nid:
            e = (min(i, j), max(i, j))
            sketch.add_or_cycle_bond(idx_to_nid[i], idx_to_nid[j], order=bo.get(e, bo.get((i, j), 1)))

    # If the 3D source had no explicit double bonds (e.g. aromatic XYZ / TURBOMOLE coord),
    # detect planar sp2 6-membered rings (C/N with total 3D degree <= 3) and assign Kekulé orders.
    if all(b.order == 1 for b in sketch.bonds) and len(sketch.nodes) >= 6:
        xyz3 = eng.coords_array(atoms)
        sp2_ids: Set[int] = set()
        for orig_i, nid in idx_to_nid.items():
            el_u = eng.cap_elem(atoms[orig_i][0]).upper()
            if el_u not in ("C", "N"):
                continue
            nbs3 = adj[orig_i]
            if len(nbs3) > 3:
                continue
            if len(nbs3) == 3:
                # Planar sp2 test: sum of the 3 bond angles around atom ~ 360 deg (tetrahedral ~ 328 deg)
                ang_sum = (
                    eng.measure_angle(atoms, nbs3[0], orig_i, nbs3[1])
                    + eng.measure_angle(atoms, nbs3[1], orig_i, nbs3[2])
                    + eng.measure_angle(atoms, nbs3[0], orig_i, nbs3[2])
                )
                if ang_sum < 350.0:
                    continue
            sp2_ids.add(nid)
        # Keep only sp2 nodes that sit inside at least one 6-membered ring of sp2_ids
        s_adj = {nid: [nb for nb in sketch.neighbors(nid) if nb in sp2_ids] for nid in sp2_ids}
        aro_ring_ids: Set[int] = set()
        for start in list(sp2_ids):
            stack = [(start, [start])]
            while stack:
                cur, path = stack.pop()
                if len(path) == 6:
                    if start in s_adj.get(cur, ()):
                        aro_ring_ids.update(path)
                    continue
                for nb in s_adj.get(cur, ()):
                    if nb not in path:
                        stack.append((nb, path + [nb]))
        if aro_ring_ids:
            _kekulize_sketch(sketch, aro_ring_ids)

    sketch.normalize_bond_length(STANDARD_BOND_LEN)
    return sketch


def sketch2d_to_3d(sketch: Sketch2D, *, add_h: bool = True, relax: bool = True, max_iter: int = 90) -> List[eng.AtomRow]:
    """Convert a 2D Sketch2D (including shorthand labels like CH3/OMe/NO2/Ph) into clean 3D."""
    return sketch2d_to_structure(sketch, add_h=add_h, relax=relax, max_iter=max_iter)[0]


def shape_faults(atoms: List[eng.AtomRow], bonds: List[eng.BondEdge], order: Dict[eng.BondEdge, int]) -> float:
    """0 for a sensible 3D shape. 1 or more: atoms on top of each other, impossible angles or bent aromatic rings."""
    n = len(atoms)
    if n < 2:
        return 0.0
    xyz = eng.coords_array(atoms)
    radii = np.array([eng.cov_radius(a[0]) for a in atoms])
    metal = [eng._is_metal(eng.cap_elem(a[0])) for a in atoms]
    adj = eng.build_adjacency(n, bonds)
    dist = np.sqrt(((xyz[:, None] - xyz[None]) ** 2).sum(axis=2))
    ratio = dist / (radii[:, None] + radii[None])
    linked = np.zeros((n, n), dtype=bool)
    found = 0.0
    for i, j in bonds:
        linked[i, j] = linked[j, i] = True
        if not (metal[i] or metal[j]):
            found += max(0.0, abs(ratio[i, j] - 0.93) - 0.17) * 10.0
    free = np.triu(~linked, 1)
    hydrogen = np.array([a[0].upper() == "H" for a in atoms], dtype=int)
    nearest = np.array([2.0, 1.75, 1.5])[hydrogen[:, None] + hydrogen[None]]
    free[metal, :] = free[:, metal] = False
    found += float(np.maximum(0.0, nearest - dist)[free].sum()) * 10.0
    strained = {i for ring in eng.small_rings(adj, largest=4) for i in ring}
    for j in range(n):
        if metal[j] or j in strained or len(adj[j]) not in (3, 4):
            continue
        usual = 109.5 if len(adj[j]) == 4 else 120.0
        for a, u in enumerate(adj[j]):
            for v in adj[j][a + 1:]:
                if not (metal[u] or metal[v]):
                    found += max(0.0, abs(eng.measure_angle(atoms, u, j, v) - usual) - 28.0) / 10.0
    flat = [list(ring) for ring in eng.aromatic_rings(atoms, adj, order)]
    for i, j in bonds:  # a double bond with its neighbours is flat too
        if order.get((min(i, j), max(i, j)), 1) == 2 and len(adj[i]) == 3 and len(adj[j]) == 3 and not (metal[i] or metal[j]):
            flat.append(sorted({i, j, *adj[i], *adj[j]}))
    for group in flat:
        part = xyz[group] - xyz[group].mean(axis=0)
        off = np.abs(part @ np.linalg.svd(part)[2][2]).max()
        found += max(0.0, float(off) - 0.25) * 10.0
    return found


def _build_in_space(atoms: List[eng.AtomRow], bonds: List[eng.BondEdge], order: Dict[eng.BondEdge, int]) -> List[eng.AtomRow]:
    """Cages and spiro centers cannot start from a flat drawing. Try starts in space and keep the best shape."""
    n = len(atoms)
    names = [a[0] for a in atoms]
    adj = eng.build_adjacency(n, bonds)
    steps = np.full((n, n), 12.0)
    for start in range(n):
        steps[start, start] = 0
        queue = [start]
        for i in queue:
            for j in adj[i]:
                if j != start and steps[start, j] == 12.0:
                    steps[start, j] = steps[start, i] + 1
                    queue.append(j)
    radii = np.array([eng.cov_radius(a) for a in names])
    target = np.where(steps == 1, radii[:, None] + radii[None], 1.3 * steps ** 0.9)
    np.fill_diagonal(target, 0.0)
    weight = np.where(steps > 0, 1.0 / np.maximum(steps, 1) ** 2, 0.0)
    rng = np.random.default_rng(7)
    flat = eng.coords_array(atoms)
    best, best_faults = atoms, shape_faults(atoms, bonds, order)
    for attempt in range(24):
        if attempt % 3 == 0:  # the drawing, lifted off the paper
            start = flat + rng.normal(0.0, 0.4 + 0.15 * attempt, flat.shape) * (0.4, 0.4, 1.0)
        elif attempt % 3 == 1:
            start = rng.normal(0.0, 2.0, flat.shape)
        else:  # wound like a screw, for rings that would meet in the plane
            middle = flat - flat.mean(axis=0)
            start = flat + 0.0
            start[:, 2] += 0.6 * np.arctan2(middle[:, 1], middle[:, 0]) + rng.normal(0.0, 0.1, n)
        xyz = start if attempt % 3 == 2 else _majorize(start, target, weight, 60)
        new = eng.atoms_from_array(names, xyz)
        for _ in range(3):  # each round holds on to its own start less and less
            new, _moved = eng.quick_forcefield_cleanup(new, bonds, order, max_iter=150, new_structure=True)
        now = shape_faults(new, bonds, order)
        if now < best_faults:
            best, best_faults = new, now
        if best_faults < 0.1:
            break
    return best


_SQUARE_PLANAR = {"PD", "PT", "AU"}


def _ligand_directions(count: int, square: bool) -> List[Tuple[float, float, float]]:
    """Usual places of 2 to 6 ligands around a metal."""
    h = math.sqrt(3.0) / 2.0
    if count == 4 and square:
        return [(1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)]
    return {
        2: [(1, 0, 0), (-1, 0, 0)],
        3: [(1, 0, 0), (-0.5, h, 0), (-0.5, -h, 0)],
        4: [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)],
        5: [(1, 0, 0), (-0.5, h, 0), (-0.5, -h, 0), (0, 0, 1), (0, 0, -1)],
        6: [(1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)],
    }[count]


def _spread_ligands(atoms: List[eng.AtomRow], bonds: List[eng.BondEdge]) -> List[eng.AtomRow]:
    """A drawing is flat. Give each metal the usual shape for its number of ligands, moving every ligand as a whole."""
    n = len(atoms)
    adj = eng.build_adjacency(n, bonds)
    xyz = eng.coords_array(atoms)
    for m in range(n):
        if not eng._is_metal(eng.cap_elem(atoms[m][0])) or not 2 <= len(adj[m]) <= 6:
            continue
        ligands = [(j, *eng.downstream_fragment(n, bonds, m, j)) for j in adj[m]]
        if any(ring for _j, _part, ring in ligands):
            continue  # a chelate or a bound ring cannot move as a whole
        ways = _ligand_directions(len(ligands), eng.cap_elem(atoms[m][0]).upper() in _SQUARE_PLANAR)
        ligands.sort(key=lambda x: math.atan2(xyz[x[0]][1] - xyz[m][1], xyz[x[0]][0] - xyz[m][0]))
        for (j, part, _ring), way in zip(ligands, ways):
            idx = sorted(part)
            old = eng._orthonormal_frame(xyz[j] - xyz[m])
            new = eng._orthonormal_frame(np.array(way, dtype=float))
            turn = np.vstack(old).T @ np.vstack(new)
            length = eng.cov_radius(atoms[m][0]) + eng.cov_radius(atoms[j][0])
            near = [k for k in adj[j] if k != m]
            if eng.cap_elem(atoms[j][0]) == "C" and len(near) == 1 and eng.cap_elem(atoms[near[0]][0]) in ("O", "N", "S"):
                length -= 0.26  # carbonyl or cyanide
            place = xyz[m] + new[0] * length
            xyz[idx] = (xyz[idx] - xyz[j]) @ turn + place
    return eng.atoms_from_array([a[0] for a in atoms], xyz)


def sketch2d_to_structure(
    sketch: Sketch2D,
    *,
    add_h: bool = True,
    relax: bool = True,
    max_iter: int = 90,
) -> Tuple[List[eng.AtomRow], List[eng.BondEdge], Dict[eng.BondEdge, int]]:
    """Like sketch2d_to_3d, together with the bonds of the drawing."""
    if not sketch.nodes:
        return [], [], {}

    id_to_i = {nd.id: idx for idx, nd in enumerate(sketch.nodes)}
    n = len(sketch.nodes)
    core_bonds: List[eng.BondEdge] = []
    core_bo: Dict[eng.BondEdge, int] = {}
    for b in sketch.bonds:
        if b.a in id_to_i and b.b in id_to_i and b.a != b.b:
            i, j = id_to_i[b.a], id_to_i[b.b]
            e = (min(i, j), max(i, j))
            if e not in core_bo:
                core_bonds.append(e)
                core_bo[e] = max(1, min(3, int(b.order or 1)))

    # Identify shorthand multi-atom terminal nodes (e.g. CH3, OMe, NO2, Ph, tBu, COOH)
    adj = eng.build_adjacency(n, core_bonds)
    pending_frags: List[Tuple[int, str]] = []
    core_atoms: List[eng.AtomRow] = []

    # Saturated rings start puckered, because a perfectly flat ring would stay flat
    pucker: Dict[int, float] = {}
    for ring in eng.small_rings(adj):
        for k, idx in enumerate(ring):
            if len(ring) >= 5 and idx not in pucker:
                pucker[idx] = 0.25 if k % 2 == 0 else -0.25

    for idx, nd in enumerate(sketch.nodes):
        raw_lbl = (nd.label or "C").strip()
        try:
            kind, val = resolve_group_label(raw_lbl)
        except ValueError:
            kind, val = "element", "C"

        # Gentle out-of-plane seed only on sp3 saturated atoms so rings/chains relax cleanly into 3D
        has_unsat = any(core_bo.get((min(idx, nb), max(idx, nb)), 1) >= 2 for nb in adj[idx])
        z = 0.0
        if (not has_unsat) and idx in pucker:
            z = pucker[idx]
        elif (not has_unsat) and len(adj[idx]) >= 3:
            z = 0.16 if (idx % 2 == 0) else -0.16

        if kind == "fragment":
            # Place a temporary placeholder atom and substitute with the full 3D fragment below
            if len(adj[idx]) <= 1:
                core_atoms.append(("H", nd.x, nd.y, z))
                pending_frags.append((idx, val))
            else:
                # Non-terminal labeled node: fall back to anchor element (e.g. O for OMe, N for NO2)
                anchor_el = eng.FRAGMENTS[val][0][0]
                core_atoms.append((anchor_el, nd.x, nd.y, z))
        else:
            core_atoms.append((val, nd.x, nd.y, z))

    known: Dict[eng.BondEdge, int] = dict(core_bo)
    # Add implicit hydrogens on non-placeholder atoms FIRST (respecting SketchBond orders)
    if add_h:
        placeholder_set = {idx for idx, _f in pending_frags}
        total = [sum(core_bo.get((min(i, nb), max(i, nb)), 1) for nb in adj[i]) for i in range(n)]
        h_targets = []
        for i, nd in enumerate(sketch.nodes):
            if i in placeholder_set or nd.hydrogens == 0:
                continue
            # The negative end of a nitro group or an N-oxide takes no hydrogen
            if core_atoms[i][0] in ("O", "S") and len(adj[i]) == 1 and total[i] == 1 \
                    and core_atoms[adj[i][0]][0] == "N" and total[adj[i][0]] > 3:
                continue
            h_targets.append(i)
        if h_targets:
            counts = {i: nd.hydrogens for i, nd in enumerate(sketch.nodes) if nd.hydrogens}
            core_atoms, _b, known = eng.add_hydrogens_with_bonds(core_atoms, core_bonds, core_bo, h_targets, counts)

    # Substitute each placeholder H with its 3D fragment, keeping the bonds of the drawing
    for k, (orig_idx, frag_name) in enumerate(pending_frags):
        cur = orig_idx - sum(1 for done, _f in pending_frags[:k] if done < orig_idx and adj[done])
        frag = eng.FRAGMENTS[frag_name]
        links, link_order = eng.infer_bonds(frag)
        parents = [a if b == cur else b for a, b in known if cur in (a, b)]
        size = len(core_atoms)
        core_atoms = eng.attach_fragment(core_atoms, list(known), cur, frag_name, replace_terminal=True)
        if parents:  # the group took the place of its label
            known = {(a - (a > cur), b - (b > cur)): o for (a, b), o in known.items() if cur not in (a, b)}
            parent, size = parents[0] - (parents[0] > cur), size - 1
        else:  # a group alone keeps the hydrogen that stood for it
            parent = cur
        known[(parent, size)] = 1
        known.update({(a + size, b + size): link_order.get((a, b), 1) for a, b in links})

    bonds = list(known)
    core_atoms = _spread_ligands(core_atoms, bonds)
    notes = []
    if relax and len(core_atoms) >= 2:
        core_atoms, _ = eng.quick_forcefield_cleanup(core_atoms, bonds, known, max_iter=max_iter, new_structure=True)
        if len(core_atoms) <= 150 and shape_faults(core_atoms, bonds, known) >= 1.0 \
                and not any(eng._is_metal(eng.cap_elem(a[0])) for a in core_atoms):
            core_atoms = _build_in_space(core_atoms, bonds, known)
        if shape_faults(core_atoms, bonds, known) >= 1.0:
            notes.append("This 3D shape may be wrong. Check it and optimize it before you use it.")
    if sketch.stereo_lost:
        notes.append("The SMILES names a stereoisomer. The 3D shape does not follow this, so check each stereocenter and double bond.")
    sketch.note = " ".join(notes)
    return eng.center_molecule(core_atoms), bonds, known
