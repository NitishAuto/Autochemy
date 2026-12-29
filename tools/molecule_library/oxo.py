"""Oxoanions and condensed acids from typical crystal bond lengths and angles, and the acetic acid dimer.

In vacuum a calculation stretches these bonds far too much (P-O(H) of HPO4 2- comes out at 1.79 A instead
of 1.59 A), and three condensed acids are slow to optimise, so their shape is fitted to the values below. RDKit only gives the starting structure.
Usage: python oxo.py  (after organic.py)  ->  build/oxo.json
"""
import json
import math
import os

import numpy as np
from rdkit import Chem
from rdkit.Chem import AllChem
from scipy.optimize import least_squares

from common import HERE, contacts
from names import read

# Oxygen kinds: t = terminal, h = with hydrogen, b = bridge. Boron: B3 = trigonal, B4 = tetrahedral.
BONDS = {
    "Hydrogencarbonate": {"C-t": 1.26, "C-h": 1.35},
    "Hydrogensulfate": {"S-t": 1.45, "S-h": 1.56},
    "Dihydrogenphosphate": {"P-t": 1.51, "P-h": 1.57},
    "Hydrogenphosphate": {"P-t": 1.52, "P-h": 1.59},
    "Thiosulfate": {"S-t": 1.47, "S-S": 2.01},
    "Dithionate": {"S-t": 1.45, "S-S": 2.15},
    "Peroxodisulfate": {"S-t": 1.44, "S-b": 1.64, "b-b": 1.49},
    "Pyrosulfate": {"S-t": 1.44, "S-b": 1.645},
    "Tetrathionate": {"S-t": 1.45, "S-S": 2.12, "S2-S2": 2.02},
    "Pyrophosphoric acid": {"P-t": 1.49, "P-h": 1.54, "P-b": 1.59},
    "Cyclotrimetaphosphoric acid": {"P-t": 1.46, "P-h": 1.55, "P-b": 1.60},
    "Peroxodisulfuric acid": {"S-t": 1.42, "S-h": 1.54, "S-b": 1.63, "b-b": 1.47},
    "Tetraborate (borax anion)": {"B3-b": 1.37, "B3-h": 1.37, "B4-b": 1.47, "B4-h": 1.47},
}
ANGLES = {
    "Hydrogencarbonate": {"t-C-t": 125, "h-C-t": 117.5},
    "Hydrogensulfate": {"t-S-t": 113, "h-S-t": 105.7},
    "Dihydrogenphosphate": {"t-P-t": 115, "h-P-t": 108.5, "h-P-h": 106},
    "Hydrogenphosphate": {"t-P-t": 111.5, "h-P-t": 107.3},
    "Thiosulfate": {"t-S-t": 110, "S-S-t": 109},
    "Dithionate": {"t-S-t": 114, "S-S-t": 104.4},
    "Peroxodisulfate": {"t-S-t": 114.3, "b-S-t": 104, "S-b-b": 107},
    "Pyrosulfate": {"t-S-t": 114, "b-S-t": 104.4, "S-b-S": 124},
    "Tetrathionate": {"t-S-t": 114, "S2-S-t": 104.4, "S-S2-S2": 103},
    "Pyrophosphoric acid": {"t-P-h": 113.5, "h-P-h": 106, "t-P-b": 112, "h-P-b": 105, "P-b-P": 130},
    "Cyclotrimetaphosphoric acid": {"t-P-h": 116, "t-P-b": 111, "h-P-b": 107, "b-P-b": 102, "P-b-P": 128},
    "Peroxodisulfuric acid": {"t-S-t": 121, "t-S-h": 110, "t-S-b": 108, "h-S-b": 101, "S-b-b": 107},
    "Tetraborate (borax anion)": {"b-B3-b": 120, "b-B3-h": 120, "b-B4-b": 109.5, "b-B4-h": 109.5},
}
# Torsion angle about the middle bond of a pattern, set once for each first atom
TWIST = {"Peroxodisulfate": ("SOOS", 180), "Peroxodisulfuric acid": ("SOOS", 180), "Tetrathionate": ("SSSS", 90),
         "Hydrogencarbonate": ("[H]OC=O", 0), "Tetraborate (borax anion)": ("[H]O[BX3]O", 0)}


def kinds(name, mol):
    out = []
    for a in mol.GetAtoms():
        heavy = sum(n.GetSymbol() != "H" for n in a.GetNeighbors())
        s = a.GetSymbol()
        if s == "O":
            s = "b" if heavy > 1 else "h" if a.GetDegree() > 1 else "t"
        elif s == "B":
            s += str(a.GetDegree())
        elif s == "S" and heavy == 2:
            s = "S2"
        out.append(s)
    return out


def lookup(table, *kind):
    return table.get("-".join(kind)) or table.get("-".join(kind[::-1]))


