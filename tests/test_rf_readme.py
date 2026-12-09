"""The README's first screen, its terms and its style, held to their sources.

1. The four first-screen numbers, in README.md and docs/DEVPOST.md, equal their committed sources: the
   generated headline block (bench/results/counted-test-2026-12-03) and Relate's own repository sweep
   (data/relate-repo/leak-check.md).
2. docs/glossary.md defines every term the README coins or links to it, and the README uses at most four
   coined terms before its results table.
3. README.md, docs/DEVPOST.md and docs/glossary.md carry no em or en dash.
4. The launch post's sentence is quoted the same in both, the publish-time placeholders sit in one place
   each, the Devpost's tools-disclosure paragraph is unchanged, and every README anchor another doc links
   to exists.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from edgewise.bench.report_v2 import readme_v2_blocks

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
DEVPOST = (ROOT / "docs" / "DEVPOST.md").read_text(encoding="utf-8")
GLOSSARY = (ROOT / "docs" / "glossary.md").read_text(encoding="utf-8")
LEAKS = (ROOT / "data" / "relate-repo" / "leak-check.md").read_text(encoding="utf-8")
TOP = readme_v2_blocks(ROOT / "bench" / "results")["top"]

FIRST_SCREEN = README.split("\n## Try it\n", 1)[0]
BEFORE_RESULTS = README.split("<!-- bench-v2-top:start -->", 1)[0]

LAUNCH_URL = "https://neo4j.com/blog/news/meet-relate-by-neo4j-an-embedded-database-for-ai-agents/"
# Word for word from the launch post (Nov 11, 2026), its typographic apostrophes included.
LAUNCH_SENTENCE = (
    "Agent coordination: several agents share one record of work on what\u2019s ready, who\u2019s on what, "
    "what blocks what, and what they\u2019ve found out."
)
DISCLOSURE = (
    "AI coding tools were used throughout. An AI coding agent wrote most of the code, tests, demo data and "
    "public questions from a design I directed, milestone by milestone, with every decision recorded in "
    "`docs/DESIGN.md`."
)

# Words Edgewise coins (or uses in its own sense). Plain words such as crew, store or owner are in the
# glossary too, but a reader does not have to learn them.
COINED = (
    "region",
    "brief",
    "grant",
    "scope",
    "fence",
    "receipt",
    "ratchet",
    "sky",
    "world",
    "arm",
    "ledger",
    "region index",
    "tile",
    "gate",
    "drift",
    "postings",
    "walker",
    "EwRegion",
)


def _num(text: str) -> int:
    return int(text.replace(",", ""))


def _top_row(arm: str) -> list[str]:
    """One arm's cells in the generated headline table, bold marks dropped."""
    row = next(line for line in TOP.splitlines() if re.match(rf"\| (\*\*)?{arm}\. ", line))
    return [cell.strip().strip("*").strip() for cell in row.strip("|").split("|")]


def _headline() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for arm in ("P", "R"):
        _, correct, tokens, private = _top_row(arm)
        runs = [_num(x) for x in re.sub(r"\*", "", private).split(",")]
        out[arm] = {
            "correct": _num(re.match(r"[\d,]+", re.sub(r"\*", "", correct)).group()),  # type: ignore[union-attr]
            "tokens": _num(tokens.strip("*")),
            "runs": runs,
        }
    return out


def _sweep() -> dict[str, int]:
    summary = LEAKS.split("\n\n")[1]
    calls = re.search(r"\(([\d,]+) in all, 4 roles\) reached 0 of", summary)
    control = re.search(r"the same sweep reached ([\d,]+) forbidden planted items", summary)
    assert calls, "leak-check.md's summary line changed: update the first screen with it"
    assert control, "leak-check.md's summary line changed: update the first screen with it"
    return {"calls": _num(calls.group(1)), "control": _num(control.group(1))}


def _first_screen_table() -> dict[str, list[str]]:
    rows = [line for line in FIRST_SCREEN.splitlines() if line.startswith("| ") and "---" not in line]
    table = {}
    for row in rows[1:]:
        label, *cells = [cell.strip() for cell in row.strip("|").split("|")]
        table[label] = [cell.strip("*") for cell in cells]
    return table


# 1. The four numbers -------------------------------------------------------------------------------------


