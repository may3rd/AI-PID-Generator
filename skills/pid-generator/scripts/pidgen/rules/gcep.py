"""The ``auto`` rules of the company isolation philosophy GCEP-PDP-028 (IS-07 to IS-18).

``references/practices/gcep-isolation.md`` is the specification. The rules run only
when the profile sets ``policy.isolation_standard`` to ``GCEP-PDP-028`` (profile ``gcme-gcep``).
"""

from __future__ import annotations

from . import Context, is_block, rule
from .checks import (RELIEF_KINDS, _control_valves, _cv_station, _path, _pumps, _relief_lines,
                     _utility_connections)

STANDARD = "GCEP-PDP-028"


def _on(ctx: Context) -> bool:
    return ctx.p.policy.get("isolation_standard") == STANDARD


def _dbb(ln, blocks):
    """Is there a bleed or drain between two consecutive block valves?"""
    return any(a < k < b and x.role in ("bleed", "drain") for a, b in zip(blocks, blocks[1:])
               for k, x in enumerate(ln.items))


def _own_section(ctx: Context, ln, side):
    """Path items that belong to this pump alone: a discharge stops at the first tee another line
    joins (the common header); a suction starts after the last tee another line leaves from."""
    ids = {ctx.endpoint(o.to if side == "discharge" else o.from_)[1] for o in ctx.lines
           if ctx.endpoint(o.to if side == "discharge" else o.from_)[0] == "tee"}
    tees = [i for i, it in enumerate(ln.items) if it.kind == "tee" and it.id in ids]
    if not tees:
        return _path(ln)
    return [(j, it) for j, it in _path(ln) if (j < tees[0] if side == "discharge" else j > tees[-1])]


@rule("IS-07")
def pump_blinds(ctx: Context):
    if not _on(ctx):
        return
    for e, suc, dis in _pumps(ctx):
        if e.kind != "pump-centrifugal":
            continue
        for side, lines in (("suction", suc), ("discharge", dis)):
            for ln in lines:
                sec = _own_section(ctx, ln, side)
                blinds = [j for j, it in sec if it.kind == "blind"]
                blocks = [j for j, it in sec if is_block(it)]
                if blinds and blocks and not (blocks[0] < blinds[0] if side == "suction" else blinds[-1] < blocks[-1]):
                    yield (f"{side} blind is on the wrong side of the block valve: the valve is the outer item, "
                           "the blind sits between it and the pump", f"{e.tag} {ctx.line_label(ln)}", (e, ln))
                if not blinds:
                    yield (f"{side} has no spectacle blind (or spade or spacer) of its own, before the common header"
                           if side == "discharge" else f"{side} line has no spectacle blind (or spade or spacer)",
                           f"{e.tag} {ctx.line_label(ln)}", (e, ln))


@rule("IS-08")
def no_blind_in_relief_path(ctx: Context):
    if not _on(ctx):
        return
    for ln in _relief_lines(ctx):
        for i, it in _path(ln):
            if it.kind == "blind":
                yield "blind in a relief path; use a removable spool or break flange", ctx.where(ln, it, i), (it, ln)


@rule("VL-01")
def valve_letters(ctx: Context):
    """Valve designation letters must be in the profile table, and never repeat a position or fail code."""
    table = ctx.p.policy.get("valve_letters")
    if not table:
        return
    taken = {"NO", "NC", "LO", "LC", "CSO", "CSC", "FO", "FC", "FL", "FLC", "FLO", "FI"}
    for ln in ctx.lines:
        for i, it in enumerate(ln.items):
            for x in it.letters:
                if x in taken:
                    yield f"letter {x} is a position or fail code: use the position or fail field", ctx.where(ln, it, i), (it, ln)
                elif x not in table:
                    yield f"valve letter {x} is not in the profile valve_letters table", ctx.where(ln, it, i), (it, ln)


@rule("IS-09")
def relief_isolation_lo(ctx: Context):
    if not _on(ctx):
        return
    for ln in _relief_lines(ctx):
        path = _path(ln)
        psv = next((j for j, it in path if it.kind == "psv"), None)
        if psv is None:
            continue
        before = [(j, it) for j, it in path if j < psv and it.kind == "valve"]
        after = [(j, it) for j, it in path if j > psv and it.kind == "valve"]
        if ln.to.startswith("open:"):
            for j, it in after:
                yield "atmospheric discharge has an outlet valve; none allowed", ctx.where(ln, it, j), (it, ln)
            if ctx.bypasses(ln, psv):
                yield "atmospheric discharge relief valve has a bypass; none allowed", ctx.where(ln), (ln,)
            continue
        if not before:
            yield "no inlet isolation valve on a relief valve discharging to a closed header", ctx.where(ln), (ln,)
        if not after:
            yield "no outlet isolation valve on a relief valve discharging to a closed header", ctx.where(ln), (ln,)
        for j, it in before + after:
            if it.position != "LO":
                yield (f"relief isolation valve is {it.position or 'unmarked'}; GCEP-PDP-028 needs LO (and an interlock)",
                       ctx.where(ln, it, j), (it, ln))


@rule("IS-10")
def battery_limit_isolation(ctx: Context):
    if not _on(ctx):
        return
    pol = ctx.p.policy
    for ln in ctx.lines:
        if not (ln.from_.startswith("bl:") or ln.to.startswith("bl:")):
            continue
        if ln.service in pol.get("bl_single_block_services", []):
            continue
        blocks = [j for j, it in _path(ln) if is_block(it)]
        if not any(it.role in ("bleed", "drain") for it in ln.items):
            yield "battery-limit line has no bleed", ctx.where(ln), (ln,)
        if ln.service in pol.get("steam_services", []):
            if len(blocks) < 2 or not _dbb(ln, blocks):
                yield "steam battery limit needs double block with a bleed between", ctx.where(ln), (ln,)
            if not any(ctx.bypasses(ln, j) for j in blocks):
                yield "steam battery limit has no warm-up bypass", ctx.where(ln), (ln,)


@rule("IS-12")
def cv_station_details(ctx: Context):
    if not _on(ctx):
        return
    for ln, i, it, _ in _control_valves(ctx):
        b, a, _ = _cv_station(ctx, ln, i)
        size_at = {j: s for j, _, s in ctx.sized(ln)}
        for j in (b, a):
            if j is None:
                continue
            blk = ln.items[j]
            if blk.type not in (None, "gate"):
                yield (f"station block valve is {blk.type}; GCEP-PDP-028 wants a gate valve",
                       ctx.where(ln, blk, j), (blk, it, ln))
            if blk.size and size_at.get(j) and blk.size < size_at[j]:
                yield "station block valve is smaller than the line", ctx.where(ln, blk, j), (blk, it, ln)
        if b is not None and not any(x.role in ("bleed", "drain") for x in ln.items[b + 1:i]):
            yield "no drain between the upstream block and the control valve", ctx.where(ln, it, i), (it, ln)


@rule("IS-17")
def hard_pipe_utility(ctx: Context):
    if not _on(ctx):
        return
    for ln, _, _ in _utility_connections(ctx):
        path = _path(ln)
        blocks = [j for j, it in path if is_block(it)]
        missing = []
        if len(blocks) < 2 or not _dbb(ln, blocks):
            missing.append("double block with a bleed between")
        if not any(it.kind == "blind" for _, it in path):
            missing.append("a spectacle blind")
        if not any(it.kind == "check_valve" for _, it in path):
            missing.append("a check valve")
        if missing:
            yield f"hard-piped utility connection is missing {', '.join(missing)}", ctx.where(ln), (ln,)
