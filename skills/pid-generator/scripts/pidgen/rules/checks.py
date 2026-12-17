"""The ``auto`` practice rules. Read the rule text in ``references/practices/``
before changing a check: the document is the specification, and this module
implements it."""

from __future__ import annotations

from collections import Counter

from ..isa import normalize_tag, parse_isa_tag
from ..model import PUMP_KINDS, VESSEL_KINDS
from ..symbol_map import UnmappedItem, symbol_for
from . import Context, is_block, rule

CLOSED_ENDS = {"plug", "cap", "blind", "closed"}
LOCKED_OPEN = {"CSO", "LO"}
LOCKED_CLOSED = {"CSC", "LC"}
RELIEF_KINDS = {"psv", "rupture_disc"}


def _path(line):
    return [(i, it) for i, it in enumerate(line.items) if it.in_path]


def _first_letter(tag):
    p = parse_isa_tag(tag)
    return p.letters[0] if p else (tag or "?")[0]


# =========================================================== structure (MODEL)

@rule("MODEL")
def structure(ctx: Context):
    m = ctx.m
    for e in m.equipment:
        for n in e.nozzles:
            if n.fluid and n.fluid not in ctx.fluids:
                yield f"nozzle {n.id} fluid '{n.fluid}' is not defined in fluids", e.tag, (e,)
        if e.contents and e.contents not in ctx.fluids:
            yield f"contents fluid '{e.contents}' is not defined in fluids", e.tag, (e,)
        dup = [k for k, v in Counter(n.id for n in e.nozzles).items() if v > 1]
        if dup:
            yield f"duplicate nozzle ids {dup}", e.tag, (e,)
    for ln in ctx.lines:
        if ln.fluid not in ctx.fluids:
            yield f"fluid '{ln.fluid}' is not defined in fluids", ctx.where(ln), (ln,)
    tee_ids = Counter(it.id for ln in ctx.lines for it in ln.items if it.kind == "tee")
    if None in tee_ids:
        yield "a tee has no id; branch lines cannot reference it", "lines", ()
    for tid, n in tee_ids.items():
        if tid and n > 1:
            yield f"tee id '{tid}' is used {n} times", "lines", ()
    for it, _, ln, eq, i in ctx.all_items():
        try:
            symbol_for(it)
        except UnmappedItem as e:
            yield str(e), (ctx.where(ln, it, i) if ln else f"{eq.tag} nozzle item {i + 1}"), (it,)
        if it.kind in ("tap", "thermowell"):
            where = ctx.where(ln, it, i) if ln else f"{eq.tag} nozzle item {i + 1}"
            if not it.tag:
                yield f"{it.kind} has no instrument tag", where, (it,)
            elif it.tag not in ctx.instruments:
                yield f"{it.kind} names {it.tag}, which is not in instruments", where, (it,)
    known = set(ctx.instruments) | set(ctx.item_tags) | set(ctx.equipment)
    for il in m.interlocks:
        for t in il.causes + il.effects:
            if t not in known:
                yield f"references {t}, which is not in the model", f"interlock {il.id}", ()
    for k, v in Counter(lp.id for lp in m.loops).items():
        if v > 1:
            yield f"loop id '{k}' is used {v} times", "loops", ()
    sheets = {s.number for s in m.sheets}
    if sheets:
        for e in m.equipment:
            if e.sheet and e.sheet not in sheets:
                yield f"sheet '{e.sheet}' is not in sheets", e.tag, (e,)
        for ln in ctx.lines:
            if ln.sheet and ln.sheet not in sheets:
                yield f"sheet '{ln.sheet}' is not in sheets", ctx.where(ln), (ln,)


# =========================================================== lines (LIN)

@rule("LIN-01")
def line_data(ctx: Context):
    p = ctx.p
    for ln in ctx.lines:
        w = ctx.where(ln)
        if not ln.size or ln.size <= 0:
            yield f"size {ln.size} is not a pipe size", w, (ln,)
        if ln.service not in p.services:
            yield f"service code '{ln.service}' is not in profile {p.name}", w, (ln,)
        if ln.spec not in p.specs:
            yield f"piping class '{ln.spec}' is not in profile {p.name}", w, (ln,)
        if ln.insulation and ln.insulation not in p.insulation:
            yield f"insulation code '{ln.insulation}' is not in profile {p.name}", w, (ln,)
        if not ln.seq.strip():
            yield "line has no sequence number", w, (ln,)


