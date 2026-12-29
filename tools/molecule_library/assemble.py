"""Check every structure and write modules/data/molecule_library.jsonl.

Usage: python assemble.py  (after simple.py, organic.py, dft.py, oxo.py, complexes.py and names.py)
"""
import json
import os
import sys
from collections import Counter

import numpy as np

from common import HERE

TARGET = os.path.join(HERE, "..", "..", "modules", "data", "molecule_library.jsonl")
ORDER = ["Simple molecules", "Ions", "Organic molecules", "Rings", "Coordination compounds", "Organometallics", "Ligands",
         "Biomolecules", "Medicines", "Reactive intermediates", "Crystal structures"]
# IUPAC sequence of the elements in the formula of a compound without carbon
SEQUENCE = "Cs K Na Li Ca Mg Be U Ti V Cr Mo W Mn Tc Re Fe Ru Os Cu Zn Hg Al Xe B Si Ge Sn Pb Sb As P N H Te Se S I Br Cl O F".split()
USUAL = {"Hydroxide": "OH", "Hydrogen cyanide": "HCN", "Hydrazoic acid": "HN3", "Isocyanic acid": "HNCO",
         "Isothiocyanic acid": "HNCS", "Thiocyanate": "SCN", "Cyanate": "OCN", "Phosgene": "COCl2", "Carbonyl sulfide": "COS",
         "Phosphoryl chloride": "POCl3", "Thionyl chloride": "SOCl2", "Sulfuryl chloride": "SO2Cl2",
         "Phosphonitrilic chloride trimer": "P3N3Cl6", "Chloramine": "NH2Cl", "Hydroxylamine": "NH2OH", "Hydroxylammonium": "NH3OH",
         "Carbonic acid": "H2CO3", "Hydrogencarbonate": "HCO3", "Water dimer": "(H2O)2", "Acetic acid dimer": "(CH3COOH)2",
         "Tetraborate (borax anion)": "B4O5(OH)4", "Xenon oxytetrafluoride": "XeOF4", "Xenon dioxide difluoride": "XeO2F2",
         "Perovskite (CaTiO3, ideal cubic)": "CaTiO3", "Fluorite (CaF2)": "CaF2", "Sodium chloride (rock salt)": "NaCl",
         "Caesium chloride": "CsCl", "Zinc blende (ZnS)": "ZnS", "Wurtzite (ZnS)": "ZnS", "CrO2Cl2": "CrO2Cl2", "VCl4": "VCl4",
         "Cyanide": "CN", "Tetrabromomethane": "CBr4"}
UNVERIFIED = "Name not confirmed by a second source."


def load(name):
    path = os.path.join(HERE, "build", name + ".json")
    return json.load(open(path)) if os.path.exists(path) else {}


def wanted_order():
    from names import read
    return [r[0] for f in ("inorganic.txt", "organic.txt", "complexes.txt") for _c, r in read(f)]


def formula(record):
    """The formula as textbooks write it. Empty for complexes whose name already is the formula."""
    name = record["name"]
    if name in USUAL:
        return USUAL[name]
    if "[" in name and record["category"].startswith(("Coord", "Organomet")):
        return ""
    count = Counter(record["symbols"])
    if record["category"].startswith("Crystal"):
        return "".join(count)
    if "C" in count:
        order = [e for e in ("C", "H") if e in count] + sorted(e for e in count if e not in "CH")
    else:
        order = sorted(count, key=SEQUENCE.index)
        if "H" in count and "O" in count and len(count) == 3 and "N" not in count or name in ("Nitric acid", "Nitrous acid (trans)"):
            order = ["H"] + [e for e in order if e != "H"]
    return "".join(e + (str(count[e]) if count[e] > 1 else "") for e in order)


def main():
    organic, refined = load("organic"), {**load("dft"), **load("oxo")}
    symmetry = load("symmetry")
    records = {**load("simple"), **organic, **refined, **load("complexes")}
    names = json.load(open(os.path.join(HERE, "names_report.json")))
    checks = json.load(open(os.path.join(HERE, "checked.json")))
    aliases = json.load(open(os.path.join(HERE, "aliases.json"), encoding="utf-8"))
    missing = [n for n in wanted_order() if n not in records]
    problems = []
    for name, r in records.items():
        xyz = np.array(r["xyz"])
        if not np.isfinite(xyz).all() or len(xyz) != len(r["symbols"]):
            problems.append(f"{name}: broken coordinates")
        d = np.linalg.norm(xyz[:, None] - xyz[None], axis=2) + 9 * np.eye(len(xyz))
        if len(xyz) > 1 and d.min() < 0.7:
            problems.append(f"{name}: atoms {d.min():.2f} A apart")
        r["bonds"] = sorted([min(b[:2]), max(b[:2]), b[2]] for b in r["bonds"])
        if any(not 0 <= i < j < len(xyz) for i, j, _o in r["bonds"]):
            problems.append(f"{name}: bad bond index")
    spare = [a for a in aliases if a not in records]
    if spare:
        problems.append(f"aliases for unknown molecules: {spare}")
    rank = {c: i for i, c in enumerate(ORDER)}
    listed = {n: i for i, n in enumerate(list(load("simple")) + wanted_order())}
    level = ["10", "11", "12", "BSc", "MSc"]
    first = {}
    for n in sorted(records, key=lambda n: listed.get(n, 10 ** 6)):
        first.setdefault(records[n]["category"], len(first))
    out = sorted(records.values(), key=lambda r: (rank[r["category"].split(" / ")[0]], first[r["category"]],
                                                  listed.get(r["name"], 10 ** 6)))
    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:
        for r in out:
            assert r["level"] in level, r["name"]
            text = names.get(r["name"], "ok")
            row = dict(name=r["name"], category=r["category"], level=r["level"], charge=r["charge"], unpaired=r["unpaired"])
            for key, value in (("formula", formula(r)), ("group", symmetry.get(r["name"], "")), ("shape", r["shape"]), ("note", r["note"]), ("aliases", aliases.get(r["name"], "")),
                               ("checked", "" if text.startswith("ok") else checks.get(r["name"], UNVERIFIED))):
                if value:
                    row[key] = value
            row.update(method=r["method"], symbols=" ".join(r["symbols"]),
                       xyz=[round(v, 3) + 0.0 for p in r["xyz"] for v in p], bonds=[v for b in r["bonds"] for v in b])
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(len(out), "molecules,", os.path.getsize(TARGET) // 1024, "kB")
    print(Counter(r["category"].split(" / ")[0] for r in out))
    print("missing:", missing)
    print("problems:", problems)
    return 1 if missing or problems else 0


if __name__ == "__main__":
    sys.exit(main())
