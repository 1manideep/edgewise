"""Empty means identical: the lifecycle spec's regression guarantee (section 14), checked on every run.

``scripts/freeze_brief_digests.py`` froze, at a3d0bb5, the digests of what Edgewise hands an agent:
arm P's attached text for each DEV question, the same brief under the open scope, every call the
golden-file test makes (on the demo world and, with the DEV questions, on world v2), briefs on the demo
world under every golden scope, the published tool lists and instructions, world v2's graph digest,
every region id and members digest, the notes folder fingerprint, every export's content, the shape of
every receipt, and every existing golden file. This module recomputes all of it on today's code. With no
lifecycle facts, no rules, no pins, lenses or shortcuts and path memory off, nothing may differ.

A failure names the section and the question index or call number, never question text. A real
change to what agents read is not fixed here: no existing golden file is rewritten, and the frozen
digests stand for the counted bench of Dec 3.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.conftest import ROOT

GOLDEN = Path(__file__).with_name("golden")


def _load_freeze() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "freeze_brief_digests", ROOT / "scripts" / "freeze_brief_digests.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("freeze_brief_digests", module)
    spec.loader.exec_module(module)
    return module


F = _load_freeze()


@pytest.fixture(scope="module")
def frozen_briefs() -> dict[str, Any]:
    return json.loads((GOLDEN / "briefs-dev-v2.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def frozen() -> dict[str, Any]:
    return json.loads((GOLDEN / "life-freeze-v2.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def questions(frozen_briefs: dict[str, Any]) -> list[str]:
    """The DEV questions, in memory only. If the file changed, the frozen digests are not comparable."""
    sha, qs = F.dev_questions()
    want = frozen_briefs["questions"]
    assert (sha, len(qs)) == (want["sha256"], want["count"]), (
        f"{want['path']} is not the file the briefs were frozen on; its digests cannot be compared"
    )
    return qs


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[str], list[str]]:
    """The demo world as the golden-file test builds it."""
    return F.build_demo(tmp_path_factory.mktemp("life-demo") / "demo.rl")


def _mismatched(want: dict[str, str], got: dict[str, str]) -> list[str]:
    """The keys (question indexes) whose digests differ or are missing, in index order."""
    keys = sorted(set(want) | set(got), key=lambda k: (len(k), k))
    return [k for k in keys if want.get(k) != got.get(k)]


def _differences(name: str, want: Any, got: Any) -> list[str]:
    return list(F._diff(name, want, got))


# 1. Every brief -----------------------------------------------------------------------------------------


def test_the_dev_briefs_are_byte_identical_on_world_v2(
    v2_store_path: Path, frozen_briefs: dict[str, Any], questions: list[str]
) -> None:
    """Arm P's attached text (crew region) and the same under the open scope, per DEV question."""
    want = frozen_briefs["worlds"]["hashed"]
    got = F.world_briefs(v2_store_path, questions)
    assert got["graph_digest"] == want["graph_digest"]
    assert len(want["crew"]) == len(want["open"]) == len(questions) == 30
    assert _mismatched(want["crew"], got["crew"]) == [], "arm P briefs differ at these DEV indexes"
    assert _mismatched(want["open"], got["open"]) == [], "open-scope briefs differ at these DEV indexes"


def _real_store() -> Path | None:
    """The counted bench's store with its real vectors: ``EDGEWISE_REAL_V2_STORE`` or data/demo-v2.rl."""
    env = os.environ.get("EDGEWISE_REAL_V2_STORE")
    path = Path(env).expanduser() if env else ROOT / "data" / "demo-v2.rl"
    return path if path.is_file() else None


@pytest.mark.model
def test_the_dev_briefs_are_byte_identical_on_the_counted_store(
    frozen_briefs: dict[str, Any], questions: list[str]
) -> None:
    """The same, on the store the counted bench of Dec 3 ran on (real vectors, local model)."""
    store = _real_store()
    if store is None:
        pytest.skip("the counted store is not here (data/demo-v2.rl, or set EDGEWISE_REAL_V2_STORE)")
    want = frozen_briefs["worlds"]["real"]
    if F.graph_digests(store)["store"] != want["graph_digest"]:
        pytest.skip(f"{store} is not the counted store (its graph digest differs)")
    got = F.world_briefs(store, questions)
    assert _mismatched(want["crew"], got["crew"]) == [], "arm P briefs differ at these DEV indexes"
    assert _mismatched(want["open"], got["open"]) == [], "open-scope briefs differ at these DEV indexes"


