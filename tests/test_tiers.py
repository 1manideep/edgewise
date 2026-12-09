"""The slow list (tests/slow_tests.txt) names real tests, once each, with the time that put them there.

A test that is renamed or removed would otherwise leave a stale entry behind, and the renamed test would
quietly join the fast tier. Checked by reading the test files, not by collecting them, so this stays fast.
"""

from __future__ import annotations

import ast
import re
from functools import cache
from pathlib import Path

import pytest

from tests.conftest import ROOT, SLOW_TESTS, is_slow, slow_entries

ENTRY = re.compile(r"^(tests/test_\w+\.py)(?:::(\w+))?(?:::(\w+))?(\[.+\])?$")


@cache
def defined(path: Path) -> frozenset[str]:
    """The test functions ``path`` defines, as ``name`` at module level and ``Class::name`` in a class."""
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.update(
                f"{node.name}::{f.name}"
                for f in node.body
                if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
            )
    return frozenset(names)


def test_every_entry_names_a_test_that_exists() -> None:
    entries = slow_entries()
    assert entries, "the slow list is empty"
    for entry in entries:
        found = ENTRY.match(entry)
        assert found, f"not a test id or a test file: {entry!r}"
        path = ROOT / found[1]
        assert path.is_file(), f"{entry}: no such file"
        if found[2]:
            name = "::".join(filter(None, (found[2], found[3])))
            assert name in defined(path), f"{entry}: {found[1]} defines no {name}"


def test_every_entry_is_listed_once_and_no_entry_covers_another() -> None:
    entries = slow_entries()
    assert len(entries) == len(set(entries)), sorted(e for e in entries if entries.count(e) > 1)
    for entry in entries:
        others = set(entries) - {entry}
        assert not is_slow(entry, others), f"{entry} is already covered by a wider entry"


def test_every_entry_carries_its_measured_seconds() -> None:
    for line in SLOW_TESTS.read_text().splitlines():
        entry, _, note = line.partition("#")
        if entry.strip():
            assert re.match(r"\s*\d+(\.\d+)? s\b", note), f"no measured time after {entry.strip()!r}"


@pytest.mark.parametrize(
    ("nodeid", "slow"),
    [
        ("tests/test_a.py::test_b", True),
        ("tests/test_a.py::test_b[x-1]", True),
        ("tests/test_a.py::test_c[only]", True),
        ("tests/test_a.py::test_c[other]", False),
        ("tests/test_d.py::Group::test_e", True),
        ("tests/test_a.py::test_bb", False),
        ("tests/test_f.py::test_g", False),
    ],
)
def test_an_entry_covers_its_cases_and_a_file_entry_covers_the_file(nodeid: str, slow: bool) -> None:
    entries = {"tests/test_a.py::test_b", "tests/test_a.py::test_c[only]", "tests/test_d.py"}
    assert is_slow(nodeid, entries) is slow
