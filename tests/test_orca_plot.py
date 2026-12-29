"""
Checks the orbital step with a stand-in for orca_plot that has the menus of ORCA 5.0.3, 6.0.1 and 7.0.0.
The same steps ran with these three real versions on 27 December 2026.
Run from the AutoChemy folder:  python -m unittest tests.test_orca_plot -v
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules import orca_plot_run as r, orbital_tools as ot

STAND_IN = '''#!%s
import sys
extra, needs_info = %r, %r
names = ["Enter type of plot", "Enter no of orbital to plot", "Enter operator of orbital (0=alpha,1=beta)",
         "Enter number of grid intervals"] + (["Enter grid boundaries"] if extra else []) + [
         "Select output file format", "Plot CIS/TD-DFT difference densities", "Plot CIS/TD-DFT transition densities",
         "Set AO(=1) vs MO(=0) to plot", "List all available densities"] + (
         ["Perform Density Algebraic Operations"] if needs_info else []) + ["Generate the plot", "exit this program"]
stem = sys.argv[1].rsplit(".", 1)[0]
if needs_info: open(stem + ".densitiesinfo")
s = {}
while True:
    for i, n in enumerate(names, 1): print("%%8d - %%s" %% (i, n))
    line = sys.stdin.readline().strip()          # like the real 6.0.1, it goes on for ever without input
    if not line.isdigit() or not 0 < int(line) <= len(names): continue
    n = names[int(line) - 1]
    if n.startswith("exit"): break
    if n.startswith("Gen"):
        assert s["Enter type"] == "1" and s["Select out"] == "7"
        open("%%s.mo%%s%%s.cube" %% (stem, s["Enter no o"], "ab"[int(s["Enter oper"])]), "w").write("cube")
    else: s[n[:10]] = sys.stdin.readline().strip()
'''


@unittest.skipIf(os.name == "nt", "the stand-in is a script with a #! line")
class OrcaPlot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for name in ("w.gbw", "w.densitiesinfo"):
            open(os.path.join(self.tmp, name), "w").close()

    def program(self, extra, needs_info):
        path = os.path.join(self.tmp, "orca_plot")
        with open(path, "w") as f:
            f.write(STAND_IN % (sys.executable, extra, needs_info))
        os.chmod(path, 0o755)
        return path

    def test_three_versions(self):
        for extra, info, plot in ((False, False, "10"), (False, True, "11"), (True, True, "12")):
            exe = self.program(extra, info)
            self.assertEqual(r.read_menu(exe, "w.gbw", self.tmp)["plot"], plot)
            for operator, letter in ((0, "a"), (1, "b")):
                found = r.write_cubes(exe, "w.gbw", self.tmp, [1, 12], 30, operator)
                self.assertEqual({n: os.path.basename(p) for n, p in found.items()},
                                 {1: f"w.mo1{letter}.cube", 12: f"w.mo12{letter}.cube"})

    def test_densities_travel_with_the_orbitals(self):
        job = ot.OrbitalJob(os.path.join(self.tmp, "w.gbw"), ot.Ranges(1, 2, -1, -1, -1, -1, 1), ["doubly"],
                            localize=False, out_dir=os.path.join(self.tmp, "out"))
        cubes = ot.run_job_locally(job, {"orca_plot": self.program(True, True)}, lambda *a: None)
        self.assertEqual(len(cubes), 2)

    def test_endless_output_is_stopped(self):
        exe, limit = self.program(True, True), r.MAX_OUTPUT
        self.addCleanup(setattr, r, "MAX_OUTPUT", limit)
        r.MAX_OUTPUT = 200000
        keys, r.keystrokes = r.keystrokes, lambda *a: "99\n"
        self.addCleanup(setattr, r, "keystrokes", keys)
        with self.assertRaisesRegex(r.PlotError, "without end"):
            r.write_cubes(exe, "w.gbw", self.tmp, [1], timeout=30)
        self.assertLessEqual(os.path.getsize(os.path.join(self.tmp, "plot.out")), 200000)


if __name__ == "__main__":
    unittest.main()
