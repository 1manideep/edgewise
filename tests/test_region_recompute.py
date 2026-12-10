"""``edgewise.region_recompute``: one Cypher statement per scope file that works the region out again and
diffs it against ``SEES``.

The statement is written by code that shares nothing with the region builder, so these tests hold the two
to each other: the rule digest it computes is the builder's (``Scope.rule_digest``), and on stores whose
regions the builder wrote it finds every one with 0 differences each way, in both of its forms (one
quantified path pattern, or one ``CALL`` per step). The rules cover every direction a type may be followed
in, an exclude deep enough to go level by level, a scope with no start nodes, depth 0, and fences (a
fenced start, a fenced step, an id a fence names that the store does not hold). A region written with one
item too many (``doctored_store_path``) or left stale by a new fence shows the difference.

World v2 is built here with hashed vectors (``v2_built``), so these run everywhere; its regions hold the
counts the recipes page shows for the real store, which is checked too when it is here.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from edgewise import region
from edgewise.region_recompute import QPP_DEPTH, RecomputeError, main, read_rule, recompute_cypher
from edgewise.scope import Scope, compile_scope
from edgewise.store import Store

ROOT = Path(__file__).resolve().parents[1]
V2_SCOPES = sorted((ROOT / "scopes" / "v2").glob("*.toml"))
RUNNER_SCOPES = [ROOT / "src" / "edgewise" / "runner" / f"scope-{s}.toml" for s in ("crew", "open")]
EVERY_SCOPE = [
    *sorted((ROOT / "scopes").glob("*.toml")),
    *V2_SCOPES,
    *RUNNER_SCOPES,
    *sorted((ROOT / "bench" / "v2").glob("scope-*.toml")),
    *sorted((ROOT / "scopes" / "relate").glob("*.toml")),
]
# What each world v2 region holds, as docs/relate-recipes.md shows it for the real store.
# Keyed by the first twelve hex digits of each file's rule digest: two files in scopes/v2 share qa's rule.
V2_COUNTS = {
    "5f7e86b2d480": 1055,
    "69a2cf697008": 46,
    "7a1b4d3bd36e": 3677,
    "acab39e6a02f": 3708,
    "af1dd51c2eda": 832,
    "b76e7a643162": 3949,
    "bf76c6924cec": 254,
}
QA_RULE = "af1dd51c2eda"
DIFF = ("recomputed", "sees", "not_in_sees", "only_in_sees")


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def deep(path: Path) -> bool:
    """Whether a walk of the scope at ``path`` is deeper than one pattern takes."""
    rule = read_rule(path)
    depths = [rule.depth or 0] + ([rule.exclude[1]] if rule.exclude else [])
    return max(depths) > QPP_DEPTH


def diff(store: Store, scope_path: Path, *, levels: bool | None = None) -> list[dict[str, Any]]:
    return store.run(recompute_cypher(scope_path, levels=levels))


def build(store: Store, scope_path: Path) -> dict[str, int | None]:
    """The builder's region for ``scope_path``, written into ``store``."""
    scope = compile_scope(Scope.load(scope_path), store.schema)
    found = region.compute(store, scope)
    region.write(store, scope, found)
    return found


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# The statement ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", [p for p in EVERY_SCOPE if "[region.select]" not in p.read_text()], ids=rel)
def test_the_rule_digest_is_the_builders(path: Path) -> None:
    """The statement finds a region by its rule's digest, worked out here from the TOML alone: it is the
    one the builder stores."""
    assert read_rule(path).digest == Scope.load(path).rule_digest


def test_the_qa_statement_follows_each_type_its_own_way() -> None:
    text = recompute_cypher(ROOT / "scopes" / "v2" / "qa.toml")
    assert text.startswith("// Fenced items: never a member, never a step.\n")
    assert "(a)-[r:DUPLICATES|FIXES|IN_PROJECT]-(b)" in text
    assert '(type(r) = "DUPLICATES" OR (type(r) IN ["FIXES", "IN_PROJECT"] AND endNode(r) = a))' in text
    assert "b:Commit|Project|Ticket" in text
    # The exclude walks its own types, against the arrow, through any label.
    assert "(a)<-[r:DECIDED_IN|FIXES|IN_PROJECT]-(b)" in text
    assert f'{{rule_digest: "{Scope.load(ROOT / "scopes" / "v2" / "qa.toml").rule_digest}"}}' in text
    assert text.count("CALL (") == 1  # two steps: one pattern each, and the SEES count
    assert "'" not in text  # so the page can quote it for the shell as it is


