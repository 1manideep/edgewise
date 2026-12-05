"""The ratchet, measured on recorded walks: how far a grant narrows, and what the narrowing costs.

``edgewise ratchet-measure`` reads an agent's recorded tool calls (the bench's arm E conversations,
``runs/r<n>/E/<question id>.jsonl``, arm P's, or any files of that shape) and replays them through the MCP
tools themselves, in process. No model is called: the calls are the recorded ones, in their order.

The replay serves what the agent was served. Which tools that was, the calls say: a conversation of
``brief`` and ``answer`` only was served the brief profile, one that calls ``find``, ``walk``, ``path``
or ``why`` the full profile (with ``brief`` too, if it calls it), and the grant allows ``brief`` when
any call is one. A call recorded as made before the model's turn (arm P's, ``"pre": true``) is replayed
as it was made: ``prebrief.brief_once``, a question of its own, not a tool call.

1. Replay every question under the grant the agent walked with, in a scratch copy of the store and a
   scratch home. Each result is checked against the text the agent read when it ran.
2. Mirror the receipts into a ledger and let the ratchet learn a narrower grant from them.
3. Replay the questions again under the narrower grant, and compare what came back, call by call.

It does this twice: learning from every question and replaying them all (for find, walk and path the
narrower grant should change nothing; a brief may still change, because what it picks as an anchor and
which chain it looks for depend on the region's shape, such as which items are hubs, and no receipt
records that), then learning from every other question and replaying the rest (the cost of least
privilege on questions the ratchet never saw). Files that ask the same question (their receipts carry
one question hash) stay on one side, so the replayed half holds no question the ratchet learned from.
Nothing outside the scratch folder is written.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import tempfile
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, Implementation, TextContent

from . import ledger, prebrief, ratchet, region
from ._version import __version__
from .grants import Grant, Home, grant_for_store, narrow_grant
from .mcp_server import Worker, build_server
from .ratchet import Call, NarrowingError, Proposal
from .render import lines, path_lines
from .results import (
    AnswerResult,
    AnyResult,
    BriefResult,
    FindResult,
    PathResult,
    Result,
    WalkResult,
    WhyResult,
)
from .scope import Scope, compile_scope, link_pairs
from .store import Store
from .walker import Edgewise

AGENT = "measured"
SESSION = re.compile(r"\bsession ([0-9a-f]{8})\b")
IDS = re.compile(r"\b([Ss]ession|[Aa]nswer) [0-9a-f]{8,16}\b")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
FULL_ONLY = frozenset({"find", "walk", "path", "why"})  # published by the full profile alone
TOOLS = FULL_ONLY | {"answer", "brief"}  # what a read grant's server can publish


class MeasureError(RuntimeError):
    """The recorded walks cannot be measured. The message says why."""


# Recorded walks ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Recorded:
    """One tool call as the agent made it, and the text it read back."""

    name: str
    input: Mapping[str, Any]
    result: str
    is_error: bool
    pre: bool = False  # made before the model's turn (arm P's brief), not called by the model


def read_conversation(path: Path) -> list[Recorded]:
    """The tool calls of one recorded conversation, in order. Other events (model turns, the final
    answer) are skipped: the measurement replays the calls, not the model."""
    out: list[Recorded] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as e:
            raise MeasureError(f"{path}, line {n}, is not JSON: {e.msg}.") from e
        if not isinstance(event, dict) or event.get("event") != "tool":
            continue
        name, args = event.get("name"), event.get("input")
        if not isinstance(name, str) or not isinstance(args, dict):
            raise MeasureError(f"{path}, line {n}: a tool event needs a name and an input.")
        result, is_error, pre = (
            str(event.get("result", "")),
            bool(event.get("is_error")),
            bool(event.get("pre")),
        )
        if pre and name != "brief":
            raise MeasureError(f"{path}, line {n}: only a brief is made before the model's turn, not {name}.")
        out.append(Recorded(name, args, result, is_error, pre))
    return out


def find_conversations(paths: Iterable[Path], arm: str = "E") -> dict[str, list[Recorded]]:
    """Every recorded conversation under ``paths``, by question id: a ``<question id>.jsonl`` file, or a
    folder searched for ``<arm>/<question id>.jsonl``. A question recorded in more than one run is
    taken from the first, so each question is replayed once."""
    files: list[Path] = []
    for p in paths:
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files += sorted(p.rglob(f"{arm}/*.jsonl"))
        else:
            raise MeasureError(f"There is no file or folder at {p}.")
    found: dict[str, list[Recorded]] = {}
    for f in files:
        found.setdefault(f.stem, read_conversation(f))
    if not found:
        raise MeasureError(f"No recorded conversations of arm {arm} were found under {_join(paths)}.")
    return dict(sorted(found.items()))


def read_needs(questions: Path) -> dict[str, tuple[str, ...]]:
    """The nodes a right answer needs, by question id, from a question file of the bench."""
    data = tomllib.loads(questions.read_text(encoding="utf-8"))
    return {str(q["id"]): tuple(str(n) for n in q.get("needs", [])) for q in data.get("question", [])}


# What the agent was served ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Served:
    """The tools a recorded agent was served: the MCP server's profile, and whether its grant allowed
    ``brief`` (the brief profile always does; the full profile only when ``brief`` is added to it)."""

    profile: str = "full"
    brief: bool = False


def served(conversations: Mapping[str, Sequence[Recorded]]) -> Served:
    """What the recorded calls were served, from the tools they name. A tool no read grant can serve
    (another arm's ``search``, say) is refused here, with its name, rather than replayed as an error."""
    called = {r.name for calls in conversations.values() for r in calls if not r.pre}
    briefed = any(r.name == "brief" for calls in conversations.values() for r in calls)
    unknown = sorted({r.name for calls in conversations.values() for r in calls} - TOOLS)
    if unknown:
        raise MeasureError(
            f"The recorded calls use {_join(unknown)}, which the Edgewise tools do not include: "
            "are these another arm's conversations?"
        )
    if briefed and not called & FULL_ONLY:
        return Served("brief", True)
    return Served("full", briefed)


def shown(result: AnyResult) -> tuple[str, ...]:
    """The ids of the nodes a result puts in front of the agent, in the order it reads them. An answer
    shows none (it names ids shown before); ``why`` shows the cited nodes and the links between them."""
    if isinstance(result, FindResult):
        return (*(n.id for n in result.nodes), *(e.node.id for e in result.neighbors))
    if isinstance(result, WalkResult):
        return tuple(e.node.id for e in result.edges)
    if isinstance(result, PathResult):
        return tuple(n.id for n in result.path.nodes) if result.path is not None else ()
    if isinstance(result, BriefResult):
        return tuple(n.id for n in result.nodes)
    if isinstance(result, WhyResult):
        return tuple(n.id for n in result.path.nodes)
    return ()


# Replaying ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Replayed:
    """One call replayed: the text read, whether it was refused, and what came back, without the ids
    that change from run to run and without the header (which names the grant's region). For an answer,
    what came back is the nodes it cites and the walked links that join them; for a brief, the nodes it
    names and the links between them. ``shown`` is the ids of the nodes it put in front of the agent."""

    tool: str
    text: str
    is_error: bool
    items: tuple[str, ...]
    shown: tuple[str, ...] = ()


def normalize(text: str) -> str:
    """The text with session and answer ids replaced, which differ on every run."""
    return IDS.sub(lambda m: f"{m.group(1)} #", text)


class Replayer:
    """One question's calls through the MCP server, in process, on its own walker, so each question
    starts fresh, as it did in the bench. A session the recorded results named is mapped to the one the
    replay opened, so a call that names its session carries on the same question. ``opened`` is every
    session a result came back in: the walks whose receipts the ratchet learns from."""

    def __init__(self, store: Path, grant: Grant, home: Home, tools: Served | None = None) -> None:
        tools = tools or Served()
        self._last: AnyResult | None = None
        self._worker = Worker(lambda: Edgewise.open(store, grant=grant, home=home), on_result=self._keep)
        self._server = build_server(
            self._resolve, tools.profile, brief=tools.brief and tools.profile == "full"
        )
        self._client = Implementation(name="edgewise-ratchet-measure", version=__version__)
        self.sessions: dict[str, str] = {}
        self.opened: set[str] = set()

    async def _resolve(self, ctx: Any) -> Worker:
        return self._worker

    def _keep(self, result: AnyResult) -> None:
        self._last = result

    def close(self) -> None:
        self._worker.close()

    def call(self, recorded: Recorded) -> Replayed:
        self._last = None
        if recorded.pre:
            text, is_error = self._pre(recorded)
        else:
            args = dict(recorded.input)
            if isinstance(args.get("session"), str):
                args["session"] = self.sessions.get(args["session"], args["session"])
            result = asyncio.run(self._call(recorded.name, args))
            text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
            is_error = bool(result.is_error)
        before, now = SESSION.search(recorded.result), SESSION.search(text)
        if before and now:
            self.sessions.setdefault(before.group(1), now.group(1))
        last = None if is_error else self._last
        if last is None:
            return Replayed(recorded.name, text, True, (normalize(text),))
        if isinstance(last, Result | WhyResult):
            self.opened.add(last.session_id)
        seen = shown(last)
        if isinstance(last, AnswerResult | WhyResult):
            joined = path_lines(last.path) if last.path.nodes else []
            return Replayed(recorded.name, text, False, (*last.cites, *joined), seen)
        if isinstance(last, BriefResult):
            links = (f"{a} -{t}-> {b}" for a, t, b in last.edges)
            return Replayed(recorded.name, text, False, (*seen, *links), seen)
        return Replayed(recorded.name, text, False, tuple(lines(last)), seen)

    def _pre(self, recorded: Recorded) -> tuple[str, bool]:
        """A brief made before the model's turn, as the bench made it: a question of its own under the
        grant, through the same worker, its refusal worded as a tool's."""
        question = recorded.input.get("question")
        if not isinstance(question, str):
            return "Error executing tool brief: the recorded brief names no question.", True
        try:
            return asyncio.run(self._worker.text(lambda ew: prebrief.brief_once(ew, question))), False
        except ToolError as e:
            return f"Error executing tool brief: {e}", True

    async def _call(self, name: str, args: dict[str, Any]) -> CallToolResult:
        async with Client(self._server, client_info=self._client) as client:
            return await client.call_tool(name, args)


def replay(
    store: Path,
    grant: Grant,
    home: Home,
    conversations: Mapping[str, Sequence[Recorded]],
    tools: Served | None = None,
) -> tuple[dict[str, list[Replayed]], dict[str, set[str]]]:
    """Every question's calls under ``grant``, served ``tools`` (by default, what the calls name: see
    ``served``); also the sessions each question opened. The MCP server's line per refused call is kept
    out of the output: the refusals are counted instead."""
    tools = tools or served(conversations)
    out: dict[str, list[Replayed]] = {}
    sessions: dict[str, set[str]] = {}
    log = logging.getLogger("mcp")
    level = log.level
    log.setLevel(logging.WARNING)
    try:
        for qid, recorded in conversations.items():
            r = Replayer(store, grant, home, tools)
            try:
                out[qid] = [r.call(call) for call in recorded]
            finally:
                r.close()
            sessions[qid] = r.opened | {m.group(1) for x in out[qid] for m in SESSION.finditer(x.text)}
    finally:
        log.setLevel(level)
    return out, sessions


# Measuring ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Exact:
    """A trial's counts on its exactly replayed questions only."""

    questions: int = 0
    calls: int = 0
    same: int = 0
    newly_refused: int = 0
    questions_same: int = 0
    lost_needs: int = 0  # questions that lost a node their answer needs


@dataclass(frozen=True)
class Trial:
    """One narrowing: learned from some questions, replayed on others."""

    learned_from: tuple[str, ...]
    replayed_on: tuple[str, ...]
    proposal: Proposal
    calls: int = 0
    same: int = 0  # calls whose items and refusal matched the replay under the old grant
    newly_refused: int = 0  # calls the old grant answered and the narrower one refused
    searches_differ: int = 0  # searches that ranked a smaller pool differently (none refused)
    fewer: int = 0  # other calls that showed part of what they showed before, and nothing new
    otherwise: int = 0  # other calls that came back different in any other way
    questions_same: tuple[str, ...] = ()  # every call the same
    lost_needs: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # needed nodes no longer shown
    # The same counts on the replayed questions whose every call read back exactly what the agent read
    # (``Exact``): the part of the measurement that rests on calls the replay reproduces.
    exact: Exact | None = None

    @property
    def narrowed(self) -> bool:
        return self.proposal.new is not None


@dataclass(frozen=True)
class Measurement:
    questions: tuple[str, ...]
    calls: int
    faithful: int  # replayed calls whose text is what the agent read when it ran
    unfaithful: tuple[str, ...]  # question ids where some call read differently
    trials: tuple[Trial, ...]
    same_question: tuple[tuple[str, ...], ...] = ()  # files that ask one question, kept on one side
    by_tool: tuple[tuple[str, int, int], ...] = ()  # (tool, calls, faithful), by tool name


def _shows(replayed: Sequence[Replayed], node: str) -> bool:
    """Whether a call that was not refused put the node in front of the agent. A brief names its items
    by key and title (``LNT-206 (Ticket: ...)``), never as ``Ticket:LNT-206``, so this reads the result,
    not the text."""
    return any(node in x.shown for x in replayed if not x.is_error)


def _compare(
    base: Mapping[str, Sequence[Replayed]],
    now: Mapping[str, Sequence[Replayed]],
    needs: Mapping[str, tuple[str, ...]],
) -> dict[str, Any]:
    """Call by call, what came back under the narrower grant against what came back under the old."""
    calls = same = refused = searches = fewer = otherwise = 0
    whole: list[str] = []
    lost: dict[str, tuple[str, ...]] = {}
    for qid, old in base.items():
        pairs = list(zip(old, now[qid], strict=True))
        matches = [(a.is_error, a.items) == (b.is_error, b.items) for a, b in pairs]
        calls += len(pairs)
        same += sum(matches)
        refused += sum(1 for a, b in pairs if b.is_error and not a.is_error)
        for (a, b), ok in zip(pairs, matches, strict=True):
            if ok or (b.is_error and not a.is_error):
                continue
            if a.tool == "find" and not b.is_error:
                searches += 1
            elif not a.is_error and not b.is_error and set(b.items) < set(a.items):
                fewer += 1
            else:
                otherwise += 1
        if all(matches):
            whole.append(qid)
        gone = tuple(n for n in needs.get(qid, ()) if _shows(old, n) and not _shows(now[qid], n))
        if gone:
            lost[qid] = gone
    return {
        "calls": calls,
        "same": same,
        "newly_refused": refused,
        "searches_differ": searches,
        "fewer": fewer,
        "otherwise": otherwise,
        "questions_same": tuple(whole),
        "lost_needs": lost,
    }


def _trial(
    store: Path,
    home: Home,
    grant: Grant,
    found: Sequence[Call],
    sessions: Mapping[str, set[str]],
    base: Mapping[str, Sequence[Replayed]],
    conversations: Mapping[str, Sequence[Recorded]],
    learn: Sequence[str],
    test: Sequence[str],
    needs: Mapping[str, tuple[str, ...]],
    tools: Served,
    unfaithful: frozenset[str] = frozenset(),
) -> Trial:
    walks = {s for q in learn for s in sessions[q]}
    taught = [c for c in found if c.walk.split("-", 1)[0] in walks]
    with Store.open(store, read_only=True) as st:
        proposal = ratchet.propose(st, grant.scope(), taught)
    trial = Trial(tuple(learn), tuple(test), proposal)
    if proposal.new is None:
        return trial
    with Store.open(store, read_only=True) as st:
        compiled = compile_scope(proposal.new, st.schema)
    region.ensure(store, compiled)
    narrower = narrow_grant(home, grant, proposal.new, ratchet.scope_toml(proposal.new))
    now, _ = replay(store, narrower, home, {q: conversations[q] for q in test}, tools)
    whole = _compare({q: base[q] for q in test}, now, needs)
    kept = [q for q in test if q not in unfaithful]
    part = _compare({q: base[q] for q in kept}, now, needs)
    exact = Exact(
        questions=len(kept),
        calls=part["calls"],
        same=part["same"],
        newly_refused=part["newly_refused"],
        questions_same=len(part["questions_same"]),
        lost_needs=len(part["lost_needs"]),
    )
    return Trial(tuple(learn), tuple(test), proposal, **whole, exact=exact)


def by_question(
    qids: Sequence[str], sessions: Mapping[str, set[str]], found: Sequence[Call]
) -> list[list[str]]:
    """The recorded files, in their order, grouped by the question they ask: files whose receipts share
    a question hash are one group (and so are files joined through a third). A file whose receipts
    carry no hash is a group of its own."""
    hashes: dict[str, set[str]] = {}
    for c in found:
        if c.question is not None:
            hashes.setdefault(c.walk.split("-", 1)[0], set()).add(c.question)
    group = list(range(len(qids)))

    def top(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    first: dict[str, int] = {}
    for i, qid in enumerate(qids):
        for h in sorted({h for s in sessions.get(qid, ()) for h in hashes.get(s, ())}):
            if h not in first:
                first[h] = i
                continue
            a, b = top(first[h]), top(i)
            group[max(a, b)] = min(a, b)
    out: dict[int, list[str]] = {}
    for i, qid in enumerate(qids):
        out.setdefault(top(i), []).append(qid)
    return [out[k] for k in sorted(out)]


def measure(
    store: Path,
    scope_path: Path,
    conversations: Mapping[str, Sequence[Recorded]],
    needs: Mapping[str, tuple[str, ...]] | None = None,
    *,
    progress: Callable[[str], None] | None = None,
) -> Measurement:
    """Replay, learn, replay again: see the module docstring. Works in a scratch folder of its own."""
    say = progress or (lambda _: None)
    needs = needs or {}
    qids = list(conversations)
    if not qids:
        raise MeasureError("There are no recorded questions to measure.")
    for path, what in ((store, "store"), (scope_path, "scope file")):
        if not path.exists():
            raise MeasureError(f"There is no {what} at {path}.")
    with tempfile.TemporaryDirectory(prefix="edgewise-ratchet-measure-") as tmp:
        root = Path(tmp)
        copy = root / store.name
        if store.is_dir():
            shutil.copytree(store, copy)
        else:
            shutil.copy2(store, copy)
        home = Home(root / "home")
        tools = served(conversations)
        grant = grant_for_store(
            home, copy, agent=AGENT, scope_path=scope_path, ttl_seconds=24 * 3600, brief=tools.brief
        )
        say(f"Replaying {len(qids)} questions under the grant they were walked with.")
        base, sessions = replay(copy, grant, home, conversations, tools)
        recorded = [(q, r, b) for q in qids for r, b in zip(conversations[q], base[q], strict=True)]
        exactly = [normalize(r.result) == normalize(b.text) for _, r, b in recorded]
        faithful = sum(exactly)
        unfaithful = tuple(sorted({q for (q, _, _), ok in zip(recorded, exactly, strict=True) if not ok}))
        tally: dict[str, list[int]] = {}
        for (_, r, _), ok in zip(recorded, exactly, strict=True):
            t = tally.setdefault(r.name, [0, 0])
            t[0] += 1
            t[1] += ok
        by_tool = tuple((name, n, k) for name, (n, k) in sorted(tally.items()))
        off = frozenset(unfaithful)
        ledger.sync(home, [copy])
        found = ratchet.calls(ledger.default_path(home), grant, EPOCH)
        trials = []
        say("Learning from every question, replaying every question.")
        trials.append(
            _trial(copy, home, grant, found, sessions, base, conversations, qids, qids, needs, tools, off)
        )
        groups = by_question(qids, sessions, found)
        if len(groups) > 1:
            learn = [q for g in groups[0::2] for q in g]
            test = [q for g in groups[1::2] for q in g]
            say(f"Learning from {len(learn)} questions, replaying the other {len(test)}.")
            trials.append(
                _trial(
                    copy, home, grant, found, sessions, base, conversations, learn, test, needs, tools, off
                )
            )
    same = tuple(tuple(g) for g in groups if len(g) > 1)
    return Measurement(tuple(qids), len(recorded), faithful, unfaithful, tuple(trials), same, by_tool)


# The report --------------------------------------------------------------------------------------------


def _join(items: Iterable[object]) -> str:
    xs = [str(x) for x in items]
    return ", ".join(xs[:-1]) + " and " + xs[-1] if len(xs) > 1 else "".join(xs)


def _n(n: int, word: str, plural: str = "") -> str:
    return f"{n:,} {word if n == 1 else plural or word + 's'}"


def _they(n: int) -> str:
    return "it" if n == 1 else "they"


def _were(n: int) -> str:
    return "was" if n == 1 else "were"


def rule(old: Scope, new: Scope) -> str:
    """What a narrowing keeps of a scope, in counts: ``4 of 6 kinds of node, 3 of 18 link directions``."""
    parts = [
        f"{len(new.labels)} of {len(old.labels)} kinds of node",
        f"{len(link_pairs(new))} of {len(link_pairs(old))} link directions",
    ]
    if old.region is not None and new.region is not None:
        parts.append(f"{len(new.region.start)} of {len(old.region.start)} start points")
        parts.append(f"depth {new.region.depth} of {old.region.depth}")
    return ", ".join(parts)


def report(m: Measurement) -> str:
    """The measurement in plain sentences and counts."""
    out = [
        f"{_n(len(m.questions), 'question')} and {_n(m.calls, 'call')}, replayed through the Edgewise tools. "
        "No model was called: the calls are the recorded ones, in their order.",
        f"Replay check: {m.faithful:,} of {_n(m.calls, 'call')} read back exactly what the agent read "
        "when it ran" + (f" (not in {_join(m.unfaithful)})." if m.unfaithful else "."),
    ]
    if m.unfaithful and m.by_tool:
        out.append("  By tool: " + "; ".join(f"{name} {k:,} of {n:,}" for name, n, k in m.by_tool) + ".")
    for group in m.same_question:
        out.append(f"{_join(group)} ask the same question (one question hash), so they stay on one side.")
    for t in m.trials:
        taught = _n(len(t.learned_from), "question")
        learned = (
            f"Learned from all {taught}, replayed on all of them"
            if t.learned_from == t.replayed_on
            else f"Learned from {taught}, replayed on the other {len(t.replayed_on)}"
        )
        out += ["", learned + ":"]
        p = t.proposal
        if p.used.calls:
            out.append(
                f"  Used: the walks it learned from were shown {len(p.used.shown):,} of the grant's "
                f"{_n(len(p.before), 'node')}, and followed {_n(len(p.used.links), 'link direction')}."
            )
        if p.new is None:
            out.append(f"  {p.reason}")
            continue
        out.append(f"  Kept: {rule(p.old, p.new)}.")
        out.append(
            f"  Sky: {len(p.before):,} nodes, unchanged."
            if len(p.after) == len(p.before)
            else f"  Sky: {len(p.before):,} nodes to {len(p.after):,}. {len(p.leaving):,} leave it."
        )
        out.append(
            f"  {t.same:,} of {_n(t.calls, 'call')} came back the same; "
            f"{len(t.questions_same)} of {_n(len(t.replayed_on), 'question')} the same end to end."
        )
        if t.searches_differ:
            out.append(
                f"  {_n(t.searches_differ, 'search', 'searches')} ranked differently: with fewer nodes "
                "to rank, other nodes move into the top places."
            )
        if t.fewer:
            out.append(
                f"  {_n(t.fewer, 'call')} showed part of what {_they(t.fewer)} showed before, "
                "and nothing new."
            )
        if t.otherwise:
            out.append(f"  {_n(t.otherwise, 'call')} came back different in another way.")
        if t.newly_refused:
            out.append(
                f"  {_n(t.newly_refused, 'call')} the old grant answered {_were(t.newly_refused)} refused."
            )
        if t.lost_needs:
            lost = [f"{q} ({_join(n)})" for q, n in t.lost_needs.items()]
            out.append(f"  {_n(len(t.lost_needs), 'question')} lost a node its answer needs: {_join(lost)}.")
        elif t.calls:
            out.append("  No question lost a node its answer needs.")
        x = t.exact
        if m.unfaithful and x is not None:
            out.append(
                f"  On the {_n(x.questions, 'question')} whose every call replayed exactly: "
                f"{x.same:,} of {_n(x.calls, 'call')} the same, {x.questions_same:,} the same end to end, "
                f"{x.newly_refused:,} newly refused, {x.lost_needs:,} lost a node its answer needs."
            )
    return "\n".join(out) + "\n"


def as_json(m: Measurement) -> dict[str, Any]:
    """The measurement as data, for the bench report and the ratchet view."""

    def trial(t: Trial) -> dict[str, Any]:
        p = t.proposal
        return {
            "learned_from": list(t.learned_from),
            "replayed_on": list(t.replayed_on),
            "narrowed": t.narrowed,
            "reason": p.reason or None,
            "scope": ratchet.scope_toml(p.new) if p.new is not None else None,
            "used_nodes": len(p.used.shown),
            "used_link_directions": len(p.used.links),
            "sky_before": len(p.before),
            "sky_after": len(p.after),
            "calls": t.calls,
            "same": t.same,
            "newly_refused": t.newly_refused,
            "searches_differ": t.searches_differ,
            "fewer": t.fewer,
            "otherwise": t.otherwise,
            "questions_same": list(t.questions_same),
            "lost_needs": {q: list(n) for q, n in t.lost_needs.items()},
            "exact": asdict(t.exact) if t.exact is not None else None,
        }

    return {
        "questions": list(m.questions),
        "calls": m.calls,
        "faithful": m.faithful,
        "unfaithful": list(m.unfaithful),
        "by_tool": {name: {"calls": n, "faithful": k} for name, n, k in m.by_tool},
        "same_question": [list(g) for g in m.same_question],
        "trials": [trial(t) for t in m.trials],
    }


__all__ = [
    "Exact",
    "MeasureError",
    "Measurement",
    "NarrowingError",
    "Recorded",
    "Served",
    "Trial",
    "as_json",
    "find_conversations",
    "measure",
    "read_needs",
    "replay",
    "report",
    "served",
    "shown",
]
