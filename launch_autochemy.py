#!/usr/bin/env python3
"""
Unified cross-platform launcher & bootstrapper for AutoChemy (Windows, macOS, Linux).

Strictly written using Python 3.6+ standard library syntax so that even an older
or minimal Python installation can execute this script to discover all Python /
Conda / Miniforge / Anaconda / Mamba / Jupyter / uv / pyenv environments,
install missing dependencies cleanly, or guide installation when no compatible
Python 3.10+ (with tkinter) is present.
"""

import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import webbrowser

CORE_MODULES = ("pandas", "numpy", "matplotlib", "PIL", "ase")
PYTHON_ORG_URL = "https://www.python.org/downloads/"
STABLE_VERSION_SCORE = {
    (3, 12): 50,
    (3, 11): 45,
    (3, 13): 40,
    (3, 10): 35,
    (3, 14): 30,
    (3, 15): 25,
}
CONDA_ENV_PRIORITY = ("autochemy", "jupyterlab", "jupyter", "chem", "chemistry", "ase", "base")


def _norm_os(os_name=None):
    if os_name:
        low = str(os_name).strip().lower()
        if low.startswith("win") or low == "nt":
            return "Windows"
        if low in ("darwin", "mac", "macos"):
            return "Darwin"
        if low.startswith("linux"):
            return "Linux"
        return str(os_name)
    sys_name = platform.system()
    if sys_name:
        return sys_name
    return "Windows" if os.name == "nt" else "Linux"


def _norm_path(path_str, os_name=None):
    if not path_str:
        return ""
    p = str(path_str).strip().strip('"').strip("'")
    if not p:
        return ""
    cur_os = _norm_os(os_name)
    if cur_os == "Windows":
        return os.path.normpath(p)
    try:
        return os.path.abspath(os.path.expanduser(p))
    except Exception:
        return p


def _path_key(path_str, os_name=None):
    cur_os = _norm_os(os_name)
    n = _norm_path(path_str, cur_os)
    if cur_os == "Windows":
        return n.lower()
    try:
        return os.path.realpath(n)
    except Exception:
        return n


def _user_data_dir(root_dir):
    d = os.path.join(root_dir, "AutoChemy_User_Data")
    if not os.path.isdir(d):
        try:
            os.makedirs(d)
        except OSError:
            pass
    return d


def _ready_cfg_path(root_dir, os_name=None):
    cur_os = _norm_os(os_name)
    return os.path.join(_user_data_dir(root_dir), ".autochemy_ready_" + cur_os)


def is_windows_store_stub(path):
    """Return True if path points to the Windows Store App Execution Alias stub."""
    if not path:
        return False
    norm = str(path).replace("/", "\\").lower()
    if "\\microsoft\\windowsapps\\" not in norm:
        return False
    base = norm.rsplit("\\", 1)[-1]
    if base.startswith("python") and base.endswith(".exe"):
        return True
    return False


def _is_conda_prefix(prefix, os_name=None):
    if not prefix or not os.path.isdir(prefix):
        return False
    if os.path.isdir(os.path.join(prefix, "conda-meta")):
        return True
    cur_os = _norm_os(os_name)
    if cur_os == "Windows" and os.path.isdir(os.path.join(prefix, "Library", "bin")):
        return True
    return False


def _infer_prefix(py_exe, os_name=None):
    cur_os = _norm_os(os_name)
    norm = _norm_path(py_exe, cur_os)
    parent = os.path.dirname(norm)
    parent_name = os.path.basename(parent).lower()
    if cur_os == "Windows":
        if parent_name in ("scripts", "bin"):
            return os.path.dirname(parent)
        return parent
    if parent_name == "bin":
        return os.path.dirname(parent)
    return parent


def build_env_for_python(py_exe, base_env=None, os_name=None):
    """Construct clean subprocess environment with Conda DLL/bin paths & no conflicting PYTHONHOME."""
    cur_os = _norm_os(os_name)
    env = dict(base_env if base_env is not None else os.environ)

    # Strip conflicting external Python / Tcl / Tk environment variables often set by third-party tools.
    env.pop("PYTHONHOME", None)
    if env.get("AUTOCHEMY_KEEP_PYTHONPATH") != "1":
        env.pop("PYTHONPATH", None)
    if env.get("AUTOCHEMY_KEEP_TCL_TK") != "1":
        env.pop("TCL_LIBRARY", None)
        env.pop("TK_LIBRARY", None)

    prefix = _infer_prefix(py_exe, cur_os)
    is_conda = _is_conda_prefix(prefix, cur_os)
    path_sep = ";" if cur_os == "Windows" else ":"
    existing_path = env.get("PATH", "")

    prepend_dirs = []
    if is_conda:
        env["CONDA_PREFIX"] = prefix
        if cur_os == "Windows":
            cand_dirs = [
                prefix,
                os.path.join(prefix, "Library", "mingw-w64", "bin"),
                os.path.join(prefix, "Library", "usr", "bin"),
                os.path.join(prefix, "Library", "bin"),
                os.path.join(prefix, "Scripts"),
                os.path.join(prefix, "bin"),
            ]
        else:
            cand_dirs = [os.path.join(prefix, "bin")]
        for d in cand_dirs:
            if os.path.isdir(d):
                prepend_dirs.append(d)
    else:
        parent = os.path.dirname(_norm_path(py_exe, cur_os))
        if parent and os.path.isdir(parent):
            prepend_dirs.append(parent)
        if cur_os == "Windows" and prefix:
            scripts_dir = os.path.join(prefix, "Scripts")
            if os.path.isdir(scripts_dir):
                prepend_dirs.append(scripts_dir)

    if prepend_dirs:
        old_parts = [p for p in existing_path.split(path_sep) if p] if existing_path else []
        seen = set()
        merged = []
        for p in prepend_dirs + old_parts:
            k = p.lower() if cur_os == "Windows" else p
            if k not in seen:
                seen.add(k)
                merged.append(p)
        env["PATH"] = path_sep.join(merged)

    if cur_os == "Linux" and not env.get("FONTCONFIG_PATH") and os.path.isfile("/etc/fonts/fonts.conf"):
        env["FONTCONFIG_PATH"] = "/etc/fonts"

    return env


