"""Corrects what ORCA refuses or misreads in the text of the Input Creator.

Keywords follow the ORCA 7.0 manual (https://www.faccts.de/docs/orca/7.0/manual/) and were tried with
ORCA 7.0.0 on Linux in December 2026. No tkinter in here, so it can be tested on its own.
"""
import re

# Functionals that ORCA knows under another name
NAMES = {"BHLYP": "BHANDHLYP", "B1P": "B1P86", "B3P": "B3P86", "B3PW": "B3PW91",
         "SCAN": "SCANFUNC", "MN15": "LIBXC(MN15)", "MN15-L": "LIBXC(MN15L)"}
# These names already say which dispersion correction belongs to the functional. ORCA would replace it without a word.
OWN_DISPERSION = re.compile(r"-(V|D3|D3BJ|D4|D4REV|3c)$", re.I)
# ORCA 7.0.0 has no D3 parameters for these and stops. All of them were run with D4.
NO_D3 = {"B1LYP", "B1P", "B3P", "GLYP", "LC-BLYP", "LC-PBE", "O3LYP", "PW1PW", "PW91", "PWP", "X3LYP", "XLYP", "mPW1LYP",
         "mPW1PW", "mPWPW", "revTPSS", "wB97", "wB97X"}
NO_D3ZERO = NO_D3 | {"B3PW", "BHANDHLYP", "BHLYP", "OLYP"}
NO_DISPERSION = {"MN15", "MN15-L"}  # no D3 and no D4 parameters
ONLY_D3ZERO = {"M06", "M06-L", "M06-2X"}  # damping with BJ was never fitted for these
# Solvents with ALPB parameters, the solvent model for xTB, under the first name in the solvent list
ALPB = {"1,4-dioxane", "1-octanol", "acetone", "acetonitrile", "aniline", "benzaldehyde", "benzene",
        "carbon disulfide", "chloroform", "dichloromethane", "diethyl ether", "n,n-dimethylformamide",
        "dimethylsulfoxide", "ethanol", "ethyl acetate", "furan", "n-hexadecane", "n-hexane", "methanol",
        "nitromethane", "phenol", "tetrahydrofuran", "toluene", "water"}
ALPB_NAMES = {"diethyl ether": "diethylether", "ethyl acetate": "ethylacetate", "carbon disulfide": "cs2"}
# Solvents without SMD parameters: CPCM knows the first three, ORCA has nothing for the others
CPCM_ONLY = {"ammonia", "conductor", "phenol"}
UNKNOWN = {"furan", "octanol(wet)"}
SHAPES = ("Optimisation", "Scan", "Transition", "Frequency", "IRC")


