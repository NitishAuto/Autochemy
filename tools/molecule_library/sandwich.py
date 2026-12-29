"""Sandwich, alkene, cluster and paddlewheel compounds, built from published distances."""
import json
import math

import numpy as np

CATEGORY = "Organometallics / Sandwich and pi complexes"
MULTI = "Organometallics / Metal-metal bonds and clusters"
BRIDGED = "Coordination compounds / Metal-metal bonds and clusters"


class Build:
    def __init__(self):
        self.s, self.x, self.b = [], [], []

    def atom(self, symbol, pos, *bonds):
        """Add an atom; bonds = (index, order) pairs."""
        self.s.append(symbol)
        self.x.append(np.array(pos, float))
        k = len(self.s) - 1
        for j, order in bonds:
            self.b.append([j, k, order])
        return k

    def carbonyl(self, metals, pos, co=1.145):
        """Terminal or bridging CO at pos; the C-O axis points away from the metals."""
        metals = metals if isinstance(metals, (list, tuple)) else [metals]
        away = np.array(pos) - np.mean([self.x[m] for m in metals], axis=0)
        c = self.atom("C", pos, *((m, 1) for m in metals))
        self.atom("O", np.array(pos) + co * away / np.linalg.norm(away), (c, 3 if len(metals) == 1 else 2))

    def ring(self, metal, n, r_mc, axis, phase=0.0, cc=1.42, ch=1.08):
        """Flat CnHn ring bound face-on; axis points from the metal to the ring centre."""
        axis = np.array(axis, float) / np.linalg.norm(axis)
        ref = np.array([1.0, 0, 0]) if abs(axis[0]) < 0.9 else np.array([0, 1.0, 0])
        u = np.cross(axis, ref)
        u /= np.linalg.norm(u)
        v = np.cross(axis, u)
        r = cc / (2 * math.sin(math.pi / n))
        centre = self.x[metal] + axis * math.sqrt(r_mc ** 2 - r ** 2)
        idx = []
        for k in range(n):
            t = 2 * math.pi * k / n + phase
            d = math.cos(t) * u + math.sin(t) * v
            idx.append(self.atom("C", centre + r * d, (metal, 1)))
            self.atom("H", centre + (r + ch) * d, (idx[-1], 1))
        for k in range(n):
            self.b.append([idx[k], idx[(k + 1) % n], 1])


def tilt(deg, turn=0.0):
    """Unit vector at ``deg`` from the z axis, turned about it."""
    a, t = math.radians(deg), math.radians(turn)
    return np.array([math.sin(a) * math.cos(t), math.sin(a) * math.sin(t), math.cos(a)])


def sandwich(metal, n, r_mc, staggered, cc=1.42):
    m = Build()
    m.atom(metal, (0, 0, 0))
    m.ring(0, n, r_mc, (0, 0, 1), 0.0, cc)
    # u and v of the lower ring are mirrored, so the same phase would not always be eclipsed
    m.ring(0, n, r_mc, (0, 0, -1), 0.0, cc)
    top = [m.x[i] for i in range(1, 1 + 2 * n, 2)]
    low = m.x[1 + 2 * n]
    gap = min((math.atan2(low[1], low[0]) - math.atan2(p[1], p[0])) % (2 * math.pi / n) for p in top)
    turn = -gap + (math.pi / n if staggered else 0)
    c, s = math.cos(turn), math.sin(turn)
    for i in range(1 + 2 * n, len(m.x)):
        x, y, z = m.x[i]
        m.x[i] = np.array([c * x - s * y, s * x + c * y, z])
    return m


def bent(metal, r_mc, r_cl, cp_cp, cl_cl):
    """Cp2MCl2 with the two rings in one plane and the chlorides in the other."""
    m = Build()
    m.atom(metal, (0, 0, 0))
    m.ring(0, 5, r_mc, tilt(cp_cp / 2, 0), 0.0)
    m.ring(0, 5, r_mc, tilt(cp_cp / 2, 180), 0.0)
    for turn in (90, 270):
        m.atom("Cl", -r_cl * tilt(cl_cl / 2, turn), (0, 1))
    return m


def piano_stool(metal, n, r_mc, r_co, legs, leg_angle, cc=1.42):
    """CnHn ring on top of a metal with CO legs; leg_angle is measured from the ring axis."""
    m = Build()
    m.atom(metal, (0, 0, 0))
    m.ring(0, n, r_mc, (0, 0, 1), math.pi / 6 if n == 6 else 0.0, cc)
    for k in range(legs):
        m.carbonyl(0, r_co * tilt(leg_angle, 360 * k / legs))
    return m


