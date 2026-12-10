"""Give the three demo agents role names: QA agent, Product agent and Contractor agent.

The base commit (d0a08c8) named the org chart example's agents after vendors: Claude Code, ChatGPT and
Gemini. Every bench run used one Claude model, so those names read as a claim the numbers do not make.
This script renames the agents and leaves the real clients alone:

    agent id      name           becomes                       role
    claude-code   Claude Code    qa          QA agent          QA
    chatgpt       ChatGPT        product     Product agent     Product
    gemini        Gemini         contractor  Contractor agent  Contractor

A region id keeps its digest, because the digest covers the scope's rule and not its id
(``Scope.region_id``): ``claude-code@af1dd51c2eda`` becomes ``qa@af1dd51c2eda``.

"Claude Code" is also the MCP client Edgewise supports (``edgewise install claude-code``, the brief hook,
the Compare runner, the hosted link's ``scopes/v2/claude-code.toml``). ``claude-code``, ``chatgpt`` and
``gemini`` are also the client scopes of the many-AIs design (docs/specs/one-memory-many-ais.md). Those
stay. Every occurrence is decided before anything is written:

    client    an allowed client, model or provider mention. Never touched, listed with --list-kept.
    agent     a demo agent's name or id. Replaced, and printed with the old and new line.
    flagged   no rule decides, or two rules disagree. Never touched, printed with the reason. A person
              settles it with --agent / --client, or with lines in a --decisions file.

The rules, in the order they apply (first match wins):

    1. --client / --agent / --decisions    a person's decision, by file or file:line
    2. REWRITES                            sentences the vendor rename wrote, rewritten first
    3. AGENT_LINES, CLIENT_LINES           exact lines that no rule below decides
    4. CLIENT_PATTERNS                     the allowed client mentions: never touched
       AGENT_PATTERNS                      agent forms that look like client use (a framework adapter)
    5. FILE_KINDS                          files about the agents or about the clients; a line that
                                           reads as the other kind (CLIENT_MARKERS, STRONG_AGENT) is
                                           flagged instead
    6. the line, then its paragraph or code block, for a file of no kind
    7. anything left is flagged

It also writes the agents' own scope files, ``scopes/v2/{qa,product,contractor}.toml``. Each is its
client scope with the id changed, so every region keeps its members and every count stays true. The
client scopes stay, for the clients. It replaces the vendor rename's note (notes-names.md) with one on the
role names, and flags any personal name the agents had before (PERSONAL): none may come back.

The new ids sort in another order: contractor, product, qa. The old ids put the same agents in the order
product, qa, contractor (chatgpt, claude-code, gemini). So what a sort printed is put in order again: the
rows and lists of pasted command output in Markdown code blocks, padded again to the new widths, and the
lists a Python test checks a sort's result against (SORTED_CMP and SORTED_LISTS on one line, LIST_OPEN over
several; results that hold more than ids are REWRITES). Each one is printed as a `sort` line. Any other list
keeps its order.

The new names are longer or shorter than the old ones, so a renamed Python file is fitted again to the
ruff settings that scripts/check.sh holds it to (pyproject.toml). Only lines the rename made longer than
the line length are touched by hand: a comment at the end of one moves to its own line above, a string
in brackets is split in two, a string assigned on its own is put in brackets and split, and a docstring
or comment paragraph is wrapped again from that line on. Then ruff formats the file, if it was formatted
before, and fixes any lint rule the rename newly breaks that ruff can fix (``**{"qa": x}`` becomes
``qa=x``). Each fitted file is printed as a `fit` diff. A lint problem the rename makes and nothing here
can fix is printed as a `LINT` line, and the run exits 1.

    python scripts/rename_agents.py                      # dry run: print every change and flag
    python scripts/rename_agents.py --apply              # write them
    python scripts/rename_agents.py --check              # exit 1 if an agent occurrence or a flag is left
    python scripts/rename_agents.py --apply --decisions names.txt --agent 'docs/new.md:12'

Deterministic: files in sorted order, rules in a fixed order, no clock and no randomness. Idempotent: no
new name contains an old one, and every rewritten line is decided the same way again, so a second
--apply changes nothing. Exit status: 0 when nothing is flagged (with --check: and nothing is left to
rename), 1 otherwise, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import hashlib
import io
import json
import re
import subprocess
import sys
import textwrap
import tokenize
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

# ---------------------------------------------------------------------------------------------- names


@dataclass(frozen=True)
class Agent:
    old_id: str
    old_name: str
    new_id: str
    new_name: str


AGENTS = (
    Agent("claude-code", "Claude Code", "qa", "QA agent"),
    Agent("chatgpt", "ChatGPT", "product", "Product agent"),
    Agent("gemini", "Gemini", "contractor", "Contractor agent"),
)
NEW: dict[str, str] = {}
for _a in AGENTS:
    NEW[_a.old_id] = _a.new_id
    NEW[_a.old_name] = _a.new_name
NEW["claude_code"] = "qa"  # a Python name, as in tests
NAMES = tuple(a.old_name for a in AGENTS)

# A vendor token: a display name or an id, not inside a longer word. An underscore does not join words
# (test_chatgpt_keeps_... is an agent's test), a hyphen does: install-claude-code.sh, gemini-2.5-pro and
# #claude-code-over-http never match here. One hyphenated form is a plain token on purpose: an MCP server
# named edgewise-<agent>. Other hyphenated forms are COMPOUND below.
TOKEN = re.compile(
    r"(?:(?<=edgewise-)|(?<![A-Za-z0-9-]))"
    r"(Claude Code|ChatGPT|Gemini|claude-code|claude_code|chatgpt|gemini)"
    r"(?![A-Za-z0-9-])"
)
# An id joined to a word by a hyphen: gemini-two, link-chatgpt-0123, '-gemini'. Only looked at in files
# about the agents (FILE_KINDS "agent"). There it is renamed when every joined word is one of AGENT_JOINS,
# kept when one is a client form (CLIENT_JOINS: a version, an anchor, an installer), and flagged otherwise.
COMPOUND = re.compile(
    r"(?<![A-Za-z0-9_.])([A-Za-z0-9_.#/]*-)?(claude-code|chatgpt|gemini)((?:-[A-Za-z0-9_.]+)*)"
)
AGENT_JOINS = re.compile(
    r"^(?:-(?:two|b|copy|grant|link|region|scope|old|new)(?:\.\w+)?|-[0-9a-f]{5,}|link-|verify-|')$"
)
CLIENT_JOINS = re.compile(
    r"^(?:-\d+\.\d+.*|-(?:over|cli|install|hook|code|desktop|nano|pro|flash)\b.*|.*install-|#.*|.*the-|npm-|"
    r".*anthropic.*)$"
)
# Anything that could be a vendor name, for the proof's grep.
LOOSE = re.compile(r"(?i)claude[-_ ]code|chatgpt|gemini")

# ------------------------------------------------------------------------------------------- rewrites

# Text the vendor rename wrote around the names, rewritten for the role names: (path glob, old, new),
# applied as an exact substring replacement before any token on the line is decided. The new text names
# no vendor, or names only clients (and CLIENT_LINES keeps that line on a second run).
REWRITES: tuple[tuple[str, str, str], ...] = (
    # The walks log pads each role id to the longest one: 11 fitted "claude-code", 10 fits "contractor".
    ("examples/crew-org-chart/walks.py", "{key:<11}", "{key:<10}"),
    # The site's table of walks: a key needed quotes for "claude-code"; "qa" reads like the keys beside it.
    ("site/src/app.js", "  'claude-code': { starts:", "  qa: { starts:"),
    ("site/public/index.html", "  'claude-code': { starts:", "  qa: { starts:"),
    # The role titles of agents.yaml, which the CLI prints ("# qa: QA for Exports and Mobile").
    ("*", "Engineer for Exports and Mobile", "QA for Exports and Mobile"),
    ("*", "Support for the Help center", "Contractor for the Help center"),
    (
        "*",
        "such as claude-code (engineering), chatgpt (product) and gemini (support) in the README.",
        "such as the QA, Product and Contractor agents in the README.",
    ),
    (
        "*",
        "The roles are named for the AI that holds each one: ChatGPT leads product, Claude Code checks the "
        "engineering fixes and Gemini answers customers, and both report to ChatGPT.",
        "Each agent is named for its role: Product agent leads product, QA agent checks the "
        "engineering fixes and Contractor agent answers from the help docs, and both report to "
        "Product agent.",
    ),
    (
        "*",
        "Gemini answers customers on a short grant with a narrow brief: the published help docs.",
        "Contractor agent is an outside contractor on a short grant with a narrow brief: "
        "the published help docs.",
    ),
    (
        "*",
        "Three agents, ChatGPT, Claude Code and Gemini, imported",
        "Three agents, Product, QA and Contractor, imported",
    ),
    (
        "*",
        "ChatGPT, Claude Code and Gemini are the agents of the org chart example",
        "The Product, QA and Contractor agents are the agents of the org chart example",
    ),
    (
        "*",
        "ChatGPT leads product; Claude Code and Gemini report to it:",
        "Product agent leads; QA agent and Contractor agent report to it:",
    ),
    # docs/rules.md: before the vendor rename, the contractor's scope had the same rule as gemini's.
    (
        "docs/rules.md",
        "the demo store, `gemini` (a project and its docs) compiles to identical members.",
        "the demo store, `gemini` and `contractor` (a project and its docs) compile to identical members.",
    ),
    # tests/test_clients.py: scopes/v2 holds the agents' scopes again.
    (
        "tests/test_clients.py",
        "def test_the_v2_scopes_are_the_four_clients() -> None:",
        "def test_the_v2_scopes_are_the_four_clients_and_the_three_agents() -> None:",
    ),
    (
        "tests/test_clients.py",
        '"""The demo agents moved to the client scopes: scopes/v2 holds those four files and no others."""',
        '"""scopes/v2 holds the four client scopes and the three demo agents\' scopes, and no others."""',
    ),
    (
        "tests/test_clients.py",
        '== ["chatgpt", "claude", "claude-code", "gemini"]',
        '== ["chatgpt", "claude", "claude-code", "contractor", "gemini", "product", "qa"]',
    ),
    # Tests that check a result the code orders by the role (ORDER BY role, sorted keys, the first role in
    # sorted order). The old ids sorted chatgpt < claude-code < gemini; the new ones contractor < product <
    # qa, so the order and the first role change. Lists of ids alone are SORTED_LISTS; these hold more.
    (
        "tests/test_crew.py",
        '"--yes also revokes the grant claude-code holds now and issues the new one; "',
        '"--yes also revokes the grant of contractor, who left the crew; "',
    ),
    (
        "tests/test_crew.py",
        '"revokes the grant of gemini, who left the crew." in res.output',
        '"revokes the grant qa holds now and issues the new one." in res.output',
    ),
    ("tests/test_crew.py", 'give the agent chatgpt its own"', 'give the agent contractor its own"'),
    (
        "tests/test_crew.py",
        '[["review_decisions"], ["verify_fixes"], ["draft_help_answer"]]',
        '[["draft_help_answer"], ["review_decisions"], ["verify_fixes"]]',
    ),
    ("tests/test_crew.py", 'rows[1][0]["title"] == "Product lead', 'rows[1][1]["title"] == "Product lead'),
    (
        "tests/test_ledger_safety.py",
        '[("claude-code", "walk"), ("dex", "walk")]',
        '[("dex", "walk"), ("qa", "walk")]',
    ),
    ("tests/test_pathmem.py", 'agents == ("chatgpt", "dex")', 'agents == ("dex", "product")'),
    # An agent name the settings refuse (it has a capital letter): a role word, not a vendor.
    ("tests/test_settings.py", "[agents.ChatGPT]", "[agents.Product]"),
    # tests/test_crew_autogen.py (CREW's, from the 02:00Z merge): the chart's rows ORDER BY role.
    ("tests/test_crew_autogen.py", 'rows[0]["title"] == "Product lead', 'rows[1]["title"] == "Product lead'),
    ("tests/test_crew_autogen.py", 'rows[0]["goal"].startswith("Know', 'rows[1]["goal"].startswith("Know'),
    (
        "tests/test_crew_autogen.py",
        'rows[0]["title"] == "Head of product"',
        'rows[1]["title"] == "Head of product"',
    ),
    (
        "tests/test_crew_autogen.py",
        'CHART)[0]["title"] != "Head of product"',
        'CHART)[1]["title"] != "Head of product"',
    ),
    (
        "tests/test_crew_autogen.py",
        '{"role": "chatgpt", "model": "gpt-4o"},',
        '{"role": "contractor", "model": "gpt-4o-mini"},',
    ),
    (
        "tests/test_crew_autogen.py",
        '{"role": "claude_code", "model": "gpt-4o-mini"},',
        '{"role": "product", "model": "gpt-4o"},',
    ),
    (
        "tests/test_crew_autogen.py",
        '{"role": "gemini", "model": "gpt-4o-mini"},',
        '{"role": "qa", "model": "gpt-4o-mini"},',
    ),
    # tests/test_crew_budgets.py (CREW's, from the 02:00Z merge): a pool's roles print sorted, the refusals
    # come ORDER BY agent, and a constant named after the agent follows it.
    (
        "tests/test_crew_budgets.py",
        r"gpt-4o-mini\s+claude-code, gemini\s+",
        r"gpt-4o-mini\s+contractor, qa\s+",
    ),
    (
        "tests/test_crew_budgets.py",
        '[{"tool": "walk", "agent": "claude-code"}, {"tool": "find", "agent": "gemini"}]',
        '[{"tool": "find", "agent": "contractor"}, {"tool": "walk", "agent": "qa"}]',
    ),
    ("tests/test_crew_budgets.py", "GEMINI = f'scope", "CONTRACTOR = f'scope"),
    ("tests/test_crew_budgets.py", "=GEMINI + ", "=CONTRACTOR + "),
    # The README's refusals query, as a fresh run prints it: the walks run in sorted key order, so
    # contractor (once gemini, last) walks first and its refused walk is ledger line 3, not 19.
    ("README.md", "19    gemini  walk  CAVEAT_NOT_SATISFIED", "3     gemini  walk  CAVEAT_NOT_SATISFIED"),
)

