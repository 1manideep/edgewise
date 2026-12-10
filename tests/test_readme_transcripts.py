"""The output blocks of the README and the crew example's README, rerun the way a judge would.

Every fenced ``text`` block in README.md and examples/crew-org-chart/README.md that follows a command is
that command's output. This test finds those blocks by parsing the two docs, reruns each command on a
fresh world v2 in a scratch copy of this checkout, and fails on any difference but the clock.

What may differ is one short list, ``TIME_TOKENS``, applied to both sides; trailing spaces at line ends
are dropped. The demo serves on a port that is free when the test starts (or ``EDGEWISE_TRANSCRIPT_PORT``),
so a demo already running on 7470 does not decide the test, and its address is written back as the
README's ``127.0.0.1:7470`` in what it printed. Nothing else is folded or masked: not numbers, not sizes,
not blank lines. The crew
example's README declares two edits of its own (the scratch folder's path is shortened to ``$WORK``, and
the Cypher each command prints is left out); they are applied to that doc's blocks only, and
``test_the_crew_readme_still_declares_its_two_edits`` fails if the doc stops saying so.

``TABLE`` says, for each block, how its command is rerun and what the doc claims the block is: the whole
output, its end, or a run of consecutive lines from it. A ``text`` block after a command the table does
not know fails ``test_every_text_block_is_in_the_table``, which says how to add it, so coverage cannot
shrink without a failure.

``EDGEWISE_TRANSCRIPT_DOCS`` names a folder with other copies of the two docs (``README.md`` and
``examples/crew-org-chart/README.md`` under it), to check old text against a fresh run: the commands
run from this checkout, the expected blocks come from that folder.
"""

from __future__ import annotations

import difflib
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from itertools import zip_longest
from pathlib import Path

import pytest

from edgewise.embed import default_cache_dir

ROOT = Path(__file__).resolve().parents[1]
README = "README.md"
CREW_README = "examples/crew-org-chart/README.md"
DOCS = (README, CREW_README)
DOCS_FOLDER = "EDGEWISE_TRANSCRIPT_DOCS"  # a folder with other copies of DOCS, to test old text
DEMO_URL = "EDGEWISE_DEMO_V2_URL"  # passed to `edgewise demo --download` when the README runs that
PORT = 7470  # the port the README's demo block shows
PORT_ENV = "EDGEWISE_TRANSCRIPT_PORT"  # the port the test's demo serves on; unset, one that is free
PORT_WAIT = 120.0  # seconds to wait for another process to free the port named in PORT_ENV
DEMO_LIMIT = 900.0  # seconds for the demo to serve: a slow machine's first build
COMMAND_LIMIT = 300.0
RUN_SH = "bash examples/crew-org-chart/run.sh"


# What may differ: the clock, and nothing else ----------------------------------------------------------

# Time tokens as the CLI prints them. demo/worlds.py's clock() writes "6m 41s" or "48s" (the build, the
# demo walks); compare's header writes f"{seconds:.1f} s"; grants expire and drift counts back from the
# day of the run, printed as an ISO day. Each is replaced on both sides, so a doc keeps its own numbers.
TIME_TOKENS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("clock(), minutes and seconds: 'in 1m 08s'", re.compile(r"\b\d+m \d{2}s\b"), "<time>"),
    ("clock(), seconds: 'in 26s', 'in 8s'", re.compile(r"\b\d+s\b"), "<time>"),
    ("compare's header: '2.3 s'", re.compile(r"\b\d+\.\d s\b"), "<time>"),
    (
        "the day of the run: 'expires 2027-01-06', 'since 2026-11-09'",
        re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
        "<day>",
    ),
)

# run.sh prints each command in bold. Escape sequences are not text, so they are taken out of what a
# command prints before it is compared.
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def normal(line: str) -> str:
    """``line`` with each time token replaced and the spaces at its end dropped."""
    line = line.rstrip()
    for _, token, placeholder in TIME_TOKENS:
        line = token.sub(placeholder, line)
    return line


# The two edits the crew example's README declares, with the sentences that declare them.
SHORTENED = "Only the scratch folder's path is shortened to `$WORK`."
LEFT_OUT = "Every command also prints the Cypher it ran (on the ledger or on the store),"
LEFT_OUT_TOO = "those blocks are left out here"
CYPHER_HEADER = re.compile(r"^Cypher \((ledger|store)\):$")


