#!/usr/bin/env python3
"""LVS that passes a wrong layout is worse than none: scripts/open_lvs.py both ways.

    check_open_lvs.py          released standard cells and a small wired macro
                               (fixtures/open_lvs_mini.py), right and wrong
    check_open_lvs.py --tech   the generated IO blocks and wordline slices of
                               tech/gds against their netlists in tech/spice

Needs the klayout program only.  Exits 77 (skip) without it, or without the
generated libraries.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import open_lvs  # noqa: E402

GDS = REPO / "tech/gds/asap7sc7p5t_28_R_220121a.gds"
CDL = REPO / "tech/cdl/asap7sc7p5t_28_R.cdl"
MINI = f"""
.INCLUDE "{CDL}"
.SUBCKT leaf A Y VDD VSS
X0 A VDD VSS Y INVx1_ASAP7_75t_R
.ENDS
.SUBCKT ctrl A B C D VDD VSS
X0 A VDD VSS n0 INVx1_ASAP7_75t_R
X1 n0 VDD VSS B INVx1_ASAP7_75t_R
X2 C VDD VSS n1 INVx1_ASAP7_75t_R
X3 n1 VDD VSS
+ D INVx1_ASAP7_75t_R
.ENDS
.SUBCKT mini in out vdd vss
Xctrl in b c out vdd vss ctrl
Xleaf b c vdd vss leaf
.ENDS
"""


def check(condition: bool, what: str) -> None:
    if not condition:
        raise AssertionError(what)


def library_cell(scratch: Path, name: str, excused: bool = False) -> None:
    """The released GDS and CDL agree, but for the order of a series stack in some."""
    cell = f"{name}_ASAP7_75t_R"
    verdict = open_lvs.run_lvs(GDS, open_lvs.read_spice(CDL), cell, scratch)
    check(verdict["matched"], open_lvs.describe(verdict))
    check(verdict["series_order_cells"] == ([cell] if excused else []), f"excused {verdict['series_order_cells']}")


def wrong_cell(scratch: Path, name: str, old: str, new: str) -> None:
    """The cell's netlist with one thing changed must not match."""
    cell = f"{name}_ASAP7_75t_R"
    netlist = open_lvs.subcircuits(open_lvs.read_spice(CDL))[cell.upper()]
    changed = [statement.replace(old, new) for statement in netlist]
    check(changed != netlist, f"{old} is not in {cell}")
    verdict = open_lvs.run_lvs(GDS, changed, cell, scratch)
    check(not verdict["matched"], f"{cell} matched a netlist with {new} for {old}")
    check(not verdict["series_order_cells"], "excused a cell that is not equivalent")


def mini(scratch: Path, fault: str) -> dict:
    gds, netlist = scratch / "mini.gds", scratch / "mini.sp"
    open_lvs.klayout(REPO / "tests/fixtures/open_lvs_mini.py", scratch / "draw.log", 60, [gds],
                     cells=str(GDS), out=str(gds), fault=fault)
    netlist.write_text(MINI)
    return open_lvs.run_lvs(gds, open_lvs.read_spice(netlist), "mini", scratch, keep=("ctrl",))


def good_macro(scratch: Path) -> None:
    """Pins on the pin purpose conduct, and rails the parent straps are one supply."""
    verdict = mini(scratch, "none")
    check(verdict["matched"] and not verdict["circuits"], open_lvs.describe(verdict))


def open_net(scratch: Path) -> None:
    verdict = mini(scratch, "open")
    pins = {c["layout"]: c["unconnected_pins"] for c in verdict["circuits"]}
    check(not verdict["matched"] and pins.get("ctrl") == ["B"], open_lvs.describe(verdict))


def shorted_ports(scratch: Path) -> None:
    verdict = mini(scratch, "short")
    check(not verdict["matched"] and verdict["shorted_ports"] == [["OUT", "VDD"]], open_lvs.describe(verdict))


def split_supply(scratch: Path) -> None:
    """Rails that only the well joins are not connected."""
    verdict = mini(scratch, "split")
    split = {c["layout"]: c["split_supplies"] for c in verdict["circuits"]}
    check(not verdict["matched"] and split.get("ctrl") == {"VDD": 2}, open_lvs.describe(verdict))


