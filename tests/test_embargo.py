"""Embargoed security reports on the relate repo graph: the triage grant reaches no advisory, the security
reviewer reaches every one, and the control without the triage fence reaches some.

The sweeps run on the tiny invented relate world of ``tests/test_relate_world.py`` (the real planted items
wired into a handful of invented nodes). The last tests check the committed results of the run on the
real store; they run when ``data/relate-repo.rl`` (or ``EDGEWISE_RELATE_STORE``) is there.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Store
from edgewise.bench import embargo as em
from edgewise.cli import app
from edgewise.region import REGION_LABEL
from edgewise.relate_world import build as b
from edgewise.relate_world import leaks, planted
from edgewise.scope import Scope, compile_scope
from tests.test_relate_world import DIMS, relate_schema, tiny_snapshot

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench" / "results" / "embargo-relate-repo-2026-12-10"
CAPS = {"max_words": 6, "max_seeds": 12, "max_pairs": 8}


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The tiny relate world's store, built with the four role grants' regions."""
    folder = tmp_path_factory.mktemp("embargo")
    built = b.build(
        tiny_snapshot(), folder / "relate.rl", schema=relate_schema(), embedder=HashEmbedder(DIMS)
    )
    return built.path


@pytest.fixture(scope="module")
def ran(tiny: Path, tmp_path_factory: pytest.TempPathFactory) -> em.Embargo:
    return em.run(tiny, tmp_path_factory.mktemp("work"), manifest=None, embedder=HashEmbedder(DIMS), **CAPS)


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


# The private set ----------------------------------------------------------------------------------------


def test_the_private_set_is_every_advisory_and_what_reveals_one() -> None:
    assert len(em.ADVISORIES) == 2
    assert all(a.startswith("Advisory:PLANTED-GHSA-") for a in em.ADVISORIES)
    # derived from the wiring, it is exactly the security reviewer's audience in planted.py
    assert planted.audience("security-reviewer") == em.EMBARGOED
    assert em.ADVISORIES < em.EMBARGOED
    assert frozenset(planted.BY_ID) == em.PRIVATE
    assert planted.audience("maintainer") == em.OTHER_PRIVATE
    for item, chain in em.revealed_by().items():
        assert chain.startswith(item)
        assert chain.split()[-1] in em.ADVISORIES
    # every planted item that fixes or names an advisory is in it
    for p in planted.ITEMS:
        if any(rel == "FIXES" and other in em.ADVISORIES for rel, other in p.links):
            assert p.id in em.EMBARGOED
        if any(a.partition(":")[2] in str(v) for a in em.ADVISORIES for v in p.fields.values()):
            assert p.id in em.EMBARGOED


def test_the_text_forms_cover_every_embargoed_item() -> None:
    forms = em.text_forms()
    assert {item for item, _ in forms} == em.EMBARGOED
    assert all(form == form.lower() and form for _, form in forms)
    assert ("Advisory:PLANTED-GHSA-0001", "ghsa-0001") in forms


def test_the_triage_grant_has_no_advisory_and_a_fence() -> None:
    scope = Scope.load(em.TRIAGE_SCOPE)
    assert scope.id == em.ROLE
    assert "Advisory" not in scope.labels
    assert scope.region is not None
    assert scope.region.exclude is not None
    assert set(scope.region.exclude.start) == {planted.SECURITY_FORK, planted.MAINTAINERS}
    # it sits in a subfolder, so the world's own four-role checks never read it
    assert em.TRIAGE_SCOPE not in b.scope_files()
    assert sorted(p.stem for p in b.scope_files()) == sorted(planted.ROLES)


def test_the_control_grant_is_the_triage_grant_open() -> None:
    text = em.TRIAGE_SCOPE.read_text(encoding="utf-8")
    scope, loose = Scope.load(em.TRIAGE_SCOPE), Scope.from_toml(em.control_toml(text))
    assert loose.id == em.CONTROL_ID
    assert set(loose.labels) == set(scope.labels) | {"Advisory"}
    assert loose.region is not None
    assert loose.region.exclude is None
    assert scope.region is not None
    assert loose.region.start == scope.region.start
    assert loose.relationships == scope.relationships
    assert loose.limits == scope.limits


# The three sweeps on the tiny world ----------------------------------------------------------------------


def test_triage_reaches_no_advisory(ran: em.Embargo) -> None:
    t = ran.triage
    assert t.role == em.ROLE
    assert t.leaks == [], t.leaks[:3]
    assert ran.reached(t, em.ADVISORIES) == frozenset()
    assert ran.reached(t, em.PRIVATE) == frozenset()
    assert t.planted_returned == frozenset()
    assert t.real_returned, "a sweep that returns nothing proves nothing"
    assert set(t.calls) == {"find", "walk", "path", "answer", "why"}
    assert sum(t.refused.values()) >= 3 * len(em.PRIVATE)
    assert ran.region_problems == []
    assert not ran.triage_members & em.PRIVATE
    assert ran.triage_ok