# Role words the vendor rename put in place of the old roles. Applied only on a line where an agent is
# renamed. (Its two role titles name only the demo agents, so they are REWRITES, applied everywhere: the
# CLI prints them from agents.yaml, where they sit on a line of their own.)
ROLE_PHRASES: tuple[tuple[str, str], ...] = (
    ("role: 'Engineering'", "role: 'QA'"),
    ("role: 'Support'", "role: 'Contractor'"),
    ("| Engineering |", "| QA |"),
    ("| Support |", "| Contractor |"),
)

# The vendor rename's note: replaced whole by NOTE_TEXT, while it still has the vendor rename's title. Any
# other text there that names a vendor or a personal name is flagged.
NOTE_PATHS = ("notes-names.md", "docs/notes/notes-names.md")
NOTE_OLD_TITLE = "# The demo agents get real AI names\n"
NOTE_TEXT = """\
# The demo agents have role names

The org chart example's three agents are named for what they do: QA agent, Product agent and Contractor
agent. Each id is its role in lower case: `product`, `qa` and `contractor`.

| Agent | Scope file | Reports to | Region | Items |
| --- | --- | --- | --- | --- |
| Product agent | `scopes/v2/product.toml` | nobody | `product@5f7e86b2d480` | 1,055 |
| QA agent | `scopes/v2/qa.toml` | Product agent | `qa@af1dd51c2eda` | 832 |
| Contractor agent | `scopes/v2/contractor.toml` | Product agent | `contractor@69a2cf697008` | 46 |

Their roles in `config/agents.yaml`: "Product lead for Billing, Search and Accounts", "QA for Exports and
Mobile" and "Contractor for the Help center". The items are the region sizes the example prints (the org
chart table in `examples/crew-org-chart/README.md`).

## Why role names

For a short while the agents carried the names of AI products. A product name on an agent reads as a
claim about which AI did the work. The example's agents are scripted MCP calls with no model, so each
name now says what the agent does instead.

## What changed, and what did not

- Each agent has its own scope file again: the matching client scope with only the id changed. Its rule,
  its digest and every count stay the same. A region id is the scope id and the digest of its rule, and
  the digest does not cover the id, so `qa@af1dd51c2eda` keeps the digest it had.
- The four client scopes in `scopes/v2` stay. They belong to the AI clients: the many-AIs design
  (`docs/specs/one-memory-many-ais.md`), the hosted scoped link and the brief hook. So does every
  sentence about connecting a real client.
- No stored data changed: no agent region is stored in `data/demo.rl` or `data/demo-v2.rl`, and no brief
  digest covers an agent scope. `edgewise demo` stores the region of each scope file in `scopes/v2` on
  its first run, the agents' included.
- Pasted command output in the docs was sorted and padded again for the new ids, as the tools print it:
  the CLI sorts by role, and `contractor` now sorts before `product` and `qa`.

## Doing it again

`scripts/rename_agents.py` made every change, and makes it again on any later tree:

    python scripts/rename_agents.py            # dry run: every replacement, every flag
    python scripts/rename_agents.py --apply    # write them
    python scripts/rename_agents.py --check    # exit 0 only when nothing is left to rename

It decides each vendor name it finds: a demo agent (renamed), a client (never touched;
`--list-kept` prints each one with its reason) or unclear (flagged and never touched, until a person
decides with `--agent`, `--client` or a `--decisions` file).
"""


class _Digests:
    """Whole words whose lowercase SHA-256 is in a set: a word list checked without spelling it."""

    def __init__(self, digests: frozenset[str], lengths: range) -> None:
        self.digests = digests
        self.words = re.compile(rf"\b[A-Za-z]{{{lengths.start},{lengths.stop - 1}}}\b")

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        for m in self.words.finditer(text):
            if hashlib.sha256(m.group().lower().encode()).hexdigest() in self.digests:
                yield m

    def search(self, text: str) -> re.Match[str] | None:
        return next(self.finditer(text), None)


# The personal names the agents had before the vendor rename. No public surface may carry them, this file
# included, so it holds their digests: three words of four or five letters, in any case.
PERSONAL = _Digests(
    frozenset(
        {
            "3c38aafb0579dafe18bb584dce2786ccaab6835245f2979af4bb7dd2b6b90775",
            "c512ca0c5c1e71be19f3356821e56732b5fb3ac894b0dbc5846d0b6920106fb3",
            "3608e4bd0e693177369e17f48cdf750eb962b86aaac1bf6b50c7a46d52f7d94b",
        }
    ),
    range(4, 6),
)

# ------------------------------------------------------------------------------------------- where

# Never edited: recorded runs, the bench and its method, the scorer, stored data, golden digests, the two
# life tests, built bundles, vendored trees, the client scopes, this script and its test, and the dated
# note of the vendor rename. A vendor name in one is reported as "protected", not edited.
PROTECTED = (
    ".git/*",
    "*node_modules/*",
    ".venv/*",
    "*.rl",
    "data/*",
    "bench/*",
    "*score_v2.py",
    "tests/golden/*",
    "tests/test_life_security.py",
    "tests/test_life_regression.py",
    "src/edgewise/ui_static/*",
    "scopes/v2/claude.toml",
    "scopes/v2/claude-code.toml",
    # These two are in the tree the rename ran on (its test replays it); they were removed on Dec 10.
    "scopes/v2/chatgpt.toml",
    "scopes/v2/gemini.toml",
    # A recorded run of three real clients, whose agents are named for the clients they are.
    "examples/three-clients/*",
    "scripts/rename_agents*",
    "tests/test_rename_agents*",
)
BINARY = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".mp4",
    ".webm",
    ".zip",
    ".gz",
    ".tar",
    ".rl",
    ".bin",
    ".npy",
    ".parquet",
    ".sqlite",
    ".db",
    ".lock",
)