def test_the_demo_world_briefs_are_byte_identical(
    demo: tuple[Path, list[str], list[str]], frozen: dict[str, Any]
) -> None:
    """``brief`` for every golden question under every golden scope, and the receipts' shape."""
    store, _, texts = demo
    want = frozen["demo"]["briefs"]
    got = F.demo_brief_digests(store, texts)
    assert sorted(got["briefs"]) == sorted(want["briefs"])
    for scope in want["briefs"]:
        assert _mismatched(want["briefs"][scope], got["briefs"][scope]) == [], f"briefs under {scope}"
    assert got["receipts"] == want["receipts"]


# 2. Every find, walk, path, answer and why ---------------------------------------------------------------


def test_every_golden_call_is_byte_identical(
    demo: tuple[Path, list[str], list[str]], frozen: dict[str, Any]
) -> None:
    store, ids, texts = demo
    want = frozen["demo"]["golden"]
    got = F.golden_call_digests(store, ids, texts)
    assert _differences("demo golden calls", want["calls"], got["calls"]) == []
    assert got["receipts"] == want["receipts"]


def test_every_call_on_world_v2_is_byte_identical(
    v2_store_path: Path, frozen: dict[str, Any], questions: list[str]
) -> None:
    """The golden transcript with the DEV questions, under the crew region and the open scope."""
    want = frozen["v2"]["tools"]
    got = F.v2_call_digests(v2_store_path, questions)
    assert _differences("world v2 calls", want["calls"], got["calls"]) == []
    assert got["receipts"] == want["receipts"]


# 3. Every published tool list and instruction text -------------------------------------------------------


def test_the_published_tools_and_instructions_are_identical(frozen: dict[str, Any]) -> None:
    assert F.tool_surface_digests() == frozen["tool_surface"]


# 4. Store digests, regions, notes folder, exports --------------------------------------------------------


def test_world_v2_graph_digest_is_the_counted_one(v2_store_path: Path, frozen: dict[str, Any]) -> None:
    got = F.graph_digests(v2_store_path)
    assert got == frozen["v2"]["graph_digest"]
    assert got["store"] == got["generator"]


def test_every_region_id_and_members_digest_is_identical(
    v2_store_path: Path, demo: tuple[Path, list[str], list[str]], frozen: dict[str, Any]
) -> None:
    assert F.region_digests(v2_store_path, F.v2_scopes()) == frozen["v2"]["regions"]
    store = demo[0]
    scopes = {name: F.demo_scope_path(store, name) for name in F.demo_scope_names()}
    assert F.region_digests(store, scopes) == frozen["demo"]["regions"]


def test_the_notes_folder_fingerprint_is_identical(v2_store_path: Path, frozen: dict[str, Any]) -> None:
    assert F.notes_digest(v2_store_path) == frozen["v2"]["notes"]


def test_every_export_is_identical(
    v2_store_path: Path, demo: tuple[Path, list[str], list[str]], frozen: dict[str, Any]
) -> None:
    assert (
        _differences("v2 exports", frozen["v2"]["exports"], F.export_digests(v2_store_path, F.v2_scopes()))
        == []
    )
    store = demo[0]
    scopes = {name: F.demo_scope_path(store, name) for name in F.demo_scope_names()}
    assert _differences("demo exports", frozen["demo"]["exports"], F.export_digests(store, scopes)) == []


# 5. Receipts carry no life key; no golden file is rewritten ----------------------------------------------


def _shapes(frozen: dict[str, Any]) -> Iterator[tuple[str, list[str]]]:
    for section in (frozen["demo"]["golden"], frozen["demo"]["briefs"], frozen["v2"]["tools"]):
        for scope, tools in section["receipts"].items():
            for tool, keys in tools.items():
                yield f"{scope}/{tool}", keys


def test_frozen_receipts_carry_no_life_key(frozen: dict[str, Any]) -> None:
    """The frozen shapes hold every receipt key, and none is ``life``. The tests above compare today's
    receipts with these shapes, so a receipt that gains ``life`` on the empty path fails there."""
    seen = dict(_shapes(frozen))
    assert {"brief", "find", "walk", "path", "answer", "why"} <= {k.split("/")[1] for k in seen}
    assert [k for k, keys in seen.items() if "life" in keys] == []