def leave_out_cypher(lines: Sequence[str]) -> list[str]:
    """``lines`` without the Cypher blocks the crew commands print: a ``Cypher (ledger):`` or
    ``Cypher (store):`` line, the indented lines under it, and the blank line before it."""
    out: list[str] = []
    skipping = False
    for line in lines:
        if CYPHER_HEADER.match(line):
            if out and out[-1] == "":
                out.pop()
            skipping = True
        elif skipping and line.startswith("  "):
            continue
        else:
            skipping = False
            out.append(line)
    return out


# Reading the docs ---------------------------------------------------------------------------------------

FENCE = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<info>[^`]*)$")


@dataclass(frozen=True)
class Fence:
    lang: str
    first: int  # the doc line of its first line of content
    lines: tuple[str, ...]
    prose: str  # the doc's text between the fence before it (or the top) and this one


def fences(text: str) -> list[Fence]:
    lines = text.split("\n")
    found: list[Fence] = []
    prose: list[str] = []
    i = 0
    while i < len(lines):
        opened = FENCE.match(lines[i])
        if opened is None:
            prose.append(lines[i])
            i += 1
            continue
        fence = opened["fence"]
        closing = re.compile(re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*")
        end = next((j for j in range(i + 1, len(lines)) if closing.fullmatch(lines[j])), None)
        if end is None:
            raise ValueError(f"the fence opened on line {i + 1} is never closed")
        lang = opened["info"].strip().split(" ")[0]
        found.append(Fence(lang, i + 2, tuple(lines[i + 1 : end]), "\n".join(prose)))
        prose = []
        i = end + 1
    return found


@dataclass(frozen=True)
class Section:
    """One ``$ command`` and what follows it, in a doc block or in run.sh's output."""

    command: str  # without the "$ "; a command that opens a quote goes on to the line that closes it
    line: int  # the line of its "$ "
    out: tuple[tuple[int, str], ...]  # (line, text)


def sections(lines: Sequence[str], first: int) -> list[Section]:
    """A transcript as run.sh prints it: a blank line, then ``$ command``, then its output. The blank line
    before each ``$`` separates two commands and belongs to neither."""
    found: list[Section] = []
    i = 0
    while i < len(lines):
        if lines[i] == "" and i + 1 < len(lines) and lines[i + 1].startswith("$ "):
            i += 1
            continue
        if not lines[i].startswith("$ "):
            if not found:
                raise ValueError(f"line {first + i} comes before the first command: {lines[i]!r}")
            command, line, out = found[-1].command, found[-1].line, found[-1].out
            found[-1] = Section(command, line, (*out, (first + i, lines[i])))
            i += 1
            continue
        start = i
        command = lines[i][2:]
        while command.count('"') % 2 and i + 1 < len(lines):
            i += 1
            command += "\n" + lines[i]
        found.append(Section(command, first + start, ()))
        i += 1
    return found


@dataclass(frozen=True)
class Block:
    doc: str
    first: int
    lines: tuple[str, ...]
    after: str  # what it is the output of: "<lang>: <command>", or "quote: <first line>"
    prose: str
    transcript: tuple[Section, ...]  # a block that starts with "$ " holds its own commands

    @property
    def name(self) -> str:
        return f"{self.doc}:{self.first - 1}"  # the line of its opening fence

    def commands(self) -> list[str]:
        """What the table must know: each command of a transcript, else the one command it follows."""
        return [f"$ {s.command}" for s in self.transcript] if self.transcript else [self.after]


def follows(before: Fence | None, block: Fence) -> str:
    """The command a text block is the output of: the last command of a bash block before it, or a whole
    Cypher (or other) block. After a text block, or at the top, it quotes something: its first line."""
    if before is None or before.lang == "text":
        return f"quote: {block.lines[0] if block.lines else ''}"
    if before.lang == "bash":
        commands = [
            line.strip() for line in before.lines if line.strip() and not line.lstrip().startswith("#")
        ]
        return f"bash: {commands[-1] if commands else ''}"
    return f"{before.lang}: " + "\n".join(before.lines)


def blocks(doc: str, text: str) -> list[Block]:
    found: list[Block] = []
    previous: Fence | None = None
    for fence in fences(text):
        if fence.lang == "text":
            transcript = (
                tuple(sections(fence.lines, fence.first))
                if fence.lines and fence.lines[0].startswith("$ ")
                else ()
            )
            found.append(
                Block(doc, fence.first, fence.lines, follows(previous, fence), fence.prose, transcript)
            )
        previous = fence
    return found


def docs_under_test() -> tuple[dict[str, str], str]:
    """Each doc's text, and where it was read from: this checkout, or the folder EDGEWISE_TRANSCRIPT_DOCS
    names (it must hold both docs)."""
    folder = os.environ.get(DOCS_FOLDER)
    base = Path(folder) if folder else ROOT
    missing = [doc for doc in DOCS if not (base / doc).is_file()]
    if missing:
        raise FileNotFoundError(f"{DOCS_FOLDER}={folder} has no {', '.join(missing)}")
    return {doc: (base / doc).read_text(encoding="utf-8") for doc in DOCS}, str(base)


TEXTS, DOCS_FROM = docs_under_test()
BLOCKS = [block for doc in DOCS for block in blocks(doc, TEXTS[doc])]


# The table: each block's command, how it is rerun, and what the doc claims ------------------------------


class Claim(Enum):
    WHOLE = "the whole output"
    END = "the end of the output, up to where it serves"
    EXCERPT = "a run of consecutive lines of the output"


class How(Enum):
    DEMO = "the README's setup line, run in the scratch checkout and read until it serves (on a free port)"
    CHECKOUT = "run in the scratch checkout after the demo, with the demo's home"
    RUN_SH = f"what `{RUN_SH}` prints under this command"
    RUN_SH_STORE = (
        "run on run.sh's store, read only, with Relate's Python API, its rows printed by the function that "
        "prints `edgewise ledger query`'s (that command refuses a file that is not a ledger)"
    )
    RUN_SH_LEDGER = "run with `edgewise ledger query` in run.sh's home"
    AFTER_RUN_SH = "run in the scratch checkout after run.sh, with run.sh's home"
    MY_CREW = (
        "run in examples/ after run.sh, with run.sh's home, on a copy of the example at examples/my-crew "
        "whose contractor has walk and a 60-day grant (from there its scope paths still resolve)"
    )
    RECORDED = "the recorded file the block quotes"


@dataclass(frozen=True)
class Entry:
    doc: str
    after: tuple[str, ...]  # the block's keys (Block.commands()); any one of them
    how: How
    claim: Claim
    output_of: str | None = None  # the block quotes another command's output
    says: str | None = None  # what the doc's text before the block says, which gives the claim
    file: str | None = None  # How.RECORDED: the file, from the checkout's root


COMPARE = 'edgewise compare "which tickets is QRY-49 blocked by?" --width 80'
PEOPLE = """MATCH (g:EwRegion)
OPTIONAL MATCH (g)-[:SEES]->(p:Person)
RETURN g.id AS region, count(p) AS people ORDER BY region"""
REFUSALS = """MATCH (e:Entry)
WHERE e.decision = 'DENY' OR e.error IS NOT NULL
RETURN e.line AS line, e.agent AS agent, e.tool AS tool, coalesce(e.error, e.reason) AS why
ORDER BY line"""
WALK_REACH = (
    'edgewise ledger query "MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)'
    "-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})"
    '\nRETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"'
)

TABLE: tuple[Entry, ...] = (
    # README.md
    Entry(
        README,
        (
            'bash: claude -p "Using edgewise, which tickets is QRY-49 blocked by?" '
            '--allowedTools "mcp__edgewise"',
        ),
        How.CHECKOUT,
        Claim.EXCERPT,
        output_of=COMPARE,
        says="this brief, here as `edgewise compare` prints it",
    ),
    Entry(
        README,
        ("bash: edgewise demo", "bash: edgewise demo --download"),
        How.DEMO,
        Claim.END,
        says="It ends with",
    ),
    Entry(README, (f"bash: {COMPARE}",), How.CHECKOUT, Claim.WHOLE),
    Entry(
        README, ("bash: edgewise who-can-see --store data/demo-v2.rl Project:LDR",), How.CHECKOUT, Claim.WHOLE
    ),
    Entry(README, (f"cypher: {PEOPLE}",), How.RUN_SH_STORE, Claim.WHOLE),
    Entry(README, (f"cypher: {REFUSALS}",), How.RUN_SH_LEDGER, Claim.WHOLE),
    # examples/crew-org-chart/README.md: its blocks hold their commands, as run.sh prints them
    *(
        Entry(CREW_README, (f"$ {command}",), How.RUN_SH, Claim.WHOLE)
        for command in (
            "edgewise crew import examples/crew-org-chart --store $WORK/demo-v2.rl --config none",
            "python examples/crew-org-chart/walks.py # each role at work: scripted MCP calls, no llm",
            "edgewise crew who-can-read Decision:D-527",
            "edgewise crew who-can-read LDR",
            "edgewise crew can product walk Decision:D-527",
            "edgewise crew can contractor walk Project:HLP",
            "edgewise crew can qa walk Ticket:LDR-13",
            "edgewise crew drift",
            WALK_REACH,
        )
    ),
    Entry(
        CREW_README,
        ("$ edgewise crew import my-crew --store $WORK/demo-v2.rl --config none",),
        How.MY_CREW,
        Claim.WHOLE,
    ),
    Entry(
        CREW_README,
        ("$ edgewise crew config product-crew --role contractor --for crewai",),
        How.AFTER_RUN_SH,
        Claim.WHOLE,
    ),
)

ADDING = (
    "Add an Entry to TABLE in tests/test_readme_transcripts.py: Entry({doc!r}, ({key!r},), How.<how>, "
    "Claim.<claim>), where How says how the test reruns it ({hows}) and Claim is what the doc's sentence "
    "before the block says it is ({claims})."
)


def entry_for(doc: str, key: str) -> Entry | None:
    return next((e for e in TABLE if e.doc == doc and key in e.after), None)


def covered(block: Block) -> bool:
    return all(entry_for(block.doc, key) is not None for key in block.commands())


# The fast checks: the table and the docs agree ---------------------------------------------------------


def test_every_text_block_is_in_the_table() -> None:
    unknown = [
        f"{block.name}: a text block after `{key}`, which the table does not know. "
        + ADDING.format(
            doc=block.doc,
            key=key,
            hows=", ".join(f"{h.name}: {h.value}" for h in How),
            claims=", ".join(f"{c.name}: {c.value}" for c in Claim),
        )
        for block in BLOCKS
        for key in block.commands()
        if entry_for(block.doc, key) is None
    ]
    keys = {(block.doc, key) for block in BLOCKS for key in block.commands()}
    unused = [
        f"{entry.doc}: no text block follows any of {entry.after}: take the entry out of TABLE, or fix it."
        for entry in TABLE
        if not any((entry.doc, key) in keys for key in entry.after)
    ]
    assert not unknown + unused, f"in the docs from {DOCS_FROM}:\n" + "\n".join(unknown + unused)


def test_each_claim_is_what_the_doc_says_before_the_block() -> None:
    wrong = [
        f"{block.name}: TABLE says the text before it says {entry.says!r}; it does not any more."
        for block in BLOCKS
        for key in block.commands()
        if (entry := entry_for(block.doc, key)) is not None and entry.says and entry.says not in block.prose
    ]
    assert not wrong, "\n".join(wrong)


def test_the_crew_readme_still_declares_its_two_edits() -> None:
    text = " ".join(TEXTS[CREW_README].split())
    for sentence in (SHORTENED, LEFT_OUT, LEFT_OUT_TOO):
        assert sentence in text, (
            f"{CREW_README} no longer says {sentence!r}, so the test may not make that edit"
        )


def test_the_readme_has_one_demo_block() -> None:
    demos = [b for b in BLOCKS if (e := entry_for(b.doc, b.after)) is not None and e.how is How.DEMO]
    assert len(demos) == 1, f"{README} from {DOCS_FROM}: {len(demos)} text blocks after the setup line, not 1"


def test_the_parser_reads_a_transcript_and_the_command_before_a_block() -> None:
    doc = "\n".join(
        [
            "```bash",
            "cd somewhere",
            "# a comment",
            "edgewise thing --flag",
            "```",
            "It prints:",
            "```text",
            "one",
            "```",
            "```text",
            '$ edgewise ledger query "MATCH (n)',
            'RETURN n"',
            "n",
            "",
            "$ edgewise crew drift",
            "",
            "Granted",
            "```",
        ]
    )
    first, second = blocks("x.md", doc)
    assert (first.first, first.after, first.lines, first.prose) == (
        8,
        "bash: edgewise thing --flag",
        ("one",),
        "It prints:",
    )
    assert [(s.command, s.line, s.out) for s in second.transcript] == [
        ('edgewise ledger query "MATCH (n)\nRETURN n"', 11, ((13, "n"),)),
        ("edgewise crew drift", 15, ((16, ""), (17, "Granted"))),
    ]
    assert second.commands() == ['$ edgewise ledger query "MATCH (n)\nRETURN n"', "$ edgewise crew drift"]


