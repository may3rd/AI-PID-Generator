"""Writes model.json for the B-503 package boiler and feedwater system.

The model is written from this script so the design reads top to bottom, one sheet at a time.
Run it from this folder: python gen_model.py
"""

import json
from pathlib import Path

REV = [{"rev": "A", "date": "2026-12-08", "description": "Issued for review", "by": ""}]


def sheet(number, title):
    return {"number": number, "title": title, "revisions": REV}


def tap(tag, root="ball"):
    return {"kind": "tap", "tag": tag, "root": root}


def tw(tag):
    return {"kind": "thermowell", "tag": tag}


def gate(**kw):
    return {"kind": "valve", "type": "gate", "role": "block", **kw}


def globe(**kw):
    return {"kind": "valve", "type": "globe", **kw}


def check(type_="swing", **kw):
    return {"kind": "check_valve", "type": type_, **kw}


def inst(tag, location="field", **kw):
    return {"tag": tag, "location": location, **kw}


S1, S2, S3, S4, S5, S6, S7, S8 = (f"P&ID-50{i}" for i in range(1, 9))

fluids = [
    {"id": "CON", "name": "Condensate return", "phase": "liquid", "hazards": ["hot"]},
    {"id": "DMW", "name": "Softened makeup water", "phase": "liquid"},
    {"id": "BFW", "name": "Boiler feedwater, deaerated", "phase": "liquid", "hazards": ["hot"]},
    {"id": "BW", "name": "Boiler water", "phase": "liquid", "hazards": ["hot", "high-pressure"]},
    {"id": "MPS", "name": "Saturated steam, 17 barg", "phase": "steam", "hazards": ["hot", "high-pressure"]},
    {"id": "LPS", "name": "Low-pressure steam, 3.5 barg", "phase": "steam", "hazards": ["hot"]},
    {"id": "BD", "name": "Boiler blowdown", "phase": "liquid", "hazards": ["hot"]},
    {"id": "NG", "name": "Natural gas", "phase": "gas", "hazards": ["flammable"]},
    {"id": "AIR", "name": "Combustion air", "phase": "gas"},
    {"id": "FLUE", "name": "Flue gas", "phase": "gas", "hazards": ["hot"]},
    {"id": "CW", "name": "Cooling water", "phase": "liquid", "utility": True},
    {"id": "SULF", "name": "Oxygen scavenger (catalysed sodium sulfite)", "phase": "liquid",
     "hazards": ["corrosive"]},
    {"id": "PHOS", "name": "Phosphate internal treatment", "phase": "liquid", "hazards": ["corrosive"]},
    {"id": "AMN", "name": "Neutralising amine", "phase": "liquid", "hazards": ["corrosive", "flammable"]},
]

sheets = [
    sheet(S1, "Condensate return, TK-501 condensate receiver and P-501A/B condensate pumps"),
    sheet(S2, "D-502 Deaerator and P-502A/B boiler feedwater pumps"),
    sheet(S3, "B-503 Boiler steam and water side and E-503 economizer"),
    sheet(S4, "B-503 Combustion air, fuel gas, burner management and ST-504 stack"),
    sheet(S5, "Blowdown: V-505 flash tank, E-505 blowdown heat exchanger and TK-505 blowdown tank"),
    sheet(S6, "Chemical injection: TK-506 oxygen scavenger day tank and P-506A/B metering pumps"),
    sheet(S7, "Chemical injection: TK-507 phosphate day tank and P-507A/B metering pumps"),
    sheet(S8, "Chemical injection: TK-508 neutralising amine day tank and P-508A/B metering pumps"),
]

equipment, lines, instruments, loops, assemblies, interlocks = [], [], [], [], [], []

# ============================================================== P&ID-501 condensate return
equipment.append({
    "tag": "TK-501", "kind": "tank", "name": "Condensate receiver", "contents": "CON",
    "design_p_barg": 0, "design_t_c": 120, "material": "SS304", "size": "15 m3, 2.4 m dia x 3.6 m",
    "relief": "none: open vent N2 to atmosphere", "sheet": S1, "at": [900, 1180], "box": [560, 860],
    "nozzles": [
        {"id": "N1", "side": "up", "pos": 0.2, "service": "inlet", "size": 4},
        {"id": "N2", "side": "up", "pos": 0.8, "service": "vent", "size": 4},
        {"id": "N3", "side": "right", "pos": 0.05, "service": "overflow", "size": 4},
        {"id": "N4", "side": "down", "pos": 0.5, "service": "outlet", "size": 6},
        {"id": "N5", "side": "right", "pos": 0.55, "service": "recycle", "size": 2},
        {"id": "N6", "side": "right", "pos": 0.85, "service": "instrument", "size": 2, "items": [tap("LSLL-506")]},
        {"id": "N7", "side": "right", "pos": 0.3, "service": "instrument", "size": 1, "items": [tw("TI-507")]},
    ],
    "notes": ["Elevated for condensate pump NPSH"],
    "basis": [{"rule": "VD-01", "reason": "Atmospheric tank with an open vent; no valve may block it"}, {"rule": "TR-15", "reason": "Condensate is not flammable; the open vent is the pressure and vacuum relief and the overflow prevents overfilling"}],
})
assemblies += [
    {"use": "vessel_basics", "equipment": "TK-501", "vent": False, "drain": {"side": "down", "pos": 0.1}},
    {"use": "level_bridle", "equipment": "TK-501", "side": "left", "top": "L1", "bottom": "L2",
     "top_pos": 0.04, "bottom_pos": 0.97, "lt": "LT-504", "lg": "LG-505", "spec": "A1A", "service": "SC",
     "seq": "5105", "layout": {"start_dir": "left", "end_dir": "right", "via": [[470, None]]}},
]
lines += [
    {"seq": "5101", "size": 4, "service": "SC", "spec": "S1A", "insulation": "IP", "fluid": "CON",
     "from": "bl:Condensate return from plant", "to": "TK-501:N1",
     "layout": {"start": [200, 450], "start_dir": "right", "flip": "vertical",
                "pin": {"SP-501": 450, "AIT-501": 670, "T-DUMP": 710, "XV-502": 760, "label": 870},
                "branch": {"AIT-501": "right"}},
     "items": [{"use": "battery_limit"}, {"use": "sample_point", "id": "SP-501"}, tap("AIT-501"),
               {"kind": "tee", "id": "T-DUMP"},
               {"kind": "control_valve", "tag": "XV-502", "type": "ball", "fail": "FO",
                "basis": [{"rule": "CV-02", "reason": "On/off diverting valve; condensate can be dumped through XV-503 while it is maintained"},
                          {"reason": "Fail open keeps condensate going to the deaerator on air failure; quality is then watched on AIT-501"}]}]},
    {"seq": "5102", "size": 4, "service": "SC", "spec": "S1A", "insulation": "IP", "fluid": "CON",
     "from": "tee:T-DUMP", "to": "bl:Contaminated condensate to sewer",
     "layout": {"start_dir": "right", "end": [2560, 545.9], "end_dir": "right", "flip": True, "pin": {"XV-503": 600}},
     "items": [{"kind": "control_valve", "tag": "XV-503", "type": "ball", "fail": "FC",
                "basis": [{"rule": "CV-02", "reason": "On/off dump valve, normally closed"},
                          {"reason": "Fail closed: on air failure condensate is kept, not dumped"}]},
               {"use": "battery_limit"}],
     "basis": [{"rule": "SYS-06", "reason": "Rejected condensate is sampled upstream at SP-501 on line 5101"}]},
    {"seq": "5103", "size": 4, "service": "VT", "spec": "S1A", "fluid": "CON",
     "from": "TK-501:N2", "to": "open:Atmosphere",
     "layout": {"via": [[None, 690]], "end": [1200, 690], "end_dir": "right"},
     "notes": ["Open vent, no valve; discharge above the tank roof away from platforms"]},
    {"seq": "5104", "size": 4, "service": "OD", "spec": "S1A", "fluid": "CON",
     "from": "TK-501:N3", "to": "open:Drain hub",
     "layout": {"via": [[1400, None]], "end": [1400, 1580], "end_dir": "down"},
     "notes": ["Overflow through a loop seal to the drain hub"]},
]
assemblies.append({
    "use": "pump_set", "tags": ["P-501A", "P-501B"], "name": "Condensate pump", "contents": "CON",
    "driver": "motor 11 kW", "size": "40 m3/h @ 40 m", "min_flow_risk": True, "sheet": S1,
    "seal_plan": "API 682 Plan 11", "at": [[1550, 1850], [2050, 1850]],
    "from": "TK-501:N4", "to": "D-502:N2", "suction_nozzle": 4, "discharge_nozzle": 3,
    "suction": {"seq": "5110", "size": 6, "service": "SC", "spec": "S1A", "insulation": "IP",
                "layout": {"via": [[None, 2030], [1680, None]], "pin": {"P-501A-S": 352.3}}},
    "suction_branches": [{"seq": "5110B", "size": 6, "service": "SC", "spec": "S1A", "layout": {"start_dir": "right"}}],
    "discharge": {"seq": "5111", "size": 4, "service": "SC", "spec": "S1A", "insulation": "IP",
                  "layout": {"via": [[None, 1150]], "end": [2560, 1150], "end_dir": "right",
                             "pin": {"P-501A-D": 380, "P-501B-MF": 500, "LV-504-T1": 700, "LV-504": 900, "LV-504-T2": 1100}},
                  "continued": {"start": [200, 680], "start_dir": "right"},
                  "items": [{"use": "orifice_run", "fe": "FE-508"},
                            {"use": "cv_station", "tag": "LV-504", "fail": "FO", "size": 3,
                             "basis": [{"reason": "Fail open: on air failure the receiver keeps feeding the deaerator, which has its own overflow"}]}]},
    "min_flow": {"to": "TK-501:N5", "seq": "5112", "size": 2, "ro": "RO-509",
                 "layout": {"start_dir": "left", "via": [[1330, None]], "pin": {"RO-509": 300}}},
})
instruments += [
    inst("AIT-501", alarms=["H", "HH"], note="Conductivity"), inst("LT-504"),
    inst("LIC-504", "dcs", alarms=["H", "L"], at=[370, 815]), inst("LG-505"), inst("LSLL-506"), inst("TI-507"),
]
loops.append({"id": "L-504", "measurement": "LT-504", "controller": "LIC-504", "final": ["LV-504"]})
interlocks += [
    {"id": "I-501", "at": [1360, 640], "causes": ["AIT-501"], "effects": ["XV-502", "XV-503"],
     "note": "High-high conductivity: close XV-502 and open XV-503 to dump contaminated condensate"},
    {"id": "I-502", "at": [1250, 1760], "causes": ["LSLL-506"], "effects": ["P-501A", "P-501B"],
     "note": "Low-low level in TK-501 stops the condensate pumps"},
]