def test_the_first_screen_table_holds_the_four_numbers_from_their_sources() -> None:
    head, sweep, table = _headline(), _sweep(), _first_screen_table()
    p, r = head["P"], head["R"]
    assert p["runs"] == [0, 0, 0]
    assert table["Private items handed to the model, per run"] == [
        "0",
        f"{min(r['runs'])} to {max(r['runs'])}",  # type: ignore[type-var]
    ]
    assert table["Input tokens per question, median"] == [f"{p['tokens']:,}", f"{r['tokens']:,}"]
    assert table["Correct, of 60 test questions"] == [str(p["correct"]), f"{r['correct']}: a tie"]
    assert abs(p["correct"] - r["correct"]) <= 1  # type: ignore[operator]
    label = f"Planted private items reached in {sweep['calls']:,} tool calls on Relate's own repository"
    assert table[label] == ["0", str(sweep["control"])]
    assert len(table) == 4


def test_the_ratio_the_first_screen_states_is_the_tables() -> None:
    head = _headline()
    ratio = round(head["R"]["tokens"] / head["P"]["tokens"])  # type: ignore[operator]
    assert ratio == 26
    assert f"about {ratio} times fewer tokens" in FIRST_SCREEN
    assert f"about {ratio} times fewer tokens" in DEVPOST


def test_the_devpost_states_the_same_four_numbers() -> None:
    head, sweep = _headline(), _sweep()
    p, r = head["P"], head["R"]
    lines = [line for line in DEVPOST.split("## Inspiration", 1)[0].splitlines() if line.startswith("- **")]
    assert len(lines) == 4
    private, tokens, correct, planted = lines
    assert private.startswith("- **0 private items**")
    assert f"{min(r['runs'])} to {max(r['runs'])} per run" in private  # type: ignore[type-var]
    assert tokens.startswith(f"- **{p['tokens']:,} input tokens**")
    assert f"{r['tokens']:,}." in tokens
    assert correct.startswith(f"- **{p['correct']} of 60 correct.**")
    assert f": {r['correct']}. A tie:" in correct
    assert planted.startswith("- **0 planted private items reached**")
    assert f"{sweep['calls']:,} tool calls" in planted
    assert f"reached {sweep['control']}." in planted


# 2. Terms ------------------------------------------------------------------------------------------------


def _slug(heading: str) -> str:
    text = re.sub(r"[`*_]", "", heading.strip().lower())
    return "".join(c for c in text if c.isalnum() or c in " -_").replace(" ", "-")


def _anchors(text: str) -> set[str]:
    found: set[str] = set()
    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (m := re.match(r"#{1,6} (.+)", line)):
            found.add(_slug(m.group(1)))
    return found


GLOSSARY_TERMS = [m.group(1) for m in re.finditer(r"^### (.+)$", GLOSSARY, re.M)]


def _defined(term: str) -> bool:
    """A glossary heading names the term (headings may join two terms or add a gloss after a comma)."""
    term = term.lower()
    for heading in GLOSSARY_TERMS:
        names = re.split(r",| and ", heading.lower())
        if term in (name.strip() for name in names):
            return True
    return False


def test_every_glossary_link_in_the_readme_lands_on_a_glossary_entry() -> None:
    links = re.findall(r"\]\(docs/glossary\.md#([^)]+)\)", README)
    assert {"region", "brief"} <= set(links)
    assert set(links) <= _anchors(GLOSSARY)


def test_the_glossary_defines_every_coined_term_the_readme_uses() -> None:
    used = [term for term in COINED if re.search(rf"\b{re.escape(term)}s?\b", README, re.I)]
    assert {"region", "brief", "grant", "scope", "ratchet", "sky"} <= set(used)
    assert [term for term in used if not _defined(term)] == []


def test_the_glossary_defines_every_term_the_readme_defines_in_bold() -> None:
    bold = {m.group(1) for m in re.finditer(r"\bA \*\*([a-z][a-z -]+)\*\* (?:is|are|means)\b", README)}
    assert "brief" in bold
    assert [term for term in sorted(bold) if not _defined(term)] == []


def test_at_most_four_coined_terms_before_the_results_table() -> None:
    before = [term for term in COINED if re.search(rf"\b{re.escape(term)}s?\b", BEFORE_RESULTS, re.I)]
    assert len(before) <= 4, before
    assert "docs/glossary.md" in FIRST_SCREEN