def test_only_time_tokens_are_normalised() -> None:
    assert (
        normal("Built world v2 in 1m 08s: data/demo-v2.rl, 119 MB.  ")
        == "Built world v2 in <time>: data/demo-v2.rl, 119 MB."
    )
    assert (
        normal("walked 6 questions in 8s (first run only).")
        == "walked 6 questions in <time> (first run only)."
    )
    assert normal("no model, no key · 2.3 s") == "no model, no key · <time>"
    assert normal("expires 2027-01-06, since 2026-11-09") == "expires <day>, since <day>"
    for kept in (
        "product@5f7e86b2d480",
        "Commit:16620c6db7",
        "347 of 1,055 nodes",
        "60d",
        "~86 tokens",
        "  x",
    ):
        assert normal(kept) == kept


def test_the_crew_commands_cypher_is_left_out_with_its_blank_line() -> None:
    printed = [
        "Cannot read it: qa.",
        "",
        "Cypher (store):",
        "  MATCH (n)",
        "    RETURN n",
        "",
        "Cypher (ledger):",
        "  X",
    ]
    assert leave_out_cypher(printed) == ["Cannot read it: qa."]
    assert leave_out_cypher(["a", "", "b"]) == ["a", "", "b"]


# Comparing ---------------------------------------------------------------------------------------------


