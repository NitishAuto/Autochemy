"""Build the metal complexes in complexes.txt, plus sandwich and multi-metal compounds.

The metal and its donor atoms are placed at the ideal polyhedron with typical crystal metal-ligand
distances and bite angles, and stay fixed. GFN2-xTB then relaxes everything else. The isomer and
the shape are therefore set by the table and not by the optimiser.
Usage: python complexes.py [name ...]  ->  build/complexes.json
"""
import json
import math
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem
from scipy.optimize import minimize

from common import HERE, contacts, run_xtb
from names import read

RDLogger.DisableLog("rdApp.*")
S3 = 1 / math.sqrt(3)


def _ring(n, z, phase=0.0):
    r = math.sqrt(1 - z * z)
    return [(r * math.cos(2 * math.pi * k / n + phase), r * math.sin(2 * math.pi * k / n + phase), z) for k in range(n)]


VERTICES = {
    "OC": [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)],
    "SP": [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0)],
    "T": [(S3, S3, S3), (-S3, -S3, S3), (-S3, S3, -S3), (S3, -S3, -S3)],
    "L": [(0, 0, 1), (0, 0, -1)],
    "TP": _ring(3, 0),
    "TBP": [(0, 0, 1), (0, 0, -1)] + _ring(3, 0),
    "SPY": [(0, 0, 1)] + [_ring(4, -math.cos(math.radians(78)))[k] for k in (0, 2, 1, 3)],
    "SAP": _ring(4, 0.52) + _ring(4, -0.52, math.pi / 4),
    # Flattened tetrahedron with trans angles of about 135 degrees
    "D2D": [(math.sin(math.radians(67.5)) * x, math.sin(math.radians(67.5)) * y, z * math.cos(math.radians(67.5)))
            for x, y, z in ((1, 0, 1), (-1, 0, 1), (0, 1, -1), (0, -1, -1))],
}
SHAPES = {"OC": "Octahedral", "SP": "Square planar", "T": "Tetrahedral", "L": "Linear", "TP": "Trigonal planar",
          "TBP": "Trigonal bipyramidal", "SPY": "Square pyramidal", "SAP": "Square antiprismatic",
          "D2D": "Flattened tetrahedral"}
Z = {s: Chem.GetPeriodicTable().GetAtomicNumber(s) for s in
     "Be Mg Al Ti V Cr Mn Fe Co Ni Cu Zn Mo Ru Rh Pd Ag Cd W Re Os Ir Pt Au Hg Pb".split()}
GROUP = dict(Ti=4, V=5, Cr=6, Mo=6, W=6, Mn=7, Re=7, Fe=8, Ru=8, Os=8, Co=9, Rh=9, Ir=9, Ni=10, Pd=10, Pt=10,
             Cu=11, Ag=11, Au=11, Zn=12, Cd=12, Hg=12)