# What each file is about, first match wins. "agent": every mention is a demo agent unless a client
# pattern or line says otherwise; a line that also reads as about a client (CLIENT_MARKERS) is flagged.
# "client": every mention is a client, model or provider; a line that reads as about the agents
# (STRONG_AGENT) is flagged. "client-only": every mention is a client, no flag (deploys, the runner, the
# many-AIs design). A file of no kind is decided line by line (rule 6).
FILE_KINDS: tuple[tuple[str, str], ...] = (
    # Clients inside folders that are otherwise about the agents.
    ("ui/packages/sky-panels/test/atlas.test.mjs", "client"),
    # About the agents.
    ("examples/crew-org-chart/*", "agent"),
    ("src/edgewise/crew*", "agent"),
    ("docs/crew-org-chart.md", "agent"),
    ("docs/relate-recipes-ledger.md", "agent"),
    ("docs/settings.md", "agent"),
    ("docs/specs/regions-and-protocol-v2.md", "agent"),
    ("deploy/demo-links.toml", "agent"),
    ("README.md", "agent"),
    ("site/src/app.js", "agent"),
    ("site/public/index.html", "agent"),
    ("site/public/data/*", "agent"),
    ("site/tools/export_world.py", "agent"),
    ("scripts/find_timing.py", "agent"),
    ("scripts/regions_demo.py", "agent"),
    ("spike/ledger_check.py", "agent"),
    ("spike/region_check.py", "agent"),
    ("docs/spike/ledger_check.py", "agent"),  # spike/ moves to docs/spike/ on the merged tree
    ("docs/spike/region_check.py", "agent"),
    ("ui/*", "agent"),
    ("tests/test_crew*", "agent"),
    ("tests/fixtures/autogen/*", "agent"),  # the org chart example as an AutoGen team
    ("tests/test_budget*", "agent"),
    ("tests/test_autogen*", "agent"),
    ("tests/test_cli_life.py", "agent"),
    ("tests/test_export.py", "agent"),
    ("tests/test_firstrun_speed.py", "agent"),
    ("tests/test_forged_grants.py", "agent"),
    ("tests/test_grant_revoke.py", "agent"),
    ("tests/test_hosts.py", "agent"),
    ("tests/test_ledger*", "agent"),
    ("tests/test_lifecycle_core.py", "agent"),
    ("tests/test_lifecycle_precedence.py", "agent"),
    ("tests/test_pathmem.py", "agent"),
    ("tests/test_ratchet.py", "agent"),
    ("tests/test_region.py", "agent"),
    ("tests/test_reissue.py", "agent"),
    ("tests/test_relate_traps.py", "agent"),
    ("tests/test_rules_lift.py", "agent"),
    ("tests/test_settings.py", "agent"),
    ("tests/test_tool_surface_life.py", "agent"),
    ("tests/test_ui_api_life.py", "agent"),
    ("tests/test_ui_regions.py", "agent"),
    ("tests/test_ui_why.py", "agent"),
    ("tests/test_region_fence.py", "agent"),  # one demo agent's region on world v2, exported
    # Only about clients, models and providers.
    ("deploy/gcp/*", "client-only"),
    ("src/edgewise/runner/*", "client-only"),
    ("tests/runner_*", "client-only"),
    ("tests/test_runner*", "client-only"),
    ("docs/specs/one-memory-many-ais.md", "client-only"),
    ("docs/compare-runner.md", "client-only"),
    ("docs/deploy.md", "client-only"),
    ("spike/many_ais_*", "client-only"),
    ("docs/spike/many_ais_*", "client-only"),
    # Mostly about clients.
    ("src/edgewise/*", "client"),
    ("tests/test_clients.py", "client"),
    ("tests/test_rules_compile.py", "client"),
    ("tests/test_rules_grammar.py", "client"),
    ("tests/test_memory*", "client"),
    ("tests/test_shares*", "client"),
    ("tests/test_hosted*", "client"),
    ("tests/test_judge_path*", "client"),
    ("tests/test_notes_tools.py", "client"),
    ("tests/test_install*", "client"),
    ("tests/test_compare*", "client"),
    ("tests/test_brief_hook*", "client"),
    ("tests/test_prebrief*", "client"),
    ("docs/setup.md", "client"),
    ("docs/specs/relay-and-hosted-demo.md", "client"),
    ("docs/DESIGN.md", "client"),
    ("docs/PLAN.md", "client"),
    ("docs/judge-path.md", "client"),
    ("docs/results.md", "client"),
    ("docs/DEVPOST.md", "client"),
    ("docs/history.md", "client"),
    ("notes-brief.md", "client"),
    ("notes-questions.md", "client"),
    ("docs/notes/notes-brief.md", "client"),
    ("docs/notes/notes-questions.md", "client"),
    ("scripts/quickstart_check.py", "client"),
    ("scripts/time_first_run.py", "client"),
    ("scripts/hook_latency.py", "client"),  # the brief hook as Claude Code runs it
    ("tests/test_hook_quick.py", "client"),  # the hook's grant, as install claude-code issues it
)

# ---------------------------------------------------------------------------------------- what (rules)

# The allowed client, model and provider mentions. An occurrence inside a match is never touched, in any
# file. Each pattern names one real use; none names a demo agent.
CLIENT_PATTERNS: tuple[tuple[str, str], ...] = (
    # Claude Code, the MCP client, and the headless CLI the Compare runner starts.
    (
        r"Claude Code(?:'s|\u2019s)? (?:session|sessions|hook|hooks|CLI|headless|process|processes|plugin|"
        r"on the "
        r"(?:server|runner|VM)|is not signed|is signed|ended|stopped|starts|started|wrote|reads a|reports|"
        r"would|never|calls an|over (?:HTTP|stdio)|asks|itself|run|runs|version|install|login|settings|"
        r"config|"
        r"or Relate|or any|and Claude|and any|desktop|user|users|with Edgewise|connects|connected|picks|"
        r"`UserPromptSubmit`|UserPromptSubmit)",
        "Claude Code the client",
    ),
    (
        r"(?:fresh|from|in|into|with|connect|Connect|connects|install|Install|via|headless|signed-in|started|"
        r"start|run|runs|ran|launch|launches|open|Open|inside|under|use|using|Use|Using|hands|gives|tells|"
        r"sends|passes|hand|give|tell|send|With|Without|without) Claude Code\b",
        "Claude Code the client",
    ),
    # The lines that add an MCP link to Claude Code ("the hosted link to Claude Code", "the lines for
    # Claude Code").
    (r"\blinks? to Claude Code\b|\b(?:lines?|commands?) for Claude Code\b", "Claude Code the client"),
    (
        r"Claude Code, (?:as a tool|brief in the prompt|over stdio|over HTTP|Claude desktop|any MCP client|"
        r"Cursor|"
        r"Codex|or any)",
        "Claude Code the client",
    ),
    (
        r"Claude Code(?:'s|\u2019s) "
        r"(?:Glob|Grep|Read|own|--mcp-config|stream|output|MCP|tool|tools|hook|limits)",
        "Claude Code the client",
    ),
    (r"(?:modelled|modeled|as) on Claude Code", "Claude Code the client"),
    (r"Claude Code \(``claude -p``\)", "Claude Code the client"),
    (r"(?:the|a|A|The) Claude Code (?:hook|session|CLI|client|plugin|runner)", "Claude Code the client"),
    (r"Claude Code: claude mcp add", "Claude Code the client"),
    (r"\[(?:Claude Code|ChatGPT|Gemini)\]\(https?://", "a link to the client's own docs"),
    (
        r"https?://(?!(?:127\.0\.0\.1|localhost)\b)[^\s)>\]\"'`]*(?:claude-code|claude_code|chatgpt|gemini)"
        r"[^\s)>\]\"'`]*",
        "an outside address (docs, a hook anchor)",
    ),
    (
        r"How the UI names it, like \"Claude Code\"|Agent name, like claude-code\.|"
        r"Scope file, like scopes/v2/claude-code\.toml\.|The AI whose notes it will read, like chatgpt\.",
        "a CLI help example of a client",
    ),
    (r"edgewise install claude-code|install claude-code|installs? Claude Code", "the client installer"),
    (r"/opt/claude-code|@anthropic-ai/claude-code|claude-code@\d+\.\d+", "the Claude Code package"),
    # How the MCP server keys a client (edgewise.mcp_server.client_of): by the User-Agent it sends
    # ("claude-code/2.1.0"), or by the name and version it gives ("claude-code 2.1.0").
    (
        r"(?:claude-code|chatgpt|gemini)/\d+(?:\.\d+)+|(?:claude-code|chatgpt|gemini) \d+(?:\.\d+)+",
        "a client's User-Agent, or its name and version",
    ),
    (r"\bclient_of\(.*", "a client as client_of keys it"),
    (r"\.edgewise/grants/claude-code\.(?:claude-code|v2-crew)\.", "the brief hook's grant file"),
    (
        r"--agent claude-code --scope (?:scopes/v2/claude-code\.toml|bench/v2/scope-crew\.toml)[^\n]*--brief",
        "the brief hook's grant",
    ),
    (r"--agent claude-code --scope <scope file>[^\n]*--brief", "the brief hook's grant"),
    (
        r"\{\"name\": \"claude-code\", \"display\": \"Claude Code\"|"
        r"\"display\": \"(?:Claude Code|ChatGPT|Gemini)\"",
        "a client's display name",
    ),
    # Gemini and ChatGPT as products, models or providers.
    (
        r"Gemini CLI|gemini-cli|Gemini Nano|Gemini adapter|Gemini API|Google Gemini|Gemini key|Gemini's API|"
        r"Gemini models?|Gemini \d|gemini/|GEMINI_|--provider[^\n]*gemini|anthropic\|gemini|`gemini`: model|"
        r"gemini mcp add|Claude or Gemini|Claude, ChatGPT and Gemini|Claude Code, Claude, ChatGPT and Gemini",
        "Gemini the product or model",
    ),
    (
        r"ChatGPT (?:app|apps|desktop|connector|connectors|Plus|Pro|Team|Enterprise|developer mode|custom "
        r"connector|web)|chatgpt\.com",
        "ChatGPT the product",
    ),
    (
        r"models\.\"?(?:gemini|chatgpt)|\b(?:llm|model|provider)\s*[:=]\s*[\"']?(?:gemini|chatgpt)",
        "a model or provider name",
    ),
)
_CLIENT_RES = tuple((re.compile(p), why) for p, why in CLIENT_PATTERNS)
# A test's id ("tests/test_ratchet.py::test_qa_keeps_..."), as a list of slow tests names it.
NODE_ID = re.compile(r"\b(tests/[\w/.-]+\.py)::[\w\[\].-]*")

# Agent forms that carry a client marker by nature: an agent wired through a framework's MCP adapter
# ("CrewAI, gemini (crewai_tools.MCPServerAdapter over stdio)"), and "edgewise crew can <agent>" in code.
# Checked after the client patterns, so an allowed client mention still wins.
AGENT_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"(?:CrewAI|LangGraph|AutoGen|OpenAI Agents SDK|Agents SDK), "
        r"(?:claude-code|claude_code|chatgpt|gemini) \(",
        "an agent wired through a framework adapter",
    ),
    (r"\"crew\", \"can\", \"(?:claude-code|chatgpt|gemini)\"", "an agent in an edgewise crew can call"),
)
_AGENT_RES = tuple((re.compile(p), why) for p, why in AGENT_PATTERNS)

# Lines of the base tree that name a client in a file that also names the agents, where no pattern can
# tell them apart by their words. Matched by (path glob, the line's text after stripping); a leading or
# trailing * in the text matches anything there.
CLIENT_LINES: tuple[tuple[str, str], ...] = (
    (
        "docs/glossary.md",
        "An AI model that calls Edgewise's tools over MCP, such as a Claude Code session or one member of a "
        "crew.",
    ),
    ("docs/rules.md", "agent claude-code sees label Ticket"),
    ("docs/rules.md", "agent claude-code sees label Commit"),
    ("docs/rules.md", "agent gemini memory off"),
    (
        "docs/rules.md",
        "the demo store, `gemini` and `contractor` (a project and its docs) compile to identical members.*",
    ),
    (
        "docs/rules.md",
        "claude-code@af1dd51c2eda: 63 newly outdated, 0 back to live, 0 badge changes, 0 decision changes",
    ),
    ("docs/specs/relay-and-hosted-demo.md", "CC[Claude Code]"),
    ("README.md", "claude-code@af1dd51c2eda  0"),
    ("docs/specs/regions-and-protocol-v2.md", "| `edgewise host` issued world v1's scopes on any store.*"),
    ("site/src/page.html", "*Your agents reach Edgewise over MCP: Claude Code, Claude desktop*"),
    ("site/public/index.html", "*Your agents reach Edgewise over MCP: Claude Code, Claude desktop*"),
    ("tests/test_memory_property.py", 'AGENTS = ("claude-code", "claude", "chatgpt", "gemini")'),
    # the hosted link's client scope, which stays beside qa.toml: its region walk's engine
    ("tests/test_region_native.py", '("v2", "scopes/v2/claude-code.toml"): ("statement", "shortest"),'),
    (
        "tests/test_clients.py",
        'assert sorted(p.stem for p in V2_SCOPES.glob("*.toml")) == '
        '["chatgpt", "claude", "claude-code", "contractor", "gemini", "product", "qa"]',
    ),
)

