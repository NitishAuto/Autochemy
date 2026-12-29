"""
HPC backend for AutoChemy's Job Manager.

No GUI code lives here, so everything can be tested on its own.

Pieces
------
* ``ClusterProfile`` / ``ProfileStore``  - any user can add their own cluster
  (host, user, key, scheduler, remote folder ...). Saved to
  ``AutoChemy_User_Data/hpc_profiles.json``. Passwords / OTPs are never saved.
* ``SSHConnection``   - paramiko based SSH + SFTP. Auth order: SSH key file,
  ssh-agent, default ~/.ssh keys, keyboard-interactive (password + OTP/2FA),
  password. Unknown host keys are confirmed once and remembered; a *changed*
  host key is refused.
* ``LocalConnection`` - same interface but runs on this machine. Useful when
  AutoChemy itself runs on a login node, and for tests.
* Scheduler adapters  - SLURM, PBS (Torque / PBS Pro / OpenPBS), SGE, LSF and
  "Custom" (user supplied commands).
* ``JobStore``        - submitted job history in
  ``AutoChemy_User_Data/hpc_job_history.json``.
* ``submit_job`` / ``refresh_jobs`` / ``cancel_job`` / ``list_remote_dir`` /
  ``read_remote_tail`` / ``download_paths`` - the operations the UI uses.
"""
from __future__ import annotations

import base64
import datetime as _dt
import getpass
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import socket
import stat as _stat
import subprocess
import threading
import time
import uuid

from modules import safe_store
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_DATA_DIR = os.path.join(_BASE_DIR, "AutoChemy_User_Data")
PROFILES_PATH = os.path.join(USER_DATA_DIR, "hpc_profiles.json")
JOB_HISTORY_PATH = os.path.join(USER_DATA_DIR, "hpc_job_history.json")
KNOWN_HOSTS_PATH = os.path.join(USER_DATA_DIR, "hpc_known_hosts")
STAGING_DIR = os.path.join(USER_DATA_DIR, "hpc_staging")

SCHEDULERS = ("SLURM", "PBS", "SGE", "LSF", "Custom")
JUMP_MODES = ("auto", "proxy_jump", "remote_hop")
MAX_HOP_DEPTH = 6

# Normalised job states shown in the UI
QUEUED = "Queued"
HELD = "Held"
RUNNING = "Running"
COMPLETED = "Completed"
FAILED = "Failed"
CANCELLED = "Cancelled"
FINISHED = "Finished"      # left the queue, exit status unknown
UNKNOWN = "Unknown"
SUBMITTING = "Submitting"
TERMINAL_STATES = {COMPLETED, FAILED, CANCELLED, FINISHED}

ORCA_SUCCESS_MARKER = "ORCA TERMINATED NORMALLY"


class HPCError(Exception):
    """Any error the UI should show to the user as a plain message."""


class HostKeyChanged(HPCError):
    pass


class AuthCancelled(HPCError):
    pass


def is_connection_error(exc: BaseException) -> bool:
    """Return True for transient/stale SSH or socket transport failures."""
    if isinstance(exc, (FileNotFoundError, PermissionError, AuthCancelled, HostKeyChanged)):
        return False
    if isinstance(exc, (EOFError, socket.timeout, TimeoutError, ConnectionError, BrokenPipeError)):
        return True
    if isinstance(exc, HPCError):
        if exc.__cause__ is not None and is_connection_error(exc.__cause__):
            return True
        if str(exc).startswith("Not connected"):
            return True
        return False
    # Avoid importing paramiko unnecessarily; check MRO class names safely.
    for cls in type(exc).__mro__:
        if cls.__name__ in ("SSHException", "ChannelException", "NoValidConnectionsError"):
            return True
    return False


def _now() -> float:
    return time.time()


def fmt_time(ts: Optional[float]) -> str:
    if not ts:
        return ""
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _atomic_write_json(path: str, data) -> None:
    safe_store.write_json(path, data)


def _read_json(path: str, default):
    return safe_store.read_json(path, default)


