"""GUI dialogs for passwordless SSH setup and unified Local + Remote SSH file browsing.

Provides:
- ``SSHSetupDialog``: 1-click Ed25519 key creation, remote authorized_keys install,
  manual copy-paste guide, ~/.ssh/config fenced upsert, and host verification.
- ``SmartFileDialog``: unified Local + Remote SSH file/folder browser with instant
  fallback to the OS-native System File Dialog.
- ``install_filedialog_hook`` / ``uninstall_filedialog_hook``: transparently upgrades
  ``tkinter.filedialog`` calls across every AutoChemy module whenever SSH keys/hosts
  are available.
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import os
import posixpath
import queue
import sys
import threading
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from modules import hpc_backend as hb
from modules import ssh_key_manager as skm

# Capture original Tk dialogs once at import time before any hook is installed.
_ORIG_OPEN = filedialog.askopenfilename
_ORIG_OPENS = filedialog.askopenfilenames
_ORIG_DIR = filedialog.askdirectory
_ORIG_SAVE = filedialog.asksaveasfilename

_HOOK_INSTALLED = False
_HOOK_ROOT: Optional[tk.Misc] = None
_HOOK_STATUS_CB: Optional[Callable[[str], None]] = None
_IN_SMART_DIALOG = False


def _fmt_size(n: int) -> str:
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _fmt_mtime(ts: float) -> str:
    if not ts:
        return ""
    try:
        return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return ""


def _parse_filetypes(filetypes) -> List[Tuple[str, List[str]]]:
    """Parse Tk filetypes kwarg into [(label, [glob, ...]), ...]."""
    out: List[Tuple[str, List[str]]] = []
    if filetypes:
        for item in filetypes:
            try:
                label, pattern_spec = item[0], item[1]
            except (TypeError, IndexError):
                continue
            if isinstance(pattern_spec, (list, tuple)):
                raw_pats = [str(p).strip() for p in pattern_spec if str(p).strip()]
            else:
                raw_pats = [p.strip() for p in str(pattern_spec).split() if p.strip()]
            norm_pats: List[str] = []
            for p in raw_pats:
                if p in ("*", "*.*"):
                    norm_pats.append("*")
                elif p.startswith(".") and "*" not in p:
                    norm_pats.append(f"*{p}")
                else:
                    norm_pats.append(p)
            if not norm_pats:
                norm_pats = ["*"]
            out.append((str(label), norm_pats))
    if not out:
        out.append(("All files (*.*)", ["*"]))
    return out


def _matches_patterns(name: str, patterns: Sequence[str]) -> bool:
    if not patterns or "*" in patterns or "*.*" in patterns:
        return True
    low = (name or "").lower()
    return any(fnmatch.fnmatch(low, p.lower()) for p in patterns)


def _make_tk_prompt_confirm(
    window: tk.Misc,
    post_fn: Optional[Callable[[Callable[[], None]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[hb.PromptFn, hb.ConfirmFn]:
    """Return thread-safe (prompt_fn, confirm_fn) marshalled onto the Tk thread."""

    def _schedule(fn: Callable[[], None]) -> bool:
        if post_fn is not None:
            post_fn(fn)
            return True
        try:
            window.after(0, fn)
            return True
        except Exception:
            return False

    def _wait_ev(ev: threading.Event) -> bool:
        while not ev.wait(0.1):
            if cancel_event is not None and cancel_event.is_set():
                return False
        return True

    def _run_modal_with_grab_release(self_fn):
        had_grab = False
        try:
            if window.winfo_exists() and window.grab_current() == window:
                window.grab_release()
                had_grab = True
        except Exception:
            pass
        try:
            return self_fn()
        finally:
            if had_grab:
                try:
                    if window.winfo_exists() and (cancel_event is None or not cancel_event.is_set()):
                        window.grab_set()
                except Exception:
                    pass

    def _prompt(text: str, secret: bool) -> Optional[str]:
        if cancel_event is not None and cancel_event.is_set():
            return None
        if threading.current_thread() is threading.main_thread():
            return _run_modal_with_grab_release(
                lambda: simpledialog.askstring(
                    "SSH Authentication",
                    text,
                    show="*" if secret else None,
                    parent=window,
                )
            )
        ev = threading.Event()
        box: Dict[str, Optional[str]] = {"val": None}

        def _ask():
            try:
                if (cancel_event is None or not cancel_event.is_set()) and window.winfo_exists():
                    box["val"] = _run_modal_with_grab_release(
                        lambda: simpledialog.askstring(
                            "SSH Authentication",
                            text,
                            show="*" if secret else None,
                            parent=window,
                        )
                    )
            finally:
                ev.set()

        if not _schedule(_ask):
            return None
        if not _wait_ev(ev):
            return None
        return box["val"]

    def _confirm(text: str) -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return False
        if threading.current_thread() is threading.main_thread():
            return bool(
                _run_modal_with_grab_release(
                    lambda: messagebox.askyesno("SSH Host Key Verification", text, parent=window)
                )
            )
        ev = threading.Event()
        box: Dict[str, bool] = {"val": False}

        def _ask():
            try:
                if (cancel_event is None or not cancel_event.is_set()) and window.winfo_exists():
                    box["val"] = bool(
                        _run_modal_with_grab_release(
                            lambda: messagebox.askyesno("SSH Host Key Verification", text, parent=window)
                        )
                    )
            finally:
                ev.set()

        if not _schedule(_ask):
            return False
        if not _wait_ev(ev):
            return False
        return box["val"]

    return _prompt, _confirm


# --------------------------------------------------------------------------
# SSH Setup Dialog
# --------------------------------------------------------------------------

class SSHSetupDialog(tk.Toplevel):
    """Beginner-friendly 1-click Passwordless SSH setup & host manager."""

    _KEY_AUTO_LABEL = "Auto-create ~/.ssh/id_ed25519"
    _KEY_BROWSE_LABEL = "Browse local key..."
    _JUMP_MODE_LABELS = {
        "auto": "Auto (Local key -> Remote hop)",
        "proxy_jump": "ProxyJump (Local key)",
        "remote_hop": "Remote Hop (Jump server key)",
    }
    _JUMP_LABEL_TO_CODE = {v: k for k, v in _JUMP_MODE_LABELS.items()}

    def __init__(
        self,
        parent: tk.Misc,
        *,
        store: Optional[skm.SSHHostStore] = None,
        pool: Optional[hb.ConnectionPool] = None,
        on_changed: Optional[Callable[[], None]] = None,
        prefill: Optional[dict] = None,
    ):
        super().__init__(parent)
        self.store = store if store is not None else skm.get_ssh_store()
        self.pool = pool if pool is not None else skm.get_ssh_pool()
        self.on_changed = on_changed
        self._busy = False
        self._edit_old_name: Optional[str] = None
        self._edit_remote_alias: str = ""
        self._edit_remote_key_hint: str = ""
        self._edit_discovered_via: str = ""
        self._key_label_to_path: Dict[str, str] = {}
        self._ui_q: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._pump_job: Optional[str] = None
        self._closed = threading.Event()

        self.title("Passwordless SSH & Remote Files Setup")
        self.geometry("920x680")
        self.minsize(780, 580)
        try:
            self.transient(parent.winfo_toplevel())
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._close_dialog)

        self.v_enable = tk.BooleanVar(value=self.store.enable_remote_dialogs)
        self.v_key_badge = tk.StringVar(value="Scanning ~/.ssh ...")
        self.v_name = tk.StringVar()
        self.v_host = tk.StringVar()
        self.v_user = tk.StringVar(value=skm._local_username())
        self.v_port = tk.StringVar(value="22")
        self.v_remote_dir = tk.StringVar(value="~")
        self.v_key_choice = tk.StringVar()
        self.v_proxy_jump = tk.StringVar(value="")
        self.v_jump_mode = tk.StringVar(value=self._JUMP_MODE_LABELS["auto"])
        self.v_max_depth = tk.StringVar(value="4")
        self.v_write_config = tk.BooleanVar(value=True)
        self.v_add_jm = tk.BooleanVar(value=True)
        self.v_status = tk.StringVar(value="Ready.")
        self._manual_pub_text = ""

        self._build_ui()
        self._refresh_keys()
        self._refresh_hosts_tree()

        if prefill:
            self._apply_prefill(prefill)
        self._start_ui_pump()

    def _close_dialog(self) -> None:
        self._closed.set()
        if self._pump_job is not None:
            try:
                self.after_cancel(self._pump_job)
            except tk.TclError:
                pass
            self._pump_job = None
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closed.is_set():
            self._ui_q.put(fn)

    def _start_ui_pump(self) -> None:
        if self._closed.is_set():
            self._pump_job = None
            return
        try:
            if not self.winfo_exists():
                self._pump_job = None
                return
            while True:
                try:
                    cb = self._ui_q.get_nowait()
                except queue.Empty:
                    break
                try:
                    cb()
                except Exception as exc:
                    traceback.print_exc(file=sys.stderr)
                    try:
                        self.v_status.set(f"Error: {exc}")
                    except tk.TclError:
                        pass
            if not self._closed.is_set():
                self._pump_job = self.after(30, self._start_ui_pump)
            else:
                self._pump_job = None
        except tk.TclError:
            self._pump_job = None

    def _notify_changed(self) -> None:
        if callable(self.on_changed):
            try:
                self.on_changed()
            except Exception:
                pass

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Top strip: key status + Create Ed25519 Key + enable toggle
        top = ttk.LabelFrame(outer, text="SSH Key Status", padding=(10, 6))
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, textvariable=self.v_key_badge, font=("TkDefaultFont", 10, "bold")).pack(
            side=tk.LEFT, padx=(0, 10)
        )
        ttk.Button(top, text="Create Ed25519 Key", command=self._create_default_key).pack(
            side=tk.LEFT, padx=(0, 12)
        )
        ttk.Checkbutton(
            top,
            text="Enable Remote SSH option in all File Dialogs",
            variable=self.v_enable,
            command=self._on_toggle_enable,
        ).pack(side=tk.RIGHT)

        # Notebook
        self.nb = ttk.Notebook(outer)
        self.nb.pack(fill=tk.BOTH, expand=True)

        # Tab 1: Easy Setup
        t_easy = ttk.Frame(self.nb, padding=12)
        self.nb.add(t_easy, text="Easy Setup (1-Click Passwordless SSH)")

        form = ttk.Frame(t_easy)
        form.pack(fill=tk.X)
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)

        ttk.Label(form, text="Nickname:").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_name).grid(row=0, column=1, sticky="ew", pady=4, padx=(0, 14))
        ttk.Label(form, text="Server Host:").grid(row=0, column=2, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_host).grid(row=0, column=3, sticky="ew", pady=4)

        ttk.Label(form, text="Username:").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_user).grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 14))
        ttk.Label(form, text="Port:").grid(row=1, column=2, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_port, width=10).grid(row=1, column=3, sticky="w", pady=4)

        ttk.Label(form, text="Remote Folder:").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_remote_dir).grid(row=2, column=1, sticky="ew", pady=4, padx=(0, 14))
        ttk.Label(form, text="SSH Key:").grid(row=2, column=2, sticky="w", pady=4, padx=(0, 6))
        self.key_combo = ttk.Combobox(form, textvariable=self.v_key_choice, state="readonly")
        self.key_combo.grid(row=2, column=3, sticky="ew", pady=4)
        self.key_combo.bind("<<ComboboxSelected>>", self._on_key_selected)

        ttk.Label(form, text="Jump Host (optional):").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 6))
        ttk.Entry(form, textvariable=self.v_proxy_jump).grid(row=3, column=1, sticky="ew", pady=4, padx=(0, 14))
        ttk.Label(form, text="Jump Mode:").grid(row=3, column=2, sticky="w", pady=4, padx=(0, 6))
        self.jump_mode_combo = ttk.Combobox(
            form,
            textvariable=self.v_jump_mode,
            values=list(self._JUMP_MODE_LABELS.values()),
            state="readonly",
        )
        self.jump_mode_combo.grid(row=3, column=3, sticky="ew", pady=4)

        opts = ttk.Frame(t_easy)
        opts.pack(fill=tk.X, pady=(8, 6))
        ttk.Checkbutton(
            opts,
            text="Also update ~/.ssh/config (lets terminal 'ssh <name>' work passwordlessly)",
            variable=self.v_write_config,
        ).pack(anchor="w")
        ttk.Checkbutton(
            opts,
            text="Also add to HPC Job Manager",
            variable=self.v_add_jm,
        ).pack(anchor="w", pady=(2, 0))

        act = ttk.Frame(t_easy)
        act.pack(fill=tk.X, pady=(6, 10))
        self.btn_install = ttk.Button(
            act,
            text="1-Click Login & Setup Passwordless SSH",
            command=self._start_one_click_setup,
        )
        self.btn_install.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_test_save = ttk.Button(
            act,
            text="Test Passwordless Login & Save",
            command=self._start_test_and_save,
        )
        self.btn_test_save.pack(side=tk.LEFT)

        # Manual copy-paste guide
        guide = ttk.LabelFrame(t_easy, text="First-Time Manual Copy-Paste Guide", padding=(10, 8))
        guide.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        ttk.Label(
            guide,
            text=(
                "If your server blocks 1-click setup or uses a web portal (e.g., HPC SSH Keys page), "
                "copy your public key below and paste it into ~/.ssh/authorized_keys on the server — "
                "or run the 1-line command in a terminal — then click 'Test Passwordless Login & Save'."
            ),
            wraplength=740,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 6))

        self.pub_text = tk.Text(guide, height=2, wrap="char", font=("TkFixedFont", 9))
        self.pub_text.pack(fill=tk.X, pady=(0, 6))
        self.pub_text.configure(state=tk.DISABLED)

        gbtns = ttk.Frame(guide)
        gbtns.pack(fill=tk.X)
        ttk.Button(gbtns, text="Copy Public Key", command=self._copy_pub_key).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(gbtns, text="Copy 1-Line Server Command", command=self._copy_install_cmd).pack(
            side=tk.LEFT
        )

        # Tab 2: Saved & Detected SSH Hosts
        t_hosts = ttk.Frame(self.nb, padding=10)
        self.nb.add(t_hosts, text="Saved & Detected SSH Hosts")

        cols = ("name", "target", "route", "key", "source", "status")
        heads = ("Name", "Server (user@host)", "Route / Depth", "Key", "Source", "Status")
        widths = (115, 195, 175, 145, 95, 125)
        twrap = ttk.Frame(t_hosts)
        twrap.pack(fill=tk.BOTH, expand=True)
        self.hosts_tree = ttk.Treeview(twrap, columns=cols, show="headings", selectmode="browse", height=12)
        for c, h, w in zip(cols, heads, widths):
            self.hosts_tree.heading(c, text=h)
            self.hosts_tree.column(c, width=w, minwidth=70, stretch=(c in ("target", "route", "status")))
        ysb = ttk.Scrollbar(twrap, orient=tk.VERTICAL, command=self.hosts_tree.yview)
        self.hosts_tree.configure(yscrollcommand=ysb.set)
        self.hosts_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ysb.pack(side=tk.LEFT, fill=tk.Y)
        self.hosts_tree.bind("<Double-1>", lambda _e: self._browse_selected_host())

        hbtns = ttk.Frame(t_hosts)
        hbtns.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(hbtns, text="Browse Remote Files...", command=self._browse_selected_host).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(hbtns, text="Test Selected", command=self._test_selected_host).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(hbtns, text="Test All", command=self._test_all_hosts).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(hbtns, text="Edit / Setup Key", command=self._edit_selected_host).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(hbtns, text="Remove", command=self._remove_selected_host).pack(side=tk.LEFT, padx=(0, 6))
        self.btn_restore_hidden = ttk.Button(
            hbtns, text="Restore Hidden", command=self._restore_hidden_hosts
        )
        self.btn_restore_hidden.pack(side=tk.LEFT, padx=(0, 6))

        hbtns2 = ttk.Frame(t_hosts)
        hbtns2.pack(fill=tk.X, pady=(6, 0))
        self.btn_scan_hops = ttk.Button(
            hbtns2,
            text="Scan Remote Hops (Loop)...",
            command=self._scan_remote_hops,
        )
        self.btn_scan_hops.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Label(hbtns2, text="Max depth:").pack(side=tk.LEFT, padx=(2, 4))
        ttk.Spinbox(hbtns2, from_=1, to=hb.MAX_HOP_DEPTH, width=3, textvariable=self.v_max_depth).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Label(
            hbtns2,
            text="Discovers remote ~/.ssh/config & keys on connected servers (with loop protection).",
            font=("TkDefaultFont", 8, "italic"),
        ).pack(side=tk.LEFT)
        ttk.Button(hbtns2, text="Rescan ~/.ssh", command=self._rescan_all).pack(side=tk.RIGHT)

        # Bottom status + Close
        bot = ttk.Frame(outer)
        bot.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(bot, textvariable=self.v_status, anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(bot, text="Close", command=self._close_dialog).pack(side=tk.RIGHT)

    def _apply_prefill(self, prefill: dict) -> None:
        if prefill.get("name"):
            self.v_name.set(str(prefill["name"]))
        if prefill.get("host"):
            self.v_host.set(str(prefill["host"]))
        if prefill.get("username"):
            self.v_user.set(str(prefill["username"]))
        if prefill.get("port"):
            self.v_port.set(str(prefill["port"]))
        if prefill.get("remote_dir"):
            self.v_remote_dir.set(str(prefill["remote_dir"]))
        self.v_proxy_jump.set(str(prefill.get("proxy_jump") or "").strip())
        jm = str(prefill.get("jump_mode") or "auto").strip().lower()
        self.v_jump_mode.set(self._JUMP_MODE_LABELS.get(jm, self._JUMP_MODE_LABELS["auto"]))
        self._edit_remote_alias = str(prefill.get("remote_alias") or "").strip()
        self._edit_remote_key_hint = str(prefill.get("remote_key_hint") or "").strip()
        self._edit_discovered_via = str(prefill.get("discovered_via") or "").strip()
        kp = str(prefill.get("key_path") or "").strip()
        if kp:
            for lbl, path in self._key_label_to_path.items():
                if os.path.expanduser(path) == os.path.expanduser(kp):
                    self.v_key_choice.set(lbl)
                    self._update_pub_preview(path)
                    break

    def _on_toggle_enable(self) -> None:
        self.store.enable_remote_dialogs = bool(self.v_enable.get())
        self.store.save()
        self._notify_changed()
        state = "enabled" if self.store.enable_remote_dialogs else "disabled"
        self.v_status.set(f"Remote SSH file dialog option {state}.")

    def _refresh_keys(self, select_path: str = "") -> None:
        keys = skm.discover_local_ssh_keys()
        self._key_label_to_path = {}
        choices: List[str] = []
        for k in keys:
            tag = " (passphrase)" if k["has_passphrase"] else ""
            lbl = f"{k['name']}  [{k['key_type']}]{tag}"
            self._key_label_to_path[lbl] = k["private_path"]
            choices.append(lbl)
        choices.append(self._KEY_AUTO_LABEL)
        choices.append(self._KEY_BROWSE_LABEL)
        self.key_combo.configure(values=choices)

        if keys:
            preferred = select_path or self.store.default_key_path or keys[0]["private_path"]
            chosen_lbl = choices[0]
            for lbl, path in self._key_label_to_path.items():
                if os.path.expanduser(path) == os.path.expanduser(preferred):
                    chosen_lbl = lbl
                    break
            self.v_key_choice.set(chosen_lbl)
            p0 = self._key_label_to_path.get(chosen_lbl, keys[0]["private_path"])
            disp = p0.replace(os.path.expanduser("~"), "~")
            self.v_key_badge.set(f"Key: {disp} (Ready)")
            self._update_pub_preview(p0)
        else:
            self.v_key_choice.set(self._KEY_AUTO_LABEL)
            self.v_key_badge.set("No SSH key found yet — click 'Create Ed25519 Key'")
            self._update_pub_preview("")

    def _selected_key_path(self) -> str:
        lbl = self.v_key_choice.get()
        return self._key_label_to_path.get(lbl, "")

    def _on_key_selected(self, _ev=None) -> None:
        lbl = self.v_key_choice.get()
        if lbl == self._KEY_BROWSE_LABEL:
            picked = _ORIG_OPEN(
                parent=self,
                title="Select SSH Private Key",
                initialdir=os.path.expanduser("~/.ssh"),
            )
            if picked:
                pub_txt = skm.read_public_key_text(picked)
                custom_lbl = f"{os.path.basename(picked)}  [custom]"
                self._key_label_to_path[custom_lbl] = picked
                vals = list(self.key_combo.cget("values"))
                if custom_lbl not in vals:
                    vals.insert(0, custom_lbl)
                    self.key_combo.configure(values=vals)
                self.v_key_choice.set(custom_lbl)
                self._manual_pub_text = pub_txt
                self._set_pub_text(pub_txt)
            else:
                self._refresh_keys()
            return
        kp = self._key_label_to_path.get(lbl, "")
        self._update_pub_preview(kp)

    def _update_pub_preview(self, key_path: str) -> None:
        pub = skm.read_public_key_text(key_path) if key_path else ""
        self._manual_pub_text = pub
        self._set_pub_text(pub)

    def _set_pub_text(self, text: str) -> None:
        self.pub_text.configure(state=tk.NORMAL)
        self.pub_text.delete("1.0", tk.END)
        self.pub_text.insert("1.0", text or "(No public key yet — click 'Create Ed25519 Key' above.)")
        self.pub_text.configure(state=tk.DISABLED)

    def _create_default_key(self) -> None:
        try:
            priv, _pub, pub_text = skm.ensure_ssh_keypair()
            self.store.default_key_path = priv
            self.store.save()
            self._refresh_keys(select_path=priv)
            self.v_status.set(f"SSH key ready: {priv}")
            if not pub_text:
                self.v_status.set(f"Key exists at {priv} (encrypted or missing .pub).")
        except Exception as exc:
            messagebox.showerror("SSH Key Error", str(exc), parent=self)

    def _copy_pub_key(self) -> None:
        if not self._manual_pub_text:
            self._create_default_key()
        if not self._manual_pub_text:
            messagebox.showinfo("No Public Key", "Create or select an SSH key first.", parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(self._manual_pub_text)
        self.v_status.set("Copied public key to clipboard.")

    def _copy_install_cmd(self) -> None:
        if not self._manual_pub_text:
            self._create_default_key()
        if not self._manual_pub_text:
            messagebox.showinfo("No Public Key", "Create or select an SSH key first.", parent=self)
            return
        cmd = skm.build_manual_install_command(self._manual_pub_text)
        self.clipboard_clear()
        self.clipboard_append(cmd)
        self.v_status.set("Copied 1-line authorized_keys install command to clipboard.")

    def _build_entry_from_form(self, require_key: bool = False) -> Optional[skm.SSHHostEntry]:
        host = self.v_host.get().strip()
        user = self.v_user.get().strip()
        name = self.v_name.get().strip() or host
        if not host:
            messagebox.showwarning("Missing Host", "Enter the SSH server hostname or IP address.", parent=self)
            return None
        if not user:
            messagebox.showwarning("Missing Username", "Enter your SSH username.", parent=self)
            return None
        try:
            port = int(self.v_port.get().strip() or "22")
            if port < 1 or port > 65535:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid Port", "Port must be between 1 and 65535.", parent=self)
            return None
        kp = self._selected_key_path()
        if require_key and not kp:
            priv, _pub, _txt = skm.ensure_ssh_keypair()
            kp = priv
            self.store.default_key_path = priv
            self.store.save()
            self._refresh_keys(select_path=priv)
        jump_mode = self._JUMP_LABEL_TO_CODE.get(self.v_jump_mode.get(), "auto")
        return skm.SSHHostEntry(
            name=name,
            host=host,
            username=user,
            port=port,
            key_path=kp,
            remote_dir=self.v_remote_dir.get().strip() or "~",
            source="autochemy",
            proxy_jump=self.v_proxy_jump.get().strip(),
            jump_mode=jump_mode,
            remote_alias=self._edit_remote_alias,
            remote_key_hint=self._edit_remote_key_hint,
            discovered_via=self._edit_discovered_via,
        )

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in (self.btn_install, self.btn_test_save):
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass
        if msg:
            self.v_status.set(msg)

    def _persist_verified_entry(self, entry: skm.SSHHostEntry, verified: bool) -> None:
        entry.passwordless_verified = verified
        entry.source = "autochemy"
        self.store.upsert_host(entry, old_name=self._edit_old_name)
        self._edit_old_name = None
        if verified:
            self.store.mark_verified(entry.name, True, entry.remote_dir)
        if self.v_write_config.get():
            try:
                skm.upsert_ssh_config_entry(entry)
            except Exception:
                pass
        if self.v_add_jm.get():
            try:
                pstore = hb.ProfileStore()
                existing = pstore.find(entry.host, entry.username)
                prof = entry.to_cluster_profile()
                if existing is not None:
                    prof.name = existing.name
                    prof.scheduler = existing.scheduler
                    prof.pre_command = existing.pre_command
                    pstore.upsert(prof, old_name=existing.name)
                else:
                    pstore.upsert(prof)
            except Exception:
                pass
        self._refresh_hosts_tree()
        self._notify_changed()

    def _start_one_click_setup(self) -> None:
        if self._busy:
            return
        try:
            entry = self._build_entry_from_form(require_key=True)
        except Exception as exc:
            messagebox.showerror("SSH Key Error", str(exc), parent=self)
            return
        if entry is None:
            return
        pub_text = skm.read_public_key_text(entry.key_path)
        if not pub_text:
            messagebox.showwarning(
                "Public Key Missing",
                "Could not read the public key for the selected private key.\n"
                "Choose an unencrypted key with a .pub file or click 'Create Ed25519 Key'.",
                parent=self,
            )
            return

        prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._set_busy(True, f"Connecting to {entry.display_target()} to install SSH key...")

        def _worker():
            ok, msg = skm.install_public_key_remote(entry, pub_text, prompt=prompt_fn, confirm=confirm_fn)

            def _done():
                self._set_busy(False, msg)
                if ok:
                    self._persist_verified_entry(entry, verified=True)
                    messagebox.showinfo("Passwordless SSH Ready", msg, parent=self)
                else:
                    self._persist_verified_entry(entry, verified=False)
                    messagebox.showwarning("SSH Setup Incomplete", msg, parent=self)

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _start_test_and_save(self) -> None:
        if self._busy:
            return
        entry = self._build_entry_from_form(require_key=False)
        if entry is None:
            return
        _prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._set_busy(True, f"Testing passwordless SSH to {entry.display_target()}...")

        def _worker():
            ok, msg = skm.test_passwordless_ssh(entry, confirm=confirm_fn)

            def _done():
                self._set_busy(False, msg)
                self._persist_verified_entry(entry, verified=ok)
                if ok:
                    messagebox.showinfo("Passwordless SSH Verified", msg, parent=self)
                else:
                    messagebox.showwarning("Key Login Not Ready Yet", msg, parent=self)

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_hosts_tree(self) -> None:
        self._hosts_cache: Dict[str, skm.SSHHostEntry] = {}
        for item in self.hosts_tree.get_children():
            self.hosts_tree.delete(item)
        for entry in self.store.all_hosts():
            iid = f"{entry.name}::{entry.display_target()}"
            self._hosts_cache[iid] = entry
            if entry.remote_key_hint and not entry.key_path:
                key_lbl = f"remote ({entry.remote_key_hint})"
            elif entry.key_path and entry.remote_key_hint:
                key_lbl = f"{os.path.basename(entry.key_path)} / {entry.remote_key_hint}"
            elif entry.key_path:
                key_lbl = os.path.basename(entry.key_path)
            else:
                key_lbl = "(auto)"
            if entry.passwordless_verified:
                st = "Passwordless OK"
            elif self.pool.is_connected(entry.name):
                st = "Connected"
            else:
                st = "Not tested"
            route_lbl = entry.route_label()
            src_lbl = entry.source
            if entry.discovered_via and not src_lbl.startswith("remote_hop"):
                src_lbl = f"{src_lbl} + hop"
            self.hosts_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(entry.name, entry.display_target(), route_lbl, key_lbl, src_lbl, st),
            )
        if hasattr(self, "btn_restore_hidden"):
            n_hidden = len(self.store.ignored_hosts)
            self.btn_restore_hidden.configure(
                text=f"Restore Hidden ({n_hidden})" if n_hidden else "Restore Hidden",
                state=tk.NORMAL if n_hidden else tk.DISABLED,
            )

    def _selected_tree_host(self) -> Optional[skm.SSHHostEntry]:
        sel = self.hosts_tree.selection()
        if not sel:
            return None
        return self._hosts_cache.get(sel[0])

    def _browse_selected_host(self) -> None:
        entry = self._selected_tree_host()
        if entry is None:
            messagebox.showinfo("Select Host", "Select an SSH host first.", parent=self)
            return
        SmartFileDialog(
            self,
            mode="browse",
            title=f"Remote Files — {entry.name}",
            initial_host=entry.name,
            store=self.store,
            pool=self.pool,
        )

    def _test_selected_host(self) -> None:
        entry = self._selected_tree_host()
        if entry is None:
            return
        _prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self.v_status.set(f"Testing {entry.display_target()}...")

        def _worker():
            ok, msg = skm.test_passwordless_ssh(entry, confirm=confirm_fn)

            def _done():
                if entry.name in self.store.hosts:
                    self.store.mark_verified(entry.name, ok)
                elif ok:
                    entry.passwordless_verified = True
                    entry.source = "autochemy"
                    self.store.upsert_host(entry)
                self._refresh_hosts_tree()
                self._notify_changed()
                self.v_status.set(msg)

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _test_all_hosts(self) -> None:
        entries = list(self._hosts_cache.values())
        if not entries:
            return
        _prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self.v_status.set(f"Testing {len(entries)} SSH host(s)...")

        def _worker():
            passed = 0
            for entry in entries:
                ok, _msg = skm.test_passwordless_ssh(entry, confirm=confirm_fn)
                if ok:
                    passed += 1
                    entry.passwordless_verified = True
                    if entry.name in self.store.hosts:
                        self.store.mark_verified(entry.name, True)
                    else:
                        entry.source = "autochemy"
                        self.store.upsert_host(entry)
                elif entry.name in self.store.hosts:
                    self.store.mark_verified(entry.name, False)

            def _done():
                self._refresh_hosts_tree()
                self._notify_changed()
                self.v_status.set(f"Tested {len(entries)} host(s): {passed} passwordless OK.")

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _edit_selected_host(self) -> None:
        entry = self._selected_tree_host()
        if entry is None:
            return
        self._edit_old_name = entry.name if entry.name in self.store.hosts else None
        self._apply_prefill(entry.to_dict())
        self.nb.select(0)

    def _remove_selected_host(self) -> None:
        entry = self._selected_tree_host()
        if entry is None:
            return
        if entry.name not in self.store.hosts:
            if messagebox.askyesno(
                "Hide Auto-Detected Host",
                f"Hide auto-detected host '{entry.name}' ({entry.display_target()}) from AutoChemy?",
                parent=self,
            ):
                self.pool.drop(entry.name)
                self.store.ignore_host(entry)
                self._refresh_hosts_tree()
                self._notify_changed()
                self.v_status.set(f"Hidden '{entry.name}'. Click 'Restore Hidden' to show it again.")
            return
        if messagebox.askyesno("Remove SSH Host", f"Remove saved host '{entry.name}'?", parent=self):
            self.pool.drop(entry.name)
            self.store.delete_host(entry.name)
            self._refresh_hosts_tree()
            self._notify_changed()
            self.v_status.set(f"Removed '{entry.name}'.")

    def _restore_hidden_hosts(self) -> None:
        count = len(self.store.ignored_hosts)
        self.store.clear_ignored_hosts()
        self._refresh_hosts_tree()
        self._notify_changed()
        self.v_status.set(f"Restored {count} hidden SSH host(s).")

    def _rescan_all(self) -> None:
        self._refresh_keys()
        self._refresh_hosts_tree()
        self._notify_changed()
        n_hidden = len(self.store.ignored_hosts)
        if n_hidden:
            self.v_status.set(f"Rescanned ~/.ssh keys and hosts ({n_hidden} hidden).")
        else:
            self.v_status.set("Rescanned ~/.ssh keys and hosts.")

    def _scan_remote_hops(self) -> None:
        if self._busy:
            return
        selected = self._selected_tree_host()
        if selected is not None:
            seeds = [selected]
        else:
            all_h = self.store.all_hosts()
            seeds = [h for h in all_h if h.hop_depth() == 1] or all_h
        if not seeds:
            messagebox.showinfo(
                "No SSH Hosts",
                "Add or configure at least one SSH server before scanning remote hops.",
                parent=self,
            )
            return
        try:
            max_depth = int(self.v_max_depth.get().strip() or "4")
        except ValueError:
            max_depth = 4
        max_depth = max(1, min(max_depth, hb.MAX_HOP_DEPTH))
        _prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._set_busy(True, f"Scanning remote SSH hops (max depth {max_depth})...")
        try:
            self.btn_scan_hops.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

        def _prog(msg: str) -> None:
            self._post_ui(lambda m=msg: self.v_status.set(m))

        def _worker():
            report = skm.discover_remote_hops(
                seeds,
                pool=self.pool,
                store=self.store,
                max_depth=max_depth,
                recursive=True,
                confirm=confirm_fn,
                progress=_prog,
                connect_timeout=8.0,
            )

            def _done():
                self._set_busy(False)
                try:
                    self.btn_scan_hops.configure(state=tk.NORMAL)
                except tk.TclError:
                    pass
                self._refresh_hosts_tree()
                self._notify_changed()
                disc = report["discovered"]
                n_ok = sum(1 for h in disc if h.passwordless_verified)
                max_d = report["max_depth_reached"]
                n_cyc = len(report["cycles"])
                summary = (
                    f"Remote hop scan complete: {len(disc)} hop(s) found "
                    f"({n_ok} passwordless), max depth reached: D{max_d}/{report['depth_limit']}"
                )
                if n_cyc:
                    summary += f", {n_cyc} loop(s) prevented"
                self.v_status.set(summary)
                if disc or report["remote_keys"]:
                    lines = [summary, ""]
                    for srv, keys in report["remote_keys"].items():
                        lines.append(f"Remote keys on {srv}: {', '.join(keys)}")
                    if disc:
                        lines.append("")
                        for h in disc:
                            st = "Passwordless OK" if h.passwordless_verified else "Discovered"
                            lines.append(f"  - [{h.route_label()}] {h.display_target()} ({st})")
                    if report["cycles"]:
                        lines.append("")
                        lines.extend(report["cycles"][:5])
                    messagebox.showinfo("Remote SSH Hops Discovered", "\n".join(lines), parent=self)
                elif report["errors"]:
                    messagebox.showwarning(
                        "Remote Hop Scan",
                        "No downstream SSH hops found.\n\nDetails:\n" + "\n".join(report["errors"][:5]),
                        parent=self,
                    )

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()


# --------------------------------------------------------------------------
# Unified Local + Remote SSH File Browser
# --------------------------------------------------------------------------

class SmartFileDialog(tk.Toplevel):
    """Unified Local + Remote SSH file/folder browser with OS-native dialog fallback."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        mode: str = "open_file",
        title: str = "",
        initialdir: str = "",
        initialfile: str = "",
        defaultextension: str = "",
        filetypes=None,
        mustexist: bool = False,
        initial_host: Optional[str] = None,
        store: Optional[skm.SSHHostStore] = None,
        pool: Optional[hb.ConnectionPool] = None,
        rfm: Optional[skm.RemoteFileManager] = None,
    ):
        super().__init__(parent)
        self.mode = mode  # open_file | open_files | open_dir | save_file | browse
        self.defaultextension = defaultextension or ""
        self.mustexist = bool(mustexist)
        self.store = store if store is not None else skm.get_ssh_store()
        self.pool = pool if pool is not None else skm.get_ssh_pool()
        self.rfm = rfm if rfm is not None else skm.get_remote_file_manager()

        self.result_paths: List[str] = []
        self.result_is_remote: bool = False
        self.result_remote_info: Optional[dict] = None
        self.use_native_dialog: bool = False

        self._initialdir = os.path.expanduser(initialdir) if initialdir else ""
        self._filetypes = _parse_filetypes(filetypes)
        self._cur_location = "local"  # "local" or entry.name
        self._cur_entry: Optional[skm.SSHHostEntry] = None
        self._cur_path = self._pick_initial_local_dir()
        self._entries: List[hb.RemoteEntry] = []
        self._iid_map: Dict[str, hb.RemoteEntry] = {}
        self._sort_col = "name"
        self._sort_rev = False
        self._transfer_cancel = threading.Event()
        self._host_map: Dict[str, skm.SSHHostEntry] = {}
        self._host_iid_map: Dict[str, str] = {}
        self._suppress_loc_select = False
        self._loading_host: Optional[str] = None
        self._nav_loading = False
        self._transfer_active = False
        self._nav_gen = 0
        self._auto_scanned_hosts: set[str] = set()
        self._closed = threading.Event()
        self._ui_q: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._pump_job: Optional[str] = None

        default_titles = {
            "open_file": "Open File (Local or SSH)",
            "open_files": "Open Files (Local or SSH)",
            "open_dir": "Select Folder (Local or SSH)",
            "save_file": "Save File (Local or SSH)",
            "browse": "Remote & Local File Browser",
        }
        self.title(title or default_titles.get(mode, "Select File"))
        try:
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            w = min(940, max(760, sw - 80))
            h = min(620, max(480, sh - 100))
            self.geometry(f"{w}x{h}")
        except Exception:
            self.geometry("940x600")
        self.minsize(760, 480)
        try:
            self.transient(parent.winfo_toplevel())
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        title_low = (title or "").lower()
        is_scan_dialog = ("scan" in title_low) or ("project" in title_low)

        self.v_path = tk.StringVar(value=self._cur_path)
        self.v_search = tk.StringVar(value="")
        self.v_filetype = tk.StringVar(value=self._filetypes[0][0])
        self.v_filename = tk.StringVar(value=initialfile or "")
        self.v_skip_scratch = tk.BooleanVar(value=True)
        self.v_recursive = tk.BooleanVar(value=(mode == "open_dir"))
        self.v_lightweight_scan = tk.BooleanVar(value=is_scan_dialog)
        self.v_status = tk.StringVar(value="Ready.")

        self._build_ui()
        self._refresh_sidebar()
        self._start_ui_pump()

        if initial_host and initial_host in self._host_map:
            self._select_remote_host(self._host_map[initial_host])
        else:
            self._load_local_dir(self._cur_path)

        if self.mode != "browse":
            try:
                self.grab_set()
            except tk.TclError:
                pass

    def _release_grab(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass

    def _with_released_grab(self, fn: Callable[[], object]):
        had_grab = False
        try:
            if self.mode != "browse" and self.winfo_exists() and self.grab_current() == self:
                self.grab_release()
                had_grab = True
        except tk.TclError:
            pass
        try:
            return fn()
        finally:
            if had_grab and self.mode != "browse" and not self._closed.is_set():
                try:
                    if self.winfo_exists():
                        self.grab_set()
                except tk.TclError:
                    pass

    def _close_dialog(self) -> None:
        self._closed.set()
        self._transfer_cancel.set()
        self._nav_gen += 1
        if self._pump_job is not None:
            try:
                self.after_cancel(self._pump_job)
            except tk.TclError:
                pass
            self._pump_job = None
        try:
            self.configure(cursor="")
        except tk.TclError:
            pass
        self._release_grab()
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closed.is_set():
            self._ui_q.put(fn)

    def _start_ui_pump(self) -> None:
        if self._closed.is_set():
            self._pump_job = None
            return
        try:
            if not self.winfo_exists():
                self._pump_job = None
                return
            while True:
                try:
                    cb = self._ui_q.get_nowait()
                except queue.Empty:
                    break
                try:
                    cb()
                except Exception as exc:
                    traceback.print_exc(file=sys.stderr)
                    try:
                        self.configure(cursor="")
                        self._show_nav_loading(False)
                        self._show_progress(False)
                        self.v_status.set(f"Error: {exc}")
                    except tk.TclError:
                        pass
            if not self._closed.is_set():
                self._pump_job = self.after(25, self._start_ui_pump)
            else:
                self._pump_job = None
        except tk.TclError:
            self._pump_job = None

    def _pick_initial_local_dir(self) -> str:
        if self._initialdir and os.path.isdir(self._initialdir):
            return self._initialdir
        home = os.path.expanduser("~")
        return home if os.path.isdir(home) else os.getcwd()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=8)
        outer.pack(fill=tk.BOTH, expand=True)

        # Pack bottom bar FIRST with side=BOTTOM so Select Folder / Open / Cancel
        # are ALWAYS visible and never clipped by expanding trees.
        bot = ttk.Frame(outer)
        bot.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        ttk.Label(bot, textvariable=self.v_status, anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        primary_labels = {
            "open_file": "Open",
            "open_files": "Open",
            "open_dir": "Select Folder",
            "save_file": "Save",
            "browse": "Download Selected...",
        }
        ttk.Button(bot, text="Cancel", command=self._cancel).pack(side=tk.RIGHT)
        self.btn_ok = ttk.Button(
            bot,
            text=primary_labels.get(self.mode, "Open"),
            command=self._confirm_selection,
        )
        self.btn_ok.pack(side=tk.RIGHT, padx=(0, 6))

        paned = ttk.PanedWindow(outer, orient=tk.HORIZONTAL)
        paned.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # Left sidebar
        side = ttk.Frame(paned, width=215, padding=(0, 0, 6, 0))
        paned.add(side, weight=0)

        if self.mode != "browse":
            ttk.Button(side, text="System File Dialog...", command=self._use_native).pack(
                side=tk.TOP, fill=tk.X, pady=(0, 8)
            )

        ttk.Button(side, text="+ Setup / Manage SSH...", command=self._open_ssh_setup).pack(
            side=tk.BOTTOM, fill=tk.X, pady=(4, 0)
        )
        ttk.Button(side, text="Scan Remote Hops...", command=self._scan_remote_hops_sidebar).pack(
            side=tk.BOTTOM, fill=tk.X, pady=(6, 0)
        )

        ttk.Label(side, text="Locations", font=("TkDefaultFont", 9, "bold")).pack(side=tk.TOP, anchor="w", pady=(0, 2))
        self.loc_tree = ttk.Treeview(side, show="tree", selectmode="browse", height=10)
        self.loc_tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.loc_tree.bind("<<TreeviewSelect>>", self._on_loc_selected)
        self.loc_tree.tag_configure("connected", foreground="#15803d")
        self.loc_tree.tag_configure("muted", foreground="#64748b")

        # Right pane
        right = ttk.Frame(paned, padding=(4, 0, 0, 0))
        paned.add(right, weight=1)

        nav = ttk.Frame(right)
        nav.pack(side=tk.TOP, fill=tk.X, pady=(0, 5))
        ttk.Button(nav, text="Up", width=4, command=self._go_up).pack(side=tk.LEFT)
        ent_p = ttk.Entry(nav, textvariable=self.v_path)
        ent_p.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        ent_p.bind("<Return>", lambda _e: self._navigate_to(self.v_path.get()))
        ttk.Button(nav, text="Go", width=4, command=lambda: self._navigate_to(self.v_path.get())).pack(
            side=tk.LEFT
        )
        ttk.Button(nav, text="Home", width=6, command=self._go_home).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(nav, text="Refresh", width=7, command=self._refresh_current).pack(side=tk.LEFT, padx=(4, 0))
        if self.mode in ("save_file", "open_dir", "browse"):
            ttk.Button(nav, text="New Folder", command=self._new_folder).pack(side=tk.LEFT, padx=(4, 0))

        flt = ttk.Frame(right)
        flt.pack(side=tk.TOP, fill=tk.X, pady=(0, 5))
        ttk.Label(flt, text="Filter:").pack(side=tk.LEFT, padx=(0, 4))
        ent_f = ttk.Entry(flt, textvariable=self.v_search)
        ent_f.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ent_f.bind("<KeyRelease>", lambda _e: self._render_entries())
        ttk.Label(flt, text="Type:").pack(side=tk.LEFT, padx=(0, 4))
        cb_t = ttk.Combobox(
            flt,
            textvariable=self.v_filetype,
            values=[lbl for lbl, _pats in self._filetypes],
            state="readonly",
            width=26,
        )
        cb_t.pack(side=tk.LEFT)
        cb_t.bind("<<ComboboxSelected>>", lambda _e: self._render_entries())

        # Progress row (packed on demand at bottom of right pane)
        self.prog_row = ttk.Frame(right)
        self.prog_bar = ttk.Progressbar(self.prog_row, mode="determinate", length=200)
        self.prog_bar.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.btn_cancel_tx = ttk.Button(
            self.prog_row, text="Cancel", command=self._on_cancel_busy
        )
        self.btn_cancel_tx.pack(side=tk.RIGHT)

        # Filename bar (save_file) — pack at bottom before tree expands
        if self.mode == "save_file":
            fname_row = ttk.Frame(right)
            fname_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
            ttk.Label(fname_row, text="File name:").pack(side=tk.LEFT, padx=(0, 6))
            ent_n = ttk.Entry(fname_row, textvariable=self.v_filename)
            ent_n.pack(side=tk.LEFT, fill=tk.X, expand=True)
            ent_n.bind("<Return>", lambda _e: self._confirm_selection())

        # Remote directory options (open_dir) — pack at bottom before tree expands
        self.dir_opts = ttk.Frame(right)
        ttk.Checkbutton(
            self.dir_opts,
            text="Skip scratch (*.tmp, *.scr)",
            variable=self.v_skip_scratch,
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(
            self.dir_opts,
            text="Include subfolders",
            variable=self.v_recursive,
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(
            self.dir_opts,
            text="Fast project scan (outputs/logs only)",
            variable=self.v_lightweight_scan,
        ).pack(side=tk.LEFT)
        if self.mode == "open_dir":
            self.dir_opts.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))

        twrap = ttk.Frame(right)
        twrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._twrap = twrap
        sel_mode = "extended" if self.mode in ("open_files", "browse") else "browse"
        self.tree = ttk.Treeview(twrap, columns=("size", "mtime"), selectmode=sel_mode, height=12)
        self.tree.heading("#0", text="Name", command=lambda: self._sort_by("name"))
        self.tree.heading("size", text="Size", command=lambda: self._sort_by("size"))
        self.tree.heading("mtime", text="Modified", command=lambda: self._sort_by("mtime"))
        self.tree.column("#0", width=360, minwidth=180, stretch=True)
        self.tree.column("size", width=95, minwidth=70, anchor="e", stretch=False)
        self.tree.column("mtime", width=135, minwidth=100, stretch=False)
        self.tree.tag_configure("muted", foreground="#64748b")
        ysb = ttk.Scrollbar(twrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ysb.pack(side=tk.LEFT, fill=tk.Y)
        self.tree.bind("<Double-1>", lambda _e: self._on_tree_activate())
        self.tree.bind("<Return>", lambda _e: self._on_tree_activate())
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

    @staticmethod
    def _sidebar_host_label(entry: skm.SSHHostEntry, is_live: bool, parent_found: bool) -> str:
        dot = "●" if is_live else "○"
        depth = entry.hop_depth()
        if depth <= 1:
            return f"{dot}  {entry.name}"
        if parent_found:
            return f"{dot}  {entry.name}  [D{depth}]"
        via = " -> ".join(entry.hop_list())
        return f"{dot}  {entry.name}  [D{depth} via {via}]"

    def _refresh_sidebar(self) -> None:
        self._suppress_loc_select = True
        try:
            for item in self.loc_tree.get_children():
                self.loc_tree.delete(item)
            self._loc_map: Dict[str, Tuple[str, str]] = {}
            self._host_map = {}
            self._host_iid_map = {}
            self._host_nested_map: Dict[str, bool] = {}

            local_root = self.loc_tree.insert("", tk.END, text="This Computer", open=True)
            home = os.path.expanduser("~")
            places = [("Home", home)]
            for label in ("Desktop", "Documents", "Downloads"):
                p = os.path.join(home, label)
                if os.path.isdir(p):
                    places.append((label, p))
            if self._initialdir and os.path.isdir(self._initialdir):
                if os.path.abspath(self._initialdir) not in {os.path.abspath(p) for _, p in places}:
                    places.append(("Current Folder", self._initialdir))
            for label, path in places:
                iid = self.loc_tree.insert(local_root, tk.END, text=label)
                self._loc_map[iid] = ("local", path)

            hosts = self.store.all_hosts()
            ssh_root = self.loc_tree.insert("", tk.END, text="Remote SSH", open=True)
            if not hosts:
                self.loc_tree.insert(ssh_root, tk.END, text="(No SSH hosts yet)", tags=("muted",))
            else:
                # Insert hosts ordered by hop depth so parent hops exist before children
                name_to_iid_lower: Dict[str, str] = {}
                host_to_iid_lower: Dict[str, str] = {}
                for entry in sorted(hosts, key=lambda e: (e.hop_depth(), e.name.lower())):
                    self._host_map[entry.name] = entry
                    is_live = self.pool.is_connected(entry.name) or entry.passwordless_verified
                    tag = ("connected",) if is_live else ()
                    hops = entry.hop_list()
                    parent_iid = ssh_root
                    parent_found = False
                    if hops:
                        # Last hop in proxy_jump is the immediate parent in the hop chain
                        _, hop_host, _ = hb.parse_jump_spec(hops[-1])
                        hop_key = hop_host.strip().lower()
                        cand_parent = name_to_iid_lower.get(hop_key) or host_to_iid_lower.get(hop_key)
                        if cand_parent is not None:
                            parent_iid = cand_parent
                            parent_found = True
                    lbl = self._sidebar_host_label(entry, is_live, parent_found)
                    iid = self.loc_tree.insert(parent_iid, tk.END, text=lbl, open=True, tags=tag)
                    self._loc_map[iid] = ("remote", entry.name)
                    self._host_iid_map[entry.name] = iid
                    self._host_nested_map[entry.name] = parent_found
                    name_to_iid_lower[entry.name.strip().lower()] = iid
                    host_to_iid_lower[entry.host.strip().lower()] = iid
        finally:
            self._suppress_loc_select = False

    def _mark_host_live(self, name: str) -> None:
        iid = self._host_iid_map.get(name)
        entry = self._host_map.get(name)
        if not iid or entry is None:
            return
        try:
            if self.loc_tree.exists(iid):
                lbl = self._sidebar_host_label(entry, True, self._host_nested_map.get(name, False))
                self.loc_tree.item(iid, text=lbl, tags=("connected",))
        except tk.TclError:
            pass

    def _scan_remote_hops_sidebar(self) -> None:
        seeds = [self._cur_entry] if self._cur_entry is not None else [
            h for h in self.store.all_hosts() if h.hop_depth() == 1
        ]
        if not seeds:
            seeds = self.store.all_hosts()
        if not seeds:
            self._with_released_grab(
                lambda: messagebox.showinfo("No SSH Hosts", "Set up an SSH host first.", parent=self)
            )
            return
        _prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._show_nav_loading(True, "Scanning remote SSH hops (up to Depth 4)...")

        def _prog(msg: str) -> None:
            self._post_ui(lambda m=msg: self.v_status.set(m))

        def _worker():
            existing = {}
            for s in seeds:
                if self.pool.is_connected(s.name):
                    try:
                        existing[s.name] = self.pool.get(s.to_cluster_profile(), prompt=None, confirm=confirm_fn)
                    except Exception:
                        pass
            report = skm.discover_remote_hops(
                seeds,
                existing_conns=existing,
                pool=self.pool,
                store=self.store,
                max_depth=4,
                recursive=True,
                confirm=confirm_fn,
                progress=_prog,
                connect_timeout=8.0,
            )

            def _done():
                if self._closed.is_set():
                    return
                self._show_nav_loading(False)
                self._refresh_sidebar()
                disc = report["discovered"]
                n_ok = sum(1 for h in disc if h.passwordless_verified)
                self.v_status.set(
                    f"Remote hops: {len(disc)} found ({n_ok} passwordless), max depth D{report['max_depth_reached']}."
                )

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _background_discover_from_connected(self, entry: skm.SSHHostEntry) -> None:
        """Quietly inspect a newly connected server once per dialog session for downstream hops."""
        if entry.name in self._auto_scanned_hosts:
            return
        if entry.hop_depth() >= 4:
            return
        self._auto_scanned_hosts.add(entry.name)

        def _worker():
            try:
                if not self.pool.is_connected(entry.name):
                    return
                conn = self.pool.get(entry.to_cluster_profile(), prompt=None, confirm=None)
                report = skm.discover_remote_hops(
                    [entry],
                    existing_conns={entry.name: conn},
                    pool=self.pool,
                    store=self.store,
                    max_depth=4,
                    recursive=True,
                    confirm=None,
                    connect_timeout=6.0,
                )
                if report["discovered"] and not self._closed.is_set():
                    self._post_ui(self._refresh_sidebar)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_loc_selected(self, _ev=None) -> None:
        if self._suppress_loc_select:
            return
        sel = self.loc_tree.selection()
        if not sel:
            return
        info = self._loc_map.get(sel[0])
        if not info:
            return
        kind, val = info
        if kind == "local":
            self._cur_entry = None
            self._cur_location = "local"
            self._load_local_dir(val)
        else:
            entry = self._host_map.get(val)
            if entry is not None:
                self._select_remote_host(entry)

    def _open_ssh_setup(self) -> None:
        def _run():
            dlg = SSHSetupDialog(self, store=self.store, pool=self.pool, on_changed=self._refresh_sidebar)
            self.wait_window(dlg)
        self._with_released_grab(_run)
        if self.winfo_exists() and not self._closed.is_set():
            self._refresh_sidebar()

    def _load_local_dir(self, path: str) -> None:
        self._nav_gen += 1
        self._loading_host = None
        self._show_nav_loading(False)
        try:
            self.configure(cursor="")
        except tk.TclError:
            pass
        target = os.path.abspath(os.path.expanduser(path or "~"))
        if not os.path.isdir(target):
            target = self._pick_initial_local_dir()
        try:
            items: List[hb.RemoteEntry] = []
            for name in os.listdir(target):
                full = os.path.join(target, name)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                is_dir = os.path.isdir(full)
                items.append(hb.RemoteEntry(name, full, is_dir, int(st.st_size), float(st.st_mtime)))
        except OSError as exc:
            self._with_released_grab(lambda: messagebox.showerror("Folder Error", str(exc), parent=self))
            return
        self._cur_location = "local"
        self._cur_entry = None
        self._cur_path = target
        self.v_path.set(target)
        self._entries = items
        self._render_entries()
        self.v_status.set(f"Local: {target}  ({len(items)} items)")

    def _on_cancel_busy(self) -> None:
        if self._transfer_active:
            self._transfer_cancel.set()
            self.v_status.set("Cancelling transfer...")
        if self._nav_loading:
            self._cancel_active_load()

    def _cancel_active_load(self) -> None:
        host = self._loading_host
        self._nav_gen += 1
        self._loading_host = None
        self._show_nav_loading(False)
        try:
            self.configure(cursor="")
        except tk.TclError:
            pass
        self.v_status.set("Cancelled.")
        if host:
            threading.Thread(target=self.pool.drop, args=(host,), daemon=True).start()

    def _show_nav_loading(self, active: bool, message: str = "") -> None:
        self._nav_loading = bool(active)
        if active:
            self.prog_bar.configure(mode="indeterminate", maximum=100, value=0)
            self.prog_bar.start(12)
            self.btn_cancel_tx.configure(text="Cancel")
            if not self.prog_row.winfo_ismapped():
                self.prog_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0), before=self._twrap)
            if message:
                self.v_status.set(message)
        else:
            if not self._transfer_active:
                try:
                    self.prog_bar.stop()
                except tk.TclError:
                    pass
                self.prog_bar.configure(mode="determinate", value=0)
                if self.prog_row.winfo_ismapped():
                    self.prog_row.pack_forget()

    def _select_remote_host(self, entry: skm.SSHHostEntry, target_path: Optional[str] = None) -> None:
        path = target_path or self.store.get_last_remote_dir(entry.name, entry.remote_dir or "~")
        self._load_remote_dir(entry, path)

    def _load_remote_dir(self, entry: skm.SSHHostEntry, path: str) -> None:
        self._nav_gen += 1
        gen = self._nav_gen
        self._loading_host = entry.name
        prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        route_hint = entry.route_label()
        self._show_nav_loading(True, f"Connecting to {entry.display_target()} [{route_hint}] ...")
        try:
            self.configure(cursor="watch")
        except tk.TclError:
            pass

        def _worker():
            expanded = path or "~"
            items: List[hb.RemoteEntry] = []
            active_mode = "direct"
            err: Optional[Exception] = None
            try:
                def _op(conn: hb.Connection):
                    target = path or "~"
                    exp = conn.expand(target)
                    mode_name = getattr(conn, "active_mode", "direct")
                    try:
                        return exp, hb.list_remote_dir(conn, exp), mode_name
                    except hb.HPCError as first_exc:
                        if target != "~" and "Folder not found" in str(first_exc):
                            home_exp = conn.expand("~")
                            return home_exp, hb.list_remote_dir(conn, home_exp), mode_name
                        raise

                expanded, items, active_mode = self.pool.run_with_reconnect(
                    entry.to_cluster_profile(),
                    _op,
                    prompt=prompt_fn,
                    confirm=confirm_fn,
                    connect_timeout=10.0,
                )
            except Exception as exc:
                err = exc

            def _done():
                if self._closed.is_set():
                    return
                if gen != self._nav_gen:
                    return
                self._loading_host = None
                self._show_nav_loading(False)
                try:
                    self.configure(cursor="")
                except tk.TclError:
                    pass
                if err is not None:
                    self.v_status.set(f"SSH error: {err}")
                    if not isinstance(err, hb.AuthCancelled):
                        self._with_released_grab(
                            lambda: messagebox.showerror("SSH Error", str(err), parent=self)
                        )
                    return
                self._cur_location = entry.name
                self._cur_entry = entry
                self._cur_path = expanded
                self.v_path.set(expanded)
                self._entries = items
                self.store.set_last_remote_dir(entry.name, expanded)
                self._render_entries()
                self._mark_host_live(entry.name)
                mode_tag = {"proxy_jump": " | ProxyJump", "remote_hop": " | Remote Hop"}.get(active_mode, "")
                self.v_status.set(f"SSH [{entry.route_label()}{mode_tag}]: {expanded}  ({len(items)} items)")
                self._background_discover_from_connected(entry)

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _active_patterns(self) -> List[str]:
        sel_lbl = self.v_filetype.get()
        for lbl, pats in self._filetypes:
            if lbl == sel_lbl:
                return pats
        return ["*"]

    def _render_entries(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._iid_map = {}

        query = self.v_search.get().strip().lower()
        pats = self._active_patterns()

        shown: List[hb.RemoteEntry] = []
        for ent in self._entries:
            if query and query not in ent.name.lower():
                continue
            if not ent.is_dir and not _matches_patterns(ent.name, pats):
                continue
            shown.append(ent)

        def _sort_key(e: hb.RemoteEntry):
            if self._sort_col == "size":
                return (e.size, e.name.lower())
            if self._sort_col == "mtime":
                return (e.mtime, e.name.lower())
            return e.name.lower()

        dirs = sorted([e for e in shown if e.is_dir], key=_sort_key, reverse=self._sort_rev)
        files = sorted([e for e in shown if not e.is_dir], key=_sort_key, reverse=self._sort_rev)

        for idx, ent in enumerate(dirs + files):
            iid = f"e{idx}"
            self._iid_map[iid] = ent
            label = f"[Folder] {ent.name}" if ent.is_dir else ent.name
            size_txt = "" if ent.is_dir else _fmt_size(ent.size)
            tags = ("muted",) if (self.mode == "open_dir" and not ent.is_dir) else ()
            self.tree.insert("", tk.END, iid=iid, text=label, values=(size_txt, _fmt_mtime(ent.mtime)), tags=tags)

    def _sort_by(self, col: str) -> None:
        if self._sort_col == col:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_col = col
            self._sort_rev = False
        self._render_entries()

    def _navigate_to(self, path: str) -> None:
        if self._cur_entry is not None:
            self._load_remote_dir(self._cur_entry, path.strip() or "~")
        else:
            self._load_local_dir(path.strip())

    def _go_up(self) -> None:
        if self._cur_entry is not None:
            parent = posixpath.dirname(self._cur_path.rstrip("/")) or "/"
            self._load_remote_dir(self._cur_entry, parent)
        else:
            parent = os.path.dirname(self._cur_path.rstrip(os.sep)) or self._cur_path
            self._load_local_dir(parent)

    def _go_home(self) -> None:
        if self._cur_entry is not None:
            self._load_remote_dir(self._cur_entry, "~")
        else:
            self._load_local_dir(os.path.expanduser("~"))

    def _refresh_current(self) -> None:
        if self._cur_entry is not None:
            self._load_remote_dir(self._cur_entry, self._cur_path)
        else:
            self._load_local_dir(self._cur_path)

    def _new_folder(self) -> None:
        name = self._with_released_grab(
            lambda: simpledialog.askstring("New Folder", "Folder name:", parent=self)
        )
        if not name or not name.strip():
            return
        name = name.strip()
        if self._cur_entry is not None:
            entry = self._cur_entry
            target = posixpath.join(self._cur_path.rstrip("/") or "/", name)
            prompt_fn, confirm_fn = _make_tk_prompt_confirm(
                self, post_fn=self._post_ui, cancel_event=self._closed
            )

            def _worker():
                try:
                    self.pool.run_with_reconnect(
                        entry.to_cluster_profile(),
                        lambda conn: conn.mkdir_p(target),
                        prompt=prompt_fn,
                        confirm=confirm_fn,
                        connect_timeout=10.0,
                    )
                    err = None
                except Exception as exc:
                    err = exc

                def _done():
                    if self._closed.is_set():
                        return
                    if err is not None:
                        self._with_released_grab(
                            lambda: messagebox.showerror("New Folder Failed", str(err), parent=self)
                        )
                    else:
                        self._load_remote_dir(entry, self._cur_path)

                self._post_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()
        else:
            target = os.path.join(self._cur_path, name)
            try:
                os.makedirs(target, exist_ok=True)
                self._load_local_dir(self._cur_path)
            except OSError as exc:
                self._with_released_grab(
                    lambda: messagebox.showerror("New Folder Failed", str(exc), parent=self)
                )

    def _on_tree_select(self, _ev=None) -> None:
        if self.mode != "save_file":
            return
        sel = self.tree.selection()
        if sel:
            ent = self._iid_map.get(sel[0])
            if ent is not None and not ent.is_dir:
                self.v_filename.set(ent.name)

    def _on_tree_activate(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        ent = self._iid_map.get(sel[0])
        if ent is None:
            return
        if ent.is_dir:
            if self._cur_entry is not None:
                self._load_remote_dir(self._cur_entry, ent.path)
            else:
                self._load_local_dir(ent.path)
            return
        if self.mode in ("open_file", "open_files", "save_file"):
            if self.mode == "save_file":
                self.v_filename.set(ent.name)
            self._confirm_selection()
        elif self.mode == "browse":
            self._confirm_selection()

    def _show_progress(self, show: bool, val: float = 0.0, max_val: float = 100.0) -> None:
        self._transfer_active = bool(show)
        if show:
            try:
                self.prog_bar.stop()
            except tk.TclError:
                pass
            self.prog_bar.configure(mode="determinate", maximum=max(1.0, max_val), value=val)
            self.btn_cancel_tx.configure(text="Cancel Transfer")
            if not self.prog_row.winfo_ismapped():
                self.prog_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0), before=self._twrap)
            self.btn_ok.configure(state=tk.DISABLED)
        else:
            if not self._nav_loading and self.prog_row.winfo_ismapped():
                self.prog_row.pack_forget()
            self.btn_ok.configure(state=tk.NORMAL)

    def _confirm_selection(self) -> None:
        sel_ents = [self._iid_map[iid] for iid in self.tree.selection() if iid in self._iid_map]

        # Remember preferred location
        self.store.last_dialog_location = self._cur_location
        self.store.save()

        if self.mode == "open_dir":
            chosen_dir = sel_ents[0].path if (sel_ents and sel_ents[0].is_dir) else self._cur_path
            if self._cur_entry is None:
                self.result_paths = [chosen_dir]
                self.result_is_remote = False
                self._close_dialog()
                return
            self._download_remote_dir(self._cur_entry, chosen_dir)
            return

        if self.mode == "save_file":
            fname = self.v_filename.get().strip()
            if not fname:
                self._with_released_grab(
                    lambda: messagebox.showwarning("Filename Required", "Enter a file name.", parent=self)
                )
                return
            if self.defaultextension and "." not in os.path.basename(fname):
                ext = self.defaultextension if self.defaultextension.startswith(".") else f".{self.defaultextension}"
                fname += ext
            if self._cur_entry is None:
                self.result_paths = [os.path.join(self._cur_path, fname)]
                self.result_is_remote = False
                self._close_dialog()
                return
            entry = self._cur_entry
            local_stage, start_watcher = self.rfm.stage_remote_save_target(entry, self._cur_path, fname)
            self.result_paths = [local_stage]
            self.result_is_remote = True
            self.result_remote_info = {
                "entry": entry,
                "remote_dir": self._cur_path,
                "filename": fname,
                "start_watcher": start_watcher,
            }
            self._close_dialog()
            return

        if self.mode == "browse":
            if not sel_ents:
                self._with_released_grab(
                    lambda: messagebox.showinfo(
                        "Select Files", "Select one or more files or folders to download.", parent=self
                    )
                )
                return
            if self._cur_entry is None:
                self.result_paths = [e.path for e in sel_ents]
                self.result_is_remote = False
                self.v_status.set(f"Selected {len(sel_ents)} local item(s).")
                return
            dest = self._with_released_grab(
                lambda: _ORIG_DIR(parent=self, title="Choose Local Download Folder")
            )
            if not dest:
                return
            self._download_entries_to(self._cur_entry, sel_ents, dest)
            return

        # open_file / open_files
        file_ents = [e for e in sel_ents if not e.is_dir]
        if not file_ents:
            if sel_ents and sel_ents[0].is_dir:
                self._on_tree_activate()
                return
            self._with_released_grab(
                lambda: messagebox.showinfo("Select File", "Please select a file first.", parent=self)
            )
            return
        if self.mode == "open_file":
            file_ents = [file_ents[0]]

        if self._cur_entry is None:
            self.result_paths = [e.path for e in file_ents]
            self.result_is_remote = False
            self._close_dialog()
            return
        self._download_remote_files(self._cur_entry, file_ents)

    def _download_remote_files(self, entry: skm.SSHHostEntry, file_ents: List[hb.RemoteEntry]) -> None:
        self._transfer_cancel.clear()
        prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._show_progress(True, 0, max(1, len(file_ents)))
        self.v_status.set(f"Downloading {len(file_ents)} file(s) from {entry.name}...")

        def _worker():
            local_paths: List[str] = []
            err = None
            try:
                def _op(conn: hb.Connection) -> List[str]:
                    paths: List[str] = []
                    for idx, ent in enumerate(file_ents, start=1):
                        if self._transfer_cancel.is_set():
                            raise hb.AuthCancelled("Transfer cancelled.")
                        self._post_ui(
                            lambda i=idx, n=ent.name: (
                                self.prog_bar.configure(value=i - 1),
                                self.v_status.set(f"Downloading {i}/{len(file_ents)}: {n}"),
                            )
                        )
                        paths.append(
                            self.rfm.fetch_remote_file(
                                entry,
                                ent.path,
                                conn=conn,
                                cancel_event=self._transfer_cancel,
                            )
                        )
                    return paths

                local_paths = self.pool.run_with_reconnect(
                    entry.to_cluster_profile(),
                    _op,
                    prompt=prompt_fn,
                    confirm=confirm_fn,
                    connect_timeout=10.0,
                )
            except Exception as exc:
                err = exc

            def _done():
                if self._closed.is_set():
                    return
                self._show_progress(False)
                if err is not None:
                    self.v_status.set(f"Download stopped: {err}")
                    if not isinstance(err, hb.AuthCancelled):
                        self._with_released_grab(
                            lambda: messagebox.showerror("Download Error", str(err), parent=self)
                        )
                    return
                self.result_paths = local_paths
                self.result_is_remote = True
                self.store.set_last_remote_dir(entry.name, self._cur_path)
                self._close_dialog()

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _download_remote_dir(self, entry: skm.SSHHostEntry, remote_dir: str) -> None:
        self._transfer_cancel.clear()
        prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        skip_scratch = bool(self.v_skip_scratch.get())
        recursive = bool(self.v_recursive.get())
        lightweight_scan = bool(self.v_lightweight_scan.get())
        self._show_progress(True, 0, 100)
        self.v_status.set(f"Syncing folder from {entry.name}:{remote_dir} ...")

        def _prog(idx: int, total: int, fname: str) -> None:
            self._post_ui(
                lambda i=idx, t=total, n=fname: (
                    self.prog_bar.configure(maximum=max(1, t), value=i),
                    self.v_status.set(f"Syncing: {n}" if t == 100 else f"Syncing {i}/{t}: {n}"),
                )
            )

        def _worker():
            local_dir = ""
            err = None
            try:
                local_dir = self.pool.run_with_reconnect(
                    entry.to_cluster_profile(),
                    lambda conn: self.rfm.fetch_remote_directory(
                        entry,
                        remote_dir,
                        conn=conn,
                        progress=_prog,
                        cancel_event=self._transfer_cancel,
                        skip_scratch=skip_scratch,
                        recursive=recursive,
                        lightweight_scan=lightweight_scan,
                    ),
                    prompt=prompt_fn,
                    confirm=confirm_fn,
                    connect_timeout=10.0,
                )
            except Exception as exc:
                err = exc

            def _done():
                if self._closed.is_set():
                    return
                self._show_progress(False)
                if err is not None:
                    self.v_status.set(f"Sync stopped: {err}")
                    if not isinstance(err, hb.AuthCancelled):
                        self._with_released_grab(
                            lambda: messagebox.showerror("Folder Sync Error", str(err), parent=self)
                        )
                    return
                self.result_paths = [local_dir]
                self.result_is_remote = True
                self.store.set_last_remote_dir(entry.name, remote_dir)
                self._close_dialog()

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _download_entries_to(
        self, entry: skm.SSHHostEntry, entries: List[hb.RemoteEntry], local_dest: str
    ) -> None:
        self._transfer_cancel.clear()
        prompt_fn, confirm_fn = _make_tk_prompt_confirm(
            self, post_fn=self._post_ui, cancel_event=self._closed
        )
        self._show_progress(True, 0, max(1, len(entries)))
        self.v_status.set(f"Downloading {len(entries)} item(s) to {local_dest}...")

        def _worker():
            written: List[str] = []
            err = None
            try:
                written = self.pool.run_with_reconnect(
                    entry.to_cluster_profile(),
                    lambda conn: hb.download_paths(
                        conn,
                        entries,
                        local_dest,
                        log=lambda msg: self._post_ui(lambda m=msg: self.v_status.set(m)),
                        cancel_event=self._transfer_cancel,
                    ),
                    prompt=prompt_fn,
                    confirm=confirm_fn,
                    connect_timeout=10.0,
                )
            except Exception as exc:
                err = exc

            def _done():
                if self._closed.is_set():
                    return
                self._show_progress(False)
                if err is not None:
                    self.v_status.set(f"Download error: {err}")
                    if not isinstance(err, hb.AuthCancelled):
                        self._with_released_grab(
                            lambda: messagebox.showerror("Download Error", str(err), parent=self)
                        )
                    return
                self.v_status.set(f"Downloaded {len(written)} file(s) to {local_dest}.")
                self._with_released_grab(
                    lambda: messagebox.showinfo(
                        "Download Complete",
                        f"Saved {len(written)} file(s) to:\n{local_dest}",
                        parent=self,
                    )
                )

            self._post_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _use_native(self) -> None:
        self.use_native_dialog = True
        self.result_paths = []
        self._close_dialog()

    def _cancel(self) -> None:
        self._transfer_cancel.set()
        self.result_paths = []
        self.use_native_dialog = False
        self._close_dialog()


