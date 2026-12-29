"""Build 3D structures for organic.txt and inorganic.txt: RDKit conformers, then GFN2-xTB.

After the optimisation the bonds and the stereochemistry are read back from the coordinates and
must still be those of the SMILES. Usage: python organic.py [name ...]  ->  build/organic.json
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem, rdMolTransforms

from common import HERE, contacts, run_xtb
from names import read

RDLogger.DisableLog("rdApp.*")
# Shown as the stretched chain, which is how the crystal and the textbooks show them.
STRETCHED = {"Pentane", "Hexane", "Heptane", "Octane", "Decane", "Stearic acid", "Oleic acid", "Butane (anti)",
             "1,2-Dichloroethane (anti)", "Hexamethylenediamine", "Adipic acid", "beta-Carotene",
             "Ethylenediamine (en)", "Diethylenetriamine (dien)", "Triethylenetetramine (trien)"}
# Axial chirality is not in the SMILES: (atoms of the torsion, wanted sign). Ra corresponds to M.
AXIAL = {"(R)-BINOL": "[OX2]cc-!@cc[OX2]", "(R)-BINAP": "Pcc-!@ccP"}


def stereo_key(mol):
    return Chem.MolToSmiles(Chem.RemoveHs(mol))


def build(job):
    category, row = job
    name, smiles, level = row[:3]
    try:
        mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
        wanted = stereo_key(mol)
        charge = Chem.GetFormalCharge(mol)
        radicals = sum(a.GetNumRadicalElectrons() for a in mol.GetAtoms())
        unpaired = 0 if "carbene" in name or "singlet" in name else radicals
        water = charge < 0 or abs(charge) > 1 or "zwitterion" in name or category.startswith("Biomolecules")
        params = AllChem.ETKDGv3()
        params.randomSeed = 7
        params.useRandomCoords = mol.GetNumAtoms() > 50
        params.maxIterations = 30
        ids = list(AllChem.EmbedMultipleConfs(mol, 80 if mol.GetNumAtoms() < 70 else 20, params))
        if not ids:
            params.useRandomCoords, params.ETversion = True, 1
            params.useExpTorsionAnglePrefs = params.useBasicKnowledge = False
            ids = list(AllChem.EmbedMultipleConfs(mol, 10, params))
        if AllChem.MMFFHasAllMoleculeParams(mol):
            energies = [e for _ok, e in AllChem.MMFFOptimizeMoleculeConfs(mol, maxIters=3000)]
        elif AllChem.UFFHasAllMoleculeParams(mol):
            energies = [e for _ok, e in AllChem.UFFOptimizeMoleculeConfs(mol, maxIters=3000)]
        else:
            energies = [0.0] * len(ids)
        coords = {i: mol.GetConformer(i).GetPositions() for i in ids}
        order = [i for _e, i in sorted(zip(energies, ids))]
        if name in STRETCHED:
            order.sort(key=lambda i: -max(np.linalg.norm(coords[i][:, None] - coords[i][None], axis=2).ravel()))
        picked, seen = [], []
        for i in order:
            e = energies[ids.index(i)]
            if all(abs(e - s) > 0.05 for s in seen):
                picked.append(i)
                seen.append(e)
        size = mol.GetNumAtoms()
        keep = 1 if name in STRETCHED or size > 45 else 2 if size > 28 else 4
        symbols = [a.GetSymbol() for a in mol.GetAtoms()]
        results = []
        problems = []
        for i in picked[:keep]:
            try:
                # A little noise, or a flat start such as corannulene stays flat by symmetry
                noise = np.random.default_rng(i).normal(0, 0.06, coords[i].shape)
                xyz, energy = run_xtb(symbols, coords[i] + noise, charge, unpaired, water, level="normal" if size > 28 else "tight")
            except RuntimeError as exc:
                problems.append(str(exc)[:200])
                continue
            bonds = {tuple(sorted((b.GetBeginAtomIdx(), b.GetEndAtomIdx()))) for b in mol.GetBonds()}
            if contacts(symbols, xyz) != bonds:
                problems.append(f"bonds changed: {sorted(contacts(symbols, xyz) ^ bonds)[:6]}")
                continue
            new = Chem.Mol(mol, confId=i)
            conf = new.GetConformer()
            for k, p in enumerate(xyz):
                conf.SetAtomPosition(k, [float(v) for v in p])
            Chem.AssignStereochemistryFrom3D(new)
            # Only what the SMILES specifies has to match. Centres it leaves open may take either form.
            for old, atom in zip(mol.GetAtoms(), new.GetAtoms()):
                if old.GetChiralTag() == Chem.ChiralType.CHI_UNSPECIFIED:
                    atom.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
            for old, bond in zip(mol.GetBonds(), new.GetBonds()):
                if old.GetStereo() == Chem.BondStereo.STEREONONE:
                    bond.SetStereo(Chem.BondStereo.STEREONONE)
            if stereo_key(new) != wanted and Chem.MolToInchiKey(new) != Chem.MolToInchiKey(mol):
                problems.append(f"stereo changed: {stereo_key(new)}")
                continue
            results.append((energy, xyz, new))
        if not results:
            return name, None, "; ".join(problems) or "no conformer"
        _energy, xyz, new = min(results, key=lambda r: r[0])
        if name in AXIAL:
            match = new.GetSubstructMatch(Chem.MolFromSmarts(AXIAL[name]))
            torsion = rdMolTransforms.GetDihedralDeg(new.GetConformer(), *match[1:5])
            if torsion > 0:
                xyz = xyz * [1, 1, -1]
        kekule = Chem.Mol(mol)
        Chem.Kekulize(kekule, clearAromaticFlags=True)
        bonds = []
        for b in kekule.GetBonds():
            order_ = int(b.GetBondTypeAsDouble())
            a1, a2 = b.GetBeginAtom(), b.GetEndAtom()
            charges = {a1.GetFormalCharge(), a2.GetFormalCharge()}
            if {a1.GetSymbol(), a2.GetSymbol()} == {"Cl", "O"} and min(charges) < 0 < max(charges):
                order_ = 2
            bonds.append([*sorted((b.GetBeginAtomIdx(), b.GetEndAtomIdx())), order_])
        return name, dict(name=name, category=category, level=level, charge=charge, unpaired=unpaired,
                          shape="", note=row[4], symbols=symbols, xyz=np.round(xyz - xyz.mean(0), 4).tolist(),
                          bonds=bonds, method="GFN2-xTB" + (" (water)" if water else "")), ""
    except Exception as exc:
        return name, None, repr(exc)


def main():
    # The two hydrogen-bonded dimers crash xTB and are made by dft.py alone
    jobs = [j for j in [*read("organic.txt"), *read("inorganic.txt")] if "dimer" not in j[1][0]]
    path = os.path.join(HERE, "build", "organic.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    done = json.load(open(path)) if os.path.exists(path) else {}
    names = {j[1][0] for j in jobs}
    done = {k: v for k, v in done.items() if k in names}
    for name in sys.argv[1:]:
        done.pop(name, None)
    todo = [j for j in jobs if j[1][0] not in done]
    todo.sort(key=lambda j: len(j[1][1]))
    with ProcessPoolExecutor(4) as pool:
        for k, future in enumerate(as_completed([pool.submit(build, j) for j in todo])):
            name, record, error = future.result()
            if record:
                done[name] = record
            else:
                print("FAILED", name, error, flush=True)
            if k % 20 == 19:
                json.dump(done, open(path, "w"))
    json.dump(done, open(path, "w"))
    print(len(done), "of", len(jobs), "built")


if __name__ == "__main__":
    main()