@rule("LIN-02")
def line_ends(ctx: Context):
    used = Counter()
    for ln in ctx.lines:
        for end, ep in (("from", ln.from_), ("to", ln.to)):
            kind, a, noz = ctx.endpoint(ep)
            w = ctx.where(ln)
            if kind == "equipment":
                e = ctx.equipment.get(a)
                if e is None:
                    yield f"'{end}' names equipment {a}, which is not in the model", w, (ln,)
                elif e.nozzle(noz) is None:
                    yield f"'{end}' names nozzle {noz}, which {a} does not have", w, (ln,)
                else:
                    used[(a, noz)] += 1
            elif kind == "tee":
                if a not in ctx.tees:
                    yield f"'{end}' names tee {a}, which no line contains", w, (ln,)
                elif ctx.tees[a][0] is ln:
                    yield f"'{end}' is a tee on this same line", w, (ln,)
            elif kind in ("bl", "utility", "open"):
                if not a:
                    yield f"'{end}' {kind}: needs a description of what is there", w, (ln,)
            else:
                yield f"'{end}' endpoint '{ep}' is not a nozzle, tee:, bl:, utility: or open:", w, (ln,)
    for (tag, noz), n in used.items():
        if n > 1:
            yield f"nozzle {noz} has {n} lines; use one line and a tee", tag, ()


@rule("LIN-03")
def line_unique(ctx: Context):
    for seq, n in Counter(ln.seq for ln in ctx.lines).items():
        if n > 1:
            yield f"line sequence {seq} is used by {n} lines", f"line {seq}", ()


@rule("LIN-04")
def spec_breaks(ctx: Context):
    for ln in ctx.lines:
        cur = ctx.start_spec(ln)
        seen = {cur}
        for i, it in enumerate(ln.items):
            if it.kind != "spec_break":
                continue
            if not it.spec:
                yield "spec break does not name the class after it", ctx.where(ln, it, i), (it, ln)
            elif it.spec == cur:
                yield f"spec break does not change the class ({cur})", ctx.where(ln, it, i), (it, ln)
            else:
                cur = it.spec
                seen.add(cur)
        if ln.spec not in seen:
            yield (f"branches off a {ctx.start_spec(ln)} line as {ln.spec} with no spec break",
                   ctx.where(ln), (ln,))
        k, a, _ = ctx.endpoint(ln.to)
        if k == "tee" and a in ctx.tees:
            parent, pidx = ctx.tees[a]
            want = ctx.spec_at(parent, pidx)
            if parent is not ln and want != cur:
                yield (f"joins a {want} line as {cur} with no spec break", ctx.where(ln), (ln,))


@rule("LIN-05")
def reducers(ctx: Context):
    for ln in ctx.lines:
        reached = False
        for i, it, cur in ctx.sized(ln):
            if cur == ln.size:
                reached = True
            if not it.in_path or it.kind == "tee":
                continue
            if it.kind == "reducer":
                if not it.size:
                    yield "reducer does not give the size after it", ctx.where(ln, it, i), (it, ln)
                elif it.size == cur:
                    yield f"reducer does not change the size ({ctx.size_text(cur)})", ctx.where(ln, it, i), (it, ln)
                elif it.size == ln.size:
                    reached = True
            elif it.size and it.size != cur:
                yield (f"is {ctx.size_text(it.size)} in a {ctx.size_text(cur)} run with no reducer",
                       ctx.where(ln, it, i), (it, ln))
        if ln.items and not reached and ctx.end_size(ln) != ln.size:
            yield f"never reaches its nominal size {ctx.size_text(ln.size)}", ctx.where(ln), (ln,)
        noz = ctx.nozzle_of(ln.to)
        end = ctx.end_size(ln)
        if noz is not None and noz.size and end != noz.size:
            yield (f"arrives at {ln.to} ({ctx.size_text(noz.size)}) as {ctx.size_text(end)} with no reducer",
                   ctx.where(ln), (ln,))


# =========================================================== isolation (ISO)