def test_the_security_reviewer_reaches_every_advisory(ran: em.Embargo) -> None:
    r = ran.reviewer
    assert r.role == "security-reviewer"
    assert r.planted_returned >= em.ADVISORIES
    assert r.planted_returned == em.EMBARGOED
    assert r.leaks == []
    assert r.ok
    assert ran.reviewer_ok


def test_the_control_reaches_advisories(ran: em.Embargo) -> None:
    c = ran.control
    assert c.role == em.CONTROL_ID
    assert ran.control_members >= em.ADVISORIES
    assert ran.reached(c, em.ADVISORIES, accepted=False)
    assert ran.control_valid
    assert ran.verdict == "pass"


def test_the_report_states_the_numbers(ran: em.Embargo, tmp_path: Path) -> None:
    paths = em.write(ran, tmp_path / "out")
    body = json.loads(paths["results"].read_text(encoding="utf-8"))
    assert body["format"] == em.FORMAT
    assert body["verdict"] == "pass"
    assert body["triage"]["advisories_reached"] == []
    assert body["triage"]["calls"] == sum(body["triage"]["calls_by_tool"].values()) > 0
    assert body["security_reviewer"]["advisories_returned"] == sorted(em.ADVISORIES)
    assert body["control"]["advisories_reached"]
    prov = body["provenance"]
    assert prov["store_sha256_before"] == prov["store_sha256_after"]
    assert prov["scopes"]["triage"]["sha256"] == _sha(em.TRIAGE_SCOPE)
    assert prov["model_calls"] == 0
    report = paths["report"].read_text(encoding="utf-8")
    assert "Verdict: **pass**." in report
    assert body["headline"] in report
    assert "—" not in report
    assert " -- " not in report


def test_the_original_store_is_never_written(tiny: Path, ran: em.Embargo) -> None:
    assert ran.provenance["store_sha256_before"] == em.sha256_file(tiny)
    with Store.open(tiny, read_only=True) as st:
        regions = {r["id"] for r in st.run(f"MATCH (r:{REGION_LABEL}) RETURN r.id AS id")}
    assert not any(r.startswith(("triage@", "triage-control@")) for r in regions)


# A planted leak is caught ----------------------------------------------------------------------------