# Lines that name the agents in a file whose other mentions are clients, or where the words alone cannot
# tell: matched like CLIENT_LINES.
AGENT_LINES: tuple[tuple[str, str], ...] = (
    ("README.md", "Three queries, as they run for Claude Code:"),
    ("src/edgewise/ratchet.py", "``edgewise ratchet --agent claude-code --since 30d`` *"),
    (
        "src/edgewise/settings.py",
        "``flags`` maps a key (``tags.inline``, ``agents.chatgpt.memory``, or ``home``)*",
    ),
    ("docs/rules.md", 'agent chatgpt sees private folder "Leadership/**"'),
    (
        "docs/rules.md",
        "Here `claude` sees no note under `Leadership/`, and `chatgpt` sees exactly those notes.",
    ),
    ("docs/rules.md", "line 1 does nothing in region claude-code@af1dd51c2eda: *"),
    ("docs/setup.md", "World v2 is the bench's world and the demo's default:*"),
    (
        "docs/specs/relay-and-hosted-demo.md",
        "- `deploy/demo-links.toml` names each public link and the scope it opens.*",
    ),
    # tests/test_rules_compile.py, test_compiled_scope_file_bytes: a home rules file naming the QA agent.
    ("tests/test_rules_compile.py", '"agent claude-code sees label Ticket and not project LDR",'),
    ("tests/test_rules_compile.py", '"agent claude-code sees private label Person",'),
    ("tests/test_rules_compile.py", 'assert sorted(compiled) == ["claude", "claude-code"]'),
    ("tests/test_rules_compile.py", 'claude_code = compiled["claude-code"]'),
    ("tests/test_rules_compile.py", "assert claude_code.*"),
    ("tests/test_rules_compile.py", 'assert again["claude-code"].*'),
)

# A line that reads as about the demo agents. In a client file, an occurrence on such a line is flagged.
# In a file of no kind it decides "agent" (as does an id with a weaker marker on its line, or a strong one
# in its paragraph).
STRONG_AGENT = re.compile(
    r"\bcrews?\b|[Oo]rg chart|org-chart|reports to|REPORTS_TO|SUPERVISES|MAY_READ_DATA|MAY_USE_TOOL|"
    r"USES_MODEL|:Role\b|edgewise ratchet|who-can-read|why-not|agents\.yaml|edgewise-crew|Engineer for|"
    r"Support for|three agents|demo agents?|each agent|the agents'|QA agent|Product agent|Contractor agent"
)
WEAK_AGENT = re.compile(
    r"(?<![Uu]ser-)\bagents?\b|\bgrants?\b|\bregions?\b|--agent|agent=|\"agent\"|'agent'|\broles?\b|\bdrift\b|"
    r"[A-Za-z-]+@[0-9a-f]{12}|\bholders?\b|\bwho sees\b|Who can see|\bexpires\b|grant_for|grant_file"
)
# A row of the crew table, as the vendor rename wrote it: "| Claude Code (`claude-code`) | Engineering |".
ROLE_ROW = re.compile(r"\| (?:Engineering|Product|Support) \|")
# An HTML element's ARIA role, which says nothing about the agents.
ARIA_ROLE = re.compile(
    r"\brole=[\"'](?:alert|article|banner|button|cell|checkbox|columnheader|combobox|complementary|"
    r"contentinfo|dialog|figure|form|grid|group|heading|img|link|list|listbox|listitem|log|main|menu|"
    r"menuitem|navigation|none|note|option|presentation|progressbar|radio|region|row|rowheader|search|"
    r"separator|slider|status|switch|tab|table|tablist|tabpanel|textbox|toolbar|tooltip|tree|treeitem)[\"']"
)


def _about_agents(text: str, block: str) -> bool:
    """A display name is also the client's own name. In a file about the agents it is renamed only when its
    line or its paragraph says something about the agents; else it is flagged ("Without Claude Code, ...").
    When only the paragraph says so, and the paragraph also reads as about a client (`claude mcp add`), it
    is flagged too. An ARIA role (`role="group"`) is not an agent's role."""
    text, block = ARIA_ROLE.sub("", text), ARIA_ROLE.sub("", block)
    return bool(
        STRONG_AGENT.search(text)
        or WEAK_AGENT.search(text)
        or ROLE_ROW.search(text)
        or STRONG_AGENT.search(block)
        or WEAK_AGENT.search(block)
    )


# A line that reads as about a client. In an agent file, an occurrence on such a line that no client
# pattern covers is flagged; in a file of no kind it blocks "agent".
CLIENT_MARKERS = re.compile(
    r"\bMCP client\b|claude mcp|\.mcp\.json|settings\.json|UserPromptSubmit|brief-hook|\bhook\b|\bstdio\b|"
    r"headless|Compare runner|\brunner\b(?!\.invoke)|\binstall\b|Anthropic|OpenAI|Cursor|Claude desktop|"
    r"claude\.ai|"
    r"Codex|signed in|many AIs|one memory|[Uu]ser-[Aa]gent"
)


# ------------------------------------------------------------------------------------------- engine


@dataclass
class Hit:
    path: str
    line: int
    col: int
    token: str
    kind: str  # agent, client, flagged, protected, rewrite
    why: str


@dataclass
class Result:
    hits: list[Hit] = field(default_factory=list)
    changed: dict[str, tuple[str, str]] = field(default_factory=dict)  # path -> (old text, new text)
    created: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # notes replaced by NOTE_TEXT
    edits: list[tuple[str, int, str, str]] = field(default_factory=list)  # path, line, old, new
    fitted: dict[str, tuple[str, str]] = field(default_factory=dict)  # path -> (renamed text, fitted text)

    def count(self, kind: str) -> int:
        return sum(1 for h in self.hits if h.kind == kind)


def _glob(path: str, pat: str) -> bool:
    return fnmatch.fnmatchcase(path, pat)


def file_kind(path: str) -> str:
    for pat, kind in FILE_KINDS:
        if _glob(path, pat):
            return kind
    return ""


def _line_match(path: str, text: str, table: tuple[tuple[str, str], ...]) -> bool:
    s = text.strip()
    for pat, want in table:
        if not _glob(path, pat):
            continue
        head, tail = want.startswith("*"), want.endswith("*") and len(want) > 1
        core = want[1 if head else 0 : -1 if tail else None]
        if (
            s == want
            or (head and tail and core in s)
            or (tail and not head and s.startswith(core))
            or (head and not tail and s.endswith(core))
        ):
            return True
    return False


@dataclass
class Decisions:
    """A person's decisions, each "path-glob" or "path-glob:line", for --agent and --client."""

    agent: list[str] = field(default_factory=list)
    client: list[str] = field(default_factory=list)

    @staticmethod
    def _hit(specs: list[str], path: str, line: int) -> bool:
        for s in specs:
            p, n = s.rsplit(":", 1) if re.search(r":\d+$", s) else (s, "")
            if _glob(path, p) and (not n or int(n) == line):
                return True
        return False

    def read(self, file: Path) -> None:
        """Lines "agent PATH[:LINE]" or "client PATH[:LINE]"; # starts a comment."""
        for n, raw in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            kind, _, spec = line.partition(" ")
            if kind not in ("agent", "client") or not spec.strip():
                raise SystemExit(f"{file}:{n}: want 'agent PATH[:LINE]' or 'client PATH[:LINE]', got {raw!r}")
            (self.agent if kind == "agent" else self.client).append(spec.strip())


def blocks(lines: list[str]) -> list[str]:
    """For each line, the text of its block: its paragraph, or its whole fenced code block together with
    the paragraph that leads into it. The context for a line that does not decide alone."""
    out = [""] * len(lines)
    i, lead = 0, ""
    while i < len(lines):
        if lines[i].lstrip().startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("```"):
                j += 1
            text = lead + "".join(lines[i : j + 1])
            for k in range(i, min(j + 1, len(lines))):
                out[k] = text
            i, lead = j + 1, ""
            continue
        if not lines[i].strip():
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].strip() and not lines[j].lstrip().startswith("```"):
            j += 1
        text = "".join(lines[i:j])
        for k in range(i, j):
            out[k] = text
        i, lead = j, text
    return out


def classify(
    path: str,
    kind: str,
    text: str,
    block: str,
    start: int,
    end: int,
    token: str,
    line_no: int,
    dec: Decisions,
) -> tuple[str, str]:
    """Decide one occurrence: ("agent" | "client" | "flagged", why)."""
    if dec._hit(dec.client, path, line_no):
        return "client", "decided: client"
    if dec._hit(dec.agent, path, line_no):
        return "agent", "decided: agent"
    if _line_match(path, text, AGENT_LINES):
        return "agent", "an agent line (AGENT_LINES)"
    if _line_match(path, text, CLIENT_LINES):
        return "client", "a client line (CLIENT_LINES)"
    for rx, why in _CLIENT_RES:
        for m in rx.finditer(text):
            if m.start() <= start and end <= m.end():
                return "client", why
    for rx, why in _AGENT_RES:
        for m in rx.finditer(text):
            if m.start() <= start and end <= m.end():
                return "agent", why
    for m in NODE_ID.finditer(text):  # a test's id follows its file, which renames its def or keeps it
        if m.start() <= start and end <= m.end() and file_kind(m.group(1)):
            if file_kind(m.group(1)) == "agent":
                return "agent", f"the id of a test in {m.group(1)}, a file about the agents"
            return "client", f"the id of a test in {m.group(1)}, a file about the clients"
    if kind == "client-only":
        return "client", "a file about the clients (FILE_KINDS)"
    if kind == "client":
        if STRONG_AGENT.search(text):
            return "flagged", "a file about the clients, but the line reads as about the agents"
        return "client", "a file about the clients (FILE_KINDS)"
    if kind == "agent":
        if CLIENT_MARKERS.search(text):
            return "flagged", "a file about the agents, but the line reads as about a client"
        if token in NAMES and not _about_agents(text, block):
            return "flagged", "a display name in a file about the agents, but nothing near it is about them"
        if token in NAMES and not _about_agents(text, "") and CLIENT_MARKERS.search(block):
            return "flagged", "a display name in a file about the agents, in a paragraph that names a client"
        return "agent", "a file about the agents (FILE_KINDS)"
    # A file of no kind: the line, then its block.
    if CLIENT_MARKERS.search(text):
        return "flagged", "the line reads as about a client, and no allowed client pattern covers it"
    if STRONG_AGENT.search(text):
        return "agent", "the line is about the agents (STRONG_AGENT)"
    is_id = token not in NAMES
    if is_id and WEAK_AGENT.search(text):
        return "agent", "an id on a line about agents or grants (WEAK_AGENT)"
    if is_id and STRONG_AGENT.search(block) and not CLIENT_MARKERS.search(block):
        return "agent", "an id in a paragraph or code block about the agents (STRONG_AGENT)"
    return "flagged", "no rule decides"


