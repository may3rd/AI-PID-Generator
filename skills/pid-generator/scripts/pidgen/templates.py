"""Templates: the arrangements a P&ID repeats, expanded into model components.

Most field detail on a P&ID is a handful of patterns drawn again and again: a
control valve station, a spared pump set, a relief valve with its isolation, a
steam trap station. A template writes the pattern once, correctly, from the
practice rules. Claude picks the template and its options instead of listing
every valve, and the arrangement comes out the same way everywhere.

Two kinds of call
-----------------
In a line's ``items``, a call expands in place to items, and may add lines
(a bypass)::

    {"use": "cv_station", "tag": "LV-101", "fail": "FC", "size": 2}

In the model's ``assemblies``, a call adds equipment, lines and instruments::

    {"use": "pump_set", "tags": ["P-101A", "P-101B"], ...}

Every component a template adds carries ``origin`` naming the call, so the
assumptions register and a reviewer can see where it came from. A value given
in the call always wins over the template's default, and defaults that are
company policy come from the profile's ``policy`` block.

``expand(model)`` returns a new model with every call expanded, which is what
the checks, the sheets and the exports read. ``python -m pidgen.templates
model.json -o expanded.json`` writes it out for inspection; ``--list`` prints the
templates and their options.

The templates and the rules they satisfy are described in
``references/templates.md``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from typing import Callable, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .model import (Basis, Equipment, Instrument, Item, Line, LineLayout, Nozzle, PidModel, Point, Use,
                    load_raw)
from .profile import Profile


class TemplateError(ValueError):
    pass


class _P(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


@dataclass(frozen=True)
class TemplateDef:
    name: str
    where: str  # "line" or "assembly"
    params: type
    fn: Callable
    doc: str


TEMPLATES: dict[str, TemplateDef] = {}


def template(name: str, where: str, params: type):
    def deco(fn):
        TEMPLATES[name] = TemplateDef(name, where, params, fn, (fn.__doc__ or "").strip())
        return fn
    return deco


# ===================================================================== context

class _Ctx:
    """What a template can read and add to while a model is expanded."""

    def __init__(self, model: PidModel, profile: Profile):
        self.src = model
        self.p = profile
        self.equipment: list[Equipment] = [e.model_copy() for e in model.equipment]
        self.lines: list[Line] = []
        self.instruments: list[Instrument] = list(model.instruments)
        self.fluids = {f.id: f for f in model.fluids}
        self._seqs = {ln.seq for ln in model.lines}
        self._tees = {it.id for ln in model.lines for it in ln.items if isinstance(it, Item) and it.id}

    # ------------------------------------------------------------ lookups

    def eq(self, tag: str) -> Equipment:
        for e in self.equipment:
            if e.tag == tag:
                return e
        raise TemplateError(f"equipment {tag} is not in the model")

    def replace_eq(self, new: Equipment):
        self.equipment = [new if e.tag == new.tag else e for e in self.equipment]

    def nozzle_size(self, ep: str) -> Optional[float]:
        if ":" not in ep or ep.split(":", 1)[0] in ("tee", "bl", "utility", "open"):
            return None
        tag, noz = ep.rsplit(":", 1)
        e = next((x for x in self.equipment if x.tag == tag), None)
        n = e.nozzle(noz) if e else None
        return n.size if n else None

    def hazardous(self, fluid_id: Optional[str]) -> bool:
        return self.p.is_hazardous(self.fluids.get(fluid_id or ""))

    # ------------------------------------------------------------ ids

    def seq(self, want: Optional[str], base: str) -> str:
        if want:
            if want in self._seqs:
                raise TemplateError(f"line sequence {want} is already used")
            self._seqs.add(want)
            return want
        m = re.match(r"^(\d+)", base)
        stem = m.group(1) if m else base
        for suffix in "BCDEFGHJKLMNPQRSTUVWXYZ":
            cand = f"{stem}{suffix}"
            if cand not in self._seqs:
                self._seqs.add(cand)
                return cand
        raise TemplateError(f"no free line sequence after {base}")

    def tee(self, want: Optional[str], base: str) -> str:
        cand = want or base
        k = 2
        while cand in self._tees:
            if want:
                raise TemplateError(f"tee id {want} is already used")
            cand = f"{base}{k}"
            k += 1
        self._tees.add(cand)
        return cand

    def instrument(self, tag: str, origin: str, **kw):
        """Add an instrument unless the model already declares it."""
        if not any(i.tag == tag for i in self.instruments):
            self.instruments.append(Instrument(tag=tag, origin=origin, **kw))

    # ------------------------------------------------------------ policy

    def block_type(self, size: Optional[float]) -> str:
        pol = self.p.policy.get("block_valve", {})
        small_max = pol.get("small_bore_max_in", 1.5)
        if size is not None and size <= small_max:
            return pol.get("small_bore", "ball")
        return pol.get("default", "gate")

    def vent_end(self, fluid_id: Optional[str], vessel: bool = False) -> str:
        """How a vent, drain or bleed's open end is closed: a blind on equipment nozzles, a cap on lines."""
        pol = self.p.policy.get("vent_drain_end", {})
        return pol.get("equipment", "blind") if vessel else pol.get("line", "cap")


def _valve(ctx, size, role="block", type=None, origin=None, **kw) -> Item:
    return Item(kind="valve", type=type or ctx.block_type(size), role=role, origin=origin, **kw)