def _conda_env_rank(env_path):
    name = os.path.basename(env_path.rstrip("/\\")).lower()
    for idx, pref in enumerate(CONDA_ENV_PRIORITY):
        if name == pref or pref in name:
            return idx
    return len(CONDA_ENV_PRIORITY) + 1


def _glob_sorted_desc(pattern):
    matches = glob.glob(pattern)
    return sorted(matches, reverse=True)


def _win_discover_registry_pythons():
    if os.name != "nt":
        return []
    found = []
    try:
        import winreg
    except ImportError:
        return found

    roots = [(winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")]
    subkeys = [
        r"SOFTWARE\Python\PythonCore",
        r"SOFTWARE\Python\ContinuumAnalytics",
        r"SOFTWARE\Wow6432Node\Python\PythonCore",
    ]
    flags = [winreg.KEY_READ]
    for extra in ("KEY_WOW64_64KEY", "KEY_WOW64_32KEY"):
        if hasattr(winreg, extra):
            flags.append(winreg.KEY_READ | getattr(winreg, extra))

    for hive, _hname in roots:
        for base_sub in subkeys:
            for access in flags:
                try:
                    k_root = winreg.OpenKey(hive, base_sub, 0, access)
                except OSError:
                    continue
                try:
                    i = 0
                    while True:
                        try:
                            ver_name = winreg.EnumKey(k_root, i)
                        except OSError:
                            break
                        i += 1
                        try:
                            k_ip = winreg.OpenKey(k_root, ver_name + r"\InstallPath", 0, access)
                        except OSError:
                            continue
                        try:
                            try:
                                exe_val, _ = winreg.QueryValueEx(k_ip, "ExecutablePath")
                                if exe_val and os.path.isfile(exe_val):
                                    found.append((exe_val, "winreg"))
                            except OSError:
                                pass
                            try:
                                dir_val, _ = winreg.QueryValueEx(k_ip, "")
                                if dir_val:
                                    cand = os.path.join(dir_val, "python.exe")
                                    if os.path.isfile(cand):
                                        found.append((cand, "winreg"))
                            except OSError:
                                pass
                        finally:
                            winreg.CloseKey(k_ip)
                finally:
                    winreg.CloseKey(k_root)
    return found


def _win_discover_py_launcher():
    if os.name != "nt":
        return []
    py_launcher = shutil.which("py")
    if not py_launcher:
        return []
    found = []
    try:
        kw = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(
            [py_launcher, "-0p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=6,
            **kw
        )
        if proc.returncode == 0 and proc.stdout:
            for line in proc.stdout.splitlines():
                m = re.search(r"([A-Za-z]:\\[^\r\n]+?python(?:\d+(?:\.\d+)?)?\.exe)", line, re.IGNORECASE)
                if m:
                    p = m.group(1).strip()
                    if os.path.isfile(p):
                        found.append((p, "py-0p"))
    except Exception:
        pass
    return found


def discover_all_pythons(root_dir, os_name=None, home_dir=None, env=None):
    """Discover all Python executables across venv, conda/miniforge, Jupyter, uv, pyenv, registry, and PATH."""
    cur_os = _norm_os(os_name)
    cur_env = dict(env if env is not None else os.environ)
    home = home_dir if home_dir else os.path.expanduser("~")
    user_data = os.path.join(root_dir, "AutoChemy_User_Data")

    raw_candidates = []

    def add(path_str, tag):
        if not path_str:
            return
        p = _norm_path(path_str, cur_os)
        if not p:
            return
        if cur_os == "Windows" and is_windows_store_stub(p):
            return
        if cur_os == "Windows":
            if os.path.isfile(p):
                raw_candidates.append((p, tag))
        else:
            if os.path.isfile(p) and os.access(p, os.X_OK):
                raw_candidates.append((p, tag))

    def add_conda_prefix(prefix, tag_prefix="conda"):
        if not prefix:
            return
        if cur_os == "Windows":
            add(os.path.join(prefix, "python.exe"), tag_prefix)
        else:
            add(os.path.join(prefix, "bin", "python"), tag_prefix)
            add(os.path.join(prefix, "bin", "python3"), tag_prefix)

    # 1) Saved ready config(s)
    cfg_files = [os.path.join(user_data, ".autochemy_ready_" + cur_os)]
    if cur_os == "Windows":
        cfg_files.append(os.path.join(user_data, ".autochemy_ready"))
    for cfg in cfg_files:
        if os.path.isfile(cfg):
            try:
                with open(cfg, "r", encoding="utf-8", errors="replace") as fh:
                    saved = fh.readline().strip()
                if saved:
                    add(saved, "saved")
            except Exception:
                pass

    # 2) Project .venv
    if cur_os == "Windows":
        add(os.path.join(root_dir, ".venv", "Scripts", "python.exe"), "project_venv")
    else:
        add(os.path.join(root_dir, ".venv", "bin", "python"), "project_venv")
        add(os.path.join(root_dir, ".venv", "bin", "python3"), "project_venv")

    # 3) Currently active VIRTUAL_ENV / CONDA_PREFIX / sys.executable
    if cur_env.get("VIRTUAL_ENV"):
        vroot = cur_env["VIRTUAL_ENV"]
        if cur_os == "Windows":
            add(os.path.join(vroot, "Scripts", "python.exe"), "active_venv")
        else:
            add(os.path.join(vroot, "bin", "python"), "active_venv")
            add(os.path.join(vroot, "bin", "python3"), "active_venv")
    if cur_env.get("CONDA_PREFIX"):
        add_conda_prefix(cur_env["CONDA_PREFIX"], "active_conda")
    if sys.executable:
        add(sys.executable, "current_python")

    # 4) Global Conda environments.txt (~/.conda/environments.txt)
    env_txt = os.path.join(home, ".conda", "environments.txt")
    conda_env_dirs = []
    if os.path.isfile(env_txt):
        try:
            with open(env_txt, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    ep = line.strip()
                    if ep:
                        conda_env_dirs.append(ep)
        except Exception:
            pass

    # Gather Conda / Miniforge / Mamba / Anaconda roots
    conda_roots = []
    if cur_os == "Windows":
        win_bases = [
            home,
            cur_env.get("LocalAppData", ""),
            cur_env.get("ProgramData", ""),
            "C:\\",
            "D:\\",
        ]
        conda_names = (
            "miniforge3", "Miniforge3",
            "mambaforge", "Mambaforge",
            "miniconda3", "Miniconda3",
            "anaconda3", "Anaconda3",
            "micromamba",
            os.path.join("Continuum", "anaconda3"),
            ".conda",
        )
        for wb in win_bases:
            if wb:
                for cn in conda_names:
                    conda_roots.append(os.path.join(wb, cn))
    else:
        unix_bases = [home, "/opt", "/usr/local"]
        if cur_os == "Darwin":
            unix_bases.extend([
                "/opt/homebrew/Caskroom/miniforge",
                "/opt/homebrew/Caskroom/miniconda",
                "/opt/homebrew/Caskroom/anaconda",
            ])
        conda_names = (
            "miniforge3", "mambaforge", "miniconda3", "anaconda3",
            "micromamba", "mamba", "conda", "base", ".conda",
        )
        for ub in unix_bases:
            for cn in conda_names:
                conda_roots.append(os.path.join(ub, cn))

    # Collect conda envs first (prioritize autochemy, jupyter*, chem*, etc.)
    for cr in conda_roots:
        envs_sub = os.path.join(cr, "envs")
        if os.path.isdir(envs_sub):
            try:
                for entry in os.listdir(envs_sub):
                    full_ep = os.path.join(envs_sub, entry)
                    if os.path.isdir(full_ep):
                        conda_env_dirs.append(full_ep)
            except OSError:
                pass

    conda_env_dirs.sort(key=_conda_env_rank)
    for ep in conda_env_dirs:
        ename = os.path.basename(ep.rstrip("/\\")).lower()
        tag = "conda_autochemy" if ename == "autochemy" else "conda_env"
        add_conda_prefix(ep, tag)

    # Conda base environments
    for cr in conda_roots:
        add_conda_prefix(cr, "conda_base")

    # 5) Jupyter / JupyterLab Desktop / Spyder bundled Python
    if cur_os == "Windows":
        appdata = cur_env.get("AppData", "")
        localappdata = cur_env.get("LocalAppData", "")
        for p in (
            os.path.join(appdata, "jupyterlab-desktop", "jlab_server", "python.exe") if appdata else "",
            os.path.join(localappdata, "Programs", "JupyterLab", "resources", "jlab_server", "python.exe") if localappdata else "",
            os.path.join(localappdata, "Programs", "Spyder", "Python", "python.exe") if localappdata else "",
            os.path.join(home, ".jupyter", "python.exe"),
        ):
            add(p, "jupyter")
    elif cur_os == "Darwin":
        for p in (
            os.path.join(home, "Library", "jupyterlab-desktop", "jlab_server", "bin", "python"),
            "/Applications/JupyterLab.app/Contents/Resources/jlab_server/bin/python",
            "/Applications/Spyder.app/Contents/MacOS/python",
        ):
            add(p, "jupyter")
    else:
        for p in (
            os.path.join(home, ".config", "jupyterlab-desktop", "jlab_server", "bin", "python"),
            os.path.join(home, ".local", "share", "jupyter", "runtime", "python"),
        ):
            add(p, "jupyter")

    # 6) OS-specific Python installations (Registry, py-0p, Install Manager, python.org, Homebrew, pyenv, uv, PATH)
    if cur_os == "Windows":
        for reg_exe, rtag in _win_discover_registry_pythons():
            add(reg_exe, rtag)
        for py_exe, ptag in _win_discover_py_launcher():
            add(py_exe, ptag)

        localappdata = cur_env.get("LocalAppData", "")
        appdata = cur_env.get("AppData", "")
        progfiles = cur_env.get("ProgramFiles", "")
        progfiles86 = cur_env.get("ProgramFiles(x86)", "")

        win_globs = []
        if localappdata:
            win_globs.extend([
                os.path.join(localappdata, "Python", "pythoncore-*", "python.exe"),
                os.path.join(localappdata, "Programs", "Python", "Python*", "python.exe"),
                os.path.join(localappdata, "uv", "python", "*", "python.exe"),
            ])
        if appdata:
            win_globs.append(os.path.join(appdata, "uv", "python", "*", "python.exe"))
        if progfiles:
            win_globs.append(os.path.join(progfiles, "Python*", "python.exe"))
        if progfiles86:
            win_globs.append(os.path.join(progfiles86, "Python*", "python.exe"))
        win_globs.extend([
            "C:\\Python*\\python.exe",
            os.path.join(home, ".pyenv", "pyenv-win", "versions", "*", "python.exe"),
            os.path.join(home, "scoop", "apps", "python*", "current", "python.exe"),
        ])
        for pat in win_globs:
            for m in _glob_sorted_desc(pat):
                add(m, "win_dir")

        # Explicit PATH scan (avoids WindowsApps alias)
        for pdir in cur_env.get("PATH", "").split(";"):
            pdir = pdir.strip().strip('"')
            if not pdir:
                continue
            for exe_name in ("python.exe", "python3.exe"):
                add(os.path.join(pdir, exe_name), "path")
    else:
        unix_globs = []
        if cur_os == "Darwin":
            unix_globs.extend([
                "/Library/Frameworks/Python.framework/Versions/*/bin/python3",
                "/opt/homebrew/opt/python@*/libexec/bin/python",
                "/opt/homebrew/bin/python3*",
                "/usr/local/opt/python@*/libexec/bin/python",
            ])
        unix_globs.extend([
            os.path.join(home, ".local", "share", "uv", "python", "*", "bin", "python3"),
            os.path.join(home, ".pyenv", "versions", "*", "bin", "python"),
        ])
        for pat in unix_globs:
            for m in _glob_sorted_desc(pat):
                add(m, "unix_dir")

        unix_dirs = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/home/linuxbrew/.linuxbrew/bin",
            os.path.join(home, ".pyenv", "shims"),
            os.path.join(home, ".local", "bin"),
            "/usr/bin",
            "/bin",
        ]
        path_val = cur_env.get("PATH", "")
        if path_val:
            for pdir in path_val.split(":"):
                if pdir and pdir not in unix_dirs:
                    unix_dirs.append(pdir)

        exe_names = (
            "python3.14", "python3.13", "python3.12", "python3.11", "python3.10",
            "python3", "python", "python3.9", "python3.8",
        )
        for d in unix_dirs:
            if not os.path.isdir(d):
                continue
            for name in exe_names:
                add(os.path.join(d, name), "unix_bin")

    # Deduplicate while preserving discovery order (resolving symlinks when safe)
    deduped = []
    seen_keys = set()
    for path_str, tag in raw_candidates:
        key = _path_key(path_str, cur_os)
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append((path_str, tag))
    return deduped


_PROBE_CODE = (
    "import importlib.util as iu, json, os, sys; "
    "ver = list(sys.version_info[:3]); "
    "ok_ver = tuple(ver[:2]) >= (3, 10); "
    "has_tk = False; has_xft = True; "
    "\ntry:\n"
    " import tkinter as tk\n"
    " has_tk = True\n"
    " if sys.platform.startswith('linux') and (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):\n"
    "  r = tk.Tk(); r.withdraw()\n"
    "  fs = str(r.tk.call('::tk::pkgconfig', 'get', 'fontsystem') or '').lower()\n"
    "  r.destroy()\n"
    "  if fs in ('no-xft', 'x11', 'none', ''): has_xft = False\n"
    "except Exception:\n"
    " has_tk = False\n"
    "missing = []\n"
    "for m in ('pandas', 'numpy', 'matplotlib', 'PIL', 'ase'):\n"
    " if iu.find_spec(m) is None:\n  missing.append(m)\n  continue\n"
    " try:\n  __import__(m)\n except Exception:\n  missing.append(m)\n"
    "has_pip = iu.find_spec('pip') is not None\n"
    "has_venv = iu.find_spec('venv') is not None\n"
    "is_venv = (sys.prefix != sys.base_prefix)\n"
    "is_conda = bool(os.environ.get('CONDA_PREFIX')) or os.path.isdir(os.path.join(sys.prefix, 'conda-meta'))\n"
    "writable_site = False\n"
    "for sp in sys.path:\n"
    " if sp and ('site-packages' in sp or 'dist-packages' in sp) and os.path.isdir(sp):\n"
    "  writable_site = os.access(sp, os.W_OK)\n"
    "  if writable_site: break\n"
    "print(json.dumps({"
    "'ver': ver, 'ok_ver': ok_ver, 'has_tk': has_tk, 'has_xft': has_xft, "
    "'missing_core': missing, 'has_all_core': (len(missing) == 0), "
    "'has_pip': has_pip, 'has_venv': has_venv, 'is_venv': is_venv, 'is_conda': is_conda, "
    "'writable_site': writable_site, 'real_exe': sys.executable"
    "}))"
)

_FAST_PROBE_CODE = (
    "import importlib.util as iu, json, os, sys; "
    "ver = list(sys.version_info[:3]); "
    "ok_ver = tuple(ver[:2]) >= (3, 10); "
    "has_tk = iu.find_spec('tkinter') is not None; "
    "has_xft = True; "
    "\nmissing = [m for m in ('pandas', 'numpy', 'matplotlib', 'PIL', 'ase') if iu.find_spec(m) is None]\n"
    "has_pip = iu.find_spec('pip') is not None\n"
    "has_venv = iu.find_spec('venv') is not None\n"
    "is_venv = (sys.prefix != sys.base_prefix)\n"
    "is_conda = bool(os.environ.get('CONDA_PREFIX')) or os.path.isdir(os.path.join(sys.prefix, 'conda-meta'))\n"
    "writable_site = False\n"
    "for sp in sys.path:\n"
    " if sp and ('site-packages' in sp or 'dist-packages' in sp) and os.path.isdir(sp):\n"
    "  writable_site = os.access(sp, os.W_OK)\n"
    "  if writable_site: break\n"
    "print(json.dumps({"
    "'ver': ver, 'ok_ver': ok_ver, 'has_tk': has_tk, 'has_xft': has_xft, "
    "'missing_core': missing, 'has_all_core': (len(missing) == 0), "
    "'has_pip': has_pip, 'has_venv': has_venv, 'is_venv': is_venv, 'is_conda': is_conda, "
    "'writable_site': writable_site, 'real_exe': sys.executable, 'fast_fallback': True"
    "}))"
)


def _run_probe_code(py_exe, code, env, cur_os, timeout_sec, tag=""):
    kw = {}
    if cur_os == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run(
        [py_exe, "-c", code],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        timeout=timeout_sec,
        **kw
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if not lines:
        return None
    data = json.loads(lines[-1])
    data["exe"] = py_exe
    data["tag"] = tag
    return data


def probe_python(py_exe, os_name=None, tag=""):
    """Probe a single Python executable for version, Tk/Xft, core modules, pip/venv, and env type."""
    cur_os = _norm_os(os_name)
    env = build_env_for_python(py_exe, os_name=cur_os)
    env["MPLBACKEND"] = "Agg"
    full_timeout = 35 if cur_os == "Windows" else 20
    try:
        return _run_probe_code(py_exe, _PROBE_CODE, env, cur_os, full_timeout, tag=tag)
    except subprocess.TimeoutExpired:
        # On Windows first run (Defender scan / matplotlib font cache), fall back to fast find_spec probe.
        try:
            return _run_probe_code(py_exe, _FAST_PROBE_CODE, env, cur_os, 10, tag=tag)
        except Exception:
            return None
    except Exception:
        return None


def _score_probe(probe, ready_tier=True):
    ver = tuple(probe.get("ver", [0, 0])[:2])
    tag = probe.get("tag", "")
    exe_low = str(probe.get("exe", "")).lower()

    score = 0
    if tag == "saved":
        score += 400
    elif tag == "project_venv" or (".venv" in exe_low):
        score += 380
    elif tag == "conda_autochemy" or os.path.basename(os.path.dirname(os.path.dirname(exe_low))) == "autochemy":
        score += 340
    elif probe.get("is_conda") or tag in ("conda_env", "conda_base", "jupyter"):
        score += 220
    elif probe.get("is_venv"):
        score += 210
    else:
        score += 150

    score += STABLE_VERSION_SCORE.get(ver, 15)
    if ready_tier:
        if probe.get("has_all_core"):
            score += 500
    else:
        if probe.get("writable_site"):
            score += 40
        if probe.get("has_pip"):
            score += 25
        if probe.get("has_venv"):
            score += 15
    return score


def select_best_candidate(probes):
    """
    Pick the highest-ranked Python from probe results.

    Returns (selected_probe, mode, diagnostics) where mode is:
      - "ready": ok_ver + has_tk + has_xft + has_all_core
      - "needs_deps": ok_ver + has_tk + has_xft (missing some core modules)
      - "missing_python": no compatible Python >=3.10 with working Tk/Xft found
    """
    tier1 = []
    tier2 = []
    diag = {
        "no_xft_candidate": None,
        "no_tk_candidate": None,
        "any_tk_helper": None,
        "oldest_found": None,
    }

    for p in probes:
        if not p:
            continue
        ver = tuple(p.get("ver", [0, 0])[:2])
        ok_ver = bool(p.get("ok_ver"))
        has_tk = bool(p.get("has_tk"))
        has_xft = bool(p.get("has_xft", True))

        if ok_ver and has_tk and has_xft:
            if p.get("has_all_core"):
                tier1.append(p)
            else:
                tier2.append(p)
        else:
            if ok_ver and has_tk and not has_xft and diag["no_xft_candidate"] is None:
                diag["no_xft_candidate"] = p
            if ok_ver and not has_tk and diag["no_tk_candidate"] is None:
                diag["no_tk_candidate"] = p
            if ver >= (3, 6) and has_tk and has_xft and diag["any_tk_helper"] is None:
                diag["any_tk_helper"] = p
            if diag["oldest_found"] is None:
                diag["oldest_found"] = p

    if tier1:
        tier1.sort(key=lambda pr: _score_probe(pr, ready_tier=True), reverse=True)
        return tier1[0], "ready", diag
    if tier2:
        tier2.sort(key=lambda pr: _score_probe(pr, ready_tier=False), reverse=True)
        return tier2[0], "needs_deps", diag
    return None, "missing_python", diag


def _can_use_tk():
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def _ask_yes_no(title, message, no_gui=False, os_name=None):
    if no_gui:
        return True
    cur_os = _norm_os(os_name)
    if _can_use_tk():
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            try:
                r.attributes("-topmost", True)
            except Exception:
                pass
            ans = messagebox.askyesno(title, message, parent=r)
            r.destroy()
            return bool(ans)
        except Exception:
            pass

    if cur_os == "Windows":
        try:
            ps_msg = message.replace("'", "''")
            ps_title = title.replace("'", "''")
            cmd = [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$r = [System.Windows.Forms.MessageBox]::Show('%s', '%s', 'YesNo', 'Question'); "
                "if ($r -eq 'Yes') { exit 0 } else { exit 1 }" % (ps_msg, ps_title)
            ]
            return subprocess.call(cmd) == 0
        except Exception:
            pass
    elif cur_os == "Darwin" and shutil.which("osascript"):
        try:
            rc = subprocess.call([
                "osascript",
                "-e", "on run argv",
                "-e", 'display dialog (item 1 of argv) with title (item 2 of argv) buttons {"Cancel", "Install"} default button "Install"',
                "-e", "end run",
                message, title,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return rc == 0
        except Exception:
            pass
    elif shutil.which("zenity"):
        return subprocess.call(["zenity", "--question", "--title=" + title, "--text=" + message],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    elif shutil.which("kdialog"):
        return subprocess.call(["kdialog", "--yesno", message, "--title", title],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0

    if sys.stdin and sys.stdin.isatty():
        try:
            ans = input("\n%s\nInstall missing packages now? [Y/n] " % message).strip().lower()
            return ans in ("", "y", "yes")
        except Exception:
            return False
    return True


def _show_error(title, message, no_gui=False, os_name=None):
    sys.stderr.write("\n[%s] %s\n" % (title, message))
    if no_gui:
        return
    cur_os = _norm_os(os_name)
    if _can_use_tk():
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            try:
                r.attributes("-topmost", True)
            except Exception:
                pass
            messagebox.showerror(title, message, parent=r)
            r.destroy()
            return
        except Exception:
            pass

    if cur_os == "Windows":
        try:
            ps_msg = message.replace("'", "''")
            ps_title = title.replace("'", "''")
            subprocess.call([
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "Add-Type -AssemblyName System.Windows.Forms; "
                "[void][System.Windows.Forms.MessageBox]::Show('%s', '%s', 'OK', 'Error')" % (ps_msg, ps_title)
            ])
            return
        except Exception:
            pass
    elif cur_os == "Darwin" and shutil.which("osascript"):
        try:
            subprocess.call([
                "osascript", "-e", "on run argv",
                "-e", "display alert (item 2 of argv) message (item 1 of argv) as critical",
                "-e", "end run", message, title,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass
    elif shutil.which("zenity"):
        subprocess.call(["zenity", "--error", "--title=" + title, "--text=" + message],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif shutil.which("kdialog"):
        subprocess.call(["kdialog", "--error", message, "--title", title],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _create_or_reuse_venv(py_exe, root_dir, os_name=None):
    cur_os = _norm_os(os_name)
    venv_dir = os.path.join(root_dir, ".venv")
    if cur_os == "Windows":
        venv_py = os.path.join(venv_dir, "Scripts", "python.exe")
    else:
        venv_py = os.path.join(venv_dir, "bin", "python")

    if os.path.isfile(venv_py):
        pr = probe_python(venv_py, os_name=cur_os, tag="project_venv")
        if pr and pr.get("ok_ver") and pr.get("has_tk") and pr.get("has_xft", True):
            return venv_py

    # If a partial broken .venv exists, do not delete blindly unless Python missing
    if os.path.isdir(venv_dir) and not os.path.isfile(venv_py):
        try:
            shutil.rmtree(venv_dir)
        except Exception:
            pass

    print("Creating isolated environment in %s..." % venv_dir)
    env = build_env_for_python(py_exe, os_name=cur_os)
    try:
        rc = subprocess.call([py_exe, "-m", "venv", venv_dir], env=env)
    except Exception:
        rc = 1
    if rc == 0 and os.path.isfile(venv_py):
        pr = probe_python(venv_py, os_name=cur_os, tag="project_venv")
        if pr and pr.get("ok_ver") and pr.get("has_tk") and pr.get("has_xft", True):
            return venv_py
    return py_exe


def ensure_dependencies(py_probe, root_dir, no_gui=False, os_name=None):
    """Ensure all core libraries are installed for selected Python; returns verified py_exe or None."""
    cur_os = _norm_os(os_name)
    py_exe = py_probe["exe"]
    missing = py_probe.get("missing_core", [])
    if not missing:
        return py_exe

    ver_str = ".".join(str(x) for x in py_probe.get("ver", [3, 10])[:2])
    msg = (
        "AutoChemy found Python %s (%s),\n"
        "but these required libraries are missing:\n  %s\n\n"
        "Install them automatically now? (requires internet)"
    ) % (ver_str, py_exe, ", ".join(missing))

    if not _ask_yes_no("AutoChemy Setup", msg, no_gui=no_gui, os_name=cur_os):
        return None

    target_py = py_exe
    in_env = bool(py_probe.get("is_venv") or py_probe.get("is_conda"))
    if not in_env:
        target_py = _create_or_reuse_venv(py_exe, root_dir, os_name=cur_os)
        reprobe = probe_python(target_py, os_name=cur_os)
        if reprobe and reprobe.get("has_all_core"):
            return target_py

    req_file = os.path.join(root_dir, "requirements.txt")
    install_script = os.path.join(root_dir, "install_deps.py")
    env = build_env_for_python(target_py, os_name=cur_os)

    rc = 1
    if os.path.isfile(install_script):
        cmd = [target_py, install_script, req_file]
        if no_gui:
            cmd.append("--no-gui")
        rc = subprocess.call(cmd, cwd=root_dir, env=env)
    else:
        rc = subprocess.call(
            [target_py, "-m", "pip", "install", "--prefer-binary", "-r", req_file],
            cwd=root_dir, env=env
        )

    after = probe_python(target_py, os_name=cur_os)
    if after and after.get("has_all_core"):
        return target_py

    # Secondary safety fallback: direct --prefer-binary pip install (+ --user if outside venv)
    pip_args = [target_py, "-m", "pip", "install", "--prefer-binary", "-r", req_file]
    subprocess.call(pip_args, cwd=root_dir, env=env)
    after = probe_python(target_py, os_name=cur_os)
    if after and after.get("has_all_core"):
        return target_py

    if after and not after.get("is_venv") and not after.get("is_conda"):
        subprocess.call(
            [target_py, "-m", "pip", "install", "--user", "--prefer-binary", "-r", req_file],
            cwd=root_dir, env=env
        )
        after = probe_python(target_py, os_name=cur_os)
        if after and after.get("has_all_core"):
            return target_py

    still_missing = after.get("missing_core", list(CORE_MODULES)) if after else list(CORE_MODULES)
    log_path = os.path.join(_user_data_dir(root_dir), "autochemy_setup.log")
    _show_error(
        "AutoChemy Setup Failed",
        "Libraries are still missing after installation: %s\n\n"
        "Selected Python: %s (pip exit=%s)\n"
        "Check setup log:\n%s\n\n"
        "Manual command:\n\"%s\" -m pip install -r \"%s\"" % (
            ", ".join(still_missing), target_py, rc, log_path, target_py, req_file
        ),
        no_gui=no_gui,
        os_name=cur_os,
    )
    return None


def _try_repair_conda_xft(no_xft_probe, root_dir, no_gui=False):
    py_exe = no_xft_probe["exe"]
    prefix = _infer_prefix(py_exe, "Linux")
    if not os.path.isdir(os.path.join(prefix, "conda-meta")):
        return False
    conda_bin = None
    for cand in (
        shutil.which("conda"),
        os.path.join(os.path.dirname(os.path.dirname(prefix)), "bin", "conda"),
        os.path.expanduser("~/miniforge3/bin/conda"),
        os.path.expanduser("~/miniconda3/bin/conda"),
        os.path.expanduser("~/anaconda3/bin/conda"),
        "/opt/conda/bin/conda",
    ):
        if cand and os.path.isfile(cand):
            conda_bin = cand
            break
    if not conda_bin:
        return False

    msg = (
        "Detected Python (%s) uses legacy X11 bitmap fonts (no Xft antialiasing),\n"
        "which causes pixelated text and broken symbols.\n\n"
        "Upgrade this conda environment to Xft-enabled Tk (tk=*=xft_*) now?"
    ) % py_exe
    if not _ask_yes_no("AutoChemy - Fix Linux Font Rendering", msg, no_gui=no_gui, os_name="Linux"):
        return False

    rc = subprocess.call([
        conda_bin, "install", "-p", prefix, "--override-channels", "-c", "conda-forge", "tk=*=xft_*", "-y"
    ])
    if rc == 0:
        reprobe = probe_python(py_exe, os_name="Linux")
        return bool(reprobe and reprobe.get("has_xft"))
    return False


def _manual_python_instructions(diagnostics, os_name=None):
    cur_os = _norm_os(os_name)
    no_tk = diagnostics.get("no_tk_candidate")
    oldest = diagnostics.get("oldest_found")
    if no_tk:
        reason = "Found Python (%s), but its 'tkinter' GUI module is missing." % no_tk["exe"]
    elif oldest:
        v = ".".join(str(x) for x in oldest.get("ver", [0, 0])[:2])
        reason = "Found Python %s (%s), which is older than Python 3.10." % (v, oldest["exe"])
    else:
        reason = "No compatible Python 3.10+ (with tkinter) was found."

    if cur_os == "Windows":
        cmd = "winget install -e --id Python.Python.3.12\nOr download from: " + PYTHON_ORG_URL + " (check 'Add python.exe to PATH')"
    elif cur_os == "Darwin":
        cmd = "brew install python@3.12 python-tk@3.12\nOr download from: " + PYTHON_ORG_URL
    else:
        cmd = (
            "Ubuntu/Debian: sudo apt update && sudo apt install -y python3 python3-tk python3-venv python3-pip\n"
            "Fedora/RHEL:   sudo dnf install -y python3 python3-tkinter python3-pip\n"
            "Arch/Manjaro:  sudo pacman -S --needed python tk python-pip\n"
            "Or install Miniforge (no sudo): https://github.com/conda-forge/miniforge"
        )
    return reason, reason + "\n\nRecommended fix:\n" + cmd


def handle_missing_compatible_python(diagnostics, root_dir, no_gui=False, os_name=None):
    """Repair or install a compatible Python 3.10+ with Tk, then return a verified probe dict or None."""
    cur_os = _norm_os(os_name)
    if cur_os == "Linux" and diagnostics.get("no_xft_candidate"):
        if _try_repair_conda_xft(diagnostics["no_xft_candidate"], root_dir, no_gui=no_gui):
            return probe_python(diagnostics["no_xft_candidate"]["exe"], os_name="Linux")

    reason, full_msg = _manual_python_instructions(diagnostics, os_name=cur_os)

    helper_script = os.path.join(root_dir, "setup_env_helper.py")
    tk_helper = diagnostics.get("any_tk_helper")
    if tk_helper and os.path.isfile(helper_script) and not no_gui:
        out_file = os.path.join(_user_data_dir(root_dir), ".helper_python_%d.txt" % os.getpid())
        try:
            if os.path.isfile(out_file):
                os.remove(out_file)
        except OSError:
            pass
        rc = subprocess.call(
            [tk_helper["exe"], helper_script, reason, out_file],
            cwd=root_dir,
            env=build_env_for_python(tk_helper["exe"], os_name=cur_os),
        )
        new_py = ""
        if os.path.isfile(out_file):
            try:
                with open(out_file, "r", encoding="utf-8", errors="replace") as fh:
                    new_py = fh.readline().strip()
            finally:
                try:
                    os.remove(out_file)
                except OSError:
                    pass
        if rc == 0 and new_py and os.path.isfile(new_py):
            pr = probe_python(new_py, os_name=cur_os)
            if pr and pr.get("ok_ver") and pr.get("has_tk"):
                return pr
        return None

    # No tkinter helper available (e.g., Python installed without tkinter):
    # hand off to the 1-click OS setup wizard (Miniforge / official Python 3.12 / apt/brew/web).
    if not no_gui:
        if cur_os == "Windows":
            ps1 = os.path.join(root_dir, "launch_windows.ps1")
            if os.path.isfile(ps1):
                ps_exe = shutil.which("powershell") or os.path.join(
                    os.environ.get("SystemRoot", r"C:\Windows"),
                    "System32", "WindowsPowerShell", "v1.0", "powershell.exe"
                )
                rc = subprocess.call(
                    [ps_exe, "-STA", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1,
                     "-Root", root_dir.rstrip("\\/"), "-ForceSetup", "-Reason", reason],
                    cwd=root_dir,
                )
                if rc == 130:
                    return "cancelled"
                return "launched" if rc == 0 else None
        else:
            sh_script = os.path.join(root_dir, "Start_AutoChemy.sh")
            if os.path.isfile(sh_script):
                rc = subprocess.call(
                    ["/bin/sh", sh_script, "--force-setup", reason],
                    cwd=root_dir,
                )
                return "launched" if rc == 0 else None

        if _ask_yes_no(
            "AutoChemy - Python Setup Required",
            full_msg + "\n\nOpen " + PYTHON_ORG_URL + " in your browser now?",
            no_gui=no_gui,
            os_name=cur_os,
        ):
            try:
                webbrowser.open(PYTHON_ORG_URL)
            except Exception:
                pass
        return None

    _show_error("AutoChemy - Python Setup Required", full_msg, no_gui=no_gui, os_name=cur_os)
    return None


def launch_app(py_exe, root_dir, no_gui=False, os_name=None, app_script=None):
    """Save validated interpreter, launch autochemy.py detached with logging, and guard 2.5s for startup crashes."""
    cur_os = _norm_os(os_name)
    user_data = _user_data_dir(root_dir)
    cfg_path = _ready_cfg_path(root_dir, cur_os)
    log_path = os.path.join(user_data, "autochemy_launch.log")
    script_path = app_script if app_script else os.path.join(root_dir, "autochemy.py")

    # Atomically persist working Python path
    tmp_cfg = cfg_path + ".tmp.%d" % os.getpid()
    try:
        with open(tmp_cfg, "w", encoding="utf-8") as fh:
            fh.write(py_exe + "\n")
        os.replace(tmp_cfg, cfg_path)
    except Exception:
        try:
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write(py_exe + "\n")
        except Exception:
            pass

    if cur_os == "Linux" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        _show_error(
            "AutoChemy - Display Missing",
            "No graphical display found (DISPLAY and WAYLAND_DISPLAY are unset).\n"
            "If connecting over SSH, reconnect with X11 forwarding (ssh -X).",
            no_gui=no_gui,
            os_name=cur_os,
        )
        return 1

    env = build_env_for_python(py_exe, os_name=cur_os)
    log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
    log_fh.write("=== AutoChemy Launch ===\n")
    log_fh.write("Timestamp: %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
    log_fh.write("OS:        %s\n" % cur_os)
    log_fh.write("Python:    %s\n" % py_exe)
    log_fh.write("Script:    %s\n" % script_path)
    log_fh.write("========================\n")
    log_fh.flush()

    popen_kw = {
        "cwd": root_dir,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": log_fh,
        "stderr": subprocess.STDOUT,
    }
    if cur_os == "Windows":
        cflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if cflags:
            popen_kw["creationflags"] = cflags
    else:
        popen_kw["start_new_session"] = True

    try:
        proc = subprocess.Popen([py_exe, script_path], **popen_kw)
    except Exception as exc:
        log_fh.write("FAILED TO SPAWN: %s\n" % exc)
        log_fh.close()
        _show_error(
            "AutoChemy Failed to Start",
            "Could not execute:\n%s %s\n\nError: %s" % (py_exe, script_path, exc),
            no_gui=no_gui,
            os_name=cur_os,
        )
        return 1

    # Crash guard: watch first 2.5 seconds for immediate startup failures
    deadline = time.time() + 2.5
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            log_fh.close()
            if rc == 0:
                return 0
            tail = ""
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as rf:
                    lines = rf.read().splitlines()
                tail = "\n".join(lines[-30:])
            except Exception:
                pass

            if "ModuleNotFoundError" in tail or "ImportError" in tail or "DLL load failed" in tail:
                try:
                    if os.path.isfile(cfg_path):
                        os.remove(cfg_path)
                except OSError:
                    pass

            _show_error(
                "AutoChemy Crashed on Startup",
                "AutoChemy exited immediately (exit code %s).\nSee log: %s\n\n%s" % (rc, log_path, tail),
                no_gui=no_gui,
                os_name=cur_os,
            )
            return rc
        time.sleep(0.2)

    try:
        log_fh.close()
    except Exception:
        pass
    print("AutoChemy launched (PID %s) using %s" % (proc.pid, py_exe))
    return 0


def _write_launcher_log(root_dir, cur_os, candidates, probes, selected, mode, note=""):
    log_path = os.path.join(_user_data_dir(root_dir), "autochemy_launcher.log")
    try:
        with open(log_path, "w", encoding="utf-8", errors="replace") as fh:
            fh.write("=== AutoChemy Launcher Discovery ===\n")
            fh.write("Timestamp: %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            fh.write("OS:        %s\n" % cur_os)
            fh.write("Root:      %s\n" % root_dir)
            fh.write("Bootstrap: %s\n" % sys.executable)
            fh.write("Candidates discovered: %d\n" % len(candidates))
            for cand_exe, tag in candidates:
                fh.write("  cand [%s] %s\n" % (tag, cand_exe))
            fh.write("Valid probes: %d\n" % len(probes))
            for pr in probes:
                v = ".".join(str(x) for x in pr.get("ver", [0, 0, 0]))
                miss = pr.get("missing_core", [])
                fb = " fast_fallback=True" if pr.get("fast_fallback") else ""
                fh.write("  probe [%s] %s | Python %s | tk=%s xft=%s | missing=%s%s\n" % (
                    pr.get("tag", "?"), pr["exe"], v, pr.get("has_tk"), pr.get("has_xft"),
                    ",".join(miss) if miss else "none", fb
                ))
            fh.write("Selected (%s): %s\n" % (mode, selected["exe"] if selected else "none"))
            if note:
                fh.write("Note: %s\n" % note)
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="AutoChemy unified cross-platform launcher")
    parser.add_argument("--dry-run", action="store_true", help="Scan and report selected interpreter without launching")
    parser.add_argument("--no-gui", action="store_true", help="Disable GUI popups and prompts")
    parser.add_argument("--recheck", action="store_true", help="Ignore saved ready cache and rescan all Pythons")
    args, _unknown = parser.parse_known_args(argv)

    root_dir = os.path.dirname(os.path.abspath(__file__))
    cur_os = _norm_os()
    cfg_path = _ready_cfg_path(root_dir, cur_os)

    if args.recheck and os.path.isfile(cfg_path):
        try:
            os.remove(cfg_path)
        except OSError:
            pass

    # Fast-path: check saved interpreter first for instant launch when valid
    if not args.recheck and not args.dry_run and os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8", errors="replace") as fh:
                saved = fh.readline().strip()
        except Exception:
            saved = ""
        if saved and os.path.isfile(saved):
            pr = probe_python(saved, os_name=cur_os, tag="saved")
            if pr and pr.get("ok_ver") and pr.get("has_tk") and pr.get("has_xft", True) and pr.get("has_all_core"):
                _write_launcher_log(root_dir, cur_os, [(saved, "saved")], [pr], pr, "ready", note="fast-path")
                return launch_app(saved, root_dir, no_gui=args.no_gui, os_name=cur_os)

    candidates = discover_all_pythons(root_dir, os_name=cur_os)
    probes = []
    for cand_exe, tag in candidates:
        pr = probe_python(cand_exe, os_name=cur_os, tag=tag)
        if pr:
            probes.append(pr)

    selected, mode, diagnostics = select_best_candidate(probes)
    _write_launcher_log(root_dir, cur_os, candidates, probes, selected, mode)

    if args.dry_run:
        print("OS: %s" % cur_os)
        print("Discovered %d candidate paths, %d valid probes:" % (len(candidates), len(probes)))
        for pr in probes:
            v = ".".join(str(x) for x in pr.get("ver", [0, 0, 0]))
            miss = pr.get("missing_core", [])
            print("  - [%s] %s | Python %s | tk=%s xft=%s | missing=%s" % (
                pr.get("tag", "?"), pr["exe"], v, pr.get("has_tk"), pr.get("has_xft"),
                ",".join(miss) if miss else "none"
            ))
        if selected:
            print("Selected (%s): %s" % (mode, selected["exe"]))
        else:
            print("Selected (missing_python): none")
        return 0

    if mode == "missing_python":
        repaired = handle_missing_compatible_python(diagnostics, root_dir, no_gui=args.no_gui, os_name=cur_os)
        if repaired == "launched":
            return 0
        if repaired == "cancelled":
            return 130
        if not repaired:
            return 2 if args.no_gui else 1
        selected = repaired
        mode = "ready" if selected.get("has_all_core") else "needs_deps"

    final_py = selected["exe"]
    if mode == "needs_deps":
        final_py = ensure_dependencies(selected, root_dir, no_gui=args.no_gui, os_name=cur_os)
        if not final_py:
            return 2 if args.no_gui else 130

    return launch_app(final_py, root_dir, no_gui=args.no_gui, os_name=cur_os)


if __name__ == "__main__":
    sys.exit(main())
