"""Cross-platform One-Click xTB (g-xTB & GFN-xTB) installer and runtime environment helper.

Supports:
  - macOS (Apple Silicon arm64 & Intel x86_64)
  - Windows (x86_64)
  - Linux (x86_64 & aarch64)

Installs official precompiled Grimme Lab g-xTB / xTB releases into
``AutoChemy_User_Data/tools/xtb/`` (gitignored), with SHA-256 verification,
macOS quarantine removal, shared-library environment setup, executable smoke
testing, and automatic conda-forge/micromamba fallback if needed.
"""
from __future__ import annotations

import glob
import hashlib
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from typing import Callable

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - headless fallback
    tk = None  # type: ignore
    ttk = None  # type: ignore
    filedialog = None  # type: ignore
    messagebox = None  # type: ignore


_USER_AGENT = "AutoChemy-xTB-Installer/1.0"

# Official Grimme Lab g-xTB v2.0.1 binaries (include both --gxtb and --gfn 0/1/2)
_GXTB_RELEASES: dict[tuple[str, str], dict[str, str]] = {
    ("macos", "arm64"): {
        "flavor": "gxtb",
        "label": "g-xTB v2.0.1 (xTB 6.7.1 + g-xTB)",
        "url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-macos-arm64.tar.gz",
        "sha256_url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-macos-arm64.tar.gz.sha256",
        "archive": "tar.gz",
    },
    ("macos", "x86_64"): {
        "flavor": "gxtb",
        "label": "g-xTB v2.0.1 (xTB 6.7.1 + g-xTB)",
        "url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-macos-x86_64.tar.gz",
        "sha256_url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-macos-x86_64.tar.gz.sha256",
        "archive": "tar.gz",
    },
    ("windows", "x86_64"): {
        "flavor": "gxtb",
        "label": "g-xTB v2.0.1 (xTB 6.7.1 + g-xTB)",
        "url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-windows-x86_64.zip",
        "sha256_url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-windows-x86_64.zip.sha256",
        "archive": "zip",
    },
    ("linux", "x86_64"): {
        "flavor": "gxtb",
        "label": "g-xTB v2.0.1 (xTB 6.7.1 + g-xTB)",
        "url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-linux-x86_64.tar.xz",
        "sha256_url": "https://github.com/grimme-lab/g-xtb/releases/download/v2.0.1/xtb-6.7.1-gxtb-140526-linux-x86_64.tar.xz.sha256",
        "archive": "tar.xz",
    },
}

# Official Grimme Lab standard xTB v6.8.0 binaries (--gfn 0/1/2 + fallback)
_XTB_RELEASES: dict[tuple[str, str], dict[str, str]] = {
    ("macos", "arm64"): {
        "flavor": "xtb",
        "label": "xTB v6.8.0 (GFN0/1/2 OpenBLAS)",
        "url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-macos-arm64-openblas.tar.xz",
        "sha256_url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-macos-arm64-openblas.tar.xz.sha256",
        "archive": "tar.xz",
    },
    ("macos", "x86_64"): {
        "flavor": "xtb",
        "label": "xTB v6.8.0 (GFN0/1/2 OpenBLAS)",
        "url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-macos-x86_64-openblas.tar.xz",
        "sha256_url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-macos-x86_64-openblas.tar.xz.sha256",
        "archive": "tar.xz",
    },
    ("windows", "x86_64"): {
        "flavor": "xtb",
        "label": "xTB v6.8.0 (GFN0/1/2 OpenBLAS)",
        "url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-windows-x86_64-openblas.zip",
        "sha256_url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-windows-x86_64-openblas.zip.sha256",
        "archive": "zip",
    },
    ("linux", "x86_64"): {
        "flavor": "xtb",
        "label": "xTB v6.8.0 (GFN0/1/2 Intel/MKL)",
        "url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-linux-x86_64-ifx-mkl.tar.xz",
        "sha256_url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-linux-x86_64-ifx-mkl.tar.xz.sha256",
        "archive": "tar.xz",
    },
    ("linux", "aarch64"): {
        "flavor": "xtb",
        "label": "xTB v6.8.0 (GFN0/1/2 Linux ARM64)",
        "url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-linux-aarch64-openblas.tar.xz",
        "sha256_url": "https://github.com/grimme-lab/xtb/releases/download/v6.8.0/xtb-6.8.0-linux-aarch64-openblas.tar.xz.sha256",
        "archive": "tar.xz",
    },
}

