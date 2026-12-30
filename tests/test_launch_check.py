"""Guards the scientific corrections from the check of December 2026."""
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np

from modules import credits, xtb_support as x
from modules.codes_dia.geometric_parameters import dihedral_deg
from modules.mol_editor_engine import ATOMIC_NUM_TO_SYM, parse_structure_text
from modules.orca_corrections import correct
from modules.turbomole_results import UV, parse

DFT = dict(task="Single Point", method_type="DFT", basis="def2-SVP", ri_approx="RIJCOSX", aux_basis="def2/J")


def first(method, disp):
    text = f"!RKS {method} def2-SVP {disp} RIJCOSX def2/J SP\n\n* xyz 0 1\nHe 0 0 0\n*"
    return correct(text, {**DFT, "method": method}, "")[0].split("\n")[0].split()


class LaunchCheck(unittest.TestCase):
    def test_dispersion_has_parameters_in_orca(self):
        self.assertNotIn("D3BJ", first("wB97X-D4", "D3BJ"))
        self.assertIn("D4", first("PW91", "D3BJ"))
        self.assertIn("D3ZERO", first("M06-2X", "D4"))
        self.assertIn("D3BJ", first("PBE0", "D3BJ"))
        self.assertIn("SCANFUNC", first("SCAN", "D4"))
        self.assertIn("D4", first("revTPSS", "D3BJ"))
        self.assertFalse({"D3BJ", "D4"} & set(first("MN15", "D3BJ") + first("MN15-L", "D4")))

    def test_library_has_no_impossible_spin(self):
        number = {s: n for n, s in ATOMIC_NUM_TO_SYM.items()}
        with open(os.path.join(ROOT, "modules", "data", "molecule_library.jsonl"), encoding="utf-8") as f:
            for m in map(json.loads, filter(str.strip, f)):
                electrons = sum(number[s] for s in m["symbols"].split()) - m["charge"]
                self.assertEqual((electrons - m["unpaired"]) % 2, 0, m["name"])

    def test_polar_is_a_block(self):
        text = correct("!RKS PBE0 def2-SVP RIJCOSX def2/J SP Polar\n\n* xyz 0 1\nHe 0 0 0\n*", {**DFT, "method": "PBE0"}, "")[0]
        self.assertNotIn("Polar", text.split("\n")[0])
        self.assertIn("%elprop\n Polar 1\nend", text)

    def test_xtb_words(self):
        self.assertNotIn("vloose", x.XTB_OPT_LEVELS)
        self.assertEqual(x.build_xtb_argv("opt", "vloose", "gfn2", 0, 0, False)[:2], ["--opt", "normal"])
        self.assertRaises(ValueError, x.xtb_solvent_args, "gfn2", "gbe", "water")
        self.assertRaises(ValueError, x.xtb_solvent_args, "gfn2", "alpb", "cyclohexane")
        self.assertEqual(x.crest_mode_args("Protonation screening", "", ""), "--protonate")

    def test_xtb_method_is_asked_once_and_suggests_gxtb(self):
        with mock.patch.object(x, "xtb_supports_gxtb", return_value=True), \
                mock.patch("tkinter.messagebox.askyesnocancel", side_effect=[True, False, None]) as ask:
            self.assertEqual([x.choose_xtb_method("xtb", "gfn2") for _ in range(3)], ["gxtb", "gfn2", None])
            self.assertEqual(x.choose_xtb_method("xtb", "gfn2", chosen=True), "gfn2")
            self.assertEqual(ask.call_count, 3)
        with mock.patch.object(x, "xtb_supports_gxtb", return_value=False), \
                mock.patch("tkinter.messagebox.askyesno", side_effect=[True, False]):
            self.assertEqual([x.choose_xtb_method("xtb", "gxtb") for _ in range(2)], ["gfn2", None])
            self.assertEqual(x.choose_xtb_method("xtb", "gfn2"), "gfn2")

    def test_no_solvent_unless_asked(self):
        for method in ("gfn2", "gxtb"):
            args = x.build_xtb_argv("opt", "normal", "2", 0, 0, False, method, {"include_solvation": "No", "solvent": "water"})
            self.assertFalse({"--alpb", "--gbe", "--gbsa", "--cosmo"} & set(args))

    def test_dihedral_sign(self):
        # IUPAC: looking along the middle bond, a clockwise turn is positive
        p = [np.array(v, float) for v in ((1, 0, 0), (0, 0, 0), (0, 0, 1), (0, 1, 1))]
        self.assertAlmostEqual(dihedral_deg(*p), 90.0)

    def test_elements_and_gaussian_input(self):
        self.assertEqual((ATOMIC_NUM_TO_SYM[56], ATOMIC_NUM_TO_SYM[82], ATOMIC_NUM_TO_SYM[118]), ("Ba", "Pb", "Og"))
        frames = parse_structure_text("%mem=1GB\n# opt b3lyp\n\ntitle\n\n0 1\nPb 0 0 0\nO 0 0 1.9\n\n", ".gjf")[0]
        self.assertEqual([a[0] for a in frames[-1][1]], ["Pb", "O"])

    def test_triplets_of_turbomole(self):
        text = ("| sym | multi | state |          CC2 excitation energies       |  %t1   |  %t2   |\n"
                "| a   |   3   |   1   |    0.2732448 |    7.43537 |  59970.293 |  95.59 |   4.41 |\n")
        self.assertEqual(parse(text)[UV][0][1][:3], ("a 1", "3", 7.43537))

    def test_every_page_has_known_credits(self):
        for keys in credits.MODULES.values():
            for key in keys:
                self.assertIn(key, credits.PROGRAMS)
        self.assertIn("Grimme", credits.as_text(["xtb"]))


if __name__ == "__main__":
    unittest.main()
