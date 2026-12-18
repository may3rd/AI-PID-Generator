"""Writes model.json for the CT-601 open recirculating cooling water system.

Three sheets, one closed circuit: the tower basin feeds the circulating pumps (P&ID-601), the supply
header feeds three exchangers (P&ID-603), and their warm return goes back to the tower's spray header.
P&ID-602 is the water treatment: a typical 3D TRASAR program with a tagged scale and corrosion
inhibitor fed on the tracer, sodium hypochlorite fed on ORP, a non-oxidising biocide slug-fed on a
timer, blowdown on conductivity, and a corrosion coupon rack on the sample loop.

The model is written from this script so the design reads top to bottom, one sheet at a time.
Run it from this folder: python gen_model.py
"""

import json
from pathlib import Path

REV = [{"rev": "A", "date": "2026-12-09", "description": "Issued for review", "by": ""}]


def sheet(number, title):
    return {"number": number, "title": title, "revisions": REV}


def tap(tag, root="ball"):
    return {"kind": "tap", "tag": tag, "root": root}


def tw(tag):
    return {"kind": "thermowell", "tag": tag}


def gate(**kw):
    return {"kind": "valve", "type": "gate", "role": "block", **kw}


def bfly(**kw):
    return {"kind": "valve", "type": "butterfly", "role": "block", **kw}


def globe(**kw):
    return {"kind": "valve", "type": "globe", **kw}


def ball(**kw):
    return {"kind": "valve", "type": "ball", "role": "block", **kw}


def check(type_="swing", **kw):
    return {"kind": "check_valve", "type": type_, **kw}


def inst(tag, location="field", **kw):
    return {"tag": tag, "location": location, **kw}


S1, S2, S3 = "P&ID-601", "P&ID-602", "P&ID-603"

fluids = [
    {"id": "CW", "name": "Cooling water, treated", "phase": "liquid", "utility": True},
    {"id": "RW", "name": "Raw water makeup", "phase": "liquid", "utility": True},
    {"id": "INH", "name": "Scale and corrosion inhibitor with fluorescent tracer (3D TRASAR program)",
     "phase": "liquid", "hazards": ["corrosive"]},
    {"id": "HYP", "name": "Sodium hypochlorite 12.5%", "phase": "liquid", "hazards": ["corrosive", "toxic"]},
    {"id": "NOX", "name": "Non-oxidising biocide (isothiazolinone)", "phase": "liquid", "hazards": ["corrosive", "toxic"]},
    {"id": "PRD", "name": "Product, aqueous", "phase": "liquid", "hazards": ["hot"]},
    {"id": "LO", "name": "Compressor lube oil", "phase": "liquid", "hazards": ["hot"]},
    {"id": "PAIR", "name": "Compressed plant air", "phase": "gas", "hazards": ["hot", "high-pressure"]},
]

sheets = [
    sheet(S1, "CT-601 Cooling tower, P-601A/B circulating pumps and F-601 side-stream filter"),
    sheet(S2, "Cooling water treatment: chemical totes, metering pumps and 3D TRASAR controller"),
    sheet(S3, "Cooling water users: E-631 product cooler, E-632 lube oil cooler and E-633 air aftercooler"),
]

equipment, lines, instruments, loops, assemblies, interlocks = [], [], [], [], [], []

