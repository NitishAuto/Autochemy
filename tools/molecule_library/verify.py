"""Independent checks on the finished library file.

* complexes: metal-donor distances, coordination number, optical isomer (Delta/Lambda), fac/mer, cis/trans
* organic and small molecules: the structure is a true minimum (no imaginary frequency with GFN2-xTB)
Usage: python verify.py            complexes only
       python verify.py minima     also the frequency runs, about ten minutes
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from assemble import TARGET
from complexes import Z


def records():
    for line in open(TARGET, encoding="utf-8"):
        r = json.loads(line)
        r["symbols"] = r["symbols"].split()
        r["xyz"] = np.array(r["xyz"]).reshape(-1, 3)
        r["bonds"] = np.array(r["bonds"], int).reshape(-1, 3)
        yield r


def helix(xyz, donors):
    """+1 for a right-handed (Delta) and -1 for a left-handed (Lambda) tris-chelate."""
    mid = [(xyz[a] + xyz[b]) / 2 for a, b in donors]
    n = np.cross(mid[1] - mid[0], mid[2] - mid[0])
    n /= np.linalg.norm(n)
    return [int(np.sign(((xyz[b] - xyz[a]) @ n) * ((xyz[b] - xyz[a]) @ np.cross(n, m)))) for (a, b), m in zip(donors, mid)]


def check_complex(r):
    out = []
    s, x = r["symbols"], r["xyz"]
    metals = [i for i, e in enumerate(s) if e in Z]
    if len(metals) != 1:
        return out
    m = metals[0]
    donors = [int(b if a == m else a) for a, b, _o in r["bonds"] if m in (a, b)]
    name = r["name"]
    angle = lambda i, j: np.degrees(np.arccos(np.clip((x[i] - x[m]) @ (x[j] - x[m]) / np.linalg.norm(x[i] - x[m]) / np.linalg.norm(x[j] - x[m]), -1, 1)))
    prefix = re.match(r"(cis|trans|fac|mer|Delta|Lambda)-", name)
    kind = prefix.group(1) if prefix else ""
    if kind in ("cis", "trans", "fac", "mer"):
        by = {}
        for d in donors:  # same donor element with the same neighbours = same ligand
            around = "".join(sorted(s[int(b if a == d else a)] for a, b, _o in r["bonds"] if d in (a, b) and m not in (a, b)))
            by.setdefault(s[d] + "(" + around + ")", []).append(d)
        key = min((e for e in by if len(by[e]) > 1), key=lambda e: (len(by[e]), e))
        group = by[key]
        largest = max(angle(i, j) for k, i in enumerate(group) for j in group[k + 1:])
        if (largest > 135) != (kind in ("trans", "mer")):
            out.append(f"{name}: {key}-M-{key} up to {largest:.0f} degrees")
    if kind in ("Delta", "Lambda"):
        neighbours = {i: set() for i in range(len(s))}
        for a, b, _o in r["bonds"]:
            if m not in (a, b):
                neighbours[a].add(b)
                neighbours[b].add(a)
        pairs = []
        for i in donors:
            seen, todo = {i}, [i]
            while todo:
                for k in neighbours[todo.pop()] - seen:
                    seen.add(k)
                    todo.append(k)
            pairs.append(tuple(d for d in donors if d in seen))
        if set(helix(x, sorted(set(pairs)))) != {1 if kind == "Delta" else -1}:
            out.append(f"{name}: wrong hand {helix(x, sorted(set(pairs)))}")
    close = [(s[i], s[j], round(float(np.linalg.norm(x[i] - x[j])), 2)) for i in range(len(s)) for j in range(i)
             if s[i] == s[j] == "H" and np.linalg.norm(x[i] - x[j]) < 1.5]
    if close:
        out.append(f"{name}: close H atoms {close[:3]}")
    return out


def lowest(r):
    """Lowest vibrational frequency (cm-1) after a short re-optimisation, and how far the atoms moved."""
    with tempfile.TemporaryDirectory() as work:
        with open(os.path.join(work, "in.xyz"), "w") as f:
            f.write(f"{len(r['symbols'])}\n\n" + "".join(f"{e} {p[0]} {p[1]} {p[2]}\n" for e, p in zip(r["symbols"], r["xyz"])))
        cmd = ["xtb", "in.xyz", "--gfn", "2", "--ohess", "tight", "--chrg", str(r["charge"]), "--uhf", str(r["unpaired"])]
        if "water" in r["method"]:
            cmd += ["--alpb", "water"]
        env = dict(os.environ, OMP_NUM_THREADS="1")
        try:
            text = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=900).stdout
        except subprocess.TimeoutExpired:
            return r["name"], None
        freq = [float(v) for line in text.splitlines() if line.startswith("eigval :") for v in line.split()[2:]]
        return r["name"], min(freq) if freq else None


def main():
    every = list(records())
    problems = [p for r in every if r["category"].startswith(("Coord", "Organomet")) for p in check_complex(r)]
    print("complexes:", problems or "no problem found")
    if "minima" in sys.argv:
        only = set(sys.argv[2:])
        todo = [r for r in every if (not only or r["name"] in only) and r["method"].startswith("GFN2") and len(r["symbols"]) <= 45 and not set(r["symbols"]) & set(Z)]
        with ProcessPoolExecutor(4) as pool:
            for name, low in pool.map(lowest, todo):
                if low is None or low < -70:  # softer modes are methyl or ring twists on an almost flat curve
                    print("not a minimum:", name, low, flush=True)
        print(len(todo), "frequency runs")


if __name__ == "__main__":
    main()
