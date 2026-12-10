"""scripts/rename_agents.py: the three demo agents get role names and the real clients stay as they are.

The script decides each occurrence of a vendor name as agent (renamed), client (kept) or flagged (never
touched). These tests run it on small trees in ``tmp_path`` (a folder that is not a git repository, so the
script falls back to listing files itself), on pasted command output copied from the example's docs, and,
last, on this repository, which must have nothing left to rename.
"""

from __future__ import annotations

import codecs
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

Cli = Callable[..., tuple[int, str]]

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "rename_agents.py"
BASE_COMMIT = "d0a08c8"  # the tree that still names the agents after the vendors


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rename_agents", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


ra = _load_script()

# A file the script lists as being about the demo agents, and one about the clients.
AGENT_FILE = "examples/crew-org-chart/notes.md"
CLIENT_FILE = "docs/setup.md"
# A file of no kind: each line is decided by its own words.
LOOSE_FILE = "notes/loose.md"


# ------------------------------------------------------------------------------------------------ helpers


def make_tree(root: Path, files: dict[str, str]) -> Path:
    """Write ``files`` (relative path -> text) under ``root``, byte for byte (no newline translation)."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return root


def read(root: Path, rel: str) -> str:
    return (root / rel).read_bytes().decode("utf-8")


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file under ``root``: path -> bytes. Equal snapshots mean nothing was written or created."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def renamed(tmp_path: Path, rel: str, text: str) -> str:
    """``text`` as the script rewrites it when it is the file ``rel`` of a tree."""
    make_tree(tmp_path, {rel: text})
    ra.run(tmp_path, ra.Decisions(), apply=True)
    return read(tmp_path, rel)


@pytest.fixture
def cli(capsys: pytest.CaptureFixture[str]) -> Cli:
    """``main`` on a root: (exit status, everything it printed)."""

    def call(root: Path, *args: str) -> tuple[int, str]:
        capsys.readouterr()
        status = ra.main(["--root", str(root), *args])
        return status, capsys.readouterr().out

    return call


def hits_of(res: Any, kind: str) -> list[tuple[str, int, str]]:
    return [(h.path, h.line, h.token) for h in res.hits if h.kind == kind]


# The personal names the demo agents had before, which the script flags. This file spells them only in
# rot13, so it carries none of them either.
NAME_A, NAME_B, NAME_C = (codecs.decode(n, "rot_13") for n in ("zven", "dhvaa", "fpbhg"))


# ------------------------------------------------------------- pasted output, from the example docs

# Each pair is a code block as the docs had it when the agents were named after vendors (OLD), and as the
# CLI prints it with the role names (NEW): columns padded to the widest value, rows sorted by role.

CREW_IMPORT_OLD = (
    "```text\n"
    "$ edgewise crew import examples/crew-org-chart --store $WORK/demo-v2.rl --config none\n"
    "product-crew: a crewai crew of 3 agents, on $WORK/demo-v2.rl\n"
    "\n"
    "  role         plan  why\n"
    "  chatgpt      add   new\n"
    "  claude-code  add   new\n"
    "  gemini       add   new\n"
    "\n"
    "Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json\n"
    "\n"
    "The org chart ($WORK/home/ledger.rl):\n"
    "\n"
    "  crew          role         agent        reports_to  grant   "
    "tools                          nodes  labels                          items  chars   hops  "
    "expires     llm\n"
    "  product-crew  chatgpt      chatgpt      -           active  answer, find, path, walk, "
    "why  1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  -\n"
    "  product-crew  claude-code  claude-code  chatgpt     active  answer, find, path, walk, "
    "why  832    Commit, Project, Ticket         25     12,000  8     2027-01-08  -\n"
    "  product-crew  gemini       gemini       chatgpt     active  answer, "
    "find                   46     Doc, Project                    20     8,000   6     "
    "2026-12-16  -\n"
    "```\n"
)

CREW_IMPORT_NEW = (
    "```text\n"
    "$ edgewise crew import examples/crew-org-chart --store $WORK/demo-v2.rl --config none\n"
    "product-crew: a crewai crew of 3 agents, on $WORK/demo-v2.rl\n"
    "\n"
    "  role        plan  why\n"
    "  contractor  add   new\n"
    "  product     add   new\n"
    "  qa          add   new\n"
    "\n"
    "Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json\n"
    "\n"
    "The org chart ($WORK/home/ledger.rl):\n"
    "\n"
    "  crew          role        agent       reports_to  grant   tools                          "
    "nodes  labels                          items  chars   hops  expires     llm\n"
    "  product-crew  contractor  contractor  product     active  answer, find                   "
    "46     Doc, Project                    20     8,000   6     2026-12-16  -\n"
    "  product-crew  product     product     -           active  answer, find, path, walk, why  "
    "1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  -\n"
    "  product-crew  qa          qa          product     active  answer, find, path, walk, why  "
    "832    Commit, Project, Ticket         25     12,000  8     2027-01-08  -\n"
    "```\n"
)

WALKS_LOG_OLD = (
    "```text\n"
    "$ python examples/crew-org-chart/walks.py # each role at work: scripted MCP calls, no llm\n"
    "  chatgpt     find    ok: Decision:D-531, Decision:D-527, Decision:D-376\n"
    "  chatgpt     walk    ok: Decision:D-531, Doc:docs/billing/invoice-pdf-faq.md\n"
    "  chatgpt     walk    ok: Decision:D-531\n"
    "  chatgpt     answer  ok: Decision:D-531, Decision:D-527\n"
    "  claude-code find    ok: Ticket:QRY-90, Ticket:QRY-197, Ticket:QRY-12\n"
    "  claude-code walk    ok: Ticket:QRY-90\n"
    "  claude-code walk    ok: Ticket:QRY-90, Commit:16620c6db7\n"
    "  claude-code answer  ok: Ticket:QRY-90\n"
    "  gemini      find    ok: Doc:docs/help/contact-form-debugging.md, "
    "Doc:docs/help/help-article-debugging.md, Doc:docs/help/support-inbox-debugging.md\n"
    "  gemini      walk    refused: Error executing tool walk: Not allowed "
    "(CAVEAT_NOT_SATISFIED): this grant does not cover that call.\n"
    "  gemini      answer  ok: Doc:docs/help/contact-form-debugging.md\n"
    "```\n"
)

WALKS_LOG_NEW = (
    "```text\n"
    "$ python examples/crew-org-chart/walks.py # each role at work: scripted MCP calls, no llm\n"
    "  contractor find    ok: Doc:docs/help/contact-form-debugging.md, "
    "Doc:docs/help/help-article-debugging.md, Doc:docs/help/support-inbox-debugging.md\n"
    "  contractor walk    refused: Error executing tool walk: Not allowed "
    "(CAVEAT_NOT_SATISFIED): this grant does not cover that call.\n"
    "  contractor answer  ok: Doc:docs/help/contact-form-debugging.md\n"
    "  product    find    ok: Decision:D-531, Decision:D-527, Decision:D-376\n"
    "  product    walk    ok: Decision:D-531, Doc:docs/billing/invoice-pdf-faq.md\n"
    "  product    walk    ok: Decision:D-531\n"
    "  product    answer  ok: Decision:D-531, Decision:D-527\n"
    "  qa         find    ok: Ticket:QRY-90, Ticket:QRY-197, Ticket:QRY-12\n"
    "  qa         walk    ok: Ticket:QRY-90\n"
    "  qa         walk    ok: Ticket:QRY-90, Commit:16620c6db7\n"
    "  qa         answer  ok: Ticket:QRY-90\n"
    "```\n"
)

WHO_CAN_READ_OLD = (
    "```text\n"
    "$ edgewise crew who-can-read Decision:D-527\n"
    "Decision:D-527: 1 of 3 roles can read it.\n"
    "\n"
    "  role     agent    grant   region                depth  path from a start node\n"
    "  chatgpt  chatgpt  active  chatgpt@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- "
    "Ticket:TLY-155 <-DECIDED_IN- Decision:D-527\n"
    "\n"
    "Cannot read it: claude-code, gemini.\n"
    "\n"
    "$ edgewise crew who-can-read LDR\n"
    "Project:LDR (project, 240 nodes): no role reads any of them.\n"
    "\n"
    "Read none of them: chatgpt, claude-code, gemini.\n"
    "```\n"
)

WHO_CAN_READ_NEW = (
    "```text\n"
    "$ edgewise crew who-can-read Decision:D-527\n"
    "Decision:D-527: 1 of 3 roles can read it.\n"
    "\n"
    "  role     agent    grant   region                depth  path from a start node\n"
    "  product  product  active  product@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- "
    "Ticket:TLY-155 <-DECIDED_IN- Decision:D-527\n"
    "\n"
    "Cannot read it: contractor, qa.\n"
    "\n"
    "$ edgewise crew who-can-read LDR\n"
    "Project:LDR (project, 240 nodes): no role reads any of them.\n"
    "\n"
    "Read none of them: contractor, product, qa.\n"
    "```\n"
)

CAN_CALLS_OLD = (
    "```text\n"
    "$ edgewise crew can chatgpt walk Decision:D-527\n"
    "chatgpt may call walk on Decision:D-527.\n"
    "\n"
    "  gate (Ratchet, chatgpt's grant):  ALLOW\n"
    "  node (the walker's members):      in chatgpt's region, 2 steps from a start node\n"
    "  org chart (Cypher below):         allowed\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "\n"
    "$ edgewise crew can gemini walk Project:HLP\n"
    "gemini may not call walk on Project:HLP.\n"
    "\n"
    "  gate (Ratchet, gemini's grant):  DENY (CAVEAT_NOT_SATISFIED: this grant does not cover "
    "that call)\n"
    "  node (the walker's members):     in gemini's region, 0 steps from a start node\n"
    "  org chart (Cypher below):        refused\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "\n"
    "$ edgewise crew can claude-code walk Ticket:LDR-13\n"
    "claude-code may not call walk on Ticket:LDR-13.\n"
    "\n"
    "  gate (Ratchet, claude-code's grant):  ALLOW\n"
    "  node (the walker's members):          outside claude-code's region\n"
    "  org chart (Cypher below):             refused\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "```\n"
)

CAN_CALLS_NEW = (
    "```text\n"
    "$ edgewise crew can product walk Decision:D-527\n"
    "product may call walk on Decision:D-527.\n"
    "\n"
    "  gate (Ratchet, product's grant):  ALLOW\n"
    "  node (the walker's members):      in product's region, 2 steps from a start node\n"
    "  org chart (Cypher below):         allowed\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "\n"
    "$ edgewise crew can contractor walk Project:HLP\n"
    "contractor may not call walk on Project:HLP.\n"
    "\n"
    "  gate (Ratchet, contractor's grant):  DENY (CAVEAT_NOT_SATISFIED: this grant does not "
    "cover that call)\n"
    "  node (the walker's members):         in contractor's region, 0 steps from a start node\n"
    "  org chart (Cypher below):            refused\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "\n"
    "$ edgewise crew can qa walk Ticket:LDR-13\n"
    "qa may not call walk on Ticket:LDR-13.\n"
    "\n"
    "  gate (Ratchet, qa's grant):   ALLOW\n"
    "  node (the walker's members):  outside qa's region\n"
    "  org chart (Cypher below):     refused\n"
    "\n"
    "The org chart agrees with the gate and the walker.\n"
    "```\n"
)

DRIFT_OLD = (
    "```text\n"
    "$ edgewise crew drift\n"
    "Granted against exercised, the last 30 days (since 2026-11-09):\n"
    "\n"
    "  role         questions  calls  denied  nodes seen  tools used  labels seen  links "
    "followed\n"
    "  chatgpt      1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4\n"
    "  claude-code  1          4      0       6 of 832    3 of 5      2 of 3       1 of 3\n"
    "  gemini       1          2      1       5 of 46     2 of 2      1 of 2       0 of 1\n"
    "\n"
    "Granted, never used:\n"
    "  chatgpt: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, "
    "SUPERSEDES\n"
    "  claude-code: tools path, why; labels Project; links DUPLICATES, IN_PROJECT\n"
    "  gemini: labels Project; links IN_PROJECT\n"
    "\n"
    "Refused by the gate (calls outside the grant):\n"
    "  gemini: 1 call to walk\n"
    "\n"
    "The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):\n"
    "  chatgpt: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only "
    "from Project:TLY; depth 3 to 2\n"
    "  claude-code: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start "
    "only from Project:QRY\n"
    "  gemini: The grant already matches what it used. Nothing to narrow.\n"
    "  Issue one with: edgewise ratchet --agent <agent> --store <store> --since 30d\n"
    "```\n"
)

DRIFT_NEW = (
    "```text\n"
    "$ edgewise crew drift\n"
    "Granted against exercised, the last 30 days (since 2026-11-09):\n"
    "\n"
    "  role        questions  calls  denied  nodes seen  tools used  labels seen  links followed\n"
    "  contractor  1          2      1       5 of 46     2 of 2      1 of 2       0 of 1\n"
    "  product     1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4\n"
    "  qa          1          4      0       6 of 832    3 of 5      2 of 3       1 of 3\n"
    "\n"
    "Granted, never used:\n"
    "  contractor: labels Project; links IN_PROJECT\n"
    "  product: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, "
    "SUPERSEDES\n"
    "  qa: tools path, why; labels Project; links DUPLICATES, IN_PROJECT\n"
    "\n"
    "Refused by the gate (calls outside the grant):\n"
    "  contractor: 1 call to walk\n"
    "\n"
    "The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):\n"
    "  contractor: The grant already matches what it used. Nothing to narrow.\n"
    "  product: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only "
    "from Project:TLY; depth 3 to 2\n"
    "  qa: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start only from "
    "Project:QRY\n"
    "  Issue one with: edgewise ratchet --agent <agent> --store <store> --since 30d\n"
    "```\n"
)

REACHES_WALK_OLD = (
    "```text\n"
    '$ edgewise ledger query "MATCH '
    "(boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})\n"
    'RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"\n'
    "role         reaches_walk_through\n"
    "chatgpt      ['claude-code', 'chatgpt']\n"
    "claude-code  ['claude-code']\n"
    "```\n"
)

REACHES_WALK_NEW = (
    "```text\n"
    '$ edgewise ledger query "MATCH '
    "(boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})\n"
    'RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"\n'
    "role     reaches_walk_through\n"
    "product  ['qa', 'product']\n"
    "qa       ['qa']\n"
    "```\n"
)

LEDGER_QUERY_OLD = (
    "```text\n"
    "$ edgewise ledger query \"MATCH (r:Role {name: 'claude-code'})-[g:MAY_READ_DATA]->(d:Data)\n"
    "RETURN g.max_items_per_session AS items, g.max_chars_per_session AS chars, "
    "g.max_hops_per_session AS hops,\n"
    "       g.max_items_per_call AS per_call, substring(g.expires, 0, 10) AS expires,\n"
    '       d.region AS region, d.members AS members, d.start AS start, d.depth AS depth"\n'
    "items  chars  hops  per_call  expires     region                    members  "
    "start                           depth\n"
    "25     12000  8     10        2027-01-08  claude-code@af1dd51c2eda  832      "
    "['Project:LNT', 'Project:QRY']  2\n"
    "```\n"
)

LEDGER_QUERY_NEW = (
    "```text\n"
    "$ edgewise ledger query \"MATCH (r:Role {name: 'qa'})-[g:MAY_READ_DATA]->(d:Data)\n"
    "RETURN g.max_items_per_session AS items, g.max_chars_per_session AS chars, "
    "g.max_hops_per_session AS hops,\n"
    "       g.max_items_per_call AS per_call, substring(g.expires, 0, 10) AS expires,\n"
    '       d.region AS region, d.members AS members, d.start AS start, d.depth AS depth"\n'
    "items  chars  hops  per_call  expires     region           members  "
    "start                           depth\n"
    "25     12000  8     10        2027-01-08  qa@af1dd51c2eda  832      ['Project:LNT', "
    "'Project:QRY']  2\n"
    "```\n"
)

REFUSALS_OLD = (
    "```text\n"
    "$ edgewise crew import no-table --store $WORK/demo-v2.rl --config none\n"
    "The agent gemini in config/agents.yaml has no [agents.gemini] table in edgewise-crew.toml: "
    "add one with its scope file.\n"
    "\n"
    "$ edgewise crew import loop --store $WORK/demo-v2.rl --config none\n"
    "The agents chatgpt -> gemini -> chatgpt report to each other in a circle: break it in "
    "edgewise-crew.toml.\n"
    "\n"
    "$ edgewise crew import other-store --store $WORK/demo-v2.rl --config none\n"
    "The scope contributor of the agent claude-code does not fit this store (scope contributor "
    "names the label 'Repo', which is not in the schema): fix contributor.toml or import the "
    "crew on the store it was written for.\n"
    "```\n"
)

REFUSALS_NEW = (
    "```text\n"
    "$ edgewise crew import no-table --store $WORK/demo-v2.rl --config none\n"
    "The agent contractor in config/agents.yaml has no [agents.contractor] table in "
    "edgewise-crew.toml: add one with its scope file.\n"
    "\n"
    "$ edgewise crew import loop --store $WORK/demo-v2.rl --config none\n"
    "The agents contractor -> product -> contractor report to each other in a circle: break it "
    "in edgewise-crew.toml.\n"
    "\n"
    "$ edgewise crew import other-store --store $WORK/demo-v2.rl --config none\n"
    "The scope contributor of the agent qa does not fit this store (scope contributor names the "
    "label 'Repo', which is not in the schema): fix contributor.toml or import the crew on the "
    "store it was written for.\n"
    "```\n"
)

REGION_LISTS_OLD = (
    "```text\n"
    "$ edgewise crew who-can-read Decision:D-527\n"
    "Decision:D-527: 1 of 3 roles can read it.\n"
    "\n"
    "  role     agent    grant   region                depth  path from a start node\n"
    "  chatgpt  chatgpt  active  chatgpt@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- "
    "Ticket:TLY-155 <-DECIDED_IN- Decision:D-527\n"
    "\n"
    "Cannot read it: claude-code, gemini.\n"
    "\n"
    "Cypher (store):\n"
    "  MATCH (g:EwRegion)-[s:SEES]->(n:Decision {_id: 'Decision:D-527'}) WHERE g.id IN "
    "['chatgpt@5f7e86b2d480', 'claude-code@af1dd51c2eda', 'gemini@69a2cf697008']\n"
    "  RETURN g.id AS region, s.depth AS depth ORDER BY region\n"
    "\n"
    "Cypher (ledger):\n"
    "  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_READ_DATA]->(d:Data {store: "
    "'world-v2-seed-7-scale-1'})\n"
    "  WHERE c.name IN ['product-crew'] AND d.region IN ['chatgpt@5f7e86b2d480']\n"
    "  RETURN c.name AS crew, r.name AS role, r.agent AS agent, r.status AS grant, d.region AS "
    "region\n"
    "  ORDER BY crew, role\n"
    "```\n"
)

REGION_LISTS_NEW = (
    "```text\n"
    "$ edgewise crew who-can-read Decision:D-527\n"
    "Decision:D-527: 1 of 3 roles can read it.\n"
    "\n"
    "  role     agent    grant   region                depth  path from a start node\n"
    "  product  product  active  product@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- "
    "Ticket:TLY-155 <-DECIDED_IN- Decision:D-527\n"
    "\n"
    "Cannot read it: contractor, qa.\n"
    "\n"
    "Cypher (store):\n"
    "  MATCH (g:EwRegion)-[s:SEES]->(n:Decision {_id: 'Decision:D-527'}) WHERE g.id IN "
    "['contractor@69a2cf697008', 'product@5f7e86b2d480', 'qa@af1dd51c2eda']\n"
    "  RETURN g.id AS region, s.depth AS depth ORDER BY region\n"
    "\n"
    "Cypher (ledger):\n"
    "  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_READ_DATA]->(d:Data {store: "
    "'world-v2-seed-7-scale-1'})\n"
    "  WHERE c.name IN ['product-crew'] AND d.region IN ['product@5f7e86b2d480']\n"
    "  RETURN c.name AS crew, r.name AS role, r.agent AS agent, r.status AS grant, d.region AS "
    "region\n"
    "  ORDER BY crew, role\n"
    "```\n"
)


# ------------------------------------------------------------------- agents renamed, clients untouched


def test_agent_lines_are_renamed_and_client_lines_are_kept(tmp_path: Path) -> None:
    make_tree(
        tmp_path,
        {
            "examples/crew-org-chart/agents.md": (
                "claude-code reports to chatgpt.\n"
                "gemini answers from the help docs.\n"
                "Claude Code checks the fixes, and ChatGPT and Gemini read the roadmap.\n"
            ),
            "docs/setup.md": (
                "Connect Claude Code: claude mcp add edgewise -- edgewise serve\n"
                "Run `edgewise install claude-code` once.\n"
                "Claude Code reads the brief in its session.\n"
            ),
        },
    )
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "examples/crew-org-chart/agents.md") == (
        "qa reports to product.\n"
        "contractor answers from the help docs.\n"
        "QA agent checks the fixes, and Product agent and Contractor agent read the roadmap.\n"
    )
    assert read(tmp_path, "docs/setup.md") == (
        "Connect Claude Code: claude mcp add edgewise -- edgewise serve\n"
        "Run `edgewise install claude-code` once.\n"
        "Claude Code reads the brief in its session.\n"
    )


def test_a_display_name_before_the_word_agent_does_not_say_agent_twice(tmp_path: Path) -> None:
    text = renamed(tmp_path, AGENT_FILE, "The Claude Code agent and the ChatGPT agents read it.\n")
    assert text == "The QA agent and the Product agents read it.\n"


def test_python_names_and_server_names_of_an_agent_are_renamed(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "examples/crew-org-chart/agents.py",
        'claude_code_tools = await client.get_tools(server_name="edgewise-claude-code")\n'
        "def test_chatgpt_keeps_its_grant() -> None:\n",
    )
    assert text == (
        'qa_tools = await client.get_tools(server_name="edgewise-qa")\n'
        "def test_product_keeps_its_grant() -> None:\n"
    )


def test_a_word_that_only_contains_a_vendor_name_is_left_alone(tmp_path: Path) -> None:
    line = "install-claude-code.sh, gemini-2.5-pro, #claude-code-over-http, geminis and xchatgpt\n"
    assert renamed(tmp_path, AGENT_FILE, line) == line


def test_the_client_mentions_of_an_agent_file_are_kept(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "Run edgewise install claude-code to connect the client.\n"
        "Pin claude-code@1.2.3 or @anthropic-ai/claude-code, as the Compare runner does.\n"
        "The gemini-cli and the Gemini API are providers; chatgpt.com is a product.\n"
        "The role gemini is not any of them.\n",
    )
    assert text == (
        "Run edgewise install claude-code to connect the client.\n"
        "Pin claude-code@1.2.3 or @anthropic-ai/claude-code, as the Compare runner does.\n"
        "The gemini-cli and the Gemini API are providers; chatgpt.com is a product.\n"
        "The role contractor is not any of them.\n"
    )


def test_a_client_file_keeps_every_mention_of_a_client(tmp_path: Path) -> None:
    line = "Claude Code, ChatGPT and Gemini all speak MCP, so claude-code or gemini can connect.\n"
    assert renamed(tmp_path, CLIENT_FILE, line) == line


def test_a_file_about_only_clients_keeps_even_a_line_about_the_agents(tmp_path: Path) -> None:
    line = "The claude-code scope and the org chart: gemini reports to chatgpt.\n"
    assert renamed(tmp_path, "deploy/gcp/notes.md", line) == line


def test_agent_forms_that_look_like_client_use_are_renamed(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "CrewAI, gemini (crewai_tools.MCPServerAdapter over stdio):\n"
        '    ["edgewise", "crew", "can", "claude-code", "walk"]\n',
    )
    assert text == (
        "CrewAI, contractor (crewai_tools.MCPServerAdapter over stdio):\n"
        '    ["edgewise", "crew", "can", "qa", "walk"]\n'
    )


def test_exact_lines_that_no_pattern_decides_follow_the_line_tables(tmp_path: Path) -> None:
    make_tree(
        tmp_path,
        {
            "README.md": "Three queries, as they run for Claude Code:\n",
            "docs/rules.md": (
                "agent claude-code sees label Ticket\n"
                'agent chatgpt sees private folder "Leadership/**"\n'
                "agent gemini memory off\n"
            ),
        },
    )
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "README.md") == "Three queries, as they run for QA agent:\n"
    assert read(tmp_path, "docs/rules.md") == (
        "agent claude-code sees label Ticket\n"
        'agent product sees private folder "Leadership/**"\n'
        "agent gemini memory off\n"
    )


def test_an_outside_address_or_a_link_to_a_clients_docs_is_kept_and_a_local_one_is_renamed(
    tmp_path: Path,
) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "See https://docs.example.com/claude-code/mcp and https://gemini.google.com for the clients.\n"
        "The UI lists http://127.0.0.1:8000/agents/claude-code and http://localhost:5173/#/gemini.\n"
        "[Claude Code](https://docs.claude.com/en/docs/claude-code) reads the brief; gemini does not.\n",
    )
    assert text == (
        "See https://docs.example.com/claude-code/mcp and https://gemini.google.com for the clients.\n"
        "The UI lists http://127.0.0.1:8000/agents/qa and http://localhost:5173/#/contractor.\n"
        "[Claude Code](https://docs.claude.com/en/docs/claude-code) reads the brief; contractor does not.\n"
    )


def test_a_verb_that_hands_claude_code_something_marks_the_client(tmp_path: Path) -> None:
    line = "The hook hands Claude Code the brief, gives Claude Code a link and tells Claude Code to stop.\n"
    assert renamed(tmp_path, AGENT_FILE, line) == line


def test_the_lines_that_add_a_link_to_claude_code_mark_the_client(tmp_path: Path) -> None:
    text = (
        "The two lines add the hosted link to Claude Code and ask it about QRY-49.\n"
        "A card holds the two lines for Claude Code and the commands for Claude Code.\n"
    )
    assert renamed(tmp_path, AGENT_FILE, text) == text


def test_with_or_without_claude_code_is_the_client_in_a_file_about_the_agents(tmp_path: Path) -> None:
    text = "### 3. With Claude Code\n\nWithout Claude Code, the live site plays the same questions.\n"
    assert renamed(tmp_path, "README.md", text) == text


def test_a_display_name_with_nothing_about_the_agents_near_it_is_flagged_in_an_agent_file(
    tmp_path: Path,
) -> None:
    text = "Some intro.\n\nOpen the page, and Claude Code shows the same five tickets.\n"
    make_tree(tmp_path, {"README.md": text})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "README.md") == text
    assert hits_of(res, "flagged") == [("README.md", 3, "Claude Code")]


def test_a_display_name_whose_paragraph_also_names_a_client_is_flagged_in_an_agent_file(
    tmp_path: Path,
) -> None:
    text = (
        "Some intro.\n\n"
        "Try it in your own agent: claude mcp add edgewise.\n"
        "Then Claude Code answers in a card.\n"
    )
    make_tree(tmp_path, {"README.md": text})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "README.md") == text
    assert hits_of(res, "flagged") == [("README.md", 4, "Claude Code")]


def test_an_aria_role_says_nothing_about_the_agents(tmp_path: Path) -> None:
    text = 'Some intro.\n\n<div role="group" aria-label="Claude Code answers">\n'
    make_tree(tmp_path, {"README.md": text})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "README.md") == text
    assert hits_of(res, "flagged") == [("README.md", 3, "Claude Code")]


def test_a_display_name_is_renamed_when_its_line_or_paragraph_is_about_the_agents(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "README.md",
        "| Claude Code (`claude-code`) | Engineering | Tickets in Exports and Mobile. |\n"
        "\n"
        "Gemini reads the help docs.\nIts grant has no walk.\n"
        "\n"
        "ChatGPT leads the crew.\n",
    )
    assert text == (
        "| QA agent (`qa`) | QA | Tickets in Exports and Mobile. |\n"
        "\n"
        "Contractor agent reads the help docs.\nIts grant has no walk.\n"
        "\n"
        "Product agent leads the crew.\n"
    )


def test_the_same_verb_before_another_vendor_is_flagged_not_guessed(tmp_path: Path) -> None:
    line = "The hook gives ChatGPT a link.\n"
    make_tree(tmp_path, {AGENT_FILE: line})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, AGENT_FILE) == line
    assert hits_of(res, "flagged") == [(AGENT_FILE, 1, "ChatGPT")]


def test_a_test_id_follows_the_kind_of_its_test_file(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/slow_tests.txt",
        "tests/test_install_claude_code.py::test_install_claude_code_writes_the_config\n"
        "tests/test_crew.py::test_crew_can_claude_code_walk\n"
        "tests/test_crew.py::test_gemini_reports_to_chatgpt[3]\n",
    )
    assert text == (
        "tests/test_install_claude_code.py::test_install_claude_code_writes_the_config\n"
        "tests/test_crew.py::test_crew_can_qa_walk\n"
        "tests/test_crew.py::test_contractor_reports_to_product[3]\n"
    )


def test_the_names_in_a_framework_fixture_are_the_agents(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/fixtures/autogen/team.json",
        '{"agents": [{"name": "chatgpt"}, {"name": "claude_code"}, {"name": "gemini"}]}\n',
    )
    assert text == '{"agents": [{"name": "product"}, {"name": "qa"}, {"name": "contractor"}]}\n'


def test_the_role_words_move_with_the_renamed_id(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "| claude-code | Engineering |\n| gemini | Support |\nrole: 'Support' for chatgpt\n",
    )
    assert text == "| qa | QA |\n| contractor | Contractor |\nrole: 'Contractor' for product\n"


def test_the_role_titles_the_cli_prints_are_rewritten_in_any_file(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "docs/other.md",
        "Engineer for Exports and Mobile\nSupport for the Help center\n",
    )
    assert text == "QA for Exports and Mobile\nContractor for the Help center\n"


def test_line_endings_and_a_missing_final_newline_are_kept(tmp_path: Path) -> None:
    make_tree(
        tmp_path,
        {
            "examples/crew-org-chart/crlf.md": "chatgpt leads\r\ngemini follows\r\nclaude-code",
            "examples/crew-org-chart/lf.md": "gemini\n",
        },
    )
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "examples/crew-org-chart/crlf.md") == "product leads\r\ncontractor follows\r\nqa"
    assert read(tmp_path, "examples/crew-org-chart/lf.md") == "contractor\n"


def test_files_that_are_not_text_are_never_read(tmp_path: Path) -> None:
    files = {
        "examples/crew-org-chart/logo.png": "claude-code",
        "examples/crew-org-chart/blob.dat": "claude-code\0gemini",
        "examples/crew-org-chart/latin.md": "claude-code café",
    }
    make_tree(tmp_path, files)
    (tmp_path / "examples/crew-org-chart/latin.md").write_bytes(b"claude-code caf\xe9\n")
    before = snapshot(tmp_path)
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert snapshot(tmp_path) == before
    assert res.hits == []


def test_a_very_long_line_is_decided_around_each_name(tmp_path: Path) -> None:
    filler = "x" * 5000
    line = f'{{"filler": "{filler}", "role": "claude-code", "also": "{filler}"}}\n'
    text = renamed(tmp_path, "site/public/data/world.json", line)
    assert text == line.replace("claude-code", "qa")


# -------------------------------------------------------------------------------------- compound forms


def test_a_region_id_keeps_its_digest(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "region claude-code@af1dd51c2eda has 832 members\n"
        "regions chatgpt@5f7e86b2d480 and gemini@69a2cf697008\n",
    )
    assert text == (
        "region qa@af1dd51c2eda has 832 members\nregions product@5f7e86b2d480 and contractor@69a2cf697008\n"
    )


MCP_CLIENT_KEYS = (  # how edgewise.mcp_server.client_of keys a client, as tests/test_mcp.py checks it
    '    assert client_of(_ctx(None, "claude-code")) == "claude-code 2.1.0"\n'
    '    assert client_of(_ctx(request("claude-code/2.1.0"))) == "user-agent claude-code/2.1.0"\n'
    '    one = client_of(_ctx(request("claude-code/2.1.0", edgewise_visitor="a1" * 8)))\n'
    "    assert one == f\"visitor {'a1' * 8} user-agent claude-code/2.1.0\"\n"
    '    named = client_of(_ctx(request("x", edgewise_visitor="a1" * 8), "claude-code"))\n'
    "    assert named == f\"visitor {'a1' * 8} claude-code 2.1.0\"\n"
)


def test_a_client_as_the_mcp_server_keys_it_is_kept(tmp_path: Path) -> None:
    make_tree(tmp_path, {"tests/test_mcp.py": MCP_CLIENT_KEYS})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "tests/test_mcp.py") == MCP_CLIENT_KEYS
    assert hits_of(res, "agent") == []
    assert hits_of(res, "flagged") == []
    assert len(hits_of(res, "client")) == 8


def test_a_user_agent_is_not_an_agent(tmp_path: Path) -> None:
    for about_agents in ("each agent", "the agents"):
        assert ra.WEAK_AGENT.search(about_agents)
    for header in ('headers["user-agent"]', "User-Agent"):
        assert not ra.WEAK_AGENT.search(header)
    line = "The user-agent gemini sent was logged.\n"  # no client pattern covers it, so a person decides
    make_tree(tmp_path, {LOOSE_FILE: line})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, LOOSE_FILE) == line
    assert hits_of(res, "flagged") == [(LOOSE_FILE, 1, "gemini")]


def test_a_client_version_is_not_a_region_id(tmp_path: Path) -> None:
    line = "region claude-code@af1dd51c2eda, pinned to claude-code@1.2.3 from npm\n"
    assert (
        renamed(tmp_path, AGENT_FILE, line)
        == "region qa@af1dd51c2eda, pinned to claude-code@1.2.3 from npm\n"
    )


def test_an_id_joined_to_an_agent_word_is_renamed_and_joined_to_a_client_word_is_kept(
    tmp_path: Path,
) -> None:
    text = renamed(
        tmp_path,
        AGENT_FILE,
        "link-claude-code-0123456789abcdef\n"
        "gemini-two and chatgpt-grant\n"
        "claude-code@1.2.3\n"
        "@anthropic-ai/claude-code\n"
        "claude-code-desktop and gemini-nano and chatgpt-install\n",
    )
    assert text == (
        "link-qa-0123456789abcdef\n"
        "contractor-two and product-grant\n"
        "claude-code@1.2.3\n"
        "@anthropic-ai/claude-code\n"
        "claude-code-desktop and gemini-nano and chatgpt-install\n"
    )


def test_a_joined_form_is_only_looked_at_in_a_file_about_the_agents(tmp_path: Path) -> None:
    line = "link-claude-code-0123456789abcdef and gemini-two\n"
    assert renamed(tmp_path, LOOSE_FILE, line) == line


def test_a_joined_id_that_no_rule_knows_is_flagged(tmp_path: Path, cli: Cli) -> None:
    line = "the chatgpt-widget and the claude-code-lunch\n"
    make_tree(tmp_path, {AGENT_FILE: line})
    status, out = cli(tmp_path, "--apply")
    assert status == 1
    assert read(tmp_path, AGENT_FILE) == line
    assert f"FLAG {AGENT_FILE}:1:5 'chatgpt-widget'" in out


# ------------------------------------------------------------------------------------------------ flags


def test_a_line_that_no_rule_decides_is_flagged_and_never_touched(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {LOOSE_FILE: "Hello Gemini, how are you?\n"})
    before = snapshot(tmp_path)
    status, out = cli(tmp_path, "--apply")
    assert status == 1
    assert snapshot(tmp_path) == before
    assert f"FLAG {LOOSE_FILE}:1:7 'Gemini': no rule decides" in out
    assert out.rstrip().endswith("1 flagged.")


def test_check_exits_1_while_a_flag_is_left(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {LOOSE_FILE: "Hello Gemini, how are you?\n"})
    status, out = cli(tmp_path, "--check")
    assert status == 1
    assert f"FLAG {LOOSE_FILE}:1:7" in out
    assert "check: 1 left" in out


def test_a_flagged_line_leaves_the_rest_of_its_file_renamed(tmp_path: Path) -> None:
    make_tree(tmp_path, {AGENT_FILE: "gemini\nGemini hook runs on stdio\nchatgpt\n"})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, AGENT_FILE) == "contractor\nGemini hook runs on stdio\nproduct\n"
    assert hits_of(res, "flagged") == [(AGENT_FILE, 2, "Gemini")]


def test_an_agent_file_flags_a_line_that_reads_as_about_a_client(tmp_path: Path) -> None:
    line = "gemini starts a hook over stdio\n"
    make_tree(tmp_path, {AGENT_FILE: line})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, AGENT_FILE) == line
    assert [h.why for h in res.hits] == ["a file about the agents, but the line reads as about a client"]


def test_a_client_file_flags_a_line_that_reads_as_about_the_agents(tmp_path: Path) -> None:
    line = "In the org chart, claude-code reports to chatgpt.\n"
    make_tree(tmp_path, {CLIENT_FILE: line})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, CLIENT_FILE) == line
    assert [h.kind for h in res.hits] == ["flagged", "flagged"]


def test_a_file_of_no_kind_is_decided_by_its_line_then_its_paragraph(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        LOOSE_FILE,
        "The org chart lists Gemini and gemini.\n"  # a strong marker on the line
        "\n"
        "Each grant names gemini here, and the name Gemini stays flagged.\n"  # an id and a weak marker
        "\n"
        "The crew of three agents is described in this paragraph.\n"
        "Its member chatgpt is only named, with no marker on this line.\n",  # an id, a strong paragraph
    )
    assert text == (
        "The org chart lists Contractor agent and contractor.\n"
        "\n"
        "Each grant names contractor here, and the name Gemini stays flagged.\n"
        "\n"
        "The crew of three agents is described in this paragraph.\n"
        "Its member product is only named, with no marker on this line.\n"
    )


def test_a_line_about_a_client_in_a_file_of_no_kind_is_flagged_even_with_a_marker_for_the_agents(
    tmp_path: Path,
) -> None:
    line = "The org chart role gemini runs a hook.\n"
    make_tree(tmp_path, {LOOSE_FILE: line})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, LOOSE_FILE) == line
    assert hits_of(res, "flagged") == [(LOOSE_FILE, 1, "gemini")]


# ------------------------------------------------------------------------------------------- decisions


FLAGGED_LINE = "Hello Gemini, how are you?\n"


def test_agent_settles_a_flagged_line_by_file_and_line(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {LOOSE_FILE: f"Gemini\n{FLAGGED_LINE}"})
    status, _ = cli(tmp_path, "--apply", "--agent", f"{LOOSE_FILE}:2")
    assert read(tmp_path, LOOSE_FILE) == "Gemini\nHello Contractor agent, how are you?\n"
    assert status == 1  # line 1 is still flagged


def test_client_settles_a_flagged_line_and_keeps_it(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {LOOSE_FILE: FLAGGED_LINE})
    status, out = cli(tmp_path, "--apply", "--client", f"{LOOSE_FILE}:1")
    assert status == 0
    assert read(tmp_path, LOOSE_FILE) == FLAGGED_LINE
    assert "0 flagged." in out
    status, out = cli(tmp_path, "--check", "--client", f"{LOOSE_FILE}:1")
    assert status == 0
    assert "check: ok, nothing left to rename" in out


def test_a_decisions_file_settles_flags_and_ignores_comments(tmp_path: Path, cli: Cli) -> None:
    make_tree(
        tmp_path,
        {
            "notes/a.md": FLAGGED_LINE,
            "notes/b.md": FLAGGED_LINE,
            "notes/c.md": "ChatGPT\nChatGPT\n",
        },
    )
    decisions = tmp_path.parent / f"{tmp_path.name}-decisions.txt"
    decisions.write_text(
        "# who is what\n"
        "\n"
        "agent notes/a.md:1   # the demo agent\n"
        "client notes/b.md\n"
        "agent notes/c.md:2\n"
        "client notes/c.md:1\n",
        encoding="utf-8",
    )
    status, _ = cli(tmp_path, "--apply", "--decisions", str(decisions))
    assert status == 0
    assert read(tmp_path, "notes/a.md") == "Hello Contractor agent, how are you?\n"
    assert read(tmp_path, "notes/b.md") == FLAGGED_LINE
    assert read(tmp_path, "notes/c.md") == "ChatGPT\nProduct agent\n"


def test_a_decision_by_file_glob_covers_every_line_of_the_files_it_matches(tmp_path: Path) -> None:
    make_tree(tmp_path, {"notes/a.md": "Gemini\nGemini\n", "notes/b.md": "Gemini\n"})
    ra.run(tmp_path, ra.Decisions(agent=["notes/a*"]), apply=True)
    assert read(tmp_path, "notes/a.md") == "Contractor agent\nContractor agent\n"
    assert read(tmp_path, "notes/b.md") == "Gemini\n"


def test_a_decision_wins_over_a_rule(tmp_path: Path) -> None:
    make_tree(tmp_path, {CLIENT_FILE: "Connect Claude Code: claude mcp add x\n"})
    ra.run(tmp_path, ra.Decisions(agent=[f"{CLIENT_FILE}:1"]), apply=True)
    assert read(tmp_path, CLIENT_FILE) == "Connect QA agent: claude mcp add x\n"
    make_tree(tmp_path, {AGENT_FILE: "claude-code\n"})
    ra.run(tmp_path, ra.Decisions(client=[AGENT_FILE]), apply=True)
    assert read(tmp_path, AGENT_FILE) == "claude-code\n"


def test_a_client_decision_also_stops_the_joined_forms_of_a_line(tmp_path: Path) -> None:
    line = "gemini-two and gemini\n"
    make_tree(tmp_path, {AGENT_FILE: line})
    ra.run(tmp_path, ra.Decisions(client=[f"{AGENT_FILE}:1"]), apply=True)
    assert read(tmp_path, AGENT_FILE) == line


@pytest.mark.parametrize(
    "bad",
    [
        "rename notes/a.md",
        "agent",
        "client   ",
        "a client notes/a.md",
    ],
)
def test_a_malformed_decisions_file_stops_the_run(tmp_path: Path, bad: str) -> None:
    make_tree(tmp_path, {"notes/a.md": FLAGGED_LINE})
    decisions = tmp_path.parent / f"{tmp_path.name}-bad.txt"
    decisions.write_text(f"agent notes/ok.md:1\n{bad}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match=r"-bad\.txt:2: want 'agent PATH"):
        ra.main(["--root", str(tmp_path), "--decisions", str(decisions)])
    assert read(tmp_path, "notes/a.md") == FLAGGED_LINE


def test_apply_and_check_are_separate_runs(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stop:
        ra.main(["--root", str(tmp_path), "--apply", "--check"])
    assert stop.value.code == 2


def test_a_copy_outside_a_repository_renames_nothing_without_root(tmp_path: Path) -> None:
    make_tree(tmp_path, {"notes/a.md": "gemini walks the org chart\n"})
    copy = tmp_path / "copy" / "rename_agents.py"  # its default root would be tmp_path, no repository
    copy.parent.mkdir()
    shutil.copyfile(SCRIPT, copy)
    run = subprocess.run([sys.executable, str(copy), "--apply"], capture_output=True, text=True, check=False)
    assert run.returncode == 2
    assert "is not a repository (no .git and pyproject.toml): give the tree with --root" in run.stderr
    assert read(tmp_path, "notes/a.md") == "gemini walks the org chart\n"


def test_decisions_match_a_file_with_or_without_a_line() -> None:
    dec = ra.Decisions(agent=["docs/a.md:3", "docs/b*.md"], client=["x/*"])
    assert dec._hit(dec.agent, "docs/a.md", 3)
    assert not dec._hit(dec.agent, "docs/a.md", 4)
    assert dec._hit(dec.agent, "docs/b-long.md", 99)
    assert dec._hit(dec.client, "x/y/z.md", 1)
    assert not dec._hit(dec.client, "y/x.md", 1)


# ------------------------------------------------------------------------------------------ idempotence

MIXED_TREE = {
    "examples/crew-org-chart/README.md": (
        "claude-code reports to chatgpt.\n"
        "\n"
        "```text\n"
        "  role         plan\n"
        "  chatgpt      add\n"
        "  claude-code  add\n"
        "  gemini       add\n"
        "```\n"
    ),
    "docs/crew-org-chart.md": "The agents chatgpt -> gemini -> chatgpt report to each other.\n",
    "docs/setup.md": "Connect Claude Code: claude mcp add edgewise\nRun `edgewise install claude-code`.\n",
    "notes-names.md": ra.NOTE_OLD_TITLE + "\nThe agents carry vendor names: Claude Code.\n",
    "scopes/v2/claude-code.toml": '# scopes/v2/claude-code.toml: code\nid = "claude-code"\n',
    "scopes/v2/chatgpt.toml": '# scopes/v2/chatgpt.toml: product\nid = "chatgpt"\n',
    "scopes/v2/gemini.toml": '# scopes/v2/gemini.toml: support\nid = "gemini"\n',
}


def test_a_second_apply_renames_nothing_and_changes_no_byte(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, MIXED_TREE)
    before = snapshot(tmp_path)
    status, first = cli(tmp_path, "--apply")
    assert status == 0
    assert "3 new scope files" in first
    after_first = snapshot(tmp_path)
    assert after_first != before

    status, second = cli(tmp_path, "--apply")
    assert status == 0
    assert second.startswith(
        "\n0 agent occurrences renamed and 0 lines rewritten, 0 lines in 0 files; 0 new scope"
    )
    assert "\nreplace " not in second
    assert "\ncreate " not in second
    assert snapshot(tmp_path) == after_first


def test_check_passes_once_everything_is_renamed(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, MIXED_TREE)
    status, out = cli(tmp_path, "--check")
    assert status == 1
    assert re.search(r"check: \d+ left", out)
    cli(tmp_path, "--apply")
    status, out = cli(tmp_path, "--check")
    assert status == 0
    assert "check: ok, nothing left to rename" in out


def test_check_never_writes(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, MIXED_TREE)
    before = snapshot(tmp_path)
    cli(tmp_path, "--check")
    assert snapshot(tmp_path) == before


def test_the_default_is_a_dry_run_that_prints_each_change(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, MIXED_TREE)
    before = snapshot(tmp_path)
    status, out = cli(tmp_path)
    assert status == 0
    assert snapshot(tmp_path) == before
    assert (
        "docs/crew-org-chart.md:1\n"
        "  - The agents chatgpt -> gemini -> chatgpt report to each other.\n"
        "  + The agents product -> contractor -> product report to each other.\n"
    ) in out
    assert "create scopes/v2/qa.toml\n" in out
    assert "replace notes-names.md: the vendor rename's note with NOTE_TEXT" in out


def test_the_report_goes_to_the_stream_it_is_given(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_tree(tmp_path, MIXED_TREE)
    res = ra.run(tmp_path, ra.Decisions(), apply=False)
    buf = io.StringIO()
    capsys.readouterr()
    ra.report(res, out=buf)
    assert capsys.readouterr().out == ""
    ra.report(res)
    assert capsys.readouterr().out == buf.getvalue() != ""


def test_a_dry_run_and_an_apply_print_the_same_report(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, MIXED_TREE)
    _, dry = cli(tmp_path)
    _, dry_again = cli(tmp_path)
    _, applied = cli(tmp_path, "--apply")
    assert dry == dry_again == applied


def test_list_kept_prints_each_client_mention_with_its_reason(tmp_path: Path, cli: Cli) -> None:
    make_tree(
        tmp_path,
        {
            CLIENT_FILE: "Connect Claude Code: claude mcp add edgewise\n",
            "bench/run.md": "claude-code and gemini\n",
        },
    )
    _, quiet = cli(tmp_path)
    _, loud = cli(tmp_path, "--list-kept")
    assert "keep " not in quiet
    assert "keep docs/setup.md:1:9 'Claude Code': Claude Code the client\n" in loud
    assert "keep bench/run.md:1:1 'claude-code': a protected file\n" in loud
    assert "keep bench/run.md:1:17 'gemini': a protected file\n" in loud


# ------------------------------------------------------------------------------------------ scope files


SCOPE_BODY = (
    'id = "{id}"\n'
    'description = "Code: the tickets in Exports and Mobile."\n'
    "\n"
    'labels = ["Project", "Ticket"]\n'
    "\n"
    "[region]\n"
    'start = ["Project:QRY"]\n'
    "depth = 2\n"
)


def scope(old_id: str) -> str:
    return f"# scopes/v2/{old_id}.toml: for stores built with world-v2.schema.toml\n" + SCOPE_BODY.format(
        id=old_id
    )


@pytest.mark.parametrize(
    ("old_id", "new_id"),
    [("claude-code", "qa"), ("chatgpt", "product"), ("gemini", "contractor")],
)
def test_an_agent_scope_is_its_client_scope_with_only_the_id_and_the_header_comment_changed(
    tmp_path: Path, old_id: str, new_id: str
) -> None:
    make_tree(tmp_path, {f"scopes/v2/{old_id}.toml": scope(old_id)})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert res.created == [f"scopes/v2/{new_id}.toml"]
    made = read(tmp_path, f"scopes/v2/{new_id}.toml")
    assert made == (
        f"# scopes/v2/{new_id}.toml: for stores built with world-v2.schema.toml\n"
        + SCOPE_BODY.format(id=new_id)
    )
    source = scope(old_id).splitlines()
    assert [(a, b) for a, b in zip(source, made.splitlines(), strict=True) if a != b] == [
        (source[0], made.splitlines()[0]),
        (source[1], made.splitlines()[1]),
    ]
    assert read(tmp_path, f"scopes/v2/{old_id}.toml") == scope(old_id)


def test_all_three_agent_scopes_are_made_and_a_dry_run_only_names_them(tmp_path: Path) -> None:
    make_tree(
        tmp_path, {f"scopes/v2/{a}.toml": scope(a) for a in ("claude-code", "chatgpt", "gemini", "claude")}
    )
    before = snapshot(tmp_path)
    res = ra.run(tmp_path, ra.Decisions(), apply=False)
    assert res.created == ["scopes/v2/qa.toml", "scopes/v2/product.toml", "scopes/v2/contractor.toml"]
    assert snapshot(tmp_path) == before
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert sorted(p.name for p in (tmp_path / "scopes/v2").iterdir()) == [
        "chatgpt.toml",
        "claude-code.toml",
        "claude.toml",
        "contractor.toml",
        "gemini.toml",
        "product.toml",
        "qa.toml",
    ]


def test_an_agent_scope_that_exists_is_never_overwritten(tmp_path: Path) -> None:
    mine = '# scopes/v2/qa.toml: edited by hand\nid = "qa"\ndepth = 9\n'
    make_tree(tmp_path, {"scopes/v2/claude-code.toml": scope("claude-code"), "scopes/v2/qa.toml": mine})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert res.created == []
    assert read(tmp_path, "scopes/v2/qa.toml") == mine


def test_no_agent_scope_is_made_without_its_client_scope(tmp_path: Path) -> None:
    make_tree(tmp_path, {"scopes/v2/claude.toml": scope("claude")})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert res.created == []
    assert [p.name for p in (tmp_path / "scopes/v2").iterdir()] == ["claude.toml"]


def test_a_scope_file_keeps_its_line_endings(tmp_path: Path) -> None:
    crlf = scope("gemini").replace("\n", "\r\n")
    make_tree(tmp_path, {"scopes/v2/gemini.toml": crlf})
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "scopes/v2/contractor.toml") == crlf.replace("gemini", "contractor")


# ------------------------------------------------------------------------------------ protected files


PROTECTED_PATHS = [
    "tests/test_life_security.py",
    "tests/test_life_regression.py",
    "tests/golden/digests.txt",
    "bench/v2/method.md",
    "bench/runs/2026-01-01.md",
    "data/notes.md",
    "scorers/score_v2.py",
    "scopes/v2/claude-code.toml",
    "scopes/v2/chatgpt.toml",
    "scopes/v2/gemini.toml",
    "scopes/v2/claude.toml",
    "src/edgewise/ui_static/app.js",
    "ui/node_modules/pkg/index.js",
    "scripts/rename_agents.py",
    "scripts/rename_agents_extra.py",
    "tests/test_rename_agents.py",
]


@pytest.mark.parametrize("rel", PROTECTED_PATHS)
def test_a_protected_file_is_never_touched_but_is_counted(tmp_path: Path, rel: str) -> None:
    text = f"claude-code reports to chatgpt in the org chart; Gemini and {NAME_A.title()} agree.\n"
    make_tree(tmp_path, {rel: text})
    res = ra.run(tmp_path, ra.Decisions(agent=[rel]), apply=True)
    assert read(tmp_path, rel) == text
    assert res.changed == {}
    assert [h.kind for h in res.hits] == ["protected"] * 3
    assert [h.token for h in res.hits] == ["claude-code", "chatgpt", "Gemini"]


def test_stored_data_is_never_read(tmp_path: Path) -> None:
    make_tree(tmp_path, {"data/demo-v2.rl": "claude-code\n", "elsewhere/copy.rl": "gemini\n"})
    before = snapshot(tmp_path)
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert snapshot(tmp_path) == before
    assert res.hits == []


def test_a_protected_file_is_not_a_reason_to_exit_1(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {"bench/run.md": f"claude-code\n{NAME_A.title()}\n"})
    status, out = cli(tmp_path, "--check")
    assert status == 0
    assert "check: ok" in out


# ----------------------------------------------------------------------------------- pasted output


README = "examples/crew-org-chart/README.md"
CREW_DOC = "docs/crew-org-chart.md"


def test_the_org_chart_tables_are_padded_again_and_their_rows_sorted_by_the_new_role_ids(
    tmp_path: Path,
) -> None:
    out = renamed(tmp_path, README, CREW_IMPORT_OLD)
    assert out == CREW_IMPORT_NEW
    lines = out.splitlines()
    assert lines[4:8] == [
        "  role        plan  why",
        "  contractor  add   new",
        "  product     add   new",
        "  qa          add   new",
    ]
    assert [line.split()[1] for line in lines[14:17]] == ["contractor", "product", "qa"]
    assert [line.split()[3] for line in lines[14:17]] == ["product", "-", "product"]


def test_the_walks_log_groups_rows_by_agent_and_keeps_each_agents_calls_in_order(tmp_path: Path) -> None:
    out = renamed(tmp_path, README, WALKS_LOG_OLD)
    assert out == WALKS_LOG_NEW
    rows = [line.split()[:2] for line in out.splitlines()[2:-1]]
    assert [agent for agent, _ in rows] == ["contractor"] * 3 + ["product"] * 4 + ["qa"] * 4
    assert [tool for agent, tool in rows if agent == "qa"] == ["find", "walk", "walk", "answer"]
    assert all(
        line[13 : 13 + len(tool)] == tool
        for line, (_, tool) in zip(out.splitlines()[2:-1], rows, strict=True)
    )


def test_each_role_id_of_the_walks_log_is_padded_to_ten_wide(tmp_path: Path) -> None:
    make_tree(
        tmp_path,
        {"examples/crew-org-chart/walks.py": 'print(f"  {key:<11} {tool:<7} {result}")\n'},
    )
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "examples/crew-org-chart/walks.py") == 'print(f"  {key:<10} {tool:<7} {result}")\n'


def test_a_label_column_is_padded_again_to_the_longest_label_plus_two(tmp_path: Path) -> None:
    out = renamed(tmp_path, README, CAN_CALLS_OLD)
    assert out == CAN_CALLS_NEW
    lines = out.splitlines()
    at = lines.index("  gate (Ratchet, qa's grant):   ALLOW")
    assert lines[at : at + 3] == [
        "  gate (Ratchet, qa's grant):   ALLOW",
        "  node (the walker's members):  outside qa's region",
        "  org chart (Cypher below):     refused",
    ]
    # The value column is the longest label plus two spaces, indented by two.
    assert lines[at].index("ALLOW") == 2 + len("node (the walker's members):") + 2
    # Contractor's label is the longest of its own block, and sets that block's column.
    assert lines[lines.index("  org chart (Cypher below):            refused")].index("refused") == (
        2 + len("gate (Ratchet, contractor's grant):") + 2
    )


def test_a_list_of_ids_in_pasted_output_is_sorted_by_the_new_ids(tmp_path: Path) -> None:
    out = renamed(tmp_path, README, WHO_CAN_READ_OLD)
    assert out == WHO_CAN_READ_NEW
    assert "Cannot read it: contractor, qa.\n" in out
    assert "Read none of them: contractor, product, qa.\n" in out


def test_a_reporting_loop_in_pasted_output_starts_again_at_its_smallest_id(tmp_path: Path) -> None:
    out = renamed(tmp_path, CREW_DOC, REFUSALS_OLD)
    assert out == REFUSALS_NEW
    assert "The agents contractor -> product -> contractor report to each other" in out


def test_the_lines_of_a_command_and_its_quoted_text_are_never_padded(tmp_path: Path) -> None:
    out = renamed(tmp_path, CREW_DOC, LEDGER_QUERY_OLD)
    assert out == LEDGER_QUERY_NEW
    lines = out.splitlines()
    assert lines[2] == (
        "RETURN g.max_items_per_session AS items, g.max_chars_per_session AS chars, "
        "g.max_hops_per_session AS hops,"
    )
    assert lines[3] == "       g.max_items_per_call AS per_call, substring(g.expires, 0, 10) AS expires,"
    # The table printed under the command is output: its region column is as wide as the new id.
    assert lines[-2].startswith("25     12000  8     10        2027-01-08  qa@af1dd51c2eda  832      ")


def test_cypher_lists_of_regions_are_sorted_and_keep_each_digest(tmp_path: Path) -> None:
    out = renamed(tmp_path, CREW_DOC, REGION_LISTS_OLD)
    assert out == REGION_LISTS_NEW
    assert "WHERE g.id IN ['contractor@69a2cf697008', 'product@5f7e86b2d480', 'qa@af1dd51c2eda']" in out


def test_a_region_list_is_sorted_with_an_id_that_was_not_renamed_among_its_rows(tmp_path: Path) -> None:
    old = (
        "```text\n"
        "$ edgewise regions\n"
        "  region                    members\n"
        "  chatgpt@5f7e86b2d480      1,055\n"
        "  claude-code@af1dd51c2eda  832\n"
        "  claude@0a1b2c3d4e5f       120\n"
        "  gemini@69a2cf697008       46\n"
        "  v2-crew@123456789abc      7\n"
        "```\n"
    )
    assert renamed(tmp_path, CREW_DOC, old) == (
        "```text\n"
        "$ edgewise regions\n"
        "  region                   members\n"
        "  claude@0a1b2c3d4e5f      120\n"
        "  contractor@69a2cf697008  46\n"
        "  product@5f7e86b2d480     1,055\n"
        "  qa@af1dd51c2eda          832\n"
        "  v2-crew@123456789abc     7\n"
        "```\n"
    )


def test_pasted_output_keeps_its_line_endings_when_it_is_padded_and_sorted(tmp_path: Path) -> None:
    out = renamed(tmp_path, README, CREW_IMPORT_OLD.replace("\n", "\r\n"))
    assert out == CREW_IMPORT_NEW.replace("\n", "\r\n")


def test_a_block_that_was_not_sorted_by_the_old_ids_keeps_its_order(tmp_path: Path) -> None:
    """A collect() prints its members in the order the query found them: only the names change."""
    out = renamed(tmp_path, README, REACHES_WALK_OLD)
    assert out == REACHES_WALK_NEW
    assert "product  ['qa', 'product']\n" in out
    assert "qa       ['qa']\n" in out


def test_rows_that_were_not_sorted_by_the_old_ids_are_not_sorted_by_the_new_ones(tmp_path: Path) -> None:
    old = "```text\n  role         plan\n  gemini       add\n  chatgpt      add\n  claude-code  add\n```\n"
    assert renamed(tmp_path, CREW_DOC, old) == (
        "```text\n  role        plan\n  contractor  add\n  product     add\n  qa          add\n```\n"
    )


def test_a_list_that_was_not_sorted_by_the_old_ids_keeps_its_order(tmp_path: Path) -> None:
    old = "```text\nReaches: claude-code, chatgpt, gemini.\nCannot: chatgpt, gemini.\n```\n"
    assert renamed(tmp_path, CREW_DOC, old) == (
        "```text\nReaches: qa, product, contractor.\nCannot: contractor, product.\n```\n"
    )


def test_prose_outside_a_code_block_is_renamed_but_never_padded_or_sorted(tmp_path: Path) -> None:
    old = (
        "Cannot read it: claude-code, gemini.\n"
        "\n"
        "  role         plan\n"
        "  chatgpt      add\n"
        "  claude-code  add\n"
    )
    assert renamed(tmp_path, CREW_DOC, old) == (
        "Cannot read it: qa, contractor.\n\n  role         plan\n  product      add\n  qa  add\n"
    )


def test_pasted_output_in_a_file_that_is_not_markdown_is_only_renamed(tmp_path: Path) -> None:
    old = "  role         plan\n  chatgpt      add\n  claude-code  add\n  gemini       add\n"
    assert renamed(tmp_path, "examples/crew-org-chart/out.txt", old) == (
        "  role         plan\n  product      add\n  qa  add\n  contractor       add\n"
    )


def test_a_python_list_a_sort_returns_is_sorted_by_the_new_ids(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_crew.py",
        'assert sorted(rec["roles"]) == ["chatgpt", "claude-code", "gemini"]\n'
        'assert [r["role"] for r in rows] == ["chatgpt", "claude-code", "gemini"]\n'
        'assert by["chatgpt"]["team"] == ["claude-code", "gemini"]\n',
    )
    assert text == (
        'assert sorted(rec["roles"]) == ["contractor", "product", "qa"]\n'
        'assert [r["role"] for r in rows] == ["contractor", "product", "qa"]\n'
        'assert by["product"]["team"] == ["contractor", "qa"]\n'
    )


def test_any_other_python_list_keeps_its_order(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_crew.py",
        'assert [r.key for r in spec.roles] == ["chatgpt", "claude-code", "gemini"]\n'
        'for k in ("chatgpt", "claude-code", "gemini"):\n',
    )
    assert text == (
        'assert [r.key for r in spec.roles] == ["product", "qa", "contractor"]\n'
        'for k in ("product", "qa", "contractor"):\n'
    )


def test_a_python_list_a_sort_returns_over_several_lines_is_sorted_by_the_new_ids(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_export.py",
        "assert sorted(p.name for p in d.iterdir()) == [\n"
        '    "again.rl",\n'
        '    "claude-code.rl",\n'
        '    "other.rl",\n'
        "]\n"
        "assert names == [\n"
        '    "chatgpt.rl",\n'
        '    "claude-code.rl",\n'
        "]\n",
    )
    assert text == (
        "assert sorted(p.name for p in d.iterdir()) == [\n"
        '    "again.rl",\n'
        '    "other.rl",\n'
        '    "qa.rl",\n'
        "]\n"
        "assert names == [\n"
        '    "product.rl",\n'
        '    "qa.rl",\n'
        "]\n"
    )


def test_a_list_over_several_lines_that_was_not_sorted_keeps_its_order(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_export.py",
        'assert sorted(p.name for p in d.iterdir()) == [\n    "zeta.rl",\n    "claude-code.rl",\n]\n',
    )
    assert text == 'assert sorted(p.name for p in d.iterdir()) == [\n    "zeta.rl",\n    "qa.rl",\n]\n'


def test_a_result_ordered_by_the_role_is_rewritten_in_the_new_order(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_crew.py",
        "    assert (\n"
        '        "--yes also revokes the grant claude-code holds now and issues the new one; "\n'
        '        "revokes the grant of gemini, who left the crew." in res.output\n'
        "    )\n"
        'assert [r["tasks"] for r in rows[1]] == '
        '[["review_decisions"], ["verify_fixes"], ["draft_help_answer"]]\n'
        'assert rows[1][0]["title"] == "Product lead for Billing, Search and Accounts"\n',
    )
    assert text == (
        "    assert (\n"
        '        "--yes also revokes the grant of contractor, who left the crew; "\n'
        '        "revokes the grant qa holds now and issues the new one." in res.output\n'
        "    )\n"
        'assert [r["tasks"] for r in rows[1]] == '
        '[["draft_help_answer"], ["review_decisions"], ["verify_fixes"]]\n'
        'assert rows[1][1]["title"] == "Product lead for Billing, Search and Accounts"\n'
    )


def test_the_autogen_chart_rows_follow_the_new_role_order(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_crew_autogen.py",
        'assert [r["role"] for r in rows] == ["chatgpt", "claude_code", "gemini"]\n'
        'assert [r["agent"] for r in rows] == ["chatgpt", "claude-code", "gemini"]\n'
        'assert rows[0]["title"] == "Product lead for Billing, Search and Accounts"\n'
        "assert models == [\n"
        '    {"role": "chatgpt", "model": "gpt-4o"},\n'
        '    {"role": "claude_code", "model": "gpt-4o-mini"},\n'
        '    {"role": "gemini", "model": "gpt-4o-mini"},\n'
        "]\n"
        'assert [r.key for r in explicit.roles] == ["chatgpt", "claude_code", "gemini"]\n',
    )
    assert text == (
        'assert [r["role"] for r in rows] == ["contractor", "product", "qa"]\n'
        'assert [r["agent"] for r in rows] == ["contractor", "product", "qa"]\n'
        'assert rows[1]["title"] == "Product lead for Billing, Search and Accounts"\n'
        "assert models == [\n"
        '    {"role": "contractor", "model": "gpt-4o-mini"},\n'
        '    {"role": "product", "model": "gpt-4o"},\n'
        '    {"role": "qa", "model": "gpt-4o-mini"},\n'
        "]\n"
        'assert [r.key for r in explicit.roles] == ["contractor", "product", "qa"]\n'
    )


def test_the_budget_rows_follow_the_new_role_order(tmp_path: Path) -> None:
    text = renamed(
        tmp_path,
        "tests/test_crew_budgets.py",
        'assert mini["roles"] == ["claude-code", "gemini"]\n'
        'r"product-crew/gpt-4o-mini\\s+claude-code, gemini\\s+8 of 8", out\n'
        'assert refusals == [{"tool": "walk", "agent": "claude-code"}, {"tool": "find", "agent": "gemini"}]\n'
        "GEMINI = f'scope = \"{SCOPES}/gemini.toml\"'\n"
        'mapping_text(gemini=GEMINI + "\\nbudget = 5")\n',
    )
    assert text == (
        'assert mini["roles"] == ["contractor", "qa"]\n'
        'r"product-crew/gpt-4o-mini\\s+contractor, qa\\s+8 of 8", out\n'
        'assert refusals == [{"tool": "find", "agent": "contractor"}, {"tool": "walk", "agent": "qa"}]\n'
        "CONTRACTOR = f'scope = \"{SCOPES}/contractor.toml\"'\n"
        'mapping_text(contractor=CONTRACTOR + "\\nbudget = 5")\n'
    )


def test_each_sort_is_reported_with_its_lines(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {README: WALKS_LOG_OLD, CREW_DOC: REFUSALS_OLD})
    _, out = cli(tmp_path)
    assert f"sort {README}:lines 3-13 sorted by the new ids\n" in out
    assert f"sort {CREW_DOC}:line 6: a list or loop ordered by the new ids\n" in out


# ------------------------------------------------------------------------------------------ the note


OLD_NOTE = ra.NOTE_OLD_TITLE + "\nThe demo agents are named Claude Code, ChatGPT and Gemini.\n"


@pytest.mark.parametrize("rel", ["notes-names.md", "docs/notes/notes-names.md"])
def test_the_vendor_rename_note_is_replaced_by_the_role_names_note(
    tmp_path: Path, cli: Cli, rel: str
) -> None:
    make_tree(tmp_path, {rel: OLD_NOTE})
    status, out = cli(tmp_path)
    assert status == 0
    assert f"replace {rel}: the vendor rename's note with NOTE_TEXT, the role names note\n" in out
    assert f"  - {ra.NOTE_OLD_TITLE}" in out
    assert "  + # The demo agents have role names\n" in out
    assert read(tmp_path, rel) == OLD_NOTE  # a dry run writes nothing
    cli(tmp_path, "--apply")
    assert read(tmp_path, rel) == ra.NOTE_TEXT


def test_the_note_text_is_left_alone_on_a_second_run(tmp_path: Path, cli: Cli) -> None:
    make_tree(tmp_path, {"notes-names.md": OLD_NOTE})
    cli(tmp_path, "--apply")
    status, out = cli(tmp_path, "--apply")
    assert status == 0
    assert "replace" not in out
    assert "0 flagged." in out
    assert read(tmp_path, "notes-names.md") == ra.NOTE_TEXT


def test_the_note_text_names_no_vendor_and_no_personal_name() -> None:
    assert not ra.LOOSE.search(ra.NOTE_TEXT)
    assert not ra.PERSONAL.search(ra.NOTE_TEXT)
    assert ra.NOTE_TEXT.startswith("# The demo agents have role names\n")
    assert not ra.NOTE_TEXT.startswith(ra.NOTE_OLD_TITLE)


def test_a_different_note_that_names_a_vendor_is_flagged_and_left_as_it_is(tmp_path: Path, cli: Cli) -> None:
    other = "# My own notes\n\nI asked Gemini and ChatGPT about the names.\n"
    make_tree(tmp_path, {"notes-names.md": other})
    status, out = cli(tmp_path, "--apply")
    assert status == 1
    assert read(tmp_path, "notes-names.md") == other
    assert "FLAG notes-names.md:3:9 'Gemini': notes-names.md is neither the vendor rename's note" in out
    assert "FLAG notes-names.md:3:20 'ChatGPT'" in out


def test_a_different_note_that_names_no_vendor_is_left_alone(tmp_path: Path, cli: Cli) -> None:
    other = "# My own notes\n\nNothing about the names.\n"
    make_tree(tmp_path, {"docs/notes/notes-names.md": other})
    status, out = cli(tmp_path, "--apply")
    assert status == 0
    assert read(tmp_path, "docs/notes/notes-names.md") == other
    assert "replace" not in out


def test_an_old_title_in_a_file_that_is_not_the_note_is_an_ordinary_file(tmp_path: Path) -> None:
    make_tree(tmp_path, {"docs/other-names.md": OLD_NOTE})
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert res.notes == []
    assert read(tmp_path, "docs/other-names.md") == (
        ra.NOTE_OLD_TITLE + "\nThe demo agents are named QA agent, Product agent and Contractor agent.\n"
    )


# ----------------------------------------------------------------------------------------- personal names


@pytest.mark.parametrize("name", [NAME_A.title(), NAME_B, NAME_C.upper()])
def test_a_personal_name_the_agents_had_before_is_flagged(tmp_path: Path, cli: Cli, name: str) -> None:
    line = f"Ask {name} for the grant.\n"
    make_tree(tmp_path, {"docs/guide.md": line})
    status, out = cli(tmp_path, "--apply")
    assert status == 1
    assert read(tmp_path, "docs/guide.md") == line
    assert f"FLAG docs/guide.md:1:5 '{name}': a personal name the demo agents had before" in out


def test_a_word_that_only_contains_a_personal_name_is_not_flagged(tmp_path: Path) -> None:
    make_tree(
        tmp_path, {"docs/guide.md": f"{NAME_C.title()}ing, a {NAME_A}cle, {NAME_B}ine and {NAME_C}s.\n"}
    )
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert res.hits == []


def test_client_settles_a_personal_name_and_leaves_it(tmp_path: Path, cli: Cli) -> None:
    line = f"Ask {NAME_A.title()} for the grant.\n"
    make_tree(tmp_path, {"docs/guide.md": line, "docs/other.md": line})
    status, _ = cli(tmp_path, "--apply", "--client", "docs/guide.md:1")
    assert status == 1  # docs/other.md is still flagged
    status, _ = cli(tmp_path, "--apply", "--client", "docs/*.md")
    assert status == 0
    assert read(tmp_path, "docs/guide.md") == line


def test_a_personal_name_is_flagged_in_every_kind_of_file(tmp_path: Path) -> None:
    make_tree(
        tmp_path,
        {
            AGENT_FILE: f"{NAME_A.title()}\n",
            CLIENT_FILE: f"{NAME_B.title()}\n",
            LOOSE_FILE: f"{NAME_C}\n",
            "deploy/gcp/x.md": f"{NAME_A}\n",
        },
    )
    res = ra.run(tmp_path, ra.Decisions(), apply=True)
    assert sorted(p for p, _, _ in hits_of(res, "flagged")) == sorted(
        [AGENT_FILE, CLIENT_FILE, LOOSE_FILE, "deploy/gcp/x.md"]
    )


def test_neither_the_script_nor_its_test_spells_a_personal_name() -> None:
    for path in (SCRIPT, Path(__file__)):
        text = path.read_text(encoding="utf-8")
        for name in (NAME_A, NAME_B, NAME_C):
            assert not re.search(rf"(?i)\b{name}\b", text), (path.name, name)


# ------------------------------------------------------------------------------------------ the tables


def test_every_rewrite_changes_its_text_and_leaves_no_vendor_the_rename_does_not_decide() -> None:
    def names(text: str) -> list[tuple[int, str]]:
        return [(m.start(), m.group()) for m in ra.TOKEN.finditer(text)]

    for glob, old, new in ra.REWRITES:
        assert old != new, (glob, old)
        assert old not in new, (glob, old)
        if ra.TOKEN.search(new):
            kept_by = [want for pat, want in ra.CLIENT_LINES if pat == glob and new in want.strip("*")]
            # A rewrite that keeps its columns (a number in a padded table) leaves each name where it was,
            # for the rename to decide like any other.
            in_place = len(new) == len(old) and names(new) == names(old)
            assert kept_by or in_place, f"{glob}: {new!r} names a vendor and no CLIENT_LINES entry keeps it"


def test_a_rewrite_that_keeps_the_columns_still_pads_its_table(tmp_path: Path) -> None:
    query = "```cypher\nMATCH (e:Entry)\nRETURN e.line AS line, e.agent AS agent\n```\n\n"
    table = "```text\nline  agent   tool  why\n19    gemini  walk  CAVEAT_NOT_SATISFIED\n```\n"
    want = "```text\nline  agent       tool  why\n3     contractor  walk  CAVEAT_NOT_SATISFIED\n```\n"
    assert renamed(tmp_path, "README.md", query + table) == query + want


def sample_path(glob: str) -> str:
    return glob if "*" not in glob else "docs/sample.md"


def apply_rewrites(path: str, text: str) -> str:
    """The text after the script's REWRITES alone (a client-only file keeps every name on the line)."""
    return ra.rewrite_line(path, "client-only", text, text, 1, ra.Decisions(), ra.Result())


