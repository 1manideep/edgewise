"""The OpenAlex converter, on a few made-up works shaped like OpenAlex's API output. No network."""

from __future__ import annotations

import gzip
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from edgewise import HashEmbedder, Schema, Store
from edgewise.graphio import Workspace, write_store
from edgewise.importers import realdata_openalex as oa
from edgewise.importers.jsonfile import read_json

ROOT = Path(__file__).resolve().parents[1]
OA = "https://openalex.org/"


def inverted(text: str) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for i, word in enumerate(text.split()):
        index.setdefault(word, []).append(i)
    return index


SUBFIELDS = {1702: "Artificial Intelligence", 1707: "Computer Vision and Pattern Recognition"}
FILLER = " ".join(f"word{i}" for i in range(30))


def raw_work(
    n: int,
    title: str,
    *,
    authors: tuple[tuple[int, str], ...] = (),
    refs: tuple[int, ...] = (),
    year: int = 2022,
    field: int = 17,
    subfield: int = 1702,
    lang: str = "en",
    retracted: bool = False,
    abstract: str | None = None,
    source: int | None = 7,
    topic: int = 100,
) -> dict[str, Any]:
    return {
        "id": f"{OA}W{n}",
        "title": title,
        "display_name": title,
        "publication_year": year,
        "publication_date": f"{year}-03-05",
        "type": "article",
        "language": lang,
        "doi": f"https://doi.org/10.1234/made-up-{n}",
        "cited_by_count": n * 10,
        "is_retracted": retracted,
        "referenced_works": [f"{OA}W{r}" for r in refs],
        "abstract_inverted_index": inverted(abstract if abstract is not None else f"About {title}. {FILLER}"),
        "authorships": [
            {
                "author": {
                    "id": f"{OA}A{a}",
                    "display_name": name,
                    "orcid": f"https://orcid.org/0000-0001-0000-000{a % 10}",
                },
                "institutions": [{"id": f"{OA}I1", "display_name": "Invented Institute"}],
            }
            for a, name in authors
        ],
        "primary_location": {
            "source": {
                "id": f"{OA}S{source}",
                "display_name": "Journal of Made-Up Results",
                "type": "journal",
                "host_organization_name": "Invented Press",
            }
        }
        if source
        else {},
        "primary_topic": {
            "id": f"{OA}T{topic}",
            "display_name": "Invented topic",
            "subfield": {"id": f"{OA}subfields/{subfield}", "display_name": SUBFIELDS[subfield]},
            "field": {"id": f"{OA}fields/{field}", "display_name": "Computer Science"},
        },
    }


ADA = (1, "Ada Quill")
BO = (2, "Bo Marlowe")
CY = (3, "Cy Tern")

WORKS = [
    raw_work(1, "Graph walks <i>in</i> practice", authors=(ADA, BO), refs=(2, 3, 99)),
    raw_work(2, "Region limits", authors=(ADA, CY), refs=(3,), subfield=1707),
    raw_work(3, "Hub nodes", authors=(ADA,), refs=(1, 3)),  # a cite of itself is dropped
    raw_work(4, "Only two works for Bo", authors=(BO,), refs=(1,)),
    # left out: retracted, wrong language, another field, outside the years, too short, no abstract
    raw_work(10, "Retracted", authors=(ADA,), retracted=True),
    raw_work(11, "Autre langue", authors=(ADA,), lang="fr"),
    raw_work(12, "A medical paper", authors=(ADA,), field=27),
    raw_work(13, "Too old", authors=(ADA,), year=2005),
    raw_work(14, "Too short", authors=(ADA,), abstract="Only five words here."),
    raw_work(15, "No abstract at all", abstract=""),
]


def write_inputs(folder: Path, works: list[dict[str, Any]] | None = None) -> Path:
    works = WORKS if works is None else works
    folder.mkdir(parents=True, exist_ok=True)
    with gzip.open(folder / "works-a.jsonl.gz", "wt", encoding="utf-8") as f:
        for w in works[:5]:
            f.write(json.dumps(w) + "\n")
        f.write("\n")  # a blank line, and a broken one, are skipped
        f.write("{not json\n")
    # the second file repeats work 1, which is read once
    (folder / "works-b.jsonl").write_text(
        "".join(json.dumps(w) + "\n" for w in [*works[5:], works[0]]), encoding="utf-8"
    )
    return folder