def best_window(doc: Sequence[str], run: Sequence[str], claim: Claim) -> tuple[int, int]:
    """The lines of ``run`` the doc's block claims to be: all of them, the end, or the run of consecutive
    lines most like the block (an exact run if there is one)."""
    if claim is Claim.WHOLE:
        return 0, len(run)
    if claim is Claim.END:
        windows = [(start, len(run)) for start in range(len(run) + 1)]
    else:
        n = len(doc)
        exact = next((s for s in range(len(run) - n + 1) if list(run[s : s + n]) == list(doc)), None)
        if exact is not None:
            return exact, exact + n
        windows = [(start, min(start + n, len(run))) for start in range(max(len(run) - n, 0) + 1)]

    def alike(window: tuple[int, int]) -> tuple[int, int]:
        matcher = difflib.SequenceMatcher(None, list(doc), list(run[window[0] : window[1]]), autojunk=False)
        return sum(m.size for m in matcher.get_matching_blocks()), window[0]

    return max(windows, key=alike)


def differences(doc: Sequence[tuple[int, str]], run: Sequence[str], claim: Claim, where: str) -> list[str]:
    """Each line where the doc and the run differ after ``normal``, as the doc's file and line, the doc's
    text and the run's text. Empty when they match."""
    want = [normal(text) for _, text in doc]
    got = [normal(text) for text in run]
    start, end = best_window(want, got, claim)
    window = run[start:end]
    matcher = difflib.SequenceMatcher(None, want, got[start:end], autojunk=False)
    out: list[str] = []
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op == "equal":
            continue
        for a, b in zip_longest(range(a0, a1), range(b0, b1)):
            if a is not None:
                line, text = doc[a]
                out.append(f"  {where}:{line}")
                out.append(f"    doc: {text}")
            else:
                after = doc[a1 - 1][0] if a1 > 0 else (doc[0][0] - 1 if doc else 0)
                out.append(f"  {where}:{after} (the run has a line after it that the doc does not)")
                out.append("    doc: (no line)")
            out.append(f"    run: {window[b]}" if b is not None else "    run: (no line)")
    return out


