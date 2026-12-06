"""The large-scale check's driver (scripts/check_1m.py), run end to end at a tiny scale: world v2 at scale
1 and a hand-made Stack Exchange world, every phase in its own process, the region checked by the
independent search, briefs from tiles equal to briefs from the full store."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_1m.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("check_1m", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_1m"] = mod
    spec.loader.exec_module(mod)
    return mod


c1m = _load()


def _book(out: Path) -> dict[str, Any]:
    return json.loads((out / "check.json").read_text())


def _phase(out: Path, name: str) -> dict[str, Any]:
    return json.loads((out / f"phase-{name}.json").read_text())


# Pieces -------------------------------------------------------------------------------------------------


def test_pct_and_spread_use_nearest_rank() -> None:
    xs = [float(x) for x in range(1, 101)]
    assert c1m.pct(xs, 0.5) == 51.0
    assert c1m.pct(xs, 0.95) == 95.0
    assert c1m.pct([], 0.5) == 0.0
    s = c1m.spread([3.0, 1.0, 2.0])
    assert s["n"] == 3
    assert s["p50"] == 2.0
    assert s["max"] == 3.0


GRAPH = """{"nodes": {
"Project": [
{"key":"alpha","name":"Alpha"},
{"key":"beta","name":"Beta"},
{"key":"zeta","name":"Zeta"}
],
"Question": [
{"id":"alpha/1","title":"How do I list files, with commas?","body":"b","author":"x","url":"u","license":"l"},
{"id":"beta/2","title":"Second question","body":"b","author":"x","url":"u","license":"l"},
{"id":"zeta/3","title":"Private question","body":"b","author":"x","url":"u","license":"l"}
],
"Person": [
{"id":"p1","name":"Pat"}
]
}, "edges": {
"IN_PROJECT": [
["Question:alpha/1","Project:alpha"],
["Question:beta/2","Project:beta"],
["Question:zeta/3","Project:zeta"]
],
"AUTHORED_BY": [
["Question:alpha/1","Person:p1"],
["Question:zeta/3","Person:p1"]
],
"LINKS_TO": [
["Question:beta/2","Question:zeta/3"]
]
}}
"""


def test_iter_graph_streams_nodes_and_links(tmp_path: Path) -> None:
    p = tmp_path / "graph.json"
    p.write_text(GRAPH, encoding="utf-8")
    got = list(c1m.iter_graph(p))
    nodes = [(k, n, v) for k, n, v in got if k == "node"]
    links = [(n, v) for k, n, v in got if k == "link"]
    assert [n for _, n, _ in nodes] == ["Project"] * 3 + ["Question"] * 3 + ["Person"]
    assert nodes[3][2]["title"] == "How do I list files, with commas?"
    assert ("LINKS_TO", ("Question:beta/2", "Question:zeta/3")) in links
    assert len(links) == 6


def test_iter_graph_refuses_a_line_it_does_not_know(tmp_path: Path) -> None:
    p = tmp_path / "graph.json"
    p.write_text(GRAPH.replace('{"id":"p1","name":"Pat"}', "garbage"), encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected line"):
        list(c1m.iter_graph(p))


def _se_world(tmp_path: Path) -> Path:
    data = tmp_path / "se"
    data.mkdir()
    (data / "graph.json").write_text(GRAPH, encoding="utf-8")
    (data / "schema.toml").write_text(
        (ROOT / "scripts" / "realdata" / "stackexchange.schema.toml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return data


def test_independent_region_never_enters_what_the_scope_excludes(tmp_path: Path) -> None:
    """The private project's question is reached only through excluded ground (a link from a visible
    question and a shared author), so the independent search must leave it out."""
    data = _se_world(tmp_path)
    out = tmp_path / "run"
    out.mkdir()
    spec = {
        "dataset": "se",
        "data": str(data),
        "vectors": "none",
        "private": "zeta",
        "scope": str(out / "scope.toml"),
    }
    (out / "spec.json").write_text(json.dumps(spec))
    r = c1m.phase_world_real(out, spec)
    assert r["nodes"] == 7
    assert r["links"] == 6
    assert r["private"] == "zeta"
    found, label_of = c1m.independent_region(out / "scope.toml", out / "nodes.jsonl", out / "links.jsonl")
    assert "Question:zeta/3" not in found
    assert "Project:zeta" not in found
    assert {"Project:alpha", "Project:beta", "Question:alpha/1", "Question:beta/2", "Person:p1"} == set(found)
    assert found["Person:p1"] == 2
    assert len(label_of) == 7
    # The scope compiles against the schema the run wrote.
    from edgewise.schema import Schema
    from edgewise.scope import Scope, compile_scope

    compiled = compile_scope(Scope.load(out / "scope.toml"), Schema.load(out / "schema.toml"))
    assert "Project:zeta" not in (compiled.start or ())


# End to end ---------------------------------------------------------------------------------------------


def _run(argv: list[str]) -> int:
    return c1m.main(argv)


def test_world_v2_end_to_end_at_scale_one(tmp_path: Path) -> None:
    out = tmp_path / "v2"
    phases = "world,region,tiles,tilesj,serve,walker,compare"
    assert _run(["run", "--dataset", "v2", "--scale", "1", "--out", str(out), "--phases", phases]) == 0
    book = _book(out)
    assert set(book["phases"]) == set(phases.split(","))
    for name, rec in book["phases"].items():
        assert rec["rc"] == 0, (name, rec.get("error"))
        assert rec["wall_s"] > 0
        assert rec["peak_rss_mb"] > 0
    world = _phase(out, "world")
    assert world["nodes"] == world["jsonl"]["nodes"]
    assert world["links"] == world["jsonl"]["links"]
    assert world["region_opens"] is True
    region = _phase(out, "region")
    assert region["stored_equal"] is True
    assert region["compute_links_equal"] is True
    assert region["compute_links_depths_equal"] is True
    assert region["independent_members"] == world["members"]
    assert region["spot_inside_seen"] == region["spot_inside_n"]
    assert region["spot_outside_seen"] == 0
    assert region["nodes_outside"] > 0
    tiles, tilesj = _phase(out, "tiles"), _phase(out, "tilesj")
    assert tilesj["members"] == world["members"]
    assert tiles["report"]["members"] == tilesj["report"]["members"] == world["members"]
    assert tiles["report"]["gate"]["failures"] == []
    assert tiles["report"]["gate"]["control_caught"] is True
    assert tilesj["report"]["gate"]["failures"] == []
    serve = _phase(out, "serve")
    assert serve["members"] == world["members"]
    assert serve["unstable"] == []
    assert serve["warm"]["n"] == 30
    walker = _phase(out, "walker")
    assert walker["members"] == world["members"]
    assert walker["brief_ms"]["n"] == 30
    # A member's own title finds something (each find is a new question, not one long session).
    assert walker["find_title_hits"]["zero"] == 0, walker["find_title_hits"]
    cmp = _phase(out, "compare")
    assert cmp["walker_vs_tiles"]["same"] == 30, cmp
    # A rerun skips the finished phases.
    before = (out / "check.json").read_text()
    assert _run(["run", "--dataset", "v2", "--scale", "1", "--out", str(out), "--phases", "world"]) == 0
    assert (
        json.loads((out / "check.json").read_text())["phases"]["world"]
        == json.loads(before)["phases"]["world"]
    )


def test_real_data_end_to_end_on_a_hand_made_world(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = _se_world(tmp_path)
    out = tmp_path / "se-run"
    argv = ["run", "--dataset", "se", "--data", str(data), "--private", "zeta", "--out", str(out)]
    assert _run(argv) == 0
    book = _book(out)
    assert list(book["phases"]) == c1m.PHASES_REAL
    for name, rec in book["phases"].items():
        assert rec["rc"] == 0, (name, rec.get("error"))
    region = _phase(out, "region")
    assert region["independent_members"] == 5
    assert region["compute_links_equal"] is True
    assert region["stored_equal"] is True
    store = _phase(out, "store")
    assert store["nodes_written"] == 7
    assert store["links_written"] == 6
    assert store["members"] == 5
    qs = json.loads((out / "questions.json").read_text())
    assert any(q["id"].startswith("title:Question:") for q in qs)
    assert all("zeta" not in q["id"] for q in qs), "a question named an item the scope hides"
    assert any(q["id"].startswith("hub:") for q in qs)
    assert any(q["id"].startswith("loose:") for q in qs)
    cmp = _phase(out, "compare")
    named = [q for q in qs if not q["id"].startswith("loose:")]
    assert cmp["walker_vs_tiles"]["questions"] == len(named)
    assert cmp["walker_vs_tiles"]["same"] == len(named), cmp
    assert cmp["walker_vs_tiles_loose"]["questions"] == len(qs) - len(named)
    assert _run([*argv, "--phases", "counts"]) == 0
    counts = _phase(out, "counts")
    assert counts["questions"] == 3
    assert counts["duplicate_links"] == 0
    assert counts["duplicate_chains"]["closed_questions"] == 0
    assert all(counts["store_equals_jsonl"].values()), counts
    capsys.readouterr()
    assert _run(["report", str(out)]) == 0
    table = capsys.readouterr().out
    assert "| region members | 5 |" in table
    assert "phase world" in table


def test_a_phase_over_its_time_limit_is_stopped_and_recorded(tmp_path: Path) -> None:
    out = tmp_path / "slow"
    argv = ["run", "--dataset", "v2", "--scale", "1", "--out", str(out), "--phases", "world"]
    assert _run([*argv, "--timeout-min", "world=0.001"]) == 1
    rec = _book(out)["phases"]["world"]
    assert rec["rc"] != 0
    assert rec["stopped"].startswith("timeout")


def _model_or_skip() -> None:
    from edgewise.embed import EmbedderUnavailable, FastEmbedder

    try:
        FastEmbedder().embed_passages(["a quick check"])
    except EmbedderUnavailable:
        pytest.skip("the pinned embedding model is not in this machine's cache")


def test_vectors_are_embedded_once_and_the_builds_read_them(tmp_path: Path) -> None:
    """A run with ``--world-from`` and real vectors: the vectors phase embeds every text the store
    writes a vector for, in worker processes; the store and the tile build then embed nothing
    themselves, and a cached vector is the model's own (to the batch noise the store already allows)."""
    _model_or_skip()
    import numpy as np

    from edgewise.embed import FastEmbedder

    base = tmp_path / "base"
    assert _run(["run", "--dataset", "v2", "--scale", "1", "--out", str(base), "--phases", "world"]) == 0
    out = tmp_path / "vec-run"
    argv = ["run", "--dataset", "v2", "--scale", "1", "--out", str(out), "--world-from", str(base)]
    argv += ["--vectors", "model", "--embed-workers", "2", "--phases", "world,vectors,store,tilesj"]
    assert _run(argv) == 0
    world, vec = _phase(out, "world"), _phase(out, "vectors")
    assert world["nodes"] == _phase(base, "world")["nodes"]
    assert vec["distinct"] > 0
    assert vec["distinct"] <= vec["texts"]
    assert vec["embedded_now"] == vec["distinct"]
    assert vec["texts_per_s"] > 0
    store, tilesj = _phase(out, "store"), _phase(out, "tilesj")
    assert store["embed_cache"]["misses"] == 0
    assert store["embed_cache"]["hits"] == vec["texts"]
    assert store["members"] == _phase(base, "world")["members"]
    assert tilesj["embed_cache"]["misses"] == 0
    assert tilesj["embed_cache"]["hits"] > 0
    assert tilesj["report"]["gate"]["failures"] == []
    # A cached vector against the model's own, text by text.
    sch = c1m._model_schema(json.loads((out / "spec.json").read_text()))
    sample = list(c1m._embed_jobs(sch, out / "nodes.jsonl"))[:40]
    cached = np.asarray(c1m.CachedEmbedder(out / "vec").embed_passages(sample))
    direct = np.asarray(FastEmbedder().embed_passages(sample))
    cos = (cached * direct).sum(1) / (np.linalg.norm(cached, axis=1) * np.linalg.norm(direct, axis=1))
    assert cos.min() > 0.9999
    # A stopped run picks up where it was: only the missing shard is embedded again.
    shards = sorted((out / "vec").glob("s*.npy"))
    shards[-1].unlink()
    assert _run([*argv[:-1], "vectors", "--force"]) == 0
    again = _phase(out, "vectors")
    assert again["shards_already_done"] == again["shards"] - 1
    assert 0 < again["embedded_now"] <= again["shard_size"]
    assert again["shards"] > 2, "a small world still spreads over the workers"


