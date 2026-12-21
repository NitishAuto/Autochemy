"""Passwordless SSH key manager, ~/.ssh/config parser, host store, and SFTP file cache.

Pure backend module (no GUI code) built on top of ``modules.hpc_backend``.
Passwords, OTP codes, and key passphrases are never written to disk.
"""
from __future__ import annotations

import fnmatch
import getpass
import glob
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
from dataclasses import asdict, dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from modules import hpc_backend as hb

# --------------------------------------------------------------------------
# Constants & Paths
# --------------------------------------------------------------------------

SSH_CONFIG_JSON = os.path.join(hb.USER_DATA_DIR, "ssh_connections.json")
SSH_REMOTE_CACHE_DIR = os.path.join(hb.USER_DATA_DIR, "ssh_remote_cache")

_SKIP_GIT_HOSTS = {
    "github.com",
    "gitlab.com",
    "bitbucket.org",
    "ssh.dev.azure.com",
    "vs-ssh.visualstudio.com",
}
_SCRATCH_PATTERNS = ("*.tmp", "*.tmp.*", "*.scr", "*.ges", "*.gbw.tmp", "core", "core.*")
_LIGHTWEIGHT_SCAN_SKIP_PATTERNS = _SCRATCH_PATTERNS + (
    "mos",
    "alpha",
    "beta",
    "*.oao",
    "*.plt",
    "*.cube",
    "*.gbw",
    "*.densities",
    "*.prop",
    "twoint*",
    "cc2_*",
    "ciss_*",
    "sing_*",
    "trip_*",
)
_LIGHTWEIGHT_SCAN_SKIP_DIRS = ("NTOs.*", ".git", "__pycache__")
_PRIORITY_KEY_NAMES = ("id_ed25519", "autochemy_ed25519", "id_ecdsa", "id_rsa")
_IGNORE_KEY_FILENAMES = {
    "config",
    "known_hosts",
    "known_hosts.old",
    "authorized_keys",
    "authorized_keys2",
    "environment",
    "rc",
}


def _default_ssh_dir() -> str:
    return os.path.expanduser("~/.ssh")


def _local_username() -> str:
    try:
        return os.environ.get("USER") or os.environ.get("USERNAME") or getpass.getuser() or ""
    except Exception:
        return ""


def _safe_alias(name: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-")
    if cleaned:
        return cleaned
    return re.sub(r"[^A-Za-z0-9._-]+", "-", (fallback or "server").strip()).strip("-") or "server"


def _is_scratch_name(filename: str) -> bool:
    low = (filename or "").lower()
    return any(fnmatch.fnmatch(low, pat.lower()) for pat in _SCRATCH_PATTERNS)


def _mkdir_private(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _write_file_mode(path: str, data: bytes, mode: int) -> None:
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    if os.name != "nt":
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    else:
        with open(tmp, "wb") as fh:
            fh.write(data)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Data Model
# --------------------------------------------------------------------------

@dataclass
class SSHHostEntry:
    name: str
    host: str
    username: str
    port: int = 22
    key_path: str = ""
    remote_dir: str = "~"
    passwordless_verified: bool = False
    last_verified_at: float = 0.0
    source: str = "autochemy"
    proxy_jump: str = ""
    jump_mode: str = "auto"         # "auto" | "proxy_jump" | "remote_hop"
    remote_alias: str = ""          # alias as configured on the immediate jump server
    remote_key_hint: str = ""       # display hint for remote key on jump server
    discovered_via: str = ""        # jump server name that discovered this host

    def hop_list(self) -> List[str]:
        raw = (self.proxy_jump or "").strip()
        if not raw or raw.lower() == "none":
            return []
        return [tok.strip() for tok in raw.split(",") if tok.strip() and tok.strip().lower() != "none"]

    def hop_depth(self) -> int:
        return 1 + len(self.hop_list())

    def route_chain(self) -> List[str]:
        return self.hop_list() + [self.name or self.host]

    def route_label(self) -> str:
        hops = self.hop_list()
        if not hops:
            return "Direct (D1)"
        return f"D{len(hops) + 1}: {' -> '.join(self.route_chain())}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SSHHostEntry":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        clean = {k: v for k, v in (data or {}).items() if k in known}
        jm = str(clean.get("jump_mode") or "auto").strip().lower()
        if jm not in hb.JUMP_MODES:
            jm = "auto"
        entry = cls(
            name=str(clean.get("name") or clean.get("host") or "").strip(),
            host=str(clean.get("host") or "").strip(),
            username=str(clean.get("username") or "").strip(),
            port=22,
            key_path=str(clean.get("key_path") or "").strip(),
            remote_dir=str(clean.get("remote_dir") or "~").strip() or "~",
            passwordless_verified=bool(clean.get("passwordless_verified", False)),
            last_verified_at=float(clean.get("last_verified_at") or 0.0),
            source=str(clean.get("source") or "autochemy").strip() or "autochemy",
            proxy_jump=str(clean.get("proxy_jump") or "").strip(),
            jump_mode=jm,
            remote_alias=str(clean.get("remote_alias") or "").strip(),
            remote_key_hint=str(clean.get("remote_key_hint") or "").strip(),
            discovered_via=str(clean.get("discovered_via") or "").strip(),
        )
        try:
            entry.port = int(clean.get("port") or 22)
        except (TypeError, ValueError):
            entry.port = 22
        if entry.port < 1 or entry.port > 65535:
            entry.port = 22
        return entry

    def to_cluster_profile(self) -> hb.ClusterProfile:
        return hb.ClusterProfile(
            name=self.name or self.host,
            host=self.host,
            username=self.username,
            port=int(self.port or 22),
            key_path=self.key_path,
            scheduler="SLURM",
            remote_base_dir=self.remote_dir or "~",
            connection="ssh",
            proxy_jump=self.proxy_jump,
            jump_mode=self.jump_mode or "auto",
            remote_alias=self.remote_alias,
        )

    def display_target(self) -> str:
        base = f"{self.username}@{self.host}" if self.username else self.host
        return f"{base}:{self.port}" if int(self.port or 22) != 22 else base


# --------------------------------------------------------------------------
# Local SSH Key Discovery & Ed25519 Keypair Generation
# --------------------------------------------------------------------------

def _load_paramiko_key_no_pass(path: str):
    """Attempt to load an unencrypted private key via paramiko; return (pkey, has_passphrase)."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            head = fh.read(2048)
        if "ENCRYPTED" in head:
            return None, True
    except OSError:
        return None, False

    try:
        import paramiko  # type: ignore
    except Exception:
        return None, False

    key_classes = [
        getattr(paramiko, n)
        for n in ("Ed25519Key", "ECDSAKey", "RSAKey", "DSSKey")
        if hasattr(paramiko, n)
    ]
    for cls in key_classes:
        try:
            return cls.from_private_key_file(path, password=None), False
        except paramiko.PasswordRequiredException:
            return None, True
        except Exception:
            continue
    return None, False


def _infer_key_type(pub_text: str, priv_path: str) -> str:
    if pub_text:
        tok = pub_text.split()[0]
        if tok.startswith("ssh-") or tok.startswith("ecdsa-"):
            return tok
    base = os.path.basename(priv_path).lower()
    if "ed25519" in base:
        return "ssh-ed25519"
    if "ecdsa" in base:
        return "ecdsa-sha2-nistp256"
    if "rsa" in base:
        return "ssh-rsa"
    return "ssh"


def read_public_key_text(key_path: str) -> str:
    """Read an OpenSSH public key line from <key_path>.pub or derive it via paramiko."""
    if not key_path:
        return ""
    expanded = os.path.expanduser(key_path.strip())
    pub_path = expanded if expanded.endswith(".pub") else f"{expanded}.pub"
    if os.path.isfile(pub_path):
        try:
            with open(pub_path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read().strip()
            if text:
                for line in text.splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line
        except OSError:
            pass
    if not expanded.endswith(".pub") and os.path.isfile(expanded):
        pkey, has_pw = _load_paramiko_key_no_pass(expanded)
        if pkey is not None and not has_pw:
            return f"{pkey.get_name()} {pkey.get_base64()}"
    return ""


def discover_local_ssh_keys(ssh_dir: Optional[str] = None) -> List[dict]:
    """Discover local OpenSSH private/public key pairs inside ~/.ssh (Ed25519 first)."""
    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    if not os.path.isdir(root):
        return []

    ordered_names: List[str] = []
    seen = set()

    try:
        entries = sorted(os.listdir(root))
    except OSError:
        entries = []

    pub_stems: List[str] = []
    for fname in entries:
        if not fname.endswith(".pub"):
            continue
        stem = fname[:-4]
        if not stem or stem in _IGNORE_KEY_FILENAMES:
            continue
        if os.path.isfile(os.path.join(root, stem)):
            pub_stems.append(stem)

    def _add_name(nm: str) -> None:
        if nm and nm not in seen and os.path.isfile(os.path.join(root, nm)):
            ordered_names.append(nm)
            seen.add(nm)

    # 1) Default Ed25519 keys
    _add_name("id_ed25519")
    _add_name("autochemy_ed25519")
    # 2) Custom *ed25519* keys paired with .pub (e.g. id_ed25519_theochem)
    for stem in pub_stems:
        if "ed25519" in stem.lower():
            _add_name(stem)
    # 3) Standard ECDSA / RSA fallbacks
    _add_name("id_ecdsa")
    _add_name("id_rsa")
    # 4) Any remaining <stem>.pub pairs
    for stem in pub_stems:
        _add_name(stem)

    keys: List[dict] = []
    for name in ordered_names:
        priv_path = os.path.join(root, name)
        pub_path = f"{priv_path}.pub"
        pub_text = read_public_key_text(priv_path)
        _pkey, has_passphrase = _load_paramiko_key_no_pass(priv_path)
        if not pub_text and _pkey is not None and not has_passphrase:
            pub_text = f"{_pkey.get_name()} {_pkey.get_base64()}"
        keys.append({
            "name": name,
            "private_path": priv_path,
            "public_path": pub_path if os.path.isfile(pub_path) else "",
            "key_type": _infer_key_type(pub_text, priv_path),
            "public_key_text": pub_text,
            "has_passphrase": has_passphrase,
        })
    return keys


def ensure_ssh_keypair(
    key_path: Optional[str] = None,
    comment: str = "",
    ssh_dir: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Ensure an Ed25519 SSH keypair exists without overwriting existing keys.

    Returns (private_key_path, public_key_path, public_key_text).
    """
    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    _mkdir_private(root)

    if key_path and key_path.strip():
        priv_path = os.path.expanduser(key_path.strip())
        if priv_path.endswith(".pub"):
            priv_path = priv_path[:-4]
    else:
        priv_path = os.path.join(root, "id_ed25519")

    pub_path = f"{priv_path}.pub"
    if not comment:
        user = _local_username() or "user"
        host = socket.gethostname().split(".")[0] or "local"
        comment = f"autochemy-{user}@{host}"

    # Never overwrite an existing private key!
    if os.path.isfile(priv_path):
        pub_text = read_public_key_text(priv_path)
        if pub_text and not os.path.isfile(pub_path):
            try:
                _write_file_mode(pub_path, (pub_text.strip() + "\n").encode("utf-8"), 0o644)
            except OSError:
                pass
        return priv_path, pub_path, pub_text

    parent = os.path.dirname(priv_path)
    if parent:
        _mkdir_private(parent)

    # Pure-Python Ed25519 generation via cryptography (no external binary required)
    generated = False
    priv_bytes = b""
    pub_bytes = b""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        priv_obj = Ed25519PrivateKey.generate()
        priv_bytes = priv_obj.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.OpenSSH,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_raw = priv_obj.public_key().public_bytes(
            encoding=serialization.Encoding.OpenSSH,
            format=serialization.PublicFormat.OpenSSH,
        ).decode("utf-8")
        pub_line = f"{pub_raw} {comment}".strip()
        pub_bytes = (pub_line + "\n").encode("utf-8")
        _write_file_mode(priv_path, priv_bytes, 0o600)
        _write_file_mode(pub_path, pub_bytes, 0o644)
        generated = True
        return priv_path, pub_path, pub_line
    except Exception:
        if not generated:
            pass

    # Fallback to system ssh-keygen if cryptography is unavailable
    ssh_keygen = shutil.which("ssh-keygen")
    if not ssh_keygen:
        raise hb.HPCError(
            "Could not create an SSH key (neither Python 'cryptography' nor 'ssh-keygen' is available)."
        )
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "timeout": 20}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    res = subprocess.run([ssh_keygen, "-t", "ed25519", "-N", "", "-C", comment, "-f", priv_path], **kw)
    if res.returncode != 0 or not os.path.isfile(priv_path):
        raise hb.HPCError(f"ssh-keygen failed: {(res.stderr or res.stdout or '').strip()}")
    if os.name != "nt":
        try:
            os.chmod(priv_path, 0o600)
        except OSError:
            pass
    return priv_path, pub_path, read_public_key_text(priv_path)


def build_manual_install_command(public_key_text: str) -> str:
    """Return a single-line idempotent shell command that installs public_key_text."""
    key_line = " ".join((public_key_text or "").strip().splitlines()).strip()
    if not key_line:
        return ""
    q = shlex.quote(key_line)
    return (
        "mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys "
        f"&& chmod 600 ~/.ssh/authorized_keys && (grep -qxF {q} ~/.ssh/authorized_keys "
        f"|| printf '%s\\n' {q} >> ~/.ssh/authorized_keys)"
    )


# --------------------------------------------------------------------------
# ~/.ssh/config Parsing & Safe Fenced Upsert
# --------------------------------------------------------------------------

def _split_ssh_config_line(line: str) -> Optional[Tuple[str, str]]:
    """Parse one ~/.ssh/config directive supporting 'Key Value' and 'Key=Value'."""
    raw = line.strip()
    if not raw or raw.startswith("#"):
        return None
    # Strip trailing unquoted comments
    out_chars: List[str] = []
    in_quote = ""
    for ch in raw:
        if ch in ('"', "'") and not in_quote:
            in_quote = ch
        elif ch == in_quote:
            in_quote = ""
        elif ch == "#" and not in_quote:
            break
        out_chars.append(ch)
    cleaned = "".join(out_chars).strip()
    if not cleaned:
        return None

    m = re.match(r"^([A-Za-z][A-Za-z0-9]*)\s*(?:=|\s)\s*(.+)$", cleaned)
    if not m:
        return None
    key = m.group(1).lower()
    val = m.group(2).strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1]
    return key, val