# ============================================================== P&ID-601 cooling tower and pumps
# The tower sits on the left. Its basin outlet feeds the pumps to its right; their discharge header
# runs along y 1150 to the exchangers on P&ID-603. The warm return comes back over the top to the
# spray header. Chemical feeds and the sample return come in from P&ID-602 below the basin.
CT_AT, CT_BOX = [950, 1120], [640, 678]
equipment.append({
    "tag": "CT-601", "kind": "cooling-tower", "name": "Cooling tower", "contents": "CW",
    "design_p_barg": 0, "design_t_c": 60, "material": "FRP casing, PVC film fill",
    "size": "1 cell, 1,500 m3/h, 42 to 32 C at 26 C wet bulb, fan 90 kW VFD",
    "relief": "none: open to atmosphere", "sheet": S1, "at": CT_AT, "box": CT_BOX,
    "nozzles": [
        {"id": "water-in", "size": 18}, {"id": "water-out", "size": 20}, {"id": "blowdown", "size": 4},
        {"id": "N1", "side": "left", "pos": 0.72, "service": "overflow", "size": 6},
        {"id": "N2", "side": "left", "pos": 0.97, "service": "inlet", "size": 4},
        {"id": "N3", "side": "down", "pos": 0.06, "service": "inlet", "size": 0.5},
        {"id": "N4", "side": "down", "pos": 0.15, "service": "inlet", "size": 0.5},
        {"id": "N5", "side": "down", "pos": 0.24, "service": "inlet", "size": 0.5},
        {"id": "N6", "side": "down", "pos": 0.62, "service": "inlet", "size": 0.75},
        {"id": "N7", "side": "down", "pos": 0.76, "service": "instrument", "size": 2, "items": [tap("LT-610")]},
        {"id": "N8", "side": "down", "pos": 0.90, "service": "instrument", "size": 2, "items": [tap("LSLL-611")]},
    ],
    "notes": ["Drift eliminators 0.001% of circulation"],
    "basis": [{"rule": "VD-01", "reason": "Open to atmosphere through the fan stack; no relief device"},
              {"rule": "TR-01", "reason": "Basin level controlled by makeup, LIC-610 on LV-610"}],
})
lines += [
    {"seq": "6102", "size": 6, "service": "OD", "spec": "W1A", "fluid": "CW",
     "from": "CT-601:N1", "to": "open:Drain hub",
     "layout": {"end": [510, None], "end_dir": "left", "pin": {"label": 60}},
     "notes": ["Basin overflow, no valve"]},
    {"seq": "6103", "size": 4, "service": "RW", "spec": "W1A", "fluid": "RW",
     "from": "bl:Raw water makeup", "to": "CT-601:N2",
     "layout": {"start": [200, 420], "start_dir": "right", "via": [[420, None]], "end_dir": "right"},
     "items": [{"use": "battery_limit"}, {"use": "orifice_run", "fe": "FE-619", "type": "magnetic"},
               {"use": "cv_station", "tag": "LV-610", "fail": "FO", "size": 3,
                "bypass_layout": {"start_dir": "left", "via": [[250, None], [None, 1440]], "end_dir": "up"},
                "basis": [{"reason": "Fail open: on air failure the basin keeps its water; the overflow takes any excess"}]}]},
    {"seq": "6104", "size": 4, "service": "OD", "spec": "W1A", "fluid": "CW",
     "from": "CT-601:blowdown", "to": "open:Sewer",
     "layout": {"end": [None, 1880], "end_dir": "down"},
     "items": [gate(position="NC")],
     "notes": ["Basin drain, closed in service"]},
]
assemblies.append({
    "use": "pump_set", "tags": ["P-601A", "P-601B"], "name": "Cooling water circulating pump", "contents": "CW",
    "driver": "motor 250 kW", "size": "1,500 m3/h @ 45 m", "sheet": S1, "at": [[1760, 1830], [2160, 1830]],
    "from": "CT-601:water-out", "to": "E-631:tube-in", "suction_nozzle": 20, "discharge_nozzle": 16,
    "suction": {"seq": "6110", "size": 20, "service": "CWS", "spec": "W1A",
                "layout": {"via": [[1310, None], [None, 2020]]}},
    "suction_branches": [{"seq": "6110B", "size": 20, "service": "CWS", "spec": "W1A", "layout": {"pin": {"label": 200}}}],
    "discharge": {"seq": "6111", "size": 18, "service": "CWS", "spec": "W1A",
                  "layout": {"via": [[None, 1080]], "end": [2560, 1080], "end_dir": "right",
                             "pin": {"TT-613": 700, "T-BD": 770, "T-SSF": 840}},
                  "continued": {"start": [200, 1900], "start_dir": "right", "via": [[850, None]], "end_dir": "right",
                                "pin": {"PI-616": 200, "T-SMP": 400, "T-E633": 801, "T-E632": 1278}},
                  "sheet_break": "T-SSF",
                  "items": [{"use": "orifice_run", "fe": "FE-614", "type": "magnetic"}, tw("TT-613"),
                            {"kind": "tee", "id": "T-BD"}, {"kind": "tee", "id": "T-SSF"}, tap("PI-616"),
                            {"kind": "tee", "id": "T-SMP"}, {"kind": "tee", "id": "T-E633"},
                            {"kind": "tee", "id": "T-E632"}, {"kind": "reducer", "size": 8}, bfly(id="V-6111")]},
    "discharge_branches": [{"seq": "6111B", "size": 18, "service": "CWS", "spec": "W1A"}],
})
# Side-stream filter: 3% of circulation through an automatic backwashing media filter, back to the return.
equipment.append({
    "tag": "F-601", "kind": "filter", "name": "Side-stream filter", "contents": "CW",
    "design_p_barg": 7, "design_t_c": 60, "material": "CS, epoxy lined",
    "size": "45 m3/h, automatic backwash on differential pressure", "relief": "none: pump shut-off below design",
    "sheet": S1, "at": [2500, 850], "box": [140, 140],
    "nozzles": [{"id": "N1", "side": "left", "pos": 0.15, "service": "inlet", "size": 4},
                {"id": "N2", "side": "up", "pos": 0.3, "service": "outlet", "size": 4},
                {"id": "N3", "side": "down", "pos": 0.5, "service": "drain", "size": 3}],
    "basis": [{"rule": "TR-01", "reason": "A pressure filter holds no controlled inventory"}],
})
lines += [
    {"seq": "6112", "size": 4, "service": "CWS", "spec": "W1A", "fluid": "CW",
     "from": "tee:T-SSF", "to": "F-601:N1",
     "layout": {"start_dir": "up", "end_dir": "right", "pin": {"V-6112": 30, "label": 175}},
     "items": [gate(id="V-6112")]},
    {"seq": "6113", "size": 4, "service": "CWR", "spec": "W1A", "fluid": "CW",
     "from": "F-601:N2", "to": "tee:T-SSR",
     "layout": {"start_dir": "up", "end_dir": "up", "pin": {"V-6113": 30, "label": 140}},
     "items": [gate(id="V-6113")]},
    {"seq": "6114", "size": 3, "service": "OD", "spec": "W1A", "fluid": "CW",
     "from": "F-601:N3", "to": "open:Sewer",
     "layout": {"end": [None, 1020], "end_dir": "down"},
     "notes": ["Backwash to sewer"]},
    {"seq": "6115", "size": 2, "service": "CBD", "spec": "W1A", "fluid": "CW",
     "from": "tee:T-BD", "to": "bl:Blowdown",
     "layout": {"start_dir": "down", "via": [[None, 1450]], "end": [2560, 1450], "end_dir": "right",
                "pin": {"FE-617": 180, "XV-617": 440}},
     "items": [{"use": "orifice_run", "fe": "FE-617", "type": "magnetic"},
               {"kind": "control_valve", "tag": "XV-617", "type": "ball", "fail": "FC",
                "basis": [{"rule": "CV-02", "reason": "On/off blowdown valve opened by the 3D TRASAR on conductivity"},
                          {"reason": "Fail closed: on air failure water is kept; cycles rise slowly and are alarmed"}]},
               {"use": "battery_limit"}],
     "notes": ["Blowdown holds 5 to 6 cycles of concentration"]},
]
instruments += [
    inst("LT-610"), inst("LIC-610", "dcs", alarms=["H", "L"], at=[560, 1520]),
    inst("LSLL-611", "plc"),
    inst("VSHH-612", note="Fan vibration", at=[1300, 860]),
    inst("TT-613"), inst("TIC-613", "dcs", alarms=["H"], at=[1300, 680]),
    inst("PI-616"), inst("TI-618"),
]
loops += [
    {"id": "L-610", "measurement": "LT-610", "controller": "LIC-610", "final": ["LV-610"]},
    {"id": "T-613", "measurement": "TT-613", "controller": "TIC-613", "final": ["CT-601"],
     "note": "Cold water temperature sets the fan speed"},
]
interlocks += [
    {"id": "I-601", "causes": ["LSLL-611"], "effects": ["P-601A", "P-601B"], "at": [1960, 1690],
     "note": "Low-low basin level stops the circulating pumps"},
    {"id": "I-602", "causes": ["VSHH-612"], "effects": ["CT-601"], "at": [1450, 860],
     "note": "High-high fan vibration stops the fan"},
]