def zeise():
    """[PtCl3(C2H4)]-: the C=C bond stands perpendicular to the plane (neutron structure)."""
    m = Build()
    m.atom("Pt", (0, 0, 0))
    m.atom("Cl", (-2.34, 0, 0), (0, 1))
    m.atom("Cl", (0, 2.30, 0), (0, 1))
    m.atom("Cl", (0, -2.30, 0), (0, 1))
    a = m.atom("C", (2.022, 0, 0.6875), (0, 1))
    b = m.atom("C", (2.022, 0, -0.6875), (0, 1), (a, 2))
    for c, sign in ((a, 1), (b, -1)):
        for y in (1, -1):
            m.atom("H", (2.022 + 0.20, y * 0.92, sign * (0.6875 + 0.53)), (c, 1))
    return m


def paddlewheel(metal, r_mm, r_mo, axial):
    """M2(O2CCH3)4 with optional axial water oxygen distance. Angle O-C-O 125 degrees, C-O 1.26."""
    m = Build()
    m.atom(metal, (0, 0, r_mm / 2))
    m.atom(metal, (0, 0, -r_mm / 2), (0, 1))
    half = 1.26 * math.sin(math.radians(62.5))  # half the O...O distance
    x_o = math.sqrt(r_mo ** 2 - (half - r_mm / 2) ** 2)
    x_c = x_o + 1.26 * math.cos(math.radians(62.5))
    for turn in range(4):
        c, s = [(1, 0), (0, 1), (-1, 0), (0, -1)][turn]
        o1 = m.atom("O", (c * x_o, s * x_o, half), (0, 1))
        o2 = m.atom("O", (c * x_o, s * x_o, -half), (1, 1))
        k = m.atom("C", (c * x_c, s * x_c, 0), (o1, 2), (o2, 1))
        me = m.atom("C", (c * (x_c + 1.50), s * (x_c + 1.50), 0), (k, 1))
        for h in range(3):
            t = math.radians(90 + 120 * h)
            side, up = 1.03 * math.cos(t), 1.03 * math.sin(t)
            r = x_c + 1.50 + 0.36
            m.atom("H", (c * r - s * side, s * r + c * side, up), (me, 1))
    if axial:
        for sign, k in ((1, 0), (-1, 1)):
            z = sign * (r_mm / 2 + axial)
            o = m.atom("O", (0, 0, z), (k, 1))
            for y in (1, -1):
                m.atom("H", (y * 0.55, y * 0.55, z + sign * 0.55), (o, 1))
    return m


def mn2co10():
    m = Build()
    m.atom("Mn", (0, 0, 1.45))
    m.atom("Mn", (0, 0, -1.45), (0, 1))
    for k, sign in ((0, 1), (1, -1)):
        m.carbonyl(k, (0, 0, sign * (1.45 + 1.81)))
        for q in range(4):
            t = math.radians(90 * q + (45 if k else 0))
            m.carbonyl(k, (1.855 * math.cos(t), 1.855 * math.sin(t), sign * (1.45 - 0.11)))
            # the C-O axis should follow the M-C bond, which carbonyl() already does
    return m


def fe2co9():
    """Fe-Fe 2.52, three bridging CO (Fe-C 2.02) and six terminal CO (Fe-C 1.84)."""
    m = Build()
    m.atom("Fe", (0, 0, 1.26))
    m.atom("Fe", (0, 0, -1.26), (0, 1))
    r = math.sqrt(2.02 ** 2 - 1.26 ** 2)
    for q in range(3):
        t = math.radians(120 * q)
        m.carbonyl([0, 1], (r * math.cos(t), r * math.sin(t), 0), 1.17)
    for k, sign in ((0, 1), (1, -1)):
        for q in range(3):
            d = tilt(57, 120 * q + 60)
            m.carbonyl(k, np.array([0, 0, sign * 1.26]) + 1.84 * d * [1, 1, sign])
    return m


def triangle(metal, r_mm, r_ax, r_eq):
    """M3(CO)12, D3h: each metal has two axial and two equatorial CO."""
    m = Build()
    r = r_mm / math.sqrt(3)
    for q in range(3):
        t = math.radians(120 * q)
        m.atom(metal, (r * math.cos(t), r * math.sin(t), 0), *((j, 1) for j in range(q)))
    for q in range(3):
        t = 120 * q
        for sign in (1, -1):
            m.carbonyl(q, m.x[q] + [0, 0, sign * r_ax])
            e = math.radians(t + sign * 51)
            m.carbonyl(q, m.x[q] + r_eq * np.array([math.cos(e), math.sin(e), 0]))
    return m


