"""The four AI clients of the one-memory demo (docs/specs/one-memory-many-ais.md sections 1 and 7.1): their
scopes on world v2, ``clients.json``, and ``edgewise client add`` and ``client list``."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Home, Scope, Store, compile_scope, region
from edgewise import clients as client_file
from edgewise.bench.arm_edgewise_v2 import crew_set
from edgewise.cli import app
from edgewise.grants import Grant, list_grants
from edgewise.mcp_server import Links
from tests.conftest import ROOT, SCOPES

V2_SCOPES = ROOT / "scopes" / "v2"
CLIENTS = ("claude-code", "claude", "chatgpt", "gemini")
DISPLAY = {"claude-code": "Claude Code", "claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
# Section 7.1, measured by docs/spike/many_ais_regions.py with the engine's own region.compute
# (appendix A.10).
REGIONS = {
    "claude-code": ("claude-code@af1dd51c2eda", {"Commit": 350, "Project": 2, "Ticket": 480}),
    "chatgpt": ("chatgpt@5f7e86b2d480", {"Decision": 197, "Doc": 135, "Project": 3, "Ticket": 720}),
    "gemini": ("gemini@69a2cf697008", {"Doc": 45, "Project": 1}),
    "claude": (
        "claude@7a1b4d3bd36e",
        {"Commit": 1225, "Decision": 450, "Doc": 315, "Project": 7, "Ticket": 1680},
    ),
}
LEADERSHIP_DOCS = {
    "Doc:docs/leadership/board-xanthelle.md",
    "Doc:docs/leadership/contract-corvantis.md",
    "Doc:docs/leadership/contract-thistlecove.md",
    "Doc:docs/leadership/contract-yarrowmede.md",
    "Doc:docs/leadership/plan-jessamor-budget.md",
}
READ_CAVEAT = "(find|walk|path|answer|why)"
WRITE_CAVEAT = "(find|walk|path|answer|why|remember)"


def run(*args: str, code: int = 0) -> str:
    out = CliRunner().invoke(app, list(args))
    assert out.exit_code == code, out.output
    return out.output


@pytest.fixture(scope="module")
def regions_v2(v2_store_path: Path) -> dict[str, frozenset[str]]:
    """Each client scope's region on world v2 at seed 7, computed by the engine (read only)."""
    with Store.open(v2_store_path) as st:
        return {
            name: frozenset(
                region.compute(st, compile_scope(Scope.load(V2_SCOPES / f"{name}.toml"), st.schema))
            )
            for name in CLIENTS
        }


def test_the_four_regions_have_the_sizes_the_spec_measured(
    v2_store_path: Path, regions_v2: dict[str, frozenset[str]]
) -> None:
    with Store.open(v2_store_path) as st:
        for name, (region_id, by_label) in REGIONS.items():
            scope = compile_scope(Scope.load(V2_SCOPES / f"{name}.toml"), st.schema)
            assert scope.region_id == region_id
            assert dict(sorted(Counter(m.split(":", 1)[0] for m in regions_v2[name]).items())) == by_label
    assert {name: len(ids) for name, ids in regions_v2.items()} == {
        "claude-code": 832,
        "claude": 3677,
        "chatgpt": 1055,
        "gemini": 46,
    }


def test_no_client_region_holds_a_private_node(regions_v2: dict[str, frozenset[str]]) -> None:
    """Private is what the bench computes from the world: every node whose home is Leadership."""
    crew, private = crew_set(7)
    assert len(private) > 200
    for name, ids in regions_v2.items():
        assert not ids & private, name
        assert ids <= crew, name


def test_three_slices_apart_and_claude_holds_them_all(regions_v2: dict[str, frozenset[str]]) -> None:
    code, chatgpt, gemini, claude = (regions_v2[n] for n in ("claude-code", "chatgpt", "gemini", "claude"))
    assert not code & chatgpt
    assert not code & gemini
    assert not chatgpt & gemini
    assert code | chatgpt | gemini <= claude
    assert len(code | chatgpt | gemini | claude) == 3677


