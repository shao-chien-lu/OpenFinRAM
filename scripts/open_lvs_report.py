# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025-2026 Jeffrey Hsu
"""Read a KLayout LVS database into JSON.  KLayout runs this for open_lvs.py:

    klayout -b -r open_lvs_report.py -rd db_path=lvs.lvsdb.gz -rd out_path=summary.json

KLayout's own Python has the database API, so nothing needs installing.

Besides the comparison it says what a failed one leaves unsaid: the top cell's
ports that are one conductor, the pins of a circuit that reach nothing outside
it, and supplies drawn in separate pieces.

It also decides whether a pair that does not match differs only in the order of
a series stack.  Released cells do: AO21x1's pull-down has A1 and A2 the other
way up in the CDL.  KLayout even matches that one, by pairing A1 with A2, and
the parent's nets then will not pair.  `series_parallel` reduces each pull
network to a tree with unordered series, names every net from the pins inward
and counts the fins on each input; equal results prove that comparing the cell
by its pins' names loses nothing.

Adapted from chipforge_asap7 (github.com/jeffhsu3/chipforge_asap7, 8309536).
"""

from collections import Counter, defaultdict
import json

import pya  # KLayout's own

SUPPLIES = ("VDD", "VSS")
WELLS = {"PWELL", "NWELL"}  # the deck's nets for the transistors' bodies


# ── Series/parallel signature ────────────────────────────────────────────────
def flatten(kind, children):
    out = []
    for child in children:
        out += child[1] if child[0] == kind else [child]
    return (kind, out)


def canonical(tree, names):
    """Text of a tree, or None while a gate's net has no name yet."""
    if tree[0] == "gate":
        name = names.get(tree[2])
        return None if name is None else f"{tree[1]}({name})"
    parts = [canonical(child, names) for child in tree[1]]
    if None in parts:
        return None
    if tree[0] == "parallel":  # copies are width, not logic: fins are counted apart
        parts = sorted(set(parts))
        return parts[0] if len(parts) == 1 else "P[" + ",".join(parts) + "]"
    return "S[" + ",".join(sorted(parts)) + "]"  # nor is a series stack's order logic


def series_parallel(circuit):
    """``(network, fins)`` of a circuit of transistors, or None if it has no unique one."""
    names = {}
    for pin in circuit.each_pin():
        net = circuit.net_for_pin(pin.id())
        if net is not None:
            names[net.expanded_name()] = pin.name().upper()
    edges, fins = [], Counter()
    for device in circuit.each_device():
        kind = device.device_class()
        if not all(kind.has_terminal(t) for t in "SGD"):
            return None
        nets = [device.net_for_terminal(kind.terminal_id(t)) for t in "SGD"]
        if None in nets:
            return None
        # By name: a reference's net has no cluster id to tell it apart by.
        source, gate, drain = (net.expanded_name() for net in nets)
        model = kind.name.lower()
        edges.append([model, ("gate", model, gate), source, drain])
        fins[model, gate] += 1
    if not edges:
        return None
    fixed = set(names) | {gate for _, gate in fins}

    changed = True
    while changed:
        changed = False
        between = defaultdict(list)
        for edge in edges:
            if edge[2] != edge[3]:
                between[edge[0], frozenset(edge[2:4])].append(edge)
        for (model, _), same in between.items():
            if len(same) > 1:
                merged = [model, flatten("parallel", [e[1] for e in same]), same[0][2], same[0][3]]
                edges = [e for e in edges if not any(e is s for s in same)] + [merged]
                changed = True
        at = defaultdict(list)
        for edge in edges:
            at[edge[2]].append(edge)
            at[edge[3]].append(edge)
        for net, both in at.items():
            if net in fixed or len(both) != 2 or both[0] is both[1] or both[0][0] != both[1][0]:
                continue
            ends = [e[2] if e[3] == net else e[3] for e in both]
            if ends[0] != ends[1]:
                merged = [both[0][0], flatten("series", [e[1] for e in both]), *ends]
                edges = [e for e in edges if e is not both[0] and e is not both[1]] + [merged]
                changed = True
                break

    # Name the nets no pin names, from those already named.
    progress = True
    while progress:
        progress = False
        for net in ({n for e in edges for n in e[2:4]} | {gate for _, gate in fins}) - set(names):
            around = []
            for edge in edges:
                if net in edge[2:4]:
                    other = edge[3] if edge[2] == net else edge[2]
                    text = canonical(edge[1], names)
                    if text is None or other not in names:
                        around = None
                        break
                    around.append(text + "@" + names[other])
            if around:
                names[net] = "{" + ";".join(sorted(around)) + "}"
                progress = True
    network = []
    for edge in edges:
        text = canonical(edge[1], names)
        if text is None or edge[2] not in names or edge[3] not in names:
            return None  # feedback, as in a latch: nothing names it from outside
        network.append(text + ":" + "|".join(sorted((names[edge[2]], names[edge[3]]))))
    return sorted(network), Counter({(model, names[gate]): n for (model, gate), n in fins.items()})