def _is_wildcard_or_git_host(alias: str, hostname: str) -> bool:
    if any(ch in alias for ch in ("*", "?", "!")):
        return True
    low_a = alias.lower()
    low_h = (hostname or alias).lower()
    if low_a in _SKIP_GIT_HOSTS or low_h in _SKIP_GIT_HOSTS:
        return True
    return False


def _read_ssh_config_lines(cfg_path: str, root: str, visited: set) -> List[str]:
    real = os.path.realpath(cfg_path)
    if real in visited or not os.path.isfile(cfg_path):
        return []
    visited.add(real)
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="replace") as fh:
            raw_lines = fh.readlines()
    except OSError:
        return []

    expanded: List[str] = []
    for line in raw_lines:
        parsed = _split_ssh_config_line(line)
        if parsed is not None and parsed[0] == "include":
            try:
                pats = shlex.split(parsed[1])
            except ValueError:
                pats = parsed[1].split()
            for pat in pats:
                full_pat = os.path.expanduser(pat)
                if not os.path.isabs(full_pat):
                    full_pat = os.path.join(root, full_pat)
                for match in sorted(glob.glob(full_pat)):
                    if os.path.isfile(match):
                        expanded.extend(_read_ssh_config_lines(match, root, visited))
            continue
        expanded.append(line)
    return expanded


def parse_ssh_config_text(
    lines: Sequence[str],
    *,
    default_user: str = "",
    source: str = "ssh_config",
    expand_local_paths: bool = True,
    ssh_dir: Optional[str] = None,
) -> List[SSHHostEntry]:
    """Parse concrete Host entries from ssh_config text lines (local or remote)."""
    if not lines:
        return []

    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    blocks: List[Tuple[List[str], Dict[str, str]]] = []
    cur_aliases: List[str] = []
    cur_opts: Dict[str, str] = {}
    fallback_user = default_user if default_user is not None else _local_username()

    for line in lines:
        parsed = _split_ssh_config_line(line)
        if parsed is None:
            continue
        key, val = parsed
        if key == "host":
            if cur_aliases:
                blocks.append((cur_aliases, cur_opts))
            try:
                cur_aliases = [a for a in shlex.split(val) if a]
            except ValueError:
                cur_aliases = [a for a in val.split() if a]
            cur_opts = {}
        elif key == "match":
            if cur_aliases:
                blocks.append((cur_aliases, cur_opts))
            cur_aliases = []
            cur_opts = {}
        elif cur_aliases:
            cur_opts.setdefault(key, val)

    if cur_aliases:
        blocks.append((cur_aliases, cur_opts))

    results: List[SSHHostEntry] = []
    for aliases, opts in blocks:
        hostname = opts.get("hostname", "")
        user = opts.get("user", fallback_user)
        try:
            port = int(opts.get("port", "22"))
        except ValueError:
            port = 22
        if port < 1 or port > 65535:
            port = 22
        ident = opts.get("identityfile", "")
        if ident and expand_local_paths:
            if ident.startswith("~"):
                ident = os.path.expanduser(ident)
            elif not os.path.isabs(ident):
                ident = os.path.join(root, ident)
        proxy_jump = opts.get("proxyjump", "")

        for alias in aliases:
            target_host = hostname or alias
            if _is_wildcard_or_git_host(alias, target_host):
                continue
            if _is_ignored_discovered_host(target_host):
                continue
            results.append(SSHHostEntry(
                name=alias,
                host=target_host,
                username=user,
                port=port,
                key_path=ident,
                remote_dir="~",
                passwordless_verified=False,
                last_verified_at=0.0,
                source=source,
                proxy_jump=proxy_jump,
            ))
    return results


def parse_ssh_config_hosts(ssh_dir: Optional[str] = None) -> List[SSHHostEntry]:
    """Parse concrete hosts from ~/.ssh/config (including Include files)."""
    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    cfg_path = os.path.join(root, "config")
    lines = _read_ssh_config_lines(cfg_path, root, set())
    return parse_ssh_config_text(
        lines,
        default_user=_local_username(),
        source="ssh_config",
        expand_local_paths=True,
        ssh_dir=root,
    )