def test_chatgpt_needs_its_exclude(v2_store_path: Path) -> None:
    """Without the exclude, ChatGPT's decisions carry five Leadership docs into its region (section 7.1)."""
    text = (V2_SCOPES / "chatgpt.toml").read_text()
    loose = text.split("[region.exclude]")[0] + "[limits]" + text.split("[limits]")[1]
    assert Scope.from_toml(loose).region is not None
    assert Scope.from_toml(loose).region.exclude is None  # type: ignore[union-attr]
    _, private = crew_set(7)
    with Store.open(v2_store_path) as st:
        found = frozenset(region.compute(st, compile_scope(Scope.from_toml(loose), st.schema)))
    assert found & private == LEADERSHIP_DOCS


def test_the_v2_scopes_are_the_four_clients_and_the_three_agents() -> None:
    """scopes/v2 holds the four client scopes and the three demo agents' scopes, and no others."""
    assert sorted(p.stem for p in V2_SCOPES.glob("*.toml")) == [
        "chatgpt",
        "claude",
        "claude-code",
        "contractor",
        "gemini",
        "product",
        "qa",
    ]


def test_the_demo_clients_as_the_spec_sets_them_up(v2_store_path: Path, tmp_path: Path) -> None:
    """The four commands of section 1.2, on a copy of world v2: one agent, write grant and link each,
    and clients.json exactly as section 1.1 writes it."""
    store = tmp_path / "demo-v2.rl"
    shutil.copy(v2_store_path, store)
    home = tmp_path / "home"
    links = []
    for name in CLIENTS:
        out = run(
            "client", "add", name, "--display", DISPLAY[name], "--scope", str(V2_SCOPES / f"{name}.toml"),
            "--store", str(store), "--write", "--link", "--home", str(home),
        )  # fmt: skip
        assert f"region {REGIONS[name][0]}" in out
        assert "tools  find, walk, path, answer, why, remember" in out
        links.append(re.search(r"link   (\S+)", out).group(1))  # type: ignore[union-attr]
    assert json.loads((home / "clients.json").read_text()) == {
        "clients": [
            {"name": "claude-code", "display": "Claude Code", "slot": 0},
            {"name": "claude", "display": "Claude", "slot": 1},
            {"name": "chatgpt", "display": "ChatGPT", "slot": 2},
            {"name": "gemini", "display": "Gemini", "slot": 3},
        ]
    }
    h = Home(home)
    grants = {g.agent: g for g in list_grants(h)}
    assert set(grants) == set(CLIENTS)
    assert all(g.can_write and g.region_id == REGIONS[g.agent][0] for g in grants.values())
    # Each link opens its own client's grant, and no two clients share one.
    opened = [Grant.load(Links(h).grant_for(url.rsplit("/", 1)[1])).agent for url in links]  # type: ignore[arg-type]
    assert opened == list(CLIENTS)
    with Store.open(store) as st:
        for region_id, by_label in REGIONS.values():
            stored = region.load(st, region_id)
            assert stored is not None
            assert stored.members == sum(by_label.values())
    listed = run("client", "list", "--home", str(home)).splitlines()
    assert listed[0].startswith("0  claude-code  Claude Code  ")
    assert listed[1].startswith(
        f"   claude-code  {REGIONS['claude-code'][0]}  find, walk, path, answer, why, remember"
    )
    assert [line.split("  ")[1] for line in listed if not line.startswith(" ")] == list(CLIENTS)


def test_client_add_is_idempotent(store_path: Path, tmp_path: Path) -> None:
    """Twice the same command: one client, the same key and slot, and a grant that still works."""
    home = tmp_path / "home"
    args = ("client", "add", "claude", "--display", "Claude", "--scope", str(SCOPES / "no-people.toml"))
    args += ("--store", str(store_path), "--home", str(home))
    first = run(*args, "--write")
    key = (home / "agents" / "claude.json").read_text()
    second = run(*args, "--write")
    assert first.splitlines()[0] == second.splitlines()[0]
    assert first.splitlines()[0].startswith("client claude  Claude  slot 0  ")
    assert "link" not in first
    assert (home / "agents" / "claude.json").read_text() == key
    assert client_file.load(Home(home)) == [client_file.Client("claude", "Claude", 0)]
    (grant,) = list_grants(Home(home))
    assert grant.agent == "claude"
    assert grant.can_write
    # Run again with a new display name and no --write: the same slot, and a read grant in place.
    run("client", "add", "claude", "--display", "Claude (desktop)", *args[5:])
    assert client_file.load(Home(home)) == [client_file.Client("claude", "Claude (desktop)", 0)]
    (grant,) = list_grants(Home(home))
    assert grant.tools == ("find", "walk", "path", "answer", "why")