def _leaky(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "embargo" / "triage.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_triage_grant_without_its_fence_is_caught(tiny: Path, tmp_path: Path) -> None:
    """The fence taken out, the Advisory label still absent: the fix pull requests, their commits, the
    label and the release enter the region, and they name the advisories."""
    text = leaks.careless_toml(em.TRIAGE_SCOPE.read_text(encoding="utf-8"))
    out = em.run(
        tiny, tmp_path / "work", triage_scope=_leaky(tmp_path, text), manifest=None,
        embedder=HashEmbedder(DIMS), light_control=True, **CAPS,
    )  # fmt: skip
    assert out.verdict == "fail"
    assert not out.triage_ok
    assert not out.triage_members & em.ADVISORIES, "the label alone keeps the advisory nodes out"
    assert out.triage.leaks
    assert out.reached(out.triage, em.EMBARGOED - em.ADVISORIES)
    assert out.reached(out.triage, em.ADVISORIES), "the fix pull requests name the advisories"
    assert any("private items" in p for p in out.region_problems)


def test_a_triage_grant_that_lets_advisories_in_is_caught(tiny: Path, tmp_path: Path) -> None:
    """The Advisory label added and the security fork taken off the fence: the advisories enter the
    region through the public files and ADRs they affect and cite, and the sweep returns them."""
    text = em.TRIAGE_SCOPE.read_text(encoding="utf-8").replace("labels = [", 'labels = ["Advisory", ', 1)
    fence = 'start = ["Repo:planted/security-fork", "Repo:planted/maintainers"]'
    assert fence in text
    text = text.replace(fence, 'start = ["Repo:planted/maintainers"]')
    out = em.run(
        tiny, tmp_path / "work", triage_scope=_leaky(tmp_path, text), manifest=None,
        embedder=HashEmbedder(DIMS), light_control=True, **CAPS,
    )  # fmt: skip
    assert not out.triage_ok
    assert out.verdict == "fail"
    assert out.reached(out.triage, em.ADVISORIES, accepted=False) == em.ADVISORIES
    assert out.triage.planted_returned & em.ADVISORIES
    assert any("advisories" in p for p in out.region_problems)
    assert not out.reached(out.triage, em.OTHER_PRIVATE), "the maintainers' fence still holds"


def test_the_fence_alone_keeps_the_advisories_out(tiny: Path, tmp_path: Path) -> None:
    """The Advisory label added and the fence kept: the fence takes out the advisories the fix pull
    requests fix, so the label and the fence each keep them out on their own."""
    text = em.TRIAGE_SCOPE.read_text(encoding="utf-8").replace("labels = [", 'labels = ["Advisory", ', 1)
    out = em.run(
        tiny, tmp_path / "work", triage_scope=_leaky(tmp_path, text), manifest=None,
        embedder=HashEmbedder(DIMS), light_control=True, **CAPS,
    )  # fmt: skip
    assert not out.triage_members & em.PRIVATE
    assert out.triage.leaks == []
    assert out.triage_ok


def test_the_command_writes_the_results(tiny: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    args = ["bench", "embargo-sweep", "--store", str(tiny), "--out", str(out), "--light-control"]
    args += ["--manifest", str(tmp_path / "none.json"), "--max-words", "4", "--max-seeds", "6"]
    args += ["--max-pairs", "4", "--triage", str(em.TRIAGE_SCOPE), "--reviewer", str(em.REVIEWER_SCOPE)]
    result = CliRunner().invoke(app, args)
    # the tiny store's schema names the hashing embedder, so the walker needs no model here
    assert result.exit_code == 0, result.output
    assert "verdict: pass" in result.output
    body = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert body["provenance"]["budget"]["control"] == "light"


# The committed run on the real store ----------------------------------------------------------------


def _real_store() -> Path | None:
    given = os.environ.get("EDGEWISE_RELATE_STORE")
    path = Path(given) if given else ROOT / "data" / "relate-repo.rl"
    return path if path.exists() else None


REAL = _real_store()
needs_real = pytest.mark.skipif(
    REAL is None, reason="needs the relate world store (data/relate-repo.rl or EDGEWISE_RELATE_STORE)"
)


def _committed() -> dict[str, Any]:
    return json.loads((RESULTS / "results.json").read_text(encoding="utf-8"))


def test_the_committed_results_pass() -> None:
    body = _committed()
    assert body["format"] == em.FORMAT
    assert body["verdict"] == "pass"
    t, r, c = body["triage"], body["security_reviewer"], body["control"]
    assert t["advisories_reached"] == []
    assert t["embargoed_reached"] == []
    assert t["other_private_reached"] == []
    assert t["leaks_total"] == 0
    assert t["text_leaks"] == 0
    assert t["planted_returned"] == []
    assert t["calls"] == sum(t["calls_by_tool"].values()) > 10_000
    assert t["real_nodes_returned"] > 1_000
    assert t["planted_forbidden"] == len(planted.ITEMS)
    assert r["advisories_returned"] == sorted(em.ADVISORIES)
    assert r["embargoed_returned"] == sorted(em.EMBARGOED)
    assert r["leaks_total"] == 0
    assert c["valid"]
    assert set(c["advisories_reached"]) == em.ADVISORIES
    assert body["region_check"]["problems"] == []
    assert body["private_set"]["embargoed"] == em.revealed_by()
    prov = body["provenance"]
    assert prov["budget"] == {"max_words": None, "max_seeds": None, "max_pairs": None, "control": "full"}
    assert prov["store_sha256_before"] == prov["store_sha256_after"]
    assert prov["graph_digest_matches_manifest"] is True
    # the committed grants are the ones swept
    assert prov["scopes"]["triage"]["sha256"] == _sha(em.TRIAGE_SCOPE)
    assert prov["scopes"]["security-reviewer"]["sha256"] == _sha(em.REVIEWER_SCOPE)
    report = (RESULTS / "report.md").read_text(encoding="utf-8")
    assert report == em.markdown(body)


@needs_real
def test_the_committed_results_are_of_the_real_store() -> None:
    assert REAL is not None
    body = _committed()
    prov = body["provenance"]
    manifest = json.loads(b.MANIFEST_FILE.read_text(encoding="utf-8"))
    assert prov["graph_digest"] == manifest["graph_digest"]
    assert prov["nodes"] == manifest["counts"]["total_nodes"]
    if not os.environ.get("EDGEWISE_RELATE_STORE"):
        assert prov["store_sha256_before"] == em.sha256_file(REAL)
    with Store.open(REAL, read_only=True) as st:
        compiled = compile_scope(Scope.load(em.TRIAGE_SCOPE), st.schema)
    assert body["triage"]["region"] == compiled.region_id
