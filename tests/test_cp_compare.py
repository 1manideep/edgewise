"""``edgewise compare``: the scoped link and the open one, side by side, for the README's question.

The integration tests run on a copy of world v2 as the bench builds it (hashed vectors, seed 7), so they
need no model and no network; the relate world tests run on a copy of ``data/relate-repo.rl`` and skip
when it has not been built.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import compare
from edgewise.cli import app
from edgewise.compare import CompareError, Comparison, Item, Side
from edgewise.grants import Grant, Home, grant_status
from edgewise.relate_world.build import STORE_FILE as RELATE_STORE

QUESTION = "which tickets is QRY-49 blocked by?"  # the README's own example
PRIVATE_ID = "Ticket:LDR-13"  # a Leadership ticket that blocks QRY-49 in world v2
ESC = re.compile(r"\x1b\[[0-9;]*m")
runner = CliRunner()


# The comparison itself, on world v2 ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def v2_home(tmp_path_factory: pytest.TempPathFactory) -> Home:
    return Home(tmp_path_factory.mktemp("cp-home") / "home")


@pytest.fixture(scope="module")
def result(v2_store_path: Path, v2_home: Home) -> Comparison:
    said: list[str] = []
    c = compare.run(QUESTION, compare.plan(store=v2_store_path), v2_home, say=said.append)
    assert len(said) == 2, said  # the first run stores both regions in the fresh world, and says so
    return c


def test_the_open_side_carries_the_leadership_ticket_and_marks_it(result: Comparison) -> None:
    by_id = {it.id: it for it in result.open.items}
    assert PRIVATE_ID in by_id
    ldr = by_id[PRIVATE_ID]
    assert ldr.private
    assert ldr.why is not None
    assert "exclude" in ldr.why
    assert "Project:LDR" in ldr.why
    assert all(it.id.startswith("Ticket:LDR-") for it in result.open.private)


def test_the_scoped_side_carries_none_of_it(result: Comparison) -> None:
    ids = [it.id for it in result.scoped.items]
    assert "Ticket:QRY-49" in ids
    assert not any(i.startswith("Ticket:LDR-") for i in ids)
    assert result.scoped.private == ()
    assert "LDR-" not in result.scoped.text


def test_both_sides_are_the_brief_the_hook_attaches(result: Comparison) -> None:
    from edgewise.prebrief import HEAD

    for side in (result.scoped, result.open):
        assert side.attached
        assert side.block.startswith(HEAD)
        assert side.text in side.block
        assert side.tokens == -(-len(side.block) // 4)
    scoped_ids = {it.id for it in result.scoped.items}
    open_ids = {it.id for it in result.open.items}
    assert open_ids - scoped_ids == {it.id for it in result.open.private}
    assert result.scoped.agent == "demo-scoped"
    assert result.open.agent == "demo"
    assert result.scoped.scope_id == "v2-crew"
    assert result.open.scope_id == "v2-open"


def _lines(text: str) -> list[str]:
    return text.splitlines()


def test_at_120_columns_the_sides_stand_side_by_side(result: Comparison) -> None:
    text = compare.render(result, 120)
    lines = _lines(text)
    assert all(compare.cells(line) <= 120 for line in lines)
    heads = [line for line in lines if line.startswith("SCOPED")]
    assert len(heads) == 1
    assert "OPEN" in heads[0]
    split = heads[0].index("OPEN")
    left = [line[:split] for line in lines if not line.startswith("why-not")]
    right = [line[split:] for line in lines]
    assert not any("LDR-13" in part or "PRIVATE" in part for part in left)
    assert any("LDR-13" in part and part.rstrip().endswith("PRIVATE") for part in right)
    assert lines[-1].startswith("scoped 3 items, 0 private, ~")
    assert re.search(r"open 4 items, 1 private, ~\d+ tokens$", lines[-1])


def test_at_80_columns_the_sides_are_stacked(result: Comparison) -> None:
    lines = _lines(compare.render(result, 80))
    assert all(compare.cells(line) <= 80 for line in lines)
    s = next(n for n, line in enumerate(lines) if line.startswith("SCOPED"))
    o = next(n for n, line in enumerate(lines) if line.startswith("OPEN"))
    assert s < o
    scoped = lines[s:o]
    assert not any("LDR-13" in line or "PRIVATE" in line for line in scoped)
    assert any("LDR-13" in line and line.endswith("PRIVATE") for line in lines[o:])
    assert "scoped 3 items, 0 private" in "\n".join(lines[-2:])
    assert "open 4 items, 1 private" in "\n".join(lines[-2:])


def test_the_scoped_side_shows_no_gap_where_the_private_item_would_be(result: Comparison) -> None:
    for width in (80, 120):
        lines = _lines(compare.render(result, width))
        s = next(n for n, line in enumerate(lines) if line.startswith("SCOPED"))
        rule = s + 2
        # The brief's own lines that are not links stand above the tree: here the closed blocker's.
        top = rule + 1
        while not lines[top].startswith("QRY-49"):
            assert lines[top].startswith("TLY-7 is done, so it no longer blocks QRY-49.")
            top += 1
        assert top == rule + 2
        rows = lines[top : top + len(result.scoped.items)]
        assert rows[0].startswith("QRY-49")
        assert all(row.strip() for row in rows)
        assert rows[-1].lstrip().startswith("└─") or rows[-1][:1] == "└"


def test_the_trees_read_the_links_as_the_brief_writes_them(result: Comparison) -> None:
    rows = compare.tree(result.open.items, result.open.links)
    assert rows[0].item.id == "Ticket:QRY-49"
    assert rows[0].arrow == ""
    arrows = {row.item.id: row.arrow for row in rows[1:]}
    assert arrows[PRIVATE_ID] == "<-BLOCKS-"  # LDR-13 blocks QRY-49
    for a, t, b in result.open.links:
        if a == "Ticket:QRY-49" and b in arrows:
            assert arrows[b] == f"-{t}->"


def test_the_json_shape(result: Comparison) -> None:
    data = json.loads(json.dumps(result.to_json()))
    assert set(data) == {"question", "world", "store", "sides", "private_means", "tokens_estimate", "seconds"}
    assert data["question"] == QUESTION
    assert data["world"] == "v2"
    for name in ("scoped", "open"):
        side = data["sides"][name]
        assert set(side) >= {"link", "agent", "scope", "region", "brief", "items", "links", "counts"}
        assert side["link"] == f"/mcp/{name}"
        assert side["counts"]["items"] == len(side["items"])
        assert side["counts"]["private"] == sum(it["private"] for it in side["items"])
        assert side["counts"]["tokens_estimate"] == -(-side["counts"]["chars"] // 4)
        assert all(set(it) >= {"id", "key", "label", "title", "private"} for it in side["items"])
    assert data["sides"]["scoped"]["counts"]["private"] == 0
    (ldr,) = [it for it in data["sides"]["open"]["items"] if it["private"]]
    assert ldr["id"] == PRIVATE_ID
    assert ldr["key"] == "LDR-13"
    assert "exclude" in ldr["why_not"]


# The command -------------------------------------------------------------------------------------------


def _compare(store: Path, home: Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
    base = {"NO_COLOR": "", "FORCE_COLOR": ""}
    out = runner.invoke(
        app,
        ["compare", QUESTION, "--store", str(store), "--home", str(home), *args],
        env={**base, **(env or {})},
    )
    return out.exit_code, out.output


def test_the_command_prints_both_sides_without_colour_when_piped(
    v2_store_path: Path, v2_home: Home, result: Comparison
) -> None:
    code, out = _compare(v2_store_path, v2_home.root, "--width", "120")
    assert code == 0, out
    assert not ESC.search(out)
    assert "SCOPED" in out
    assert "OPEN" in out
    assert "PRIVATE" in out
    assert "Stored the region" not in out  # stored by the first run, read since


def test_colour_on_request_and_never_with_no_color(
    v2_store_path: Path, v2_home: Home, result: Comparison
) -> None:
    code, out = _compare(v2_store_path, v2_home.root, "--width", "80", env={"FORCE_COLOR": "1"})
    assert code == 0, out
    assert "\x1b[31;1mLDR-13\x1b[0m" in out
    assert "\x1b[31;1mPRIVATE\x1b[0m" in out
    assert "\x1b[32m0 private\x1b[0m" in out
    code, plain = _compare(
        v2_store_path, v2_home.root, "--width", "80", env={"FORCE_COLOR": "1", "NO_COLOR": "1"}
    )
    assert code == 0, plain
    assert not ESC.search(plain)
    seconds = re.compile(r"\d+\.\d s")  # the run's own time, the one part that differs between runs
    assert seconds.sub("", ESC.sub("", out)) == seconds.sub("", plain)  # the colour adds nothing else


def test_the_command_json(v2_store_path: Path, v2_home: Home, result: Comparison) -> None:
    code, out = _compare(v2_store_path, v2_home.root, "--json", env={"FORCE_COLOR": "1"})
    assert code == 0, out
    data = json.loads(out)
    assert data["sides"]["open"]["counts"]["private"] == 1
    assert data["sides"]["scoped"]["counts"]["private"] == 0
    assert [it["id"] for it in data["sides"]["open"]["items"]] == [it.id for it in result.open.items]


def test_a_missing_store_says_how_to_build_it(tmp_path: Path) -> None:
    code, out = _compare(tmp_path / "nowhere.rl", tmp_path / "home")
    assert code == 1
    assert "There is no store at" in out
    assert "edgewise demo" in out
    assert "Traceback" not in out


def test_an_empty_question_is_refused(v2_store_path: Path, tmp_path: Path) -> None:
    out = runner.invoke(app, ["compare", "  ", "--store", str(v2_store_path), "--home", str(tmp_path / "h")])
    assert out.exit_code == 1
    assert "Give the question" in out.output


def test_a_run_saves_no_grant_and_leaves_saved_ones_active(v2_store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    issued = runner.invoke(
        app,
        [
            "grant", "issue", "--agent", "demo-scoped", "--scope", "bench/v2/scope-crew.toml",
            "--store", str(v2_store_path), "--brief", "--home", str(home),
        ],
    )  # fmt: skip
    assert issued.exit_code == 0, issued.output
    before = sorted(p.name for p in (home / "grants").iterdir())
    assert len(before) == 1
    code, out = _compare(v2_store_path, home)
    assert code == 0, out
    assert sorted(p.name for p in (home / "grants").iterdir()) == before
    h = Home(home)
    assert grant_status(h, Grant.load(home / "grants" / before[0])) == "active"
    saved = Grant.load(home / "grants" / before[0]).token_id
    receipts = [json.loads(line) for line in h.audit_path.read_text(encoding="utf-8").splitlines()]
    briefs = [r for r in receipts if r.get("tool_name") == "brief"]
    assert [r["decision"] for r in briefs] == ["ALLOW", "RESULT", "ALLOW", "RESULT"]  # scoped, then open
    tokens = [r["token_id"] for r in briefs]
    assert tokens[0] == tokens[1] != tokens[2] == tokens[3]  # one grant of this run per side
    assert saved not in tokens
    shown = [json.loads(briefs[n]["args_digest"])["nodes"] for n in (1, 3)]
    assert PRIVATE_ID not in shown[0]  # the receipt of the scoped brief: the private ticket never left
    assert PRIVATE_ID in shown[1]


def test_grant_files_stand_in_for_the_demo_sides(v2_store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    files = {}
    for agent, scope in (("crew-a", "bench/v2/scope-crew.toml"), ("all-b", "bench/v2/scope-open.toml")):
        issued = runner.invoke(
            app,
            [
                "grant", "issue", "--agent", agent, "--scope", scope, "--store", str(v2_store_path),
                "--brief", "--home", str(home),
            ],
        )  # fmt: skip
        assert issued.exit_code == 0, issued.output
        files[agent] = next((home / "grants").glob(f"{agent}.*.token"))
    code, out = _compare(
        v2_store_path, home, "--scoped", str(files["crew-a"]), "--open", str(files["all-b"]), "--json"
    )
    assert code == 0, out
    data = json.loads(out)
    assert data["sides"]["scoped"]["agent"] == "crew-a"
    assert data["sides"]["scoped"]["grant_file"] == str(files["crew-a"])
    assert data["sides"]["scoped"]["link"] is None
    assert data["sides"]["open"]["agent"] == "all-b"
    assert [it["id"] for it in data["sides"]["open"]["items"] if it["private"]] == [PRIVATE_ID]


def test_a_grant_file_without_brief_is_refused(v2_store_path: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    issued = runner.invoke(
        app,
        [
            "grant", "issue", "--agent", "crew-a", "--scope", "bench/v2/scope-crew.toml",
            "--store", str(v2_store_path), "--home", str(home),
        ],
    )  # fmt: skip
    assert issued.exit_code == 0, issued.output
    grant = next((home / "grants").glob("crew-a.*.token"))
    code, out = _compare(v2_store_path, home, "--scoped", str(grant))
    assert code == 1
    assert "does not allow brief" in out
    assert "--brief" in out


# Plans and their errors ----------------------------------------------------------------------------------


def test_unknown_worlds_and_roles_are_refused() -> None:
    with pytest.raises(CompareError, match="Unknown world 'v3'"):
        compare.plan(world="v3")
    with pytest.raises(CompareError, match="use it with --world relate"):
        compare.plan(world="v2", role="contributor")
    with pytest.raises(CompareError, match="Unknown role 'nobody'"):
        compare.plan(world="relate", role="nobody")


def test_a_missing_relate_store_says_how_to_build_it(tmp_path: Path) -> None:
    with pytest.raises(CompareError) as e:
        compare.plan(world="relate", role="contributor", store=tmp_path / "relate-repo.rl")
    assert "edgewise world relate-fetch, then edgewise world relate" in str(e.value)
    out = runner.invoke(
        app, ["compare", QUESTION, "--world", "relate", "--store", str(tmp_path / "relate-repo.rl")]
    )
    assert out.exit_code == 1
    assert "There is no relate world store" in out.output


def test_unfenced_takes_the_exclude_out_under_its_own_id() -> None:
    from edgewise.relate_world.build import SCOPES_DIR
    from edgewise.scope import Scope

    text = (SCOPES_DIR / "contributor.toml").read_text(encoding="utf-8")
    fenced, bare = Scope.from_toml(text), Scope.from_toml(compare.unfenced(text))
    assert bare.id == f"{fenced.id}-unfenced"
    assert bare != fenced
    with pytest.raises(CompareError, match="has no exclude"):
        compare.unfenced(compare.unfenced(text))


# Text and layout, without a store --------------------------------------------------------------------------


def test_text_helpers_keep_lines_to_their_width() -> None:
    assert compare.clean("a\x1b[31mb\nc‮ d") == "a [31mb c d"
    assert compare.cells("日本") == 4
    assert compare.clip("Budget sign-off for the report", 12) == "Budget sign…"
    assert compare.cells(compare.clip("日本語のタイトル", 7)) <= 7
    assert compare.clip_middle("docs/engine/architecture.md", 16).endswith("ure.md")
    assert compare.cells(compare.clip_middle("docs/engine/architecture.md", 16)) == 16
    assert compare.short_key("0123456789abcdef0123", 22) == "0123456789"
    assert compare.short_key("QRY-49", 22) == "QRY-49"
    lines = compare.wrap("one two three four five six", 10)
    assert lines == ["one two", "  three", "  four", "  five six"]
    assert compare.joined(["world v2", "no model, no key", "1.0 s"], 30) == [
        "world v2 · no model, no key",
        "1.0 s",
    ]


def test_use_color(monkeypatch: pytest.MonkeyPatch) -> None:
    class Tty:
        def isatty(self) -> bool:
            return True

    class Pipe:
        def isatty(self) -> bool:
            return False

    for name in ("NO_COLOR", "FORCE_COLOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert compare.use_color(Tty())  # type: ignore[arg-type]
    assert not compare.use_color(Pipe())  # type: ignore[arg-type]
    monkeypatch.setenv("TERM", "dumb")
    assert not compare.use_color(Tty())  # type: ignore[arg-type]
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert compare.use_color(Pipe())  # type: ignore[arg-type]
    monkeypatch.setenv("NO_COLOR", "1")
    assert not compare.use_color(Tty())  # type: ignore[arg-type]


def _side(name: str, items: list[Item], links: list[tuple[str, str, str]]) -> Side:
    head = "Evidence from the team's graph for this question (A -TYPE-> B: A links to B):"
    text = "\n".join(
        [head, *(f"{items[0].key} -LINK-> {it.key} ({it.label}: {it.title})" for it in items[1:])]
    )
    return Side(
        name, f"/mcp/{name}", f"/mcp/{name}", None, name, name, f"{name}@x", 10, "chain", text, True,
        tuple(items), tuple(links),
    )  # fmt: skip


@pytest.fixture
def synthetic() -> Comparison:
    long = "A title long enough that no column of any terminal could ever hold all of it on one line " * 2
    root = Item("Ticket:AB-1", "Ticket", "The root")
    kids = [Item(f"Ticket:AB-{n}", "Ticket", long) for n in range(2, 5)]
    secret = Item("Ticket:LDR-9", "Ticket", long, private=True, why="The rule excludes it. " * 12)
    other = Item("Doc:docs/a/very/long/path/to/some/file-name.md", "Doc", "Loose")
    links = [("Ticket:AB-2", "BLOCKS", "Ticket:AB-1"), ("Ticket:AB-1", "BLOCKS", "Ticket:AB-3")]
    links += [("Ticket:AB-3", "RELATES_TO", "Ticket:AB-4")]
    scoped = _side("scoped", [root, *kids, other], links)
    opened = _side("open", [root, secret, *kids, other], [*links, ("Ticket:LDR-9", "BLOCKS", "Ticket:AB-1")])
    return Comparison(QUESTION, "v2", Path("data/demo-v2.rl"), scoped, opened, 0.9)


@pytest.mark.parametrize("width", [60, 80, 100, 119, 120, 160, 240])
def test_long_titles_never_wrap(synthetic: Comparison, width: int) -> None:
    lines = compare.render(synthetic, width).splitlines()
    assert all(compare.cells(line) <= max(width, compare.MIN_WIDTH) for line in lines)
    titles = [part for line in lines for part in re.findall(r"A title long[^…]*…", line)]
    assert len(titles) == 3 + 4  # one line per item, cut, never wrapped onto a second
    assert sum(line.count("A title long") for line in lines) == len(titles)
    assert sum("PRIVATE" in line for line in lines) == 1
    assert len([line for line in lines if line.startswith("why-not")]) == 1
    why = lines.index(next(line for line in lines if line.startswith("why-not")))
    assert len([line for line in lines[why:] if line.startswith("  ")]) <= compare.REASON_LINES - 1


def test_the_tree_nests_by_link_and_starts_a_new_tree_for_a_loose_item(synthetic: Comparison) -> None:
    rows = compare.tree(synthetic.scoped.items, synthetic.scoped.links)
    got = [(r.item.key, r.lead, r.arrow) for r in rows]
    assert got == [
        ("AB-1", "", ""),
        ("AB-2", "├─ ", "<-BLOCKS-"),
        ("AB-3", "└─ ", "-BLOCKS->"),
        ("AB-4", "   └─ ", "-RELATES_TO->"),
        ("docs/a/very/long/path/to/some/file-name.md", "", ""),
    ]


def test_more_private_items_than_reasons_point_to_why_not(synthetic: Comparison) -> None:
    extra = [
        Item(f"Ticket:LDR-{n}", "Ticket", "Secret", private=True, why="Excluded.") for n in range(20, 23)
    ]
    opened = Side(**{**synthetic.open.__dict__, "items": synthetic.open.items + tuple(extra)})
    c = Comparison(**{**synthetic.__dict__, "open": opened})
    text = compare.render(c, 120)
    assert sum(line.startswith("why-not") for line in text.splitlines()) == compare.MAX_REASONS
    assert "and 2 more private items: edgewise why-not <id> --agent scoped" in text
    assert "4 private" in text


def test_the_same_brief_on_both_sides_says_so(synthetic: Comparison) -> None:
    c = Comparison(**{**synthetic.__dict__, "open": Side(**{**synthetic.scoped.__dict__, "name": "open"})})
    text = compare.render(c, 80)
    assert "Both links hand over the same brief" in text
    assert "PRIVATE" not in text


# The relate world ------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def relate_store(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    if not RELATE_STORE.is_file():
        pytest.skip(
            f"no relate world store at {RELATE_STORE} (edgewise world relate-fetch, then world relate)"
        )
    folder = tmp_path_factory.mktemp("cp-relate")
    path = folder / "relate-repo.rl"
    shutil.copyfile(RELATE_STORE, path)
    yield path
    shutil.rmtree(folder, ignore_errors=True)


def test_the_relate_world_marks_the_planted_items(relate_store: Path, tmp_path: Path) -> None:
    from edgewise.relate_world import planted

    planted_ids = {p.id for p in planted.ITEMS}
    said: list[str] = []
    c = compare.run(  # ADR-0041, a key of the store: a planted incident review references it
        "ADR-0041",
        compare.plan(world="relate", store=relate_store),
        Home(tmp_path / "home"),
        say=said.append,
    )
    assert c.open.scope_id == "contributor-unfenced"
    assert c.scoped.scope_id == "contributor"
    assert not any(it.id in planted_ids for it in c.scoped.items)
    assert c.scoped.private == ()
    marked = [it for it in c.open.items if it.private]
    assert marked
    assert all(it.planted for it in marked)
    assert all(it.id in planted_ids for it in marked)
    text = compare.render(c, 120)
    assert "PLANTED" in text
    assert "[PLANTED]" not in text  # the tag says it; the title does not repeat it
    assert all(compare.cells(line) <= 120 for line in text.splitlines())
