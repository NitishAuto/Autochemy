"""
Checks the PES Plot module: missing energies, Fit, labels, the energy axis, placed pictures.
No window appears on the screen.
Run from the AutoChemy folder:  python -m unittest tests.test_pes_plot -v
"""
import os
import shutil
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    ROOT = tk.Tk()
    ROOT.withdraw()
except tk.TclError:
    ROOT = None

from modules import pes_plot as P

HARTREE = 627.509474
# file: electronic energy, enthalpy, Gibbs energy. The transition state contains one water molecule.
FILES = {
    "start.out": (-100.00, -99.90, -99.95),
    "ts.out": (-176.36, -176.25, -176.31),
    "end.out": (-100.02, -99.93, -99.98),
    "water.out": (-76.40, None, -76.39),
    "water_full.out": (-76.40, -76.37, -76.39),
}


class HiddenWindow(tk.Toplevel):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.withdraw()


def children(w):
    for c in w.winfo_children():
        yield c
        yield from children(c)


@unittest.skipIf(ROOT is None, "no screen")
class PesPlot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for n in FILES:
            open(os.path.join(self.tmp, n), "w").close()
        self.shown = []

        def thermo(path):
            e, h, g = FILES[os.path.basename(path)]
            return dict(final_energy=e, total_enthalpy=h, gibbs_energy=g, imaginary_modes=0, normal_termination=True)

        def show(module, fig):
            module._current_plot_fig = fig

        box = lambda title, text, **_k: self.shown.append(text)
        for p in (
            mock.patch.object(P.PESPlotModule, "_parse_out_thermo", staticmethod(thermo)),
            mock.patch.object(P.PESPlotModule, "_extract_model_from_out", staticmethod(lambda _p: "")),
            mock.patch.object(P.PESPlotModule, "_open_large_plot_window", show),
            mock.patch.object(P.messagebox, "showinfo", box),
            mock.patch.object(P.messagebox, "showwarning", box),
            mock.patch.object(P.messagebox, "showerror", box),
            mock.patch.object(P.tk, "Toplevel", HiddenWindow),
            mock.patch.object(tk.Canvas, "winfo_width", lambda _s: 1100),
            mock.patch.object(tk.Canvas, "winfo_height", lambda _s: 700),
        ):
            p.start()
            self.addCleanup(p.stop)
        frame = tk.Frame(ROOT)
        self.addCleanup(frame.destroy)
        self.m = P.PESPlotModule(frame)
        self.m.create_ui()

    def load(self, water="water_full.out", names=("Start", "TS", "End")):
        f = lambda n: os.path.join(self.tmp, n)
        self.m.species = [
            dict(id=1, name=names[0], kind="Intermediate", plot=True, main_out=f("start.out"), x=50, y=100),
            dict(id=2, name=names[1], kind="TS", plot=True, main_out=f("ts.out"), x=350, y=60),
            dict(id=3, name=names[2], kind="Intermediate", plot=True, main_out=f("end.out"), x=650, y=100),
            dict(id=4, name="Water", kind="Normal", plot=False, main_out=f(water)),
        ]
        self.m.edge_links = {"1_2": {"add": {4: 1.0}, "remove": {}}, "2_3": {"add": {}, "remove": {4: 1.0}}}
        self.m._recompute()

    def rel(self, key):
        return [self.m._species_by_id(i).get(key) for i in (1, 2, 3)]

    def draw(self):
        self.m._render_plot()
        self.assertEqual([t for t in self.shown if "Failed" in t], [])
        fig = self.m._current_plot_fig
        fig.canvas.draw()
        return fig, fig.axes[0]

    def mouse(self, fig, name, x, y, button=1):
        from matplotlib.backend_bases import MouseEvent

        fig.canvas.callbacks.process(name, MouseEvent(name, fig.canvas, x, y, button))

    def drag(self, fig, a, b):
        self.mouse(fig, "button_press_event", *a)
        for i in range(1, 6):
            self.mouse(fig, "motion_notify_event", a[0] + (b[0] - a[0]) * i / 5, a[1] + (b[1] - a[1]) * i / 5)
        self.mouse(fig, "button_release_event", *b)

    def label(self, ax, sid, kind):
        return next(t for t in ax.texts if getattr(t, "_pes_label_sid", None) == sid and t._pes_label_kind == kind)

    # energies

    def test_all_energies_known(self):
        self.load()
        for key, i in (("rel_e_energy", 0), ("rel_h_energy", 1), ("rel_energy", 2)):
            a, t, e, w = (FILES[n][i] for n in ("start.out", "ts.out", "end.out", "water_full.out"))
            got = self.rel(key)
            self.assertAlmostEqual(got[0], 0.0)
            self.assertAlmostEqual(got[1], (t - w - a) * HARTREE, places=2)
            self.assertAlmostEqual(got[2], (e - a) * HARTREE, places=2)
        self.assertEqual(self.m._missing_energy_text("G"), "")
        self.assertEqual(self.m._missing_energy_text("H"), "")

    def test_missing_enthalpy_is_not_zero(self):
        self.load(water="water.out")
        self.assertEqual(self.rel("rel_h_energy"), [0.0, None, None])
        self.assertAlmostEqual(self.rel("rel_energy")[1], (-176.31 + 76.39 + 99.95) * HARTREE, places=2)
        text = self.m._missing_energy_text("H")
        self.assertIn("Water", text)
        self.assertIn("TS", text)
        self.assertEqual(self.m._missing_energy_text("G"), "")
        self.m._plot_energy_basis.set("H")
        self.m._render_plot()
        self.assertIn("Water", self.shown[-1])

    def test_frequencies_without_electronic_energy(self):
        """G and H of such a file are corrections only. They belong on top of the single point energy."""
        total = P.PESPlotModule._total_with_correction
        self.assertAlmostEqual(total(0.0698365, None, 0.02698475, 0.02698475, -228.94), -228.94 + 0.0698365)
        self.assertAlmostEqual(total(0.02698475, None, 0.02698475, 0.02698475, -228.94), -228.94 + 0.02698475)
        self.assertIsNone(total(0.0698365, None, 0.02698475, 0.02698475, None))
        self.assertAlmostEqual(total(-99.90, -100.0, -99.95, 0.05, None), -99.90)
        self.assertAlmostEqual(total(-99.90, -100.0, -99.95, 0.05, -101.0), -100.90)
        # a project saved by an older version, without the files
        self.m.species = [dict(id=1, name="AcOH", kind="Normal", plot=False, main_e=None, enthalpy=0.0698365,
                               gibbs=0.02698475, thermal=0.02698475, sp_e=-228.94, g_corr=-228.91301525, h_corr=0.0698365)]
        self.m.edge_links = {}
        self.m._recompute()
        self.assertAlmostEqual(self.m.species[0]["h_corr"], -228.8701635)
        self.assertAlmostEqual(self.m.species[0]["g_corr"], -228.91301525)

    # flow diagram

    def test_fit(self):
        self.load()
        self.m._flow_fit_zoom_view()
        self.assertGreater(self.m._flow_zoom, 0.6)
        x0, y0, x1, y1 = self.m._flow_content_bbox_scaled(self.m._flow_zoom)
        self.assertLessEqual(x1 - x0, 1100)
        self.assertLessEqual(y1 - y0, 700)
        for i in range(40):
            self.m.species.append(dict(id=10 + i, name=f"S{i}", kind="Intermediate", plot=True, x=50 + 300 * i, y=100))
        self.m._flow_fit_zoom_view()
        self.assertGreaterEqual(self.m._flow_zoom, 0.05)

    # plot

    def test_axis_clears_the_first_label(self):
        self.load(names=("Formic acid + catalyst", "TS", "End"))
        for style in ("CCC: 1 Curved", "AKS Style", "Classic 1"):
            self.m._plot_style.set(style)
            fig, ax = self.draw()
            r = fig.canvas.get_renderer()
            axis = next(t for t in ax.texts if "Delta" in t.get_text())
            first = self.label(ax, 1, "name").get_window_extent(r)
            self.assertLess(axis.get_window_extent(r).x1, first.x0, style)

    def test_labels_do_not_overlap(self):
        self.load(names=("Start", "TS", "Another product"))
        s = self.m.species
        s[2:3] = [dict(s[2]), dict(s[2], id=5, name="Similar product")]
        self.m.edge_links = {"1_3": {"add": {}, "remove": {}}, "1_5": {"add": {}, "remove": {}}}
        self.m._recompute()
        fig, ax = self.draw()
        r = fig.canvas.get_renderer()
        # The two energies are equal, so the labels started on the same place.
        from matplotlib.text import Text

        boxes = [Text.get_window_extent(self.label(ax, i, k), r) for i in (3, 5) for k in ("name", "energy")]
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                self.assertFalse(a.overlaps(b))

    def test_dragged_label_stays(self):
        self.load()
        fig, ax = self.draw()
        box = self.label(ax, 2, "name").get_window_extent(fig.canvas.get_renderer())
        a = ((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
        self.drag(fig, a, (a[0] + 90, a[1] - 60))
        for _ in range(3):
            fig, ax = self.draw()
            box = self.label(ax, 2, "name").get_window_extent(fig.canvas.get_renderer())
            self.assertAlmostEqual((box.x0 + box.x1) / 2, a[0] + 90, delta=2)
            self.assertAlmostEqual((box.y0 + box.y1) / 2, a[1] - 60, delta=2)

    # pictures

    def picture(self):
        from PIL import Image

        path = os.path.join(self.tmp, "p.png")
        Image.new("RGBA", (800, 600), (200, 30, 30, 255)).save(path)
        self.m._plot_assets = [dict(kind="image", x=1.0, y=0.0, path=path, zoom=0.2, angle=0.0)]
        self.m._selected_asset_idx = 0

    def test_resize_and_turn_a_picture(self):
        self.load()
        self.picture()
        fig, ax = self.draw()
        info = self.m._asset_handle_info
        cx, cy = info["center"]
        ne = info["handles"]["ne"]
        self.drag(fig, ne, (cx + 1.5 * (ne[0] - cx), cy + 1.5 * (ne[1] - cy)))
        self.assertAlmostEqual(self.m._plot_assets[0]["zoom"], 0.3, places=2)
        fig, ax = self.draw()
        info = self.m._asset_handle_info
        cx, cy = info["center"]
        sign = 1 if info["up"] else -1
        self.drag(fig, info["rotate"], (cx + sign * 120, cy))
        self.assertAlmostEqual(self.m._plot_assets[0]["angle"], 90.0, delta=1)

    def test_handles_are_not_exported(self):
        from PIL import Image

        self.load()
        self.picture()
        fig, _ax = self.draw()
        out = [os.path.join(self.tmp, n) for n in ("with.png", "without.png")]
        self.m._save_fig_without_main_title(fig, out[0])
        self.m._selected_asset_idx = None
        fig, _ax = self.draw()
        self.m._save_fig_without_main_title(fig, out[1])
        self.assertEqual(Image.open(out[0]).tobytes(), Image.open(out[1]).tobytes())

    def test_3d_picture(self):
        from PIL import Image

        xyz = os.path.join(self.tmp, "w.xyz")
        with open(xyz, "w") as f:
            f.write("3\nwater\nO 0 0 0.12\nH 0 0.76 -0.47\nH 0 -0.76 -0.47\n")
        self.m.app_dir = self.tmp
        placed = []
        for _ in range(2):
            self.m._open_plot_3d_viewer(xyz, on_apply=lambda p, s: placed.append((p, s)))
            top = [w for w in self.m.main_frame.winfo_toplevel().winfo_children() if isinstance(w, HiddenWindow)][-1]
            canvas = next(w for w in children(top) if type(w) is tk.Canvas)
            for n in (2, 3):  # the right button is 2 on a Mac, 3 elsewhere
                self.assertIn(f"<B{n}-Motion>", canvas.bind())
            next(w for w in children(top) if "OK" in str(w.cget("text") if "text" in w.keys() else "")).invoke()
        self.assertNotEqual(placed[0][0], placed[1][0])
        im = Image.open(placed[0][0]).convert("RGBA")
        w, h = im.size
        self.assertEqual([im.getpixel(p)[3] for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))], [0] * 4)
        self.assertTrue(any(im.getpixel((x, h // 2))[3] == 255 or im.getpixel((x, h // 3))[3] == 255 for x in range(w)))


if __name__ == "__main__":
    unittest.main()
