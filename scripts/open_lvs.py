#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025-2026 Jeffrey Hsu
"""Transistor-level LVS of an ASAP7 layout, with KLayout alone.

    python3 scripts/open_lvs.py --gds results/<run>/sram_x4x4x1.gds \\
        --netlist results/<run>/sram_x4x4x1.sp --cdl tech/cdl/asap7sc7p5t_28_R.cdl \\
        --cell sram_x4x4x1 --keep ctrl_decode --out tmp/lvs

The netlist is ordinary SPICE or CDL with ``nfin=`` devices; its ``.INCLUDE``s
are followed, and ``--cdl`` adds the library its cells come from.  Devices are
compared fin by fin by tech/klayout/asap7.lvs.

The released standard cells are compared as circuits, and so are the cells
named by ``--keep``.  Every other cell is dissolved into its parents, because an
SRAM cell's transistors are completed by its neighbours.

Some released cells stack a series pair one way up in the GDS and the other way
up in the CDL (AO21x1, OAI21x1, AOI211xp5).  Calibre's gate recognition lets
that pass; KLayout's comparison is strictly topological.  Such a cell is excused
only if both sides reduce to the same series/parallel network with the same fins
on every input (open_lvs_report.py).  It is then compared by its pins' names,
and the verdict lists it.

Not compared: the transistors' bodies, which the netlist must put on VDD and
VSS, and so whether the wells are tapped.  That is a DRC question.

Prints the verdict and writes it to ``<out>/lvs.json``.  Exit status: 0 the
layout matches, 1 it does not, 2 LVS could not run.  Needs the ``klayout``
program (KLAYOUT_BIN, or in PATH; tested with 0.30.2) and no Python packages.

Adapted from chipforge_asap7 (github.com/jeffhsu3/chipforge_asap7, 8309536).
"""

from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import traceback

SCRIPTS = Path(__file__).resolve().parent
DECK = SCRIPTS.parent / "tech/klayout/asap7.lvs"
REPORT = SCRIPTS / "open_lvs_report.py"
LIBRARY_CELLS = "*_ASAP7_75T_*"
FIN_WIDTH = "7n"
#: Where the deck puts the bodies, and the supply a netlist must have them on.
WELLS = {"n": ("PWELL", "VSS"), "p": ("NWELL", "VDD")}


class LvsError(RuntimeError):
    """LVS could not run; says nothing about the layout."""


def find_klayout() -> str:
    binary = os.environ.get("KLAYOUT_BIN") or shutil.which("klayout")
    if not binary or not os.access(binary, os.X_OK):
        raise LvsError("the klayout program was not found (PATH, KLAYOUT_BIN)")
    return binary


# ── Reference ────────────────────────────────────────────────────────────────
def read_spice(path: Path, parents: tuple[Path, ...] = ()) -> list[str]:
    """`path`'s statements, continuations joined and ``.INCLUDE``s read in place."""
    path = path.resolve()
    if path in parents:
        raise LvsError(f"{path} includes itself")
    try:
        text = path.read_text(errors="replace")
    except OSError as error:
        raise LvsError(f"cannot read {path}: {error.strerror}") from error
    joined: list[str] = []
    for line in map(str.strip, text.splitlines()):
        if line.startswith("+") and joined:
            joined[-1] += " " + line[1:].strip()
        elif line and not line.startswith("*"):
            joined.append(line)
    statements = []
    for statement in joined:
        include = re.match(r"\.inc(?:lude)?\s+(.+)", statement, re.IGNORECASE)
        if include:
            statements += read_spice(path.parent / include.group(1).strip("\"' "), (*parents, path))
        else:
            statements.append(statement)
    return statements


def subcircuits(statements: list[str]) -> dict[str, list[str]]:
    """Each subcircuit's statements from ``.SUBCKT`` to ``.ENDS``, by upper-case name."""
    found: dict[str, list[str]] = {}
    body: list[str] | None = None
    for statement in statements:
        keyword, _, rest = statement.partition(" ")
        if keyword.lower() == ".subckt":
            body = found.setdefault(rest.split()[0].upper(), [])
            if body:
                body = []  # the first definition stands
        if body is not None:
            body.append(statement)
        if keyword.lower() == ".ends":
            body = None
    return found


