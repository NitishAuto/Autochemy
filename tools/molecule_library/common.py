"""Shared helpers for the molecule library build: xTB runs and connectivity checks."""
import os
import shutil
import subprocess
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
# Cordero covalent radii (Angstrom)
RADII = dict(H=.31, Li=1.28, Be=.96, B=.84, C=.76, N=.71, O=.66, F=.57, Na=1.66, Mg=1.41, Al=1.21, Si=1.11,
             P=1.07, S=1.05, Cl=1.02, K=2.03, Ge=1.2, As=1.19, Se=1.2, Br=1.2, Sn=1.39, Sb=1.39, I=1.39)


def run_xtb(symbols, xyz, charge=0, unpaired=0, water=False, fixed=(), level="tight", method="--gfn 2", cycles=600):
    """Optimise with xTB. ``fixed`` atoms (0-based) keep their exact position. Returns (xyz, energy)."""
    work = tempfile.mkdtemp(prefix="lib_")
    try:
        with open(os.path.join(work, "in.xyz"), "w") as f:
            f.write(f"{len(symbols)}\n\n")
            f.writelines(f"{s} {p[0]:.8f} {p[1]:.8f} {p[2]:.8f}\n" for s, p in zip(symbols, xyz))
        cmd = ["xtb", "in.xyz", *method.split(), "--opt", level, "--cycles", str(cycles),
               "--chrg", str(charge), "--uhf", str(unpaired)]
        if water:
            cmd += ["--alpb", "water"]
        if len(fixed):
            with open(os.path.join(work, "fix.inp"), "w") as f:
                f.write("$fix\n  atoms: " + ",".join(str(i + 1) for i in fixed) + "\n$end\n")
            cmd += ["--input", "fix.inp"]
        env = dict(os.environ, OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_STACKSIZE="2G")
        out = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=1500)
        path = os.path.join(work, "xtbopt.xyz")
        if not os.path.exists(path) or os.path.exists(os.path.join(work, "NOT_CONVERGED")):
            raise RuntimeError("xTB did not converge: " + (out.stdout + out.stderr)[-300:].replace("\n", " "))
        lines = open(path).read().splitlines()
        energy = float(lines[1].split("energy:")[1].split()[0])
        return np.array([[float(v) for v in line.split()[1:4]] for line in lines[2:2 + len(symbols)]]), energy
    finally:
        shutil.rmtree(work, ignore_errors=True)


def contacts(symbols, xyz, scale=1.2):
    """Pairs closer than ``scale`` times the sum of the covalent radii."""
    r = np.array([RADII.get(s, 1.45) for s in symbols])
    d = np.linalg.norm(xyz[:, None] - xyz[None], axis=2)
    i, j = np.where(np.triu(d < scale * (r[:, None] + r[None]), 1))
    return {(int(a), int(b)) for a, b in zip(i, j)}