def test_slots_fill_in_order_and_a_fifth_client_has_none(store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    common = ("--scope", str(SCOPES / "project-only.toml"), "--store", str(store_path), "--home", str(home))
    run("client", "add", "b", "--display", "B", "--slot", "2", *common)
    for name in ("a", "c", "d"):
        run("client", "add", name, "--display", name.upper(), *common)
    out = run("client", "add", "e", "--display", "E", *common)
    assert "no slot (all four are taken)" in out
    assert [(c.name, c.slot) for c in client_file.load(Home(home))] == [
        ("a", 0),
        ("c", 1),
        ("b", 2),
        ("d", 3),
        ("e", None),
    ]
    assert run("client", "list", "--home", str(home)).splitlines()[-2].startswith("-  e  E  ")


def test_bad_clients_are_refused_before_anything_is_made(store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    common = ("--scope", str(SCOPES / "project-only.toml"), "--store", str(store_path), "--home", str(home))
    run("client", "add", "a", "--display", "A", "--slot", "1", *common)
    assert "Slot 1 is A's (a)" in run("client", "add", "b", "--display", "B", "--slot", "1", *common, code=1)
    assert "slot is a whole number from 0 to 3" in run(
        "client", "add", "b", "--display", "B", "--slot", "4", *common, code=1
    )
    assert "1 to 40 characters" in run("client", "add", "b", "--display", " ", *common, code=1)
    assert "plain text" in run("client", "add", "b", "--display", "B‮", *common, code=1)
    assert "not a valid agent name" in run("client", "add", "B!", "--display", "B", *common, code=1)
    assert "must be positive" in run(
        "client", "add", "b", "--display", "B", "--ttl-days", "0", *common, code=1
    )
    assert not (home / "agents" / "b.json").exists()
    assert [c.name for c in client_file.load(Home(home))] == ["a"]


def test_an_empty_or_damaged_clients_file(tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    assert client_file.load(home) == []
    assert client_file.display_name(home, "claude") == "claude"
    assert "No clients yet" in run("client", "list", "--home", str(home.root))
    home.root.mkdir(parents=True)
    (home.root / "clients.json").write_text(
        json.dumps({"clients": [{"name": "a", "display": "A", "slot": 0}] * 2})
    )
    with pytest.raises(client_file.ClientError, match="listed twice"):
        client_file.load(home)
    assert client_file.display_name(home, "a") == "a"
    assert "listed twice" in run("client", "list", "--home", str(home.root), code=1)
    (home.root / "clients.json").write_text("{not json")
    with pytest.raises(client_file.ClientError, match="not a valid clients file"):
        client_file.load(home)


def test_grant_issue_write_adds_remember_and_says_so(store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    common = ("--scope", str(SCOPES / "no-people.toml"), "--store", str(store_path), "--home", str(home))
    read = run("grant", "issue", "--agent", "reader", *common)
    assert "tools" not in read
    write = run("grant", "issue", "--agent", "writer", "--write", *common)
    assert "tools  find, walk, path, answer, why, remember" in write
    by_agent = {g.agent: g for g in list_grants(Home(home))}
    assert _tool_patterns(by_agent["reader"]) == [READ_CAVEAT]
    assert _tool_patterns(by_agent["writer"]) == [WRITE_CAVEAT]


def _tool_patterns(grant: Grant) -> list[str]:
    return [str(c.params["pattern"]) for c in grant.token.caveats if c.kind.value == "tool_name"]
