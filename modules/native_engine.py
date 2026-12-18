"""Cross-platform C++17 shared-library loader and auto-compiler for AutoChemy.

Safely handles:
- macOS (arm64 / x86_64), Linux (x86_64 / aarch64), and Windows (AMD64 / x86).
- Shared NFS home directories accessed over SSH from Linux hosts with different
  glibc versions (per-platform/arch/ABI cache filename with SHA-256 source hash).
- Read-only installation directories (falls back cleanly to XDG cache or /tmp).
- macOS systems without Xcode Command Line Tools (avoids triggering GUI prompt).
- Concurrent startups via atomic temp-file compilation + os.replace().
- Graceful fallback to pure-Python/NumPy when no C++17 compiler is available or
  AUTOCHEMY_DISABLE_NATIVE_BUILD=1 is set.
"""

from __future__ import annotations

import ctypes as ct
import hashlib
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional

_LOCK = threading.Lock()
_LOADED_CACHE: dict[tuple[str, str], Any] = {}
_LAST_STATUS: dict[str, str] = {}

_MODULES_DIR = Path(__file__).resolve().parent
_APP_ROOT = _MODULES_DIR.parent


def _platform_info() -> tuple[str, str, str, str]:
    """Return (plat, arch, ext, abi) identifying the current runtime host."""
    if sys.platform == "darwin":
        plat = "darwin"
        ext = ".dylib"
    elif os.name == "nt" or sys.platform.startswith("win"):
        plat = "windows"
        ext = ".dll"
    else:
        plat = (platform.system() or "linux").lower()
        if plat.startswith("linux"):
            plat = "linux"
        ext = ".so"

    raw_arch = (platform.machine() or "x86_64").lower()
    if raw_arch in ("amd64", "x64"):
        arch = "amd64" if plat == "windows" else "x86_64"
    elif raw_arch in ("arm64", "aarch64"):
        arch = "arm64" if plat == "darwin" else "aarch64"
    else:
        arch = re.sub(r"[^a-z0-9_]+", "_", raw_arch) or "x86_64"

    abi = ""
    if plat == "linux":
        libc_name, libc_ver = platform.libc_ver()
        if libc_name or libc_ver:
            raw_abi = f"{libc_name}{libc_ver}".lower()
            abi = re.sub(r"[^a-z0-9]+", "_", raw_abi).strip("_")
    return plat, arch, ext, abi


