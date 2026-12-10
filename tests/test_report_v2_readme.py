"""The bench v2 tables: written by ``edgewise bench report-v2 SET --update-readme`` from the counted test
sets' committed metrics-v2.json, the same bytes on every run, and equal to the numbers checked by hand
against each set's report.md. The README holds the headline (``top``) block; docs/results.md holds the
other four, written by the same command with ``--readme docs/results.md``."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from edgewise.bench.report_v2 import (
    README_V2_BLOCKS,
    readme_v2_blocks,
    readme_v2_markers,
    update_readme_v2,
)

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results"
README = ROOT / "README.md"
RESULTS_PAGE = ROOT / "docs" / "results.md"
# Where each block sits: the README keeps the headline table, docs/results.md every other table.
HOLDERS = {README: ["top"], RESULTS_PAGE: ["main", "hops", "haiku", "notes"]}
GOLDEN = Path(__file__).resolve().parent / "golden" / "report_v2_readme.md"
PRIMARY = "counted-test-2026-12-03"

# The top table, checked by hand on Dec 4 2026 against counted-test-2026-12-03: correct answers and
# input tokens from report.md section 2, private items per run from section 7. The same numbers as
# before the arms got plain names; the worst-question and seconds columns moved to the full table.
TOP_BY_HAND = [
    "| **P. Brief in prompt (hook)** | **56** | **401** | **0, 0, 0** |",
    "| **E. Brief tool** | **55** (55 to 57) | **1,916** | **0, 0, 0** |",
    "| A. Search and read | 51 (49 to 53) | 5,547 | 103, 102, 104 |",
    "| R. Relate MCP | 55 (54 to 58) | 10,370 | 17, 16, 16 |",
]


def _joined(blocks: dict[str, str]) -> str:
    return "\n\n".join(blocks[name] for name in README_V2_BLOCKS) + "\n"


def _readme_with_markers(path: Path) -> Path:
    path.write_text(
        "# x\n\n"
        + "\n\n".join("\nold\n".join(readme_v2_markers(name)) for name in README_V2_BLOCKS)
        + "\n\nafter\n",
        encoding="utf-8",
    )
    return path


def test_the_blocks_equal_the_golden_file() -> None:
    assert _joined(readme_v2_blocks(RESULTS)) == GOLDEN.read_text(encoding="utf-8")


def test_the_readme_and_the_results_page_hold_every_block_as_generated() -> None:
    blocks = readme_v2_blocks(RESULTS)
    assert sorted(n for names in HOLDERS.values() for n in names) == sorted(README_V2_BLOCKS)
    for page, names in HOLDERS.items():
        text = page.read_text(encoding="utf-8")
        for name in names:
            assert blocks[name] in text, f"{page.name}'s {name} block is stale: run report-v2 --update-readme"
        for other in set(README_V2_BLOCKS) - set(names):
            assert readme_v2_markers(other)[0] not in text, f"{page.name} holds a second {other} block"


def test_the_top_table_is_what_was_checked_by_hand() -> None:
    lines = readme_v2_blocks(RESULTS)["top"].splitlines()
    assert f"bench/results/{PRIMARY}/metrics-v2.json" in lines[1]
    assert [line for line in lines if line.startswith("| ") and "---" not in line][1:] == TOP_BY_HAND


def test_each_block_names_its_set() -> None:
    blocks = readme_v2_blocks(RESULTS)
    assert all(f"/{PRIMARY}/" in blocks[name] for name in ("top", "main", "hops"))
    assert "/counted-test-haiku-2026-12-03/" in blocks["haiku"]
    assert "/counted-test-notes-2026-12-03/" in blocks["notes"]


@pytest.mark.parametrize("page", sorted(HOLDERS), ids=lambda p: p.name)
def test_running_it_twice_changes_nothing(tmp_path: Path, page: Path) -> None:
    copy = tmp_path / page.name
    shutil.copy(page, copy)
    before = copy.read_bytes()
    assert update_readme_v2(copy, RESULTS) == HOLDERS[page]
    assert copy.read_bytes() == before  # the committed page is already what the sets give
    update_readme_v2(copy, RESULTS)
    assert copy.read_bytes() == before


def test_it_replaces_old_text_and_keeps_the_rest(tmp_path: Path) -> None:
    readme = _readme_with_markers(tmp_path / "README.md")
    update_readme_v2(readme, RESULTS)
    text = readme.read_text(encoding="utf-8")
    assert "old" not in text
    assert text.startswith("# x\n")
    assert text.endswith("\nafter\n")
    for block in readme_v2_blocks(RESULTS).values():
        assert block in text


def test_a_readme_without_markers_is_refused(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no bench v2 block"):
        update_readme_v2(readme, RESULTS)
    assert readme.read_text(encoding="utf-8") == "# x\n"


def _copy_set(dest: Path, kind: str) -> None:
    """The counted set's manifest and scores only, with ``kind`` in the manifest."""
    dest.mkdir(parents=True)
    meta = json.loads((RESULTS / PRIMARY / "manifest.json").read_text(encoding="utf-8"))
    meta["kind"] = kind
    (dest / "manifest.json").write_text(json.dumps(meta), encoding="utf-8")
    shutil.copy(RESULTS / PRIMARY / "metrics-v2.json", dest / "metrics-v2.json")


def test_only_counted_sets_fill_the_tables(tmp_path: Path) -> None:
    _copy_set(tmp_path / "a-pilot", "pilot")
    blocks = readme_v2_blocks(tmp_path)
    assert all("No counted test set for this table yet." in b for b in blocks.values())
    _copy_set(tmp_path / "b-counted", "counted")
    top = readme_v2_blocks(tmp_path)["top"]
    assert top == readme_v2_blocks(RESULTS)["top"].replace(PRIMARY, "b-counted")


def test_a_set_with_other_questions_than_test_is_left_out(tmp_path: Path) -> None:
    _copy_set(tmp_path / "c-counted", "counted")
    metrics = tmp_path / "c-counted" / "metrics-v2.json"
    rows = json.loads(metrics.read_text(encoding="utf-8"))
    rows[0]["set"] = "sealed"
    metrics.write_text(json.dumps(rows), encoding="utf-8")
    assert "No counted test set" in readme_v2_blocks(tmp_path)["top"]
