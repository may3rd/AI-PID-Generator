"""Map a P&ID model onto the DEXPI 2.0.1 plant model.

    python -m pidgen.dexpi.map_model model.json -o out/model.dexpi.xml

DEXPI carries the topology and data of the P&ID; the SVG sheets stay the
drawing. Both are generated from the same model, so they cannot disagree. The
file is written only when it passes both validation layers (the DEXPI XSD and
the metamodel check), the same rule pid-to-kg uses.

What maps to what:

- Equipment: the closest concrete DEXPI class, with its tag and description.
  Every nozzle is a ``ProcessNozzle`` (``InstrumentNozzle`` for an instrument
  connection) with its id as ``SubTagName``.
- Lines: one ``PipingNetworkSystem`` per line number. Each part of the line on
  a sheet is one or more ``PipingNetworkSegment``: a spec break starts a new
  segment with the new piping class. Valves and fittings are the segment's
  items, joined by ``Pipe`` connections in flow order. A side item (bleed,
  drain, vent, instrument tap) hangs off a ``PipeTee`` on its own branch segment.
- Nozzle-mounted items (a vessel's vent, drain or instrument root valve) form a
  segment of their own, starting at the nozzle.
- Off-page connectors: where a line leaves one sheet and enters another, a
  ``FlowOutPipeOffPageConnector`` and a ``FlowInPipeOffPageConnector`` that
  reference each other, numbered by line and described with the partner's
  drawing and zone. Battery limits and utility headers are connectors with a
  description and no partner.
- Instruments: one ``ProcessInstrumentationFunction`` each, with its letters,
  location and, for a measurement, a ``ProcessSignalGeneratingFunction`` whose
  sensing location is the tapped segment, nozzle or flow element.
- Loops: ``InstrumentationLoopFunction``; measurement to controller and
  controller to valve signals; each final element an ``ActuatingFunction`` and
  ``ActuatingSystem`` with the valve and its fail action.
- Interlocks: a function numbered by the interlock, with signals from each
  cause and to each effect. Signals that cross sheets go through a pair of
  signal off-page connectors.

What DEXPI 2.0.1 does not carry here is listed in the report rather than
dropped silently: valve positions (NC, CSO), set pressures, fail-indeterminate,
notes and basis.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .. import __version__
from ..isa import parse_isa_tag
from ..model import PidModel, load
from ..profile import Profile
from .metamodel import LOCAL, Metamodel
from .validate import ValidationResult, validate_bytes
from .writer import DateTime, EnumValue, MultiLang, Obj, to_xml

EQUIPMENT = {
    "vessel": "Vessel", "drum": "Vessel", "reactor": "Vessel", "column": "ProcessColumn", "tank": "Tank",
    "exchanger": "TubularHeatExchanger", "reboiler": "TubularHeatExchanger", "condenser": "TubularHeatExchanger",
    "air-cooler": "HeatExchanger", "heater": "HeatExchanger",
    "pump-centrifugal": "CentrifugalPump", "pump-pd": "ReciprocatingPump",
    "compressor": "Compressor", "blower": "Blower", "filter": "Filter", "agitator": "Agitator",
    "sphere": "Vessel", "scrubber": "ProcessColumn", "cooling-tower": "CoolingTower",
    "vacuum-pump": "RotaryCompressor", "turbine": "SteamTurbine", "motor": "AlternatingCurrentMotor",
    "silo": "Silo", "bin": "Silo", "conveyor": "Conveyor", "dryer": "Dryer",
    "boiler": "SteamGenerator", "stack": "Chimney",
}
#: A more exact class where the symbol says more than the kind (a gear pump is a pump-pd).
EQUIPMENT_BY_SYMBOL = {
    "equipment/pump-gear": "RotaryPump", "equipment/pump-screw": "RotaryPump",
    "equipment/compressor-reciprocating": "ReciprocatingCompressor", "equipment/compressor-screw": "RotaryCompressor",
}
BODIES = {
    "gate": "GateValve", "knife-gate": "GateValve", "globe": "GlobeValve", "ball": "BallValve",
    "butterfly": "ButterflyValve", "plug": "PlugValve", "needle": "NeedleValve", "angle": "AngleGlobeValve",
}
CHECKS = {"swing": "SwingCheckValve", "stop-check": "GlobeCheckValve"}
FLOW_ELEMENTS = {"magnetic": "ElectromagneticFlowMeter", "coriolis": "MassFlowMeasuringElement",
                 "vortex": "VolumeFlowMeasuringElement", "venturi": "VenturiTube", "turbine": "TurbineFlowMeter",
                 "ultrasonic": "VolumeFlowMeasuringElement", "thermal": "MassFlowMeasuringElement"}
BLINDS = {"blind-flange": "BlindFlange", "spade": "PipeFlangeSpade", "spacer": "PipeFlangeSpacer"}
SIMPLE_ITEMS = {
    "rupture_disc": "RuptureDisc", "reducer": "PipeReducer", "steam_trap": "SteamTrap", "sight_glass": "SightGlass",
    "restriction_orifice": "RestrictionOrifice", "tee": "PipeTee", "hose_connection": "Hose",
    "flame_arrester": "FlameArrestor", "expansion_joint": "Compensator", "psv": "SpringLoadedGlobeSafetyValve",
    "silencer": "Silencer",
}
CLOSURES = {"blind": "BlindFlange", "cap": "PipeCap", "plug": "PipePlug"}

#: Classes this export declares itself, for things DEXPI 2.0.1 has no class for.
LOCAL_CLASSES = {
    "UnclassifiedEquipment": "Plant/ProcessEquipment.ProcessEquipment",
    # PipeFitting, not PipingComponent: it is the class that carries PipingComponentName, so a
    # tagged item DEXPI has no class for (a static mixer, a desuperheater) keeps its tag.
    "UnclassifiedPipingComponent": "Plant/Piping.PipeFitting",
    "PipeCap": "Plant/Piping.PipeFitting",
    "PipePlug": "Plant/Piping.PipeFitting",
    "SpecBreak": "Plant/Piping.PipeFitting",
}
LOCATION = {"field": "Field", "panel": "ControlPanel", "aux-panel": "ControlPanel", "rack": "ControlPanel",
            "dcs": "CentralLocation", "plc": "CentralLocation", "sis": "CentralLocation"}
FAIL = {"FO": "FailOpen", "FC": "FailClose", "FL": "FailRetainPosition", "FLC": "FailRetainPosition",
        "FLO": "FailRetainPosition"}


@dataclass
class MappingResult:
    root: Obj
    model_name: str
    model_uri: str
    local_classes: dict[str, str]
    counts: Counter
    unrepresented: dict[str, list[str]] = field(default_factory=dict)


class Mapper:
    def __init__(self, model: PidModel, profile: Profile, mm: Metamodel):
        from .. import sheets as sheets_mod

        self.m, self.p, self.mm = model, profile, mm
        self.views = sheets_mod.split(model, profile)
        self._ids: set[str] = set()
        self.local_used: dict[str, str] = {}
        self.counts: Counter = Counter()
        self.unrep: dict[str, list[str]] = defaultdict(list)
        self.root = Obj("Core/EngineeringModel")
        self.plant = Obj(self.mm.resolve("PlantModel"), self.new_id("PlantModel"))
        self.nozzles: dict[tuple[str, str], Obj] = {}
        self.equipment: dict[str, Obj] = {}
        self.tees: dict[str, Obj] = {}
        self.systems: dict[str, Obj] = {}
        self.pipe_conns: dict[tuple[str, str], Obj] = {}      # (connector id, which) -> connector
        self.items_by_tag: dict[str, tuple[Obj, Obj]] = {}     # tag -> (item, its segment)
        self.sensing: dict[str, Obj] = {}                      # instrument tag -> sensing location
        self.pif: dict[str, Obj] = {}
        self.psgf: dict[str, Obj] = {}
        self.actuating: dict[str, Obj] = {}
        self.electrical: dict[str, Obj] = {}
        self.sheet_of: dict[str, str] = {}                     # tag -> sheet it is drawn on
        self.signals_done: set[tuple[str, str]] = set()

    # ------------------------------------------------------------ helpers

    def new_id(self, prefix: str, base: str = "") -> str:
        slug = re.sub(r"[^A-Za-z0-9_]+", "_", f"{prefix}_{base}" if base else prefix).strip("_")
        cand, n = slug, 1
        while cand in self._ids:
            n += 1
            cand = f"{slug}_{n}"
        self._ids.add(cand)
        return cand

    def obj(self, simple: str, base: str = "") -> Obj:
        self.counts[simple] += 1
        if simple in LOCAL_CLASSES:
            self.local_used[simple] = LOCAL_CLASSES[simple]
            return Obj(f"/{simple}", self.new_id(simple, base))
        return Obj(self.mm.resolve(simple), self.new_id(simple, base))

    def note(self, code: str, what: str) -> None:
        if what not in self.unrep[code]:
            self.unrep[code].append(what)

    def type_of(self, o: Obj) -> str:
        return f"{LOCAL}{o.type}" if o.type.startswith("/") else o.type

    def node(self, item: Obj) -> Obj:
        return item.add("Nodes", self.obj("PipingNode", item.id))

    def pipe(self, seg: Obj, a: Optional[Obj], b: Optional[Obj]) -> Obj:
        p = seg.add("Connections", self.obj("Pipe", seg.id))
        if a is not None:
            p.ref("SourceItem", a).ref("SourceNode", self.node(a))
        if b is not None:
            p.ref("TargetItem", b).ref("TargetNode", self.node(b))
        return p

    # ---------------------------------------------------------------- run

    def run(self) -> MappingResult:
        self.root.set("ExportDateTime", DateTime(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.root.set("OriginatingSystemName", "pid-generator")
        self.root.set("OriginatingSystemVendorName", "pid-generator")
        self.root.set("OriginatingSystemVersion", __version__)
        self.root.add("ConceptualModel", self.plant)
        for v in self.views:
            for e in v.model.equipment:
                self.sheet_of[e.tag] = v.number
            for i in v.model.instruments:
                self.sheet_of.setdefault(i.tag, v.number)
            for ln in v.model.lines:
                for it in ln.items:
                    if it.tag:
                        self.sheet_of.setdefault(it.tag, v.number)
        self._equipment()
        for v in self.views:
            for ln in v.model.lines:
                self._line(v, ln)
            for e in v.model.equipment:
                for nz in e.nozzles:
                    if nz.items:
                        self._nozzle_items(e, nz)
        self._pair_pipe_connectors()
        self._instruments()
        self._loops()
        self._interlocks()
        # The XSD allows only letters, digits and underscores, not starting with a digit.
        slug = re.sub(r"[^A-Za-z0-9_]+", "_", self.m.title).strip("_") or "plant"
        if slug[0].isdigit():
            slug = f"P_{slug}"
        return MappingResult(self.root, slug, f"urn:pid-generator:{slug}", self.local_used, self.counts,
                             {k: v for k, v in self.unrep.items() if v})

    # ----------------------------------------------------------- equipment

    def _equipment(self) -> None:
        for e in self.m.equipment:
            simple = EQUIPMENT_BY_SYMBOL.get(e.symbol or "") or EQUIPMENT.get(e.kind, "UnclassifiedEquipment")
            o = self.obj(simple, e.tag).set("TagName", e.tag)
            design = None
            if e.design_p_barg is not None or e.design_t_c is not None:
                design = "design " + " / ".join(x for x in (
                    e.design_p_barg is not None and f"{e.design_p_barg:g} barg",
                    e.design_t_c is not None and f"{e.design_t_c:g} °C") if x)
            desc = "; ".join(x for x in (e.name, e.size, design, e.material and f"material {e.material}") if x)
            o.set("EquipmentDescription", MultiLang(desc))
            self.plant.add("TaggedPlantItems", o)
            self.equipment[e.tag] = o
            for nz in e.nozzles:
                cls = "InstrumentNozzle" if nz.service == "instrument" else "ProcessNozzle"
                n = o.add("Nozzles", self.obj(cls, f"{e.tag}_{nz.id}")).set("SubTagName", nz.id)
                self.nozzles[(e.tag, nz.id)] = n
            if e.design_p_barg is not None or e.design_t_c is not None:
                self.note("design_conditions_as_text", e.tag)

    # -------------------------------------------------------------- piping

    def _item_obj(self, it, base: str) -> Obj:
        k, t = it.kind, it.type or ""
        if k == "tee":
            if it.id and it.id in self.tees:
                return self.tees[it.id]
            o = self.obj("PipeTee", it.id or base)
            if it.id:
                self.tees[it.id] = o
            return o
        if k == "valve":
            simple = BODIES.get(t, "OperatedValve")
        elif k == "control_valve":
            simple = BODIES.get(t or "globe", "OperatedValve")
        elif k == "check_valve":
            simple = CHECKS.get(t, "CheckValve")
        elif k == "strainer":
            simple = "ConicalStrainer" if t == "temporary" else "Strainer"
        elif k == "blind":
            simple = BLINDS.get(t, "LineBlind")
        elif k == "flow_element":
            simple = FLOW_ELEMENTS.get(t, "FlowMeasuringElement")
        elif k == "spec_break":
            simple = "SpecBreak"
        elif k in ("cap", "plug"):
            simple = CLOSURES[k]
        else:
            simple = SIMPLE_ITEMS.get(k, "UnclassifiedPipingComponent")
        o = self.obj(simple, it.tag or it.id or base)
        name = it.tag or it.id
        label = name or f"line {base.replace('_', ' item ', 1)} {it.type or it.kind}".replace("_", " ")
        if name:
            prop = "PositionNumber" if simple == "SpringLoadedGlobeSafetyValve" else "PipingComponentName"
            o.set(prop, name)
        if it.size and simple == "PipeReducer":
            o.set("PipingComponentNumber", f'to {it.size:g}"')
        if it.position:
            self.note("valve_position", f"{label} ({it.position})")
        if it.set_pressure_barg is not None:
            self.note("set_pressure", f"{name} ({it.set_pressure_barg:g} barg)")
        if it.fail == "FI":
            self.note("fail_indeterminate", label)
        return o

    def _closure(self, it, base) -> Optional[Obj]:
        if it.end in CLOSURES:
            return self.obj(CLOSURES[it.end], base)
        return None

    def _segment(self, system: Obj, ln, part: int, spec: str) -> Obj:
        seg = system.add("Segments", self.obj("PipingNetworkSegment", f"{ln.seq}_{part}"))
        seg.set("SegmentNumber", f"{ln.seq}-{part}")
        seg.set("NominalDiameterRepresentation", self.p.line_number(ln).split("-")[0])
        seg.set("FluidCode", ln.service)
        seg.set("PipingClassCode", spec)
        return seg

    def _system(self, ln) -> Obj:
        if ln.seq not in self.systems:
            s = self.obj("PipingNetworkSystem", ln.seq)
            s.set("LineNumber", self.p.line_number(ln))
            s.set("NominalDiameterRepresentation", self.p.line_number(ln).split("-")[0])
            s.set("FluidCode", ln.service)
            s.set("PipingClassCode", ln.spec)
            self.plant.add("PipingNetworkSystems", s)
            self.systems[ln.seq] = s
            if ln.insulation:
                self.note("insulation_code", f"{ln.seq} ({ln.insulation})")
        return self.systems[ln.seq]

    def _end(self, v, ln, which: str, seg: Obj) -> Optional[Obj]:
        ep = ln.from_ if which == "from" else ln.to
        kind, _, rest = ep.partition(":")
        if kind == "tee":
            if rest not in self.tees:
                self.tees[rest] = self.obj("PipeTee", rest)
            return self.tees[rest]
        if kind in ("bl", "utility"):
            o = seg.add("Items", self.obj("FlowInPipeOffPageConnector" if which == "from"
                                          else "FlowOutPipeOffPageConnector", f"{ln.seq}_{which}"))
            o.set("PipeConnectorDescription", MultiLang(("battery limit: " if kind == "bl" else "utility: ") + rest))
            return o
        if kind == "offpage":
            conn = next((c for c in v.connectors if c.kind == "line" and c.id == ln.seq
                         and c.which == ("from" if which == "from" else "to")), None)
            o = seg.add("Items", self.obj("FlowInPipeOffPageConnector" if which == "from"
                                          else "FlowOutPipeOffPageConnector", f"{ln.seq}_{which}"))
            o.set("PipeConnectorNumber", ln.seq)
            if conn is not None:
                word = "FROM" if which == "from" else "TO"
                o.set("PipeConnectorDescription", MultiLang(
                    f"{word} {conn.partner_sheet} ({conn.partner_zone or '?'}): {conn.remote}"))
                self.pipe_conns[(conn.id, conn.which)] = o
            return o
        if kind == "open":
            self.note("open_end", f"{ln.seq} ({rest})")
            return None
        return self.nozzles.get((kind, rest))

    def _line(self, v, ln) -> None:
        system = self._system(ln)
        part = len(system.components.get("Segments", [])) + 1
        spec = ln.spec
        seg = self._segment(system, ln, part, spec)
        first_seg = seg
        prev = self._end(v, ln, "from", seg)
        if prev is not None:
            seg.ref("SourceItem", prev)
        branch = 0
        for i, it in enumerate(ln.items):
            base = f"{ln.seq}_{i}"
            if it.in_path:
                o = self._item_obj(it, base)
                seg.add("Items", o)
                if it.tag:
                    self.items_by_tag[it.tag] = (o, seg)
                self.pipe(seg, prev, o)
                prev = o
                if it.kind == "spec_break" and it.spec:
                    seg.ref("TargetItem", o)
                    part += 1
                    spec = it.spec
                    seg = self._segment(system, ln, part, spec)
                    seg.ref("SourceItem", o)
                continue
            # A side item: a tee on the run, and a branch segment off it.
            tee = seg.add("Items", self.obj("PipeTee", f"{base}_branch"))
            self.pipe(seg, prev, tee)
            prev = tee
            branch += 1
            bseg = system.add("Segments", self.obj("PipingNetworkSegment", f"{ln.seq}_b{branch}"))
            bseg.set("SegmentNumber", f"{ln.seq}-{part}-B{branch}")
            bseg.set("FluidCode", ln.service).set("PipingClassCode", spec)
            bseg.ref("SourceItem", tee)
            self._side_chain(bseg, tee, it, base, sensing=seg)
        end = self._end(v, ln, "to", seg)
        self.pipe(seg, prev, end)
        if end is not None:
            seg.ref("TargetItem", end)
        if not first_seg.references.get("SourceItem"):
            self.note("open_end", f"{ln.seq} (start)")

    def _side_chain(self, seg: Obj, start: Obj, it, base: str, sensing: Obj) -> None:
        """A side item and what closes it off, piped from ``start``: a bleed, drain or vent valve and its
        cap; or an instrument tap's root valve, with the tapped segment as the instrument's sensing location."""
        prev = start
        if it.kind in ("tap", "thermowell"):
            if it.kind == "tap" and it.root:
                root = seg.add("Items", self.obj(BODIES.get(it.root, "OperatedValve"), f"{it.tag}_root"))
                root.set("PipingComponentName", f"{it.tag} root valve")
                self.pipe(seg, prev, root)
            if it.tag:
                self.sensing[it.tag] = sensing
            return
        o = seg.add("Items", self._item_obj(it, base))
        if it.tag:
            self.items_by_tag[it.tag] = (o, seg)
        self.pipe(seg, prev, o)
        c = self._closure(it, f"{base}_end")
        if c is not None:
            seg.add("Items", c)
            self.pipe(seg, o, c)
            seg.ref("TargetItem", c)
        else:
            seg.ref("TargetItem", o)

    def _nozzle_items(self, e, nz) -> None:
        key = f"{e.tag}-{nz.id}"
        system = self.systems.get(key)
        if system is None:
            system = self.obj("PipingNetworkSystem", key)
            self.plant.add("PipingNetworkSystems", system)
            self.systems[key] = system
        noz = self.nozzles[(e.tag, nz.id)]
        seg = system.add("Segments", self.obj("PipingNetworkSegment", key))
        seg.set("SegmentNumber", key).ref("SourceItem", noz)
        prev = noz
        for i, it in enumerate(nz.items):
            base = f"{key}_{i}"
            if it.kind in ("tap", "thermowell"):
                self._side_chain(seg, prev, it, base, sensing=noz)
                continue
            o = seg.add("Items", self._item_obj(it, base))
            if it.tag:
                self.items_by_tag[it.tag] = (o, seg)
            self.pipe(seg, prev, o)
            prev = o
            c = self._closure(it, f"{base}_end")
            if c is not None:
                seg.add("Items", c)
                self.pipe(seg, o, c)
                prev = c
        if prev is not noz:
            seg.ref("TargetItem", prev)

    def _pair_pipe_connectors(self) -> None:
        for (cid, which), o in self.pipe_conns.items():
            other = self.pipe_conns.get((cid, "from" if which == "to" else "to"))
            if other is None:
                self.note("unpaired_connector", cid)
                continue
            r = o.add("ConnectorReference", self.obj("PipeOffPageConnectorObjectReference", f"{cid}_{which}"))
            r.ref("ReferencedConnector", other)

    # ----------------------------------------------------- instrumentation

    def _instruments(self) -> None:
        fe_by_t = {}
        for tag, (o, seg) in self.items_by_tag.items():
            p = parse_isa_tag(tag)
            if p and p.letters.startswith("FE"):
                fe_by_t[tag.replace("FE", "FT", 1)] = o
        for inst in self.m.instruments:
            p = parse_isa_tag(inst.tag)
            letters = p.letters if p else ""
            pif = self.plant.add("ProcessInstrumentationFunctions",
                                 self.obj("ProcessInstrumentationFunction", inst.tag))
            pif.set("ProcessInstrumentationFunctionNumber", inst.tag)
            pif.set("ProcessInstrumentationFunctionCategory", letters[:1])
            pif.set("ProcessInstrumentationFunctions", letters[1:])
            pif.set("Location", EnumValue(f"Plant/Enumerations.LocationClassification.{LOCATION[inst.location]}"))
            if inst.sis:
                self.note("sis_as_text", inst.tag)
            self.pif[inst.tag] = pif
            where = self.sensing.get(inst.tag) or fe_by_t.get(inst.tag)
            if where is None:
                # A gauge glass or switch on a bridle is tapped like a transmitter.
                where = self.sensing.get(inst.tag)
            if where is not None:
                g = pif.add("ProcessSignalGeneratingFunctions", self.obj("ProcessSignalGeneratingFunction", inst.tag))
                g.set("ProcessSignalGeneratingFunctionNumber", inst.tag)
                g.ref("SensingLocation", where)
                self.psgf[inst.tag] = g

    def _source(self, tag: str) -> Optional[Obj]:
        return self.psgf.get(tag) or self.pif.get(tag)

    def _actuator(self, tag: str, owner: Obj) -> Optional[Obj]:
        """The actuating function for a final element (a valve with this tag), owned by ``owner``."""
        if tag in self.actuating:
            return self.actuating[tag]
        if tag in self.items_by_tag:
            valve, seg = self.items_by_tag[tag]
            f = owner.add("ActuatingFunctions", self.obj("ActuatingFunction", tag))
            f.set("ActuatingFunctionNumber", tag).ref("ActuatingLocation", seg)
            system = self.plant.add("ActuatingSystems", self.obj("ActuatingSystem", tag))
            system.set("ActuatingSystemNumber", tag)
            f.ref("Systems", system)
            if self.mm.is_a(self.type_of(valve), "Plant/Piping.OperatedValve"):
                system.add("OperatedValveReference", self.obj("OperatedValveReference", tag)).ref("Valve", valve)
            it = self._item(tag)
            if it is not None and it.fail in FAIL:
                act = system.add("ControlledActuator", self.obj("ControlledActuator", tag))
                act.set("FailAction", EnumValue(f"Plant/Enumerations.FailActionClassification.{FAIL[it.fail]}"))
            self.actuating[tag] = f
            return f
        if tag in self.equipment or tag in self.pif:
            return None
        f = owner.add("ActuatingElectricalFunctions", self.obj("ActuatingElectricalFunction", tag))
        f.set("ActuatingElectricalFunctionNumber", tag)
        self.electrical[tag] = f
        return f

    def _item(self, tag):
        for ln in self.m.lines:
            for it in ln.items:
                if it.tag == tag:
                    return it
        return None

    def _signal(self, owner: Obj, a_tag: str, b_tag: str, source: Obj, target: Obj, measuring=False) -> None:
        """A signal from ``source`` to ``target``; through a pair of signal off-page connectors when the
        two ends are drawn on different sheets."""
        if (a_tag, b_tag) in self.signals_done:   # a cascade is stated by both loops
            return
        self.signals_done.add((a_tag, b_tag))
        cls = "MeasuringLineFunction" if measuring else "SignalLineFunction"
        sa, sb = self.sheet_of.get(a_tag), self.sheet_of.get(b_tag)
        if sa and sb and sa != sb:
            cid = f"{a_tag}>{b_tag}"
            out_ = self.pif.get(a_tag, owner).add("SignalConnectors", self.obj("FlowOutSignalOffPageConnector", cid))
            in_ = (self.pif.get(b_tag) or owner).add("SignalConnectors", self.obj("FlowInSignalOffPageConnector", cid))
            out_.set("SignalConnectorNumber", cid).set("SignalConnectorDescription", MultiLang(f"TO {sb}: {b_tag}"))
            in_.set("SignalConnectorNumber", cid).set("SignalConnectorDescription", MultiLang(f"FROM {sa}: {a_tag}"))
            for x, y in ((out_, in_), (in_, out_)):
                x.add("ConnectorReference", self.obj("SignalOffPageConnectorObjectReference", cid)).ref(
                    "ReferencedConnector", y)
            owner.add("SignalConveyingFunctions", self.obj(cls, f"{a_tag}_out")).ref("Source", source).ref("Target", out_)
            owner.add("SignalConveyingFunctions", self.obj("SignalLineFunction", f"{b_tag}_in")).ref("Source", in_).ref(
                "Target", target)
            self.counts["signal connector pairs"] += 1
            return
        owner.add("SignalConveyingFunctions", self.obj(cls, f"{a_tag}_{b_tag}")).ref("Source", source).ref("Target", target)

    def _loops(self) -> None:
        loops = {lp.id: lp for lp in self.m.loops}
        for lp in self.m.loops:
            obj = self.plant.add("InstrumentationLoopFunctions", self.obj("InstrumentationLoopFunction", lp.id))
            obj.set("InstrumentationLoopFunctionNumber", lp.id)
            ctrl = self.pif.get(lp.controller)
            if ctrl is None:
                self.note("loop_without_controller", lp.id)
                continue
            for t in (lp.measurement, lp.controller):
                if t in self.pif:
                    obj.ref("ProcessInstrumentationFunctions", self.pif[t])
            src = self._source(lp.measurement)
            if src is not None:
                self._signal(ctrl, lp.measurement, lp.controller, src, ctrl, measuring=lp.measurement in self.psgf)
            for t in lp.final:
                if t in self.pif:   # cascade: this controller sets the next one's setpoint
                    self._signal(ctrl, lp.controller, t, ctrl, self.pif[t])
                    continue
                target = self._actuator(t, ctrl)
                if target is None:
                    self.note("final_element_not_represented", f"{lp.id}: {t}")
                    continue
                self._signal(ctrl, lp.controller, t, ctrl, target)
            if lp.master and lp.master in loops:
                master = self.pif.get(loops[lp.master].controller)
                if master is not None:
                    self._signal(master, loops[lp.master].controller, lp.controller, master, ctrl)
            if lp.kind not in ("simple", "cascade"):
                self.note("loop_kind_as_text", f"{lp.id} ({lp.kind})")

    def _interlocks(self) -> None:
        for il in self.m.interlocks:
            f = self.plant.add("ProcessInstrumentationFunctions", self.obj("ProcessInstrumentationFunction", il.id))
            f.set("ProcessInstrumentationFunctionNumber", il.id)
            f.set("Location", EnumValue("Plant/Enumerations.LocationClassification.CentralLocation"))
            self.pif[il.id] = f
            self.sheet_of.setdefault(il.id, il.sheet or self.sheet_of.get(il.causes[0], ""))
            self.note("interlock_as_function", il.id)
            for c in il.causes:
                src = self._source(c)
                if src is not None:
                    self._signal(f, c, il.id, src, f)
            for t in il.effects:
                target = self._actuator(t, f)
                if target is not None:
                    self._signal(f, il.id, t, f, target)
                else:
                    self.note("trip_target_not_represented", f"{il.id}: {t}")


@dataclass
class Export:
    xml: bytes
    validation: ValidationResult
    mapping: MappingResult

    def report(self) -> str:
        v = self.validation
        out = [f"DEXPI 2.0.1 export: {v.objects} objects, "
               f"{'valid' if v.ok else 'NOT VALID'} (XSD {len(v.xsd_errors)} errors, metamodel {len(v.model_errors)} errors)"]
        out += [f"  XSD: {e}" for e in v.xsd_errors[:10]] + [f"  metamodel: {e}" for e in v.model_errors[:10]]
        if self.mapping.local_classes:
            out.append("Local classes (no DEXPI 2.0.1 class): " + ", ".join(sorted(self.mapping.local_classes)))
        for code, items in sorted(self.mapping.unrepresented.items()):
            out.append(f"Not carried by DEXPI here ({code}): {len(items)}: " + ", ".join(items[:8]) +
                       (" ..." if len(items) > 8 else ""))
        return "\n".join(out)


def export(model: PidModel, profile: Profile, mm: Optional[Metamodel] = None) -> Export:
    mm = mm or Metamodel()
    res = Mapper(model, profile, mm).run()
    xml = to_xml(res.root, res.model_name, res.model_uri, res.local_classes)
    return Export(xml, validate_bytes(xml), res)


def write(model: PidModel, profile: Profile, path) -> Export:
    """Write the DEXPI file only when it validates; return the export either way."""
    ex = export(model, profile)
    if ex.validation.ok:
        Path(path).write_bytes(ex.xml)
    return ex


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("model")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--profile")
    a = ap.parse_args(argv)
    model = load(a.model)
    ex = write(model, Profile.load(a.profile or model.profile), a.out)
    print(ex.report())
    return 0 if ex.validation.ok else 1


if __name__ == "__main__":
    sys.exit(main())
