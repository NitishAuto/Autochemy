"""CREST 3.1: a search must be named, and energies stand in an extended XYZ comment line."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules import xtb_support as x


def argv(mode, extra=""):
    return x.build_crest_argv(mode, "2", 0, 0, 6.0, 298.15, 4, extra_args=extra)


class Crest(unittest.TestCase):
    def test_every_command_names_a_search(self):
        self.assertIn("-v3", argv("Conformer search"))
        for mode, flag in (("Quick search", "-quick"), ("Entropy workflow", "-entropy")):
            self.assertIn(flag, argv(mode))
            self.assertNotIn("-v3", argv(mode))
        self.assertNotIn("-v3", argv("Conformer search", "--nci"))
        self.assertIn("-v3", argv("Conformer search", "-rthr 0.1"))

    def test_energies_of_both_versions(self):
        text = ('1\n   -5.07054444\nH 0 0 0\n'
                '1\nenergy=-5.07 energy_units=Hartree Properties=species:S:1:pos:R:3 pbc="F F F"\nH 0 0 0 0.1 0.1 0.1\n')
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.xyz")
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(x.parse_multi_xyz_comment_energies(path), [-5.07054444, -5.07])
        self.assertRaises(ValueError, x.comment_energy, "")
        self.assertRaises(ValueError, x.comment_energy, "free_energy=-1.0")


if __name__ == "__main__":
    unittest.main()