def safe_name(text: str, fallback: str = "job") -> str:
    """Folder/file friendly name: letters, digits, dot, dash, underscore."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "").strip()).strip("._")
    return cleaned[:80] or fallback


# --------------------------------------------------------------------------
# Local cluster auto-detection
# --------------------------------------------------------------------------

@dataclass
class LocalClusterInfo:
    is_cluster: bool = False
    scheduler: str = ""
    hostname: str = ""
    cluster_name: str = ""
    username: str = ""
    squeue_path: str = ""
    sbatch_path: str = ""
    scancel_path: str = ""
    scontrol_path: str = ""
    sinfo_path: str = ""
    slurm_version: str = ""
    has_slurm_conf: bool = False
    in_slurm_job: bool = False
    profile_name: str = ""


def _find_slurm_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        return ""
    for d in ("/usr/bin", "/usr/local/bin", "/opt/slurm/bin", "/usr/local/slurm/bin"):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def _quick_cmd(args: Sequence[str], timeout: float = 2.0) -> str:
    try:
        proc = subprocess.run(
            list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except Exception:
        pass
    return ""


def detect_local_cluster(probe_commands: bool = True) -> LocalClusterInfo:
    """Detect whether AutoChemy is running directly on a SLURM cluster node."""
    hostname = ""
    try:
        hostname = socket.gethostname().split(".")[0]
    except Exception:
        hostname = "localhost"

    try:
        username = os.environ.get("USER") or getpass.getuser() or ""
    except Exception:
        username = ""

    squeue = _find_slurm_tool("squeue")
    sbatch = _find_slurm_tool("sbatch")
    scancel = _find_slurm_tool("scancel")
    scontrol = _find_slurm_tool("scontrol")
    sinfo = _find_slurm_tool("sinfo")

    slurm_conf_env = os.environ.get("SLURM_CONF", "")
    has_slurm_conf = bool(
        (slurm_conf_env and os.path.isfile(slurm_conf_env))
        or os.path.isfile("/etc/slurm/slurm.conf")
        or os.path.isfile("/etc/slurm-llnl/slurm.conf")
    )
    in_slurm_job = bool(os.environ.get("SLURM_JOB_ID"))

    is_cluster = bool((squeue and sbatch) or (squeue and (has_slurm_conf or in_slurm_job)))

    info = LocalClusterInfo(
        is_cluster=is_cluster,
        scheduler="SLURM" if is_cluster else "",
        hostname=hostname,
        cluster_name=hostname if is_cluster else "",
        username=username,
        squeue_path=squeue,
        sbatch_path=sbatch,
        scancel_path=scancel,
        scontrol_path=scontrol,
        sinfo_path=sinfo,
        has_slurm_conf=has_slurm_conf,
        in_slurm_job=in_slurm_job,
    )

    if not is_cluster:
        return info

    if probe_commands:
        if sinfo:
            ver_out = _quick_cmd([sinfo, "--version"], timeout=2.0).strip()
            if ver_out:
                info.slurm_version = ver_out.splitlines()[0].strip()
        if scontrol:
            cfg_out = _quick_cmd([scontrol, "show", "config"], timeout=2.0)
            m = re.search(r"^\s*ClusterName\s*=\s*(\S+)", cfg_out, re.M)
            if m and m.group(1):
                info.cluster_name = m.group(1).strip()

    label_host = info.cluster_name or info.hostname or "SLURM"
    info.profile_name = f"Local Cluster ({label_host})"
    return info


def ensure_local_cluster_profile(
    store: "ProfileStore",
    info: Optional[LocalClusterInfo] = None,
) -> Optional["ClusterProfile"]:
    """Ensure a local SLURM ClusterProfile exists in store when running on a cluster."""
    if info is None:
        info = detect_local_cluster()
    if not info.is_cluster:
        return None
    with store._lock:
        for prof in store.profiles.values():
            if prof.connection == "local" and prof.scheduler == "SLURM":
                return prof
    note_detail = info.slurm_version or info.hostname
    prof = ClusterProfile(
        name=info.profile_name or f"Local Cluster ({info.hostname or 'SLURM'})",
        host=info.hostname,
        username=info.username,
        scheduler="SLURM",
        remote_base_dir="~/autochemy_jobs",
        connection="local",
        notes=f"Auto-detected local SLURM cluster ({note_detail})",
    )
    store.upsert(prof)
    return prof


@dataclass
class QueueJob:
    job_id: str
    name: str = ""
    state: str = UNKNOWN
    raw_state: str = ""
    partition: str = ""
    elapsed: str = ""
    time_limit: str = ""
    nodes: str = ""
    cpus: str = ""
    nodelist: str = ""
    work_dir: str = ""
    reason: str = ""
    user: str = ""
    profile: str = ""


# --------------------------------------------------------------------------
# Cluster profiles
# --------------------------------------------------------------------------

@dataclass
class ClusterProfile:
    name: str
    host: str = ""
    username: str = ""
    port: int = 22
    key_path: str = ""
    scheduler: str = "SLURM"
    remote_base_dir: str = "~/autochemy_jobs"
    # Extra text added before every scheduler command, e.g.
    # "source /etc/profile; module load slurm"
    pre_command: str = ""
    # Only for scheduler == "Custom". Placeholders: {script} {job_id} {dir}
    submit_cmd: str = ""
    status_cmd: str = ""
    cancel_cmd: str = ""
    job_id_regex: str = r"(\d+(?:\.[\w.-]+)?)"
    # "ssh" = connect over SSH, "local" = run on this computer
    connection: str = "ssh"
    notes: str = ""
    # Optional jump host chain (comma-separated, e.g. "kiel" or "user@jump1:22,jump2")
    proxy_jump: str = ""
    # "auto" (ProxyJump local key -> remote hop fallback -> interactive),
    # "proxy_jump" (direct-tcpip tunnel only), or "remote_hop" (jump server's SSH client/keys)
    jump_mode: str = "auto"
    # Optional alias defined on the last jump server's ~/.ssh/config (e.g. "oxyflame")
    remote_alias: str = ""

    def hop_list(self) -> List[str]:
        raw = (self.proxy_jump or "").strip()
        if not raw or raw.lower() == "none":
            return []
        return [tok.strip() for tok in raw.split(",") if tok.strip() and tok.strip().lower() != "none"]

    def hop_depth(self) -> int:
        return 1 + len(self.hop_list())

    def hop_path_label(self) -> str:
        hops = self.hop_list()
        if not hops:
            return "Direct (D1)"
        target = self.name or self.host or "?"
        return f"D{len(hops) + 1}: {' -> '.join(hops + [target])}"

    def validate(self) -> List[str]:
        problems = []
        if not self.name.strip():
            problems.append("Give the cluster a name.")
        if self.connection == "ssh":
            if not self.host.strip():
                problems.append("Host (address of the HPC login node) is required.")
            if not self.username.strip():
                problems.append("Username is required.")
            if not (1 <= int(self.port or 0) <= 65535):
                problems.append("Port must be between 1 and 65535.")
            if self.jump_mode and self.jump_mode not in JUMP_MODES:
                problems.append(f"Jump mode must be one of: {', '.join(JUMP_MODES)}.")
            if self.hop_depth() > MAX_HOP_DEPTH:
                problems.append(f"SSH jump chain exceeds maximum depth ({MAX_HOP_DEPTH}).")
        if self.scheduler not in SCHEDULERS:
            problems.append(f"Scheduler must be one of: {', '.join(SCHEDULERS)}.")
        if self.scheduler == "Custom":
            if "{script}" not in self.submit_cmd:
                problems.append("Custom submit command must contain {script}.")
            if "{job_id}" not in self.status_cmd:
                problems.append("Custom status command must contain {job_id}.")
        if not self.remote_base_dir.strip():
            problems.append("Remote job folder is required.")
        return problems

    def label(self) -> str:
        if self.connection == "local":
            return f"{self.name}  (this computer, {self.scheduler})"
        hops = self.hop_list()
        if hops:
            via = " -> ".join(hops)
            return f"{self.name}  ({self.username}@{self.host} via {via} [D{len(hops) + 1}], {self.scheduler})"
        return f"{self.name}  ({self.username}@{self.host}, {self.scheduler})"

    @classmethod
    def from_dict(cls, data: dict) -> "ClusterProfile":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in (data or {}).items() if k in known}
        # never load secrets even if someone hand-edited the file
        prof = cls(**clean)
        try:
            prof.port = int(prof.port or 22)
        except (TypeError, ValueError):
            prof.port = 22
        prof.proxy_jump = str(prof.proxy_jump or "").strip()
        jm = str(prof.jump_mode or "auto").strip().lower()
        prof.jump_mode = jm if jm in JUMP_MODES else "auto"
        prof.remote_alias = str(prof.remote_alias or "").strip()
        return prof

    def to_dict(self) -> dict:
        return asdict(self)


class ProfileStore:
    def __init__(self, path: str = PROFILES_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.profiles: Dict[str, ClusterProfile] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            raw = _read_json(self.path, {})
            items = raw.get("profiles", raw) if isinstance(raw, dict) else {}
            self.profiles = {}
            if isinstance(items, dict):
                for name, data in items.items():
                    if isinstance(data, dict):
                        data = dict(data)
                        data.setdefault("name", name)
                        prof = ClusterProfile.from_dict(data)
                        self.profiles[prof.name] = prof

    def save(self) -> None:
        with self._lock:
            payload = {
                "version": 1,
                "profiles": {n: p.to_dict() for n, p in sorted(self.profiles.items())},
            }
            _atomic_write_json(self.path, payload)

    def names(self) -> List[str]:
        with self._lock:
            return sorted(self.profiles)

    def get(self, name: str) -> Optional[ClusterProfile]:
        with self._lock:
            return self.profiles.get(name)

    def upsert(self, profile: ClusterProfile, old_name: Optional[str] = None) -> None:
        problems = profile.validate()
        if problems:
            raise HPCError("\n".join(problems))
        with self._lock:
            if old_name and old_name != profile.name:
                self.profiles.pop(old_name, None)
            self.profiles[profile.name] = profile
            self.save()

    def delete(self, name: str) -> None:
        with self._lock:
            self.profiles.pop(name, None)
            self.save()

    def find(self, host: str, username: str) -> Optional[ClusterProfile]:
        host, username = (host or "").strip().lower(), (username or "").strip()
        with self._lock:
            for p in self.profiles.values():
                if p.host.strip().lower() == host and p.username.strip() == username:
                    return p
        return None


# --------------------------------------------------------------------------
# Connections
# --------------------------------------------------------------------------

@dataclass
class RemoteEntry:
    name: str
    path: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0


# prompt(text, secret) -> str  (None/"" means the user cancelled)
PromptFn = Callable[[str, bool], Optional[str]]
# confirm(text) -> bool
ConfirmFn = Callable[[str], bool]


class Connection:
    """Interface shared by SSHConnection and LocalConnection."""

    def run(self, command: str, timeout: float = 120) -> Tuple[int, str, str]:
        raise NotImplementedError

    def home(self) -> str:
        raise NotImplementedError

    def mkdir_p(self, path: str) -> None:
        rc, _out, err = self.run(f"mkdir -p {shlex.quote(path)}")
        if rc != 0:
            raise HPCError(f"Could not create folder {path}:\n{err.strip()}")

    def put_bytes(self, remote_path: str, data: bytes, mode: Optional[int] = None) -> None:
        raise NotImplementedError

    def listdir(self, path: str) -> List[RemoteEntry]:
        raise NotImplementedError

    def read_tail(self, path: str, max_bytes: int) -> Tuple[bytes, int]:
        """Return (last max_bytes of file, total size)."""
        raise NotImplementedError

    def get_file(self, remote_path: str, local_path: str,
                 progress: Optional[Callable[[int, int], None]] = None) -> None:
        raise NotImplementedError

    def is_alive(self) -> bool:
        return True

    def close(self) -> None:
        pass

    # helpers -------------------------------------------------------------
    def expand(self, path: str) -> str:
        path = (path or "").strip()
        if path == "~":
            return self.home()
        if path.startswith("~/"):
            return posixpath.join(self.home(), path[2:])
        return path


class LocalConnection(Connection):
    """Runs everything on this computer (login-node use, and tests)."""

    def __init__(self, env: Optional[Dict[str, str]] = None):
        self.env = env

    def run(self, command: str, timeout: float = 120) -> Tuple[int, str, str]:
        bash = shutil.which("bash") or "/bin/sh"
        try:
            proc = subprocess.run(
                [bash, "-lc", command] if bash.endswith("bash") else [bash, "-c", command],
                capture_output=True, text=True, timeout=timeout,
                env=self.env,
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"Command timed out after {timeout:.0f}s"
        return proc.returncode, proc.stdout, proc.stderr

    def home(self) -> str:
        return os.path.expanduser("~")

    def mkdir_p(self, path: str) -> None:
        os.makedirs(self.expand(path), exist_ok=True)

    def put_bytes(self, remote_path: str, data: bytes, mode: Optional[int] = None) -> None:
        remote_path = self.expand(remote_path)
        os.makedirs(os.path.dirname(remote_path) or ".", exist_ok=True)
        with open(remote_path, "wb") as fh:
            fh.write(data)
        if mode is not None:
            os.chmod(remote_path, mode)

    def listdir(self, path: str) -> List[RemoteEntry]:
        path = self.expand(path)
        out = []
        for name in os.listdir(path):
            full = os.path.join(path, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            out.append(RemoteEntry(name, full, _stat.S_ISDIR(st.st_mode), st.st_size, st.st_mtime))
        return out

    def read_tail(self, path: str, max_bytes: int) -> Tuple[bytes, int]:
        path = self.expand(path)
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            return fh.read(), size

    def get_file(self, remote_path, local_path, progress=None) -> None:
        remote_path = self.expand(remote_path)
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        shutil.copy2(remote_path, local_path)
        if progress:
            size = os.path.getsize(local_path)
            progress(size, size)


def _paramiko():
    try:
        import paramiko  # type: ignore
        return paramiko
    except Exception as exc:  # pragma: no cover - depends on install
        raise HPCError(
            "The 'paramiko' package is needed for HPC connections.\n"
            "Install it with:  python -m pip install paramiko\n"
            f"(details: {exc})"
        )


def host_key_fingerprint(key) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def parse_jump_spec(spec: str) -> Tuple[str, str, int]:
    """Parse '[user@]host[:port]' (or '[user@][ipv6]:port') -> (username, host, port)."""
    raw = (spec or "").strip()
    user = ""
    if "@" in raw:
        user, raw = raw.split("@", 1)
        user = user.strip()
        raw = raw.strip()
    port = 22
    host = raw
    if raw.startswith("["):
        m = re.match(r"^\[([^\]]+)\](?::(\d+))?$", raw)
        if m:
            host = m.group(1).strip()
            if m.group(2):
                try:
                    p = int(m.group(2))
                    if 1 <= p <= 65535:
                        port = p
                except ValueError:
                    pass
    elif raw.count(":") == 1:
        h_part, p_part = raw.rsplit(":", 1)
        if p_part.isdigit():
            p = int(p_part)
            if 1 <= p <= 65535:
                host, port = h_part.strip(), p
    return user, host, port


def _parse_local_ssh_config_map(ssh_dir: Optional[str] = None) -> Dict[str, dict]:
    """Lightweight ~/.ssh/config lookup map keyed by lowercase alias -> option dict."""
    import glob as _glob

    root = os.path.expanduser(ssh_dir) if ssh_dir else os.path.expanduser("~/.ssh")
    cfg_path = os.path.join(root, "config")
    visited: set = set()

    def _read_lines(path: str) -> List[str]:
        real = os.path.realpath(path)
        if real in visited or not os.path.isfile(path):
            return []
        visited.add(real)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                raw_lines = fh.readlines()
        except OSError:
            return []
        out: List[str] = []
        for ln in raw_lines:
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            m_inc = re.match(r"^include\s*(?:=|\s)\s*(.+)$", s, re.I)
            if m_inc:
                try:
                    pats = shlex.split(m_inc.group(1))
                except ValueError:
                    pats = m_inc.group(1).split()
                for pat in pats:
                    fp = os.path.expanduser(pat)
                    if not os.path.isabs(fp):
                        fp = os.path.join(root, fp)
                    for match in sorted(_glob.glob(fp)):
                        if os.path.isfile(match):
                            out.extend(_read_lines(match))
                continue
            out.append(ln)
        return out

    lines = _read_lines(cfg_path)
    if not lines:
        return {}

    blocks: List[Tuple[List[str], Dict[str, str]]] = []
    cur_aliases: List[str] = []
    cur_opts: Dict[str, str] = {}
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        # Strip inline comment outside quotes
        out_chars: List[str] = []
        in_q = ""
        for ch in s:
            if ch in ('"', "'") and not in_q:
                in_q = ch
            elif ch == in_q:
                in_q = ""
            elif ch == "#" and not in_q:
                break
            out_chars.append(ch)
        cleaned = "".join(out_chars).strip()
        m = re.match(r"^([A-Za-z][A-Za-z0-9]*)\s*(?:=|\s)\s*(.+)$", cleaned)
        if not m:
            continue
        k, v = m.group(1).lower(), m.group(2).strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        if k == "host":
            if cur_aliases:
                blocks.append((cur_aliases, cur_opts))
            try:
                cur_aliases = [a for a in shlex.split(v) if a]
            except ValueError:
                cur_aliases = [a for a in v.split() if a]
            cur_opts = {}
        elif k == "match":
            if cur_aliases:
                blocks.append((cur_aliases, cur_opts))
            cur_aliases = []
            cur_opts = {}
        elif cur_aliases:
            cur_opts.setdefault(k, v)
    if cur_aliases:
        blocks.append((cur_aliases, cur_opts))

    result: Dict[str, dict] = {}
    for aliases, opts in blocks:
        for alias in aliases:
            if any(ch in alias for ch in ("*", "?", "!")):
                continue
            key = alias.lower()
            if key in result:
                continue
            ident = opts.get("identityfile", "")
            if ident:
                if ident.startswith("~"):
                    ident = os.path.expanduser(ident)
                elif not os.path.isabs(ident):
                    ident = os.path.join(root, ident)
            try:
                port = int(opts.get("port", "22"))
            except ValueError:
                port = 22
            if not (1 <= port <= 65535):
                port = 22
            result[key] = {
                "name": alias,
                "host": opts.get("hostname", "") or alias,
                "username": opts.get("user", ""),
                "port": port,
                "key_path": ident,
                "proxy_jump": opts.get("proxyjump", ""),
                "jump_mode": "auto",
                "remote_alias": "",
            }
    return result


def _lookup_hop_info(alias_or_host: str, ssh_dir: Optional[str] = None) -> Optional[dict]:
    """Look up a jump hop by alias or hostname across AutoChemy stores and ~/.ssh/config."""
    needle = (alias_or_host or "").strip().lower()
    if not needle:
        return None

    # 1) Saved AutoChemy SSH connections (includes saved remote hops)
    ssh_json = os.path.join(USER_DATA_DIR, "ssh_connections.json")
    raw_ssh = _read_json(ssh_json, {})
    if isinstance(raw_ssh, dict):
        for bucket_key in ("hosts", "remote_hops"):
            bucket = raw_ssh.get(bucket_key, {})
            if isinstance(bucket, dict):
                for name, data in bucket.items():
                    if not isinstance(data, dict):
                        continue
                    h_name = str(data.get("name") or name).strip()
                    h_host = str(data.get("host") or "").strip()
                    if h_name.lower() == needle or h_host.lower() == needle:
                        return {
                            "name": h_name,
                            "host": h_host or h_name,
                            "username": str(data.get("username") or "").strip(),
                            "port": int(data.get("port") or 22),
                            "key_path": str(data.get("key_path") or "").strip(),
                            "proxy_jump": str(data.get("proxy_jump") or "").strip(),
                            "jump_mode": str(data.get("jump_mode") or "auto").strip() or "auto",
                            "remote_alias": str(data.get("remote_alias") or "").strip(),
                        }

    # 2) Job Manager cluster profiles
    raw_profs = _read_json(PROFILES_PATH, {})
    items = raw_profs.get("profiles", raw_profs) if isinstance(raw_profs, dict) else {}
    if isinstance(items, dict):
        for name, data in items.items():
            if not isinstance(data, dict) or data.get("connection") == "local":
                continue
            p_name = str(data.get("name") or name).strip()
            p_host = str(data.get("host") or "").strip()
            if p_name.lower() == needle or p_host.lower() == needle:
                return {
                    "name": p_name,
                    "host": p_host or p_name,
                    "username": str(data.get("username") or "").strip(),
                    "port": int(data.get("port") or 22),
                    "key_path": str(data.get("key_path") or "").strip(),
                    "proxy_jump": str(data.get("proxy_jump") or "").strip(),
                    "jump_mode": str(data.get("jump_mode") or "auto").strip() or "auto",
                    "remote_alias": str(data.get("remote_alias") or "").strip(),
                }

    # 3) ~/.ssh/config
    cfg_map = _parse_local_ssh_config_map(ssh_dir)
    if needle in cfg_map:
        return dict(cfg_map[needle])
    for info in cfg_map.values():
        if str(info.get("host") or "").lower() == needle:
            return dict(info)
    return None


def resolve_jump_chain(
    profile: ClusterProfile,
    *,
    max_depth: int = MAX_HOP_DEPTH,
    ssh_dir: Optional[str] = None,
) -> List[ClusterProfile]:
    """Expand profile.proxy_jump into an ordered list of jump ClusterProfiles with cycle detection."""
    raw_hops = profile.hop_list()
    if not raw_hops:
        return []

    fallback_user = (profile.username or os.environ.get("USER") or getpass.getuser() or "").strip()
    chain: List[ClusterProfile] = []
    seen_targets: set = set()
    seen_aliases: set = set()
    trail: List[str] = []

    target_key = ((profile.host or "").strip().lower(), int(profile.port or 22))
    target_alias = (profile.name or "").strip().lower()

    def _expand_spec(spec: str, stack: List[str]) -> None:
        user_o, host_o, port_o = parse_jump_spec(spec)
        if not host_o:
            return
        info = _lookup_hop_info(host_o, ssh_dir=ssh_dir)
        alias_l = (info["name"] if info else host_o).strip().lower()
        res_host = (info["host"] if info else host_o).strip()
        res_user = user_o or (info["username"] if info else "") or fallback_user
        res_port = port_o if (":" in spec and port_o != 22) else (int(info["port"]) if info else port_o)
        res_key = (info["key_path"] if info else "").strip()
        res_mode = (info["jump_mode"] if info else "auto").strip() or "auto"
        res_ralias = (info["remote_alias"] if info else "").strip()
        sub_jump = (info["proxy_jump"] if info else "").strip()

        node_key = (res_host.lower(), int(res_port))
        if node_key == target_key or (target_alias and alias_l == target_alias):
            raise HPCError(
                f"SSH jump loop detected: {' -> '.join(trail + [alias_l])} cycles back to target '{profile.name or profile.host}'."
            )
        if alias_l in stack or node_key in seen_targets:
            # Already expanded earlier in an explicit multi-hop spec (e.g. "kiel,oxyflame" where oxyflame has ProxyJump kiel):
            # if it's in the active recursion stack, that's a real cycle; otherwise skip duplicate prefix safely.
            if alias_l in stack:
                raise HPCError(f"SSH jump loop detected: {' -> '.join(stack + [alias_l])}.")
            return

        if sub_jump and sub_jump.lower() != "none":
            for sub in [x.strip() for x in sub_jump.split(",") if x.strip()]:
                _expand_spec(sub, stack + [alias_l])

        if node_key in seen_targets or alias_l in seen_aliases:
            return

        if len(chain) + 2 > max_depth:
            raise HPCError(
                f"SSH jump chain exceeds maximum depth ({max_depth}): "
                f"{' -> '.join(trail + [alias_l, profile.name or profile.host])}."
            )

        hop_prof = ClusterProfile(
            name=(info["name"] if info else host_o),
            host=res_host,
            username=res_user,
            port=res_port,
            key_path=res_key,
            connection="ssh",
            jump_mode=res_mode,
            remote_alias=res_ralias,
        )
        chain.append(hop_prof)
        seen_targets.add(node_key)
        seen_aliases.add(alias_l)
        trail.append(hop_prof.name)

    for hop_spec in raw_hops:
        _expand_spec(hop_spec, [])

    return chain


_REMOTE_HOP_SSH_OPTS = (
    "-o BatchMode=yes -o LogLevel=ERROR "
    "-o StrictHostKeyChecking=accept-new -o ConnectTimeout={timeout}"
)


def _format_hop_target_args(target: str, user: str = "", port: int = 22) -> str:
    parts: List[str] = []
    if int(port or 22) != 22:
        parts.extend(["-p", str(int(port))])
    dest = f"{user}@{target}" if user else target
    parts.append(shlex.quote(dest))
    return " ".join(parts)


def _build_remote_hop_sftp_cmd(
    targets: Sequence[Tuple[str, str, int]],
    connect_timeout: float = 10.0,
) -> str:
    """Build an inside-out nested ssh command that invokes SFTP on the final hop."""
    if not targets:
        raise HPCError("Remote hop target list cannot be empty.")
    t_sec = max(3, int(round(connect_timeout)))
    opts = _REMOTE_HOP_SSH_OPTS.format(timeout=t_sec)
    last_t, last_u, last_p = targets[-1]
    cmd = f"ssh -T -e none {opts} {_format_hop_target_args(last_t, last_u, last_p)} -s sftp"
    for hop_t, hop_u, hop_p in reversed(targets[:-1]):
        cmd = f"ssh -T -e none {opts} {_format_hop_target_args(hop_t, hop_u, hop_p)} -- {shlex.quote(cmd)}"
    return cmd


def _build_remote_hop_exec_cmd(
    targets: Sequence[Tuple[str, str, int]],
    command: str,
    connect_timeout: float = 10.0,
) -> str:
    """Build an inside-out nested ssh command that runs `bash -lc <command>` on the final hop."""
    if not targets:
        return "bash -lc " + shlex.quote(command)
    t_sec = max(3, int(round(connect_timeout)))
    opts = _REMOTE_HOP_SSH_OPTS.format(timeout=t_sec)
    inner = "bash -lc " + shlex.quote(command)
    for hop_t, hop_u, hop_p in reversed(targets):
        inner = f"ssh -T {opts} {_format_hop_target_args(hop_t, hop_u, hop_p)} -- {shlex.quote(inner)}"
    return inner


def _remote_hop_candidates(profile: ClusterProfile) -> List[Tuple[str, str, int]]:
    """Return ordered (target, user, port) candidates to try on the jump server."""
    cands: List[Tuple[str, str, int]] = []
    seen: set = set()

    def _push(target: str, user: str, port: int) -> None:
        t = (target or "").strip()
        u = (user or "").strip()
        p = int(port or 22)
        if not t:
            return
        key = (t.lower(), u, p)
        if key not in seen:
            seen.add(key)
            cands.append((t, u, p))

    # 1) Explicit alias defined on the jump server's ~/.ssh/config (uses its User/IdentityFile)
    if profile.remote_alias and not any(ch.isspace() for ch in profile.remote_alias):
        _push(profile.remote_alias, "", 22)
    # 2) Entry nickname if it looks like an SSH config alias (e.g. "oxyflame")
    pname = (profile.name or "").strip()
    if pname and not any(ch.isspace() for ch in pname) and pname.lower() != (profile.host or "").strip().lower():
        _push(pname, "", 22)
    # 3) Explicit user@host[:port] fallback
    _push(profile.host, profile.username, int(profile.port or 22))
    return cands


class SSHConnection(Connection):
    """SSH + SFTP over Paramiko with optional multi-hop ProxyJump & Remote-Hop support."""

    def __init__(self, profile: ClusterProfile, prompt: Optional[PromptFn] = None,
                 confirm: Optional[ConfirmFn] = None, known_hosts_path: str = KNOWN_HOSTS_PATH,
                 connect_timeout: float = 12.0, io_timeout: float = 15.0,
                 ssh_dir: Optional[str] = None):
        self.profile = profile
        self.prompt = prompt
        self.confirm = confirm
        self.known_hosts_path = known_hosts_path
        self.connect_timeout = float(connect_timeout)
        self.io_timeout = float(io_timeout)
        self._ssh_dir = ssh_dir
        self._transport = None
        self._base_transport = None
        self._sftp = None
        self._sftp_chan = None
        self._jump_conns: List["SSHConnection"] = []
        self._remote_hop_targets: List[Tuple[str, str, int]] = []
        self.active_mode: str = "direct"   # "direct" | "proxy_jump" | "remote_hop"
        self.hop_chain: List[str] = []
        self._home: Optional[str] = None
        self._lock = threading.RLock()

    @property
    def hop_depth(self) -> int:
        return max(1, len(self.hop_chain) or self.profile.hop_depth())

    # -- connect -----------------------------------------------------------
    def connect(self) -> "SSHConnection":
        p = self.profile
        if p.hop_list():
            return self._connect_via_jumps()
        return self._connect_direct(sock=None)

    def _connect_direct(
        self,
        sock=None,
        *,
        allow_interactive: bool = True,
        mode: str = "direct",
        hop_chain: Optional[List[str]] = None,
    ) -> "SSHConnection":
        paramiko = _paramiko()
        p = self.profile
        host, port, user = p.host.strip(), int(p.port or 22), p.username.strip()
        if sock is None:
            try:
                sock = socket.create_connection((host, port), timeout=self.connect_timeout)
            except OSError as exc:
                raise HPCError(
                    f"Cannot reach {host}:{port} ({exc}).\n"
                    "Check the address, your network, and whether a VPN is needed."
                ) from exc
        transport = paramiko.Transport(sock)
        hs_timeout = min(20.0, max(10.0, float(self.connect_timeout)))
        transport.banner_timeout = hs_timeout
        try:
            transport.start_client(timeout=hs_timeout)
            self._verify_host_key(transport, host, port)
            self._authenticate(transport, user, allow_interactive=allow_interactive)
        except Exception:
            transport.close()
            raise
        transport.set_keepalive(15)
        self._transport = transport
        self._base_transport = transport
        self._remote_hop_targets = []
        sftp = paramiko.SFTPClient.from_transport(transport)
        try:
            chan = sftp.get_channel()
            if chan is not None:
                chan.settimeout(self.io_timeout)
            self._sftp_chan = chan
        except Exception:
            pass
        self._sftp = sftp
        self.active_mode = mode
        self.hop_chain = list(hop_chain) if hop_chain else [p.name or host]
        return self

    def _open_remote_hop_sftp(
        self,
        base_transport,
        targets: Sequence[Tuple[str, str, int]],
    ) -> Tuple[object, object, str]:
        """Open a Paramiko SFTPClient tunnelled over chained remote `ssh ... -s sftp`."""
        paramiko = _paramiko()
        cmd = _build_remote_hop_sftp_cmd(targets, connect_timeout=self.connect_timeout)
        chan = base_transport.open_session(timeout=self.connect_timeout)
        chan.settimeout(max(self.connect_timeout, self.io_timeout))
        try:
            chan.exec_command(cmd)
            sftp = paramiko.SFTPClient(chan)
            # Verify the SFTP session is truly alive by resolving "."
            home = sftp.normalize(".")
            chan.settimeout(self.io_timeout)
            return sftp, chan, home
        except Exception as exc:
            stderr_txt = ""
            try:
                time.sleep(0.05)
                if chan.recv_stderr_ready():
                    stderr_txt = chan.recv_stderr(4096).decode("utf-8", "replace").strip()
            except Exception:
                pass
            try:
                chan.close()
            except Exception:
                pass
            detail = stderr_txt or str(exc)
            raise HPCError(f"Remote hop SSH failed: {detail}") from exc

    def _connect_step_via_parent(
        self,
        parent: "SSHConnection",
        target_prof: ClusterProfile,
        *,
        allow_interactive: bool = True,
    ) -> "SSHConnection":
        """Connect to target_prof through an already-connected parent SSHConnection."""
        child = SSHConnection(
            target_prof,
            prompt=self.prompt,
            confirm=self.confirm,
            known_hosts_path=self.known_hosts_path,
            connect_timeout=self.connect_timeout,
            io_timeout=self.io_timeout,
            ssh_dir=self._ssh_dir,
        )
        chain_names = list(parent.hop_chain) + [target_prof.name or target_prof.host]
        mode = (target_prof.jump_mode or "auto").strip().lower()

        def _try_direct_tcpip(interactive: bool) -> "SSHConnection":
            host = target_prof.host.strip()
            port = int(target_prof.port or 22)
            try:
                chan = parent._transport.open_channel(
                    "direct-tcpip",
                    (host, port),
                    ("127.0.0.1", 0),
                    timeout=self.connect_timeout,
                )
            except Exception as exc:
                raise HPCError(
                    f"Cannot tunnel through {parent.profile.name or parent.profile.host} "
                    f"to {host}:{port} ({exc})."
                ) from exc
            try:
                return child._connect_direct(
                    sock=chan,
                    allow_interactive=interactive,
                    mode="proxy_jump",
                    hop_chain=chain_names,
                )
            except Exception:
                try:
                    chan.close()
                except Exception:
                    pass
                raise

        def _try_remote_hop() -> "SSHConnection":
            base_t = parent._base_transport or parent._transport
            if base_t is None or not base_t.is_active():
                raise HPCError("Parent jump SSH transport is not active.")
            prefix = list(parent._remote_hop_targets)
            last_err: Optional[Exception] = None
            for cand in _remote_hop_candidates(target_prof):
                targets = prefix + [cand]
                try:
                    sftp, sftp_chan, home = self._open_remote_hop_sftp(base_t, targets)
                    child._transport = None
                    child._base_transport = base_t
                    child._remote_hop_targets = targets
                    child._sftp = sftp
                    child._sftp_chan = sftp_chan
                    child._home = home
                    child.active_mode = "remote_hop"
                    child.hop_chain = chain_names
                    return child
                except Exception as exc:
                    last_err = exc
            raise HPCError(
                f"Remote hop from {parent.profile.name or parent.profile.host} to "
                f"{target_prof.name or target_prof.host} failed ({last_err})."
            ) from last_err

        # If the parent itself is already a remote_hop connection (Depth 3+),
        # we don't have a direct Paramiko Transport to the parent, so extend remote_hop.
        if parent.active_mode == "remote_hop" or parent._transport is None:
            return _try_remote_hop()

        if mode == "remote_hop":
            return _try_remote_hop()

        if mode == "proxy_jump":
            return _try_direct_tcpip(interactive=allow_interactive)

        # mode == "auto":
        # 1) Try passwordless local-key ProxyJump (direct-tcpip) first.
        direct_err: Optional[Exception] = None
        tunnel_reachable = True
        try:
            return _try_direct_tcpip(interactive=False)
        except HostKeyChanged:
            raise
        except Exception as exc:
            direct_err = exc
            if "Cannot tunnel through" in str(exc):
                tunnel_reachable = False

        # 2) Fall back to jump server's own SSH client & keys (remote_hop).
        hop_err: Optional[Exception] = None
        try:
            return _try_remote_hop()
        except Exception as exc:
            hop_err = exc

        # 3) If both passwordless paths failed and interactive prompting is allowed,
        #    prompt for password/OTP over direct-tcpip ProxyJump.
        if allow_interactive and self.prompt is not None and tunnel_reachable:
            return _try_direct_tcpip(interactive=True)

        if self.prompt is None and isinstance(direct_err, AuthCancelled):
            raise AuthCancelled(
                f"Neither local SSH key nor remote key on {parent.profile.name or parent.profile.host} "
                f"logged into {target_prof.name or target_prof.host} without a password. "
                f"({hop_err or direct_err})"
            )
        raise HPCError(
            f"Could not connect to {target_prof.name or target_prof.host} via "
            f"{' -> '.join(parent.hop_chain)}.\n"
            f"ProxyJump: {direct_err}\nRemote hop: {hop_err}"
        )

    def _connect_via_jumps(self) -> "SSHConnection":
        jump_profiles = resolve_jump_chain(self.profile, ssh_dir=self._ssh_dir)
        if not jump_profiles:
            return self._connect_direct(sock=None)

        opened: List[SSHConnection] = []
        try:
            # Hop 1: direct connection to the first jump server
            first = SSHConnection(
                jump_profiles[0],
                prompt=self.prompt,
                confirm=self.confirm,
                known_hosts_path=self.known_hosts_path,
                connect_timeout=self.connect_timeout,
                io_timeout=self.io_timeout,
                ssh_dir=self._ssh_dir,
            )._connect_direct(sock=None)
            opened.append(first)
            cur = first

            # Intermediate hops (Depth 2 .. N-1)
            for hop_prof in jump_profiles[1:]:
                nxt = self._connect_step_via_parent(cur, hop_prof, allow_interactive=True)
                opened.append(nxt)
                cur = nxt

            # Final target hop (Depth N)
            final = self._connect_step_via_parent(cur, self.profile, allow_interactive=True)
        except Exception:
            for c in reversed(opened):
                c.close()
            raise

        # Adopt the final connection's live handles and retain jump_conns for cleanup.
        self._jump_conns = opened
        self._transport = final._transport
        self._base_transport = final._base_transport
        self._sftp = final._sftp
        self._sftp_chan = final._sftp_chan
        self._remote_hop_targets = list(final._remote_hop_targets)
        self._home = final._home
        self.active_mode = final.active_mode
        self.hop_chain = list(final.hop_chain)
        return self

    def _host_id(self, host: str, port: int) -> str:
        return host if port == 22 else f"[{host}]:{port}"

    def _verify_host_key(self, transport, host: str, port: int) -> None:
        paramiko = _paramiko()
        key = transport.get_remote_server_key()
        host_id = self._host_id(host, port)
        stores = []
        sys_known = os.path.expanduser("~/.ssh/known_hosts")
        for path in (sys_known, self.known_hosts_path):
            if os.path.isfile(path):
                try:
                    stores.append(paramiko.HostKeys(path))
                except Exception:
                    pass
        known_any = False
        for hk in stores:
            entry = hk.lookup(host_id)
            if not entry:
                continue
            known_any = True
            stored = entry.get(key.get_name())
            if stored is not None:
                if stored.asbytes() == key.asbytes():
                    return
                raise HostKeyChanged(
                    f"The host key for {host_id} has CHANGED.\n"
                    f"New fingerprint: {host_key_fingerprint(key)}\n\n"
                    "This can mean the cluster was reinstalled, or that someone is "
                    "intercepting the connection. Confirm with your HPC admins, then "
                    "use 'Forget host key' on this cluster to trust the new key."
                )
        # Not known yet (or only other key types known): trust on first use.
        msg = (
            f"First connection to {host_id}.\n"
            f"Host key ({key.get_name()}): {host_key_fingerprint(key)}\n\n"
            "Trust this host and remember its key?"
        )
        if known_any:
            msg = msg.replace("First connection to", "New key type offered by")
        if self.confirm is not None and not self.confirm(msg):
            raise AuthCancelled("Host key not trusted - connection cancelled.")
        hk = paramiko.HostKeys()
        if os.path.isfile(self.known_hosts_path):
            try:
                hk.load(self.known_hosts_path)
            except Exception:
                pass
        hk.add(host_id, key.get_name(), key)
        os.makedirs(os.path.dirname(self.known_hosts_path), exist_ok=True)
        hk.save(self.known_hosts_path)

    def _ask(self, text: str, secret: bool) -> str:
        if self.prompt is None:
            raise AuthCancelled("A password/OTP is required but no prompt is available.")
        answer = self.prompt(text, secret)
        if answer is None:
            raise AuthCancelled("Login cancelled.")
        return answer

    def _load_key(self, path: str):
        paramiko = _paramiko()
        key_classes = [getattr(paramiko, n) for n in
                       ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey") if hasattr(paramiko, n)]
        passphrase = None
        last_error = None
        for attempt in range(2):
            for cls in key_classes:
                try:
                    return cls.from_private_key_file(path, password=passphrase)
                except paramiko.PasswordRequiredException:
                    if attempt == 0:
                        passphrase = self._ask(f"Passphrase for key {os.path.basename(path)}:", True)
                        break
                except Exception as exc:
                    last_error = exc
            else:
                break
        raise HPCError(f"Could not read SSH key {path}: {last_error}. "
                       "If it is a PuTTY .ppk key, export it to OpenSSH format first.")

    def _authenticate(self, transport, user: str, allow_interactive: bool = True) -> None:
        paramiko = _paramiko()
        allowed: Optional[List[str]] = None

        def try_key(pkey) -> None:
            nonlocal allowed
            try:
                remaining = transport.auth_publickey(user, pkey)
                if remaining:
                    allowed = list(remaining)   # partial success (key + OTP)
            except paramiko.BadAuthenticationType as exc:
                allowed = list(exc.allowed_types)
            except paramiko.AuthenticationException:
                pass

        tried_paths = set()
        key_path = os.path.expanduser(self.profile.key_path.strip()) if self.profile.key_path else ""
        if key_path:
            if not os.path.isfile(key_path):
                raise HPCError(f"SSH key file not found: {key_path}")
            tried_paths.add(os.path.abspath(key_path))
            if allow_interactive:
                try_key(self._load_key(key_path))
            else:
                key_classes = [getattr(paramiko, n) for n in
                               ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey") if hasattr(paramiko, n)]
                for cls in key_classes:
                    try:
                        try_key(cls.from_private_key_file(key_path, password=None))
                        break
                    except Exception:
                        continue
        if not transport.is_authenticated() and (allowed is None or "publickey" in allowed):
            try:
                for agent_key in paramiko.Agent().get_keys():
                    try_key(agent_key)
                    if transport.is_authenticated() or allowed:
                        break
            except Exception:
                pass
        if not transport.is_authenticated() and (allowed is None or "publickey" in allowed):
            ssh_dir = os.path.expanduser(self._ssh_dir) if self._ssh_dir else os.path.expanduser("~/.ssh")
            cand_paths: List[str] = []
            for fname in ("id_ed25519", "autochemy_ed25519"):
                p_cand = os.path.join(ssh_dir, fname)
                if os.path.isfile(p_cand):
                    cand_paths.append(p_cand)
            extra_pub_stems: List[str] = []
            if os.path.isdir(ssh_dir):
                try:
                    for fname in sorted(os.listdir(ssh_dir)):
                        if not fname.endswith(".pub"):
                            continue
                        stem = fname[:-4]
                        if stem in ("id_ed25519", "autochemy_ed25519", "id_ecdsa", "id_rsa"):
                            continue
                        if os.path.isfile(os.path.join(ssh_dir, stem)):
                            extra_pub_stems.append(stem)
                except OSError:
                    pass
            for stem in extra_pub_stems:
                if "ed25519" in stem.lower():
                    cand_paths.append(os.path.join(ssh_dir, stem))
            for fname in ("id_ecdsa", "id_rsa"):
                p_cand = os.path.join(ssh_dir, fname)
                if os.path.isfile(p_cand):
                    cand_paths.append(p_cand)
            for stem in extra_pub_stems:
                if "ed25519" not in stem.lower():
                    cand_paths.append(os.path.join(ssh_dir, stem))
            key_classes = [getattr(paramiko, n) for n in
                           ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey") if hasattr(paramiko, n)]
            for path in cand_paths:
                abs_p = os.path.abspath(path)
                if abs_p in tried_paths:
                    continue
                tried_paths.add(abs_p)
                pkey = None
                for cls in key_classes:
                    try:
                        pkey = cls.from_private_key_file(path, password=None)
                        break
                    except Exception:
                        continue
                if pkey is None:
                    continue
                try_key(pkey)
                if transport.is_authenticated() or allowed:
                    break

        if transport.is_authenticated():
            return

        if allowed is None:
            try:
                transport.auth_none(user)
            except paramiko.BadAuthenticationType as exc:
                allowed = list(exc.allowed_types)
            except Exception:
                allowed = ["keyboard-interactive", "password"]
            if transport.is_authenticated():
                return

        if not allow_interactive:
            raise AuthCancelled("A password/OTP is required for direct SSH login.")

        if "keyboard-interactive" in allowed:
            def handler(title, instructions, prompt_list):
                answers = []
                for text, echo in prompt_list:
                    header = "\n".join(x for x in (title, instructions) if x)
                    question = (f"{header}\n{text}" if header else text).strip() or "Password:"
                    answers.append(self._ask(question, not echo))
                return answers
            try:
                transport.auth_interactive(user, handler)
            except paramiko.AuthenticationException as exc:
                if transport.is_authenticated():
                    return
                if "password" not in allowed:
                    raise HPCError(f"Login failed for {user}: {exc}")
            if transport.is_authenticated():
                return

        if "password" in allowed:
            pw = self._ask(f"Password for {user}@{self.profile.host}:", True)
            try:
                remaining = transport.auth_password(user, pw)
            except paramiko.AuthenticationException as exc:
                raise HPCError(f"Login failed for {user}: {exc}")
            if transport.is_authenticated():
                return
            if remaining and "keyboard-interactive" in remaining:
                transport.auth_interactive(user, lambda t, i, pl: [self._ask(p, not e) for p, e in pl])
                if transport.is_authenticated():
                    return

        raise HPCError(
            f"Could not log in as {user}. Server accepts: {', '.join(allowed or []) or 'unknown'}.\n"
            "Check the username and SSH key, or that your password/OTP is correct."
        )

    # -- operations --------------------------------------------------------
    def is_alive(self) -> bool:
        if self.active_mode == "remote_hop":
            t = self._base_transport
            chan = self._sftp_chan
            if t is None or not t.is_active() or not t.is_authenticated():
                return False
            if chan is None or getattr(chan, "closed", False) or chan.exit_status_ready():
                return False
            return True
        t = self._transport
        return bool(t is not None and t.is_active() and t.is_authenticated())

    def close(self) -> None:
        # Deliberately lock-free so cancelling/dropping a hung connection
        # immediately closes the socket/transport instead of deadlocking on _lock.
        sftp, sftp_chan, transport = self._sftp, self._sftp_chan, self._transport
        jump_conns = list(self._jump_conns)
        self._sftp = None
        self._sftp_chan = None
        self._transport = None
        self._base_transport = None
        self._remote_hop_targets = []
        self._jump_conns = []
        for obj in (sftp, sftp_chan, transport):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass
        for jc in reversed(jump_conns):
            try:
                jc.close()
            except Exception:
                pass

    def _need(self):
        if not self.is_alive():
            raise HPCError("Not connected (the SSH session ended). Connect again.")

    def open_exec_channel(self, command: str, timeout: float = 120, *, login_shell: bool = True):
        """Open a Paramiko exec channel (works for Direct, ProxyJump, and Remote Hop)."""
        self._need()
        shell_cmd = ("bash -lc " if login_shell else "sh -c ") + shlex.quote(command)
        if self.active_mode == "remote_hop":
            chan = self._base_transport.open_session()
            t_sec = max(3, int(round(min(self.connect_timeout, max(5.0, float(timeout))))))
            opts = _REMOTE_HOP_SSH_OPTS.format(timeout=t_sec)
            inner = shell_cmd
            for hop_t, hop_u, hop_p in reversed(self._remote_hop_targets):
                inner = f"ssh -T -e none {opts} {_format_hop_target_args(hop_t, hop_u, hop_p)} -- {shlex.quote(inner)}"
            exec_str = inner
        else:
            chan = self._transport.open_session()
            exec_str = shell_cmd
        chan.settimeout(timeout)
        chan.exec_command(exec_str)
        return chan

    def run(self, command: str, timeout: float = 120) -> Tuple[int, str, str]:
        chan = self.open_exec_channel(command, timeout=timeout, login_shell=True)
        try:
            out, err = bytearray(), bytearray()
            deadline = _now() + timeout
            while True:
                progressed = False
                while chan.recv_ready():
                    out += chan.recv(65536)
                    progressed = True
                while chan.recv_stderr_ready():
                    err += chan.recv_stderr(65536)
                    progressed = True
                if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
                    break
                if _now() > deadline:
                    return 124, out.decode("utf-8", "replace"), f"Command timed out after {timeout:.0f}s"
                if not progressed:
                    time.sleep(0.05)
            rc = chan.recv_exit_status()
            return rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        finally:
            chan.close()

    def home(self) -> str:
        if self._home is None:
            self._need()
            with self._lock:
                self._home = self._sftp.normalize(".")
        return self._home

    def put_bytes(self, remote_path: str, data: bytes, mode: Optional[int] = None) -> None:
        self._need()
        remote_path = self.expand(remote_path)
        with self._lock:
            with self._sftp.open(remote_path, "wb") as fh:
                fh.set_pipelined(True)
                fh.write(data)
            if mode is not None:
                self._sftp.chmod(remote_path, mode)

    def listdir(self, path: str) -> List[RemoteEntry]:
        self._need()
        path = self.expand(path)
        with self._lock:
            attrs = self._sftp.listdir_attr(path)
            entries: List[RemoteEntry] = []
            for a in attrs:
                full = posixpath.join(path, a.filename)
                mode = a.st_mode or 0
                size = a.st_size or 0
                mtime = a.st_mtime or 0
                if _stat.S_ISLNK(mode):
                    try:
                        st = self._sftp.stat(full)
                        mode = st.st_mode or mode
                        size = st.st_size if st.st_size is not None else size
                        mtime = st.st_mtime if st.st_mtime is not None else mtime
                    except OSError:
                        pass
                entries.append(RemoteEntry(a.filename, full, _stat.S_ISDIR(mode), size, mtime))
            return entries

    def read_tail(self, path: str, max_bytes: int) -> Tuple[bytes, int]:
        self._need()
        path = self.expand(path)
        with self._lock:
            size = self._sftp.stat(path).st_size or 0
            with self._sftp.open(path, "rb") as fh:
                if size > max_bytes:
                    fh.seek(size - max_bytes)
                fh.prefetch()
                return fh.read(), size

    def get_file(self, remote_path, local_path, progress=None) -> None:
        self._need()
        remote_path = self.expand(remote_path)
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        with self._lock:
            chan = None
            try:
                chan = self._sftp.get_channel() if self._sftp is not None else None
                if chan is not None:
                    chan.settimeout(max(self.io_timeout, 30.0))
            except Exception:
                chan = None
            # A download that breaks off must not look like a finished file, or replace a complete one
            part = local_path + ".part"
            try:
                self._sftp.get(remote_path, part, callback=progress)
                os.replace(part, local_path)
            except BaseException:
                try:
                    os.remove(part)
                except OSError:
                    pass
                raise
            finally:
                if chan is not None:
                    try:
                        chan.settimeout(self.io_timeout)
                    except Exception:
                        pass


class ConnectionPool:
    """One live connection per cluster profile, so OTP is asked once."""

    def __init__(self):
        self._conns: Dict[str, Connection] = {}
        self._host_locks: Dict[str, threading.RLock] = {}
        self._lock = threading.RLock()

    def _host_lock_for(self, name: str) -> threading.RLock:
        with self._lock:
            hl = self._host_locks.get(name)
            if hl is None:
                hl = threading.RLock()
                self._host_locks[name] = hl
            return hl

    def get(self, profile: ClusterProfile, prompt: Optional[PromptFn] = None,
            confirm: Optional[ConfirmFn] = None,
            connect_timeout: Optional[float] = None) -> Connection:
        # Hold only a per-host lock during connect() so an unreachable host
        # never blocks connections to other hosts or drop().
        hl = self._host_lock_for(profile.name)
        with hl:
            with self._lock:
                conn = self._conns.get(profile.name)
            if conn is not None and conn.is_alive():
                if not isinstance(conn, SSHConnection) or self._same_target(conn.profile, profile):
                    return conn
            if conn is not None:
                with self._lock:
                    if self._conns.get(profile.name) is conn:
                        self._conns.pop(profile.name, None)
                conn.close()
            if profile.connection == "local":
                conn = LocalConnection()
            else:
                kw = {}
                if connect_timeout is not None:
                    kw["connect_timeout"] = connect_timeout
                conn = SSHConnection(profile, prompt=prompt, confirm=confirm, **kw).connect()
            with self._lock:
                self._conns[profile.name] = conn
            return conn

    def run_with_reconnect(self, profile: ClusterProfile, fn: Callable[[Connection], object],
                           *, prompt: Optional[PromptFn] = None,
                           confirm: Optional[ConfirmFn] = None,
                           connect_timeout: Optional[float] = None):
        """Run fn(conn); if a reused connection failed due to stale socket, drop & retry once."""
        reused = self.is_connected(profile.name)
        conn = self.get(profile, prompt=prompt, confirm=confirm, connect_timeout=connect_timeout)
        try:
            return fn(conn)
        except Exception as exc:
            if not reused:
                raise
            if isinstance(exc, (AuthCancelled, HostKeyChanged, FileNotFoundError, PermissionError)):
                raise
            if not (is_connection_error(exc) or not conn.is_alive()):
                raise
            self.drop(profile.name)
            conn2 = self.get(profile, prompt=prompt, confirm=confirm, connect_timeout=connect_timeout)
            return fn(conn2)

    @staticmethod
    def _same_target(a: ClusterProfile, b: ClusterProfile) -> bool:
        return (
            a.host,
            a.username,
            int(a.port),
            a.key_path,
            a.proxy_jump,
            a.jump_mode,
            a.remote_alias,
        ) == (
            b.host,
            b.username,
            int(b.port),
            b.key_path,
            b.proxy_jump,
            b.jump_mode,
            b.remote_alias,
        )

    def is_connected(self, name: str) -> bool:
        # Lock-free on purpose: the UI thread calls this while a worker may be
        # holding a lock waiting for the user to type an OTP.
        conn = self._conns.get(name)
        return bool(conn and conn.is_alive())

    def drop(self, name: str) -> None:
        with self._lock:
            conn = self._conns.pop(name, None)
        if conn:
            conn.close()

    def close_all(self) -> None:
        with self._lock:
            names = list(self._conns)
        for n in names:
            self.drop(n)


def forget_host_key(profile: ClusterProfile, known_hosts_path: str = KNOWN_HOSTS_PATH) -> bool:
    """Remove the remembered key for this profile's host (AutoChemy's own file)."""
    if not os.path.isfile(known_hosts_path):
        return False
    host_id = profile.host if int(profile.port) == 22 else f"[{profile.host}]:{profile.port}"
    with open(known_hosts_path, "r", encoding="utf-8") as fh:
        lines = fh.readlines()
    keep = [ln for ln in lines if host_id not in ln.split(" ", 1)[0].split(",")]
    with open(known_hosts_path, "w", encoding="utf-8") as fh:
        fh.writelines(keep)
    return len(keep) != len(lines)


# --------------------------------------------------------------------------
# Schedulers
# --------------------------------------------------------------------------

class Scheduler:
    name = "base"

    def __init__(self, profile: ClusterProfile):
        self.profile = profile

    def _wrap(self, cmd: str) -> str:
        pre = (self.profile.pre_command or "").strip()
        return f"{pre}; {cmd}" if pre else cmd

    def submit_command(self, remote_dir: str, script: str) -> str:
        raise NotImplementedError

    def parse_job_id(self, stdout: str) -> str:
        raise NotImplementedError

    def status(self, conn: Connection, job_ids: Sequence[str]) -> Dict[str, Tuple[str, str]]:
        """Return {job_id: (normalised_state, raw_state)}. Missing id = unknown."""
        raise NotImplementedError

    def cancel_command(self, job_id: str) -> str:
        raise NotImplementedError

    def submit(self, conn: Connection, remote_dir: str, script: str) -> Tuple[str, str]:
        cmd = self._wrap(self.submit_command(remote_dir, script))
        rc, out, err = conn.run(cmd, timeout=120)
        if rc != 0:
            raise HPCError(f"Submission failed (exit {rc}).\n{(err or out).strip()}")
        job_id = self.parse_job_id(out)
        if not job_id:
            raise HPCError(f"Job was sent but no job ID was found in the reply:\n{(out + err).strip()}")
        return job_id, (out + err).strip()

    def cancel(self, conn: Connection, job_id: str) -> str:
        rc, out, err = conn.run(self._wrap(self.cancel_command(job_id)), timeout=60)
        if rc != 0:
            raise HPCError(f"Cancel failed (exit {rc}).\n{(err or out).strip()}")
        return (out + err).strip()


def _cd(remote_dir: str) -> str:
    return f"cd {shlex.quote(remote_dir)}"


class SlurmScheduler(Scheduler):
    name = "SLURM"
    _MAP = {
        "PENDING": QUEUED, "CONFIGURING": QUEUED, "REQUEUED": QUEUED, "RESV_DEL_HOLD": HELD,
        "REQUEUE_HOLD": HELD, "SUSPENDED": HELD, "STOPPED": HELD,
        "RUNNING": RUNNING, "COMPLETING": RUNNING, "STAGE_OUT": RUNNING, "SIGNALING": RUNNING,
        "COMPLETED": COMPLETED,
        "CANCELLED": CANCELLED, "REVOKED": CANCELLED,
        "FAILED": FAILED, "TIMEOUT": FAILED, "OUT_OF_MEMORY": FAILED, "NODE_FAIL": FAILED,
        "BOOT_FAIL": FAILED, "DEADLINE": FAILED, "PREEMPTED": FAILED, "SPECIAL_EXIT": FAILED,
    }

    def submit_command(self, remote_dir, script):
        return f"{_cd(remote_dir)} && sbatch --parsable {shlex.quote(script)}"

    def parse_job_id(self, stdout):
        for line in stdout.splitlines():
            line = line.strip()
            m = re.match(r"^(\d+(?:_\d+)?)(?:;\S+)?$", line)
            if m:
                return m.group(1)
            m = re.search(r"Submitted batch job (\d+)", line)
            if m:
                return m.group(1)
        return ""

    def map_state(self, raw: str) -> str:
        key = (raw or "").strip().split()[0].rstrip("+").upper() if raw and raw.strip() else ""
        if key.startswith("CANCELLED"):
            return CANCELLED
        return self._MAP.get(key, UNKNOWN)

    def status(self, conn, job_ids):
        result: Dict[str, Tuple[str, str]] = {}
        ids = [j for j in job_ids if j]
        if not ids:
            return result
        joined = ",".join(ids)
        rc, out, _err = conn.run(self._wrap(f"squeue -h -o '%i %T' -j {shlex.quote(joined)} 2>/dev/null"), timeout=60)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ids:
                result[parts[0]] = (self.map_state(parts[1]), parts[1])
        missing = [j for j in ids if j not in result]
        if missing:
            rc, out, _err = conn.run(self._wrap(
                f"sacct -n -X -P -o JobID,State -j {shlex.quote(','.join(missing))} 2>/dev/null"), timeout=60)
            for line in out.splitlines():
                parts = line.strip().split("|")
                if len(parts) >= 2 and parts[0] in missing:
                    result[parts[0]] = (self.map_state(parts[1]), parts[1])
        for j in ids:
            result.setdefault(j, (FINISHED, "not in queue"))
        return result

    def cancel_command(self, job_id):
        return f"scancel {shlex.quote(job_id)}"

    @staticmethod
    def extract_scontrol_fields(text: str) -> Dict[str, str]:
        """Parse Key=Value fields from `scontrol show job` output."""
        fields: Dict[str, str] = {}
        if not text:
            return fields
        # Capture Key=Value where Value stops before the next whitespace + Key= token or EOL
        for m in re.finditer(r"([A-Za-z][A-Za-z0-9_/]*)=([^\r\n]*?)(?=\s+[A-Za-z][A-Za-z0-9_/]*=|$)", text):
            key = m.group(1).strip()
            val = m.group(2).strip()
            if key and key not in fields:
                fields[key] = val
        return fields

    def list_queue(self, conn: Connection, user: Optional[str] = None,
                   all_users: bool = False) -> List[QueueJob]:
        """Query live SLURM queue via squeue and return normalized QueueJob records."""
        fmt = "%i|%j|%T|%P|%M|%l|%D|%C|%N|%u|%r|%Z"
        if all_users:
            user_flag = ""
        elif user and user.strip():
            user_flag = f"-u {shlex.quote(user.strip())} "
        else:
            user_flag = '-u "$USER" '
        cmd = f"squeue {user_flag}-h -o {shlex.quote(fmt)} 2>/dev/null"
        rc, out, err = conn.run(self._wrap(cmd), timeout=60)
        if rc != 0 and not out.strip():
            msg = (err or "").strip()
            if msg:
                raise HPCError(f"Could not read SLURM queue:\n{msg}")
            return []
        jobs: List[QueueJob] = []
        for line in out.splitlines():
            line = line.strip()
            if not line or "|" not in line:
                continue
            parts = line.split("|", 11)
            if len(parts) < 3:
                continue
            parts.extend([""] * (12 - len(parts)))
            jid, name, raw_st, part, elapsed, tlim, nodes, cpus, nodelist, juser, reason, wdir = parts
            jid = jid.strip()
            if not jid:
                continue
            raw_st = raw_st.strip()
            jobs.append(QueueJob(
                job_id=jid,
                name=name.strip(),
                state=self.map_state(raw_st),
                raw_state=raw_st,
                partition=part.strip(),
                elapsed=elapsed.strip(),
                time_limit=tlim.strip(),
                nodes=nodes.strip(),
                cpus=cpus.strip(),
                nodelist=nodelist.strip(),
                work_dir=wdir.strip(),
                reason=reason.strip(),
                user=juser.strip(),
                profile=self.profile.name,
            ))
        return jobs

    def job_details(self, conn: Connection, job_id: str) -> str:
        """Return detailed job info from scontrol (with sacct fallback for finished jobs)."""
        jid = (job_id or "").strip()
        if not jid:
            raise HPCError("No job ID provided.")
        rc, out, err = conn.run(self._wrap(f"scontrol show job {shlex.quote(jid)} 2>&1"), timeout=60)
        txt = (out or err or "").strip()
        if rc == 0 and txt and "Invalid job id" not in txt:
            return txt
        rc2, out2, err2 = conn.run(
            self._wrap(
                f"sacct -j {shlex.quote(jid)} -X "
                "--format=JobID,JobName,Partition,State,Elapsed,MaxRSS,NodeList,WorkDir -P 2>&1"
            ),
            timeout=60,
        )
        txt2 = (out2 or err2 or "").strip()
        if rc2 == 0 and txt2:
            return txt2
        return txt or txt2 or f"No details available for job {jid}."

    def cluster_summary(self, conn: Connection) -> str:
        """Return partition/node availability summary via `sinfo -s`."""
        rc, out, err = conn.run(self._wrap("sinfo -s 2>&1"), timeout=60)
        txt = (out or err or "").strip()
        if rc != 0 and not txt:
            raise HPCError("Could not run sinfo (command failed with no output).")
        return txt


class PBSScheduler(Scheduler):
    """Torque, PBS Pro and OpenPBS."""
    name = "PBS"
    _MAP = {"Q": QUEUED, "W": QUEUED, "T": QUEUED, "M": QUEUED, "S": HELD, "U": HELD,
            "H": HELD, "R": RUNNING, "E": RUNNING, "B": RUNNING, "X": FINISHED}

    def submit_command(self, remote_dir, script):
        return f"{_cd(remote_dir)} && qsub {shlex.quote(script)}"

    def parse_job_id(self, stdout):
        for line in stdout.splitlines():
            line = line.strip()
            m = re.match(r"^(\d+(?:\[\])?(?:\.[\w.-]+)?)$", line)
            if m:
                return m.group(1)
        return ""

    @staticmethod
    def _parse_full(text: str) -> Dict[str, Dict[str, str]]:
        jobs: Dict[str, Dict[str, str]] = {}
        current = None
        for raw in text.splitlines():
            m = re.match(r"^Job Id:\s*(\S+)", raw)
            if m:
                current = m.group(1)
                jobs[current] = {}
                continue
            if current and "=" in raw:
                k, _, v = raw.strip().partition("=")
                jobs[current][k.strip()] = v.strip()
        return jobs

    @staticmethod
    def _same(a: str, b: str) -> bool:
        return a == b or a.split(".")[0] == b.split(".")[0]

    def _state_from_attrs(self, attrs: Dict[str, str]) -> Tuple[str, str]:
        raw = attrs.get("job_state", "")
        if raw in ("C", "F"):
            code = attrs.get("Exit_status", attrs.get("exit_status", ""))
            if code == "":
                return FINISHED, raw
            try:
                n = int(code)
            except ValueError:
                return FINISHED, f"{raw} exit={code}"
            if n == 0:
                return COMPLETED, f"{raw} exit=0"
            if n in (-1, 271, 265):   # killed by qdel / signal 15 / 9
                return CANCELLED, f"{raw} exit={n}"
            return FAILED, f"{raw} exit={n}"
        return self._MAP.get(raw, UNKNOWN), raw

    def status(self, conn, job_ids):
        result: Dict[str, Tuple[str, str]] = {}
        ids = [j for j in job_ids if j]
        if not ids:
            return result
        quoted = " ".join(shlex.quote(j) for j in ids)
        # PBS Pro/OpenPBS keep finished jobs with -x; Torque doesn't know -x.
        for flags in ("-x -f", "-f"):
            rc, out, err = conn.run(self._wrap(f"qstat {flags} {quoted} 2>&1"), timeout=60)
            parsed = self._parse_full(out)
            if parsed:
                for want in ids:
                    for got, attrs in parsed.items():
                        if self._same(want, got):
                            result[want] = self._state_from_attrs(attrs)
                if flags == "-x -f" or len(result) == len(ids):
                    break
            elif "invalid option" not in out.lower() and "illegal option" not in out.lower():
                break
        for j in ids:
            result.setdefault(j, (FINISHED, "not in queue"))
        return result

    def cancel_command(self, job_id):
        return f"qdel {shlex.quote(job_id)}"


class SGEScheduler(Scheduler):
    name = "SGE"

    def submit_command(self, remote_dir, script):
        return f"{_cd(remote_dir)} && qsub -terse -cwd {shlex.quote(script)}"

    def parse_job_id(self, stdout):
        for line in stdout.splitlines():
            m = re.match(r"^\s*(\d+)(?:\.\S+)?\s*$", line) or re.search(r"Your job (\d+)", line)
            if m:
                return m.group(1)
        return ""

    @staticmethod
    def map_state(raw: str) -> str:
        s = raw or ""
        if "E" in s:
            return FAILED
        if "d" in s:
            return CANCELLED
        if "h" in s or "s" in s or "S" in s or "T" in s:
            return HELD
        if "r" in s or "t" in s or "R" in s:
            return RUNNING
        if "w" in s:
            return QUEUED
        return UNKNOWN

    def status(self, conn, job_ids):
        result: Dict[str, Tuple[str, str]] = {}
        ids = [j for j in job_ids if j]
        if not ids:
            return result
        rc, out, _ = conn.run(self._wrap("qstat -u \"$USER\" 2>/dev/null"), timeout=60)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0] in ids:
                result[parts[0]] = (self.map_state(parts[4]), parts[4])
        for j in ids:
            if j in result:
                continue
            rc, out, _ = conn.run(self._wrap(f"qacct -j {shlex.quote(j)} 2>/dev/null"), timeout=60)
            exit_m = re.search(r"^exit_status\s+(\d+)", out, re.M)
            failed_m = re.search(r"^failed\s+(\d+)", out, re.M)
            if exit_m:
                ok = exit_m.group(1) == "0" and (not failed_m or failed_m.group(1) == "0")
                result[j] = (COMPLETED if ok else FAILED, f"exit={exit_m.group(1)}")
            else:
                result[j] = (FINISHED, "not in queue")
        return result

    def cancel_command(self, job_id):
        return f"qdel {shlex.quote(job_id)}"


class LSFScheduler(Scheduler):
    name = "LSF"
    _MAP = {"PEND": QUEUED, "WAIT": QUEUED, "PROV": QUEUED, "RUN": RUNNING,
            "PSUSP": HELD, "USUSP": HELD, "SSUSP": HELD, "DONE": COMPLETED,
            "EXIT": FAILED, "ZOMBI": FAILED, "UNKWN": UNKNOWN}

    def submit_command(self, remote_dir, script):
        return f"{_cd(remote_dir)} && bsub < {shlex.quote(script)}"

    def parse_job_id(self, stdout):
        m = re.search(r"Job <(\d+)>", stdout)
        return m.group(1) if m else ""

    def status(self, conn, job_ids):
        result: Dict[str, Tuple[str, str]] = {}
        ids = [j for j in job_ids if j]
        if not ids:
            return result
        quoted = " ".join(shlex.quote(j) for j in ids)
        rc, out, _ = conn.run(self._wrap(f"bjobs -a -noheader -o 'jobid stat' {quoted} 2>/dev/null"), timeout=60)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ids:
                result[parts[0]] = (self._MAP.get(parts[1].upper(), UNKNOWN), parts[1])
        for j in ids:
            result.setdefault(j, (FINISHED, "not in queue"))
        return result

    def cancel_command(self, job_id):
        return f"bkill {shlex.quote(job_id)}"


class CustomScheduler(Scheduler):
    """User supplied commands for anything else (or wrapper scripts)."""
    name = "Custom"

    def _fill(self, template: str, **values) -> str:
        out = template
        for k, v in values.items():
            out = out.replace("{" + k + "}", shlex.quote(v))
        return out

    def submit_command(self, remote_dir, script):
        return f"{_cd(remote_dir)} && " + self._fill(self.profile.submit_cmd, script=script, dir=remote_dir)

    def parse_job_id(self, stdout):
        try:
            m = re.search(self.profile.job_id_regex or r"(\d+)", stdout)
        except re.error as exc:
            raise HPCError(f"Job ID pattern is not a valid regular expression: {exc}")
        if not m:
            return ""
        return m.group(1) if m.groups() else m.group(0)

    @staticmethod
    def map_state(text: str) -> str:
        t = (text or "").lower()
        for words, state in (
            (("cancel", "killed", "deleted"), CANCELLED),
            (("fail", "error", "exit", "timeout"), FAILED),
            (("complete", "done", "finished", "success"), COMPLETED),
            (("run", "executing", "active"), RUNNING),
            (("hold", "held", "suspend"), HELD),
            (("pend", "queue", "wait", "qw"), QUEUED),
        ):
            if any(w in t for w in words):
                return state
        return UNKNOWN if t.strip() else FINISHED

    def status(self, conn, job_ids):
        result = {}
        for j in job_ids:
            if not j:
                continue
            rc, out, err = conn.run(self._wrap(self._fill(self.profile.status_cmd, job_id=j)), timeout=60)
            raw = (out or err).strip().splitlines()
            raw_text = raw[-1] if raw else ""
            result[j] = (self.map_state(raw_text), raw_text or "no output")
        return result

    def cancel_command(self, job_id):
        if not self.profile.cancel_cmd.strip():
            raise HPCError("No cancel command is set for this cluster.")
        return self._fill(self.profile.cancel_cmd, job_id=job_id)


def get_scheduler(profile: ClusterProfile) -> Scheduler:
    return {
        "SLURM": SlurmScheduler, "PBS": PBSScheduler, "SGE": SGEScheduler,
        "LSF": LSFScheduler, "Custom": CustomScheduler,
    }.get(profile.scheduler, SlurmScheduler)(profile)


# --------------------------------------------------------------------------
# Job history
# --------------------------------------------------------------------------

@dataclass
class JobRecord:
    id: str
    name: str
    profile: str
    scheduler: str
    remote_dir: str
    script: str
    files: List[str] = field(default_factory=list)
    output_file: str = ""
    scheduler_id: str = ""
    state: str = SUBMITTING
    raw_state: str = ""
    submitted_at: float = 0.0
    updated_at: float = 0.0
    finished_at: float = 0.0
    local_dir: str = ""
    note: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @classmethod
    def from_dict(cls, d: dict) -> "JobRecord":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in d.items() if k in known})


class JobStore:
    def __init__(self, path: str = JOB_HISTORY_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.jobs: Dict[str, JobRecord] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            raw = _read_json(self.path, {})
            items = raw.get("jobs", []) if isinstance(raw, dict) else []
            self.jobs = {}
            for d in items:
                if isinstance(d, dict) and d.get("id"):
                    try:
                        rec = JobRecord.from_dict(d)
                    except TypeError:
                        continue
                    self.jobs[rec.id] = rec

    def save(self) -> None:
        with self._lock:
            ordered = sorted(self.jobs.values(), key=lambda r: r.submitted_at or 0, reverse=True)
            _atomic_write_json(self.path, {"version": 1, "jobs": [asdict(r) for r in ordered]})

    def all(self) -> List[JobRecord]:
        with self._lock:
            return sorted(self.jobs.values(), key=lambda r: r.submitted_at or 0, reverse=True)

    def get(self, job_id: str) -> Optional[JobRecord]:
        with self._lock:
            return self.jobs.get(job_id)

    def upsert(self, rec: JobRecord) -> None:
        with self._lock:
            self.jobs[rec.id] = rec
            self.save()

    def remove(self, job_id: str) -> None:
        with self._lock:
            self.jobs.pop(job_id, None)
            self.save()


# --------------------------------------------------------------------------
# Operations used by the UI
# --------------------------------------------------------------------------

def _to_lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def guess_output_file(files: Iterable[str]) -> str:
    """ORCA writes <name>.out next to <name>.inp in AutoChemy's scripts."""
    for f in files:
        base, ext = os.path.splitext(os.path.basename(f))
        if ext.lower() == ".inp":
            return base + ".out"
    for f in files:
        base, ext = os.path.splitext(os.path.basename(f))
        if ext.lower() in (".gjf", ".com"):
            return base + ".log"
    return ""