def _rename(token: str, text: str, end: int) -> str:
    new = NEW[token]
    # "the Claude Code agent" would read "the QA agent agent": drop the role name's own "agent".
    if new.endswith(" agent") and re.match(r"\s+agents?\b", text[end:]):
        return new[: -len(" agent")]
    return new


def _compounds(path: str, text: str, line_no: int, res: Result) -> list[tuple[int, int, str]]:
    """Hyphen-joined ids on a line of a file about the agents: (start, end, new id) for each to rename."""
    out = []
    for m in COMPOUND.finditer(text):
        before, ident, after = m.group(1) or "", m.group(2), m.group(3) or ""
        if not before and not after:
            continue  # a plain token, decided by TOKEN
        if before.endswith("edgewise-") and before.count("-") == 1 and not after:
            continue  # the MCP server name edgewise-<agent>, a plain token
        joins = ([before] if before else []) + ([after] if after else [])
        if before == "-" and m.start() > 0 and text[m.start() - 1] == "'":
            joins = ["'"] + ([after] if after else [])  # a string joined in code: '-gemini'
        col = m.start(2)
        if any(CLIENT_JOINS.match(j) for j in joins):
            res.hits.append(
                Hit(path, line_no, col, m.group(0), "client", "a joined client form (CLIENT_JOINS)")
            )
        elif all(AGENT_JOINS.match(j) for j in joins):
            res.hits.append(Hit(path, line_no, col, m.group(0), "agent", "a joined agent form (AGENT_JOINS)"))
            out.append((m.start(2), m.end(2), NEW[ident]))
        else:
            res.hits.append(
                Hit(path, line_no, col, m.group(0), "flagged", "a hyphen-joined id no rule decides")
            )
    return out


LONG = 4000  # a line longer than this (a minified bundle, a JSON export) is read around each name
WINDOW = 200


def _window(text: str, start: int, end: int) -> tuple[str, int, int]:
    """The text a name is decided on: its line, or for a very long line the WINDOW characters around it."""
    if len(text) <= LONG:
        return text, start, end
    a = max(0, start - WINDOW)
    return text[a : end + WINDOW], start - a, end - a


def rewrite_line(
    path: str,
    kind: str,
    text: str,
    block: str,
    line_no: int,
    dec: Decisions,
    res: Result,
    renamed: list[tuple[int, int, str]] | None = None,
    base: list[str] | None = None,
) -> str:
    """The line with every agent occurrence renamed; records every occurrence in ``res``. When nothing but
    names changed on the line, ``renamed`` receives each (start, end, new name), in the old line. When a
    rewrite kept the line's length (a number in a padded column), ``base`` receives the rewritten line, and
    the spans are in it."""
    new = text
    for pat, old, rep in REWRITES:
        if old in new and _glob(path, pat):
            new = new.replace(old, rep)
    if new != text:
        res.hits.append(Hit(path, line_no, 0, "", "rewrite", "a sentence of the vendor rename (REWRITES)"))
    spans = []
    for m in TOKEN.finditer(new):
        t, s0, e0 = _window(new, m.start(), m.end())
        k, why = classify(path, kind, t, block if t is new else t, s0, e0, m.group(1), line_no, dec)
        res.hits.append(Hit(path, line_no, m.start(), m.group(1), k, why))
        if k == "agent":
            spans.append((m.start(), m.end(), _rename(m.group(1), new, m.end())))
    if kind == "agent" and not dec._hit(dec.client, path, line_no):
        spans += _compounds(path, new, line_no, res)
    if not spans:
        return new
    in_place = new == text or (base is not None and len(new) == len(text))
    if renamed is not None and in_place and not any(old in new for old, _ in ROLE_PHRASES):
        renamed.extend(sorted(spans))
        if new != text and base is not None:
            base.append(new)
    for old, rep in ROLE_PHRASES:  # role words sit outside the names: move the spans after them
        at = new.find(old)
        if at < 0:
            continue
        new = new[:at] + rep + new[at + len(old) :]
        d = len(rep) - len(old)
        spans = [(s + d, e + d, r) if s >= at + len(old) else (s, e, r) for s, e, r in spans]
    out, last = [], 0
    for s, e, r in sorted(spans):
        out += [new[last:s], r]
        last = e
    return "".join(out) + new[last:]


# Pasted command output in a Markdown code block is columns padded to the widest value, and rows sorted by
# their leading fields (the CLI sorts by crew and role, agent or region id, and Cypher examples ORDER BY
# them). A new id has another width and sorts elsewhere (contractor < product < qa), so after a rename a
# column is padded again to its new width, and a run of rows that was sorted by the old ids is sorted by the
# new ones. Both work on the old line, where the columns still line up.
FIELD = re.compile(r"\S+")
KEY = re.compile(r"[^\s:,(]+")  # a sort field: "qa:" and "qa (" sort as "qa"


def _fence_bodies(lines: list[str]) -> list[tuple[int, int]]:
    """[start, end) line indexes of the body of each fenced code block."""
    out, i = [], 0
    while i < len(lines):
        if lines[i].lstrip().startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("```"):
                j += 1
            out.append((i + 1, j))
            i = j + 1
        else:
            i += 1
    return out


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _commands(lines: list[str], lo: int, hi: int) -> set[int]:
    """The lines in [lo, hi) that are a command ("$ ..."), with the lines its open quotes run over: input,
    not output, so never part of a column or a sorted run."""
    out, k = set(), lo
    while k < hi:
        if lines[k].startswith("$ "):
            quotes = lines[k].count('"')
            out.add(k)
            while quotes % 2 and k + 1 < hi:
                k += 1
                quotes += lines[k].count('"')
                out.add(k)
        k += 1
    return out


def _cells(line: str, spans: list[tuple[int, int, str]]) -> list[tuple[int, int]]:
    """[start, end) of each cell of a line: a run of non-space characters, joined over a renamed name
    that holds a space."""
    out: list[tuple[int, int]] = []
    for m in FIELD.finditer(line):
        if out and any(a < out[-1][1] and b > m.start() for a, b, _ in spans):
            out[-1] = (out[-1][0], m.end())
        else:
            out.append(m.span())
    return out


def _renamed_part(line: str, spans: list[tuple[int, int, str]], lo: int, hi: int) -> str:
    """line[lo:hi] with the renamed names inside it replaced."""
    out, at = [], lo
    for a, b, rep in sorted(spans):
        if lo <= a and b <= hi:
            out += [line[at:a], rep]
            at = b
    return "".join(out) + line[at:hi]


def _realign(
    old: list[str], new: list[str], renamed: dict[int, list[tuple[int, int, str]]], lo: int, hi: int
) -> None:
    """Pad again each column that a renamed name moves, in lines [lo, hi) of a code block (in place).

    A column starts at n in contiguous lines: a cell starts there after a space, and some line has two
    spaces or more before it. The column a rename moves is the first one right of the name, in a table or
    after a label ("gate (Ratchet, qa's grant):  ALLOW"). Its lines are padded to the longest new text
    before it plus the old gap, and the rest of each line moves with it. A line changed by more than
    names is never part of a column."""
    text = {k: old[k].rstrip("\r\n") for k in range(lo, hi)}
    starts = {k: {a for a, _ in _cells(text[k], renamed.get(k, []))} for k in range(lo, hi)}
    commands = _commands(old, lo, hi)

    def opens(j: int, n: int) -> bool:
        return j not in commands and n in starts[j] and text[j][n - 1] == " "

    columns: dict[tuple[int, int], list[int]] = {}  # (n, first line) -> its lines
    for k in sorted(r for r in renamed if lo <= r < hi):
        for a, _, _ in renamed[k]:
            for n in sorted(x for x in starts[k] if x > a and opens(k, x)):
                rows = [k]
                for step in (-1, 1):
                    j = k + step
                    while lo <= j < hi and (j in renamed or new[j] == old[j]) and opens(j, n):
                        rows.append(j)
                        j += step
                rows.sort()
                if len(rows) >= 2 and any(text[j][n - 2 : n] == "  " for j in rows):
                    columns[(n, rows[0])] = rows
                    break
    anchors: dict[int, list[tuple[int, int]]] = {}  # line -> (old position, new position) of its columns
    for n, first in sorted(columns):
        rows = columns[(n, first)]
        before = {j: (anchors.get(j) or [(0, 0)])[-1] for j in rows}
        ends = {
            j: before[j][1] + len(_renamed_part(text[j], renamed.get(j, []), before[j][0], n).rstrip(" "))
            for j in rows
        }
        gap = min(n - len(text[j][:n].rstrip(" ")) for j in rows)
        for j in rows:
            anchors.setdefault(j, []).append((n, max(ends.values()) + gap))
    for j, marks in anchors.items():
        line, spans, out, at = text[j], renamed.get(j, []), "", 0
        for n, to in marks:
            out = (out + _renamed_part(line, spans, at, n).rstrip(" ")).ljust(to)
            at = n
        new[j] = out + _renamed_part(line, spans, at, len(line)) + old[j][len(line) :]


ITEM = r"['\"]?[\w@:/-]+(?:\.[\w@:/-]+)*['\"]?"
ID_LIST = re.compile(rf"{ITEM}(?:, {ITEM})+")


CYCLE = re.compile(r"[\w@.-]+(?: -> [\w@.-]+)+")


def _rotate_cycles(old: str, new: str, spans: list[tuple[int, int, str]]) -> str:
    """The new line with each reporting loop ("contractor -> product -> contractor") started again at its
    smallest id, as the CLI prints it, when the old loop started at its smallest old id."""
    starts = {a for a, _, _ in spans}
    for m in CYCLE.finditer(old):
        items, at = [], m.start()
        for part in m.group().split(" -> "):
            items.append((at, at + len(part)))
            at += len(part) + 4
        ids = [old[a:b] for a, b in items]
        if len(ids) < 3 or ids[0] != ids[-1] or ids[0] != min(ids) or sum(a in starts for a, _ in items) < 2:
            continue
        was = [_renamed_part(old, spans, a, b) for a, b in items]
        at = was.index(min(was[:-1]))
        now = [*was[at:-1], *was[:at], was[at]]
        if now != was and " -> ".join(was) in new:
            new = new.replace(" -> ".join(was), " -> ".join(now), 1)
    return new


