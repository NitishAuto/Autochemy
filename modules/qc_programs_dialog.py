"""Window "Chemistry programs": what was found, choosing a place, a test run, and the installation guides."""
from __future__ import annotations

import os
import re
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, ttk

from modules import app_theme, qc_programs as qc, ui_kit

SYSTEMS = (("mac", "Mac"), ("linux", "Linux"), ("windows", "Windows"), ("cluster", "Cluster"))
_MARKUP = re.compile(r"`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)")


def look_in_background(widget: tk.Misc, done=None) -> None:
    """Search for the programs without holding up the window. ``done`` runs in the window's thread."""
    root = widget.winfo_toplevel() if widget else None

    def work():
        try:
            qc.STATE.refresh()
        except Exception as exc:      # a search must never stop the app
            print(f"Program search failed: {exc}")
            qc.STATE.ready = True

    thread = threading.Thread(target=work, daemon=True)
    thread.start()

    def wait():
        if thread.is_alive():
            root.after(150, wait)
        elif done:
            done()
    if root is not None:
        root.after(150, wait)


class GuideText(ui_kit.ScrolledText):
    """Read-only text with headings, links and commands that can be copied."""

    def __init__(self, parent, mode: str):
        p = app_theme.PALETTES[mode]
        super().__init__(parent, wrap="word", borderwidth=0, highlightthickness=0, padx=14, pady=10, height=10,
                         background=p["editor_bg"], foreground=p["editor_fg"], cursor="arrow",
                         font=ui_kit.base_font(), state="disabled")
        mono = ("Consolas", max(9, ui_kit.base_font()[1]))
        self.tag_configure("h", font=ui_kit.base_font(2, "bold"), spacing1=14, spacing3=5)
        self.tag_configure("b", font=ui_kit.base_font(0, "bold"))
        self.tag_configure("p", spacing3=6)
        self.tag_configure("step", lmargin2=22, spacing3=4)
        self.tag_configure("note", foreground=p["fg_muted"], lmargin1=22, lmargin2=22, spacing3=6)
        self.tag_configure("mono", font=mono)
        self.tag_configure("code", font=mono, background=p["bg_sidebar_header"], lmargin1=30, lmargin2=30,
                           wrap="char")
        self.tag_configure("link", foreground=p["accent"], underline=True)
        self.tag_bind("link", "<Enter>", lambda _e: self.configure(cursor="hand2"))
        self.tag_bind("link", "<Leave>", lambda _e: self.configure(cursor="arrow"))
        self._links = 0

    def _link(self, text: str, action, *tags) -> None:
        self._links += 1
        name = f"link{self._links}"
        self.tag_bind(name, "<Button-1>", lambda _e: action())
        self.insert("end", text, ("link", name, *tags))

    def add(self, text: str, *tags) -> None:
        """Text that may contain `code`, **bold** and [links](https://...)."""
        at = 0
        for m in _MARKUP.finditer(text):
            self.insert("end", text[at:m.start()], tags)
            if m.group(1):
                self.insert("end", m.group(1), ("mono", *tags))
            elif m.group(2):
                self.insert("end", m.group(2), ("b", *tags))
            else:
                url = m.group(4)
                if url.startswith(("https://", "http://", "mailto:")):
                    self._link(m.group(3), lambda u=url: webbrowser.open(u), *tags)
                else:      # a page of the website, which does not exist here
                    self.insert("end", m.group(3), tags)
            at = m.end()
        self.insert("end", text[at:] + "\n", tags)

    def heading(self, text: str) -> None:
        self.insert("end", text + "\n", ("h",))

    def code(self, text: str) -> None:
        text = text.rstrip("\n")
        self.insert("end", text + "\n", ("code",))
        self._link("Copy", lambda: self._copy(text), "note")
        self.insert("end", "\n", ("note",))

    def _copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)

    def steps(self, steps) -> None:
        for n, step in enumerate(steps or [], 1):
            self.add(f"{n}.  {step['text']}", "step")
            if step.get("code"):
                self.code(step["code"])
            if step.get("note"):
                self.add(step["note"], "note")


