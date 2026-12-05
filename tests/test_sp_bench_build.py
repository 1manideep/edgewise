"""``edgewise demo generate --world v2`` embeds ahead of the store on worker threads, as the demo's
build does (``demo.worlds.Ahead``): the same batches, so the same vectors and the same graph digest.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

import edgewise.embed
from edgewise.cli import app
from edgewise.demo import worlds
from edgewise.demo.generate_v2 import build_world
from edgewise.graphio import write_store
from edgewise.schema import Schema
from tests.conftest import DIMS, ROOT
from tests.test_firstrun_speed import BatchBound, vectors

V2_SCHEMA = ROOT / "world-v2.schema.toml"


def test_the_bench_build_embeds_ahead_and_every_vector_is_the_plain_builds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an embedder whose vectors move with their batch, as the real model's do, the bench's build
    stores exactly the vectors of a plain build: Ahead computed every batch the store asked for."""
    schema_file = tmp_path / "v2.schema.toml"
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    schema_file.write_text(re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text))
    monkeypatch.setattr(edgewise.embed, "embedder_for", lambda name, dims: BatchBound(dims))
    handed: list[int] = []

    class Seen(worlds.Ahead):
        def __init__(self, inner: object, planned: Sequence[Sequence[str]], workers: int) -> None:
            handed.append(len(planned))
            super().__init__(inner, planned, workers)  # type: ignore[arg-type]

    monkeypatch.setattr(worlds, "Ahead", Seen)
    out = tmp_path / "w.rl"
    args = ["demo", "generate", "--world", "v2", "--scale", "0.25", "--out", str(out)]
    result = CliRunner().invoke(app, [*args, "--mirror", str(tmp_path / "m"), "--schema", str(schema_file)])
    assert result.exit_code == 0, result.output
    assert handed
    assert handed[0] > 1
    plain = tmp_path / "plain.rl"
    world = build_world(7, 0.25)
    write_store(
        world.workspace,
        plain,
        Schema.load(schema_file),
        BatchBound(DIMS),
        store_id="world-v2-seed-7-scale-0.25",
    )
    assert vectors(out) == vectors(plain)