def bad_netlists(scratch: Path) -> None:
    """A netlist LVS cannot use stops it, rather than narrowing what is compared."""
    for text, says in (
        (".SUBCKT x A\nX0 A gone\n.ENDS", "no subcircuit GONE"),
        (".SUBCKT x A VSS\nM0 A A VSS A nmos_rvt nfin=1\n.ENDS", "body is on A"),
        (".SUBCKT x A VSS\nM0 A A VSS VSS nmos_rvt w=27n\n.ENDS", "nfin"),
        (".SUBCKT x A VSS\nM0 A A VSS\n.ENDS", "nfin"),
        ('.INCLUDE "gone.sp"', "cannot read"),
    ):
        path = scratch / "bad.sp"
        path.write_text(text + "\n")
        try:
            open_lvs.reference(open_lvs.read_spice(path), "x")
        except open_lvs.LvsError as error:
            check(says in str(error), f"{error} does not say {says!r}")
        else:
            raise AssertionError(f"accepted {text!r}")


def exit_statuses(scratch: Path) -> None:
    """0 and 1 are verdicts; a run that fails, even by a bug, must not look like one."""
    (scratch / "file").touch()
    wrong = scratch / "wrong.sp"
    wrong.write_text(CDL.read_text().replace("nfin=3", "nfin=2"))
    for expected, netlist, out in ((0, CDL, "right"), (1, wrong, "wrong"), (2, scratch / "gone.sp", "gone"),
                                   (2, CDL, "file")):
        run = subprocess.run([sys.executable, open_lvs.__file__, "--gds", GDS, "--netlist", netlist,
                              "--cell", "INVx1_ASAP7_75t_R", "--out", scratch / out], capture_output=True, text=True)
        check(run.returncode == expected, f"{out}: exit {run.returncode}, not {expected}\n{run.stdout}{run.stderr}")


def tech_cell(scratch: Path, library: str, cell: str) -> None:
    statements = open_lvs.read_spice(REPO / f"tech/spice/{library}.sp")
    verdict = open_lvs.run_lvs(REPO / f"tech/gds/{library}.gds", statements, cell, scratch)
    check(verdict["matched"], open_lvs.describe(verdict))


BASIC = {
    **{name: (library_cell, name) for name in ("INVx1", "NAND2xp33", "DFFHQNx1")},
    **{name: (library_cell, name, True) for name in ("AO21x1", "OAI21x1", "AOI211xp5")},
    "INVx1 one fin short": (wrong_cell, "INVx1", "nfin=3", "nfin=2"),
    "NAND2xp33 with one gate on the wrong input": (wrong_cell, "NAND2xp33", "MM1 Y B", "MM1 Y A"),
    "mini": (good_macro,),
    "mini, an open": (open_net,),
    "mini, a short": (shorted_ports,),
    "mini, a supply split": (split_supply,),
    "unusable netlists": (bad_netlists,),
    "exit statuses": (exit_statuses,),
}
# Not iocol_sram_6t: the block above it in a stack finishes its top VSS rail.
TECH = {
    f"{library} {cell}": (tech_cell, library, cell)
    for library, cells in {
        "sram_8t_iocolumn": ("iocol_sram_8t_a", "iocol_sram_8t_b", "iocol_sram_8t_b2"),
        "sram_6t_iocolumn": ("iocol_sram_6t_x8", "iocol_sram_6t_x16"),
        "sram_8t_wl_slices": ("wl_slice_nand4n2p_inv2n2p", "wl_slice_nand4n2p_inv4n4p",
                              "wl_slice_nand4n2p_inv9n9p", "wl_slice_nand8n4p_inv9n9p_8n8p"),
    }.items()
    for cell in cells
}


def main() -> int:
    cases = TECH if "--tech" in sys.argv[1:] else BASIC
    try:
        open_lvs.find_klayout()
    except open_lvs.LvsError as error:
        print(f"SKIP: {error}")
        return 77
    missing = {library for _, library, _ in TECH.values() if not (REPO / f"tech/gds/{library}.gds").is_file()}
    if cases is TECH and missing:
        print(f"SKIP: not generated (build the tech_gds target): {', '.join(sorted(missing))}")
        return 77

    scratch = Path(tempfile.mkdtemp(prefix="open_lvs_"))
    try:
        with ThreadPoolExecutor(4) as pool:
            running = {}
            for index, (name, (function, *arguments)) in enumerate(cases.items()):
                (scratch / str(index)).mkdir()
                running[name] = pool.submit(function, scratch / str(index), *arguments)
            failed = 0
            for name, future in running.items():
                error = future.exception()
                failed += error is not None
                print(f"{'FAIL' if error else 'ok'}: {name}" + (f"\n{error}" if error else ""), flush=True)
    finally:
        shutil.rmtree(scratch)
    print(f"{'FAIL' if failed else 'PASS'}: {len(cases) - failed} of {len(cases)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
