"""The legend sheet: what every symbol, line, code and letter on the set means.

It is generated from what the set actually uses, so it never shows a symbol
that is not on a sheet or leaves one out. It holds:

- the drawing index
- the symbols
- the line types
- the line number key, with the service, class and insulation codes used
- the abbreviations
- the instrument letters used

The legend sheet is drawn when the model has more than one sheet, or when the
model's ``legend`` is true. Its drawing number comes from the profile.
"""

from __future__ import annotations

from typing import Optional

from . import furniture, symbols
from .draw import BLUE, INK, PID, SIG, SUB, esc, text_width
from .isa import ISA_FUNCTIONS, ISA_MEASURED, ISA_VARIABLE_MODIFIERS, parse_isa_tag
from .model import PidModel
from .profile import Profile
from .sheet import DEFAULT_SYMBOL
from .symbol_map import BALLOONS, END_CLOSURES, SHEET, UnmappedItem, balloon_for, symbol_for

POSITIONS = {"NC": "normally closed", "NO": "normally open", "CSO": "car-sealed open", "CSC": "car-sealed closed",
             "LO": "locked open", "LC": "locked closed"}
FAILS = {"FC": "fail closed", "FO": "fail open", "FL": "fail last (locked)", "FLC": "fail locked, closes on minimum signal",
         "FLO": "fail locked, opens on minimum signal", "FI": "fail indeterminate"}
OTHER = {"BL": "battery limit", "TEMP": "temporary strainer", "SET": "relief set pressure", "SIS": "safety instrumented system",
         "NTS": "not to scale", "FOT": "flat on top", "FOB": "flat on bottom", "HOLD": "unresolved item, see holds"}

LABELS = {
    "valves/actuators/diaphragm": "control valve (diaphragm actuator)",
    "valves/relief-psv": "pressure safety valve",
    "valves/check": "check valve (swing)",
    "valves/check-lift": "check valve (lift)",
    "instruments/bubble-field": "instrument, field mounted",
    "instruments/bubble-panel": "instrument, main panel",
    "instruments/bubble-aux-panel": "instrument, auxiliary panel",
    "instruments/bubble-dcs": "DCS function, shared display",
    "instruments/bubble-plc": "PLC function",
    "instruments/bubble-sis": "safety instrumented function",
    "instruments/bubble-sis-single": "safety instrumented function",
    "instruments/interlock": "interlock (cause and effect)",
    "sheet/offpage": "off-page connector, process",
    "sheet/offpage-utility": "off-page connector, utility",
    "sheet/offpage-signal": "off-page connector, signal",
    "sheet/battery-limit": "battery limit",
    "fittings/strainer": "Y strainer",
    "fittings/reducer-eccentric": "reducer, eccentric flat on top (FOT)",
    "fittings/reducer-eccentric-fob": "reducer, eccentric flat on bottom (FOB)",
    "fittings/strainer-temporary": "temporary (cone) strainer",
}

LEGEND_NUMBER = "P&ID-000"


def legend_number(profile: Profile) -> str:
    return profile.data.get("sheet", {}).get("legend_number", LEGEND_NUMBER)


def wanted(model: PidModel) -> bool:
    return model.legend if model.legend is not None else len(model.sheets) > 1


def _label(sid: str) -> str:
    if sid in LABELS:
        return LABELS[sid]
    group, _, name = sid.rpartition("/")
    name = name.replace("-", " ")
    if group.endswith("bodies"):
        return f"{name} valve"
    return name


def used_symbols(model: PidModel, connectors=()) -> list[str]:
    """Every library symbol the set draws, in a stable reading order."""
    seen: list[str] = []

    def add(sid):
        if sid and sid not in seen:
            seen.append(sid)

    for e in model.equipment:
        add(e.symbol or DEFAULT_SYMBOL.get(e.kind))
    items = [it for ln in model.lines for it in ln.items] + [it for e in model.equipment for n in e.nozzles for it in n.items]
    for it in items:
        try:
            body, act = symbol_for(it)
        except UnmappedItem:
            continue
        if it.kind == "control_valve":
            add(act)
        add(body)
        if it.end and END_CLOSURES.get(it.end):
            add(END_CLOSURES[it.end])
    for inst in model.instruments:
        add(balloon_for(inst))
    if model.interlocks:
        add(SHEET["interlock"])
    ends = {ep.split(":", 1)[0] for ln in model.lines for ep in (ln.from_, ln.to)}
    if "bl" in ends:
        add(SHEET["offpage"])
        add(SHEET["battery-limit"])
    if "utility" in ends:
        add(SHEET["offpage-utility"])
    kinds = {c.kind for c in connectors}
    if "line" in kinds:
        add(SHEET["offpage"])
    if "signal" in kinds:
        add(SHEET["offpage-signal"])
    order = ("equipment/", "valves/", "fittings/", "instruments/", "sheet/")
    return sorted(seen, key=lambda s: (next((k for k, o in enumerate(order) if s.startswith(o)), 9), s))