@rule("ISO-04")
def battery_limits(ctx: Context):
    for ln in ctx.lines:
        for end in (ln.from_, ln.to):
            if not end.startswith("bl:"):
                continue
            path = [it for _, it in _path(ln)]
            if not any(is_block(it) for it in path):
                yield "crosses the battery limit with no block valve", ctx.where(ln), (ln,)
            if not any(it.kind == "blind" for it in path) and \
                    ln.service not in ctx.p.policy.get("bl_single_block_services", []):
                yield "crosses the battery limit with no spectacle blind", ctx.where(ln), (ln,)
            if ctx.hazardous(ln) and not any(it.role in ("bleed", "drain") for it in ln.items):
                yield "hazardous battery-limit line has no bleed or drain at the limit", ctx.where(ln), (ln,)


# =========================================================== valve selection (VLV)

def _valve_where(ctx, it, ln, eq, i):
    return ctx.where(ln, it, i) if ln else f"{eq.tag} nozzle item {i + 1}"


@rule("VLV-01")
def gate_not_throttle(ctx: Context):
    for it, size, ln, eq, i in ctx.all_items():
        if it.kind == "valve" and it.type == "gate" and it.role in ("bypass", "throttle"):
            yield f"gate valve used as a {it.role} valve; gates are on/off only", _valve_where(ctx, it, ln, eq, i), (it, ln, eq)


@rule("VLV-02")
def throttle_is_globe(ctx: Context):
    for it, size, ln, eq, i in ctx.all_items():
        if it.kind != "valve" or it.role not in ("bypass", "throttle") or it.type == "gate":
            continue
        s = it.size or size or 0
        if it.type == "globe" or it.type == "angle" or (it.type == "needle" and s <= 1):
            continue
        yield (f"{it.type or 'unspecified'} valve used as a {it.role} valve; use a globe (or a needle at 1\" and below)",
               _valve_where(ctx, it, ln, eq, i), (it, ln, eq))


@rule("VLV-07")
def needle_small(ctx: Context):
    for it, size, ln, eq, i in ctx.all_items():
        s = it.size or size
        if it.kind == "valve" and it.type == "needle" and s and s > 1:
            yield f"needle valve at {ctx.size_text(s)}; needle valves are 1\" and smaller", _valve_where(ctx, it, ln, eq, i), (it, ln, eq)


# =========================================================== control valves (CV)

def _cv_station(ctx, ln, idx):
    """(nearest block before, nearest block after, bypass lines) around the item at idx."""
    byp = ctx.bypasses(ln, idx)
    lo, hi = -1, len(ln.items)
    if byp:
        lo = max(ctx.tees[ctx.endpoint(b.from_)[1]][1] for b in byp)
        hi = min(ctx.tees[ctx.endpoint(b.to)[1]][1] for b in byp)
    before = [j for j, it in _path(ln) if lo < j < idx and is_block(it)]
    after = [j for j, it in _path(ln) if idx < j < hi and is_block(it)]
    return (before[-1] if before else None), (after[0] if after else None), byp


def _control_valves(ctx):
    for ln in ctx.lines:
        for i, it, size in ctx.sized(ln):
            if it.kind == "control_valve":
                yield ln, i, it, size


@rule("CV-01")
def fail_position(ctx: Context):
    for ln, i, it, _ in _control_valves(ctx):
        if not it.fail:
            yield "control valve has no fail position (FO, FC, FL or FI)", ctx.where(ln, it, i), (it, ln)


@rule("CV-02")
def cv_station(ctx: Context):
    policy = ctx.p.policy
    for ln, i, it, size in _control_valves(ctx):
        want = policy.get("cv_station", "full")
        s = it.size or size
        if want == "full" and (it.sis or (s and s > policy.get("cv_bypass_max_size_in", 6))):
            want = "blocks_only"
        if want == "none":
            continue
        b, a, byp = _cv_station(ctx, ln, i)
        missing = []
        if b is None:
            missing.append("an upstream block valve")
        if a is None:
            missing.append("a downstream block valve")
        if want == "full" and not byp:
            missing.append("a bypass")
        if missing:
            yield (f"control valve station ({want.replace('_', ' ')}) is missing {', '.join(missing)}; "
                   "draw it, or record the reason as a basis", ctx.where(ln, it, i), (it, ln))


