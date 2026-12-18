"""The P&ID model: the single source of truth for drawings, lists and DEXPI.

A model describes the plant's topology and data. It holds no coordinates
beyond each equipment item's sheet and grid slot. Claude writes it as JSON. The
sheets, the lists and the DEXPI file are all generated from it, and
``check_model`` checks it against the engineering practices in
``references/practices/``.

Units: sizes in inches, pressures in barg, temperatures in degrees C.

Topology
--------
A **line** is one line number. It runs from ``from`` to ``to`` in the direction
of flow and carries an ordered list of **items**. In-line items, such as valves,
reducers, the control valve, strainers and tees, sit in the flow path in order.
These are *side* items, placed by position but off the flow path:

- items with role ``bleed``, ``drain``, ``vent``, ``test`` or ``root``
- instrument ``tap`` and ``thermowell`` items

Line endpoints:

=================  ===========================================================
``"V-101:N2"``      nozzle ``N2`` of equipment ``V-101``
``"tee:T3"``        the tee item with id ``T3`` on another line (a branch)
``"bl:..."``        battery limit, with the far end described
``"utility:LPS"``   a utility header
``"open:..."``      an open end: atmosphere, a drain hub, a funnel
=================  ===========================================================

A **bypass** is its own small line from one tee to another on the same line.
Items mounted straight on a nozzle, such as a drain valve and its cap or a
level gauge tap, go in ``Nozzle.items``.

Layout hints
------------
A few fields say *where* things go on the sheet, never *what* they are:

- ``Equipment.at``, ``Equipment.box`` and ``Equipment.slot``
- ``Nozzle.side`` and ``Nozzle.pos``
- ``Line.layout``
- ``Instrument.at``

They are in sheet units: an ANSI D sheet is 3400 x 2200, 100 units to the inch.
Claude places the equipment and pins what matters; the sheet builder places
everything else. Layout hints never change the engineering checks.

Judgment is recorded, not implied: any item, line or equipment can carry a
``basis`` list. A basis naming a practice rule ID tells ``check_model`` the
departure from that rule is deliberate, and it appears in the assumptions
register.
"""

from __future__ import annotations

import json
import sys
from typing import Union, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "0.1"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


Hazard = Literal["flammable", "toxic", "corrosive", "hot", "cryogenic", "asphyxiant", "high-pressure",
                 "light-ends"]
Phase = Literal["liquid", "gas", "vapor", "two-phase", "slurry", "steam", "condensate"]

ItemKind = Literal[
    "valve", "check_valve", "control_valve", "psv", "rupture_disc", "reducer", "spec_break",
    "strainer", "steam_trap", "blind", "tap", "thermowell", "flow_element", "sight_glass",
    "restriction_orifice", "tee", "cap", "plug", "hose_connection", "flame_arrester",
    "expansion_joint", "static_mixer", "desuperheater", "silencer", "rotary_valve",
    "pulsation_dampener", "isolation_kit", "vortex_breaker", "calibration_pot", "minor_equipment", "free_drain", "other",
]
Role = Literal["block", "bypass", "throttle", "bleed", "drain", "vent", "test", "root", "sample"]
Position = Literal["NO", "NC", "LO", "LC", "CSO", "CSC"]
Fail = Literal["FO", "FC", "FL", "FLC", "FLO", "FI"]
Operator = Literal["motor", "hydraulic", "solenoid", "solenoid-reset"]
End = Literal["plug", "cap", "blind", "closed", "open", "hub", "sample", "hood"]
Location = Literal["field", "panel", "aux-panel", "rack", "dcs", "plc", "sis"]
EquipmentKind = Literal[
    "vessel", "drum", "column", "reactor", "tank", "exchanger", "reboiler", "condenser",
    "air-cooler", "pump-centrifugal", "pump-pd", "compressor", "blower", "filter", "heater",
    "agitator", "package", "sphere", "scrubber", "cooling-tower", "vacuum-pump", "turbine", "motor",
    "silo", "bin", "conveyor", "dryer", "boiler", "stack", "other",
]