# ============================================================== P&ID-602 water treatment
# Three tote skids, left to right, each a tote with a metering pump to its left. Each discharge rises
# and leaves by the left edge for the tower basin, the rightmost highest so none crosses another.
# The 3D TRASAR controller and the coupon rack sit on the sample loop at the right.
CHEM = [
    ("TK-621", "P-621", "Biocide", "NOX", "LT-651", "PSV-621", "CT-601:N3", "6201", 740, 720),
    ("TK-622", "P-622", "Hypochlorite", "HYP", "LT-652", "PSV-622", "CT-601:N4", "6202", 1290, 600),
    ("TK-623", "P-623", "Inhibitor", "INH", "LT-653", "PSV-623", "CT-601:N5", "6203", 1840, 480),
]
TY, PY, SUC_Y = 1120, 1600, 1980
for k, (tk, p, name, fl, lt, psv, dest, seq, tx, dis_y) in enumerate(CHEM):
    n = int(seq[2:])
    px = tx - 380
    equipment.append({
        "tag": tk, "kind": "tank", "name": f"{name} tote", "contents": fl, "design_p_barg": 0,
        "design_t_c": 40, "material": "HDPE", "size": "1 m3 returnable IBC",
        "relief": "none: vented cap", "sheet": S2, "at": [tx, TY], "box": [220, 280],
        "nozzles": [{"id": "bottom", "size": 1},
                    {"id": "N1", "side": "up", "pos": 0.8, "service": "vent", "size": 2},
                    {"id": "N2", "side": "left", "pos": 0.3, "service": "recycle", "size": 1},
                    {"id": "N3", "side": "up", "pos": 0.2, "service": "instrument", "size": 2, "items": [tap(lt)]}],
        "notes": ["On a spill containment pallet"],
        "basis": [{"rule": "VD-01", "reason": "Tote vented to atmosphere through its cap; no valve may block it"},
                  {"rule": "SYS-01", "reason": "Supplier-filled returnable tote, swapped when empty; level is watched, not controlled"},
                  {"rule": "TR-02", "reason": "Diaphragm metering pump runs dry without damage; the low level alarm calls for a tote change"},
                  {"rule": "TR-01", "reason": "Supplier fills the tote off site and it is never filled in place, so it has no high level; the translucent tote's moulded graduations are the local gauge"},
                  {"rule": "VD-02", "reason": "Tote is drained through its own bottom valve when it is returned"}],
    })
    lines.append({"seq": f"62{n + 10}", "size": 2, "service": "VT", "spec": "V1A", "fluid": fl,
                  "from": f"{tk}:N1", "to": "open:Atmosphere", "layout": {"end": [None, 760], "end_dir": "up"}})
    assemblies.append({
        "use": "pump_set", "tags": [p], "name": f"{name} dosing pump", "kind": "pump-pd",
        "symbol": "equipment/pump-metering", "contents": fl, "driver": "0.37 kW, 4-20 mA",
        "size": "0-30 L/h @ 7 bar", "material": "PVDF / PTFE", "sheet": S2, "at": [[px, PY]],
        "from": f"{tk}:bottom", "to": dest, "suction_nozzle": 0.5, "discharge_nozzle": 0.5,
        "suction": {"seq": f"62{n + 20}", "size": 1, "service": "CH", "spec": "V1A",
                    "layout": {"via": [[None, SUC_Y]], "end_dir": "up"}},
        "discharge": {"seq": seq, "size": 0.5, "service": "CH", "spec": "V1A",
                      "layout": {"via": [[None, dis_y]], "end": [200, dis_y], "end_dir": "left",
                                 "pin": {f"{p}-RV": 160, "label": 520}},
                      "continued": {"start": [200, 1680 + 120 * k], "start_dir": "right", "end_dir": "up"},
                      "items": [check("lift", note="Injection quill with check valve at the basin", id=f"CK-{seq}")]},
        "relief": {"to": f"{tk}:N2", "tags": [psv], "set_pressure_barg": 10,
                   "layouts": [{"start_dir": "right", "via": [[tx - 140, None]], "end_dir": "right"}]},
    })
    instruments.append(inst(lt, alarms=["L", "LL"]))

