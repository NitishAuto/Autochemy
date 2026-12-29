# Molecule library

These scripts make `modules/data/molecule_library.jsonl`, the library shown in the Molecule Editor.
AutoChemy itself only reads that file, so users need none of the packages below.

## Where the structures come from

No structure was copied from a database, a crystal structure file or a textbook. Every one is made here:

| Script | Molecules | Method |
| --- | --- | --- |
| `simple.py` | small molecules, ions, lattice pieces | published bond lengths, angles and cell constants |
| `organic.py` | `organic.txt` | SMILES, RDKit conformers, GFN2-xTB |
| `dft.py` | most of `inorganic.txt` | r2SCAN-3c with Psi4 |
| `oxo.py` | ten anions and three condensed acids of `inorganic.txt`, acetic acid dimer | typical crystal bond lengths and angles, measured O-H...O distance |
| `complexes.py` | `complexes.txt` | typical crystal metal-ligand distances at the ideal polyhedron, the rest relaxed with GFN2-xTB |
| `sandwich.py` | metallocenes, clusters, paddlewheels | published distances, idealised symmetry |

Bond lengths and angles are facts and carry no licence. RDKit (BSD), xTB (LGPL), Psi4 (LGPL),
OPSIN (MIT) and `chemicals` (MIT) were used as tools and are not shipped with the library.

## Rebuild

```bash
conda create -n library -c conda-forge python=3.12 rdkit xtb scipy openjdk
conda activate library
pip install chemicals py2opsin
cd tools/molecule_library
python names.py && python simple.py && python organic.py && python oxo.py && python dft.py prepare && python complexes.py

# Psi4 needs an environment of its own
conda create -n psi4 -c conda-forge psi4 gcp-correction dftd4-python
conda run -n psi4 python dft.py run

python symmetry.py && python assemble.py && python verify.py
```

`build/` keeps the results, so a second run only makes what is new. To redo one entry, give its name:
`python organic.py "Benzene"`.

## Add a molecule

Add a line to `organic.txt`, `inorganic.txt` or `complexes.txt` (the format is explained at the top of
each file) or a row in `simple.py`, then run the commands above. Other names to search for go in
`aliases.json`. If `names.py` cannot confirm the name, say in `checked.json` how you checked it,
otherwise the card in the editor tells the user that the name was not confirmed.

## What the scripts check

* `names.py`: the SMILES agrees with OPSIN (from the systematic name) or the `chemicals` package, stereo included
* `organic.py`: bonds and stereochemistry are still the same after the optimisation
* `complexes.py`: the charge matches the name, and the number of unpaired electrons is possible for the d count
* `verify.py`: Delta/Lambda, cis/trans and fac/mer match the name, and (`verify.py minima`) organic structures are minima
  (about a dozen keep a very soft methyl or ring twist below 65 cm-1, which does not change the shape you see)

## Limits

* Metal-ligand distances are typical values rounded to 0.01 to 0.03 Å, not one particular crystal structure.
* Spin states are the usual ground states. Four-coordinate iron porphines, for example, change with their surroundings.
* The structures are good starting points and good for viewing. Optimise them before you use an energy.
