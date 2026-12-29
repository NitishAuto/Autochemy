"""
Writes orbital cube files with ORCA's orca_plot.

The numbers in the menu of orca_plot differ between ORCA versions ("Generate the plot" is 10 in 5.0,
11 in 6.0 and 12 in 7.0). So the menu is read first, and the keys follow from it. A wrong key can make
orca_plot repeat its menu for ever, so the time and the size of its output are limited.

Needs only Python 3.6. The bundles for a cluster contain a copy of this file, which is used like this:
    python3 orca_plot_run.py <orca_plot> <file.gbw> <grid> <0=alpha,1=beta> <orbital> [<orbital> ...]
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import time

MAX_OUTPUT = 50 * 1024 * 1024
_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


class PlotError(RuntimeError):
    pass


def parse_menu(text):
    """The numbers of the menu points that are needed, or None if the menu is not complete."""
    def number(words):
        m = re.search(r"^\s*(\d+)\s+-\s+" + words, text, re.M | re.I)
        return m.group(1) if m else None
    keys = {"type": number("Enter type of plot"), "orbital": number("Enter no of orbital"),
            "operator": number("Enter operator of orbital"), "grid": number("Enter number of grid"),
            "format": number("Select output file format"), "plot": number("Generate the plot"),
            "exit": number("exit this program")}
    return keys if all(keys.values()) else None


def read_menu(exe, name, folder, timeout=60):
    """Start orca_plot once and stop it as soon as it has shown its menu."""
    proc = subprocess.Popen([exe, name, "-i"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=_FLAGS)
    alarm = threading.Timer(timeout, proc.kill)
    alarm.start()
    text = ""
    try:
        try:
            # One empty line: some versions show the menu only when their input has arrived.
            proc.stdin.write(b"\n")
            proc.stdin.close()
        except OSError:
            pass
        for line in iter(proc.stdout.readline, b""):
            text += line.decode("utf-8", "replace")
            if "exit this program" in line.decode("utf-8", "replace").lower() or len(text) > 200000:
                break
    finally:
        alarm.cancel()
        proc.kill()
        proc.stdout.close()
        proc.wait()
    menu = parse_menu(text)
    if not menu:
        last = "\n".join(x for x in text.splitlines() if x.strip())[-500:]
        raise PlotError("orca_plot did not show its usual menu for %s.\n%s" % (name, last or "It wrote nothing."))
    return menu


def keystrokes(menu, orbitals, grid, operator):
    # Type 1 is a molecular orbital. Format 7 is a Gaussian cube file in ORCA 5, 6 and 7.
    keys = [menu["type"], "1", menu["operator"], str(operator), menu["grid"], str(grid), menu["format"], "7"]
    for n in orbitals:
        keys += [menu["orbital"], str(n), menu["plot"]]
    return "\n".join(keys + [menu["exit"]]) + "\n"


def copy_with_densities(source, target):
    """Copy an orbital file. ORCA 6 and 7 also need the .densitiesinfo file next to it."""
    if os.path.abspath(source) != os.path.abspath(target):
        shutil.copy2(source, target)
    copy_densities_as(source, target)


def copy_densities_as(source, target):
    info = os.path.splitext(source)[0] + ".densitiesinfo"
    wanted = os.path.splitext(target)[0] + ".densitiesinfo"
    if os.path.isfile(info) and os.path.abspath(info) != os.path.abspath(wanted):
        shutil.copy2(info, wanted)


def write_cubes(exe, name, folder, orbitals, grid=80, operator=0, timeout=None, log_name="plot.out"):
    """Write one cube file per orbital into the folder. Returns {orbital number: path}."""
    timeout = timeout or 120 + 120 * len(orbitals)
    keys = keystrokes(read_menu(exe, name, folder), orbitals, grid, operator)

    def cubes():
        return {f: os.stat(os.path.join(folder, f)).st_mtime_ns for f in os.listdir(folder)
                if f.lower().endswith(".cube")}
    before, log_path, problem = cubes(), os.path.join(folder, log_name), ""
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([exe, name, "-i"], cwd=folder, stdin=subprocess.PIPE, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=_FLAGS)
        try:
            try:
                proc.stdin.write(keys.encode("ascii"))
                proc.stdin.close()
            except OSError:
                pass
            end = time.time() + timeout
            while proc.poll() is None:
                if time.time() > end:
                    problem = "orca_plot did not finish within %d seconds." % timeout
                elif os.path.getsize(log_path) > MAX_OUTPUT:
                    problem = "orca_plot repeated its menu without end."
                if problem:
                    break
                time.sleep(0.1)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    if problem:     # keep the start of the log, which shows the reason
        with open(log_path, "r+b") as log:
            log.truncate(min(os.path.getsize(log_path), 200000))
    letter = "b" if int(operator) == 1 else "a"
    new = {f for f, t in cubes().items() if before.get(f) != t}
    found = {}
    for n in orbitals:
        for f in sorted(new):
            if re.search(r"\.mo%d%s?\.cube$" % (int(n), letter), f, re.I):
                found[n] = os.path.join(folder, f)
    if not found:
        with open(log_path, "rb") as log:
            text = log.read().decode("utf-8", "replace")[-500:].strip()
        raise PlotError("%s\n%s" % (problem or "orca_plot wrote no cube file (exit code %s)." % proc.returncode, text))
    return found


def main(argv):
    if len(argv) < 5:
        print(__doc__)
        return 2
    exe, path, grid, operator = argv[:4]
    folder, name = os.path.split(os.path.abspath(path))
    try:
        found = write_cubes(shutil.which(exe) or exe, name, folder, [int(n) for n in argv[4:]], int(grid), int(operator))
    except (PlotError, OSError) as exc:
        print("ERROR: %s" % exc)
        return 1
    for n in sorted(found):
        print("orbital %d: %s" % (n, os.path.basename(found[n])))
    missing = [n for n in argv[4:] if int(n) not in found]
    if missing:
        print("No cube file for orbital " + ", ".join(missing))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