#: Roles whose items hang off the line instead of sitting in the flow path.
SIDE_ROLES = frozenset({"bleed", "drain", "vent", "test", "root", "sample"})
#: Kinds that are always off the flow path.
SIDE_KINDS = frozenset({"tap", "thermowell"})
#: Equipment that contains pressure and so needs a relief path, vents and drains.
VESSEL_KINDS = frozenset({"vessel", "drum", "column", "reactor", "tank", "exchanger", "reboiler", "condenser",
                          "sphere", "scrubber", "boiler"})
PUMP_KINDS = frozenset({"pump-centrifugal", "pump-pd"})


Direction = Literal["left", "right", "up", "down"]
Point = tuple[float, float]


class LineLayout(_M):
    """Where a line runs on its sheet. Every field is optional."""

    start: Optional[tuple[Optional[float], Optional[float]]] = Field(
        None, description="Sheet point for a bl:, utility: or open: start; a null coordinate is taken from "
                          "the other end, so [240, null] lines up with the nozzle it feeds")
    start_dir: Optional[Direction] = Field(None, description="Direction the line leaves its start")
    end: Optional[tuple[Optional[float], Optional[float]]] = Field(
        None, description="Sheet point for a bl:, utility: or open: end; a null coordinate is taken from the other end")
    end_dir: Optional[Direction] = Field(None, description="Direction the line arrives at its end, e.g. 'right' "
                                                           "for a line running rightwards off the sheet")
    via: list[tuple[Optional[float], Optional[float]]] = Field(
        [], description="Waypoints; null keeps the current x or y (a band or a corridor)")
    pin: dict[str, float] = Field({}, description="Item id or tag -> distance along the line from its start")
    branch: dict[str, Direction] = Field(
        {}, description="Item id or tag -> the way its small branch points (a vent, drain, bleed or instrument "
                        "tap). Only needed to overrule the builder, which already turns a branch away from "
                        "another line; the direction must be square to the run")
    flip: Union[bool, Literal["horizontal", "vertical"]] = Field(
        False, description="Put actuators and side items on the other side of the run (default: above a "
                           "horizontal run, left of a vertical one); 'vertical' or 'horizontal' flips only those runs")


class Basis(_M):
    """Why a judgment was made, or why a practice rule does not apply here."""

    rule: Optional[str] = Field(None, description="Practice rule ID this decision departs from or relies on, e.g. CV-02")
    reason: str


class Fluid(_M):
    id: str
    name: str
    phase: Phase
    hazards: list[Hazard] = Field([], description="'light-ends' marks a liquid that boils at ambient "
                                                  "temperature and atmospheric pressure, such as LPG: its drains "
                                                  "need two valves (TR-13)")
    utility: bool = False