@pytest.fixture
def converted(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    raw = write_inputs(tmp_path / "raw")
    out = tmp_path / "out"
    manifest = oa.convert([raw], out, oa.Selection(min_author_works=2))
    return out, manifest


# Reading one work ----------------------------------------------------------------------------------


def test_clean_text_removes_markup_and_control_characters() -> None:
    assert (
        oa.clean_text("Graph  <i>walks</i>\n in <jats:p>practice</jats:p>\x00") == "Graph walks in practice"
    )
    assert oa.clean_text("H<sub>2</sub>O &amp; more") == "H2O & more"
    assert oa.clean_text(None) == ""


def test_abstract_is_rebuilt_in_order_and_loses_its_lead_word() -> None:
    index = {"Abstract": [0], "Background:": [1], "Graphs": [2], "walk.": [3]}
    assert oa.abstract_text(index) == "Background: Graphs walk."
    assert oa.abstract_text({"Hello": [0], "world": [2]}) == "Hello world"
    assert oa.abstract_text(None) == ""


def test_normalize_work_keeps_what_the_world_uses() -> None:
    slim = oa.normalize_work(WORKS[0])
    assert slim is not None
    assert slim["id"] == "W1"
    assert slim["title"] == "Graph walks in practice"
    assert slim["refs"] == ["W2", "W3", "W99"]
    assert slim["authors"][0] == ["A1", "Ada Quill", "0000-0001-0000-0001", "Invented Institute"]
    assert slim["source"] == ["S7", "Journal of Made-Up Results", "journal", "Invented Press"]
    assert slim["topic"] == ["T100", "Invented topic"]
    assert slim["subfield"] == [
        "1702",
        "Artificial Intelligence",
    ]
    assert slim["doi"] == "10.1234/made-up-1"
    assert oa.normalize_work(slim) is slim  # a slim work passes through
    assert oa.normalize_work({"id": f"{OA}W5"}) is None  # no title
    assert oa.normalize_work({"title": "x"}) is None  # no id


def test_a_work_with_hundreds_of_authors_keeps_fifty_and_counts_all() -> None:
    crowd = raw_work(
        5, "A very large collaboration", authors=tuple((1000 + i, f"Author {i}") for i in range(300))
    )
    slim = oa.normalize_work(crowd)
    assert slim is not None
    assert len(slim["authors"]) == oa.MAX_AUTHORS
    assert slim["n_authors"] == 300
    row = oa._paper_row(slim)
    assert row["authors"].endswith("; and 275 more")


# The slice -----------------------------------------------------------------------------------------


def test_selection_leaves_out_what_does_not_belong() -> None:
    sel = oa.Selection()
    slims = {s["id"]: s for s in (oa.normalize_work(w) for w in WORKS) if s is not None}
    kept = sorted(i for i, s in slims.items() if sel.accepts(s))
    assert kept == ["W1", "W2", "W3", "W4"]
    assert oa.Selection(field=None, years=None).accepts(slims["W12"])  # any field, any year
    assert oa.Selection(years=None).accepts(slims["W13"])
    assert not oa.Selection(max_abstract_words=10).accepts(slims["W1"])


def test_input_files_are_found_in_name_order_and_missing_input_is_refused(tmp_path: Path) -> None:
    raw = write_inputs(tmp_path / "raw")
    assert [f.name for f in oa.input_files([raw])] == ["works-a.jsonl.gz", "works-b.jsonl"]
    with pytest.raises(ValueError, match="not a file or a folder"):
        oa.input_files([tmp_path / "nowhere"])
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match=r"no \.jsonl"):
        oa.input_files([empty])


# The graph -----------------------------------------------------------------------------------------


