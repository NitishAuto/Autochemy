"""Draws symmetry elements in the 3D viewer, and the bar in which the user picks them."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

from modules.app_shell import Tooltip
from modules.symmetry_elements import Element, Symmetry, find_elements, pretty

AXIS_COLORS = {0: "#2563eb", 2: "#0d9488", 3: "#8b5cf6", 4: "#2563eb", 5: "#db2777", 6: "#ea580c"}
PLANE_COLORS = {"σh": "#3b82f6", "σv": "#f59e0b", "σd": "#10b981", "σ": "#f59e0b"}
IMPROPER_COLOR = "#b45309"
CENTER_COLOR = "#dc2626"
_CIRCLE = [(math.cos(2 * math.pi * k / 72), math.sin(2 * math.pi * k / 72)) for k in range(72)]
_NAMES = {"σh": "Horizontal mirror plane, at right angles to the main axis",
          "σv": "Vertical mirror plane, contains the main axis",
          "σd": "Diagonal mirror plane, contains the main axis and lies between two C₂ axes or two σᵥ planes",
          "σ": "Mirror plane", "i": "Inversion centre", "C∞": "Rotation axis: turn by any angle"}


def color(element: Element) -> str:
    if element.kind == "m":
        return PLANE_COLORS.get(element.label, "#f59e0b")
    if element.kind == "i":
        return CENTER_COLOR
    return IMPROPER_COLOR if element.kind == "S" else AXIS_COLORS.get(element.order, "#64748b")


def explain(label: str) -> str:
    if label in _NAMES:
        return _NAMES[label]
    angle = f"{360 / int(label[1:]):.4g}°"
    if label.startswith("S"):
        return f"Improper axis: turn by {angle}, then reflect"
    return f"Rotation axis: turn by {angle}"


def _rgb(text: str) -> Tuple[int, int, int]:
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def _across(normal: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    u = np.cross(normal, [1.0, 0, 0] if abs(normal[0]) < 0.8 else [0, 1.0, 0])
    u /= np.linalg.norm(u)
    return u, np.cross(normal, u)


class SymmetryOverlay:
    """Paints elements over the rendered molecule. The viewer calls ``paint`` and then ``label``."""

    AXIS, PLANE = 1.16, 1.08  # length and radius, in units of the molecule's own radius

    def __init__(self):
        self.elements: List[Element] = []
        self.center = (0.0, 0.0, 0.0)
        self._texts: List[Tuple[float, float, str, str]] = []

    def paint(self, image: Image.Image, viewer, atoms: Sequence[Sequence[float]], bond_radius: float) -> Image.Image:
        self._texts = []
        if not self.elements:
            return image
        w, h = image.size
        scale = viewer.project_scale
        middle = (np.array(self.center) - viewer._center) / viewer.extent

        def screen(p):
            x, y, z = viewer._project(middle + p)
            return w * 0.5 + x * scale, h * 0.5 - y * scale, z * scale
        balls = np.array([a[:4] for a in atoms], float)
        # Small spheres along the bonds hide what lies behind them
        beads = [balls[i, :3] + (balls[j, :3] - balls[i, :3]) * t for i, j in viewer.bonds for t in np.linspace(0.1, 0.9, 9)]
        solid = np.vstack([balls, np.c_[np.array(beads), np.full(len(beads), bond_radius)]]) if beads else balls
        for e in self.elements:
            if e.kind == "m":
                self._plane(image, e, screen, balls, viewer.bonds, bond_radius)
        for e in self.elements:
            if e.kind in "CS":
                self._axis(image, e, screen, solid)
        for e in self.elements:
            if e.kind == "i":
                x, y, _z = screen(np.zeros(3))
                self._marker(image, x, y, 7, 0, _rgb(CENTER_COLOR), False)
                self._texts.append((x + 15, y - 12, "i", CENTER_COLOR))
        return image

    def label(self, canvas: tk.Canvas) -> None:
        placed: List[Tuple[float, float]] = []
        halo = str(canvas["bg"])
        w, h = canvas.winfo_width(), canvas.winfo_height()
        for x, y, text, tint in self._texts:
            x, y = min(max(x, 14), w - 14), min(max(y, 12), h - 12)
            while any(abs(x - a) < 20 and abs(y - b) < 14 for a, b in placed):
                y += 15
            placed.append((x, y))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                canvas.create_text(x + dx, y + dy, text=text, fill=halo, font=("TkDefaultFont", 12, "bold"))
            canvas.create_text(x, y, text=text, fill=tint, font=("TkDefaultFont", 12, "bold"))

    # ---- one element each -------------------------------------------------

    def _plane(self, image, e, screen, balls, bonds, bond_radius):
        normal = np.array(e.direction)
        u, v = _across(normal)
        rim = [screen(self.PLANE * (a * u + b * v)) for a, b in _CIRCLE]
        o = np.array(screen(np.zeros(3)))
        n = np.array(screen(normal)) - o
        n[1] = -n[1]
        n /= np.linalg.norm(n)
        if n[2] < 0:
            n = -n
        x0, x1 = min(p[0] for p in rim) - 3, max(p[0] for p in rim) + 3
        y0, y1 = min(p[1] for p in rim) - 3, max(p[1] for p in rim) + 3
        x0, y0 = max(0, int(x0)), max(0, int(y0))
        x1, y1 = min(image.size[0], int(x1) + 1), min(image.size[1], int(y1) + 1)
        if x1 <= x0 or y1 <= y0:
            return
        fine = 2 if (x1 - x0) * (y1 - y0) < 700000 else 1
        mask = Image.new("L", ((x1 - x0) * fine, (y1 - y0) * fine), 0)
        draw = ImageDraw.Draw(mask)
        ring = [((p[0] - x0) * fine, (p[1] - y0) * fine) for p in rim]
        draw.polygon(ring, fill=62)
        draw.line(ring + ring[:1], fill=210, width=2 * fine)

        # Atoms and bonds on the viewer's side of the plane stay clear
        def side(p):
            return n[0] * (p[0] - o[0]) - n[1] * (p[1] - o[1]) + n[2] * (p[2] - o[2])
        depth = [side(b) for b in balls]
        for i, j in bonds:
            a, b, da, db = balls[i], balls[j], depth[i], depth[j]
            if max(da, db) < 2:
                continue
            if min(da, db) < 0:
                cut = a + (b - a) * (da / (da - db))
                a, b = (a, cut) if da > db else (cut, b)
            if min(da, db) > 2 or max(da, db) > 2 and min(da, db) < 2:
                draw.line([((q[0] - x0) * fine, (q[1] - y0) * fine) for q in (a, b)], fill=0,
                          width=max(1, round(2 * bond_radius * fine)))
        for (x, y, _z, r), d in zip(balls, depth):
            if d > 0.5 * r:
                x, y, r = (x - x0) * fine, (y - y0) * fine, r * fine
                draw.ellipse((x - r, y - r, x + r, y + r), fill=0)
        if fine > 1:
            mask = mask.resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR)
        tint = _rgb(color(e))
        image.paste(tint, (x0, y0, x1, y1), mask)
        top = min(rim, key=lambda p: p[1])
        self._texts.append((top[0], top[1] - 10, pretty(e.label), color(e)))

    def _axis(self, image, e, screen, solid):
        reach = self.AXIS + (0.12 if e.kind == "S" else 0.0)
        d = np.array(e.direction)
        a, b = np.array(screen(-reach * d)), np.array(screen(reach * d))
        points = a + (b - a) * np.linspace(0, 1, 241)[:, None]
        gap = (points[:, None, 0] - solid[None, :, 0]) ** 2 + (points[:, None, 1] - solid[None, :, 1]) ** 2
        room = solid[None, :, 3] ** 2 - gap
        front = solid[None, :, 2] + np.sqrt(np.maximum(room, 0))
        hidden = ((room > 0) & (front > points[:, None, 2] + 0.5)).any(1)
        tint, dashed = _rgb(color(e)), e.kind == "S"
        fine = 2 if image.size[0] * image.size[1] < 700000 else 1
        x0, y0 = int(min(a[0], b[0])) - 12, int(min(a[1], b[1])) - 12
        size = int(abs(a[0] - b[0])) + 26, int(abs(a[1] - b[1])) + 26
        mask = Image.new("L", (size[0] * fine, size[1] * fine), 0)
        draw = ImageDraw.Draw(mask)
        for k in range(len(points) - 1):
            if dashed and k // 6 % 2:
                continue
            p, q = points[k], points[k + 1]
            strength = 70 if hidden[k] or hidden[k + 1] else 255
            draw.line([(p[0] - x0) * fine, (p[1] - y0) * fine, (q[0] - x0) * fine, (q[1] - y0) * fine],
                      fill=strength, width=3 * fine)
        if fine > 1:
            mask = mask.resize(size, Image.Resampling.BILINEAR)
        image.paste(tint, (x0, y0), mask)
        for end in (a, b):
            self._marker(image, end[0], end[1], 7, e.order, tint, dashed)
        tip = a if a[1] < b[1] else b
        away = (tip - (a + b) / 2)[:2]
        away = away / (np.linalg.norm(away) or 1.0)
        if np.linalg.norm((a - b)[:2]) < 12:
            away = np.array([1.0, -1.0])
        self._texts.append((tip[0] + 17 * away[0], tip[1] + 17 * away[1], pretty(e.label), color(e)))

    @staticmethod
    def _marker(image, x, y, r, sides, tint, hollow):
        """The usual sign at the end of an axis: a lens for C2, a triangle for C3, a square for C4."""
        size = 4 * (2 * r + 4)
        mask = Image.new("L", (size, size), 0)
        draw = ImageDraw.Draw(mask)
        c, r4 = size / 2, 4 * r
        if sides == 2:
            draw.ellipse((c - 0.55 * r4, c - r4, c + 0.55 * r4, c + r4), fill=255)
        elif 3 <= sides <= 8:
            turn = -math.pi / 2 + (math.pi / sides if sides % 2 == 0 else 0)
            draw.polygon([(c + r4 * math.cos(turn + 2 * math.pi * k / sides), c + r4 * math.sin(turn + 2 * math.pi * k / sides))
                          for k in range(sides)], fill=255)
        else:
            draw.ellipse((c - 0.8 * r4, c - 0.8 * r4, c + 0.8 * r4, c + 0.8 * r4), fill=255)
        if hollow:
            draw.ellipse((c - 0.4 * r4, c - 0.4 * r4, c + 0.4 * r4, c + 0.4 * r4), fill=0)
        mask = mask.resize((size // 4, size // 4), Image.Resampling.LANCZOS)
        image.paste(tint, (round(x - size / 8), round(y - size / 8)), mask)


class SymmetryBar(ttk.Frame):
    """Point group, one switch for each kind of element, and a stepper that shows them one by one."""

    def __init__(self, parent, viewer):
        super().__init__(parent, padding=(2, 4, 2, 0))
        self.viewer = viewer
        self.overlay = SymmetryOverlay()
        self.symmetry: Optional[Symmetry] = None
        self._switches: Dict[str, tk.BooleanVar] = {}
        self._row: Optional[ttk.Frame] = None
        self._single = -1  # -1 shows all chosen elements together
        self.v_step = tk.StringVar(value="All")

    def show(self, symmetry: Symmetry, note: str = "") -> None:
        """Offer these elements. What was switched on stays on if the new molecule has it."""
        old = self.symmetry
        self.symmetry = symmetry
        sizes = [(k, len(v)) for k, v in symmetry.groups().items()]
        same = (old is not None and self._row is not None and old.point_group == symmetry.point_group
                and [(k, len(v)) for k, v in old.groups().items()] == sizes)
        if not same:
            self._single = -1
            self._build(sizes, note)
        self._apply()

    def hide(self) -> None:
        """Take the elements off the molecule, for example while atoms are being dragged."""
        self.viewer.overlay = None

    def _build(self, sizes: List[Tuple[str, int]], note: str) -> None:
        if self._row is not None:
            self._row.destroy()
        row = self._row = ttk.Frame(self)
        row.pack(fill="x")
        group = self.symmetry.point_group
        ttk.Label(row, text=group + (f" {note}" if note else ""), font=("TkDefaultFont", 11, "bold")).pack(side="left", padx=(2, 8))
        self._switches = {}
        if not sizes:
            ttk.Label(row, text="No symmetry elements.").pack(side="left")
            return
        for k, (label, count) in enumerate(sizes):
            on = self._switches[label] = tk.BooleanVar(value=k == 0)
            endless = group.endswith(("∞h", "∞v")) and label in ("C2", "σv")
            text = pretty(label) + (" ×∞" if endless else f" ×{count}" if count > 1 else "")
            button = ttk.Checkbutton(row, text=text, variable=on, style="Toolbutton", command=self._chosen)
            button.pack(side="left", padx=1)
            Tooltip(button, explain(label) + (". There are endless ones, and one is shown" if endless else ""))
        ttk.Separator(row, orient="vertical").pack(side="left", fill="y", padx=6, pady=2)
        back = ttk.Button(row, text="◀", width=2, command=lambda: self._step(-1))
        back.pack(side="left", padx=1)
        ttk.Label(row, textvariable=self.v_step, width=7, anchor="center").pack(side="left")
        ahead = ttk.Button(row, text="▶", width=2, command=lambda: self._step(1))
        ahead.pack(side="left", padx=1)
        for button in (back, ahead):
            Tooltip(button, "Show the chosen elements one by one")
        look = ttk.Button(row, text="Look along", command=self.look_along)
        look.pack(side="left", padx=(6, 1))
        Tooltip(look, "Turn the molecule so that you look straight along the axis or at the plane")

    def chosen(self) -> List[Element]:
        if self.symmetry is None:
            return []
        return [e for e in self.symmetry.elements if self._switches.get(e.label) and self._switches[e.label].get()]

    def _chosen(self):
        self._single = -1
        self._apply()

    def _step(self, by: int):
        count = len(self.chosen())
        if count:
            self._single = (self._single + 1 + by) % (count + 1) - 1
            self._apply()

    def _apply(self):
        chosen = self.chosen()
        self.v_step.set("All" if self._single < 0 or not chosen else f"{self._single + 1} of {len(chosen)}")
        if self._single >= 0:
            chosen = chosen[self._single:self._single + 1]
        self.overlay.elements = chosen
        self.overlay.center = self.symmetry.center
        self.viewer.overlay = self.overlay if chosen else None
        self.viewer.request_draw(force=True)

    def look_along(self):
        shown = [e for e in self.overlay.elements if e.kind != "i"]
        if shown:
            x, y, z = shown[0].direction
            self.viewer.view["yaw"] = math.atan2(-x, z)
            self.viewer.view["pitch"] = math.atan2(y, math.hypot(x, z))
            self.viewer.request_draw(force=True)


METALS = set("Li Be Na Mg Al K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Y Zr Nb Mo Tc Ru Rh Pd Ag Cd Hf Ta W Re Os Ir Pt Au Hg "
             "Tl Pb Bi La Ce Nd Sm Eu Gd Tb Dy Er Yb Lu Th U".split())


def analyse(atoms, tol: float, skip_hydrogen: Optional[bool] = None) -> Tuple[Symmetry, bool]:
    """(symmetry, True if hydrogens were left out).

    The hydrogens of NH3 and H2O ligands turn freely, so textbooks leave them out. By default this
    happens for a metal complex that becomes more symmetric without them.
    """
    symbols = [str(a[0]).capitalize() for a in atoms]
    xyz = np.array([a[1:4] for a in atoms], float).reshape(-1, 3)
    full = None if skip_hydrogen else find_elements(symbols, xyz, tol)
    if skip_hydrogen is None and not METALS & set(symbols) or skip_hydrogen is False:
        return full, False
    heavy = [k for k, s in enumerate(symbols) if s != "H"]
    if not heavy or len(heavy) == len(symbols):
        return full or find_elements(symbols, xyz, tol), False
    bare = find_elements([symbols[k] for k in heavy], xyz[heavy], tol)
    if skip_hydrogen or len(bare.elements) > len(full.elements):
        return bare, True
    return full, False