class Item(_M):
    kind: ItemKind
    id: Optional[str] = Field(None, description="Needed for tees, which other lines connect to")
    tag: Optional[str] = Field(None, description="ISA tag for instrumented items: FV-101, PSV-101, FE-201, RO-101")
    type: Optional[str] = Field(
        None,
        description="Valve body (gate, globe, ball, butterfly, plug, diaphragm, needle, knife-gate, pinch, angle, "
                    "three-way, dbb, arc); check valve (swing, lift, piston, ball, dual-plate, nozzle, stop-check); "
                    "reducer (concentric, eccentric); strainer (temporary, y, basket); "
                    "blind (spectacle, spade, spacer, blind-flange); flow element (orifice, magnetic, coriolis, vortex, venturi, ultrasonic, turbine, thermal); "
                    "trap (ft, ib, td, thermostatic); strainer also t, conical, temporary-conical; "
                    "flow element also pitot, meter-run. The full list is pidgen/symbol_map.py")
    role: Optional[Role] = None
    size: Optional[float] = Field(None, description="Inches. For a reducer: the size after it, in flow direction")
    spec: Optional[str] = Field(None, description="For a spec_break: the piping class after the break")
    position: Optional[Position] = None
    fail: Optional[Fail] = None
    operator: Optional[Operator] = Field(None, description="Valve operator drawn on a block valve that is not hand operated: "
                                         "motor (MOV), hydraulic, solenoid, solenoid-reset (with manual reset)")
    letters: list[str] = Field([], description="Valve designation letters printed beside the valve (trim, material, "
                               "operator: M, SS, MN5, GO ...). Position and fail codes go in their own fields. "
                               "The accepted codes are the profile policy valve_letters")
    sis: bool = False
    root: Optional[str] = Field(None, description="For a tap: the root valve body, e.g. gate, ball, needle")
    second_tap: bool = Field(False, description="For a tap: the second impulse connection of a differential "
                             "instrument tapped elsewhere (a DP level or flow transmitter). It draws a root valve "
                             "and an impulse lead to the balloon drawn at the first tap, not a second balloon")
    integral_strainer: bool = False
    end: Optional[End] = Field(None, description="For vents, drains and bleeds: how the open end is closed off")
    double: bool = Field(False, description="For vents, drains and bleeds: two valves in series, as light-ends "
                                            "service needs (TR-13)")
    set_pressure_barg: Optional[float] = None
    note: Optional[str] = None
    basis: list[Basis] = []
    origin: Optional[str] = Field(None, description="Set by code: the template or elaborate rule that added it")

    @property
    def in_path(self) -> bool:
        return self.kind not in SIDE_KINDS and self.role not in SIDE_ROLES


class Nozzle(_M):
    id: str
    service: Optional[str] = Field(None, description="inlet, outlet, suction, discharge, vent, drain, relief, instrument, manway ...")
    name: Optional[str] = Field(None, description="What the connection is, in words, when the equipment has several "
                                "of one kind: 'pilot gas', 'main burner gas'. Off-page connectors name it after the "
                                "equipment, so the reader can tell the lines apart")
    size: Optional[float] = None
    side: Optional[Direction] = Field(None, description="Layout: which face of the equipment; 'up' is the top head")
    pos: Optional[float] = Field(None, description="Layout: 0..1 along that face (left to right, or top to bottom)")
    entry_anchor: Optional[str] = Field(None, description="Symbol anchor for the shell penetration when the nozzle turns between its flange and the vessel")
    tray: Optional[int] = Field(None, description="Columns: the tray the nozzle serves, counted from the top (COL-02)")
    fluid: Optional[str] = Field(None, description="Fluid on this nozzle's side (coil, jacket, tube side) when it is not the main contents")
    items: list[Item] = []
    origin: Optional[str] = Field(None, description="Set by code: the template or elaborate rule that added it")


class Equipment(_M):
    tag: str
    kind: EquipmentKind
    type: Optional[str] = Field(None, description="Variant within the kind, which changes the practice rules: "
                                                  "reboiler kettle | thermosiphon | forced; heater fired | "
                                                  "electric | steam. See pidgen/families.py")
    name: str
    symbol: Optional[str] = Field(None, description="Symbol library id; defaults by kind")
    contents: Optional[str] = Field(None, description="Fluid id of the main contents")
    design_p_barg: Optional[float] = None
    design_t_c: Optional[float] = None
    design_p2_barg: Optional[float] = Field(None, description="Exchangers: design pressure of the second side, the "
                                                              "one whose nozzles carry their own fluid (TR-07)")
    material: Optional[str] = None
    size: Optional[str] = Field(None, description="Free text: '2.4 m ID x 4.0 m T/T', '25 m3/h @ 45 m'")
    driver: Optional[str] = Field(None, description="e.g. 'motor 15 kW'")
    nozzles: list[Nozzle] = []
    relief: Optional[str] = Field(None, description="'PSV-101', 'via V-102' or 'none: <reason>'")
    min_flow_risk: bool = Field(False, description="Pumps: can the process throttle it below minimum flow?")
    seal_plan: Optional[str] = Field(None, description="Pumps and compressors: the seal arrangement, e.g. "
                                                       "'API 682 Plan 53A' (TR-09)")
    traits: list[str] = Field([], description="Override the traits the family gives this item: 'feeds-pump' adds "
                                              "one, '-liquid-inventory' removes one. Record why in basis. "
                                              "See pidgen/families.py")
    sheet: Optional[str] = None
    slot: Optional[str] = Field(None, description="Coarse grid zone on its sheet, e.g. C3")
    at: Optional[Point] = Field(None, description="Layout: sheet point for the equipment centre (overrides slot)")
    box: Optional[Point] = Field(None, description="Layout: width and height to draw it at")
    notes: list[str] = []
    basis: list[Basis] = []
    origin: Optional[str] = Field(None, description="Set by code: the template that added it")

    def nozzle(self, nid: str) -> Optional[Nozzle]:
        return next((n for n in self.nozzles if n.id == nid), None)


