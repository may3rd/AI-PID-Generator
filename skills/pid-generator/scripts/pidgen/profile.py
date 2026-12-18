"""The drawing standard profile: line numbering, codes, sheet and design policy.

A profile is a JSON file in ``assets/profiles/``. It holds everything that
varies between companies and stays fixed within a project:

- the line number format, the service codes, the piping classes and the insulation codes
- which hazards count as hazardous
- the policy settings that tune the practice rules

Line-number formats are project/plant specific. Placeholders in ``line_number.format``
are filled from the line fields: ``{size}``, ``{service}``, ``{seq}``, ``{spec}``,
the optional ``{area}`` and ``{insulation}``. ``{area}`` is taken from the line's
``area`` field (or a default in the profile's ``line_number`` block); when it is
absent the placeholder and its adjoining separator are omitted. The older
``insulation_suffix`` form is still supported alongside a format that embeds
``{insulation}`` directly.
"""

from __future__ import annotations

import json
import re
from fractions import Fraction
from pathlib import Path
from typing import Optional

PROFILE_DIR = Path(__file__).resolve().parents[2] / "assets" / "profiles"

_TOKEN_RE = re.compile(r"\{(\w+)\}")
_SEPS = "-_/. "


def format_size(inches: float) -> str:
    """0.75 -> '3/4', 1.5 -> '1-1/2', 3 -> '3'. Sizes are nominal pipe sizes."""
    whole = int(inches)
    frac = Fraction(inches - whole).limit_denominator(8)
    if frac == 0:
        return str(whole)
    if whole == 0:
        return f"{frac.numerator}/{frac.denominator}"
    return f"{whole}-{frac.numerator}/{frac.denominator}"


def parse_size(text: str) -> float:
    m = re.fullmatch(r"(\d+)(?:-(\d+)/(\d+))?|(\d+)/(\d+)", text.strip())
    if not m:
        raise ValueError(f"not a pipe size: {text!r}")
    if m.group(4):
        return int(m.group(4)) / int(m.group(5))
    whole = int(m.group(1))
    return whole + (int(m.group(2)) / int(m.group(3)) if m.group(2) else 0)


def _tokens(template: str) -> list[list[str]]:
    """Split a line-number template into ['lit', text] and ['field', name] tokens."""
    out: list[list[str]] = []
    pos = 0
    for m in _TOKEN_RE.finditer(template):
        if m.start() > pos:
            out.append(["lit", template[pos:m.start()]])
        out.append(["field", m.group(1)])
        pos = m.end()
    if pos < len(template):
        out.append(["lit", template[pos:]])
    return out


def _strip_delimiter(toks: list[list[str]], i: int) -> None:
    """Remove one adjoining separator for an omitted optional placeholder."""
    if i > 0 and toks[i - 1][0] == "lit" and toks[i - 1][1] and toks[i - 1][1][-1] in _SEPS:
        toks[i - 1][1] = toks[i - 1][1][:-1]
    elif i + 1 < len(toks) and toks[i + 1][0] == "lit" and toks[i + 1][1] and toks[i + 1][1][0] in _SEPS:
        toks[i + 1][1] = toks[i + 1][1][1:]


