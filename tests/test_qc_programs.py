"""
Checks the search for TURBOMOLE, ORCA and Gaussian with stand-in installations.

The stand-ins have the folder layout of the official manuals and small scripts instead of the real
programs, so this shows that AutoChemy finds, sets up and starts them, not that a real program works.
Run from the AutoChemy folder:  python -m unittest tests.test_qc_programs -v
"""
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules import qc_programs as qc, software_manager as sm


def script(path, text="exit 0\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


def put(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def orca(folder, version="6.1.0", end="****ORCA TERMINATED NORMALLY****"):
    script(folder + "/orca", f'''if [ "$1" = --version ]; then echo "Program Version {version} - RELEASE -"; exit; fi
case "$0" in /*) ;; *) echo "not started with its full name"; exit 1;; esac
grep -q "HF def2-SVP" "$1" || exit 1
echo "Program Version {version}"; echo "FINAL SINGLE POINT ENERGY   -75.961000"; echo "{end}"
''')
    script(folder + "/orca_plot")
    return folder


def turbomole(root):
    arch = root + "/bin/em64t-unknown-linux-gnu"
    script(arch + "/ridft")
    script(arch + "/define")
    script(arch + "/dscf", '''[ -n "$TURBODIR" ] || { echo "no TURBODIR"; exit 1; }
[ "$SOURCED" = yes ] || { echo "Config_turbo_env was not used"; exit 1; }
grep -q "def2-SVP" control && grep -q "coord" coord || exit 1
echo " dscf : TURBOMOLE rev. V8-1 "; echo " |  total energy      =    -75.96100000000  |"; echo "  ****  dscf : all done  ****"
''')
    script(root + "/bin/em64t-unknown-linux-gnu_smp/ridft")
    script(root + "/scripts/sysname", "echo em64t-unknown-linux-gnu\n")
    put(root + "/Config_turbo_env", 'export SOURCED=yes\nexport PATH="$TURBODIR/scripts:$TURBODIR/bin/`$TURBODIR/scripts/sysname`:$PATH"\n')
    return root


def gaussian(parent):
    script(parent + "/g16/g16", '''[ -n "$GAUSS_EXEDIR" ] || { echo "no GAUSS_EXEDIR"; exit 1; }
grep -q "HF/6-31G(d)" || exit 1
echo " SCF Done:  E(RHF) =  -76.0100000000     A.U. after   10 cycles"
echo " Normal termination of Gaussian 16 at Sun Dec 27 12:00:00 2026."
''')
    script(parent + "/g16/l1.exe")
    put(parent + "/g16/bsd/g16.profile", 'export GAUSS_EXEDIR="$g16root/g16/bsd:$g16root/g16"\nexport PATH="$g16root/g16:$PATH"\n')
    return parent + "/g16"


@unittest.skipIf(os.name == "nt", "the stand-ins are shell scripts")
class Programs(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.home = self.tmp + "/home"
        os.makedirs(self.home)
        put(self.home + "/.profile")
        env = {"HOME": self.home, "SHELL": "/bin/bash", "PATH": "/usr/bin:/bin"}
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(sm, "SOFTWARE_PATHS_FILE", self.tmp + "/software_paths.json"),
                  mock.patch.object(qc, "_places", self.places(qc._places))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = qc.State()
        qc._applied.clear()

    def places(self, real):
        # Only the pretend home folder counts, whatever is installed on the computer that runs the test.
        return lambda hints: [p for p in real(hints) if p.startswith(self.tmp)]

    def test_nothing_installed(self):
        self.state.refresh()
        self.assertEqual(self.state.found, dict.fromkeys(qc.KEYS))
        self.assertTrue(self.state.ready)

    def test_usual_folders(self):
        orca(self.home + "/Library/orca_6_1_0")
        turbomole(self.home + "/software/TURBOMOLE-81")
        gaussian(self.home + "/g16parent")
        os.rename(self.home + "/g16parent/g16", self.home + "/g16")
        self.state.refresh()
        self.assertEqual(self.state.found["ORCA"].version, "ORCA 6.1.0")
        self.assertEqual(self.state.found["TURBOMOLE"].folder, self.home + "/software/TURBOMOLE-81")
        self.assertEqual(self.state.found["Gaussian"].exe, self.home + "/g16/g16")

    def test_newest_orca_first(self):
        for v in ("5_0_4", "6_1_0", "6_0_1"):
            orca(f"{self.home}/orca_{v}", v.replace("_", "."))
        self.state.refresh()
        self.assertEqual(self.state.found["ORCA"].version, "ORCA 6.1.0")

    def test_settings_only_in_the_shell_file(self):
        """Started from a desktop icon: only the person's shell knows the places."""
        turbomole(self.tmp + "/far/away/tm")
        gaussian(self.tmp + "/far/gauss")
        orca(self.tmp + "/far/qc")
        put(self.home + "/.profile", f"echo hello\nexport TURBODIR={self.tmp}/far/away/tm\n"
                                     f"export g16root={self.tmp}/far/gauss\nexport PATH=$PATH:{self.tmp}/far/qc\n")
        self.state.refresh()
        self.assertEqual(self.state.found["TURBOMOLE"].source, "from the setting TURBODIR")
        self.assertEqual(self.state.found["Gaussian"].source, "from the setting g16root")
        self.assertEqual(self.state.found["ORCA"].source, "from your PATH")

    def test_screen_reader_is_not_orca(self):
        script(self.tmp + "/bin/orca", "echo orca 46.1\n")
        os.environ["PATH"] += ":" + self.tmp + "/bin"
        self.state.refresh()
        self.assertIsNone(self.state.found["ORCA"])
        with self.assertRaisesRegex(qc.NotThisProgram, "screen reader"):
            qc.check("ORCA", self.tmp + "/bin/orca")

    def test_link_leads_to_orca(self):
        orca(self.tmp + "/real")
        os.makedirs(self.tmp + "/bin")
        os.symlink(self.tmp + "/real/orca", self.tmp + "/bin/orca")
        self.assertEqual(qc.check("ORCA", self.tmp + "/bin/orca").folder, self.tmp + "/real")

    def test_every_reasonable_choice_is_understood(self):
        tm, g = turbomole(self.tmp + "/tm"), gaussian(self.tmp + "/g")
        for place in ("", "/bin", "/bin/em64t-unknown-linux-gnu", "/scripts", "/Config_turbo_env",
                      "/bin/em64t-unknown-linux-gnu/dscf", "/scripts/sysname"):
            self.assertEqual(qc.check("TURBOMOLE", tm + place).folder, tm, place)
        self.assertIn("linux-gnu/", qc.check("TURBOMOLE", tm).exe)
        for place in (g, self.tmp + "/g", g + "/g16", g + "/bsd"):
            self.assertEqual(qc.check("Gaussian", place).folder, g, place)

    def test_wrong_choice_is_explained_and_not_saved(self):
        for key in qc.KEYS:
            with self.assertRaisesRegex(qc.NotThisProgram, "Choose the"):
                self.state.choose(key, self.home)
        self.assertEqual(sm.SoftwareManager.load_software(), [])
        os.makedirs(self.tmp + "/util/g16")
        script(self.tmp + "/util/g16/formchk")
        with self.assertRaisesRegex(qc.NotThisProgram, "utilities alone"):
            qc.check("Gaussian", self.tmp + "/util/g16")

    def test_choose_remember_forget(self):
        orca(self.home + "/orca_6_1_0", "6.1.0")
        mine = orca(self.tmp + "/my orca's folder", "5.0.4")
        self.state.refresh()
        self.state.choose("ORCA", mine)
        again = qc.State()
        again.refresh()
        self.assertEqual((again.found["ORCA"].folder, again.found["ORCA"].source), (mine, qc.SAVED))
        self.assertEqual(sm.SoftwareManager.get_software_path("ORCA"), mine + "/orca")
        self.assertEqual(shutil.which("orca"), mine + "/orca")
        again.forget("ORCA")
        self.assertEqual(again.found["ORCA"].version, "ORCA 6.1.0")

    def test_programs_do_not_disturb_each_other(self):
        path = os.environ["PATH"]
        self.state.choose("ORCA", orca(self.tmp + "/o"))
        self.state.choose("TURBOMOLE", turbomole(self.tmp + "/tm"))
        self.state.choose("Gaussian", gaussian(self.tmp + "/g"))
        for name in ("orca", "dscf", "g16"):
            self.assertTrue(shutil.which(name), name)
        for key in qc.KEYS[1:] + qc.KEYS[:1]:
            self.state.forget(key)
        self.assertEqual(self.state.found, dict.fromkeys(qc.KEYS))
        self.assertEqual(os.environ["PATH"], path)
        self.assertNotIn("TURBODIR", os.environ)

    def test_saved_place_disappeared(self):
        mine = turbomole(self.tmp + "/tm")
        self.state.choose("TURBOMOLE", mine)
        shutil.rmtree(mine)
        self.state.refresh()
        self.assertIsNone(self.state.found["TURBOMOLE"])
        self.assertIn("no longer", self.state.trouble["TURBOMOLE"])

    def test_calculation(self):
        places = {"ORCA": orca(self.tmp + "/with space/orca"), "TURBOMOLE": turbomole(self.tmp + "/tm"),
                  "Gaussian": gaussian(self.tmp + "/g")}
        for key, place in places.items():
            program = qc.check(key, place)
            result = qc.test_run(program)
            self.assertTrue(result.ok, f"{key}: {result.text}")
            self.assertLess(result.energy, -75)
            shutil.rmtree(result.folder)
        self.assertEqual(qc.test_run(qc.check("TURBOMOLE", places["TURBOMOLE"])).ok, True)

    def test_gaussian_for_another_group(self):
        """Seen on a real cluster: g09 may be started, l1.exe only by the members of a group."""
        place = gaussian(self.tmp + "/g")
        os.chmod(place + "/l1.exe", 0o640)
        self.state.choose("Gaussian", place)
        program = self.state.found["Gaussian"]
        self.assertIn("user group", qc.not_allowed(program))
        result = qc.test_run(program)
        self.assertFalse(result.ok)
        self.assertIn("administrator", result.text)

    def test_failed_calculation(self):
        program = qc.check("ORCA", orca(self.tmp + "/o", end="ORCA finished by error termination in SCF"))
        result = qc.test_run(program)
        self.assertFalse(result.ok)
        self.assertIn("error termination", result.text)
        script(self.tmp + "/o/orca", "sleep 60\n")
        result = qc.test_run(program, timeout=1)
        self.assertIn("did not finish", result.text)

    def test_terminal_lines_work(self):
        tm = turbomole(self.tmp + "/tm")
        out = qc._output(["/bin/bash", "-c", qc.setup_lines(qc.check("TURBOMOLE", tm)) + "\ncommand -v dscf"])
        self.assertEqual(out.strip(), tm + "/bin/em64t-unknown-linux-gnu/dscf")

    def test_guides(self):
        for key in qc.KEYS:
            guide = qc.guide(key)
            self.assertTrue(guide, key)
            for part in ("price", "systems", "download", "install", "sources", "checked"):
                self.assertTrue(guide[part], f"{key} {part}")


if __name__ == "__main__":
    unittest.main()