def submit_job(conn: Connection, profile: ClusterProfile, store: JobStore,
               local_files: Sequence[str], script_name: str, job_name: str,
               log: Optional[Callable[[str], None]] = None) -> JobRecord:
    """Upload files into a new folder on the cluster and submit the script."""
    say = log or (lambda _m: None)
    files = [os.path.abspath(f) for f in local_files]
    if not files:
        raise HPCError("No files selected.")
    for f in files:
        if not os.path.isfile(f):
            raise HPCError(f"File not found: {f}")
    names = [os.path.basename(f) for f in files]
    if len(set(names)) != len(names):
        raise HPCError("Two selected files have the same name; rename one of them.")
    if script_name not in names:
        raise HPCError(f"The batch script '{script_name}' is not among the selected files.")

    sched = get_scheduler(profile)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = f"{safe_name(job_name)}_{stamp}"
    base = conn.expand(profile.remote_base_dir)
    remote_dir = posixpath.join(base, folder)

    rec = JobRecord(
        id=uuid.uuid4().hex[:12], name=job_name or folder, profile=profile.name,
        scheduler=profile.scheduler, remote_dir=remote_dir, script=script_name,
        files=names, output_file=guess_output_file(names),
        submitted_at=_now(), updated_at=_now(),
    )

    say(f"Creating {remote_dir}")
    conn.mkdir_p(remote_dir)
    for path, name in zip(files, names):
        with open(path, "rb") as fh:
            data = fh.read()
        is_text_script = name == script_name or name.lower().endswith((".sh", ".pbs", ".slurm", ".inp", ".gjf", ".com", ".xyz"))
        if is_text_script:
            data = _to_lf(data)   # Windows line endings break bash and ORCA
        say(f"Uploading {name} ({len(data):,} bytes)")
        conn.put_bytes(posixpath.join(remote_dir, name), data,
                       mode=0o750 if name == script_name else None)

    say(f"Submitting with {sched.name}")
    try:
        sched_id, reply = sched.submit(conn, remote_dir, script_name)
    except HPCError as exc:
        rec.state, rec.raw_state, rec.note = FAILED, "submit error", str(exc)
        rec.finished_at = _now()
        store.upsert(rec)
        raise
    rec.scheduler_id = sched_id
    rec.state, rec.raw_state = QUEUED, "submitted"
    rec.note = reply[:500]
    rec.updated_at = _now()
    store.upsert(rec)
    say(f"Submitted: job ID {sched_id}")
    return rec