class _Col:
    """A column of legend content that flows top to bottom."""

    def __init__(self, d, x, y, w, bottom):
        self.d, self.x, self.y, self.w, self.bottom = d, x, y, w, bottom

    def heading(self, text):
        self.y += 10
        self.d.add(f'<text x="{self.x:.1f}" y="{self.y + 18:.1f}" font-size="18" font-weight="bold" fill="{INK}">'
                   f'{esc(text)}</text>')
        self.d.add(f'<line x1="{self.x:.1f}" y1="{self.y + 26:.1f}" x2="{self.x + self.w:.1f}" y2="{self.y + 26:.1f}" '
                   f'stroke="{INK}" stroke-width="1"/>')
        self.y += 44

    def row(self, key, text, key_w=110, size=13):
        self.d.add(f'<text x="{self.x:.1f}" y="{self.y:.1f}" font-size="{size}" font-weight="bold" fill="{INK}">'
                   f'{esc(key)}</text>')
        rows = furniture._wrap(text, size, self.w - key_w - 8)
        for k, r in enumerate(rows):
            self.d.add(f'<text x="{self.x + key_w:.1f}" y="{self.y + k * (size + 4):.1f}" font-size="{size}" '
                       f'fill="{INK}">{esc(r)}</text>')
        self.y += max(1, len(rows)) * (size + 4) + 6

    def room(self, h):
        return self.y + h <= self.bottom