_MICROMAMBA_URLS: dict[tuple[str, str], str] = {
    ("macos", "arm64"): "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-osx-arm64",
    ("macos", "x86_64"): "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-osx-64",
    ("linux", "x86_64"): "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64",
    ("linux", "aarch64"): "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-aarch64",
    ("windows", "x86_64"): "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64.exe",
}


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def managed_tools_root(base_dir: str | None = None) -> str:
    root = base_dir or _repo_root()
    return os.path.join(root, "AutoChemy_User_Data", "tools")


def detect_platform_key(
    sys_platform: str | None = None,
    machine: str | None = None,
) -> tuple[str, str]:
    """Return canonical ``(os_key, arch_key)`` for release selection."""
    plat = (sys_platform or sys.platform).lower()
    mach = (machine or platform.machine() or "").lower().strip()

    if plat.startswith("win") or os.name == "nt" and sys_platform is None:
        os_key = "windows"
    elif plat == "darwin":
        os_key = "macos"
    else:
        os_key = "linux"

    if mach in ("arm64", "aarch64", "arm64v8"):
        arch_key = "arm64" if os_key == "macos" else "aarch64"
    elif mach in ("amd64", "x86_64", "x64", "i386", "i686"):
        arch_key = "x86_64"
    else:
        arch_key = "x86_64"

    return os_key, arch_key


def platform_display_name(os_key: str | None = None, arch_key: str | None = None) -> str:
    if os_key is None or arch_key is None:
        os_key, arch_key = detect_platform_key()
    mapping = {
        ("macos", "arm64"): "macOS (Apple Silicon / arm64)",
        ("macos", "x86_64"): "macOS (Intel / x86_64)",
        ("windows", "x86_64"): "Windows (64-bit / x86_64)",
        ("linux", "x86_64"): "Linux (x86_64)",
        ("linux", "aarch64"): "Linux (ARM64 / aarch64)",
    }
    return mapping.get((os_key, arch_key), f"{os_key} ({arch_key})")


def _macos_has_libgcc_s() -> bool:
    """True when Homebrew GCC's libgcc_s.1.1.dylib is present on macOS (needed by g-xTB v2.0.1)."""
    for p in (
        "/opt/homebrew/opt/gcc/lib/gcc/current/libgcc_s.1.1.dylib",
        "/usr/local/opt/gcc/lib/gcc/current/libgcc_s.1.1.dylib",
    ):
        if os.path.isfile(p):
            return True
    for pat in (
        "/opt/homebrew/Cellar/gcc/*/lib/gcc/current/libgcc_s.1.1.dylib",
        "/usr/local/Cellar/gcc/*/lib/gcc/current/libgcc_s.1.1.dylib",
    ):
        if any(os.path.isfile(hit) for hit in glob.glob(pat)):
            return True
    return False


def default_recommended_flavor(plat_key: tuple[str, str] | None = None) -> str:
    """Choose the best zero-issue default xTB build for the current platform."""
    os_key, arch_key = plat_key or detect_platform_key()
    if (os_key, arch_key) not in _GXTB_RELEASES:
        return "xtb"
    if os_key == "macos" and not _macos_has_libgcc_s():
        return "xtb"
    return "gxtb"


def get_release_candidates(
    preferred_flavor: str = "auto",
    plat_key: tuple[str, str] | None = None,
) -> list[dict[str, str]]:
    """Return ordered list of release specs for the requested platform & flavor."""
    key = plat_key or detect_platform_key()
    pref = (preferred_flavor or "auto").strip().lower()
    if pref == "auto":
        pref = default_recommended_flavor(key)
    ordered: list[dict[str, str]] = []
    if pref != "xtb" and key in _GXTB_RELEASES:
        ordered.append(dict(_GXTB_RELEASES[key]))
    if key in _XTB_RELEASES:
        ordered.append(dict(_XTB_RELEASES[key]))
    if pref == "xtb" and key in _GXTB_RELEASES:
        ordered.append(dict(_GXTB_RELEASES[key]))
    return ordered


def managed_xtb_dir(
    flavor: str = "gxtb",
    plat_key: tuple[str, str] | None = None,
    base_dir: str | None = None,
) -> str:
    os_key, arch_key = plat_key or detect_platform_key()
    return os.path.join(managed_tools_root(base_dir), "xtb", f"{flavor}-{os_key}-{arch_key}")


