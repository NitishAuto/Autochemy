"""Check the structures in organic.txt and inorganic.txt against two independent sources.

Each SMILES was written by hand. Its name is turned into a structure by OPSIN (a rule-based name
parser) and looked up in the ``chemicals`` package. The structures must agree, stereo included.
Usage: python names.py  ->  names_report.json
"""
import json
import os
import re
import tempfile

from rdkit import Chem, RDLogger
from rdkit.Chem.rdMolDescriptors import CalcMolFormula

HERE = os.path.dirname(os.path.abspath(__file__))
RDLogger.DisableLog("rdApp.*")


def read(fname):
    cat = ""
    for line in open(os.path.join(HERE, fname), encoding="utf-8"):
        line = line.rstrip("\n")
        if line.startswith("## "):
            cat = line[3:]
        elif line and not line.startswith("#"):
            yield cat, [p.strip() for p in line.split("|")]


def key(smiles, stereo=True):
    # sanitising turns N(=O)=O into the charge-separated form used by both sources
    mol = Chem.MolFromSmiles(smiles)
    return Chem.MolToInchiKey(mol) if stereo else Chem.MolToInchiKey(mol).split("-")[0]


def main():
    from py2opsin import py2opsin
    from chemicals.identifiers import search_chemical
    rows = [(r[0], r[1], r[3] or r[0]) for _c, r in read("organic.txt")]
    names = [n if n != "-" else r for r, _s, n in rows]
    tmp = os.path.join(tempfile.mkdtemp(), "names.txt")
    found = py2opsin(names, "SMILES", tmp_fpath=tmp, allow_radicals=True)
    report = {}
    for (name, smiles, _), check, opsin in zip(rows, names, found):
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            report[name] = "BAD SMILES"
            continue
        votes = {}
        if opsin:
            votes["OPSIN"] = opsin
        for n in {name.split(" (")[0], check}:
            try:
                hit = search_chemical(n)
                if n.lower() in {str(s).lower() for s in [hit.common_name, hit.iupac_name] + list(hit.synonyms or [])}:
                    votes["chemicals"] = hit.smiles
            except Exception:
                pass
        full = [k for k, v in votes.items() if Chem.MolFromSmiles(v) and key(v) == key(smiles)]
        flat = [k for k, v in votes.items() if Chem.MolFromSmiles(v) and key(v, False) == key(smiles, False)]
        report[name] = ("ok: " + ", ".join(full) if full else "skeleton only: " + ", ".join(flat) if flat
                        else "MISMATCH " + str(votes) if votes else "not found")
        if not full and votes:
            report[name] += " | mine " + Chem.MolToSmiles(mol) + " | theirs " + str({k: Chem.CanonSmiles(v) for k, v in votes.items()})
    for _c, r in read("inorganic.txt"):
        mol = Chem.MolFromSmiles(r[1])
        report[r[0]] = "BAD SMILES" if mol is None else "ok: formula" if sorted(re.findall(r"[A-Z][a-z]?\d*|[+-]\d*", CalcMolFormula(mol))) == sorted(re.findall(r"[A-Z][a-z]?\d*|[+-]\d*", r[3])) else "MISMATCH " + CalcMolFormula(mol)
    from rdkit.Chem import FindPotentialStereo
    for _c, r in list(read("organic.txt")) + list(read("inorganic.txt")):
        loose = [str(s.type) for s in FindPotentialStereo(Chem.MolFromSmiles(r[1])) if str(s.specified) != "Specified"]
        if loose:
            print("stereo left open:", r[0], loose)
    json.dump(report, open(os.path.join(HERE, "names_report.json"), "w"), indent=1, ensure_ascii=False)
    for name, text in report.items():
        if not text.startswith("ok"):
            print(f"{name}: {text}")
    print(sum(t.startswith("ok") for t in report.values()), "of", len(report), "agree")


if __name__ == "__main__":
    main()
