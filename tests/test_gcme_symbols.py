"""Symbols, operators, valve letters and balloon variants added from the project legend sheets."""

import copy
import json

from conftest import EXAMPLES
from pidgen.model import Instrument, Item, PidModel
from pidgen.rules import run
from pidgen.symbol_map import END_CLOSURES, symbol_for, balloon_for


def _gcep(**edit):
    d = copy.deepcopy(json.loads((EXAMPLES / "tk101" / "model.json").read_text(encoding="utf-8")))
    d["profile"] = "gcme-gcep"
    edit["fn"](next(it for ln in d["lines"] for it in ln["items"] if it.get("kind") == "valve"))
    return d


def _vl(item_edit):
    d = _gcep(fn=item_edit)
    return [f.message for f in run(PidModel.model_validate(d)) if f.rule == "VL-01"]


def test_operator_picks_the_actuator():
    assert symbol_for(Item(kind="valve", type="gate", operator="motor"))[1] == "valves/actuators/motor"
    assert symbol_for(Item(kind="valve", type="ball", operator="solenoid-reset"))[1] == "valves/actuators/solenoid-reset"
    assert symbol_for(Item(kind="valve", type="gate"))[1] is None


def test_fail_locked_open_and_closed_are_accepted():
    for f in ("FLC", "FLO"):
        assert Item(kind="control_valve", tag="FV-1", fail=f).fail == f


def test_balloon_variants():
    assert balloon_for(Instrument(tag="TI-1", location="rack")) == "instruments/bubble-rack"
    assert balloon_for(Instrument(tag="PI-1", location="field", dual=True)) == "instruments/bubble-dual"


def test_weather_hood_closes_a_vent():
    assert END_CLOSURES["hood"] == "fittings/weather-hood"


def test_valve_letters_checked_against_profile_table():
    assert _vl(lambda it: it.update(letters=["SS", "MN5"])) == []
    assert any("XYZ" in m for m in _vl(lambda it: it.update(letters=["XYZ"])))
    assert any("LO" in m for m in _vl(lambda it: it.update(letters=["LO"])))
