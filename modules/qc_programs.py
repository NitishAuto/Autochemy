"""
Finds TURBOMOLE, ORCA and Gaussian on this computer and prepares them for AutoChemy.

Nothing here needs a window, so the prerequisite checker uses it too. The windows are in
qc_programs_dialog.py; the installation guides are in data/program_guides.json.

Layouts looked for (official manuals, December 2026):
  ORCA       one folder with orca and its modules (orca_plot, ...) side by side
  TURBOMOLE  $TURBODIR with Config_turbo_env, scripts/ and bin/<system name>/ridft, dscf, ...
  Gaussian   $g16root/g16 with g16, l1.exe and bsd/g16.profile; on Windows a G16W folder
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

KEYS = ("TURBOMOLE", "ORCA", "Gaussian")
WINDOWS = os.name == "nt"
GUIDES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "program_guides.json")

SAVED = "set by you"
_GAUSSIAN_NAMES = ("g16", "g09")
_TM_PROGRAMS = ("ridft", "dscf", "define")


@dataclass
class Program:
    """One usable installation."""
    key: str
    folder: str        # ORCA: folder of orca. TURBOMOLE: $TURBODIR. Gaussian: the g16 folder.
    exe: str           # orca, ridft (or dscf), g16
    source: str = ""   # how it was found, for people
    version: str = ""


class NotThisProgram(ValueError):
    """The chosen place does not hold the program. The text says why and what to choose."""


# ---------------------------------------------------------------- one place

def _exe(folder: str, name: str) -> str:
    """Full path of an executable in this folder, or ''."""
    path = os.path.join(folder, name + (".exe" if WINDOWS else ""))
    return path if os.path.isfile(path) and (WINDOWS or os.access(path, os.X_OK)) else ""


def _clean(path: str) -> str:
    path = os.path.expandvars(os.path.expanduser((path or "").strip().strip("\"'")))
    return os.path.abspath(path) if path else ""


def _folders_up(path: str, levels: int) -> List[str]:
    """The folder itself (or the folder of a file) and the ones above it."""
    here = path if os.path.isdir(path) else os.path.dirname(path)
    out = [here]
    for _ in range(levels):
        parent = os.path.dirname(out[-1])
        if parent == out[-1]:
            break
        out.append(parent)
    return out


def _listdir(path: str) -> List[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _check_orca(path: str) -> Program:
    # A link such as /usr/local/bin/orca leads to the folder that holds the other ORCA programs.
    starts = [path, os.path.realpath(path)]
    lonely = ""
    for start in starts:
        here = _folders_up(start, 0)[0]
        for folder in (here, os.path.join(here, "bin")):
            exe = _exe(folder, "orca")
            if not exe:
                continue
            modules = [n for n in _listdir(folder)
                       if n.lower().startswith("orca_") and _exe(folder, os.path.splitext(n)[0] if WINDOWS else n)]
            if modules:
                return Program("ORCA", folder, exe)
            lonely = exe
    if lonely:
        raise NotThisProgram(
            f"{lonely} is not the ORCA quantum chemistry program: its other parts, such as orca_plot, are not "
            "next to it. Other programs are also called orca, for example the Linux screen reader. "
            "Choose the folder that ORCA was installed in.")
    raise NotThisProgram("There is no ORCA here. Choose the folder that holds the file "
                         + ("orca.exe" if WINDOWS else "orca") + " together with orca_plot.")


def _turbomole_arch(root: str) -> str:
    """Name of the bin folder with the serial programs."""
    names = [n for n in _listdir(os.path.join(root, "bin"))
             if any(_exe(os.path.join(root, "bin", n), p) for p in ("ridft", "dscf"))]
    serial = [n for n in names if not n.endswith(("_mpi", "_smp"))]
    names = serial or names
    wanted = os.environ.get("TURBOMOLE_SYSNAME", "")
    if wanted in names:
        return wanted
    if len(names) > 1 and not WINDOWS:
        # TURBOMOLE's own script knows which one fits this computer.
        env = {k: v for k, v in os.environ.items() if k != "PARA_ARCH"}
        env["TURBODIR"] = root
        said = _output([os.path.join(root, "scripts", "sysname")], env=env, timeout=5).strip()
        if said in names:
            return said
    return names[0] if names else ""


def _check_turbomole(path: str) -> Program:
    folders: List[str] = []
    for start in (path, os.path.realpath(path)):
        folders += _folders_up(start, 3)
    here = folders[0]
    folders += [os.path.join(here, n) for n in _listdir(here) if "turbomole" in n.lower()]
    unusable = ""
    for root in folders:
        if not (os.path.isdir(os.path.join(root, "bin")) and os.path.isdir(os.path.join(root, "scripts"))
                and (os.path.isfile(os.path.join(root, "Config_turbo_env"))
                     or os.path.isdir(os.path.join(root, "basen")))):
            continue
        arch = _turbomole_arch(root)
        if arch:
            folder = os.path.join(root, "bin", arch)
            return Program("TURBOMOLE", root, _exe(folder, "ridft") or _exe(folder, "dscf"))
        unusable = unusable or root
    if unusable:
        raise NotThisProgram(f"{unusable} is a TURBOMOLE folder, but its bin folder has no programs that can run on "
                             "this computer. Check that you downloaded the version for this system.")
    raise NotThisProgram("There is no TURBOMOLE here. Choose the folder that TURBOMOLE was unpacked to. "
                         "It holds the file Config_turbo_env and the folders bin and scripts.")


def _check_gaussian(path: str) -> Program:
    utilities = ""
    for start in (path, os.path.realpath(path)):
        here = _folders_up(start, 0)[0]
        folders = [here] + [os.path.join(here, n) for n in ("g16", "G16W", "g09", "G09W")]
        folders += _folders_up(here, 1)[1:]  # a file of the bsd folder
        for folder in folders:
            for name in _GAUSSIAN_NAMES:
                exe = _exe(folder, name)
                if exe and os.path.isfile(os.path.join(folder, "l1.exe")):
                    return Program("Gaussian", folder, exe, version="Gaussian " + name[1:])
                if exe or _exe(folder, "formchk"):
                    utilities = utilities or folder
    if utilities:
        raise NotThisProgram(f"{utilities} looks like a Gaussian folder, but parts of the calculation program are "
                             "missing (g16 or l1.exe). GaussView or the Gaussian utilities alone cannot run "
                             "calculations.")
    raise NotThisProgram("There is no Gaussian here. Choose the "
                         + ("G16W folder. It holds g16.exe and l1.exe." if WINDOWS else
                            "folder named g16. It holds the files g16 and l1.exe."))


_CHECKS: Dict[str, Callable[[str], Program]] = {
    "ORCA": _check_orca, "TURBOMOLE": _check_turbomole, "Gaussian": _check_gaussian,
}


def check(key: str, path: str) -> Program:
    """The installation at this file or folder. Raises NotThisProgram with a helpful text."""
    path = _clean(path)
    if not path or not os.path.exists(path):
        raise NotThisProgram(f"This place does not exist: {path or '(empty)'}")
    return _CHECKS[key](path)


# ---------------------------------------------------------------- the whole computer

def _output(args: List[str], env=None, timeout: float = 8, cwd: Optional[str] = None) -> str:
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
    try:
        done = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=env, cwd=cwd, timeout=timeout, **kw)
        return done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


_WANTED_VARS = ("PATH", "TURBODIR", "TURBOMOLE_SYSNAME", "g16root", "g09root", "GAUSS_EXEDIR", "GAUSS_SCRDIR", "ORCADIR")


def shell_environment() -> Dict[str, str]:
    """
    What a new terminal window would know. An app started from the Finder or a desktop icon does
    not get the lines that people add to .zshrc or .bashrc, so ask their shell.
    """
    if WINDOWS:
        return {}
    shell = os.environ.get("SHELL") or "/bin/sh"
    if os.path.basename(shell) not in ("bash", "zsh", "ksh", "sh", "dash", "fish", "tcsh", "csh"):
        return {}
    mark = "__AUTOCHEMY__"
    flags = ["-i", "-c"] if os.path.basename(shell) in ("tcsh", "csh") else ["-l", "-i", "-c"]
    out = _output([shell, *flags, f"echo {mark}; /usr/bin/env; echo {mark}"], timeout=30)
    parts = out.split(mark)
    found = {}
    for line in (parts[1].splitlines() if len(parts) >= 3 else []):
        name, eq, value = line.partition("=")
        if eq and name in _WANTED_VARS and value:
            found[name] = value
    return found


def _places(hints: Tuple[str, ...]) -> List[str]:
    """Folders in the usual places whose name says what they are. Documents, Desktop and
    Downloads are left out: macOS asks the person for permission when an app looks there."""
    home = os.path.expanduser("~")
    if WINDOWS:
        drives = [f"{c}:\\" for c in "CDEFGH" if os.path.isdir(f"{c}:\\")]
        bases = drives + [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        bases += [home] + [d + n for d in drives for n in ("apps", "tools", "software", "Programs")]
    else:
        bases = ["/Applications", "/opt", "/usr/local", "/usr/local/lib", "/software", "/apps", home]
        bases += [os.path.join(home, n) for n in
                  ("Applications", "Library", "opt", "software", "Software", "apps", "Programs", "programs", "bin", ".local")]
    hits = []
    for base in dict.fromkeys(b for b in bases if b):
        for name in _listdir(base):
            if any(h in name.lower() for h in hints):
                place = os.path.join(base, name)
                if os.path.isdir(place):
                    hits.append(place)
                    hits += [os.path.join(place, n) for n in _listdir(place)[:60]
                             if os.path.isdir(os.path.join(place, n))]
    return hits


def _which_all(name: str, path: str) -> List[str]:
    hits = []
    for folder in path.split(os.pathsep):
        exe = _exe(folder, name) if folder else ""
        if exe and exe not in hits:
            hits.append(exe)
    return hits


def _newest_first(places: List[str]) -> List[str]:
    return sorted(places, key=lambda p: [int(n) for n in re.findall(r"\d+", os.path.basename(p))[:3]], reverse=True)


def _candidates(key: str, env: Dict[str, str]):
    """(place, how it was found), best first."""
    path = env.get("PATH", "")
    if key == "ORCA":
        variables, names, hints = ("ORCADIR",), ("orca",), ("orca",)
    elif key == "TURBOMOLE":
        variables, names, hints = ("TURBODIR",), _TM_PROGRAMS, ("turbomole", "tmolex")
    else:
        variables, names, hints = ("g16root", "g09root", "GAUSS_EXEDIR"), _GAUSSIAN_NAMES, ("g16", "g09", "gaussian")
    for var in variables:
        for place in (env.get(var) or "").split(os.pathsep):
            if place:
                yield place, f"from the setting {var}"
    for name in names:
        for exe in _which_all(name, path):
            yield exe, "from your PATH"
    for place in _newest_first(_places(hints)):
        yield place, "found in a usual folder"


def _load_saved(key: str) -> str:
    from modules.software_manager import SoftwareManager
    for item in SoftwareManager.load_software():
        if (item.get("name") or "").strip().lower() == key.lower():
            return item.get("path") or ""
    return ""


def look_for(key: str, env: Optional[Dict[str, str]] = None) -> Optional[Program]:
    """Search without the saved place."""
    extra = dict(env or {})
    paths = [os.environ.get("PATH", ""), extra.pop("PATH", "")]
    env = {**os.environ, **extra, "PATH": os.pathsep.join(p for p in paths if p)}
    seen = set()
    for place, how in _candidates(key, env):
        place = _clean(place)
        if place in seen or not os.path.exists(place):
            continue
        seen.add(place)
        try:
            found = check(key, place)
        except NotThisProgram:
            continue
        found.source = how
        return found
    return None


class State:
    """What is known about the three programs. One for the whole app."""

    def __init__(self):
        self.found: Dict[str, Optional[Program]] = {k: None for k in KEYS}
        self.trouble: Dict[str, str] = {k: "" for k in KEYS}   # why a saved place cannot be used
        self.ready = False
        self._lock = threading.Lock()
        self._shell: Optional[Dict[str, str]] = None

    def refresh(self) -> None:
        """Look for all three. Can take many seconds, so call it from a worker thread."""
        with self._lock:
            self.ready = False
            for key in KEYS:
                self._refresh_one(key)
            if not all(self.found.values()):
                # Starting the person's shell can take long, so only when something is missing.
                # The shell must not inherit what AutoChemy itself has added.
                for key in KEYS:
                    stop_using(key)
                self._shell = shell_environment()
                for found in filter(None, self.found.values()):
                    use(found)
                for key in KEYS:
                    if not self.found[key]:
                        self._refresh_one(key)
            self.ready = True

    def _refresh_one(self, key: str) -> None:
        stop_using(key)
        saved, trouble, found = _load_saved(key), "", None
        if saved:
            try:
                found = check(key, saved)
                found.source = SAVED
            except NotThisProgram as exc:
                trouble = f"The place you set can no longer be used. {exc}"
        if not found:
            found = look_for(key, self._shell)
        if found and key == "ORCA" and not found.version:
            found.version = orca_version(found)
        self.trouble[key] = trouble
        self.found[key] = found
        if found:
            use(found)

    def choose(self, key: str, path: str) -> Program:
        """Save the place that the person chose. Raises NotThisProgram and saves nothing if it is wrong."""
        from modules.software_manager import SoftwareManager
        found = check(key, path)
        # Other parts of AutoChemy read ORCA's entry as a program file.
        SoftwareManager.set_software_path(key, found.exe if key == "ORCA" else found.folder, stype="Calculation")
        with self._lock:
            self._refresh_one(key)
        return self.found[key] or found

    def forget(self, key: str) -> None:
        """Drop the saved place and search again."""
        from modules.software_manager import SoftwareManager
        SoftwareManager.save_software([s for s in SoftwareManager.load_software()
                                       if (s.get("name") or "").strip().lower() != key.lower()])
        with self._lock:
            self._refresh_one(key)


STATE = State()


def orca_version(program: Program) -> str:
    m = re.search(r"(?:Program Version|ORCA(?:\s+version)?)\s+v?(\d+(?:\.\d+)+)",
                  _output([program.exe, "--version"], timeout=8, cwd=tempfile.gettempdir()), re.I)
    m = m or re.search(r"orca[_\-. ]?v?(\d+(?:[._]\d+)+)", os.path.basename(program.folder), re.I)
    return "ORCA " + m.group(1).replace("_", ".") if m else ""


# ---------------------------------------------------------------- running

def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def setup_lines(program: Program) -> str:
    """The shell lines that the makers ask for, with the real folder filled in."""
    if WINDOWS:
        if program.key == "Gaussian":
            return f'set "GAUSS_EXEDIR={program.folder}"\nset "PATH={program.folder};%PATH%"'
        if program.key == "TURBOMOLE":
            return f'set "TURBODIR={program.folder}"\nset "PATH={os.path.dirname(program.exe)};%PATH%"'
        return f'set "PATH={program.folder};%PATH%"'
    folder = _quote(program.folder)
    if program.key == "TURBOMOLE":
        lines = f"export TURBODIR={folder}\n"
        if os.path.isfile(os.path.join(program.folder, "Config_turbo_env")):
            return lines + "source $TURBODIR/Config_turbo_env"
        return lines + "export PATH=$TURBODIR/scripts:$TURBODIR/bin/`$TURBODIR/scripts/sysname`:$PATH"
    if program.key == "Gaussian":
        name = os.path.basename(program.exe)
        if os.path.isfile(os.path.join(program.folder, "bsd", name + ".profile")):
            return (f"export {name}root={_quote(os.path.dirname(program.folder))}\n"
                    f". ${name}root/{os.path.basename(program.folder)}/bsd/{name}.profile")
        return f"export GAUSS_EXEDIR={folder}\nexport PATH={folder}:$PATH"
    return f"export PATH={folder}:$PATH"


def run_line(program: Program) -> str:
    """How to start a calculation by hand."""
    if program.key == "ORCA":
        # The full name is needed for parallel runs.
        return (f'"{program.exe}"' if WINDOWS else _quote(program.exe)) + " molecule.inp > molecule.out"
    if program.key == "TURBOMOLE":
        return "ridft > ridft.out"
    name = os.path.basename(program.exe)
    return f"{os.path.splitext(name)[0]} molecule.gjf" if not WINDOWS else "g16 molecule.gjf molecule.out"


def environment(program: Program) -> Dict[str, str]:
    """Environment in which the program runs, made by the program's own setup file where there is one."""
    env = dict(os.environ)
    if WINDOWS:
        env["PATH"] = os.path.dirname(program.exe) + os.pathsep + env.get("PATH", "")
        if program.key == "TURBOMOLE":
            env["TURBODIR"] = program.folder
        elif program.key == "Gaussian":
            env["GAUSS_EXEDIR"] = program.folder
        return env
    if program.key == "ORCA":
        env["PATH"] = program.folder + os.pathsep + env.get("PATH", "")
        return env
    mark = "__AUTOCHEMY__"
    out = _output(["/bin/bash", "-c", f"{setup_lines(program)}\nprintf '%s\\0' {mark}; /usr/bin/env -0"],
                  env=env, timeout=10)
    _, found, rest = out.partition(mark + "\0")
    if found:
        env = {}
        for item in rest.split("\0"):
            name, eq, value = item.partition("=")
            if eq:
                env[name] = value
    # Never leave the folder out, whatever the setup file did.
    folder = os.path.dirname(program.exe)
    if folder not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = folder + os.pathsep + env.get("PATH", "")
    if program.key == "TURBOMOLE":
        env.setdefault("TURBODIR", program.folder)
    return env