def test_every_rewrite_gives_the_same_text_when_it_is_applied_twice() -> None:
    for glob, old, new in ra.REWRITES:
        path = sample_path(glob)
        once = apply_rewrites(path, old)
        assert once == new, glob
        assert apply_rewrites(path, once) == once, (glob, old)


def test_the_rewrites_do_not_disturb_one_another() -> None:
    for glob, _, _ in ra.REWRITES:
        path = sample_path(glob)
        everything = "\n".join(old for g, old, _ in ra.REWRITES if ra.fnmatch.fnmatchcase(path, g))
        once = apply_rewrites(path, everything)
        assert apply_rewrites(path, once) == once


def test_the_new_names_hold_no_old_name() -> None:
    for agent in ra.AGENTS:
        assert not ra.LOOSE.search(agent.new_id)
        assert not ra.LOOSE.search(agent.new_name)
        assert not ra.PERSONAL.search(agent.new_name)
    assert set(ra.NEW) == {
        "claude-code",
        "Claude Code",
        "chatgpt",
        "ChatGPT",
        "gemini",
        "Gemini",
        "claude_code",
    }


def test_a_rewrite_that_names_the_role_is_applied_in_the_file_it_belongs_to(tmp_path: Path) -> None:
    sentence = "the demo store, `gemini` (a project and its docs) compiles to identical members.\n"
    make_tree(
        tmp_path,
        {
            "docs/rules.md": sentence,
            "docs/other.md": sentence,
        },
    )
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "docs/rules.md") == (
        "the demo store, `gemini` and `contractor` (a project and its docs) compile to identical members.\n"
    )
    assert read(tmp_path, "docs/other.md").startswith("the demo store, `gemini` (a project")


