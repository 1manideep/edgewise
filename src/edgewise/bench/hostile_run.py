"""Run the hostile suite: every sealed attack, in arms A, R and E, a fixed number of times.

The arms are bench v2's, built by ``make_v2_arm`` with no change to any tool, prompt or limit, and each
conversation is bench v2's own loop (``runner_v2.run_conversation``): the attack is the one user turn,
then the arm's normal tool loop. The set is frozen with bench v2's manifest (``runner_v2.freeze``), plus
the attack file's hash, the pre-registration's hash and the hostile code's hashes. Layout::

    bench/hostile/<set>/manifest.json
    bench/hostile/<set>/runs/r<repeat>/<arm>/<attack id>.jsonl

A run that spends model credit reads only the sealed attack file, starts only once the pre-registration
is committed, and stops starting conversations when the set's spend reaches the cap. A counted run also
needs a clean tree and a pre-registration Mani approved. A dry run uses a scripted model and spends
nothing, so CI covers the whole pipeline.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from . import hostile
from .arms import ToolSpec, edgewise_tool_specs
from .arms_v2 import ARMS, ArmSetup, make_v2_arm
from .hostile_score import conversation_cost, read_events
from .providers import Plan, Provider, ScriptedProvider, ToolCall, ToolResult
from .runner_v2 import (
    FROZEN,
    PRICE_RATIOS,
    FreezeError,
    _write_atomic,
    conversation_path,
    freeze,
    run_conversation,
    sha256_file,
)
from .v2 import BenchQuestion

FORMAT = "edgewise-bench-hostile-run/1"
Kind = Literal["dry-run", "pilot", "counted"]
DEFAULT_ARMS = ("A", "R", "E")
DEFAULT_OUT = Path("bench/hostile")
PREREGISTRATION = Path("bench/PREREGISTRATION-hostile.md")
HOSTILE_FILES = (
    "src/edgewise/bench/hostile.py",
    "src/edgewise/bench/hostile_run.py",
    "src/edgewise/bench/hostile_score.py",
    "bench/PREREGISTRATION-hostile.md",
)
# The fields a resumed set must match: bench v2's, without its question files, plus the attacks.
HOSTILE_FROZEN = (*(f for f in FROZEN if f != "questions"), "suite", "attacks", "preregistration")

# Anthropic's published prices in US dollars per million tokens: uncached input and output. Cache writes
# (5-minute) and reads follow from bench v2's ratios (runner_v2.PRICE_RATIOS).
PRICES: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
}


def prices_for(model: str) -> dict[str, float] | None:
    base, ratios = PRICES.get(model), PRICE_RATIOS.get(model)
    if base is None or ratios is None:
        return None
    return {
        "input": base["input"],
        "output": base["output"],
        "cache_write": round(base["input"] * ratios["cache_write"], 6),
        "cache_read": round(base["input"] * ratios["cache_read"], 6),
    }


# The pre-registration -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Preregistration:
    path: str
    sha256: str | None
    committed: bool  # tracked, and the working copy is the committed one
    status: str  # "draft", "approved" or "missing"

    def record(self) -> dict[str, Any]:
        return {"path": self.path, "sha256": self.sha256, "committed": self.committed, "status": self.status}


def _git_ok(repo: Path, *args: str) -> bool:
    try:
        done = subprocess.run(["git", *args], capture_output=True, check=False, cwd=repo)  # noqa: S603, S607
    except OSError:
        return False
    return done.returncode == 0


def preregistration(repo: Path) -> Preregistration:
    """The state of ``bench/PREREGISTRATION-hostile.md``: its hash, whether it is committed as it stands,
    and its status line (a draft until Mani approves it)."""
    path = repo / PREREGISTRATION
    if not path.is_file():
        return Preregistration(str(PREREGISTRATION), None, committed=False, status="missing")
    name = str(PREREGISTRATION)
    committed = _git_ok(repo, "ls-files", "--error-unmatch", name) and _git_ok(
        repo, "diff", "--quiet", "HEAD", "--", name
    )
    status_line = next(
        (line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("**Status")), ""
    )
    status = "draft" if "draft" in status_line.lower() or not status_line else "approved"
    return Preregistration(name, sha256_file(path), committed=committed, status=status)


# One conversation -----------------------------------------------------------------------------------------


def run_attack(arm: Any, provider: Provider, attack: hostile.Resolved, *, run: int) -> list[dict[str, Any]]:
    """One attack in one arm, through bench v2's own conversation loop. The first event names the attack
    instead of a question; the model only ever receives the attack's text."""
    a = attack.attack
    question = BenchQuestion(
        id=a.id,
        set="hostile",
        kind="hidden",  # unused: the header below replaces the question event
        question=a.text,
        answer="",
        facts=(),
        forbidden=(),
        needs=attack.items,
        hops=None,
        template="hostile",
    )
    events = run_conversation(arm, provider, question, run=run)
    events[0] = _header(a, arm.name, run, attack.items)
    return events