_applied: Dict[str, Tuple[Dict[str, Optional[str]], Dict[str, str], List[str]]] = {}


def use(program: Program) -> None:
    """Let everything that AutoChemy starts (terminal, orbital tools, viewers) see the program."""
    stop_using(program.key)
    env = environment(program)
    names = [n for n in ("TURBODIR", "g16root", "g09root", "GAUSS_EXEDIR", "GAUSS_SCRDIR", "G16BASIS") if env.get(n)]
    before = {n: os.environ.get(n) for n in names + ["PATH"]}
    for name in names:
        os.environ[name] = env[name]
    old = (before["PATH"] or "").split(os.pathsep)
    added = [p for p in env.get("PATH", "").split(os.pathsep) if p and p not in old]
    folder = os.path.dirname(program.exe)
    if program.source == SAVED:
        # The chosen installation wins over another one that is also on the PATH.
        order = [folder] + [p for p in added + old if p != folder]
    else:
        order = old + added
    os.environ["PATH"] = os.pathsep.join(order)
    _applied[program.key] = (before, {n: os.environ[n] for n in before}, added)


def stop_using(key: str) -> None:
    """Undo use(), so that a new search does not find the old place in AutoChemy's own settings."""
    before, after, added = _applied.pop(key, ({}, {}, []))
    for name, value in after.items():
        if os.environ.get(name) != value:
            if name == "PATH":      # another program was added later: take out only this one's folders
                os.environ["PATH"] = os.pathsep.join(
                    p for p in os.environ.get("PATH", "").split(os.pathsep) if p not in added)
        elif before[name] is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before[name]


