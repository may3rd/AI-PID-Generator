import pytest

from pidgen.model import Line
from pidgen.profile import Profile, format_size, parse_size


@pytest.mark.parametrize("size, text", [(0.25, "1/4"), (0.5, "1/2"), (0.75, "3/4"), (1, "1"),
                                        (1.5, "1-1/2"), (2.5, "2-1/2"), (3, "3"), (24, "24")])
def test_size_round_trip(size, text):
    assert format_size(size) == text
    assert parse_size(text) == size


@pytest.fixture(scope="module")
def prof():
    return Profile.load("isa-ansi-d")


def _line(**kw):
    base = dict(seq="1001", size=3, service="PL", spec="B1A", fluid="X", to="a:b")
    base.update(kw)
    return Line.model_validate({"from": "c:d", **base})


@pytest.mark.parametrize("kw, text", [
    ({}, '3"-PL-1001-B1A'),
    ({"insulation": "IH"}, '3"-PL-1001-B1A-IH'),
    ({"size": 1.5, "service": "LS", "seq": "2001", "spec": "S1A", "insulation": "IP"}, '1-1/2"-LS-2001-S1A-IP'),
])
def test_line_number_round_trip(prof, kw, text):
    ln = _line(**kw)
    assert prof.line_number(ln) == text
    d = prof.parse_line_number(text)
    assert d["size"] == ln.size and d["service"] == ln.service and d["seq"] == ln.seq
    assert d["spec"] == ln.spec and d["insulation"] == ln.insulation


def test_unparseable_line_number(prof):
    assert prof.parse_line_number("three inch process line") is None


def test_policy_helpers(prof):
    assert prof.spec_class("A6A") == 600
    assert prof.spec_class("nope") is None
    assert prof.policy["cv_station"] == "full"


def _ppcl_profile(tmp_path, line_number):
    import json

    data = {
        "name": "ppcl2-test",
        "services": {"PL": "Process liquid", "PG": "Process gas"},
        "specs": {"B1A1": {"class": 150}, "A3A": {"class": 300}},
        "insulation": {"NI": "Normal insulation", "IH": "Heat conservation"},
        "hazardous": ["flammable"],
        "line_number": line_number,
    }
    path = tmp_path / "ppcl2.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return Profile.load(str(path))


def test_area_in_line_number_round_trip(tmp_path):
    prof = _ppcl_profile(tmp_path, {"format": '{size}"-{service}-{area}-{seq}-{spec}',
                                    "insulation_suffix": "-{insulation}"})
    ln = _line(seq="011002", size=6, service="PL", spec="B1A1", area="21", insulation="NI")
    text = '6"-PL-21-011002-B1A1-NI'
    assert prof.line_number(ln) == text
    d = prof.parse_line_number(text)
    assert d["size"] == 6 and d["service"] == "PL" and d["area"] == "21"
    assert d["seq"] == "011002" and d["spec"] == "B1A1" and d["insulation"] == "NI"
    bare = ln.model_copy(update={"insulation": None})
    assert prof.line_number(bare) == '6"-PL-21-011002-B1A1'
    assert prof.parse_line_number('6"-PL-21-011002-B1A1')["insulation"] is None


def test_embedded_insulation_and_custom_project_format(tmp_path):
    prof = _ppcl_profile(tmp_path, {"format": '{size}"-{service}-{area}-{seq}-{spec}-{insulation}'})
    ln = _line(seq="011002", size=6, service="PL", spec="B1A1", area="21", insulation="NI")
    assert prof.line_number(ln) == '6"-PL-21-011002-B1A1-NI'
    assert prof.parse_line_number('6"-PL-21-011002-B1A1-NI')["area"] == "21"
    bare = ln.model_copy(update={"insulation": None, "area": None})
    assert prof.line_number(bare) == '6"-PL-011002-B1A1'
    d = prof.parse_line_number('6"-PL-011002-B1A1')
    assert d["area"] is None and d["insulation"] is None and d["seq"] == "011002"

    # A completely different plant format: area prefix, slash separator, no size quote.
    custom = _ppcl_profile(tmp_path, {"format": "{area}/{service}/{seq}/{spec}"})
    ln2 = _line(seq="1201", size=4, service="PG", spec="A3A", area="UT")
    text = "UT/PG/1201/A3A"
    assert custom.line_number(ln2) == text
    d = custom.parse_line_number(text)
    assert d["area"] == "UT" and d["service"] == "PG" and d["seq"] == "1201" and d["spec"] == "A3A"


def test_profile_area_default_and_prefix_optional(tmp_path):
    prof = _ppcl_profile(tmp_path, {"format": '{size}"-{service}-{area}-{seq}-{spec}', "area": "21"})
    ln = _line(seq="011002", size=6, service="PL", spec="B1A1")
    assert prof.line_number(ln) == '6"-PL-21-011002-B1A1'
    prefix = _ppcl_profile(tmp_path, {"format": "{area}-{size}\"-{service}-{seq}-{spec}"})
    bare = _line(seq="011002", size=6, service="PL", spec="B1A1")
    assert prefix.line_number(bare) == '6"-PL-011002-B1A1'
    assert prefix.parse_line_number('6"-PL-011002-B1A1')["area"] is None
    assert prefix.parse_line_number('21-6"-PL-011002-B1A1')["area"] == "21"


def test_existing_profiles_still_round_trip():
    for name in ("isa-ansi-d", "gcme-gcep"):
        prof = Profile.load(name)
        ln = _line(seq="2081", size=4, service="PL", spec="A3A", insulation="IH")
        text = '4"-PL-2081-A3A-IH'
        assert prof.line_number(ln) == text
        d = prof.parse_line_number(text)
        assert d["size"] == 4 and d["seq"] == "2081" and d["insulation"] == "IH"
