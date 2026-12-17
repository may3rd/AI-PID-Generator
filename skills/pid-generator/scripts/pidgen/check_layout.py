"""Bounding-box collision pass over a finished sheet.

    python check_layout.py out.svg

Catches the defects that are obvious in a rendered PNG but easy to miss while
writing coordinates: a balloon sitting on a valve, a tag printed over a symbol,
a label off the sheet, a symbol placed in a box shaped nothing like it.

It is a screen, not a proof. It works on axis-aligned boxes, so it will not see a
pipe threaded through a gap, and it does not know which overlaps you meant. Read
the report, then still look at the drawing - the render step in SKILL.md is not
optional because this script exists.

Exit code is the number of findings, so it can gate a build.
"""

from __future__ import annotations

import os
import math
import re
import sys
import xml.etree.ElementTree as ET

try:
    from . import symbols
    from .draw import text_width
except ImportError:  # run as a plain script, not as part of the pidgen package
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import symbols  # noqa: E402
    from draw import text_width  # noqa: E402

SVG_NS = "http://www.w3.org/2000/svg"

# Overlaps smaller than this are touching, not colliding - a valve body sitting on
# the pipe it interrupts is correct, and its tag sitting just clear of it is too.
TOL = 3.0
#: A signal closer than this to a parallel pipe reads as running along it.
LINE_GAP = 14.0
#: A pipe closer than this to equipment it does not connect to reads as hugging it.
EQUIP_CLEAR = 30.0
#: Two process lines closer than this, side by side, read as one.
PIPE_GAP = 24.0
# Text is the exception: a label grazing a line by a unit or two still reads as
# struck through, so it gets almost no tolerance.
TEXT_TOL = 0.5
#: Text must keep this much white space from any line: touching reads as overlapping.
LINE_CLEAR = 3.0
# A symbol fitted into a box far off its own proportions leaves visible slack.
SLACK_WARN = 0.28
# How close a crossing must be to a jump arc to count as jumped.
JUMP_TOL = 18.0
# How far a tag may sit from the symbol it names before it reads as unattached.
# Calibrated on a 1700-wide sheet: ~7% of the width. Tighter than this and every
# tag that dodged a line trips it; looser and a genuinely orphaned tag passes.
TAG_GAP = 120.0


def _cross(a0, a1, b0, b1):
    """Intersection of two axis-aligned segments, or None. Shared endpoints and
    collinear overlaps are tees and branches, not crossings."""
    a_h = abs(a0[1] - a1[1]) < 1e-6
    b_h = abs(b0[1] - b1[1]) < 1e-6
    if a_h == b_h:
        return None                      # parallel: a tee or a shared run
    h0, h1, v0, v1 = (a0, a1, b0, b1) if a_h else (b0, b1, a0, a1)
    x, y = v0[0], h0[1]
    if not (min(h0[0], h1[0]) + 1 < x < max(h0[0], h1[0]) - 1):
        return None
    if not (min(v0[1], v1[1]) + 1 < y < max(v0[1], v1[1]) - 1):
        return None
    return (x, y)


def _num(s, default=0.0):
    try:
        return float(s)
    except (TypeError, ValueError):
        return default


def _overlap(a, b, tol=TOL):
    """Area-ish overlap of two (x0, y0, x1, y1) boxes, shrunk by `tol`."""
    ox = min(a[2], b[2]) - max(a[0], b[0]) - tol
    oy = min(a[3], b[3]) - max(a[1], b[1]) - tol
    return (ox, oy) if ox > 0 and oy > 0 else None


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m, n):
    """Compose two affines: apply n first, then m. (a, b, c, d, e, f) as in SVG."""
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1)


def _parse_transform(t):
    """One transform attribute -> affine. Handles translate, scale, rotate, matrix.

    A full affine rather than a translate+scale shortcut, because the library
    mirrors valves (scale(1,-1)) to move an actuator below the line and rotates
    them onto vertical runs. A parser that bails on those silently stops checking
    the most common symbol on the sheet.
    """
    import math
    m = IDENTITY
    if not t:
        return m
    for kind, args in re.findall(r"(translate|scale|rotate|matrix)\(([^)]*)\)", t):
        p = [_num(v) for v in re.split(r"[,\s]+", args.strip()) if v != ""]
        if kind == "translate":
            n = (1, 0, 0, 1, p[0] if p else 0, p[1] if len(p) > 1 else 0)
        elif kind == "scale":
            a = p[0] if p else 1
            b = p[1] if len(p) > 1 else a
            n = (a, 0, 0, b, 0, 0)
        elif kind == "rotate":
            ang = math.radians(p[0] if p else 0)
            co, si = math.cos(ang), math.sin(ang)
            n = (co, si, -si, co, 0, 0)
            if len(p) >= 3:
                cx, cy = p[1], p[2]
                n = _mul((1, 0, 0, 1, cx, cy), _mul(n, (1, 0, 0, 1, -cx, -cy)))
        else:  # matrix
            n = tuple(p[:6]) if len(p) >= 6 else IDENTITY
        m = _mul(m, n)
    return m