def _refine_with_output(conn: Connection, rec: JobRecord) -> None:
    """If the scheduler only says 'finished', check the ORCA output for success."""
    if rec.state != FINISHED or not rec.output_file:
        return
    path = posixpath.join(rec.remote_dir, rec.output_file)
    rc, out, _ = conn.run(f"tail -c 20000 {shlex.quote(path)} 2>/dev/null", timeout=60)
    if rc != 0 or not out:
        return
    if ORCA_SUCCESS_MARKER in out:
        rec.state = COMPLETED
        rec.raw_state += " (output: normal termination)"
    elif re.search(r"aborting the run|ORCA finished by error|error termination", out, re.I):
        rec.state = FAILED
        rec.raw_state += " (output: error)"


def refresh_jobs(conn: Connection, profile: ClusterProfile, store: JobStore,
                 records: Sequence[JobRecord]) -> List[JobRecord]:
    """Ask the scheduler about every unfinished job on this cluster."""
    pending = [r for r in records if r.profile == profile.name and r.scheduler_id and not r.is_terminal]
    if not pending:
        return []
    sched = get_scheduler(profile)
    states = sched.status(conn, [r.scheduler_id for r in pending])
    changed = []
    for rec in pending:
        state, raw = states.get(rec.scheduler_id, (UNKNOWN, ""))
        old = (rec.state, rec.raw_state)
        rec.state, rec.raw_state = state, raw
        _refine_with_output(conn, rec)
        rec.updated_at = _now()
        if rec.is_terminal and not rec.finished_at:
            rec.finished_at = _now()
        store.upsert(rec)
        if (rec.state, rec.raw_state) != old:
            changed.append(rec)
    return changed