@rule("CV-03", "warning")
def cv_bleed(ctx: Context):
    for ln, i, it, _ in _control_valves(ctx):
        b, a, _ = _cv_station(ctx, ln, i)
        if b is None or a is None:
            continue

        def has_bleed(lo, hi):
            return any(lo < j < hi and x.role in ("bleed", "drain") for j, x in enumerate(ln.items))

        if not has_bleed(b, i):
            yield "no bleed or drain between the upstream block and the control valve", ctx.where(ln, it, i), (it, ln)
        if ctx.hazardous(ln) and not has_bleed(i, a):
            yield "hazardous service: no bleed between the control valve and the downstream block", ctx.where(ln, it, i), (it, ln)


@rule("CV-04")
def sis_no_bypass(ctx: Context):
    for ln, i, it, _ in _control_valves(ctx):
        if not it.sis:
            continue
        for byp in ctx.bypasses(ln, i):
            open_valves = [x for x in byp.items if x.kind == "valve" and x.position not in LOCKED_CLOSED]
            if open_valves or not any(x.kind == "valve" for x in byp.items):
                yield (f"safety valve has a bypass ({ctx.line_label(byp)}) that is not car-sealed or locked closed",
                       ctx.where(ln, it, i), (it, ln, byp))


# =========================================================== steam and condensate (STM)

@rule("STM-02")
def trap_each_user(ctx: Context):
    for ln in ctx.lines:
        fl = ctx.fluid(ln)
        if not fl or fl.phase != "condensate" or ctx.endpoint(ln.from_)[0] != "equipment":
            continue
        if not any(it.kind in ("steam_trap", "control_valve") for _, it in _path(ln)):
            yield ("condensate leaves the user with no trap or condensate control of its own",
                   ctx.where(ln), (ln, ctx.equipment.get(ctx.endpoint(ln.from_)[1])))


@rule("STM-03")
def trap_station(ctx: Context):
    for ln in ctx.lines:
        path = _path(ln)
        for i, it in path:
            if it.kind != "steam_trap":
                continue
            w = ctx.where(ln, it, i)
            before = [j for j, x in path if j < i and is_block(x)]
            if not before:
                yield "steam trap has no inlet block valve", w, (it, ln)
            lo = before[-1] if before else -1
            if not it.integral_strainer and not any(lo < j < i and x.kind == "strainer" for j, x in path):
                yield "steam trap has no strainer ahead of it (or mark integral_strainer)", w, (it, ln)
            if ctx.endpoint(ln.to)[0] in ("tee", "utility", "bl") and not any(j > i and is_block(x) for j, x in path):
                yield "steam trap discharges to a header with no outlet block valve", w, (it, ln)
            for byp in ctx.bypasses(ln, i):
                for x in byp.items:
                    if x.kind == "valve" and (x.type != "globe" or x.position != "NC"):
                        yield "trap bypass must be a globe valve marked NC", w, (it, ln, byp)


# =========================================================== pumps (PMP)

def _pumps(ctx):
    for e in ctx.m.equipment:
        if e.kind in PUMP_KINDS:
            yield e, ctx.lines_at(e, "suction", "to"), ctx.lines_at(e, "discharge", "from")


@rule("PMP-01")
def pump_suction_block(ctx: Context):
    for e, suc, _ in _pumps(ctx):
        if not suc:
            yield "pump has no suction line (nozzle id or service 'suction')", e.tag, (e,)
        for ln in suc:
            if not any(is_block(it) for _, it in _path(ln)):
                yield "suction line has no block valve", f"{e.tag} {ctx.line_label(ln)}", (e, ln)


@rule("PMP-02")
def pump_discharge(ctx: Context):
    for e, _, dis in _pumps(ctx):
        if not dis:
            yield "pump has no discharge line (nozzle id or service 'discharge')", e.tag, (e,)
        for ln in dis:
            path = _path(ln)
            c = next((j for j, it in path if it.kind == "check_valve"), None)
            b = next((j for j, it in path if is_block(it)), None)
            w = f"{e.tag} {ctx.line_label(ln)}"
            if c is None:
                yield "discharge has no check valve", w, (e, ln)
            if b is None:
                yield "discharge has no block valve", w, (e, ln)
            if c is not None and b is not None and b < c:
                yield "block valve is upstream of the check valve; put the check valve nearest the pump", w, (e, ln)