def called(statement: str) -> str | None:
    """The subcircuit an ``X`` statement calls, upper case."""
    if statement[0] not in "Xx":
        return None
    return [field for field in statement.split() if "=" not in field and field != "/"][-1].upper()


def unit_fins(statement: str) -> list[str]:
    """A MOS statement as one device a fin, its body on the deck's well net."""
    if statement[0] not in "Mm":
        return [statement]
    name, drain, gate, source, body, model, tail = (*statement.split(None, 6), *[""] * 6)[:7]
    values = {key.lower(): value for key, value in re.findall(r"(\w+)\s*=\s*(\S+)", tail)}
    well, supply = WELLS.get(model[:1].lower(), (None, None))
    if well is None or "nfin" not in values:
        raise LvsError(f"not an ASAP7 transistor with nfin=: {statement}")
    if body.rstrip("!").upper() != supply:
        raise LvsError(f"a {model} body is on {body}, not {supply}: {statement}")
    try:
        # A finger is a parallel device of NFIN fins, and drawn as one.
        count = int(float(values["nfin"]) * float(values.get("nf", 1)) * float(values.get("m", 1)))
    except ValueError as error:
        raise LvsError(f"invalid sizing: {statement}") from error
    if count < 1:
        raise LvsError(f"invalid sizing: {statement}")
    return [
        f"{name}__{fin} {drain} {gate} {source} {well} {model} L={values.get('l', '20n')} W={FIN_WIDTH}"
        for fin in range(count)
    ]


def reference(statements: list[str], cell: str) -> tuple[str, list[str]]:
    """The netlist to compare with: `cell` and what it uses, and their names."""
    library = subcircuits(statements)
    used: list[str] = []
    todo = [(cell.upper(), "the netlist")]
    while todo:
        name, caller = todo.pop()
        if name in used:
            continue
        if name not in library:
            raise LvsError(f"no subcircuit {name}, which {caller} needs")
        used.append(name)
        todo += [(child, name) for child in map(called, library[name][1:]) if child]
    lines = [f".GLOBAL {' '.join(well for well, _ in WELLS.values())}"]
    for name in reversed(used):
        for statement in library[name]:
            lines += unit_fins(statement)
    return "\n".join(lines) + "\n", used


# ── KLayout ──────────────────────────────────────────────────────────────────
def klayout(script: Path, log: Path, timeout: float, outputs: list[Path], **settings: str) -> None:
    command = [find_klayout(), "-b", "-r", str(script)]
    for key, value in settings.items():
        command += ["-rd", f"{key}={value}"]
    for output in outputs:
        output.unlink(missing_ok=True)
    try:
        run = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise LvsError(f"KLayout did not finish in {timeout:g} s") from error
    log.write_text(run.stdout + run.stderr)
    if run.returncode != 0 or not all(output.is_file() for output in outputs):
        raise LvsError(f"KLayout failed with exit {run.returncode}, see {log}")


def compare(gds: Path, cell: str, schematic: Path, out: Path, keep: list[str], blank: list[str],
            timeout: float) -> dict:
    """One comparison, as open_lvs_report.py reads it from KLayout's database."""
    database, extracted, summary = out / "lvs.lvsdb.gz", out / "extracted.spice", out / "summary.json"
    klayout(DECK, out / "klayout.log", timeout, [database, extracted], input=str(gds), topcell=cell,
            schematic=str(schematic), report=str(database), target_netlist=str(extracted),
            keep=",".join(keep), blank=",".join(blank))
    klayout(REPORT, out / "report.log", timeout, [summary], db_path=str(database), out_path=str(summary))
    return json.loads(summary.read_text())