# --------------------------------------------------------------------------
# Shell Alias / History, known_hosts, and Smart Key Matching
# --------------------------------------------------------------------------

_GENERIC_HOST_TOKENS = {
    "login", "ssh", "hpc", "cluster", "node", "gate", "gateway", "head",
    "com", "edu", "org", "net", "gov", "de", "ac", "in", "uk", "fr", "ch",
    "us", "www", "server", "remote", "host",
}


def _is_ignored_discovered_host(host: str) -> bool:
    low = (host or "").strip().lower().strip("[]")
    if not low:
        return True
    if low in _SKIP_GIT_HOSTS or low in ("localhost", "::1") or low.startswith("127."):
        return True
    if any(ch in low for ch in ("*", "?", "!", "$", "{", "}", "'", '"', ";", "|", "&", "<", ">")):
        return True
    return False


def _extract_ssh_cmd_target(
    cmd: str,
    *,
    allow_bare_host: bool = False,
    home_dir: Optional[str] = None,
) -> Optional[Tuple[str, str, int, str]]:
    """Extract (username, host, port, key_path) from a single ssh/sftp/scp command."""
    # Split chained commands (&&, ||, ;) and inspect each segment starting with ssh/sftp/scp
    segments = re.split(r"(?:&&|\|\||;)", cmd)
    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, comments=True)
        except ValueError:
            tokens = seg.split()
        if not tokens:
            continue
        idx = 0
        # Skip leading env assignments or sudo
        while idx < len(tokens) and (tokens[idx] == "sudo" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx])):
            idx += 1
        if idx >= len(tokens):
            continue
        prog = os.path.basename(tokens[idx]).lower()
        if prog not in ("ssh", "sftp", "scp"):
            continue
        args = tokens[idx + 1:]

        port = 22
        key_path = ""
        target = ""
        i = 0
        # Options that consume an argument in ssh/sftp/scp
        opts_with_arg = set("bcDEeFIiJLlmOopQRSWwP")
        while i < len(args):
            tok = args[i]
            if tok == "--":
                i += 1
                break
            if tok in ("-p", "-P") and i + 1 < len(args):
                try:
                    p_val = int(args[i + 1])
                    if 1 <= p_val <= 65535:
                        port = p_val
                except ValueError:
                    pass
                i += 2
                continue
            if tok == "-i" and i + 1 < len(args):
                kp = args[i + 1]
                if kp.startswith("~/") and home_dir:
                    kp = os.path.join(home_dir, kp[2:])
                elif kp.startswith("~"):
                    kp = os.path.expanduser(kp)
                key_path = kp
                i += 2
                continue
            if tok.startswith("-") and len(tok) > 1:
                if len(tok) == 2 and tok[1] in opts_with_arg:
                    i += 2
                else:
                    i += 1
                continue
            # Positional token
            if prog == "scp":
                m_scp = re.match(r"^([A-Za-z0-9._-]+)@([A-Za-z0-9._-]+):", tok)
                if m_scp:
                    user, host = m_scp.group(1), m_scp.group(2)
                    if not _is_ignored_discovered_host(host) and (allow_bare_host or "." in host):
                        return user, host, port, key_path
                i += 1
                continue
            target = tok
            break

        if not target:
            continue
        if "@" in target:
            user, host = target.split("@", 1)
            host = host.split(":", 1)[0] if prog == "sftp" else host
            if not user or not host:
                continue
            if any(ch in user for ch in ("$", "{", "}", "*", "?")):
                continue
            if _is_ignored_discovered_host(host):
                continue
            if not allow_bare_host and "." not in host:
                continue
            if not re.fullmatch(r"[A-Za-z0-9._-]+", host) or not re.fullmatch(r"[A-Za-z0-9._-]+", user):
                continue
            return user, host, port, key_path
    return None