def build_legend(model: PidModel, profile: Profile, number: str, sheet_no: int, sheet_count: int,
                 index: list[tuple[str, str]], connectors=()) -> tuple[str, list[str]]:
    """(SVG, issues) for the legend sheet."""
    g = furniture.Geometry()
    d = PID(g.w, g.h, border=False)
    issues: list[str] = []
    furniture.frame(d, g, header=False)
    x0, _, x1, y1 = g.draw_area
    top = g.frame[1] + 40
    d.add(f'<text x="{x0 + 30:.1f}" y="{top + 30:.1f}" font-size="30" font-weight="bold" fill="{INK}">'
          f'LEGEND AND DRAWING INDEX</text>')
    cw = (x1 - x0 - 60) / 3
    cols = [_Col(d, x0 + 30 + k * cw, top + 70, cw - 50, y1 - 30) for k in range(3)]

    # Column 1: drawing index, line types, line number key
    c = cols[0]
    c.heading("DRAWING INDEX")
    for n, title in index:
        c.row(n, title, key_w=130)
    c.heading("LINE TYPES")
    kinds = []
    # Every pipe is drawn the same black line; the fluid is in the line number, not a colour.
    if model.lines:
        kinds.append(("process", BLUE, False, "process or utility line"))
    if model.loops or model.interlocks:
        kinds.append(("signal", SIG, True, "electric or software signal"))
    shown = []
    for key, col, dashed, text in kinds:
        if key in shown:
            continue
        shown.append(key)
        y = c.y - 5
        dash = ' stroke-dasharray="8,5"' if dashed else ""
        d.add(f'<line x1="{c.x:.1f}" y1="{y:.1f}" x2="{c.x + 90:.1f}" y2="{y:.1f}" stroke="{col}" '
              f'stroke-width="{1.35 if dashed else 2.6}"{dash}/>')
        d.add(f'<text x="{c.x + 110:.1f}" y="{c.y:.1f}" font-size="13" fill="{INK}">{esc(text)}</text>')
        c.y += 28
    c.heading("LINE NUMBER")
    example = profile.data["line_number"]["format"] + profile.data["line_number"].get("insulation_suffix", "")
    c.row("FORMAT", example.replace("{", "").replace("}", "").upper(), key_w=110)
    services = sorted({ln.service for ln in model.lines})
    for s in services:
        c.row(s, profile.services.get(s, "?"), key_w=70)
    for s in sorted({ln.spec for ln in model.lines}):
        c.row(s, profile.specs.get(s, {}).get("description", "?"), key_w=70)
    for s in sorted({ln.insulation for ln in model.lines if ln.insulation}):
        c.row(s, profile.insulation.get(s, "?"), key_w=70)
    if c.y > c.bottom:
        issues.append("legend column 1 overflows the sheet")

    # Columns 2 and 3: symbols, then abbreviations and letters
    sids = used_symbols(model, connectors)
    if profile.policy.get("single_border_sis"):
        sids = ["instruments/bubble-sis-single" if x == "instruments/bubble-sis" else x for x in sids]
    if profile.policy.get("blind_style") == "stem":
        sids = [x + "-stem" if x == "fittings/spectacle-blind" else x for x in sids]
    col = 1
    c = cols[col]
    c.heading("SYMBOLS")
    cell = 70
    for sid in sids:
        if not c.room(cell):
            col += 1
            if col > 2:
                issues.append(f"{len(sids) - sids.index(sid)} symbols do not fit on the legend sheet")
                break
            c = cols[col]
            c.heading("SYMBOLS (CONT.)")
        w, h = symbols.size(sid)
        k = min(90 / w, (cell - 14) / h, 1.6)
        at = (c.x + (90 - w * k) / 2, c.y + (cell - 10 - h * k) / 2 - 10)
        d.add(symbols.place(sid, at=at, scale=k))
        d.add(f'<text x="{c.x + 110:.1f}" y="{c.y + cell / 2 - 6:.1f}" font-size="13" fill="{INK}">'
              f'{esc(_label(sid).upper())}</text>')
        c.y += cell
    items = [it for ln in model.lines for it in ln.items] + [it for e in model.equipment for n in e.nozzles for it in n.items]
    pos = sorted({it.position for it in items if it.position})
    fails = sorted({it.fail for it in items if it.fail})
    used_letters = sorted({x for it in items for x in it.letters})
    letter_text = profile.policy.get("valve_letters", {})
    first, succ = set(), set()
    tags = [i.tag for i in model.instruments] + [it.tag for it in items if it.tag and it.kind != "restriction_orifice"]
    for t in tags:
        p = parse_isa_tag(t)
        if not p:
            continue
        first.add(p.letters[0])
        rest = p.letters[1:]
        if rest[:1] in ISA_VARIABLE_MODIFIERS and p.letters[0] != "P" or rest[:1] == "D" and p.letters[0] == "P":
            rest = rest[1:]
        succ.update(rest)

    def codes(c):
        c.heading("ABBREVIATIONS")
        for k in pos:
            c.row(k, POSITIONS[k], key_w=80)
        for k in fails:
            c.row(k, FAILS[k], key_w=80)
        for k in used_letters:
            c.row(k, letter_text.get(k, "?"), key_w=80, size=12)
        for k, v in OTHER.items():
            c.row(k, v, key_w=80)
        c.heading("INSTRUMENT LETTERS")
        c.row("FIRST", ", ".join(f"{L} {ISA_MEASURED.get(L, '?')}" for L in sorted(first)), key_w=80, size=12)
        c.row("THEN", ", ".join(f"{L} {ISA_FUNCTIONS.get(L, '?')}" for L in sorted(succ)), key_w=80, size=12)

    # Abbreviations and letters go under the symbols when they fit there, else under the line number key.
    class _Dry:
        def add(self, _):
            pass
    probe = _Col(_Dry(), cols[2].x, 0.0, cols[2].w, 0.0)
    codes(probe)
    need = probe.y
    c = next((k for k in (cols[2], cols[0]) if k.y + need <= k.bottom), cols[2])
    codes(c)
    if c.y > c.bottom:
        issues.append("legend: abbreviations and instrument letters overflow the sheet")

    tb = furniture.title_block(d, g, project=model.project, title="Legend and drawing index", number=number,
                               sheet_no=sheet_no, sheet_count=sheet_count,
                               rev=model.sheets[0].revisions[-1].rev if model.sheets and model.sheets[0].revisions else "-",
                               status=model.sheets[0].status if model.sheets else "NOT FOR CONSTRUCTION",
                               date=model.sheets[0].revisions[-1].date if model.sheets and model.sheets[0].revisions else "")
    rt = furniture.revision_table(d, g, model.sheets[0].revisions if model.sheets else [], tb)
    furniture.notes_column(d, g, [("NOTES", ["Symbols and codes shown are those used on this set.",
                                             "Line numbers per the line number key."])], rt - 20)
    d._render_placed()
    return "\n".join(d.o) + "\n</svg>\n", issues