class Profile:
    def __init__(self, data: dict):
        self.data = data
        self.name: str = data["name"]
        self.services: dict = data["services"]
        self.specs: dict = data["specs"]
        self.insulation: dict = data.get("insulation", {})
        self.hazardous: set[str] = set(data.get("hazardous", []))
        self.policy: dict = data.get("policy", {})
        ln = data["line_number"]
        self._ln = ln
        self._fmt: str = ln["format"]
        self._ins_fmt: str = ln.get("insulation_suffix", "")
        self._optional: set[str] = set(ln.get("optional", [])) | {"area", "insulation"}
        self._defaults: dict[str, str] = {}
        for block in (data, ln):
            for k, v in block.items():
                if isinstance(v, (str, int, float)) and k not in ("name", "description", "format",
                                                                  "insulation_suffix", "optional"):
                    self._defaults.setdefault(k, str(v))
        self._fields: list[str] = ["size", "service", "seq", "spec", "area", "insulation"]
        for tmpl in self._templates():
            for name in _TOKEN_RE.findall(tmpl):
                if name not in self._fields:
                    self._fields.append(name)
        self._regexes = self._build_regexes()

    @classmethod
    def load(cls, name_or_path: str = "isa-ansi-d") -> "Profile":
        p = Path(name_or_path)
        if not p.suffix:
            p = PROFILE_DIR / f"{name_or_path}.json"
        with open(p, encoding="utf-8") as f:
            return cls(json.load(f))

    # ---------------------------------------------------------- line numbers

    def _templates(self) -> list[str]:
        if self._ins_fmt and "{insulation}" not in self._fmt:
            return [self._fmt, self._fmt + self._ins_fmt]
        return [self._fmt]

    def _field_values(self, line) -> dict:
        def get(name):
            if isinstance(line, dict):
                return line.get(name)
            return getattr(line, name, None)

        vals = {}
        for name in self._fields:
            if name == "size":
                v = get("size")
                vals[name] = format_size(v) if v is not None else self._defaults.get(name)
            elif name == "insulation":
                v = get("insulation")
                vals[name] = str(v) if v not in (None, "") else None
            else:
                v = get(name)
                if v in (None, ""):
                    v = self._defaults.get(name)
                vals[name] = str(v) if v not in (None, "") else None
        return vals

    def _render_template(self, template: str, values: dict) -> str:
        toks = [list(t) for t in _tokens(template)]
        for i, tok in enumerate(toks):
            if tok[0] != "field":
                continue
            name = tok[1]
            value = values.get(name)
            if value in (None, ""):
                if name in self._optional:
                    _strip_delimiter(toks, i)
                    toks[i] = ["lit", ""]
                else:
                    raise ValueError(f"line number field '{name}' is missing (format {template!r})")
            else:
                toks[i] = ["lit", str(value)]
        return "".join(t[1] for t in toks)

    def line_number(self, line) -> str:
        vals = self._field_values(line)
        s = self._render_template(self._fmt, vals)
        if self._ins_fmt and "{insulation}" not in self._fmt and vals.get("insulation"):
            s += self._render_template(self._ins_fmt, vals)
        return s

    def line_number_example(self) -> str:
        """The profile's format with placeholders shown as field names, for the legend."""
        tmpl = self._fmt
        if self._ins_fmt and "{insulation}" not in tmpl:
            tmpl += self._ins_fmt
        return tmpl.replace("{", "").replace("}", "").upper()

    @staticmethod
    def _field_pattern(name: str) -> str:
        return {
            "size": rf"(?P<size>\d+(?:-\d+/\d+)?|\d+/\d+)",
            "service": rf"(?P<service>[A-Z][A-Z0-9]*)",
            "seq": rf"(?P<seq>[0-9]+[A-Z]?)",
            "spec": rf"(?P<spec>[A-Z0-9]+)",
            "area": rf"(?P<area>[A-Z0-9]+)",
            "insulation": rf"(?P<insulation>[A-Z]+)",
        }.get(name, rf"(?P<{name}>[A-Za-z0-9]+)")

    def _compile_template(self, template: str, included: set[str]) -> str:
        toks = [list(t) for t in _tokens(template)]
        seen: set[str] = set()
        for i, tok in enumerate(toks):
            if tok[0] != "field":
                continue
            name = tok[1]
            if name in self._optional and name not in included:
                _strip_delimiter(toks, i)
                toks[i] = ["lit", ""]
            elif name in seen:
                toks[i] = ["lit", f"(?P={name})"]
            else:
                seen.add(name)
                toks[i] = ["re", self._field_pattern(name)]
        parts = []
        for kind, value in toks:
            parts.append(re.escape(value) if kind == "lit" else value)
        return "^" + "".join(parts) + "$"

    def _build_regexes(self):
        patterns: list[str] = []
        for tmpl in self._templates():
            names = [n for n in dict.fromkeys(_TOKEN_RE.findall(tmpl)) if n in self._optional]
            for mask in range((1 << len(names)) - 1, -1, -1):
                included = {names[k] for k in range(len(names)) if mask & (1 << k)}
                pat = self._compile_template(tmpl, included)
                if pat not in patterns:
                    patterns.append(pat)
        return [re.compile(p) for p in patterns]

    def parse_line_number(self, text: str) -> Optional[dict]:
        for rx in self._regexes:
            m = rx.match(text.strip())
            if not m:
                continue
            d = {name: None for name in self._fields}
            d.update({k: v for k, v in m.groupdict().items() if v is not None})
            if d.get("size") is not None:
                d["size"] = parse_size(d["size"])
            return d
        return None

    # ---------------------------------------------------------- policy helpers

    def spec_class(self, spec: Optional[str]) -> Optional[int]:
        s = self.specs.get(spec or "")
        return s.get("class") if s else None

    def is_hazardous(self, fluid) -> bool:
        return bool(fluid) and bool(self.hazardous & set(fluid.hazards))
