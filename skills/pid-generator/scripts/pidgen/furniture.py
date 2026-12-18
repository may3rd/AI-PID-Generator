"""Sheet furniture: border, zone grid, title block, revisions, notes and the
equipment description strip.

Sheet units: 100 to the inch. An ANSI D sheet is 3400 x 2200.

Zones follow ANSI practice. Columns are numbered from the right edge (1 at the
right), and rows are lettered from the bottom (A at the bottom), so D8 is the
top-left zone. Connectors and the review report give locations as zones, the
way a reader finds things on a paper drawing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .draw import HAIR, INK, RED, SUB, esc, text_width


@dataclass(frozen=True)
class Geometry:
    w: float = 3400
    h: float = 2200
    frame: tuple = (80, 80, 3320, 2120)       # inner border
    cols: int = 8
    rows: str = "DCBA"                        # top to bottom
    right_col: float = 2700                   # notes, revisions and title block live right of this
    header_bottom: float = 340                # equipment description strip above this

    @property
    def draw_area(self):
        x0, y0, x1, y1 = self.frame
        return (x0, self.header_bottom, self.right_col, y1)

    def zone_of(self, x, y) -> str:
        x0, y0, x1, y1 = self.frame
        ci = min(self.cols - 1, max(0, int((x - x0) / ((x1 - x0) / self.cols))))
        ri = min(len(self.rows) - 1, max(0, int((y - y0) / ((y1 - y0) / len(self.rows)))))
        return f"{self.rows[ri]}{self.cols - ci}"

    def zone_center(self, zone: str):
        x0, y0, x1, y1 = self.frame
        row, col = zone[0].upper(), int(zone[1:])
        ri = self.rows.index(row)
        ci = self.cols - col
        zw, zh = (x1 - x0) / self.cols, (y1 - y0) / len(self.rows)
        return (x0 + (ci + 0.5) * zw, y0 + (ri + 0.5) * zh)


def frame(d, g: Geometry, header: bool = True):
    x0, y0, x1, y1 = g.frame
    d.add(f'<rect x="40" y="40" width="{g.w - 80}" height="{g.h - 80}" fill="none" stroke="{INK}" stroke-width="1.2"/>')
    d.add(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="none" stroke="{INK}" stroke-width="2.4"/>')
    zw, zh = (x1 - x0) / g.cols, (y1 - y0) / len(g.rows)
    out = ['<g data-furniture="zones">']
    for i in range(g.cols):
        cx = x0 + (i + 0.5) * zw
        n = g.cols - i
        for ty in (66, g.h - 50):
            out.append(f'<text x="{cx:g}" y="{ty}" font-size="20" fill="{SUB}" text-anchor="middle">{n}</text>')
        if i:
            x = x0 + i * zw
            out.append(f'<line x1="{x:g}" y1="40" x2="{x:g}" y2="{y0}" stroke="{INK}" stroke-width="1"/>')
            out.append(f'<line x1="{x:g}" y1="{y1}" x2="{x:g}" y2="{g.h - 40}" stroke="{INK}" stroke-width="1"/>')
    for j, r in enumerate(g.rows):
        cy = y0 + (j + 0.5) * zh + 7
        for tx in (60, g.w - 60):
            out.append(f'<text x="{tx}" y="{cy:g}" font-size="20" fill="{SUB}" text-anchor="middle">{r}</text>')
        if j:
            y = y0 + j * zh
            out.append(f'<line x1="40" y1="{y:g}" x2="{x0}" y2="{y:g}" stroke="{INK}" stroke-width="1"/>')
            out.append(f'<line x1="{x1}" y1="{y:g}" x2="{g.w - 40}" y2="{y:g}" stroke="{INK}" stroke-width="1"/>')
    out.append("</g>")
    d.add("".join(out))
    rc = g.right_col
    d.add(f'<line x1="{rc}" y1="{y0}" x2="{rc}" y2="{y1}" stroke="{INK}" stroke-width="1.6"/>')
    if header:
        d.add(f'<line x1="{x0}" y1="{g.header_bottom}" x2="{rc}" y2="{g.header_bottom}" stroke="{HAIR}" stroke-width="1.2"/>')


def _t(d, x, y, s, size=14, weight="normal", fill=INK, anchor="start", attrs=""):
    d.add(f'<text x="{x:g}" y="{y:g}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
          f'text-anchor="{anchor}"{attrs}>{esc(s)}</text>')


def title_block(d, g: Geometry, *, project, title, number, sheet_no, sheet_count, rev, status, date=""):
    x0, x1 = g.right_col, g.frame[2]
    y1 = g.frame[3]
    y0 = y1 - 300
    d.add(f'<g data-furniture="title-block"><rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" '
          f'fill="#ffffff" stroke="{INK}" stroke-width="1.6"/>')
    rows = [y0 + 60, y0 + 160, y0 + 220]
    for y in rows:
        d.add(f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="{INK}" stroke-width="1"/>')
    _t(d, x0 + 16, y0 + 26, "PROJECT", 11, fill=SUB)
    _t(d, x0 + 16, y0 + 50, project, 18, "bold")
    _t(d, x0 + 16, rows[0] + 26, "TITLE", 11, fill=SUB)
    words, line, lines = title.upper().split(), "", []
    for w in words:
        if text_width(line + " " + w, 20, True) > (x1 - x0 - 32) and line:
            lines.append(line)
            line = w
        else:
            line = (line + " " + w).strip()
    lines.append(line)
    for i, ln in enumerate(lines[:3]):
        _t(d, x0 + 16, rows[0] + 52 + i * 24, ln, 20, "bold")
    cw = (x1 - x0) / 3
    for i, (lab, val) in enumerate((("DRAWING NO.", number), ("SHEET", f"{sheet_no} OF {sheet_count}"), ("REV", rev))):
        cx = x0 + i * cw
        if i:
            d.add(f'<line x1="{cx:g}" y1="{rows[1]}" x2="{cx:g}" y2="{rows[2]}" stroke="{INK}" stroke-width="1"/>')
        _t(d, cx + 12, rows[1] + 22, lab, 11, fill=SUB)
        _t(d, cx + 12, rows[1] + 48, val, 18, "bold", attrs=f' data-title-field="{lab.split()[0].lower()}"')
    _t(d, x0 + 12, rows[2] + 24, "SCALE  NTS", 12, fill=SUB)
    if date:
        _t(d, x0 + 12 + cw, rows[2] + 24, f"DATE  {date}", 12, fill=SUB)
    _t(d, (x0 + x1) / 2, rows[2] + 62, status, 20, "bold", fill=RED, anchor="middle")
    d.add("</g>")
    return y0


def revision_table(d, g: Geometry, revisions, bottom, *, default_by="", default_checked=""):
    x0, x1 = g.right_col, g.frame[2]
    rows = max(3, len(revisions))
    h = 30 + rows * 26
    y0 = bottom - h
    d.add(f'<g data-furniture="revisions"><rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{h}" '
          f'fill="#ffffff" stroke="{INK}" stroke-width="1.2"/>')
    cols = [x0, x0 + 60, x0 + 170, x1 - 150, x1 - 75]
    heads = ["REV", "DATE", "DESCRIPTION", "BY", "CHK"]
    for cx, hd in zip(cols, heads):
        _t(d, cx + 8, y0 + 20, hd, 11, "bold", fill=SUB)
        if cx != x0:
            d.add(f'<line x1="{cx}" y1="{y0}" x2="{cx}" y2="{bottom}" stroke="{HAIR}" stroke-width="1"/>')
    d.add(f'<line x1="{x0}" y1="{y0 + 30}" x2="{x1}" y2="{y0 + 30}" stroke="{INK}" stroke-width="1"/>')
    for i, r in enumerate(reversed(revisions)):
        y = y0 + 30 + (i + 1) * 26 - 8
        vals = (r.rev, r.date, r.description,
                r.by or default_by or "", r.checked or default_checked or "")
        for cx, val in zip(cols, vals):
            _t(d, cx + 8, y, val, 12)
    d.add("</g>")
    return y0


def notes_column(d, g: Geometry, sections, bottom):
    """sections: [(heading, [lines])]. Returns the y it reached; text past `bottom` is reported."""
    x0, x1 = g.right_col + 20, g.frame[2] - 20
    y = g.frame[1] + 40
    width = x1 - x0
    overflow = []
    d.add('<g data-furniture="notes">')
    for heading, lines in sections:
        if not lines:
            continue
        _t(d, x0, y, heading, 15, "bold")
        y += 26
        for n, text in enumerate(lines, 1):
            wrapped = _wrap(f"{n}.  {text}", 13, width - 10)
            for k, ln in enumerate(wrapped):
                if y > bottom - 20:
                    overflow.append(text)
                    break
                _t(d, x0 + (0 if k == 0 else 26), y, ln, 13)
                y += 19
            y += 6
        y += 18
    d.add("</g>")
    return y, overflow


def _wrap(text, size, width):
    out, line = [], ""
    for w in text.split():
        trial = (line + " " + w).strip()
        if text_width(trial, size) > width and line:
            out.append(line)
            line = w
        else:
            line = trial
    if line:
        out.append(line)
    return out


def equipment_strip(d, g: Geometry, entries):
    """entries: [(x, tag, [lines])]. Description blocks along the top, each above its equipment."""
    x0, x1 = g.frame[0] + 40, g.right_col - 20
    entries = sorted(entries, key=lambda e: e[0])
    # 330 apart, closer when that many will not fit between the frame and the notes column.
    min_gap = min(330, (x1 - x0 - 300) / max(1, len(entries) - 1))
    rule = min(120, min_gap / 2 - 10)
    xs = [min(max(e[0], x0 + 150), x1 - 150) for e in entries]
    for i in range(1, len(xs)):
        xs[i] = max(xs[i], xs[i - 1] + min_gap)
    over = xs[-1] - (x1 - 150) if xs else 0
    if over > 0:
        xs = [x - over for x in xs]
        for i in range(len(xs) - 2, -1, -1):
            xs[i] = min(xs[i], xs[i + 1] - min_gap)
    d.add('<g data-furniture="equipment-strip">')
    for x, (_, tag, lines) in zip(xs, entries):
        y = g.frame[1] + 46
        _t(d, x, y, tag, 22, "bold", anchor="middle", attrs=f' data-strip="{esc(tag)}"')
        d.add(f'<line x1="{x - rule:g}" y1="{y + 10}" x2="{x + rule:g}" y2="{y + 10}" stroke="{INK}" stroke-width="1.4"/>')
        y += 34
        for i, ln in enumerate(lines):
            _t(d, x, y, ln.upper() if i == 0 else ln, 15 if i == 0 else 13, "bold" if i == 0 else "normal",
               anchor="middle")
            y += 21
    d.add("</g>")