def test_a_difference_names_the_doc_line_and_both_texts() -> None:
    doc = [(10, "a"), (11, "Built in 26s: 119 MB"), (12, "c")]
    assert differences(doc, ["a", "Built in 3s: 119 MB", "c"], Claim.WHOLE, "R.md") == []
    assert differences(doc, ["a", "Built in 3s: 127 MB", "c", "d"], Claim.WHOLE, "R.md") == [
        "  R.md:11",
        "    doc: Built in 26s: 119 MB",
        "    run: Built in 3s: 127 MB",
        "  R.md:12 (the run has a line after it that the doc does not)",
        "    doc: (no line)",
        "    run: d",
    ]
    run = ["x", "a", "Built in 3s: 119 MB", "c"]
    assert differences(doc, run, Claim.END, "R.md") == differences(doc, run, Claim.EXCERPT, "R.md") == []
    assert (
        differences(doc, [*run, "y"], Claim.END, "R.md")[0]
        == "  R.md:12 (the run has a line after it that the doc does not)"
    )
    assert differences(doc, ["a", "c"], Claim.EXCERPT, "R.md") == [
        "  R.md:11",
        "    doc: Built in 26s: 119 MB",
        "    run: (no line)",
    ]


# The fresh run -----------------------------------------------------------------------------------------