# Donor atoms carry map numbers in the order in which the table lists their vertices.
LIGANDS = {
    "H2O": "[OH2:1]", "NH3": "[NH3:1]", "CN": "[C-:1]#N", "CO": "[C-:1]#[O+]", "NO": "[N:1]#[O+]", "N2": "[N:1]#N",
    "F": "[F-:1]", "Cl": "[Cl-:1]", "Br": "[Br-:1]", "I": "[I-:1]", "H": "[H-:1]", "O": "[O-2:1]",
    "NO2": "[N:1](=O)[O-]", "ONO": "[O-:1]N=O", "O2": "[O:1]=O", "py": "[n:1]1ccccc1", "im": "[n:1]1c[nH]cc1",
    "CO3": "[O-:1]C(=O)[O-:2]", "en": "[NH2:1]CC[NH2:2]", "ox": "[O-:1]C(=O)C(=O)[O-:2]",
    "acac": "[O:1]=C(C)C=C(C)[O-:2]", "gly": "[NH2:1]CC(=O)[O-:2]", "dmgH": "[O-][N:1]=C(C)C(C)=[N:2]O",
    "bpy": "[n:1]1ccccc1-c1cccc[n:2]1", "phen": "[n:1]1cccc2ccc3ccc[n:2]c3c12",
    "terpy": "[n:1]1ccccc1-c1cccc([n:2]1)-c1cccc[n:3]1", "ppy": "[n:1]1ccccc1-c1cccc[c-:2]1",
    "edta": "[O-:3]C(=O)C[N:1](CC(=O)[O-:5])CC[N:2](CC(=O)[O-:4])CC(=O)[O-:6]",
    "salen": "[O-:3]c1ccccc1C=[N:1]CC[N:2]=Cc1ccccc1[O-:4]",
    "cbdca": "[O-:1]C(=O)C1(CCC1)C(=O)[O-:2]", "dach": "[NH2:1][C@@H]1CCCC[C@H]1[NH2:2]",
    "porph": "C1=CC2=[N:1]C1=Cc1ccc([n-:2]1)C=C1C=CC(=[N:3]1)C=c1ccc([n-:4]1)=C2",
    "pc": "c1ccc2c(c1)C1=NC3=[N:3]C(=Nc4c5ccccc5c([n-:4]4)N=C4c5ccccc5C(=[N:1]4)N=C2[N-:2]1)c1ccccc13",
    "PMe3": "[P:1](C)(C)C", "PPh3": "[P:1](c1ccccc1)(c1ccccc1)c1ccccc1", "PCy3": "[P:1](C1CCCCC1)(C1CCCCC1)C1CCCCC1",
    "dppe": "[P:1](c1ccccc1)(c1ccccc1)CC[P:2](c1ccccc1)c1ccccc1",
    "CH3": "[CH3-:1]", "C2H5": "[CH2-:1]C", "CHPh": "[CH:1]c1ccccc1", "Et2O": "CC[O:1]CC",
    "IMesH2": "Cc1cc(C)cc(C)c1N1CCN([C:1]1)c1c(C)cc(C)cc1C",
}
DOUBLE = {"O", "CHPh"}  # drawn with a double bond to the metal
LIGANDS["ppix"] = ("CC1=C(C=C)C2=Cc3c(C)c(C=C)c([n-:2]3)C=C3C(C)=C(CCC(O)=O)C(=[N:3]3)"
                   "C=c3c(CCC(O)=O)c(C)c([n-:4]3)=CC1=[N:1]2")


def load(ligand):
    """Ligand as an RDKit molecule with hydrogens, bound to a dummy metal in the last position."""
    mol = Chem.MolFromSmiles(LIGANDS[ligand], sanitize=False)
    charge = sum(a.GetFormalCharge() for a in mol.GetAtoms())
    if ligand in ("CHPh", "IMesH2"):
        for a in mol.GetAtoms():
            if a.GetAtomMapNum():
                a.SetNoImplicit(True)
    Chem.SanitizeMol(mol)
    mol = Chem.AddHs(mol)
    donors = sorted((a.GetAtomMapNum(), a.GetIdx()) for a in mol.GetAtoms() if a.GetAtomMapNum())
    return mol, [i for _m, i in donors], charge


def directions(geometry, chelates):
    """Unit vectors to the donors: the ideal polyhedron, adjusted to the bite angles."""
    ideal = np.array(VERTICES[geometry], float)
    ideal /= np.linalg.norm(ideal, axis=1)[:, None]
    if not chelates:
        return ideal
    angle = np.arccos(np.clip(ideal @ ideal.T, -1, 1))
    target, weight = angle.copy(), np.ones_like(angle)
    for i, j, bite in chelates:
        target[i, j] = target[j, i] = math.radians(bite)
        weight[i, j] = weight[j, i] = 400

    def cost(x):
        v = x.reshape(-1, 3)
        u = v / np.linalg.norm(v, axis=1)[:, None]
        a = np.arccos(np.clip(u @ u.T, -0.9999999, 0.9999999))
        return float((weight * (a - target) ** 2)[np.triu_indices(len(v), 1)].sum()
                     + 0.01 * ((u - ideal) ** 2).sum())
    best = minimize(cost, ideal.ravel(), method="BFGS").x.reshape(-1, 3)
    return best / np.linalg.norm(best, axis=1)[:, None]


def rotation_onto(p, q):
    """Proper rotation taking the rows of p onto q (both about the origin)."""
    u, _s, vt = np.linalg.svd(p.T @ q)
    d = np.sign(np.linalg.det(u @ vt))
    return u @ np.diag([1, 1, d]) @ vt


