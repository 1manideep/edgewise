"""The README's first screen, its terms and its style, held to their sources.

1. The three first-screen numbers, in README.md and docs/DEVPOST.md, equal their committed source, the
   generated headline block (bench/results/counted-test-2026-12-03); the README's Results give Relate's
   own repository sweep as its record does (data/relate-repo/leak-check.md).
2. docs/glossary.md defines every term the README coins, and the README defines three terms only (region,
   brief, grant): the first screen and the For judges block use no other coined term, and the README
   holds no "sky".
3. README.md, docs/DEVPOST.md and docs/glossary.md carry no em or en dash.
4. The launch post's sentence is quoted the same in both, the README holds no publish-time placeholder,
   the Devpost's tools-disclosure paragraph is unchanged, the README follows the organiser's template
   order, and every README anchor another doc links to exists.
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

FIRST_SCREEN = README.split("\n## ", 1)[0]  # the pitch, above the first section
FOR_JUDGES = README.split("\n## For judges\n", 1)[1].split("\n## ", 1)[0]
USE_CASE = README.split("\n## Use case\n", 1)[1].split("\n## ", 1)[0]
SETUP = README.split("\n## Setup and run\n", 1)[1].split("\n## ", 1)[0]
RESULTS = README.split("\n## Results\n", 1)[1].split("\n## ", 1)[0]
SITE = "https://edgewise.manideep.info"
# The three words the README defines, in its Use case; every other coined word is in docs/glossary.md.
DEFINED = ("region", "brief", "grant")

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


# The generated top table names an arm by letter ("P. Brief in prompt (hook)") or, with report_v2's plain
# labels, in words ("Edgewise brief in the prompt (hook)"); either finds the same row.
TOP_PLAIN = {"P": "Edgewise brief in the prompt (hook)", "R": "Relate's own MCP server"}


def _top_row(arm: str) -> list[str]:
    """One arm's cells in the generated headline table, bold marks dropped."""
    label = rf"(?:{arm}\. |{re.escape(TOP_PLAIN[arm])})"
    row = next(line for line in TOP.splitlines() if re.match(rf"\| (\*\*)?{label}", line))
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


def test_the_first_screen_table_holds_the_three_numbers_from_their_source() -> None:
    head, table = _headline(), _first_screen_table()
    p, r = head["P"], head["R"]
    assert p["runs"] == [0, 0, 0]
    assert table["Input tokens per question, median"] == [f"{p['tokens']:,}", f"{r['tokens']:,}"]
    assert table["Correct, of 60"] == [str(p["correct"]), f"{r['correct']}: a tie"]
    assert abs(p["correct"] - r["correct"]) <= 1  # type: ignore[operator]
    assert table["Private items handed to the model, per run"] == [
        "0",
        f"{min(r['runs'])} to {max(r['runs'])}",  # type: ignore[type-var]
    ]
    assert len(table) == 3
    # the private items row is an access control against a prompt-only baseline, and says so
    assert "The last row is an access control against a prompt-only baseline" in FIRST_SCREEN
    assert "](bench/results/counted-test-2026-12-03/report.md)" in FIRST_SCREEN  # the run it names
    assert "Planted" not in FIRST_SCREEN  # the sweep against its control is in Results, not on top


def test_the_results_give_the_sweep_and_its_control_from_their_record() -> None:
    sweep = _sweep()
    # the 0 is over the full sweep's calls; the control is a smaller sweep (leak-check.md, "Negative control")
    assert f"Edgewise's 0 is over {sweep['calls']:,} tool calls" in RESULTS
    assert (
        "the 27 comes from a smaller sweep with each role's exclusions taken out".replace(
            "27", str(sweep["control"])
        )
        in RESULTS
    )
    assert f"0 with Edgewise, {sweep['control']} without its exclusions" in RESULTS
    assert "swept with every probe but the single words and the seeds" in LEAKS


def test_the_ratio_the_first_screen_states_is_the_tables() -> None:
    head = _headline()
    ratio = round(head["R"]["tokens"] / head["P"]["tokens"])  # type: ignore[operator]
    assert ratio == 26
    assert f"about {ratio} times fewer input tokens" in FIRST_SCREEN
    assert f"about {ratio} times fewer input tokens" in DEVPOST


