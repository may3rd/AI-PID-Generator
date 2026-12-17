"""Every model item maps to a symbol that exists in the library."""

import copy
import json
import typing

import pytest

from conftest import EXAMPLES
from pidgen import symbols
from pidgen.model import Instrument, Item, ItemKind, PidModel
from pidgen.rules import run
from pidgen.symbol_map import (BALLOONS, BY_KIND, BY_KIND_TYPE, CHECK_VALVES, NOT_A_SYMBOL, VALVE_BODIES,
                               UnmappedItem, all_symbol_ids, balloon_for, symbol_for)


def test_every_mapped_symbol_exists():
    missing = all_symbol_ids() - set(symbols.catalog())
    assert not missing


def test_every_item_kind_is_handled():
    kinds = set(typing.get_args(ItemKind))
    handled = set(NOT_A_SYMBOL) | set(BY_KIND) | set(BY_KIND_TYPE) | {"valve", "control_valve", "check_valve"}
    assert kinds == handled


@pytest.mark.parametrize("kind, types", [
    ("valve", list(VALVE_BODIES)), ("check_valve", list(CHECK_VALVES)),
    *[(k, [t for t in tbl if t]) for k, tbl in BY_KIND_TYPE.items()],
])
def test_each_type_resolves(kind, types):
    for t in types:
        body, act = symbol_for(Item(kind=kind, type=t))
        assert body in symbols.catalog()


def test_control_valve_gets_an_actuator():
    body, act = symbol_for(Item(kind="control_valve", tag="FV-1", type="ball"))
    assert body == "valves/bodies/ball" and act == "valves/actuators/diaphragm"


def test_unknown_type_raises():
    with pytest.raises(UnmappedItem):
        symbol_for(Item(kind="valve", type="gizmo"))


def test_balloons():
    assert balloon_for(Instrument(tag="LSHH-1", location="dcs", sis=True)) == BALLOONS["sis"]
    assert balloon_for(Instrument(tag="PI-1", location="field")) == "instruments/bubble-field"


def test_unknown_type_is_a_model_finding():
    d = json.loads((EXAMPLES / "tk101" / "model.json").read_text(encoding="utf-8"))
    d = copy.deepcopy(d)
    d["lines"][0]["items"][1]["type"] = "gizmo"   # XV-103 on line 1001
    got = [f for f in run(PidModel.model_validate(d)) if f.rule == "MODEL"]
    assert any("gizmo" in f.message for f in got)


def test_every_equipment_kind_has_a_default_symbol():
    from pidgen import symbols
    from pidgen.model import EquipmentKind
    from pidgen.sheet import DEFAULT_SYMBOL

    for kind in typing.get_args(EquipmentKind):
        if kind in ("agitator", "package", "other"):
            continue
        assert kind in DEFAULT_SYMBOL, kind
        assert DEFAULT_SYMBOL[kind] in symbols.catalog(), DEFAULT_SYMBOL[kind]