def embed_free(mol, count, seed, distances=None):
    """Conformers of ``mol``; ``distances`` = {(i, j): d} are imposed as tight bounds."""
    from rdkit import DistanceGeometry
    for attempt in range(4):
        params = AllChem.ETKDGv3()
        params.randomSeed = seed + attempt
        params.useRandomCoords = attempt > 0
        params.maxIterations = 300
        if attempt > 1:
            params.useExpTorsionAnglePrefs = params.useBasicKnowledge = False
        if distances:
            bounds = AllChem.GetMoleculeBoundsMatrix(mol)
            slack = 0.04 + 0.04 * attempt
            for (i, j), d in distances.items():
                i, j = min(i, j), max(i, j)
                bounds[i, j], bounds[j, i] = d + slack, d - slack
            metal = mol.GetNumAtoms() - 1
            bonded = {k for pair in distances for k in pair}
            for k in range(metal):  # the metal has no force-field type, so only its donors are bounded
                if k not in bonded:
                    bounds[k, metal], bounds[metal, k] = 12.0, 2.2
            if not DistanceGeometry.DoTriangleSmoothing(bounds, 0.05 * attempt):
                continue
            params.SetBoundsMat(bounds)
        ids = list(AllChem.EmbedMultipleConfs(mol, count, params))
        if ids:
            return [mol.GetConformer(i).GetPositions() for i in ids]
    raise RuntimeError("no conformer")


RIGID = {"CN": 1.155, "CO": 1.142, "NO": 1.14, "N2": 1.11}  # linear, placed without a calculation
BENT = {"ONO": 58.0, "O2": 58.0}  # tilt of the donor-neighbour bond away from the metal-donor line


def poses(ligand, targets, seed):
    """Candidate placements of one ligand with its donors on ``targets`` (metal at the origin)."""
    mol, donors, _q = load(ligand)
    want = np.array(targets)
    if mol.GetNumAtoms() == 1:
        return [want]
    axis = want[0] / np.linalg.norm(want[0])
    if ligand in RIGID:
        assert donors == [0]
        return [np.array([want[0], want[0] + RIGID[ligand] * axis])]
    if len(donors) == 1:
        d = donors[0]
        out = []
        for xyz in embed_free(mol, 12, seed):
            arms = [xyz[n.GetIdx()] - xyz[d] for n in mol.GetAtomWithIdx(d).GetNeighbors()]
            lone = sum(v / np.linalg.norm(v) for v in arms)
            lone /= np.linalg.norm(lone)
            aim = axis
            if ligand in BENT:
                side = np.cross(axis, [0.3, 0.5, 0.8])
                side /= np.linalg.norm(side)
                t = math.radians(BENT[ligand])
                aim = math.cos(t) * axis + math.sin(t) * side
            # rotate ``lone`` onto ``aim``, then spin about the metal-donor axis
            helper = np.cross(lone, aim)
            other = np.cross(lone, [0.11, 0.7, 0.4])
            if np.linalg.norm(helper) < 1e-6:
                helper = other
            helper /= np.linalg.norm(helper)
            base = (xyz - xyz[d]) @ rotation_onto(np.array([lone, helper]), np.array([aim, helper]))
            for angle in range(0, 360, 10):
                c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
                out.append(base @ (np.eye(3) + s * k + (1 - c) * (k @ k)).T + want[0])
        return out
    distances = {(d, mol.GetNumAtoms()): float(np.linalg.norm(t)) for d, t in zip(donors, want)}
    distances.update({(a, b): float(np.linalg.norm(want[i] - want[j]))
                      for i, a in enumerate(donors) for j, b in enumerate(donors) if i < j})
    scored = []
    # RDKit does not see rings closed by dative bonds, so plain bonds come first. Its tables have no
    # entry for some large fused rings, and there the dative version works.
    for plain, extra in ((True, 0), (False, 0), (True, 50), (False, 50)):
        edit = Chem.RWMol(mol)
        metal = edit.AddAtom(Chem.Atom("Mg"))
        for d in donors:
            edit.AddBond(d, metal, Chem.BondType.SINGLE if plain else Chem.BondType.DATIVE)
            if plain:
                atom = edit.GetAtomWithIdx(d)
                atom.SetFormalCharge(atom.GetFormalCharge() + 1)
        full = edit.GetMol()
        try:
            Chem.SanitizeMol(full, Chem.SANITIZE_ALL ^ Chem.SANITIZE_PROPERTIES)
            found = embed_free(full, 60, seed + extra, distances)
        except (RuntimeError, ValueError):
            continue
        for xyz in found:
            xyz = xyz - xyz[metal]
            placed = xyz @ rotation_onto(xyz[donors], want)
            rms = float(np.sqrt(((placed[donors] - want) ** 2).sum(1).mean()))
            placed[donors] = want
            scored.append((rms, placed[:-1]))
        if min(r for r, _x in scored) < 0.35:
            break
    if not scored:
        raise RuntimeError(f"no conformer for {ligand}")
    scored.sort(key=lambda r: r[0])
    if scored[0][0] > 0.6:
        raise RuntimeError(f"{ligand} does not fit, {scored[0][0]:.2f} A off")
    return [xyz for rms, xyz in scored if rms <= scored[0][0] + 0.2]


