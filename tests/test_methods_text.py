"""
Checks that the Methods text and the AI prompts state only what the ORCA output states.

Run from the AutoChemy folder:  python -m unittest tests.test_methods_text -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules.homo_lumo_engine import (
    CalculationConfig, OrbitalRenderStyle, build_demo_homo_lumo_workspace, generate_ai_writing_prompt,
    generate_computational_details, parse_orca_homo_lumo_output, read_method_settings,
)

STYLE = OrbitalRenderStyle()


def metrics_of(text, more=""):
    lines = "".join(f"|{i:3d}> {line}\n" for i, line in enumerate(text.split("\n"), 1))
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "job.out")
        with open(path, "w") as f:
            f.write(f"Program Version 6.1.0\n{lines}| 99>          ****END OF INPUT****\n{more}")
        return parse_orca_homo_lumo_output(path)[1]


class MethodsText(unittest.TestCase):
    def test_plan_for_the_next_run_is_not_reported(self):
        m = metrics_of("! wB97X-D4 def2-SVP Opt Freq TightSCF")
        plan = CalculationConfig(use_solvent=True)  # B3LYP, D3, RIJCOSX, dichloromethane
        texts = [generate_computational_details(plan, m, STYLE, k) for k in ("journal", "si", "caption")]
        texts += [generate_ai_writing_prompt(k, plan, [], m, STYLE) for k in ("gemini", "chatgpt", "claude")]
        for text in texts:
            self.assertIn("ωB97X-D4", text)
            self.assertIn("def2-SVP", text)
            for wrong in ("B3LYP", "TZVP", "RIJCOSX", "Dichloromethane", "Verified"):
                self.assertNotIn(wrong, text)
        self.assertNotIn("local minimum", texts[0])
        self.assertIn("[CHECK: the input asks for frequencies", texts[0])
        self.assertIsNone(m.imaginary_modes)

    def test_settings(self):
        s = read_method_settings('! PBE0 D3BJ def2-TZVP def2/J RIJCOSX NumFreq # not M06\n%cpcm smd true\nSMDsolvent "toluene"\nend')
        self.assertEqual((s.method, s.basis, s.aux_basis, s.ri, s.solvent_model, s.solvent, s.frequency), ("PBE0", "def2-TZVP", ["def2/J"], "RIJCOSX", "SMD", "toluene", "numerical"))
        self.assertEqual(s.problems, [])
        s = read_method_settings("! r2SCAN-3c CPCM(DMSO) Opt")
        self.assertEqual((s.method, s.basis, s.solvent_model, s.solvent, s.optimised, s.problems), ("r2SCAN-3c", "", "CPCM", "DMSO", True, []))

    def test_unclear_input_is_reported(self):
        for text, part in (("", "input was not found"), ("! FOO def2-SVP", "method was not recognised"), ("! B3LYP Opt", "basis set was not recognised"),
                           ("! B3LYP def2-SVP Opt\n$new_job\n! PBE0 def2-TZVP", "several jobs"), ("! B3LYP def2-SVP CPCM", "solvent name")):
            self.assertIn(part, " ".join(read_method_settings(text).problems))

    def test_unknown_reference_is_not_invented(self):
        text = generate_computational_details(CalculationConfig(), metrics_of("! B2PLYP cc-pVTZ"), STYLE)
        self.assertEqual(text.count("[CHECK: add the reference]"), 2)

    def test_nothing_open_and_example(self):
        self.assertIn("Open an ORCA output first", generate_computational_details(CalculationConfig(), None, STYLE))
        cfg, _, m = build_demo_homo_lumo_workspace()
        self.assertIn("GFN2-xTB", generate_computational_details(cfg, m, STYLE))


if __name__ == "__main__":
    unittest.main()
