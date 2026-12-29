"""Refine the small inorganic molecules with DFT (r2SCAN-3c, Psi4).

GFN2-xTB bends P-O-P and S-O-S bridges far too much, so these molecules get a better method.
Psi4 and RDKit rarely fit in one environment, so this runs in two steps:
    python dft.py prepare     (RDKit environment)  ->  build/dft_jobs.json
    python dft.py run         (Psi4 environment)   ->  build/dft.json
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

from common import HERE, contacts

WATER_DIMER = [(0, 0, 0), (2.90, 0.10, 0), (0.96, 0, 0), (-0.24, 0.93, 0), (3.2, 0.6, 0.75), (3.2, 0.6, -0.75)]
JOBS = os.path.join(HERE, "build", "dft_jobs.json")
DONE = os.path.join(HERE, "build", "dft.json")


def prepare():
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from oxo import BONDS
    from names import read
    ready = json.load(open(os.path.join(HERE, "build", "organic.json")))
    jobs = []
    for category, row in read("inorganic.txt"):
        name = row[0]
        if name in BONDS:
            continue
        mol = Chem.AddHs(Chem.MolFromSmiles(row[1]))
        if name == "Water dimer":
            xyz = np.array(WATER_DIMER)
        elif name in ready:
            xyz = np.array(ready[name]["xyz"])
        else:
            ids = list(AllChem.EmbedMultipleConfs(mol, 30, randomSeed=5))
            opt = AllChem.MMFFOptimizeMoleculeConfs if AllChem.MMFFHasAllMoleculeParams(mol) else AllChem.UFFOptimizeMoleculeConfs
            energies = [e for _ok, e in opt(mol, maxIters=2000)]
            xyz = mol.GetConformer(ids[int(np.argmin(energies))]).GetPositions()
        Chem.Kekulize(mol, clearAromaticFlags=True)
        bonds = []
        for b in mol.GetBonds():
            a1, a2 = b.GetBeginAtom(), b.GetEndAtom()
            q = {a1.GetFormalCharge(), a2.GetFormalCharge()}
            order = 2 if {a1.GetSymbol(), a2.GetSymbol()} == {"Cl", "O"} and min(q) < 0 < max(q) else int(b.GetBondTypeAsDouble())
            bonds.append([*sorted((b.GetBeginAtomIdx(), b.GetEndAtomIdx())), order])
        jobs.append(dict(name=name, category=category, level=row[2], charge=Chem.GetFormalCharge(mol), unpaired=0, shape="",
                         note=row[4], symbols=[a.GetSymbol() for a in mol.GetAtoms()], xyz=np.array(xyz).tolist(), bonds=bonds))
    json.dump(jobs, open(JOBS, "w"))
    print(len(jobs), "prepared")


def refine(job):
    import psi4
    os.chdir(os.environ.get("TMPDIR", "/tmp"))
    psi4.core.be_quiet()
    psi4.set_num_threads(1)
    psi4.set_memory("2500 MB")
    # A little noise, to leave a symmetric saddle point
    xyz = np.array(job["xyz"])
    xyz = xyz + np.random.default_rng(1).normal(0, 0.02, xyz.shape)
    text = f"{job['charge']} 1\n" + "\n".join(f"{s} {p[0]} {p[1]} {p[2]}" for s, p in zip(job["symbols"], xyz))
    try:
        mol = psi4.geometry(text + "\nsymmetry c1\nno_reorient\nno_com")
        psi4.set_options({"geom_maxiter": 60, "g_convergence": "gau", "e_convergence": 1e-7, "d_convergence": 1e-6})
        psi4.optimize("r2scan-3c", molecule=mol)
        xyz = np.array(mol.geometry()) * 0.529177210903
    except Exception as exc:
        return job["name"], None, repr(exc)[-300:]
    wanted = {tuple(b[:2]) for b in job["bonds"]}
    if contacts(job["symbols"], xyz) != wanted:
        return job["name"], None, f"bonds changed {sorted(contacts(job['symbols'], xyz) ^ wanted)}"
    return job["name"], dict(job, xyz=np.round(xyz - xyz.mean(0), 4).tolist(), method="r2SCAN-3c"), ""


def run():
    jobs = json.load(open(JOBS))
    done = json.load(open(DONE)) if os.path.exists(DONE) else {}
    done = {j["name"]: done[j["name"]] for j in jobs if j["name"] in done and j["name"] not in sys.argv}
    todo = sorted((j for j in jobs if j["name"] not in done), key=lambda j: sum(s != "H" for s in j["symbols"]))
    with ProcessPoolExecutor(4) as pool:
        for future in as_completed([pool.submit(refine, j) for j in todo]):
            name, record, error = future.result()
            if record:
                done[name] = record
            else:
                print("FAILED", name, error, flush=True)
            json.dump(done, open(DONE, "w"))
    print(len(done), "of", len(jobs), "refined")


if __name__ == "__main__":
    prepare() if sys.argv[1] == "prepare" else run()