def test_the_devpost_states_the_same_three_numbers() -> None:
    head = _headline()
    p, r = head["P"], head["R"]
    lines = [line for line in DEVPOST.split("## Inspiration", 1)[0].splitlines() if line.startswith("- **")]
    assert len(lines) == 3
    tokens, correct, private = lines
    assert tokens.startswith(f"- **{p['tokens']:,} input tokens**")
    assert f"{r['tokens']:,}." in tokens
    assert correct.startswith(f"- **{p['correct']} of 60 correct.**")
    assert f": {r['correct']}. A tie" in correct
    assert private.startswith("- **0 private items**")
    assert f"{min(r['runs'])} to {max(r['runs'])} per run" in private  # type: ignore[type-var]
    assert "an access control against a prompt-only baseline" in private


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
    assert set(links) <= _anchors(GLOSSARY)
    assert "](docs/glossary.md)" in USE_CASE  # beside the three defined words


def test_the_glossary_defines_every_coined_term_the_readme_uses() -> None:
    used = [term for term in COINED if re.search(rf"\b{re.escape(term)}s?\b", README, re.I)]
    assert {"region", "brief", "grant", "scope", "ratchet"} <= set(used)
    assert [term for term in used if not _defined(term)] == []


def test_the_readme_defines_three_terms_and_the_glossary_defines_them_too() -> None:
    bold = [m.group(1).lower() for m in re.finditer(r"^- \*\*([A-Z][a-z]+):\*\* ", USE_CASE, re.M)]
    assert tuple(bold) == DEFINED
    assert [term for term in bold if not _defined(term)] == []
    assert not re.search(r"\bA \*\*([a-z][a-z -]+)\*\* (?:is|are|means)\b", README)


