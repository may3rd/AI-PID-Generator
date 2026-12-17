"""The lists that go with a P&ID set, generated from the same model as the sheets.

    python -m pidgen.lists model.json -o out/

Five lists, each written as CSV and together as one workbook (``lists.xlsx``):

- **Equipment list**: tag, service, type, size, design conditions, material, driver, sheet.
- **Line list**: line number and its parts, fluid, phase and hazards, from and to, sheets.
- **Instrument index**: tag, what it measures and does, location, SIS, alarms, where it
  is mounted, its loop or interlock, sheet.
- **Valve and specialty item list**: every valve, check valve, control valve, relief
  device, strainer, trap, blind, orifice and flow element, with its line, body,
  size, role, normal position and fail position.
- **Off-page connector list**: each pair, with both drawings and zones.

Because the lists and the sheets come from one model, a tag cannot appear in one
and not the other. A size left blank on a side valve means "per piping class".
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Optional

from .isa import ISA_FUNCTIONS, ISA_MEASURED, parse_isa_tag
from .model import PidModel, load
from .profile import Profile, format_size

VALVE_KINDS = {
    "valve", "check_valve", "control_valve", "psv", "rupture_disc", "steam_trap", "strainer", "blind",
    "restriction_orifice", "flow_element", "sight_glass", "flame_arrester", "expansion_joint", "hose_connection",
}

Table = tuple[list[str], list[list]]


def _sheet_maps(views):
    eq, inst, line = {}, {}, {}
    for v in views:
        for e in v.model.equipment:
            eq[e.tag] = v.number
        for i in v.model.instruments:
            inst.setdefault(i.tag, v.number)
        for ln in v.model.lines:
            line.setdefault(ln.seq, [])
            if v.number not in line[ln.seq]:
                line[ln.seq].append(v.number)
    return eq, inst, line


def _end_text(ep: str) -> str:
    kind, _, rest = ep.partition(":")
    if kind == "bl":
        return f"battery limit: {rest}"
    if kind == "utility":
        return f"utility: {rest}"
    if kind == "open":
        return f"open: {rest}"
    if kind == "tee":
        return f"tee {rest}"
    return f"{kind} nozzle {rest}"


def equipment_list(model: PidModel, eq_sheet) -> Table:
    head = ["Tag", "Service", "Type", "Size / capacity", "Design pressure (barg)", "Design temperature (°C)",
            "Material", "Driver", "Contents", "Sheet"]
    fluids = {f.id: f.name for f in model.fluids}
    rows = [[e.tag, e.name, e.kind, e.size or "", "" if e.design_p_barg is None else f"{e.design_p_barg:g}",
             "" if e.design_t_c is None else f"{e.design_t_c:g}", e.material or "", e.driver or "",
             fluids.get(e.contents, e.contents or ""), eq_sheet.get(e.tag, "")]
            for e in model.equipment]
    return head, rows


def line_list(model: PidModel, profile: Profile, line_sheets) -> Table:
    head = ["Line number", "Sequence", "Size (in)", "Service", "Service description", "Piping class",
            "Insulation", "Fluid", "Phase", "Hazards", "From", "To", "Sheets", "Notes"]
    fluids = {f.id: f for f in model.fluids}
    rows = []
    for ln in model.lines:
        f = fluids.get(ln.fluid)
        rows.append([profile.line_number(ln), ln.seq, format_size(ln.size), ln.service,
                     profile.services.get(ln.service, ""), ln.spec, ln.insulation or "",
                     f.name if f else ln.fluid, f.phase if f else "", ", ".join(f.hazards) if f else "",
                     _end_text(ln.from_), _end_text(ln.to), ", ".join(line_sheets.get(ln.seq, [])),
                     "; ".join(ln.notes)])
    return head, rows


def _mounting(model: PidModel) -> dict[str, str]:
    """Where each tapped instrument is connected to the process."""
    out = {}
    for ln in model.lines:
        for it in ln.items:
            if it.tag and it.kind in ("tap", "thermowell"):
                out[it.tag] = f"line {ln.seq}"
            if it.tag and it.kind == "flow_element":
                out[it.tag.replace("FE", "FT", 1)] = f"line {ln.seq} ({it.tag})"
    for e in model.equipment:
        for nz in e.nozzles:
            for it in nz.items:
                if it.tag:
                    out[it.tag] = f"{e.tag} nozzle {nz.id}"
    return out


def instrument_index(model: PidModel, inst_sheet) -> Table:
    head = ["Tag", "Measured variable", "Functions", "Location", "SIS", "Alarms", "Service", "Mounted on",
            "Loop", "Interlock", "Sheet"]
    mount = _mounting(model)
    loops: dict[str, list[str]] = {}
    for lp in model.loops:
        for t in [lp.measurement, lp.controller, *lp.final]:
            loops.setdefault(t, []).append(lp.id)
    trips: dict[str, list[str]] = {}
    for il in model.interlocks:
        for t in [*il.causes, *il.effects]:
            trips.setdefault(t, []).append(il.id)
    rows = []
    for i in model.instruments:
        p = parse_isa_tag(i.tag)
        first = ISA_MEASURED.get(p.letters[0], "") if p else ""
        funcs = ", ".join(ISA_FUNCTIONS.get(c, c) for c in (p.letters[1:] if p else ""))
        rows.append([i.tag, first, funcs, i.location, "yes" if i.sis else "", " ".join(i.alarms), i.service or "",
                     mount.get(i.tag, ""), ", ".join(loops.get(i.tag, [])), ", ".join(trips.get(i.tag, [])),
                     inst_sheet.get(i.tag, "")])
    return head, rows


def valve_list(model: PidModel, line_sheets) -> Table:
    head = ["Tag or id", "Kind", "Body / type", "Size (in)", "Role", "Normal position", "Fail position", "Operator", "Letters", "SIS",
            "On", "Origin", "Sheet"]
    rows = []

    def add(it, where, k, size, sheet):
        ident = it.tag or it.id or f"{where}/{k}"
        sz = it.size if it.size else (size if it.in_path else None)
        if it.kind != "tap":
            rows.append([ident, it.kind.replace("_", " "), it.type or "", format_size(sz) if sz else "",
                         it.role or "", it.position or "", it.fail or "", it.operator or "", " ".join(it.letters),
                         "yes" if it.sis else "", where,
                         it.origin or "", sheet])
        elif it.root:
            rows.append([f"{it.tag} root", "valve", it.root, "", "root", "", "", "", "", "", where, it.origin or "", sheet])

    for ln in model.lines:
        sheet = ", ".join(line_sheets.get(ln.seq, []))
        for k, it in enumerate(ln.items, 1):
            if it.kind in VALVE_KINDS or (it.kind == "tap" and it.root):
                add(it, f"line {ln.seq}", k, ln.size, sheet)
    for e in model.equipment:
        for nz in e.nozzles:
            for k, it in enumerate(nz.items, 1):
                if it.kind in VALVE_KINDS or (it.kind == "tap" and it.root):
                    add(it, f"{e.tag} {nz.id}", k, nz.size, "")
    return head, rows


def connector_list(views) -> Table:
    head = ["Connector", "Kind", "Line number", "TO sheet", "TO zone", "FROM sheet", "FROM zone",
            "Leaving towards", "Arriving from"]
    pairs: dict[str, dict] = {}
    for v in views:
        for c in v.connectors:
            pairs.setdefault(c.id, {"kind": c.kind})[c.which] = c
    rows = []
    for cid, p in sorted(pairs.items()):
        to, fr = p.get("to"), p.get("from")
        rows.append([cid, p["kind"], (to or fr).line_number or "", to.sheet if to else "", to.zone if to else "",
                     fr.sheet if fr else "", fr.zone if fr else "", to.remote if to else "", fr.remote if fr else ""])
    return head, rows


def build_lists(model: PidModel, profile: Profile, views=None) -> dict[str, Table]:
    if views is None:
        from . import sheets as sheets_mod

        views = sheets_mod.split(model, profile)
    eq_sheet, inst_sheet, line_sheets = _sheet_maps(views)
    # Instruments are listed as the model expands them, so template-made gauges are in the index too.
    return {
        "equipment-list": equipment_list(model, eq_sheet),
        "line-list": line_list(model, profile, line_sheets),
        "instrument-index": instrument_index(model, inst_sheet),
        "valve-list": valve_list(model, line_sheets),
        "connector-list": connector_list(views),
    }


def write(tables: dict[str, Table], out: Path, title: Optional[str] = None) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, (head, rows) in tables.items():
        p = out / f"{name}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(head)
            w.writerows(rows)
        written.append(p)
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
    except ImportError:
        return written
    wb = Workbook()
    wb.remove(wb.active)
    for name, (head, rows) in tables.items():
        ws = wb.create_sheet(name.replace("-", " ").title()[:31])
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(r)
        ws.freeze_panes = "A2"
        for k, h in enumerate(head, 1):
            width = max([len(str(h))] + [len(str(r[k - 1])) for r in rows]) + 2
            ws.column_dimensions[get_column_letter(k)].width = min(width, 60)
    if title:
        wb.properties.title = title
    p = out / "lists.xlsx"
    wb.save(p)
    written.append(p)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("model")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    model = load(a.model)
    profile = Profile.load(model.profile)
    from . import sheets as sheets_mod
    from .cli import place_connectors

    views = sheets_mod.split(model, profile)
    place_connectors(views, profile)
    tables = build_lists(model, profile, views)
    for p in write(tables, Path(a.out), model.title):
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