# ===================================================================== line templates

class Run:
    """Where an in-line call sits: the line, the size in effect, and whether it is first or last."""

    def __init__(self, line: Line, size: float, first: bool, last: bool):
        self.line, self.size, self.first, self.last = line, size, first, last


class CVStation(_P):
    tag: str
    fail: Literal["FO", "FC", "FL", "FI"]
    type: str = "globe"
    size: Optional[float] = Field(None, description="Control valve size; reducers are added if it differs from the line")
    style: Optional[Literal["full", "blocks_only", "none"]] = Field(None, description="Default: the profile's cv_station policy")
    block: Optional[str] = Field(None, description="Block valve body; default by size from the profile")
    bleed: bool = True
    bleed_downstream: Optional[bool] = Field(None, description="Default: only in hazardous service")
    sis: bool = False
    bypass_seq: Optional[str] = None
    bypass_size: Optional[float] = None
    bypass_layout: Optional[LineLayout] = None
    tees: Optional[tuple[str, str]] = None
    basis: list[Basis] = []
    note: Optional[str] = None


@template("cv_station", "line", CVStation)
def cv_station(ctx: _Ctx, run: Run, a: CVStation):
    """Control valve with upstream and downstream block valves, a bleed between the upstream block and the
    valve, reducers to the valve size, and a globe bypass (CV-01 to CV-04). The station style comes from the
    profile policy: a safety-instrumented valve, or one above the bypass size limit, gets blocks only."""
    o = f"cv_station:{a.tag}"
    ln, line_size = run.line, run.size
    pol = ctx.p.policy
    style = a.style or pol.get("cv_station", "full")
    cv_size = a.size or line_size
    if style == "full" and (a.sis or cv_size > pol.get("cv_bypass_max_size_in", 6)):
        style = "blocks_only"
    cv = Item(kind="control_valve", tag=a.tag, type=a.type, fail=a.fail, sis=a.sis,
              size=a.size if a.size and a.size != line_size else None, basis=a.basis, note=a.note, origin=o)
    if style == "none":
        if not any(b.rule == "CV-02" for b in a.basis):
            cv.basis = [*a.basis, Basis(rule="CV-02", reason="Station style 'none' chosen in the cv_station call")]
        return [cv], []
    block = a.block or ctx.block_type(line_size)
    down_bleed = a.bleed_downstream if a.bleed_downstream is not None else ctx.hazardous(ln.fluid)
    small = ctx.block_type(1)
    items: list[Item] = []
    extra: list[Line] = []
    tu = td = None
    if style == "full":
        tu = ctx.tee(a.tees[0] if a.tees else None, f"{a.tag}-T1")
        td = ctx.tee(a.tees[1] if a.tees else None, f"{a.tag}-T2")
        items.append(Item(kind="tee", id=tu, origin=o))
    items.append(_valve(ctx, line_size, type=block, origin=o))
    if a.bleed:
        items.append(_valve(ctx, 1, role="bleed", type=small, end=ctx.vent_end(ln.fluid), origin=o))
    if a.size and a.size != line_size:
        items.append(Item(kind="reducer", type="concentric", size=a.size, origin=o))
    items.append(cv)
    if a.size and a.size != line_size:
        items.append(Item(kind="reducer", type="concentric", size=line_size, origin=o))
    if a.bleed and down_bleed:
        items.append(_valve(ctx, 1, role="bleed", type=small, end=ctx.vent_end(ln.fluid), origin=o))
    items.append(_valve(ctx, line_size, type=block, origin=o))
    if style == "full":
        items.append(Item(kind="tee", id=td, origin=o))
        size = a.bypass_size or line_size
        extra.append(Line(seq=ctx.seq(a.bypass_seq, ln.seq), size=size, service=ln.service, spec=ln.spec,
                          area=ln.area, insulation=ln.insulation, fluid=ln.fluid, **{"from": f"tee:{tu}"},
                          to=f"tee:{td}", sheet=ln.sheet, layout=a.bypass_layout or LineLayout(), origin=o,
                          items=[Item(kind="valve", type="globe", role="bypass",
                                      position="CSC" if a.sis else "NC", origin=o)]))
    return items, extra


class DBB(_P):
    type: Optional[str] = Field(None, description="Block valve body; default by size")
    end: Optional[str] = Field(None, description="How the bleed is closed; default from the profile")
    blind: Optional[Literal["spectacle", "spade", "spacer", "blind-flange"]] = None
    integral: bool = Field(False, description="One double-block-and-bleed valve body instead of three valves")


@template("dbb", "line", DBB)
def dbb(ctx: _Ctx, run: Run, a: DBB):
    """Double block and bleed: block, bleed, block, with an optional blind after (ISO-02, ISO-03)."""
    o = "dbb"
    if a.integral:
        items = [Item(kind="valve", type="dbb", role="block", origin=o)]
    else:
        items = [_valve(ctx, run.size, type=a.type, origin=o),
                 _valve(ctx, 1, role="bleed", type=ctx.block_type(1), end=a.end or ctx.vent_end(run.line.fluid), origin=o),
                 _valve(ctx, run.size, type=a.type, origin=o)]
    if a.blind:
        items.append(Item(kind="blind", type=a.blind, origin=o))
    return items, []