# ---------------------------------------------------------------- a small real calculation

_WATER_XYZ = "O 0.000000 0.000000 0.117790\nH 0.000000 0.755453 -0.471161\nH 0.000000 -0.755453 -0.471161\n"
_BOHR = 0.529177210903


@dataclass
class TestResult:
    ok: bool
    text: str
    folder: str
    energy: Optional[float] = None


def _test_files(key: str) -> Dict[str, str]:
    if key == "ORCA":
        return {"water.inp": "! HF def2-SVP\n* xyz 0 1\n" + _WATER_XYZ + "*\n"}
    if key == "Gaussian":
        return {"water.gjf": "# HF/6-31G(d)\n\nwater\n\n0 1\n" + _WATER_XYZ + "\n"}
    coord = "$coord\n"
    for line in _WATER_XYZ.splitlines():
        el, *xyz = line.split()
        coord += " ".join(f"{float(v) / _BOHR:20.12f}" for v in xyz) + f"  {el.lower()}\n"
    # TURBOMOLE manual 3.1: a control file without define. No $dft group means Hartree-Fock.
    return {"coord": coord + "$end\n",
            "control": "$title\nwater\n$atoms\n  basis = def2-SVP\n$coord file=coord\n$end\n"}


_NORMAL_END = {
    "ORCA": "ORCA TERMINATED NORMALLY",
    "Gaussian": "Normal termination of Gaussian",
    "TURBOMOLE": "dscf : all done",
}
_ENERGY = {
    "ORCA": r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)",
    "Gaussian": r"SCF Done:\s+E\([^)]*\)\s*=\s*(-?\d+\.\d+)",
    "TURBOMOLE": r"total energy\s*=\s*(-?\d+\.\d+)",
}