def re2cl8():
    m = Build()
    m.atom("Re", (0, 0, 1.12))
    m.atom("Re", (0, 0, -1.12), (0, 3))
    a = math.radians(180 - 103.7)
    for k, sign in ((0, 1), (1, -1)):
        for q in range(4):
            t = math.pi / 2 * q
            m.atom("Cl", (2.32 * math.sin(a) * math.cos(t), 2.32 * math.sin(a) * math.sin(t), sign * (1.12 + 2.32 * math.cos(a))), (k, 1))
    return m


def fe4s4():
    """[Fe4S4(SCH3)4]2-: Fe-Fe 2.75, Fe-S 2.29, Fe-SMe 2.26."""
    m = Build()
    corners = np.array([(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1)], float)
    f = 2.75 / (2 * math.sqrt(2))
    # S on the opposite corners: |f*(1,1,1) - g*(1,1,-1)|... solved for Fe-S = 2.29
    g = max(np.roots([3, -2 * f, 3 * f * f - 2.29 ** 2]).real)
    fe = [m.atom("Fe", f * c) for c in corners]
    for i in range(4):
        s = -g * corners[i]
        m.atom("S", s, *((fe[j], 1) for j in range(4) if j != i))
    for i in range(4):
        axis = corners[i] / math.sqrt(3)
        s = m.atom("S", f * corners[i] + 2.26 * axis, (fe[i], 1))
        side = np.cross(axis, [0, 0, 1.0])
        side /= np.linalg.norm(side)
        bend = math.radians(76)
        d = math.cos(bend) * axis + math.sin(bend) * side
        c = m.atom("C", m.x[s] + 1.82 * d, (s, 1))
        p = np.cross(d, axis)
        p /= np.linalg.norm(p)
        q = np.cross(d, p)
        for h in range(3):
            t = math.radians(120 * h)
            m.atom("H", m.x[c] + 0.36 * d + 1.03 * (math.cos(t) * q + math.sin(t) * p), (c, 1))
    return m


def al2me6():
    """Al2(CH3)6: Al...Al 2.61, Al-C(terminal) 1.96, Al-C(bridge) 2.14."""
    from simple import bridged_dimer
    m = Build()
    heavy = bridged_dimer("Al", "C", 1.96, 118, 2.14, 2.61)
    links = {2: (0, 1), 3: (0, 1), 4: (0,), 5: (0,), 6: (1,), 7: (1,)}
    for k, (s, *p) in enumerate(heavy):
        m.atom(s, p, *((j, 1) for j in links.get(k, ())))
    for k in range(2, 8):
        away = m.x[k] - np.mean([m.x[j] for j in links[k]], axis=0)
        away /= np.linalg.norm(away)
        side = np.cross(away, [0.0, 1.0, 0.0] if abs(away[2]) > 0.9 else [0, 0, 1.0])
        side /= np.linalg.norm(side)
        up = np.cross(away, side)
        for h in range(3):
            t = math.radians(120 * h + 90)
            m.atom("H", m.x[k] + 0.36 * away + 1.03 * (math.cos(t) * side + math.sin(t) * up), (k, 1))
    return m


