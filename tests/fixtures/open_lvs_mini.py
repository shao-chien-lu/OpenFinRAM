"""Draw a five-inverter macro for tests/check_open_lvs.py.  KLayout runs this:

    klayout -b -r open_lvs_mini.py -rd cells=asap7.gds -rd out=mini.gds -rd fault=none

    ctrl    two rows of two released inverters, A -> B and C -> D.  Like an
            OpenROAD block its pins are on the pin purpose alone, its rails
            have no labels, and the two rows' rails do not touch.
    leaf    one inverter in a cell that has no counterpart to compare with.
    mini    in -> ctrl.A, ctrl.B -> leaf -> ctrl.C, ctrl.D -> out, and the
            straps that join the two rows' rails.

`fault` leaves out or adds one wire: open (ctrl.B to the leaf), short (out to
VDD) or split (the VDD strap).  LVS alone looks at this: it breaks DRC rules.
"""

import pya

layout = pya.Layout()
layout.read(cells)  # noqa: F821  (klayout -rd)
inverter = layout.cell("INVx1_ASAP7_75t_R").cell_index()
METAL = {1: 19, 2: 20, 3: 30, 4: 40}
VIA = {1: 21, 2: 25, 3: 35}  # by the lower metal


def box(cell, layer, x0, y0, x1, y1, purpose=0):
    cell.shapes(layout.layer(layer, purpose)).insert(pya.DBox(x0, y0, x1, y1))


def wire(cell, metal, *corners, purpose=0):
    box(cell, METAL[metal], *corners, purpose=purpose)


def via(cell, x, y, lower, upper=None):
    """18 nm cuts from metal `lower` up to `upper`, and the metals between."""
    upper = upper or lower + 1
    for metal in range(lower, upper):
        box(cell, VIA[metal], x, y, x + 0.018, y + 0.018)
        if metal > lower:
            wire(cell, metal, x, y, x + 0.018, y + 0.018)


def label(cell, metal, text, x, y):
    cell.shapes(layout.layer(METAL[metal], 251)).insert(pya.DText(text, x, y))


def place(cell, child, x, y):
    cell.insert(pya.DCellInstArray(child, pya.DTrans(pya.DVector(x, y))))


ctrl = layout.create_cell("ctrl")
for y, first, second in ((0, "A", "B"), (0.54, "C", "D")):
    place(ctrl, inverter, 0, y)
    place(ctrl, inverter, 0.162, y)
    wire(ctrl, 2, 0.126, y + 0.18, 0.198, y + 0.198)  # Y of one to A of the next
    via(ctrl, 0.126, y + 0.18, 1)
    via(ctrl, 0.18, y + 0.18, 1)
    via(ctrl, 0.018, y + 0.06, 1)
    wire(ctrl, 2, -0.1, y + 0.06, 0.036, y + 0.078, purpose=251)
    label(ctrl, 2, first, -0.09, y + 0.069)
    via(ctrl, 0.288, y + 0.09, 1)
    wire(ctrl, 2, 0.288, y + 0.09, 0.42, y + 0.108, purpose=251)
    label(ctrl, 2, second, 0.41, y + 0.099)

leaf = layout.create_cell("leaf_v1")
place(leaf, inverter, 0, 0)

mini = layout.create_cell("mini")
place(mini, ctrl.cell_index(), 0, 0)
place(mini, leaf.cell_index(), 0.5, 0)
wire(mini, 2, -0.2, 0.06, -0.05, 0.078)
label(mini, 2, "in", -0.19, 0.069)
wire(mini, 2, 0.40, 0.63, 0.5, 0.648)
label(mini, 2, "out", 0.49, 0.639)
if fault != "open":  # noqa: F821
    wire(mini, 2, 0.40, 0.09, 0.536, 0.108)
via(mini, 0.518, 0.09, 1)
# The leaf's output over the top to ctrl.C, up M3, along M4 and down M3.
via(mini, 0.626, 0.15, 1, 3)
wire(mini, 3, 0.626, 0.15, 0.644, 0.958)
wire(mini, 4, -0.1, 0.94, 0.644, 0.958)
via(mini, 0.626, 0.94, 3)
via(mini, -0.1, 0.94, 3)
wire(mini, 3, -0.1, 0.6, -0.082, 0.958)
via(mini, -0.1, 0.6, 2)
# Supplies: M1 to the leaf, M2 straps from row to row.
wire(mini, 1, 0.32, 0.261, 0.51, 0.279)
wire(mini, 1, 0.32, -0.009, 0.51, 0.009)
via(mini, 0.06, 0.261, 1)
wire(mini, 2, 0.06, 0.261, 0.078, 0.279 if fault == "split" else 0.819)  # noqa: F821
via(mini, 0.06, 0.801, 1)
label(mini, 2, "vdd!", 0.069, 0.27)
via(mini, 0.22, -0.009, 1)
via(mini, 0.22, 0.531, 1)
wire(mini, 2, 0.22, -0.009, 0.238, 0.549)
label(mini, 2, "vss", 0.229, 0)
if fault == "short":  # noqa: F821
    wire(mini, 2, 0.06, 0.63, 0.5, 0.648)

options = pya.SaveLayoutOptions()
options.select_cell(mini.cell_index())
layout.write(out, options)  # noqa: F821