def crowding(a, b):
    d = np.linalg.norm(a[:, None] - b[None], axis=2)
    return float(np.sum((2.6 / np.maximum(d, 0.3)) ** 8))


def assemble(ligands, seed=11):
    """Choose one pose per ligand so that the ligands avoid each other."""
    rng = np.random.default_rng(seed)
    options = [poses(name, targets, seed + k) for k, (name, targets) in enumerate(ligands)]
    center = np.zeros((1, 3))
    best, best_score = None, np.inf
    for start in range(1 if len(ligands) == 1 else 6):
        chosen = [o[0] if start == 0 else o[rng.integers(len(o))] for o in options]
        for _sweep in range(4):
            score = 0.0
            for k, opts in enumerate(options):
                rest = np.vstack([c for j, c in enumerate(chosen) if j != k] + [center])
                costs = [crowding(p, rest) for p in opts]
                chosen[k] = opts[int(np.argmin(costs))]
                score += min(costs)
        if score < best_score * 0.999:
            best, best_score = chosen, score
    return best


def parse(spec):
    head, tail = spec
    metal, ox, geometry = head.split()
    geometry = geometry.rstrip("*")
    ligands, chelates, used = [], [], []
    for part in tail.split(";"):
        name, rest = part.split("@")
        where, dist = rest.split("=")
        dist, _slash, bite = dist.partition("/")
        dist = [float(v) for v in dist.split(",")]
        for site in where.split(","):
            v = [int(x) - 1 for x in site.split("-")]
            used += v
            ligands.append((name, v, dist if len(dist) > 1 else dist * len(v)))
            if bite:
                chelates += [(a, b, float(bite)) for a, b in zip(v, v[1:])]
    assert sorted(used) == list(range(len(VERTICES[geometry]))), used
    return metal, int(ox), geometry, ligands, chelates


def charge_in_name(name):
    m = re.search(r"\](\d*)([+-])", name)
    return None if not m else int(m.group(1) or 1) * (1 if m.group(2) == "+" else -1)


def check_spin(metal, ox, unpaired, electrons):
    if (electrons - unpaired) % 2:
        return f"{unpaired} unpaired electrons impossible with {electrons} electrons"
    if metal in GROUP:
        d = GROUP[metal] - ox
        if not 0 <= d <= 10 or unpaired > min(d, 10 - d):
            return f"d{d} cannot have {unpaired} unpaired electrons"
    return ""


def finish(name, category, level, note, shape, symbols, xyz, bonds, charge, unpaired, fixed, relax=True):
    """Relax the free atoms, check that no bond changed, and return the record."""
    xyz = np.array(xyz, float)
    metals = {i for i, s in enumerate(symbols) if s in Z or s == "U"}
    method = "Typical crystal distances, ideal shape"
    if relax:
        water = charge != 0
        start, tries = xyz, []
        for level_, how in ((("crude", "--gfnff"), ("tight", "--gfn 2")) if len(symbols) > 45 else (("tight", "--gfn 2"),)):
            if how == "--gfnff":
                try:
                    start, _e = run_xtb(symbols, start, charge, unpaired, False, fixed, level_, how)
                except Exception:
                    start = xyz
                continue
            for extra in ("", " --etemp 1500", " --etemp 4000"):
                try:
                    start, _e = run_xtb(symbols, start, charge, unpaired, water, fixed,
                                        "normal" if len(symbols) > 90 else level_, how + extra)
                    break
                except RuntimeError as exc:
                    tries.append(str(exc)[-120:])
            else:
                raise RuntimeError(tries[-1])
        assert np.abs(start[fixed] - xyz[fixed]).max() < 0.02, "fixed atoms moved"
        xyz = start
        method = ("Typical crystal metal-ligand distances, the rest relaxed with GFN2-xTB" if len(fixed) > 1
                  else "GFN2-xTB, starting from crystal metal-ligand distances")
    want = {tuple(sorted(b[:2])) for b in bonds if b[0] not in metals and b[1] not in metals}
    have = {b for b in contacts(symbols, xyz, 1.22) if b[0] not in metals and b[1] not in metals}
    if want != have:
        diff = [(symbols[a] + str(a), symbols[b] + str(b), round(float(np.linalg.norm(xyz[a] - xyz[b])), 2)) for a, b in sorted(want ^ have)]
        raise RuntimeError(f"bonds changed {diff[:6]}")
    bound = {tuple(sorted(b[:2])) for b in bonds}
    for m in metals:
        for k, s in enumerate(symbols):
            d = float(np.linalg.norm(xyz[m] - xyz[k]))
            if k not in metals and s != "H" and tuple(sorted((m, k))) not in bound and d < 2.2:
                raise RuntimeError(f"unexpected contact {symbols[m]}-{s} {d:.2f}")
    xyz = xyz - xyz.mean(0)
    return dict(name=name, category=category, level=level, charge=charge, unpaired=unpaired, shape=shape, note=note,
                symbols=list(symbols), xyz=np.round(xyz, 4).tolist(), bonds=[list(map(int, b)) for b in bonds], method=method)


