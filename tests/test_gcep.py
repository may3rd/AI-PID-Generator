"""GCEP-PDP-028 isolation rules (IS): silent under the default profile, enforced under gcme-gcep."""

import copy

from conftest import EXAMPLES
from pidgen.model import PidModel, load
from pidgen.rules import run

BASE = load(EXAMPLES / "tk101" / "model.json").model_dump(by_alias=True, exclude_none=True)


def line(d, seq):
    return next(ln for ln in d["lines"] if ln["seq"] == seq)


def gcep(d):
    d = copy.deepcopy(d)
    d["profile"] = "gcme-gcep"
    return d


def ids(d):
    return {f.rule for f in run(PidModel.model_validate(d)) if f.rule.startswith("IS-")}


def test_silent_under_default_profile():
    assert ids(BASE) == set()


def test_example_breaks_the_standard():
    assert {"IS-07", "IS-09", "IS-17"} <= ids(gcep(BASE))


def test_fixes_clear_the_findings():
    d = gcep(BASE)
    blind = {"kind": "blind", "type": "spectacle"}
    for seq in ("1002", "1003"):                             # suction: valve, then blind
        line(d, seq)["items"].append(dict(blind))
    for seq in ("1004", "1005"):                             # discharge: blind between check and block valve
        its = line(d, seq)["items"]
        its.insert(next(i for i, it in enumerate(its) if it["kind"] == "valve" and it.get("role") == "block"), dict(blind))
    for it in line(d, "1009")["items"]:                      # relief isolation: LO, not CSO
        if it["kind"] == "valve" and it.get("position") == "CSO":
            it["position"] = "LO"
    line(d, "3001")["items"].append(dict(blind))
    assert ids(d) & {"IS-07", "IS-09", "IS-17"} == set()


def test_blind_in_relief_path_and_station_and_bleed():
    d = gcep(BASE)
    line(d, "1009")["items"].append({"kind": "blind", "type": "spectacle"})
    assert "IS-08" in ids(d)
    d = gcep(BASE)
    cv = next(i for i, it in enumerate(line(d, "1005")["items"]) if it["kind"] == "control_valve")
    blk = next(it for it in reversed(line(d, "1005")["items"][:cv]) if it["kind"] == "valve" and it.get("role") in (None, "block"))
    blk["type"] = "ball"
    assert "IS-12" in ids(d)
    d = gcep(BASE)
    line(d, "1001")["items"] = [it for it in line(d, "1001")["items"] if it.get("role") not in ("bleed", "drain")]
    assert "IS-10" in ids(d)


def test_discharge_blind_must_be_in_the_pumps_own_section():
    d = gcep(BASE)
    for seq in ("1002", "1003", "1004"):
        line(d, seq)["items"].append({"kind": "blind", "type": "spectacle"})
    # P-101B's discharge (1005) only has the battery-limit blind, far downstream of the common header
    assert "IS-07" in ids(d)


def test_blind_must_sit_between_valve_and_pump():
    d = gcep(BASE)
    for seq in ("1002", "1003", "1004"):
        line(d, seq)["items"].append({"kind": "blind", "type": "spectacle"})   # 1004: blind after the valve
    its = line(d, "1005")["items"]
    its.insert(next(i for i, it in enumerate(its) if it["kind"] == "tee"), {"kind": "blind", "type": "spectacle"})
    msgs = [f.message for f in run(PidModel.model_validate(d)) if f.rule == "IS-07"]
    assert any("wrong side" in m for m in msgs)
