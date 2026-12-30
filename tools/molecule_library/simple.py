"""Small molecules and ions built from published bond lengths and angles (Angstrom, degrees).

Most values are experimental gas-phase ones as given in standard tables (such as the NIST CCCBDB and
the CRC Handbook). Ions have no gas-phase structure, so they use typical crystal values.
Usage: python simple.py  ->  build/simple.json
"""
import json
import math
import os

import numpy as np

from common import HERE

R = math.radians


def linear(*pairs):
    """linear(('H', 0), ('C', 1.066), ...): atoms at these positions on the z axis."""
    return [(s, 0.0, 0.0, z) for s, z in pairs]


def ax2(a, x, r, angle=180.0):
    h = R(angle / 2)
    return [(a, 0, 0, 0), (x, r * math.sin(h), r * math.cos(h), 0), (x, -r * math.sin(h), r * math.cos(h), 0)]


def ax3(a, x, r, angle=120.0):
    """Planar at 120 degrees, otherwise a pyramid with this X-A-X angle."""
    s = 2 * math.sin(R(angle / 2)) / math.sqrt(3)
    c = math.sqrt(max(0.0, 1 - s * s))
    return [(a, 0, 0, 0)] + [(x, r * s * math.cos(R(t)), r * s * math.sin(R(t)), -r * c) for t in (90, 210, 330)]


def ax4(a, x, r):
    k = r / math.sqrt(3)
    return [(a, 0, 0, 0)] + [(x, k * i, k * j, k * l) for i, j, l in ((1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1))]


def seesaw(a, eq, r_eq, ang_eq, ax, r_ax, ang_ax):
    """Equatorial pair along +y, axial pair bent slightly towards it."""
    h, v = R(ang_eq / 2), R(ang_ax / 2)
    return [(a, 0, 0, 0), (eq, r_eq * math.sin(h), r_eq * math.cos(h), 0), (eq, -r_eq * math.sin(h), r_eq * math.cos(h), 0),
            (ax, 0, r_ax * math.cos(v), r_ax * math.sin(v)), (ax, 0, r_ax * math.cos(v), -r_ax * math.sin(v))]


def tshape(a, x, r_eq, r_ax, angle):
    """angle = X(eq)-A-X(ax), a little under 90 degrees."""
    s, c = math.sin(R(angle)), math.cos(R(angle))
    return [(a, 0, 0, 0), (x, 0, r_eq, 0), (x, r_ax * s, r_ax * c, 0), (x, -r_ax * s, r_ax * c, 0)]


def planar_n2(r_nn, left, right):
    """X-N-N-X skeleton in a plane: (bond length, N-N-O angle) of the oxygens on each nitrogen, first one up."""
    out = [("N", 0, 0, 0), ("N", r_nn, 0, 0)]
    for origin, way, oxygens in ((0, 1, left), (r_nn, -1, right)):
        out += [("O", origin + way * r * math.cos(R(t)), side * r * math.sin(R(t)), 0) for side, (r, t) in zip((1, -1), oxygens)]
    return out


def bipyramid(a, x, r_ax, r_eq, n=3):
    return [(a, 0, 0, 0), (x, 0, 0, r_ax), (x, 0, 0, -r_ax)] + [
        (x, r_eq * math.cos(2 * math.pi * k / n), r_eq * math.sin(2 * math.pi * k / n), 0) for k in range(n)]


def pyramid4(a, apex, r_ap, x, r_b, angle):
    """Square pyramid; angle = apex-A-base."""
    s, c = r_b * math.sin(R(angle)), r_b * math.cos(R(angle))
    return [(a, 0, 0, 0), (apex, 0, 0, r_ap)] + [(x, s * i, s * j, c) for i, j in ((1, 0), (0, 1), (-1, 0), (0, -1))]


def square(a, x, r):
    return [(a, 0, 0, 0)] + [(x, r * i, r * j, 0) for i, j in ((1, 0), (0, 1), (-1, 0), (0, -1))]


def octahedron(a, x, r):
    return square(a, x, r) + [(x, 0, 0, r), (x, 0, 0, -r)]


def bridged_dimer(a, x, r_t, term_angle, r_b, a_a):
    """A2X6 with two bridging X (D2h): terminal distance and angle, bridge distance, A...A distance."""
    h = R(term_angle / 2)
    b = math.sqrt(r_b ** 2 - (a_a / 2) ** 2)
    out = [(a, a_a / 2, 0, 0), (a, -a_a / 2, 0, 0), (x, 0, 0, b), (x, 0, 0, -b)]
    for sign in (1, -1):
        for y in (1, -1):
            out.append((x, sign * (a_a / 2 + r_t * math.cos(h)), y * r_t * math.sin(h), 0))
    return out


def carbonyl_halide(o, r_o, x, r_x, xax):
    h = R(xax / 2)
    return [("C", 0, 0, 0), (o, 0, -r_o, 0), (x, r_x * math.sin(h), r_x * math.cos(h), 0), (x, -r_x * math.sin(h), r_x * math.cos(h), 0)]


TWO, THREE = 2, 3
D = "Simple molecules / Diatomic molecules"
C2 = "Simple molecules / Two and three bonds (VSEPR)"
C4 = "Simple molecules / Four bonds (VSEPR)"
C5 = "Simple molecules / Five to seven bonds (VSEPR)"
IO = "Ions / Diatomic and linear ions"
OX = "Ions / Polyatomic ions"
HI = "Ions / Halide complexes of main group elements"
MO = "Ions / Oxides and oxoanions of transition metals"
TM = "Simple molecules / Transition metal halides and oxides"
RI = "Reactive intermediates / Carbocations, carbanions, radicals and carbenes"


