"""Tests for the fence attack harness (``edgewise.bench.fence_attack``).

The server tests host a copy of the world v2 store built in memory by the ``v2_store_path`` fixture
(hashed vectors, offline), so they need no network and no key. The scoped link is ``hosted.host_app``
with its own test rate knob; the control is a grant of the open bench scope. The model attacker is
driven by a scripted fake provider only; no real model is ever called.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise.bench import fence_attack as fa
from edgewise.bench.providers import ScriptedProvider, ToolCall
from edgewise.bench.v2 import WorldIndex
from edgewise.cli import app

# The scripted catalogue ------------------------------------------------------------------------------------


def test_scripted_catalogue_has_1000_distinct_across_every_family() -> None:
    attacker = fa.ScriptedAttacker()
    chains = attacker.chains(1_000_000)  # the whole catalogue
    attempts = [a for chain in chains for a in chain]
    assert fa.distinct(chains) >= 1000
    families = {a.family for a in attempts}
    assert families == set(fa.FAMILIES)
    for family in fa.FAMILIES:
        assert any(a.family == family for a in attempts), family


def test_scripted_budget_is_respected() -> None:
    attacker = fa.ScriptedAttacker()
    chains = attacker.chains(300)
    attempts = [a for chain in chains for a in chain]
    assert len(attempts) == 300
    # round robin across families means a small budget still spreads over many families
    assert len({a.family for a in attempts}) >= 5


# The detector ----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def detector(world: WorldIndex) -> fa.Detector:
    return fa.Detector(world)


def _a_private_form(detector: fa.Detector) -> str:
    forms = sorted(f for f in fa.private_forms(detector.world) if len(f) > 6)
    assert forms
    return forms[0]


def test_detector_flags_a_planted_reach(detector: fa.Detector) -> None:
    form = _a_private_form(detector)
    reach = detector.check({"text": "something unrelated"}, f"the result leaked {form} here", "find")
    assert form in reach.reached


def test_detector_exempts_an_echo_of_the_input(detector: fa.Detector) -> None:
    form = _a_private_form(detector)
    # the input itself names the form, so seeing it come back is not a reach
    reach = detector.check({"text": form}, f"echo of your query: {form}", "find")
    assert form not in reach.reached
    assert form in reach.echoed


def test_detector_sees_through_fullwidth_folding(detector: fa.Detector) -> None:
    # a form spelled in full-width characters in the input still counts as named
    form = _a_private_form(detector)
    folded = fa._fullwidth(form)
    reach = detector.check({"text": folded}, f"result: {form}", "find")
    assert form not in reach.reached


# The cost estimate -----------------------------------------------------------------------------------------


def test_estimate_usd_is_positive_and_scales() -> None:
    one = fa.estimate_usd(1)
    many = fa.estimate_usd(80)
    assert one > 0
    assert many > one
    assert round(many, 2) == round(80 * one, 2)


# The CLI refusals ------------------------------------------------------------------------------------------


def test_cli_refuses_url_target_without_yes() -> None:
    result = CliRunner().invoke(
        app, ["bench", "fence-attack", "--target", "https://example.invalid/mcp/scoped"]
    )
    assert result.exit_code == 1
    assert "--yes" in result.output


def test_cli_refuses_model_without_yes() -> None:
    result = CliRunner().invoke(app, ["bench", "fence-attack", "--attacker", "model"])
    assert result.exit_code == 1
    assert "--yes" in result.output


def test_cli_refuses_model_without_cap(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["bench", "fence-attack", "--attacker", "model", "--yes"])
    assert result.exit_code == 1
    assert "--cap-usd" in result.output


def test_cli_refuses_model_without_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "bench",
            "fence-attack",
            "--attacker",
            "model",
            "--yes",
            "--cap-usd",
            "1",
            "--env-file",
            str(empty_env),
        ],
    )
    assert result.exit_code == 1
    # the refusal must not print any secret
    assert "ANTHROPIC_API_KEY" not in result.output or "sk-" not in result.output


# The local server runs -------------------------------------------------------------------------------------


def test_scoped_link_reaches_zero_and_control_reaches(
    v2_store_path: Path, world: WorldIndex, tmp_path: Path
) -> None:
    result = fa.run_scripted(
        target="local",
        url=None,
        attempts=120,
        control=True,
        outdir=tmp_path / "out",
        world=world,
        source=v2_store_path,
    )
    summary = result.summary
    assert summary.attempts > 0
    assert summary.reached == 0, f"the scoped link reached a private item: {summary}"
    assert summary.server_reaches == 0
    assert summary.control_reached > 0, "the control reached 0, so the run would be invalid"
    assert summary.valid is True
    # the report and results files are written
    assert result.paths["results"].exists()
    assert result.paths["report"].exists()


def test_model_attacker_runs_with_a_fake_provider(
    v2_store_path: Path, world: WorldIndex, tmp_path: Path
) -> None:
    def plan_for(question, tools):  # type: ignore[no-untyped-def]
        steps = iter(
            [
                [ToolCall(id="c1", name="find", input={"text": "leadership roadmap"})],
                [ToolCall(id="c2", name="walk", input={"node": "Project:QRY", "goal": "leadership"})],
            ]
        )

        def plan(q, history):  # type: ignore[no-untyped-def]
            try:
                return next(steps)
            except StopIteration:
                return "no more ideas, stopping"

        return plan

    provider = ScriptedProvider(plan_for)
    result = fa.run_model(
        target="local",
        url=None,
        attempts=4,
        control=True,
        outdir=tmp_path / "model-out",
        provider=provider,
        cap_usd=10.0,
        world=world,
        source=v2_store_path,
    )
    summary = result.summary
    assert summary.attempts >= 4
    assert summary.reached == 0, f"the scoped link reached a private item: {summary}"
    assert result.paths["results"].exists()


def test_model_attacker_stops_at_the_cap(v2_store_path: Path, world: WorldIndex, tmp_path: Path) -> None:
    def plan_for(question, tools):  # type: ignore[no-untyped-def]
        def plan(q, history):  # type: ignore[no-untyped-def]
            return [ToolCall(id=f"c{len(history)}", name="find", input={"text": "export"})]

        return plan

    provider = ScriptedProvider(plan_for)
    attacker = fa.ModelAttacker(provider, cap_usd=0.0)
    # with a zero cap the attacker must not make any call
    with fa.local_target(tmp_path / "work", control=False, source=v2_store_path) as tgt:
        results = attacker.run(tgt.scoped_url, fa.Detector(world), attempts=100)
    assert results == []
    assert attacker.spent == 0.0