# --------------------------------------------------------------------------
# Global tkinter.filedialog Hook
# --------------------------------------------------------------------------

def _is_inside_ssh_dir(path_str: str) -> bool:
    if not path_str:
        return False
    try:
        target = os.path.realpath(os.path.expanduser(path_str))
        ssh_dir = os.path.realpath(os.path.expanduser("~/.ssh"))
        return target == ssh_dir or target.startswith(ssh_dir + os.sep)
    except Exception:
        return False


def _should_bypass_smart_dialog(kind: str, kw: dict) -> bool:
    if kw.pop("local_only", False):
        return True
    if _IN_SMART_DIALOG:
        return True
    if os.environ.get("AUTOCHEMY_DISABLE_SSH_DIALOGS") == "1":
        return True

    title_low = str(kw.get("title") or "").lower()
    if "ssh" in title_low and "key" in title_low:
        return True
    if _is_inside_ssh_dir(str(kw.get("initialdir") or "")):
        return True
    for marker in ("executable", "orca bin", "chimerax", "jmol", "reshiki", ".jar"):
        if marker in title_low:
            return True

    if not skm.get_ssh_store().has_remote_access_available():
        return True
    return False


def _resolve_parent(kw: dict) -> Optional[tk.Misc]:
    parent = kw.get("parent")
    if parent is not None:
        return parent
    if _HOOK_ROOT is not None:
        try:
            if _HOOK_ROOT.winfo_exists():
                return _HOOK_ROOT
        except Exception:
            pass
    default_root = getattr(tk, "_default_root", None)
    if default_root is not None:
        try:
            if default_root.winfo_exists():
                return default_root
        except Exception:
            pass
    return None