def _sort_lists(old: str, new: str, spans: list[tuple[int, int, str]]) -> str:
    """The new line with each inline list of ids sorted again ("Cannot read it: contractor, qa."), when
    the old list was sorted and two or more of its items are renamed."""
    starts = {a for a, _, _ in spans}
    for m in ID_LIST.finditer(old):
        items, at = [], m.start()
        for part in m.group().split(", "):
            items.append((at, at + len(part)))
            at += len(part) + 2
        inner = [old[a:b].strip("'\"") for a, b in items]
        if sum(a in starts or a + 1 in starts for a, _ in items) < 2 or inner != sorted(inner):
            continue
        was = [_renamed_part(old, spans, a, b) for a, b in items]
        now = sorted(was, key=lambda t: t.strip("'\""))
        if now != was and ", ".join(was) in new:
            new = new.replace(", ".join(was), ", ".join(now), 1)
    return new


def _resort(
    old: list[str], new: list[str], renamed: dict[int, list[tuple[int, int, str]]], lo: int, hi: int
) -> list[tuple[int, int]]:
    """Sort again each run of rows that was sorted by its old ids, in lines [lo, hi) (in place).

    A row is a line with the lines indented under it; rows between blank lines at one level are siblings.
    Their sort key is their leading fields up to the first field that holds a renamed name (the role, in
    "crew role agent ..."). A run is siblings whose old keys never fell (one agent's rows together, as a log
    sorted by agent prints them), with two or more keys renamed. The sort is stable. Returns the
    [start, end) of each run moved."""
    root: list[list] = []  # a row: [line index, child rows]; a blank line is [k, None]
    stack: list[tuple[int, list[list]]] = [(-1, root)]
    for k in range(lo, hi):
        if not old[k].strip():
            stack = [(-1, root)]
            root.append([k, None])
            continue
        d = _indent(old[k])
        while stack[-1][0] >= d:
            stack.pop()
        row: list = [k, []]
        stack[-1][1].append(row)
        stack.append((d, row[1]))

    def lines(row: list) -> list[int]:
        return [row[0]] + [k for child in (row[1] or []) for k in lines(child)]

    def first_renamed(k: int) -> int | None:
        """The index of the first sort field of line k that holds a renamed name."""
        if not renamed.get(k):
            return None
        a = min(s for s, _, _ in renamed[k])
        return sum(1 for m in KEY.finditer(old[k]) if m.start() <= a) - 1

    moved: list[tuple[int, int]] = []
    commands = _commands(old, lo, hi)

    def visit(rows: list[list]) -> None:
        groups: list[list[int]] = [[]]
        for at, row in enumerate(rows):
            if row[1] is None or row[0] in commands:
                groups.append([])
            else:
                groups[-1].append(at)
        for group in groups:
            firsts = [c for c in (first_renamed(rows[at][0]) for at in group) if c is not None]
            if len(firsts) < 2:
                continue
            c = min(firsts) + 1

            def key(lines_: list[str], at: int, c: int = c) -> list[str]:
                return KEY.findall(lines_[rows[at][0]])[:c]

            runs, run = [], [group[0]]
            for at in group[1:]:
                if key(old, run[-1]) <= key(old, at):
                    run.append(at)
                else:
                    runs.append(run)
                    run = [at]
            runs.append(run)
            for run in runs:
                if sum(key(old, at) != key(new, at) for at in run) < 2:
                    continue
                by_new = sorted(run, key=lambda at: key(new, at))
                if by_new != run:
                    ks = [k for at in run for k in lines(rows[at])]
                    moved.append((min(ks), max(ks) + 1))
                    rows[run[0] : run[-1] + 1] = [rows[at] for at in by_new]
        for row in rows:
            if row[1]:
                visit(row[1])

    visit(root)
    if moved:
        was = list(new)
        for at, k in enumerate(k for row in root for k in lines(row)):
            new[lo + at] = was[k]
    return sorted(moved)


# A list of ids in a Python file whose order is a sort's: it was sorted by the old ids and is sorted again
# by the new ones. Either the line sorts it itself (sorted(...) == [...]), or it is in SORTED_LISTS: a line
# that checks rows a query returns ORDER BY the role. Any other list keeps its order (a crew's config order).
SORTED_CMP = re.compile(r"\bsorted\(.*\)\s*==\s*[\[(]|[\])]\s*==\s*sorted\(")
SORTED_LISTS: tuple[tuple[str, str], ...] = (
    ("tests/test_crew.py", r'assert \[r\["role"\] for r in rows\] == '),
    ("tests/test_crew.py", r'assert by\["chatgpt"\]\["team"\] == '),
    ("tests/test_crew_autogen.py", r'assert \[r\["(?:role|agent)"\] for r in rows\] == '),
    ("tests/test_crew_autogen.py", r"assert \[r\.key for r in explicit\.roles\] == "),  # read_crew sorts
    ("tests/test_crew_budgets.py", r'assert mini\["roles"\] == '),  # a pool's roles, sorted
)
# A list that spans lines, one item a line: "sorted(...) == [", then its items, sorted again as a whole.
LIST_OPEN = re.compile(r"\bsorted\(.*\)\s*==\s*\[\s*$")
LIST_ITEM = re.compile(r"""^\s*(["'])([^"']*)\1,\s*$""")


def _sorted_list_line(path: str, old: str) -> bool:
    return bool(SORTED_CMP.search(old)) or any(
        _glob(path, pat) and re.search(rx, old) for pat, rx in SORTED_LISTS
    )


def fix_tables(
    path: str, old: list[str], new: list[str], renamed: dict[int, list[tuple[int, int, str]]], res: Result
) -> list[str]:
    """Pad and sort again the pasted command output that a rename touched, in a Markdown file, and sort
    again the lists of ids a Python test checks a sort's result against."""
    if path.endswith(".py") and renamed:
        new = list(new)
        for k in sorted(renamed):
            if _sorted_list_line(path, old[k]):
                was, new[k] = new[k], _sort_lists(old[k], new[k], renamed[k])
                if new[k] != was:
                    why = f"line {k + 1}: a list a sort returns, sorted by the new ids"
                    res.hits.append(Hit(path, k + 1, 0, "", "reorder", why))
        for k, line in enumerate(old):
            if not LIST_OPEN.search(line):
                continue
            end = k + 1
            while end < len(old) and LIST_ITEM.match(old[end]) and LIST_ITEM.match(new[end]):
                end += 1
            items = range(k + 1, end)
            olds = [LIST_ITEM.match(old[j])[2] for j in items]
            if not any(j in renamed for j in items) or olds != sorted(olds):
                continue
            now = sorted((new[j] for j in items), key=lambda t: LIST_ITEM.match(t)[2])
            if now != new[k + 1 : end]:
                new[k + 1 : end] = now
                why = f"lines {k + 2}-{end}: a list a sort returns, sorted by the new ids"
                res.hits.append(Hit(path, k + 2, 0, "", "reorder", why))
        return new
    if not path.endswith(".md") or not renamed:
        return new
    new = list(new)
    for lo, hi in _fence_bodies(old):
        if not any(lo <= k < hi for k in renamed):
            continue
        _realign(old, new, renamed, lo, hi)
        for k in range(lo, hi):
            if k in renamed:
                was, new[k] = (
                    new[k],
                    _rotate_cycles(old[k], _sort_lists(old[k], new[k], renamed[k]), renamed[k]),
                )
                if new[k] != was:
                    res.hits.append(
                        Hit(
                            path,
                            k + 1,
                            0,
                            "",
                            "reorder",
                            f"line {k + 1}: a list or loop ordered by the new ids",
                        )
                    )
        for start, end in _resort(old, new, renamed, lo, hi):
            res.hits.append(
                Hit(path, start + 1, 0, "", "reorder", f"lines {start + 1}-{end} sorted by the new ids")
            )
    return new


# ------------------------------------------------------------------------------------------------ fit

_FSTART = getattr(tokenize, "FSTRING_START", -1)  # Python 3.12 and later split an f-string into tokens
_FEND = getattr(tokenize, "FSTRING_END", -1)
_SKIP = (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER)
# A comment that speaks to a tool about its own line, and so must stay on it.
PRAGMA = re.compile(r"#\s*(?:noqa|type:|pragma|fmt:|pyright:|mypy:|nosec)")
# A docstring or comment line that starts an item of its own, which a wrap must not join to the one above.
ITEM = re.compile(r"(?:[-*+] |\d+[.)] |>>> |\.\. |[A-Za-z_]\w*:\s*$)")
_QUOTE = re.compile(r"""([A-Za-z]{0,2})(["'])""")


def line_length(root: Path) -> int:
    """The line length ruff holds the tree to: pyproject.toml's [tool.ruff] line-length, else ruff's 88."""
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return 88
    return int(data.get("tool", {}).get("ruff", {}).get("line-length", 88))


def _ruff_cmd() -> list[str]:
    """How to start this Python's ruff. ``python -m ruff`` (ruff/__main__.py) finds its binary with
    ``find_ruff_bin`` and runs it; calling the same binary here saves starting a second Python for each
    call. When this ruff has no ``find_ruff_bin`` or no binary, ``python -m ruff``, which then says what is
    wrong."""
    try:
        from ruff.__main__ import find_ruff_bin

        return [find_ruff_bin()]
    except (ImportError, OSError):
        return [sys.executable, "-m", "ruff"]


def _ruff(root: Path, rel: str, args: list[str], text: str) -> str | None:
    """Ruff's output for ``text`` read as the file ``rel`` of ``root``, so the tree's settings and per-file
    ignores apply. None when ruff is not installed or cannot read the text."""
    cmd = [*_ruff_cmd(), *args, "--force-exclude", "--stdin-filename", rel, "-"]
    try:
        p = subprocess.run(  # noqa: S603 - ruff, from this interpreter, on the text given
            cmd, cwd=root, input=text, capture_output=True, text=True, check=False, encoding="utf-8"
        )
    except OSError:
        return None
    return p.stdout if p.returncode in (0, 1) and "No module named ruff" not in p.stderr else None


def _lint(root: Path, rel: str, text: str) -> list[tuple[str, int, bool, str]] | None:
    """Every lint problem ruff finds: (rule, line, ruff can fix it, message)."""
    out = _ruff(root, rel, ["check", "--output-format", "json", "--no-fix"], text)
    if out is None:
        return None
    return [
        (f["code"] or "", f["location"]["row"], f.get("fix") is not None, f["message"])
        for f in json.loads(out or "[]")
    ]


@dataclass
class _PyLine:
    depth: int = -1  # brackets open before the line's first token
    units: list[tuple[str, int, int, str]] = field(default_factory=list)  # (kind, start, end, text)
    string: tuple[int, int, bool] | None = None  # a string over several lines: (first, last, a docstring)