class BatteryLimit(_P):
    at: Optional[Literal["start", "end"]] = Field(None, description="Default: start if the call is the first item, else end")
    type: Optional[str] = None
    bleed: Optional[bool] = Field(None, description="Default: in hazardous service")
    blind: Literal["spectacle", "spade", "spacer", "blind-flange"] = "spectacle"


@template("battery_limit", "line", BatteryLimit)
def battery_limit(ctx: _Ctx, run: Run, a: BatteryLimit):
    """Battery-limit isolation: a block valve at the limit, then a bleed, then a spectacle blind on the unit
    side (ISO-04). Placed at the start or the end of the line."""
    o = "battery_limit"
    at = a.at or ("start" if run.first else "end")
    bleed = a.bleed if a.bleed is not None else ctx.hazardous(run.line.fluid)
    seq = [_valve(ctx, run.size, type=a.type, origin=o)]
    if bleed:
        seq.append(_valve(ctx, 1, role="bleed", type=ctx.block_type(1), end=ctx.vent_end(run.line.fluid), origin=o))
    seq.append(Item(kind="blind", type=a.blind, origin=o))
    return (seq if at == "start" else seq[::-1]), []


class OrificeRun(_P):
    fe: str
    ft: Optional[str] = Field(None, description="Default: the FE tag with E changed to T")
    type: Literal["orifice", "magnetic", "coriolis", "vortex"] = "orifice"
    root: str = "needle"
    location: str = "field"
    straight_run: bool = Field(True, description="Add the straight-run note to the line")


@template("orifice_run", "line", OrificeRun)
def orifice_run(ctx: _Ctx, run: Run, a: OrificeRun):
    """A flow element and its transmitter. An orifice gets root valves on its taps (INS-03) and a straight-run
    note; an inline meter (magnetic, coriolis, vortex) is its own transmitter's primary element."""
    o = f"orifice_run:{a.fe}"
    ft = a.ft or re.sub(r"^(\w)E", r"\1T", a.fe, count=1)
    items = [Item(kind="flow_element", tag=a.fe, type=a.type, origin=o),
             Item(kind="tap", tag=ft, root=a.root if a.type == "orifice" else None, origin=o)]
    ctx.instrument(ft, o, location=a.location)
    if a.type == "orifice" and a.straight_run:
        note = f"{a.fe}: straight run upstream and downstream per meter run requirements"
        if note not in run.line.notes:
            run.line.notes.append(note)
    return items, []


class TrapStation(_P):
    type: Literal["ft", "ib", "td", "thermostatic"] = "ft"
    strainer: bool = Field(True, description="False when the trap has an integral strainer")
    test: bool = True
    check: Optional[bool] = Field(None, description="Default: when the trap discharges to a header")
    bypass: bool = False
    bypass_seq: Optional[str] = None
    block: Optional[str] = None
    tees: Optional[tuple[str, str]] = None


@template("trap_station", "line", TrapStation)
def trap_station(ctx: _Ctx, run: Run, a: TrapStation):
    """Steam trap station: inlet block, strainer, trap, test valve, check valve and outlet block, with an
    optional globe bypass marked NC (STM-02, STM-03)."""
    o = "trap_station"
    ln = run.line
    to_header = ln.to.split(":", 1)[0] in ("tee", "utility", "bl")
    check = a.check if a.check is not None else to_header
    items: list[Item] = []
    extra: list[Line] = []
    tu = td = None
    if a.bypass:
        tu = ctx.tee(a.tees[0] if a.tees else None, "TS-T1")
        td = ctx.tee(a.tees[1] if a.tees else None, "TS-T2")
        items.append(Item(kind="tee", id=tu, origin=o))
    items.append(_valve(ctx, run.size, type=a.block, origin=o))
    if a.strainer:
        items.append(Item(kind="strainer", type="y", origin=o))
    items.append(Item(kind="steam_trap", type=a.type, integral_strainer=not a.strainer, origin=o))
    if a.test:
        items.append(_valve(ctx, 0.5, role="test", type=ctx.block_type(0.5), end="open", origin=o))
    if check:
        items.append(Item(kind="check_valve", type="lift", origin=o))
    items.append(_valve(ctx, run.size, type=a.block, origin=o))
    if a.bypass:
        items.append(Item(kind="tee", id=td, origin=o))
        extra.append(Line(seq=ctx.seq(a.bypass_seq, ln.seq), size=ln.size, service=ln.service, spec=ln.spec,
                          area=ln.area, insulation=ln.insulation, fluid=ln.fluid, **{"from": f"tee:{tu}"},
                          to=f"tee:{td}", sheet=ln.sheet, origin=o,
                          items=[Item(kind="valve", type="globe", role="bypass", position="NC", origin=o)]))
    return items, extra


class PSVStation(_P):
    tag: str
    set_pressure_barg: Optional[float] = None
    outlet_size: Optional[float] = Field(None, description="Outlet size; a reducer is added after the PSV")
    inlet_block: bool = True
    outlet_block: Optional[bool] = Field(None, description="Default: when it discharges to a closed header")
    position: Literal["CSO", "LO"] = "CSO"
    rupture_disc: Optional[str] = Field(None, description="Rupture disc tag, to fit one ahead of the PSV")
    telltale: Optional[str] = Field(None, description="Telltale gauge tag; default PI on the PSV's number")