@rule("PMP-03", "warning")
def pump_strainer(ctx: Context):
    for e, suc, _ in _pumps(ctx):
        strainers = [it for ln in suc for _, it in _path(ln) if it.kind == "strainer"]
        if e.kind == "pump-pd" and not any(s.type in ("y", "basket") for s in strainers):
            yield "PD pump has no permanent (Y or basket) suction strainer", e.tag, (e,)
        elif e.kind == "pump-centrifugal" and not strainers:
            yield "centrifugal pump has no (temporary) suction strainer", e.tag, (e,)


@rule("PMP-04")
def pd_relief(ctx: Context):
    for e, _, dis in _pumps(ctx):
        if e.kind != "pump-pd":
            continue
        found = False
        for ln in dis:
            path = _path(ln)
            b = next((j for j, it in path if is_block(it)), len(ln.items))
            if any(j < b and it.kind == "psv" for j, it in path):
                found = True
            for br in ctx.lines_from_tees(ln, hi=b):
                if any(it.kind == "psv" for it in br.items):
                    found = True
        if not found:
            yield "PD pump has no discharge relief valve upstream of its first block valve", e.tag, (e,)


@rule("PMP-05")
def min_flow(ctx: Context):
    for e, _, dis in _pumps(ctx):
        if not e.min_flow_risk:
            continue
        cands = list(dis)
        for ln in dis:  # the header the discharge joins
            k, a, _ = ctx.endpoint(ln.to)
            if k == "tee" and a in ctx.tees:
                cands.append(ctx.tees[a][0])
        ok = any(it.type == "arc" for ln in cands for it in ln.items)
        for ln in cands:
            for br in ctx.lines_from_tees(ln):
                if any(it.kind in ("restriction_orifice", "control_valve") or it.type == "arc" for it in br.items):
                    ok = True
        if not ok:
            yield "pump can run below minimum flow but has no minimum-flow recycle (RO, ARC or FIC loop)", e.tag, (e,)


@rule("PMP-06")
def suction_reducer(ctx: Context):
    for e, suc, _ in _pumps(ctx):
        for ln in suc:
            for i, it in _path(ln):
                if it.kind == "reducer" and it.type != "eccentric":
                    yield "suction reducer must be eccentric, flat side up", ctx.where(ln, it, i), (it, ln, e)


@rule("PMP-07", "warning")
def discharge_gauge(ctx: Context):
    for e, _, dis in _pumps(ctx):
        for ln in dis:
            c = next((j for j, it in _path(ln) if it.kind == "check_valve"), len(ln.items))
            if not any(j < c and it.kind == "tap" and _first_letter(it.tag) == "P" for j, it in enumerate(ln.items)):
                yield "no pressure indicator between the pump and its check valve", f"{e.tag} {ctx.line_label(ln)}", (e, ln)


# =========================================================== relief (REL)

def _relief_lines(ctx):
    for ln in ctx.lines:
        if any(it.kind in RELIEF_KINDS for _, it in _path(ln)):
            yield ln


@rule("REL-01")
def relief_path(ctx: Context):
    for e in ctx.m.equipment:
        if e.kind not in VESSEL_KINDS:
            continue
        r = (e.relief or "").strip()
        if not r:
            yield "no relief path recorded (PSV tag, 'via <tag>' or 'none: <reason>')", e.tag, (e,)
        elif r.startswith("via "):
            if r[4:].strip() not in ctx.equipment:
                yield f"relief '{r}' names equipment that is not in the model", e.tag, (e,)
        elif r.startswith("none:"):
            if not r[5:].strip():
                yield "'none:' needs the reason", e.tag, (e,)
        elif r not in ctx.item_tags:
            yield f"relief names {r}, which is not in the model", e.tag, (e,)


@rule("REL-02")
def relief_isolation(ctx: Context):
    for ln in _relief_lines(ctx):
        for i, it in _path(ln):
            if it.kind == "valve" and it.position not in LOCKED_OPEN:
                yield "block valve on a relief path must be CSO or LO", ctx.where(ln, it, i), (it, ln)


@rule("REL-03")
def relief_destination(ctx: Context):
    for ln in _relief_lines(ctx):
        if ctx.hazardous(ln) and ln.to.startswith("open:"):
            yield "hazardous relief discharges to an open end; route it to a closed system", ctx.where(ln), (ln,)


