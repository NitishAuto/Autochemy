"""Earlier versions of the open work, and which AutoChemy window may write the last session.

The session file holds what is open now. This keeps older ones in ``AutoChemy_User_Data/recovery``:
one from every start and one every ten minutes while something changes.
"""
from __future__ import annotations

import os
import time

from modules import safe_store

KEEP = 30
EVERY = 600  # seconds


class Recovery:
    def __init__(self, data_dir: str):
        self.folder = os.path.join(data_dir, "recovery")
        self.lock = os.path.join(data_dir, ".autochemy_open")
        self.last = 0.0
        self.owner = False
        self.cut_off = False  # the last window ended without closing
        self._handle = None
        self.own = os.path.join(self.folder, time.strftime("%Y-%m-%d %H.%M.%S") + " second window.json")

    def open(self) -> None:
        """Claim the session file. The system frees the claim by itself when a window ends in any way."""
        os.makedirs(os.path.dirname(self.lock), exist_ok=True)
        try:
            self._handle = open(self.lock, "a+", encoding="utf-8")
            if os.name == "nt":
                import msvcrt
                self._handle.seek(1000)  # beside the text, which stays readable
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.owner = True
        except ImportError:
            self.owner = True
        except OSError:
            # Another window is open, or this drive has no locks. Then only the text tells.
            self.owner = self._handle is None
            return
        self._handle.seek(0)
        self.cut_off = self._handle.read().strip().strip("\0") == "open"
        self._say("open")

    def _say(self, text: str) -> None:
        try:
            self._handle.seek(0)
            self._handle.truncate()
            self._handle.write(text)
            self._handle.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def close(self) -> None:
        if self._handle is None:
            return
        if self.owner:
            self._say("closed")
        try:
            self._handle.close()
        except OSError:
            pass
        self._handle = None

    # ---- Earlier versions ----
    def keep(self, payload: dict, *, now: bool = False) -> None:
        """Store an earlier version, at most every ten minutes unless ``now``."""
        if not payload.get("modules") or (not now and time.time() - self.last < EVERY):
            return
        self.last = time.time()
        name = time.strftime("%Y-%m-%d %H.%M.%S") + ".json"
        try:
            safe_store.write_json(os.path.join(self.folder, name), payload, indent=None, backup=False)
        except (OSError, TypeError, ValueError):
            return
        for path in self.list()[KEEP:]:
            safe_store.remove(path)

    def list(self) -> list:
        """Newest first."""
        try:
            names = [n for n in os.listdir(self.folder) if n.endswith(".json")]
        except OSError:
            return []
        return [os.path.join(self.folder, n) for n in sorted(names, reverse=True)]

    def forget(self) -> None:
        for path in self.list():
            safe_store.remove(path)


def describe(payload: dict) -> str:
    """What an earlier version contains, in one line."""
    modules = payload.get("modules") or {}
    parts = []
    editor = modules.get("Molecule Editor") or {}
    if editor.get("atoms"):
        parts.append(f"molecule with {len(editor['atoms'])} atoms")
    species = ((modules.get("PES Plot") or {}).get("snapshot") or {}).get("species")
    if species:
        parts.append(f"energy profile with {len(species)} species")
    path = (modules.get("Output Viewer") or {}).get("file")
    if path:
        parts.append(os.path.basename(path))
    name = (modules.get("Input Creator") or {}).get("project_name") or ""
    if name and "Select" not in name:
        parts.append(f"project {name}")
    return ", ".join(parts) or "settings only"