@template("psv_station", "line", PSVStation)
def psv_station(ctx: _Ctx, run: Run, a: PSVStation):
    """Relief valve with inlet and outlet isolation car-sealed open, an optional rupture disc with a pressure
    telltale between disc and PSV, and the outlet reducer (REL-02, REL-05)."""
    o = f"psv_station:{a.tag}"
    ln = run.line
    outlet_block = a.outlet_block if a.outlet_block is not None else not ln.to.startswith("open:")
    items: list[Item] = []
    if a.inlet_block:
        items.append(_valve(ctx, run.size, position=a.position, origin=o))
    if a.rupture_disc:
        items.append(Item(kind="rupture_disc", tag=a.rupture_disc, origin=o))
        num = re.sub(r"^[A-Z]+-?", "", a.tag)
        pi = a.telltale or f"PI-{num}"
        items.append(Item(kind="tap", tag=pi, root="needle", origin=o))
        ctx.instrument(pi, o, location="field")
    items.append(Item(kind="psv", tag=a.tag, set_pressure_barg=a.set_pressure_barg, origin=o))
    out = run.size
    if a.outlet_size and a.outlet_size != run.size:
        items.append(Item(kind="reducer", type="concentric", size=a.outlet_size, origin=o))
        out = a.outlet_size
    if outlet_block:
        items.append(_valve(ctx, out, position=a.position, origin=o))
    return items, []


class UtilityConnection(_P):
    dbb: Union[bool, Literal["auto"]] = "auto"
    check: str = "lift"
    block: Optional[str] = None


def _process_side(ctx: _Ctx, ln: Line):
    """(fluid id, piping class) on the process side of a utility line, or (None, None)."""
    ep = ln.to
    kind = ep.split(":", 1)[0]
    if kind in ("bl", "utility", "open"):
        return None, None
    if kind == "tee":
        tid = ep.split(":", 1)[1]
        for other in ctx.src.lines:
            if any(isinstance(it, (Item, Use)) and getattr(it, "id", None) == tid for it in other.items):
                return other.fluid, ctx.p.spec_class(other.spec)
        return None, None
    tag, noz = ep.rsplit(":", 1)
    e = next((x for x in ctx.equipment if x.tag == tag), None)
    if e is None:
        return None, None
    n = e.nozzle(noz)
    return (n.fluid if n and n.fluid else e.contents), None


@template("utility_connection", "line", UtilityConnection)
def utility_connection(ctx: _Ctx, run: Run, a: UtilityConnection):
    """Permanent utility connection to process: block and check, nearest the process last; double block and
    bleed when the process is hazardous or high class per the profile policy (UTL-01, UTL-02)."""
    o = "utility_connection"
    want = a.dbb
    if want == "auto":
        fluid, cls = _process_side(ctx, run.line)
        pol = ctx.p.policy
        f = ctx.fluids.get(fluid or "")
        hazard = bool(f and set(f.hazards) & set(pol.get("dbb_hazards", [])) and not f.utility)
        want = hazard or (cls is not None and cls >= pol.get("dbb_min_class", 10**6))
    items = [_valve(ctx, run.size, type=a.block, origin=o)]
    if want:
        items += [_valve(ctx, 1, role="bleed", type=ctx.block_type(1), end=ctx.vent_end(run.line.fluid), origin=o),
                  _valve(ctx, run.size, type=a.block, origin=o)]
    items.append(Item(kind="check_valve", type=a.check, origin=o))
    return items, []


class SamplePoint(_P):
    id: Optional[str] = Field(None, description="Item id, so layout.pin can place it")
    type: Optional[str] = None
    closed: Optional[bool] = Field(None, description="Closed-loop sampling; default in hazardous service")


@template("sample_point", "line", SamplePoint)
def sample_point(ctx: _Ctx, run: Run, a: SamplePoint):
    """A sample connection off the line: a root valve and the sample point, noted closed-loop in hazardous
    service (VD-03)."""
    closed = a.closed if a.closed is not None else ctx.hazardous(run.line.fluid)
    it = Item(kind="valve", id=a.id, type=a.type or ctx.block_type(0.75), role="sample", end="sample",
              note="closed-loop sample" if closed else None, origin="sample_point")
    return [it], []


# ===================================================================== assemblies

class LineData(_P):
    """The data a template needs to make a line."""
    seq: Optional[str] = None
    size: float
    service: str
    spec: str
    area: Optional[str] = None
    insulation: Optional[str] = None
    fluid: Optional[str] = None
    layout: Optional[LineLayout] = None
    continued: Optional[LineLayout] = Field(None, description="Layout of the part on the 'to' sheet")
    sheet_break: Optional[str] = None
    items: list = Field([], description="Extra items (or calls) appended after the template's own")


class MinFlow(_P):
    to: str
    seq: Optional[str] = None
    size: float = 1
    ro: Optional[str] = Field(None, description="Restriction orifice tag; omit for an ARC or FIC recycle given in items")
    items: list = []
    layout: Optional[LineLayout] = None
    continued: Optional[LineLayout] = Field(None, description="Layout of the part on the 'to' sheet")
    tee: Optional[str] = None