def _run_wrapped(kind: str, orig_fn, empty_val, **kw):
    global _IN_SMART_DIALOG
    clean_kw = dict(kw)
    if _should_bypass_smart_dialog(kind, clean_kw):
        return orig_fn(**clean_kw)

    parent = _resolve_parent(clean_kw)
    if parent is None:
        return orig_fn(**clean_kw)

    mode_map = {
        "open_file": "open_file",
        "open_files": "open_files",
        "open_dir": "open_dir",
        "save_file": "save_file",
    }
    _IN_SMART_DIALOG = True
    try:
        dlg = SmartFileDialog(
            parent,
            mode=mode_map[kind],
            title=str(clean_kw.get("title") or ""),
            initialdir=str(clean_kw.get("initialdir") or ""),
            initialfile=str(clean_kw.get("initialfile") or ""),
            defaultextension=str(clean_kw.get("defaultextension") or ""),
            filetypes=clean_kw.get("filetypes"),
            mustexist=bool(clean_kw.get("mustexist", False)),
        )
        parent.wait_window(dlg)
        if dlg.use_native_dialog:
            return orig_fn(**clean_kw)
        if not dlg.result_paths:
            return empty_val
        if kind == "open_files":
            return tuple(dlg.result_paths)
        if kind == "save_file" and dlg.result_is_remote and dlg.result_remote_info:
            info = dlg.result_remote_info
            prompt_fn, confirm_fn = _make_tk_prompt_confirm(parent)
            info["start_watcher"](
                status_cb=_HOOK_STATUS_CB,
                prompt=prompt_fn,
                confirm=confirm_fn,
            )
        return dlg.result_paths[0]
    finally:
        _IN_SMART_DIALOG = False


