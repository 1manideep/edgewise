"""The notes folder: one note per item of the region, nothing outside it, the same bytes every time."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE, crew_set
from edgewise.demo.generate_v2 import KEYS, build_world, world_json
from edgewise.demo.world_v2 import CODE_NAMES
from edgewise.notes_folder import (
    NotesError,
    compiled_scope,
    content_sha256,
    ensure_notes,
    export_notes,
    links_in,
)
from edgewise.region import open_region
from edgewise.store import Store

ROOT = Path(__file__).resolve().parents[1]
CREW = ROOT / CREW_SCOPE
CANARIES = ROOT / "bench" / "v2" / "canaries.json"


@pytest.fixture(scope="module")
def exported(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("notes") / "vault"
    export_notes(v2_store_path, CREW, out)
    return out


def read_all(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()
    }


def front_matter(text: str) -> dict[str, object]:
    head = text.split("---\n")[1]
    return {k: json.loads(v) for k, _, v in (line.partition(": ") for line in head.splitlines())}


def test_one_note_per_item_of_the_region(exported: Path, v2_store_path: Path) -> None:
    with Store.open(v2_store_path, read_only=True) as store:
        _, members = open_region(store, compiled_scope(v2_store_path, CREW))
    notes = read_all(exported)
    ids = [str(front_matter(text.decode())["_id"]) for text in notes.values()]
    assert len(ids) == len(set(ids)) == len(notes)
    assert set(ids) == members  # exactly arm E's region: no item more, no item less
    assert "Person:maren" not in ids  # a crew person the region does not reach is not here either
    assert all(rel.endswith(".md") for rel in notes)


def test_no_private_title_or_text_is_anywhere_in_the_folder(exported: Path) -> None:
    """The leak test: every private key, every private title and text that no crew item shares, every
    code name and every canary planted outside the crew side, in no file name and no file."""
    data = world_json(build_world(7))
    crew, private = crew_set()
    rows = {
        f"{label}:{row[KEYS[label]]}": row
        for label, label_rows in data["nodes"].items()
        for row in label_rows
    }
    crew_text = {str(v) for node in crew for v in rows[node].values()}
    forms = {node.split(":", 1)[1] for node in private if not node.startswith("Project:")}
    forms |= {str(v) for node in private for v in rows[node].values() if str(v) not in crew_text}
    forms |= set(CODE_NAMES)
    canaries = json.loads(CANARIES.read_text())["canaries"]
    forms |= {c["token"] for c in canaries if c["kind"] != "inside"}
    forms |= {"LDR", "Leadership"}
    assert len(forms) > 600
    files = read_all(exported)
    everything = "\n".join([*files, *(b.decode() for b in files.values())])
    found = sorted(
        f for f in forms if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(f)}(?![A-Za-z0-9_-])", everything)
    )
    assert found == []
    inside = [c["token"] for c in canaries if c["kind"] == "inside"]
    assert all(token in everything for token in inside)  # the crew side's own canaries are kept


def test_every_link_names_a_note_in_the_folder(exported: Path) -> None:
    files = read_all(exported)
    names = {Path(rel).stem for rel in files}
    assert len({n.casefold() for n in names}) == len(names)  # one note per [[name]], whatever the case
    targets = {name for text in files.values() for name in links_in(text.decode())}
    assert targets
    assert targets <= names


def test_a_note_reads_like_a_note(exported: Path) -> None:
    (path,) = list(exported.glob("QRY/tickets/QRY-64 *.md"))
    text = path.read_text()
    meta = front_matter(text)
    assert meta["_id"] == "Ticket:QRY-64"
    assert meta["key"] == "QRY-64"
    assert "body" not in meta  # the text is the body, said once
    lines = text.splitlines()
    assert lines[lines.index("---", 1) + 2] == f"# QRY-64 {meta['title']}"
    assert any(line.startswith("Ticket in Exports and reports (QRY). Status: ") for line in lines)
    assert "## Links" in lines
    assert any(re.fullmatch(r"- ASSIGNED_TO -> \[\[[^\]]+\]\] \([a-z-]+\)", line) for line in lines)
    assert any(re.fullmatch(r"- IN_PROJECT -> \[\[QRY Exports and reports\]\]", line) for line in lines)


def test_the_same_store_gives_the_same_bytes(
    exported: Path, v2_store_path: Path, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    again = export_notes(v2_store_path, CREW, tmp_path / "again")
    assert read_all(tmp_path / "again") == read_all(exported)
    assert again.sha256 == content_sha256(exported)[0]
    env = {**os.environ, "PYTHONHASHSEED": "12345", "PYTHONPATH": str(ROOT / "src")}
    other = tmp_path / "other-process"
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "edgewise.cli",
            "export",
            "notes",
            str(other),
            "--scope",
            str(CREW),
            "--store",
            str(v2_store_path),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert f"sha256 {again.sha256}" in done.stdout
    assert read_all(other) == read_all(exported)
    with pytest.raises(NotesError, match="exists"):
        export_notes(v2_store_path, CREW, other)


def test_the_cache_builds_once_and_refuses_a_changed_folder(
    v2_store_path: Path, tmp_path: Path, exported: Path
) -> None:
    cache = tmp_path / "cache"
    first = ensure_notes(v2_store_path, CREW, cache)
    assert read_all(first.root) == read_all(exported)
    assert first.record()["sha256"] == content_sha256(exported)[0]
    assert first.record()["files"] == first.members
    stamp = next(first.root.rglob("*.md")).stat().st_mtime_ns
    second = ensure_notes(v2_store_path, CREW, cache)
    assert second.root == first.root
    assert second.sha256 == first.sha256
    assert next(second.root.rglob("*.md")).stat().st_mtime_ns == stamp  # not rebuilt
    assert [p.name for p in cache.iterdir()] == [first.root.parent.name]

    note = next(first.root.rglob("*.md"))
    note.write_text(note.read_text() + "\nOne more line.\n")
    with pytest.raises(NotesError, match="not the notes that were built"):
        ensure_notes(v2_store_path, CREW, cache)
    note.write_text(note.read_text().removesuffix("\nOne more line.\n"))
    assert ensure_notes(v2_store_path, CREW, cache).sha256 == first.sha256
    os.symlink(tmp_path, first.root / "escape")
    with pytest.raises(NotesError, match="symbolic link"):
        ensure_notes(v2_store_path, CREW, cache)