class Use(BaseModel):
    """A template call: ``{"use": "cv_station", "tag": "LV-101", "fail": "FC"}``.

    In a line's ``items`` it expands to items (and sometimes extra lines, such
    as a bypass). In ``assemblies`` it expands to equipment, lines and
    instruments. ``pidgen.templates`` documents each template's options.
    """

    model_config = ConfigDict(extra="allow")
    use: str


class Line(_M):
    seq: str = Field(description="Sequence number; unique in the set")
    size: float
    service: str
    spec: str
    area: Optional[str] = Field(None, description="Optional plant/unit area code for profiles whose line-number "
                                                    "format includes {area}, e.g. '21'")
    insulation: Optional[str] = None

    @field_validator("area", mode="before")
    @classmethod
    def _area_as_text(cls, v):
        if v is None or isinstance(v, str):
            return v
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v)
    fluid: str
    from_: str = Field(alias="from")
    to: str
    items: list[Union[Item, Use]] = []
    sheet: Optional[str] = Field(None, description="Sheet for a line with no equipment at either end; otherwise "
                                                   "a line's sheets follow its ends")
    flow_arrow: bool = Field(True, description="False for a line with no net flow, such as a water column or "
                             "level bridle connection: it is drawn without a flow arrowhead")
    sheet_break: Optional[str] = Field(None, description="For a line whose ends are on two sheets: the item id or tag "
                                                         "after which it leaves the first sheet, or 'start'. Default: "
                                                         "every item stays on the 'from' sheet")
    layout: LineLayout = LineLayout()
    continued: LineLayout = Field(LineLayout(), description="Layout of the part on the 'to' sheet, for a line that "
                                                            "crosses sheets: its 'start' is where the off-page "
                                                            "connector goes")
    notes: list[str] = []
    basis: list[Basis] = []
    origin: Optional[str] = Field(None, description="Set by code: the template that added it")


class Instrument(_M):
    tag: str
    location: Location = "dcs"
    dual: bool = Field(False, description="One device with two functions or services: two touching balloons")
    sis: bool = False
    service: Optional[str] = None
    alarms: list[str] = Field([], description="e.g. ['H', 'HH', 'L']")
    function: Optional[str] = Field(None, description="Computing function of a relay or function block (Y), "
                                    "drawn in a small box on the balloon per ISA-5.1: '<' low select, "
                                    "'>' high select, 'X' multiply, '÷' divide, 'Σ' sum, 'f(x)' characteriser")
    at: Optional[Point] = Field(None, description="Layout: balloon centre for an instrument with no process tap")
    mounted_on: Optional[str] = Field(None, description="Tag of the valve this instrument is fitted to, such as a "
                                      "position switch (ZSC, ZSO) on a shutoff valve. Give 'at' straight above or "
                                      "below the valve: a short solid line joins the balloon to the valve body")
    sheet: Optional[str] = Field(None, description="Sheet for an instrument with no process tap; default: its "
                                                   "measurement's sheet")
    note: Optional[str] = None
    basis: list[Basis] = []
    origin: Optional[str] = Field(None, description="Set by code: the template or elaborate rule that added it")


