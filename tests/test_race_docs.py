"""docs/race-events.md and the code must describe the same events, statuses, codes and settings."""

from __future__ import annotations

import re
from pathlib import Path

from edgewise.race import config as race_config
from edgewise.race.events import EVENT_TYPES, STATUSES, own_fields

DOC = (Path(__file__).resolve().parents[1] / "docs" / "race-events.md").read_text(encoding="utf-8")


def section(name: str) -> str:
    match = re.search(rf"^### `{name}`\n(.*?)(?=^### |^## )", DOC, re.S | re.M)
    assert match, f"no section for event {name}"
    return match[1]


def test_every_event_is_documented_with_every_field() -> None:
    for kind in EVENT_TYPES:
        text = section(kind.name)
        for field in own_fields(kind):
            assert f"| `{field}` |" in text, f"{kind.name}.{field} is not in the docs"


def test_the_docs_list_no_event_that_does_not_exist() -> None:
    documented = re.findall(r"^### `(\w+)`", DOC, re.M)
    assert sorted(documented) == sorted(kind.name for kind in EVENT_TYPES)


def test_every_status_and_error_code_is_documented() -> None:
    for status in STATUSES:
        assert f"| `{status}` |" in DOC
    sides = Path(__file__).resolve().parents[1] / "src" / "edgewise" / "race" / "sides.py"
    codes = set(re.findall(r'"((?:upstream_\w+|unexpected_stop|internal_error))"', sides.read_text()))
    assert codes
    for code in codes:
        assert f"`{code}`" in DOC


def test_every_setting_is_documented() -> None:
    source = Path(race_config.__file__).read_text(encoding="utf-8")
    names = set(re.findall(r'(?:get|num)\("([A-Z_]+)"', source))
    assert len(names) >= 14
    for name in names:
        assert f"`EDGEWISE_RACE_{name}`" in DOC, name


def test_every_refusal_code_is_documented() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "edgewise" / "race"
    text = (root / "app.py").read_text() + (root / "limits.py").read_text()
    codes = set(re.findall(r'_error\(\s*\d+,\s*"(\w+)"', text)) | set(
        re.findall(r'Refusal\(\s*"(\w+)"', text)
    )
    assert {"per_address_limit", "busy", "daily_cap", "no_model_access", "json_required"} <= codes
    for code in codes:
        assert f"`{code}`" in DOC, code