class PumpSet(_P):
    tags: list[str] = Field(min_length=1)
    name: str
    kind: Literal["pump-centrifugal", "pump-pd"] = "pump-centrifugal"
    symbol: Optional[str] = Field(None, description="Pump symbol variant, e.g. equipment/pump-metering")
    contents: Optional[str] = None
    driver: Optional[str] = None
    size: Optional[str] = None
    material: Optional[str] = None
    sheet: Optional[str] = None
    at: list[Point] = []
    min_flow_risk: bool = False
    seal_plan: Optional[str] = Field(None, description="Seal arrangement for every pump in the set, e.g. "
                                                       "'API 682 Plan 53A' (TR-09)")
    from_: str = Field(alias="from", description="Source the suction header starts at, e.g. TK-101:N2")
    to: str = Field(description="Where the discharge header ends")
    suction_nozzle: Optional[float] = None
    discharge_nozzle: Optional[float] = None
    suction: LineData
    discharge: LineData
    suction_branches: list[LineData] = Field([], description="Overrides per spare pump's suction branch (seq, layout)")
    discharge_branches: list[LineData] = Field([], description="Overrides per spare pump's discharge branch")
    source_block: bool = Field(True, description="Block valve at the source end of the suction header")
    strainer: Optional[Literal["temporary", "y", "basket"]] = Field(None, description="Default: temporary for "
                                                                    "centrifugal, Y for PD")
    blind: Optional[Literal["spectacle", "spade", "spacer"]] = Field(None, description="Blind on each pump's suction and discharge, between the block valve and the pump")
    check: str = "swing"
    gauges: Optional[list[str]] = Field(None, description="Discharge PI tags, one per pump; default PI-<pump number>")
    min_flow: Optional[MinFlow] = None
    relief: Optional[dict] = Field(None, description="PD pumps: {'to': endpoint, or one endpoint per pump in tag "
                                                     "order, 'tags': [one PSV per pump], 'set_pressure_barg': .., "
                                                     "'size': .., 'layouts': [one line layout per pump]}")
    tees: dict[str, str] = Field({}, description="Tee id overrides: 'S:<pump tag>', 'D:<pump tag>', 'MF'")


def _num(tag: str) -> str:
    return tag.split("-", 1)[1] if "-" in tag else tag


