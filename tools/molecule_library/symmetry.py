"""Point group of every structure -> build/symmetry.json. Usage: python symmetry.py"""
import json
import os
import sys

from common import HERE

sys.path.insert(0, os.path.join(HERE, "..", ".."))
from modules.symmetry_elements import find_elements  # noqa: E402


def point_group(record, skip=()):
    keep = [i for i, s in enumerate(record["symbols"]) if s not in skip]
    found = find_elements([record["symbols"][i] for i in keep], [[round(v, 3) for v in record["xyz"][i]] for i in keep])  # rounded as in the library
    return found.point_group if len(keep) > 1 else ""


def main():
    out = {}
    for part in ("simple", "organic", "dft", "oxo", "complexes"):
        for name, r in json.load(open(os.path.join(HERE, "build", part + ".json"))).items():
            out[name] = "" if r["category"].startswith("Crystal") else point_group(r)
            if r["category"].startswith("Coordination"):
                # Textbooks leave out the hydrogens of NH3 and H2O, which turn freely
                heavy = point_group(r, ("H",))
                if heavy != out[name]:
                    out[name] = heavy + " (without H)"
    json.dump(out, open(os.path.join(HERE, "build", "symmetry.json"), "w"), ensure_ascii=False, indent=0)
    print(len(out), "point groups,", sum(not v for v in out.values()), "empty")


if __name__ == "__main__":
    main()