@dataclass
class Fresh:
    """Where the commands ran, and what each printed (escape sequences taken out)."""

    checkout: Path
    work: Path  # run.sh's WORK
    env: dict[str, str]
    printed: dict[str, list[str]]  # a command, a "$ command" of run.sh's, or a block's query -> its lines


def output_lines(raw: str) -> list[str]:
    text = ANSI.sub("", raw)
    return text[:-1].split("\n") if text.endswith("\n") else text.split("\n")


def copy_checkout(dest: Path) -> None:
    """The files git tracks or would track, as they are in the working tree, so uncommitted edits count;
    no ignored file (no store, no .edgewise, no .bench-tools)."""
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=True,
    ).stdout.decode()
    for rel in filter(None, listed.split("\0")):
        source = ROOT / rel
        if not source.exists() and not source.is_symlink():
            continue  # deleted in the working tree
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)


def judge_env(checkout: Path, home: Path, demo: Sequence[str]) -> dict[str, str]:
    """A shell as the README's setup leaves it: the venv's bin on PATH and no other tools, a new HOME, the
    checkout's own code first on the import path, and the machine's model cache (the first run would
    download the model there; the README's block starts after that line)."""
    venv_bin = Path(sys.executable).parent
    assert (venv_bin / "edgewise").is_file(), (
        f"run the test with the venv's python: {venv_bin} has no edgewise"
    )
    env = {
        "PATH": f"{venv_bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(checkout / "src"),
        "EDGEWISE_MODEL_CACHE": str(default_cache_dir()),
        # A terminal shows each line as it is printed; through a pipe, Python would hold stdout back and
        # reorder it against stderr.
        "PYTHONUNBUFFERED": "1",
        # The demo opens a browser after 1.5 s; here it opens nothing.
        "BROWSER": "true",
    }
    if "TMPDIR" in os.environ:
        env["TMPDIR"] = os.environ["TMPDIR"]
    if "--download" in demo and DEMO_URL in os.environ:
        env[DEMO_URL] = os.environ[DEMO_URL]
    return env


def run(argv: Sequence[str], cwd: Path, env: dict[str, str]) -> list[str]:
    """What the command prints, stdout and stderr as a terminal shows them. Its exit code is not checked:
    the docs show what a command prints, and run.sh itself goes on past a refusal."""
    done = subprocess.run(
        list(argv),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=COMMAND_LIMIT,
        check=False,
    )
    return output_lines(done.stdout)


def listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


SERVES = re.compile(r"\(Ctrl\+C to stop\)$")


def up_to_serving(lines: Sequence[str]) -> list[str] | None:
    """The demo's output through its banner, the line that ends ``(Ctrl+C to stop)`` and the indented
    lines under it; None until the banner is there. What the server logs once it runs comes after."""
    start = next((i for i, line in enumerate(lines) if SERVES.search(line)), None)
    if start is None:
        return None
    end = start + 1
    while end < len(lines) and lines[end].startswith(" "):
        end += 1
    return list(lines[:end])