def test_no_existing_golden_file_was_rewritten(frozen: dict[str, Any]) -> None:
    """Section 14: no package rewrites an existing golden file. New files are allowed."""
    now = F.golden_file_digests()
    changed = sorted(p for p, sha in frozen["golden_files"].items() if now.get(p) != sha)
    assert changed == [], "these golden files were rewritten or removed"


def test_the_frozen_files_hold_no_question_text(questions: list[str]) -> None:
    """Digests, indexes and counts only: no DEV question, and no three-word run of one, is stored."""
    stored = " ".join(
        (GOLDEN / name).read_text(encoding="utf-8").lower()
        for name in ("briefs-dev-v2.json", "life-freeze-v2.json")
    )
    runs = {
        " ".join(words[i : i + 3])
        for q in questions
        for words in [q.lower().split()]
        for i in range(max(len(words) - 2, 1))
    }
    assert [i for i, q in enumerate(questions) if q.lower() in stored] == []
    assert sorted(r for r in runs if r in stored) == []


# 6. Two paths, one result; the empty view runs no hook (section 14, proofs 4 and 5) ----------------------
#
# These wait for the lifecycle package and for the walker to read it (``Edgewise.open`` takes ``as_of``).
# Until then the tests above already run the only path there is.


def _lifecycle_in_the_walker() -> ModuleType:
    life = pytest.importorskip("edgewise.lifecycle", reason="needs the lifecycle package (lane A)")
    from edgewise import Edgewise

    if "as_of" not in inspect.signature(Edgewise.open).parameters:
        pytest.skip("the walker does not read the lifecycle yet (Edgewise.open takes no as_of)")
    return life


def test_lifecycle_off_gives_the_frozen_bytes_too(
    demo: tuple[Path, list[str], list[str]],
    v2_store_path: Path,
    frozen: dict[str, Any],
    frozen_briefs: dict[str, Any],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``lifecycle.enabled = off`` (the package never imported) every call and brief is the same as
    with the package present and nothing to show, which the tests above check: both are the frozen bytes."""
    _lifecycle_in_the_walker()
    monkeypatch.setenv("EDGEWISE_LIFECYCLE_ENABLED", "off")
    store, ids, texts = demo
    golden = F.golden_call_digests(store, ids, texts)
    assert (
        _differences("demo golden calls, lifecycle off", frozen["demo"]["golden"]["calls"], golden["calls"])
        == []
    )
    assert golden["receipts"] == frozen["demo"]["golden"]["receipts"]
    briefs = F.demo_brief_digests(store, texts)
    assert briefs == frozen["demo"]["briefs"]
    got = F.world_briefs(v2_store_path, questions)
    want = frozen_briefs["worlds"]["hashed"]
    assert _mismatched(want["crew"], got["crew"]) == [], "arm P briefs differ with lifecycle off"
    assert _mismatched(want["open"], got["open"]) == [], "open-scope briefs differ with lifecycle off"


HOOKS = ("status", "is_outdated", "in_lens", "keeps", "kept", "successor", "canonical")


def test_the_empty_view_never_runs_a_hook(
    demo: tuple[Path, list[str], list[str]],
    v2_store_path: Path,
    frozen: dict[str, Any],
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spy on every ``LifeView`` hook: with no facts, no call ever reaches one on ``LifeView.EMPTY`` (the
    walker stops at the emptiness check), and the spied run is still the frozen bytes."""
    life = _lifecycle_in_the_walker()
    reached: Counter[str] = Counter()
    for name in HOOKS:
        real = getattr(life.LifeView, name)

        def spy(self: Any, *args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            if self is life.LifeView.EMPTY:
                reached[_name] += 1
            return _real(self, *args, **kwargs)

        monkeypatch.setattr(life.LifeView, name, spy)
    store, ids, texts = demo
    golden = F.golden_call_digests(store, ids, texts)
    F.demo_brief_digests(store, texts)
    F.world_briefs(v2_store_path, questions)
    assert reached == Counter(), "hooks ran on the empty view"
    assert _differences("demo golden calls, spied", frozen["demo"]["golden"]["calls"], golden["calls"]) == []