# Sample loop: supply header (P&ID-603) -> coupon rack -> 3D TRASAR flow cell -> back to the basin.
equipment += [
    {"tag": "CR-641", "kind": "package", "name": "Corrosion coupon rack", "contents": "CW",
     "design_p_barg": 7, "design_t_c": 60, "material": "PVC", "size": "MS and Cu coupons",
     "relief": "none: on the supply header", "sheet": S2, "at": [2300, 705], "box": [300, 110],
     "nozzles": [{"id": "N1", "side": "up", "pos": 0.7, "service": "inlet", "size": 0.75},
                 {"id": "N2", "side": "down", "pos": 0.5, "service": "outlet", "size": 0.75}],
     "basis": [{"rule": "TR-01", "reason": "A flow-through rack holds no inventory"}]},
    {"tag": "PK-640", "kind": "package", "name": "3D TRASAR controller", "contents": "CW",
     "design_p_barg": 7, "design_t_c": 60, "material": "Vendor package",
     "size": "Cond., pH, ORP, fluorometer",
     "relief": "none: on the supply header", "sheet": S2, "at": [2300, 1150], "box": [300, 240],
     "nozzles": [{"id": "N1", "side": "up", "pos": 0.5, "service": "inlet", "size": 0.75},
                 {"id": "N2", "side": "down", "pos": 0.5, "service": "outlet", "size": 0.75},
                 {"id": "N3", "side": "left", "pos": 0.3, "service": "instrument", "size": 0.5, "items": [tap("AIT-641")]},
                 {"id": "N4", "side": "left", "pos": 0.7, "service": "instrument", "size": 0.5, "items": [tap("AIT-642")]},
                 {"id": "N5", "side": "down", "pos": 0.2, "service": "instrument", "size": 0.5, "items": [tap("AIT-643")]},
                 {"id": "N6", "side": "down", "pos": 0.8, "service": "instrument", "size": 0.5, "items": [tap("AIT-644")]}],
     "basis": [{"rule": "TR-01", "reason": "A flow cell holds no inventory"}]},
]
lines += [
    {"seq": "6230", "size": 0.75, "service": "CWS", "spec": "W1A", "fluid": "CW",
     "from": "tee:T-SMP", "to": "CR-641:N1",
     "layout": {"start_dir": "up", "via": [[None, 1700]], "end": [200, 1700], "end_dir": "left", "pin": {"SB-6230": 260}},
     "continued": {"start": [2560, 480], "start_dir": "left", "end_dir": "down"},
     "sheet_break": "SB-6230",
     "items": [{"kind": "spec_break", "spec": "V1A", "id": "SB-6230"}, ball(), {"kind": "strainer", "type": "y"}],
     "notes": ["Sample flow 4 to 8 L/min, driven by the supply-to-basin head"]},
    {"seq": "6231", "size": 0.75, "service": "CWS", "spec": "V1A", "fluid": "CW",
     "from": "CR-641:N2", "to": "PK-640:N1"},
    {"seq": "6232", "size": 0.75, "service": "CWR", "spec": "V1A", "fluid": "CW",
     "from": "PK-640:N2", "to": "CT-601:N6",
     "layout": {"via": [[None, 1880]], "end": [2560, 1880], "end_dir": "right"},
     "continued": {"start": [200, 2040], "start_dir": "right", "end_dir": "up"},
     "items": [ball()]},
]
instruments += [
    inst("AIT-641", note="Conductivity"), inst("AIC-641", "panel", alarms=["H"], at=[1960, 1340]),
    inst("AIT-642", alarms=["H", "L"], note="pH"),
    inst("AIT-643", note="ORP"), inst("AIC-643", "panel", alarms=["H", "L"], at=[2150, 1800]),
    inst("AIT-644", note="3D TRASAR fluorometer, inhibitor by tracer"), inst("AIC-644", "panel", alarms=["L"], at=[2010, 1460]),
]
loops += [
    {"id": "A-641", "kind": "on-off", "measurement": "AIT-641", "controller": "AIC-641", "final": ["XV-617"],
     "offpage": {"AIC-641": [2070, 1340], "XV-617": [2420, 1300]},
     "note": "Conductivity opens the blowdown valve to hold the cycles of concentration"},
    {"id": "A-643", "measurement": "AIT-643", "controller": "AIC-643", "final": ["P-622"],
     "note": "ORP sets the hypochlorite pump stroke"},
    {"id": "A-644", "measurement": "AIT-644", "controller": "AIC-644", "final": ["P-623"],
     "note": "Fluorometer reads the inhibitor tracer and sets the inhibitor pump"},
]