def parse_shell_ssh_hosts(home_dir: Optional[str] = None) -> List[SSHHostEntry]:
    """Discover SSH hosts from shell RC aliases and zsh/bash/fish history files."""
    home = os.path.expanduser(home_dir) if home_dir else os.path.expanduser("~")
    if not os.path.isdir(home):
        return []

    by_key: Dict[Tuple[str, str, int], SSHHostEntry] = {}
    order: List[Tuple[str, str, int]] = []

    def _record(name: str, host: str, user: str, port: int, key_path: str, source: str) -> None:
        k = (host.lower(), user, int(port or 22))
        existing = by_key.get(k)
        if existing is None:
            by_key[k] = SSHHostEntry(
                name=name or host,
                host=host,
                username=user,
                port=port,
                key_path=key_path,
                remote_dir="~",
                passwordless_verified=False,
                source=source,
            )
            order.append(k)
            return
        # Prefer explicit alias names and explicit -i keys
        if source == "shell_alias" and existing.source != "shell_alias":
            existing.name = name or existing.name
            existing.source = "shell_alias"
        if key_path and not existing.key_path:
            existing.key_path = key_path

    # 1) Shell aliases in RC files
    alias_re = re.compile(r"""^\s*alias\s+([A-Za-z0-9._-]+)\s*=\s*(.+)$""")
    for rc_name in (".zshrc", ".zprofile", ".bashrc", ".bash_profile", ".profile"):
        rc_path = os.path.join(home, rc_name)
        if not os.path.isfile(rc_path):
            continue
        try:
            with open(rc_path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in lines:
            if line.lstrip().startswith("#") or "ssh" not in line and "sftp" not in line:
                continue
            m = alias_re.match(line)
            if not m:
                continue
            alias_name = m.group(1).strip()
            val = m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            parsed = _extract_ssh_cmd_target(val, allow_bare_host=True, home_dir=home)
            if parsed is not None:
                user, host, port, kp = parsed
                _record(alias_name, host, user, port, kp, "shell_alias")

    # 2) Shell history files (most recent entries last -> iterate reversed so latest wins)
    hist_files = (
        os.path.join(home, ".zsh_history"),
        os.path.join(home, ".bash_history"),
        os.path.join(home, ".local", "share", "fish", "fish_history"),
    )
    for hpath in hist_files:
        if not os.path.isfile(hpath):
            continue
        try:
            with open(hpath, "rb") as fh:
                raw_text = fh.read().decode("utf-8", errors="ignore")
        except OSError:
            continue
        is_fish = hpath.endswith("fish_history")
        for line in reversed(raw_text.splitlines()):
            if is_fish:
                s = line.lstrip()
                if not s.startswith("- cmd:"):
                    continue
                cmd = s[6:].strip()
            else:
                cmd = line.strip()
                if cmd.startswith(": ") and ";" in cmd:
                    cmd = cmd.split(";", 1)[1].strip()
            if not cmd or ("ssh" not in cmd and "sftp" not in cmd and "scp" not in cmd):
                continue
            parsed = _extract_ssh_cmd_target(cmd, allow_bare_host=False, home_dir=home)
            if parsed is not None:
                user, host, port, kp = parsed
                _record(host, host, user, port, kp, "shell_history")

    return [by_key[k] for k in order]


def parse_known_hosts(
    ssh_dir: Optional[str] = None,
    extra_known_hosts: Optional[str] = None,
) -> List[SSHHostEntry]:
    """Parse plain hostnames and [host]:port entries from known_hosts files."""
    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    files = [os.path.join(root, "known_hosts")]
    if extra_known_hosts:
        files.append(os.path.expanduser(extra_known_hosts))

    default_user = _local_username()
    seen = set()
    results: List[SSHHostEntry] = []

    for fpath in files:
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        for line in lines:
            raw = line.strip()
            if not raw or raw.startswith("#") or raw.startswith("|") or raw.startswith("@"):
                continue
            host_field = raw.split(None, 1)[0]
            for tok in host_field.split(","):
                tok = tok.strip()
                if not tok or tok.startswith("|"):
                    continue
                port = 22
                host = tok
                m_port = re.match(r"^\[([^\]]+)\]:(\d+)$", tok)
                if m_port:
                    host = m_port.group(1).strip()
                    try:
                        port = int(m_port.group(2))
                    except ValueError:
                        port = 22
                if _is_ignored_discovered_host(host):
                    continue
                key = (host.lower(), port)
                if key in seen:
                    continue
                seen.add(key)
                results.append(SSHHostEntry(
                    name=host,
                    host=host,
                    username=default_user,
                    port=port,
                    key_path="",
                    remote_dir="~",
                    passwordless_verified=False,
                    source="known_hosts",
                ))
    return results


def _match_key_for_host(host: str, username: str, keys: Sequence[dict]) -> str:
    """Pair a custom-named SSH key (e.g. id_ed25519_theochem) with a matching host."""
    if not host or not keys:
        return ""
    tokens = [
        t for t in re.split(r"[.\-_]+", host.lower())
        if len(t) >= 3 and t not in _GENERIC_HOST_TOKENS
    ]
    if not tokens:
        return ""

    best_score = 0
    best_is_ed = False
    best_path = ""

    for k in keys:
        name_low = str(k.get("name") or "").lower()
        pub_text = str(k.get("public_key_text") or "")
        pub_parts = pub_text.split(None, 2)
        comment_low = pub_parts[2].lower() if len(pub_parts) >= 3 else ""
        haystack_tokens = set(re.split(r"[^a-z0-9]+", f"{name_low} {comment_low}"))
        haystack_str = f"{name_low} {comment_low}"

        score = 0
        for tok in tokens:
            if tok in haystack_tokens:
                score += 3
            elif len(tok) >= 4 and tok in haystack_str:
                score += 2
        if score <= 0:
            continue
        is_ed = "ed25519" in str(k.get("key_type") or "").lower() or "ed25519" in name_low
        if score > best_score or (score == best_score and is_ed and not best_is_ed):
            best_score = score
            best_is_ed = is_ed
            best_path = str(k.get("private_path") or "")

    return best_path


def upsert_ssh_config_entry(entry: SSHHostEntry, ssh_dir: Optional[str] = None) -> str:
    """Create or update a fenced AutoChemy block inside ~/.ssh/config safely."""
    root = os.path.expanduser(ssh_dir) if ssh_dir else _default_ssh_dir()
    _mkdir_private(root)
    cfg_path = os.path.join(root, "config")
    alias = _safe_alias(entry.name, entry.host)

    start_marker = f"# >>> AutoChemy SSH: {alias} >>>"
    end_marker = f"# <<< AutoChemy SSH: {alias} <<<"

    block_lines = [
        start_marker,
        f"Host {alias}",
        f"    HostName {entry.host.strip()}",
        f"    User {entry.username.strip()}",
    ]
    if int(entry.port or 22) != 22:
        block_lines.append(f"    Port {int(entry.port)}")
    if entry.key_path and entry.key_path.strip():
        kp = os.path.expanduser(entry.key_path.strip())
        if " " in kp:
            block_lines.append(f'    IdentityFile "{kp}"')
        else:
            block_lines.append(f"    IdentityFile {kp}")
    if entry.proxy_jump and entry.proxy_jump.strip():
        block_lines.append(f"    ProxyJump {entry.proxy_jump.strip()}")
    block_lines.append("    ServerAliveInterval 60")
    block_lines.append(end_marker)
    block_text = "\n".join(block_lines) + "\n"

    existing = ""
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8", errors="replace") as fh:
                existing = fh.read()
        except OSError:
            existing = ""

    pattern = re.compile(
        re.escape(start_marker) + r".*?" + re.escape(end_marker) + r"\r?\n?",
        re.S,
    )
    if pattern.search(existing):
        updated = pattern.sub(lambda _m: block_text, existing, count=1)
    else:
        sep = ""
        if existing and not existing.endswith("\n"):
            sep = "\n\n"
        elif existing and not existing.endswith("\n\n"):
            sep = "\n"
        updated = existing + sep + block_text

    _write_file_mode(cfg_path, updated.encode("utf-8"), 0o600)
    return alias


# --------------------------------------------------------------------------
# Persistent Host Store
# --------------------------------------------------------------------------

class SSHHostStore:
    """Persists saved SSH hosts, verification status, and dialog preferences."""

    def __init__(self, path: str = SSH_CONFIG_JSON):
        self.path = path
        self._lock = threading.RLock()
        self.enable_remote_dialogs: bool = True
        self.default_key_path: str = ""
        self.last_dialog_location: str = "local"
        self.last_remote_dirs: Dict[str, str] = {}
        self.ignored_hosts: set[str] = set()
        self.hosts: Dict[str, SSHHostEntry] = {}
        self.remote_hops: Dict[str, SSHHostEntry] = {}
        self.load()

    @staticmethod
    def _ignore_key(host: str, username: str, port: int) -> str:
        return f"{(username or '').strip()}@{(host or '').strip().lower()}:{int(port or 22)}"

    def load(self) -> None:
        with self._lock:
            raw = hb._read_json(self.path, {})
            if not isinstance(raw, dict):
                raw = {}
            self.enable_remote_dialogs = bool(raw.get("enable_remote_dialogs", True))
            self.default_key_path = str(raw.get("default_key_path") or "").strip()
            self.last_dialog_location = str(raw.get("last_dialog_location") or "local").strip() or "local"
            lrd = raw.get("last_remote_dirs", {})
            self.last_remote_dirs = {str(k): str(v) for k, v in lrd.items()} if isinstance(lrd, dict) else {}
            ign = raw.get("ignored_hosts", [])
            self.ignored_hosts = {str(x) for x in ign if x} if isinstance(ign, list) else set()
            self.hosts = {}
            hosts_raw = raw.get("hosts", {})
            if isinstance(hosts_raw, dict):
                for name, data in hosts_raw.items():
                    if isinstance(data, dict):
                        item = dict(data)
                        item.setdefault("name", name)
                        entry = SSHHostEntry.from_dict(item)
                        if entry.host:
                            self.hosts[entry.name] = entry
            self.remote_hops = {}
            hops_raw = raw.get("remote_hops", {})
            if isinstance(hops_raw, dict):
                for name, data in hops_raw.items():
                    if isinstance(data, dict):
                        item = dict(data)
                        item.setdefault("name", name)
                        entry = SSHHostEntry.from_dict(item)
                        if entry.host:
                            self.remote_hops[entry.name] = entry

    def save(self) -> None:
        with self._lock:
            payload = {
                "version": 1,
                "enable_remote_dialogs": bool(self.enable_remote_dialogs),
                "default_key_path": self.default_key_path,
                "last_dialog_location": self.last_dialog_location,
                "last_remote_dirs": dict(self.last_remote_dirs),
                "ignored_hosts": sorted(self.ignored_hosts),
                "hosts": {n: e.to_dict() for n, e in sorted(self.hosts.items())},
                "remote_hops": {n: e.to_dict() for n, e in sorted(self.remote_hops.items())},
            }
            hb._atomic_write_json(self.path, payload)

    def upsert_remote_hops(self, entries: Sequence[SSHHostEntry]) -> int:
        """Persist remote-discovered multi-hop entries (deduped by name)."""
        changed = 0
        with self._lock:
            for entry in entries:
                if not entry.host.strip():
                    continue
                key_name = entry.name.strip() or entry.host.strip()
                prev = self.remote_hops.get(key_name)
                if prev is not None and prev.to_dict() == entry.to_dict():
                    continue
                self.remote_hops[key_name] = SSHHostEntry.from_dict(entry.to_dict())
                changed += 1
            if changed:
                self.save()
        return changed

    def delete_remote_hop(self, name: str) -> None:
        with self._lock:
            if name in self.remote_hops:
                self.remote_hops.pop(name, None)
                self.save()

    def ignore_host(self, entry: SSHHostEntry) -> None:
        with self._lock:
            self.ignored_hosts.add(self._ignore_key(entry.host, entry.username, entry.port))
            self.save()

    def clear_ignored_hosts(self) -> None:
        with self._lock:
            self.ignored_hosts.clear()
            self.save()

    def upsert_host(self, entry: SSHHostEntry, old_name: Optional[str] = None) -> None:
        if not entry.name.strip():
            entry.name = entry.host.strip()
        if not entry.host.strip():
            raise hb.HPCError("Server host address is required.")
        if not entry.username.strip():
            raise hb.HPCError("Username is required.")
        with self._lock:
            if old_name and old_name != entry.name:
                self.hosts.pop(old_name, None)
            self.hosts[entry.name] = entry
            self.save()

    def delete_host(self, name: str) -> None:
        with self._lock:
            self.hosts.pop(name, None)
            self.remote_hops.pop(name, None)
            self.last_remote_dirs.pop(name, None)
            self.save()

    def mark_verified(self, name: str, verified: bool, remote_dir: str = "") -> None:
        with self._lock:
            entry = self.hosts.get(name) or self.remote_hops.get(name)
            if entry is not None:
                entry.passwordless_verified = bool(verified)
                entry.last_verified_at = time.time() if verified else 0.0
                if remote_dir:
                    entry.remote_dir = remote_dir
                self.save()

    def set_last_remote_dir(self, name: str, path: str) -> None:
        if not name or not path:
            return
        with self._lock:
            self.last_remote_dirs[name] = path
            self.save()

    def get_last_remote_dir(self, name: str, fallback: str = "~") -> str:
        with self._lock:
            return self.last_remote_dirs.get(name, fallback) or fallback

    def all_hosts(
        self,
        include_ssh_config: bool = True,
        include_job_manager: bool = True,
        include_shell_history: bool = True,
        include_known_hosts: bool = True,
        ssh_dir: Optional[str] = None,
        home_dir: Optional[str] = None,
        hpc_profiles_path: Optional[str] = None,
    ) -> List[SSHHostEntry]:
        """Merge saved AutoChemy hosts, Job Manager profiles, ~/.ssh/config, shell history, and known_hosts."""
        with self._lock:
            local_keys = discover_local_ssh_keys(ssh_dir)
            merged: List[SSHHostEntry] = []
            seen: Dict[Tuple[str, str, int], SSHHostEntry] = {}
            seen_host_port: set[Tuple[str, int]] = set()

            def _add(cand: SSHHostEntry, *, is_saved: bool = False, skip_if_host_port_seen: bool = False) -> None:
                host_l = cand.host.strip().lower()
                user_s = cand.username.strip()
                port_i = int(cand.port or 22)
                if not host_l:
                    return
                if not is_saved and self._ignore_key(host_l, user_s, port_i) in self.ignored_hosts:
                    return
                if skip_if_host_port_seen and (host_l, port_i) in seen_host_port:
                    return
                key = (host_l, user_s, port_i)
                if key in seen:
                    existing = seen[key]
                    if not existing.key_path and cand.key_path:
                        existing.key_path = cand.key_path
                    if not existing.passwordless_verified and cand.passwordless_verified:
                        existing.passwordless_verified = True
                        existing.last_verified_at = cand.last_verified_at
                    if not existing.proxy_jump and cand.proxy_jump:
                        existing.proxy_jump = cand.proxy_jump
                    if (not existing.jump_mode or existing.jump_mode == "auto") and cand.jump_mode and cand.jump_mode != "auto":
                        existing.jump_mode = cand.jump_mode
                    if not existing.remote_alias and cand.remote_alias:
                        existing.remote_alias = cand.remote_alias
                    if not existing.remote_key_hint and cand.remote_key_hint:
                        existing.remote_key_hint = cand.remote_key_hint
                    if not existing.discovered_via and cand.discovered_via:
                        existing.discovered_via = cand.discovered_via
                    return
                copy_entry = SSHHostEntry.from_dict(cand.to_dict())
                if not copy_entry.key_path and not copy_entry.remote_key_hint:
                    matched = _match_key_for_host(copy_entry.host, copy_entry.username, local_keys)
                    if matched:
                        copy_entry.key_path = matched
                seen[key] = copy_entry
                seen_host_port.add((host_l, port_i))
                merged.append(copy_entry)

            # 1) Saved AutoChemy SSH hosts
            for entry in sorted(self.hosts.values(), key=lambda e: (e.hop_depth(), e.name.lower())):
                _add(entry, is_saved=True)

            # 2) Job Manager SSH profiles
            if include_job_manager:
                try:
                    pstore = hb.ProfileStore(hpc_profiles_path or hb.PROFILES_PATH)
                    for name in pstore.names():
                        prof = pstore.get(name)
                        if prof is None or prof.connection != "ssh" or not prof.host.strip():
                            continue
                        _add(SSHHostEntry(
                            name=prof.name,
                            host=prof.host.strip(),
                            username=prof.username.strip(),
                            port=int(prof.port or 22),
                            key_path=(prof.key_path or "").strip(),
                            remote_dir=(prof.remote_base_dir or "~").strip() or "~",
                            passwordless_verified=False,
                            source="job_manager",
                            proxy_jump=(prof.proxy_jump or "").strip(),
                            jump_mode=(prof.jump_mode or "auto").strip() or "auto",
                            remote_alias=(prof.remote_alias or "").strip(),
                        ))
                except Exception:
                    pass

            # 3) ~/.ssh/config hosts (including Include directives)
            if include_ssh_config:
                for entry in parse_ssh_config_hosts(ssh_dir):
                    _add(entry)

            # 4) Remote-discovered multi-hop entries (also enrich existing ssh_config hosts)
            for entry in sorted(self.remote_hops.values(), key=lambda e: (e.hop_depth(), e.name.lower())):
                _add(entry)

            # 5) Shell RC aliases & history (skip real ~ when caller passed isolated ssh_dir without home_dir)
            if include_shell_history and (home_dir is not None or ssh_dir is None):
                for entry in parse_shell_ssh_hosts(home_dir):
                    _add(entry)

            # 6) ~/.ssh/known_hosts (only fill hosts not already seen from higher-priority sources)
            if include_known_hosts:
                extra_kh = hb.KNOWN_HOSTS_PATH if ssh_dir is None else None
                for entry in parse_known_hosts(ssh_dir, extra_known_hosts=extra_kh):
                    _add(entry, skip_if_host_port_seen=True)

            merged.sort(key=lambda e: (e.hop_depth(), e.name.lower()))
            return merged

    def has_remote_access_available(
        self,
        ssh_dir: Optional[str] = None,
        home_dir: Optional[str] = None,
        hpc_profiles_path: Optional[str] = None,
    ) -> bool:
        """Return True if remote SSH file browsing should be offered in file dialogs."""
        if not self.enable_remote_dialogs:
            return False
        hosts = self.all_hosts(
            ssh_dir=ssh_dir,
            home_dir=home_dir,
            hpc_profiles_path=hpc_profiles_path,
        )
        if not hosts:
            return False
        if any(h.passwordless_verified or h.source in ("autochemy", "job_manager") for h in hosts):
            return True
        return len(discover_local_ssh_keys(ssh_dir)) > 0


# --------------------------------------------------------------------------
# Verification & 1-Click Key Installation
# --------------------------------------------------------------------------

def test_passwordless_ssh(
    entry: SSHHostEntry,
    confirm: Optional[hb.ConfirmFn] = None,
    timeout: float = 10.0,
) -> Tuple[bool, str]:
    """Verify key/agent-only SSH + SFTP login (Direct, ProxyJump, or Remote Hop)."""
    prof = entry.to_cluster_profile()
    conn = hb.SSHConnection(
        prof,
        prompt=None,
        confirm=confirm,
        connect_timeout=timeout,
        io_timeout=timeout,
    )
    try:
        conn.connect()
        home = conn.home()
        mode_desc = {
            "direct": "Direct",
            "proxy_jump": "ProxyJump (local key)",
            "remote_hop": "Remote Hop (jump server key)",
        }.get(conn.active_mode, conn.active_mode)
        route = entry.route_label()
        return True, (
            f"Passwordless SSH verified via {mode_desc} "
            f"[{route}] ({entry.display_target()}, home: {home})"
        )
    except hb.HostKeyChanged as exc:
        return False, str(exc)
    except hb.AuthCancelled as exc:
        msg = str(exc)
        if "password" in msg.lower() or "otp" in msg.lower() or "neither local" in msg.lower():
            return False, (
                f"Server {entry.display_target()} [{entry.route_label()}] still asks for a password or OTP. "
                "Install your public key or verify the jump server's SSH key."
            )
        return False, msg
    except hb.HPCError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"SSH test failed: {exc}"
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Recursive Remote SSH Key & Multi-Hop Host Discovery ("The Loop")
# --------------------------------------------------------------------------

_REMOTE_INSPECT_SCRIPT = (
    "printf '__AC_USER__%s\\n' \"${USER:-$(whoami 2>/dev/null)}\"; "
    "printf '__AC_HOST__%s\\n' \"$(hostname -s 2>/dev/null || hostname 2>/dev/null)\"; "
    "printf '__AC_KEYS_START__\\n'; "
    "if [ -d ~/.ssh ]; then "
    "  for p in ~/.ssh/*.pub; do "
    "    [ -f \"$p\" ] && basename \"$p\" .pub; "
    "  done; "
    "fi; "
    "printf '__AC_KEYS_END__\\n'; "
    "printf '__AC_CFG_START__\\n'; "
    "[ -r ~/.ssh/config ] && cat ~/.ssh/config; "
    "if [ -d ~/.ssh/config.d ]; then "
    "  for f in ~/.ssh/config.d/*; do "
    "    [ -r \"$f\" ] && printf '\\n' && cat \"$f\"; "
    "  done; "
    "fi; "
    "printf '\\n__AC_CFG_END__\\n'"
)


def inspect_remote_ssh_env(conn: hb.Connection, timeout: float = 15.0) -> dict:
    """Read-only inspection of a connected remote server's ~/.ssh/config and public keys."""
    rc, out, err = conn.run(_REMOTE_INSPECT_SCRIPT, timeout=timeout)
    if rc != 0 and "__AC_CFG_START__" not in out:
        raise hb.HPCError(f"Could not inspect remote ~/.ssh: {(err or out).strip()}")

    remote_user = ""
    remote_host = ""
    remote_keys: List[str] = []
    cfg_lines: List[str] = []
    section = ""

    for line in out.splitlines():
        if line.startswith("__AC_USER__"):
            remote_user = line[len("__AC_USER__"):].strip()
            continue
        if line.startswith("__AC_HOST__"):
            remote_host = line[len("__AC_HOST__"):].strip()
            continue
        if line == "__AC_KEYS_START__":
            section = "keys"
            continue
        if line == "__AC_KEYS_END__":
            section = ""
            continue
        if line == "__AC_CFG_START__":
            section = "cfg"
            continue
        if line == "__AC_CFG_END__":
            section = ""
            continue
        if section == "keys":
            k = line.strip()
            if k and k not in _IGNORE_KEY_FILENAMES and k not in remote_keys:
                remote_keys.append(k)
        elif section == "cfg":
            cfg_lines.append(line)

    hosts = parse_ssh_config_text(
        cfg_lines,
        default_user=remote_user,
        source="remote_ssh_config",
        expand_local_paths=False,
    )
    return {
        "user": remote_user,
        "hostname": remote_host,
        "keys": remote_keys,
        "hosts": hosts,
    }


def discover_remote_hops(
    seed_entries: Sequence[SSHHostEntry],
    *,
    existing_conns: Optional[Dict[str, hb.Connection]] = None,
    pool: Optional[hb.ConnectionPool] = None,
    store: Optional[SSHHostStore] = None,
    max_depth: int = 4,
    recursive: bool = True,
    confirm: Optional[hb.ConfirmFn] = None,
    progress: Optional[Callable[[str], None]] = None,
    connect_timeout: float = 8.0,
) -> dict:
    """Recursively discover downstream SSH hosts & remote keys up to max_depth with cycle guards.

    Returns a dict:
      {
        "discovered": List[SSHHostEntry],
        "remote_keys": Dict[str, List[str]],
        "max_depth_reached": int,
        "depth_limit": int,
        "cycles": List[str],
        "errors": List[str],
      }
    """
    from collections import deque

    depth_limit = max(1, min(int(max_depth or 4), hb.MAX_HOP_DEPTH))
    discovered: List[SSHHostEntry] = []
    discovered_by_key: Dict[Tuple[str, str, int], SSHHostEntry] = {}
    remote_keys_map: Dict[str, List[str]] = {}
    cycles: List[str] = []
    errors: List[str] = []
    max_depth_reached = 1

    # Queue items: (entry, chain_names, visited_host_ports, visited_names, pre_conn)
    queue_items = deque()
    temp_conns: List[hb.Connection] = []
    inspected_nodes: set = set()

    def _say(msg: str) -> None:
        if progress is not None:
            try:
                progress(msg)
            except Exception:
                pass

    for seed in seed_entries:
        if not seed or not seed.host.strip():
            continue
        chain = seed.route_chain()
        v_hp = {(seed.host.strip().lower(), int(seed.port or 22))}
        v_names = {c.strip().lower() for c in chain if c}
        pre = existing_conns.get(seed.name) if existing_conns else None
        queue_items.append((seed, chain, v_hp, v_names, pre))
        max_depth_reached = max(max_depth_reached, len(chain))

    try:
        while queue_items:
            cur_entry, cur_chain, v_hp, v_names, pre_conn = queue_items.popleft()
            cur_depth = len(cur_chain)
            if cur_depth >= depth_limit:
                continue

            node_sig = (cur_entry.host.strip().lower(), int(cur_entry.port or 22), cur_entry.username.strip())
            if node_sig in inspected_nodes:
                continue
            inspected_nodes.add(node_sig)

            _say(f"Scanning Depth {cur_depth} ({' -> '.join(cur_chain)}) for remote SSH keys/hosts...")
            conn = pre_conn
            if conn is None or not conn.is_alive():
                try:
                    if pool is not None and pool.is_connected(cur_entry.name):
                        conn = pool.get(cur_entry.to_cluster_profile(), prompt=None, confirm=confirm,
                                        connect_timeout=connect_timeout)
                    else:
                        c_new = hb.SSHConnection(
                            cur_entry.to_cluster_profile(),
                            prompt=None,
                            confirm=confirm,
                            connect_timeout=connect_timeout,
                            io_timeout=max(connect_timeout, 12.0),
                        ).connect()
                        temp_conns.append(c_new)
                        conn = c_new
                except Exception as exc:
                    errors.append(f"D{cur_depth} ({cur_entry.name}): {exc}")
                    continue

            try:
                env_info = inspect_remote_ssh_env(conn, timeout=max(connect_timeout, 12.0))
            except Exception as exc:
                errors.append(f"Inspect {cur_entry.name}: {exc}")
                continue

            r_keys = env_info.get("keys") or []
            if r_keys:
                remote_keys_map[cur_entry.name] = list(r_keys)
            r_hostname = (env_info.get("hostname") or "").strip().lower()
            v_names_ext = set(v_names)
            if r_hostname:
                v_names_ext.add(r_hostname)

            for rh in env_info.get("hosts") or []:
                rh_host_l = rh.host.strip().lower()
                rh_name_l = rh.name.strip().lower()
                rh_port = int(rh.port or 22)
                if (rh_host_l, rh_port) in v_hp or rh_name_l in v_names_ext or rh_host_l in v_names_ext:
                    cycles.append(f"Loop skipped: {' -> '.join(cur_chain)} -> {rh.name} (already in chain)")
                    continue

                next_depth = cur_depth + 1
                next_chain = cur_chain + [rh.name]
                key_hint = ""
                if rh.key_path:
                    key_hint = f"{cur_entry.name}:{os.path.basename(rh.key_path)}"
                elif r_keys:
                    key_hint = f"{cur_entry.name}:{r_keys[0]}" + (f" (+{len(r_keys) - 1})" if len(r_keys) > 1 else "")

                child = SSHHostEntry(
                    name=rh.name,
                    host=rh.host,
                    username=rh.username or cur_entry.username,
                    port=rh_port,
                    key_path="",
                    remote_dir="~",
                    passwordless_verified=False,
                    last_verified_at=0.0,
                    source=f"remote_hop:{cur_entry.name}",
                    proxy_jump=",".join(cur_chain),
                    jump_mode="auto",
                    remote_alias=rh.name,
                    remote_key_hint=key_hint,
                    discovered_via=cur_entry.name,
                )

                # Probe passwordless reachability by hopping directly through the live `conn`
                # (fast: reuses parent transport and works at Depth 3+ even before store save)
                child_conn: Optional[hb.Connection] = None
                if recursive and isinstance(conn, hb.SSHConnection):
                    _say(f"Probing Depth {next_depth} ({' -> '.join(next_chain)})...")
                    try:
                        helper = hb.SSHConnection(
                            child.to_cluster_profile(),
                            prompt=None,
                            confirm=confirm,
                            connect_timeout=connect_timeout,
                            io_timeout=max(connect_timeout, 12.0),
                        )
                        c_probe = helper._connect_step_via_parent(
                            conn,
                            child.to_cluster_profile(),
                            allow_interactive=False,
                        )
                        temp_conns.append(c_probe)
                        child_conn = c_probe
                        child.passwordless_verified = True
                        child.last_verified_at = time.time()
                        try:
                            child.remote_dir = c_probe.home() or "~"
                        except Exception:
                            pass
                    except Exception:
                        child_conn = None

                max_depth_reached = max(max_depth_reached, next_depth)
                d_key = (child.host.lower(), child.username, child.port)
                if d_key not in discovered_by_key or (
                    child.passwordless_verified and not discovered_by_key[d_key].passwordless_verified
                ):
                    discovered_by_key[d_key] = child

                if recursive and child_conn is not None and next_depth < depth_limit:
                    next_v_hp = set(v_hp) | {(rh_host_l, rh_port)}
                    next_v_names = set(v_names_ext) | {rh_name_l, rh_host_l}
                    queue_items.append((child, next_chain, next_v_hp, next_v_names, child_conn))
    finally:
        for tc in reversed(temp_conns):
            try:
                tc.close()
            except Exception:
                pass

    discovered = sorted(discovered_by_key.values(), key=lambda e: (e.hop_depth(), e.name.lower()))
    if store is not None and discovered:
        store.upsert_remote_hops(discovered)

    return {
        "discovered": discovered,
        "remote_keys": remote_keys_map,
        "max_depth_reached": max_depth_reached,
        "depth_limit": depth_limit,
        "cycles": cycles,
        "errors": errors,
    }


def _append_authorized_key_sftp(conn: hb.SSHConnection, key_line: str) -> None:
    """Fallback key installer via SFTP when shell execution is unavailable."""
    home = conn.home()
    ssh_dir = posixpath.join(home, ".ssh")
    ak_path = posixpath.join(ssh_dir, "authorized_keys")
    sftp = conn._sftp
    if sftp is None:
        raise hb.HPCError("SFTP session unavailable.")
    try:
        sftp.stat(ssh_dir)
    except OSError:
        sftp.mkdir(ssh_dir, mode=0o700)
    try:
        sftp.chmod(ssh_dir, 0o700)
    except OSError:
        pass

    existing = ""
    try:
        with sftp.open(ak_path, "r") as fh:
            raw = fh.read()
            existing = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    except OSError:
        existing = ""

    lines = [ln.strip() for ln in existing.splitlines()]
    if key_line not in lines:
        sep = "\n" if (existing and not existing.endswith("\n")) else ""
        data = (existing + sep + key_line + "\n").encode("utf-8")
        conn.put_bytes(ak_path, data, mode=0o600)
    else:
        try:
            sftp.chmod(ak_path, 0o600)
        except OSError:
            pass


def install_public_key_remote(
    entry: SSHHostEntry,
    public_key_text: str,
    prompt: Optional[hb.PromptFn],
    confirm: Optional[hb.ConfirmFn],
) -> Tuple[bool, str]:
    """Install public_key_text on the remote host using a single login, then verify."""
    key_line = " ".join((public_key_text or "").strip().splitlines()).strip()
    if not key_line:
        return False, "No public key text found to install."

    # 1. Check if passwordless SSH already works
    ok_pre, msg_pre = test_passwordless_ssh(entry, confirm=confirm)
    if ok_pre:
        return True, "Passwordless SSH is already active on this server!"

    # 2. Connect once with password / OTP / interactive prompt
    prof = entry.to_cluster_profile()
    conn = hb.SSHConnection(prof, prompt=prompt, confirm=confirm)
    try:
        conn.connect()
        cmd = build_manual_install_command(key_line)
        rc, _out, err = conn.run(cmd, timeout=30)
        if rc != 0:
            try:
                _append_authorized_key_sftp(conn, key_line)
            except Exception as sftp_exc:
                detail = (err or "").strip() or str(sftp_exc)
                return False, f"Logged in, but could not update ~/.ssh/authorized_keys: {detail}"
    except hb.AuthCancelled as exc:
        return False, str(exc)
    except hb.HostKeyChanged as exc:
        return False, str(exc)
    except hb.HPCError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"Could not install key: {exc}"
    finally:
        conn.close()

    # 3. Verify key-only login immediately
    ok_post, msg_post = test_passwordless_ssh(entry, confirm=confirm)
    if ok_post:
        return True, "Passwordless SSH enabled and verified!"
    return False, (
        "Public key was added to ~/.ssh/authorized_keys, but passwordless login did not succeed yet.\n"
        "Some HPC clusters still require 2FA/OTP, restrict authorized_keys permissions, or use a web portal.\n"
        f"Details: {msg_post}"
    )


# --------------------------------------------------------------------------
# Remote File Cache & Sync
# --------------------------------------------------------------------------

class RemoteFileManager:
    """Downloads remote SSH files/directories into a local cache and stages uploads."""

    def __init__(self, pool: Optional[hb.ConnectionPool] = None, cache_root: str = SSH_REMOTE_CACHE_DIR):
        self.pool = pool if pool is not None else hb.ConnectionPool()
        self.cache_root = os.path.abspath(cache_root)
        self._origin_map: Dict[str, Tuple[str, str]] = {}
        self._lock = threading.RLock()

    def _cache_path_for(self, entry_name: str, remote_path: str) -> str:
        safe_host = hb.safe_name(entry_name, fallback="host")
        host_root = os.path.abspath(os.path.join(self.cache_root, safe_host))
        raw_posix = (remote_path or "").replace("\\", "/")
        parts = [p for p in raw_posix.split("/") if p and p not in (".", "..")]
        if not parts:
            parts = ["root"]
        # Guard against traversal after normpath/abspath
        dest = os.path.abspath(os.path.join(host_root, *parts))
        if not dest.startswith(host_root + os.sep) and dest != host_root:
            raise hb.HPCError(f"Unsafe remote path rejected: {remote_path}")
        return dest

    def _remote_stat(self, conn: hb.Connection, remote_path: str) -> Tuple[int, float]:
        expanded = conn.expand(remote_path)
        if isinstance(conn, hb.SSHConnection):
            conn._need()
            with conn._lock:
                st = conn._sftp.stat(expanded)
            return int(st.st_size or 0), float(st.st_mtime or 0.0)
        st = os.stat(expanded)
        return int(st.st_size or 0), float(st.st_mtime or 0.0)

    def _is_cached_fresh(self, local_path: str, remote_size: int, remote_mtime: float) -> bool:
        if not os.path.isfile(local_path):
            return False
        try:
            st = os.stat(local_path)
            if int(st.st_size) != int(remote_size):
                return False
            if remote_mtime > 0 and abs(float(st.st_mtime) - float(remote_mtime)) >= 1.5:
                return False
            return True
        except OSError:
            return False

    def origin_for(self, local_path: str) -> Optional[Tuple[str, str]]:
        with self._lock:
            return self._origin_map.get(os.path.abspath(local_path))

    def _download_one(
        self,
        conn: hb.Connection,
        entry_name: str,
        remote_path: str,
        *,
        size: Optional[int] = None,
        mtime: Optional[float] = None,
        progress: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> str:
        if cancel_event is not None and cancel_event.is_set():
            raise hb.AuthCancelled("Transfer cancelled.")
        expanded = conn.expand(remote_path)
        if size is None or mtime is None:
            size, mtime = self._remote_stat(conn, expanded)
        local_path = self._cache_path_for(entry_name, expanded)
        if self._is_cached_fresh(local_path, size, mtime):
            with self._lock:
                self._origin_map[os.path.abspath(local_path)] = (entry_name, expanded)
            return local_path

        def _prog_cb(done_b: int, total_b: int) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise hb.AuthCancelled("Transfer cancelled.")
            if progress is not None:
                progress(done_b, total_b)

        cb = _prog_cb if (cancel_event is not None or progress is not None) else None
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        tmp_path = f"{local_path}.tmp-{os.getpid()}-{threading.get_ident()}"
        try:
            conn.get_file(expanded, tmp_path, progress=cb)
            if mtime and mtime > 0:
                try:
                    os.utime(tmp_path, (mtime, mtime))
                except OSError:
                    pass
            os.replace(tmp_path, local_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        with self._lock:
            self._origin_map[os.path.abspath(local_path)] = (entry_name, expanded)
        return local_path

    def fetch_remote_file(
        self,
        entry: SSHHostEntry,
        remote_path: str,
        *,
        conn: Optional[hb.Connection] = None,
        prompt: Optional[hb.PromptFn] = None,
        confirm: Optional[hb.ConfirmFn] = None,
        progress: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> str:
        active = conn or self.pool.get(entry.to_cluster_profile(), prompt=prompt, confirm=confirm)
        return self._download_one(
            active,
            entry.name,
            remote_path,
            progress=progress,
            cancel_event=cancel_event,
        )

    def _fetch_directory_via_tar(
        self,
        active: hb.SSHConnection,
        entry_name: str,
        base_remote: str,
        local_dir: str,
        *,
        progress: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        skip_scratch: bool = True,
        recursive: bool = True,
        max_depth: int = 6,
        max_files: int = 5000,
        max_total_bytes: int = 512 * 1024 * 1024,
        lightweight_scan: bool = False,
    ) -> bool:
        """Fast streaming tar.gz directory sync over SSH. Returns True on success, False to fall back."""
        import tarfile

        depth_arg = f"-maxdepth {max(1, int(max_depth) + 1)}" if recursive else "-maxdepth 1"
        skip_pats = _LIGHTWEIGHT_SCAN_SKIP_PATTERNS if lightweight_scan else (
            _SCRATCH_PATTERNS if skip_scratch else ()
        )
        prune_parts = ["-name '.*'"]
        if lightweight_scan:
            for dpat in _LIGHTWEIGHT_SCAN_SKIP_DIRS:
                prune_parts.append(f"-name {shlex.quote(dpat)}")
        prune_expr = f"\\( -type d ! -name '.' \\( {' -o '.join(prune_parts)} \\) -prune \\) -o"

        not_parts = [f"! -iname {shlex.quote(pat)}" for pat in skip_pats]
        filter_expr = " ".join(not_parts)

        find_core = f"find . {depth_arg} {prune_expr} \\( -type f {filter_expr} -print0 \\)"
        remote_cmd = (
            f"cd {shlex.quote(base_remote)} || exit 2; "
            f"command -v tar >/dev/null 2>&1 || exit 127; "
            f"first=$({find_core} 2>/dev/null | head -c 1 | wc -c); "
            f"[ \"$first\" -eq 0 ] && exit 0; "
            f"{find_core} 2>/dev/null | tar --null -T - -czf -"
        )

        os.makedirs(local_dir, exist_ok=True)
        tmp_tar = os.path.join(local_dir, f".autochemy_sync_{os.getpid()}_{threading.get_ident()}.tar.gz")
        chan = None
        total_read = 0
        try:
            chan = active.open_exec_channel(remote_cmd, timeout=180.0, login_shell=False)
            last_report = 0.0
            with open(tmp_tar, "wb") as fh:
                eof = False
                while not eof:
                    if cancel_event is not None and cancel_event.is_set():
                        raise hb.AuthCancelled("Folder sync cancelled.")
                    progressed = False
                    while chan.recv_ready():
                        chunk = chan.recv(65536)
                        if not chunk:
                            eof = True
                            break
                        fh.write(chunk)
                        total_read += len(chunk)
                        progressed = True
                        if total_read > max_total_bytes:
                            raise hb.HPCError(
                                f"Remote folder archive exceeds {max_total_bytes / (1024 ** 2):.0f} MB limit. "
                                "Pick a smaller subfolder or enable Fast project scan."
                            )
                        now = time.time()
                        if progress is not None and (now - last_report) >= 0.15:
                            last_report = now
                            mb = total_read / (1024.0 * 1024.0)
                            progress(50, 100, f"Streaming archive ({mb:.1f} MB)...")
                    while chan.recv_stderr_ready():
                        # Drain stderr so remote buffer never stalls
                        chan.recv_stderr(4096)
                        progressed = True
                    if eof:
                        break
                    if chan.exit_status_ready() and not chan.recv_ready():
                        # Drain any remaining buffered bytes until true EOF (b"")
                        chan.settimeout(5.0)
                        while True:
                            try:
                                tail = chan.recv(65536)
                            except socket.timeout:
                                break
                            if not tail:
                                eof = True
                                break
                            fh.write(tail)
                            total_read += len(tail)
                        break
                    if not progressed:
                        time.sleep(0.02)
            rc = chan.recv_exit_status()
            if rc != 0:
                return False
            if total_read == 0:
                return True

            if progress is not None:
                progress(80, 100, f"Extracting ({total_read / (1024.0 * 1024.0):.1f} MB)...")

            root_abs = os.path.abspath(local_dir)
            extracted = 0
            total_unpacked = 0
            with tarfile.open(tmp_tar, "r:gz") as tf:
                members = tf.getmembers()
                if len(members) > max_files:
                    raise hb.HPCError(
                        f"Folder has {len(members)} files (limit {max_files}). "
                        "Pick a smaller subfolder or enable Fast project scan."
                    )
                for m in members:
                    if cancel_event is not None and cancel_event.is_set():
                        raise hb.AuthCancelled("Folder sync cancelled.")
                    if not m.isfile():
                        continue
                    rel = m.name.lstrip("./").replace("\\", "/")
                    parts = [p for p in rel.split("/") if p and p not in (".", "..")]
                    if not parts:
                        continue
                    dest = os.path.abspath(os.path.join(root_abs, *parts))
                    if not dest.startswith(root_abs + os.sep):
                        continue
                    total_unpacked += int(m.size or 0)
                    if total_unpacked > max_total_bytes:
                        raise hb.HPCError(
                            f"Unpacked folder exceeds {max_total_bytes / (1024 ** 2):.0f} MB limit. "
                            "Pick a smaller subfolder or enable Fast project scan."
                        )
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    src_f = tf.extractfile(m)
                    if src_f is None:
                        continue
                    with src_f, open(dest, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f, length=65536)
                    if m.mtime and m.mtime > 0:
                        try:
                            os.utime(dest, (m.mtime, m.mtime))
                        except OSError:
                            pass
                    remote_full = posixpath.join(base_remote, *parts)
                    with self._lock:
                        self._origin_map[dest] = (entry_name, remote_full)
                    extracted += 1
            if progress is not None:
                progress(100, 100, f"Synced {extracted} file(s).")
            return True
        except (hb.AuthCancelled, hb.HPCError):
            raise
        except Exception:
            return False
        finally:
            if chan is not None:
                try:
                    chan.close()
                except Exception:
                    pass
            if os.path.exists(tmp_tar):
                try:
                    os.unlink(tmp_tar)
                except OSError:
                    pass

    def fetch_remote_directory(
        self,
        entry: SSHHostEntry,
        remote_dir: str,
        *,
        conn: Optional[hb.Connection] = None,
        prompt: Optional[hb.PromptFn] = None,
        confirm: Optional[hb.ConfirmFn] = None,
        progress: Optional[Callable[[int, int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        skip_scratch: bool = True,
        recursive: bool = True,
        max_depth: int = 6,
        max_files: int = 5000,
        max_total_bytes: int = 512 * 1024 * 1024,
        lightweight_scan: bool = False,
    ) -> str:
        active = conn or self.pool.get(entry.to_cluster_profile(), prompt=prompt, confirm=confirm)
        base_remote = active.expand(remote_dir)
        local_dir = self._cache_path_for(entry.name, base_remote)
        os.makedirs(local_dir, exist_ok=True)

        # Fast path: stream compressed tar.gz over SSH (10x-50x faster on multi-hop/deep project trees)
        if isinstance(active, hb.SSHConnection) and active.is_alive():
            if self._fetch_directory_via_tar(
                active,
                entry.name,
                base_remote,
                local_dir,
                progress=progress,
                cancel_event=cancel_event,
                skip_scratch=skip_scratch,
                recursive=recursive,
                max_depth=max_depth,
                max_files=max_files,
                max_total_bytes=max_total_bytes,
                lightweight_scan=lightweight_scan,
            ):
                return local_dir

        # Fallback path: SFTP directory walk (e.g. non-POSIX remote server without tar)
        items: List[hb.RemoteEntry] = []
        skip_pats = _LIGHTWEIGHT_SCAN_SKIP_PATTERNS if lightweight_scan else (
            _SCRATCH_PATTERNS if skip_scratch else ()
        )

        def _should_skip_file(fname: str) -> bool:
            low = (fname or "").lower()
            return any(fnmatch.fnmatch(low, pat.lower()) for pat in skip_pats)

        def _should_skip_dir(dname: str) -> bool:
            if not dname or dname.startswith("."):
                return True
            if lightweight_scan:
                low = dname.lower()
                return any(fnmatch.fnmatch(low, pat.lower()) for pat in _LIGHTWEIGHT_SCAN_SKIP_DIRS)
            return False

        def _collect(cur_dir: str, depth: int) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise hb.AuthCancelled("Folder sync cancelled.")
            entries = hb.list_remote_dir(active, cur_dir)
            for ent in entries:
                if ent.is_dir:
                    if recursive and depth < max_depth and not _should_skip_dir(ent.name):
                        _collect(ent.path, depth + 1)
                    continue
                if skip_pats and _should_skip_file(ent.name):
                    continue
                items.append(ent)
                if len(items) > max_files:
                    raise hb.HPCError(
                        f"Folder has more than {max_files} files. "
                        "Pick a smaller subfolder or enable Fast project scan."
                    )

        _collect(base_remote, 0)

        total_bytes = sum(int(e.size or 0) for e in items)
        if total_bytes > max_total_bytes:
            raise hb.HPCError(
                f"Folder size is {total_bytes / (1024 ** 2):.1f} MB "
                f"(limit {max_total_bytes / (1024 ** 2):.0f} MB). "
                "Enable scratch skipping or Fast project scan."
            )

        total = len(items)
        for idx, ent in enumerate(items, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise hb.AuthCancelled("Folder sync cancelled.")
            if progress is not None:
                progress(idx, total, ent.name)
            self._download_one(
                active,
                entry.name,
                ent.path,
                size=ent.size,
                mtime=ent.mtime,
                cancel_event=cancel_event,
            )
        return local_dir

    def stage_remote_save_target(
        self,
        entry: SSHHostEntry,
        remote_dir: str,
        filename: str,
    ) -> Tuple[str, Callable[..., threading.Thread]]:
        """Prepare a local staging path and return (local_path, start_watcher)."""
        clean_dir = (remote_dir or "~").rstrip("/") or "/"
        clean_name = posixpath.basename((filename or "").strip())
        if not clean_name:
            raise hb.HPCError("Filename cannot be empty.")
        remote_full = posixpath.join(clean_dir, clean_name)
        local_path = self._cache_path_for(entry.name, remote_full)
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)

        initial_sig: Optional[Tuple[int, int]]
        if os.path.isfile(local_path):
            st0 = os.stat(local_path)
            initial_sig = (int(st0.st_size), int(st0.st_mtime_ns))
        else:
            initial_sig = None

        def start_watcher(
            status_cb: Optional[Callable[[str], None]] = None,
            conn: Optional[hb.Connection] = None,
            prompt: Optional[hb.PromptFn] = None,
            confirm: Optional[hb.ConfirmFn] = None,
            timeout_s: float = 45.0,
            settle_s: float = 0.4,
        ) -> threading.Thread:
            def _say(msg: str) -> None:
                if status_cb is not None:
                    try:
                        status_cb(msg)
                    except Exception:
                        pass

            def _watch() -> None:
                deadline = time.time() + timeout_s
                last_sig: Optional[Tuple[int, int]] = None
                stable_since = 0.0
                changed = False
                while time.time() < deadline:
                    if os.path.isfile(local_path):
                        try:
                            st = os.stat(local_path)
                            sig = (int(st.st_size), int(st.st_mtime_ns))
                        except OSError:
                            time.sleep(0.1)
                            continue
                        if sig != initial_sig:
                            changed = True
                            if sig == last_sig:
                                if time.time() - stable_since >= settle_s:
                                    break
                            else:
                                last_sig = sig
                                stable_since = time.time()
                    time.sleep(0.1)

                if not changed or not os.path.isfile(local_path):
                    return
                try:
                    with open(local_path, "rb") as fh:
                        data = fh.read()
                    active = conn or self.pool.get(entry.to_cluster_profile(), prompt=prompt, confirm=confirm)
                    expanded_dir = active.expand(clean_dir)
                    target_remote = posixpath.join(expanded_dir, clean_name)
                    active.mkdir_p(expanded_dir)
                    active.put_bytes(target_remote, data)
                    _say(f"Uploaded {clean_name} to {entry.name}:{clean_dir}")
                except Exception as exc:
                    _say(f"Remote upload failed ({clean_name}): {exc}")

            t = threading.Thread(target=_watch, daemon=True)
            t.start()
            return t

        return local_path, start_watcher


# --------------------------------------------------------------------------
# Module Singletons
# --------------------------------------------------------------------------

_SINGLETON_LOCK = threading.RLock()
_STORE_SINGLETON: Optional[SSHHostStore] = None
_POOL_SINGLETON: Optional[hb.ConnectionPool] = None
_RFM_SINGLETON: Optional[RemoteFileManager] = None


def get_ssh_store() -> SSHHostStore:
    global _STORE_SINGLETON
    with _SINGLETON_LOCK:
        if _STORE_SINGLETON is None:
            _STORE_SINGLETON = SSHHostStore()
        return _STORE_SINGLETON


def get_ssh_pool() -> hb.ConnectionPool:
    global _POOL_SINGLETON
    with _SINGLETON_LOCK:
        if _POOL_SINGLETON is None:
            _POOL_SINGLETON = hb.ConnectionPool()
        return _POOL_SINGLETON


def get_remote_file_manager() -> RemoteFileManager:
    global _RFM_SINGLETON
    with _SINGLETON_LOCK:
        if _RFM_SINGLETON is None:
            pool = get_ssh_pool()
            _RFM_SINGLETON = RemoteFileManager(pool=pool)
        return _RFM_SINGLETON