class Loop(_M):
    id: str
    kind: Literal["simple", "cascade", "ratio", "split-range", "selector", "feedforward", "on-off"] = "simple"
    measurement: str
    controller: str
    final: list[str] = Field(description="Tags of final elements: control valves, VFDs, dampers")
    master: Optional[str] = Field(None, description="Loop id whose output is this loop's setpoint")
    offpage: dict[str, Point] = Field({}, description="Layout: where the signal off-page connector goes beside an "
                                                     "instrument or valve whose partner is on another sheet, by its tag, "
                                                     "or by connector name 'A>B:to' / 'A>B:from' for one connector alone")
    note: Optional[str] = None
    basis: list[Basis] = []


class Interlock(_M):
    id: str
    causes: list[str]
    effects: list[str]
    sis: bool = False
    note: Optional[str] = None
    sheet: Optional[str] = Field(None, description="Sheet for the interlock; default: its first cause's sheet")
    at: Optional[Point] = Field(None, description="Layout: centre of the interlock diamond")
    offpage: dict[str, Point] = Field({}, description="Layout: signal off-page connector positions by local tag, "
                                                     "or by connector name ('CAUSE>I-1:from', 'I-1>EFFECT:to') for one connector alone")


class Revision(_M):
    rev: str
    date: str
    description: str
    by: str = ""
    checked: str = ""
    approved: str = ""


class Sheet(_M):
    number: str = Field(description="Drawing number, e.g. P&ID-101")
    title: str
    revisions: list[Revision] = []
    status: str = Field("NOT FOR CONSTRUCTION", description="Issue status shown in the title block")


class PidModel(_M):
    schema_version: Literal["0.1"] = SCHEMA_VERSION
    project: str
    title: str
    profile: str = "isa-ansi-d"
    drawn_by: str = Field("", validation_alias=AliasChoices("drawn_by", "by"),
                          description="Project metadata: name shown in the revision table BY cell when a "
                                      "revision does not give its own; blank when not supplied")
    checked_by: str = Field("", validation_alias=AliasChoices("checked_by", "checked"),
                            description="Project metadata: name shown in the revision table CHK cell when a "
                                        "revision does not give its own; blank when not supplied")
    approved_by: str = Field("", validation_alias=AliasChoices("approved_by", "approved"),
                             description="Project metadata: approver name kept for project customisation")
    fluids: list[Fluid] = []
    equipment: list[Equipment] = []
    lines: list[Line] = []
    instruments: list[Instrument] = []
    loops: list[Loop] = []
    interlocks: list[Interlock] = []
    sheets: list[Sheet] = []
    notes: list[str] = []
    holds: list[str] = []
    assemblies: list[Use] = Field([], description="Template calls that add equipment and lines: pump_set, vessel_basics ...")
    legend: Optional[bool] = Field(None, description="Draw the legend sheet; default: when there is more than one sheet")

    @property
    def expanded(self) -> bool:
        return not self.assemblies and not any(isinstance(it, Use) for ln in self.lines for it in ln.items)


def load_raw(path) -> PidModel:
    """The model as written, with template calls not yet expanded."""
    with open(path, encoding="utf-8") as f:
        return PidModel.model_validate(json.load(f))


def load(path, profile=None) -> PidModel:
    """The model with every template call expanded: what the checks, sheets and exports use."""
    from .templates import expand

    return expand(load_raw(path), profile)


def schema() -> dict:
    return PidModel.model_json_schema(by_alias=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--schema"]:
        print(json.dumps(schema(), indent=2))
    else:
        print("usage: python -m pidgen.model --schema", file=sys.stderr)
        sys.exit(2)
