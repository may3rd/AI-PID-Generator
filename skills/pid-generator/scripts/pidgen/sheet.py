"""Draw one P&ID sheet from the model.

Claude decides where equipment goes (``Equipment.at`` or ``slot``) and pins what
matters (``Line.layout``). This module does the rest:

- nozzles on the shells
- line routes
- valves and fittings spaced along their lines, in model order
- side items (bleeds, drains, vents and instrument taps) on short branches
- balloons, signal lines, interlocks, line-number labels and sheet furniture

Every drawn element carries ``data-*`` attributes naming the model object it
represents. ``check_drawing`` reads them back to confirm that the drawing
matches the model. Anything the builder cannot place well is recorded in
``issues`` for the review loop, which fixes the hints and rebuilds.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Optional

from . import furniture, symbols
from .draw import BLUE, CYAN, EQ, GREEN, INK, PID, RUST, SIG, SUB, esc, text_width
from .isa import parse_isa_tag
from .model import PUMP_KINDS, VESSEL_KINDS, Equipment, Item, Line, PidModel
from .profile import Profile, format_size
from .symbol_map import END_CLOSURES, LEGEND_BODIES, SHEET, UnmappedItem, VALVE_BODIES, balloon_for, symbol_for

VEC = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "up": (0.0, -1.0), "down": (0.0, 1.0)}
OPP = {"left": "right", "right": "left", "up": "down", "down": "up"}

BALLOON_R = 26.0
NOZZLE_STUB = 34.0
CORNER_MARGIN = 40.0
END_MARGIN = 44.0
MIN_GAP = 12.0
BYPASS_OFFSET = 165.0
SIDE_SCALE = 0.8

DEFAULT_SYMBOL = {
    "vessel": "equipment/vessel-vertical", "drum": "equipment/vessel-horizontal",
    "column": "equipment/column-trayed", "reactor": "equipment/reactor-jacketed",
    "tank": "equipment/tank-atmospheric", "exchanger": "equipment/exchanger-shell-tube",
    "reboiler": "equipment/reboiler-kettle", "condenser": "equipment/exchanger-shell-tube",
    "air-cooler": "equipment/air-cooler", "pump-centrifugal": "equipment/pump-centrifugal",
    "pump-pd": "equipment/pump-positive-displacement", "compressor": "equipment/compressor-centrifugal",
    "blower": "equipment/blower-fan", "filter": "equipment/filter", "heater": "equipment/fired-heater",
    "boiler": "equipment/boiler-watertube", "stack": "equipment/stack",
    "sphere": "equipment/sphere", "scrubber": "equipment/scrubber", "cooling-tower": "equipment/cooling-tower",
    "vacuum-pump": "equipment/vacuum-pump", "turbine": "equipment/driver-steam-turbine",
    "motor": "equipment/driver-motor", "silo": "equipment/silo", "bin": "equipment/bin",
    "conveyor": "equipment/conveyor-belt", "dryer": "equipment/dryer-rotary",
}
DEFAULT_NOZZLE_SIDE = {
    "inlet": "up", "outlet": "down", "vent": "up", "relief": "up", "drain": "down",
    "blanket gas": "up", "recycle return": "up", "coil inlet": "left", "coil outlet": "left",
    "instrument": "right", "manway": "left", "suction": "left", "discharge": "up",
}

SPAN = {"valve": 52, "check_valve": 52, "control_valve": 60, "reducer": 46, "strainer": 54, "blind": 48,
        "spec_break": 40, "tee": 22, "flow_element": 54, "restriction_orifice": 46, "steam_trap": 54,
        "thermowell": 46, "sight_glass": 50, "psv": 70, "rupture_disc": 48}
SIDE_SPAN = 34
#: Line ends that are not on equipment or a tee: placed from the line's layout.
FREE_ENDS = ("bl", "utility", "open", "offpage")


# ---------------------------------------------------------------- geometry helpers

def _unit(v):
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n) if n else (1.0, 0.0)


def _dir_of(v):
    v = _unit(v)
    if abs(v[0]) >= abs(v[1]):
        return "right" if v[0] > 0 else "left"
    return "down" if v[1] > 0 else "up"


def _rot_cw(v):
    """Rotate 90 degrees counter-clockwise on screen: right -> up."""
    return (v[1], -v[0])


@dataclass
class Xf:
    """Affine map: p -> M (p - c) + P."""

    m: tuple  # (a, b, c, d) columns: x' = a*x + c*y, y' = b*x + d*y
    c: tuple
    p: tuple

    def __call__(self, q):
        a, b, c, d = self.m
        x, y = q[0] - self.c[0], q[1] - self.c[1]
        return (a * x + c * y + self.p[0], b * x + d * y + self.p[1])

    def vec(self, v):
        a, b, c, d = self.m
        return (a * v[0] + c * v[1], b * v[0] + d * v[1])

    def svg(self):
        a, b, c, d = self.m
        e = self.p[0] - (a * self.c[0] + c * self.c[1])
        f = self.p[1] - (b * self.c[0] + d * self.c[1])
        return f"matrix({a:g},{b:g},{c:g},{d:g},{e:.2f},{f:.2f})"


def _xf_for(u_s, v_s, f, n, c, p, scale=1.0):
    """Map symbol flow axis u_s -> f and symbol 'up' v_s -> n, centre c -> p."""
    # M = f u_s^T + n v_s^T
    a = (f[0] * u_s[0] + n[0] * v_s[0]) * scale
    c_ = (f[0] * u_s[1] + n[0] * v_s[1]) * scale
    b = (f[1] * u_s[0] + n[1] * v_s[0]) * scale
    d = (f[1] * u_s[1] + n[1] * v_s[1]) * scale
    return Xf((a, b, c_, d), c, p)


def _through(sid):
    """(in, out) anchors of a symbol the line passes through, or None."""
    a = symbols.anchors(sid)
    for pair in (("inlet", "outlet"), ("large", "small"), ("port-a", "port-b")):
        if pair[0] in a and pair[1] in a:
            return a[pair[0]], a[pair[1]]
    return None


def _seg_cross(a, b, c, e):
    """Crossing point of a horizontal and a vertical segment, strictly inside both, or None."""
    for (p, q), (r, t) in (((a, b), (c, e)), ((c, e), (a, b))):
        if abs(p[1] - q[1]) < 1e-6 and abs(r[0] - t[0]) < 1e-6:
            x, y = r[0], p[1]
            if min(p[0], q[0]) + 2 < x < max(p[0], q[0]) - 2 and min(r[1], t[1]) + 2 < y < max(r[1], t[1]) - 2:
                return (x, y) if (p, q) == (a, b) else (x, y)
    return None


def _dist_seg(c, a, b):
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    L2 = (bx - ax) ** 2 + (by - ay) ** 2
    t = 0.0 if not L2 else max(0.0, min(1.0, ((c[0] - ax) * (bx - ax) + (c[1] - ay) * (by - ay)) / L2))
    return math.hypot(ax + t * (bx - ax) - c[0], ay + t * (by - ay) - c[1])


def _boxes_meet(a, b, gap=3.0):
    return a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap


def _reversals(pts):
    """Waypoints where an orthogonal route turns straight back on itself."""
    n = 0
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        if abs(u[0] * v[1] - u[1] * v[0]) < 1e-6 and u[0] * v[0] + u[1] * v[1] < 0:
            n += 1
    return n


def _polyline_len(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def _at(pts, s):
    """Point and unit direction at distance s along a polyline."""
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L and acc + L >= s - 1e-9:
            t = (s - acc) / L
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), _unit((b[0] - a[0], b[1] - a[1]))
        acc += L
    a, b = pts[-2], pts[-1]
    return b, _unit((b[0] - a[0], b[1] - a[1]))


def _segments(pts):
    out, acc = [], 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L > 1e-6:
            out.append((acc, acc + L, a, b))
        acc += L
    return out


def _side_normal(f, flip):
    """'Up' for horizontal runs, 'left' for vertical ones; the other way when flipped.

    flip may be True, or 'horizontal' / 'vertical' to flip only runs in that direction.
    """
    horiz = abs(f[0]) >= abs(f[1])
    n = (0.0, -1.0) if horiz else (-1.0, 0.0)
    if flip is True or (flip == "horizontal" and horiz) or (flip == "vertical" and not horiz):
        return (-n[0], -n[1])
    return n


# ---------------------------------------------------------------- the builder

@dataclass
class Placed:
    item: Item
    index: int
    s: float
    point: tuple
    f: tuple
    n: tuple
    leg: int = 0
    ports: dict = field(default_factory=dict)


FORCE_GATE = {"valves/bodies/" + b for b in ("ball", "plug", "butterfly", "knife-gate", "diaphragm", "pinch")}
HEADS_2TO1 = {"equipment/vessel-horizontal": "equipment/vessel-horizontal-2to1",
              "equipment/drum-knockout-boot": "equipment/drum-knockout-boot-2to1",
              "equipment/scrubber": "equipment/scrubber-2to1",
              "equipment/reactor-jacketed": "equipment/reactor-jacketed-2to1",
              "equipment/deaerator": "equipment/deaerator-2to1",
              "equipment/reboiler-kettle": "equipment/reboiler-kettle-2to1"}


class SheetBuilder:
    def __init__(self, model: PidModel, profile: Profile, sheet_number: Optional[str] = None,
                 sheet_no: int = 1, sheet_count: int = 1, connectors=()):
        self.m, self.p = model, profile
        self.connectors = {(c.id, c.which): c for c in connectors}
        self.conn_pos: dict[tuple[str, str], tuple] = {}            # (id, which) -> where it was drawn
        self.g = furniture.Geometry()
        self.sheet = next((s for s in model.sheets if s.number == sheet_number), None) if sheet_number else \
            (model.sheets[0] if model.sheets else None)
        self.number = self.sheet.number if self.sheet else (sheet_number or "P&ID-001")
        self.sheet_no, self.sheet_count = sheet_no, sheet_count
        self.d = PID(self.g.w, self.g.h, border=False)
        self.side_dir: dict[int, tuple] = {}   # id(Placed) -> the way a drawn side branch points
        self.issues: list[str] = []
        self.ports: dict[tuple[str, str], symbols.Port] = {}     # (equipment, nozzle) -> port
        self.eq_box: dict[str, tuple] = {}
        self.eq_shell: dict[str, tuple] = {}
        #: the visible wall of each piece of equipment, in sheet units
        self.eq_outline: dict[str, list] = {}
        self.eq_signal: dict[str, "symbols.Port"] = {}
        self.tees: dict[str, tuple] = {}                           # id -> (point, f, n)
        self.balloons: dict[str, dict] = {}                        # tag -> ports
        self.sig_dirs: dict[str, dict] = {}                        # tag -> {"in": dirs, "out": dirs} of signals drawn
        self.label_boxes: list[tuple] = []                         # item tags and notes, for signal routing
        self.functions: list[tuple] = []                           # (instrument, center) with a function block
        self.sig_runs: list[tuple] = []                            # (start, points) of signals drawn so far
        self.second_leads: list = []                               # (tag, lead end, dir, owner)
        self.item_ports: dict[str, dict] = {}                      # item tag -> ports (CV signal etc.)
        self.legs: dict[str, list] = {}                            # line seq -> [points]
        self.placed: dict[str, list[Placed]] = {}
        self.label_at: dict[str, tuple] = {}                       # line seq -> (leg, s) reserved for its number
        self.fluids = {f.id: f for f in model.fluids}

    # ------------------------------------------------------------ entry

    def on_sheet(self, obj) -> bool:
        s = getattr(obj, "sheet", None)
        return s is None or s == self.number

    def build(self) -> str:
        d = self.d
        furniture.frame(d, self.g)
        equipment = [e for e in self.m.equipment if self.on_sheet(e)]
        for i, e in enumerate(equipment):
            self._equipment(e, i)
        lines = [ln for ln in self.m.lines if self.on_sheet(ln)]
        self._layout_lines(lines)
        for ln in lines:
            self._draw_pipe(ln)
        for ln in lines:
            self._draw_items(ln)
        self._second_leads()
        for e in equipment:
            self._nozzle_items(e)
            self._tray_labels(e)
        self._instruments()
        self._signal_connectors()
        self._loops()
        self._interlocks()
        self._function_blocks()
        self._sheet_text(equipment)
        for legs in self.legs.values():
            for pts in legs:
                d._touch(pts[0], pts[-1])
        d._render_placed()
        return "\n".join(d.o) + "\n</svg>\n"

    def save(self, path):
        svg = self.build()
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
        return path

    def issue(self, msg, at=None):
        z = f" [zone {self.g.zone_of(*at)}]" if at else ""
        self.issues.append(f"{msg}{z}")

    # ------------------------------------------------------------ equipment

    def _equipment(self, e: Equipment, i: int):
        sid = e.symbol or DEFAULT_SYMBOL.get(e.kind)
        if self.p.policy.get("legend_heads") and sid in HEADS_2TO1:
            sid = HEADS_2TO1[sid]
        symbols.PAIR_FLANGES = bool(self.p.policy.get("flange_pair"))
        symbols.PAIR_SKIP = {n for t, n in self._blind_nozzles() if t == e.tag}
        if e.at:
            c = e.at
        elif e.slot:
            c = self.g.zone_center(e.slot)
        else:
            ax0, ay0, ax1, ay1 = self.g.draw_area
            c = (ax0 + 300 + i * 450, (ay0 + ay1) / 2)
            self.issue(f"{e.tag}: no 'at' or 'slot'; placed automatically", c)
        if sid is None:
            w, h = e.box or (320, 220)
            box = (c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2)
            self.d.add(f'<g data-equipment="{esc(e.tag)}"><rect x="{box[0]:g}" y="{box[1]:g}" width="{w:g}" '
                       f'height="{h:g}" fill="none" stroke="{EQ}" stroke-width="1.6" stroke-dasharray="14,4,3,4"/></g>')
            anc, shell = {}, box
        else:
            sw, sh = symbols.size(sid)
            if e.box:
                w, h = e.box
            elif e.kind in PUMP_KINDS:
                w, h = sw * 1.7, sh * 1.7
            else:
                k = 440.0 / sh if sh >= sw else 420.0 / sw
                w, h = sw * k, sh * k
            box = (c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2)
            self.d.add(f'<g data-equipment="{esc(e.tag)}">')
            anc = self.d.symbol(sid, box=box)
            self.d.add("</g>")
            shell = anc.get("shell") or box
            self.eq_shell[e.tag] = shell
            if "signal" in anc:
                # A machine's own control point (a fan motor, a pump's stroke adjuster): signals land here.
                self.eq_signal[e.tag] = anc["signal"]
                a = anc["signal"]
                self.d.add(f'<g data-port="{esc(e.tag)}:signal" data-at="{a[0]:.1f},{a[1]:.1f}"/>')
            # The symbol keeps its aspect, so it fills only part of a box of another shape. Routing and
            # placement go by what is drawn, not by the empty rest of the box.
            at, scale = symbols.fit(sid, box)
            box = (at[0], at[1], at[0] + sw * scale, at[1] + sh * scale)
        self.eq_box[e.tag] = box
        # Nozzles: a symbol anchor of the same name, otherwise a nozzle drawn on the shell.
        by_side: dict[str, list] = {}
        for nz in e.nozzles:
            if nz.id in anc and nz.id != "shell":
                a = anc[nz.id]
                self.ports[(e.tag, nz.id)] = a
                self.d.add(f'<g data-port="{esc(e.tag)}:{esc(nz.id)}" data-at="{a[0]:.1f},{a[1]:.1f}"/>')
                continue
            side = nz.side or DEFAULT_NOZZLE_SIDE.get((nz.service or "").lower(), "right")
            by_side.setdefault(side, []).append(nz)
        sx0, sy0, sx1, sy1 = shell
        # The real outer wall, so a nozzle on a curved head starts on the curve and its flange
        # sits outside the vessel. All nozzles on one face end on one line, clear of the wall.
        polys = []
        if sid:
            at, k = symbols.fit(sid, box)
            polys = [[(at[0] + x * k, at[1] + y * k) for x, y in pts] for pts in symbols.outline(sid)]
        self.eq_outline[e.tag] = polys
        allpts = [q for pts in polys for q in pts]
        ox0 = min((q[0] for q in allpts), default=sx0)
        oy0 = min((q[1] for q in allpts), default=sy0)
        ox1 = max((q[0] for q in allpts), default=sx1)
        oy1 = max((q[1] for q in allpts), default=sy1)
        midx, midy = (sx0 + sx1) / 2, (sy0 + sy1) / 2
        for side, nzs in by_side.items():
            free = [n for n in nzs if n.pos is None]
            for nz in nzs:
                pos = nz.pos if nz.pos is not None else (free.index(nz) + 1) / (len(free) + 1)
                if side in ("up", "down"):
                    x = sx0 + (sx1 - sx0) * (0.12 + 0.76 * pos)
                    ys = symbols.outline_crossings(polys, "x", x)
                    if side == "up":
                        top = min((y for y in ys if y <= midy), default=sy0)
                        surf, end = (x, top), (x, min(oy0, top) - NOZZLE_STUB)
                    else:
                        bot = max((y for y in ys if y >= midy), default=sy1)
                        surf, end = (x, bot), (x, max(oy1, bot) + NOZZLE_STUB)
                else:
                    y = sy0 + (sy1 - sy0) * (0.08 + 0.84 * pos)
                    xs = symbols.outline_crossings(polys, "y", y)
                    if side == "left":
                        lft = min((x for x in xs if x <= midx), default=sx0)
                        surf, end = (lft, y), (min(ox0, lft) - NOZZLE_STUB, y)
                    else:
                        rgt = max((x for x in xs if x >= midx), default=sx1)
                        surf, end = (rgt, y), (max(ox1, rgt) + NOZZLE_STUB, y)
                entry = None
                if nz.entry_anchor:
                    if nz.entry_anchor not in anc:
                        raise ValueError(f"{e.tag}:{nz.id}: unknown symbol entry anchor {nz.entry_anchor}")
                    entry = anc[nz.entry_anchor]
                self._nozzle(e.tag, nz.id, surf, end, side, entry)

    def _nozzle(self, tag, nid, surf, end, side, entry=None):
        n = VEC[side]
        t = (-n[1], n[0])
        # The label sits beside the stub, clear of it and of the shell. On a head the shell curves away
        # under the label, so it goes by the outer end of the stub, not halfway along it.
        if side == "up":
            lx, ly, anchor = end[0] + 9, end[1] + 13, "start"
        elif side == "down":
            lx, ly, anchor = end[0] + 9, end[1] - 7, "start"
        else:
            lx, ly, anchor = (surf[0] + end[0]) / 2, (surf[1] + end[1]) / 2 + (20 if t[1] > 0 else -18), "middle"
        pair = ""
        stub_end = end
        if entry is None and self.p.policy.get("flange_pair") and (tag, nid) not in self._blind_nozzles():
            # facing flange pair -| |-: the stub stops at the inner face, the line starts at the outer one
            stub_end = (end[0] - n[0] * 7, end[1] - n[1] * 7)
            pair = (f'<line x1="{stub_end[0] - t[0] * 7:.1f}" y1="{stub_end[1] - t[1] * 7:.1f}" '
                    f'x2="{stub_end[0] + t[0] * 7:.1f}" y2="{stub_end[1] + t[1] * 7:.1f}" stroke="{EQ}" stroke-width="2.4"/>')
        if pair:
            lx, ly = lx - n[0] * 7, ly - n[1] * 7   # label rides with the inner flange face
        elif entry is None and (tag, nid) in self._blind_nozzles() and side in ("up", "down"):
            lx, anchor = end[0] - 26, "end"         # the blind stem takes the other side; clear of its frame
        neck = f'<line x1="{surf[0]:.1f}" y1="{surf[1]:.1f}" x2="{stub_end[0]:.1f}" y2="{stub_end[1]:.1f}" stroke="{EQ}" stroke-width="1.6"/>' + pair
        if entry is not None:
            bend = (end[0], entry[1]) if side in ("up", "down") else (entry[0], end[1])
            # Leave a visible gap in any crossed stub, with no junction at the crossing.
            neck = (f'<line x1="{entry[0]:.1f}" y1="{entry[1]:.1f}" x2="{bend[0]:.1f}" y2="{bend[1]:.1f}" stroke="white" stroke-width="8"/>'
                    f'<path d="M {entry[0]:.1f},{entry[1]:.1f} L {bend[0]:.1f},{bend[1]:.1f} L {end[0]:.1f},{end[1]:.1f}" fill="none" stroke="{EQ}" stroke-width="1.6"/>')
            if any(line.to == f"{tag}:{nid}" for line in self.m.lines):
                # Repeat the inlet flow arrow on the final leg, clear of the bend and shell.
                mid = ((bend[0] + entry[0]) / 2, (bend[1] + entry[1]) / 2)
                neck += (f'<path d="M {bend[0]:.1f},{bend[1]:.1f} L {mid[0]:.1f},{mid[1]:.1f}" '
                         'fill="none" stroke="none" stroke-width="2.6" marker-end="url(#aGreen)"/>')
        self.d.add(
            f'<g data-port="{esc(tag)}:{esc(nid)}" data-at="{end[0]:.1f},{end[1]:.1f}">{neck}'
            f'<line x1="{end[0] - t[0] * 7:.1f}" y1="{end[1] - t[1] * 7:.1f}" x2="{end[0] + t[0] * 7:.1f}" '
            f'y2="{end[1] + t[1] * 7:.1f}" stroke="{EQ}" stroke-width="2.4"/>'
            f'<text x="{lx:.1f}" y="{ly:.1f}" font-size="11" fill="{SUB}" text-anchor="{anchor}" '
            f'data-nozzle-label="1" data-nozzle-of="{esc(tag)}">{esc(nid)}</text></g>')
        self.ports[(tag, nid)] = symbols.Port(end[0], end[1], side, nid)

    # ------------------------------------------------------------ line layout

    def _endpoint_port(self, ln: Line, which: str, other=None):
        ep = ln.from_ if which == "from" else ln.to
        lay = ln.layout
        kind = ep.split(":", 1)[0] if ":" in ep else ""
        if kind in FREE_ENDS:
            pt = lay.start if which == "from" else lay.end
            if pt is not None and (pt[0] is None or pt[1] is None):
                if other is None:
                    self.issue(f"line {ln.seq}: a null coordinate in layout needs a placed other end")
                    pt = (pt[0] or 0.0, pt[1] or 0.0)
                else:
                    pt = (other[0] if pt[0] is None else pt[0], other[1] if pt[1] is None else pt[1])
            if pt is None:
                ax0, ay0, ax1, ay1 = self.g.draw_area
                pt = (ax0 + 120, ay0 + 80) if which == "from" else (ax1 - 120, ay0 + 80)
                self.issue(f"line {ln.seq}: no layout.{'start' if which == 'from' else 'end'} for '{ep}'", pt)
            if which == "from":
                return symbols.Port(pt[0], pt[1], lay.start_dir or "right", "start")
            return symbols.Port(pt[0], pt[1], OPP[lay.end_dir or "right"], "end")
        if kind == "tee":
            tid = ep.split(":", 1)[1]
            if tid not in self.tees:
                return None
            P, f, n = self.tees[tid]
            if which == "from":
                if lay.start_dir:
                    dr = lay.start_dir
                elif other is not None:
                    dr = self._perp_toward(f, P, other)
                else:
                    dr = _dir_of(n)
                return symbols.Port(P[0], P[1], dr, "tee")
            if lay.end_dir:
                return symbols.Port(P[0], P[1], OPP[lay.end_dir], "tee")
            dr = self._perp_toward(f, P, other) if other is not None else _dir_of(n)
            return symbols.Port(P[0], P[1], dr, "tee")
        tag, _, noz = ep.rpartition(":")
        port = self.ports.get((tag, noz))
        if port is None:
            self.issue(f"line {ln.seq}: '{ep}' is not drawn on this sheet")
        return port

    @staticmethod
    def _perp_toward(f, P, other):
        if abs(f[0]) >= abs(f[1]):
            return "down" if other[1] > P[1] else "up"
        return "right" if other[0] > P[0] else "left"

    def _layout_lines(self, lines):
        pending = list(lines)
        for _ in range(len(lines) + 1):
            if not pending:
                break
            nxt = []
            for ln in pending:
                if not self._layout_line(ln):
                    nxt.append(ln)
            if len(nxt) == len(pending):
                for ln in nxt:
                    self.issue(f"line {ln.seq}: its tee is on a line that could not be laid out")
                break
            pending = nxt

    def _layout_line(self, ln: Line) -> bool:
        lay = ln.layout
        kf, kt = ln.from_.split(":", 1)[0], ln.to.split(":", 1)[0]
        if kf == "tee" and ln.from_[4:] not in self.tees or kt == "tee" and ln.to[4:] not in self.tees:
            return False
        # Ends first, each aware of where the other is.
        free = FREE_ENDS
        a0 = self._endpoint_port(ln, "from") if kf not in free + ("tee",) else None
        b0 = self._endpoint_port(ln, "to") if kt not in free + ("tee",) else None
        if kf in free:
            a0 = self._endpoint_port(ln, "from", other=b0)
        if kt in free:
            b0 = self._endpoint_port(ln, "to", other=a0)
        a = a0 or self._endpoint_port(ln, "from", other=b0 or (self.tees.get(ln.to[4:], (None,))[0]))
        b = b0 or self._endpoint_port(ln, "to", other=a)
        if a is None or b is None:
            self.legs[ln.seq] = []
            self.placed[ln.seq] = []
            return True
        psv_i = next((i for i, it in enumerate(ln.items) if it.kind == "psv"), None)
        if kf == kt == "tee" and self.tees[ln.from_[4:]][1] == self.tees[ln.to[4:]][1] and lay.via == []:
            # A bypass: out, along, and back, on the side the parent's actuators are not on.
            P1, f, n = self.tees[ln.from_[4:]]
            P2 = self.tees[ln.to[4:]][0]
            off = -BYPASS_OFFSET if not lay.start_dir else BYPASS_OFFSET
            nn = (-n[0], -n[1]) if lay.start_dir is None else VEC[lay.start_dir]
            off = BYPASS_OFFSET
            pts = [P1, (P1[0] + nn[0] * off, P1[1] + nn[1] * off), (P2[0] + nn[0] * off, P2[1] + nn[1] * off), P2]
            legs = [pts]
        elif psv_i is not None:
            legs = self._psv_legs(ln, a, b, psv_i)
        else:
            legs = [PID._route_points(a, b, lay.via, stub=30 if a.name not in ("tee",) else 24)]
        self.legs[ln.seq] = legs
        self.placed[ln.seq] = self._distribute(ln, legs, psv_i)
        for pl in self.placed[ln.seq]:
            if pl.item.kind == "tee" and pl.item.id:
                self.tees[pl.item.id] = (pl.point, pl.f, pl.n)
        return True

    def _psv_legs(self, ln, a, b, psv_i):
        before = ln.items[:psv_i]
        f1 = VEC[a.dir]
        L1 = ln.layout.pin.get(ln.items[psv_i].tag or "", 0) or \
            (END_MARGIN + sum(SPAN.get(it.kind, 48) + MIN_GAP for it in before) + 20)
        inlet = (a[0] + f1[0] * L1, a[1] + f1[1] * L1)
        sid = "valves/relief-psv"
        # Rotation taking the symbol's inlet travel (0,-1) onto f1.
        s_, c_ = f1[0], -f1[1]
        xf = Xf((c_, s_, -s_, c_), symbols.anchor(sid, "inlet"), inlet)
        out = xf(symbols.anchor(sid, "outlet"))
        odir = _dir_of(xf.vec((1.0, 0.0)))
        self._psv_xf = (ln.seq, xf)
        # A free discharge end with a null coordinate lines up with the outlet, not with the
        # inlet nozzle: otherwise the discharge leaves sideways and doubles back over the valve.
        end = ln.layout.end
        if ln.to.split(":", 1)[0] in FREE_ENDS and end is not None and None in end:
            v = VEC[odir]
            corner = (out[0] + v[0] * 30, out[1] + v[1] * 30)
            b = symbols.Port(end[0] if end[0] is not None else corner[0],
                             end[1] if end[1] is not None else corner[1], b.dir, b.name)
        leg1 = [(a[0], a[1]), inlet]
        leg2 = PID._route_points(symbols.Port(out[0], out[1], odir, "psv"), b, ln.layout.via, stub=30)
        return [leg1, leg2]

    def _distribute(self, ln: Line, legs, psv_i) -> list[Placed]:
        """Spread the items along their leg(s): model order, pins honoured, corners kept clear."""
        out: list[Placed] = []
        groups = [list(enumerate(ln.items))] if psv_i is None else \
            [list(enumerate(ln.items))[:psv_i], list(enumerate(ln.items))[psv_i + 1:]]
        for leg_no, (pts, group) in enumerate(zip(legs, groups)):
            if not group:
                # a line with nothing on it still honours a pinned line number
                if leg_no == len(legs) - 1 and ln.layout.pin.get("label") is not None:
                    self.label_at[ln.seq] = (leg_no, min(ln.layout.pin["label"], _polyline_len(pts)))
                continue
            segs = _segments(pts)
            total = _polyline_len(pts)
            usable = []
            for k, (s0, s1, _, _) in enumerate(segs):
                m0 = 170.0 if leg_no == 0 and ln.from_.startswith("bl:") else END_MARGIN
                m1 = 170.0 if leg_no == len(legs) - 1 and ln.to.startswith("bl:") else END_MARGIN
                lo = s0 + (m0 if k == 0 else CORNER_MARGIN)
                hi = s1 - (m1 if k == len(segs) - 1 else CORNER_MARGIN)
                if leg_no == 1 or (psv_i is not None and k == len(segs) - 1 and leg_no == 0):
                    lo = s0 + (24 if k == 0 else CORNER_MARGIN)
                if hi > lo:
                    usable.append([lo, hi])
            if not usable:
                usable = [[0.0, total]]
            entries = [(it.id or it.tag, self._span(it), (i, it)) for i, it in group]
            have = sum(h - l for l, h in usable)
            if leg_no == len(legs) - 1:
                # Reserve a clear stretch for the line number, so it never has to squeeze between valves.
                tw = text_width(self.p.line_number(ln), 13) + 28
                pin_lab = ln.layout.pin.get("label")
                if pin_lab is None:
                    k = len(entries) // 2
                else:
                    # Just before the first item pinned beyond the label, so unpinned items keep their order.
                    # Before the first item pinned beyond the label, and after the first pinned before it;
                    # between those, where an even spread would put that distance.
                    hi_k = next((j for j, (key, _, _) in enumerate(entries)
                                 if key in ln.layout.pin and ln.layout.pin[key] > pin_lab), len(entries))
                    lo_k = max((j + 1 for j, (key, _, _) in enumerate(entries)
                                if key in ln.layout.pin and ln.layout.pin[key] <= pin_lab), default=0)
                    est = round(len(entries) * pin_lab / max(total, 1.0))
                    k = min(max(est, lo_k), hi_k)
                trial = entries[:k] + [("label", tw, None)] + entries[k:]
                # Only when it leaves room to breathe; otherwise the label goes in the best gap left over.
                room = 1.0 if pin_lab is not None else 0.9
                if sum(e[1] for e in trial) + MIN_GAP * (len(trial) - 1) <= room * have:
                    entries = trial
            spans = [e[1] for e in entries]
            need = sum(spans) + MIN_GAP * (len(spans) - 1)
            if need > have:
                self.issue(f"line {ln.seq}: its items need {need:.0f} units of straight pipe but the route "
                           f"gives {have:.0f}; lengthen the route or move equipment apart", pts[0])
            pins = {}
            for j, (key, _, ref) in enumerate(entries):
                if key and key in ln.layout.pin and (ref is None or ref[1].kind != "psv"):
                    pins[j] = ln.layout.pin[key]
            # An eccentric reducer at a pump suction belongs on the horizontal run into the pump
            # (flat side up, so no vapour pocket); pin it there unless the model already placed it.
            last = segs[-1] if segs else None
            if last and leg_no == len(legs) - 1 and abs(last[2][1] - last[3][1]) < 1e-6 and usable:
                for j, (key, span, ref) in enumerate(entries):
                    if ref is None or j in pins:
                        continue
                    it = ref[1]
                    later = [e for e in entries[j + 1:] if e[2] is not None and e[2][1].in_path]
                    if it.kind == "reducer" and it.type == "eccentric" and not later:
                        lo, hi = usable[-1]
                        if hi - lo >= span and lo >= last[0] - 1e-6:
                            pins[j] = (lo + hi) / 2
                        elif "pump" in (next((e.kind for e in self.m.equipment if e.tag == ln.to.split(":", 1)[0]), "")):
                            self.issue(f"line {ln.seq}: the eccentric suction reducer needs a horizontal run of at "
                                       f"least {span + END_MARGIN + CORNER_MARGIN:.0f} into the pump; this one is "
                                       f"{last[1] - last[0]:.0f}", last[3])
            centers = self._spread(spans, usable, pins)
            if self.p.policy.get("blind_attached"):
                self._attach_blinds(entries, spans, centers, usable, ln, leg_no == 0, leg_no == len(legs) - 1, total)
            for (key, _, ref), s in zip(entries, centers):
                if ref is None:
                    self.label_at[ln.seq] = (leg_no, s)
                    continue
                i, it = ref
                P, f = _at(pts, s)
                out.append(Placed(it, i, s, P, f, _side_normal(f, ln.layout.flip), leg_no))
        if psv_i is not None:
            seq, xf = self._psv_xf
            it = ln.items[psv_i]
            inlet = legs[0][-1]
            out.append(Placed(it, psv_i, _polyline_len(legs[0]), inlet, VEC["up"], VEC["left"], 0,
                              {"xf": xf}))
        return sorted(out, key=lambda p: p.index)

    #: Centre-to-centre distance of a gate valve and a spectacle blind sitting flange to flange:
    #: half the valve body (20), half the blind (7) and a hairline between the flange faces.
    ATTACH = 28.0

    def _blind_nozzles(self):
        """{(equipment tag, nozzle id)} whose nearest in-path item is a spectacle blind: it sits in the nozzle flange."""
        if not hasattr(self, "_bn"):
            self._bn = set()
            if self.p.policy.get("blind_attached"):
                tags = {e.tag for e in self.m.equipment}
                for ln in self.m.lines:
                    path = [it for it in ln.items if it.in_path]
                    for ep, it in ((ln.from_, path[:1]), (ln.to, path[-1:])):
                        t, _, n = ep.partition(":")
                        if t in tags and it and it[0].kind == "blind":
                            self._bn.add((t, n))
        return self._bn

    NOZZLE_BLIND = 9.0     # centre of a blind bolted into an equipment nozzle flange, from the nozzle end

    def _attach_blinds(self, entries, spans, centers, usable, ln=None, first_leg=False, last_leg=False, total=0.0):
        """Move each spectacle blind against its neighbouring gate valve, or into the nozzle flange of equipment."""
        def run(s):
            return next((r for r in usable if r[0] - 1e-6 <= s <= r[1] + 1e-6), None)
        done = set()
        tags = {e.tag for e in self.m.equipment}
        path = [j for j, (_, _, r) in enumerate(entries) if r is not None and r[1].in_path]
        if ln is not None and path:
            for j, pos, ep, ok, o in ((path[-1], total - self.NOZZLE_BLIND, ln.to, last_leg, path[-1] - 1),
                                      (path[0], self.NOZZLE_BLIND, ln.from_, first_leg, path[0] + 1)):
                if (not ok or entries[j][2][1].kind != "blind" or ep.partition(":")[0] not in tags
                        or (0 <= o < len(entries) and abs(pos - centers[o]) < spans[o] / 2 + 9)):
                    continue
                centers[j] = pos
                done.add(j)
        for j, (_, _, ref) in enumerate(entries):
            if j in done or ref is None or ref[1].kind != "blind":
                continue
            near = [k for k in (j - 1, j + 1) if 0 <= k < len(entries) and entries[k][2] is not None
                    and entries[k][2][1].kind == "valve" and entries[k][2][1].in_path]
            if not near:
                continue
            k = min(near, key=lambda k: abs(centers[k] - centers[j]))
            new = centers[k] + (self.ATTACH if centers[j] > centers[k] else -self.ATTACH)
            o = 2 * j - k                                   # the neighbour on the far side of the blind
            if 0 <= o < len(entries) and abs(new - centers[o]) < spans[o] / 2 + 9:
                continue
            r = run(centers[k])
            if r is None or not (r[0] + 7 <= new <= r[1] - 7):
                continue
            centers[j] = new

    @staticmethod
    def _span(it: Item) -> float:
        if not it.in_path:
            return SIDE_SPAN
        return SPAN.get(it.kind, 50)

    def _spread(self, spans, usable, pins):
        """Centres in path distance. Even spacing between pins, items kept inside straight runs."""
        # Work in 'usable' coordinates u: the straight runs laid end to end.
        def s_to_u(s):
            u = 0.0
            for lo, hi in usable:
                if s <= hi:
                    return u + max(0.0, s - lo)
                u += hi - lo
            return u

        def u_to_s(u):
            # A point exactly at a run's end belongs to the next run: a pin just past a corner
            # must land after the corner, not before it.
            for k, (lo, hi) in enumerate(usable):
                if u < hi - lo or (k == len(usable) - 1 and u <= hi - lo + 1e-6):
                    return lo + u
                u -= hi - lo
            return usable[-1][1]

        U = sum(h - l for l, h in usable)
        anchors = [(-1, 0.0)] + sorted((j, s_to_u(s)) for j, s in pins.items()) + [(len(spans), U)]
        cu = [0.0] * len(spans)
        for (ja, ua), (jb, ub) in zip(anchors, anchors[1:]):
            idx = list(range(ja + 1, jb))
            if 0 <= ja < len(spans):
                cu[ja] = ua
            lo = ua + (spans[ja] / 2 if 0 <= ja < len(spans) else 0.0)
            hi = ub - (spans[jb] / 2 if 0 <= jb < len(spans) else 0.0)
            need = sum(spans[k] for k in idx)
            gap = max(MIN_GAP * 0.25, (hi - lo - need) / (len(idx) + 1)) if idx else 0.0
            x = lo
            for k in idx:
                x += gap
                cu[k] = x + spans[k] / 2
                x += spans[k]
        # Back to path distance, nudging anything that straddles a corner into the next run.
        out, prev_end = [], -1e9
        for k, u in enumerate(cu):
            s = u_to_s(u)
            h = spans[k] / 2
            for lo, hi in usable:
                if lo - 1e-6 <= s <= hi + 1e-6:
                    if s - h < lo:
                        s = lo + h
                    if s + h > hi and k not in pins:
                        nxt = [r for r in usable if r[0] > hi - 1e-6]
                        s = (nxt[0][0] + h) if nxt else hi - h
                    break
            s = max(s, prev_end + h + 2)
            out.append(s)
            prev_end = s + h
        return out

    # ------------------------------------------------------------ drawing lines

    def _color(self, ln):
        fl = self.fluids.get(ln.fluid)
        if not fl:
            return BLUE
        if fl.phase in ("steam", "condensate"):
            return RUST
        if fl.utility and fl.phase == "gas":
            return GREEN
        if fl.utility and fl.phase == "liquid":
            return CYAN
        return BLUE

    def _draw_pipe(self, ln: Line):
        legs = self.legs.get(ln.seq) or []
        if not legs:
            return
        col = self._color(ln)
        fl = self.fluids.get(ln.fluid)
        width = 2.0 if (fl and fl.utility) or ln.size < 1.5 else 2.6
        d = self.d
        d.add(f'<g data-line="{esc(ln.seq)}" data-role="pipe" data-start="{legs[0][0][0]:.1f},{legs[0][0][1]:.1f}" '
              f'data-end="{legs[-1][-1][0]:.1f},{legs[-1][-1][1]:.1f}">')
        jumps = self._crossings(ln.seq)
        for k, pts in enumerate(legs):
            last = k == len(legs) - 1 and ln.flow_arrow
            d.add(PID._ortho_path(pts, col, width, arrow=last, jumps=jumps, marker={BLUE: "aBlue", RUST: "aRust", CYAN: "aCyan",
                                                                        GREEN: "aGreen"}.get(col, "aBlue"))
                  .replace("<path ", f'<path data-leg="{k}" ', 1))
        d.add("</g>")
        self._ends(ln, legs, col)
        self._line_label(ln, legs)

    def _crossings(self, seq):
        """Points where a vertical run of another line crosses this line; horizontal runs hop over them."""
        out = []
        for other, legs in self.legs.items():
            if other == seq:
                continue
            for pts in legs:
                for a, b in zip(pts, pts[1:]):
                    if abs(a[0] - b[0]) > 1e-6:
                        continue
                    lo, hi = sorted((a[1], b[1]))
                    for mine in self.legs.get(seq, []):
                        for c, e in zip(mine, mine[1:]):
                            if abs(c[1] - e[1]) > 1e-6:
                                continue
                            if lo + 4 < c[1] < hi - 4 and min(c[0], e[0]) + 4 < a[0] < max(c[0], e[0]) - 4:
                                out.append((a[0], c[1]))
        return out

    def _ends(self, ln, legs, col):
        for which, ep in (("from", ln.from_), ("to", ln.to)):
            kind = ep.split(":", 1)[0]
            if kind not in FREE_ENDS:
                continue
            text = ep.split(":", 1)[1].strip()
            conn = self.connectors.get((ln.seq, which)) if kind == "offpage" else None
            if kind == "offpage" and conn is None:
                self.issue(f"line {ln.seq}: off-page end has no connector pair")
            pts = legs[0] if which == "from" else legs[-1]
            if which == "from":
                P, f = pts[0], _unit((pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]))
            else:
                P, f = pts[-1], _unit((pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]))
            n = _side_normal(f, False)
            if kind == "open":
                if which == "from":
                    # An open inlet (atmosphere, a hose or tote connection) gets an arrowhead into the
                    # line, as an open outlet does: a pipe end with no mark reads as a line to nowhere.
                    # Set in from the end so a stub of pipe visibly runs into it.
                    B = (P[0] + f[0] * 22, P[1] + f[1] * 22)
                    tip = (B[0] + f[0] * 14, B[1] + f[1] * 14)
                    q = _rot_cw(f)
                    a = (B[0] + q[0] * 6, B[1] + q[1] * 6)
                    b = (B[0] - q[0] * 6, B[1] - q[1] * 6)
                    self.d.add(f'<polygon points="{tip[0]:.1f},{tip[1]:.1f} {a[0]:.1f},{a[1]:.1f} {b[0]:.1f},{b[1]:.1f}" '
                               f'fill="{col}" data-open-inlet="{esc(ln.seq)}"/>')
                self._label_at(P, n, ("TO " if which == "to" else "FROM ") + text.upper(), 13, attrs=f' data-end="{esc(ln.seq)}:{which}"')
                continue
            sid = SHEET["offpage-utility"] if kind == "utility" else SHEET["offpage"]
            self.conn_pos[(ln.seq, which)] = P
            back, tip = symbols.anchor(sid, "back"), symbols.anchor(sid, "tip")
            if which == "from":
                xf = _xf_for((1, 0), (0, -1), f, n, tip, P)
            else:
                xf = _xf_for((1, 0), (0, -1), f, n, back, P)
            mid = xf(((back[0] + tip[0]) / 2, back[1]))
            extra = ""
            if conn is not None:
                extra = (f' data-partner="{esc(conn.partner_sheet)}" data-partner-zone="{esc(conn.partner_zone or "")}"'
                         f' data-line-number="{esc(conn.line_number or "").replace(chr(34), "&quot;")}"')
                text = conn.remote
            self.d.add(f'<g data-connector="{esc(ln.seq)}:{which}" data-kind="{kind}" data-at="{P[0]:.1f},{P[1]:.1f}"{extra}>'
                       f'<g transform="{xf.svg()}">{symbols.place(sid)}</g></g>')
            xs = [xf(q)[0] for q in ((0, 0), symbols.size(sid))]
            if abs(f[0]) >= abs(f[1]):
                tx, anchor = (min(xs), "start") if (f[0] > 0) == (which == "from") else (max(xs), "end")
            else:
                tx, anchor = mid[0] + 30, "start"
            from .furniture import _wrap
            rows = _wrap(text.upper(), 13, 170)
            for k, row in enumerate(rows):
                y = mid[1] - 24 - 16 * (len(rows) - 1 - k)
                self.d.add(f'<text x="{tx:.1f}" y="{y:.1f}" font-size="13" fill="{INK}" text-anchor="{anchor}" '
                           f'data-end-label="{esc(ln.seq)}:{which}">{esc(row)}</text>')
            if conn is not None:
                ref = f"{conn.partner_sheet} ({conn.partner_zone or '?'})"
                self.d.add(f'<text x="{tx:.1f}" y="{mid[1] + 36:.1f}" font-size="13" font-weight="bold" fill="{INK}" '
                           f'text-anchor="{anchor}" data-connector-ref="{esc(ln.seq)}:{which}">{esc(ref)}</text>')
            if kind == "bl":
                # The boundary goes midway between the connector and the nearest item on the line.
                sgn = 1 if which == "from" else -1
                gaps = [sgn * ((pl.point[0] - P[0]) * f[0] + (pl.point[1] - P[1]) * f[1]) - self._span(pl.item) / 2
                        for pl in self.placed.get(ln.seq, [])]
                gaps = [g for g in gaps if g > 0]
                dist = max(30.0, min(110.0, min(gaps) / 2)) if gaps else 110.0
                bp = (P[0] + sgn * f[0] * dist, P[1] + sgn * f[1] * dist)
                xf2 = _xf_for((1, 0), (0, -1), f, n, (24, 32), bp)
                self.d.add(f'<g data-boundary="{esc(ln.seq)}:{which}"><g transform="{xf2.svg()}">'
                           f'{symbols.place(SHEET["battery-limit"])}</g></g>')
                self.d.add(f'<text x="{bp[0] + 8:.1f}" y="{bp[1] + 62:.1f}" font-size="12" fill="{SUB}" '
                           f'data-inside="1">BL</text>')

    def _label_at(self, P, n, text, size, offset=20, attrs=""):
        x, y = P[0] + n[0] * offset, P[1] + n[1] * offset
        anchor = "middle" if abs(n[1]) >= abs(n[0]) else ("end" if n[0] < 0 else "start")
        if n[1] > 0.5:
            y += size
        self.d.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{INK}" text-anchor="{anchor}"{attrs}>'
                   f'{esc(text)}</text>')
        # signals routed later keep off it
        self.label_boxes.append(self._text_box(x, y, text, size, anchor))

    def _line_label(self, ln, legs):
        """Line number along the longest clear stretch, on the side away from actuators and balloons."""
        text = self.p.line_number(ln)
        size = 12.5
        tw = text_width(text, size) + 14
        best = None
        placed = self.placed.get(ln.seq, [])
        # Where other lines cross this one: a label there would be cut by the other line.
        cross = []
        for k, pts in enumerate(legs):
            for s0, s1, a, b in _segments(pts):
                for other, olegs in self.legs.items():
                    if other == ln.seq:
                        continue
                    for opts in olegs:
                        for c, e in zip(opts, opts[1:]):
                            hit = _seg_cross(a, b, c, e)
                            if hit is not None:
                                cross.append((k, s0 + math.hypot(hit[0] - a[0], hit[1] - a[1])))
        for k, pts in enumerate(legs):
            for s0, s1, a, b in _segments(pts):
                occupied = sorted([(p.s - self._span(p.item) / 2, p.s + self._span(p.item) / 2)
                                   for p in placed if p.leg == k and s0 <= p.s <= s1] +
                                  [(cs - 12, cs + 12) for ck, cs in cross if ck == k and s0 <= cs <= s1])
                free_start = k == 0 and s0 == 0 and ln.from_.split(":", 1)[0] in FREE_ENDS
                cur = s0 + (8 if free_start else 30)
                gaps = []
                for lo, hi in occupied + [(s1 - 30, s1)]:
                    if lo - cur > 0:
                        gaps.append((lo - cur, cur, lo))
                    cur = max(cur, hi)
                for g_len, g0, g1 in gaps:
                    score = g_len - (0 if g_len >= tw else 1e4)
                    if best is None or score > best[0]:
                        best = (score, pts, (g0 + g1) / 2, g_len)
        if ln.seq in self.label_at:
            leg, s = self.label_at[ln.seq]
            if not any(ck == leg and abs(cs - s) < tw / 2 + 12 for ck, cs in cross):
                best = (0, legs[leg], s, tw)
        if best is None:
            return
        _, pts, s, g_len = best
        P, f = _at(pts, s)
        n = _side_normal(f, not ln.layout.flip)
        if g_len < text_width(text, size) + 2:
            free = [w for w, ep in (("from", ln.from_), ("to", ln.to)) if ep.split(":", 1)[0] in ("bl", "utility", "offpage", "open")]
            if free:
                pts_end = legs[0] if free[0] == "from" else legs[-1]
                Q = pts_end[0] if free[0] == "from" else pts_end[-1]
                fq = _unit((pts_end[1][0] - Q[0], pts_end[1][1] - Q[1])) if free[0] == "from" else \
                    _unit((Q[0] - pts_end[-2][0], Q[1] - pts_end[-2][1]))
                if abs(fq[0]) >= abs(fq[1]):
                    cx = Q[0] - fq[0] * 50 if free[0] == "from" else Q[0] + fq[0] * 50
                    # An off-page connector carries its sheet reference just below it: go under that.
                    ep = ln.from_ if free[0] == "from" else ln.to
                    dy = 56 if ep.split(":", 1)[0] == "offpage" else 34
                    self.d.add(f'<text x="{cx:.1f}" y="{Q[1] + dy:.1f}" font-size="{size}" fill="{INK}" '
                               f'text-anchor="middle" data-line-label="{esc(ln.seq)}">{esc(text)}</text>')
                    self.label_boxes.append(self._text_box(cx, Q[1] + dy, text, size, "middle"))
                    return
                # A vertical end (a vent or relief discharge going up): beside the line, just
                # below the end, reading across.
                sgn = 1 if fq[1] < 0 else -1      # going up: text below the end; going down: above
                for dy in (70, 110, 150):
                    ty = Q[1] + sgn * dy if free[0] == "to" else Q[1] - sgn * dy
                    # clear of fittings on the riser itself (an outlet expander is ~46 long)
                    for tx, anchor in ((Q[0] + 30, "start"), (Q[0] - 30, "end")):
                        box = self._text_box(tx, ty, text, size, anchor)
                        if os.environ.get("PIDGEN_DEBUG_LABEL") == ln.seq:
                            print("DEBUG", ln.seq, box, self._text_clear(box, 4.0),
                                  [b for b in self.label_boxes if _boxes_meet(box, b)], self._symbols_clear(box))
                        if (self._text_clear(box, 4.0) and not any(_boxes_meet(box, b) for b in self.label_boxes)
                                and self._symbols_clear(box)):
                            self.d.add(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="{size}" fill="{INK}" '
                                       f'text-anchor="{anchor}" data-line-label="{esc(ln.seq)}">{esc(text)}</text>')
                            self.label_boxes.append(box)
                            return
            self.issue(f"line {ln.seq}: no clear stretch long enough for its line number", P)
        if abs(f[0]) >= abs(f[1]):
            x, y = P[0], P[1] + (n[1] * 12) + (size if n[1] > 0 else -2)
            self.d.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{INK}" text-anchor="middle" '
                       f'data-line-label="{esc(ln.seq)}">{esc(text)}</text>')
            # signals routed later keep off it
            self.label_boxes.append(self._text_box(x, y, text, size, "middle"))
        else:
            x = P[0] + n[0] * 12 + (size - 2 if n[0] > 0 else -4)
            self.d.add(f'<text x="{x:.1f}" y="{P[1]:.1f}" font-size="{size}" fill="{INK}" text-anchor="middle" '
                       f'transform="rotate(-90 {x:.1f} {P[1]:.1f})" data-line-label="{esc(ln.seq)}">{esc(text)}</text>')
            w = text_width(text, size)
            self.label_boxes.append((x - size * 0.8, P[1] - w / 2, x + size * 0.25, P[1] + w / 2))

    # ------------------------------------------------------------ drawing items

    def _draw_items(self, ln: Line):
        for pl in self.placed.get(ln.seq, []):
            attrs = (f'data-line="{esc(ln.seq)}" data-item="{pl.index}" data-kind="{pl.item.kind}" '
                     f'data-s="{pl.s:.1f}" data-leg="{pl.leg}" data-at="{pl.point[0]:.1f},{pl.point[1]:.1f}"')
            if pl.item.tag:
                attrs += f' data-tag="{esc(pl.item.tag)}"'
            self.d.add(f"<g {attrs}>")
            if pl.item.kind == "psv":
                self._draw_psv(pl, ln)
            elif pl.item.kind == "tee":
                self.d.add(f'<circle cx="{pl.point[0]:.1f}" cy="{pl.point[1]:.1f}" r="4" fill="{self._color(ln)}"/>')
            elif pl.item.in_path:
                self._draw_inline(pl, ln)
            else:
                self._draw_side(pl, ln)
            self.d.add("</g>")

    def _inline_markup(self, it: Item):
        body, act = symbol_for(it)
        if not act and it.kind == "valve" and self.p.policy.get("gate_block_valves") and body in FORCE_GATE:
            body = "valves/bodies/gate"
        if body == "valves/bodies/globe" and self.p.policy.get("globe_ring"):
            body = "valves/bodies/globe-ring"
        if not act and self.p.policy.get("legend_bodies"):
            body = LEGEND_BODIES.get(body, body)
        if body == "fittings/spectacle-blind" and self.p.policy.get("blind_style") == "stem":
            body = "fittings/spectacle-blind-stem" + {"spade": "-spade", "spacer": "-spacer"}.get(
                it.type, "-nc" if it.position == "NC" else "")
        if act:
            return body, symbols.compose(body, act, at=(0, 0))
        return body, symbols.place(body, at=(0, 0))

    def _draw_inline(self, pl: Placed, ln: Line, scale=1.0):
        it = pl.item
        try:
            body, markup = self._inline_markup(it)
        except UnmappedItem as e:
            self.issue(f"line {ln.seq}: {e}", pl.point)
            return
        thr = _through(body)
        if thr is None:
            self.issue(f"line {ln.seq}: symbol {body} has no inlet/outlet to sit on a line", pl.point)
            return
        i, o = thr
        c = ((i[0] + o[0]) / 2, (i[1] + o[1]) / 2)
        # The flow axis is snapped to the symbol's own horizontal or vertical. A symbol on a
        # straight line is never drawn at an angle, even if its anchors are off by a little.
        dx, dy = o[0] - i[0], o[1] - i[1]
        u_s = (1.0 if dx >= 0 else -1.0, 0.0) if abs(dx) >= abs(dy) else (0.0, 1.0 if dy >= 0 else -1.0)
        v_s = _rot_cw(u_s)
        if (it.kind == "reducer" and it.size and self.p.policy.get("legend_bodies")
                and it.size > self._size_before(ln, pl)):
            u_s = (-u_s[0], -u_s[1])  # expander: the symbol's large end goes downstream; v_s kept = mirror
        n = pl.n
        if abs(pl.f[0]) >= abs(pl.f[1]) and (
                (it.kind == "reducer" and (it.type or "").startswith("eccentric"))
                or (it.kind == "strainer" and it.type in (None, "y", "basket", "t"))):
            # A physical top or bottom: an eccentric reducer's flat side, a strainer's screen leg
            # hanging below the pipe. Never mirrored by layout.flip.
            n = (0.0, -1.0)
        xf = _xf_for(u_s, v_s, pl.f, n, c, pl.point, scale)
        self.d.add(f'<g transform="{xf.svg()}">{markup}</g>')
        # How far the symbol reaches on the label side, for placing its text.
        w, h = symbols.size(body)
        reach_n = max(0.0, max(((xf((x, y))[0] - pl.point[0]) * pl.n[0] + (xf((x, y))[1] - pl.point[1]) * pl.n[1])
                               for x in (0, w) for y in (0, h)))
        reach_n = max(reach_n, 34.0 + symbols.STEM_GAP if symbol_for(it)[1] else reach_n)
        if it.kind == "control_valve":
            act = symbol_for(it)[1] or "valves/actuators/diaphragm"
            sig = xf(symbols.actuator_anchor(body, act, "signal"))
            self.item_ports[it.tag] = {"signal": symbols.Port(sig[0], sig[1], _dir_of(pl.n), "signal")}
            label = f"{it.tag} ({it.fail})" if it.fail else it.tag
            self._beside_actuator(pl, [label] + (["SIS"] if it.sis else []), reach_n)
        elif it.tag:
            self._item_text(pl, it.tag, 30, bold=True, below=True)
        elif it.kind == "reducer" and it.size:
            vertical = abs(pl.f[1]) > abs(pl.f[0])
            ecc = {"eccentric": " FOT", "eccentric-fob": " FOB"}.get(it.type or "", "")
            self._item_text(pl, f'{format_size(self._size_before(ln, pl))}"x{format_size(it.size)}"{ecc}',
                            38 if vertical else 32, below=not vertical, small=True)
        elif it.kind == "spec_break" and it.spec:
            prev = self._spec_before(ln, pl)
            self._item_text(pl, f"{prev} | {it.spec}", reach_n + 8, small=True)
        elif it.kind == "strainer" and it.type in ("temporary", "temporary-conical"):
            self._item_text(pl, "TEMP", 30, below=True, small=True)
        if it.position and it.kind == "valve":
            self._item_text(pl, it.position, 30, small=True, below=True)
        if it.letters and it.kind == "valve":
            self._item_text(pl, " ".join(it.letters), 42 if it.position else 30, small=True, below=True)
        if (self.p.policy.get("valve_size_labels") and it.kind == "valve" and not it.tag
                and (it.origin or "").startswith("cv_station:")):
            off = 30 + 12 * bool(it.position) + 12 * bool(it.letters)
            self._item_text(pl, f'{format_size(self._size_before(ln, pl))}"', off, small=True, below=True)

    def _beside_actuator(self, pl, lines, reach):
        """Text next to an actuator rather than over it: the signal arrives over the top."""
        P, n = pl.point, pl.n
        horiz = abs(pl.f[0]) >= abs(pl.f[1])
        if horiz:
            x, y, anchor = P[0] + 28, P[1] + n[1] * max(reach, 36) + (0 if n[1] < 0 else 12), "start"
            step = -15 if n[1] < 0 else 15
            if step < 0:
                y -= 15 * (len(lines) - 1)
            step = 15

            def boxes(x, anchor):
                return [self._text_box(x, y + k * step, t, 13 if k == 0 else 11, anchor, k == 0)
                        for k, t in enumerate(lines)]
            # Right of the actuator unless a valve, balloon or line is there; then left of it.
            for cx, ca in ((x, "start"), (P[0] - 28, "end")):
                bs = boxes(cx, ca)
                if all(self._symbols_clear(b, 2.0, skip=pl) and self._text_clear(b)
                       and not any(_boxes_meet(b, o) for o in self.label_boxes) for b in bs):
                    x, anchor = cx, ca
                    break
        else:
            x = P[0] + n[0] * (reach - 6)
            y, anchor, step = P[1] + 44, ("start" if n[0] > 0 else "end"), 15
        for k, t in enumerate(lines):
            self.label_boxes.append(self._text_box(x, y + k * step, t, 13 if k == 0 else 11, anchor, k == 0))
            self.d.add(f'<text x="{x:.1f}" y="{y + k * step:.1f}" font-size="{13 if k == 0 else 11}" '
                       f'font-weight="{"bold" if k == 0 else "normal"}" fill="{INK}" text-anchor="{anchor}">{esc(t)}</text>')

    @staticmethod
    def _text_box(x, y, text, size, anchor, bold=False):
        w = text_width(text, size, bold)
        x0 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
        return (x0, y - size * 0.8, x0 + w, y + size * 0.25)

    def _symbols_clear(self, box, clear=4.0, skip=None):
        """True when no item on a line, balloon or equipment body touches the text box. ``skip`` is the
        item the text belongs to."""
        x0, y0, x1, y1 = box[0] - clear, box[1] - clear, box[2] + clear, box[3] + clear
        for plist in self.placed.values():
            for pl in plist:
                if pl is skip:
                    continue
                h = max(self._span(pl.item) / 2, 12.0)
                if pl.item.kind in ("psv", "control_valve"):
                    h = max(h, 30.0)
                bx0, by0 = pl.point[0] - h, pl.point[1] - h
                bx1, by1 = pl.point[0] + h, pl.point[1] + h
                # A bleed, drain or vent valve, a tap or a sample point hangs off the line on its usual
                # side (see _branch_dir): its symbol reaches well beyond the point it sits at.
                if not pl.item.in_path:
                    hang = self.side_dir.get(id(pl)) or                         ((-pl.n[0], -pl.n[1]) if pl.item.role in ("drain", "bleed", "test") else pl.n)
                    tip = (pl.point[0] + hang[0] * 64, pl.point[1] + hang[1] * 64)
                    bx0, by0 = min(bx0, tip[0] - 12), min(by0, tip[1] - 12)
                    bx1, by1 = max(bx1, tip[0] + 12), max(by1, tip[1] + 12)
                if bx0 < x1 and bx1 > x0 and by0 < y1 and by1 > y0:
                    return False
        for ports in self.balloons.values():
            c = ports["center"]
            if c[0] - BALLOON_R < x1 and c[0] + BALLOON_R > x0 and c[1] - BALLOON_R < y1 and c[1] + BALLOON_R > y0:
                return False
        return not any(b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0 for b in self.eq_box.values())

    def _text_clear(self, box, clear=4.0):
        """True when no line runs within `clear` of the text box."""
        x0, y0, x1, y1 = box[0] - clear, box[1] - clear, box[2] + clear, box[3] + clear
        for legs in self.legs.values():
            for pts in legs:
                for a, b in zip(pts, pts[1:]):
                    if min(a[0], b[0]) <= x1 and max(a[0], b[0]) >= x0 and min(a[1], b[1]) <= y1 and max(a[1], b[1]) >= y0:
                        return False
        return True

    def _size_before(self, ln, pl):
        size = ln.size
        nz = None
        if ":" in ln.from_ and ln.from_.split(":", 1)[0] not in ("tee", "bl", "utility", "open"):
            tag, _, noz = ln.from_.rpartition(":")
            e = next((e for e in self.m.equipment if e.tag == tag), None)
            nz = e.nozzle(noz) if e else None
        size = nz.size if nz is not None and nz.size else ln.size
        for it in ln.items[:pl.index]:
            if it.kind == "reducer" and it.size:
                size = it.size
        return size

    @staticmethod
    def _spec_before(ln, pl):
        spec = ln.spec
        for it in ln.items[:pl.index]:
            if it.kind == "spec_break" and it.spec:
                spec = it.spec
        return spec

    def _item_text(self, pl, text, dist, bold=False, below=False, small=False):
        """A tag or note beside an item, on its usual side unless that side is too close to another
        line; then on the other side."""
        size = 11 if small else 13
        P = pl.point
        first = (-pl.n[0], -pl.n[1]) if below else pl.n
        options = []
        for n in (first, (-first[0], -first[1])):
            if abs(n[1]) >= abs(n[0]):
                x, y = P[0], P[1] + n[1] * dist + (size * 0.8 if n[1] > 0 else 0)
                anchor = "middle"
            else:
                x, y = P[0] + n[0] * dist, P[1] + size * 0.35
                anchor = "start" if n[0] > 0 else "end"
            options.append((x, y, anchor, self._text_box(x, y, text, size, anchor, bold)))
        # Failing both sides, the same two spots slid a little along the line, either way.
        base = list(options)
        for shift in (24, -24, 44, -44):
            for x, y, anchor, _ in base:
                sx, sy = x + pl.f[0] * shift, y + pl.f[1] * shift
                options.append((sx, sy, anchor, self._text_box(sx, sy, text, size, anchor, bold)))
        def free(o):
            return not any(_boxes_meet(o[3], b) for b in self.label_boxes)
        # Clear of lines, other text and other symbols first; then of lines and text; then of lines only.
        h_own = max(self._span(pl.item) / 2, 12.0) + 4
        own = (P[0] - h_own, P[1] - h_own, P[0] + h_own, P[1] + h_own)

        def clear_of_symbols(o):
            # Clear of every other symbol, and a slid spot also clear of the item's own body.
            return self._symbols_clear(o[3], 10.0, skip=pl) and (o in base or not _boxes_meet(o[3], own, 2.0))
        x, y, anchor, box = next((o for o in options if self._text_clear(o[3]) and free(o)
                                  and clear_of_symbols(o)),
                                 next((o for o in base if self._text_clear(o[3]) and free(o)),
                                      next((o for o in base if self._text_clear(o[3])), options[0])))
        if not self._text_clear(box):
            self.issue(f"{text}: too close to a line on both sides; give the run more room or pin the item", P)
        self.label_boxes.append(box)
        w = "bold" if bold else "normal"
        self.d.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{w}" fill="{INK}" '
                   f'text-anchor="{anchor}">{esc(text)}</text>')

    def _draw_psv(self, pl: Placed, ln: Optional[Line] = None):
        xf = pl.ports["xf"]
        self.d.add(f'<g transform="{xf.svg()}">{symbols.place("valves/relief-psv")}</g>')
        top = xf((26, 16))
        it = pl.item
        lines = [it.tag or "PSV"]
        if it.set_pressure_barg is not None:
            lines.append(f"SET {it.set_pressure_barg:g} barg")
        # The tag goes up and right of the bonnet. On a riser whose discharge rises from the outlet that
        # spot can be taken, so the tag drops under the outlet, beside the inlet leg, if that is clear.
        w = max(text_width(t, 13 if k == 0 else 11) for k, t in enumerate(lines))

        def box(x, y):
            return (x - 2, y - 12, x + w + 2, y + 15 * (len(lines) - 1) + 4)
        x, y = top[0] + 34, top[1] - 4
        ov = xf.vec((1.0, 0.0))
        def on_own_items(b):
            # A reducer or valve on the PSV's own discharge leg, just past the outlet.
            for q in self.placed.get(ln.seq, []) if ln is not None else []:
                if q is pl:
                    continue
                h = max(self._span(q.item) / 2, 12.0)
                if _boxes_meet(b, (q.point[0] - h, q.point[1] - h, q.point[0] + h, q.point[1] + h)):
                    return True
            return False
        if ov[0] > 0.5 and (not self._text_clear(box(x, y)) or on_own_items(box(x, y))):
            inlet = xf(symbols.anchor("valves/relief-psv", "inlet"))
            if self._text_clear(box(inlet[0] + 8, inlet[1] + 22)):
                x, y = inlet[0] + 8, inlet[1] + 22
        self.label_boxes.append(box(x, y))
        for k, t in enumerate(lines):
            anchor = "start"
            self.d.add(f'<text x="{x:.1f}" y="{y + k * 15:.1f}" font-size="{13 if k == 0 else 11}" '
                       f'font-weight="{"bold" if k == 0 else "normal"}" fill="{INK}" text-anchor="{anchor}">{esc(t)}</text>')

    def _branch_dir(self, pl: Placed, ln: Line):
        """The way a side branch points. The default is up (or left) for vents, taps and roots, down (or
        right) for drains, bleeds and test connections. A branch that would land on another line is turned
        the other way when that side is clear; a drain is never turned upwards, because a drain drawn
        pointing up reads as a vent. layout.branch overrules all of this for one item."""
        it = pl.item
        key = next((k for k in (it.id, it.tag) if k and k in ln.layout.branch), None)
        if key:
            b = VEC[ln.layout.branch[key]]
            if abs(b[0] * pl.f[0] + b[1] * pl.f[1]) < 0.5:
                return b
            self.issue(f"line {ln.seq}: layout.branch for {key} points along the run; it must point across it",
                       pl.point)
        b = (-pl.n[0], -pl.n[1]) if it.role in ("drain", "bleed", "test") else pl.n
        if self._branch_clear(pl.point, b, ln.seq, it):
            return b
        other = (-b[0], -b[1])
        if it.role != "drain" and self._branch_clear(pl.point, other, ln.seq, it):
            return other
        what = it.tag or f"{it.role or it.kind} {it.kind if it.role else ''}".strip()
        self.issue(f"line {ln.seq}: the {what} branch has no clear side - another line is in the way; move it "
                   f"along the line with layout.pin, set layout.branch, or reroute the other line", pl.point)
        return b

    def _branch_reach(self, it: Item) -> float:
        if it.kind in ("tap", "thermowell"):
            return 22.0 + (26.0 if it.root else 0.0) + 30.0 + 2 * BALLOON_R + 6.0
        return 22.0 + 40.0 * SIDE_SCALE + (30.0 if END_CLOSURES.get(it.end or "") else 0.0) + 8.0

    def _branch_clear(self, P, b, seq, it: Item) -> bool:
        """True when no other line's route passes through the band this branch would occupy."""
        reach = self._branch_reach(it)
        half = BALLOON_R + 4.0 if it.kind in ("tap", "thermowell") else 18.0
        q = (P[0] + b[0] * reach, P[1] + b[1] * reach)
        box = (min(P[0], q[0]) - (half if b[0] == 0 else 0), min(P[1], q[1]) - (half if b[1] == 0 else 0),
               max(P[0], q[0]) + (half if b[0] == 0 else 0), max(P[1], q[1]) + (half if b[1] == 0 else 0))
        # the first few units belong to the line the branch leaves
        if b[0] == 0:
            box = (box[0], box[1] + (3 if b[1] > 0 else 0), box[2], box[3] - (3 if b[1] < 0 else 0))
        else:
            box = (box[0] + (3 if b[0] > 0 else 0), box[1], box[2] - (3 if b[0] < 0 else 0), box[3])
        for other, legs in self.legs.items():
            if other == seq:
                continue
            for pts in legs:
                for a, c in zip(pts, pts[1:]):
                    if (min(a[0], c[0]) <= box[2] and max(a[0], c[0]) >= box[0]
                            and min(a[1], c[1]) <= box[3] and max(a[1], c[1]) >= box[1]):
                        return False
        return True

    def _draw_side(self, pl: Placed, ln: Line):
        b = self._branch_dir(pl, ln)
        self.side_dir[id(pl)] = b
        self._side_assembly(pl.item, pl.point, b, along=pl.f, owner=f"line {ln.seq}")

    def _side_assembly(self, it: Item, P, b, along, owner):
        """A small branch off a line or a nozzle: valve and closure, or root valve and balloon."""
        d = self.d
        col = EQ
        stub = 22.0
        cur = (P[0] + b[0] * stub, P[1] + b[1] * stub)
        d.add(f'<line x1="{P[0]:.1f}" y1="{P[1]:.1f}" x2="{cur[0]:.1f}" y2="{cur[1]:.1f}" stroke="{col}" stroke-width="1.6"/>')
        n_side = along
        if it.kind in ("tap", "thermowell"):
            if it.kind == "tap" and it.root:
                cur = self._small_valve(it.root, cur, b, n_side, 0.65)
            if it.kind == "tap" and it.second_tap:
                # The other side of a differential instrument: its lead joins the balloon drawn at the
                # first tap, once every line is drawn.
                self.second_leads.append((it.tag, cur, b, owner))
                return
            lead_end = (cur[0] + b[0] * 30, cur[1] + b[1] * 30)
            d.add(f'<line x1="{cur[0]:.1f}" y1="{cur[1]:.1f}" x2="{lead_end[0]:.1f}" y2="{lead_end[1]:.1f}" '
                  f'stroke="{EQ}" stroke-width="1.2"/>')
            center = (lead_end[0] + b[0] * BALLOON_R, lead_end[1] + b[1] * BALLOON_R)
            inst = next((i for i in self.m.instruments if i.tag == it.tag), None)
            if inst is not None:
                self._balloon(inst, center, data_tap=owner)
                # The impulse lead arrives on this side: a signal leaving here would run along it.
                lead_side = _dir_of((-b[0], -b[1]))
                if inst.tag in self.balloons and len(self.balloons[inst.tag]) > 2:
                    self.balloons[inst.tag].pop(lead_side, None)
            return
        if it.kind == "valve":
            cur = self._small_valve(it.type or "gate", cur, b, n_side, SIDE_SCALE)
            if it.double:
                # Two valves in series (light-ends drains, TR-13), with a short spool between them.
                gap = 10.0 * SIDE_SCALE
                nxt = (cur[0] + b[0] * gap, cur[1] + b[1] * gap)
                d.add(f'<line x1="{cur[0]:.1f}" y1="{cur[1]:.1f}" x2="{nxt[0]:.1f}" y2="{nxt[1]:.1f}" '
                      f'stroke="{EQ}" stroke-width="1.6"/>')
                cur = self._small_valve(it.type or "gate", nxt, b, n_side, SIDE_SCALE)
            closure = END_CLOSURES.get(it.end or "")
            if closure and it.end == "plug" and self.p.policy.get("plug_as_letter"):
                # Real sheets: a plain valve on a stub, labelled with its size and P (plugged).
                closure = None
                lx, ly = cur[0] + b[0] * 14 + n_side[0] * 4, cur[1] + b[1] * 14 + n_side[1] * 4
                d.add(f'<text x="{lx:.1f}" y="{ly + (4 if b[1] <= 0 else 8):.1f}" font-size="11" '
                      f'text-anchor="{"start" if n_side[0] + b[0] >= 0 else "end"}" fill="{INK}">'
                      f'{esc(format_size(it.size or 0.75))}"P</text>')
            if closure:
                gap = 8.0 * SIDE_SCALE
                nxt = (cur[0] + b[0] * gap, cur[1] + b[1] * gap)
                d.add(f'<line x1="{cur[0]:.1f}" y1="{cur[1]:.1f}" x2="{nxt[0]:.1f}" y2="{nxt[1]:.1f}" '
                      f'stroke="{EQ}" stroke-width="1.6"/>')
                cur = nxt
                if "inlet" in symbols.anchors(closure):
                    xf = _xf_for((1, 0), (0, -1), b, n_side, symbols.anchor(closure, "inlet"), cur, SIDE_SCALE)
                else:  # hangs from a 'process' anchor, drawn downwards (the sample point)
                    xf = _xf_for((0, 1), (1, 0), b, n_side, symbols.anchor(closure, "process"), cur, SIDE_SCALE)
                d.add(f'<g transform="{xf.svg()}" data-closure="{it.end}">{symbols.place(closure)}</g>')
            if it.position:
                d.add(f'<text x="{cur[0] + n_side[0] * 26 + 6:.1f}" y="{cur[1] + n_side[1] * 26:.1f}" font-size="11" '
                      f'fill="{INK}">{esc(it.position)}</text>')
            return
        self.issue(f"{owner}: side item kind '{it.kind}' is not drawn")

    def _second_leads(self):
        """Run each second impulse lead to its instrument's balloon. Straight in when the balloon sits
        in line with the tap and its facing side is free (a DP transmitter between its two legs);
        otherwise out past the tap and round to the side of the balloon that faces it."""
        for tag, C, b, owner in self.second_leads:
            ports = self.balloons.get(tag)
            if not ports:
                self.issue(f"{owner}: second tap of {tag} has no balloon at a first tap to join", C)
                continue
            c = ports["center"]
            facing = _dir_of((-b[0], -b[1]))
            F = ports.get(facing)
            ahead = F is not None and ((F[0] - C[0]) * b[0] + (F[1] - C[1]) * b[1]) > 6
            across = abs((F[0] - C[0]) * b[1] - (F[1] - C[1]) * b[0]) if F is not None else 1e9
            if ahead and across < 1.0:
                self.d.add(f'<g data-impulse="{esc(tag)}"><line x1="{C[0]:.1f}" y1="{C[1]:.1f}" x2="{F[0]:.1f}" '
                           f'y2="{F[1]:.1f}" stroke="{EQ}" stroke-width="1.2"/></g>')
                ports.pop(facing, None)
                continue
            E = (C[0] + b[0] * 30, C[1] + b[1] * 30)
            side = "right" if E[0] >= c[0] else "left"
            if side not in ports:
                side = "left" if side == "right" else "right"
            P = ports.get(side)
            if P is None:
                self.issue(f"{owner}: no free side on the {tag} balloon for its second impulse lead", E)
                continue
            sx = 1.0 if side == "right" else -1.0
            # never back along the tap's own lead: step clear of it first
            x_out = max(E[0] + 24, P[0] + 24) if sx > 0 else min(E[0] - 24, P[0] - 24)
            pts = [C, E, (x_out, E[1]), (x_out, P[1]), (P[0], P[1])]
            pts = [p for k, p in enumerate(pts) if k == 0 or abs(p[0] - pts[k - 1][0]) + abs(p[1] - pts[k - 1][1]) > 0.5]
            segs = "".join(f'<line x1="{p[0]:.1f}" y1="{p[1]:.1f}" x2="{q[0]:.1f}" y2="{q[1]:.1f}" stroke="{EQ}" '
                           f'stroke-width="1.2"/>' for p, q in zip(pts, pts[1:]))
            self.d.add(f'<g data-impulse="{esc(tag)}">{segs}</g>')
            ports.pop(side, None)

    def _small_valve(self, body_type, P, b, n_side, scale):
        body, act = VALVE_BODIES.get(body_type, VALVE_BODIES["gate"])
        if not act and self.p.policy.get("gate_block_valves") and body in FORCE_GATE:
            body = "valves/bodies/gate"
        if not act and self.p.policy.get("legend_bodies"):
            body = LEGEND_BODIES.get(body, body)
        markup = symbols.compose(body, act, at=(0, 0)) if act else symbols.place(body, at=(0, 0))
        i, o = _through(body)
        span = math.hypot(o[0] - i[0], o[1] - i[1]) * scale
        c = (P[0] + b[0] * span / 2, P[1] + b[1] * span / 2)
        xf = _xf_for((1, 0), (0, -1), b, n_side, ((i[0] + o[0]) / 2, (i[1] + o[1]) / 2), c, scale)
        self.d.add(f'<g transform="{xf.svg()}" data-symbol-role="side-valve">{markup}</g>')
        return (P[0] + b[0] * span, P[1] + b[1] * span)

    def _tray_labels(self, e: Equipment):
        """'TRAY 12' beside each column nozzle that names its tray (COL-02), just outside the
        flange and above the line."""
        for nz in e.nozzles:
            if nz.tray is None:
                continue
            port = self.ports.get((e.tag, nz.id))
            if port is None:
                continue
            if port.dir in ("left", "right"):
                # Just outside the flange, above the incoming line: the stub inside the flange is
                # shorter than the text, which would then run onto the shell.
                x, y = port[0] + (-10 if port.dir == "left" else 10), port[1] - 11
                anchor = "end" if port.dir == "left" else "start"
            else:
                x, y, anchor = port[0] + 10, port[1] + (14 if port.dir == "up" else -8), "start"
            text = f"TRAY {nz.tray}"
            self.label_boxes.append(self._text_box(x, y, text, 10, anchor))
            self.d.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="10" fill="{SUB}" text-anchor="{anchor}" '
                       f'data-tray="{esc(e.tag)}:{esc(nz.id)}">{esc(text)}</text>')

    def _nozzle_items(self, e: Equipment):
        for nz in e.nozzles:
            if not nz.items:
                continue
            port = self.ports.get((e.tag, nz.id))
            if port is None:
                continue
            b = VEC[port.dir]
            along = (b[1], -b[0]) if port.dir in ("left", "right") else (-1.0, 0.0)
            if port.dir in ("left", "right"):
                along = (0.0, -1.0)
            P = (port[0], port[1])
            # A valve sitting straight on a symbol's own nozzle is a connection like a line is: without
            # this the nozzle's stub is pruned and the valve floats off the vessel.
            self.d._touch(P)
            for k, it in enumerate(nz.items):
                if it.kind in ("cap", "plug", "blind"):
                    continue  # drawn as the closure of the valve before it
                self.d.add(f'<g data-equipment-item="{esc(e.tag)}:{esc(nz.id)}" data-item="{k}" data-kind="{it.kind}"'
                           + (f' data-tag="{esc(it.tag)}"' if it.tag else "")
                           + f' data-at="{P[0]:.1f},{P[1]:.1f}">')
                self._side_assembly(it, P, b, along, owner=f"{e.tag}:{nz.id}")
                self.d.add("</g>")

    # ------------------------------------------------------------ instruments

    def _balloon(self, inst, center, data_tap=None):
        sid = balloon_for(inst)
        if sid == "instruments/bubble-sis" and self.p.policy.get("single_border_sis"):
            sid = "instruments/bubble-sis-single"
        w, _ = symbols.size(sid)
        r_sym = 14.0 if w <= 30 else 18.0
        s = BALLOON_R / r_sym
        ax, ay = symbols.anchor(sid, "center")
        at = (center[0] - ax * s, center[1] - ay * s)
        p = parse_isa_tag(inst.tag)
        top, bot = (p.letters, p.number + p.suffix) if p else (inst.tag, "")
        extra = f' data-tap="{esc(data_tap)}"' if data_tap else ""
        self.d.add(f'<g data-instrument="{esc(inst.tag)}" data-at="{center[0]:.1f},{center[1]:.1f}"{extra}>')
        self.d.add(symbols.place(sid, at=at, scale=s))
        # A diamond inside the circle (SIS) or the square (PLC) leaves less width for the letters.
        room = 1.15 * BALLOON_R if inst.sis or inst.location == "plc" else 1.55 * BALLOON_R
        fs = min(14.0, 14.0 * room / max(1e-6, text_width(top, 14, True)))
        self.d.add(f'<text x="{center[0]:.1f}" y="{center[1] - 3:.1f}" font-size="{fs:.1f}" font-weight="bold" fill="{INK}" '
                   f'text-anchor="middle" data-inside="1">{esc(top)}</text>')
        self.d.add(f'<text x="{center[0]:.1f}" y="{center[1] + 15:.1f}" font-size="12.5" fill="{INK}" '
                   f'text-anchor="middle" data-inside="1">{esc(bot)}</text>')
        if inst.function:
            # ISA-5.1 function block, drawn once the signals are in (see _function_blocks).
            self.functions.append((inst, center))
        if inst.alarms:
            self.d.add(f'<text x="{center[0] + BALLOON_R + 4:.1f}" y="{center[1] - BALLOON_R + 6:.1f}" font-size="11" '
                       f'fill="{INK}">{esc(" ".join(inst.alarms))}</text>')
            self.label_boxes.append(self._text_box(center[0] + BALLOON_R + 4, center[1] - BALLOON_R + 6,
                                                   " ".join(inst.alarms), 11, "start"))
        self.d.add("</g>")
        R = BALLOON_R * (1.0 if w <= 30 else 18.0 / 18.0 * 1.0)
        self.balloons[inst.tag] = {
            k: symbols.Port(center[0] + v[0] * R, center[1] + v[1] * R, k, k) for k, v in VEC.items()}
        self.balloons[inst.tag]["center"] = center

    def _instruments(self):
        tapped = set(self.balloons)
        for inst in self.m.instruments:
            if inst.tag in tapped:
                continue
            c = inst.at or self._auto_place(inst)
            if c is None:
                continue
            self._balloon(inst, c)
            if inst.mounted_on:
                self._mount(inst, c)

    def _mount(self, inst, c):
        """Join a valve-mounted instrument (a position switch) to its valve body with a short solid line."""
        pl = next((p for pls in self.placed.values() for p in pls if p.item.tag == inst.mounted_on), None)
        if pl is None:
            self.issue(f"{inst.tag}: mounted on {inst.mounted_on}, which is not drawn on this sheet", c)
            return
        P = pl.point
        if abs(P[0] - c[0]) > 1.0:
            self.issue(f"{inst.tag}: put its 'at' straight above or below {inst.mounted_on} at x={P[0]:.0f}", c)
            return
        side = "down" if c[1] < P[1] else "up"
        port = self.balloons[inst.tag].pop(side, None)
        if port is None:
            return
        body = (P[0], P[1] - 14.0) if side == "down" else (P[0], P[1] + 14.0)
        self.d.add(f'<g data-mount="{esc(inst.tag)}"><line x1="{port[0]:.1f}" y1="{port[1]:.1f}" x2="{body[0]:.1f}" '
                   f'y2="{body[1]:.1f}" stroke="{EQ}" stroke-width="1.2"/></g>')

    def _auto_place(self, inst):
        loop = next((lp for lp in self.m.loops if lp.controller == inst.tag), None)
        ref = self.balloons.get(loop.measurement, {}).get("center") if loop else None
        if ref is None:
            self.issue(f"{inst.tag}: no 'at' and no measured balloon to place it beside; not drawn")
            return None
        for dx, dy in ((0, -110), (110, 0), (-110, 0), (0, 110), (110, -110), (-110, -110)):
            c = (ref[0] + dx, ref[1] + dy)
            if all(math.hypot(c[0] - b["center"][0], c[1] - b["center"][1]) > 2.2 * BALLOON_R
                   for b in self.balloons.values()):
                self.issue(f"{inst.tag}: placed automatically beside {loop.measurement}; give it 'at' if it crowds", c)
                return c
        return (ref[0], ref[1] - 110)

    def _signal_connectors(self):
        """Signal off-page connectors, drawn beside the instrument or valve on this sheet and used like balloons."""
        sid = SHEET["offpage-signal"]
        w, h = symbols.size(sid)
        for (cid, which), c in self.connectors.items():
            if c.kind != "signal":
                continue
            ref = self._local_point(c.local)
            P = c.at or self._free_spot(ref)
            if P is None:
                self.issue(f"signal connector {cid}: {c.local} is not drawn, so the connector has no place")
                continue
            if not c.at:
                self.issue(f"signal connector {cid} placed automatically; give the loop's offpage[{c.local!r}], "
                           f"or offpage['{cid}:{which}'] for this connector alone, if it crowds", P)
            # Point away from the local end for 'to', toward it for 'from'.
            away = 1.0 if ref is None or P[0] >= ref[0] else -1.0
            f = (away, 0.0) if which == "to" else (-away, 0.0)
            back, tip = symbols.anchor(sid, "back"), symbols.anchor(sid, "tip")
            mid = ((back[0] + tip[0]) / 2, back[1])
            xf = _xf_for((1, 0), (0, -1), f, (0, -1), mid, P)
            key = f"SIG:{cid}:{which}"
            self.conn_pos[(cid, which)] = P
            self.d.add(f'<g data-connector="{esc(cid)}:{which}" data-kind="signal" data-at="{P[0]:.1f},{P[1]:.1f}" '
                       f'data-partner="{esc(c.partner_sheet)}" data-partner-zone="{esc(c.partner_zone or "")}">'
                       f'<g transform="{xf.svg()}">{symbols.place(sid)}</g></g>')
            self.d.add(f'<text x="{P[0]:.1f}" y="{P[1] - h / 2 - 6:.1f}" font-size="11.5" fill="{INK}" '
                       f'text-anchor="middle">{esc(c.remote)}</text>')
            self.d.add(f'<text x="{P[0]:.1f}" y="{P[1] + h / 2 + 14:.1f}" font-size="11.5" font-weight="bold" fill="{INK}" '
                       f'text-anchor="middle" data-connector-ref="{esc(cid)}:{which}">'
                       f'{esc(c.partner_sheet)} ({esc(c.partner_zone or "?")})</text>')
            hw = (w - 8) / 2
            # One way in: a signal enters a 'to' connector at its tail and leaves a 'from'
            # connector at its tip. An arrow into the side of the pentagon reads as nonsense.
            if which == "to":
                d = "left" if f[0] > 0 else "right"
                port = symbols.Port(P[0] - f[0] * hw, P[1], d, d)
            else:
                d = "right" if f[0] > 0 else "left"
                port = symbols.Port(P[0] + f[0] * hw, P[1], d, d)
            self.balloons[key] = {d: port, "center": P}

    def _local_point(self, tag):
        if tag in self.balloons:
            return self.balloons[tag]["center"]
        if tag in self.item_ports:
            sp = self.item_ports[tag]["signal"]
            return (sp[0], sp[1])
        il = next((x for x in self.m.interlocks if x.id == tag), None)
        if il is not None and il.at:
            return il.at
        return None

    def _free_spot(self, ref):
        if ref is None:
            return None
        cands = [(170, 0), (-170, 0), (0, -110), (0, 110), (170, -110), (-170, -110), (170, 110), (-170, 110),
                 (280, 0), (-280, 0), (0, -200), (0, 200)]
        segs = [(a, b) for legs in self.legs.values() for pts in legs for a, b in zip(pts, pts[1:])]
        x0, y0, x1, y1 = self.g.draw_area
        for dx, dy in cands:
            P = (ref[0] + dx, ref[1] + dy)
            if not (x0 + 80 < P[0] < x1 - 80 and y0 + 40 < P[1] < y1 - 40):
                continue
            if any(math.hypot(P[0] - b["center"][0], P[1] - b["center"][1]) < 90 for b in self.balloons.values()):
                continue
            if any(bx0 - 60 < P[0] < bx1 + 60 and by0 - 30 < P[1] < by1 + 30 for bx0, by0, bx1, by1 in self.eq_box.values()):
                continue
            if any(_dist_seg(P, a, b) < 40 for a, b in segs):
                continue
            return P
        return (ref[0] + 170, ref[1])

    def _port_toward(self, ports, target):
        c = ports.get("center")
        if c is None:
            return next(iter(ports.values()))
        dx, dy = target[0] - c[0], target[1] - c[1]
        return ports[_dir_of((dx, dy))]

    def _signal(self, a_tag, b_tag, attrs):
        a = self.balloons.get(a_tag)
        bport = None
        if b_tag in self.item_ports:
            bport = self.item_ports[b_tag]["signal"]
        elif b_tag in self.balloons:
            bport = None
        if a is None:
            self.issue(f"signal {a_tag} -> {b_tag}: {a_tag} is not drawn")
            return
        bports = [bport] if bport is not None else None
        if bports is None:
            b = self.balloons.get(b_tag)
            if b is None:
                self.issue(f"signal {a_tag} -> {b_tag}: {b_tag} is not drawn")
                return
            bports = self._ports_by_preference(b, a["center"])
        # A controller reads each incoming signal on its own side: a measurement and a remote setpoint
        # merged into one arrow cannot be told apart, and an input arriving where an output leaves reads
        # as one more output. Interlocks gather their causes on a bus and are left alone.
        il_ids = {il.id for il in self.m.interlocks}
        a_used = self.sig_dirs.get(a_tag, {}) if a_tag not in il_ids else {}
        b_used = self.sig_dirs.get(b_tag, {}) if b_tag not in il_ids and bport is None else {}
        if b_used:
            taken = b_used.get("in", set()) | b_used.get("out", set())
            bports = [p for p in bports if p.dir not in taken] or bports
        a_taken = a_used.get("in", set())

        def a_ports(target):
            ps = self._ports_by_preference(a, target)
            return [p for p in ps if p.dir not in a_taken] or ps
        best = None

        def consider(ap, bp, via, stub):
            nonlocal best
            pts = PID._route_points(ap, bp, via, stub)
            hits = self._signal_hits(pts, {a_tag, b_tag})
            if any(_dist_seg(bp, a, b) < 10 for a, b in zip(pts[:-2], pts[1:-1])):
                hits += 1
            # Running along another signal reads as one wire. A fan-out from one port or a fan-in to
            # one port is a bus and is fine; a run shared any other way hides which way each goes.
            shared = self._shared_runs(pts)
            # Running along a process line is worse still: the dashes vanish into the pipe.
            along = self._pipe_runs(pts)
            # A route that doubles back on itself reads as an overshoot: worse than sharing a run.
            score = ((hits + along) * 1e5 + _reversals(pts) * 1e5 + shared * 5e4
                     + _polyline_len(pts) + stub + 30 * len(via))
            if best is None or score < best[0]:
                best = (score, ap, bp, hits, stub, via, along)

        for bp in bports:
            for ap in a_ports((bp[0], bp[1])):
                # Ends facing each other on one line: a straight run, however short.
                if (len(PID._route_points(ap, bp, (), 0)) == 2 and
                        VEC[ap.dir][0] * (bp[0] - ap[0]) + VEC[ap.dir][1] * (bp[1] - ap[1]) > 0 and
                        VEC[bp.dir][0] * (ap[0] - bp[0]) + VEC[bp.dir][1] * (ap[1] - bp[1]) > 0):
                    consider(ap, bp, (), 0)
        for stub in (18, 36, 54):
            for bp in bports:
                for ap in a_ports((bp[0], bp[1])):
                    consider(ap, bp, (), stub)
        # A stub that turns exactly level with the far end: one corner instead of a small step.
        for bp in bports:
            for ap in a_ports((bp[0], bp[1])):
                v = VEC[ap.dir]
                ahead = v[0] * (bp[0] - ap[0]) + v[1] * (bp[1] - ap[1])
                if 8 <= ahead < 18 and bp.dir in VEC and VEC[bp.dir][0] * v[0] + VEC[bp.dir][1] * v[1] == 0:
                    consider(ap, bp, (), ahead)
        if best[0] >= 5e4:
            # No straight or single-dogleg route is clean: try corridors beside the ends and
            # bands above and below them, the way a drafter would jog a signal off a pipe.
            for bp in bports:
                for ap in a_ports((bp[0], bp[1])):
                    xs = {ap[0] + d for d in (-180, -130, -90, -50, 50, 90, 130, 180)} | {bp[0] + d for d in (-180, -130, -90, -50, 50, 90, 130, 180)}
                    ys = {ap[1] + d for d in (-180, -130, -90, -50, 50, 90, 130, 180)} | {bp[1] + d for d in (-180, -130, -90, -50, 50, 90, 130, 180)}
                    for x in xs:
                        consider(ap, bp, ((x, None),), 18)
                    for y in ys:
                        consider(ap, bp, ((None, y),), 18)
                    for x in xs:
                        for y in ys:
                            consider(ap, bp, ((x, None), (None, y)), 18)
                            consider(ap, bp, ((None, y), (x, None)), 18)
        _, aport, bport, hits, stub, via, along = best
        if os.environ.get("PIDGEN_DEBUG_SIGNAL") in (a_tag, b_tag):
            why = []
            self._signal_hits(PID._route_points(aport, bport, via, stub), {a_tag, b_tag}, why)
            print(f"DEBUG {a_tag}->{b_tag} via={via} score={best[0]:.0f} along={along} hits={why}")
        if along:
            self.issue(f"signal {a_tag} -> {b_tag} cannot avoid running along a process line; "
                       f"move {a_tag} so a clear path exists", (aport[0], aport[1]))
        if hits:
            self.issue(f"signal {a_tag} -> {b_tag} cannot avoid crossing a balloon or equipment; "
                       f"move one of them", (aport[0], aport[1]))
        self.d.add(f"<g {attrs}>")
        pts = self.d.loop(aport, bport, via=via, stub=stub)
        self.d.add("</g>")
        self.sig_runs.append(((aport[0], aport[1]), pts))
        self.sig_dirs.setdefault(a_tag, {}).setdefault("out", set()).add(aport.dir)
        if b_tag in self.balloons and b_tag not in self.item_ports:
            self.sig_dirs.setdefault(b_tag, {}).setdefault("in", set()).add(bport.dir)

    @staticmethod
    def _ports_by_preference(ports, target):
        c = ports["center"]
        v = _unit((target[0] - c[0], target[1] - c[1]))
        cands = [ports[k] for k in VEC if k in ports]
        return sorted(cands, key=lambda p: -(VEC[p.dir][0] * v[0] + VEC[p.dir][1] * v[1]))

    def _shared_runs(self, pts):
        """Segments of a route that lie along a signal drawn earlier with neither end in common."""
        def overlap(a, b, c, d):
            if abs(a[1] - b[1]) < 1e-6 and abs(c[1] - d[1]) < 1e-6 and abs(a[1] - c[1]) < 3:
                lo, hi = max(min(a[0], b[0]), min(c[0], d[0])), min(max(a[0], b[0]), max(c[0], d[0]))
                return hi - lo > 6
            if abs(a[0] - b[0]) < 1e-6 and abs(c[0] - d[0]) < 1e-6 and abs(a[0] - c[0]) < 3:
                lo, hi = max(min(a[1], b[1]), min(c[1], d[1])), min(max(a[1], b[1]), max(c[1], d[1]))
                return hi - lo > 6
            return False
        n = 0
        start, end = pts[0], pts[-1]
        for s0, other in self.sig_runs:
            if math.hypot(s0[0] - start[0], s0[1] - start[1]) < 1 or                     math.hypot(other[-1][0] - end[0], other[-1][1] - end[1]) < 1:
                continue
            for a, b in zip(pts, pts[1:]):
                if any(overlap(a, b, c, d) for c, d in zip(other, other[1:])):
                    n += 1
        return n

    def _pipe_runs(self, pts, gap=24.0, min_len=10.0):
        """Segments of a signal route that lie along a process line, closer than gap."""
        n = 0
        for a, b in zip(pts, pts[1:]):
            hz = abs(a[1] - b[1]) < 1e-6
            for legs in self.legs.values():
                for leg in legs:
                    for c, d in zip(leg, leg[1:]):
                        if hz and abs(c[1] - d[1]) < 1e-6 and abs(a[1] - c[1]) < gap:
                            lo = max(min(a[0], b[0]), min(c[0], d[0]))
                            hi = min(max(a[0], b[0]), max(c[0], d[0]))
                        elif not hz and abs(c[0] - d[0]) < 1e-6 and abs(a[0] - c[0]) < gap:
                            lo = max(min(a[1], b[1]), min(c[1], d[1]))
                            hi = min(max(a[1], b[1]), max(c[1], d[1]))
                        else:
                            continue
                        if hi - lo > min_len:
                            n += 1
        return n

    def _signal_hits(self, pts, skip, why=None):
        """How many balloons and equipment bodies a signal route passes through."""
        def seg_near(a, b, c, r):
            ax, ay, bx, by = a[0], a[1], b[0], b[1]
            L2 = (bx - ax) ** 2 + (by - ay) ** 2
            t = 0.0 if not L2 else max(0.0, min(1.0, ((c[0] - ax) * (bx - ax) + (c[1] - ay) * (by - ay)) / L2))
            return math.hypot(ax + t * (bx - ax) - c[0], ay + t * (by - ay) - c[1]) < r

        def seg_box(a, b, box):
            x0, y0, x1, y1 = box
            if abs(a[1] - b[1]) < 1e-6:
                return y0 < a[1] < y1 and max(a[0], b[0]) > x0 and min(a[0], b[0]) < x1
            return x0 < a[0] < x1 and max(a[1], b[1]) > y0 and min(a[1], b[1]) < y1

        n = 0
        for tag, ports in self.balloons.items():
            if tag in skip:
                continue
            if any(seg_near(a, b, ports["center"], BALLOON_R + 6) for a, b in zip(pts, pts[1:])):
                n += 1
                if why is not None:
                    why.append(tag)
        for tag, box in self.eq_box.items():
            if tag in skip:
                # its own target: the last leg ends on the body, and only that leg may enter the frame
                if any(seg_box(a, b, box) for a, b in zip(pts[:-2], pts[1:-1])):
                    n += 1
                continue
            if any(seg_box(a, b, box) for a, b in zip(pts, pts[1:])):
                n += 1
                if why is not None:
                    why.append(tag)
        # Valves and other items on the lines: a signal drawn through a valve body hides both.
        for plist in self.placed.values():
            for pl in plist:
                if pl.item.tag in skip or not pl.item.in_path:
                    continue
                half = max(self._span(pl.item) / 2, 12.0)
                if pl.item.kind == "control_valve":
                    half = max(half, 36.0)
                x, y = pl.point
                if any(seg_box(a, b, (x - half, y - half, x + half, y + half)) for a, b in zip(pts, pts[1:])):
                    n += 1
                    if why is not None:
                        why.append(f"item {pl.item.tag or pl.item.kind} at {x:.0f},{y:.0f}")
        for x0, y0, x1, y1 in self.label_boxes:
            box = (x0 - 4, y0 - 4, x1 + 4, y1 + 4)
            if any(seg_box(a, b, box) for a, b in zip(pts, pts[1:])):
                n += 1
                if why is not None:
                    why.append(f"label at {x0:.0f},{y0:.0f}")
        return n

    def _machine_port(self, t):
        """The signal point of a machine that a controller or a trip acts on: its symbol's own signal
        anchor (a fan motor) if it has one, otherwise the side of the body away from its suction and
        discharge, on the body itself - the frame's margin is blank paper, and an arrow stopping
        there points at nothing."""
        if t in self.item_ports or t not in self.eq_box:
            return
        if t in self.eq_signal:
            self.item_ports[t] = {"signal": self.eq_signal[t]}
            return
        x0, y0, x1, y1 = self.eq_box[t]
        y = y0 + (y1 - y0) * 0.4
        xs = symbols.outline_crossings(self.eq_outline.get(t) or [], "y", y)
        x = max(xs) if xs else x1
        self.item_ports[t] = {"signal": symbols.Port(x, y, "right", "signal")}

    def _loops(self):
        drawn = set()   # one signal per pair, however many loops name it
        for lp in self.m.loops:
            # Split per sheet, each signal is its own loop, so a final element can arrive as the controller.
            self._machine_port(lp.controller)
            if (lp.measurement, lp.controller) not in drawn:
                drawn.add((lp.measurement, lp.controller))
                self._signal(lp.measurement, lp.controller,
                             f'data-loop="{esc(lp.id)}" data-from="{esc(lp.measurement)}" data-to="{esc(lp.controller)}"')
            for f in lp.final:
                if (lp.controller, f) in drawn:
                    continue
                drawn.add((lp.controller, f))
                # A controller may act on a machine: a fan VFD, a metering pump's stroke or speed.
                self._machine_port(f)
                self._signal(lp.controller, f, f'data-loop="{esc(lp.id)}" data-from="{esc(lp.controller)}" data-to="{esc(f)}"')

    def _function_blocks(self):
        """The ISA-5.1 function block of a computing relay: a small square on a corner of the balloon holding
        the symbol (<, >, x). It takes the upper left unless a signal passes there, then the first corner no
        signal touches (the upper right only when there are no alarm letters on it)."""
        for inst, c in self.functions:
            fw = max(20.0, text_width(inst.function, 12, True) + 8)
            corners = [(c[0] - BALLOON_R - fw + 6, c[1] - BALLOON_R - 14),
                       (c[0] - BALLOON_R - fw + 6, c[1] + BALLOON_R - 6),
                       (c[0] + BALLOON_R - 6, c[1] + BALLOON_R - 6)]
            if not inst.alarms:
                corners.insert(1, (c[0] + BALLOON_R - 6, c[1] - BALLOON_R - 14))

            def clear(fx, fy, m=6.0):
                box = (fx - m, fy - m, fx + fw + m, fy + 20 + m)
                for _, pts in self.sig_runs:
                    for a, b in zip(pts, pts[1:]):
                        if (min(a[0], b[0]) <= box[2] and max(a[0], b[0]) >= box[0] and
                                min(a[1], b[1]) <= box[3] and max(a[1], b[1]) >= box[1]):
                            return False
                return True
            fx, fy = next((p for p in corners if clear(*p)), corners[0])
            self.d.add(f'<rect x="{fx:.1f}" y="{fy:.1f}" width="{fw:.1f}" height="20" fill="#ffffff" stroke="{INK}" '
                       f'stroke-width="1.2" data-function="{esc(inst.function)}"/>'
                       f'<text x="{fx + fw / 2:.1f}" y="{fy + 15:.1f}" font-size="13" font-weight="bold" fill="{INK}" '
                       f'text-anchor="middle" data-inside="1">{esc(inst.function)}</text>')
            self.label_boxes.append((fx, fy, fx + fw, fy + 20))

    def _interlocks(self):
        for il in self.m.interlocks:
            for t in il.effects:
                # A trip of a machine acts on its motor starter.
                self._machine_port(t)
            pts = [self.balloons[t]["center"] for t in il.causes if t in self.balloons]
            pts += [(self.item_ports[t]["signal"][0], self.item_ports[t]["signal"][1]) for t in il.effects if t in self.item_ports]
            if not pts:
                self.issue(f"interlock {il.id}: none of its causes or effects is drawn")
                continue
            c = getattr(il, "at", None) or (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts) - 60)
            sid = SHEET["interlock"]
            s = 34 / 18.0
            ax, ay = symbols.anchor(sid, "center")
            self.d.add(f'<g data-interlock="{esc(il.id)}" data-at="{c[0]:.1f},{c[1]:.1f}">')
            self.d.add(symbols.place(sid, at=(c[0] - ax * s, c[1] - ay * s), scale=s))
            self.d.add(f'<text x="{c[0]:.1f}" y="{c[1] + 5:.1f}" font-size="12.5" font-weight="bold" fill="{INK}" '
                       f'text-anchor="middle" data-inside="1">{esc(il.id)}</text>')
            self.d.add("</g>")
            R = 34.0
            self.balloons[il.id] = {k: symbols.Port(c[0] + v[0] * R, c[1] + v[1] * R, k, k) for k, v in VEC.items()}
            self.balloons[il.id]["center"] = c
            # With several causes and several effects, the side facing the effects is theirs: a cause arriving
            # there would share the outgoing bus and read as one more output. A single cause keeps the
            # shortest way in.
            eff = [(self.item_ports[t]["signal"][0], self.item_ports[t]["signal"][1]) for t in il.effects
                   if t in self.item_ports]
            out_port = None
            if len(eff) > 1 and len(il.causes) > 1:
                ports = self.balloons[il.id]
                out_port = self._ports_by_preference(ports, (sum(p[0] for p in eff) / len(eff),
                                                             sum(p[1] for p in eff) / len(eff)))[0]
                ports.pop(out_port.dir, None)
            for t in il.causes:
                self._signal(t, il.id, f'data-interlock-signal="{esc(il.id)}" data-from="{esc(t)}" data-to="{esc(il.id)}"')
            if out_port is not None:
                self.balloons[il.id][out_port.dir] = out_port
            for t in il.effects:
                self._signal(il.id, t, f'data-interlock-signal="{esc(il.id)}" data-from="{esc(il.id)}" data-to="{esc(t)}"')

    # ------------------------------------------------------------ sheet text

    def _sheet_text(self, equipment):
        d, g = self.d, self.g
        for e in equipment:
            x0, y0, x1, y1 = self.eq_box[e.tag]
            cx = (x0 + x1) / 2
            inside = e.kind in ("vessel", "drum", "column", "reactor", "tank")
            sh = self.eq_shell.get(e.tag)
            if inside and sh and self.p.policy.get("center_equipment_tag"):
                # the middle of the drawn shell, not of the symbol box (which includes the nozzle stubs)
                cx = (sh[0] + sh[2]) / 2
                ty = (sh[1] + sh[3]) / 2 + 8
            else:
                ty = (y0 + y1) / 2 + 8 if inside else y1 + 34
            if not inside:
                # Below the shell, clear of the nozzles that leave it downwards.
                half = text_width(e.tag, 22) / 2 + 24
                below = [p[0] for (t, _), p in self.ports.items() if t == e.tag and p.dir == "down"]
                for dx in (0, -60, 60, -120, 120, -180, 180, -240, 240):
                    if all(abs(cx + dx - x) > half for x in below):
                        cx += dx
                        break
            if inside:
                # Clear of the symbol's dashed liquid level line, which would strike the tag through.
                sid = e.symbol or DEFAULT_SYMBOL.get(e.kind)
                lv = symbols.liquid_level(sid) if sid else None
                if lv is not None:
                    ly = y0 + (y1 - y0) * lv / symbols.size(sid)[1]
                    if ty - 18 < ly < ty + 6:   # the line would cross the letters (cap height above the baseline)
                        ty = ly - 12
            extra = ' data-inside="1"' if inside else ""
            d.add(f'<text x="{cx:.1f}" y="{ty:.1f}" font-size="22" font-weight="bold" fill="{INK}" '
                  f'text-anchor="middle" data-equipment-tag="{esc(e.tag)}" data-owner="{x0:g},{y0:g},{x1:g},{y1:g}"{extra}>'
                  f'{esc(e.tag)}</text>')
        entries = []
        for e in equipment:
            x0, _, x1, _ = self.eq_box[e.tag]
            lines = [e.name]
            if e.size:
                lines.append(e.size)
            if e.design_p_barg is not None or e.design_t_c is not None:
                p = f"{e.design_p_barg:g} barg" if e.design_p_barg is not None else "-"
                t = f"{e.design_t_c:g} °C" if e.design_t_c is not None else "-"
                lines.append(f"DESIGN {p} / {t}")
            if e.material:
                lines.append(f"MATL {e.material}")
            if e.driver:
                lines.append(e.driver.upper())
            if e.seal_plan:
                lines.append(f"SEAL {e.seal_plan.upper()}")
            entries.append(((x0 + x1) / 2, e.tag, lines))
        if entries:
            furniture.equipment_strip(d, g, entries)
        revs = self.sheet.revisions if self.sheet else []
        tb_top = furniture.title_block(
            d, g, project=self.m.project, title=self.sheet.title if self.sheet else self.m.title,
            number=self.number, sheet_no=self.sheet_no, sheet_count=self.sheet_count,
            rev=revs[-1].rev if revs else "-", status=self.sheet.status if self.sheet else "NOT FOR CONSTRUCTION",
            date=revs[-1].date if revs else "")
        rev_top = furniture.revision_table(d, g, revs, tb_top, default_by=self.m.drawn_by,
                                           default_checked=self.m.checked_by)
        notes = list(self.m.notes)
        notes += [f"Line {ln.seq}: {t}" for ln in self.m.lines if self.on_sheet(ln) for t in ln.notes]
        holds = list(self.m.holds)
        _, overflow = furniture.notes_column(d, g, [("NOTES", notes), ("HOLDS", holds)], rev_top - 20)
        if overflow:
            self.issue(f"{len(overflow)} notes do not fit in the notes column")
