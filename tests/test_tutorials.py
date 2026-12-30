"""The Tutorials menu opens the right videos. Run with: python3 tests/test_tutorials.py   (opens a window)"""
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from modules import tutorials  # noqa: E402


class Tutorials(unittest.TestCase):
    def test_every_entry_opens_its_page(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        menu = tutorials.fill(tk.Menu(root, tearoff=0))
        with mock.patch("webbrowser.open") as opened:
            for i in range(menu.index("end") + 1):
                if menu.type(i) == "command":
                    menu.invoke(i)
        urls = [c.args[0] for c in opened.call_args_list]
        self.assertEqual(urls[0], "https://www.youtube.com/watch?v=b-RphvrcXb8")  # how to make a module comes first
        self.assertEqual(urls, [v[2] for v in tutorials.VIDEOS.values()]
                         + [tutorials.MAKE_A_MODULE, tutorials.STORE, tutorials.CHANNEL])


if __name__ == "__main__":
    unittest.main()