def _wrapped_askopenfilename(**kw):
    return _run_wrapped("open_file", _ORIG_OPEN, "", **kw)


def _wrapped_askopenfilenames(**kw):
    return _run_wrapped("open_files", _ORIG_OPENS, (), **kw)


def _wrapped_askdirectory(**kw):
    return _run_wrapped("open_dir", _ORIG_DIR, "", **kw)


def _wrapped_asksaveasfilename(**kw):
    return _run_wrapped("save_file", _ORIG_SAVE, "", **kw)


def install_filedialog_hook(
    root: Optional[tk.Misc] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> None:
    """Globally patch tkinter.filedialog helpers to offer Local + Remote SSH browsing."""
    global _HOOK_INSTALLED, _HOOK_ROOT, _HOOK_STATUS_CB
    if root is not None:
        _HOOK_ROOT = root
    if status_cb is not None:
        _HOOK_STATUS_CB = status_cb
    filedialog.askopenfilename = _wrapped_askopenfilename
    filedialog.askopenfilenames = _wrapped_askopenfilenames
    filedialog.askdirectory = _wrapped_askdirectory
    filedialog.asksaveasfilename = _wrapped_asksaveasfilename
    _HOOK_INSTALLED = True


def uninstall_filedialog_hook() -> None:
    """Restore the original tkinter.filedialog functions."""
    global _HOOK_INSTALLED, _HOOK_ROOT, _HOOK_STATUS_CB
    filedialog.askopenfilename = _ORIG_OPEN
    filedialog.askopenfilenames = _ORIG_OPENS
    filedialog.askdirectory = _ORIG_DIR
    filedialog.asksaveasfilename = _ORIG_SAVE
    _HOOK_INSTALLED = False
    _HOOK_ROOT = None
    _HOOK_STATUS_CB = None