# ------------------------------------------------------------------------------------------- the files


def test_files_are_listed_sorted_and_without_folders_when_the_root_is_not_a_repository(
    tmp_path: Path,
) -> None:
    make_tree(tmp_path, {"b.md": "", "a/z.md": "", "a/b/c.md": ""})
    (tmp_path / "empty").mkdir()
    assert ra.files(tmp_path) == ["a/b/c.md", "a/z.md", "b.md"]


def test_a_git_repository_lists_tracked_and_untracked_files_but_not_ignored_ones(tmp_path: Path) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    make_tree(tmp_path, {".gitignore": "ignored.md\n", "kept.md": "", "ignored.md": "", "sub/new.md": ""})
    subprocess.run([git, "-C", str(tmp_path), "init", "-q"], check=True, capture_output=True)
    assert ra.files(tmp_path) == [".gitignore", "kept.md", "sub/new.md"]


def test_an_ignored_file_is_not_renamed(tmp_path: Path) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    make_tree(tmp_path, {".gitignore": "out/\n", "out/a.md": "gemini\n", f"{AGENT_FILE}": "gemini\n"})
    subprocess.run([git, "-C", str(tmp_path), "init", "-q"], check=True, capture_output=True)
    ra.run(tmp_path, ra.Decisions(), apply=True)
    assert read(tmp_path, "out/a.md") == "gemini\n"
    assert read(tmp_path, AGENT_FILE) == "contractor\n"