# ============================================================== P&ID-603 cooling water users
# Exchangers stacked on the right, process sides out to the right edge. The supply riser (x 850) feeds
# each tube inlet; each return leaves the lower tube nozzle for the return riser (x 1200), which goes
# back to P&ID-601 along the bottom.
EX = [  # tag, name, kind/symbol, y, process fluid, service, spec, size text
    ("E-631", "Product cooler", 760, "PRD", "PL", "B1A", "2.4 MW, product 90 to 40 C"),
    ("E-632", "Compressor lube oil cooler", 1300, "LO", "PL", "A1A", "180 kW, oil 70 to 50 C"),
    ("E-633", "Air compressor aftercooler", 1780, "PAIR", "PA", "G1A", "420 kW, air 150 to 40 C"),
]
EXX = 1750
for i, (tag, name, y, pf, psvc, pspec, size) in enumerate(EX):
    plate = tag == "E-632"
    e = {"tag": tag, "kind": "exchanger", "name": name, "contents": pf,
         "design_p_barg": 10, "design_p2_barg": 10, "design_t_c": 160, "material": "CS shell, SS316 tubes" if not plate else "SS316 plates",
         "size": size, "relief": f"PSV-{635 + i}", "sheet": S3,
         "basis": [{"rule": "VD-01", "reason": "High-point vents and low-point drains on both sides per the piping specification (HPV/LPD)"}],
         "at": [EXX, y], "box": [300, 232] if not plate else [230, 230]}
    if plate:
        e["symbol"] = "equipment/exchanger-plate"
        e["nozzles"] = [{"id": "N2", "side": "left", "pos": 0.3, "size": 3, "fluid": "CW"},
                        {"id": "N3", "side": "left", "pos": 0.7, "size": 3, "fluid": "CW"},
                        {"id": "N4", "side": "right", "pos": 0.3, "size": 3},
                        {"id": "N5", "side": "right", "pos": 0.7, "size": 3},
                        {"id": "N1", "side": "down", "pos": 0.15 if i == 0 else 0.06, "service": "relief", "size": 0.75, "fluid": "CW"}]
    else:
        e["nozzles"] = [{"id": "tube-in", "size": 8, "fluid": "CW"}, {"id": "tube-out", "size": 8, "fluid": "CW"},
                        {"id": "shell-in", "size": 6}, {"id": "shell-out", "size": 6},
                        {"id": "N1", "side": "down", "pos": 0.06, "service": "relief", "size": 0.75, "fluid": "CW"}]
    equipment.append(e)
    n = 6301 + 10 * i
    cw_size = 8 if not plate else 3
    tv = tag == "E-631"
    ret_items = [tw(f"TI-{632 + i}"),
                 ({"use": "cv_station", "tag": "TV-631", "fail": "FO", "type": "butterfly", "style": "none",
                   "basis": [{"reason": "Fail open: full cooling water on air failure keeps the product cool"}]}
                  if tv else globe(role="throttle", note="Balancing valve, set at commissioning"))]
    if i:
        lines.append({"seq": str(n), "size": cw_size, "service": "CWS", "spec": "W1A", "fluid": "CW",
                      "from": f"tee:T-E63{i + 1}", "to": f"{tag}:{'N2' if plate else 'tube-in'}",
                      "layout": {"start_dir": "right", "end_dir": "right"},
                      "items": [bfly()]})
    lines.append({"seq": str(n + 1), "size": cw_size, "service": "CWR", "spec": "W1A", "fluid": "CW",
                  "from": f"{tag}:{'N3' if plate else 'tube-out'}", "to": "CT-601:water-in" if i == 0 else f"tee:T-R{i}",
                  **({"layout": {"start_dir": "left", "via": [[1200, None], [None, 2050]], "end": [200, 2050], "end_dir": "left",
                                 "pin": {"TI-632": 80, "TV-631": 220, "T-R1": 944, "T-R2": 1431}},
                      "continued": {"start": [2560, 520], "start_dir": "left", "via": [[1400, None]], "end_dir": "left",
                                    "pin": {"T-SSR": 74, "TI-618": 260, "label": 480, "V-6101": 720}},
                      "sheet_break": "T-R2",
                      "notes": ["Return header: warm water back to the tower spray header"]} if i == 0 else
                     {"layout": {"start_dir": "left", "end_dir": "left", "pin": {f"TI-{632 + i}": 80}}}),
                  "items": ret_items + ([{"kind": "reducer", "size": 18}, {"kind": "tee", "id": "T-R1"}, {"kind": "tee", "id": "T-R2"},
                                         {"kind": "tee", "id": "T-SSR"}, tw("TI-618"), bfly(id="V-6101")] if i == 0 else [])})
    lines.append({"seq": str(n + 2), "size": 0.75, "service": "OD", "spec": "W1A", "fluid": "CW",
                  "from": f"{tag}:N1", "to": "open:Drain hub",
                  "layout": {"end": [None, y + (250, 275, 330)[i]], "end_dir": "down"},
                  "items": [{"use": "psv_station", "tag": f"PSV-{635 + i}", "set_pressure_barg": 10, "inlet_block": False}],
                  "notes": ["Thermal relief: cooling water side blocked in with the process hot"]})
    lines.append({"seq": str(n + 3), "size": 6 if not plate else 3, "service": psvc, "spec": pspec, "fluid": pf,
                  "from": f"bl:{name} inlet", "to": f"{tag}:{'N4' if plate else 'shell-in'}",
                  "layout": {"start": [2560, y - 200 if not plate else y - 130], "start_dir": "left",
                             "end_dir": "down" if not plate else "left"},
                  "items": [{"use": "battery_limit"}]})
    lines.append({"seq": str(n + 4), "size": 6 if not plate else 3, "service": psvc, "spec": pspec, "fluid": pf,
                  "from": f"{tag}:{'N5' if plate else 'shell-out'}", "to": f"bl:{name} outlet",
                  "layout": {"end": [2560, y + 170 if not plate else y + 130], "end_dir": "right", **({"via": [[1950, None]]} if plate else {})},
                  "items": [tw("TT-631") if tv else tw(f"TI-{637 + i}"), {"use": "battery_limit"}],
                  "basis": [{"rule": "SYS-06", "reason": "Not a product of this unit: the stream returns to the unit it came from, which samples it"}]})