# ============================================================== P&ID-502 deaerator and feed pumps
equipment.append({
    "tag": "D-502", "kind": "vessel", "symbol": "equipment/deaerator", "name": "Deaerator",
    "contents": "BFW", "design_p_barg": 3.5, "design_t_c": 150, "material": "CS",
    "size": "Tray type, 50 t/h; storage 35 m3 (15 min at MCR); 0.35 barg / 108 C operating; full vacuum",
    "relief": "PSV-517", "sheet": S2, "at": [1250, 1020], "box": [720, 600],
    "nozzles": [
        {"id": "vent", "size": 2},
        {"id": "outlet", "size": 8},
        # heater dome, left wall: condensate return above, makeup below; pressure tap at the top
        {"id": "N9", "side": "left", "pos": 0.02, "service": "instrument", "size": 1, "items": [tap("PT-510")]},
        {"id": "N1", "side": "left", "pos": 0.3, "service": "inlet", "size": 3},
        {"id": "N2", "side": "up", "pos": 0.05, "service": "inlet", "size": 4},
        # storage top: relief, then the two steam supplies coming in from the right
        {"id": "N7", "side": "up", "pos": 0.55, "service": "relief", "size": 4},
        {"id": "N4", "side": "up", "pos": 0.99, "entry_anchor": "tray-steam-entry", "service": "steam", "size": 6},
        # storage right head: chemical, overflow, pump minimum flow return
        {"id": "N5", "side": "right", "pos": 0.5, "service": "chemical", "size": 0.5},
        {"id": "N6", "side": "right", "pos": 0.7, "service": "overflow", "size": 4},
        {"id": "N8", "side": "right", "pos": 0.9, "service": "recycle", "size": 3},
        {"id": "N10", "side": "down", "pos": 0.15, "service": "instrument", "size": 1, "items": [tw("TI-514")]},
        {"id": "N11", "side": "down", "pos": 0.4, "service": "instrument", "size": 2, "items": [tap("LSLL-513")]},
    ],
    "notes": ["Elevated for boiler feed pump NPSH", "Designed for full vacuum: no vacuum breaker"],
})
assemblies += [
    {"use": "vessel_basics", "equipment": "D-502", "vent": False, "drain": {"side": "down", "pos": 0.95}},
    {"use": "level_bridle", "equipment": "D-502", "side": "left", "top": "L1", "bottom": "L2",
     "top_pos": 0.64, "bottom_pos": 0.97, "lt": "LG-512", "lg": "LT-511", "spec": "A3A", "service": "BFW",
     "seq": "5208", "layout": {"start_dir": "left", "end_dir": "right", "via": [[620, None]],
                             "pin": {"LG-512": 180, "LT-511": 280, "label": 620},
                             "branch": {"LT-511": "down", "LG-512": "down"}}},
]
lines += [
    {"seq": "5201", "size": 2, "service": "VT", "spec": "S1A", "fluid": "LPS",
     "from": "D-502:vent", "to": "open:Atmosphere",
     "layout": {"via": [[None, 420]], "end": [900, 420], "end_dir": "left", "pin": {"RO-516": 50, "V-5201": 130, "label": 300}},
     "items": [{"kind": "restriction_orifice", "tag": "RO-516"},
               globe(role="throttle", position="LO", note="Vent throttle, set at commissioning", id="V-5201")],
     "notes": ["Continuous vent: non-condensable gas and a small steam plume"]},
    {"seq": "5202", "size": 6, "service": "LS", "spec": "S1A", "insulation": "IH", "fluid": "LPS",
     "from": "bl:LP steam header", "to": "D-502:N4",
     "layout": {"start": [2560, 470], "start_dir": "left", "pin": {"PV-510-T1": 340, "PV-510-T2": 960, "T-FLS": 1020}},
     "items": [{"use": "battery_limit"},
               {"use": "cv_station", "tag": "PV-510", "fail": "FO", "size": 4, "bypass_layout": {"start_dir": "down", "end_dir": "up", "via": [[None, 545]]},
                "basis": [{"reason": "Fail open: on air failure the deaerator keeps its steam, so it keeps stripping oxygen; PSV-517 covers the full valve flow"}]},
               {"kind": "tee", "id": "T-FLS"}, check("nozzle")]},
    {"seq": "5205", "size": 4, "service": "OD", "spec": "A1A", "insulation": "IP", "fluid": "BFW",
     "from": "D-502:N6", "to": "TK-505:N3",
     "layout": {"end": [2560, None], "end_dir": "right"},
     "continued": {"start": [2560, None], "start_dir": "left"},
     "items": [gate(position="LO")],
     "notes": ["Overflow through a loop seal sized for the deaerator pressure"]},
    {"seq": "5206", "size": 4, "service": "VT", "spec": "S1A", "fluid": "LPS",
     "from": "D-502:N7", "to": "open:Atmosphere",
     "layout": {"end": [1385, 400], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-517", "set_pressure_barg": 3.5, "outlet_size": 6}]},
]
assemblies.append({
    "use": "pump_set", "tags": ["P-502A", "P-502B"], "name": "Boiler feedwater pump", "contents": "BFW",
    "driver": "motor 75 kW", "size": "55 m3/h @ 260 m, multistage", "min_flow_risk": True, "sheet": S2,
    "seal_plan": "API 682 Plan 23", "at": [[1760, 1880], [2200, 1880]],
    "from": "D-502:outlet", "to": "E-503:water-in", "suction_nozzle": 6, "discharge_nozzle": 4,
    "suction": {"seq": "5210", "size": 8, "service": "BFW", "spec": "A1A", "insulation": "IP",
                "layout": {"via": [[None, 2030], [1850, None]], "pin": {"P-502A-S": 593.7}}},
    "suction_branches": [{"seq": "5210B", "size": 8, "service": "BFW", "spec": "A1A", "insulation": "IP",
                          "layout": {"start_dir": "right", "pin": {"label": 110}}}],
    "discharge": {"seq": "5211", "size": 4, "service": "BFW", "spec": "A6A", "insulation": "IP",
                  "sheet_break": "AIT-515",
                  "layout": {"via": [[None, 1500]], "end": [2560, 1500], "end_dir": "right"},
                  "continued": {"start": [200, 1910], "start_dir": "right", "via": [[2090, None]], "pin": {"FV-521-T1": 650, "FV-521": 1000, "FV-521-T2": 1350, "NRV-521": 1520, "SV-521": 1680},
                                "branch": {"FT-521": "down"}},
                  "items": [{"use": "sample_point", "id": "SP-502"}, tap("AIT-515"),
                            {"use": "orifice_run", "fe": "FE-521"},
                            {"use": "cv_station", "tag": "FV-521", "fail": "FO", "size": 3,
                             "basis": [{"reason": "Fail open: on air failure the drum keeps its water; the burner management trips the fuel on high steam pressure or low water, never the feed"}]},
                            check("swing", id="NRV-521"), gate(note="Feedwater stop valve", id="SV-521")]},
    "min_flow": {"to": "D-502:N8", "seq": "5212", "size": 3, "ro": "RO-518"},
})
instruments += [
    inst("PT-510"), inst("PIC-510", "dcs", alarms=["H", "L"], at=[800, 560]), inst("LT-511"),
    inst("LIC-511", "dcs", alarms=["H", "L"], at=[380, 560]), inst("LG-512"), inst("LSLL-513"), inst("TI-514"),
    inst("AIT-515", alarms=["H"], note="Dissolved oxygen"),
]
loops += [
    {"id": "P-510", "measurement": "PT-510", "controller": "PIC-510", "final": ["PV-510"]},
    {"id": "L-511", "measurement": "LT-511", "controller": "LIC-511", "final": ["LV-511"]},
]
interlocks.append({"id": "I-503", "at": [1950, 1700], "causes": ["LSLL-513"], "effects": ["P-502A", "P-502B"],
                   "note": "Low-low level in D-502 stops the boiler feedwater pumps"})

# ============================================================== P&ID-503 boiler steam and water
equipment.append({
    "tag": "B-503", "kind": "boiler", "name": "Package boiler",
    "contents": "BW", "design_p_barg": 20.7, "design_t_c": 220, "material": "CS",
    "size": "D-type water tube, 45 t/h MCR, 17 barg saturated, natural gas, 31 MW fired",
    "relief": "PSV-529A", "sheet": S3, "at": [1230, 1450],
    "box": [800, 680],
    "nozzles": [
        {"id": "air-in", "size": 40, "name": "combustion air"}, {"id": "fuel-in", "size": 4, "name": "main burner gas"},
        {"id": "pilot-in", "size": 1, "name": "pilot (igniter) gas"},
        {"id": "flue-out", "size": 48},
        {"id": "N4", "side": "up", "pos": 0.12, "service": "vent", "size": 1},
        {"id": "N2", "side": "up", "pos": 0.24, "service": "relief", "size": 4},
        {"id": "N3", "side": "up", "pos": 0.46, "service": "relief", "size": 4},
        {"id": "N1", "side": "up", "pos": 0.66, "service": "steam", "size": 10},
        {"id": "N6", "side": "up", "pos": 0.77, "service": "chemical", "size": 0.5},
        {"id": "N7", "side": "up", "pos": 0.88, "service": "blowdown", "size": 1},
        {"id": "N5", "side": "up", "pos": 0.99, "service": "feedwater", "size": 4},
        {"id": "N8", "side": "down", "pos": 0.82, "service": "blowdown", "size": 1.5},
        {"id": "L1", "side": "up", "pos": 0.03, "service": "instrument", "size": 1},
        {"id": "L2", "side": "left", "pos": 0.1736, "service": "instrument", "size": 1},
        {"id": "N13", "side": "right", "pos": 0.06, "service": "instrument", "size": 1, "items": [tap("LSLL-525")]},
        {"id": "N11", "side": "left", "pos": 0.38, "service": "instrument", "size": 1, "items": [tap("BSL-533", root=None)]},
    ],
    "basis": [{"rule": "TR-01", "reason": "Gauge glass LG-523 is on the water column V-503"},
              {"rule": "SYS-01", "reason": "Steam drum pressure is the steam header pressure, held by the firing rate master PIC-532"}],
    "notes": ["One gauge glass on water column V-503 (ASME I below 400 psig); primary low-water cutoff LSLL-526 on the column, auxiliary probe-type cutoff LSLL-525 on the drum (ASME CSD-1)"],
})
equipment.append({
    "tag": "E-503", "kind": "exchanger", "symbol": "equipment/economizer", "name": "Economizer",
    "contents": "BFW", "design_p_barg": 30, "design_t_c": 200, "design_p2_barg": 0.05,
    "material": "CS, finned tubes", "size": "2.1 MW, feedwater 105 to 150 C, flue gas 300 to 150 C",
    "relief": "PSV-530", "sheet": S3, "at": [2420, 1150], "box": [180, 340],
    "nozzles": [{"id": "water-in", "size": 4}, {"id": "water-out", "size": 4},
                {"id": "gas-in", "size": 48, "fluid": "FLUE"}, {"id": "gas-out", "size": 48, "fluid": "FLUE"}],
    "basis": [{"rule": "TR-07", "reason": "The flue gas side is open to atmosphere through ST-504; a tube leak cannot pressurise it"}],
})
assemblies += [
    {"use": "vessel_basics", "equipment": "B-503", "vent": False, "drain": {"side": "down", "pos": 0.6}},
    {"use": "vessel_basics", "equipment": "E-503", "vent": {"side": "up", "pos": 0.1}, "drain": {"side": "down", "pos": 0.9}},
]

def water_column(tag, x, side, taps, seqs, lo, hi, extra=()):
    """A drum water column: a small standpipe between the drum steam and water spaces carrying the gauge
    glass and low-water cutoffs, with its own drain (blown down each shift) and vent."""
    face = "right" if side == "left" else "left"
    equipment.append({
        "tag": tag, "kind": "other", "symbol": "equipment/vessel-vertical", "name": "Water column",
        "contents": "BW", "design_p_barg": 20.7, "design_t_c": 220, "material": "CS", "size": "100 mm dia",
        "relief": "via B-503", "sheet": S3, "at": [x, 1195], "box": [215, 370],
        "nozzles": [{"id": "N1", "side": face, "pos": 0.0, "service": "inlet", "size": 1},
                    {"id": "N2", "side": face, "pos": 1.0, "service": "inlet", "size": 1}]
                   + [{"id": f"N{3 + k}", "side": sd, "pos": p, "service": "instrument", "size": 1,
                       "items": [tap(t)]} for k, (t, sd, p) in enumerate(taps)]
                   + [{"id": "top", "service": "vent", "size": 0.75,
                       "items": [gate(type="globe", role="vent", end="plug")]},
                      {"id": "bottom", "service": "drain", "size": 0.75,
                       "items": [gate(type="globe", role="drain", end="open", note="Column blowdown to the drain hub")]}],
        "basis": [{"rule": "SYS-07", "reason": "Water column: an instrument standpipe on the steam drum, part of the drum system"}],
    })
    # The two connections only equalise the column with the drum: no flow arrows. The upper one is from
    # the drum steam space, the lower one from the water space. ASME I: valves on water column
    # connections are locked open.
    lock = {"position": "LO", "basis": [{"reason": "ASME I: water column isolation valves are locked open"}]}
    lines.append({"seq": seqs[0], "size": 1, "service": "MS", "spec": "A3A", "insulation": "IP", "fluid": "MPS",
                  "from": f"B-503:{hi}", "to": f"{tag}:N1", "items": [gate(id=f"{tag}-V1", **lock), *extra[:1]],
                  "flow_arrow": False, "notes": ["Water column steam-side connection"],
                  "layout": {"pin": {f"{tag}-V1": 413.2, "LT-520": 468.2, "label": 243.2},
                             "branch": {"LT-520": "down"}}})
    lines.append({"seq": seqs[1], "size": 1, "service": "BFW", "spec": "A3A", "insulation": "IP", "fluid": "BW",
                  "from": f"B-503:{lo}", "to": f"{tag}:N2", "items": [gate(id=f"{tag}-V2", **lock), *extra[1:]],
                  "flow_arrow": False, "notes": ["Water column water-side connection"],
                  "layout": {"pin": {f"{tag}-V2": 242.36, "LT-520": 297.36, "label": 132.36},
                             "branch": {"LT-520": "up"}}})


water_column("V-503", 380, "left", [("LG-523", "left", 0.1), ("LSLL-526", "left", 0.9)], ("5308", "5311"), "L2", "L1",
             [tap("LT-520"), {**tap("LT-520"), "second_tap": True}])
lines += [
    {"seq": "5301", "size": 10, "service": "MS", "spec": "S3A", "insulation": "IH", "fluid": "MPS",
     "from": "B-503:N1", "to": "bl:MP steam header",
     "layout": {"via": [[None, 580]], "end": [2560, 580], "end_dir": "right", "pin": {"PSHH-528": 790, "FE-522": 940, "PT-532": 1310, "SP-503": 1400, "T-AMN": 1520},
                "branch": {"SP-503": "up"}},
     "items": [tap("PSHH-528"), {"use": "orifice_run", "fe": "FE-522"},
               check("stop-check", note="Non-return valve"),
               {"kind": "valve", "type": "gate", "role": "drain", "end": "open", "note": "Free-blow drain"},
               gate(note="Main steam stop valve"),
               tap("PT-532"), {"use": "sample_point", "id": "SP-503"}, {"kind": "tee", "id": "T-AMN"},
               {"use": "battery_limit"}]},
    {"seq": "5302", "size": 4, "service": "BFW", "spec": "A6A", "insulation": "IP", "fluid": "BFW",
     "from": "E-503:water-out", "to": "B-503:N5",
     "layout": {"via": [[2190, None], [None, 960]], "pin": {"T-ECO": 960, "TI-534": 1080, "label": 640}},
     "items": [{"kind": "tee", "id": "T-ECO"}, tw("TI-534"), gate(note="Feedwater stop valve at the drum"),
               check("swing")]},
    {"seq": "5303", "size": 2, "service": "BFW", "spec": "A6A", "fluid": "BFW",
     "from": "tee:T-ECO", "to": "open:Safe location",
     "layout": {"start_dir": "up", "end": [1745, 700], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-530", "set_pressure_barg": 30, "inlet_block": False}]},
    {"seq": "5304", "size": 4, "service": "VT", "spec": "S3A", "fluid": "MPS",
     "from": "B-503:N2", "to": "open:Atmosphere",
     "layout": {"end": [None, 440], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-529A", "set_pressure_barg": 20.7, "outlet_size": 6, "inlet_block": False}]},
    {"seq": "5305", "size": 4, "service": "VT", "spec": "S3A", "fluid": "MPS",
     "from": "B-503:N3", "to": "open:Atmosphere",
     "layout": {"end": [None, 400], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-529B", "set_pressure_barg": 21.3, "outlet_size": 6, "inlet_block": False}]},
    {"seq": "5306", "size": 1, "service": "VT", "spec": "S3A", "fluid": "MPS",
     "from": "B-503:N4", "to": "open:Atmosphere",
     "layout": {"end": [None, 560], "end_dir": "up", "pin": {"DV-1": 230, "DV-2": 400}},
     "items": [gate(type="globe", position="LC", id="DV-1"), gate(type="globe", position="LC", id="DV-2")],
     "notes": ["Drum vent, open during start-up until steam blows"]},
    {"seq": "5307", "size": 1, "service": "BD", "spec": "A3A", "insulation": "IP", "fluid": "BW",
     "from": "B-503:N7", "to": "V-505:N1",
     "layout": {"via": [[None, 650]], "end": [2560, 650], "end_dir": "right", "flip": True,
                "branch": {"AIT-531": "down"}, "pin": {"label": 640}},
     "continued": {"start": [200, None], "start_dir": "right"},
     "items": [gate(type="globe"), {"use": "sample_point", "id": "SP-504"}, tap("AIT-531"),
               {"kind": "control_valve", "tag": "AV-531", "type": "globe", "fail": "FC",
                "basis": [{"rule": "CV-02", "reason": "Continuous blowdown valve; the manual globe upstream isolates it and sets the minimum blowdown"},
                          {"reason": "Fail closed: on air failure blowdown stops; boiler water quality drifts slowly and is sampled at SP-504"}]},
               check("lift")],
     "notes": ["Continuous blowdown from an internal collector pipe below the low water level"]},
    {"seq": "5310", "size": 1.5, "service": "BD", "spec": "A6A", "insulation": "IP", "fluid": "BW",
     "from": "B-503:N8", "to": "TK-505:N2",
     "layout": {"via": [[None, 1845]], "end": [2560, 1845], "end_dir": "right"},
     "continued": {"start": [2560, None], "start_dir": "left"},
     "items": [{"kind": "valve", "type": "plug", "note": "Quick-opening blowdown valve"},
               {"kind": "valve", "type": "globe", "note": "Slow-opening blowdown valve, opened last"}],
     "notes": ["Intermittent bottom blowdown: two valves in series per ASME I"]},
]
instruments += [
    inst("LT-520", note="Drum level, differential pressure: steam leg on line 5308, water leg on line 5311"), inst("LIC-520", "dcs", alarms=["H", "L"], at=[640, 975]),
    inst("FT-521"), inst("FIC-521", "dcs", at=[2250, 1700]), inst("FT-522"), inst("FY-522", "dcs", note="Steam flow feedforward", at=[1760, 400]),
    inst("LG-523"), inst("LSLL-525", "sis", sis=True, note="Auxiliary low-water cutoff, probe type"), inst("LSLL-526", "sis", sis=True),
    inst("PSHH-528", "sis", sis=True, note="High steam pressure limit"), inst("AIT-531", note="Boiler water conductivity"),
    inst("AIC-531", "dcs", alarms=["H"], at=[2060, 770]), inst("PT-532"), inst("PIC-532", "dcs", alarms=["H", "L"], at=[1900, 400]),
    inst("BSL-533", "sis", sis=True, note="Flame scanner"), inst("TI-534"),
]
loops += [
    {"id": "L-520", "kind": "cascade", "measurement": "LT-520", "controller": "LIC-520", "final": ["FIC-521"],
     "note": "Three-element drum level: level resets feedwater flow, steam flow FY-522 feeds forward"},
    {"id": "F-521", "kind": "cascade", "measurement": "FT-521", "controller": "FIC-521", "final": ["FV-521"],
     "master": "L-520"},
    {"id": "F-522", "kind": "feedforward", "measurement": "FT-522", "controller": "FY-522", "final": ["FIC-521"]},
    {"id": "A-531", "measurement": "AIT-531", "controller": "AIC-531", "final": ["AV-531"]},
    {"id": "P-532", "kind": "cascade", "measurement": "PT-532", "controller": "PIC-532",
     "final": ["PY-532"], "offpage": {"PIC-532": [2130, 400], "PY-532": [1580, 900]},
     "note": "Steam pressure master: its output goes to the boiler master PY-532 (loop Y-532)"},
]

# ============================================================== P&ID-504 combustion
equipment += [
    {"tag": "K-504", "kind": "blower", "name": "Forced draft fan", "contents": "AIR",
     "driver": "motor 110 kW, constant speed",
     "basis": [{"reason": "Air flow is trimmed by the discharge damper FV-540, the usual arrangement on a package "
                          "boiler; a variable speed drive saves fan power and can replace the damper as the final "
                          "element if the vendor offers it"}], "size": "13 Nm3/s @ 6 kPa", "relief": "none: fan cannot exceed the duct design pressure",
     "sheet": S4, "at": [700, 1600], "box": [260, 280], "nozzles": [{"id": "inlet", "size": 40}, {"id": "discharge", "size": 40}]},
    {"tag": "ST-504", "kind": "stack", "name": "Stack", "contents": "FLUE",
     "size": "1.4 m dia x 25 m", "relief": "none: open to atmosphere", "sheet": S4, "at": [2300, 1700],
     "box": [150, 600],
     "nozzles": [{"id": "inlet", "size": 48},
                 {"id": "N1", "side": "right", "pos": 0.55, "service": "instrument", "size": 2, "items": [tap("AIT-541", root="gate")]},
                 {"id": "N2", "side": "right", "pos": 0.7, "service": "instrument", "size": 1, "items": [tw("TI-551")]},
                 {"id": "N3", "side": "right", "pos": 0.4, "service": "sample", "size": 4},
                 {"id": "N4", "side": "down", "pos": 0.5, "service": "drain", "size": 1}],
     "notes": ["Emissions test ports at N3 per the air permit"]},
]
lines += [
    {"seq": "5401", "size": 40, "service": "CA", "spec": "D1A", "fluid": "AIR",
     "from": "open:Atmosphere", "to": "K-504:inlet",
     "layout": {"start": [250, None], "start_dir": "right"},
     "notes": ["Inlet screen and silencer at the fan inlet"]},
    {"seq": "5402", "size": 40, "service": "CA", "spec": "D1A", "fluid": "AIR",
     "from": "K-504:discharge", "to": "B-503:air-in",
     "layout": {"via": [[None, 1300]], "end": [2560, 1300], "end_dir": "right",
                "pin": {"FE-540": 410, "FSLL-550": 940, "FT-540": 1460, "FV-540": 1820}},
     "continued": {"start": [200, None], "start_dir": "right"},
     "items": [{"kind": "flow_element", "tag": "FE-540", "type": "venturi"}, tap("FSLL-550", root=None),
               tap("FT-540", root=None),
               {"kind": "control_valve", "tag": "FV-540", "type": "butterfly", "fail": "FO",
                "note": "Discharge damper, the air flow final element", "basis": [
                    {"rule": "CV-02", "reason": "Combustion air damper; no isolation on an air duct"},
                    {"reason": "Fail open: on air failure the burner never goes fuel-rich"}]}],
     "sheet_break": "FV-540"},
    {"seq": "5403", "size": 4, "service": "FG", "spec": "A1A", "fluid": "NG",
     "from": "bl:Natural gas supply", "to": "B-503:fuel-in", "sheet": S4,
     "notes": ["Main gas train per NFPA 85: safety shutoff valves XV-547A/B, each with a proof-of-closure switch, "
               "and the automatic vent valve XV-547C between them (double block and vent). FV-542 is the only "
               "control valve"],
     "layout": {"start": [200, 700], "start_dir": "right", "end": [2560, 700], "end_dir": "right",
                "flip": "horizontal",
                "pin": {"PCV-543": 600, "T-PSV": 720, "T-PIL": 840, "PSLL-545": 1000, "PSHH-546": 1120, "XV-547A": 1380,
                        "T-VNT": 1560, "XV-547B": 1780, "FE-542": 1950, "FV-542": 2200}},
     "continued": {"start": [200, None], "start_dir": "right"},
     "sheet_break": "FV-542",
     "items": [{"use": "battery_limit"}, {"kind": "strainer", "type": "y"},
               {"kind": "valve", "type": "regulator", "tag": "PCV-543"},
               {"kind": "tee", "id": "T-PSV"}, {"kind": "tee", "id": "T-PIL"},
               tap("PSLL-545"), tap("PSHH-546"),
               {"kind": "control_valve", "tag": "XV-547A", "type": "ball", "fail": "FC", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Safety shutoff valve (NFPA 85): no bypass"}]},
               {"kind": "tee", "id": "T-VNT"},
               {"kind": "control_valve", "tag": "XV-547B", "type": "ball", "fail": "FC", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Safety shutoff valve (NFPA 85): no bypass"},
                          {"rule": "CV-03", "reason": "Vent valve XV-547C between the two shutoff valves is the bleed"}]},
               {"use": "orifice_run", "fe": "FE-542"},
               {"kind": "control_valve", "tag": "FV-542", "fail": "FC",
                "basis": [{"rule": "CV-02", "reason": "Fuel control valve inside the burner management boundary: isolated by the safety shutoff valves, no bypass allowed"},
                          {"reason": "Fail closed: no fuel without air and control"}]}]},
    {"seq": "5404", "size": 1, "service": "FG", "spec": "A1A", "fluid": "NG",
     "from": "tee:T-PSV", "to": "open:Safe location",
     "layout": {"start_dir": "up", "end": [970, 400], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-544", "set_pressure_barg": 1.0, "inlet_block": False}],
     "basis": [{"rule": "REL-03", "reason": "Gas regulator relief vents outdoors to a safe location per NFPA 54; the release is small and lighter than air"}]},
    {"seq": "5405", "size": 1, "service": "VT", "spec": "A1A", "fluid": "NG",
     "from": "tee:T-VNT", "to": "open:Safe location",
     "layout": {"start_dir": "up", "end": [1760, 400], "end_dir": "up", "pin": {"label": 230}},
     "items": [{"kind": "control_valve", "tag": "XV-547C", "type": "ball", "fail": "FO", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Vent valve of the double block and vent (NFPA 85)"}]}]},
    {"seq": "5406", "size": 1, "service": "FG", "spec": "A1A", "fluid": "NG",
     "from": "tee:T-PIL", "to": "B-503:pilot-in",
     "notes": ["Pilot (igniter) gas train per NFPA 85: regulator PCV-548, safety shutoff valves XV-549A/B and the "
               "automatic vent valve XV-549C between them"],
     "layout": {"start_dir": "down", "via": [[None, 1000]], "end": [2560, 1000], "end_dir": "right",
                "pin": {"PCV-548": 370, "label": 520, "XV-549A": 1000, "T-PVN": 1090, "XV-549B": 1340}},
     "continued": {"start": [200, 1720], "start_dir": "right", "via": [[760, None]]},
     "sheet_break": "XV-549B",
     "items": [{"kind": "valve", "type": "regulator", "tag": "PCV-548"},
               {"kind": "control_valve", "tag": "XV-549A", "type": "ball", "fail": "FC", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Pilot safety shutoff valve (NFPA 85)"}]},
               {"kind": "tee", "id": "T-PVN"},
               {"kind": "control_valve", "tag": "XV-549B", "type": "ball", "fail": "FC", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Pilot safety shutoff valve (NFPA 85)"},
                          {"rule": "CV-03", "reason": "Vent valve XV-549C between the two shutoff valves is the bleed"}]}]},
    {"seq": "5407", "size": 0.75, "service": "VT", "spec": "A1A", "fluid": "NG",
     "from": "tee:T-PVN", "to": "open:Safe location",
     "layout": {"start_dir": "down", "end": [1830, 1260], "end_dir": "down", "flip": True, "pin": {"XV-549C": 45, "label": 175}},
     "items": [{"kind": "control_valve", "tag": "XV-549C", "type": "ball", "fail": "FO", "sis": True,
                "basis": [{"rule": "CV-02", "reason": "Pilot vent valve (NFPA 85)"}]}]},
    {"seq": "5408", "size": 48, "service": "FLG", "spec": "D1A", "fluid": "FLUE",
     "from": "B-503:flue-out", "to": "E-503:gas-in",
     "layout": {"pin": {"label": 120}}},
    {"seq": "5409", "size": 48, "service": "FLG", "spec": "D1A", "fluid": "FLUE",
     "from": "E-503:gas-out", "to": "ST-504:inlet",
     "layout": {"via": [[None, 760]], "end": [2560, 760], "end_dir": "right"},
     "continued": {"start": [200, None], "start_dir": "right"},
     "items": [tw("TI-535")]},
]
instruments += [
    inst("FT-540"), inst("FIC-540", "dcs", alarms=["L"], at=[2273, 1222]), inst("AIT-541", alarms=["L", "H"], note="Flue gas oxygen"),
    inst("AIC-541", "dcs", at=[2478, 1597]), inst("FT-542"), inst("FIC-542", "dcs", at=[2480, 900]),
    inst("PY-532", "dcs", at=[1700, 900], sheet=S4, note="Boiler master: firing rate demand with auto/manual station"),
    inst("FY-542", "dcs", function="<", at=[2000, 900],
         note="Fuel low select: the lower of the firing demand and the measured air flow divided by the air/fuel ratio"),
    inst("FY-540", "dcs", function=">", at=[2273, 1110],
         note="Air high select: the higher of the firing demand and the measured fuel flow, times the air/fuel ratio "
              "trimmed by AIC-541"),
    inst("ZSC-547A", "sis", sis=True, at=[1580, 610], sheet=S4, mounted_on="XV-547A",
         note="Proof of closure: XV-547A proven closed is a light-off permissive"),
    inst("ZSC-547B", "sis", sis=True, at=[1980, 610], sheet=S4, mounted_on="XV-547B",
         note="Proof of closure: XV-547B proven closed is a light-off permissive"),
    inst("PSLL-545", "sis", sis=True), inst("PSHH-546", "sis", sis=True), inst("FSLL-550", "sis", sis=True),
    inst("TI-551", alarms=["H"]), inst("TI-535"),
]
loops += [
    # Fully metered, cross-limited combustion control (NFPA 85 Annex; lead-lag): air leads fuel on a rise and
    # fuel leads air on a fall, so the burner never runs fuel-rich, even while the loops move. The order sets
    # which side of each controller a signal takes: every input arrives on its own side.
    {"id": "F-540", "kind": "cascade", "measurement": "FT-540", "controller": "FIC-540", "final": ["FV-540"],
     "master": "Y-540"},
    {"id": "Y-540", "kind": "selector", "measurement": "FT-542", "controller": "FY-540", "final": ["FIC-540"], "master": "Y-532",
     "note": "Air cross-limit: air flow setpoint = max(firing demand, fuel flow) x ratio"},
    {"id": "Y-542", "kind": "selector", "measurement": "FT-540", "controller": "FY-542", "final": ["FIC-542"], "master": "Y-532",
     "note": "Fuel cross-limit: fuel flow setpoint = min(firing demand, air flow / ratio)"},
    {"id": "Y-532", "kind": "cascade", "measurement": "PIC-532", "controller": "PY-532",
     "final": ["FY-542", "FY-540"], "master": "P-532",
     "note": "Boiler master: the firing rate demand, with its auto/manual station, sent in parallel to the fuel "
             "and the air loops through the cross-limiting selectors FY-542 and FY-540"},
    {"id": "F-542", "kind": "cascade", "measurement": "FT-542", "controller": "FIC-542", "final": ["FV-542"],
     "master": "Y-542"},
    {"id": "A-541", "kind": "ratio", "measurement": "AIT-541", "controller": "AIC-541", "final": ["FY-540"],
     "note": "Oxygen trim adjusts the air/fuel ratio in FY-540 within a clamped band (typically +/-10 to 15%); "
             "its setpoint follows load. It never sets the air flow on its own"},
]
interlocks.append({
    "id": "I-504", "sheet": S4, "sis": True, "at": [1480, 850],
    "offpage": {"BSL-533": [640, 1440], "LSLL-526": [240, 1410], "LSLL-525": [1950, 1238], "PSHH-528": [1632, 476],
                "LSLL-526>I-504:from": [1300, 420], "LSLL-525>I-504:from": [1300, 500],
                "PSHH-528>I-504:from": [1560, 420], "BSL-533>I-504:from": [1560, 500]},
    "causes": ["LSLL-525", "LSLL-526", "PSHH-528", "BSL-533", "PSLL-545", "PSHH-546", "FSLL-550", "ZSC-547A", "ZSC-547B"],
    "effects": ["XV-547A", "XV-547B", "XV-547C", "XV-549A", "XV-549B", "XV-549C"],
    "note": "Burner management system: the master fuel trip closes the safety shutoff valves and opens the vents; "
            "XV-547A/B proven closed (ZSC-547A/B) is a permissive for purge and light-off"})

# ============================================================== P&ID-505 blowdown
equipment += [
    {"tag": "V-505", "kind": "vessel", "symbol": "equipment/vessel-vertical", "name": "Continuous blowdown flash tank",
     "contents": "BD", "design_p_barg": 3.5, "design_t_c": 150, "material": "CS", "size": "0.6 m dia x 1.8 m",
     "relief": "PSV-562", "sheet": S5, "at": [550, 1040], "box": [380, 680],
     "nozzles": [{"id": "N1", "side": "left", "pos": 0.15, "service": "inlet", "size": 1},
                 {"id": "top", "size": 3}, {"id": "bottom", "size": 1},
                 {"id": "N2", "side": "up", "pos": 1.0, "service": "relief", "size": 1.5}],
     "basis": [{"rule": "SYS-01", "reason": "Flash tank pressure floats on the deaerator through the flash steam line; PIC-510 holds it"}]},
    {"tag": "E-505", "kind": "exchanger", "name": "Blowdown heat exchanger", "contents": "BD",
     "design_p_barg": 10, "design_p2_barg": 10, "design_t_c": 150, "material": "SS316 tubes",
     "size": "150 kW, blowdown 108 to 35 C", "relief": "PSV-567", "sheet": S5,
     "at": [1250, 1510], "box": [320, 250],
     "nozzles": [{"id": "tube-in", "size": 1}, {"id": "tube-out", "size": 1},
                 {"id": "shell-in", "size": 3, "fluid": "DMW"}, {"id": "shell-out", "size": 3, "fluid": "DMW"}]},
    {"tag": "TK-505", "kind": "tank", "symbol": "equipment/vessel-vertical", "name": "Blowdown tank",
     "contents": "BD", "design_p_barg": 1, "design_t_c": 200, "material": "CS",
     "size": "1.5 m dia x 2.5 m, ASME, vented", "relief": "none: open vent at the top, sized for the bottom blowdown flash",
     "sheet": S5, "at": [1800, 1400], "box": [260, 440],
     "nozzles": [{"id": "top", "size": 8}, {"id": "bottom", "size": 4},
                 {"id": "N1", "side": "left", "pos": 0.85, "service": "inlet", "size": 1},
                 {"id": "N2", "side": "right", "pos": 0.0, "service": "inlet", "size": 1.5},
                 {"id": "N3", "side": "right", "pos": 0.5, "service": "inlet", "size": 4},
                 {"id": "N4", "side": "right", "pos": 1.0, "service": "inlet", "size": 2}],
     "basis": [{"rule": "VD-01", "reason": "Atmospheric tank with an open vent; no valve may block it"}, {"rule": "SYS-01", "reason": "Level is fixed by the internal outlet seal; the tank is not a controlled inventory"},
               {"rule": "TR-01", "reason": "Level is fixed by the outlet seal; no level instrument needed"},
               {"rule": "TR-15", "reason": "Pressure-rated blowdown tank with an open vent; it cannot overfill past its outlet seal"}]},
]
assemblies += [
    {"use": "vessel_basics", "equipment": "V-505", "vent": {"pos": 0.0}, "drain": {"pos": 0.1}},
    {"use": "vessel_basics", "equipment": "E-505", "drain": {"pos": 0.35}},
    {"use": "vessel_basics", "equipment": "TK-505", "vent": False, "drain": {"pos": 0.1}},
    {"use": "level_bridle", "equipment": "V-505", "side": "right", "top": "L1", "bottom": "L2",
     "top_pos": 0.08, "bottom_pos": 0.95, "lt": "LT-560", "lg": "LG-561", "spec": "A1A", "service": "BD",
     "seq": "5508", "layout": {"start_dir": "right", "end_dir": "left", "via": [[940, None]],
                                "branch": {"LG-561": "right", "LT-560": "right"},
                                "pin": {"LT-560": 370, "LG-561": 480, "label": 200}}},
]
lines += [
    {"seq": "5501", "size": 3, "service": "LS", "spec": "S1A", "insulation": "IH", "fluid": "LPS",
     "from": "V-505:top", "to": "tee:T-FLS",
     "layout": {"via": [[None, 450]], "end": [200, 450], "end_dir": "left"},
     "continued": {"start": [2560, 650], "start_dir": "left"},
     "items": [gate(), check("swing")],
     "notes": ["Flash steam to the deaerator"]},
    {"seq": "5502", "size": 1, "service": "BD", "spec": "A1A", "insulation": "IP", "fluid": "BD",
     "from": "V-505:bottom", "to": "E-505:tube-in",
     "layout": {"pin": {"V-5502": 90, "LV-560-T1": 330, "label": 240}},
     "items": [gate(id="V-5502"), {"use": "cv_station", "tag": "LV-560", "fail": "FC", "size": 1,
                        "bypass_layout": {"start_dir": "down", "end_dir": "up", "via": [[None, 1560]], "pin": {"label": 150}},
                        "basis": [{"reason": "Fail closed keeps the flash tank seal; the level then rises to the high alarm and PSV-562"}]}]},
    {"seq": "5503", "size": 1, "service": "BD", "spec": "A1A", "fluid": "BD",
     "from": "E-505:tube-out", "to": "TK-505:N1",
     "layout": {"via": [[1050, None], [None, 1780], [1600, None]], "end_dir": "right"},
     "items": [tw("TI-565")]},
    {"seq": "5504", "size": 1.5, "service": "VT", "spec": "A1A", "fluid": "LPS",
     "from": "V-505:N2", "to": "open:Atmosphere",
     "layout": {"end": [790, 520], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-562", "set_pressure_barg": 3.5, "outlet_size": 2}]},
    {"seq": "5505", "size": 3, "service": "DW", "spec": "W1A", "fluid": "DMW",
     "from": "bl:Softened makeup water", "to": "E-505:shell-in",
     # the magnetic meter is its transmitter's primary element: FT-566 sits right beside FE-566
     "layout": {"start": [2560, 450], "start_dir": "left", "end_dir": "down", "pin": {"FE-566": 1600, "FT-566": 1670}},
     "items": [{"use": "battery_limit"}, {"use": "orifice_run", "fe": "FE-566", "type": "magnetic"}]},
    {"seq": "5506", "size": 3, "service": "DW", "spec": "W1A", "insulation": "IP", "fluid": "DMW",
     "from": "E-505:shell-out", "to": "D-502:N1",
     "layout": {"via": [[None, 1710], [1500, None], [None, 760]], "end": [2560, 760], "end_dir": "right",
                "pin": {"T-TSV": 1875}},
     "continued": {"start": [200, None], "start_dir": "right"},
     "sheet_break": "T-TSV",
     "items": [{"kind": "tee", "id": "T-TSV"},
               {"use": "cv_station", "tag": "LV-511", "fail": "FC", "size": 2, "bypass_layout": {"start_dir": "down", "end_dir": "up", "via": [[None, 985]]},
                "basis": [{"reason": "Fail closed: on air failure the deaerator is not flooded with cold water; the low level alarm and trip protect the pumps"}]},
               check("lift")]},
    {"seq": "5507", "size": 1, "service": "DW", "spec": "W1A", "fluid": "DMW",
     "from": "tee:T-TSV", "to": "open:Drain hub",
     "layout": {"start_dir": "up", "end": [2230, 540], "end_dir": "up"},
     "items": [{"use": "psv_station", "tag": "PSV-567", "set_pressure_barg": 10}],
     "notes": ["Thermal relief: makeup side blocked in while blowdown flows"]},
    {"seq": "5509", "size": 8, "service": "VT", "spec": "A1A", "fluid": "BD",
     "from": "TK-505:top", "to": "open:Atmosphere",
     "layout": {"end": [None, 920], "end_dir": "up"},
     "notes": ["Open vent with no valve, terminating above the roof"]},
    {"seq": "5510", "size": 4, "service": "OD", "spec": "A1A", "fluid": "BD",
     "from": "TK-505:bottom", "to": "bl:Plant sewer",
     "layout": {"via": [[None, 1950]], "end": [2560, 1950], "end_dir": "right", "pin": {"TT-564": 612, "SP-505": 790}},
     "items": [tw("TT-564"), {"use": "sample_point", "id": "SP-505"}, {"use": "battery_limit"}],
     "notes": ["Discharge below 60 C to the sewer"]},
    {"seq": "5511", "size": 2, "service": "CWS", "spec": "W1A", "fluid": "CW",
     "from": "utility:Cooling water supply", "to": "TK-505:N4",
     "layout": {"start": [2560, None], "start_dir": "left", "pin": {"TV-564-T1": 110, "TV-564": 330, "TV-564-T2": 540}},
     "items": [gate(), {"use": "cv_station", "tag": "TV-564", "fail": "FO",
                        "bypass_layout": {"start_dir": "down", "end_dir": "up", "via": [[None, 1650]]},
                        "basis": [{"reason": "Fail open: quench water keeps the sewer discharge cool"}]},
               check("lift")]},
]
instruments += [
    inst("LT-560"), inst("LIC-560", "dcs", alarms=["H", "L"], at=[1020, 1200]), inst("LG-561"),
    inst("TT-564"), inst("TIC-564", "dcs", alarms=["H"], at=[2050, 1760]), inst("TI-565"),
]
loops += [
    {"id": "L-560", "measurement": "LT-560", "controller": "LIC-560", "final": ["LV-560"]},
    {"id": "T-564", "measurement": "TT-564", "controller": "TIC-564", "final": ["TV-564"]},
]

# ============================================================== P&ID-506 chemical injection
# One skid per sheet: day tank on the right, the two metering pumps to its left, the discharge leaving by the
# left edge. Each pump's relief returns to its own tank nozzle (PMP-04, LIN-02).
CHEM = [
    (S6, "TK-506", "P-506", "Oxygen scavenger", "SULF", "LT-570", "LG-571", "PSV-576", "D-502:N5", "5601", 1094),
    (S7, "TK-507", "P-507", "Phosphate", "PHOS", "LT-572", "LG-573", "PSV-577", "B-503:N6", "5602", None),
    (S8, "TK-508", "P-508", "Neutralising amine", "AMN", "LT-574", "LG-575", "PSV-578", "tee:T-AMN", "5603", None),
]
TX, TY = 1850, 1000            # day tank
PA, PB, PY = 1350, 950, 1500   # pump A (next to the tank), pump B (the discharge header's own pump)
SUC_Y, DIS_Y = 1990, 1040      # suction header below the pumps; discharge to the left edge
for sh, tk, p, name, fl, lt, lg, psv, dest, seq, cx in CHEM:
    n = int(seq[2:])
    equipment.append({
        "tag": tk, "kind": "tank", "name": f"{name} day tank", "contents": fl, "design_p_barg": 0,
        "design_t_c": 50, "material": "HDPE" if fl != "AMN" else "SS316", "size": "1 m3",
        "relief": "none: open vent to atmosphere", "sheet": sh, "at": [TX, TY], "box": [260, 330],
        "nozzles": [{"id": "top", "size": 2}, {"id": "bottom", "size": 1},
                    {"id": "N1", "side": "up", "pos": 0.15, "service": "vent", "size": 2},
                    {"id": "N2", "side": "left", "pos": 0.25, "service": "recycle", "size": 1},
                    {"id": "N6", "side": "left", "pos": 0.7, "service": "recycle", "size": 1},
                    {"id": "N3", "side": "right", "pos": 0.7, "service": "instrument", "size": 1, "items": [tap(lt)]},
                    {"id": "N4", "side": "right", "pos": 0.3, "service": "instrument", "size": 1, "items": [tap(lg)]}],
        "basis": [{"rule": "VD-01", "reason": "Atmospheric tank with an open vent; no valve may block it"}, {"rule": "SYS-01", "reason": "Day tank filled by the operator from totes; level is watched, not controlled"},
                  {"rule": "TR-02", "reason": "Diaphragm metering pumps run dry without damage; the low level alarm warns the operator to refill"}],
    })
    assemblies.append({"use": "vessel_basics", "equipment": tk, "vent": False, "drain": {"pos": 0.1}})
    lines.append({"seq": f"{seq[:2]}{n + 10}", "size": 2, "service": "VT", "spec": "B1A", "fluid": fl,
                  "from": f"{tk}:N1", "to": "open:Atmosphere", "layout": {"end": [None, 700], "end_dir": "up"}})
    lines.append({"seq": f"{seq[:2]}{n + 20}", "size": 2, "service": "CH", "spec": "B1A", "fluid": fl,
                  "from": "open:Chemical tote hose connection", "to": f"{tk}:top",
                  "layout": {"start": [2380, 740], "start_dir": "left", "end_dir": "down"},
                  "items": [gate(type="ball")]})
    suction = {"seq": f"{seq[:2]}{n + 30}", "size": 1, "service": "CH", "spec": "B1A",
               "layout": {"via": [[None, SUC_Y]], "end_dir": "up", "pin": {f"{p}A-S": SUC_Y - 1147.5 + (TX - PA)}}}
    assemblies.append({
        "use": "pump_set", "tags": [f"{p}A", f"{p}B"], "name": f"{name} metering pump", "kind": "pump-pd",
        "symbol": "equipment/pump-metering", "contents": fl, "driver": "motor 0.25 kW, stroke adjust",
        "size": "0-20 L/h @ 25 bar", "sheet": sh, "at": [[PA, PY], [PB, PY]],
        "seal_plan": "Sealless diaphragm",
        "from": f"{tk}:bottom", "to": dest, "suction_nozzle": 0.5, "discharge_nozzle": 0.5,
        "suction": suction,
        "suction_branches": [{"size": 1, "service": "CH", "spec": "B1A", "layout": {"start_dir": "up", "end_dir": "up", "pin": {"label": 160}}}],
        "discharge": {"seq": seq, "size": 0.5, "service": "CH", "spec": "B1A",
                      "layout": {"via": [[None, DIS_Y]], "end": [200, DIS_Y], "end_dir": "left",
                                 "pin": {f"{p}B-RV": 200, f"{p}A-D": 339, "label": 640, f"CK-{seq}": 830, f"SB-{seq}": 930}},
                      "continued": ({"start": [2560, None], "start_dir": "left"} if dest.startswith("D-502") else {"start": [cx, 470], "start_dir": "down"}) if dest != "tee:T-AMN" else {"start": [2470, 420], "start_dir": "left", "pin": {"label": 120}},
                      "items": [check("lift", note="Injection quill with check valve at the injection point", id=f"CK-{seq}")]
                      + ([{"kind": "spec_break", "spec": "S3A", "id": f"SB-{seq}"}] if fl == "AMN" else [])},
        "discharge_branches": [{"size": 0.5, "service": "CH", "spec": "B1A",
                                "layout": {"via": [[None, 1100]], "end_dir": "left",
                                           "pin": {f"{p}A-RV": 280, "label": 600}}}],
        "relief": {"to": [f"{tk}:N2", f"{tk}:N6"], "tags": [f"{psv}A", f"{psv}B"], "set_pressure_barg": 25,
                   "layouts": [{"start_dir": "right", "via": [[1600, None]], "end_dir": "right"},
                               {"start_dir": "right", "via": [[1660, None]], "end_dir": "right", "pin": {"label": 450}}]},
    })
    instruments += [inst(lt, alarms=["H", "L"]), inst(lg)]

model = {
    "schema_version": "0.1", "project": "Example plant", "title": "B-503 Package boiler and feedwater system",
    "profile": "isa-ansi-d", "fluids": fluids, "sheets": sheets, "equipment": equipment,
    "assemblies": assemblies, "lines": lines, "instruments": instruments, "loops": loops,
    "interlocks": interlocks,
    "notes": [
        "Boiler, economizer, burner and burner management system are a vendor package; the P&ID shows the interfaces and the trips.",
        "Boiler water chemistry: phosphate internal treatment, catalysed sulfite oxygen scavenger and neutralising amine for the condensate system.",
        "HPV and LPD per piping specification.",
    ],
    "holds": [
        "Steam drum safety valve set pressures and capacities per the boiler vendor (ASME I).",
        "Burner management logic, purge, light-off and proving per NFPA 85 to be supplied by the burner vendor.",
        "Boiler feedwater pump minimum flow and seal flush plan to be confirmed with the vendor.",
        "Water chemistry limits (conductivity, pH, phosphate, oxygen) to be set by the water treatment supplier.",
        "Safety trips I-503 and I-504 are proposals for the safety review; SIL by LOPA.",
    ],
}

out = Path(__file__).with_name("model.json")
out.write_text(json.dumps(model, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
print(f"wrote {out}: {len(equipment)} equipment, {len(lines)} lines, {len(instruments)} instruments")