def _is_usable_xtb_file(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    low = os.path.basename(path).lower()
    if os.name == "nt":
        return low == "xtb.exe"
    return low == "xtb" and os.access(path, os.X_OK)


def _find_xtb_binary_under(root_dir: str) -> str | None:
    """Locate the xtb / xtb.exe binary recursively under an extracted folder."""
    if not root_dir or not os.path.isdir(root_dir):
        return None
    target_name = "xtb.exe" if os.name == "nt" else "xtb"
    matches: list[str] = []
    for cur, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in dirs if d.lower() not in {"__pycache__", ".git", "node_modules"}]
        for fn in files:
            if fn.lower() == target_name:
                full = os.path.join(cur, fn)
                if os.name == "nt" or os.access(full, os.X_OK) or os.path.basename(cur).lower() == "bin":
                    matches.append(full)
    if not matches:
        return None
    matches.sort(key=lambda p: ("/bin/" in p.replace("\\", "/").lower(), -len(p)), reverse=True)
    return matches[0]


def find_managed_xtb_exe(base_dir: str | None = None) -> str | None:
    """Search AutoChemy's managed tools directory for an installed xtb binary."""
    xtb_base = os.path.join(managed_tools_root(base_dir), "xtb")
    if not os.path.isdir(xtb_base):
        return None
    os_key, arch_key = detect_platform_key()
    preferred_dirs = [
        os.path.join(xtb_base, f"gxtb-{os_key}-{arch_key}"),
        os.path.join(xtb_base, f"xtb-{os_key}-{arch_key}"),
        os.path.join(xtb_base, "xtb_conda_env"),
    ]
    for d in preferred_dirs:
        hit = _find_xtb_binary_under(d)
        if hit and _is_usable_xtb_file(hit):
            return hit
    # Fallback scan for any OS-matching subfolder
    for entry in sorted(os.listdir(xtb_base)):
        full = os.path.join(xtb_base, entry)
        if os.path.isdir(full) and os_key in entry.lower():
            hit = _find_xtb_binary_under(full)
            if hit and _is_usable_xtb_file(hit):
                return hit
    return None


