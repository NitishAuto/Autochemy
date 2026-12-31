"""Text size and scaling on Linux screens, and a menu that shows every section name."""
import os
import sys
import tkinter as tk
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules import app_shell, app_theme, modern_style


class LinuxDpi(unittest.TestCase):
    def test_desktop_scaling_is_followed(self):
        self.assertEqual(app_theme.linux_dpi(192.0, 1.33, 3840, 2160), 192.0)
        self.assertEqual(app_theme.linux_dpi(120.0, 1.33, 1920, 1080), 120.0)

    def test_ordinary_screens(self):
        self.assertEqual(app_theme.linux_dpi(None, 1.0, 1920, 1080), 96.0)
        self.assertEqual(app_theme.linux_dpi(96.0, 1.33, 1366, 768), 96.0)

    def test_4k_without_scaling_is_enlarged(self):
        self.assertEqual(app_theme.linux_dpi(None, 1.0, 3840, 2160), 144.0)
        self.assertEqual(app_theme.linux_dpi(96.0, 1.33, 3840, 2160), 144.0)

    def test_two_ordinary_screens_are_not_a_large_one(self):
        self.assertEqual(app_theme.linux_dpi(96.0, 1.33, 3840, 1080), 96.0)
        self.assertEqual(app_theme.linux_dpi(96.0, 1.33, 1920, 2160), 96.0)


class SidebarNames(unittest.TestCase):
    def test_every_name_fits_at_every_scale(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        old, scaling = modern_style.ui_scale, float(root.tk.call("tk", "scaling"))
        try:
            for scale in (1.0, 1.5, 2.0, 2.9):
                modern_style.ui_scale = scale
                root.tk.call("tk", "scaling", scaling * scale)
                bar = app_shell.Sidebar(root, "", lambda name: None)
                bar.pack(side="left", fill="y")
                bar.build([name for _title, names in app_shell.GROUPS for name in names])
                root.update()
                for item in bar.items.values():
                    item.selected = True  # bold needs the most room
                    item.draw()
                    text = [i for i in item.find_all() if item.type(i) == "text"][0]
                    self.assertLessEqual(item.bbox(text)[2], item.winfo_width(), (scale, item.label))
                bar.destroy()
        finally:
            modern_style.ui_scale = old
            root.destroy()


if __name__ == "__main__":
    unittest.main()
