"""Input Creator: a scan or a constraint without its atoms or values must not become an ordinary optimization.

Run with: python3 tests/test_input_creator.py   (opens no window)
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import input_creator as ic  # noqa: E402

WATER = "O 0.0 0.0 0.0\nH 0.96 0.0 0.0\nH -0.24 0.93 0.0"


class Coordinates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.said = []
        for kind in ("showwarning", "showinfo", "showerror"):
            setattr(ic.messagebox, kind, lambda title, text="", _k=kind, **_kw: self.said.append((_k, text)))
        c = self.c = object.__new__(ic.InputCreatorModule5)  # the settings without the window
        values = dict(
            task="Scan", subtask="Bond Scan", method_type="DFT", method_sub_type="", method="B3LYP", basis="def2-SVP",
            semi_method="GFN2-xTB", spin_state="RKS", charge="0", mult="1", filename="job", freq_type="Analytical",
            dispersion="None", ri_approx="None", aux_basis="None", grid_size="Default", scf_acc="TightSCF",
            scf_maxiter="1000", geom_maxiter="", temp_k="298.15", ts_mode="", neb_nimages="8", neb_product_path="",
            moinp_file="", qro_file="", hess_file="", solvent="", casscf_nel="2", casscf_norb="2", casscf_nroots="1",
            scan_a1="0", scan_a2="1", scan_a3="", scan_a4="", scan_ctype="Bond", scan_start="0.9", scan_end="1.5",
            scan_steps="7", goat_mode="GOAT", goat_nprocs_group="4", other_cmd="", exec_mode="HPC",
            workstation_os="Linux", workstation_run_mode="Directly", hpc_queue_system="SLURM", hpc_config_type="Modules",
            queue="small", nprocs="4", nodes="1", time="01:00:00", memory="1000", scratch_dir="/scratch",
            mpi_module="", orca_module="ORCA/6", orca_path="/old/path", mpi_path="", saved_machine_var="None")
        for k, v in values.items():
            setattr(c, k, tk.StringVar(value=v))
        for k in ("qro_gen", "use_solvent", "prop_polar", "prop_nmr", "split_basis_var"):
            setattr(c, k, tk.BooleanVar(value=False))
        c.DISPERSION_MAP, c.RI_MAP, c.saved_machines, c.custom_jobs = {"None": ""}, {"None": ""}, {}, {}
        c.constraint_rows, c.split_rows = [], []
        for k, text in (("geom", WATER), ("txt_inp", "old"), ("txt_sh", "old"), ("orbital_swap_txt", "")):
            box = tk.Text(self.root)
            box.insert("1.0", text)
            setattr(c, k, box)
        c._focus_generated_orca_input = lambda: None

    def result(self, **values):
        for k, v in values.items():
            getattr(self.c, k).set(v)
        self.said.clear()
        self.c.generate()
        return self.c.txt_inp.get("1.0", tk.END).strip()

    def test_complete(self):
        self.assertIn("B 0 1 = 0.9, 1.5, 7", self.result())
        self.assertEqual(self.said, [])
        self.assertIn("A 0 1 2 = 90, 120, 4", self.result(subtask="Angle", scan_a3="2", scan_start="90", scan_end="120", scan_steps="4"))

    def geometry(self, text, **values):
        self.c.geom.delete("1.0", tk.END)
        self.c.geom.insert("1.0", text)
        return self.result(task="Optimisation", subtask="Unconstrained", **values)

    def test_freeze_codes_never_reach_orca(self):
        frozen = "O -1 0.0 0.0 0.1\nH 0 0.0 0.76 -0.5\nH 0 0.0 -0.76 -0.5"
        for text in (frozen, "# B3LYP\n\nTitle\n\n0 1\n" + frozen):
            made = self.geometry(text)
            self.assertIn("O        0.000000     0.000000     0.100000", made)
            self.assertNotIn("-1 ", made)
        self.geometry(frozen)
        self.assertEqual([k for k, _ in self.said], ["showinfo"])

    def test_internal_coordinates_stop(self):
        self.assertEqual(self.geometry("O\nH 1 0.96\nH 1 0.96 2 104.5"), "")
        self.assertEqual([k for k, _ in self.said], ["showwarning"])
        self.assertIn("Z-matrix", self.said[0][1])

    def test_time_limit_fits_the_queue(self):
        self.geometry(WATER, hpc_queue_system="PBS", time="03-00:00:00")
        self.assertIn("walltime=72:00:00", self.c.txt_sh.get("1.0", tk.END))
        self.geometry(WATER, hpc_queue_system="SLURM")
        self.assertIn("--time=03-00:00:00", self.c.txt_sh.get("1.0", tk.END))

    def test_every_missing_value_stops(self):
        for field, bad in (("scan_a1", ("", "x", "1", "3")), ("scan_a2", ("",)), ("scan_start", ("", "a")),
                           ("scan_end", ("", "nan")), ("scan_steps", ("", "1", "2.5"))):
            good = getattr(self.c, field).get()
            for value in bad:
                self.assertEqual(self.result(**{field: value}), "", (field, value))
                self.assertEqual([k for k, _ in self.said], ["showwarning"])
            self.assertIn("%geom Scan", self.result(**{field: good}))

    def test_angle_needs_three(self):
        self.assertEqual(self.result(subtask="Angle"), "")

    def row(self, **v):
        return {k: tk.StringVar(value=v.get(k, "")) for k in ("type", "a1", "a2", "a3", "a4")}

    def test_constraints(self):
        self.c.constraint_rows = [self.row(type="Bond")]
        self.assertEqual(self.result(task="Optimisation", subtask="Constrained"), "")
        self.c.constraint_rows = [self.row(type="Bond", a1="0", a2="1"), self.row(type="Bond")]
        self.assertIn("{ B 0 1 C }", self.result())
        self.c.constraint_rows[1]["a1"].set("2")
        self.assertEqual(self.result(), "")

    def test_optimization_is_untouched(self):
        self.assertIn("opt", self.result(task="Optimisation", subtask="Unconstrained", scan_a1=""))

    def test_many_molecules(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("water", "3\n\n" + WATER), ("atom", "1\n\nHe 0 0 0")):
                Path(d, name + ".xyz").write_text(text)
            jobs = [{"path": os.path.join(d, n + ".xyz"), "name": n + ".xyz", "charge": 0, "mult": 1} for n in ("water", "atom")]
            self.c._run_batch_generation(jobs, 1)
            self.assertEqual(sorted(p.name for p in Path(d, "all_input").iterdir()), ["water.inp", "water.sh"])
            self.assertEqual(len(self.said), 1)
            self.c.scan_end.set("")
            self.said.clear()
            self.c._run_batch_generation(jobs, 2)
            self.assertFalse(Path(d, "water.inp").exists())
            self.assertEqual(len(self.said), 1)

    def test_script_uses_the_full_path(self):
        self.result()
        script = self.c.txt_sh.get("1.0", tk.END)
        self.assertIn('"$(command -v orca || echo orca)" "job.inp" > ', script)
        self.assertNotIn("/old/path", script)
        self.result(hpc_config_type="Paths")
        self.assertIn('/old/path/orca "job.inp"', self.c.txt_sh.get("1.0", tk.END))


class ScriptNames(Coordinates):
    """Reads the scripts only. Never run them in a test: a wrong one can move the files of the whole disk."""

    def scripts(self, name):
        self.c.filename.set(name)
        self.c.saved_machines = {}
        for mode, system in (("HPC", "SLURM"), ("HPC", "PBS"), ("Workstation", "")):
            self.c.exec_mode.set(mode)
            self.c.hpc_queue_system.set(system)
            yield self.c._generate_script_text()

    def test_command_in_a_file_name_is_removed(self):
        for name in ("water$(touch INJECTED)", "water`touch INJECTED`", 'water"; touch INJECTED; "', "water\ntouch INJECTED"):
            for script in self.scripts(name):
                self.assertNotIn("touch INJECTED", script)

    def test_ordinary_names_stay(self):
        for script in self.scripts("ts1_opt-freq.v2"):
            self.assertIn('"ts1_opt-freq.v2.inp"', script)

    def test_every_template_stops_without_a_scratch_folder(self):
        source = Path(ic.__file__).read_text(encoding="utf8")
        parts = source.split("tdir=$(mktemp")[1:]
        self.assertEqual(len(parts), 4)
        for part in parts:
            before = part[:part.index('mv "$tdir/"')]
            self.assertIn('if [ -z "$tdir" ] || [ ! -d "$tdir" ]; then', before)
            self.assertLess(before.index("exit 1"), before.index('cp "$SCRIPT_DIR'))


if __name__ == "__main__":
    unittest.main()