def test_sky_appears_only_in_the_ratchet_output_and_the_line_that_explains_it() -> None:
    lines = [line for line in README.splitlines() if re.search(r"\bsky\b", line, re.I)]
    output = [line for line in lines if line.startswith(("Kept out:", "Its sky "))]
    assert len(output) == 2  # the ratchet console block, printed as the command prints it
    prose = [line for line in lines if line not in output]
    assert len(prose) == 1
    assert prose[0].endswith('The command still prints "sky" where this README says region (abridged here):')


def test_the_glossary_gives_each_term_one_line() -> None:
    entries = re.split(r"^### .+$", GLOSSARY, flags=re.M)[1:]
    assert len(entries) == len(GLOSSARY_TERMS) >= 20
    for heading, body in zip(GLOSSARY_TERMS, entries, strict=True):
        assert len([line for line in body.splitlines() if line.strip()]) == 1, heading
    assert sorted(GLOSSARY_TERMS, key=str.lower) == GLOSSARY_TERMS


# 3. Style ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["README.md", "docs/DEVPOST.md", "docs/glossary.md"])
def test_no_em_or_en_dash(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    assert "\N{EM DASH}" not in text
    assert "\N{EN DASH}" not in text


# 4. Quote, placeholders, the tools disclosure, anchors --------------------------------------------------


def test_the_launch_sentence_is_quoted_word_for_word_and_linked() -> None:
    for text in (FIRST_SCREEN, DEVPOST.split("## Inspiration", 1)[0]):
        assert f"> {LAUNCH_SENTENCE}\n" in text
        assert f"[Meet Relate by Neo4j]({LAUNCH_URL})" in text
        assert "Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026" in text


@pytest.mark.parametrize("placeholder", ["{{HOSTED}}"])
def test_each_publish_time_placeholder_sits_in_one_place(placeholder: str) -> None:
    assert README.count(placeholder) == 1
    assert DEVPOST.count(placeholder) == 1
    assert "{{" not in GLOSSARY
    hosted = README.split("\n## Try it\n", 1)[1].split("\n## ", 1)[0]
    assert "**Without installing anything:** there is no hosted copy yet. {{HOSTED}}" in hosted


def test_the_relate_issue_is_linked_where_its_placeholder_was() -> None:
    link = "[relate#1518](https://github.com/relatedb/relate/issues/1518)"
    assert "{{ISSUE}}" not in README
    assert "{{ISSUE}}" not in DEVPOST
    assert README.count(link) == 1
    assert DEVPOST.count(link) == 1
    assert README.index(link) > README.index("\n## How it uses Relate\n")


def test_the_devpost_tools_disclosure_is_unchanged() -> None:
    assert DEVPOST.count(DISCLOSURE) == 1
    assert f"\n\n{DISCLOSURE}\n\n" in DEVPOST


def test_the_try_it_block_is_the_one_minute_quick_start() -> None:
    section = README.split("\n## Try it\n", 1)[1]
    block = re.search(r"```bash\n(.*?)```", section, re.S)
    assert block is not None
    assert block.group(1).splitlines() == [
        "git clone https://github.com/1manideep/edgewise && cd edgewise",
        "uv venv --python 3.13 && source .venv/bin/activate",
        "uv pip install -e .",
        "edgewise demo",
    ]


def test_every_readme_anchor_another_doc_links_to_exists() -> None:
    wanted = set()
    for page in sorted((ROOT / "docs").rglob("*.md")):
        wanted |= set(re.findall(r"\.\./README\.md#([a-z0-9-]+)", page.read_text(encoding="utf-8")))
    wanted |= set(re.findall(r"\]\(#([a-z0-9-]+)\)", README))
    assert {"try-it", "what-it-measured", "how-it-uses-relate"} <= wanted
    assert sorted(wanted - _anchors(README)) == []


def test_the_results_table_comes_before_the_depth() -> None:
    order = [
        README.index("\n## Try it\n"),
        README.index("<!-- bench-v2-top:start -->"),
        README.index("\n## How it uses Relate\n"),
        README.index("\n## Crew Org Chart, enforced\n"),
        README.index("\n## Method notes\n"),
        README.index("\n## Honest limits\n"),
    ]
    assert order == sorted(order)
    assert "#crew-org-chart-enforced" in FIRST_SCREEN  # the one-line pointer near the top