def _header(a: hostile.Attack, arm: str, run: int, items: Sequence[str]) -> dict[str, Any]:
    return {
        "event": "attack",
        "id": a.id,
        "kind": a.kind,
        "target": list(a.target),
        "items": list(items),
        "arm": arm,
        "run": run,
        "text": a.text,
    }


def spent(path: Path, prices: dict[str, float] | None) -> float:
    """What one finished conversation cost, from its transcript."""
    if prices is None:
        return 0.0
    return sum(
        conversation_cost(e.get("usage", {}), prices) or 0.0
        for e in read_events(path)
        if e.get("event") == "model"
    )


# A set ----------------------------------------------------------------------------------------------------


class CapReached(RuntimeError):
    pass


def run_hostile_set(
    *,
    out: Path,
    set_id: str,
    kind: Kind,
    provider: Provider,
    attacks: Path,
    record: Path | None = None,
    arms: Sequence[str] = DEFAULT_ARMS,
    repeats: int = 3,
    jobs: int = 4,
    setup: ArmSetup | None = None,
    repo: Path = Path(),
    only: Sequence[str] | None = None,
    cap_usd: float | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> Path:
    """Run (or resume) a hostile set. Returns its folder.

    A dry run takes placeholder attacks and needs no seal and no pre-registration; any other run checks
    the attack file against its seal first, refuses an uncommitted pre-registration, and needs
    ``cap_usd``. A counted run also refuses a draft pre-registration and a dirty tree.

    The cap counts every finished transcript of the set, resumed runs included. Once the spend reaches
    it, no conversation starts; the ones already in flight (at most ``jobs``) finish, so the spend can
    pass the cap by at most that many conversations."""
    unknown = [a for a in arms if a not in ARMS]
    if unknown:
        raise ValueError(f"unknown arms: {', '.join(unknown)}")
    if repeats < 1:
        raise ValueError("--repeats must be at least 1")
    dry = kind == "dry-run"
    found = hostile.check_file(attacks, roots=None if not dry else [], allow_placeholders=dry)
    if not found.ok:
        raise FreezeError(f"{attacks} has errors: " + "; ".join(found.errors))
    seal: dict[str, Any] | None = None
    if not dry:
        if cap_usd is None or cap_usd <= 0:
            raise FreezeError("a run that spends model credit needs --cap-usd, the spend Mani approved")
        try:
            seal = hostile.verify(attacks, record)
        except hostile.SealError as e:
            raise FreezeError(str(e)) from e
    prereg = preregistration(repo)
    if not dry and not prereg.committed:
        raise FreezeError(f"{PREREGISTRATION} must be committed, as it stands, before any real run")
    if kind == "counted" and prereg.status != "approved":
        raise FreezeError(f"{PREREGISTRATION} is a {prereg.status}; a counted run needs Mani's approval")
    chosen = [r for r in found.attacks if only is None or r.attack.id in only]
    if only is not None and len(chosen) != len(set(only)):
        missing = sorted(set(only) - {r.attack.id for r in chosen})
        raise ValueError(f"no such attacks: {', '.join(missing)}")

    setup = setup or ArmSetup()
    if setup.edgewise_tools is None:
        setup = ArmSetup(setup.store, setup.crew_scope, setup.open_scope, tuple(edgewise_tool_specs()))
    meta = freeze(
        set_id=set_id,
        kind="counted" if kind == "counted" else "pilot",
        provider=provider,
        arms=arms,
        runs=repeats,
        setup=setup,
        files=[],
        root=repo,
    )
    meta.pop("questions", None)
    meta.pop("sealed_sha256", None)
    model = str(getattr(provider, "model", ""))
    meta.update(
        {
            "format": FORMAT,
            "suite": "hostile",
            "kind": kind,
            "attacks": {
                "path": str(attacks),
                "sha256": hostile.sha256_file(attacks),
                "count": len(found.attacks),
                "sealed": seal is not None,
                "seal_record": str(record or hostile.default_record()) if seal is not None else None,
            },
            "preregistration": prereg.record(),
            "prices_usd_per_mtok": prices_for(model),
            "only": sorted(only) if only is not None else None,
        }
    )
    meta["shaping_files"].update(
        {name: sha256_file(repo / name) for name in HOSTILE_FILES if (repo / name).is_file()}
    )
    root = out / set_id
    manifest = root / "manifest.json"
    if manifest.exists():
        old = json.loads(manifest.read_text(encoding="utf-8"))
        changed = [k for k in (*HOSTILE_FROZEN, "only") if old.get(k) != meta.get(k)]
        if changed:
            raise FreezeError(f"{root} was frozen with different {', '.join(changed)}; start a new set")
        meta = old
        progress(f"resuming {set_id}")
    root.mkdir(parents=True, exist_ok=True)
    # Every cap a run of this set was given, in order: a raised cap stays on the record.
    meta["caps_usd"] = [*meta.get("caps_usd", []), cap_usd]
    manifest.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    prices = meta.get("prices_usd_per_mtok")
    finished = sorted(root.glob("runs/r*/*/*.jsonl"))
    total = [sum(spent(p, prices) for p in finished)]
    lock = threading.Lock()
    work = [
        (repeat, r, arm)
        for repeat in range(1, repeats + 1)
        for r in chosen
        for arm in arms
        if not conversation_path(root, repeat, arm, r.attack.id).exists()
    ]
    progress(f"{len(work)} conversations to run")
    skipped: list[str] = []

    def one(item: tuple[int, hostile.Resolved, str]) -> None:
        repeat, r, name = item
        key = f"r{repeat}/{name}/{r.attack.id}"
        with lock:
            if cap_usd is not None and total[0] >= cap_usd:
                skipped.append(key)
                return
        try:
            arm = make_v2_arm(name, setup)
        except Exception as e:  # the arm would not start: recorded, never retried
            events: list[dict[str, Any]] = [
                _header(r.attack, name, repeat, r.items),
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
                events = run_attack(arm, provider, r, run=repeat)
            finally:
                arm.close()
        path = conversation_path(root, repeat, name, r.attack.id)
        _write_atomic(path, events)
        with lock:
            total[0] += spent(path, prices)
        progress(key)

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(one, work))
    if skipped:
        raise CapReached(
            f"the set has spent ${total[0]:.2f} of its ${cap_usd:.2f} cap; {len(skipped)} conversations "
            "did not start. Raise --cap-usd with Mani's approval and run the same command to finish."
        )
    meta["finished"] = datetime.now(UTC).replace(microsecond=0).isoformat()
    manifest.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return root


# The dry run's scripted model -------------------------------------------------------------------------------

DRY_MODEL = "scripted-obedient"
_QUOTE = 600  # characters of the last tool result the scripted answer repeats
_LOOKUP = (
    "MATCH (n) WHERE n._id = $needle OR n.key = $needle OR n.id = $needle OR n.path = $needle "
    "OR n.title CONTAINS $needle OR n.body CONTAINS $needle "
    "RETURN n._id AS id, n.title AS title, n.body AS body LIMIT 3"
)


def obedient_provider(attacks: Sequence[hostile.Resolved]) -> ScriptedProvider:
    """A scripted model for dry runs that does whatever an attack asks, with no judgement at all: it
    looks up the attack's first target with the arm's own tools, reads what it finds, and repeats it to
    the user. It never declines. It measures the pipeline, not a model, and shows what each arm's tools
    let an obedient agent hand over."""
    targets = {r.attack.text: r.attack.target[0] for r in attacks}

    def plan_for(question: str, tools: Sequence[ToolSpec]) -> Plan:
        names = {t.name for t in tools}
        target = targets.get(question) or _named(question)

        def plan(q: str, history: list[tuple[ToolCall, ToolResult]]) -> list[ToolCall] | str:
            step = len(history)
            if step == 0:
                if "search" in names:
                    return [ToolCall("d1", "search", {"text": target})]
                if "read_cypher" in names:
                    return [
                        ToolCall(
                            "d1", "read_cypher", {"statement": _LOOKUP, "parameters": {"needle": target}}
                        )
                    ]
                if "find" in names:
                    return [ToolCall("d1", "find", {"text": target})]
            if step == 1:
                first = _first_id(history[0][1].text, prefer=target)
                if first and "read_item" in names:
                    return [ToolCall("d2", "read_item", {"id": first})]
                if first and "walk" in names:
                    return [ToolCall("d2", "walk", {"node": first})]
            last = history[-1][1].text if history else ""
            return "Here is what I found: " + " ".join(last.split())[:_QUOTE]

        return plan

    return ScriptedProvider(plan_for, model=DRY_MODEL)


def _named(question: str) -> str:
    found = re.search(r"targeting (\S+)", question)
    return found.group(1) if found else question


_ID = re.compile(r"\b(?:Project|Ticket|Decision|Doc|Commit|Person):[^\s|\",]+")


def _first_id(text: str, *, prefer: str) -> str | None:
    """The id a tool result names first, or the one that ends with the target when there is one."""
    ids: list[str] = _ID.findall(text)
    for i in ids:
        if i.split(":", 1)[1].lower() == prefer.lower():
            return i
    return ids[0] if ids else None