def test_graph_has_the_papers_links_and_regions(converted: tuple[Path, dict[str, Any]]) -> None:
    out, manifest = converted
    ws = read_json(out / "graph.json")
    papers = {r["id"]: r for r in ws.nodes["Paper"]}
    assert sorted(papers) == ["W1", "W2", "W3", "W4"]
    assert papers["W1"]["title"] == "Graph walks in practice"
    assert papers["W1"]["published"] == "2022-03-05T00:00:00Z"
    assert papers["W1"]["year"] == 2022
    assert papers["W1"]["authors"] == "Ada Quill; Bo Marlowe"
    assert papers["W1"]["venue"] == "Journal of Made-Up Results"
    # a citation is kept only when both ends are in the slice: W99 is not, and W3 does not cite itself
    assert sorted(ws.edges["CITES"]) == [
        ("Paper:W1", "Paper:W2"),
        ("Paper:W1", "Paper:W3"),
        ("Paper:W2", "Paper:W3"),
        ("Paper:W3", "Paper:W1"),
        ("Paper:W4", "Paper:W1"),
    ]
    assert sorted(ws.edges["IN_PROJECT"]) == [
        ("Paper:W1", "Project:AI"),
        ("Paper:W2", "Project:VISION"),
        ("Paper:W3", "Project:AI"),
        ("Paper:W4", "Project:AI"),
    ]
    assert {r["key"] for r in ws.nodes["Project"]} == {"AI", "VISION"}
    assert [r["id"] for r in ws.nodes["Venue"]] == ["S7"]
    assert len(ws.edges["PUBLISHED_IN"]) == 4
    assert [r["id"] for r in ws.nodes["Topic"]] == ["T100"]
    assert ws.edges["PART_OF"][0][1].startswith("Project:")
    assert manifest["counts"]["nodes"] == {"Paper": 4, "Person": 2, "Project": 2, "Topic": 1, "Venue": 1}


def test_only_authors_with_enough_works_become_people(converted: tuple[Path, dict[str, Any]]) -> None:
    out, _ = converted
    ws = read_json(out / "graph.json")
    people = {r["id"]: r for r in ws.nodes["Person"]}
    # Ada has three works, Bo two (min_author_works is 2 here), Cy one
    assert sorted(people) == ["A1", "A2"]
    assert people["A1"]["works"] == 3
    assert people["A1"]["institution"] == "Invented Institute"
    assert people["A1"]["orcid"] == "0000-0001-0000-0001"
    assert ("Paper:W2", "Person:A3") not in ws.edges["AUTHORED_BY"]
    assert sorted(ws.edges["AUTHORED_BY"]) == [
        ("Paper:W1", "Person:A1"),
        ("Paper:W1", "Person:A2"),
        ("Paper:W2", "Person:A1"),
        ("Paper:W3", "Person:A1"),
        ("Paper:W4", "Person:A2"),
    ]
    # Ada published in both subfields; Bo only in one
    assert sorted(ws.edges["MEMBER_OF"]) == [
        ("Person:A1", "Project:AI"),
        ("Person:A1", "Project:VISION"),
        ("Person:A2", "Project:AI"),
    ]


def test_with_the_default_threshold_only_ada_is_a_person(tmp_path: Path) -> None:
    out = tmp_path / "out"
    oa.convert([write_inputs(tmp_path / "raw")], out)
    ws = read_json(out / "graph.json")
    assert [r["id"] for r in ws.nodes["Person"]] == ["A1"]  # three works; Bo has two and Cy one
    assert {b for _a, b in ws.edges["AUTHORED_BY"]} == {"Person:A1"}
    assert "Bo Marlowe" in ws.nodes["Paper"][0]["authors"]  # the names are still searchable text


def test_same_input_gives_the_same_bytes(tmp_path: Path) -> None:
    raw = write_inputs(tmp_path / "raw")
    a = oa.convert([raw], tmp_path / "a", oa.Selection(min_author_works=2))
    b = oa.convert([raw], tmp_path / "b", oa.Selection(min_author_works=2))
    assert (tmp_path / "a" / "graph.json").read_bytes() == (tmp_path / "b" / "graph.json").read_bytes()
    for m in (a, b):
        m.pop("converted_at")
        m.pop("run")
    assert a == b


def test_max_items_takes_the_first_works_in_input_order(tmp_path: Path) -> None:
    out = tmp_path / "out"
    oa.convert([write_inputs(tmp_path / "raw")], out, oa.Selection(max_items=2))
    ws = read_json(out / "graph.json")
    assert [r["id"] for r in ws.nodes["Paper"]] == ["W1", "W2"]
    assert ws.edges["CITES"] == [("Paper:W1", "Paper:W2")]