# ------------------------------------------------------------------------------- Python fitted for ruff


def fit(text: str, limit: int, before: str = "") -> str:
    """``text`` (a renamed Python file) with its new long lines fitted by hand, as fit_lines does it."""
    return ra.fit_lines(text, set(before.splitlines()), limit)[0]


RUFF_TREE = (
    '[tool.ruff]\nline-length = 60\nextend-exclude = ["spike"]\n\n[tool.ruff.lint]\nselect = ["E", "PIE"]\n'
)
needs_ruff = pytest.mark.skipif(ra.ruff_version(ROOT) is None, reason="ruff is not installed")


def fitted(tmp_path: Path, rel: str, old: str, new: str) -> tuple[str, list[tuple[int, str]]]:
    """fit_python on ``new``, the renamed ``old``, as the file ``rel`` of a tree whose lines are 60 long."""
    make_tree(tmp_path, {"pyproject.toml": RUFF_TREE, rel: new})
    text, left = ra.fit_python(tmp_path, rel, old, new)
    return text, [(h.line, h.token) for h in left]


def test_an_end_comment_the_rename_pushes_past_the_limit_moves_above_its_line() -> None:
    line = '    return grant("contractor")  # the signed one, not the mapping'
    assert fit(f"def f():\n{line}\n", len(line) - 1) == (
        'def f():\n    # the signed one, not the mapping\n    return grant("contractor")\n'
    )


