# Templates

A template is an arrangement that P&IDs repeat, written once from the practice
rules. Use a template wherever one fits, instead of listing the valves by hand.
The arrangement then comes out complete and the same everywhere, and the model
stays short enough to read.

There are two kinds of call:

- **In a line's `items`**, a call expands in place, in flow order, and may add a
  line such as a bypass:

  ```json
  {"use": "cv_station", "tag": "LV-101", "fail": "FC", "size": 2}
  ```

- **In the model's `assemblies`**, a call adds equipment, lines and instruments:

  ```json
  {"use": "pump_set", "tags": ["P-101A", "P-101B"], "name": "Transfer pump", ...}
  ```

How the options and output work:
- Options you give always win over the template's defaults.
- Defaults that are company policy come from the profile's `policy` block: `cv_station`, `cv_bypass_max_size_in`, `block_valve` and `vent_drain_end`.
- Everything a template adds carries `origin` naming the call.
- Template output is correct by construction, so `elaborate` never edits it. Change the call's options instead.
- Tee ids are generated, and layout pins can name them:
  - `<tag>-T1` and `<tag>-T2` for a station;
  - `<pump>-S`, `<pump>-D`, `<pump>-MF` and `<pump>-RV` for a pump set.

Commands:
- `python -m pidgen expand --list` lists every template with its options.
- `python -m pidgen expand model.json -o expanded.json` writes the expansion, so you can read exactly what the drawing will show.

## In a line

### `cv_station`
- **Builds:** a control valve station:
  - a tee, a block valve and a bleed;
  - a reducer to the valve size, the control valve, and a reducer back;
  - a downstream bleed in hazardous service;
  - a block valve and a tee;
  - a bypass line with a globe valve marked NC.
- **Style:** comes from the profile's `cv_station` policy.
  - Blocks only for a valve with `sis: true`, because a bypass would defeat the trip.
  - Blocks only for a valve larger than `cv_bypass_max_size_in`, because the bypass would cost more than the valve.
  - `style: "none"` drops the station and records a CV-02 basis on the valve.
- **Required:** `tag`, `fail`.
- **Common options:** `size` (the valve size), `type` (body), `bypass_seq`, `bypass_layout`, `tees`, `basis`.
- **Rules it satisfies:** CV-01 to CV-04, VLV-01, VLV-02, LIN-05.

### `dbb`
- **Builds:** double block and bleed (block, bleed, block), for positive isolation in hazardous or high-class service.
- **Options:**
  - `blind` adds a spectacle blind or blind flange after the three valves.
  - `integral: true` uses one DBB valve body instead of three valves.
- **Rules it satisfies:** ISO-02, ISO-03.

### `battery_limit`
- **Builds:** a block valve at the limit, a bleed, and a spectacle blind on the unit side.
- **Bleed:** added in hazardous service, or when `bleed: true`.
- **Placement:** put the call first in a line that starts at `bl:`, or last in a line that ends at one.
- **Rules it satisfies:** ISO-04.

### `orifice_run`
- **Builds:** flow element `fe` and its transmitter tap.
- **Transmitter:** tagged from the FE tag with E changed to T, unless `ft` is given. It is added to `instruments` if it is missing.
- **Orifice:** gets needle root valves and a straight-run note on the line.
- **Inline meters** (`type` `magnetic`, `coriolis` or `vortex`): no root valves.
- **Rules it satisfies:** INS-03.

### `trap_station`
- **Builds:** inlet block, Y strainer, trap, test valve, check valve (when it discharges to a header) and outlet block.
- **Options:**
  - `bypass: true` adds a globe bypass marked NC.
  - `strainer: false` marks the trap as having an integral strainer.
- **Rules it satisfies:** STM-02, STM-03.

### `psv_station`
- **Builds:** inlet block CSO, PSV, outlet reducer (`outlet_size`), and outlet block CSO.
- **Outlet block:** only when the PSV discharges to a closed header.
- **Rupture disc:** `rupture_disc` fits a disc ahead of the PSV, with a PI telltale between them.
- **Rules it satisfies:** REL-02, REL-05.

### `utility_connection`
- **Builds:** a permanent utility connection to process: block valve, then check valve nearest the process.
- **Double block and bleed:** added when the process side is hazardous, or its class is at or above the profile's `dbb_min_class`. Override with `dbb`.
- **Rules it satisfies:** UTL-01, UTL-02.

### `sample_point`
- **Builds:** a valved sample connection off the line.
- **Hazardous service:** noted as closed-loop.
- **Options:** `id`, so `layout.pin` can place it; `type`; `closed`.
- **Rules it satisfies:** VD-03, SYS-06 (put one on every product line leaving the battery limit).

## Light-ends service

After every template has expanded, drain and bleed valves that a template made on a line whose
fluid has the `light-ends` hazard (LPG and the like) are set to `double`: two valves in series,
then the closure (TR-13). Hand-written drains are not changed; `elaborate` fixes those.

## Assemblies

### `pump_set`
- **Builds:** one or more pumps in parallel, with:
  - a suction header with a block valve at the source;
  - per pump, on the suction: block valve, strainer (temporary for centrifugal, Y for PD) and an eccentric reducer;
  - per pump, on the discharge: reducer, PI, check valve and block valve;
  - the spares joined into the last pump's discharge header;
  - a minimum-flow recycle with an RO (`min_flow`);
  - one PSV per pump for PD pumps (`relief`, required for PD).
- **Required:** `tags`, `name`, `from`, `to`, `suction`, `discharge`. Each of `suction` and `discharge` gives at least `size`, `service` and `spec`.
- **Line metadata:** `suction`, `discharge`, branches and `min_flow` accept the optional `area` field used by profiles with `{area}` in their line-number format.
- **Options:**
  - `discharge.items` continues the header after the pumps, for example a `cv_station` and a `battery_limit`.
  - `suction_branches` and `discharge_branches` set each spare's seq and layout.
  - `at` places the pumps.
  - `seal_plan` names the seal arrangement, e.g. `"API 682 Plan 11/52"`, printed under each pump.
  - `relief.to` may be a list, one destination per pump (for example each PSV back to its own tank
    nozzle); the reliefs are then not joined into one header. `relief.layouts` gives one layout per
    pump, in the same order. Both lists must be as long as `tags`.
- **Rules it satisfies:** PMP-01 to PMP-07, TR-09 (with `seal_plan`). The low-low level trip the
  source vessel needs (TR-02) is process design, not piping: add it as an interlock in the model.

### `vessel_basics`
- **Adds:** a valved, blinded vent on the top head and a valved, blinded drain at the low point, unless the vessel already has them.
- **Manway:** optional.
- **Options:** each nozzle takes `side`, `pos`, `size`, `type` and `end`.
- **Rules it satisfies:** VD-01, VD-03.

### `level_bridle`
- **Builds:** a standpipe between two vessel nozzles, `top` and `bottom`. Both are added if missing.
- **Instruments on the standpipe:**
  - the level transmitter (`lt`)
  - the gauge glass (`lg`)
  - the level switches (`switches`)
- **Fittings:** isolation at both nozzles, a vent and a drain.
- **Rules it satisfies:** INS-03, VD-01.

### `utility_station`
- **Builds:** a hose station, with one line per utility from its header to the station.
- **Gases:** get a check valve.
- **Steam:** gets a globe block valve.