@rule("REL-05")
def disc_telltale(ctx: Context):
    for ln in ctx.lines:
        path = _path(ln)
        for (i, a), (j, b) in zip(path, path[1:]):
            if a.kind == "rupture_disc" and b.kind == "psv":
                if not any(i < k < j and x.kind == "tap" and _first_letter(x.tag) == "P" for k, x in enumerate(ln.items)):
                    yield "no pressure telltale between the rupture disc and the PSV", ctx.where(ln, a, i), (a, ln)


# =========================================================== vents and drains (VD)

def _has_valved(ctx, e, service):
    for n in e.nozzles:
        if n.service not in (service, "vent/drain") and n.id != service:
            continue
        if any(it.kind == "valve" for it in n.items):
            return True
        for ln in ctx.lines:
            k, tag, noz = ctx.endpoint(ln.from_)
            if k == "equipment" and tag == e.tag and noz == n.id and any(it.kind == "valve" for it in ln.items):
                return True
    return False


@rule("VD-01", "warning")
def vessel_vents_drains(ctx: Context):
    for e in ctx.m.equipment:
        if e.kind not in VESSEL_KINDS:
            continue
        for svc in ("vent", "drain"):
            if not _has_valved(ctx, e, svc):
                yield f"no valved {svc} nozzle", e.tag, (e,)


@rule("VD-03")
def hazardous_vents_closed(ctx: Context):
    p = ctx.p
    for ln in ctx.lines:
        if not ctx.hazardous(ln):
            continue
        for i, it in enumerate(ln.items):
            if it.kind == "valve" and it.role in ("vent", "drain", "bleed") and it.end not in CLOSED_ENDS:
                yield f"{it.role} valve in hazardous service is not closed with a plug, cap or blind", ctx.where(ln, it, i), (it, ln)
    for e in ctx.m.equipment:
        if not p.is_hazardous(ctx.fluids.get(e.contents)):
            continue
        for n in e.nozzles:
            if n.fluid and not p.is_hazardous(ctx.fluids.get(n.fluid)):
                continue
            piped = any(ctx.endpoint(ln.from_)[1:] == (e.tag, n.id) for ln in ctx.lines)
            for i, it in enumerate(n.items):
                if it.kind == "valve" and it.role in ("vent", "drain", "bleed") and it.end not in CLOSED_ENDS:
                    closed_after = any(x.kind in ("cap", "plug", "blind") for x in n.items[i + 1:])
                    if not closed_after and not piped:
                        yield (f"{it.role} valve on nozzle {n.id} is not closed with a plug, cap or blind",
                               e.tag, (it, e))


# =========================================================== instruments (INS)

def _tag_problem(tag):
    """The parser is lenient because it reads drawings; a generator writes canonical tags."""
    if parse_isa_tag(tag) is None:
        return "is not a valid ISA-5.1 tag"
    canon = normalize_tag(tag)
    if canon != tag:
        return f"is not written in canonical form; write it as {canon}"
    return None


@rule("INS-01")
def isa_tags(ctx: Context):
    for inst in ctx.m.instruments:
        problem = _tag_problem(inst.tag)
        if problem:
            yield problem, inst.tag, (inst,)
    for tag, it in ctx.item_tags.items():
        if it.kind in ("control_valve", "psv", "rupture_disc", "flow_element"):
            problem = _tag_problem(tag)
            if problem:
                yield problem, tag, (it,)


@rule("INS-02")
def unique_tags(ctx: Context):
    tags = [e.tag for e in ctx.m.equipment] + [i.tag for i in ctx.m.instruments]
    tags += [it.tag for it, *_ in ctx.all_items() if it.tag and it.kind not in ("tap", "thermowell")]
    for t, n in Counter(tags).items():
        if n > 1:
            yield f"tag is used {n} times", t, ()


def _taps(ctx):
    for it, _, ln, eq, i in ctx.all_items():
        if it.kind == "tap":
            yield it, (ctx.where(ln, it, i) if ln else f"{eq.tag} nozzle tap {it.tag}"), (it, ln, eq)


@rule("INS-03")
def root_valves(ctx: Context):
    for it, w, subj in _taps(ctx):
        if _first_letter(it.tag) in "PLAD" and not it.root:
            yield "process connection has no root valve", w, subj