def _chain(node_chain):
    m = IDENTITY
    for t in node_chain:
        m = _mul(m, _parse_transform(t))
    return m


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _box_under(m, w, h):
    """Axis-aligned bounding box of a w x h symbol placed under affine m."""
    pts = [_apply(m, x, y) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _scale_of(m):
    """Uniform-ish scale factor, for turning font-size into sheet units."""
    a, b, c, d, _, _ = m
    return max(1e-6, abs(a * d - b * c) ** 0.5)


_CMD_RE = re.compile(r"([MLA])\s*([-\d.,\s]*)")


def _path_points(d_attr, m):
    """Vertices of an orthogonal pipe path, in sheet coordinates.

    Arc segments are line jumps; their endpoint is taken and the hop ignored,
    which is right for collision purposes - the hop is where the line is
    deliberately not there.
    """
    pts, hops = [], []
    for cmd, args in _CMD_RE.findall(d_attr or ""):
        v = [_num(t) for t in re.split(r"[,\s]+", args.strip()) if t]
        if cmd in "ML" and len(v) >= 2:
            pts.append(_apply(m, v[0], v[1]))
        elif cmd == "A" and len(v) >= 7:
            end = _apply(m, v[5], v[6])
            if pts:
                hops.append(((pts[-1][0] + end[0]) / 2, (pts[-1][1] + end[1]) / 2))
            pts.append(end)
    return pts, hops


def _seg_boxes(pts, halfwidth):
    """Each segment of a path as a thin (x0,y0,x1,y1) box."""
    out = []
    for i in range(1, len(pts)):
        (x0, y0), (x1, y1) = pts[i - 1], pts[i]
        out.append((min(x0, x1) - halfwidth, min(y0, y1) - halfwidth,
                    max(x0, x1) + halfwidth, max(y0, y1) + halfwidth))
    return out


OWNER_ATTRS = ("data-line", "data-port", "data-equipment", "data-equipment-item", "data-instrument",
               "data-connector", "data-boundary", "data-interlock", "data-loop", "data-furniture")


def _owner(el):
    """What a group belongs to, as 'line:2070', 'port:C-201:N1', ... - None if it does not say."""
    for a in OWNER_ATTRS:
        v = el.get(a)
        if v is not None:
            return f"{a[5:]}:{v}"
    return None


def _through(pts, box):
    """True when an orthogonal polyline passes through the inside of box (x0, y0, x1, y1)."""
    bx0, by0, bx1, by1 = box
    for a, b in zip(pts, pts[1:]):
        if abs(a[1] - b[1]) < 1 and by0 < a[1] < by1 and min(a[0], b[0]) < bx1 and max(a[0], b[0]) > bx0:
            return True
        if abs(a[0] - b[0]) < 1 and bx0 < a[0] < bx1 and min(a[1], b[1]) < by1 and max(a[1], b[1]) > by0:
            return True
    return False


def _seg_x(a, b, c, d):
    """Intersection point of segments ab and cd (any direction), or None."""
    r = (b[0] - a[0], b[1] - a[1])
    q = (d[0] - c[0], d[1] - c[1])
    den = r[0] * q[1] - r[1] * q[0]
    if abs(den) < 1e-9:
        return None
    t = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if 0 <= t <= 1 and 0 <= u <= 1:
        return (a[0] + t * r[0], a[1] + t * r[1])
    return None


def _wall_cross(pts, polys, tol=1.5):
    """A point where the polyline properly crosses the outline (not at one of its own ends), or None."""
    for a, b in zip(pts, pts[1:]):
        for poly in polys:
            for c, d in zip(poly, poly[1:]):
                x = _seg_x(a, b, c, d)
                if not x:
                    continue
                if min(abs(x[0] - e[0]) + abs(x[1] - e[1]) for e in (pts[0], pts[-1])) <= tol:
                    continue
                return x
    return None


def _inside(pt, polys):
    """Ray casting over the closed outlines."""
    x, y = pt
    for poly in polys:
        if len(poly) < 4 or abs(poly[0][0] - poly[-1][0]) > 0.01 or abs(poly[0][1] - poly[-1][1]) > 0.01:
            continue
        inside = False
        for (x1, y1), (x2, y2) in zip(poly, poly[1:]):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
        if inside:
            return True
    return False


def collect(svg_path):
    """(symbols, texts, pipes, sheet) found on the sheet, in sheet coordinates."""
    root = ET.parse(svg_path).getroot()
    vb = root.get("viewBox", "0 0 1400 940").replace(",", " ").split()
    sheet = (_num(vb[0]), _num(vb[1]), _num(vb[2]), _num(vb[3]))

    placed, texts, pipes, thin, ports = [], [], [], [], []
    stemless, items = [], []

    def walk(node, chain, owner=None, to=None):
        for child in node:
            tag = child.tag.replace(f"{{{SVG_NS}}}", "")
            own = _owner(child) or owner
            sig_to = child.get("data-to") if child.get("data-loop") else to
            if child.get("data-port") and child.get("data-at"):
                ports.append((child.get("data-port"), tuple(_num(v) for v in child.get("data-at").split(","))))
            if child.get("data-equipment-item") and child.get("data-at"):
                items.append((child.get("data-equipment-item"),
                              tuple(_num(v) for v in child.get("data-at").split(","))))
            t = child.get("transform")
            sid = child.get("data-symbol")
            full = sid
            if sid and "+" in sid:
                sid = sid.split("+")[0]
            if sid and "+" in full and "/actuators/" in full:
                stems = [ln for ln in child.iter(f"{{{SVG_NS}}}line") if ln.get("data-stem")]
                if not stems or any(ln.get("stroke") in (None, "none") for ln in stems):
                    m = _chain(chain + [t])
                    stemless.append(_apply(m, 0, 0))
            if sid:
                m = _chain(chain + [t])
                try:
                    w, h = symbols.size(sid)
                except symbols.SymbolError:
                    w = h = None
                if w is not None:
                    fb = child.get("data-fit-box")
                    shb = child.get("data-shell-box")
                    frame = _box_under(m, w, h)
                    placed.append({
                        # the nozzle stubs this symbol still draws; the rest were pruned as unused
                        "kept": {g.get("data-nozzle") for g in child.iter() if g.get("data-nozzle")},
                        "id": sid,
                        "full": full,   # with any composed parts, e.g. a body + its actuator
                        "box": frame,
                        # The visible body. A frame carries empty margin - up to
                        # 50 units on a column - and a label sitting in that
                        # margin is not on the equipment.
                        "body": tuple(_num(v) for v in shb.split(",")) if shb else frame,
                        "ar": w / h,
                        "scale": _scale_of(m),
                        "fit_box": tuple(_num(v) for v in fb.split(",")) if fb else None,
                        "owner": own,
                        "m": m,
                    })
                # do not descend into a placed symbol - its children are its own
                continue
            if tag == "text":
                m = _chain(chain + [t])
                lx, ly = _num(child.get("x")), _num(child.get("y"))
                size = _num(child.get("font-size"), 10)
                s = "".join(child.itertext())
                bold = child.get("font-weight") == "bold"
                w = text_width(s, size, bold)
                anchor = child.get("text-anchor", "start")
                lx0 = lx - w / 2 if anchor == "middle" else (lx - w if anchor == "end" else lx)
                # The box in the text's own frame, then through its transform, so text
                # rotated onto a vertical run is boxed vertically.
                corners = [_apply(m, cx, cy) for cx in (lx0, lx0 + w)
                           for cy in (ly - size * 0.8, ly + size * 0.25)]
                own = child.get("data-owner")
                texts.append({
                    "s": s.strip(),
                    "box": (min(c[0] for c in corners), min(c[1] for c in corners),
                            max(c[0] for c in corners), max(c[1] for c in corners)),
                    # tags inside a balloon, level labels inside a vessel
                    "inside": child.get("data-inside") == "1",
                    # the destination label of an open: line end
                    "end": child.get("data-end"),
                    # a nozzle label: it may sit on its own equipment's symbol, beside its stub
                    "nozzle_of": child.get("data-nozzle-of"),
                    # box of the symbol this tag names, when it names one
                    "owner": tuple(_num(v) for v in own.split(",")) if own else None,
                })
                continue
            if tag == "line" and child.get("stroke") not in (None, "none"):
                # Impulse leads and legend swatches. Collected separately: they
                # are short stubs that legitimately stop in space, so they feed
                # the label check but not the dangling-endpoint check.
                m = _chain(chain + [t])
                p0 = _apply(m, _num(child.get("x1")), _num(child.get("y1")))
                p1 = _apply(m, _num(child.get("x2")), _num(child.get("y2")))
                thin.append({"pts": [p0, p1],
                             "w": _num(child.get("stroke-width"), 1.2) * _scale_of(m),
                             "signal": False, "owner": own})
                continue
            if tag == "path" and child.get("stroke") not in (None, "none"):
                m = _chain(chain + [t])
                pts, hops = _path_points(child.get("d"), m)
                if len(pts) >= 2:
                    dash = child.get("stroke-dasharray")
                    pipes.append({
                        "pts": pts,
                        "hops": hops,
                        "signal": bool(dash),
                        # a coil or dip pipe: legitimately inside its equipment
                        "internal": child.get("data-internal") == "1",
                        # the instrument a control signal goes to (loop signals only)
                        "to": to,
                        "arrow": bool(child.get("marker-end")),
                        "stroke": child.get("stroke"),
                        "w": _num(child.get("stroke-width"), 2.4) * _scale_of(m),
                        "owner": own,
                    })
                continue
            walk(child, chain + [t], own, sig_to)

    walk(root, [])
    collect.ports = ports
    collect.stemless = stemless
    collect.items = items
    return placed, texts, pipes, thin, sheet


def _who(owner):
    kind, _, v = (owner or "?:?").partition(":")
    return {"line": f"line {v}", "port": f"nozzle {v}", "equipment": v, "equipment-item": v}.get(kind, f"{kind} {v}")


def check(svg_path, border=20.0, quiet=False):
    """Print the findings and return how many there are. find() returns them as a list."""
    findings, stats = find(svg_path, border)
    if not quiet:
        for f in findings:
            print(f"FAIL  {f}")
        print(f"\n{stats[0]} symbols, {stats[1]} labels, {stats[2]} lines, {len(findings)} findings")
    return len(findings)


def find(svg_path, border=20.0):
    """(findings, (symbols, labels, lines)) for one sheet."""
    placed, texts, pipes, thin, sheet = collect(svg_path)
    sx0, sy0, sw, sh = sheet
    findings = []

    inner = (sx0 + border, sy0 + border, sx0 + sw - border, sy0 + sh - border)

    # 1. symbol on symbol
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            # Bodies, not frames. A balloon sitting in a symbol's empty frame
            # margin is not touching the equipment, and reporting it pushes
            # instruments further away than they should be.
            ov = _overlap(a["body"], b["body"])
            ids = {a["id"], b["id"]}
            if ov and min(ov) <= 20 and any(i.startswith("fittings/spectacle-blind") for i in ids) \
                    and any(i.startswith("valves/bodies/") for i in ids):
                ov = None                       # a blind bolted up against its gate valve, flange to flange
            if ov:
                findings.append(
                    f"symbols overlap: {a['id']} and {b['id']} "
                    f"share {ov[0]:.0f}x{ov[1]:.0f} at "
                    f"({max(a['box'][0], b['box'][0]):.0f},"
                    f"{max(a['box'][1], b['box'][1]):.0f})")

    # 2. text printed over a symbol
    for t in texts:
        if not t["s"] or t["inside"]:
            continue
        for p in placed:
            if t.get("nozzle_of") and p.get("owner") == f"equipment:{t['nozzle_of']}":
                continue
            ov = _overlap(t["box"], p["body"])
            if ov:
                findings.append(
                    f"label over symbol: {t['s']!r} sits on {p['id']} "
                    f"at ({t['box'][0]:.0f},{t['box'][1]:.0f})")
                break

    # 2b. text printed over other text
    shown = [t for t in texts if t["s"] and not t["inside"]]
    for i, a in enumerate(shown):
        for b in shown[i + 1:]:
            # Estimated text widths run a little short, so labels closer than 2 units already touch.
            if _overlap(a["box"], b["box"], -2.0):
                findings.append(
                    f"labels overlap: {a['s']!r} and {b['s']!r} "
                    f"at ({max(a['box'][0], b['box'][0]):.0f},{max(a['box'][1], b['box'][1]):.0f})")

    # 3. a fixed-aspect symbol asked to fill a box shaped nothing like it
    for p in placed:
        fb = p["fit_box"]
        if not fb:
            continue
        bw, bh = abs(fb[2] - fb[0]), abs(fb[3] - fb[1])
        gw = p["box"][2] - p["box"][0]
        gh = p["box"][3] - p["box"][1]
        if bw <= 0 or bh <= 0:
            continue
        slack = max(1.0 - gw / bw, 1.0 - gh / bh)
        if slack > SLACK_WARN:
            want = "taller and narrower" if gw / bw < gh / bh else "shorter and wider"
            findings.append(
                f"loose fit: {p['id']} fills only {(1-slack)*100:.0f}% of the box it "
                f"was given and sits centred in the rest - the box wants to be {want}, "
                f"nearer its natural {p['ar']:.2f} aspect")

    # 4. a label sitting on top of a line
    for t in texts:
        if not t["s"] or t["inside"]:
            continue
        for pipe in pipes + thin:
            hit = False
            for seg in _seg_boxes(pipe["pts"], pipe["w"] / 2.0 + LINE_CLEAR):
                if _overlap(t["box"], seg, 0.0):
                    hit = True
                    break
            if hit:
                kind = "signal" if pipe["signal"] else "pipe"
                findings.append(
                    f"label under a line: {t['s']!r} sits on a {kind} at "
                    f"({t['box'][0]:.0f},{t['box'][1]:.0f})")
                break

    # 4b. something attached to a symbol's own nozzle (a top vent, a bottom drain, a line) while the
    #     symbol no longer draws that nozzle's stub. The attachment then starts at the flange point
    #     with a gap to the shell, and floats. The pipe check below does not see it: a valve set
    #     straight on a nozzle is not a pipe.
    attached = [(n, at) for n, at in getattr(collect, "items", [])]
    attached += [(None, pipe["pts"][k]) for pipe in pipes if not pipe.get("internal") for k in (0, -1)]
    for port, at in getattr(collect, "ports", []):
        tag, _, nid = port.rpartition(":")
        eq = next((p for p in placed if p["owner"] == f"equipment:{tag}"), None)
        if eq is None or nid in eq["kept"]:
            continue
        markup, _ = symbols.load(eq["id"])
        if f'data-nozzle="{nid}"' not in markup:
            continue  # a nozzle drawn on the shell by the sheet builder, not one of the symbol's own
        used = any(abs(a[0] - at[0]) <= 3 and abs(a[1] - at[1]) <= 3 for _, a in attached)
        if used:
            findings.append(
                f"floating attachment: nozzle {nid} of {tag} has something connected at "
                f"({at[0]:.0f},{at[1]:.0f}) but its stub is not drawn, so it does not reach the shell")

    # 5. a line ending in open space. An endpoint is legitimate where it meets a
    #    symbol, another line (a tee), or the sheet boundary - and a boundary
    #    stub only counts if it carries a destination label, which is the
    #    convention an unlabelled stub breaks.
    MARGIN = 150.0
    for pipe in pipes:
        if pipe.get("internal"):
            continue
        for end, label in ((pipe["pts"][0], "starts"), (pipe["pts"][-1], "ends")):
            at_edge = (end[0] <= inner[0] + MARGIN or end[0] >= inner[2] - MARGIN
                       or end[1] <= inner[1] + MARGIN or end[1] >= inner[3] - MARGIN)
            if at_edge:
                labelled = any(
                    abs((t["box"][0] + t["box"][2]) / 2 - end[0]) < 220
                    and abs((t["box"][1] + t["box"][3]) / 2 - end[1]) < 40
                    for t in texts if t["s"])
                if not labelled and not pipe["signal"]:
                    findings.append(
                        f"line {label} at the sheet boundary ({end[0]:.0f},"
                        f"{end[1]:.0f}) with no destination label")
                continue
            near_symbol = any(
                p["box"][0] - 8 <= end[0] <= p["box"][2] + 8
                and p["box"][1] - 8 <= end[1] <= p["box"][3] + 8
                for p in placed)
            if near_symbol:
                continue
            # A nozzle's flanged end: on a symbol with a wide margin it sits past the symbol box.
            if any(abs(at[0] - end[0]) <= 3 and abs(at[1] - end[1]) <= 3
                   for _, at in getattr(collect, "ports", [])):
                continue
            # An open: end (a relief discharge to a safe location) stops where its
            # destination label says it goes.
            if any(t.get("end") and t["box"][0] - 60 <= end[0] <= t["box"][2] + 60
                   and t["box"][1] - 60 <= end[1] <= t["box"][3] + 60 for t in texts):
                continue
            near_line = False
            for other in pipes:
                if other is pipe:
                    continue
                for seg in _seg_boxes(other["pts"], 4.0):
                    if seg[0] <= end[0] <= seg[2] and seg[1] <= end[1] <= seg[3]:
                        near_line = True
                        break
                if near_line:
                    break
            if not near_line:
                kind = "signal" if pipe["signal"] else "line"
                findings.append(
                    f"{kind} {label} in open space at ({end[0]:.0f},{end[1]:.0f}) - "
                    f"not on a symbol, a sheet edge, or another line")

    # 6. a line that terminates on a symbol but crosses its body to get there.
    #    Signals are included: a controller output that runs up through the valve
    #    it drives, to come back down onto the actuator, is exactly this defect
    #    and its arrowhead ends up entering from the wrong side.
    for pipe in pipes:
        if pipe.get("internal"):
            continue
        for end in (pipe["pts"][0], pipe["pts"][-1]):
            seg = (pipe["pts"][1] if end is pipe["pts"][0] else pipe["pts"][-2])
            for p in placed:
                bx0, by0, bx1, by1 = p["box"]
                if not (bx0 - 8 <= end[0] <= bx1 + 8 and by0 - 8 <= end[1] <= by1 + 8):
                    continue
                ox = min(max(end[0], seg[0]), bx1) - max(min(end[0], seg[0]), bx0)
                oy = min(max(end[1], seg[1]), by1) - max(min(end[1], seg[1]), by0)
                depth = max(0.0, min(ox, bx1 - bx0)) if abs(end[1] - seg[1]) < 1 \
                    else max(0.0, min(oy, by1 - by0))
                span = (bx1 - bx0) if abs(end[1] - seg[1]) < 1 else (by1 - by0)
                if span > 0 and depth > 0.45 * span:
                    findings.append(
                        f"line crosses {p['id']} to reach its own connection at "
                        f"({end[0]:.0f},{end[1]:.0f}) - approach the nozzle from "
                        f"the side it faces")
                break

    # 6c. a pipe running through, or grazing, an instrument balloon. The balloon then
    #     reads as an inline element of that line, which it is not.
    for pipe in pipes:
        if pipe.get("signal") or pipe.get("internal"):
            continue
        ends = (pipe["pts"][0], pipe["pts"][-1])
        for p in placed:
            if not p["id"].startswith("instruments/bubble"):
                continue
            bx0, by0, bx1, by1 = p["box"]
            bx0, by0, bx1, by1 = bx0 - 3, by0 - 3, bx1 + 3, by1 + 3   # touching counts: it reads as on the line
            if any(bx0 - 4 <= e[0] <= bx1 + 4 and by0 - 4 <= e[1] <= by1 + 4 for e in ends):
                continue
            for a_, b_ in zip(pipe["pts"], pipe["pts"][1:]):
                if abs(a_[1] - b_[1]) < 1 and by0 < a_[1] < by1 and min(a_[0], b_[0]) < bx1 and max(a_[0], b_[0]) > bx0                         or abs(a_[0] - b_[0]) < 1 and bx0 < a_[0] < bx1 and min(a_[1], b_[1]) < by1 and max(a_[1], b_[1]) > by0:
                    findings.append(f"line runs through {p['id']} at ({(bx0 + bx1) / 2:.0f},{(by0 + by1) / 2:.0f}) - "
                                    f"move the balloon off the line")
                    break

    # 6d. a line through, or touching, something that is not on it: a valve, fitting or cap
    #     that belongs to another line, a nozzle item, or equipment the line does not
    #     connect to. It then reads as part of the wrong line, and in the field it is a
    #     clash. Never acceptable, whatever the cause (a vent stub drawn up into the line
    #     above, a drain dropped onto the line below).
    for pipe in pipes:
        if pipe.get("signal") or pipe.get("internal") or not pipe.get("owner"):
            continue
        ends = (pipe["pts"][0], pipe["pts"][-1])
        for p in placed:
            if p["owner"] == pipe["owner"] or p["id"].startswith("instruments/bubble")                     or (p["owner"] or "").startswith(("furniture:", "connector:", "boundary:")):
                continue
            bx0, by0, bx1, by1 = p["box"]
            if any(bx0 - 8 <= e[0] <= bx1 + 8 and by0 - 8 <= e[1] <= by1 + 8 for e in ends):
                continue   # the line connects here
            b = p["body"]
            if not _through(pipe["pts"], (b[0] - 2, b[1] - 2, b[2] + 2, b[3] + 2)):
                continue
            if (p["owner"] or "").startswith("equipment:"):
                # equipment is not a rectangle: a deaerator's dome leaves the corner beside it empty
                try:
                    polys = symbols.outline(p["id"])
                except Exception:
                    polys = []
                if polys:
                    k = p["scale"]
                    polys = [[(p["box"][0] + x * k, p["box"][1] + y * k) for x, y in pts] for pts in polys]
                    if not any(_inside_any(q, polys) for q in _samples(pipe["pts"], 4.0)):
                        continue
            if True:
                findings.append(
                    f"{_who(pipe['owner'])} runs through {p['id']} of {_who(p['owner'])} at "
                    f"({(b[0] + b[2]) / 2:.0f},{(b[1] + b[3]) / 2:.0f}) - move the branch or the line so "
                    f"nothing sits on a line it is not part of")
    for st in thin:
        if not (st.get("owner") or "").startswith("line:"):
            continue
        for pipe in pipes:
            if pipe.get("signal") or pipe.get("internal") or pipe.get("owner") in (None, st["owner"]):
                continue
            (x0, y0), (x1, y1) = st["pts"]
            box = (min(x0, x1) - 1.5, min(y0, y1) - 1.5, max(x0, x1) + 1.5, max(y0, y1) + 1.5)
            if _through(pipe["pts"], box):
                findings.append(
                    f"a branch of {_who(st['owner'])} crosses or touches {_who(pipe['owner'])} at "
                    f"({(x0 + x1) / 2:.0f},{(y0 + y1) / 2:.0f}) - point the branch the other way or move it")
                break

    # 6e. through the wall of equipment. A line or a branch stub that crosses a vessel's
    #     outline, rather than ending on a nozzle outside it, is drawn inside the
    #     vessel; so is a nozzle whose flange is inside the outline (a nozzle placed on
    #     the straight-shell line under a curved head).
    walls = []
    for p in placed:
        if not (p["owner"] or "").startswith("equipment:"):
            continue
        try:
            polys = symbols.outline(p["id"])
        except Exception:
            continue
        x0, y0, k = p["box"][0], p["box"][1], p["scale"]
        walls.append((p, [[(x0 + x * k, y0 + y * k) for x, y in pts] for pts in polys]))
    for p, polys in walls:
        name = p["owner"].split(":", 1)[1]
        for item in [x for x in pipes if not x.get("internal")] + thin:
            hit = _wall_cross(item["pts"], polys)
            if hit:
                findings.append(f"{_who(item.get('owner')) if item.get('owner') else 'a line'} crosses the wall of "
                                f"{name} at ({hit[0]:.0f},{hit[1]:.0f}) - a line meets equipment only at a nozzle "
                                f"outside it")
        for port, at in getattr(collect, "ports", []):
            if port.split(":", 1)[0] == name and _inside(at, polys):
                findings.append(f"nozzle {port} ends inside {name} at ({at[0]:.0f},{at[1]:.0f}) - its flange "
                                f"must be outside the wall")

    # 6b. a line that runs past its own endpoint and doubles back onto it.
    #     Always means the line approached from the side the connection does not
    #     face, so it had to overshoot and reverse to land the arrowhead.
    for pipe in pipes:
        if pipe.get("internal"):
            continue
        pts = pipe["pts"]
        if len(pts) < 3:
            continue
        for a, b, c in ((pts[2], pts[1], pts[0]), (pts[-3], pts[-2], pts[-1])):
            same_x = abs(a[0] - b[0]) < 1e-6 and abs(b[0] - c[0]) < 1e-6
            same_y = abs(a[1] - b[1]) < 1e-6 and abs(b[1] - c[1]) < 1e-6
            if same_x and not (min(a[1], c[1]) <= b[1] <= max(a[1], c[1])):
                over = min(abs(b[1] - a[1]), abs(b[1] - c[1]))
            elif same_y and not (min(a[0], c[0]) <= b[0] <= max(a[0], c[0])):
                over = min(abs(b[0] - a[0]), abs(b[0] - c[0]))
            else:
                continue
            kind = "signal" if pipe["signal"] else "line"
            findings.append(
                f"{kind} overshoots its connection by {over:.0f} and doubles "
                f"back at ({c[0]:.0f},{c[1]:.0f}) - it approached from the side "
                f"the connection does not face")

    # 7. two process lines crossing with no jump
    #    A jump is emitted as an arc, so the path carries a gap there; a crossing
    #    with no gap is two lines drawn straight through each other.
    hops = []
    for pipe in pipes:
        hops.extend(pipe.get("hops", []))
    for i, p in enumerate(pipes):
        if p["signal"]:
            continue
        for q in pipes[i + 1:]:
            if q["signal"]:
                continue
            for a0, a1 in zip(p["pts"], p["pts"][1:]):
                for b0, b1 in zip(q["pts"], q["pts"][1:]):
                    x = _cross(a0, a1, b0, b1)
                    if not x:
                        continue
                    if any(abs(hx - x[0]) < JUMP_TOL and abs(hy - x[1]) < JUMP_TOL
                           for hx, hy in hops):
                        continue
                    findings.append(
                        f"process lines cross with no jump at "
                        f"({x[0]:.0f},{x[1]:.0f})")

    # 8. a tag that has drifted away from the thing it names
    for t in texts:
        owner = t.get("owner")
        if not owner:
            continue
        tx = (t["box"][0] + t["box"][2]) / 2
        ty = (t["box"][1] + t["box"][3]) / 2
        dx = max(owner[0] - tx, 0, tx - owner[2])
        dy = max(owner[1] - ty, 0, ty - owner[3])
        gap = (dx * dx + dy * dy) ** 0.5
        if gap > TAG_GAP:
            findings.append(
                f"tag far from its symbol: {t['s']!r} is {gap:.0f} from the "
                f"symbol it labels - a reader has to guess which one it belongs to")

    # 9. anything outside the drawing border
    for t in texts:
        b = t["box"]
        if t["s"] and (b[0] < inner[0] or b[1] < inner[1]
                       or b[2] > inner[2] or b[3] > inner[3]):
            findings.append(
                f"label outside the border: {t['s']!r} at "
                f"({b[0]:.0f},{b[1]:.0f})-({b[2]:.0f},{b[3]:.0f})")
    for p in placed:
        b = p["box"]
        if (b[0] < inner[0] or b[1] < inner[1]
                or b[2] > inner[2] or b[3] > inner[3]):
            findings.append(
                f"symbol outside the border: {p['id']} at "
                f"({b[0]:.0f},{b[1]:.0f})-({b[2]:.0f},{b[3]:.0f})")

    # 10. a signal arrow that lands on nothing. The arrowhead must touch the thing it
    #     drives or reports to: a balloon, an actuator, a connector, an interlock, a motor.
    #     Near is not enough - an arrow stopping beside a pump reads as going nowhere.
    targets = []
    for p in placed:
        targets.append(p["body"])
        if "+" in (p.get("full") or ""):
            body, act = p["full"].split("+", 1)
            try:
                dx, dy = symbols.actuator_offset(body, act)
                aw, ah = symbols.size(act)
            except Exception:
                continue
            cs = [_apply(p["m"], x + dx, y + dy) for x in (0, aw) for y in (0, ah)]
            targets.append((min(c[0] for c in cs), min(c[1] for c in cs), max(c[0] for c in cs), max(c[1] for c in cs)))
    for pipe in pipes:
        if not (pipe["signal"] and pipe.get("arrow")):
            continue
        end = pipe["pts"][-1]
        if any(b[0] - 3 <= end[0] <= b[2] + 3 and b[1] - 3 <= end[1] <= b[3] + 3 for b in targets):
            continue
        if any(abs(at[0] - end[0]) <= 3 and abs(at[1] - end[1]) <= 3 for _, at in getattr(collect, "ports", [])):
            continue
        findings.append(f"signal arrow lands on nothing at ({end[0]:.0f},{end[1]:.0f}) - it must touch the "
                        f"balloon, actuator, connector or motor it drives")

    # 11. a signal running along a pipe, or a pipe along a signal. The dashed line vanishes
    #     into the solid one and nobody can follow either.
    def _along(a0, a1, b0, b1, gap, min_len):
        if abs(a0[1] - a1[1]) < 1e-6 and abs(b0[1] - b1[1]) < 1e-6 and abs(a0[1] - b0[1]) < gap:
            lo, hi = max(min(a0[0], a1[0]), min(b0[0], b1[0])), min(max(a0[0], a1[0]), max(b0[0], b1[0]))
            return ((lo + hi) / 2, a0[1]) if hi - lo > min_len else None
        if abs(a0[0] - a1[0]) < 1e-6 and abs(b0[0] - b1[0]) < 1e-6 and abs(a0[0] - b0[0]) < gap:
            lo, hi = max(min(a0[1], a1[1]), min(b0[1], b1[1])), min(max(a0[1], a1[1]), max(b0[1], b1[1]))
            return (a0[0], (lo + hi) / 2) if hi - lo > min_len else None
        return None
    solid = [p for p in pipes if not p["signal"] and not p.get("internal")]
    for sig in [p for p in pipes if p["signal"]]:
        hit = None
        for a0, a1 in zip(sig["pts"], sig["pts"][1:]):
            for pipe in solid:
                for b0, b1 in zip(pipe["pts"], pipe["pts"][1:]):
                    hit = _along(a0, a1, b0, b1, LINE_GAP, 10.0)
                    if hit:
                        break
                if hit:
                    break
            if hit:
                break
        if hit:
            findings.append(f"signal runs along a pipe at ({hit[0]:.0f},{hit[1]:.0f}) - keep signals "
                            f"{LINE_GAP:.0f} or more clear of lines they run beside")
            continue
        # ... or along an impulse lead or a valve stub, which hides it just the same
        for a0, a1 in zip(sig["pts"], sig["pts"][1:]):
            for t in thin:
                hit = _along(a0, a1, t["pts"][0], t["pts"][1], LINE_GAP, 10.0)
                if hit:
                    break
            if hit:
                break
        if hit:
            findings.append(f"signal runs along an impulse lead or branch at ({hit[0]:.0f},{hit[1]:.0f}) - "
                            f"route it to a free side of the balloon")

    def _same(p, q):
        return abs(p[0] - q[0]) < 1.5 and abs(p[1] - q[1]) < 1.5

    def _bubble_at(q, m=4.0):
        return any(p["id"].startswith("instruments/bubble") and p["box"][0] - m <= q[0] <= p["box"][2] + m
                   and p["box"][1] - m <= q[1] <= p["box"][3] + m for p in placed)
    sigs_all = [p for p in pipes if p["signal"]]

    # 11c. a signal arriving where another leaves, along the same first stretch: the incoming one reads as
    #      one more output of that balloon or interlock.
    for s1 in sigs_all:
        for s2 in sigs_all:
            if s1 is s2 or not _same(s1["pts"][-1], s2["pts"][0]):
                continue
            a0, a1 = s1["pts"][-2], s1["pts"][-1]
            b0, b1 = s2["pts"][0], s2["pts"][1]
            if _along(a0, a1, b0, b1, 1.0, 6.0):
                findings.append(f"a signal arrives at ({a1[0]:.0f},{a1[1]:.0f}) along the run of a signal that "
                                f"leaves there - bring it in on another side")
                break

    # 11d. two control signals into one instrument on the same side, merged over their last stretch: a
    #      measurement and a remote setpoint drawn as one arrow cannot be told apart. (Interlock causes
    #      gather on a bus, and a valve has only the one signal port.)
    seen = set()
    for i, s1 in enumerate(sigs_all):
        for s2 in sigs_all[i + 1:]:
            if not s1.get("to") or s1.get("to") != s2.get("to") or not _same(s1["pts"][-1], s2["pts"][-1]):
                continue
            if _same(s1["pts"][0], s2["pts"][0]) or s1["to"] in seen:
                continue
            a0, a1 = s1["pts"][-2], s1["pts"][-1]
            b0, b1 = s2["pts"][-2], s2["pts"][-1]
            if _along(a0, a1, b0, b1, 1.0, 6.0) and _bubble_at(a1):
                seen.add(s1["to"])
                findings.append(f"two signals arrive at {s1['to']} merged into one at ({a1[0]:.0f},{a1[1]:.0f}) - "
                                f"bring each in on its own side of the balloon")

    # 11b. two signals running side by side: a reader cannot tell which goes where. Signals that leave
    #      one balloon, or arrive at one, may share a trunk, as a bus does.
    sigs = [p for p in pipes if p["signal"]]
    for i, s1 in enumerate(sigs):
        for s2 in sigs[i + 1:]:
            if _same(s1["pts"][0], s2["pts"][0]) or _same(s1["pts"][-1], s2["pts"][-1]):
                continue
            hit = None
            for a0, a1 in zip(s1["pts"], s1["pts"][1:]):
                for b0, b1 in zip(s2["pts"], s2["pts"][1:]):
                    near = _along(a0, a1, b0, b1, LINE_GAP, 20.0)
                    # exactly on top of each other is a shared trunk out of one balloon, not a near miss
                    if near and (abs(a0[1] - b0[1]) > 0.5 if abs(a0[1] - a1[1]) < 1e-6 else abs(a0[0] - b0[0]) > 0.5):
                        hit = near
                        break
                if hit:
                    break
            if hit:
                findings.append(f"two signals run side by side at ({hit[0]:.0f},{hit[1]:.0f}) - keep them "
                                f"{LINE_GAP:.0f} or more apart so each can be followed")
                break

    # 12. a line hugging equipment it does not connect to there. A pipe drawn along a
    #     vessel wall or a boiler casing reads as part of the equipment, and a reader
    #     cannot tell where it is going.
    for p, polys in walls:
        name = p["owner"].split(":", 1)[1]
        edges = [(a, b) for pts in polys for a, b in zip(pts, pts[1:] + pts[:1])]
        if not edges:
            continue
        own_ports = [at for port, at in getattr(collect, "ports", []) if port.split(":", 1)[0] == name]
        for pipe in solid:
            for a0, a1 in zip(pipe["pts"], pipe["pts"][1:]):
                L = math.hypot(a1[0] - a0[0], a1[1] - a0[1])
                if L < 1:
                    continue
                run, worst = 0.0, None
                n = max(2, int(L / 5))
                for k in range(n + 1):
                    q = (a0[0] + (a1[0] - a0[0]) * k / n, a0[1] + (a1[1] - a0[1]) * k / n)
                    if any(math.hypot(q[0] - at[0], q[1] - at[1]) < 45 for at in own_ports):
                        run = 0.0
                        continue
                    d = min(_dist_pt_seg(q, e0, e1) for e0, e1 in edges)
                    if d < EQUIP_CLEAR:
                        run += L / n
                        if run > 40 and worst is None:
                            worst = q
                    else:
                        run = 0.0
                if worst:
                    findings.append(f"{_who(pipe.get('owner')) if pipe.get('owner') else 'a line'} runs within "
                                    f"{EQUIP_CLEAR:.0f} of {name} at ({worst[0]:.0f},{worst[1]:.0f}) - route it "
                                    f"clear of equipment it does not connect to")
                    break

    # 15. two process lines running side by side, closer than a drafter would ever draw them:
    #     the reader cannot tell which is which, and a label between them fits neither.
    seen = set()
    for i, p1 in enumerate(solid):
        for p2 in solid[i + 1:]:
            if p1.get("owner") == p2.get("owner"):
                continue
            for a0, a1 in zip(p1["pts"], p1["pts"][1:]):
                hit = None
                for b0, b1 in zip(p2["pts"], p2["pts"][1:]):
                    hit = _along(a0, a1, b0, b1, PIPE_GAP, 40.0)
                    if hit:
                        break
                if hit:
                    key = (p1.get("owner"), p2.get("owner"))
                    if key not in seen:
                        seen.add(key)
                        findings.append(f"{_who(p1.get('owner'))} and {_who(p2.get('owner'))} run side by side "
                                        f"at ({hit[0]:.0f},{hit[1]:.0f}) - keep parallel lines {PIPE_GAP:.0f} or "
                                        f"more apart")
                    break

    # 14. a valve actuator with no visible stem: it floats beside the body, joined to nothing
    for at in getattr(collect, "stemless", []):
        findings.append(f"control valve at ({at[0]:.0f},{at[1]:.0f}) has no visible stem - the actuator "
                        f"must be joined to the body by a drawn line")

    # 13. straddling the edge of the drawing area: the equipment description strip above
    #     it and the notes and title column right of it. A balloon cut by that rule reads
    #     as belonging to neither.
    has_strip = False
    if abs(sheet[2] - 3400) < 1 and abs(sheet[3] - 2200) < 1:
        try:
            from .furniture import Geometry
        except ImportError:
            from furniture import Geometry  # noqa: E402
        ax0, ay0, ax1, ay1 = Geometry().draw_area
        with open(svg_path, encoding="utf-8") as fh:
            # only a drawing sheet has the strip; the legend sheet uses the whole frame
            has_strip = f'y1="{ay0:g}" x2="{ax1:g}" y2="{ay0:g}"' in fh.read()
    if abs(sheet[2] - 3400) < 1 and abs(sheet[3] - 2200) < 1 and has_strip:
        boxes = [(f"{p['id'].rsplit('/', 1)[-1]}", p["body"]) for p in placed if p.get("owner")]
        boxes += [(repr(t["s"]), t["box"]) for t in texts if t["s"]]
        for pipe in pipes:
            xs, ys = [q[0] for q in pipe["pts"]], [q[1] for q in pipe["pts"]]
            boxes.append(("a signal" if pipe["signal"] else "a line", (min(xs), min(ys), max(xs), max(ys))))
        for what, b in boxes:
            inside = b[0] >= ax0 - 1 and b[1] >= ay0 - 1 and b[2] <= ax1 + 1 and b[3] <= ay1 + 1
            apart = b[2] <= ax0 or b[0] >= ax1 or b[3] <= ay0 or b[1] >= ay1
            if not inside and not apart:
                findings.append(f"{what} crosses the edge of the drawing area at "
                                f"({(b[0] + b[2]) / 2:.0f},{(b[1] + b[3]) / 2:.0f}) - keep the drawing "
                                f"below y {ay0:.0f} and left of x {ax1:.0f}")

    return findings, (len(placed), len(texts), len(pipes))


def _samples(pts, step):
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(L / step))
        for k in range(n + 1):
            yield (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)


def _inside_any(q, polys):
    for pts in polys:
        inside = False
        for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
            if (y0 > q[1]) != (y1 > q[1]) and q[0] < x0 + (q[1] - y0) * (x1 - x0) / (y1 - y0):
                inside = not inside
        if inside:
            return True
    return False


def _dist_pt_seg(c, a, b):
    L2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
    t = 0.0 if not L2 else max(0.0, min(1.0, ((c[0] - a[0]) * (b[0] - a[0]) + (c[1] - a[1]) * (b[1] - a[1])) / L2))
    return math.hypot(a[0] + t * (b[0] - a[0]) - c[0], a[1] + t * (b[1] - a[1]) - c[1])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sys.exit(check(sys.argv[1]))