def run_lvs(gds: Path, statements: list[str], cell: str, out: Path, *, keep: tuple[str, ...] = (),
            timeout: float = 1800) -> dict:
    """The verdict on `cell` of `gds` against `statements`, as a dictionary."""
    for path, what in ((gds, "layout"), (DECK, "LVS deck")):
        if not path.is_file():
            raise LvsError(f"no {what} {path}")
    out.mkdir(parents=True, exist_ok=True)
    text, names = reference(statements, cell)
    schematic = out / "reference.cdl"
    schematic.write_text(text)
    patterns = (LIBRARY_CELLS, *(pattern.upper() for pattern in keep))
    kept = [name for name in names[1:] if any(fnmatchcase(name, pattern) for pattern in patterns)]

    summary = compare(gds, cell, schematic, out, kept, [], timeout)
    excused = sorted(
        circuit["layout"]
        for circuit in summary["circuits"]
        if circuit["layout"] and circuit["series_order_only"]
        and fnmatchcase(circuit["layout"].upper(), LIBRARY_CELLS)
    )
    if excused:
        summary = compare(gds, cell, schematic, out, kept, excused, timeout)
    return {
        "cell": cell,
        "matched": summary["matched"],
        "series_order_cells": excused,
        "shorted_ports": summary["shorted_ports"],
        "circuits": [
            circuit for circuit in summary["circuits"]
            if circuit["status"] != "match" or circuit["split_supplies"]
        ],
        "gds": str(gds),
        "klayout": summary["klayout"],
    }


def describe(verdict: dict) -> str:
    lines = [f"LVS {'MATCH' if verdict['matched'] else 'MISMATCH'}: {verdict['cell']}"]
    if verdict["series_order_cells"]:
        lines.append("  compared by pin name, the GDS and CDL differ in series order only: "
                     + ", ".join(verdict["series_order_cells"]))
    for ports in verdict["shorted_ports"]:
        lines.append("  ports on one conductor: " + ", ".join(ports))
    for circuit in verdict["circuits"]:
        name = circuit["layout"] or circuit["reference"]
        if circuit["unconnected_pins"]:
            pins = circuit["unconnected_pins"]
            lines.append(f"  {name}: nothing outside it connects to {len(pins)} of its ports: " + ", ".join(pins))
        for supply, pieces in circuit["split_supplies"].items():
            lines.append(f"  {name}: {supply} reaches its cells in {pieces} separate pieces")
        if circuit["status"] == "skipped":
            lines.append(f"  {name}: not compared, a circuit in it does not match")
        elif circuit["status"] != "match":
            counts = "; ".join(
                f"{what} {tally.get('match', 0)} match, {sum(tally.values()) - tally.get('match', 0)} do not"
                for what, tally in circuit["counts"].items() if tally
            )
            lines.append(f"  {name}: does not match ({counts or 'only in one of the two'})")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gds", type=Path, required=True)
    parser.add_argument("--netlist", type=Path, required=True, help="SPICE or CDL that defines the cell")
    parser.add_argument("--cdl", type=Path, action="append", default=[], help="library netlist the cell uses")
    parser.add_argument("--cell", required=True, help="top cell and subcircuit")
    parser.add_argument("--keep", action="append", default=[], metavar="GLOB",
                        help="also compare these cells as circuits of their own")
    parser.add_argument("--out", type=Path, required=True, help="directory for the verdict and KLayout's files")
    parser.add_argument("--timeout", type=float, default=1800, help="seconds for each KLayout run")
    args = parser.parse_args()
    try:
        statements = [s for path in (args.netlist, *args.cdl) for s in read_spice(path)]
        verdict = run_lvs(args.gds, statements, args.cell, args.out, keep=tuple(args.keep), timeout=args.timeout)
    except LvsError as error:
        print(f"LVS did not run: {error}", file=sys.stderr)
        return 2
    (args.out / "lvs.json").write_text(json.dumps(verdict, indent=1) + "\n")
    print(describe(verdict))
    return 0 if verdict["matched"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # Python would exit 1, which says that the layout does not match
        traceback.print_exc()
        sys.exit(2)