@template("pump_set", "assembly", PumpSet)
def pump_set(ctx: _Ctx, a: PumpSet):
    """One or more pumps in parallel (A/B spares) with the full arrangement: suction header with a block at
    the source, per-pump suction block, strainer and eccentric reducer; per-pump discharge reducer, PI, check
    valve and block; the discharge header; and the minimum-flow recycle or PD relief (PMP-01 to PMP-07)."""
    o = f"pump_set:{'/'.join(a.tags)}"
    fluid = a.suction.fluid or a.contents
    if not fluid:
        raise TemplateError(f"{o}: give contents or suction.fluid")
    if a.kind == "pump-pd" and not a.relief:
        raise TemplateError(f"{o}: a PD pump set needs relief (PMP-04)")
    s_noz = a.suction_nozzle or a.suction.size
    d_noz = a.discharge_nozzle or a.discharge.size
    for k, tag in enumerate(a.tags):
        ctx.equipment.append(Equipment(
            tag=tag, kind=a.kind, name=a.name if k == 0 else f"{a.name} (spare)", contents=a.contents,
            symbol=a.symbol, driver=a.driver, size=a.size, material=a.material, min_flow_risk=a.min_flow_risk,
            sheet=a.sheet,
            seal_plan=a.seal_plan,
            at=a.at[k] if k < len(a.at) else None, origin=o,
            nozzles=[Nozzle(id="suction", service="suction", size=s_noz),
                     Nozzle(id="discharge", service="discharge", size=d_noz)]))
    strainer = a.strainer or ("y" if a.kind == "pump-pd" else "temporary")
    gauges = a.gauges or [f"PI-{_num(t)}" for t in a.tags]
    if len(gauges) != len(a.tags):
        raise TemplateError(f"{o}: give one gauge tag per pump")
    reliefs = []
    if a.relief:
        reliefs = a.relief.get("tags") or [f"PSV-{_num(t)}" for t in a.tags]
        if len(reliefs) != len(a.tags):
            raise TemplateError(f"{o}: give one relief valve tag per pump")
        if isinstance(a.relief.get("to"), list) and len(a.relief["to"]) != len(a.tags):
            raise TemplateError(f"{o}: give one relief destination per pump, or a single one")
    last, spares = a.tags[-1], a.tags[:-1]

    def make(data: LineData, override: Optional[LineData], frm, to, items, seq_base, branch=True):
        """A line with the header's data; a branch takes only seq, layout and items from its override."""
        d = override or (None if branch else data)
        return Line(seq=ctx.seq(d.seq if d else None, seq_base), size=data.size, service=data.service, spec=data.spec,
                    area=(d.area if d and d.area else data.area), insulation=data.insulation,
                    fluid=data.fluid or fluid, **{"from": frm}, to=to, sheet=a.sheet,
                    layout=(d.layout if d else None) or LineLayout(),
                    continued=(d.continued if d else None) or LineLayout(), sheet_break=d.sheet_break if d else None,
                    items=items + _items_or_calls(d.items if d else [], o), origin=o)

    def suction_tail():
        tail = [_valve(ctx, a.suction.size, origin=o)]
        if a.blind:
            tail.append(Item(kind="blind", type=a.blind, position="NO", origin=o))
        tail.append(Item(kind="strainer", type=strainer, origin=o))
        if s_noz != a.suction.size:
            tail.append(Item(kind="reducer", type="eccentric", size=s_noz, origin=o))
        return tail

    def discharge_head(k):
        tag = a.tags[k]
        head = []
        if d_noz != a.discharge.size:
            head.append(Item(kind="reducer", type="concentric", size=a.discharge.size, origin=o))
        head += [Item(kind="tap", tag=gauges[k], root=ctx.block_type(0.5), origin=o),
                 Item(kind="check_valve", type=a.check, origin=o)]
        ctx.instrument(gauges[k], o, location="field")
        if reliefs:  # PD relief upstream of the first block valve (PMP-04)
            rt = ctx.tee(a.tees.get(f"RV:{tag}"), f"{tag}-RV")
            head.append(Item(kind="tee", id=rt, origin=o))
            r = a.relief
            to = r["to"][k] if isinstance(r["to"], list) else r["to"]
            lays = r.get("layouts") or []
            lay = LineLayout.model_validate(lays[k]) if k < len(lays) and lays[k] else LineLayout()
            relief_lines.append(Line(
                seq=ctx.seq(None, a.discharge.seq or "1"), size=r.get("size", 1), service=a.discharge.service,
                spec=a.discharge.spec, area=a.discharge.area, fluid=a.discharge.fluid or fluid,
                **{"from": f"tee:{rt}"}, to=to,
                sheet=a.sheet, origin=o, layout=lay,
                items=[Item(kind="psv", tag=reliefs[k], set_pressure_barg=r.get("set_pressure_barg"), origin=o)]))
        if a.blind:
            head.append(Item(kind="blind", type=a.blind, position="NO", origin=o))
        head.append(_valve(ctx, a.discharge.size, origin=o))
        return head

    relief_lines: list[Line] = []
    # suction header: block at the source, a tee per spare, then the last pump's block, strainer and reducer
    s_tees = [ctx.tee(a.tees.get(f"S:{t}"), f"{t}-S") for t in spares]
    header = [_valve(ctx, a.suction.size, origin=o)] if a.source_block else []
    header += [Item(kind="tee", id=t, origin=o) for t in s_tees]
    suc = make(a.suction, None, a.from_, f"{last}:suction", header + suction_tail(), "1", branch=False)
    ctx.lines.append(suc)
    for k, t in enumerate(spares):
        ov = a.suction_branches[k] if k < len(a.suction_branches) else None
        ctx.lines.append(make(a.suction, ov, f"tee:{s_tees[k]}", f"{t}:suction", suction_tail(), suc.seq))
    # discharge header from the last pump; the spares join it after its block valve, then the recycle tee
    d_tees = [ctx.tee(a.tees.get(f"D:{t}"), f"{t}-D") for t in spares]
    items = discharge_head(len(a.tags) - 1) + [Item(kind="tee", id=t, origin=o) for t in d_tees]
    mf_tee = None
    if a.min_flow:
        mf_tee = ctx.tee(a.min_flow.tee or a.tees.get("MF"), f"{last}-MF")
        items.append(Item(kind="tee", id=mf_tee, origin=o))
    dis = make(a.discharge, None, f"{last}:discharge", a.to, items, suc.seq, branch=False)
    ctx.lines.append(dis)
    for k, t in enumerate(spares):
        ov = a.discharge_branches[k] if k < len(a.discharge_branches) else None
        ctx.lines.append(make(a.discharge, ov, f"{t}:discharge", f"tee:{d_tees[k]}", discharge_head(k), dis.seq))
    if a.min_flow:
        mf = a.min_flow
        mf_items = [Item(kind="restriction_orifice", tag=mf.ro, origin=o)] if mf.ro else []
        mf_items += _items_or_calls(mf.items, o)
        mf_items.append(_valve(ctx, mf.size, origin=o))
        ctx.lines.append(Line(seq=ctx.seq(mf.seq, dis.seq), size=mf.size, service=a.discharge.service,
                              spec=a.discharge.spec, area=a.discharge.area, insulation=a.discharge.insulation,
                              fluid=a.discharge.fluid or fluid, **{"from": f"tee:{mf_tee}"}, to=mf.to, sheet=a.sheet,
                              layout=mf.layout or LineLayout(), continued=mf.continued or LineLayout(),
                              items=mf_items, origin=o,
                              notes=["Minimum-flow recycle sized for the larger pump's minimum continuous flow"]))
    # one return per destination nozzle (LIN-02): the other pumps' relief lines join the first through tees,
    # unless each pump was given its own return nozzle
    for other in ([] if a.relief and isinstance(a.relief["to"], list) else relief_lines[1:]):
        jt = ctx.tee(None, f"{other.items[0].tag}-J")
        relief_lines[0].items.append(Item(kind="tee", id=jt, origin=o))
        other.to = f"tee:{jt}"
    ctx.lines += relief_lines


def _items_or_calls(raw: list, origin: str) -> list:
    out = []
    for x in raw:
        if isinstance(x, (Item, Use)):
            out.append(x)
        elif isinstance(x, dict) and "use" in x:
            out.append(Use.model_validate(x))
        else:
            it = Item.model_validate(x)
            out.append(it.model_copy(update={"origin": it.origin or origin}))
    return out


class NozzleSpec(_P):
    id: Optional[str] = None
    side: Optional[Literal["left", "right", "up", "down"]] = None
    pos: Optional[float] = None
    size: Optional[float] = None
    end: Optional[str] = None
    type: Optional[str] = None


class VesselBasics(_P):
    equipment: str
    vent: Union[bool, NozzleSpec] = True
    drain: Union[bool, NozzleSpec] = True
    manway: Union[bool, NozzleSpec] = False