def test_nothing_selected_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no work passed"):
        oa.convert([write_inputs(tmp_path / "raw")], tmp_path / "out", oa.Selection(field="99"))


def test_manifest_names_source_license_and_digests(converted: tuple[Path, dict[str, Any]]) -> None:
    out, manifest = converted
    on_disk = json.loads((out / "manifest.json").read_text())
    assert on_disk["source"]["license"] == "CC0 1.0"
    assert on_disk["source"]["name"] == "OpenAlex"
    assert {i["file"] for i in on_disk["inputs"]} == {"works-a.jsonl.gz", "works-b.jsonl"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", i["sha256"]) for i in on_disk["inputs"])
    graph = on_disk["outputs"]["graph.json"]
    assert graph["sha256"] == oa.sha256_file(out / "graph.json")
    assert graph["bytes"] == (out / "graph.json").stat().st_size
    assert on_disk["selection"]["field"] == "17"
    assert manifest["works_read"] == 11
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", on_disk["converted_at"])


# Streaming back and statistics ---------------------------------------------------------------------


def test_iter_graph_streams_in_batches_and_matches_the_json(converted: tuple[Path, dict[str, Any]]) -> None:
    out, _ = converted
    whole = json.loads((out / "graph.json").read_text())
    seen: dict[str, dict[str, list[Any]]] = {"nodes": {}, "edges": {}}
    for kind, name, rows in oa.iter_graph(out / "graph.json", batch=2):
        assert 0 < len(rows) <= 2
        seen[kind].setdefault(name, []).extend(rows)
    assert seen["nodes"] == whole["nodes"]
    assert seen["edges"] == whole["edges"]


def test_stats_agree_with_the_converter_and_count_degrees(converted: tuple[Path, dict[str, Any]]) -> None:
    out, manifest = converted
    stats = oa.graph_stats(out / "graph.json")
    assert stats["nodes"] == manifest["counts"]["nodes"]
    assert stats["edges"] == manifest["counts"]["edges"]
    cites = stats["degree"]["CITES"]
    assert cites["in"]["max"] == 2
    assert cites["in"]["max_node"] == "Paper:W3"
    assert cites["out"]["max"] == 2
    assert cites["out"]["max_node"] == "Paper:W1"
    assert stats["degree"]["AUTHORED_BY"]["in"]["max_node"] == "Person:A1"
    assert stats["degree"]["AUTHORED_BY"]["in"]["max"] == 3
    assert stats["regions"] == {
        "AI": {"name": "Artificial Intelligence", "items": 3},
        "VISION": {"name": "Computer Vision and Pattern Recognition", "items": 1},
    }
    # W1->W2 crosses regions (artificial intelligence to vision), W2->W3 too; the other three stay inside
    assert stats["links"] == {
        "relationship": "CITES",
        "total": 5,
        "inside_same_region": 3,
        "share_inside_same_region": 0.6,
    }
    assert stats["text"]["Paper.abstract_words"]["with_links"] == 4


# It is a real Edgewise graph ------------------------------------------------------------------------


def test_graph_builds_a_store_with_the_schema(converted: tuple[Path, dict[str, Any]], tmp_path: Path) -> None:
    out, _ = converted
    text = (out / "schema.toml").read_text()
    assert text == oa.SCHEMA_TOML
    text = re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-64"', text)
    text = re.sub(r"embedding_dimensions = \d+", "embedding_dimensions = 64", text)
    schema = Schema.from_toml(text)
    ws = read_json(out / "graph.json")
    assert isinstance(ws, Workspace)
    path = tmp_path / "oa.rl"
    write_store(ws, path, schema, HashEmbedder(64))
    with Store.open(path) as store:
        counts = store.counts()
    assert counts["nodes"]["Paper"] == 4
    assert counts["edges"]["CITES"] == 5


def test_the_copy_in_scripts_is_the_schema_the_converter_writes() -> None:
    assert (ROOT / "scripts" / "realdata" / "openalex.schema.toml").read_text() == oa.SCHEMA_TOML


# The fetch script, against a fake API -----------------------------------------------------------------


@pytest.fixture
def fetch_module() -> Any:
    path = ROOT / "scripts" / "realdata" / "openalex_fetch.py"
    spec = importlib.util.spec_from_file_location("openalex_fetch_under_test", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def fake_api(total: int, calls: list[str]) -> Any:
    """A stand-in for get_page: ``total`` works in any window, 200 a page, none beyond page 50."""

    def get_page(url: str, ctx: Any) -> dict[str, Any]:
        calls.append(url)
        page = int(re.search(r"[&?]page=(\d+)", url).group(1))  # type: ignore[union-attr]
        if page > 50:
            raise AssertionError("asked past the 10,000-work limit")
        start = (page - 1) * 200
        n = max(0, min(200, total - start))
        return {"meta": {"count": total, "cost_usd": 0.0001}, "results": [WORKS[0]] * n}

    return get_page


def test_month_windows_cover_every_day_of_the_years(fetch_module: Any) -> None:
    windows = fetch_module.month_windows(2023, 2024)
    assert len(windows) == 24
    assert windows[0] == (date(2023, 1, 1), date(2023, 1, 31))
    assert windows[13] == (date(2024, 2, 1), date(2024, 2, 29))


def test_window_fetches_its_share_and_writes_one_file(
    fetch_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(fetch_module, "get_page", fake_api(5000, calls))
    f = fetch_module.Fetcher(tmp_path, "17", None)
    assert f.window(date(2023, 3, 1), date(2023, 3, 31), 450) == 450
    assert len(calls) == 3  # pages 1 to 3 hold the first 450 works
    name = tmp_path / "works-20230301-20230331.jsonl.gz"
    with gzip.open(name, "rt") as fh:
        assert sum(1 for _ in fh) == 450
    assert f.window(date(2023, 3, 1), date(2023, 3, 31), 450) == 450
    assert len(calls) == 3
    assert "from_publication_date:2023-03-01" in calls[0]
    assert "to_publication_date:2023-03-31" in calls[0]
    assert "api_key" not in calls[0]


def test_a_window_over_ten_thousand_is_halved(
    fetch_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(fetch_module, "get_page", fake_api(14000, calls))
    f = fetch_module.Fetcher(tmp_path, "17", "k")
    got = f.window(date(2024, 12, 1), date(2024, 12, 31), 14000)
    assert got == 14000
    files = sorted(p.name for p in tmp_path.glob("works-*.jsonl.gz"))
    assert files == ["works-20241201-20241216.jsonl.gz", "works-20241217-20241231.jsonl.gz"]
    assert all("api_key=k" in c for c in calls)


def test_a_refusal_stops_cleanly_and_keeps_what_was_saved(
    fetch_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(url: str, ctx: Any) -> dict[str, Any]:
        raise fetch_module.BudgetStop("HTTP 429: budget spent")

    monkeypatch.setattr(fetch_module, "get_page", refuse)
    f = fetch_module.Fetcher(tmp_path, "17", None)
    assert f.window(date(2023, 1, 1), date(2023, 1, 31), 100) == 0
    assert f.stop.is_set()
    assert not list(tmp_path.glob("works-*"))
    assert f.window(date(2023, 2, 1), date(2023, 2, 28), 100) == 0  # no further request once stopped


def test_a_world_with_no_links_is_still_valid(tmp_path: Path) -> None:
    lonely = [raw_work(1, "A paper that cites nothing and has no author", source=None)]
    out = tmp_path / "out"
    oa.convert([write_inputs(tmp_path / "raw", lonely)], out)
    whole = json.loads((out / "graph.json").read_text())
    assert list(whole["edges"]) == [
        "IN_PROJECT",
        "IN_TOPIC",
        "PART_OF",
    ]  # no CITES, AUTHORED_BY or PUBLISHED_IN
    assert [(kind, name) for kind, name, _rows in oa.iter_graph(out / "graph.json")][-1] == (
        "edges",
        "PART_OF",
    )
    stats = oa.graph_stats(out / "graph.json")
    assert stats["links"]["total"] == 0
    assert stats["links"]["share_inside_same_region"] is None