def correct(text, a, family="", custom_solvent=False):
    """The corrected input and a list of messages for the person.

    `a` holds the settings under their names in the Input Creator, `family` is the family of the functional.
    """
    notes = []
    task, sub = a.get("task", ""), a.get("subtask", "")
    if task == "GOAT" or (task == "Other" and sub == "GOAT"):
        # GOAT shares the cores among its workers on its own and stops when a group size is given
        text = re.sub(r"(?mi)^nprocs_group \d+\n", "", text)
        if a.get("goat_mode") == "GOAT-TS":
            text = text.replace("! GOAT-TS ", "! GOAT ", 1)
            notes.append("ORCA has no GOAT-TS. The input uses GOAT.")
        return text, notes
    if task in ("Custom", "Other", "Thermal Correction"):
        return text, notes

    head, rest = text.split("\n", 1)
    words = head[1:].split()

    def swap(old, *new):
        for i, w in enumerate(words):
            if w.lower() == old.lower():
                words[i:i + 1] = new
                return True
        return False

    def drop(*names):
        words[:] = [w for w in words if w.lower() not in {n.lower() for n in names}]

    def add(word):
        if word.lower() not in [w.lower() for w in words]:
            words.append(word)

    def done():
        return "!" + " ".join(words) + "\n" + rest, notes

    has_orbitals = bool(str(a.get("moinp_file") or "").strip() or str(a.get("qro_file") or "").strip())
    if task == "CASSCF":
        # ORCA's own converger finds the orbitals more reliably than this older pair
        rest = re.sub(r"(?m)^ *(orbstep superci|switchstep diis|# +shift(up|dn).*)\n", "", rest)
        if not has_orbitals:
            drop("MoRead")
            if sub == "Orbital Swapping":
                notes.append("Swapping orbitals needs the .gbw file of an earlier calculation. Choose it under MOs.")
        return done()

    kind, method, level = a.get("method_type", ""), str(a.get("method") or ""), a.get("method_sub_type", "")
    dft, semi = kind == "DFT", kind == "Semiempirical"
    composite = dft and method.lower().endswith("-3c")
    vv10 = dft and method.upper().endswith("-V")
    no_forces = kind == "CCSD" or (kind == "MP" and level == "MP4")
    shape = task.startswith(SHAPES)

    # Spin: KS belongs to density functionals, and R cannot describe unpaired electrons
    if not semi and words and re.fullmatch(r"(R|U|RO)(KS|HF)", words[0]):
        if not dft:
            words[0] = words[0].replace("KS", "HF")
        found = re.search(r"(?mi)^\* *xyz +\S+ +(\d+)", rest)
        if found and int(found.group(1)) > 1 and words[0] in ("RKS", "RHF"):
            words[0] = "U" + words[0][1:]

    if dft:
        asked = [w for w in words if w.upper() in ("D3", "D3BJ", "D3ZERO", "D4")]
        if asked and OWN_DISPERSION.search(method):
            drop(*asked)
            if not composite:
                notes.append(f"{method} already contains its own dispersion correction. {asked[0]} was left out.")
        elif asked and method in NO_DISPERSION:
            drop(*asked)
            notes.append(f"ORCA has no dispersion parameters for {method}. {asked[0]} was left out.")
        elif asked and asked[0].upper() in ("D3", "D3BJ") and method in ONLY_D3ZERO or (
                asked and asked[0].upper() == "D4" and method == "M06-2X"):
            swap(asked[0], "D3ZERO")
            notes.append(f"ORCA has no {asked[0]} parameters for {method}. The input uses D3 with zero damping.")
        elif asked and asked[0].upper() != "D4" and method in (NO_D3ZERO if asked[0].upper() == "D3ZERO" else NO_D3):
            swap(asked[0], "D4")
            notes.append(f"ORCA has no {asked[0]} parameters for {method}. The input uses D4.")
        for old, new in NAMES.items():
            if method == old:
                swap(old, new)
        ri, aux = a.get("ri_approx", "None"), a.get("aux_basis", "None")
        if composite:
            # These methods bring their own basis set, dispersion and RI
            drop(str(a.get("basis") or ""), "RI", "RIJK", "RIJCOSX", "def2/J", "def2/JK", "AutoAux")
        elif ri == "None":
            # Without a word ORCA uses RI on its own
            drop("def2/J", "def2/JK", "AutoAux")
            add("NoRI")
        else:
            if aux in ("None", "", "def2/J", "def2/JK"):
                drop("def2/J", "def2/JK")
                swap(ri, ri, "def2/JK" if ri == "RIJK" else "def2/J")
            if ri == "RI" and re.search(r"hybrid|range", family, re.I):
                swap("RI", "RIJONX")  # RI alone is for functionals without exact exchange
        if re.match(r"(M06|M11|MN15)", method) and (a.get("grid_size") or "Default") == "Default":
            add("defgrid3")
    elif kind == "CCSD" and "DLPNO" not in level:
        drop("D3", "D3BJ", "D4", "RI", "RIJK", "RIJCOSX", "def2/J", "def2/JK", "AutoAux")

    if kind == "MP" and level == "MP4":
        swap("MP4", "AUTOCI-MP4")
    if semi:
        swap("GFN1-XTB", "GFN-XTB")
        if a.get("semi_method") == "XTB":
            swap("GFN-XTB", "GFN2-XTB")
    # Second derivatives that ORCA has only numerically
    numeric = no_forces or semi or vv10 or kind == "MP" or (dft and method == "PW6B95")
    if numeric:
        swap("Freq", "NumFreq")
    if no_forces and shape:
        add("NumGrad")
        notes.append("The forces of this method are calculated numerically, so this is only for very small molecules.")

    wet = str(a.get("solvent") or "").split("/")[0].strip() if a.get("use_solvent") or (task == "Single Point" and sub == "With solvent") else ""
    if wet and not custom_solvent:
        block = r"(?mis)^%cpcm\b.*?^ *end\n+"
        if semi:
            name = str(a.get("semi_method") or "")
            rest = re.sub(block, "", rest, count=1)
            if "xtb" not in name.lower() or name.lower().startswith("g-"):
                notes.append(f"{name} cannot be used with a solvent in ORCA. The solvent was left out.")
            elif wet not in ALPB:
                notes.append("xTB has no parameters for this solvent. The solvent was left out.")
            else:
                words.append(f"ALPB({ALPB_NAMES.get(wet, wet)})")
        elif wet in CPCM_ONLY:
            rest = re.sub(block, "", rest, count=1)
            words.append("CPCM" if wet == "conductor" else f"CPCM({wet})")
        elif wet in UNKNOWN:
            rest = re.sub(block, "", rest, count=1)
            notes.append("ORCA has no parameters for this solvent with this method. The solvent was left out.")
        else:
            rest = rest.replace('"ethyl acetate"', '"ethylacetate"')

    hess = str(a.get("hess_file") or "").strip()
    if sub == "TS Search" and task.startswith("Transition") and not hess:
        # A transition state search needs the second derivatives of the start structure
        extra = " Calc_Hess true\n Recalc_Hess 5\n" + (" NumHess true\n" if numeric else "")
        rest = re.sub(r"(?m)^ TS_search EF\n", lambda m: m.group(0) + extra, rest, count=1)
    if task == "IRC":
        if hess:
            rest = re.sub(r'(?m)^%geom\n inhess read\n inhessname ("[^"]*")\n PrintInternalHess true\nend$',
                          lambda m: f"%irc\n InitHess read\n Hess_Filename {m.group(1)}\nend", rest, count=1)
        elif numeric:
            rest = re.sub(r"(?mi)^%scf", "%irc\n InitHess Calc_numfreq\nend\n\n%scf", rest, count=1)

    if task == "Scan" and not re.search(r"(?mi)^%geom Scan", rest):
        notes.append("This input has no scan yet. Fill in the atoms, start, end and steps.")
    if semi and str(a.get("semi_method") or "").lower().startswith("g-"):
        notes.append("g-xTB needs a newer xtb program inside the ORCA folder. With the one that comes with ORCA 7.0.0, you get GFN2-xTB numbers without an error.")
    if semi and (a.get("prop_nmr") or a.get("prop_polar")):
        drop("NMR", "Polar")
        notes.append("Semiempirical methods give no NMR shifts or polarizabilities in ORCA. They were left out.")
    if "polar" in [w.lower() for w in words]:
        drop("Polar")  # the word is new in ORCA 7, the block works in older versions too
        rest = "\n%elprop\n Polar 1\nend\n" + rest
    if vv10 and a.get("prop_polar"):
        notes.append(f"{method} cannot calculate polarizabilities in ORCA. Choose another functional.")
    return done()