def demo_port() -> int:
    """The port the test's demo serves on: ``EDGEWISE_TRANSCRIPT_PORT`` if set, else one free now."""
    named = os.environ.get(PORT_ENV)
    if named:
        return int(named)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def at_readme_port(line: str, port: int) -> str:
    """A line the demo printed while serving on ``port``, as it reads served on the README's PORT."""
    return line.replace(f"127.0.0.1:{port}", f"127.0.0.1:{PORT}")


def run_demo(argv: Sequence[str], cwd: Path, env: dict[str, str], port: int) -> list[str]:
    """Start the demo as the README does, on ``port`` (``--port`` added when it is not the README's),
    read until it serves there, stop it as Ctrl+C would. Its lines come back with the README's port."""
    waited = time.monotonic()
    while listening(port):
        if time.monotonic() - waited > PORT_WAIT:
            pytest.fail(f"port {port} ({PORT_ENV}) is still taken after {PORT_WAIT:.0f} s")
        time.sleep(1.0)
    if port != PORT:
        argv = [*argv, "--port", str(port)]
    proc = subprocess.Popen(
        list(argv),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    lines: list[str] = []

    def read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(ANSI.sub("", line.rstrip("\n")))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    began = time.monotonic()
    try:
        while True:
            served = up_to_serving(list(lines))
            if served is not None and listening(port):
                time.sleep(0.5)  # the rest of the banner, already printed, reaches the reader
                if proc.poll() is None:
                    return [at_readme_port(line, port) for line in up_to_serving(list(lines)) or served]
            if proc.poll() is not None:
                reader.join(5.0)
                pytest.fail(
                    f"`{shlex.join(argv)}` stopped (exit {proc.returncode}) before it served:\n"
                    + "\n".join(lines[-30:])
                )
            if time.monotonic() - began > DEMO_LIMIT:
                pytest.fail(
                    f"`{shlex.join(argv)}` did not serve on port {port} in {DEMO_LIMIT:.0f} s:\n"
                    + "\n".join(lines[-30:])
                )
            time.sleep(0.2)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(30.0)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(10.0)
        reader.join(5.0)


def my_crew(checkout: Path) -> None:
    """The copy the crew README's "Change the crew" section describes: contractor given walk and a 60-day
    grant. At examples/my-crew its scope paths (../../scopes/v2) still resolve."""
    copy = checkout / "examples" / "my-crew"
    shutil.copytree(checkout / "examples" / "crew-org-chart", copy)
    config = copy / "edgewise-crew.toml"
    text = config.read_text(encoding="utf-8")
    for old, new in (
        ('expires = "28d"', 'expires = "60d"'),
        ('tools = ["find", "answer"]', 'tools = ["find", "walk", "answer"]'),
    ):
        assert text.count(old) == 1, (
            f"examples/crew-org-chart/edgewise-crew.toml changed: no single {old!r} to edit"
        )
        text = text.replace(old, new)
    config.write_text(text, encoding="utf-8")


# How.RUN_SH_STORE: one statement on a store, read only, printed as `edgewise ledger query` prints rows.
ON_THE_STORE = """
import sys
import relate
from edgewise.cli import _table
conn = relate.connect(sys.argv[1], read_only=True)
_table([dict(row) for row in conn.execute(sys.argv[2], {})])
"""


@pytest.fixture(scope="module")
def fresh(tmp_path_factory: pytest.TempPathFactory) -> Fresh:
    """Every command the covered blocks need, run once, in the order a reader runs them."""
    root = tmp_path_factory.mktemp("judge")
    checkout, home, work = root / "checkout", root / "home", root / "work"
    copy_checkout(checkout)
    home.mkdir()
    todo = [
        (block, key, entry)
        for block in BLOCKS
        if covered(block)
        for key in block.commands()
        if (entry := entry_for(block.doc, key)) is not None
    ]
    demo_line = next(key for _, key, entry in todo if entry.how is How.DEMO).removeprefix("bash: ")
    demo = shlex.split(demo_line)
    env = judge_env(checkout, home, demo)
    found = subprocess.run(
        ["python", "-c", "import edgewise; print(edgewise.__file__)"],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert Path(found).is_relative_to(checkout / "src"), f"the commands would run {found}, not the checkout's"
    assert shutil.which("relate", path=env["PATH"]) is None, (
        "a relate CLI is on the judge's PATH: the demo would compact its store, which the README's block "
        "does not show (pip install brings none)"
    )
    fresh = Fresh(checkout, work, env, {})

    def once(name: str, argv: Sequence[str], cwd: Path, env: dict[str, str]) -> None:
        if name not in fresh.printed:
            fresh.printed[name] = run(argv, cwd, env)

    # 1. The README's setup line, then what its section 2 runs in the same folder.
    fresh.printed[demo_line] = run_demo(demo, checkout, env, demo_port())
    for _, key, entry in todo:
        if entry.how is How.CHECKOUT:
            command = entry.output_of or key.removeprefix("bash: ")
            once(command, shlex.split(command), checkout, env)

    # 2. The crew example, once, as its README runs it; each command's section of what it prints.
    lines = run(shlex.split(RUN_SH), checkout, {**env, "WORK": str(work)})
    lines = [line.replace(str(work), "$WORK") for line in lines]
    closing = ["", "The scratch store, home and ledger are in $WORK (delete it when done)."]
    assert lines[-2:] == closing, f"`{RUN_SH}` did not end with {closing}:\n" + "\n".join(lines[-30:])
    for section in sections(lines[:-2], 1):
        fresh.printed[f"$ {section.command}"] = [text for _, text in section.out]

    # 3. On that run's store, home and ledger: the README's two queries, then the crew README's last two.
    crew_env = {**env, "EDGEWISE_HOME": str(work / "home")}
    for _, key, entry in todo:
        argv = shlex.split(key.removeprefix("$ ").replace("$WORK", str(work)))
        if entry.how is How.RUN_SH_STORE:
            query = key.removeprefix("cypher: ")
            once(key, ["python", "-c", ON_THE_STORE, str(work / "demo-v2.rl"), query], checkout, crew_env)
        elif entry.how is How.RUN_SH_LEDGER:
            once(key, ["edgewise", "ledger", "query", key.removeprefix("cypher: ")], checkout, crew_env)
        elif entry.how is How.MY_CREW:
            if not (checkout / "examples" / "my-crew").exists():
                my_crew(checkout)
            once(key, argv, checkout / "examples", crew_env)
        elif entry.how is How.AFTER_RUN_SH:
            once(key, argv, checkout, crew_env)
    return fresh


def printed(fresh: Fresh, block: Block, key: str, entry: Entry) -> list[str]:
    if entry.how is How.RECORDED:
        assert entry.file is not None, f"{block.name}: a RECORDED entry names no file"
        return output_lines((fresh.checkout / entry.file).read_text(encoding="utf-8"))
    name = entry.output_of or (key.removeprefix("bash: ") if entry.how in (How.DEMO, How.CHECKOUT) else key)
    assert name in fresh.printed, f"{block.name}: `{RUN_SH}` printed no section for `{key}`"
    lines = fresh.printed[name]
    if block.doc != CREW_README:
        return lines
    return leave_out_cypher([line.replace(str(fresh.work), "$WORK") for line in lines])


@pytest.mark.model
@pytest.mark.parametrize("block", [b for b in BLOCKS if covered(b)], ids=lambda b: b.name)
def test_the_block_matches_a_fresh_run(fresh: Fresh, block: Block) -> None:
    where = block.doc if str(ROOT) == DOCS_FROM else f"{block.doc} (from {DOCS_FROM})"
    report: list[str] = []
    if block.transcript:
        for section in block.transcript:
            key = f"$ {section.command}"
            entry = entry_for(block.doc, key)
            assert entry is not None
            found = differences(section.out, printed(fresh, block, key, entry), entry.claim, block.doc)
            if found:
                report += [
                    f"{where}:{section.line}: `{section.command}`, {entry.how.value}, "
                    "differs from a fresh run:",
                    *found,
                ]
    else:
        entry = entry_for(block.doc, block.after)
        assert entry is not None
        doc = list(zip(range(block.first, block.first + len(block.lines)), block.lines, strict=True))
        found = differences(doc, printed(fresh, block, block.after, entry), entry.claim, block.doc)
        if found:
            lang, _, command = block.after.partition(": ")
            ran = entry.output_of or (command if lang == "bash" else f"the {lang} block before it")
            report += [
                f"{where}:{block.first - 1}: the block differs from a fresh run of `{ran}`, "
                f"{entry.how.value}; the doc gives it as {entry.claim.value}:",
                *found,
            ]
    assert not report, "\n".join(report)