def test_a_deep_rule_goes_level_by_level() -> None:
    crew = recompute_cypher(RUNNER_SCOPES[0])
    assert crew.count("CALL (fenced, excluded, frontier, seen) {") == 12
    assert "(a)-[r:ASSIGNED_TO|AUTHORED_BY|BLOCKS|CITES|DECIDED_BY|DECIDED_IN|DUPLICATES|FIXES|" in crew
    assert "endNode(r) = a" not in crew  # every type either way: no condition on the direction
    assert "){0,2} (n)" in crew  # the exclude is two steps, so it stays one pattern
    assert recompute_cypher(RUNNER_SCOPES[0], levels=False).count("CALL (") == 1  # the SEES count only


def test_each_direction_is_its_own_arrow(tmp_path: Path) -> None:
    def step(relationships: str) -> str:
        scope = tmp_path / "s.toml"
        scope.write_text(
            'id = "s"\ndescription = "d"\nlabels = ["Ticket", "Person"]\n'
            f'[relationships]\n{relationships}\n[region]\nstart = ["Ticket:QRY-49"]\ndepth = 1\n'
        )
        return recompute_cypher(scope)

    assert "(a)-[r:ASSIGNED_TO|REPORTED_BY]->(b)\n" in step('ASSIGNED_TO = "out"\nREPORTED_BY = "out"')
    assert "(a)<-[r:ASSIGNED_TO]-(b)\n" in step('ASSIGNED_TO = "in"')
    assert "(a)-[r:BLOCKS]-(b)\n  WHERE b:Person|Ticket" in step('BLOCKS = "both"')
    mixed = step('ASSIGNED_TO = "out"\nBLOCKS = "both"\nREPORTED_BY = "in"')
    assert (
        '(type(r) = "BLOCKS" OR (type(r) = "ASSIGNED_TO" AND startNode(r) = a) '
        'OR (type(r) = "REPORTED_BY" AND endNode(r) = a))'
    ) in mixed


@pytest.mark.parametrize(
    ("text", "says"),
    [
        (
            'id = "s"\ndescription = "d"\nlabels = ["Doc"]\n[region.select]\nprivate = ["x"]\n',
            "[region.select]",
        ),
        ('id = "s"\ndescription = "d"\nlabels = []\n', "names no labels"),
        (
            'id = "s"\ndescription = "d"\nlabels = ["Doc"]\n[relationships]\nCITES = "up"\n',
            "not out, in or both",
        ),
        ('id = "s"\ndescription = "d"\nlabels = ["Do c"]\n', "not a plain name"),
        ('id = "s"\nlabels = ["Doc"]\n[region]\nstart = ["Doc:A\\"B"]\ndepth = 1\n', "not a node id"),
        ('id = "s"\nlabels = ["Doc"]\n[region]\nstart = ["Doc:A"]\ndepth = -1\n', "whole number"),
        ('id = "s"\nlabels = ["Doc"\n', "not valid TOML"),
    ],
)
def test_what_it_cannot_recompute_it_refuses(tmp_path: Path, text: str, says: str) -> None:
    scope = tmp_path / "s.toml"
    scope.write_text(text)
    with pytest.raises(RecomputeError) as e:
        recompute_cypher(scope)
    assert says in str(e.value)