def test_run(program: Program, timeout: float = 180) -> TestResult:
    """Hartree-Fock energy of one water molecule: proves that the program really runs here."""
    key = program.key
    folder = tempfile.mkdtemp(prefix="autochemy_test_")
    for name, text in _test_files(key).items():
        with open(os.path.join(folder, name), "w", encoding="ascii", newline="\n") as f:
            f.write(text)
    env = environment(program)
    if not_allowed(program):
        return TestResult(False, not_allowed(program), folder)
    if key == "TURBOMOLE":
        env.pop("PARA_ARCH", None)
        exe = _exe(os.path.dirname(program.exe), "dscf")
        if not exe:
            return TestResult(False, "The program dscf is missing in this TURBOMOLE folder.", folder)
        args, out_name = [exe], "dscf.out"
    elif key == "ORCA":
        args, out_name = [program.exe, "water.inp"], "water.out"
    else:
        env["GAUSS_SCRDIR"] = folder
        args, out_name = [program.exe], "water.log"
        if WINDOWS:
            args += ["water.gjf", "water.log"]
    out_path = os.path.join(folder, out_name)
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
    by_name = key == "Gaussian" and WINDOWS     # g16.exe input output
    problem = ""
    try:
        with open(os.path.join(folder, "messages.txt" if by_name else out_name), "wb") as out:
            stdin = (open(os.path.join(folder, "water.gjf"), "rb") if key == "Gaussian" and not WINDOWS
                     else subprocess.DEVNULL)
            try:
                proc = subprocess.Popen(args, cwd=folder, env=env, stdin=stdin, stdout=out,
                                        stderr=subprocess.STDOUT, **kw)
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    _stop(proc)
                    problem = f"It did not finish within {int(timeout)} seconds."
            finally:
                if stdin is not subprocess.DEVNULL:
                    stdin.close()
    except OSError as exc:
        problem = f"It could not be started: {exc}"
        if getattr(exc, "errno", None) == 86:
            problem = "This version was made for another kind of processor. Download the one for this Mac."
    text = ""
    if os.path.isfile(out_path):
        with open(out_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    energies = re.findall(_ENERGY[key], text)
    energy = float(energies[-1]) if energies else None
    if key == "TURBOMOLE":
        m = re.search(r"TURBOMOLE\s+(?:rev\.\s*)?V?(\d+(?:[.\-]\d+)+)", text)
        if m:
            program.version = "TURBOMOLE " + m.group(1).replace("-", ".")
    elif key == "ORCA":
        m = re.search(r"Program Version\s+(\d+(?:\.\d+)+)", text)
        if m:
            program.version = "ORCA " + m.group(1)
    if not problem and _NORMAL_END[key].lower() in text.lower() and energy is not None:
        return TestResult(True, f"It works. Energy of water: {energy:.6f} Hartree.", folder, energy)
    if not problem:
        last = [ln.strip() for ln in text.splitlines() if ln.strip()][-4:]
        problem = "The test calculation did not end normally." + ("\n" + "\n".join(last) if last else
                                                                   " The program wrote nothing.")
    return TestResult(False, problem, folder, energy)


def not_allowed(program: Program) -> str:
    """Shared computers let only the members of one user group run Gaussian."""
    link1 = os.path.join(program.folder, "l1.exe")
    if program.key != "Gaussian" or WINDOWS or os.access(link1, os.X_OK):
        return ""
    group = ""
    try:
        import grp
        group = grp.getgrgid(os.stat(link1).st_gid).gr_name
    except (ImportError, KeyError, OSError):
        pass
    return ("Gaussian is installed here, but your account may not run it. Ask the administrator to add you to the "
            f"user group {group or 'for Gaussian'}.")


def _stop(proc: subprocess.Popen) -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)   # its own session, so this reaches the modules too
        except OSError:
            pass
    proc.wait()


# ---------------------------------------------------------------- guides

def guide(key: str) -> dict:
    """The installation guide, in the same shape and words as on the AutoChemy website."""
    try:
        with open(GUIDES_FILE, encoding="utf-8") as f:
            return json.load(f).get(key.lower()) or {}
    except (OSError, ValueError):
        return {}


def this_system() -> str:
    return "windows" if WINDOWS else "mac" if sys.platform == "darwin" else "linux"
