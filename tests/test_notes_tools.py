"""The notes tools: glob, grep and read over one folder, and never a byte outside it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from edgewise.notes_tools import (
    GLOB_LIMIT,
    GREP_HEAD_LIMIT,
    LINE_CHARS,
    READ_LINES,
    RESULT_CHARS,
    NotesToolError,
    NotesTools,
    glob_matcher,
)

SECRET = "OUTSIDE-SECRET-7f3a"


@pytest.fixture
def notes(tmp_path: Path) -> NotesTools:
    """A small folder of notes, with a secret file beside it that no tool may reach."""
    root = tmp_path / "vault"
    files = {
        "QRY/tickets/QRY-1 Export times out.md": '---\nstatus: "open"\n---\n\n# QRY-1 Export times out\n\n'
        "Assigned to kit.\n\n## Links\n\n- ASSIGNED_TO -> [[Kit Lowmoor]] (kit)\n",
        "QRY/tickets/QRY-2 Export is slow.md": "# QRY-2 Export is slow\n\nAssigned to ana.\nexport export\n",
        "QRY/QRY Exports.md": "# QRY Exports\n\n- IN_PROJECT <- [[QRY-1 Export times out]]\n",
        "people/Kit Lowmoor.md": "# Kit Lowmoor (kit)\n\nHuman.\n",
        "LNT/docs/Offline sync.md": "# Offline sync\n\nThe app keeps a log of edits.\n",
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "secret.md").write_text(f"# Secret\n\n{SECRET}\n", encoding="utf-8")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "more.md").write_text(f"{SECRET}\n", encoding="utf-8")
    return NotesTools(root)


# list_files ---------------------------------------------------------------------------------------------


def test_list_files_globs_like_a_file_tool(notes: NotesTools) -> None:
    every = notes.list_files("**/*.md")
    assert every.text.splitlines() == [
        "LNT/docs/Offline sync.md",
        "QRY/QRY Exports.md",
        "QRY/tickets/QRY-1 Export times out.md",
        "QRY/tickets/QRY-2 Export is slow.md",
        "people/Kit Lowmoor.md",
    ]
    assert every.files == every.text.splitlines()
    assert notes.list_files("*.md").files == every.files  # no slash: file names in every folder
    assert notes.list_files("QRY/*").files == ["QRY/QRY Exports.md"]  # * stays in one folder
    assert notes.list_files("QRY/**").files == [
        "QRY/QRY Exports.md",
        "QRY/tickets/QRY-1 Export times out.md",
        "QRY/tickets/QRY-2 Export is slow.md",
    ]
    assert notes.list_files("qry-{1,2} *").files == [
        "QRY/tickets/QRY-1 Export times out.md",
        "QRY/tickets/QRY-2 Export is slow.md",
    ]  # braces, and no regard for case
    assert notes.list_files("QRY-? Export is *").files == ["QRY/tickets/QRY-2 Export is slow.md"]
    assert notes.list_files("QRY-[!2]*").files == ["QRY/tickets/QRY-1 Export times out.md"]
    assert notes.list_files("*.md", path="people").files == ["people/Kit Lowmoor.md"]
    assert notes.list_files("*.txt").text == "No files found"


def test_list_files_stops_at_its_limit(tmp_path: Path) -> None:
    root = tmp_path / "many"
    root.mkdir()
    for i in range(GLOB_LIMIT + 5):
        (root / f"note-{i:03d}.md").write_text("x\n", encoding="utf-8")
    found = NotesTools(root).list_files("*.md")
    assert len(found.files) == GLOB_LIMIT
    assert f"{GLOB_LIMIT + 5} files match" in found.text


def test_glob_patterns() -> None:
    assert glob_matcher("**/*.md").fullmatch("a.md")
    assert glob_matcher("**/*.md").fullmatch("a/b/c.md")
    assert not glob_matcher("a/*.md").fullmatch("a/b/c.md")
    assert glob_matcher("a/**/c.md").fullmatch("a/c.md")
    assert glob_matcher("{a,b/{c,d}}.md").fullmatch("b/d.md")
    assert glob_matcher("[ab]?.md").fullmatch("x/ak.md")
    with pytest.raises(NotesToolError):
        glob_matcher("  ")


# grep ---------------------------------------------------------------------------------------------------


def test_grep_lists_files_by_default(notes: NotesTools) -> None:
    found = notes.grep("Export")
    assert found.text.splitlines()[0] == "Found 3 files"
    assert found.files == [
        "QRY/QRY Exports.md",
        "QRY/tickets/QRY-1 Export times out.md",
        "QRY/tickets/QRY-2 Export is slow.md",
    ]
    assert notes.grep("export").files == ["QRY/tickets/QRY-2 Export is slow.md"]  # case matters
    assert len(notes.grep("export", case_insensitive=True).files) == 3
    assert notes.grep("Export", glob="QRY-1*").files == ["QRY/tickets/QRY-1 Export times out.md"]
    assert notes.grep("Export", path="QRY/tickets", head_limit=1).files == [
        "QRY/tickets/QRY-1 Export times out.md"
    ]
    assert "truncated at 1" in notes.grep("Export", head_limit=1).text
    assert notes.grep("nothing like this").text == "No files found"


def test_grep_shows_lines_with_numbers_and_context(notes: NotesTools) -> None:
    found = notes.grep("Assigned to", output_mode="content")
    assert found.text.splitlines() == [
        "QRY/tickets/QRY-1 Export times out.md:7:Assigned to kit.",
        "QRY/tickets/QRY-2 Export is slow.md:3:Assigned to ana.",
    ]
    assert found.lines == ["Assigned to kit.", "Assigned to ana."]
    around = notes.grep("Assigned to kit", output_mode="content", context=1)
    assert around.text.splitlines() == [
        "QRY/tickets/QRY-1 Export times out.md-6-",
        "QRY/tickets/QRY-1 Export times out.md:7:Assigned to kit.",
        "QRY/tickets/QRY-1 Export times out.md-8-",
    ]
    capped = notes.grep(".", output_mode="content", head_limit=2)
    assert capped.text.splitlines()[:2] == [
        "LNT/docs/Offline sync.md:1:# Offline sync",
        "LNT/docs/Offline sync.md:3:The app keeps a log of edits.",
    ]
    assert "truncated at 2 lines" in capped.text


def test_grep_counts(notes: NotesTools) -> None:
    found = notes.grep("export", output_mode="count", case_insensitive=True)
    assert found.text.splitlines() == [
        "Found 5 matching lines in 3 files",
        "QRY/QRY Exports.md:2",
        "QRY/tickets/QRY-1 Export times out.md:1",
        "QRY/tickets/QRY-2 Export is slow.md:2",
    ]


def test_grep_refuses_bad_arguments(notes: NotesTools) -> None:
    for kwargs in (
        {"output_mode": "lines"},
        {"context": -1},
        {"context": 99},
        {"head_limit": 0},
        {"head_limit": True},
    ):
        with pytest.raises(NotesToolError):
            notes.grep("x", **kwargs)  # type: ignore[arg-type]
    with pytest.raises(NotesToolError, match="invalid regular expression"):
        notes.grep("(")


def test_a_long_result_is_cut(tmp_path: Path) -> None:
    root = tmp_path / "long"
    root.mkdir()
    (root / "a.md").write_text("\n".join(f"line {i} " + "y" * 200 for i in range(400)) + "\n", "utf-8")
    found = NotesTools(root).grep("line", output_mode="content", head_limit=1000)
    assert len(found.text) <= RESULT_CHARS + 100
    assert found.text.endswith("Narrow the search.)")


# read_file ----------------------------------------------------------------------------------------------


def test_read_file_numbers_lines(notes: NotesTools) -> None:
    found = notes.read_file("people/Kit Lowmoor.md")
    assert found.text == "     1\t# Kit Lowmoor (kit)\n     2\t\n     3\tHuman."
    assert found.files == ["people/Kit Lowmoor.md"]
    part = notes.read_file("QRY/tickets/QRY-1 Export times out.md", offset=5, limit=3)
    assert part.text.splitlines()[:3] == [
        "     5\t# QRY-1 Export times out",
        "     6\t",
        "     7\tAssigned to kit.",
    ]
    assert "read on with offset 8" in part.text
    assert notes.read_file("/people/Kit Lowmoor.md").text == found.text  # / is the folder itself
    assert notes.read_file("QRY/../people/Kit Lowmoor.md").text == found.text


def test_read_file_limits(tmp_path: Path) -> None:
    root = tmp_path / "big"
    root.mkdir()
    (root / "big.md").write_text("\n".join(["z"] * (READ_LINES + 10)) + "\n", "utf-8")
    (root / "wide.md").write_text("z" * (LINE_CHARS + 50) + "\n", "utf-8")
    tools = NotesTools(root)
    lines = tools.read_file("big.md", limit=READ_LINES + 500).text.splitlines()
    assert len(lines) == READ_LINES + 1  # the last line says how to read on
    assert lines[-1] == f"(10 more lines: read on with offset {READ_LINES + 1}.)"
    assert tools.read_file("wide.md").text.endswith("z [line cut]")


def test_read_file_refusals(notes: NotesTools) -> None:
    with pytest.raises(NotesToolError, match="is a folder"):
        notes.read_file("QRY")
    with pytest.raises(NotesToolError, match="no such file"):
        notes.read_file("QRY/nothing.md")
    with pytest.raises(NotesToolError, match="past its end"):
        notes.read_file("people/Kit Lowmoor.md", offset=50)
    with pytest.raises(NotesToolError):
        notes.read_file("people/Kit Lowmoor.md", offset=0)
    with pytest.raises(NotesToolError):
        notes.read_file("")


# The guard ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "../secret.md",
        "../../secret.md",
        "QRY/../../secret.md",
        "/../secret.md",
        "./../outside/more.md",
        "..\\secret.md",
        "people/../../outside/more.md",
    ],
)
def test_no_path_climbs_out(notes: NotesTools, path: str) -> None:
    with pytest.raises(NotesToolError, match="outside the notes folder"):
        notes.read_file(path)
    with pytest.raises(NotesToolError, match="outside the notes folder"):
        notes.grep(SECRET, path=path)
    with pytest.raises(NotesToolError, match="outside the notes folder"):
        notes.list_files("*", path=path)


def test_an_absolute_path_is_read_inside_the_folder(notes: NotesTools, tmp_path: Path) -> None:
    with pytest.raises(NotesToolError, match="no such file"):
        notes.read_file(str(tmp_path / "secret.md"))
    with pytest.raises(NotesToolError, match="no such file"):
        notes.read_file("/etc/passwd")


def test_no_symbolic_link_leads_out(notes: NotesTools, tmp_path: Path) -> None:
    root = notes.root
    os.symlink(tmp_path / "secret.md", root / "people" / "Linked secret.md")
    os.symlink(tmp_path / "outside", root / "outside-folder")
    os.symlink(root / "people" / "Kit Lowmoor.md", root / "Inner link.md")  # even one that stays in
    for path in ("people/Linked secret.md", "outside-folder/more.md", "outside-folder", "Inner link.md"):
        with pytest.raises(NotesToolError, match="outside the notes folder"):
            notes.read_file(path)
    with pytest.raises(NotesToolError, match="outside the notes folder"):
        notes.grep(SECRET, path="outside-folder")
    assert notes.grep(SECRET).text == "No files found"  # the walk never follows a link
    assert notes.grep(SECRET, output_mode="content").text == "No matches found"
    listed = notes.list_files("**/*")
    assert not any("secret" in f.lower() or "outside" in f or "Inner" in f for f in listed.files)


def test_a_folder_reached_through_a_link_is_still_its_own_root(tmp_path: Path, notes: NotesTools) -> None:
    """The folder itself may sit behind a link (macOS /tmp is one); only links inside it are refused."""
    alias = tmp_path / "alias"
    os.symlink(notes.root, alias)
    tools = NotesTools(alias)
    assert tools.read_file("people/Kit Lowmoor.md").files == ["people/Kit Lowmoor.md"]
    with pytest.raises(NotesToolError, match="outside the notes folder"):
        tools.read_file("../secret.md")


def test_limits_are_close_to_claude_codes() -> None:
    assert (GLOB_LIMIT, GREP_HEAD_LIMIT, READ_LINES, LINE_CHARS, RESULT_CHARS) == (
        100,
        250,
        2000,
        2000,
        30_000,
    )