def _next_nozzle(e: Equipment) -> str:
    used = {n.id for n in e.nozzles}
    k = 1
    while f"N{k}" in used:
        k += 1
    return f"N{k}"


@template("vessel_basics", "assembly", VesselBasics)
def vessel_basics(ctx: _Ctx, a: VesselBasics):
    """A valved, closed vent on the top head and a valved, closed drain at the low point, plus an optional
    manway, unless the vessel already has them (VD-01, VD-03)."""
    o = f"vessel_basics:{a.equipment}"
    e = ctx.eq(a.equipment)
    nozzles = list(e.nozzles)

    def has(service):
        return any(n.service == service and any(it.kind == "valve" for it in n.items) for n in nozzles)

    defaults = {"vent": ("up", 1.0, 1), "drain": ("down", 0.5, 2), "manway": ("left", 0.5, 24)}
    for service, spec in (("vent", a.vent), ("drain", a.drain), ("manway", a.manway)):
        if spec is False or (service != "manway" and has(service)):
            continue
        if service == "manway" and any(n.service == "manway" for n in nozzles):
            continue
        s = spec if isinstance(spec, NozzleSpec) else NozzleSpec()
        side, pos, size = defaults[service]
        nid = s.id or (_next_nozzle(e.model_copy(update={"nozzles": nozzles})) if service != "manway" else "M1")
        items = []
        if service != "manway":
            items = [_valve(ctx, s.size or size, role=service, type=s.type, end=s.end or ctx.vent_end(e.contents, vessel=True), origin=o)]
        nozzles.append(Nozzle(id=nid, service=service, size=s.size or size, side=s.side or side,
                              pos=s.pos if s.pos is not None else pos, items=items, origin=o))
    ctx.replace_eq(e.model_copy(update={"nozzles": nozzles}))


class LevelBridle(_P):
    equipment: str
    top: str = Field(description="Upper nozzle id (added if missing)")
    bottom: str = Field(description="Lower nozzle id (added if missing)")
    side: Literal["left", "right"] = "right"
    top_pos: float = 0.2
    bottom_pos: float = 0.85
    size: float = 2
    seq: Optional[str] = None
    service: Optional[str] = None
    spec: Optional[str] = None
    area: Optional[str] = None
    lg: Optional[str] = Field(None, description="Gauge glass tag")
    lt: Optional[str] = Field(None, description="Level transmitter tag")
    switches: list[str] = Field([], description="Level switch tags on the bridle, e.g. LSHH-103")
    layout: Optional[LineLayout] = None


@template("level_bridle", "assembly", LevelBridle)
def level_bridle(ctx: _Ctx, a: LevelBridle):
    """A standpipe (bridle) between two vessel nozzles carrying the gauge glass, transmitter and switches, with
    isolation at both nozzles, a vent at the top and a drain at the bottom (INS-03, VD-01)."""
    o = f"level_bridle:{a.equipment}"
    e = ctx.eq(a.equipment)
    nozzles = list(e.nozzles)
    for nid, pos in ((a.bottom, a.bottom_pos), (a.top, a.top_pos)):
        if not any(n.id == nid for n in nozzles):
            nozzles.append(Nozzle(id=nid, service="instrument", size=a.size, side=a.side, pos=pos, origin=o))
    ctx.replace_eq(e.model_copy(update={"nozzles": nozzles}))
    ref = next((ln for ln in ctx.src.lines if ln.fluid == e.contents), None)
    service = a.service or (ref.service if ref else "P")
    spec = a.spec or (ref.spec if ref else next(iter(ctx.p.specs)))
    end = ctx.vent_end(e.contents)
    items = [_valve(ctx, a.size, origin=o),
             _valve(ctx, 0.75, role="drain", type=ctx.block_type(0.75), end=end, origin=o)]
    for tag in [a.lt, a.lg, *a.switches]:
        if tag:
            items.append(Item(kind="tap", tag=tag, root=ctx.block_type(0.75), origin=o))
            ctx.instrument(tag, o, location="field")
    items += [_valve(ctx, 0.75, role="vent", type=ctx.block_type(0.75), end=end, origin=o),
              _valve(ctx, a.size, origin=o)]
    ctx.lines.append(Line(seq=ctx.seq(a.seq, "1"), size=a.size, service=service, spec=spec,
                          area=a.area or (ref.area if ref else None), fluid=e.contents,
                          **{"from": f"{e.tag}:{a.bottom}"}, to=f"{e.tag}:{a.top}", sheet=e.sheet,
                          layout=a.layout or LineLayout(start_dir=a.side, end_dir={"left": "right", "right": "left"}[a.side]),
                          items=items, origin=o, notes=["Level bridle"]))


class Hose(_P):
    service: str
    fluid: str
    spec: str
    seq: Optional[str] = None
    size: float = 1
    area: Optional[str] = None
    header: Optional[str] = None
    layout: Optional[LineLayout] = None


class UtilityStation(_P):
    tag: str
    sheet: Optional[str] = None
    hoses: list[Hose] = Field(min_length=1)