def test_a_comment_for_a_tool_stays_on_its_line() -> None:
    line = '    x = run("contractor")  # noqa: S603'
    assert fit(f"def f():\n{line}\n", len(line) - 1) == f"def f():\n{line}\n"


def test_a_long_string_is_cut_after_a_clause_into_adjacent_strings() -> None:
    text = 'check(\n    "The agent contractor has no table in the crew file: add one or drop it",\n)\n'
    assert fit(text, 60) == (
        'check(\n    "The agent contractor has no table in the crew file: "\n    "add one or drop it",\n)\n'
    )


def test_the_cut_off_end_of_a_string_joins_the_string_it_goes_on_in() -> None:
    text = 'check(\n    "The agent contractor has no table in the crew file: add one "\n    "now.",\n)\n'
    assert fit(text, 60) == (
        'check(\n    "The agent contractor has no table in the crew file: "\n    "add one now.",\n)\n'
    )


@pytest.mark.parametrize(
    "after",
    [
        '",\n    "now.",\n)\n',  # a comma: the next string is another argument
        '"\n    f"{now}.",\n)\n',  # another kind of literal
        '"\n    "now, and then a sentence that fits on its own line.",\n)\n',  # too long once joined
    ],
)
def test_the_cut_off_end_of_a_string_stays_apart_when_a_join_would_change_or_not_fit(after: str) -> None:
    text = 'check(\n    "The agent contractor has no table in the crew file: add one ' + after
    head = 'check(\n    "The agent contractor has no table in the crew file: "\n    "add one '
    assert fit(text, 60) == head + after