def diatomic(a, b, r):
    return [(a, 0, 0, 0), (b, 0, 0, r)]


# name, category, level, charge, unpaired, shape, orders of the A-X bonds, atoms, note
DATA = [
    ("Hydrogen H2", D, "10", 0, 0, "Linear", 1, diatomic("H", "H", 0.741), ""),
    ("Nitrogen N2", D, "10", 0, 0, "Linear", 3, diatomic("N", "N", 1.098), "Triple bond, bond order 3."),
    ("Oxygen O2", D, "10", 0, 2, "Linear", 2, diatomic("O", "O", 1.208), "Two unpaired electrons, so paramagnetic (MO theory)."),
    ("Fluorine F2", D, "10", 0, 0, "Linear", 1, diatomic("F", "F", 1.412), ""),
    ("Chlorine Cl2", D, "10", 0, 0, "Linear", 1, diatomic("Cl", "Cl", 1.988), ""),
    ("Bromine Br2", D, "10", 0, 0, "Linear", 1, diatomic("Br", "Br", 2.281), ""),
    ("Iodine I2", D, "10", 0, 0, "Linear", 1, diatomic("I", "I", 2.666), ""),
    ("Hydrogen fluoride", D, "11", 0, 0, "Linear", 1, diatomic("H", "F", 0.917), "Strong hydrogen bonds in the liquid."),
    ("Hydrogen chloride", D, "10", 0, 0, "Linear", 1, diatomic("H", "Cl", 1.275), ""),
    ("Hydrogen bromide", D, "11", 0, 0, "Linear", 1, diatomic("H", "Br", 1.414), ""),
    ("Hydrogen iodide", D, "11", 0, 0, "Linear", 1, diatomic("H", "I", 1.609), ""),
    ("Carbon monoxide", D, "10", 0, 0, "Linear", 3, diatomic("C", "O", 1.128), "Bond order 3. Same electron count as N2."),
    ("Nitric oxide", D, "11", 0, 1, "Linear", 2, diatomic("N", "O", 1.151), "One unpaired electron, bond order 2.5."),
    ("Iodine monochloride", D, "12", 0, 0, "Linear", 1, diatomic("I", "Cl", 2.321), "Interhalogen compound."),
    ("Chlorine monofluoride", D, "12", 0, 0, "Linear", 1, diatomic("Cl", "F", 1.628), "Interhalogen compound."),
    ("Lithium hydride (gas)", D, "11", 0, 0, "Linear", 1, diatomic("Li", "H", 1.596), ""),
    ("Sodium chloride (gas ion pair)", D, "10", 0, 0, "Linear", 1, diatomic("Na", "Cl", 2.361), "Solid NaCl is a lattice, see Crystal structures."),

    ("Water", C2, "10", 0, 0, "Bent", 1, ax2("O", "H", 0.958, 104.5), "Two lone pairs reduce the angle to 104.5°."),
    ("Hydrogen sulfide", C2, "10", 0, 0, "Bent", 1, ax2("S", "H", 1.336, 92.1), ""),
    ("Hydrogen selenide", C2, "11", 0, 0, "Bent", 1, ax2("Se", "H", 1.460, 90.6), ""),
    ("Carbon dioxide", C2, "10", 0, 0, "Linear", 2, ax2("C", "O", 1.160), "Nonpolar: the two bond dipoles cancel."),
    ("Carbon disulfide", C2, "11", 0, 0, "Linear", 2, ax2("C", "S", 1.553), ""),
    ("Carbonyl sulfide", C2, "BSc", 0, 0, "Linear", 2, linear(("C", 0), ("O", -1.156), ("S", 1.561)), ""),
    ("Hydrogen cyanide", C2, "11", 0, 0, "Linear", [1, 3], linear(("C", 0), ("H", -1.066), ("N", 1.153)), ""),
    ("Nitrous oxide", C2, "11", 0, 0, "Linear", [2, 2], linear(("N", 0), ("N", -1.128), ("O", 1.184)), "Laughing gas. N-N-O, not N-O-N."),
    ("Sulfur dioxide", C2, "10", 0, 0, "Bent", 2, ax2("S", "O", 1.431, 119.3), ""),
    ("Ozone", C2, "11", 0, 0, "Bent", [2, 1], ax2("O", "O", 1.272, 116.8), "Both O-O bonds are equal by resonance."),
    ("Nitrogen dioxide", C2, "10", 0, 1, "Bent", [2, 1], ax2("N", "O", 1.193, 134.1), "One unpaired electron. Forms N2O4 on cooling. Both N-O bonds are equal."),
    ("Oxygen difluoride", C2, "11", 0, 0, "Bent", 1, ax2("O", "F", 1.405, 103.1), ""),
    ("Dichlorine monoxide", C2, "12", 0, 0, "Bent", 1, ax2("O", "Cl", 1.696, 110.9), ""),
    ("Chlorine dioxide", C2, "12", 0, 1, "Bent", 2, ax2("Cl", "O", 1.470, 117.4), "One unpaired electron."),
    ("Sulfur dichloride", C2, "11", 0, 0, "Bent", 1, ax2("S", "Cl", 2.015, 102.7), ""),
    ("Beryllium hydride (gas)", C2, "11", 0, 0, "Linear", 1, ax2("Be", "H", 1.326), ""),
    ("Beryllium chloride (gas)", C2, "11", 0, 0, "Linear", 1, ax2("Be", "Cl", 1.791), "sp hybridised. The solid is a chain polymer."),
    ("Beryllium fluoride (gas)", C2, "11", 0, 0, "Linear", 1, ax2("Be", "F", 1.373), ""),
    ("Tin(II) chloride (gas)", C2, "11", 0, 0, "Bent", 1, ax2("Sn", "Cl", 2.347, 99.0), "One lone pair on tin."),
    ("Xenon difluoride", C2, "12", 0, 0, "Linear", 1, ax2("Xe", "F", 1.977), "Three lone pairs in the equatorial plane."),
    ("Boron trifluoride", C2, "11", 0, 0, "Trigonal planar", 1, ax3("B", "F", 1.313), "Incomplete octet, Lewis acid."),
    ("Boron trichloride", C2, "11", 0, 0, "Trigonal planar", 1, ax3("B", "Cl", 1.742), ""),
    ("Boron tribromide", C2, "11", 0, 0, "Trigonal planar", 1, ax3("B", "Br", 1.893), ""),
    ("Aluminium chloride (monomer)", C2, "11", 0, 0, "Trigonal planar", 1, ax3("Al", "Cl", 2.06), "Exists in the hot vapour. Forms Al2Cl6 on cooling."),
    ("Sulfur trioxide", C2, "10", 0, 0, "Trigonal planar", 2, ax3("S", "O", 1.420), ""),
    ("Phosgene", C2, "11", 0, 0, "Trigonal planar", [2, 1, 1], carbonyl_halide("O", 1.176, "Cl", 1.738, 111.8), "Poisonous gas formed when chloroform is oxidised."),
    ("Ammonia", C2, "10", 0, 0, "Trigonal pyramidal", 1, ax3("N", "H", 1.012, 106.7), "One lone pair reduces the angle to about 107°."),
    ("Phosphine", C2, "12", 0, 0, "Trigonal pyramidal", 1, ax3("P", "H", 1.420, 93.3), ""),
    ("Arsine", C2, "12", 0, 0, "Trigonal pyramidal", 1, ax3("As", "H", 1.511, 92.1), ""),
    ("Stibine", C2, "12", 0, 0, "Trigonal pyramidal", 1, ax3("Sb", "H", 1.704, 91.6), ""),
    ("Nitrogen trifluoride", C2, "11", 0, 0, "Trigonal pyramidal", 1, ax3("N", "F", 1.365, 102.4), "Much smaller dipole moment than NH3."),
    ("Nitrogen trichloride", C2, "11", 0, 0, "Trigonal pyramidal", 1, ax3("N", "Cl", 1.759, 107.1), "Explosive."),
    ("Phosphorus trifluoride", C2, "BSc", 0, 0, "Trigonal pyramidal", 1, ax3("P", "F", 1.570, 97.8), "Good pi acceptor ligand."),
    ("Phosphorus trichloride", C2, "11", 0, 0, "Trigonal pyramidal", 1, ax3("P", "Cl", 2.040, 100.3), ""),
    ("Phosphorus tribromide", C2, "12", 0, 0, "Trigonal pyramidal", 1, ax3("P", "Br", 2.220, 101.0), ""),
    ("Arsenic trichloride", C2, "BSc", 0, 0, "Trigonal pyramidal", 1, ax3("As", "Cl", 2.165, 98.6), ""),
    ("Xenon trioxide", C2, "12", 0, 0, "Trigonal pyramidal", 2, ax3("Xe", "O", 1.76, 103.0), "Explosive solid."),
    ("Chlorine trifluoride", C2, "12", 0, 0, "T-shaped", 1, tshape("Cl", "F", 1.598, 1.698, 87.5), "Two lone pairs in the equatorial positions."),
    ("Bromine trifluoride", C2, "12", 0, 0, "T-shaped", 1, tshape("Br", "F", 1.721, 1.810, 86.2), ""),

    ("Silane", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Si", "H", 1.480), ""),
    ("Germane", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Ge", "H", 1.525), ""),
    ("Carbon tetrafluoride", C4, "11", 0, 0, "Tetrahedral", 1, ax4("C", "F", 1.323), ""),
    ("Carbon tetrabromide", C4, "11", 0, 0, "Tetrahedral", 1, ax4("C", "Br", 1.942), ""),
    ("Silicon tetrafluoride", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Si", "F", 1.554), ""),
    ("Silicon tetrachloride", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Si", "Cl", 2.019), ""),
    ("Germanium tetrachloride", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Ge", "Cl", 2.113), ""),
    ("Tin tetrachloride", C4, "11", 0, 0, "Tetrahedral", 1, ax4("Sn", "Cl", 2.280), ""),
    ("Xenon tetroxide", C4, "BSc", 0, 0, "Tetrahedral", 2, ax4("Xe", "O", 1.736), ""),
    ("Sulfur tetrafluoride", C4, "11", 0, 0, "See-saw", 1, seesaw("S", "F", 1.545, 101.5, "F", 1.646, 173.0), "One lone pair in the equatorial position."),
    ("Selenium tetrafluoride", C4, "BSc", 0, 0, "See-saw", 1, seesaw("Se", "F", 1.682, 100.6, "F", 1.771, 169.2), ""),
    ("Xenon dioxide difluoride", C4, "BSc", 0, 0, "See-saw", [2, 2, 1, 1], seesaw("Xe", "O", 1.714, 105.7, "F", 1.899, 174.7), ""),
    ("Xenon tetrafluoride", C4, "12", 0, 0, "Square planar", 1, square("Xe", "F", 1.935), "Two lone pairs above and below the plane."),
    ("White phosphorus P4", C4, "11", 0, 0, "Tetrahedral cage", None, [("P", a, b, c) for a, b, c in np.array([(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1)]) * 2.21 / (2 * math.sqrt(2))], "P-P-P angles of 60°, strained and reactive."),
    ("Diborane", C4, "11", 0, 0, "Two bridging H", None, bridged_dimer("B", "H", 1.19, 121.5, 1.33, 1.77), "Two three-centre two-electron B-H-B bonds."),
    ("Aluminium chloride dimer", C4, "11", 0, 0, "Two bridging Cl", None, bridged_dimer("Al", "Cl", 2.06, 122.0, 2.25, 3.21), "Al2Cl6, with four-coordinate aluminium."),

    ("Phosphorus pentachloride (gas)", C5, "11", 0, 0, "Trigonal bipyramidal", 1, bipyramid("P", "Cl", 2.124, 2.020), "Axial bonds are longer. The solid is [PCl4]+[PCl6]-."),
    ("Phosphorus pentafluoride", C5, "11", 0, 0, "Trigonal bipyramidal", 1, bipyramid("P", "F", 1.577, 1.534), "Berry pseudorotation makes all F equal in NMR."),
    ("Arsenic pentafluoride", C5, "BSc", 0, 0, "Trigonal bipyramidal", 1, bipyramid("As", "F", 1.711, 1.656), ""),
    ("Antimony pentachloride", C5, "BSc", 0, 0, "Trigonal bipyramidal", 1, bipyramid("Sb", "Cl", 2.338, 2.277), ""),
    ("Bromine pentafluoride", C5, "12", 0, 0, "Square pyramidal", 1, pyramid4("Br", "F", 1.689, "F", 1.774, 84.8), "One lone pair opposite the apex."),
    ("Iodine pentafluoride", C5, "12", 0, 0, "Square pyramidal", 1, pyramid4("I", "F", 1.844, "F", 1.869, 81.9), ""),
    ("Xenon oxytetrafluoride", C5, "12", 0, 0, "Square pyramidal", [2, 1, 1, 1, 1], pyramid4("Xe", "O", 1.703, "F", 1.900, 91.8), "XeOF4."),
    ("Sulfur hexafluoride", C5, "11", 0, 0, "Octahedral", 1, octahedron("S", "F", 1.561), "Very inert gas."),
    ("Selenium hexafluoride", C5, "BSc", 0, 0, "Octahedral", 1, octahedron("Se", "F", 1.69), ""),
    ("Tellurium hexafluoride", C5, "BSc", 0, 0, "Octahedral", 1, octahedron("Te", "F", 1.815), ""),
    ("Iodine heptafluoride", C5, "11", 0, 0, "Pentagonal bipyramidal", 1, bipyramid("I", "F", 1.786, 1.858, 5), "Idealised D5h shape. The real molecule is slightly puckered and moves."),

    ("Titanium tetrachloride", TM, "12", 0, 0, "Tetrahedral", 1, ax4("Ti", "Cl", 2.170), "Used in Ziegler-Natta catalysts."),
    ("Osmium tetroxide", TM, "12", 0, 0, "Tetrahedral", 2, ax4("Os", "O", 1.711), "Os(VIII). Makes cis diols from alkenes. Toxic."),
    ("Ruthenium tetroxide", TM, "12", 0, 0, "Tetrahedral", 2, ax4("Ru", "O", 1.705), ""),
    ("Tungsten hexafluoride", TM, "BSc", 0, 0, "Octahedral", 1, octahedron("W", "F", 1.832), ""),
    ("Uranium hexafluoride", TM, "BSc", 0, 0, "Octahedral", 1, octahedron("U", "F", 1.996), "Used to enrich uranium."),
    ("Mercury(II) chloride", TM, "12", 0, 0, "Linear", 1, ax2("Hg", "Cl", 2.25), ""),

    ("Hydroxide", IO, "10", -1, 0, "Linear", 1, diatomic("O", "H", 0.964), ""),
    ("Cyanide", IO, "11", -1, 0, "Linear", 3, diatomic("C", "N", 1.177), "Same electron count as CO and N2."),
    ("Acetylide", IO, "11", -2, 0, "Linear", 3, diatomic("C", "C", 1.20), "Ion in calcium carbide."),
    ("Nitrosonium", IO, "11", 1, 0, "Linear", 3, diatomic("N", "O", 1.063), "Bond order 3."),
    ("Dioxygenyl", IO, "11", 1, 1, "Linear", 2, diatomic("O", "O", 1.116), "Bond order 2.5."),
    ("Superoxide", IO, "11", -1, 1, "Linear", 1, diatomic("O", "O", 1.34), "Bond order 1.5, paramagnetic."),
    ("Peroxide", IO, "11", -2, 0, "Linear", 1, diatomic("O", "O", 1.49), "Bond order 1, diamagnetic."),
    ("Nitronium", IO, "11", 1, 0, "Linear", 2, ax2("N", "O", 1.15), "Electrophile in nitration."),
    ("Azide", IO, "11", -1, 0, "Linear", 2, ax2("N", "N", 1.18), ""),
    ("Cyanate", IO, "BSc", -1, 0, "Linear", [3, 1], linear(("C", 0), ("N", -1.17), ("O", 1.23)), ""),
    ("Thiocyanate", IO, "11", -1, 0, "Linear", [3, 1], linear(("C", 0), ("N", -1.16), ("S", 1.65)), "Binds through S or N (ambidentate)."),
    ("Triiodide", IO, "11", -1, 0, "Linear", 1, ax2("I", "I", 2.92), "Three lone pairs on the central atom."),
    ("Dichloroiodide", IO, "BSc", -1, 0, "Linear", 1, ax2("I", "Cl", 2.55), ""),
    ("Uranyl", IO, "BSc", 2, 0, "Linear", 2, ax2("U", "O", 1.76), "UO2 2+."),

    ("Amide ion", OX, "11", -1, 0, "Bent", 1, ax2("N", "H", 1.03, 102.0), "Very strong base."),
    ("Nitrite", OX, "11", -1, 0, "Bent", [2, 1], ax2("N", "O", 1.24, 115.0), "Both N-O bonds are equal. Ambidentate ligand."),
    ("Hydronium", OX, "10", 1, 0, "Trigonal pyramidal", 1, ax3("O", "H", 0.98, 111.0), ""),
    ("Ammonium", OX, "10", 1, 0, "Tetrahedral", 1, ax4("N", "H", 1.03), ""),
    ("Phosphonium", OX, "12", 1, 0, "Tetrahedral", 1, ax4("P", "H", 1.42), ""),
    ("Carbonate", OX, "10", -2, 0, "Trigonal planar", [2, 1, 1], ax3("C", "O", 1.29), "All three C-O bonds are equal by resonance."),
    ("Nitrate", OX, "10", -1, 0, "Trigonal planar", [2, 1, 1], ax3("N", "O", 1.25), "All three N-O bonds are equal by resonance."),
    ("Orthoborate", OX, "BSc", -3, 0, "Trigonal planar", 1, ax3("B", "O", 1.37), ""),
    ("Sulfite", OX, "10", -2, 0, "Trigonal pyramidal", [2, 1, 1], ax3("S", "O", 1.51, 106.0), "All three S-O bonds are equal."),
    ("Chlorate", OX, "12", -1, 0, "Trigonal pyramidal", [2, 2, 1], ax3("Cl", "O", 1.49, 107.0), ""),
    ("Bromate", OX, "12", -1, 0, "Trigonal pyramidal", [2, 2, 1], ax3("Br", "O", 1.65, 104.0), ""),
    ("Iodate", OX, "12", -1, 0, "Trigonal pyramidal", [2, 2, 1], ax3("I", "O", 1.81, 99.0), ""),
    ("Sulfate", OX, "10", -2, 0, "Tetrahedral", [2, 2, 1, 1], ax4("S", "O", 1.49), "All four S-O bonds are equal."),
    ("Phosphate", OX, "10", -3, 0, "Tetrahedral", [2, 1, 1, 1], ax4("P", "O", 1.54), "All four P-O bonds are equal."),
    ("Perchlorate", OX, "11", -1, 0, "Tetrahedral", [2, 2, 2, 1], ax4("Cl", "O", 1.44), "All four Cl-O bonds are equal."),
    ("Orthosilicate", OX, "11", -4, 0, "Tetrahedral", 1, ax4("Si", "O", 1.63), "Building block of silicates."),

    ("Borohydride", HI, "11", -1, 0, "Tetrahedral", 1, ax4("B", "H", 1.24), "Reducing agent in NaBH4."),
    ("Aluminium hydride ion", HI, "11", -1, 0, "Tetrahedral", 1, ax4("Al", "H", 1.62), "Reducing agent in LiAlH4."),
    ("Tetrafluoroborate", HI, "11", -1, 0, "Tetrahedral", 1, ax4("B", "F", 1.39), ""),
    ("Tetrachloroaluminate", HI, "11", -1, 0, "Tetrahedral", 1, ax4("Al", "Cl", 2.13), "Forms in Friedel-Crafts reactions."),
    ("Tetrafluoroberyllate", HI, "BSc", -2, 0, "Tetrahedral", 1, ax4("Be", "F", 1.55), ""),
    ("Tetrachloroiodate", HI, "BSc", -1, 0, "Square planar", 1, square("I", "Cl", 2.50), "Two lone pairs on iodine."),
    ("Hexafluorophosphate", HI, "11", -1, 0, "Octahedral", 1, octahedron("P", "F", 1.59), ""),
    ("Hexachlorophosphate", HI, "11", -1, 0, "Octahedral", 1, octahedron("P", "Cl", 2.14), "Present in solid PCl5."),
    ("Hexafluorosilicate", HI, "11", -2, 0, "Octahedral", 1, octahedron("Si", "F", 1.69), "SiF6 2- exists, SiCl6 2- does not."),
    ("Hexafluoroaluminate", HI, "11", -3, 0, "Octahedral", 1, octahedron("Al", "F", 1.80), "Ion in cryolite."),
    ("Hexafluoroantimonate", HI, "BSc", -1, 0, "Octahedral", 1, octahedron("Sb", "F", 1.88), "Anion of superacids."),

    ("Permanganate", MO, "10", -1, 0, "Tetrahedral", [2, 2, 2, 1], ax4("Mn", "O", 1.63), "Mn(VII), d0. Purple by charge transfer."),
    ("Manganate", MO, "12", -2, 1, "Tetrahedral", [2, 2, 1, 1], ax4("Mn", "O", 1.66), "Mn(VI), d1. Green."),
    ("Chromate", MO, "10", -2, 0, "Tetrahedral", [2, 2, 1, 1], ax4("Cr", "O", 1.65), "Cr(VI), yellow. Forms dichromate in acid."),
    ("Orthovanadate", MO, "BSc", -3, 0, "Tetrahedral", [2, 1, 1, 1], ax4("V", "O", 1.72), ""),
    ("Ferrate(VI)", MO, "12", -2, 2, "Tetrahedral", [2, 2, 1, 1], ax4("Fe", "O", 1.65), "Fe(VI), d2."),
    ("Molybdate", MO, "12", -2, 0, "Tetrahedral", [2, 2, 1, 1], ax4("Mo", "O", 1.77), ""),
    ("Perrhenate", MO, "BSc", -1, 0, "Tetrahedral", [2, 2, 2, 1], ax4("Re", "O", 1.74), ""),
    ("Pertechnetate", MO, "BSc", -1, 0, "Tetrahedral", [2, 2, 2, 1], ax4("Tc", "O", 1.72), "Used in nuclear medicine."),

    ("Dichlorocarbene (singlet)", RI, "12", 0, 0, "Bent", 1, ax2("C", "Cl", 1.716, 109.2), "Intermediate of the Reimer-Tiemann reaction. Ground state is a singlet."),
    ("Methylene (singlet)", RI, "BSc", 0, 0, "Bent", 1, ax2("C", "H", 1.107, 102.4), "Excited state with one lone pair. The triplet is the ground state."),
    ("Methylene (triplet)", RI, "BSc", 0, 2, "Bent", 1, ax2("C", "H", 1.075, 133.9), "Ground state, with two unpaired electrons."),
]


def dichromate():
    """[Cr2O7]2-: Cr-O(terminal) 1.62, Cr-O(bridge) 1.79, Cr-O-Cr 126 degrees."""
    o = np.zeros(3)
    atoms, bonds = [("O", *o)], []
    for sign in (1, -1):
        axis = np.array([sign * math.sin(R(63)), math.cos(R(63)), 0.0])
        cr = 1.79 * axis
        side = np.array([axis[1] * sign, -axis[0] * sign, 0.0])
        up = np.cross(axis, side)
        i = len(atoms)
        atoms.append(("Cr", *cr))
        bonds.append([0, i, 1])
        for k, order in zip(range(3), (2, 2, 1)):
            t = R(180 + 120 * k)
            d = -math.cos(R(109.5)) * axis + math.sin(R(109.5)) * (math.cos(t) * side + math.sin(t) * up)
            atoms.append(("O", *(cr + 1.62 * d)))
            bonds.append([i, len(atoms) - 1, order])
    return atoms, bonds


def fullerene():
    """C60 (Ih): 1.45 on the pentagon edges and 1.39 between two hexagons, as measured."""
    phi = (1 + math.sqrt(5)) / 2
    corners = [np.roll((0, a, b * phi), k) for k in range(3) for a in (1, -1) for b in (1, -1)]  # icosahedron, edge 2
    edge = 2 * 1.45 + 1.39 * 1.0  # each icosahedron edge = pentagon cut + 6-6 bond + pentagon cut
    cut = 1.45 / edge  # the pentagon edge equals the length cut off at each corner
    points = [(i, j, np.array(corners[i]) * edge / 2 * (1 - cut) + np.array(corners[j]) * edge / 2 * cut)
              for i in range(12) for j in range(12)
              if i != j and abs(np.linalg.norm(np.subtract(corners[i], corners[j])) - 2) < 1e-6]
    bonds = []
    for a, (i, j, p) in enumerate(points):
        for b in range(a + 1, len(points)):
            k, m, q = points[b]
            if (k, m) == (j, i):
                bonds.append([a, b, 2])
            elif k == i and np.linalg.norm(p - q) < 1.6:
                bonds.append([a, b, 1])
    return [("C", *p) for _i, _j, p in points], bonds


def crown(n, bond, angle):
    """Puckered Sn ring (S8 crown, S6 chair) with all bonds and angles equal."""
    radius = bond * math.sin(R(angle / 2)) / math.sin(2 * math.pi / n)
    flat = 2 * radius * math.sin(math.pi / n)
    h = math.sqrt(bond ** 2 - flat ** 2) / 2
    atoms = [("S", radius * math.cos(2 * math.pi * k / n), radius * math.sin(2 * math.pi * k / n), h * (-1) ** k) for k in range(n)]
    return atoms, [[*sorted((k, (k + 1) % n)), 1] for k in range(n)]


def phosphorus_oxide(p_o, pop, terminal=None):
    """P4O6 cage (Td), with a terminal P=O of the given length for P4O10."""
    p = p_o * math.sin(R(pop / 2)) / math.sqrt(2)
    q = p + p_o * math.cos(R(pop / 2))
    corners = [(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1)]
    atoms, bonds = [("P", *(p * np.array(c, float))) for c in corners], []
    for axis in range(3):
        for sign in (1, -1):
            pos = [0.0, 0.0, 0.0]
            pos[axis] = sign * q
            bonds += [[i, len(atoms), 1] for i, c in enumerate(corners) if c[axis] == sign]
            atoms.append(("O", *pos))
    if terminal:
        for i, c in enumerate(corners):
            bonds.append([i, len(atoms), 2])
            atoms.append(("O", *((p + terminal / math.sqrt(3)) * np.array(c, float))))
    return atoms, bonds


def flat_ring(a, b, bond, angle_at_a):
    """Six-ring A3B3 (D3h); A at 0, 120, 240 degrees. Returns atoms, bonds and both radii."""
    ra = 2 * bond * math.sin(R(120 - angle_at_a / 2)) / math.sqrt(3)
    rb = 2 * bond * math.sin(R(angle_at_a / 2)) / math.sqrt(3)
    atoms = [((a, b)[k % 2], (ra, rb)[k % 2] * math.cos(math.pi * k / 3), (ra, rb)[k % 2] * math.sin(math.pi * k / 3), 0.0) for k in range(6)]
    return atoms, [[*sorted((k, (k + 1) % 6)), 1] for k in range(6)], ra, rb


def borazine():
    atoms, bonds, rb, rn = flat_ring("B", "N", 1.436, 117.7)
    for k in range(6):
        d = (rb + 1.26, rn + 1.05)[k % 2]
        bonds.append([k, len(atoms), 1])
        atoms.append(("H", d * math.cos(math.pi * k / 3), d * math.sin(math.pi * k / 3), 0.0))
    return atoms, bonds


def phosphazene():
    atoms, bonds, rp, _rn = flat_ring("P", "N", 1.581, 118.4)
    bonds = [[i, j, 2 if j - i == 1 and i % 2 == 0 else 1] for i, j, _o in bonds]
    for k in (0, 2, 4):
        d = rp + 1.993 * math.cos(R(101.4 / 2))
        for sign in (1, -1):
            bonds.append([k, len(atoms), 1])
            atoms.append(("Cl", d * math.cos(math.pi * k / 3), d * math.sin(math.pi * k / 3), sign * 1.993 * math.sin(R(101.4 / 2))))
    return atoms, bonds


def lattice(cell, basis, repeat, limits, cutoff):
    """Cut a block out of a crystal. basis = [(symbol, fractional position)]; cell = 3x3 matrix."""
    cell = np.array(cell, float)
    atoms = []
    lo, hi = np.array(limits[0], float) - 1e-6, np.array(limits[1], float) + 1e-6
    n = [range(-repeat, repeat + 1)] * 3
    for i in n[0]:
        for j in n[1]:
            for k in n[2]:
                for s, f in basis:
                    p = np.array(f, float) + (i, j, k)
                    if (p >= lo).all() and (p <= hi).all():
                        atoms.append((s, *(p @ cell)))
    bonds = []
    for i, a in enumerate(atoms):
        for j in range(i + 1, len(atoms)):
            d = np.linalg.norm(np.array(a[1:]) - atoms[j][1:])
            if d < cutoff.get(frozenset((a[0], atoms[j][0])), 0):
                bonds.append([i, j, 1])
    return atoms, bonds


def cubic(a):
    return np.eye(3) * a


FCC = [(0, 0, 0), (.5, .5, 0), (.5, 0, .5), (0, .5, .5)]
T4 = [(.25, .25, .25), (.75, .75, .25), (.75, .25, .75), (.25, .75, .75)]


# These pieces hold more anions than cations. As neutral singlets they would have an odd number of electrons
PIECE_CHARGE = {"Sodium chloride (rock salt)": -1, "Caesium chloride": -7}


def crystals():
    f = frozenset
    hexagonal = lambda a, c: [[a, 0, 0], [-a / 2, a * math.sqrt(3) / 2, 0], [0, 0, c]]
    unit = ((0, 0, 0), (1, 1, 1))
    yield "Sodium chloride (rock salt)", "6:6 coordination. a = 5.64 Å. The piece shown has 13 Na⁺ and 14 Cl⁻, so its charge is −1.", lattice(
        cubic(5.64), [("Cl", p) for p in FCC] + [("Na", (p[0] + .5, p[1], p[2])) for p in FCC], 2, unit, {f(("Na", "Cl")): 3.0})
    yield "Caesium chloride", "8:8 coordination. a = 4.12 Å. The piece shown has 1 Cs⁺ and 8 Cl⁻, so its charge is −7.", lattice(
        cubic(4.12), [("Cl", (0, 0, 0)), ("Cs", (.5, .5, .5))], 2, unit, {f(("Cs", "Cl")): 3.7})
    yield "Zinc blende (ZnS)", "4:4 coordination. a = 5.41 Å.", lattice(
        cubic(5.41), [("S", p) for p in FCC] + [("Zn", p) for p in T4], 2, unit, {f(("Zn", "S")): 2.5})
    yield "Wurtzite (ZnS)", "4:4 coordination, hexagonal. a = 3.82, c = 6.26 Å.", lattice(
        hexagonal(3.82, 6.26), [("Zn", (1/3, 2/3, 0)), ("Zn", (2/3, 1/3, .5)), ("S", (1/3, 2/3, .375)), ("S", (2/3, 1/3, .875))],
        3, ((0, 0, 0), (2, 2, 1)), {f(("Zn", "S")): 2.5})
    yield "Fluorite (CaF2)", "8:4 coordination. a = 5.46 Å.", lattice(
        cubic(5.46), [("Ca", p) for p in FCC] + [("F", p) for p in T4] + [("F", (1 - p[0], 1 - p[1], 1 - p[2])) for p in T4],
        2, unit, {f(("Ca", "F")): 2.5})
    yield "Perovskite (CaTiO3, ideal cubic)", "Ti has 6 and Ca has 12 oxygen neighbours. a = 3.84 Å.", lattice(
        cubic(3.84), [("Ti", (0, 0, 0)), ("Ca", (.5, .5, .5)), ("O", (.5, 0, 0)), ("O", (0, .5, 0)), ("O", (0, 0, .5))],
        2, unit, {f(("Ti", "O")): 2.1})
    yield "Diamond", "Each carbon bonds to four others. a = 3.567 Å.", lattice(
        cubic(3.567), [("C", p) for p in FCC + T4], 2, unit, {f(("C",)): 1.6})
    yield "Silicon", "Diamond structure. a = 5.431 Å.", lattice(
        cubic(5.431), [("Si", p) for p in FCC + T4], 2, unit, {f(("Si",)): 2.5})
    yield "Graphite (two layers)", "Layers 3.35 Å apart, C-C 1.42 Å.", lattice(
        hexagonal(2.461, 6.708), [("C", (0, 0, .25)), ("C", (1/3, 2/3, .25)), ("C", (0, 0, .75)), ("C", (2/3, 1/3, .75))],
        5, ((0, 0, 0), (4, 4, 1)), {f(("C",)): 1.6})
    yield "Copper (fcc unit cell)", "Cubic close packing, coordination number 12. a = 3.615 Å.", lattice(
        cubic(3.615), [("Cu", p) for p in FCC], 2, unit, {f(("Cu",)): 2.7})
    yield "Iron (bcc unit cell)", "Body-centred cubic, coordination number 8. a = 2.866 Å.", lattice(
        cubic(2.866), [("Fe", (0, 0, 0)), ("Fe", (.5, .5, .5))], 2, unit, {f(("Fe",)): 2.6})
    yield "Magnesium (hcp)", "Hexagonal close packing, coordination number 12. a = 3.21, c = 5.21 Å.", lattice(
        hexagonal(3.21, 5.21), [("Mg", (1/3, 2/3, .25)), ("Mg", (2/3, 1/3, .75))], 3, ((0, 0, 0), (2, 2, 1.3)), {f(("Mg",)): 3.3})


def main():
    out = {}

    def add(name, category, level, charge, unpaired, shape, note, atoms, bonds, method):
        assert name not in out, name
        xyz = np.array([a[1:] for a in atoms], float)
        xyz -= xyz.mean(0)
        out[name] = dict(name=name, category=category, level=level, charge=charge, unpaired=unpaired, shape=shape,
                         note=note, symbols=[a[0] for a in atoms], xyz=np.round(xyz, 4).tolist(), bonds=bonds, method=method)

    for name, cat, level, charge, unpaired, shape, orders, atoms, note in DATA:
        n = len(atoms)
        if orders is None:  # P4 cage or a bridged dimer
            if n == 4:
                bonds = [[i, j, 1] for i in range(4) for j in range(i + 1, 4)]
            else:
                bonds = [[i, j, 1] for i in (0, 1) for j in (2, 3)] + [[0, 4, 1], [0, 5, 1], [1, 6, 1], [1, 7, 1]]
        else:
            orders = orders if isinstance(orders, list) else [orders] * (n - 1)
            assert len(orders) == n - 1, name
            bonds = [[0, i + 1, o] for i, o in enumerate(orders)]
        add(name, cat, level, charge, unpaired, shape, note, atoms, bonds,
            "Typical crystal bond lengths" if charge and cat != RI else "Published bond lengths and angles")
    atoms, bonds = dichromate()
    add("Dichromate", MO, "10", -2, 0, "Two tetrahedra sharing a corner", "Cr(VI), orange. Strong oxidant in acid.",
        atoms, bonds, "Typical crystal bond lengths")
    published = "Published bond lengths and angles"
    n_cat = "Simple molecules / Nitrogen compounds"
    cage = "Simple molecules / Cages and rings of main group elements"
    x = linear(("C", -0.692), ("C", 0.692), ("N", -1.853), ("N", 1.853))
    add("Cyanogen", n_cat, "BSc", 0, 0, "Linear", "", x, [[0, 1, 1], [0, 2, 3], [1, 3, 3]], published)
    x = planar_n2(1.864, [(1.142, 105.05)], [(1.217, 117.47), (1.202, 112.72)])
    add("Dinitrogen trioxide", n_cat, "11", 0, 0, "Planar", "N2O3. Planar, with a very long N-N bond.", x,
        [[0, 1, 1], [0, 2, 2], [1, 3, 2], [1, 4, 1]], published)
    x = planar_n2(1.782, [(1.190, 112.3)] * 2, [(1.190, 112.3)] * 2)
    add("Dinitrogen tetroxide", n_cat, "11", 0, 0, "Planar", "N2O4. Planar, with a long N-N bond.", x,
        [[0, 1, 1], [0, 2, 2], [0, 3, 1], [1, 4, 2], [1, 5, 1]], published)
    x = linear(("C", 0), ("C", -1.289), ("C", 1.289), ("O", -2.452), ("O", 2.452))
    add("Carbon suboxide", C2, "BSc", 0, 0, "Linear", "C3O2. Bends very easily.", x, [[0, 1, 2], [0, 2, 2], [1, 3, 2], [2, 4, 2]], published)
    add("Sulfur S8", cage, "10", 0, 0, "Crown", "Crown-shaped ring. Rhombic and monoclinic sulfur both contain it.", *crown(8, 2.055, 108.0), published)
    add("Sulfur S6", cage, "12", 0, 0, "Chair", "Chair-shaped ring.", *crown(6, 2.068, 102.6), published)
    add("Phosphorus(III) oxide", cage, "12", 0, 0, "Cage", "P4O6.", *phosphorus_oxide(1.638, 126.4), published)
    add("Phosphorus(V) oxide", cage, "11", 0, 0, "Cage", "P4O10, a strong drying agent.", *phosphorus_oxide(1.604, 123.5, 1.429), published)
    add("Borazine", cage, "11", 0, 0, "Planar ring", "Called inorganic benzene.", *borazine(), published)
    add("Phosphonitrilic chloride trimer", cage, "BSc", 0, 0, "Planar ring", "P3N3Cl6. All P-N bonds are equal.", *phosphazene(), published)
    atoms, bonds = fullerene()
    assert (len(atoms), len(bonds)) == (60, 90)
    add("Fullerene C60", "Simple molecules / Cages and rings of main group elements", "11", 0, 0, "Truncated icosahedron",
        "Buckminsterfullerene: 12 pentagons and 20 hexagons.", atoms, bonds, "Published bond lengths")
    for name, note, (atoms, bonds) in crystals():
        add(name, "Crystal structures / Pieces of common lattices", "12", PIECE_CHARGE.get(name, 0), 0, "Crystal piece",
            note + " For viewing only, not for a calculation.", atoms, bonds, "Published cell constants")
    os.makedirs(os.path.join(HERE, "build"), exist_ok=True)
    json.dump(out, open(os.path.join(HERE, "build", "simple.json"), "w"))
    print(len(out), "built", {k: len(v["symbols"]) for k, v in out.items() if "Crystal" in v["category"]})


if __name__ == "__main__":
    main()
