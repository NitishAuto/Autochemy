"""Molecule Editor: shapes from drawings, Quick Clean, and which file Save writes to.

Run with: python3 tests/test_mol_editor.py   (opens no window)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import mol_editor_engine as eng, mol_sketch_engine as ske  # noqa: E402

CO = "[C-]#[O+]"
BENZENE = [("C" if r < 2 else "H", r * np.cos(k * np.pi / 3), r * np.sin(k * np.pi / 3), 0.0)
           for r in (1.395, 2.48) for k in range(6)]


def build(smiles):
    return ske.sketch2d_to_structure(ske.parse_smiles_to_2d(smiles))


def shortest(atoms):
    xyz = eng.coords_array(atoms)
    return np.min(np.linalg.norm(xyz[:, None] - xyz[None], axis=2) + 9 * np.eye(len(atoms)))


def lengths(atoms, bonds, *pair):
    return [eng.measure_distance(atoms, i, j) for i, j in bonds if sorted((atoms[i][0], atoms[j][0])) == sorted(pair)]


class Shapes(unittest.TestCase):
    def test_no_atoms_on_one_point(self):
        for smiles, formula in {"Cc1ccccc1": "C7H8", "CC": "C2H6", "CC#CC": "C4H6", "CC(=O)Oc1ccccc1C(=O)O": "C9H8O4",
                                "CN": "CH5N", "C1CCCCC1": "C6H12", "c1cc[nH]c1": "C4H5N", "c1ccccc1[N+](=O)[O-]": "C6H5NO2"}.items():
            atoms, bonds, _ = build(smiles)
            self.assertEqual(eng.formula_string(atoms), formula)
            self.assertGreater(shortest(atoms), 0.9, smiles)
            self.assertEqual(eng.detect_clashes(atoms, bonds), [], smiles)
            self.assertEqual({tuple(sorted(b)) for b in bonds}, set(eng.infer_bonds(atoms)[0]), smiles)

    def test_aromatic_lengths(self):
        atoms, bonds, _ = build("c1ccccc1")
        for d in lengths(atoms, bonds, "C", "C"):
            self.assertAlmostEqual(d, 1.395, delta=0.01)
        atoms, bonds, _ = build("O=C1C=CC(=O)C=C1")  # quinone is not aromatic
        self.assertGreater(max(lengths(atoms, bonds, "C", "C")), 1.45)

    def test_fused_rings_and_long_chains(self):
        for name, smiles in {
            "carbazole": "c1ccc2c(c1)[nH]c1ccccc12", "dibenzofuran": "c1ccc2c(c1)oc1ccccc12", "phenanthrene": "c1ccc2c(c1)ccc1ccccc12",
            "chrysene": "c1ccc2c(c1)ccc1c2ccc2ccccc12", "triphenylene": "c1ccc2c(c1)c1ccccc1c1ccccc21", "pyrene": "c1cc2ccc3cccc4ccc(c1)c2c34",
            "cholesterol": "CC(C)CCCC(C)C1CCC2C1(CCC3C2CC=C4C3(CCC(C4)O)C)C", "decane": "CCCCCCCCCC", "adamantane": "C1C2CC3CC1CC(C2)C3",
            "spirobifluorene": "c1ccc2c(c1)-c1ccccc1C21c2ccccc2-c2ccccc12", "porphyrin": "c1cc2cc3ccc(cc4ccc(cc5ccc(cc1n2)[nH]5)n4)[nH]3",
        }.items():
            with self.subTest(name):
                sketch = ske.parse_smiles_to_2d(smiles)
                atoms, bonds, order = ske.sketch2d_to_structure(sketch)
                self.assertLess(ske.shape_faults(atoms, bonds, order), 0.3)
                self.assertEqual({tuple(sorted(b)) for b in bonds}, set(eng.infer_bonds(atoms)[0]))
                self.assertEqual(sketch.note, "")

    def test_hydrogens_of_aromatic_ketones_and_cations(self):
        for smiles, formula in {"O=c1c2ccccc2[nH]c2cc3c(=O)c4ccccc4[nH]c3cc12": "C20H12N2O2", "CCn1cc[n+](C)c1": "C6H11N2",
                                "O=c1cc[nH]cc1": "C5H5NO", "Cn1cnc2c1c(=O)n(C)c(=O)n2C": "C8H10N4O2"}.items():
            self.assertEqual(eng.formula_string(build(smiles)[0]), formula, smiles)

    def test_doubtful_shapes_are_reported(self):
        wrong = ske.parse_smiles_to_2d("CN1CCC23C4C1Cc1ccc(O)c(O4)c1C2C=CC3O")  # rings that no real molecule can have
        ske.sketch2d_to_structure(wrong)
        self.assertIn("may be wrong", wrong.note)
        isomer = ske.parse_smiles_to_2d("C[C@H](N)C(=O)O")
        ske.sketch2d_to_structure(isomer)
        self.assertIn("stereoisomer", isomer.note)

    def test_quick_clean_keeps_benzene(self):
        _new, rmsd = eng.quick_forcefield_cleanup(BENZENE, *eng.infer_bonds(BENZENE))
        self.assertLess(rmsd, 0.03)

    def test_quick_clean_keeps_cyclohexane_bonds(self):
        atoms, bonds, order = build("C1CCCCC1")
        new, _ = eng.quick_forcefield_cleanup(atoms, bonds, order)
        self.assertGreater(min(lengths(new, bonds, "C", "C")), 1.5)

    def test_carbonyls(self):
        for metal, n, angles in (("Fe", 5, {90, 120, 180}), ("Ni", 4, {109}), ("Cr", 6, {90, 180})):
            atoms, bonds, order = build(f"[{metal}]" + f"({CO})" * (n - 1) + CO)
            for _ in range(2):  # as built, and after Quick Clean
                carbon = [i for i, a in enumerate(atoms) if a[0] == "C"]
                self.assertEqual(len(bonds), 2 * n)
                self.assertLess(max(lengths(atoms, bonds, "C", metal)), 1.95)
                self.assertEqual({round(eng.measure_angle(atoms, i, 0, j)) for i in carbon for j in carbon if i < j}, angles)
                self.assertGreater(min(eng.measure_angle(atoms, 0, i, i + 1) for i in carbon), 175)
                atoms, _rmsd = eng.quick_forcefield_cleanup(atoms, bonds, order)


class Saving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tkinter as tk
        from modules import mol_editor
        cls.me = mol_editor
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        import tkinter as tk
        self.ed = self.me.MoleculeEditorModule(tk.Frame(self.root))
        self.ed.create_ui()
        self.dir = tempfile.TemporaryDirectory()
        self.old = os.path.join(self.dir.name, "old.xyz")
        self.new = os.path.join(self.dir.name, "new.xyz")
        self.text = eng.format_xyz(BENZENE)
        Path(self.old).write_text(self.text)
        self.asked = 0

        def ask(**_kw):
            self.asked += 1
            return self.new
        self.me.filedialog.asksaveasfilename = ask
        self.ed.load_path(self.old)

    def tearDown(self):
        self.dir.cleanup()

    def unchanged(self):
        self.assertEqual(Path(self.old).read_text(), self.text)

    def draw(self, smiles="CC"):
        self.ed.sketch = ske.parse_smiles_to_2d(smiles)
        self.ed._on_sketch_changed("drawn")

    def test_edit_and_save_in_place(self):
        self.ed.v_dx.set("1")
        self.ed.action_translate()
        self.ed.save_current()
        self.assertEqual(self.asked, 0)
        self.assertNotEqual(Path(self.old).read_text(), self.text)

    def test_clear_draw_save(self):
        self.ed.action_clear_all()
        self.draw()
        self.ed.save_current()
        self.assertEqual(self.asked, 1)
        self.unchanged()

    def test_draw_over_file(self):
        self.draw()
        self.ed.save_current()
        self.assertEqual(self.asked, 1)
        self.unchanged()
        self.ed._on_sketch_changed("same drawing")  # goes on in the new file without asking again
        self.ed.save_current()
        self.assertEqual(self.asked, 1)
        self.unchanged()

    def test_undo_brings_the_file_back(self):
        self.ed.action_clear_all()
        self.assertEqual(self.ed.current_path, "")
        self.ed.undo()
        self.assertEqual(self.ed.current_path, self.old)

    def test_undo_to_an_earlier_file(self):
        Path(self.new).write_text(eng.format_xyz(BENZENE[:6]))
        self.ed.load_path(self.new)
        self.ed.undo()
        self.assertEqual(self.ed.current_path, self.old)

    def test_undo_after_save_as(self):
        self.ed.v_dx.set("1")
        self.ed.action_translate()
        self.ed.save_as_dialog()
        self.ed.undo()
        self.ed.save_current()
        self.assertEqual(self.ed.current_path, self.new)
        self.unchanged()

    def test_input_and_list_are_not_replaced(self):
        for name, text in (("job.inp", "! B3LYP Opt\n\n* xyz 0 1\n" + "\n".join(self.text.splitlines()[2:]) + "\n*\n"),
                           ("path.xyz", self.text * 3)):
            path = os.path.join(self.dir.name, name)
            Path(path).write_text(text)
            self.asked = 0
            self.assertTrue(self.ed.load_path(path))
            self.ed.save_current()
            self.assertEqual((self.asked, Path(path).read_text()), (1, text), name)

    def test_chemdraw_export(self):
        self.new = os.path.join(self.dir.name, "out.cdxml")
        self.ed.sketch = ske.parse_smiles_to_2d("OC(=O)c1ccccc1")
        self.ed.sketch.nodes[0].label = "OMe"
        self.me.messagebox.showerror = lambda *a, **k: self.fail(a)
        self.ed.action_export_cdxml()
        back = ske.parse_cdxml(Path(self.new).read_text())
        self.assertEqual(len(back.nodes), 9)
        self.assertEqual(sorted(b.order for b in back.bonds), [1] * 5 + [2] * 4)
        a, b = ([(n.x, n.y) for n in s.nodes] for s in (self.ed.sketch, back))
        turn = [np.sign(np.linalg.det([np.subtract(p[2], p[1]), np.subtract(p[3], p[1])])) for p in (a, b)]
        self.assertEqual(*turn)  # not a mirror image


if __name__ == "__main__":
    unittest.main()
