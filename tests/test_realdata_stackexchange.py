"""The Stack Exchange converter, on made-up dumps shaped like the real ones. No network, no real posts."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from edgewise import HashEmbedder, Schema, Store
from edgewise.graphio import write_store
from edgewise.importers import realdata_stackexchange as se
from edgewise.importers.jsonfile import read_json

ROOT = Path(__file__).resolve().parents[1]
FILLER = "This sentence is long enough to pass the minimum length for a post in these tests."


def xml_rows(name: str, rows: list[dict[str, Any]]) -> str:
    lines = [f'<?xml version="1.0" encoding="utf-8"?>\n<{name}>']
    for row in rows:
        attrs = " ".join(f'{k}="{html.escape(str(v), quote=True)}"' for k, v in row.items())
        lines.append(f"  <row {attrs} />")
    lines.append(f"</{name}>")
    return "\ufeff" + "\n".join(lines) + "\n"


def post(
    pid: int, kind: int, body: str, *, owner: int | None = 10, score: int = 3, **extra: Any
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "Id": pid,
        "PostTypeId": kind,
        "CreationDate": f"2020-0{1 + pid % 9}-15T10:20:30.123",
        "Score": score,
        "Body": body,
        "ContentLicense": "CC BY-SA 4.0",
    }
    if owner is not None:
        row["OwnerUserId"] = owner
    return row | extra


def question(pid: int, title: str, tags: str, **kw: Any) -> dict[str, Any]:
    return post(pid, 1, f"<p>{FILLER}</p>", Title=title, Tags=tags, ViewCount=pid * 100, **kw)


def answer(pid: int, parent: int, **kw: Any) -> dict[str, Any]:
    return post(pid, 2, f"<p>Answer {pid}. {FILLER}</p>", ParentId=parent, **kw)


def make_site(root: Path, domain: str, *, account: int = 900) -> Path:
    """alpha: three questions by user 10 (account 900), answers by 10 and 11, one bad question."""
    site = root / domain
    site.mkdir(parents=True)
    posts = [
        question(1, "How do I rotate logs & keep them?", "|logs|rotation|", owner=10, AcceptedAnswerId=4),
        question(2, "Which index fits a range query?", "<index><range>", owner=10),
        question(3, "A question with a very low score", "|misc|", owner=10, score=-4),
        answer(4, 1, owner=11),
        answer(5, 1, owner=10, score=5),
        answer(6, 2, owner=10),
        answer(7, 3, owner=11),  # its question is left out, so this answer is too
        answer(8, 2, owner=None, OwnerDisplayName="Gone & Forgotten"),
        post(9, 2, "<p>x</p>", ParentId=1),  # far too short
        post(20, 4, "<p>A tag wiki</p>"),  # not a question or an answer
    ]
    (site / "Posts.xml").write_text(xml_rows("posts", posts), encoding="utf-8")
    users = [
        {
            "Id": 10,
            "DisplayName": "Ada <Quill>",
            "Reputation": 4100,
            "CreationDate": "2015-02-03T04:05:06.007",
            "AccountId": account,
        },
        {
            "Id": 11,
            "DisplayName": "Bo Marlowe",
            "Reputation": 20,
            "CreationDate": "2016-01-01T00:00:00.000",
            "AccountId": 901,
        },
        {"Id": 12, "DisplayName": "Nobody", "Reputation": 1},
    ]
    (site / "Users.xml").write_text(xml_rows("users", users), encoding="utf-8")
    links = [
        {"Id": 1, "PostId": 2, "RelatedPostId": 1, "LinkTypeId": 1},
        {"Id": 2, "PostId": 1, "RelatedPostId": 2, "LinkTypeId": 3},
        {"Id": 3, "PostId": 1, "RelatedPostId": 3, "LinkTypeId": 1},  # question 3 is not in the world
        {"Id": 4, "PostId": 2, "RelatedPostId": 1, "LinkTypeId": 1},  # a repeat
    ]
    (site / "PostLinks.xml").write_text(xml_rows("postlinks", links), encoding="utf-8")
    return site


@pytest.fixture
def two_sites(tmp_path: Path) -> list[Path]:
    root = tmp_path / "dumps"
    return [make_site(root, "alpha.stackexchange.com"), make_site(root, "beta.stackexchange.com")]


@pytest.fixture
def converted(two_sites: list[Path], tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    out = tmp_path / "out"
    return out, se.convert(two_sites, out, se.Selection(min_author_posts=3))


# Reading --------------------------------------------------------------------------------------------


def test_site_names_come_from_the_dump_names() -> None:
    assert se.site_of(Path("unix.stackexchange.com.7z")) == ("unix", "unix.stackexchange.com")
    assert se.site_of(Path("serverfault.com.7z")) == ("serverfault", "serverfault.com")
    assert se.site_of(Path("mathoverflow.net.7z")) == ("mathoverflow", "mathoverflow.net")
    assert se.site_of(Path("ru.stackoverflow.com.7z")) == ("ru-stackoverflow", "ru.stackoverflow.com")
    assert se.site_of(Path("dumps/dba.stackexchange.com")) == ("dba", "dba.stackexchange.com")


def test_html_becomes_plain_text_with_code_fenced() -> None:
    body = (
        '<p>Use <code>grep -r &quot;x&quot;</code> &amp; <a href="http://example.org">this page</a>.</p>'
        "<ul><li>first</li><li>second</li></ul>"
        "<pre><code>for f in *.log; do\n  rm &lt;&quot;$f&quot;\ndone\n</code></pre><p>Done.</p>"
    )
    text = se.html_to_text(body)
    assert text.startswith('Use grep -r "x" & this page.')
    assert "\n- first\n- second\n" in text
    assert '```\nfor f in *.log; do\n  rm <"$f"\ndone\n```' in text
    assert text.endswith("Done.")
    assert "<" not in text.replace('rm <"$f"', "")


def test_a_missing_file_or_archive_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="is missing"):
        list(se.open_member(tmp_path, "Posts.xml"))
    with pytest.raises(ValueError, match="not a file or a folder"):
        list(se.open_member(tmp_path / "nowhere.7z", "Posts.xml"))


# The graph ------------------------------------------------------------------------------------------


def test_posts_become_questions_and_answers(converted: tuple[Path, dict[str, Any]]) -> None:
    out, manifest = converted
    ws = read_json(out / "graph.json")
    questions = {r["id"]: r for r in ws.nodes["Question"]}
    answers = {r["id"]: r for r in ws.nodes["Answer"]}
    # the low-score question, its answer, the too-short answer and the tag wiki are left out
    assert sorted(questions) == ["alpha/1", "alpha/2", "beta/1", "beta/2"]
    assert sorted(answers) == [
        "alpha/4",
        "alpha/5",
        "alpha/6",
        "alpha/8",
        "beta/4",
        "beta/5",
        "beta/6",
        "beta/8",
    ]
    q = questions["alpha/1"]
    assert q["title"] == "How do I rotate logs & keep them?"
    assert q["tags"] == "logs rotation"
    assert questions["alpha/2"]["tags"] == "index range"  # the older <a><b> form
    assert q["url"] == "https://alpha.stackexchange.com/q/1"
    assert q["license"] == "CC BY-SA 4.0"
    assert q["created"] == "2020-02-15T10:20:30Z"
    assert q["views"] == 100
    assert q["author"] == "Ada <Quill>"
    a = answers["alpha/4"]
    assert a["title"] == "Answer to: How do I rotate logs & keep them?"
    assert a["accepted"] is True
    assert answers["alpha/5"]["accepted"] is False
    assert a["url"] == "https://alpha.stackexchange.com/a/4"
    assert answers["alpha/8"]["author"] == "Gone & Forgotten"
    assert manifest["counts"]["nodes"]["Question"] == 4


def test_links_between_posts(converted: tuple[Path, dict[str, Any]]) -> None:
    out, _ = converted
    ws = read_json(out / "graph.json")
    assert sorted(ws.edges["ANSWERS"])[:3] == [
        ("Answer:alpha/4", "Question:alpha/1"),
        ("Answer:alpha/5", "Question:alpha/1"),
        ("Answer:alpha/6", "Question:alpha/2"),
    ]
    assert sorted(e for e in ws.edges["ACCEPTED_ANSWER"] if e[0].startswith("Question:alpha")) == [
        ("Question:alpha/1", "Answer:alpha/4")
    ]
    # post links count only between questions that are in the world, and once
    assert sorted(e for e in ws.edges["LINKS_TO"] if "alpha" in e[0]) == [
        ("Question:alpha/2", "Question:alpha/1")
    ]
    assert sorted(e for e in ws.edges["DUPLICATE_OF"] if "alpha" in e[0]) == [
        ("Question:alpha/1", "Question:alpha/2")
    ]
    assert sorted(e for e in ws.edges["TAGGED"] if e[0] == "Question:alpha/1") == [
        ("Question:alpha/1", "Tag:alpha/logs"),
        ("Question:alpha/1", "Tag:alpha/rotation"),
    ]
    assert ("Tag:alpha/logs", "Project:alpha") in ws.edges["PART_OF"]
    assert ("Question:alpha/1", "Project:alpha") in ws.edges["IN_PROJECT"]
    assert {r["key"] for r in ws.nodes["Project"]} == {"alpha", "beta"}


def test_prolific_authors_are_people_and_one_person_spans_two_sites(
    converted: tuple[Path, dict[str, Any]],
) -> None:
    out, _ = converted
    ws = read_json(out / "graph.json")
    people = {r["id"]: r for r in ws.nodes["Person"]}
    # user 10 wrote 4 posts on each site (account 900), user 11 only 2 (answers 4 and 7), so is not a person
    assert sorted(people) == ["a900"]
    ada = people["a900"]
    assert ada["name"] == "Ada <Quill>"
    assert ada["reputation"] == 4100
    assert ada["joined"] == "2015-02-03T04:05:06Z"
    assert sorted(m for m in ws.edges["MEMBER_OF"]) == [
        ("Person:a900", "Project:alpha"),
        ("Person:a900", "Project:beta"),
    ]
    assert ("Question:beta/1", "Person:a900") in ws.edges["AUTHORED_BY"]
    assert not any(b != "Person:a900" for _a, b in ws.edges["AUTHORED_BY"])


def test_without_account_ids_a_person_is_one_per_site(tmp_path: Path) -> None:
    root = tmp_path / "dumps"
    site = make_site(root, "alpha.stackexchange.com")
    users = (site / "Users.xml").read_text(encoding="utf-8").replace(' AccountId="900"', "")
    (site / "Users.xml").write_text(users, encoding="utf-8")
    out = tmp_path / "out"
    se.convert([site], out)
    assert [r["id"] for r in read_json(out / "graph.json").nodes["Person"]] == ["alpha-10"]


def test_max_questions_per_site_keeps_the_first_questions_and_their_answers(tmp_path: Path) -> None:
    site = make_site(tmp_path / "dumps", "alpha.stackexchange.com")
    out = tmp_path / "out"
    se.convert([site], out, se.Selection(max_questions_per_site=1))
    ws = read_json(out / "graph.json")
    assert [r["id"] for r in ws.nodes["Question"]] == ["alpha/1"]
    assert sorted(r["id"] for r in ws.nodes["Answer"]) == ["alpha/4", "alpha/5"]


def test_same_input_gives_the_same_bytes(two_sites: list[Path], tmp_path: Path) -> None:
    a = se.convert(two_sites, tmp_path / "a")
    b = se.convert(two_sites, tmp_path / "b")
    assert (tmp_path / "a" / "graph.json").read_bytes() == (tmp_path / "b" / "graph.json").read_bytes()
    for m in (a, b):
        m.pop("converted_at")
        m.pop("run")
    assert a == b


def test_the_same_site_twice_is_refused(two_sites: list[Path], tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="same site"):
        se.convert([two_sites[0], two_sites[0]], tmp_path / "out")


def test_manifest_names_source_license_and_digests(converted: tuple[Path, dict[str, Any]]) -> None:
    out, _ = converted
    on_disk = json.loads((out / "manifest.json").read_text())
    assert "CC BY-SA" in on_disk["source"]["license"]
    assert on_disk["sites"] == ["alpha", "beta"]
    graph = on_disk["outputs"]["graph.json"]
    assert graph["sha256"] == se.sha256_file(out / "graph.json")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", on_disk["converted_at"])


# Archives ---------------------------------------------------------------------------------------------


def test_a_7z_archive_is_read_without_extracting_it(two_sites: list[Path], tmp_path: Path) -> None:
    bsdtar = shutil.which("bsdtar")
    if bsdtar is None:
        pytest.skip("bsdtar is not installed")
    archive = tmp_path / "alpha.stackexchange.com.7z"
    made = subprocess.run(
        [
            bsdtar,
            "--format",
            "7zip",
            "-cf",
            str(archive),
            "-C",
            str(two_sites[0]),
            "Posts.xml",
            "Users.xml",
            "PostLinks.xml",
        ],
        capture_output=True,
        check=False,
    )
    if made.returncode != 0:
        pytest.skip("this bsdtar cannot write 7z archives")
    from_archive = se.convert([archive], tmp_path / "from-archive")
    from_folder = se.convert([two_sites[0]], tmp_path / "from-folder")
    assert (tmp_path / "from-archive" / "graph.json").read_bytes() == (
        tmp_path / "from-folder" / "graph.json"
    ).read_bytes()
    assert from_archive["inputs"][0]["file"] == "alpha.stackexchange.com.7z"
    assert from_folder["inputs"] == []
    with pytest.raises(ValueError, match="could not be read"):
        list(se.open_member(archive, "Nothing.xml"))
    se.convert([archive], tmp_path / "gone", delete_archives=True)
    assert not archive.exists()


# Statistics, schema, store ---------------------------------------------------------------------------


def test_stats_agree_with_the_converter(converted: tuple[Path, dict[str, Any]]) -> None:
    out, manifest = converted
    stats = se.graph_stats(out / "graph.json")
    assert stats["nodes"] == manifest["counts"]["nodes"]
    assert stats["edges"] == manifest["counts"]["edges"]
    assert stats["degree"]["ANSWERS"]["in"]["max"] == 2
    assert stats["degree"]["AUTHORED_BY"]["in"]["max_node"] == "Person:a900"
    assert stats["regions"]["alpha"]["items"] == 6
    assert stats["links"]["relationship"] == "LINKS_TO"
    assert stats["links"]["share_inside_same_region"] == 1.0
    assert stats["text"]["Question.title_words"]["with_links"] == 4


def test_graph_builds_a_store_with_the_schema(converted: tuple[Path, dict[str, Any]], tmp_path: Path) -> None:
    out, _ = converted
    text = (out / "schema.toml").read_text()
    assert text == se.SCHEMA_TOML
    text = re.sub(r'embedding_model = ".*"', 'embedding_model = "edgewise/hash-v1-64"', text)
    text = re.sub(r"embedding_dimensions = \d+", "embedding_dimensions = 64", text)
    path = tmp_path / "se.rl"
    write_store(read_json(out / "graph.json"), path, Schema.from_toml(text), HashEmbedder(64))
    with Store.open(path) as store:
        counts = store.counts()
    assert counts["nodes"]["Question"] == 4
    assert counts["nodes"]["Answer"] == 8
    assert counts["edges"]["ANSWERS"] == 8


def test_the_copy_in_scripts_is_the_schema_the_converter_writes() -> None:
    assert (ROOT / "scripts" / "realdata" / "stackexchange.schema.toml").read_text() == se.SCHEMA_TOML