def cancel_job(conn: Connection, profile: ClusterProfile, store: JobStore, rec: JobRecord) -> str:
    if not rec.scheduler_id:
        raise HPCError("This job has no scheduler ID (it was never submitted).")
    reply = get_scheduler(profile).cancel(conn, rec.scheduler_id)
    rec.state, rec.raw_state = CANCELLED, "cancel requested"
    rec.updated_at = rec.finished_at = _now()
    store.upsert(rec)
    return reply


def _slurm_scheduler(profile: ClusterProfile) -> SlurmScheduler:
    return SlurmScheduler(profile)


def list_slurm_queue(
    conn: Connection,
    profile: ClusterProfile,
    user: Optional[str] = None,
    all_users: bool = False,
) -> List[QueueJob]:
    """List live jobs from a SLURM cluster."""
    return _slurm_scheduler(profile).list_queue(conn, user=user, all_users=all_users)


def get_slurm_job_details(conn: Connection, profile: ClusterProfile, job_id: str) -> str:
    """Fetch `scontrol show job` (or `sacct`) details for a SLURM job."""
    return _slurm_scheduler(profile).job_details(conn, job_id)


def get_slurm_cluster_summary(conn: Connection, profile: ClusterProfile) -> str:
    """Fetch `sinfo -s` partition summary for a SLURM cluster."""
    return _slurm_scheduler(profile).cluster_summary(conn)


