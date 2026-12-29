"""Built-in molecule library for the Molecule Editor.

The molecules live in ``data/molecule_library.jsonl``, one JSON record per line, made by the
scripts in ``tools/molecule_library``. ``load()`` reads them once. ``LibraryPanel`` is the tab in
which the user searches and picks one.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import difflib
from functools import cached_property
import json
import os
import re
import tkinter as tk
from tkinter import ttk
from typing import Callable, Dict, List, Optional, Sequence, Tuple

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "molecule_library.jsonl")
ALL_CATEGORIES = "All categories"
ALL_LEVELS = "All levels"
CATEGORIES = ("Simple molecules", "Ions", "Organic molecules", "Rings", "Coordination compounds", "Organometallics",
              "Ligands", "Biomolecules", "Medicines", "Reactive intermediates", "Crystal structures")
LEVELS = {"10": "Class 10", "11": "Class 11", "12": "Class 12", "BSc": "BSc", "MSc": "MSc"}

_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_SUP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")
_PLAIN = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "01234567890123456789+-")
# Spellings that differ between textbooks and the names used here
_SPELLING = (("sulph", "sulf"), ("aluminum", "aluminium"), ("cesium", "caesium"), ("heme", "haem"),
             ("hemoglobin", "haemoglobin"), ("α", "alpha"), ("β", "beta"), ("δ", "delta"), ("λ", "lambda"))
# "class 12", "12th", "bsc" or "m.sc." in the search box work like the level filter
_LEVEL_WORDS = re.compile(r"\b(?:class\s*(1[012])(?:th)?|(1[012])th(?:\s+class)?|(b|m)\.?\s?sc\b\.?)")
_FILLER = {"class", "and", "of", "the", "with", "in", "for", "molecule", "molecules", "structure", "structures", "formula"}
# So that "cobalt" or "ferrate" finds complexes whose name is a formula
_METALS = {"Ti": "titanium", "V": "vanadium vanadate", "Cr": "chromium chromate", "Mn": "manganese manganate",
           "Fe": "iron ferrate", "Co": "cobalt cobaltate", "Ni": "nickel nickelate", "Cu": "copper cuprate",
           "Zn": "zinc zincate", "Mo": "molybdenum molybdate", "W": "tungsten", "Ru": "ruthenium", "Rh": "rhodium",
           "Pd": "palladium palladate", "Ag": "silver argentate", "Cd": "cadmium cadmate", "Re": "rhenium rhenate",
           "Os": "osmium", "Ir": "iridium iridate", "Pt": "platinum platinate", "Au": "gold aurate",
           "Hg": "mercury mercurate", "Mg": "magnesium", "Al": "aluminium aluminate", "Be": "beryllium", "Pb": "lead",
           "Zr": "zirconium", "U": "uranium", "Sn": "tin", "Tc": "technetium"}


@dataclass(frozen=True)
class Molecule:
    name: str
    category: str
    level: str
    formula: str
    charge: int
    unpaired: int
    group: str
    shape: str
    note: str
    method: str
    checked: str
    aliases: str
    atoms: Tuple[Tuple[str, float, float, float], ...]
    bonds: Tuple[Tuple[int, int, int], ...]

    @cached_property
    def search_text(self) -> str:
        metals = " ".join(_METALS[s] for s in dict.fromkeys(a[0] for a in self.atoms) if s in _METALS)
        return search_key(" ".join((self.name, self.aliases, self.formula, self.category, self.shape, self.note, metals)))

    @cached_property
    def names(self) -> List[str]:
        """Name, other names and formula, as search keys."""
        return [search_key(n).strip() for n in (self.name, *self.aliases.split(";"), self.formula) if n.strip()]

    @cached_property
    def squeezed(self) -> str:
        """The names without spaces, brackets and hyphens: "co nh3 6" finds [Co(NH3)6]3+."""
        return "|".join(squeeze(n) for n in self.names)

    @property
    def multiplicity(self) -> int:
        return self.unpaired + 1

    @property
    def is_crystal(self) -> bool:
        return self.category.startswith("Crystal")

    @property
    def title(self) -> str:
        """Name with real subscripts and superscripts if it is a complex formula."""
        return pretty_formula(self.name) if self.category.startswith(("Coord", "Organomet")) else self.name

    @property
    def formula_text(self) -> str:
        if not self.formula:
            return ""
        return pretty_formula(self.formula) + charge_text(self.charge)

    @property
    def group_text(self) -> str:
        """Point group with subscripts as far as Unicode has them, such as D₅h."""
        return self.group.translate(_SUB)


def charge_text(charge: int) -> str:
    if not charge:
        return ""
    size = "" if abs(charge) == 1 else str(abs(charge))
    return (size + ("+" if charge > 0 else "-")).translate(_SUP)


def pretty_formula(text: str) -> str:
    text = re.sub(r"\](\d*[+-])(?=$|\s)", lambda m: "]" + m.group(1).translate(_SUP), text)
    return re.sub(r"(?<=[A-Za-z)\]])\d+", lambda m: m.group(0).translate(_SUB), text)


def search_key(text: str) -> str:
    text = text.translate(_PLAIN).lower()
    for old, new in _SPELLING:
        text = text.replace(old, new)
    return text


def squeeze(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key)


def split_query(query: str) -> Tuple[str, str]:
    """(search text, level key), so that "class 12 ligands" gives ("ligands", "12")."""
    query = search_key(query)
    level = ""
    found = _LEVEL_WORDS.search(query)
    if found:
        school, ordinal, degree = found.groups()
        level = school or ordinal or {"b": "BSc", "m": "MSc"}[degree]
        query = query[:found.start()] + " " + query[found.end():]
    return " ".join(query.split()), level


_cache: Optional[List[Molecule]] = None


def load(path: str = DATA_FILE) -> List[Molecule]:
    """All molecules, in display order."""
    global _cache
    if _cache is not None and path == DATA_FILE:
        return _cache
    out = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            r = json.loads(line)
            symbols, xyz = r["symbols"].split(), r["xyz"]
            atoms = tuple((s, *xyz[3 * i:3 * i + 3]) for i, s in enumerate(symbols))
            bonds = tuple(tuple(r["bonds"][k:k + 3]) for k in range(0, len(r["bonds"]), 3))
            out.append(Molecule(r["name"], r["category"], r["level"], r.get("formula", ""), r["charge"], r["unpaired"],
                                r.get("group", ""), r.get("shape", ""), r.get("note", ""), r["method"], r.get("checked", ""),
                                r.get("aliases", ""), atoms, bonds))
    if path == DATA_FILE:
        _cache = out
    return out


def _has(word: str, mol: Molecule) -> bool:
    if len(word) < 3:  # "co" or "en" would be part of nearly every text
        return bool(re.search(rf"\b{re.escape(word)}\b", mol.search_text)
                    or any(re.search(r"\b" + re.escape(word), name) for name in mol.names))
    # "alcohols" also means "alcohol"
    return word in mol.search_text or (len(word) > 4 and word.endswith("s") and word[:-1] in mol.search_text)


def find(molecules: Sequence[Molecule], query: str = "", category: str = "", level: str = "") -> List[Molecule]:
    """Molecules that contain every word of the query. Names that start with it come first."""
    query, asked_level = split_query(query)
    level = level or asked_level
    words = [w for w in query.split() if w not in _FILLER]
    query = " ".join(words)
    tight = squeeze(query)
    hits = []
    for mol in molecules:
        if category and not mol.category.startswith(category + " /"):
            continue
        if level and mol.level != level:
            continue
        rank = 0
        if words:
            joined = len(tight) > 2 and tight in mol.squeezed
            if not joined and not all(_has(w, mol) for w in words):
                continue
            name = mol.names[0]
            rank = (0 if query in mol.names else 1 if any(n.startswith(query) for n in mol.names)
                    else 2 if re.search(r"\b" + re.escape(query), name) else 3 if query in name or joined else 4)
        hits.append((rank, list(LEVELS).index(mol.level), mol))
    if words:
        hits.sort(key=lambda h: h[:2])
    return [hit[-1] for hit in hits]


def correct(molecules: Sequence[Molecule], query: str) -> str:
    """The query with misspelt words replaced by known ones, or "" if nothing comes close."""
    query, _level = split_query(query)
    known: Dict[str, int] = {}
    for mol in molecules:  # words from names count more than words from notes, and school molecules more than rare ones
        rank = list(LEVELS).index(mol.level)
        for word in re.findall(r"[a-z]{4,}", " ".join(mol.names)):
            known[word] = min(known.get(word, 99), rank)
        for word in re.findall(r"[a-z]{4,}", mol.search_text):
            known.setdefault(word, 10)
    out = []
    for word in query.split():
        if len(word) > 3 and word not in _FILLER and not any(word in k for k in known):
            close = difflib.get_close_matches(word, known, 5, 0.8)
            if not close:
                return ""
            word = max(close, key=lambda k: difflib.SequenceMatcher(None, k, word).ratio() - 0.02 * known[k])
        out.append(word)
    fixed = " ".join(out)
    return fixed if fixed != query and find(molecules, fixed) else ""


class LibraryPanel(ttk.Frame):
    """Search box, filters, the list, and a card about the chosen molecule."""

    def __init__(self, parent, on_open: Callable[[Molecule], None],
                 is_shown: Callable[[Molecule], bool]):
        super().__init__(parent, padding=6)
        self.on_open = on_open
        self.is_shown = is_shown
        self._rows: Dict[str, Molecule] = {}
        self._job = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        search = ttk.Frame(self)
        search.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="Search:").grid(row=0, column=0, padx=(0, 6))
        self.v_query = tk.StringVar()
        self.entry = ttk.Entry(search, textvariable=self.v_query, width=12)
        self.entry.grid(row=0, column=1, sticky="ew")
        ttk.Button(search, text="Clear", width=6, command=self._clear).grid(row=0, column=2, padx=(6, 0))
        self.v_query.trace_add("write", lambda *_a: self._schedule())
        self.entry.bind("<Return>", self._open_first)
        self.entry.bind("<Down>", self._focus_list)
        self.entry.bind("<Escape>", lambda _e: self._clear())

        filters = ttk.Frame(self)
        filters.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        filters.columnconfigure(0, weight=1)
        self.v_category = tk.StringVar(value=ALL_CATEGORIES)
        self.cb_category = ttk.Combobox(filters, textvariable=self.v_category, state="readonly", width=16)
        self.cb_category.grid(row=0, column=0, sticky="ew")
        self.v_level = tk.StringVar(value=ALL_LEVELS)
        self.cb_level = ttk.Combobox(filters, textvariable=self.v_level, state="readonly", width=10,
                                     values=[ALL_LEVELS, *LEVELS.values()])
        self.cb_level.grid(row=0, column=1, padx=(6, 0))
        for box in (self.cb_category, self.cb_level):
            box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        area = ttk.Frame(self)
        area.grid(row=2, column=0, sticky="nsew")
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(area, columns=("formula",), show="tree headings", height=6, selectmode="browse")
        self.tree.heading("#0", text="Molecule", anchor="w")
        self.tree.heading("formula", text="Formula", anchor="w")
        self.tree.column("#0", width=170, minwidth=120, stretch=True)
        self.tree.column("formula", width=90, minwidth=60, stretch=False)
        bar = ttk.Scrollbar(area, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        # A click on the row that is already selected brings the molecule back after an edit.
        for event in ("<<TreeviewSelect>>", "<ButtonRelease-1>", "<Return>"):
            self.tree.bind(event, self._on_select)

        card = ttk.Frame(self)
        card.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        card.columnconfigure(0, weight=1)
        self.v_title = tk.StringVar(value="Pick a molecule to see it in 3D.")
        self.v_facts = tk.StringVar()
        self.v_note = tk.StringVar()
        self.v_source = tk.StringVar()
        self._labels = [
            ttk.Label(card, textvariable=self.v_title, font=("TkDefaultFont", 11, "bold"), justify="left"),
            ttk.Label(card, textvariable=self.v_facts, justify="left"),
            ttk.Label(card, textvariable=self.v_note, justify="left"),
            ttk.Label(card, textvariable=self.v_source, justify="left"),
        ]
        for row, label in enumerate(self._labels):
            label.grid(row=row, column=0, sticky="ew")
        card.bind("<Configure>", self._wrap_card)
        # The file is read when the tab is first shown, so the application starts as fast as before.
        self.bind("<Map>", self._first_show)

    # ---- list -------------------------------------------------------------

    def _first_show(self, _event=None):
        if hasattr(self, "molecules"):
            return
        self.unbind("<Map>")
        try:
            self.molecules = load()
        except (OSError, ValueError, KeyError) as exc:
            self.molecules = []
            self.v_title.set("The molecule library could not be read.")
            self.v_facts.set(str(exc))
            return
        self.cb_category.configure(values=[ALL_CATEGORIES, *CATEGORIES])
        self.v_facts.set(f"{len(self.molecules)} molecules. Search by name, formula, metal, shape or class, "
                         "such as benzene, H2SO4, cobalt or class 12 ligands.")
        self.refresh()

    def open_search(self, category: str = ""):
        """Show the whole library, or one category, with the cursor in the search box."""
        self._first_show()
        self._clear()
        if category:
            self.v_category.set(category)
            self.refresh()
            for top in self.tree.get_children():
                self.tree.item(top, open=True)

    def _schedule(self):
        if self._job is not None:
            self.after_cancel(self._job)
        self._job = self.after(150, self.refresh)

    def _clear(self):
        self.v_query.set("")
        self.v_category.set(ALL_CATEGORIES)
        self.v_level.set(ALL_LEVELS)
        self.refresh()
        self.entry.focus_set()

    def refresh(self):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        if not hasattr(self, "molecules"):
            return
        query = self.v_query.get()
        category = "" if self.v_category.get() == ALL_CATEGORIES else self.v_category.get()
        level = next((k for k, v in LEVELS.items() if v == self.v_level.get()), "")
        hits = find(self.molecules, query, category, level)
        heading = f"Molecule ({len(hits)} found)" if query.strip() else "Molecule"
        if not hits and query.strip():
            fixed = correct(self.molecules, query)
            if fixed:
                hits = find(self.molecules, fixed, category, level or split_query(query)[1])
                heading = f"Similar: {fixed} ({len(hits)} found)" if hits else heading
        self.tree.heading("#0", text=heading)
        self.tree.delete(*self.tree.get_children())
        self._rows.clear()
        if query.strip():
            for mol in hits:  # best match first, without groups
                self._add("", mol)
        else:
            folders: Dict[str, str] = {}
            totals = Counter(m.category for m in hits)
            for mol in hits:
                if mol.category not in folders:
                    top, sub = mol.category.split(" / ", 1)
                    if not category and top not in folders:
                        size = sum(n for c, n in totals.items() if c.startswith(top + " /"))
                        folders[top] = self.tree.insert("", "end", text=f"{top} ({size})")
                    folders[mol.category] = self.tree.insert(
                        folders.get(top, ""), "end", text=f"{sub} ({totals[mol.category]})", open=len(hits) <= 40)
                self._add(folders[mol.category], mol)
        if not hits:
            self.tree.insert("", "end", text="Nothing found. Try another word or filter.")

    def _add(self, parent: str, mol: Molecule):
        row = self.tree.insert(parent, "end", text=mol.title, values=(mol.formula_text,))
        self._rows[row] = mol

    # ---- picking ----------------------------------------------------------

    def _on_select(self, _event=None):
        chosen = self.tree.selection()
        mol = self._rows.get(chosen[0]) if chosen else None
        if mol is None or self.is_shown(mol):
            return
        self.show(mol)
        self.on_open(mol)

    def _first_row(self) -> str:
        return next(iter(self._rows), "")

    def _open_first(self, _event=None):
        self.refresh()
        row = self._first_row()
        if row and self.v_query.get().strip():
            self.tree.selection_set(row)
            self.tree.focus(row)
            self.tree.see(row)
        return "break"

    def _focus_list(self, _event=None):
        rows = self.tree.get_children()
        if rows:
            self.tree.focus_set()
            self.tree.focus(rows[0])
            self.tree.selection_set(rows[0])
        return "break"

    def forget_current(self):
        """The editor shows something else now."""
        self.tree.selection_remove(*self.tree.selection())

    def show(self, mol: Molecule):
        self.v_title.set(mol.title)
        facts = [mol.formula_text] if mol.formula_text not in ("", mol.title) else []
        if mol.shape:
            facts.append(mol.shape)
        if not mol.is_crystal:
            facts.append(f"Charge {mol.charge:+d}" if mol.charge else "Neutral")
            facts.append("No unpaired electrons" if not mol.unpaired else
                         f"{mol.unpaired} unpaired electron{'s' if mol.unpaired > 1 else ''}")
            facts.append(f"Multiplicity {mol.multiplicity}")
            if mol.group:
                facts.append(f"Point group {mol.group_text}")
        facts.append(LEVELS.get(mol.level, mol.level))
        self.v_facts.set("  ·  ".join(facts))
        self.v_note.set(mol.note)
        self.v_source.set("Geometry: " + mol.method + "." + (f" {mol.checked}" if mol.checked else ""))

    def _wrap_card(self, event):
        for label in self._labels:
            label.configure(wraplength=max(120, event.width - 6))
