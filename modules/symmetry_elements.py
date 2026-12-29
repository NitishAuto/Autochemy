"""Symmetry elements of a molecule, with their positions in space, and its point group.

``find_elements(symbols, xyz)`` works for every point group, the cubic and icosahedral ones included.
All elements pass through the centroid. Candidate directions come from equivalent atoms (same element,
same distance to the centroid), and each candidate is tested on the whole molecule.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

MAX_FOLD = 10


@dataclass(frozen=True)
class Element:
    kind: str                            # "C" rotation axis, "S" improper axis, "m" mirror plane, "i" centre
    label: str                           # C3, S6, σh, σv, σd, σ, i
    direction: Tuple[float, float, float]  # along the axis, or normal to the plane
    order: int = 0                       # n of Cn and Sn; 0 is infinite


@dataclass(frozen=True)
class Symmetry:
    point_group: str
    center: Tuple[float, float, float]
    elements: Tuple[Element, ...]

    def groups(self) -> Dict[str, List[Element]]:
        """Elements by label, in display order."""
        out: Dict[str, List[Element]] = {}
        for e in self.elements:
            out.setdefault(e.label, []).append(e)
        return out


def pretty(label: str) -> str:
    """C₃ or D₃ₕ as far as Unicode has the letters."""
    if label.startswith("σ"):
        return {"σh": "σₕ", "σv": "σᵥ"}.get(label, label)
    return label[:1] + label[1:].translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))


def rotation(axis: np.ndarray, angle: float) -> np.ndarray:
    x, y, z = axis
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * (k @ k)


def reflection(normal: np.ndarray) -> np.ndarray:
    return np.eye(3) - 2 * np.outer(normal, normal)


class _Tester:
    def __init__(self, xyz: np.ndarray, classes: List[np.ndarray], tol: float):
        self.sets = [xyz[c] for c in classes]
        self.tol = tol

    def error(self, matrix: np.ndarray) -> float:
        """Largest distance between a moved atom and its partner, or infinity if one has none."""
        worst = 0.0
        for points in self.sets:
            d = np.linalg.norm((points @ matrix.T)[:, None] - points[None], axis=2)
            partner = d.argmin(1)
            near = d[np.arange(len(d)), partner].max()
            if near > self.tol or len(set(partner)) < len(partner):
                return math.inf
            worst = max(worst, float(near))
        return worst


def _classes(symbols: Sequence[str], xyz: np.ndarray, tol: float) -> List[np.ndarray]:
    """Atoms of one element at one distance from the centre."""
    radius = np.linalg.norm(xyz, axis=1)
    out = []
    for symbol in dict.fromkeys(symbols):
        idx = np.array([i for i, s in enumerate(symbols) if s == symbol])
        idx = idx[np.argsort(radius[idx], kind="stable")]
        cuts = np.where(np.diff(radius[idx]) > tol)[0] + 1
        out += np.split(idx, cuts)
    return out


def _unit(vectors: np.ndarray) -> np.ndarray:
    size = np.linalg.norm(vectors, axis=1)
    keep = size > 0.05
    return vectors[keep] / size[keep, None]


def _anchors(xyz: np.ndarray, classes: List[np.ndarray]) -> List[Tuple[int, np.ndarray]]:
    """Up to three atoms in independent directions, from the smallest classes, each with its class."""
    chosen: List[Tuple[int, np.ndarray]] = []
    basis = np.zeros((0, 3))
    for members in sorted(classes, key=len):
        for i in members:
            v = xyz[i]
            rest = v - basis.T @ (basis @ v)
            if np.linalg.norm(rest) > 0.3 and np.linalg.norm(rest) > 0.15 * np.linalg.norm(v):
                chosen.append((int(i), members))
                basis = np.vstack([basis, rest / np.linalg.norm(rest)])
                if len(chosen) == 3:
                    return chosen
    return chosen


def _distinct(found: List[Tuple[float, np.ndarray]], apart: float = 8.0) -> List[np.ndarray]:
    """Best of each bundle of nearly parallel directions."""
    out: List[np.ndarray] = []
    limit = math.cos(math.radians(apart))
    for _error, v in sorted(found, key=lambda f: f[0]):
        if all(abs(v @ u) < limit for u in out):
            out.append(v)
    return out


def _merge(vectors: np.ndarray) -> np.ndarray:
    """Drop directions that are equal to within rounding, whatever their sign."""
    if not len(vectors):
        return vectors
    lead = np.array([v[np.argmax(np.abs(v) > 1e-3)] for v in vectors])
    vectors = vectors * np.where(lead < 0, -1, 1)[:, None]
    _u, first = np.unique(np.round(vectors, 3), axis=0, return_index=True)
    return vectors[np.sort(first)]


def find_elements(symbols: Sequence[str], coords, tol: float = 0.12) -> Symmetry:
    """Elements and point group. ``tol`` is the largest distance (Angstrom) between an atom and its image."""
    first = _find(symbols, coords, tol)
    if _complete(first):
        return first
    # Close to the tolerance some elements of a group pass and others do not
    for factor in (1.3, 1.7, 0.75, 0.5):
        other = _find(symbols, coords, tol * factor)
        if _complete(other):
            return other
    return first


def _complete(found: Symmetry) -> bool:
    """Whether the number of axes and planes is the one that the point group must have."""
    name = found.point_group
    axes = [e for e in found.elements if e.kind == "C"]
    planes = sum(e.kind == "m" for e in found.elements)
    cubic = {"T": (7, 0), "Td": (7, 6), "Th": (7, 3), "O": (13, 0), "Oh": (13, 9), "I": (31, 0), "Ih": (31, 15)}
    if name in cubic:
        return (len(axes), planes) == cubic[name]
    digits = "".join(c for c in name if c.isdigit())
    if not digits or name[0] == "S" or name == "C1":
        return True
    n = int(digits)
    want = {"Dh": (n + 1, n + 1), "Dd": (n + 1, n), "D": (n + 1, 0), "Ch": (1, 1), "Cv": (1, n), "C": (1, 0)}
    return (len(axes), planes) == want[name[0] + name[-1] if name[-1] in "hdv" else name[0]]


def _find(symbols: Sequence[str], coords, tol: float) -> Symmetry:
    xyz = np.asarray(coords, float).reshape(-1, 3)
    symbols = [s.capitalize() for s in symbols]
    if not len(xyz):
        return Symmetry("", (0.0, 0.0, 0.0), ())
    center = xyz.mean(0)
    xyz = xyz - center
    origin = tuple(float(v) for v in center)
    if np.linalg.norm(xyz, axis=1).max() < 0.05:
        return Symmetry("Kh", origin, ())
    classes = _classes(symbols, xyz, tol)
    test = _Tester(xyz, classes, tol)
    inversion = test.error(-np.eye(3)) < math.inf
    _w, principal = np.linalg.eigh(xyz.T @ xyz)
    principal = principal.T

    line = principal[2]
    if np.linalg.norm(xyz - np.outer(xyz @ line, line), axis=1).max() < tol:
        return _linear(line, inversion, origin)

    anchors = _anchors(xyz, classes)
    axes, normals = [principal], [principal]
    for i, members in anchors:
        a, others = xyz[i], xyz[members]
        axes += [a[None], others + a]
        normals.append(others - a)
        # Three equivalent atoms in a row around an axis: |a-b| = |b-c|
        gap = np.linalg.norm(others - a, axis=1)
        for j, b in enumerate(others):
            if gap[j] > 0.05:
                step = np.linalg.norm(others - b, axis=1)
                ok = (np.abs(step - gap[j]) < 2 * tol) & (gap > 0.05)
                axes.append(np.cross(b - a, others[ok] - b))
    axis_list = _merge(np.vstack([_unit(v) for v in axes]))
    normal_list = _merge(np.vstack([_unit(v) for v in normals]))

    planes = _distinct([(e, n) for n in normal_list for e in [test.error(reflection(n))] if e < math.inf])
    hits: List[Tuple[float, np.ndarray]] = []
    for v in axis_list:
        error = min((test.error(rotation(v, 2 * math.pi / n)) for n in _prime_folds()), default=math.inf)
        if error < math.inf:
            hits.append((error, v))
    rotations: List[Tuple[int, np.ndarray]] = []
    improper: List[Tuple[int, np.ndarray]] = []
    for v in _distinct(hits):
        folds = [n for n in range(2, MAX_FOLD + 1) if test.error(rotation(v, 2 * math.pi / n)) < math.inf]
        rotations.append((max(folds), v))
        top = [n for n in range(3, 2 * MAX_FOLD + 1)
               if test.error(reflection(v) @ rotation(v, 2 * math.pi / n)) < math.inf]
        if top:
            improper.append((max(top), v))
    rotations.sort(key=lambda r: -r[0])
    return _classify(rotations, improper, planes, inversion, origin, xyz)


def _prime_folds():
    return (2, 3, 5, 7)


def _element(kind: str, label: str, v: np.ndarray, order: int = 0) -> Element:
    return Element(kind, label, tuple(float(x) for x in v), order)


def _linear(line: np.ndarray, inversion: bool, origin) -> Symmetry:
    side = np.cross(line, [1.0, 0, 0] if abs(line[0]) < 0.8 else [0, 1.0, 0])
    side /= np.linalg.norm(side)
    out = [_element("C", "C∞", line)]
    if inversion:
        out += [_element("C", "C2", side, 2), _element("m", "σh", line)]
    out.append(_element("m", "σv", side))
    if inversion:
        out.append(_element("i", "i", line))
    return Symmetry("D∞h" if inversion else "C∞v", origin, tuple(out))


def _classify(rotations, improper, planes, inversion, origin, xyz) -> Symmetry:
    top = rotations[0][0] if rotations else 1
    threefold = sum(n == 3 for n, _v in rotations)
    main = None
    if threefold > 1 or sum(n == 5 for n, _v in rotations) > 1:
        if any(n == 5 for n, _v in rotations):
            group = "Ih" if inversion else "I"
        elif any(n == 4 for n, _v in rotations):
            group = "Oh" if inversion else "O"
        else:
            group = "Th" if inversion else "Td" if planes else "T"
        fourfold = [v for n, v in rotations if n == 4]
        labels = []
        for p in planes:
            flat = group == "Th" or group == "Oh" and any(abs(p @ v) > 0.99 for v in fourfold)
            labels.append("σ" if group == "Ih" else "σh" if flat else "σd")
    else:
        if rotations:
            # Three equal C2 axes, as in D2h: take the one that the longest side follows
            best = [v for n, v in rotations if n == top]
            main = max(best, key=lambda v: (round(sum(abs(v @ u) < 0.05 for _n, u in rotations), 3),
                                            round(float(np.abs(xyz @ v).max()), 2)))
        flat = [main is not None and abs(p @ main) > 0.99 for p in planes]
        upright = [p for p, h in zip(planes, flat) if not h]
        across = sum(n == 2 and abs(v @ main) < 0.1 for n, v in rotations) if main is not None else 0
        if main is None:
            group = "Cs" if planes else "Ci" if inversion else "C1"
            labels = ["σ"] * len(planes)
        else:
            dihedral = across >= top
            if dihedral:
                group = f"D{top}" + ("h" if any(flat) else "d" if upright else "")
            elif any(flat):
                group = f"C{top}h"
            elif upright:
                group = f"C{top}v"
            else:
                double = [n for n, v in improper if n == 2 * top and abs(v @ main) > 0.99]
                group = f"S{2 * top}" if double else f"C{top}"
            diagonal = _diagonal(upright, main, xyz) if upright and top % 2 == 0 and top > 2 and group[-1] in "hv" else set()
            labels, k = [], 0
            for h in flat:
                if h:
                    labels.append("σ" if group == "D2h" else "σh")
                else:
                    labels.append("σd" if group.endswith("d") or k in diagonal else "σ" if group == "D2h" else "σv")
                    k += 1
    out = [_element("C", f"C{n}", v, n) for n, v in rotations]
    out += [_element("m", name, p) for name, p in sorted(zip(labels, planes), key=lambda q: "σσhσvσd".index(q[0]))]
    if inversion:
        out.append(_element("i", "i", rotations[0][1] if rotations else np.array([0.0, 0, 1])))
    for n, v in sorted(improper, key=lambda s: -s[0]):
        out.append(_element("S", f"S{n}", v, n))
    return Symmetry(group, origin, tuple(out))


def _diagonal(upright: List[np.ndarray], main: np.ndarray, xyz: np.ndarray) -> set:
    """Every second plane around an even axis. The set that holds fewer atoms is called diagonal."""
    side = np.cross(main, upright[0])
    turn = [math.atan2(p @ side, p @ upright[0]) % math.pi for p in upright]
    order = sorted(range(len(upright)), key=lambda k: turn[k] if turn[k] < math.pi - 0.05 else 0.0)
    sets = [set(order[::2]), set(order[1::2])]
    atoms = [sum(int((np.abs(xyz @ upright[k]) < 0.15).sum()) for k in s) for s in sets]
    return sets[1] if atoms[0] >= atoms[1] else sets[0]