def find_job_log_path(
    conn: Connection,
    profile: ClusterProfile,
    job_id: str,
    work_dir: str = "",
    preferred_output: str = "",
) -> Optional[str]:
    """Locate the most likely live output/log file for a SLURM job."""
    jid = (job_id or "").strip()
    scontrol_workdir = ""
    if jid and profile.scheduler == "SLURM":
        try:
            details = _slurm_scheduler(profile).job_details(conn, jid)
            fields = SlurmScheduler.extract_scontrol_fields(details)
            stdout_path = (fields.get("StdOut") or "").strip()
            scontrol_workdir = (fields.get("WorkDir") or "").strip()
            if stdout_path and stdout_path not in ("/dev/null", "(null)") and "%" not in stdout_path:
                return stdout_path
        except Exception:
            pass

    target_dir = (work_dir or scontrol_workdir or "").strip()
    if not target_dir:
        return None
    try:
        entries = conn.listdir(target_dir)
    except Exception:
        return None

    files = [e for e in entries if not e.is_dir]
    if not files:
        return None

    by_name = {e.name: e for e in files}
    if preferred_output and preferred_output in by_name:
        return by_name[preferred_output].path
    if jid:
        for cand in (f"slurm-{jid}.out", f"slurm-{jid}.log"):
            if cand in by_name:
                return by_name[cand].path

    out_files = [e for e in files if e.name.lower().endswith(".out")]
    if out_files:
        out_files.sort(key=lambda e: e.mtime, reverse=True)
        return out_files[0].path

    log_files = [e for e in files if e.name.lower().endswith(".log")]
    if log_files:
        log_files.sort(key=lambda e: e.mtime, reverse=True)
        return log_files[0].path

    return None