@rule("INS-04")
def thermowells(ctx: Context):
    for it, w, subj in _taps(ctx):
        if _first_letter(it.tag) == "T":
            yield "temperature element must sit in a thermowell (kind 'thermowell')", w, subj


def _is_sis(ctx, tag):
    inst = ctx.instruments.get(tag)
    if inst is not None:
        return inst.sis or inst.location == "sis"
    it = ctx.item_tags.get(tag)
    return bool(it and it.sis)


@rule("INS-05")
def loops_complete(ctx: Context):
    known_final = set(ctx.item_tags) | set(ctx.instruments) | set(ctx.equipment)
    known_meas = set(ctx.instruments) | set(ctx.item_tags)
    for lp in ctx.m.loops:
        w = f"loop {lp.id}"
        if lp.measurement not in known_meas:
            yield f"measurement {lp.measurement} is not in the model", w, (lp,)
        if lp.controller not in ctx.instruments:
            yield f"controller {lp.controller} is not in instruments", w, (lp,)
        if not lp.final:
            yield "has no final element", w, (lp,)
        for f in lp.final:
            if f not in known_final:
                yield f"final element {f} is not in the model", w, (lp,)
        if lp.master and lp.master not in ctx.loops:
            yield f"master loop {lp.master} is not in loops", w, (lp,)
        if lp.kind == "cascade" and not lp.master and not any(o.master == lp.id for o in ctx.m.loops):
            yield "cascade loop has neither a master nor a slave", w, (lp,)


@rule("INS-06")
def sis_independence(ctx: Context):
    for lp in ctx.m.loops:
        if _is_sis(ctx, lp.controller):
            continue
        shared = [t for t in [lp.measurement, *lp.final] if _is_sis(ctx, t)]
        if shared:
            yield f"control loop uses SIS device(s) {', '.join(shared)}; give the BPCS its own", f"loop {lp.id}", (lp,)


# =========================================================== utilities (UTL)

def _utility_connections(ctx):
    for ln in ctx.lines:
        if not ln.from_.startswith("utility:") or ln.service == "IA":
            continue
        kind, a, _ = ctx.endpoint(ln.to)
        if kind == "equipment" and a in ctx.equipment:
            n = ctx.nozzle_of(ln.to)
            fluid, cls = ctx.fluids.get((n.fluid if n is not None else None) or ctx.equipment[a].contents), None
        elif kind == "tee" and a in ctx.tees:
            parent, pidx = ctx.tees[a]
            fluid, cls = ctx.fluid(parent), ctx.p.spec_class(ctx.spec_at(parent, pidx))
        else:
            continue
        if fluid is None or fluid.utility:
            continue
        yield ln, fluid, cls


@rule("UTL-01")
def utility_check_block(ctx: Context):
    for ln, _, _ in _utility_connections(ctx):
        path = _path(ln)
        c = [j for j, it in path if it.kind == "check_valve"]
        b = [j for j, it in path if is_block(it)]
        if not c:
            yield "utility connection to process has no check valve", ctx.where(ln), (ln,)
        if not b:
            yield "utility connection to process has no block valve", ctx.where(ln), (ln,)
        elif c and min(b) > max(c):
            yield "check valve should be nearest the process, after a block valve", ctx.where(ln), (ln,)


@rule("UTL-02")
def utility_dbb(ctx: Context):
    pol = ctx.p.policy
    for ln, fluid, cls in _utility_connections(ctx):
        hazard = set(fluid.hazards) & set(pol.get("dbb_hazards", []))
        high = cls is not None and cls >= pol.get("dbb_min_class", 10**6)
        if not hazard and not high:
            continue
        path = _path(ln)
        if any(it.kind == "blind" for _, it in path):
            continue
        blocks = [j for j, it in path if is_block(it)]
        dbb = any(any(a < k < b and x.role == "bleed" for k, x in enumerate(ln.items))
                  for a, b in zip(blocks, blocks[1:]))
        if not dbb:
            why = ", ".join(sorted(hazard)) if hazard else f"class {cls}"
            yield (f"utility into {why} process needs double block and bleed or a blind, not only a check valve",
                   ctx.where(ln), (ln,))


from . import process  # noqa: E402,F401  (registers the process design rules)
from . import gcep  # noqa: E402,F401  (registers the GCEP isolation rules)