class ProgramsDialog(tk.Toplevel):
    def __init__(self, parent, key: str = "", on_change=None):
        super().__init__(parent)
        self.title("Chemistry programs")
        self.geometry(f"{min(880, self.winfo_screenwidth() - 60)}x{min(720, self.winfo_screenheight() - 120)}")
        self.minsize(620, 460)
        self.on_change = on_change
        self.mode = ui_kit.current_mode(parent) if parent else "light"
        self.palette = app_theme.PALETTES[self.mode]
        self.configure(bg=self.palette["bg_main"])
        self.busy = ""                 # what is being done right now
        self.results = {}              # key -> TestResult
        self.key = tk.StringVar(value=key if key in qc.KEYS else qc.KEYS[0])
        self.system = tk.StringVar(value=qc.this_system())
        self._chosen_key = key in qc.KEYS

        page = ttk.Frame(self, padding=(18, 14))
        page.pack(fill=tk.BOTH, expand=True)
        ttk.Label(page, text="Chemistry programs", font=ui_kit.base_font(6, "bold")).pack(anchor="w")
        intro = ttk.Label(page, text="AutoChemy writes the inputs and reads the results. The calculation itself is done "
                                     "by one of these programs, which you install once.", justify="left")
        intro.pack(anchor="w", fill=tk.X, pady=(2, 10))
        intro.bind("<Configure>", lambda e: intro.configure(wraplength=max(200, e.width - 8)))
        tabs = ttk.Frame(page)
        tabs.pack(fill=tk.X)
        self.tabs = {}
        for name in qc.KEYS:
            self.tabs[name] = ttk.Radiobutton(tabs, value=name, variable=self.key, style="Tab.Toolbutton",
                                              command=self.show)
            self.tabs[name].pack(side=tk.LEFT, padx=(0, 6))
        self.top = ttk.Frame(page, padding=(0, 12, 0, 8))
        self.top.pack(fill=tk.X)
        bar = ttk.Frame(page)
        bar.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(bar, text="Guide for").pack(side=tk.LEFT, padx=(0, 8))
        self.system_buttons = {}
        for value, label in SYSTEMS:
            self.system_buttons[value] = ttk.Radiobutton(bar, text=label, value=value, variable=self.system,
                                                         style="Tab.Toolbutton", command=self.show_guide)
        self.text = GuideText(page, self.mode)
        self.text.pack(fill=tk.BOTH, expand=True)

        self.bind("<Escape>", lambda _e: self.destroy())
        if parent is not None:
            self.transient(parent.winfo_toplevel())
        if qc.STATE.ready:
            self.show()
        else:
            self.search()

    # ---- work outside the window's thread

    def _work(self, label: str, job, done) -> None:
        if self.busy:
            return
        self.busy = label
        self.show()
        box = {}

        def run():
            try:
                box["value"] = job()
            except Exception as exc:
                box["error"] = exc
        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def wait():
            if not self.winfo_exists():
                return
            if thread.is_alive():
                self.after(120, wait)
                return
            self.busy = ""
            done(box.get("value"), box.get("error"))
        self.after(120, wait)

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    def search(self) -> None:
        def done(_value, _error):
            if not self._chosen_key and not qc.STATE.found[self.key.get()]:
                self.key.set(next((k for k in qc.KEYS if qc.STATE.found[k]), self.key.get()))
            self.show()
            self._changed()
        self._work("Looking for the programs. This can take half a minute.", qc.STATE.refresh, done)

    def choose(self) -> None:
        key = self.key.get()
        start = qc.STATE.found[key].folder if qc.STATE.found[key] else os.path.expanduser("~")
        folder = filedialog.askdirectory(parent=self, mustexist=True, initialdir=start,
                                         title=f"Choose the {key} folder")
        if folder:
            self.set_place(folder)

    def set_place(self, folder: str) -> None:
        key = self.key.get()

        def done(_value, error):
            self.results.pop(key, None)
            self.show(str(error) if error else "")
            if not error:
                self._changed()
        self._work(f"Checking {folder}", lambda: qc.STATE.choose(key, folder), done)

    def forget(self) -> None:
        key = self.key.get()

        def done(_value, _error):
            self.results.pop(key, None)
            self.show()
            self._changed()
        self._work("Searching", lambda: qc.STATE.forget(key), done)

    def test(self) -> None:
        key = self.key.get()

        def done(result, error):
            self.results[key] = result or qc.TestResult(False, str(error), "")
            self.show()
        self._work(f"{key} is calculating a water molecule", lambda: qc.test_run(qc.STATE.found[key]), done)

    # ---- drawing

    def show(self, problem: str = "") -> None:
        for name, tab in self.tabs.items():
            state = "found" if qc.STATE.found[name] else "not found" if qc.STATE.ready else "searching"
            tab.configure(text=f"{name}: {state}")
        for child in self.top.winfo_children():
            child.destroy()
        key = self.key.get()
        found = qc.STATE.found[key]
        colours = ui_kit.SEMANTIC[self.mode]

        def line(text, colour="", bold=False):
            label = ttk.Label(self.top, text=text, justify="left", font=ui_kit.base_font(0, "bold" if bold else "normal"))
            if colour:
                label.configure(foreground=colours[colour])
            label.pack(anchor="w", fill=tk.X, pady=1)
            label.bind("<Configure>", lambda e: label.configure(wraplength=max(200, e.width - 8)))
            return label

        blocked = qc.not_allowed(found) if found else ""
        if blocked:
            line(f"{found.version or key} was found, but you may not run it", "warn", True)
            line(f"{found.folder}  ({found.source})")
            line(blocked)
        elif found:
            line(f"{found.version or key} is ready to use" if not self._failed(key) else
                 f"{key} was found, but the test failed", "bad" if self._failed(key) else "ok", True)
            line(f"{found.folder}  ({found.source})")
        elif qc.STATE.ready:
            line(f"{key} was not found on this computer", "warn", True)
            line("If you have it, choose its folder. If not, the guide below shows how to get it.")
        if qc.STATE.trouble[key]:
            line(qc.STATE.trouble[key], "bad")
        if problem:
            line(problem, "bad")
        result = self.results.get(key)
        if result and not blocked:
            line(result.text, "ok" if result.ok else "bad")
        if self.busy:
            line(self.busy + " ...", "info")

        row = ttk.Frame(self.top)
        row.pack(fill=tk.X, pady=(8, 0))

        def button(text, command, style=""):
            b = ttk.Button(row, text=text, command=command, **({"style": style} if style else {}))
            b.pack(side=tk.LEFT, padx=(0, 8))
            if self.busy:
                b.state(["disabled"])
        if found:
            if not blocked:
                button("Run a test calculation", self.test, "Accent.TButton")
            button("Choose another folder...", self.choose)
            if found.source == qc.SAVED:
                button("Find it automatically", self.forget)
            if result and not result.ok and os.path.isdir(result.folder):
                button("Open the test files", lambda: ui_kit.open_path_in_os(result.folder))
        else:
            button(f"Choose the {key} folder...", self.choose, "Accent.TButton")
            button("Search again", self.search)
        self.show_guide()

    def _failed(self, key: str) -> bool:
        return key in self.results and not self.results[key].ok

    def show_guide(self) -> None:
        key = self.key.get()
        guide, found, text = qc.guide(key), qc.STATE.found[key], self.text
        places = {p["id"]: p["steps"] for p in guide.get("install", [])}
        for value, button in self.system_buttons.items():
            button.pack_forget()
            if value in places or value == qc.this_system():
                button.pack(side=tk.LEFT, padx=(0, 4))
        system = self.system.get()
        text.configure(state="normal")
        text.delete("1.0", "end")
        if found and system == qc.this_system():
            text.heading("Start it yourself in a terminal")
            text.add("These lines are for the installation above.", "p")
            text.code(qc.setup_lines(found) + "\n" + qc.run_line(found))
        if not guide:
            text.add("The installation guide file is missing from this copy of AutoChemy.", "p")
        else:
            text.heading("Who may use it")
            text.add(guide["price"], "p")
            text.add(guide["systems"], "p")
            text.heading("Get it")
            text.steps(guide["download"])
            text.heading("Install it on " + {"mac": "a Mac", "linux": "Linux", "windows": "Windows",
                                             "cluster": "a cluster"}[system])
            if system in places:
                text.steps(places[system])
            else:
                text.add(f"{key} has no version for this system. " + guide["systems"], "p")
            text.heading("Set it up in AutoChemy")
            text.steps([
                {"text": "Press **Search again**. AutoChemy looks in your settings and in the usual folders."},
                {"text": f"If {key} is not found, press **Choose the {key} folder** and pick the folder you installed "
                         "it in. AutoChemy remembers it."},
                {"text": "Press **Run a test calculation**. It calculates one water molecule and tells you if the "
                         "program works."}])
            if guide.get("problems"):
                text.heading("If something goes wrong")
                for item in guide["problems"]:
                    text.add(f"**{item['see']}**", "step")
                    text.add(item["fix"], "note")
            text.heading("Where this comes from")
            for item in guide.get("sources", []):
                text.add(f"[{item['name']}]({item['url']})", "step")
            text.add(f"Compared with these pages on {guide.get('checked', '')}.", "note")
        text.configure(state="disabled")
        text.yview_moveto(0)


def open_programs(parent, key: str = "", on_change=None) -> ProgramsDialog:
    """Open the window, or bring the open one to the front."""
    root = parent.winfo_toplevel()
    old = getattr(root._root(), "_ac_programs", None)
    if old is not None and old.winfo_exists():
        if key in qc.KEYS:
            old.key.set(key)
            old.show()
        old.on_change = on_change or old.on_change
        old.lift()
        old.focus_set()
        return old
    dialog = ProgramsDialog(parent, key, on_change)
    root._root()._ac_programs = dialog
    return dialog
