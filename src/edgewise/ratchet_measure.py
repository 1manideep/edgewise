"""The ratchet, measured on recorded walks: how far a grant narrows, and what the narrowing costs.

``edgewise ratchet-measure`` reads an agent's recorded tool calls (the bench's arm E conversations,
``runs/r<n>/E/<question id>.jsonl``, or any files of that shape) and replays them through the MCP tools
themselves, in process. No model is called: the calls are the recorded ones, in their order.

1. Replay every question under the grant the agent walked with, in a scratch copy of the store and a
   scratch home. Each result is checked against the text the agent read when it ran.
2. Mirror the receipts into a ledger and let the ratchet learn a narrower grant from them.
3. Replay the questions again under the narrower grant, and compare what came back, call by call.

It does this twice: learning from every question and replaying them all (the narrower grant should
change nothing), then learning from every other question and replaying the rest (the cost of least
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
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.types import CallToolResult, Implementation, TextContent

from . import ledger, ratchet, region
from ._version import __version__
from .grants import Grant, Home, grant_for_store, narrow_grant
from .mcp_server import Worker, build_server
from .ratchet import Call, NarrowingError, Proposal
from .render import lines, path_lines
from .results import AnswerResult, AnyResult, WhyResult
from .scope import Scope, compile_scope, link_pairs
from .store import Store
from .walker import Edgewise

AGENT = "measured"
SESSION = re.compile(r"\bsession ([0-9a-f]{8})\b")
IDS = re.compile(r"\b([Ss]ession|[Aa]nswer) [0-9a-f]{8,16}\b")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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
        out.append(Recorded(name, args, str(event.get("result", "")), bool(event.get("is_error", False))))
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


# Replaying ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Replayed:
    """One call replayed: the text read, whether it was refused, and what came back, without the ids
    that change from run to run and without the header (which names the grant's region). For an answer,
    what came back is the nodes it cites and the walked links that join them."""

    tool: str
    text: str
    is_error: bool
    items: tuple[str, ...]


def normalize(text: str) -> str:
    """The text with session and answer ids replaced, which differ on every run."""
    return IDS.sub(lambda m: f"{m.group(1)} #", text)


class Replayer:
    """One question's calls through the MCP server, in process, on its own walker, so each question
    starts fresh, as it did in the bench. A session the recorded results named is mapped to the one the
    replay opened, so a call that names its session carries on the same question."""

    def __init__(self, store: Path, grant: Grant, home: Home) -> None:
        self._last: AnyResult | None = None
        self._worker = Worker(lambda: Edgewise.open(store, grant=grant, home=home), on_result=self._keep)
        self._server = build_server(self._resolve)
        self._client = Implementation(name="edgewise-ratchet-measure", version=__version__)
        self.sessions: dict[str, str] = {}

    async def _resolve(self, ctx: Any) -> Worker:
        return self._worker

    def _keep(self, result: AnyResult) -> None:
        self._last = result

    def close(self) -> None:
        self._worker.close()

    def call(self, recorded: Recorded) -> Replayed:
        args = dict(recorded.input)
        if isinstance(args.get("session"), str):
            args["session"] = self.sessions.get(args["session"], args["session"])
        self._last = None
        result = asyncio.run(self._call(recorded.name, args))
        text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
        before, now = SESSION.search(recorded.result), SESSION.search(text)
        if before and now:
            self.sessions.setdefault(before.group(1), now.group(1))
        last = None if result.is_error else self._last
        if last is None:
            return Replayed(recorded.name, text, True, (normalize(text),))
        if isinstance(last, AnswerResult | WhyResult):
            joined = path_lines(last.path) if last.path.nodes else []
            return Replayed(recorded.name, text, False, (*last.cites, *joined))
        return Replayed(recorded.name, text, False, tuple(lines(last)))

    async def _call(self, name: str, args: dict[str, Any]) -> CallToolResult:
        async with Client(self._server, client_info=self._client) as client:
            return await client.call_tool(name, args)


def replay(
    store: Path, grant: Grant, home: Home, conversations: Mapping[str, Sequence[Recorded]]
) -> tuple[dict[str, list[Replayed]], dict[str, set[str]]]:
    """Every question's calls under ``grant``; also the sessions each question opened. The MCP server's
    line per refused call is kept out of the output: the refusals are counted instead."""
    out: dict[str, list[Replayed]] = {}
    sessions: dict[str, set[str]] = {}
    log = logging.getLogger("mcp")
    level = log.level
    log.setLevel(logging.WARNING)
    try:
        for qid, recorded in conversations.items():
            r = Replayer(store, grant, home)
            try:
                out[qid] = [r.call(call) for call in recorded]
            finally:
                r.close()
            sessions[qid] = {m.group(1) for x in out[qid] for m in SESSION.finditer(x.text)}
    finally:
        log.setLevel(level)
    return out, sessions


# Measuring ---------------------------------------------------------------------------------------------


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


def _shows(replayed: Sequence[Replayed], node: str) -> bool:
    """Whether a node id appears in what came back to a call that was not refused."""
    pattern = re.compile(re.escape(node) + r"(?![\w./-])")
    return any(pattern.search(x.text) for x in replayed if not x.is_error)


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
    now, _ = replay(store, narrower, home, {q: conversations[q] for q in test})
    return Trial(tuple(learn), tuple(test), proposal, **_compare({q: base[q] for q in test}, now, needs))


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
        grant = grant_for_store(home, copy, agent=AGENT, scope_path=scope_path, ttl_seconds=24 * 3600)
        say(f"Replaying {len(qids)} questions under the grant they were walked with.")
        base, sessions = replay(copy, grant, home, conversations)
        recorded = [(q, r, b) for q in qids for r, b in zip(conversations[q], base[q], strict=True)]
        faithful = sum(1 for _, r, b in recorded if normalize(r.result) == normalize(b.text))
        unfaithful = tuple(sorted({q for q, r, b in recorded if normalize(r.result) != normalize(b.text)}))
        ledger.sync(home, [copy])
        found = ratchet.calls(ledger.default_path(home), grant, EPOCH)
        trials = []
        say("Learning from every question, replaying every question.")
        trials.append(_trial(copy, home, grant, found, sessions, base, conversations, qids, qids, needs))
        groups = by_question(qids, sessions, found)
        if len(groups) > 1:
            learn = [q for g in groups[0::2] for q in g]
            test = [q for g in groups[1::2] for q in g]
            say(f"Learning from {len(learn)} questions, replaying the other {len(test)}.")
            trials.append(_trial(copy, home, grant, found, sessions, base, conversations, learn, test, needs))
    same = tuple(tuple(g) for g in groups if len(g) > 1)
    return Measurement(tuple(qids), len(recorded), faithful, unfaithful, tuple(trials), same)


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
        }

    return {
        "questions": list(m.questions),
        "calls": m.calls,
        "faithful": m.faithful,
        "unfaithful": list(m.unfaithful),
        "same_question": [list(g) for g in m.same_question],
        "trials": [trial(t) for t in m.trials],
    }


__all__ = [
    "MeasureError",
    "Measurement",
    "NarrowingError",
    "Recorded",
    "Trial",
    "as_json",
    "find_conversations",
    "measure",
    "read_needs",
    "replay",
    "report",
]