def build_table(job):
    category, (name, head, tail, unpaired, level, note) = job
    try:
        metal, ox, geometry, ligands, chelates = parse((head, tail))
        unpaired = int(unpaired)
        dirs = directions(geometry, chelates)
        placed = [(lig, [dirs[v] * d for v, d in zip(vs, ds)]) for lig, vs, ds in ligands]
        charge = ox + sum(load(lig)[2] for lig, _v, _d in ligands)
        named = charge_in_name(name)
        if named is not None and named != charge:
            return name, None, f"charge {charge} but the name says {named}"
        symbols, xyz, bonds, fixed = [metal], [np.zeros(3)], [], [0]
        for (lig, _t), pose in zip(placed, assemble(placed)):
            mol, donors, _q = load(lig)
            Chem.Kekulize(mol, clearAromaticFlags=True)
            shift = len(symbols)
            symbols += [a.GetSymbol() for a in mol.GetAtoms()]
            xyz += list(pose)
            for b in mol.GetBonds():
                bonds.append([b.GetBeginAtomIdx() + shift, b.GetEndAtomIdx() + shift, int(b.GetBondTypeAsDouble())])
            for d in donors:
                bonds.append([0, d + shift, 2 if lig in DOUBLE else 1])
                fixed.append(d + shift)
        if any(lig == "dmgH" for lig, _t in placed):  # turn each O-H to the O of the other ligand
            for h in [k for k, e in enumerate(symbols) if e == "H"]:
                o = next(a if b == h else b for a, b, _o in bonds if h in (a, b))
                if symbols[o] == "O":
                    other = min((k for k, e in enumerate(symbols) if e == "O" and k != o),
                                key=lambda k: np.linalg.norm(xyz[k] - xyz[o]))
                    way = xyz[other] - xyz[o]
                    xyz[h] = xyz[o] + 1.02 * way / np.linalg.norm(way)
        electrons = sum(Chem.GetPeriodicTable().GetAtomicNumber(s) for s in symbols) - charge
        problem = check_spin(metal, ox, unpaired, electrons)
        if problem:
            return name, None, problem
        relax = any(lig not in RIGID and load(lig)[0].GetNumAtoms() > 1 for lig, _t in placed)
        fixed += [k for k in range(len(symbols)) if not relax and k not in fixed]
        if "*" in head:  # crowded: the donors may give way as well
            fixed = [0]
        record = finish(name, category, level, note, SHAPES[geometry], symbols, xyz, bonds, charge, unpaired, fixed, relax)
        if any(lig == "pc" for lig, _t in placed):  # relax once more from a flat start, as in the crystal
            flat = np.array(record["xyz"]) - record["xyz"][0]
            record = finish(name, category, level, note, SHAPES[geometry], symbols, flat * [1, 1, 0], bonds, charge,
                            unpaired, fixed, relax)
        return name, record, ""
    except Exception as exc:
        return name, None, repr(exc)[:400]


def main():
    from sandwich import extra
    jobs = [(c, r) for c, r in read("complexes.txt")]
    path = os.path.join(HERE, "build", "complexes.json")
    done = json.load(open(path)) if os.path.exists(path) else {}
    done = {k: v for k, v in done.items() if k in {j[1][0] for j in jobs}}
    for name in sys.argv[1:]:
        done.pop(name, None)
    # Notes and levels can change without a new calculation
    for cat, r in jobs:
        if r[0] in done:
            done[r[0]].update(category=cat, level=r[4], note=r[5])
    todo = sorted((j for j in jobs if j[1][0] not in done), key=lambda j: len(j[1][2]))
    with ProcessPoolExecutor(4) as pool:
        for name, record, error in pool.map(build_table, todo):
            if record:
                done[name] = record
            else:
                print("FAILED", name, error, flush=True)
            json.dump(done, open(path, "w"))
    done.update(extra())
    json.dump(done, open(path, "w"))
    print(len(done), "built")


if __name__ == "__main__":
    main()