def cancel_scheduler_job(
    conn: Connection,
    profile: ClusterProfile,
    job_id: str,
    store: Optional[JobStore] = None,
) -> str:
    """Cancel any scheduler job ID directly and update matching JobStore record(s) if present."""
    jid = (job_id or "").strip()
    if not jid:
        raise HPCError("No job ID provided.")
    reply = get_scheduler(profile).cancel(conn, jid)
    if store is not None:
        now_ts = _now()
        for rec in store.all():
            if rec.profile == profile.name and rec.scheduler_id == jid and not rec.is_terminal:
                rec.state, rec.raw_state = CANCELLED, "cancel requested"
                rec.updated_at = rec.finished_at = now_ts
                store.upsert(rec)
    return reply


def submit_existing_script(
    conn: Connection,
    profile: ClusterProfile,
    store: JobStore,
    remote_dir: str,
    script_name: str,
    job_name: str = "",
) -> JobRecord:
    """Submit a batch script already present in remote_dir in-place (no copy/upload)."""
    target_dir = conn.expand((remote_dir or "").strip())
    sname = posixpath.basename((script_name or "").strip())
    if not target_dir or not sname:
        raise HPCError("Both the job folder and script filename are required.")
    sched = get_scheduler(profile)
    name = (job_name or "").strip() or posixpath.splitext(sname)[0] or sname
    sched_id, reply = sched.submit(conn, target_dir, sname)
    now_ts = _now()
    rec = JobRecord(
        id=uuid.uuid4().hex[:12],
        name=name,
        profile=profile.name,
        scheduler=profile.scheduler,
        remote_dir=target_dir,
        script=sname,
        files=[sname],
        output_file=guess_output_file([sname]),
        scheduler_id=sched_id,
        state=QUEUED,
        raw_state="submitted",
        submitted_at=now_ts,
        updated_at=now_ts,
        note=reply[:500],
    )
    store.upsert(rec)
    return rec


