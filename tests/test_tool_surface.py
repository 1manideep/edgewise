"""The tool-list guard (spec 10.2): a change to what an arm publishes fails until the golden is rewritten."""

from __future__ import annotations

import copy
import subprocess
import sys
from typing import Any

import pytest

from edgewise.bench import tool_surface as ts


@pytest.fixture(scope="module")
def now() -> dict[str, Any]:
    return ts.current()


def test_the_published_tool_lists_match_the_golden(now: dict[str, Any]) -> None:
    found = ts.differences(ts.load_golden(), now)
    assert not found, (
        "A bench arm's published tool list changed:\n  "
        + "\n  ".join(found)
        + f"\nThis changes what every model is handed on every turn. If it is on purpose, rerun with "
        f"`{ts.REGEN}`, review the golden's diff, and record the change in the spec's changelog and, "
        "if a counted run depends on it, the pre-registration."
    )
    assert ts.render(now) == ts.GOLDEN.read_text(encoding="utf-8")  # also every byte of the file


def test_the_golden_pins_every_arm_but_relate(now: dict[str, Any]) -> None:
    golden = ts.load_golden()
    assert sorted(golden["arms"]) == ["A", "B", "E", "F"]
    assert sorted(golden["arms"]["E"]["tools"]) == ["answer", "find", "path", "walk", "why"]
    assert golden["arms"]["E"]["tools"] == golden["arms"]["B"]["tools"]  # one adapter, one list
    assert golden["arms"]["F"]["instructions"] is None
    assert golden["arms"]["E"]["instructions"].startswith("Edgewise shows you one region")


def test_the_golden_pins_path_types_and_max_hops() -> None:
    schema = ts.load_golden()["arms"]["E"]["tools"]["path"]["input_schema"]
    assert sorted(schema["properties"]) == ["from_id", "max_hops", "session", "to_id", "types"]
    assert schema["properties"]["types"] == {"type": "array", "items": {"type": "string"}}
    assert schema["properties"]["max_hops"] == {"type": "integer", "default": 4}
    assert schema["required"] == ["from_id", "to_id"]


def test_the_golden_is_the_list_the_runs_send() -> None:
    from edgewise.bench.arms import edgewise_tool_specs

    published = {t.name: t for t in edgewise_tool_specs()}
    for arm in ("E", "B"):
        for name, row in ts.load_golden()["arms"][arm]["tools"].items():
            assert row["description"] == published[name].description
            assert row["input_schema"] == published[name].input_schema


def _edited(now: dict[str, Any], arm: str, tool: str, field: str, value: Any) -> dict[str, Any]:
    changed = copy.deepcopy(now)
    changed["arms"][arm]["tools"][tool][field] = value
    return changed


def test_a_changed_description_is_named() -> None:
    golden = ts.load_golden()
    changed = _edited(golden, "E", "walk", "description", "A node's neighbors.")
    assert ts.differences(golden, changed) == ["arm E: the description of tool walk changed"]


def test_a_changed_schema_names_the_parameter() -> None:
    golden = ts.load_golden()
    schema = copy.deepcopy(golden["arms"]["E"]["tools"]["path"]["input_schema"])
    schema["properties"]["max_hops"]["default"] = 5
    del schema["properties"]["types"]
    schema["properties"]["extra"] = {"type": "string"}
    found = ts.differences(golden, _edited(golden, "B", "path", "input_schema", schema))
    assert found[0] == (
        "arm B: the input schema of tool path changed: parameter extra was added, "
        "parameter types was removed, parameter max_hops changed"
    )


def test_a_tool_added_or_removed_is_named() -> None:
    golden = ts.load_golden()
    gone, new = copy.deepcopy(golden), copy.deepcopy(golden)
    del gone["arms"]["A"]["tools"]["read_item"]
    new["arms"]["F"]["tools"]["list_all"] = new["arms"]["F"]["tools"]["search"]
    assert "arm A: tool read_item is newly published" in ts.differences(gone, golden)
    assert "arm A: tool read_item is no longer published" in ts.differences(golden, gone)
    assert "arm F: tool list_all is newly published" in ts.differences(golden, new)


def test_changed_instructions_are_named() -> None:
    golden = ts.load_golden()
    changed = copy.deepcopy(golden)
    changed["arms"]["E"]["instructions"] += " Be brief."
    assert ts.differences(golden, changed)[0] == "arm E: the server instructions changed"


def test_a_difference_that_only_the_hash_sees_is_still_reported() -> None:
    golden = ts.load_golden()
    changed = copy.deepcopy(golden)
    changed["arms"]["F"]["sha256"] = "0" * 64
    assert ts.differences(golden, changed) == ["arm F: the published list differs from the golden"]


def test_the_golden_hashes_match_their_content() -> None:
    for arm, row in ts.load_golden()["arms"].items():
        for name, tool in row["tools"].items():
            expected = ts._digest(
                {"name": name, "description": tool["description"], "input_schema": tool["input_schema"]}
            )
            assert tool["sha256"] == expected, (arm, name)


def test_the_script_checks_and_never_calls_the_api() -> None:
    from tests.conftest import ROOT

    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "count_tool_tokens.py"), "--check"],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},  # no key, no network config
        cwd=ROOT,
    )
    assert run.returncode == 0, run.stderr
    assert "E:" in run.stdout
    assert "tokens (est.)" in run.stdout


def test_a_change_that_moves_the_size_says_so() -> None:
    golden = ts.load_golden()
    old = golden["arms"]["E"]
    changed = copy.deepcopy(golden)
    changed["arms"]["E"]["instructions"] += " Be brief."
    changed["arms"]["E"]["characters"] += 10
    changed["arms"]["E"]["estimated_tokens"] += 4
    assert ts.differences(golden, changed)[1] == (
        f"arm E: {old['characters']} characters (about {old['estimated_tokens']} tokens, estimated) "
        f"became {old['characters'] + 10} (about {old['estimated_tokens'] + 4})"
    )


def test_editing_a_published_description_in_the_tree_fails_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    from edgewise import mcp_server

    monkeypatch.setitem(mcp_server.DESCRIPTIONS, "path", mcp_server.DESCRIPTIONS["path"] + " Fast.")
    found = ts.differences(ts.load_golden(), ts.current())
    assert [f for f in found if "description" in f] == [
        "arm B: the description of tool path changed",
        "arm E: the description of tool path changed",
    ]
