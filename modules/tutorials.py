"""Video tutorials on YouTube. A new video needs one line in VIDEOS; the website has the same list in src/tutorials.tsx."""
import tkinter as tk
import webbrowser

CHANNEL = "https://www.youtube.com/@nitishsinghdft"
MAKE_A_MODULE = "https://autochemy.xyz/modules/new"
STORE = "https://autochemy.xyz/store"

# page of the app: (title on YouTube, name in the menu, address)
VIDEOS = {
    "Module Store": ("Build Your Own Chemistry Tool with No Coding Needed", "Make your own module, no coding needed (6 min)",
                     "https://www.youtube.com/watch?v=b-RphvrcXb8"),
    "Molecule Editor": ("How to build a molecule in 3D: iron pentacarbonyl step by step",
                        "Molecule Editor: build a molecule in 3D (5 min)", "https://www.youtube.com/watch?v=svhZ8yqym4o"),
    "Input Creator": ("Write your first ORCA, TURBOMOLE or Gaussian input",
                      "Input Creator: write your first input (5 min)", "https://www.youtube.com/watch?v=iMssWEnbCpo"),
    "PES Plot": ("Reaction energy profiles without Excel and PowerPoint",
                 "PES Plot: draw an energy profile (5 min)", "https://www.youtube.com/watch?v=INoOoq5HOxY"),
}


def watch(page: str) -> None:
    webbrowser.open(VIDEOS[page][2])


def fill(menu: tk.Menu) -> tk.Menu:
    """One entry for each video, then the pages where modules are made and shared."""
    for page, (_title, label, _url) in VIDEOS.items():
        menu.add_command(label=label, command=lambda p=page: watch(p))
        if page == "Module Store":
            menu.add_separator()
    menu.add_separator()
    menu.add_command(label="Make a module in your browser", command=lambda: webbrowser.open(MAKE_A_MODULE))
    menu.add_command(label="Open the Module Store", command=lambda: webbrowser.open(STORE))
    menu.add_separator()
    menu.add_command(label="All videos on YouTube", command=lambda: webbrowser.open(CHANNEL))
    return menu