# ── What a failed comparison leaves unsaid ───────────────────────────────────
def shorted_ports(top, reference):
    """Groups of the reference's ports that are one net in the layout, which has all their labels."""
    ports = {pin.name().upper() for pin in reference.each_pin()}
    groups = [sorted({name.strip().upper() for name in net.expanded_name().split(",")} & ports)
              for net in top.each_net()]
    return sorted(group for group in groups if len(group) > 1)


def unconnected_pins(pairs):
    """The reference's pins that the layout's circuit has no pin for.

    A circuit has a pin for each net that something outside it connects to.  An
    unnamed one left over could be any of those missing, so then none are named.
    """
    if any(pin.second() is None for pin in pairs):
        return []
    return sorted({pin.second().name() for pin in pairs if pin.first() is None} - WELLS)


def split_supplies(circuit):
    """Each supply that reaches this circuit's instances on more than one net."""
    pieces = defaultdict(set)
    for net in circuit.each_net():
        for ref in net.each_subcircuit_pin():
            name = ref.pin().name().upper()
            if name in SUPPLIES:
                pieces[name].add(net.expanded_name())
    return {name: len(nets) for name, nets in sorted(pieces.items()) if len(nets) > 1}


# ── Comparison ───────────────────────────────────────────────────────────────
def status(code):
    xref = pya.NetlistCrossReference
    return {xref.Match: "match", xref.MatchWithWarning: "match", xref.NoMatch: "nomatch",
            xref.Mismatch: "mismatch", xref.Skipped: "skipped"}.get(code, "none")


def summarize(path):
    db = pya.LayoutVsSchematic()
    db.read(path)
    xref = db.xref()
    circuits = []
    for pair in xref.each_circuit_pair():
        layout, reference = pair.first(), pair.second()
        pins = list(xref.each_pin_pair(pair))
        entry = {
            "layout": layout.name if layout is not None else None,
            "reference": reference.name if reference is not None else None,
            "status": status(pair.status()),
            "counts": {
                what: dict(Counter(status(item.status()) for item in items))
                for what, items in (
                    ("nets", xref.each_net_pair(pair)), ("devices", xref.each_device_pair(pair)),
                    ("pins", pins), ("circuits", xref.each_subcircuit_pair(pair)),
                )
            },
            "unconnected_pins": unconnected_pins(pins) if layout is not None else [],
            "split_supplies": {},
            "series_order_only": None,
        }
        if layout is not None:
            # From the netlists by name: the cross-reference's own circuits do
            # not answer for their devices' nets.
            layout = db.netlist().circuit_by_name(layout.name)
            entry["split_supplies"] = split_supplies(layout)
        if layout is not None and reference is not None:
            reference = db.reference.circuit_by_name(reference.name)
            swapped = any(
                pin.first() is not None and pin.second() is not None
                and pin.first().name().upper() != pin.second().name().upper()
                for pin in pins
            )
            if entry["status"] in ("mismatch", "nomatch") or swapped:
                ours, theirs = series_parallel(layout), series_parallel(reference)
                entry["series_order_only"] = None if None in (ours, theirs) else ours == theirs
        circuits.append(entry)
    top = next((c for c in db.netlist().each_circuit_top_down()), None)
    twin = db.reference.circuit_by_name(top.name.upper()) if top is not None else None
    return {
        "klayout": pya.Application.instance().version(),
        "matched": bool(circuits) and all(c["status"] == "match" for c in circuits),
        "shorted_ports": shorted_ports(top, twin) if twin is not None else [],
        "circuits": circuits,
    }


result = summarize(db_path)  # noqa: F821  (klayout -rd)
with open(out_path, "w") as stream:  # noqa: F821
    json.dump(result, stream, indent=1)