def list_remote_dir(conn: Connection, path: str) -> List[RemoteEntry]:
    try:
        entries = conn.listdir(path)
    except FileNotFoundError:
        raise HPCError(f"Folder not found on the cluster: {path}")
    except PermissionError:
        raise HPCError(f"No permission to read: {path}")
    except (socket.timeout, TimeoutError, ConnectionError, EOFError) as exc:
        raise HPCError(f"Connection timed out listing {path}: {exc}") from exc
    except OSError as exc:
        raise HPCError(f"Could not list {path}: {exc}") from exc
    return sorted(entries, key=lambda e: (not e.is_dir, e.name.lower()))


def read_remote_tail(conn: Connection, path: str, max_bytes: int = 256 * 1024) -> Tuple[str, int, bool]:
    """Return (text, total_size, truncated). Binary files are reported, not shown."""
    try:
        data, size = conn.read_tail(path, max_bytes)
    except OSError as exc:
        raise HPCError(f"Could not read {path}: {exc}")
    if b"\x00" in data[:4096]:
        return f"[binary file, {size:,} bytes - download it to open]", size, False
    return data.decode("utf-8", "replace"), size, size > max_bytes


def _walk(conn: Connection, path: str) -> Iterable[Tuple[str, RemoteEntry]]:
    """Yield (relative_path, entry) for every file under path."""
    stack = [("", path)]
    while stack:
        rel, cur = stack.pop()
        for e in conn.listdir(cur):
            child_rel = posixpath.join(rel, e.name) if rel else e.name
            if e.is_dir:
                stack.append((child_rel, e.path))
            else:
                yield child_rel, e


def download_paths(conn: Connection, entries: Sequence[RemoteEntry], local_dir: str,
                   log: Optional[Callable[[str], None]] = None,
                   max_total_bytes: int = 5 * 1024 ** 3,
                   cancel_event: Optional[threading.Event] = None) -> List[str]:
    """Download files/folders into local_dir. Returns local paths written."""
    say = log or (lambda _m: None)
    plan: List[Tuple[str, str, int]] = []
    for e in entries:
        if cancel_event is not None and cancel_event.is_set():
            raise AuthCancelled("Transfer cancelled.")
        if e.is_dir:
            for rel, sub in _walk(conn, e.path):
                if cancel_event is not None and cancel_event.is_set():
                    raise AuthCancelled("Transfer cancelled.")
                plan.append((sub.path, os.path.join(local_dir, e.name, *rel.split("/")), sub.size))
        else:
            plan.append((e.path, os.path.join(local_dir, e.name), e.size))
    total = sum(p[2] for p in plan)
    if total > max_total_bytes:
        raise HPCError(f"Selection is {total / 1024 ** 3:.1f} GB; pick fewer files "
                       f"(limit {max_total_bytes / 1024 ** 3:.0f} GB).")
    written = []
    root = os.path.abspath(local_dir)

    def _check_cancel(_done: int, _total: int) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise AuthCancelled("Transfer cancelled.")

    prog_cb = _check_cancel if cancel_event is not None else None
    for remote, local, size in plan:
        if cancel_event is not None and cancel_event.is_set():
            raise AuthCancelled("Transfer cancelled.")
        local_abs = os.path.abspath(local)
        if not local_abs.startswith(root + os.sep) and local_abs != root:
            continue   # never write outside the chosen folder
        say(f"Downloading {posixpath.basename(remote)} ({size:,} bytes)")
        conn.get_file(remote, local_abs, progress=prog_cb)
        written.append(local_abs)
    return written


def stage_files(job_name: str, contents: Dict[str, bytes], extra_files: Sequence[str] = ()) -> List[str]:
    """Write generated files (e.g. .inp + .sh from Input Creator) to a local
    staging folder and return their paths, ready for submit_job()."""
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = os.path.join(STAGING_DIR, f"{safe_name(job_name)}_{stamp}")
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name, data in contents.items():
        p = os.path.join(folder, os.path.basename(name))
        with open(p, "wb") as fh:
            fh.write(data)
        paths.append(p)
    for src in extra_files:
        if src and os.path.isfile(src):
            dst = os.path.join(folder, os.path.basename(src))
            if os.path.abspath(dst) not in map(os.path.abspath, paths):
                shutil.copy2(src, dst)
                paths.append(dst)
    return paths