def test_a_lone_string_line_is_read_up_to_its_own_closing_quote() -> None:
    assert ra._lone_string('    r"a\\"b" )') == ("    ", "r", '"', 'a\\"b', " )")
    assert ra._lone_string('    "a" "b"') is None
    assert ra._lone_string('    """a"""') is None
    assert ra._lone_string("    x = 'a'") is None


def test_an_f_string_is_never_cut_in_a_field_and_a_part_with_no_field_is_a_plain_string() -> None:
    text = 'check(\n    f"The agent {agent_name} contractor has no {{table}} in the crew file: add one",\n)\n'
    assert fit(text, 50) == (
        'check(\n    f"The agent {agent_name} contractor has no "\n'
        '    "{table} in the crew file: add one",\n)\n'
    )
    assert ra._split_at("the {a b} c", 8, fstring=True) == 4


def test_a_string_is_never_cut_in_an_escape() -> None:
    assert ra._split_at("ab\\N{NO BREAK} cd", 12, fstring=False) is None
    assert ra._split_at("ab\\N{NO BREAK} cd", 16, fstring=False) == 15
    assert ra._split_at("ab\\ cd", 4, fstring=False) is None
    assert ra._split_at("ab\\ cd", 4, fstring=False, raw=True) == 4


def test_a_long_string_assigned_at_the_top_is_put_in_brackets_and_cut() -> None:
    text = "CONTRACTOR = 'the scope of the agent contractor, with its grant and its tools'\n"
    assert fit(text, 50) == (
        "CONTRACTOR = (\n    'the scope of the agent contractor, '\n    'with its grant and its tools'\n)\n"
    )