def test_hubs_measures_the_busiest_and_median_members(tmp_path: Path) -> None:
    out = tmp_path / "hubs"
    argv = ["run", "--dataset", "v2", "--scale", "1", "--out", str(out), "--phases", "world,hubs"]
    assert _run(argv) == 0
    book = _book(out)
    assert book["spec"]["commit"], "every run names the commit it ran on"
    h = _phase(out, "hubs")
    links = _phase(out, "world")["links"]
    assert h["store_degree"]["n"] > 0
    assert sum(x["degree"] for x in h["store_top5"]) <= 2 * links
    assert h["store_top5"][0]["degree"] == h["store_degree"]["max"]
    assert h["region_degree"]["max"] >= h["region_degree"]["p99"] >= h["region_degree"]["p50"]
    assert h["hubs"] == sum(h["hubs_by_label"].values())
    busiest = [a for a in h["anchors"] if a["group"] == "busiest"]
    median = [a for a in h["anchors"] if a["group"] == "median"]
    assert busiest
    assert median
    assert min(a["degree"] for a in busiest) >= max(a["degree"] for a in median)
    for a in h["anchors"]:
        assert sum(a["connect_status"].values()) == c1m.HUB_TARGETS
    assert h["busiest_summary"]["anchors"] == len(busiest)
    assert all(a["find_hits"] > 0 for a in h["anchors"]), [a["find_hits"] for a in h["anchors"]]


def test_duplicate_chains_follow_links_and_catch_cycles() -> None:
    pairs = [("q1", "q2"), ("q2", "q3"), ("q4", "q3"), ("q5", "q6"), ("q6", "q5")]
    got = c1m.dup_chains(pairs)
    assert got["closed_questions"] == 5
    assert got["chain_length"] == {"1": 2, "2": 1}
    assert got["longer_than_one"] == 1
    assert got["cycles"] == 2