def _is_writable_dir(path: Path) -> bool:
    """Return True if path can be created and written to."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".probe.{os.getpid()}.{time.time_ns()}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def _resolve_cache_dir(app_root: Path) -> Optional[Path]:
    """Find the first writable cache directory for compiled native libraries."""
    uid = str(os.getuid()) if hasattr(os, "getuid") else "user"
    xdg_base = Path(os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache"))
    candidates = (
        app_root / "AutoChemy_User_Data" / "native_cache",
        xdg_base / "autochemy" / "native_cache",
        Path(tempfile.gettempdir()) / f"autochemy_native_cache_{uid}",
    )
    for cand in candidates:
        if _is_writable_dir(cand):
            return cand
    return None


def _has_darwin_clt() -> bool:
    """Return True if macOS Command Line Tools / Xcode are installed."""
    try:
        res = subprocess.run(
            ["xcode-select", "-p"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _resolve_executable(cmd_head: str) -> Optional[str]:
    if not cmd_head:
        return None
    if os.path.sep in cmd_head or (os.path.altsep and os.path.altsep in cmd_head):
        p = Path(cmd_head)
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
        return None
    return shutil.which(cmd_head)


def _find_cpp_compiler(plat: str) -> Optional[list[str]]:
    """Locate a usable C++17 compiler command without triggering macOS GUI prompts."""
    env_cxx = (os.environ.get("CXX") or "").strip()
    if env_cxx:
        try:
            parts = shlex.split(env_cxx, posix=(plat != "windows"))
        except ValueError:
            parts = env_cxx.split()
        if parts:
            exe = _resolve_executable(parts[0])
            if exe:
                if plat == "darwin" and Path(exe).resolve() in (
                    Path("/usr/bin/clang++"),
                    Path("/usr/bin/g++"),
                    Path("/usr/bin/c++"),
                ):
                    if _has_darwin_clt():
                        return [exe] + parts[1:]
                else:
                    return [exe] + parts[1:]

    if plat == "darwin":
        has_clt = _has_darwin_clt()
        for name in ("clang++", "g++", "c++"):
            exe = shutil.which(name)
            if not exe:
                continue
            resolved = Path(exe).resolve()
            if str(resolved).startswith("/usr/bin/") and not has_clt:
                continue
            return [exe]
        return None

    if plat == "windows":
        for name in ("g++", "clang++", "cl"):
            exe = shutil.which(name)
            if exe:
                return [exe]
        return None

    # Linux / other POSIX: check PATH first, then Conda/env compilers beside sys.executable
    for name in ("g++", "clang++", "c++"):
        exe = shutil.which(name)
        if exe:
            return [exe]

    try:
        bin_dir = Path(sys.executable).resolve().parent
        if bin_dir.is_dir():
            exact = [bin_dir / "g++", bin_dir / "clang++", bin_dir / "c++"]
            prefixed = sorted(bin_dir.glob("*-g++")) + sorted(bin_dir.glob("*-clang++"))
            for cand in exact + prefixed:
                if cand.is_file() and os.access(str(cand), os.X_OK):
                    return [str(cand)]
    except OSError:
        pass
    return None


def _run_compile(cmd: list[str], cwd: Optional[str] = None) -> tuple[bool, str]:
    kw: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "errors": "replace",
        "timeout": 30,
        "check": False,
    }
    if cwd:
        kw["cwd"] = cwd
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        res = subprocess.run(cmd, **kw)
        return res.returncode == 0, (res.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, "Compiler timed out after 30s"
    except OSError as exc:
        return False, str(exc)


def _compile_cpp_shared(
    compiler_cmd: list[str],
    src_path: Path,
    out_path: Path,
    plat: str,
) -> tuple[bool, str]:
    """Compile src_path into out_path atomically via a temporary sibling file."""
    tmp_out = out_path.parent / f".{out_path.stem}.{os.getpid()}.{time.time_ns()}.tmp{out_path.suffix}"
    try:
        if plat == "windows":
            base = Path(compiler_cmd[0]).name.lower()
            if base in ("cl", "cl.exe"):
                with tempfile.TemporaryDirectory(prefix="autochemy_msvc_") as tmpdir:
                    cmd = compiler_cmd + [
                        "/nologo",
                        "/O2",
                        "/std:c++17",
                        "/LD",
                        "/EHsc",
                        str(src_path),
                        f"/Fe:{tmp_out}",
                    ]
                    ok, msg = _run_compile(cmd, cwd=tmpdir)
            else:
                static_cmd = compiler_cmd + [
                    "-O3",
                    "-std=c++17",
                    "-shared",
                    "-static-libgcc",
                    "-static-libstdc++",
                    str(src_path),
                    "-o",
                    str(tmp_out),
                ]
                ok, msg = _run_compile(static_cmd)
                if not ok:
                    dyn_cmd = compiler_cmd + [
                        "-O3",
                        "-std=c++17",
                        "-shared",
                        str(src_path),
                        "-o",
                        str(tmp_out),
                    ]
                    ok, msg2 = _run_compile(dyn_cmd)
                    if not ok:
                        msg = msg2 or msg
        else:
            cmd = compiler_cmd + [
                "-O3",
                "-std=c++17",
                "-fPIC",
                "-shared",
                str(src_path),
                "-o",
                str(tmp_out),
            ]
            ok, msg = _run_compile(cmd)

        if ok and tmp_out.is_file() and tmp_out.stat().st_size > 0:
            os.replace(str(tmp_out), str(out_path))
            return True, f"Compiled with {Path(compiler_cmd[0]).name}"
        return False, msg or "Compiler produced no shared library output"
    finally:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass


def _try_load_cdll(path: Path) -> tuple[bool, Optional[ct.CDLL], str]:
    try:
        return True, ct.CDLL(str(path)), f"Loaded {path.name}"
    except OSError as exc:
        return False, None, f"Failed loading {path.name}: {exc}"


def _apply_bind(lib: ct.CDLL, bind_fn: Optional[Callable[[ct.CDLL], Any]]) -> tuple[bool, Any, str]:
    try:
        result = bind_fn(lib) if bind_fn is not None else lib
        return True, result, ""
    except (AttributeError, ValueError, TypeError) as exc:
        return False, None, f"Failed binding symbols: {exc}"


def _prune_old_builds(cache_dir: Path, prefix: str, ext: str, keep: Path) -> None:
    try:
        for entry in cache_dir.glob(f"{prefix}_*{ext}"):
            if entry == keep:
                continue
            try:
                entry.unlink()
            except OSError:
                pass
    except OSError:
        pass


def get_last_build_status(name: str) -> str:
    """Return the last load/compile diagnostic message for a named native engine."""
    with _LOCK:
        return _LAST_STATUS.get(name, "")


def clear_native_cache() -> None:
    """Clear the in-memory loaded handle cache (does not unload already-mapped DLLs)."""
    with _LOCK:
        _LOADED_CACHE.clear()
        _LAST_STATUS.clear()


def load_or_build_cpp_library(
    name: str,
    cpp_filename: str,
    *,
    prebuilt_names: tuple[str, ...] = (),
    bind_fn: Optional[Callable[[ct.CDLL], Any]] = None,
    auto_build: bool = True,
    cache_dir_override: Optional[Path] = None,
) -> Any:
    """Load a C++17 engine shared library, auto-compiling it when needed.

    Load order:
    1. Hash-matched cached build for (name, platform, arch, abi, source SHA-256).
    2. First loadable prebuilt binary from `prebuilt_names` in `modules/`.
    3. Atomic auto-compile of `modules/<cpp_filename>` into the cache dir (unless
       `auto_build=False` or `AUTOCHEMY_DISABLE_NATIVE_BUILD=1`).
    """
    cache_key = (name, str(cache_dir_override) if cache_dir_override is not None else "")
    with _LOCK:
        if cache_key in _LOADED_CACHE:
            cached_lib = _LOADED_CACHE[cache_key]
            if cached_lib is None:
                return None
            ok_b, bound, msg_b = _apply_bind(cached_lib, bind_fn)
            if ok_b:
                return bound
            _LAST_STATUS[name] = msg_b
            return None

        plat, arch, ext, abi = _platform_info()
        cpp_path = _MODULES_DIR / cpp_filename
        if cpp_path.is_file():
            try:
                src_hash = hashlib.sha256(cpp_path.read_bytes()).hexdigest()[:10]
            except OSError:
                src_hash = "unreadable"
        else:
            src_hash = "nosrc"

        prefix = f"{name}_{plat}_{arch}{('_' + abi) if abi else ''}"
        cache_dir: Optional[Path]
        if cache_dir_override is not None:
            cand_dir = Path(cache_dir_override)
            cache_dir = cand_dir if _is_writable_dir(cand_dir) else None
        else:
            cache_dir = _resolve_cache_dir(_APP_ROOT)

        target = (cache_dir / f"{prefix}_{src_hash}{ext}") if cache_dir is not None else None
        diagnostics: list[str] = []

        # 1. Hash-matched cached build
        if target is not None and target.is_file():
            ok, lib, msg = _try_load_cdll(target)
            if ok and lib is not None:
                ok_b, bound, msg_b = _apply_bind(lib, bind_fn)
                if ok_b:
                    _LOADED_CACHE[cache_key] = lib
                    _LAST_STATUS[name] = msg
                    return bound
                diagnostics.append(f"{msg} ({msg_b})")
            else:
                diagnostics.append(msg)

        # 2. Shipped prebuilt binaries in modules/
        for cand_name in prebuilt_names:
            cand = _MODULES_DIR / cand_name
            if not cand.is_file():
                continue
            ok, lib, msg = _try_load_cdll(cand)
            if ok and lib is not None:
                ok_b, bound, msg_b = _apply_bind(lib, bind_fn)
                if ok_b:
                    _LOADED_CACHE[cache_key] = lib
                    _LAST_STATUS[name] = msg
                    return bound
                diagnostics.append(f"{msg} ({msg_b})")
            else:
                diagnostics.append(msg)

        # 3. Auto-compile if permitted and compiler is available
        disabled = os.environ.get("AUTOCHEMY_DISABLE_NATIVE_BUILD") == "1"
        if auto_build and not disabled and cpp_path.is_file() and target is not None:
            compiler = _find_cpp_compiler(plat)
            if compiler is None:
                diagnostics.append("No C++17 compiler found")
            else:
                ok_c, msg_c = _compile_cpp_shared(compiler, cpp_path, target, plat)
                if ok_c:
                    _prune_old_builds(target.parent, prefix, ext, target)
                    ok_l, lib, msg_l = _try_load_cdll(target)
                    if ok_l and lib is not None:
                        ok_b, bound, msg_b = _apply_bind(lib, bind_fn)
                        if ok_b:
                            _LOADED_CACHE[cache_key] = lib
                            _LAST_STATUS[name] = f"{msg_c}; {msg_l}"
                            return bound
                        diagnostics.append(f"{msg_l} ({msg_b})")
                    else:
                        diagnostics.append(msg_l)
                else:
                    diagnostics.append(f"Build failed: {msg_c}")
        elif disabled:
            diagnostics.append("Auto-build disabled (AUTOCHEMY_DISABLE_NATIVE_BUILD=1)")

        _LAST_STATUS[name] = "; ".join(diagnostics) or "Native library unavailable"
        _LOADED_CACHE[cache_key] = None
        return None