instruments += [inst("TT-631"), inst("TIC-631", "dcs", alarms=["H"], at=[1500, 600]),
                inst("TI-632"), inst("TI-633"), inst("TI-634"), inst("TI-638"), inst("TI-639")]
loops += [{"id": "T-631", "measurement": "TT-631", "controller": "TIC-631", "final": ["TV-631"],
           "note": "Product outlet temperature throttles the cooling water return"}]

model = {
    "schema_version": "0.1", "project": "Example plant", "title": "CT-601 Cooling water system",
    "profile": "isa-ansi-d", "fluids": fluids, "sheets": sheets, "equipment": equipment,
    "assemblies": assemblies, "lines": lines, "instruments": instruments, "loops": loops,
    "interlocks": interlocks,
    "notes": [
        "Open recirculating cooling water: tower basin -> P-601A/B -> users on P&ID-603 -> spray header.",
        "Water treatment by the 3D TRASAR program: inhibitor fed on the fluorescent tracer, hypochlorite on ORP, "
        "non-oxidising biocide slug-fed weekly on the controller's timer, blowdown on conductivity.",
        "Chemical totes on spill containment pallets; safety shower and eyewash within 10 s of the skid.",
        "Each metering pump has a calibration column and a pulsation damper on the vendor skid.",
        "HPV and LPD per piping specification.",
    ],
    "holds": [
        "Cycles of concentration, inhibitor dose and biocide program to be set by the water treatment supplier from the makeup water analysis.",
        "Freeze protection (basin heater, tower bypass to the basin) if the site sees freezing; not shown.",
        "Exchanger cooling water flows and balancing valve settings from the hydraulic balance.",
    ],
}

out = Path(__file__).with_name("model.json")
out.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
print(f"wrote {out}: {len(equipment)} equipment, {len(lines)} lines, {len(instruments)} instruments")