def build_xtb_subprocess_env(
    xtb_exe: str | None = None,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build subprocess environment with OpenMP stack, XTBPATH, and DLL/dylib paths."""
    env = dict(os.environ if base_env is None else base_env)
    if not env.get("OMP_STACKSIZE"):
        env["OMP_STACKSIZE"] = "4G"

    if not xtb_exe:
        return env

    abs_exe = os.path.abspath(xtb_exe)
    exe_dir = os.path.dirname(abs_exe)
    prefix_dir = os.path.dirname(exe_dir)

    extra_paths: list[str] = []
    if os.path.isdir(exe_dir):
        extra_paths.append(exe_dir)
    if os.name == "nt":
        mingw_bin = os.path.join(prefix_dir, "Library", "bin")
        if os.path.isdir(mingw_bin):
            extra_paths.append(mingw_bin)

    if extra_paths:
        cur_path = env.get("PATH", "")
        parts = [p for p in extra_paths if p not in cur_path.split(os.pathsep)]
        if parts:
            env["PATH"] = os.pathsep.join(parts + ([cur_path] if cur_path else []))

    lib_dirs = [
        d for d in (
            os.path.join(prefix_dir, "lib"),
            os.path.join(prefix_dir, "lib64"),
            exe_dir,
        )
        if os.path.isdir(d)
    ]
    if sys.platform == "darwin" and lib_dirs:
        cur_dyld = env.get("DYLD_LIBRARY_PATH", "")
        add = [d for d in lib_dirs if d not in cur_dyld.split(":")]
        if add:
            env["DYLD_LIBRARY_PATH"] = ":".join(add + ([cur_dyld] if cur_dyld else []))
    elif os.name != "nt" and lib_dirs:
        cur_ld = env.get("LD_LIBRARY_PATH", "")
        add = [d for d in lib_dirs if d not in cur_ld.split(":")]
        if add:
            env["LD_LIBRARY_PATH"] = ":".join(add + ([cur_ld] if cur_ld else []))

    share_xtb = os.path.join(prefix_dir, "share", "xtb")
    if os.path.isdir(share_xtb):
        env.setdefault("XTBHOME", prefix_dir)
        env.setdefault("XTBPATH", share_xtb)

    return env


def _hidden_popen_kwargs() -> dict:
    if os.name != "nt":
        return {}
    kw: dict = {}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kw["startupinfo"] = si
    except Exception:
        pass
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kw


def verify_xtb_executable(xtb_exe: str, timeout: float = 15.0) -> tuple[bool, str]:
    """Run ``xtb --version`` and verify the binary executes cleanly."""
    if not xtb_exe or not os.path.isfile(xtb_exe):
        return False, "Executable file does not exist."
    env = build_xtb_subprocess_env(xtb_exe)
    try:
        proc = subprocess.run(
            [xtb_exe, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            **_hidden_popen_kwargs(),
        )
    except Exception as e:
        return False, f"Failed to launch xtb: {e}"

    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
    if proc.returncode == 0 and any("xtb" in ln.lower() or "version" in ln.lower() for ln in lines):
        banner = next((ln for ln in lines if "xtb" in ln.lower() or "version" in ln.lower()), lines[0])
        return True, banner
    tail = "\n".join(lines[-5:]) if lines else f"exit code {proc.returncode}"
    return False, f"xtb --version failed: {tail}"


def _open_url_with_ssl(url: str, timeout: float = 30.0):
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as err:
        # Some standalone Python builds on macOS lack system CA bundle until certifi is passed
        if "CERTIFICATE_VERIFY_FAILED" not in str(err):
            raise
        try:
            import certifi  # type: ignore
            ctx = ssl.create_default_context(cafile=certifi.where())
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except Exception:
            raise err


def _download_file(
    url: str,
    dest_path: str,
    progress_cb: Callable[[int, int | None, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 45.0,
) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with _open_url_with_ssl(url, timeout=timeout) as resp, open(dest_path, "wb") as out_f:
        raw_len = resp.headers.get("Content-Length")
        total = int(raw_len) if raw_len and raw_len.isdigit() else None
        done = 0
        chunk_size = 128 * 1024
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Installation cancelled by user.")
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            out_f.write(chunk)
            done += len(chunk)
            if progress_cb:
                mb_done = done / (1024 * 1024)
                if total:
                    mb_tot = total / (1024 * 1024)
                    msg = f"Downloading... {mb_done:.1f} / {mb_tot:.1f} MB"
                else:
                    msg = f"Downloading... {mb_done:.1f} MB"
                progress_cb(done, total, msg)


def _parse_sha256_text(text: str) -> str | None:
    for token in (text or "").strip().split():
        cand = token.strip().lower()
        if len(cand) == 64 and all(c in "0123456789abcdef" for c in cand):
            return cand
    return None


def compute_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _verify_sha256_from_url(
    file_path: str,
    sha256_url: str,
    log_cb: Callable[[str], None] | None = None,
) -> None:
    if not sha256_url:
        return
    try:
        with _open_url_with_ssl(sha256_url, timeout=15.0) as resp:
            txt = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        if log_cb:
            log_cb(f"Note: SHA-256 checksum file unavailable ({e}); continuing.")
        return

    expected = _parse_sha256_text(txt)
    if not expected:
        return
    actual = compute_sha256(file_path)
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch: expected {expected}, got {actual}")
    if log_cb:
        log_cb(f"SHA-256 verified ({actual[:12]}...).")


def _safe_extract_archive(archive_path: str, dest_dir: str) -> None:
    """Safely extract .zip, .tar.gz, or .tar.xz while blocking path traversal."""
    os.makedirs(dest_dir, exist_ok=True)
    dest_real = os.path.realpath(dest_dir)
    low = archive_path.lower()

    def _ensure_safe(rel_name: str) -> None:
        norm = os.path.normpath(rel_name)
        if os.path.isabs(rel_name) or norm.startswith("..") or "/../" in f"/{norm}/":
            raise ValueError(f"Unsafe archive member path: {rel_name}")
        target = os.path.realpath(os.path.join(dest_real, norm))
        if not (target == dest_real or target.startswith(dest_real + os.sep)):
            raise ValueError(f"Unsafe archive escape path: {rel_name}")

    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                _ensure_safe(info.filename)
            zf.extractall(dest_real)
            # Restore Unix permissions from zip external_attr if present
            if os.name != "nt":
                for info in zf.infolist():
                    mode = (info.external_attr >> 16) & 0o777
                    if mode:
                        target = os.path.join(dest_real, info.filename)
                        if os.path.exists(target):
                            try:
                                os.chmod(target, mode)
                            except OSError:
                                pass
    elif low.endswith((".tar.gz", ".tgz", ".tar.xz", ".txz")):
        mode = "r:xz" if low.endswith((".tar.xz", ".txz")) else "r:gz"
        with tarfile.open(archive_path, mode) as tf:
            members = tf.getmembers()
            for m in members:
                _ensure_safe(m.name)
                if (m.issym() or m.islnk()) and (os.path.isabs(m.linkname) or ".." in os.path.normpath(m.linkname).split(os.sep)):
                    # Keep safe relative intra-tree symlinks (e.g. shared libs)
                    resolved_link = os.path.realpath(
                        os.path.join(os.path.dirname(os.path.join(dest_real, m.name)), m.linkname)
                    )
                    if not (resolved_link == dest_real or resolved_link.startswith(dest_real + os.sep)):
                        raise ValueError(f"Unsafe symlink target in archive: {m.linkname}")
            if sys.version_info >= (3, 12):
                tf.extractall(dest_real, filter="tar")
            else:
                tf.extractall(dest_real)
    else:
        raise ValueError(f"Unsupported archive format: {archive_path}")


def _prepare_extracted_binaries(root_dir: str, exe_path: str) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(exe_path, 0o755)
    except OSError:
        pass
    for cur, _dirs, files in os.walk(root_dir):
        cur_base = os.path.basename(cur).lower()
        for fn in files:
            low = fn.lower()
            full = os.path.join(cur, fn)
            if cur_base == "bin" or low.endswith((".dylib", ".so")) or ".so." in low or ".dylib." in low:
                try:
                    os.chmod(full, 0o755)
                except OSError:
                    pass
    if sys.platform == "darwin":
        try:
            subprocess.run(
                ["xattr", "-dr", "com.apple.quarantine", root_dir],
                capture_output=True,
                timeout=10,
            )
        except Exception:
            pass


def _find_conda_like_exe() -> str | None:
    for cand in ("micromamba", "mamba", "conda"):
        hit = shutil.which(cand)
        if hit:
            return hit
    if os.name != "nt":
        for d in (
            os.path.expanduser("~/miniforge3/bin"),
            os.path.expanduser("~/mambaforge/bin"),
            os.path.expanduser("~/miniconda3/bin"),
            os.path.expanduser("~/anaconda3/bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
        ):
            for cand in ("micromamba", "mamba", "conda"):
                p = os.path.join(d, cand)
                if os.path.isfile(p) and os.access(p, os.X_OK):
                    return p
    return None


def _install_via_conda_fallback(
    tools_root: str,
    progress_cb: Callable[[int, int | None, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[str | None, str]:
    """Install xtb from conda-forge using existing conda/mamba or downloaded micromamba."""
    mgr = _find_conda_like_exe()
    if mgr is None:
        plat_key = detect_platform_key()
        mm_url = _MICROMAMBA_URLS.get(plat_key)
        if not mm_url:
            return None, "No conda/micromamba fallback URL for this platform."
        mm_bin = os.path.join(
            tools_root,
            "micromamba",
            "micromamba.exe" if os.name == "nt" else "micromamba",
        )
        if not os.path.isfile(mm_bin):
            if log_cb:
                log_cb("Downloading standalone micromamba helper for conda-forge fallback...")
            _download_file(mm_url, mm_bin, progress_cb=progress_cb, cancel_event=cancel_event)
            if os.name != "nt":
                os.chmod(mm_bin, 0o755)
            if sys.platform == "darwin":
                try:
                    subprocess.run(["xattr", "-dr", "com.apple.quarantine", mm_bin], capture_output=True, timeout=10)
                except Exception:
                    pass
        mgr = mm_bin

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Installation cancelled by user.")

    env_dir = os.path.join(tools_root, "xtb", "xtb_conda_env")
    if os.path.isdir(env_dir):
        shutil.rmtree(env_dir, ignore_errors=True)

    if progress_cb:
        progress_cb(0, None, "Installing conda-forge::xtb...")
    if log_cb:
        log_cb(f"Running {os.path.basename(mgr)} create -p {env_dir} -c conda-forge xtb ...")

    cmd = [mgr, "create", "-y", "-p", env_dir, "-c", "conda-forge", "--override-channels", "xtb"]
    if "conda" in os.path.basename(mgr).lower():
        cmd = [mgr, "create", "-y", "-p", env_dir, "-c", "conda-forge", "xtb"]

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=600,
        **_hidden_popen_kwargs(),
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[-400:]
        return None, f"conda-forge install failed: {err}"

    exe = _find_xtb_binary_under(env_dir)
    if not exe:
        return None, "xtb binary missing after conda-forge install."
    _prepare_extracted_binaries(env_dir, exe)
    ok, info = verify_xtb_executable(exe)
    if not ok:
        return None, info
    return exe, info


def _register_xtb_in_software_manager(exe_path: str) -> None:
    try:
        from modules.software_manager import SoftwareManager
        SoftwareManager.set_software_path("xTB", exe_path, stype="Backend")
    except Exception:
        pass


def install_xtb_one_click(
    preferred_flavor: str = "auto",
    progress_cb: Callable[[int, int | None, str], None] | None = None,
    log_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    allow_conda_fallback: bool = True,
    base_dir: str | None = None,
) -> dict:
    """Download, verify, extract, smoke-test, and register xTB for the current OS.

    Returns a dict:
      On success: ``{"ok": True, "exe_path": ..., "version": ..., "flavor": ..., "source": ...}``
      On failure: ``{"ok": False, "error": ..., "cancelled": bool}``
    """
    plat_key = detect_platform_key()
    tools_root = managed_tools_root(base_dir)
    os.makedirs(tools_root, exist_ok=True)
    candidates = get_release_candidates(preferred_flavor=preferred_flavor, plat_key=plat_key)
    errors: list[str] = []

    with tempfile.TemporaryDirectory(prefix="autochemy_xtb_dl_") as tmp_dir:
        for spec in candidates:
            if cancel_event is not None and cancel_event.is_set():
                return {"ok": False, "error": "Installation cancelled by user.", "cancelled": True}

            flavor = spec["flavor"]
            label = spec["label"]
            url = spec["url"]
            ext = spec["archive"]
            archive_file = os.path.join(tmp_dir, f"xtb_{flavor}.{ext}")
            stage_dir = os.path.join(tmp_dir, f"extract_{flavor}")
            dest_dir = managed_xtb_dir(flavor=flavor, plat_key=plat_key, base_dir=base_dir)
            moved = False

            try:
                if log_cb:
                    log_cb(f"Fetching {label} for {platform_display_name(*plat_key)}...")
                _download_file(url, archive_file, progress_cb=progress_cb, cancel_event=cancel_event)

                if progress_cb:
                    progress_cb(1, 1, f"Verifying checksum for {label}...")
                _verify_sha256_from_url(archive_file, spec.get("sha256_url", ""), log_cb=log_cb)

                if progress_cb:
                    progress_cb(0, None, f"Extracting {label}...")
                if log_cb:
                    log_cb("Extracting archive...")
                _safe_extract_archive(archive_file, stage_dir)

                found_tmp = _find_xtb_binary_under(stage_dir)
                if not found_tmp:
                    raise RuntimeError("Downloaded archive did not contain an xtb executable.")

                # Prepare permissions & verify INSIDE stage_dir before promoting into tools/xtb/
                _prepare_extracted_binaries(stage_dir, found_tmp)

                if progress_cb:
                    progress_cb(0, None, "Verifying xtb --version...")
                ok, version_msg = verify_xtb_executable(found_tmp)
                if not ok:
                    raise RuntimeError(version_msg)

                if os.path.isdir(dest_dir):
                    shutil.rmtree(dest_dir, ignore_errors=True)
                os.makedirs(os.path.dirname(dest_dir), exist_ok=True)
                shutil.move(stage_dir, dest_dir)
                moved = True

                exe_path = _find_xtb_binary_under(dest_dir)
                if not exe_path:
                    raise RuntimeError("xtb executable missing after staging install directory.")
                _prepare_extracted_binaries(dest_dir, exe_path)

                _register_xtb_in_software_manager(exe_path)
                if log_cb:
                    log_cb(f"Verified: {version_msg}")
                    log_cb(f"Installed at: {exe_path}")
                return {
                    "ok": True,
                    "exe_path": exe_path,
                    "version": version_msg,
                    "flavor": flavor,
                    "source": url,
                }
            except InterruptedError as exc:
                if moved and os.path.isdir(dest_dir):
                    shutil.rmtree(dest_dir, ignore_errors=True)
                return {"ok": False, "error": str(exc), "cancelled": True}
            except Exception as exc:
                if moved and os.path.isdir(dest_dir):
                    shutil.rmtree(dest_dir, ignore_errors=True)
                err_msg = f"{label}: {exc}"
                errors.append(err_msg)
                if log_cb:
                    log_cb(f"Attempt failed ({err_msg}). Trying fallback...")

    if allow_conda_fallback:
        try:
            exe_conda, info_conda = _install_via_conda_fallback(
                tools_root=tools_root,
                progress_cb=progress_cb,
                log_cb=log_cb,
                cancel_event=cancel_event,
            )
            if exe_conda:
                _register_xtb_in_software_manager(exe_conda)
                return {
                    "ok": True,
                    "exe_path": exe_conda,
                    "version": info_conda,
                    "flavor": "xtb-conda",
                    "source": "conda-forge",
                }
            errors.append(info_conda)
        except InterruptedError as exc:
            return {"ok": False, "error": str(exc), "cancelled": True}
        except Exception as exc:
            errors.append(f"conda-forge fallback: {exc}")

    return {
        "ok": False,
        "error": "\n".join(errors) if errors else "No compatible xTB release available.",
        "cancelled": False,
    }


class XTBInstallDialog:
    """Modal one-click installer dialog for xTB / g-xTB."""

    def __init__(
        self,
        parent,
        on_installed: Callable[[str], None] | None = None,
        initial_flavor: str = "auto",
    ):
        self.parent = parent
        self.on_installed = on_installed
        self._cancel_event = threading.Event()
        self._installing = False
        self.installed_exe: str | None = None

        self.win = tk.Toplevel(parent)
        self.win.title("Install xTB (1-Click Setup)")
        self.win.geometry("560x420")
        self.win.minsize(500, 360)
        try:
            if parent is not None:
                self.win.transient(parent)
            self.win.grab_set()
        except Exception:
            pass

        body = ttk.Frame(self.win, padding=16)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            body,
            text="xTB / g-xTB One-Click Installer",
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w")

        os_label = platform_display_name()
        ttk.Label(
            body,
            text=(
                f"Detected system: {os_label}\n"
                "AutoChemy will download the official Grimme Lab build into your local\n"
                "AutoChemy_User_Data/tools folder and verify it automatically."
            ),
            justify=tk.LEFT,
            foreground="#334155",
        ).pack(anchor="w", pady=(6, 10))

        choice_box = ttk.LabelFrame(body, text="Select Package", padding=8)
        choice_box.pack(fill=tk.X, pady=(0, 10))
        plat_key = detect_platform_key()
        rec_flavor = default_recommended_flavor(plat_key)
        def_flavor = initial_flavor if initial_flavor in ("gxtb", "xtb") else rec_flavor
        self.flavor_var = tk.StringVar(value=def_flavor)
        has_gxtb = plat_key in _GXTB_RELEASES
        gxtb_text = (
            "g-xTB + GFN-xTB v2.0.1 (Recommended — includes --gxtb and GFN0/1/2)"
            if rec_flavor == "gxtb"
            else "g-xTB + GFN-xTB v2.0.1 (Needs Homebrew gcc on macOS; auto-falls back to xTB 6.8.0)"
        )
        xtb_text = (
            "Standard xTB v6.8.0 (GFN0 / GFN1 / GFN2, Self-Contained — Recommended)"
            if rec_flavor == "xtb"
            else "Standard xTB v6.8.0 (GFN0 / GFN1 / GFN2)"
        )
        if has_gxtb:
            ttk.Radiobutton(
                choice_box,
                text=gxtb_text,
                variable=self.flavor_var,
                value="gxtb",
            ).pack(anchor="w", pady=2)
        else:
            self.flavor_var.set("xtb")
        ttk.Radiobutton(
            choice_box,
            text=xtb_text,
            variable=self.flavor_var,
            value="xtb",
        ).pack(anchor="w", pady=2)

        self.status_var = tk.StringVar(value="Ready to install.")
        ttk.Label(body, textvariable=self.status_var, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(2, 4))

        self.pbar = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.pbar.pack(fill=tk.X, pady=(0, 8))

        log_wrap = ttk.Frame(body)
        log_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        self.log_txt = tk.Text(log_wrap, height=7, wrap=tk.WORD, bg="#0f172a", fg="#e2e8f0")
        sb = ttk.Scrollbar(log_wrap, orient=tk.VERTICAL, command=self.log_txt.yview)
        self.log_txt.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.log_txt.insert("1.0", f"Install target: {os.path.join(managed_tools_root(), 'xtb')}\n")
        self.log_txt.config(state=tk.DISABLED)

        btn_bar = ttk.Frame(body)
        btn_bar.pack(fill=tk.X)

        self.btn_install = tk.Button(
            btn_bar,
            text="Install xTB Now (1-Click)",
            command=self._start_install,
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
        )
        self.btn_install.pack(side=tk.LEFT)

        self.btn_locate = ttk.Button(btn_bar, text="Locate Existing xtb...", command=self._locate_existing)
        self.btn_locate.pack(side=tk.LEFT, padx=(8, 0))

        self.btn_close = ttk.Button(btn_bar, text="Cancel", command=self._on_close)
        self.btn_close.pack(side=tk.RIGHT)

        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

    def _append_log(self, msg: str) -> None:
        def _do():
            if not self.win.winfo_exists():
                return
            self.log_txt.config(state=tk.NORMAL)
            self.log_txt.insert(tk.END, msg.rstrip() + "\n")
            self.log_txt.see(tk.END)
            self.log_txt.config(state=tk.DISABLED)
        try:
            self.win.after(0, _do)
        except Exception:
            pass

    def _set_progress(self, done: int, total: int | None, text: str) -> None:
        def _do():
            if not self.win.winfo_exists():
                return
            self.status_var.set(text)
            if total and total > 0:
                if str(self.pbar.cget("mode")) != "determinate":
                    self.pbar.stop()
                    self.pbar.config(mode="determinate", maximum=100)
                pct = max(0.0, min(100.0, (done / total) * 100.0))
                self.pbar["value"] = pct
            else:
                if str(self.pbar.cget("mode")) != "indeterminate":
                    self.pbar.config(mode="indeterminate")
                    self.pbar.start(12)
        try:
            self.win.after(0, _do)
        except Exception:
            pass

    def _start_install(self) -> None:
        if self._installing:
            return
        self._installing = True
        self._cancel_event.clear()
        self.btn_install.config(state=tk.DISABLED)
        self.btn_locate.config(state=tk.DISABLED)
        self.btn_close.config(text="Cancel")
        flavor = self.flavor_var.get()

        def _worker():
            res = install_xtb_one_click(
                preferred_flavor=flavor,
                progress_cb=self._set_progress,
                log_cb=self._append_log,
                cancel_event=self._cancel_event,
                allow_conda_fallback=True,
            )

            def _finish():
                self._installing = False
                if not self.win.winfo_exists():
                    return
                try:
                    self.pbar.stop()
                except Exception:
                    pass
                self.btn_locate.config(state=tk.NORMAL)
                if res.get("ok"):
                    exe = res["exe_path"]
                    self.installed_exe = exe
                    self.pbar.config(mode="determinate", maximum=100, value=100)
                    self.status_var.set("Installed & verified!")
                    self.btn_close.config(text="Close")
                    if self.on_installed:
                        try:
                            self.on_installed(exe)
                        except Exception:
                            pass
                    messagebox.showinfo(
                        "xTB Installed",
                        f"xTB is ready to use!\n\n{res.get('version', '')}\nPath: {exe}",
                        parent=self.win,
                    )
                    if self.win.winfo_exists():
                        self.win.destroy()
                else:
                    self.btn_install.config(state=tk.NORMAL)
                    self.btn_close.config(text="Close")
                    if res.get("cancelled"):
                        self.status_var.set("Cancelled.")
                    else:
                        self.status_var.set("Installation failed.")
                        err = res.get("error", "Unknown error.")
                        self._append_log(f"ERROR: {err}")
                        messagebox.showerror(
                            "xTB Install Failed",
                            f"Could not complete automatic install:\n\n{err[:600]}\n\n"
                            "You can also click 'Locate Existing xtb...' if xTB is installed via Conda/Homebrew.",
                            parent=self.win,
                        )

            try:
                self.win.after(0, _finish)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _locate_existing(self) -> None:
        ftypes = [("Executable", "*.exe"), ("All files", "*.*")] if os.name == "nt" else [("All files", "*")]
        picked = filedialog.askopenfilename(
            parent=self.win,
            title="Select existing xtb executable",
            filetypes=ftypes,
        )
        if not picked:
            return
        ok, msg = verify_xtb_executable(picked)
        if not ok:
            if not messagebox.askyesno(
                "Verify xTB",
                f"Running '{picked} --version' reported:\n{msg}\n\nUse this path anyway?",
                parent=self.win,
            ):
                return
        _register_xtb_in_software_manager(picked)
        self.installed_exe = picked
        if self.on_installed:
            try:
                self.on_installed(picked)
            except Exception:
                pass
        self.win.destroy()

    def _on_close(self) -> None:
        if self._installing:
            self._cancel_event.set()
            self.status_var.set("Cancelling...")
            return
        if self.win.winfo_exists():
            self.win.destroy()


def open_xtb_installer_dialog(
    parent,
    on_installed: Callable[[str], None] | None = None,
    initial_flavor: str = "auto",
) -> str | None:
    """Open the modal 1-click installer dialog and return installed exe path (if completed)."""
    if tk is None:
        return None
    dlg = XTBInstallDialog(parent, on_installed=on_installed, initial_flavor=initial_flavor)
    try:
        dlg.win.wait_window()
    except Exception:
        pass
    return dlg.installed_exe


def prompt_install_xtb_if_missing(
    parent,
    on_installed: Callable[[str], None] | None = None,
    ask_first: bool = True,
) -> str | None:
    """Check if xTB exists; if missing, prompt user once to open the 1-click installer."""
    from modules import xtb_support

    existing = xtb_support.find_xtb_exe()
    if existing:
        return existing
    if ask_first and messagebox is not None:
        ok = messagebox.askyesno(
            "Install xTB (1-Click Setup)",
            f"xTB is not installed on this computer ({platform_display_name()}).\n\n"
            "Install xTB / g-xTB automatically in one click (~40 MB)?",
            parent=parent,
        )
        if not ok:
            return None
    return open_xtb_installer_dialog(parent, on_installed=on_installed)
