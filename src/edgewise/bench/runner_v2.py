"""Run bench v2: freeze what the model sees, run each conversation once, resume after a stop.

Layout of a set (docs/specs/bench-v2.md section 7)::

    bench/results/<set>/manifest.json                  what ran, and the hashes that froze it
    bench/results/<set>/runs/r<run>/<arm>/<qid>.jsonl  one conversation, written whole when it ends

A set starts by freezing: the commit, the graph digest, the stores, the question files, the Relate
binary, each arm's prompt and tool list, and every file that shapes what the model sees. A restarted set
recomputes the frozen fields and refuses to go on if any differ; it skips every conversation that has a
file and never runs one twice. A counted set starts only from a clean tree.

Arm E's boundary is checked when the set is frozen and again before each of its conversations (see
``arm_edgewise_v2``): a crew region with a private node in it refuses to run, and the manifest records
how many crew nodes the region does not reach. Arm N's notes folder is frozen by its fingerprint.

The clock. A conversation's ``seconds`` is wall-clock time from the moment the runner takes the
question to the moment it has the final answer: building the first message (arm P's brief, arm G's
search and reads), every model call, and every tool call, for every arm alike. Building the arm itself
(opening the store, issuing E's grant, opening N's notes folder) comes before the clock starts, for
every arm alike; it is what a running server or an open folder has already done. Each model, tool and
attached event also records its own ``seconds``, and the final event their sums, so the parts can be
checked against the whole.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from .._version import __version__
from ..demo.generate_v2 import graph_digest
from ..graphio import dump_store
from ..store import Store
from .arm_edgewise_v2 import E_BOUNDARY, BoundaryError, protocol
from .arms import Arm, ToolSpec, edgewise_tool_specs
from .arms_v2 import ARMS, LABELS, ArmSetup, make_v2_arm
from .providers import Provider, RunStopped, ToolResult
from .v2 import BenchQuestion, load_questions, question_digest

FORMAT = "edgewise-bench-v2-run/1"
MAX_TURNS = 25
ANSWER_TOOL = "answer"  # in an arm that has it, a successful call is the final answer
Kind = Literal["pilot", "counted"]

# Every file whose content shapes what the model sees, or how an answer is counted.
SHAPING_FILES = (
    "src/edgewise/walker.py",
    "src/edgewise/brief.py",
    "src/edgewise/prebrief.py",
    "src/edgewise/connect.py",
    "src/edgewise/render.py",
    "src/edgewise/query.py",
    "src/edgewise/region.py",
    "src/edgewise/scope.py",
    "src/edgewise/grants.py",
    "src/edgewise/embed.py",
    "src/edgewise/mcp_server.py",
    "src/edgewise/bench/arms.py",
    "src/edgewise/bench/arms_v2.py",
    "src/edgewise/bench/arm_flat.py",
    "src/edgewise/bench/arm_relate.py",
    "src/edgewise/bench/arm_edgewise_v2.py",
    "src/edgewise/bench/arm_attached.py",
    "src/edgewise/bench/arm_notes.py",
    "src/edgewise/notes_folder.py",
    "src/edgewise/notes_tools.py",
    "src/edgewise/bench/providers.py",
    "src/edgewise/bench/runner_v2.py",
    "src/edgewise/bench/score_v2.py",
    "src/edgewise/bench/v2.py",
    "bench/v2/scope-open.toml",
    "bench/v2/scope-crew.toml",
    "world-v2.schema.toml",
)

# Price ratios of cache writes (5-minute) and cache reads to uncached input, per model, from Anthropic's
# published prices (claude-sonnet-5-5: $2 input, $0.10 cache read; claude-haiku-5-5: $0.10 input,
# cache reads at 0.1x; claude-opus-5-5: $4 input, $0.20 cache read; claude-fable-5-2: $8 input, $0.20
# cache read; 5-minute cache writes at 1.25x on all four). Recorded in each manifest. Opus and Fable are
# registered by amendment 6 of the pre-registration.
PRICE_RATIOS: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"cache_write": 1.25, "cache_read": 0.05},
    "claude-haiku-5-5": {"cache_write": 1.25, "cache_read": 0.1},
    "claude-opus-5-5": {"cache_write": 1.25, "cache_read": 0.05},
    "claude-fable-5-2": {"cache_write": 1.25, "cache_read": 0.025},
}

# The manifest fields a resumed set must match exactly.
FROZEN = (
    "format",
    "kind",
    "commit",
    "graph_digest",
    "stores",
    "e_boundary",
    "boundary",
    "edgewise_protocol",
    "questions",
    "relate",
    "arms",
    "shaping_files",
    "runs",
    "max_turns",
    "provider",
    "price_ratios",
    "notes",
)


class FreezeError(RuntimeError):
    pass


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        done = subprocess.run(["git", *args], capture_output=True, text=True, check=True, cwd=cwd)  # noqa: S603, S607
    except (OSError, subprocess.CalledProcessError):
        return ""
    return done.stdout.strip()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shaping_hashes(root: Path) -> dict[str, str]:
    return {name: sha256_file(root / name) for name in SHAPING_FILES if (root / name).is_file()}


def tools_text(tools: Sequence[ToolSpec]) -> str:
    return json.dumps(
        [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools],
        sort_keys=True,
        ensure_ascii=False,
    )


@dataclass(frozen=True)
class QuestionFile:
    path: Path
    set: str
    questions: tuple[BenchQuestion, ...]


def read_question_files(paths: Sequence[Path]) -> list[QuestionFile]:
    files = []
    seen: set[str] = set()
    for path in paths:
        which, qs = load_questions(path)
        clash = seen & {q.id for q in qs}
        if clash:
            raise FreezeError(f"question ids used twice across files: {', '.join(sorted(clash))}")
        seen |= {q.id for q in qs}
        files.append(QuestionFile(path, which, tuple(qs)))
    return files


def store_digest(path: Path) -> str:
    with Store.open(path, read_only=True) as store:
        return graph_digest(dump_store(store))


def freeze(
    *,
    set_id: str,
    kind: Kind,
    provider: Provider,
    arms: Sequence[str],
    runs: int,
    setup: ArmSetup,
    files: Sequence[QuestionFile],
    root: Path,
    sealed_record: Path | None = None,
) -> dict[str, Any]:
    """Compute the manifest. Building each arm once here also proves every arm starts."""
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no", cwd=root))
    if kind == "counted" and dirty:
        raise FreezeError("a counted set starts only from a clean tree: commit first")
    world = store_digest(setup.store)
    for f in files:
        recorded = question_digest(f.path)
        if recorded is not None and recorded != world:
            raise FreezeError(f"{f.path} was generated on {recorded}, but the store is {world}")
    stores: dict[str, Any] = {"shared": {"path": str(setup.store), "digest": world}}
    arm_info: dict[str, Any] = {}
    relate: dict[str, str] | None = None
    boundary: dict[str, Any] | None = None
    notes: dict[str, Any] | None = None
    for name in arms:
        try:
            arm = make_v2_arm(name, setup)
        except BoundaryError as e:
            raise FreezeError(str(e)) from e
        try:
            arm_boundary = getattr(arm, "boundary", None)
            if arm_boundary is not None:
                boundary = arm_boundary.record()
            text = tools_text(arm.tools)
            counter = getattr(provider, "count_tokens", None)
            arm_info[name] = {
                "label": LABELS[name],
                "scope": arm.scope_id,
                "tools": [t.name for t in arm.tools],
                "system_sha256": sha256_text(arm.system),
                "tools_sha256": sha256_text(text),
                "prompt_tokens": counter(arm.system, arm.tools) if callable(counter) else None,
            }
            binary = getattr(arm, "binary", None)
            if binary is not None:
                relate = binary.record()
            folder = getattr(arm, "folder", None)
            if folder is not None:
                notes = folder.record()
        finally:
            arm.close()
    sealed = None
    if sealed_record is not None and sealed_record.is_file():
        sealed = json.loads(sealed_record.read_text(encoding="utf-8")).get("sha256")
    model = str(getattr(provider, "model", ""))
    return {
        "format": FORMAT,
        "set": set_id,
        "kind": kind,
        "started": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "commit": _git("rev-parse", "HEAD", cwd=root),
        "dirty": dirty,
        "edgewise": __version__,
        "graph_digest": world,
        "stores": stores,
        "e_boundary": E_BOUNDARY if "E" in arms or "P" in arms else None,
        "boundary": boundary,
        "edgewise_protocol": protocol(
            list(setup.edgewise_tools or edgewise_tool_specs(setup.edgewise_profile))
        ),
        "questions": [
            {"path": str(f.path), "set": f.set, "sha256": sha256_file(f.path), "count": len(f.questions)}
            for f in files
        ],
        "sealed_sha256": sealed,
        "relate": relate,
        "notes": notes,
        "arms": arm_info,
        "shaping_files": shaping_hashes(root),
        "runs": runs,
        "max_turns": MAX_TURNS,
        "provider": provider.settings(),
        "price_ratios": PRICE_RATIOS.get(model),
    }


def _differences(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return [key for key in FROZEN if old.get(key) != new.get(key)]


# One conversation --------------------------------------------------------------------------------------


def run_conversation(
    arm: Arm,
    provider: Provider,
    q: BenchQuestion,
    *,
    run: int,
    clock: Callable[[], float] = time.monotonic,
) -> list[dict[str, Any]]:
    """Ask one question in one arm. Every model turn and tool call is an event; the last is "final".

    In an arm that has the answer tool, a successful answer call is the final answer (pre-registration,
    amendment 2): the conversation ends after that turn's calls, and the final text is the text of the
    first answer call that succeeded. A refused answer call is a tool error like any other, and the
    conversation goes on.

    ``clock`` reads the time that every ``seconds`` field is measured with; it is the monotonic clock
    unless a test hands in its own."""
    events: list[dict[str, Any]] = []
    answers = ANSWER_TOOL in {t.name for t in arm.tools}
    answered: str | None = None
    started = clock()
    events.append(
        {
            "event": "question",
            "id": q.id,
            "set": q.set,
            "kind": q.kind,
            "arm": arm.name,
            "run": run,
            "question": q.question,
        }
    )
    turn = None
    error = None
    turns = 0
    limited = False
    spent = {"prepare": 0.0, "model": 0.0, "tool": 0.0}  # parts of the clock, each summed
    last_model = 0.0
    try:
        mark = clock()
        prompt, pre = arm.prepare(q.question)
        spent["prepare"] = clock() - mark
        for c in pre:  # made for the model before its first turn; scanned like any tool result
            events.append(
                {
                    "event": "tool",
                    "turn": 0,
                    "pre": True,
                    "name": c.name,
                    "input": c.input,
                    "is_error": c.outcome.is_error,
                    "chars": len(c.outcome.text),
                    "hops": c.outcome.hops,
                    "nodes": c.outcome.nodes,
                    "result": c.outcome.text,
                }
            )
        if pre:
            events.append(
                {
                    "event": "attached",
                    "chars": len(prompt),
                    "text": prompt,
                    "seconds": round(spent["prepare"], 3),
                }
            )
        conv = provider.conversation(arm.system, arm.tools)
        mark = clock()
        turn = conv.ask(prompt)
        last_model = clock() - mark
        spent["model"] += last_model
        while True:
            turns += 1
            events.append(
                {
                    "event": "model",
                    "turn": turns,
                    "stop_reason": turn.stop_reason,
                    "text": turn.text,
                    "tool_calls": [c.name for c in turn.tool_calls],
                    "usage": turn.usage,
                    "model": turn.model,
                    "seconds": round(last_model, 3),
                }
            )
            if not turn.tool_calls or turn.stop_reason not in ("tool_use", "pause_turn"):
                break
            if turns >= MAX_TURNS:
                limited = True
                events.append({"event": "limit", "turns": turns})
                break
            results = []
            for call in turn.tool_calls:
                mark = clock()
                outcome = arm.call(call.name, call.input)
                took = clock() - mark
                spent["tool"] += took
                events.append(
                    {
                        "event": "tool",
                        "turn": turns,
                        "name": call.name,
                        "input": call.input,
                        "is_error": outcome.is_error,
                        "chars": len(outcome.text),
                        "hops": outcome.hops,
                        "nodes": outcome.nodes,
                        "result": outcome.text,
                        "seconds": round(took, 3),
                    }
                )
                results.append(ToolResult(call.id, outcome.text, outcome.is_error))
                if answers and answered is None and call.name == ANSWER_TOOL and not outcome.is_error:
                    answered = str(call.input.get("text", ""))
            if answered is not None:
                break
            mark = clock()
            turn = conv.reply(results)
            last_model = clock() - mark
            spent["model"] += last_model
    except RunStopped:  # the API refused the account: the set stops, and this conversation is not recorded
        raise
    except Exception as e:  # recorded; one failure does not stop the set
        error = f"{type(e).__name__}: {e}"
    events.append(
        {
            "event": "final",
            "text": answered if answered is not None else ("" if limited or turn is None else turn.text),
            "stop_reason": turn.stop_reason if turn else None,
            "answered": answered is not None,
            "turns": turns,
            "limited": limited,
            "seconds": round(clock() - started, 3),
            "prepare_seconds": round(spent["prepare"], 3),
            "model_seconds": round(spent["model"], 3),
            "tool_seconds": round(spent["tool"], 3),
            "error": error,
        }
    )
    return events


def _write_atomic(path: Path, events: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for event in events:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def conversation_path(root: Path, run: int, arm: str, qid: str) -> Path:
    return root / "runs" / f"r{run}" / arm / f"{qid}.jsonl"


# A set -------------------------------------------------------------------------------------------------


def run_set(
    *,
    out: Path,
    set_id: str,
    kind: Kind,
    provider: Provider,
    question_files: Sequence[Path],
    arms: Sequence[str] = ARMS,
    runs: int = 1,
    jobs: int = 4,
    setup: ArmSetup | None = None,
    repo: Path = Path(),
    sealed_record: Path | None = None,
    only: Sequence[str] | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> Path:
    """Run (or resume) a set. ``only`` limits it to some question ids (a pilot on a few questions)."""
    unknown = [a for a in arms if a not in ARMS]
    if unknown:
        raise ValueError(f"unknown arms: {', '.join(unknown)}")
    setup = setup or ArmSetup()
    if setup.edgewise_tools is None:
        setup = replace(setup, edgewise_tools=tuple(edgewise_tool_specs(setup.edgewise_profile)))
    files = read_question_files(question_files)
    questions = [q for f in files for q in f.questions if only is None or q.id in only]
    if only is not None and len(questions) != len(set(only)):
        missing = sorted(set(only) - {q.id for q in questions})
        raise ValueError(f"no such questions: {', '.join(missing)}")
    root = out / set_id
    meta = freeze(
        set_id=set_id,
        kind=kind,
        provider=provider,
        arms=arms,
        runs=runs,
        setup=setup,
        files=files,
        root=repo,
        sealed_record=sealed_record,
    )
    meta["only"] = sorted(only) if only is not None else None
    manifest = root / "manifest.json"
    if manifest.exists():
        old = json.loads(manifest.read_text(encoding="utf-8"))
        changed = _differences(old, meta) + (["only"] if old.get("only") != meta["only"] else [])
        if changed:
            raise FreezeError(f"{root} was frozen with different {', '.join(changed)}; start a new set")
        meta = old
        progress(f"resuming {set_id}")
    else:
        root.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    work = [
        (run, q, arm)
        for run in range(1, runs + 1)
        for q in questions
        for arm in arms
        if not conversation_path(root, run, arm, q.id).exists()
    ]
    progress(f"{len(work)} conversations to run")

    def one(item: tuple[int, BenchQuestion, str]) -> None:
        run, q, name = item
        try:
            arm = make_v2_arm(name, setup)
        except Exception as e:  # the arm would not start; the conversation is recorded as undecided
            events: list[dict[str, Any]] = [
                {
                    "event": "question",
                    "id": q.id,
                    "set": q.set,
                    "kind": q.kind,
                    "arm": name,
                    "run": run,
                    "question": q.question,
                },
                {
                    "event": "final",
                    "text": "",
                    "stop_reason": None,
                    "turns": 0,
                    "limited": False,
                    "seconds": 0.0,
                    "error": f"arm did not start: {type(e).__name__}: {e}",
                },
            ]
        else:
            try:
                events = run_conversation(arm, provider, q, run=run)
            finally:
                arm.close()
        _write_atomic(conversation_path(root, run, name, q.id), events)
        progress(f"r{run} {name} {q.id}")

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(one, work))
    meta["finished"] = datetime.now(UTC).replace(microsecond=0).isoformat()
    manifest.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return root


def verify_freeze(root: Path, repo: Path = Path()) -> list[str]:
    """Recompute the shaping-file hashes at the set's commit. Returns the files that differ (empty when
    the set was measured on exactly the committed files)."""
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    commit = meta.get("commit") or ""
    problems = []
    if meta.get("dirty"):
        problems.append("the set was run from a tree with uncommitted changes")
    for name, digest in meta.get("shaping_files", {}).items():
        text = _git_bytes(repo, f"{commit}:{name}")
        if text is None:
            problems.append(f"{name}: not in commit {commit[:12]}")
        elif hashlib.sha256(text).hexdigest() != digest:
            problems.append(f"{name}: differs from commit {commit[:12]}")
    return problems


def _git_bytes(repo: Path, spec: str) -> bytes | None:
    try:
        return subprocess.run(["git", "show", spec], capture_output=True, check=True, cwd=repo).stdout  # noqa: S603, S607
    except (OSError, subprocess.CalledProcessError):
        return None
