"""Files that survive an interruption: a crash, an empty battery, or a full disk in the middle of saving.

``write_json`` first writes a new file completely and only then puts it in the place of the old one, so there is
always one complete version. The version before it stays beside it as ``name.bak``.
``read_json`` takes the backup when the file itself is damaged, and keeps the damaged one for inspection.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time

BACKUP = ".bak"


def _to_disk(handle) -> None:
    """Wait until the data is on the disk and not only in the computer's memory."""
    handle.flush()
    try:
        import fcntl
        fcntl.fcntl(handle.fileno(), fcntl.F_FULLFSYNC)  # macOS: fsync alone does not reach the disk itself
        return
    except (ImportError, AttributeError, OSError):
        pass
    try:
        os.fsync(handle.fileno())
    except OSError:
        pass  # some network drives do not offer it


def _folder_to_disk(folder: str) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_bytes(path: str, data: bytes, *, backup: bool = False) -> None:
    """Replace a file in one step. If this fails, the old file is still complete and the error is raised."""
    path = os.path.realpath(path)  # a link stays a link
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            _to_disk(handle)
        if os.path.isfile(path):
            try:
                shutil.copymode(path, tmp)
            except OSError:
                pass
            if backup:
                _keep(path, tmp + BACKUP)
        os.replace(tmp, path)
    except BaseException:
        for left in (tmp, tmp + BACKUP):
            try:
                os.remove(left)
            except OSError:
                pass
        raise
    _folder_to_disk(folder)


def _keep(path: str, tmp: str) -> None:
    """The present version becomes the backup, without a moment in which the file itself is missing."""
    try:
        try:
            os.link(path, tmp)
        except (OSError, AttributeError, NotImplementedError):
            shutil.copy2(path, tmp)
        os.replace(tmp, path + BACKUP)
    except OSError:
        pass  # saving the new version is more important than the backup


def write_text(path: str, text: str, *, backup: bool = False) -> None:
    write_bytes(path, text.encode("utf-8"), backup=backup)


def write_json(path: str, data, *, indent=2, backup: bool = True) -> None:
    # Made completely before any file is touched, so that a value that JSON does not know cannot damage the file
    write_text(path, json.dumps(data, indent=indent, ensure_ascii=False), backup=backup)


def read_json(path: str, default=None):
    """The newest complete version, or ``default`` if there is none. A damaged file is renamed, never overwritten."""
    path = os.path.realpath(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        pass
    except OSError:
        return default  # no permission or no drive: the file itself may be fine
    except ValueError:
        try:
            os.replace(path, f"{path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
        except OSError:
            pass
    try:
        with open(path + BACKUP, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return default
    try:
        shutil.copy2(path + BACKUP, path)
    except OSError:
        pass
    print(f"{os.path.basename(path)} was missing or damaged. The backup from the save before was used.")
    return data


def remove(path: str) -> None:
    """Delete a file together with its backup."""
    for p in (path, path + BACKUP):
        try:
            os.remove(p)
        except OSError:
            pass
