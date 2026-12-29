"""
Checks the corrections for ORCA 7 on the texts that the Input Creator writes.

The corrected inputs themselves were run with ORCA 7.0.0. This only guards the text.
Run from the AutoChemy folder:  python -m unittest tests.test_orca_corrections -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules.orca_corrections import correct

XYZ = "* xyz 0 1\nHe 0 0 0\n*"
DFT = dict(task="Optimisation", method_type="DFT", method="B3LYP", basis="def2-SVP", ri_approx="RIJCOSX", aux_basis="def2/J")
XTB = dict(task="Optimisation", method_type="Semiempirical", semi_method="GFN2-xTB")


def first(head, a, blocks="", family="", xyz=XYZ):
    return correct(f"{head}\n\n{blocks}{xyz}", a, family)[0].split("\n")[0]


class Corrections(unittest.TestCase):
    def test_good_input_stays(self):
        text = "!RKS B3LYP def2-SVP D4 RIJCOSX def2/J opt Freq TightSCF\n\n%maxcore 1000\n\n" + XYZ
        self.assertEqual(correct(text, DFT, "Hybrid GGA"), (text, []))

    def test_ri(self):
        self.assertEqual(first("!RKS B3LYP def2-SVP RI def2/J opt", {**DFT, "ri_approx": "RI"}, family="Hybrid GGA"), "!RKS B3LYP def2-SVP RIJONX def2/J opt")
        self.assertEqual(first("!RKS PBE def2-SVP RI def2/J opt", {**DFT, "method": "PBE", "ri_approx": "RI"}, family="GGA"), "!RKS PBE def2-SVP RI def2/J opt")
        self.assertEqual(first("!RKS B3LYP def2-SVP RIJK def2/J opt", {**DFT, "ri_approx": "RIJK"}), "!RKS B3LYP def2-SVP RIJK def2/JK opt")
        self.assertEqual(first("!RKS B3LYP def2-SVP def2/J opt", {**DFT, "ri_approx": "None"}), "!RKS B3LYP def2-SVP opt NoRI")

    def test_methods(self):
        self.assertEqual(first("!RKS MN15 def2-SVP RIJCOSX def2/J SP", {**DFT, "method": "MN15"}), "!RKS LIBXC(MN15) def2-SVP RIJCOSX def2/J SP defgrid3")
        self.assertEqual(first("!RKS r2SCAN-3c def2-SVP D4 RIJCOSX def2/J opt", {**DFT, "method": "r2SCAN-3c"}), "!RKS r2SCAN-3c opt")
        self.assertEqual(first("!RKS wB97X-V def2-SVP RIJCOSX def2/J opt Freq", {**DFT, "method": "wB97X-V"}), "!RKS wB97X-V def2-SVP RIJCOSX def2/J opt NumFreq")
        self.assertEqual(first("!RKS CCSD def2-SVP D4 RIJCOSX def2/J opt", dict(task="Optimisation", method_type="CCSD", method_sub_type="CCSD")), "!RHF CCSD def2-SVP opt NumGrad")
        self.assertEqual(first("!RHF MP4 def2-SVP SP", dict(task="Single Point", method_type="MP", method_sub_type="MP4")), "!RHF AUTOCI-MP4 def2-SVP SP")
        self.assertEqual(first("!GFN1-XTB opt Freq", {**XTB, "semi_method": "GFN1-xTB"}), "!GFN-XTB opt NumFreq")

    def test_spin(self):
        self.assertEqual(first("!RKS B3LYP def2-SVP RIJCOSX def2/J opt", DFT, xyz="* xyz 0 2\nH 0 0 0\n*")[:4], "!UKS")

    def test_solvent(self):
        smd = '%CPCM SMD TRUE\n      SMDSOLVENT "ethyl acetate"\nEND\n\n'
        wet = dict(use_solvent=True, solvent="ethyl acetate / ethylacetate")
        text, notes = correct("!GFN2-XTB opt\n\n" + smd + XYZ, {**XTB, **wet})
        self.assertEqual((text, notes), ("!GFN2-XTB opt ALPB(ethylacetate)\n\n" + XYZ, []))
        self.assertIn('"ethylacetate"', correct("!RKS B3LYP def2-SVP RIJCOSX def2/J opt\n\n" + smd + XYZ, {**DFT, **wet})[0])
        text, notes = correct("!PM3 opt\n\n" + smd + XYZ, {**XTB, "semi_method": "PM3", **wet})
        self.assertNotIn("SMD", text)
        self.assertEqual(len(notes), 1)

    def test_transition_state_and_path(self):
        ts = dict(DFT, task="Transition State (TS)", subtask="TS Search")
        self.assertIn(" TS_search EF\n Calc_Hess true\n Recalc_Hess 5\nend", correct("!RKS B3LYP optTS Freq\n\n%geom\n TS_search EF\nend\n\n" + XYZ, ts)[0])
        irc = correct('!RKS B3LYP IRC\n\n%geom\n inhess read\n inhessname "a.hess"\n PrintInternalHess true\nend\n\n' + XYZ, dict(DFT, task="IRC", hess_file="a.hess"))[0]
        self.assertIn('%irc\n InitHess read\n Hess_Filename "a.hess"\nend', irc)

    def test_cas_and_goat(self):
        self.assertTrue(first("! def2-TZVP TightSCF MoRead", dict(task="CASSCF", subtask="CASSCF")).endswith("TightSCF"))
        self.assertTrue(first("! def2-TZVP TightSCF MoRead", dict(task="CASSCF", subtask="CASSCF", moinp_file="a.gbw")).endswith("MoRead"))
        self.assertNotIn("nprocs_group", correct("! GOAT XTB\n\n%pal nprocs 4\nnprocs_group 2\nend\n\n" + XYZ, dict(task="Other", subtask="GOAT"))[0])

    def test_own_templates_stay(self):
        text = "! GFN1-XTB MP4 anything\n" + XYZ
        self.assertEqual(correct(text, dict(task="Custom")), (text, []))


if __name__ == "__main__":
    unittest.main()
