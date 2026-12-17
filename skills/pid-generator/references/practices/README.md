# Engineering practices

These files are the skill's design rulebook. They say **when** a P&ID needs a component and **why**. The content checklist only says what a P&ID can show.

Claude reads the relevant files **before** writing or elaborating a model, and checks the finished model against them. Read `README.md` first, then the topic file.

| File | Rules | Covers |
|---|---|---|
| `isolation.md` | ISO | Isolation philosophy, double block and bleed, positive isolation, battery limits |
| `valve-selection.md` | VLV | Which valve body for which duty: gate, globe, ball, butterfly, plug, diaphragm, needle, check |
| `control-valves.md` | CV | Fail position, block-and-bypass stations, bleeds, safety-instrumented valves |
| `steam-condensate.md` | STM | Drip legs, trap location, trap stations, trap type, stall |
| `pumps.md` | PMP | Suction and discharge arrangement, strainers, PD pump relief, minimum flow |
| `relief.md` | REL | Relief path, isolation under relief devices, discharge destination, rupture discs |
| `vents-drains.md` | VD | Equipment and line vents and drains, double barriers in hazardous service |
| `instruments.md` | INS | Tags, root valves, thermowells, loop completeness, SIS independence |
| `lines.md` | LIN | Line data, line numbering, spec breaks, reducers |
| `utilities.md` | UTL | Permanent and temporary utility connections, backflow protection |
| `process-system.md` | SYS | Inventory control, overpressure causes, fail positions, trips, sampling, equipment families |
| `traits.md` | TR | Rules by what equipment does: liquid levels, pumps fed, heat input and removal, tube rupture, seals, light ends |
| `columns.md` | COL | Column pressure control schemes, tray numbers, differential pressure, temperature profile, relief system |
| `vessels.md` | VSL | Vortex breakers, drum elevation, compressor knock-out drums, water boots |
| `exchangers.md` | HX | Both sides stated, kettle reboiler level, condensate pots, non-condensable vents, air coolers |
| `gcep-isolation.md` | IS | GCEP-PDP-028 company isolation philosophy. Active only under the `gcme-gcep` profile (`policy.isolation_standard`) |

The first ten files cover **piping and its accessories**. The last five cover **process
design**: what each piece of equipment needs to be controlled, protected and operated. Process
design rules attach to **traits**, what equipment does, rather than to equipment names, so one
rule covers every kind of equipment that behaves the same way. `scripts/pidgen/families.py`
maps each equipment kind to its family and default traits; the model can add or remove a
trait on one item (`Equipment.traits`, with a `basis`). Equipment with no family gets the
system and trait rules and a SYS-07 flag asking for a check by hand.

Some rules carry a **Confidence** line where practice varies between companies or the source
could not be confirmed. Treat those as sound defaults to confirm against the owner's standard.

## How a rule is written

```
### CV-02 Short imperative title
- **Rule:** what the P&ID must show.
- **Why:** the first-principles reason: what fails, leaks or hurts someone without it.
- **Applies when:** the conditions that trigger the rule.
- **Exceptions:** when not to apply it. An exception taken in a model must be recorded as a `basis`.
- **Check:** `auto` (check_model.py enforces it) or `review` (Claude and the engineer check it by reading).
- **Policy:** the profile setting that tunes the rule, if any.
- **See:** governing standards, by number.
```

Rule IDs never change meaning once published. A rule that is withdrawn keeps its ID and is marked withdrawn.

`tests/test_practices.py` keeps documents and code in step. It fails in two cases:
- an `auto` rule has no check in `pidgen/rules/`
- a check in `pidgen/rules/` reports a rule ID that these files do not define as `auto`

## Judgment and exceptions

These rules are **sound defaults for a general chemical plant**. They are not a company standard. When a project's own philosophy differs, change the profile's `policy` block, or record the departure on the item:

```json
{"kind": "control_valve", "tag": "FV-101", "basis": {"rule": "CV-02", "reason": "Slurry service: a globe bypass would erode; plant shuts down for valve maintenance"}}
```

A `basis` with a rule ID silences that rule's automatic finding for that item. Every basis is listed in the assumptions register delivered with the drawing, so a reviewer sees every judgment call in one place.

## Sources

The rules are written from first principles and general industry practice. Where a code or standard governs, it is cited by number only. Nothing is copied from it. Check the current edition before relying on a citation.

- ASME B31.3: process piping.
- ASME BPVC Section VIII: pressure vessels and their overpressure protection.
- API 520 and API 521: relief sizing, installation and pressure-relieving systems.
- API 610 and API 686: centrifugal pumps and their installation.
- API 6D and API 598: valves and valve testing.
- ANSI/ISA-5.1: instrument symbols and identification.
- ANSI/ISA-75 series: control valves.
- IEC 61511 / ISA-84: safety instrumented systems.
- OSHA 29 CFR 1910.147 (lockout/tagout) and 1910.146 (confined spaces).
- NFPA 30: flammable liquids storage.
- API 2510: LPG installations. API 2000 and API 2350: tank venting and overfill protection.
- API 682: pump seals. API 617, 618 and 661: compressors and air coolers.
- NFPA 85, 86, 652, 68 and 69: combustion systems and combustible dust.
- TEMA: shell-and-tube exchangers.
- Process control texts: Luyben and Skogestad (plantwide control), Shinskey and Kister (distillation).
