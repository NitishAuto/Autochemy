"""Pasted geometries are read correctly, or refused with a reason. Never misread."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from modules import input_creator as ic
from modules import mol_editor_engine as eng

WATER = [("O", 0.0, 0.0, 0.1), ("H", 0.0, 0.76, -0.5), ("H", 0.0, -0.76, -0.5)]
FROZEN = "O -1 0.0 0.0 0.1\nH 0 0.0 0.76 -0.5\nH 0 0.0 -0.76 -0.5\n"
JOB = "%chk=a.chk\n# B3LYP/6-31G* opt{units}\n\nTitle\n\n0 1\n{rows}\n"
B = eng.BOHR_TO_ANG


def close(rows, want, scale=1.0):
    assert [r[0] for r in rows] == [w[0] for w in want]
    for r, w in zip(rows, want):
        assert [float(v) for v in r[1:4]] == pytest.approx([v * scale for v in w[1:]], abs=1e-6)


def read_both(text, want, scale=1.0, hint=""):
    close(eng.parse_structure_text(text, hint)[0][-1][1], want, scale)
    close(ic._normalize_geometry_raw(text), want, scale)
    close(ic._geom_lines_to_coord_rows(text), want, scale)


@pytest.mark.parametrize("text", [
    FROZEN, "0 1\n" + FROZEN, JOB.format(units="", rows=FROZEN),
    JOB.format(units="", rows=FROZEN.replace("-0.5\n", "-0.5 L\n").replace("0.1\n", "0.1 H\n")),
    "O 0.0 0.0 0.1\nH 0.0 0.76 -0.5\nH 0.0 -0.76 -0.5\n",
    "3\nwater\nO 0.0 0.0 0.1\nH 0.0 0.76 -0.5\nH 0.0 -0.76 -0.5\n",
    "3\n0 1\nO 0.0 0.0 0.1\nH 0.0 0.76 -0.5\nH 0.0 -0.76 -0.5\n",
    "3\ncharges\nO 0.0 0.0 0.1 -0.8\nH 0.0 0.76 -0.5 0.4\nH 0.0 -0.76 -0.5 0.4\n",
    "O 0.0 0.0 0.1 -0.8\nH 0.0 0.76 -0.5 0.4\nH 0.0 -0.76 -0.5 0.4\n",
    "! B3LYP Opt\n# taken from a file in bohr\n* xyz 0 1\nO 0.0 0.0 0.1\nH 0.0 0.76 -0.5\nH 0.0 -0.76 -0.5\n*\n",
])
def test_same_water(text):
    read_both(text, WATER)


@pytest.mark.parametrize("units", [" units=au", " Units=(AU)", " units=(bohr,rad)", " units(au)"])
def test_gaussian_bohr(units):
    read_both(JOB.format(units=units, rows=FROZEN), WATER, B)


def test_gaussian_angstrom_stays():
    read_both(JOB.format(units=" units=(ang,deg)", rows=FROZEN), WATER)


@pytest.mark.parametrize("head", ["! B3LYP Opt Bohrs\n* xyz 0 1", "%coords\n Units Bohrs\nend\n* xyz 0 1"])
def test_orca_bohr(head):
    read_both(head + "\nO 0.0 0.0 0.1\nH 0.0 0.76 -0.5\nH 0.0 -0.76 -0.5\n*\n", WATER, B)


def test_integer_x_with_extra_column_is_not_a_freeze_code():
    read_both("H 0 0 1 0.5\nH 0 0 2 0.5\n", [("H", 0, 0, 1), ("H", 0, 0, 2)])


def test_atom_types_and_isotopes():
    rows = eng.parse_structure_text("0 1\nC(Iso=13) 0.0 0.0 0.0\nC-CT--0.1 0 0.0 0.0 1.5\n6 0.0 0.0 3.0\n")[0][0][1]
    close(rows, [("C", 0, 0, 0), ("C", 0, 0, 1.5), ("C", 0, 0, 3.0)])


@pytest.mark.parametrize("text", [
    "O\nH 1 0.96\nH 1 0.96 2 104.5\n", "O\nH 1 r\nH 1 r 2 a\n\nr=0.96\na=104.5\n", "O1\nH2 O1 0.96\nH3 O1 0.96 H2 104.5\n",
    JOB.format(units="", rows="O\nH 1 0.96\nH 1 0.96 2 104.5\n"),
    "! B3LYP\n* int 0 1\nO 0 0 0 0.0 0.0 0.0\nH 1 0 0 0.96 0.0 0.0\nH 1 2 0 0.96 104.5 0.0\n*\n",
    "O 0 0 0 0.0 0.0 0.0\nH 1 0 0 0.96 0.0 0.0\nH 1 2 0 0.96 104.5 0.0\n",
    "$coord frac\n0.0 0.0 0.0 cu\n0.5 0.5 0.0 cu\n$end\n",
])
def test_refused(text):
    with pytest.raises(eng.GeometryTextError):
        eng.parse_structure_text(text)
    assert ic._normalize_geometry_raw(text) == []
    assert ic._geom_lines_to_coord_rows(text) == []


def test_turbomole_bohr_still_read():
    close(eng.parse_structure_text("$coord\n0.0 0.0 2.0 o\n$end\n")[0][0][1], [("O", 0, 0, 2.0)], B)


@pytest.mark.parametrize("time, want", [("03-00:00:00", "72:00:00"), ("1-12:30:00", "36:30:00"), ("2-06", "54:00:00"),
                                        ("24:00:00", "24:00:00")])
def test_pbs_time(time, want):
    assert ic._script_time(time, ic.PBS_TEMPLATE) == want
    assert ic._script_time(time, ic.SLURM_TEMPLATE) == time