def build(name, smiles):
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    starts = [mol.GetConformer(i).GetPositions() for i in AllChem.EmbedMultipleConfs(mol, 6, randomSeed=5)]
    kind = kinds(name, mol)
    distances = []
    for b in mol.GetBonds():
        i, j = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        d = 0.97 if "H" in (kind[i], kind[j]) else lookup(BONDS[name], kind[i], kind[j])
        if kind[i] != "H" and d is None:
            # the outer sulfur of tetrathionate
            d = BONDS[name]["S-S"]
        distances.append((i, j, d))
    length = {frozenset((i, j)): d for i, j, d in distances}
    angles = []
    for a in mol.GetAtoms():
        near, c = [n.GetIdx() for n in a.GetNeighbors()], a.GetIdx()
        for x, i in enumerate(near):
            for j in near[x + 1:]:
                angle = 110 if "H" in (kind[i], kind[j]) else lookup(ANGLES[name], kind[i], kind[c], kind[j])
                if angle:
                    p, q = length[frozenset((i, c))], length[frozenset((j, c))]
                    angles.append((i, j, math.sqrt(p * p + q * q - 2 * p * q * math.cos(math.radians(angle)))))
    twists = []
    if name in TWIST:
        pattern, value = TWIST[name]
        found = {m[0]: m for m in mol.GetSubstructMatches(Chem.MolFromSmarts(pattern), uniquify=False)}
        twists = [(m, math.radians(value)) for m in found.values()]
        assert twists, name
    pairs = [(i, j) for i in range(len(kind)) for j in range(i)]
    fixed = {frozenset(p[:2]) for p in distances + angles}
    apart = [p for p in pairs if frozenset(p) not in fixed]

    def misfit(v, tidy):
        x = v.reshape(-1, 3)
        out = [20 * (np.linalg.norm(x[i] - x[j]) - d) for i, j, d in distances]
        out += [4 * (np.linalg.norm(x[i] - x[j]) - d) for i, j, d in angles]
        for m, value in twists:
            n1 = np.cross(x[m[1]] - x[m[0]], x[m[2]] - x[m[1]])
            n2 = np.cross(x[m[2]] - x[m[1]], x[m[3]] - x[m[2]])
            out.append(4 * (n1 @ n2 / np.linalg.norm(n1) / np.linalg.norm(n2) - math.cos(value)))
        # Weak repulsion staggers the groups
        out += [tidy / np.linalg.norm(x[i] - x[j]) ** 3 for i, j in apart]
        return np.array(out)
    fits = [least_squares(misfit, start.ravel(), args=(1.0,), max_nfev=60) for start in starts]
    best = min(fits, key=lambda f: f.cost)
    xyz = least_squares(misfit, best.x, args=(0.05,)).x.reshape(-1, 3)
    worst = max(abs(np.linalg.norm(xyz[i] - xyz[j]) - d) for i, j, d in distances)
    assert worst < 0.01, (name, worst)
    Chem.Kekulize(mol)
    bonds = [[*sorted((b.GetBeginAtomIdx(), b.GetEndAtomIdx())), int(b.GetBondTypeAsDouble())] for b in mol.GetBonds()]
    symbols = [a.GetSymbol() for a in mol.GetAtoms()]
    wrong = contacts(symbols, xyz) ^ {tuple(b[:2]) for b in bonds}
    assert not wrong, (name, [(symbols[i], symbols[j], round(float(np.linalg.norm(xyz[i] - xyz[j])), 2)) for i, j in wrong])
    return symbols, xyz - xyz.mean(0), bonds, Chem.GetFormalCharge(mol)


def acid_dimer(acid):
    """Two acetic acids related by inversion, with both O-H...O bridges 2.68 A long (the measured value)."""
    symbols, xyz, bonds = acid["symbols"], np.array(acid["xyz"]), acid["bonds"]
    h = next(k for k, s in enumerate(symbols) if s == "H" and symbols[bond_partner(bonds, k)] == "O")
    oh = bond_partner(bonds, h)
    carbon = next(k for i, j, _o in bonds for k in (i, j) if oh in (i, j) and symbols[k] == "C")
    double = next(k for k, s in enumerate(symbols) if s == "O" and k != oh)
    across = xyz[double] - xyz[oh]
    away = (xyz[oh] + xyz[double]) / 2 - xyz[carbon]
    away -= across * (away @ across) / (across @ across)
    away /= np.linalg.norm(away)
    center = (xyz[oh] + xyz[double]) / 2 + 1.34 * away
    xyz[h] = xyz[oh] + 1.0 * away
    n = len(symbols)
    both = np.vstack([xyz, 2 * center - xyz])
    bonds = bonds + [[i + n, j + n, o] for i, j, o in bonds]
    assert contacts(symbols * 2, both) == {tuple(b[:2]) for b in bonds}
    return symbols * 2, both - both.mean(0), bonds


def bond_partner(bonds, atom):
    return next(i + j - atom for i, j, _o in bonds if atom in (i, j))


def main():
    out = {}
    for category, row in read("inorganic.txt"):
        if row[0] in BONDS:
            symbols, xyz, bonds, charge = build(row[0], row[1])
            out[row[0]] = dict(name=row[0], category=category, level=row[2], charge=charge, unpaired=0, shape="", note=row[4],
                               symbols=symbols, xyz=np.round(xyz, 4).tolist(), bonds=bonds,
                               method="Typical crystal bond lengths and angles")
    assert len(out) == len(BONDS)
    category, row = next(r for r in read("organic.txt") if r[1][0] == "Acetic acid dimer")
    acid = json.load(open(os.path.join(HERE, "build", "organic.json")))["Acetic acid"]
    symbols, xyz, bonds = acid_dimer(acid)
    out[row[0]] = dict(name=row[0], category=category, level=row[2], charge=0, unpaired=0, shape="", note=row[4],
                       symbols=symbols, xyz=np.round(xyz, 4).tolist(), bonds=bonds,
                       method="Two GFN2-xTB molecules at the measured O-H...O distance")
    json.dump(out, open(os.path.join(HERE, "build", "oxo.json"), "w"))
    print(len(out), "built")


if __name__ == "__main__":
    main()
