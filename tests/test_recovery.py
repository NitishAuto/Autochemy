"""What is left after AutoChemy is killed in the middle of work, and after a damaged or half-written file.

Run with: python3 tests/test_recovery.py   (opens windows, on Linux under xvfb-run). It works on a copy of AutoChemy
in a temporary folder and never touches your own AutoChemy_User_Data.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from modules import safe_store  # noqa: E402

START = """
import os, signal, sys, time, tkinter as tk
sys.path.insert(0, os.getcwd())
from tkinter import messagebox
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, lambda *a, **k: print("MESSAGE", a[:2], flush=True))
import autochemy
root = tk.Tk()
app = autochemy.ORCASoftwareSuite(root)
def run(seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.01)
def die():
    print("DONE", flush=True)
    os.kill(os.getpid(), signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
def show(name):
    app._switch_module(name)
    run(0.3)
    return app.modules[name]
"""
WATER = [("O", 0.0, 0.0, 0.117), ("H", 0.0, 0.757, -0.469), ("H", 0.0, -0.757, -0.469)]


class Killed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = Path(self.tmp) / "app"
        shutil.copytree(ROOT, self.app, ignore=shutil.ignore_patterns("AutoChemy_User_Data", "__pycache__", "*.pdf", ".git", "Pre-Requisite", "docs", "outputs", "tests", "tools"))
        self.data = self.app / "AutoChemy_User_Data"
        self.data.mkdir()

    def run_app(self, code):
        done = subprocess.run([sys.executable, "-c", START + textwrap.dedent(code)], cwd=self.app, capture_output=True, text=True, timeout=120)
        self.assertIn("DONE", done.stdout, done.stdout[-1500:] + done.stderr[-3000:])
        return done.stdout

    def test_unsaved_molecule(self):
        self.run_app(f"""
            m = show("Molecule Editor")
            m._set_new_molecule({WATER!r})
            m.sketch.add_node(1.0, 2.0, "N")
            run(3)
            die()""")
        out = self.run_app("""
            m = show("Molecule Editor")
            print(len(m.atoms), [a[0] for a in m.atoms], [n.label for n in m.sketch.nodes])
            die()""")
        self.assertIn("3 ['O', 'H', 'H'] ['N']", out)

    def test_work_in_a_tool_that_was_not_opened_again(self):
        """Start, look at another tool only, crash, start: the first tool still has its work."""
        self.run_app("""
            p = show("PES Plot")
            p.species = [{"id": 1, "name": "TS1", "x": 50, "y": 100}]
            show("Molecule Editor")
            run(3)
            die()""")
        self.run_app("""
            show("Molecule Editor")
            run(3)
            die()""")
        out = self.run_app("""
            p = show("PES Plot")
            print([s["name"] for s in p.species])
            die()""")
        self.assertIn("['TS1']", out)

    def test_figure(self):
        self.run_app(f"""
            p = show("Publication Studio")
            p.scene.title = "My figure"
            p.scene.rows = {WATER!r}
            p.scene.bonds = [(0, 1), (0, 2)]
            p.scene.styled_bonds, p.scene.measurements = [], []
            p.scene.camera.yaw = 1.25
            run(3)
            die()""")
        out = self.run_app("""
            p = show("Publication Studio")
            print(p.scene.title, len(p.scene.rows), p.scene.camera.yaw)
            die()""")
        self.assertIn("My figure 3 1.25", out)

    def test_earlier_version_comes_back(self):
        self.run_app(f"""
            m = show("Molecule Editor")
            m._set_new_molecule({WATER!r})
            run(3)
            die()""")
        out = self.run_app("""
            m = show("Molecule Editor")
            m._set_new_molecule([])
            run(3)
            from modules import safe_store
            data = [safe_store.read_json(p) for p in app._recovery.list()]
            app._open_earlier(); run(0.3)
            app._bring_back(next(d for d in data if len(d["modules"]["Molecule Editor"]["atoms"]) == 3)); run(0.5)
            print("ATOMS", len(m.atoms))
            die()""")
        self.assertIn("ATOMS 3", out)

    def test_one_bad_tool_does_not_stop_the_saving(self):
        self.run_app(f"""
            show("Molecule Editor")._set_new_molecule({WATER!r})
            app.modules["ML"].get_session_state = lambda: {{"bad": object()}}
            run(3)
            die()""")
        state = json.loads((self.data / ".orca_last_session.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["modules"]["Molecule Editor"]["atoms"]), 3)

    def test_orbital_files_and_look(self):
        cube = Path(self.tmp) / "homo.cube"
        cube.write_text("a\nb\n 1 0.0 0.0 0.0\n 3 1.0 0.0 0.0\n 3 0.0 1.0 0.0\n 3 0.0 0.0 1.0\n 8 8.0 1.0 1.0 1.0\n" + "0.01 0.02 0.03\n" * 9)
        self.run_app(f"""
            m = show("Orbitals")
            p = m._panel
            from modules import homo_lumo_tab as t
            lv = t.OrbitalLevel(index=5, label="HOMO", occupation=2.0)
            lv.grid, lv.cube_path = t.parse_gaussian_cube({str(cube)!r}), {str(cube)!r}
            p.levels.append(lv)
            p.box_orb[0] = lv
            p.style.isovalue = 0.07
            p.cam_a.ry = 0.5
            run(3)
            die()""")
        out = self.run_app("""
            p = show("Orbitals")._panel
            print("ORB", p.box_orb[0].index, p.box_orb[0].grid is not None, p.style.isovalue, p.cam_a.ry, p.var_iso_txt.get())
            die()""")
        self.assertIn("ORB 5 True 0.07 0.5 0.070", out)

    def test_damaged_session_file(self):
        self.run_app(f"""
            show("Molecule Editor")._set_new_molecule({WATER!r})
            run(3)
            app.modules["Molecule Editor"].atoms[0] = ("N", 0.0, 0.0, 0.2)
            run(3)
            die()""")
        path = self.data / ".orca_last_session.json"
        path.write_bytes(path.read_bytes()[:200])
        out = self.run_app("""
            print("ATOMS", len(show("Molecule Editor").atoms))
            die()""")
        self.assertIn("ATOMS 3", out)

    def test_passwords_are_not_written(self):
        self.run_app("""
            for m in app.modules.values():
                for name, value in vars(m).items():
                    if "passw" in name.lower() and hasattr(value, "set"):
                        value.set("hunter2hunter2")
                        print("PASSWORD FIELD", name)
            run(3)
            die()""")
        for path in self.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"hunter2hunter2", path.read_bytes(), path)

    def test_two_windows(self):
        """The second window must not replace the session of the first."""
        first = subprocess.Popen([sys.executable, "-c", START + textwrap.dedent(f"""
            show("Molecule Editor")._set_new_molecule({WATER!r})
            run(3); print("DONE", flush=True); run(60)""")], cwd=self.app, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            while "DONE" not in first.stdout.readline():
                self.assertIsNone(first.poll())
            self.run_app("""
                show("Molecule Editor")._set_new_molecule([])
                run(3)
                die()""")
        finally:
            first.kill()
            first.wait()
            first.stdout.close()
        state = json.loads((self.data / ".orca_last_session.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["modules"]["Molecule Editor"]["atoms"]), 3)
        self.assertTrue([p for p in (self.data / "recovery").iterdir() if "second window" in p.name])


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "projects.json")

    def test_full_disk_keeps_the_old_file(self):
        safe_store.write_json(self.path, {"a": 1})
        with mock.patch.object(safe_store, "_to_disk", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                safe_store.write_json(self.path, {"a": 2})
        self.assertEqual(safe_store.read_json(self.path), {"a": 1})
        self.assertEqual(os.listdir(self.tmp), ["projects.json"])

    def test_damaged_file_uses_the_backup_and_is_not_thrown_away(self):
        safe_store.write_json(self.path, {"a": 1})
        safe_store.write_json(self.path, {"a": 2})
        for damage in (b"", b'{"a": ', b"\0" * 40):
            with open(self.path, "wb") as f:
                f.write(damage)
            self.assertEqual(safe_store.read_json(self.path), {"a": 1})
        self.assertTrue([n for n in os.listdir(self.tmp) if "damaged" in n])

    def test_a_value_that_json_does_not_know_changes_nothing(self):
        safe_store.write_json(self.path, {"a": 1})
        with self.assertRaises(TypeError):
            safe_store.write_json(self.path, {"a": object()})
        self.assertEqual(safe_store.read_json(self.path), {"a": 1})

    @unittest.skipUnless(hasattr(signal, "SIGKILL"), "needs SIGKILL")
    def test_killed_while_saving_again_and_again(self):
        code = "import sys; sys.path.insert(0, %r)\nfrom modules import safe_store\nn = 0\nwhile True:\n    n += 1\n    safe_store.write_json(%r, {'n': n, 'x': ['y' * 50] * 4000})\n" % (str(ROOT), self.path)
        for wait in (0.4, 0.45, 0.5, 0.55, 0.61, 0.67):
            p = subprocess.Popen([sys.executable, "-c", code])
            try:
                p.wait(wait)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            if os.path.exists(self.path):
                with open(self.path, encoding="utf-8") as f:
                    self.assertEqual(len(json.load(f)["x"]), 4000)

    def test_broken_download_is_not_a_finished_file(self):
        from modules import hpc_backend

        class Sftp:
            def get_channel(self):
                return None

            def get(self, remote, local, callback=None):
                Path(local).write_text("half")
                raise OSError("Connection lost")

        conn = hpc_backend.SSHConnection.__new__(hpc_backend.SSHConnection)
        conn._need, conn.expand, conn._sftp, conn.io_timeout = (lambda: None), (lambda p: p), Sftp(), 5
        conn._lock = __import__("threading").RLock()
        local = os.path.join(self.tmp, "job.out")
        Path(local).write_text("complete")
        with self.assertRaises(OSError):
            conn.get_file("/x/job.out", local)
        self.assertEqual(Path(local).read_text(), "complete")
        self.assertEqual(os.listdir(self.tmp), ["job.out"])

    def test_cut_off_orca_output(self):
        """Cut anywhere, an output is never shown as finished, with a half-read energy or with atoms missing."""
        from modules.orca_parser import ORCAParser
        energies = (-93.4123, -93.42361234)
        block = "CARTESIAN COORDINATES (ANGSTROEM)\n---------------------------------\n  H   0.000000   0.000000   0.000000\n  C   0.000000   0.000000   1.066000\n  N   0.000000   0.000000   2.221000\n\n"
        whole = "".join(f"{block}FINAL SINGLE POINT ENERGY      {e}\n\n" for e in energies) + "                             ****ORCA TERMINATED NORMALLY****\n"
        path = os.path.join(self.tmp, "job.out")
        for end in range(1, len(whole) - 5):
            Path(path).write_text(whole[:end])
            report = ORCAParser(path)
            self.assertEqual(report.get_status(), "Incomplete")
            self.assertIn(report.get_final_energy(), (None, *energies))
            self.assertIn(len(report.get_geometry()), (0, 3))
        Path(path).write_text(whole.rstrip())
        self.assertEqual((ORCAParser(path).get_status(), ORCAParser(path).get_final_energy()), ("Normal", energies[1]))


if __name__ == "__main__":
    unittest.main()