def _py_lines(text: str) -> dict[int, _PyLine] | None:
    """Each line's tokens, as units: a whole string (an f-string with its fields is one), a comment, an
    operator or anything else. None when the text does not tokenize."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):
        return None
    info: dict[int, _PyLine] = {}
    depth, prev, i = 0, -1, 0
    while i < len(toks):
        t = toks[i]
        if t.type in _SKIP:
            prev = t.type if t.type != tokenize.NL else prev
            i += 1
            continue
        line = info.setdefault(t.start[0], _PyLine())
        if line.depth < 0:
            line.depth = depth
        end, kind = t.end, "other"
        if t.type == _FSTART:
            j, nest = i, 0
            while j < len(toks):
                nest += (toks[j].type == _FSTART) - (toks[j].type == _FEND)
                if nest == 0:
                    break
                j += 1
            end, kind, i = toks[j].end, "str", j
        elif t.type == tokenize.STRING:
            kind = "str"
        elif t.type == tokenize.COMMENT:
            kind = "comment"
        elif t.type == tokenize.OP:
            kind = "op"
            depth += (t.string in "([{") - (t.string in ")]}")
        if kind == "str" and end[0] > t.start[0]:
            after = toks[i + 1].type if i + 1 < len(toks) else tokenize.ENDMARKER
            doc = prev in (-1, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT) and after in (
                tokenize.NEWLINE,
                tokenize.ENDMARKER,
            )
            for row in range(t.start[0], end[0] + 1):
                info.setdefault(row, _PyLine()).string = (t.start[0], end[0], doc)
            kind = "multiline"
        line.units.append((kind, t.start[1], end[1] if end[0] == t.start[0] else -1, t.string))
        if t.type != tokenize.COMMENT:  # a comment between a def and its docstring does not end it
            prev = t.type
        i += 1
    return info


def _wrap(text: str, indent: str, limit: int) -> list[str] | None:
    """``text`` wrapped at spaces into lines of at most ``limit``, each starting with ``indent``."""
    out = textwrap.wrap(
        text,
        width=limit,
        initial_indent=indent,
        subsequent_indent=indent,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return out if out and all(len(x) <= limit for x in out) else None


def _has_field(body: str) -> bool:
    """An f-string body has a replacement field: a brace that is not doubled."""
    return bool(re.search(r"(?<!\{)\{(?!\{)|(?<!\})\}(?!\})", body.replace("{{", "").replace("}}", "")))


def _split_at(body: str, room: int, fstring: bool, raw: bool = False) -> int | None:
    """Where to cut a string's body so its first part fits in ``room``: right after a space, never inside
    an f-string's field or an escape (``\\N{NO-BREAK SPACE}``), and after a colon, comma or full stop
    when that still fills half the room."""
    best, clause, depth, i = None, None, 0, 0
    while i < len(body) and i < room:
        c = body[i]
        if c == "\\" and not raw:
            named = body[i + 1 : i + 3] == "N{" and body.find("}", i) > 0
            i = body.find("}", i) + 1 if named else i + 2
            continue
        if fstring and c in "{}" and body[i + 1 : i + 2] == c and depth == 0:
            i += 2
            continue
        if fstring and c == "{":
            depth += 1
        elif fstring and c == "}":
            depth -= 1
        elif c == " " and depth == 0 and 0 < i + 1 < len(body):
            best = i + 1
            if body[i - 1 : i] in (":", ",", ";", "."):
                clause = i + 1
        i += 1
    return clause if clause is not None and clause >= room // 2 else best


def _split_string(indent: str, literal: str, tail: str, limit: int) -> list[str] | None:
    """A one-line string literal, cut into adjacent literals that each fit, one per line."""
    m = _QUOTE.match(literal)
    if not m or literal[m.end() : m.end() + 2] == m[2] * 2 or not literal.endswith(m[2]):
        return None
    prefix, q = m[1], m[2]
    body, fstring, parts = literal[m.end() : -1], "f" in prefix.lower(), []
    while len(indent) + len(prefix) + len(body) + 2 + len(tail.rstrip("\r\n")) > limit:
        cut = _split_at(body, limit - len(indent) - len(prefix) - 2, fstring, "r" in prefix.lower())
        if cut is None:
            return None
        parts.append(body[:cut])
        body = body[cut:]
    parts.append(body)
    out = []
    for part in parts:
        pfx = prefix
        if fstring and not _has_field(part):
            pfx = prefix.replace("f", "").replace("F", "")
            part = part.replace("{{", "{").replace("}}", "}")
        out.append(f"{indent}{pfx}{q}{part}{q}")
    out[-1] += tail.rstrip("\r\n")
    return out


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _paragraph(lines: list[str], n: int, last: int, comment: bool) -> int:
    """The last line of the paragraph that line n starts: same indent, not blank, no new item."""
    indent, k = _indent_of(lines[n - 1]), n
    while k < last:
        nxt = lines[k]
        body = nxt.strip()
        if comment:
            if not body.startswith("# ") or PRAGMA.search(body) or ITEM.match(body[2:]):
                break
        elif not body or ITEM.match(body) or body.strip("\"'rRbBuU") == "":
            break
        if _indent_of(nxt) != indent:
            break
        k += 1
        if not comment and k == last:
            break
    return k


def fit_lines(text: str, old_lines: set[str], limit: int) -> tuple[str, int]:
    """Fit by hand the lines the rename made longer than ``limit`` that ruff's formatter cannot: move an end
    comment above its line, split a string literal, wrap a docstring or comment paragraph. Returns the text
    and the number of lines it changed. Lines in ``old_lines`` (the text before the rename) are not
    touched."""
    nl = "\r\n" if "\r\n" in text else "\n"
    fixed = 0
    for _ in range(200):  # each pass fits one line; a file never needs this many
        lines = text.splitlines()
        info = _py_lines(text)
        if info is None:
            break
        for n, line in enumerate(lines, 1):
            if len(line) <= limit or line in old_lines:
                continue
            new = _fit_one(lines, n, info.get(n, _PyLine()), limit)
            if new is not None:
                lo, hi, repl = new
                lines[lo - 1 : hi] = repl
                text = nl.join(lines) + (nl if text.endswith(("\n", "\r")) else "")
                fixed += 1
                break
        else:
            break
    return text, fixed


def _lone_string(line: str) -> tuple[str, str, str, str, str] | None:
    """(indent, prefix, quote, body, rest) of a line that holds one single-line string literal and then only
    commas and closing brackets; None for any other line."""
    m = re.match(r"""(\s*)([A-Za-z]{0,2})(["'])""", line)
    if not m or line[m.end() : m.end() + 2] == m[3] * 2:
        return None
    i, q = m.end(), m[3]
    while i < len(line) and line[i] != q:
        i += 2 if line[i] == "\\" else 1  # a backslash never ends a string, raw or not
    if i >= len(line) or line[i + 1 :].strip(" ,)]}"):
        return None
    return m[1], m[2], q, line[m.end() : i], line[i + 1 :]


def _join_strings(end: str, nxt: str, limit: int) -> str | None:
    """The cut-off end of a string (a line of its own) joined to the string on the next line that it is
    concatenated with, when both are the same kind of literal and the join fits in ``limit``."""
    a, b = _lone_string(end), _lone_string(nxt)
    if a is None or b is None or a[4].strip() or a[:3] != b[:3]:
        return None
    joined = f"{a[0]}{a[1]}{a[2]}{a[3]}{b[3]}{a[2]}{b[4]}"
    return joined if len(joined) <= limit else None


def _fit_one(lines: list[str], n: int, ln: _PyLine, limit: int) -> tuple[int, int, list[str]] | None:
    """One fix for line n: (first line, last line, the lines that replace them), or None."""
    line, units = lines[n - 1], ln.units
    indent = _indent_of(line)
    if ln.string is not None:
        first, last, doc = ln.string
        starts_here = units and units[0][0] == "multiline" and units[0][1] == len(indent)
        if not doc or (n == first and not starts_here):
            return None
        k = _paragraph(lines, n, last, comment=False)
        wrapped = _wrap(" ".join(x.strip() for x in lines[n - 1 : k]), indent, limit)
        return (n, k, wrapped) if wrapped else None
    if len(units) == 1 and units[0][0] == "comment":
        if PRAGMA.search(line):
            return None
        k = _paragraph(lines, n, len(lines), comment=True)
        words = " ".join(x.strip()[1:].strip() for x in lines[n - 1 : k])
        wrapped = _wrap(words, indent + "# ", limit)
        return (n, k, wrapped) if wrapped else None
    if len(units) > 1 and units[-1][0] == "comment":
        comment = units[-1][3]
        if PRAGMA.search(comment):
            return None
        above: list[str] | None = [indent + comment]
        if len(indent + comment) > limit:
            above = _wrap(comment[1:].strip(), indent + "# ", limit)
        return (n, n, [*above, line[: units[-1][1]].rstrip()]) if above else None
    alone = units and units[0][0] == "str" and units[0][2] >= 0 and line[: units[0][1]].strip() == ""
    if alone and ln.depth > 0 and all(u[0] == "op" and u[3] in ",)]}" for u in units[1:]):
        tail = line[units[0][2] :]
        parts = _split_string(indent, line[units[0][1] : units[0][2]], tail, limit)
        if not parts or len(parts) < 2:
            return None
        if not tail.strip() and n < len(lines):  # the string goes on in the next line's: join the end to it
            joined = _join_strings(parts[-1], lines[n], limit)
            if joined is not None:
                return n, n + 1, [*parts[:-1], joined]
        return n, n, parts
    if (
        ln.depth == 0
        and len(units) == 3
        and units[0][0] == "other"
        and units[1][3] == "="
        and units[2][0] == "str"
        and units[2][2] == len(line)
    ):
        inner = _split_string(indent + "    ", line[units[2][1] :], "", limit)
        return (n, n, [line[: units[2][1]] + "(", *inner, indent + ")"]) if inner else None
    return None


def ruff_version(root: Path) -> str | None:
    try:
        p = subprocess.run(  # noqa: S603 - ruff, from this interpreter
            [*_ruff_cmd(), "--version"], cwd=root, capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def _ruff_includes(root: Path, rel: str) -> bool:
    """Whether ruff checks the file ``rel`` under the tree's settings (``extend-exclude`` leaves some out)."""
    cmd = [*_ruff_cmd(), "check", "--show-files", "--force-exclude", rel]
    try:
        p = subprocess.run(  # noqa: S603 - ruff, from this interpreter, on a file of the tree
            cmd, cwd=root, capture_output=True, text=True, check=False, encoding="utf-8"
        )
    except OSError:
        return False
    return p.returncode == 0 and bool(p.stdout.strip())


def fit_python(root: Path, rel: str, old: str, new: str) -> tuple[str, list[Hit]]:
    """``new`` (the renamed ``old``) fitted to the tree's ruff settings, and the lint problems the rename
    makes that are left. Ruff must be installed (see ruff_version)."""
    if not _ruff_includes(root, rel):
        return new, []
    limit = line_length(root)
    keep, was, now = set(old.splitlines()), old.splitlines(), new.splitlines()
    if len(was) == len(now):  # a line that was too long before the rename is not the rename's to fit
        keep |= {b for a, b in zip(was, now, strict=True) if len(a) > limit}
    text, _ = fit_lines(new, keep, limit)
    formatted = _ruff(root, rel, ["format"], old) == old
    if formatted:
        text = _ruff(root, rel, ["format"], text) or text
    before, after = _lint(root, rel, old) or [], _lint(root, rel, text) or []
    had = Counter(code for code, _, _, _ in before)
    new_rules = sorted({c for c, _, fix, _ in after if fix} - set(had))
    if new_rules:
        fixed = _ruff(root, rel, ["check", "--fix-only", "--select", ",".join(new_rules)], text)
        if fixed:
            text = fixed
            if formatted:
                text = _ruff(root, rel, ["format"], text) or text
            after = _lint(root, rel, text) or []
    old_lines = old.splitlines()
    seen = {(code, old_lines[row - 1].strip()) for code, row, _, _ in before if 0 < row <= len(old_lines)}
    now = Counter(code for code, _, _, _ in after)
    lines, left = text.splitlines(), []
    for code, row, _, msg in after:
        where = lines[row - 1].strip() if 0 < row <= len(lines) else ""
        if now[code] > had[code] and (code, where) not in seen:
            left.append(Hit(rel, row, 0, code, "lint", msg))
    return text, left


def files(root: Path) -> list[str]:
    """Every tracked and untracked (not ignored) file, as paths relative to ``root``, sorted."""
    try:
        git = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
        out = subprocess.run(  # noqa: S603 - a fixed git command on the tree to rename
            git,
            capture_output=True,
            check=True,
        ).stdout.decode()
        names = sorted({n for n in out.split("\0") if n})
    except (OSError, subprocess.CalledProcessError):
        names = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    return [n for n in names if (root / n).is_file()]


def agent_scope_text(client_text: str, agent: Agent) -> str:
    """An agent's scope file: its client scope with the id, and the comment naming the file, renamed."""
    out = []
    for line in client_text.splitlines(keepends=True):
        if re.match(r'\s*id\s*=\s*"', line):
            line = line.replace(f'"{agent.old_id}"', f'"{agent.new_id}"')
        elif line.startswith(f"# scopes/v2/{agent.old_id}.toml"):
            line = line.replace(f"scopes/v2/{agent.old_id}.toml", f"scopes/v2/{agent.new_id}.toml", 1)
        out.append(line)
    return "".join(out)


def run(root: Path, dec: Decisions, apply: bool) -> Result:
    res = Result()
    ruff: str | None = None  # ruff's version once asked, "" when it is not installed
    for rel in files(root):
        if rel.endswith(BINARY):
            continue
        p = root / rel
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:8192]:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not (LOOSE.search(text) or PERSONAL.search(text) or any(o in text for _, o, _ in REWRITES)):
            continue
        if rel in NOTE_PATHS and text.startswith(NOTE_OLD_TITLE):
            res.hits.append(Hit(rel, 1, 0, "", "rewrite", "the vendor rename's note, replaced by NOTE_TEXT"))
            res.notes.append(rel)
            res.changed[rel] = (text, NOTE_TEXT)
            if apply:
                p.write_text(NOTE_TEXT, encoding="utf-8", newline="")
            continue
        if any(_glob(rel, pat) for pat in PROTECTED):
            for i, line in enumerate(text.splitlines(), 1):
                for m in TOKEN.finditer(line):
                    res.hits.append(Hit(rel, i, m.start(), m.group(1), "protected", "a protected file"))
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for m in PERSONAL.finditer(line):
                if dec._hit(dec.client, rel, i) or dec._hit(dec.agent, rel, i):
                    res.hits.append(Hit(rel, i, m.start(), m.group(), "client", "a person's decision"))
                else:
                    why = "a personal name the demo agents had before; no public surface may carry one"
                    res.hits.append(Hit(rel, i, m.start(), m.group(), "flagged", why))
        if rel in NOTE_PATHS and text != NOTE_TEXT and LOOSE.search(text):
            for i, line in enumerate(text.splitlines(), 1):
                for m in TOKEN.finditer(line):
                    why = "notes-names.md is neither the vendor rename's note nor NOTE_TEXT: read it"
                    res.hits.append(Hit(rel, i, m.start(), m.group(1), "flagged", why))
            continue
        kind = file_kind(rel)
        lines = text.splitlines(keepends=True)
        ctx = blocks(lines)
        out, renamed, ref = [], {}, list(lines)  # ref: the old lines, with the rewrites that kept columns
        for i, line in enumerate(lines, 1):
            spans: list[tuple[int, int, str]] = []
            base: list[str] = []
            out.append(rewrite_line(rel, kind, line, ctx[i - 1], i, dec, res, spans, base))
            if spans:
                renamed[i - 1] = spans
            if base:
                ref[i - 1] = base[0]
        out = fix_tables(rel, ref, out, renamed, res)
        for i, (line, new) in enumerate(zip(lines, out, strict=True), 1):
            if new != line:
                res.edits.append((rel, i, line.rstrip("\r\n"), new.rstrip("\r\n")))
        new_text = "".join(out)
        if new_text != text and rel.endswith(".py"):
            if ruff is None:
                ruff = ruff_version(root) or ""
                if not ruff:
                    why = "ruff is not installed for this Python: renamed Python files were not fitted"
                    res.hits.append(Hit(rel, 0, 0, "ruff", "lint", why))
            if ruff:
                fitted, left = fit_python(root, rel, text, new_text)
                res.hits.extend(left)
                if fitted != new_text:
                    res.fitted[rel] = (new_text, fitted)
                    new_text = fitted
        if new_text != text:
            res.changed[rel] = (text, new_text)
            if apply:
                p.write_text(new_text, encoding="utf-8", newline="")
    # The agents' own scope files, made from the client scopes when missing.
    for a in AGENTS:
        src = root / "scopes" / "v2" / f"{a.old_id}.toml"
        dst_rel = f"scopes/v2/{a.new_id}.toml"
        if src.is_file() and not (root / dst_rel).exists():
            res.created.append(dst_rel)
            if apply:
                (root / dst_rel).write_text(
                    agent_scope_text(src.read_bytes().decode("utf-8"), a), encoding="utf-8", newline=""
                )
    return res


def report(res: Result, out: TextIO | None = None, list_kept: bool = False) -> None:
    out = out or sys.stdout
    for path, line, old, new in res.edits:
        print(f"{path}:{line}\n  - {old.strip()}\n  + {new.strip()}", file=out)
    for rel in res.notes:
        was, now = res.changed[rel]
        print(f"replace {rel}: the vendor rename's note with NOTE_TEXT, the role names note", file=out)
        for line in difflib.unified_diff(was.splitlines(), now.splitlines(), lineterm="", n=0):
            if not line.startswith(("---", "+++", "@@")):
                print(f"  {line[0]} {line[1:]}", file=out)
    for rel in res.created:
        print(f"create {rel}", file=out)
    for h in res.hits:
        if h.kind == "reorder":
            print(f"sort {h.path}:{h.why}", file=out)
    for rel, (was, now) in res.fitted.items():
        print(f"fit {rel}: the renamed lines fitted to the tree's ruff settings", file=out)
        for line in difflib.unified_diff(was.splitlines(), now.splitlines(), lineterm="", n=0):
            if line.startswith("@@"):
                print(f"  {line}", file=out)
            elif not line.startswith(("---", "+++")):
                print(f"  {line[0]} {line[1:]}", file=out)
    for h in res.hits:
        if h.kind == "lint":
            print(f"LINT {h.path}:{h.line}: {h.token} {h.why}", file=out)
    for h in res.hits:
        if h.kind == "flagged":
            print(f"FLAG {h.path}:{h.line}:{h.col + 1} {h.token!r}: {h.why}", file=out)
    if list_kept:
        for h in res.hits:
            if h.kind in ("client", "protected"):
                print(f"keep {h.path}:{h.line}:{h.col + 1} {h.token!r}: {h.why}", file=out)
    print(
        f"\n{res.count('agent')} agent occurrences renamed and {res.count('rewrite')} lines rewritten, "
        f"{len(res.edits)} lines in {len(res.changed)} files; {len(res.created)} new scope files; "
        f"{res.count('client')} client mentions kept; {res.count('protected')} in protected files; "
        f"{len(res.fitted)} Python files fitted for ruff; {res.count('lint')} lint problems left; "
        f"{res.count('flagged')} flagged.",
        file=out,
    )


def main(argv: list[str] | None = None) -> int:
    doc = __doc__ or ""
    ap = argparse.ArgumentParser(
        description=doc.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n\n".join(doc.split("\n\n")[1:]),
    )
    ap.add_argument(
        "--root",
        type=Path,
        help="the tree to rename (default: the repository this script is in, as scripts/rename_agents.py)",
    )
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument(
        "--check", action="store_true", help="exit 1 if an agent occurrence, a flag or a lint problem is left"
    )
    ap.add_argument(
        "--agent",
        action="append",
        default=[],
        metavar="PATH[:LINE]",
        help="decide every occurrence in this file (glob) or on this line: an agent name",
    )
    ap.add_argument(
        "--client",
        action="append",
        default=[],
        metavar="PATH[:LINE]",
        help="decide every occurrence in this file (glob) or on this line: a client mention",
    )
    ap.add_argument(
        "--decisions",
        type=Path,
        metavar="FILE",
        help="read decisions from FILE: lines 'agent PATH[:LINE]' or 'client PATH[:LINE]'",
    )
    ap.add_argument("--list-kept", action="store_true", help="also print every mention kept, with why")
    args = ap.parse_args(argv)
    if args.apply and args.check:
        ap.error("--apply and --check are separate runs")
    dec = Decisions(agent=list(args.agent), client=list(args.client))
    if args.decisions:
        dec.read(args.decisions)
    root = args.root
    if root is None:  # a copy outside a repository would otherwise walk, and with --apply rewrite, its parent
        root = Path(__file__).resolve().parents[1]
        if not ((root / ".git").exists() and (root / "pyproject.toml").is_file()):
            ap.error(f"{root} is not a repository (no .git and pyproject.toml): give the tree with --root")
    res = run(root.resolve(), dec, apply=args.apply)
    report(res, list_kept=args.list_kept)
    if args.check:
        left = sum(res.count(k) for k in ("agent", "rewrite", "flagged", "lint")) + len(res.created)
        print("check: ok, nothing left to rename" if not left else f"check: {left} left")
        return 0 if not left else 1
    return 0 if not (res.count("flagged") or res.count("lint")) else 1


if __name__ == "__main__":
    sys.exit(main())