def test_the_command_prints_the_statement(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    qa = ROOT / "scopes" / "v2" / "qa.toml"
    assert main([str(qa)]) == 0
    assert capsys.readouterr().out == recompute_cypher(qa) + "\n"
    assert main([]) == 2
    assert main(["--help"]) == 2
    assert "usage: python -m edgewise.region_recompute SCOPE.toml" in capsys.readouterr().err
    assert main([str(tmp_path / "missing.toml")]) == 1
    assert "edgewise.region_recompute: " in capsys.readouterr().err
    done = subprocess.run(
        [sys.executable, "-m", "edgewise.region_recompute", str(qa)],
        capture_output=True,
        text=True,
        timeout=60,
        env={"PYTHONPATH": str(ROOT / "src")},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == recompute_cypher(qa) + "\n"


# On world v2, as the builder writes it --------------------------------------------------------------


@pytest.fixture(scope="module")
def v2_regions(v2_store_path: Path) -> Path:
    """World v2 with the region of every v2 scope file, written by the builder."""
    with Store.open(v2_store_path, read_only=False) as store:
        for path in [*V2_SCOPES, *RUNNER_SCOPES]:
            build(store, path)
    return v2_store_path


@pytest.mark.parametrize("path", [*V2_SCOPES, *RUNNER_SCOPES], ids=rel)
def test_every_v2_region_recomputes_with_no_difference(v2_regions: Path, path: Path) -> None:
    """A row for each region stored with the file's rule: qa.toml shares its rule with one other file in
    scopes/v2, so each of the two finds both regions here."""
    forms: list[bool | None] = [None, True] if deep(path) else [None, True, False]
    digest = Scope.load(path).rule_digest
    want = V2_COUNTS[digest[:12]]
    same = sorted(
        s.region_id for p in [*V2_SCOPES, *RUNNER_SCOPES] if (s := Scope.load(p)).rule_digest == digest
    )
    assert len(same) == (2 if digest[:12] == QA_RULE else 1)
    with Store.open(v2_regions) as store:
        for levels in forms:
            rows = diff(store, path, levels=levels)
            assert [r["rule"] for r in rows] == [digest[:12]] * len(same)
            assert [[r[k] for k in DIFF] for r in rows] == [[want, want, 0, 0]] * len(same), levels


def test_a_rule_with_no_region_counts_what_it_reaches(doctored_store_path: Path) -> None:
    """On a store that holds no region with the rule (this one holds only the crew's), the one row's
    rule is null and nothing is linked."""
    with Store.open(doctored_store_path) as store:
        rows = diff(store, ROOT / "scopes" / "v2" / "qa.toml")
    assert rows == [{"rule": None, "recomputed": 832, "sees": 0, "not_in_sees": 832, "only_in_sees": 0}]


def test_a_region_with_one_item_too_many_shows_it(doctored_store_path: Path) -> None:
    """The crew region written with Ticket:LDR-13 in it, its digests matching its links: the recompute
    does not reach it, so it is the one item only ``SEES`` holds."""
    with Store.open(doctored_store_path) as store:
        rows = diff(store, RUNNER_SCOPES[0])
    assert [rows[0][k] for k in DIFF] == [3708, 3709, 0, 1]


RULES = {
    "mixed": (
        'labels = ["Project", "Ticket", "Person", "Commit"]\n'
        '[relationships]\nIN_PROJECT = "in"\nASSIGNED_TO = "out"\nAUTHORED_BY = "in"\nBLOCKS = "both"\n'
        '[region]\nstart = ["Project:SRH", "Person:maren"]\ndepth = 3\n'
        '[region.exclude]\nstart = ["Project:LDR"]\ndepth = 1\nrelationships = { IN_PROJECT = "in" }\n'
    ),
    "deep-exclude": (
        'labels = ["Project", "Ticket", "Commit", "Decision"]\n'
        '[relationships]\nIN_PROJECT = "in"\nFIXES = "in"\nDECIDED_IN = "in"\n'
        '[region]\nstart = ["Project:QRY"]\ndepth = 2\n'
        '[region.exclude]\nstart = ["Project:LDR"]\ndepth = 4\n'
        'relationships = { IN_PROJECT = "in", BLOCKS = "both", FIXES = "in" }\n'
    ),
    "deep-walk": (
        'labels = ["Ticket", "Person"]\n[relationships]\nASSIGNED_TO = "both"\nBLOCKS = "out"\n'
        '[region]\nstart = ["Ticket:QRY-49"]\ndepth = 5\n'
    ),
    "depth-0": (
        'labels = ["Project"]\n[relationships]\nIN_PROJECT = "in"\n'
        '[region]\nstart = ["Project:QRY"]\ndepth = 0\n'
    ),
    "no-start": 'labels = ["Project", "Person"]\n[relationships]\nMEMBER_OF = "both"\n',
}


@pytest.mark.parametrize("name", list(RULES))
def test_other_rules_recompute_with_no_difference(v2_store_path: Path, tmp_path: Path, name: str) -> None:
    scope = tmp_path / f"{name}.toml"
    scope.write_text(f'id = "rule-{name}"\ndescription = "A rule of this test."\n' + RULES[name])
    with Store.open(v2_store_path, read_only=False) as store:
        found = build(store, scope)
    assert found, name
    forms: list[bool | None] = [None, True] if deep(scope) else [None, True, False]
    with Store.open(v2_store_path) as store:
        for levels in forms:
            rows = diff(store, scope, levels=levels)
            assert [rows[0][k] for k in DIFF] == [len(found), len(found), 0, 0], levels


def test_fences_are_walls(v2_built: Path, tmp_path: Path) -> None:
    """A fenced start starts no walk, a fenced item is never a member and never a step, and an id a fence
    names that the store does not hold is kept out too. A region written before the fence holds what it
    now keeps out, and the recompute says how many."""
    path = tmp_path / "fenced.rl"
    shutil.copyfile(v2_built, path)
    qa = ROOT / "scopes" / "v2" / "qa.toml"
    with Store.open(path, read_only=False) as store:
        before = build(store, qa)
        # The ticket of Mobile with the most links the qa rule follows: fencing it cuts paths, not one item.
        hub = store.run(
            "MATCH (:Project {_id: 'Project:QRY'})<-[:IN_PROJECT]-(t:Ticket)-[r:DUPLICATES|FIXES]-() "
            "RETURN t._id AS id, count(r) AS n ORDER BY n DESC, id LIMIT 1"
        )[0]["id"]
        store.add_fences(
            [
                {"id": "f1", "selector": "lnt", "origin": "test", "items": ["Project:LNT"]},
                {"id": "f2", "selector": "hub", "origin": "test", "items": [hub, "Ticket:NOPE-1"]},
            ]
        )
    with Store.open(path) as store:
        stale = diff(store, qa)[0]
    with Store.open(path, read_only=False) as store:
        after = build(store, qa)
    assert len(after) < len(before) - 2
    assert "Project:LNT" not in after
    assert hub not in after
    assert [stale[k] for k in DIFF] == [len(after), len(before), 0, len(before) - len(after)]
    with Store.open(path) as store:
        for levels in (None, True, False):
            rows = diff(store, qa, levels=levels)
            assert [rows[0][k] for k in DIFF] == [len(after), len(after), 0, 0], levels


# On the stores in this checkout -----------------------------------------------------------------------


def stored_diffs(store_path: Path, scopes: Sequence[Path]) -> dict[str, list[Any]]:
    """Rule (its digest's first twelve hex digits) to the diff, for every stored region some scope file in
    ``scopes`` finds."""
    found: dict[str, list[Any]] = {}
    with Store.open(store_path) as store:
        for path in scopes:
            for row in diff(store, path):
                if row["rule"] is not None:
                    found[row["rule"]] = [row[k] for k in DIFF]
    return found


def stored_regions(store_path: Path) -> dict[str, int]:
    with Store.open(store_path) as store:
        rows = store.run(
            "MATCH (g:EwRegion) RETURN substring(g.rule_digest, 0, 12) AS id, COUNT { (g)-[:SEES]->() } AS n"
        )
    return {str(r["id"]): int(r["n"]) for r in rows}


def test_every_region_of_the_world_v1_store_recomputes(tmp_path: Path) -> None:
    store = ROOT / "data" / "demo.rl"
    before = digest(store)
    held = stored_regions(store)
    found = stored_diffs(store, sorted((ROOT / "scopes").glob("*.toml")))
    assert found == {rid: [n, n, 0, 0] for rid, n in held.items()}
    assert digest(store) == before


def real_v2_store() -> Path | None:
    """World v2's store: ``EDGEWISE_REAL_V2_STORE``, or the nearest data/demo-v2.rl at or above this
    checkout (a worktree sits inside the main checkout)."""
    env = os.environ.get("EDGEWISE_REAL_V2_STORE")
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    return next((p for f in (ROOT, *ROOT.parents) if (p := f / "data" / "demo-v2.rl").is_file()), None)


def test_every_region_of_the_world_v2_store_recomputes() -> None:
    store = real_v2_store()
    if store is None:
        pytest.skip("world v2's store is not here (data/demo-v2.rl, or set EDGEWISE_REAL_V2_STORE)")
    before = digest(store)
    held = stored_regions(store)
    found = stored_diffs(store, [*V2_SCOPES, *RUNNER_SCOPES])
    # Every region the store holds, whatever ``edgewise demo`` added, is found from a scope file here.
    assert found == {rid: [n, n, 0, 0] for rid, n in held.items()}
    assert digest(store) == before
