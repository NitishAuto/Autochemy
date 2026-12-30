"""Who develops the programs behind each AutoChemy module, and what to cite.

Every reference was checked against Crossref in December 2026. The xTB list follows the text that xtb prints.
"""
import tkinter as tk
import webbrowser
from tkinter import ttk

NOTE = ("AutoChemy is an independent interface. It is not made or endorsed by the developers of these programs. "
        "Please cite the programs and methods that you use, next to AutoChemy.")

# key: (name, who develops it, [(what it covers, reference, DOI), ...])
PROGRAMS = {
    "xtb": ("xTB and g-xTB",
            "Developed by Prof. Stefan Grimme and co-workers, Mulliken Center for Theoretical Chemistry, "
            "University of Bonn. xTB is free software (LGPL-3.0-or-later), g-xTB is GPL-3.0.",
            [("xTB methods", "Bannwarth et al., WIREs Comput. Mol. Sci. 2021, 11, e1493", "10.1002/wcms.1493"),
             ("xtb program", "Katbashev et al., J. Phys. Chem. A 2025, 129, 2667", "10.1021/acs.jpca.4c08263"),
             ("GFN2-xTB", "Bannwarth, Ehlert, Grimme, J. Chem. Theory Comput. 2019, 15, 1652",
              "10.1021/acs.jctc.8b01176"),
             ("GFN1-xTB", "Grimme, Bannwarth, Shushkov, J. Chem. Theory Comput. 2017, 13, 1989",
              "10.1021/acs.jctc.7b00118"),
             ("GFN0-xTB", "Pracht, Caldeweyher, Ehlert, Grimme, ChemRxiv 2019", "10.26434/chemrxiv.8326202.v1"),
             ("g-xTB", "Froitzheim, Müller, Hansen, Grimme, ChemRxiv 2025", "10.26434/chemrxiv-2025-bjxvt"),
             ("GFN-FF", "Spicher, Grimme, Angew. Chem. Int. Ed. 2020, 59, 15665", "10.1002/anie.202004239"),
             ("ALPB solvent model", "Ehlert, Stahn, Spicher, Grimme, J. Chem. Theory Comput. 2021, 17, 4250",
              "10.1021/acs.jctc.1c00471")]),
    "crest": ("CREST",
              "Developed by Philipp Pracht, Prof. Stefan Grimme and co-workers. Free software (LGPL-3.0).",
              [("CREST 3", "Pracht et al., J. Chem. Phys. 2024, 160, 114110", "10.1063/5.0197592"),
               ("CREST", "Pracht, Bohle, Grimme, Phys. Chem. Chem. Phys. 2020, 22, 7169", "10.1039/C9CP06869D"),
               ("Metadynamics", "Grimme, J. Chem. Theory Comput. 2019, 15, 2847", "10.1021/acs.jctc.9b00143")]),
    "orca": ("ORCA",
             "Developed by Prof. Frank Neese and co-workers, Max-Planck-Institut für Kohlenforschung, "
             "Mülheim an der Ruhr, together with FACCTs GmbH.",
             [("ORCA 6 and later", "Neese, WIREs Comput. Mol. Sci. 2025, 15, e70019", "10.1002/wcms.70019"),
              ("GOAT", "de Souza, Angew. Chem. Int. Ed. 2025, 64, e202500393", "10.1002/anie.202500393"),
              ("NEB-TS", "Ásgeirsson et al., J. Chem. Theory Comput. 2021, 17, 4929", "10.1021/acs.jctc.1c00462")]),
    "turbomole": ("TURBOMOLE",
                  "Developed by the TURBOMOLE developers and distributed by TURBOMOLE GmbH.",
                  [("Program suite", "Balasubramani et al., J. Chem. Phys. 2020, 152, 184107", "10.1063/5.0004635"),
                   ("TURBOMOLE", "Furche, Ahlrichs, Hättig, Klopper, Sierka, Weigend, "
                    "WIREs Comput. Mol. Sci. 2014, 4, 91", "10.1002/wcms.1162")]),
    "gaussian": ("Gaussian",
                 "Developed by Gaussian, Inc. Cite the version that you use, as Gaussian prints it in the output.", []),
    "ase": ("ASE, Atomic Simulation Environment", "Developed by the ASE community. Free software (LGPL).",
            [("ASE", "Hjorth Larsen et al., J. Phys.: Condens. Matter 2017, 29, 273002", "10.1088/1361-648X/aa680e")]),
    "pymatgen": ("pymatgen", "Developed by the pymatgen team and the Materials Project.",
                 [("pymatgen", "Ong et al., Comput. Mater. Sci. 2013, 68, 314", "10.1016/j.commatsci.2012.10.028")]),
    "packmol": ("Packmol", "Developed by Leandro Martínez and co-workers.",
                [("Packmol", "Martínez, Andrade, Birgin, Martínez, J. Comput. Chem. 2009, 30, 2157",
                  "10.1002/jcc.21224")]),
    "dia": ("Distortion/interaction and activation strain analysis",
            "Methods by the groups of F. M. Bickelhaupt and K. N. Houk.",
            [("Review", "Bickelhaupt, Houk, Angew. Chem. Int. Ed. 2017, 56, 10070", "10.1002/anie.201701486"),
             ("Activation strain", "Wolters, Bickelhaupt, WIREs Comput. Mol. Sci. 2015, 5, 324", "10.1002/wcms.1221")]),
    "ml": ("Machine learning libraries", "scikit-learn developers (scikit-learn) and T. Chen, C. Guestrin (XGBoost).",
           [("scikit-learn", "Pedregosa et al., J. Mach. Learn. Res. 2011, 12, 2825",
             "https://jmlr.org/papers/v12/pedregosa11a.html"),
            ("XGBoost", "Chen, Guestrin, Proc. 22nd ACM SIGKDD 2016, 785", "10.1145/2939672.2939785"),
            ("Sure independence screening", "Fan, Lv, J. R. Stat. Soc. B 2008, 70, 849",
             "10.1111/j.1467-9868.2008.00674.x")]),
}