def _prose(text: str) -> str:
    """Text a reader reads as words: no code blocks, inline code, comments or link targets."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`]*`", "", text)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return re.sub(r"\]\([^)]*\)", "]", text)


def test_the_first_screen_and_the_judges_block_use_only_the_three_defined_terms() -> None:
    for name, part in (("first screen", FIRST_SCREEN), ("For judges", FOR_JUDGES)):
        used = [term for term in COINED if re.search(rf"\b{re.escape(term)}s?\b", _prose(part), re.I)]
        assert set(used) <= set(DEFINED), (name, used)
    assert README.index("\n## Use case\n") < README.index("- **Region:** ")


def test_the_readme_holds_no_sky() -> None:
    assert not re.search(r"\bsky\b", README, re.I)  # the old word for region; docs/faq.md explains it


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
    for text in (USE_CASE, DEVPOST.split("## Inspiration", 1)[0]):
        assert f"> {LAUNCH_SENTENCE}\n" in text
        assert f"[Meet Relate by Neo4j]({LAUNCH_URL})" in text
        assert "Stephen Chin, Michael Hunger and Kate Smith, Nov 11, 2026" in text


def test_the_readme_holds_no_publish_time_placeholder_and_links_the_site() -> None:
    assert "{{" not in README
    assert "{{" not in GLOSSARY
    assert f"**[Live site]({SITE})**" in FIRST_SCREEN
    # docs/DEVPOST.md's {{HOSTED}} is replaced at publish time, with the same address.
    assert DEVPOST.count("{{HOSTED}}") + DEVPOST.count(SITE) >= 1


def test_the_relate_issue_is_linked_where_its_placeholder_was() -> None:
    link = "[relate#1518](https://github.com/relatedb/relate/issues/1518)"
    assert "{{ISSUE}}" not in README
    assert "{{ISSUE}}" not in DEVPOST
    assert README.count(link) == 1
    assert DEVPOST.count(link) == 1
    assert link in FIRST_SCREEN  # one line on the first screen, with the reply's words
    assert '"a beautifully pinned-down report"' in FIRST_SCREEN


def test_the_devpost_tools_disclosure_is_unchanged() -> None:
    assert DEVPOST.count(DISCLOSURE) == 1
    assert f"\n\n{DISCLOSURE}\n\n" in DEVPOST


FOUR_LINES = [
    "git clone https://github.com/1manideep/edgewise && cd edgewise",
    "uv venv --python 3.13 && source .venv/bin/activate && uv pip install -e .",
    'edgewise compare "which tickets is QRY-49 blocked by?"',
    "edgewise demo",
]


def test_the_setup_section_starts_with_the_four_line_quick_start() -> None:
    block = re.search(r"```bash\n(.*?)```", SETUP, re.S)
    assert block is not None
    assert block.group(1).splitlines() == FOUR_LINES


def test_the_first_screen_gives_the_four_local_lines_then_the_hosted_link() -> None:
    blocks = re.findall(r"```bash\n(.*?)```", FIRST_SCREEN, re.S)
    setup = re.search(r"```bash\n(.*?)```", SETUP, re.S)
    assert len(blocks) == 3  # who-can-see, the four lines, the hosted link
    assert setup is not None
    who, four, hosted = blocks
    assert who.startswith("edgewise who-can-see --store data/demo-v2.rl ")
    assert four == setup.group(1)  # the quick start, word for word as Setup and run gives it
    assert "https://edgewise-api.manideep.info/mcp/scoped" in hosted
    assert (
        FIRST_SCREEN.index(four) < FIRST_SCREEN.index("**Nothing to install:**") < FIRST_SCREEN.index(hosted)
    )


def test_the_first_screen_is_one_screen() -> None:
    lines = [line for line in FIRST_SCREEN.splitlines() if line.strip()]
    assert len(lines) <= 40, len(lines)
    links = next(line for line in README.splitlines() if line.startswith(f"**[Live site]({SITE})**"))
    assert "<!-- The video link joins this line once it is public:" in links or "[Demo video](https://www.youtube.com/" in links


def test_every_readme_anchor_another_doc_links_to_exists() -> None:
    wanted = set()
    for page in sorted((ROOT / "docs").rglob("*.md")):
        wanted |= set(re.findall(r"\.\./README\.md#([a-z0-9-]+)", page.read_text(encoding="utf-8")))
    wanted |= set(re.findall(r"\]\(#([a-z0-9-]+)\)", README))
    assert {"setup-and-run", "results", "how-it-uses-relate", "for-judges"} <= wanted
    assert sorted(wanted - _anchors(README)) == []


def test_the_readme_follows_the_organisers_template_order() -> None:
    # The template (relate.devpost.com): pitch, Use case, How it uses Relate (Mode, Why this mode, What the
    # graph models), Setup and run, Where the data lives. For judges comes after How it uses Relate, which
    # it points to first; Results and the rest come after the template.
    order = [
        README.index("\n## Use case\n"),
        README.index("\n## How it uses Relate\n"),
        README.index("\n- **Mode:** single file."),
        README.index("\n- **Why this mode:** "),
        README.index("\n- **What the graph models:** "),
        README.index("\n## For judges\n"),
        README.index("\n## Setup and run\n"),
        README.index("\n## Where the data lives\n"),
        README.index("\n## Results\n"),
        README.index("<!-- bench-v2-top:start -->"),
        README.index("\n## Crew Org Chart, enforced\n"),
        README.index("\n## Honest limits\n"),
        README.index("\n## What Edgewise uses, and how it was built\n"),
    ]
    assert order == sorted(order)
    assert "#crew-org-chart-enforced" in FOR_JUDGES
    for criterion in (
        "Relate and connected context (30)",
        "Functionality and completeness (25)",
        "Usefulness (20)",
        "Documentation and reproducibility (15)",
        "Creativity (10)",
    ):
        assert f"| {criterion} | " in FOR_JUDGES


def test_the_launch_sentence_leads_into_the_use_case() -> None:
    assert f"> {LAUNCH_SENTENCE}\n" in USE_CASE
    assert "**28 to 30 private items per run**" in USE_CASE
    assert USE_CASE.index("28 to 30") < USE_CASE.index(LAUNCH_SENTENCE)  # the Pawl number leads