@template("utility_station", "assembly", UtilityStation)
def utility_station(ctx: _Ctx, a: UtilityStation):
    """A utility station: one hose connection per utility, each with a block valve and, for gases, a check
    valve (UTL-03)."""
    o = f"utility_station:{a.tag}"
    for h in a.hoses:
        f = ctx.fluids.get(h.fluid)
        items = [_valve(ctx, h.size, type="globe" if f and f.phase == "steam" else None, origin=o)]
        if f and f.phase == "gas":
            items.append(Item(kind="check_valve", type="lift", origin=o))
        items.append(Item(kind="hose_connection", origin=o))
        header = h.header or (f.name if f else h.fluid)
        ctx.lines.append(Line(seq=ctx.seq(h.seq, "1"), size=h.size, service=h.service, spec=h.spec,
                              area=h.area, fluid=h.fluid,
                              **{"from": f"utility:{header}"}, to=f"open:Utility station {a.tag}", sheet=a.sheet,
                              layout=h.layout or LineLayout(), items=items, origin=o))


# ===================================================================== expansion

def _params(td: TemplateDef, call: Use, where: str):
    data = {k: v for k, v in (call.model_extra or {}).items()}
    try:
        return td.params.model_validate(data)
    except ValidationError as e:
        raise TemplateError(f"{where}: bad options for template '{td.name}':\n{e}") from None


def _expand_line(ctx: _Ctx, ln: Line) -> list[Line]:
    """Expand the calls in one line's items; returns extra lines the calls added."""
    if not any(isinstance(it, Use) for it in ln.items):
        return []
    size = ctx.nozzle_size(ln.from_) or ln.size
    out: list[Item] = []
    extra: list[Line] = []
    n = len(ln.items)
    for k, it in enumerate(ln.items):
        if isinstance(it, Item):
            out.append(it)
            if it.in_path and it.kind == "reducer" and it.size:
                size = it.size
            continue
        td = TEMPLATES.get(it.use)
        where = f"line {ln.seq} item {k + 1}"
        if td is None:
            raise TemplateError(f"{where}: no template '{it.use}'; known: {sorted(TEMPLATES)}")
        if td.where != "line":
            raise TemplateError(f"{where}: '{it.use}' is an assembly; put it in the model's assemblies")
        items, more = td.fn(ctx, Run(ln, size, first=(k == 0), last=(k == n - 1)), _params(td, it, where))
        for x in items:
            if x.in_path and x.kind == "reducer" and x.size:
                size = x.size
        out += items
        extra += more
    ln.items = out
    return extra


def expand(model: PidModel, profile: Optional[Profile] = None) -> PidModel:
    """A new model with every template call expanded. Items that are not template calls are kept as the same
    objects, so code that edits the written model (elaborate) can find them in the expanded one."""
    if model.expanded:
        return model
    profile = profile or Profile.load(model.profile)
    ctx = _Ctx(model, profile)
    for k, call in enumerate(model.assemblies):
        td = TEMPLATES.get(call.use)
        where = f"assembly {k + 1} ({call.use})"
        if td is None:
            raise TemplateError(f"{where}: no template '{call.use}'; known: {sorted(TEMPLATES)}")
        if td.where != "assembly":
            raise TemplateError(f"{where}: '{call.use}' goes in a line's items, not in assemblies")
        td.fn(ctx, _params(td, call, where))
    lines = [ln.model_copy(update={"items": list(ln.items), "notes": list(ln.notes)}) for ln in model.lines]
    lines += ctx.lines
    queue = list(lines)
    while queue:
        ln = queue.pop(0)
        more = _expand_line(ctx, ln)
        lines += more
        queue += more
    _light_ends_drains(ctx, lines)
    return model.model_copy(update={"equipment": ctx.equipment, "lines": lines, "instruments": ctx.instruments,
                                    "assemblies": []})


def _light_ends_drains(ctx: "_Ctx", lines: list[Line]) -> None:
    """Every drain and bleed a template made in light-ends service gets two valves (TR-13).

    One pass at the end, so every template gets it without each one knowing about it. Items written
    by hand are left alone: check_model reports them and elaborate fixes them, as an assumption.
    """
    fluids = {f.id: f for f in ctx.src.fluids}

    def light(fid):
        f = fluids.get(fid)
        return f is not None and "light-ends" in f.hazards

    def mark(items):
        for it in items:
            if isinstance(it, Item) and it.origin and it.kind == "valve" and it.role in ("drain", "bleed"):
                it.double = True

    for ln in lines:
        if light(ln.fluid):
            mark(ln.items)
    for e in ctx.equipment:
        for n in e.nozzles:
            if light(n.fluid or e.contents):
                mark(n.items)


def describe() -> str:
    out = []
    for name, td in TEMPLATES.items():
        out.append(f"{name} ({'in a line' if td.where == 'line' else 'assembly'})")
        out.append("  " + " ".join(td.doc.split()))
        for fname, f in td.params.model_fields.items():
            req = "required" if f.is_required() else f"default {f.default!r}"
            desc = f" - {f.description}" if f.description else ""
            out.append(f"    {f.alias or fname}: {req}{desc}")
        out.append("")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Expand the template calls in a P&ID model.")
    ap.add_argument("model", nargs="?")
    ap.add_argument("-o", "--out", help="write the expanded model here (default: print it)")
    ap.add_argument("--list", action="store_true", help="list the templates and their options")
    a = ap.parse_args(argv)
    if a.list or not a.model:
        print(describe())
        return 0
    try:
        m = expand(load_raw(a.model))
    except (TemplateError, ValidationError) as e:
        print(e)
        return 1
    text = json.dumps(m.model_dump(by_alias=True, exclude_defaults=True), indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