def table():
    """name, category, level, charge, unpaired, shape, note, build, atoms that may relax ('H' or '')."""
    yield "Ferrocene (eclipsed)", CATEGORY, "12", 0, 0, "Sandwich", "18 electrons. Eclipsed D5h form, the most stable one in the gas phase.", sandwich("Fe", 5, 2.064, False), ""
    yield "Ferrocene (staggered)", CATEGORY, "BSc", 0, 0, "Sandwich", "Staggered D5d form, only slightly higher in energy.", sandwich("Fe", 5, 2.064, True), ""
    yield "Cobaltocene", CATEGORY, "BSc", 0, 1, "Sandwich", "19 electrons, easily oxidised.", sandwich("Co", 5, 2.119, False), ""
    yield "Nickelocene", CATEGORY, "BSc", 0, 2, "Sandwich", "20 electrons, two unpaired.", sandwich("Ni", 5, 2.196, False), ""
    yield "Chromocene", CATEGORY, "MSc", 0, 2, "Sandwich", "16 electrons, two unpaired.", sandwich("Cr", 5, 2.169, False), ""
    yield "Vanadocene", CATEGORY, "MSc", 0, 3, "Sandwich", "15 electrons, three unpaired.", sandwich("V", 5, 2.280, False), ""
    yield "Ruthenocene", CATEGORY, "MSc", 0, 0, "Sandwich", "18 electrons, eclipsed.", sandwich("Ru", 5, 2.186, False), ""
    yield "Bis(benzene)chromium", CATEGORY, "12", 0, 0, "Sandwich", "18 electrons, eclipsed D6h.", sandwich("Cr", 6, 2.142, False), ""
    yield "Uranocene", CATEGORY, "MSc", 0, 2, "Sandwich", "Two flat C8H8 2- rings around U(IV).", sandwich("U", 8, 2.647, False, 1.39), ""
    yield "Titanocene dichloride", CATEGORY, "BSc", 0, 0, "Bent sandwich", "[TiCl2(C5H5)2], Ti(IV), 16 electrons.", bent("Ti", 2.37, 2.36, 131, 94.5), ""
    yield "Zirconocene dichloride", CATEGORY, "MSc", 0, 0, "Bent sandwich", "Parent of Kaminsky polymerisation catalysts.", bent("Zr", 2.49, 2.44, 129, 97), ""
    yield "(Benzene)tricarbonylchromium", CATEGORY, "BSc", 0, 0, "Piano stool", "[Cr(CO)3(C6H6)], 18 electrons.", piano_stool("Cr", 6, 2.23, 1.84, 3, 125, 1.41), ""
    yield "Cymantrene", CATEGORY, "MSc", 0, 0, "Piano stool", "[Mn(CO)3(C5H5)], 18 electrons.", piano_stool("Mn", 5, 2.14, 1.79, 3, 124), ""
    yield "(Cyclobutadiene)tricarbonyliron", CATEGORY, "MSc", 0, 0, "Piano stool", "[Fe(CO)3(C4H4)]. The metal stabilises a square cyclobutadiene.", piano_stool("Fe", 4, 2.05, 1.79, 3, 120, 1.45), ""
    yield "Zeise's salt anion", CATEGORY, "12", -1, 0, "Square planar", "[PtCl3(C2H4)]-, the first organometallic compound (1827). C=C stands upright to the plane.", zeise(), ""
    yield "[Mn2(CO)10]", MULTI, "12", 0, 0, "Two octahedra", "Mn-Mn single bond of 2.90 Å, no bridging CO, staggered.", mn2co10(), ""
    yield "[Fe2(CO)9]", MULTI, "12", 0, 0, "Bridged dimer", "Three bridging and six terminal CO. The Fe-Fe bond is still debated.", fe2co9(), ""
    yield "[Ru3(CO)12]", MULTI, "MSc", 0, 0, "Metal triangle", "D3h, no bridging CO.", triangle("Ru", 2.85, 1.94, 1.92), ""
    yield "[Os3(CO)12]", MULTI, "MSc", 0, 0, "Metal triangle", "D3h, no bridging CO.", triangle("Os", 2.88, 1.95, 1.91), ""
    yield "Trimethylaluminium dimer", MULTI, "BSc", 0, 0, "Two bridging CH3", "[Al2(CH3)6], three-centre two-electron Al-C-Al bonds.", al2me6(), "H"
    yield "[Re2Cl8]2-", BRIDGED, "MSc", -2, 0, "Eclipsed dimer", "Re-Re quadruple bond of 2.24 Å (drawn as three lines).", re2cl8(), ""
    yield "Copper(II) acetate dimer", BRIDGED, "BSc", 0, 0, "Paddlewheel", "[Cu2(CH3COO)4(H2O)2]. The two d9 centres couple antiferromagnetically, so the ground state is a singlet.", paddlewheel("Cu", 2.62, 1.97, 2.16), ""
    yield "Chromium(II) acetate dimer", BRIDGED, "MSc", 0, 0, "Paddlewheel", "[Cr2(CH3COO)4(H2O)2] with a Cr-Cr quadruple bond of 2.36 Å.", paddlewheel("Cr", 2.36, 2.02, 2.27), ""
    yield "Molybdenum(II) acetate dimer", BRIDGED, "MSc", 0, 0, "Paddlewheel", "[Mo2(CH3COO)4] with a Mo-Mo quadruple bond of 2.09 Å.", paddlewheel("Mo", 2.09, 2.12, None), ""
    yield "Iron-sulfur cubane model", BRIDGED, "MSc", -2, 0, "Cubane cluster", "[Fe4S4(SCH3)4]2-, model of ferredoxins. Antiferromagnetic coupling gives a singlet.", fe4s4(), ""


def extra():
    from complexes import finish
    out = {}
    for name, cat, level, charge, unpaired, shape, note, m, relax in table():
        fixed = [i for i, s in enumerate(m.s) if s != relax]
        out[name] = finish(name, cat, level, note, shape, m.s, m.x, m.b, charge, unpaired, fixed, bool(relax))
        out[name]["method"] = "Published distances, idealised symmetry"
    return out


if __name__ == "__main__":
    for k, v in extra().items():
        print(k, len(v["symbols"]))
