"""Edits for the Molecule Editor that keep the bonds and, if wanted, complete the valences with hydrogen.

Every function takes and returns (atoms, bonds, bond_order) without changing its input.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from modules import mol_editor_engine as eng

Structure = Tuple[List[eng.AtomRow], List[eng.BondEdge], Dict[eng.BondEdge, int]]
_SHORTER = {1: 1.0, 2: 0.87, 3: 0.78}

# Which atoms follow when a value is changed. "Side" means the atom with everything attached to it.
LAST_SIDE, LAST_ONLY, FIRST_SIDE, FIRST_ONLY, BOTH_SIDES = range(5)


def edge(i: int, j: int) -> eng.BondEdge:
    return (i, j) if i < j else (j, i)


def is_metal(symbol: str) -> bool:
    """Elements without a usual valence. Their bonds do not count for the hydrogens of a ligand."""
    return eng.cap_elem(symbol).upper() not in eng.DEFAULT_VALENCE


# ---- bond length, angle and dihedral ---------------------------------------

def measure(atoms: Sequence[eng.AtomRow], sel: Sequence[int]) -> float:
    return {2: eng.measure_distance, 3: eng.measure_angle, 4: eng.measure_dihedral}[len(sel)](atoms, *sel)


def set_value(atoms, bonds, sel: Sequence[int], value: float, moves: int = LAST_SIDE) -> List[eng.AtomRow]:
    """Give 2, 3 or 4 atoms this bond length, angle or dihedral."""
    n = len(sel)
    setter = {2: eng.set_bond_length, 3: eng.set_bond_angle, 4: eng.set_dihedral_angle}[n]
    end = " jkl"[n - 1]
    if moves == BOTH_SIDES:
        step = value - measure(atoms, sel)
        if n == 4:
            step = (step + 180.0) % 360.0 - 180.0
        half = setter(atoms, bonds, *sel, value - step / 2, mode="fragment_" + end)
        return setter(half, bonds, *reversed(sel), value, mode="fragment_" + end)
    order = list(sel) if moves in (LAST_SIDE, LAST_ONLY) else list(reversed(sel))
    return setter(atoms, bonds, *order, value, mode=("atom_" if moves in (LAST_ONLY, FIRST_ONLY) else "fragment_") + end)


def moving_atoms(atoms, bonds, sel: Sequence[int], moves: int) -> List[int]:
    """Atoms that a change of the value would move."""
    now = measure(atoms, sel)
    step = {2: 0.1, 3: -5.0 if now > 90 else 5.0, 4: 5.0}[len(sel)]
    after = eng.coords_array(set_value(atoms, bonds, sel, now + step, moves))
    return np.where(np.abs(after - eng.coords_array(atoms)).max(1) > 1e-4)[0].tolist()


def bonded_order(sel: Sequence[int], bonds) -> List[int]:
    """Atoms picked with a box, put in the order in which they are bonded, if they form a chain."""
    links = {i: [j for j in sel if edge(i, j) in set(bonds)] for i in sel}
    ends = [i for i in sel if len(links[i]) == 1]
    if len(ends) != 2 or any(len(v) > 2 for v in links.values()):
        return list(sel)
    chain = [ends[0]]
    while len(chain) < len(sel):
        ahead = [j for j in links[chain[-1]] if j not in chain]
        if not ahead:
            return list(sel)
        chain.append(ahead[0])
    return chain


# ---- keeping bonds ----------------------------------------------------------

def _key(atom: eng.AtomRow) -> Tuple[float, float, float]:
    return round(atom[1], 5), round(atom[2], 5), round(atom[3], 5)


def same_places(old: Sequence[eng.AtomRow], new: Sequence[eng.AtomRow]) -> Dict[int, int]:
    """Old index -> new index for the atoms that did not move."""
    where = {_key(a): k for k, a in enumerate(new)}
    return {k: where[_key(a)] for k, a in enumerate(old) if _key(a) in where}


def carry_bonds(old, bonds, order, new) -> Structure:
    """Bonds for an edited structure: the old ones where the atoms stayed, guessed ones for new atoms."""
    where = same_places(old, new)
    kept = set(where.values())
    out: Dict[eng.BondEdge, int] = {}
    for i, j in bonds:
        if i in where and j in where:
            out[edge(where[i], where[j])] = order.get(edge(i, j), 1)
    guessed, guessed_order = eng.infer_bonds(new)
    for i, j in guessed:
        if i not in kept or j not in kept:
            out.setdefault(edge(i, j), guessed_order.get((i, j), 1))
    return list(new), list(out), out


def _drop(atoms, bonds, order, gone: Iterable[int]) -> Tuple[Structure, Dict[int, int]]:
    gone = set(gone)
    where = {}
    for k in range(len(atoms)):
        if k not in gone:
            where[k] = len(where)
    left = {edge(where[i], where[j]): order.get(edge(i, j), 1) for i, j in bonds if i in where and j in where}
    return ([a for k, a in enumerate(atoms) if k not in gone], list(left), left), where


# ---- hydrogens --------------------------------------------------------------

def _neighbors(bonds, i: int) -> List[int]:
    return [b if a == i else a for a, b in bonds if i in (a, b)]


def _unit(v: np.ndarray) -> np.ndarray:
    size = float(np.linalg.norm(v))
    return v / size if size > 1e-9 else np.array([1.0, 0.0, 0.0])


def _valence(atoms, bonds, order, i: int) -> Tuple[float, int]:
    """(valence used by other atoms than hydrogen, number of bonds from the centre: 2 sp, 3 sp2, 4 sp3)."""
    near = [j for j in _neighbors(bonds, i) if eng.cap_elem(atoms[j][0]) != "H" and not is_metal(atoms[j][0])]

    def total(k: int) -> List[int]:
        return [order.get(edge(k, j), 1) for j in _neighbors(bonds, k)]
    weights = []
    for j in near:
        weight = float(order.get(edge(i, j), 1))
        charged = eng.cap_elem(atoms[j][0]) == "N" and sum(total(j)) > 3 and len(near) == 1
        if charged and (weight == 3 or eng.cap_elem(atoms[i][0]) in ("O", "S")):
            return 9.0, 4  # the negative end of a nitro group, an N-oxide or an isocyanide takes no hydrogen
        # Aromatic rings that were read from coordinates come with single bonds only
        if max(total(i) + total(j)) == 1:
            pair = {eng.cap_elem(atoms[i][0]), eng.cap_elem(atoms[j][0])}
            limit = 1.45 if pair == {"C"} else 1.42 if pair == {"C", "N"} else 0.0
            if eng.measure_distance(atoms, i, j) < limit and eng.downstream_fragment(len(atoms), bonds, i, j)[1]:
                weight = 1.5
        weights.append(weight)
    if 3 in weights or weights.count(2.0) > 1:
        shape = 2
    else:
        shape = 3 if any(w > 1 for w in weights) else 4
    return sum(weights), shape


def _free_directions(atoms, bonds, i: int, count: int, shape: int) -> List[np.ndarray]:
    """Directions for ``count`` new neighbours of atom i, away from the present ones."""
    xyz = eng.coords_array(atoms)
    here = [_unit(xyz[j] - xyz[i]) for j in _neighbors(bonds, i)]
    if shape == 2 and len(here) == 1:
        return [-here[0]] * count
    ideal = math.radians(120.0 if shape == 3 else 109.47)
    if not here:
        first = np.array([1.0, 0.0, 0.0])
        return [first, *_around(first, ideal, count - 1, shape, 0.0)] if count > 1 else [first] * count
    if len(here) == 1:
        # Turn the new atoms around the bond until they are in plane (sp2) or far from the others (sp3)
        j = _neighbors(bonds, i)[0]
        beyond = [_unit(xyz[k] - xyz[j]) for k in _neighbors(bonds, j) if k != i]
        rest = np.array([xyz[k] for k in range(len(atoms)) if k != i])
        best, score = [], -math.inf
        for step in range(36):
            way = _around(here[0], ideal, count, shape, math.radians(10 * step))
            if shape == 3 and beyond:
                value = -abs(float(way[0] @ np.cross(here[0], beyond[0])))
            else:
                value = min(float(np.linalg.norm(rest - (xyz[i] + 1.1 * d), axis=1).min()) for d in way)
            if value > score + 1e-9:
                best, score = way, value
        return best
    if len(here) == 2 and shape == 4:
        out, side = -_unit(here[0] + here[1]), np.cross(here[0], here[1])
        if np.linalg.norm(side) > 1e-3:
            half = math.radians(54.75)
            both = [math.cos(half) * out + s * math.sin(half) * _unit(side) for s in (1, -1)]
            return both[:count]
    grown, links, out = list(atoms), list(bonds), []
    for _k in range(count):
        d = eng._open_direction(eng.coords_array(grown), i, _neighbors(links, i))
        out.append(d)
        grown.append(("H", *(xyz[i] + d)))
        links.append((i, len(grown) - 1))
    return out


def _around(axis: np.ndarray, angle: float, count: int, shape: int, turn: float) -> List[np.ndarray]:
    """``count`` directions at ``angle`` to ``axis``, spread evenly around it."""
    u = _unit(np.cross(axis, [0.0, 0.0, 1.0] if abs(axis[2]) < 0.9 else [0.0, 1.0, 0.0]))
    v = np.cross(axis, u)
    gap = 2 * math.pi / (shape - 1)
    return [math.cos(angle) * axis + math.sin(angle) * (math.cos(turn + k * gap) * u + math.sin(turn + k * gap) * v)
            for k in range(count)]


def fix_hydrogens(atoms, bonds, order, targets: Iterable[int], remove: bool = True,
                  toward: Optional[Dict[int, np.ndarray]] = None) -> Structure:
    """Give the target atoms the hydrogens that their usual valence asks for.

    ``toward`` names a direction for an atom: hydrogens that point there are removed first.
    """
    atoms, bonds, order = list(atoms), [edge(*b) for b in bonds], dict(order)
    gone: List[int] = []
    for i in targets:
        symbol = eng.cap_elem(atoms[i][0])
        if symbol == "H" or is_metal(symbol):
            continue
        used, shape = _valence(atoms, bonds, order, i)
        wanted = max(0, int(eng.DEFAULT_VALENCE[symbol.upper()] - used + 0.01))
        own = [j for j in _neighbors(bonds, i) if eng.cap_elem(atoms[j][0]) == "H" and j not in gone]
        if len(own) > wanted:
            if remove:
                aim = (toward or {}).get(i)
                if aim is not None:
                    here = np.array(atoms[i][1:4])
                    own.sort(key=lambda j: float(_unit(np.array(atoms[j][1:4]) - here) @ aim))
                gone += own[wanted:]
            continue
        size = eng.cov_radius(symbol) + eng.cov_radius("H")
        missing = wanted - len(own)
        here = np.array(atoms[i][1:4])
        for d in _free_directions(atoms, bonds, i, missing, shape) if missing else []:
            atoms.append(("H", *(float(v) for v in here + size * d)))
            bonds.append((i, len(atoms) - 1))
            order[bonds[-1]] = 1
    return _drop(atoms, bonds, order, gone)[0]


# ---- building ---------------------------------------------------------------

def _length(atoms, i: int, j: int, order: int = 1) -> float:
    return (eng.cov_radius(atoms[i][0]) + eng.cov_radius(atoms[j][0])) * _SHORTER.get(order, 1.0)


def change_element(atoms, bonds, order, targets: Sequence[int], symbol: str, hydrogens: bool = True) -> Structure:
    atoms, symbol = list(atoms), eng.cap_elem(symbol)
    changed = [i for i in targets if eng.cap_elem(atoms[i][0]) != symbol]
    for i in changed:
        atoms[i] = (symbol, *atoms[i][1:4])
    for i in changed:
        heavy = [j for j in _neighbors(bonds, i) if eng.cap_elem(atoms[j][0]) != "H"]
        if len(heavy) == 1 and (symbol != "H" or len(_neighbors(bonds, i)) == 1):
            j = heavy[0]
            atoms = eng.set_bond_length(atoms, bonds, j, i, _length(atoms, i, j, order.get(edge(i, j), 1)))
    return fix_hydrogens(atoms, bonds, order, changed) if hydrogens else (atoms, list(bonds), dict(order))


def add_atom(atoms, bonds, order, anchor: Optional[int], symbol: str, hydrogens: bool = True,
             direction: Optional[np.ndarray] = None, place=(0.0, 0.0, 0.0)) -> Tuple[Structure, int]:
    """Add an atom bonded to ``anchor`` (or a free one at ``place``). Returns the structure and its index."""
    atoms, bonds, order, symbol = list(atoms), [edge(*b) for b in bonds], dict(order), eng.cap_elem(symbol)
    if anchor is None:
        atoms.append((symbol, *(float(v) for v in place)))
        new = len(atoms) - 1
        return (fix_hydrogens(atoms, bonds, order, [new]) if hydrogens else (atoms, bonds, order)), new
    here = np.array(atoms[anchor][1:4])
    own = [j for j in _neighbors(bonds, anchor) if eng.cap_elem(atoms[j][0]) == "H"]
    if hydrogens and own and eng.cap_elem(atoms[anchor][0]) != "H":  # take the place of a hydrogen
        ways = {j: _unit(np.array(atoms[j][1:4]) - here) for j in own}
        out = max(own, key=lambda j: float(ways[j] @ direction)) if direction is not None else own[-1]
        direction = ways[out] if direction is None or float(ways[out] @ direction) > 0.3 else direction
        (atoms, bonds, order), where = _drop(atoms, bonds, order, [out])
        anchor = where[anchor]
    if direction is None:
        direction = _free_directions(atoms, bonds, anchor, 1, _valence(atoms, bonds, order, anchor)[1])[0]
    size = eng.cov_radius(atoms[anchor][0]) + eng.cov_radius(symbol)
    atoms.append((symbol, *(float(v) for v in here + size * _unit(np.asarray(direction, float)))))
    new = len(atoms) - 1
    bonds.append((anchor, new))
    order[(anchor, new)] = 1
    return (fix_hydrogens(atoms, bonds, order, [new]) if hydrogens else (atoms, bonds, order)), new


def set_bond(atoms, bonds, order, i: int, j: int, kind: int, hydrogens: bool = True) -> Structure:
    """Make the bond single, double or triple (1, 2, 3) or remove it (0)."""
    atoms, bonds, order = list(atoms), [edge(*b) for b in bonds], dict(order)
    pair = edge(i, j)
    known = pair in bonds
    if kind == 0:
        bonds = [b for b in bonds if b != pair]
        order.pop(pair, None)
    else:
        if known and order.get(pair, 1) != kind and not {"H"} & {eng.cap_elem(atoms[k][0]) for k in pair}:
            atoms = eng.set_bond_length(atoms, bonds, i, j, _length(atoms, i, j, kind))
        if not known:
            bonds.append(pair)
        order[pair] = kind
    if not hydrogens:
        return atoms, bonds, order
    way = _unit(np.array(atoms[j][1:4]) - np.array(atoms[i][1:4]))
    return fix_hydrogens(atoms, bonds, order, [i, j], toward={i: way, j: -way})


def delete(atoms, bonds, order, gone: Iterable[int], hydrogens: bool = True) -> Structure:
    """Remove atoms. With ``hydrogens`` their own hydrogens go too, and the cut ends are capped."""
    gone = set(gone)
    ends = set()
    if hydrogens:
        for i in [k for k in gone if eng.cap_elem(atoms[k][0]) != "H" and not is_metal(atoms[k][0])]:
            for j in _neighbors(bonds, i):
                (gone if eng.cap_elem(atoms[j][0]) == "H" else ends).add(j)
    (atoms, bonds, order), where = _drop(atoms, bonds, order, gone)
    if not hydrogens:
        return atoms, bonds, order
    return fix_hydrogens(atoms, bonds, order, [where[k] for k in sorted(ends - gone)], remove=False)