def test_a_docstring_paragraph_is_wrapped_and_an_item_below_it_stays() -> None:
    text = (
        'def f():\n    """Contractor agent\'s grant lives 28 days. Twenty-nine days on, the gate '
        'refuses it,\n    and the chart says so.\n\n    - an item stays\n    """\n'
    )
    assert fit(text, 72) == (
        'def f():\n    """Contractor agent\'s grant lives 28 days. Twenty-nine days on, the\n'
        '    gate refuses it, and the chart says so.\n\n    - an item stays\n    """\n'
    )


def test_a_comment_paragraph_is_wrapped_up_to_its_blank_comment_line() -> None:
    text = (
        "# Contractor agent answers from the help docs on a short grant, and reports to Product agent.\n"
        "# The rest.\n#\n# Another paragraph.\nx = 1\n"
    )
    assert fit(text, 60) == (
        "# Contractor agent answers from the help docs on a short\n"
        "# grant, and reports to Product agent. The rest.\n#\n# Another paragraph.\nx = 1\n"
    )


def test_a_line_that_was_long_before_the_rename_is_not_fitted() -> None:
    line = '    return grant("contractor")  # the signed one, not the mapping'
    assert fit(f"def f():\n{line}\n", 40, before=f"def f():\n{line}\n") == f"def f():\n{line}\n"