# Programs behind each page of the app
MODULES = {
    "Input Creator": ("orca", "xtb", "crest", "gaussian"),
    "Output Viewer": ("orca",),
    "Orbital Creator": ("orca",),
    "Excited State": ("turbomole",),
    "xtb & Conformational Analysis": ("xtb", "crest", "orca"),
    "DIA": ("dia", "orca"),
    "ML": ("ml",),
    "Periodic": ("ase", "pymatgen", "packmol"),
}


def keys_for(module_name=None):
    """Programs of one page, or all of them."""
    return MODULES.get(module_name) or tuple(PROGRAMS)


def url(doi):
    return doi if doi.startswith("http") else "https://doi.org/" + doi


def as_text(keys):
    out = []
    for key in keys:
        name, who, refs = PROGRAMS[key]
        out += [name, who] + [f"  {what}: {ref}. {url(doi)}" for what, ref, doi in refs] + [""]
    return "\n".join(out + [NOTE]) + "\n"


def show(parent, *keys):
    """A window with developers and references. Without keys it shows every program."""
    keys = keys or tuple(PROGRAMS)
    top = parent.winfo_toplevel()
    win = tk.Toplevel(top)
    win.title("Developers and citations")
    win.geometry("760x520")
    bar = ttk.Frame(win, padding=(12, 8))
    bar.pack(side=tk.BOTTOM, fill=tk.X)
    box = ttk.Frame(win, padding=(12, 12, 12, 0))
    box.pack(fill=tk.BOTH, expand=True)
    colors = ttk.Style(win)
    bg = colors.lookup("TFrame", "background") or "white"
    fg = colors.lookup("TLabel", "foreground") or "black"
    text = tk.Text(box, wrap=tk.WORD, relief=tk.FLAT, bg=bg, fg=fg, padx=8, pady=4, highlightthickness=0)
    scroll = ttk.Scrollbar(box, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)
    text.pack(fill=tk.BOTH, expand=True)
    text.tag_configure("head", font=("TkDefaultFont", 14, "bold"), spacing1=8, spacing3=4)
    text.tag_configure("ref", lmargin1=16, lmargin2=16, spacing1=3)
    text.tag_configure("link", foreground="#2f81f7", underline=True)
    for key in keys:
        name, who, refs = PROGRAMS[key]
        text.insert(tk.END, name + "\n", "head", who + "\n")
        for what, ref, doi in refs:
            tag = "u" + str(len(text.tag_names()))
            text.tag_bind(tag, "<Button-1>", lambda _e, u=url(doi): webbrowser.open(u))
            text.insert(tk.END, f"{what}: {ref}  ", "ref", "Open", ("ref", "link", tag), "\n", "ref")
    text.insert(tk.END, "\n" + NOTE + "\n")
    text.configure(state=tk.DISABLED)

    def copy():
        win.clipboard_clear()
        win.clipboard_append(as_text(keys))

    ttk.Button(bar, text="Close", command=win.destroy).pack(side=tk.RIGHT)
    ttk.Button(bar, text="Copy all", command=copy).pack(side=tk.RIGHT, padx=6)
    return win