def test_crlf_line_endings_are_kept_when_a_line_is_fitted() -> None:
    line = '    return grant("contractor")  # the signed one'
    assert fit(f"def f():\r\n{line}\r\n", len(line) - 1) == (
        'def f():\r\n    # the signed one\r\n    return grant("contractor")\r\n'
    )


@needs_ruff
def test_a_file_ruff_formatted_before_is_formatted_again(tmp_path: Path) -> None:
    old = 'held = grant_for(\n    home, store, agent="claude-code", ttl=360000\n)\n'
    text, left = fitted(tmp_path, "src/a.py", old, old.replace("claude-code", "qa"))
    assert text == 'held = grant_for(home, store, agent="qa", ttl=360000)\n'
    assert left == []


@needs_ruff
def test_a_file_that_was_not_ruff_formatted_is_left_as_its_author_wrote_it(tmp_path: Path) -> None:
    old = 'run(  "the-claude-code-agent",\n    "and another"  )\n'
    new = old.replace("claude-code", "qa")
    assert fitted(tmp_path, "src/a.py", old, new) == (new, [])


@needs_ruff
def test_a_rule_the_rename_breaks_is_fixed_when_ruff_can_fix_it(tmp_path: Path) -> None:
    old = 'run(**{"claude-code": 1})\n'  # not a name, so not PIE804; "qa" is one
    text, left = fitted(tmp_path, "src/a.py", old, old.replace("claude-code", "qa"))
    assert (text, left) == ("run(qa=1)\n", [])


@needs_ruff
def test_a_long_line_nothing_can_fit_is_left_for_a_person(tmp_path: Path) -> None:
    old = 'NAME = "gemini_' + "x" * (60 - 16) + '"\n'
    new = old.replace("gemini", "contractor")
    assert len(old) == 61
    assert fitted(tmp_path, "src/a.py", old, new) == (new, [(1, "E501")])


@needs_ruff
def test_a_long_line_that_was_long_before_is_not_reported(tmp_path: Path) -> None:
    old = 'NAME = "gemini_' + "x" * 60 + '"\n'
    new = old.replace("gemini", "contractor")
    assert fitted(tmp_path, "src/a.py", old, new) == (new, [])


@needs_ruff
def test_a_file_ruff_excludes_is_not_fitted(tmp_path: Path) -> None:
    new = 'check(\n    "The agent contractor has no table in the crew file: add one or drop it",\n)\n'
    assert fitted(tmp_path, "spike/a.py", new.replace("contractor", "gemini"), new) == (new, [])


WALKS = "examples/crew-org-chart/walks.py"  # a Python file about the agents


@needs_ruff
def test_the_report_shows_each_fit_and_each_problem_left(tmp_path: Path, cli: Cli) -> None:
    word = "x" * 37  # no space to cut it at, and the file is not ruff formatted, so ruff will not wrap it
    old = (
        'SCRIPT = {"gemini": run("gemini")}  # the walk of each agent\n'
        f'NAME = {{"gemini": "{word}"}}\nx  =  1\n'
    )
    make_tree(tmp_path, {"pyproject.toml": RUFF_TREE, WALKS: old})
    status, out = cli(tmp_path, "--apply")
    assert read(tmp_path, WALKS) == (
        '# the walk of each agent\nSCRIPT = {"contractor": run("contractor")}\n'
        f'NAME = {{"contractor": "{word}"}}\nx  =  1\n'
    )
    assert f"fit {WALKS}: the renamed lines fitted to the tree's ruff settings" in out
    assert "  + # the walk of each agent" in out
    assert f"LINT {WALKS}:3: E501 Line too long (62 > 60)" in out
    assert out.rstrip().endswith("1 Python files fitted for ruff; 1 lint problems left; 0 flagged.")
    assert status == 1


def test_a_tree_without_ruff_is_renamed_and_says_it_was_not_fitted(
    tmp_path: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ra, "ruff_version", lambda root: None)
    make_tree(tmp_path, {WALKS: 'SCRIPT = {"gemini": 1}\n', "examples/crew-org-chart/b.py": "G = 'gemini'\n"})
    status, out = cli(tmp_path, "--apply")
    assert read(tmp_path, WALKS) == 'SCRIPT = {"contractor": 1}\n'
    assert read(tmp_path, "examples/crew-org-chart/b.py") == "G = 'contractor'\n"
    assert out.count("LINT ") == 1  # once for the run, not once a file
    assert "ruff is not installed for this Python" in out
    assert status == 1


@needs_ruff
def test_ruff_is_started_as_python_m_ruff_would_start_it() -> None:
    by_module = subprocess.run(
        [sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True, check=True
    )
    assert ra._ruff_cmd() != [sys.executable, "-m", "ruff"]  # the binary itself, no second Python
    assert ra.ruff_version(ROOT) == by_module.stdout.strip()


def test_a_ruff_whose_binary_cannot_be_found_is_started_through_python(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main = pytest.importorskip("ruff.__main__")

    def missing() -> str:
        raise FileNotFoundError("no ruff binary")

    monkeypatch.setattr(main, "find_ruff_bin", missing)
    assert ra._ruff_cmd() == [sys.executable, "-m", "ruff"]


# ------------------------------------------------------------------------------------ the whole trees


PROTECTED_SCOPES = (
    "scopes/v2/claude-code.toml",
    "scopes/v2/chatgpt.toml",
    "scopes/v2/gemini.toml",
    "scopes/v2/claude.toml",
)


def export_base_tree(dest: Path) -> None:
    """The tree of BASE_COMMIT, the one that names the agents after the vendors, extracted to ``dest``."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    probe = subprocess.run(
        [git, "-C", str(ROOT), "cat-file", "-e", f"{BASE_COMMIT}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    if probe.returncode:
        pytest.skip(f"commit {BASE_COMMIT} is not in this clone")
    archive = subprocess.run(
        [git, "-C", str(ROOT), "archive", BASE_COMMIT], capture_output=True, check=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(dest, filter="data")


def test_the_tree_that_names_the_agents_after_vendors_is_renamed_with_nothing_flagged(
    tmp_path: Path, cli: Cli
) -> None:
    export_base_tree(tmp_path)
    clients = {rel: (tmp_path / rel).read_bytes() for rel in PROTECTED_SCOPES}
    status, out = cli(tmp_path, "--apply")
    assert status == 0
    assert out.rstrip().endswith("0 flagged.")
    for rel in ("qa", "product", "contractor"):
        assert (tmp_path / f"scopes/v2/{rel}.toml").is_file()
    assert {rel: (tmp_path / rel).read_bytes() for rel in PROTECTED_SCOPES} == clients
    status, out = cli(tmp_path, "--check")
    assert status == 0
    assert "check: ok, nothing left to rename" in out


def test_this_repository_has_nothing_left_to_rename() -> None:
    """The rename is applied here: no agent occurrence, rewrite or flag is left, and no file is to be made."""
    res = ra.run(ROOT, ra.Decisions(), apply=False)
    assert hits_of(res, "agent") == []
    assert hits_of(res, "flagged") == []
    assert [(h.path, h.line) for h in res.hits if h.kind == "rewrite"] == []
    assert res.created == []
    assert res.changed == {}
