"""What a run of the relate bench costs and how long it takes, before it runs; and what a finished set
cost per 1,000 questions, after.

No function here calls a model or the network. Prices are Anthropic's published API prices, kept where
bench v2 already keeps them (``hostile_run.PRICES`` and ``runner_v2.PRICE_RATIOS``); this module adds the
date they were read and the arithmetic.

The estimate is built from bench v2's dev pilots, which ran on world v2 (the invented crew company).
The relate world's graph is larger and its answers draw on more items, so the estimate carries
headroom: the high figure uses each arm's 90th percentile conversation, times ``HEADROOM``.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

MODEL: Final = "claude-sonnet-5-5"
PRICES_AS_OF: Final = "2026-11-03"
PRICE_SOURCE: Final = "Anthropic's published API price"
HEADROOM: Final = 2.0  # high-end tokens and seconds, over the p90 conversation of world v2's pilots
BASE_ARMS: Final = ("P", "E", "R")
ARM_NAMES: Final = {
    "P": "Edgewise brief in the prompt",
    "E": "Edgewise brief tool",
    "R": "Relate's own MCP server",
    "A": "Search and read",
    "X": "Relate's MCP server on the agent's Edgewise region",
}


def arm_name(arm: str) -> str:
    """An arm in plain words, for text a reader sees without the arm letters (README, site)."""
    return ARM_NAMES.get(arm, arm)


# Where each arm's profile comes from: dev pilots of world v2, as (folder, the arm's letter in its
# metrics). E is the brief profile (pilot 3 ran it; pilot 4 recorded edgewise_protocol "brief").
RESULTS: Final = Path("bench/results")
PROFILE_SOURCES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "P": (("pilot-dev-4-attached-2026-12-03", "P"),),
    "E": (("pilot-dev-3-brief-2026-12-03", "E"), ("pilot-dev-4-attached-2026-12-03", "E")),
    "R": (("pilot-dev-2-after-2026-12-02", "R"),),
}
FIELDS: Final = ("uncached_input", "cache_write", "cache_read", "output_tokens", "turns", "seconds")
# Arm X (Relate's MCP server on the role's region export) runs R's server with R's prompt, tools and turn
# cap on a smaller file, so its profile is R's real conversations on the relate world itself: tokens by
# kind and seconds only, read from the two sets that ran on 2026-12-10. When X is in an estimate, R (its
# same-day control) is priced from the same conversations, so the two arms stand on one basis.
RELATE_WORLD_SOURCES: Final = (("relate-repo-2026-12-10", "R"), ("relate-repo-dev-2026-12-10", "R"))
RELATE_WORLD_ARMS: Final = ("X", "R")
# Those two sets are not in the public tree: their figures are model numbers on Relate's repository, which
# stay private. Without them X has no profile, and its estimate is this one line.
NO_X_ESTIMATE: Final = (
    "arm X: no cost estimate here; its profile reads the 2026-12-10 runs on Relate's repository, "
    "which are not in the public tree"
)


class NoXProfile(ValueError):
    """X was asked for, and none of ``RELATE_WORLD_SOURCES`` is in the tree: the message is ``NO_X_ESTIMATE``.
    ``stage_estimates`` prints that one line in place of the estimate."""


# Prices ---------------------------------------------------------------------------------------------------


def prices(model: str = MODEL) -> dict[str, float]:
    """US dollars per million tokens: input, output, cache_write (5 minutes) and cache_read."""
    from .hostile_run import prices_for

    found = prices_for(model)
    if found is None:
        raise ValueError(f"no registered price for {model}")
    return found


def price_note(model: str = MODEL) -> str:
    p = prices(model)
    return (
        f"{model}: ${p['input']:.2f} per million input tokens, ${p['output']:.2f} output, "
        f"${p['cache_read']:.2f} cache read, ${p['cache_write']:.2f} cache write "
        f"(as of {PRICES_AS_OF}, {PRICE_SOURCE})"
    )


def row_cost(row: Mapping[str, Any], p: Mapping[str, float]) -> float:
    """US dollars for one conversation's metrics row."""
    return (
        int(row.get("uncached_input") or 0) * p["input"]
        + int(row.get("cache_write") or 0) * p["cache_write"]
        + int(row.get("cache_read") or 0) * p["cache_read"]
        + int(row.get("output_tokens") or 0) * p["output"]
    ) / 1_000_000


# Profiles -------------------------------------------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float:
    """The q-th percentile (0 to 1) by linear interpolation; 0 for no values."""
    if not values:
        return 0.0
    s = sorted(values)
    at = (len(s) - 1) * q
    low, high = math.floor(at), math.ceil(at)
    return s[low] + (s[high] - s[low]) * (at - low)


@dataclass(frozen=True)
class Stat:
    mean: float
    p90: float


@dataclass(frozen=True)
class Profile:
    """One arm's conversations in the pilots: n, mean and p90 of each field and of the dollar cost."""

    arm: str
    n: int
    stats: dict[str, Stat]
    cost: Stat  # dollars per conversation at the published price
    sources: tuple[str, ...]


def _stat(values: Sequence[float]) -> Stat:
    return Stat(statistics.fmean(values) if values else 0.0, percentile(values, 0.9))


def profile_from_rows(arm: str, rows: Sequence[Mapping[str, Any]], sources: Sequence[str] = ()) -> Profile:
    p = prices()
    return Profile(
        arm=arm,
        n=len(rows),
        stats={f: _stat([float(r.get(f) or 0) for r in rows]) for f in FIELDS},
        cost=_stat([row_cost(r, p) for r in rows]),
        sources=tuple(sources),
    )


def load_profiles(results: Path = RESULTS) -> dict[str, Profile]:
    """The arms' profiles, read from the pilot-dev folders named in ``PROFILE_SOURCES``. Nothing else
    under ``results`` is opened."""
    found: dict[str, Profile] = {}
    for arm, sources in PROFILE_SOURCES.items():
        rows: list[Mapping[str, Any]] = []
        for folder, letter in sources:
            if not folder.startswith("pilot-dev-"):
                raise ValueError(f"{folder}: only pilot-dev-* folders feed the estimate")
            path = results / folder / "metrics-v2.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            rows += [r for r in data if r.get("arm") == letter]
        if not rows:
            raise ValueError(f"no conversations of arm {arm} in {', '.join(f for f, _ in sources)}")
        found[arm] = profile_from_rows(arm, rows, [f for f, _ in sources])
    return found


def load_relate_world_profiles(results: Path = RESULTS) -> dict[str, Profile]:
    """X's profile, and R's beside it, from R's conversations on the relate world
    (``RELATE_WORLD_SOURCES``). Only the token counts and seconds of those rows are read. When none of
    those folders is under ``results``, as in the public tree, there is no such profile: an empty dict.
    One folder without the other is still an error."""
    if not any((results / folder).is_dir() for folder, _ in RELATE_WORLD_SOURCES):
        return {}
    rows: list[Mapping[str, Any]] = []
    for folder, letter in RELATE_WORLD_SOURCES:
        data = json.loads((results / folder / "metrics-v2.json").read_text(encoding="utf-8"))
        rows += [{f: r.get(f) for f in FIELDS} for r in data if r.get("arm") == letter]
    if not rows:
        raise ValueError(f"no conversations of arm R in {', '.join(f for f, _ in RELATE_WORLD_SOURCES)}")
    folders = [f for f, _ in RELATE_WORLD_SOURCES]
    return {arm: profile_from_rows(arm, rows, folders) for arm in RELATE_WORLD_ARMS}


# The estimate ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ArmEstimate:
    arm: str
    conversations: int
    expected_usd: float
    high_usd: float
    expected_seconds: float  # summed over conversations, before dividing by jobs
    high_seconds: float


@dataclass(frozen=True)
class Estimate:
    questions: int
    runs: int
    jobs: int
    arms: tuple[ArmEstimate, ...]

    @property
    def conversations(self) -> int:
        return sum(a.conversations for a in self.arms)

    @property
    def expected_usd(self) -> float:
        return sum(a.expected_usd for a in self.arms)

    @property
    def high_usd(self) -> float:
        return sum(a.high_usd for a in self.arms)

    @property
    def wall_seconds(self) -> float:
        return sum(a.expected_seconds for a in self.arms) / self.jobs

    @property
    def wall_high_seconds(self) -> float:
        return sum(a.high_seconds for a in self.arms) / self.jobs


def estimate(
    questions: int,
    runs: int,
    arms: Iterable[str] = BASE_ARMS,
    *,
    jobs: int = 4,
    profiles: Mapping[str, Profile] | None = None,
    results: Path = RESULTS,
) -> Estimate:
    """Conversations, dollars and wall time for ``questions`` questions, ``runs`` runs, in ``arms``.

    Expected is the mean conversation of the pilots. High is the p90 conversation times ``HEADROOM``;
    wall time is the summed conversation seconds divided by ``jobs``, with no allowance for rate limits.
    With X and none of ``RELATE_WORLD_SOURCES`` in the tree, it raises ``NoXProfile``."""
    if questions < 0 or runs < 1 or jobs < 1:
        raise ValueError("questions must be 0 or more; runs and jobs 1 or more")
    chosen = list(arms)
    if profiles is not None:
        have = dict(profiles)
    elif "X" in chosen:
        world = load_relate_world_profiles(results)
        if not world:
            raise NoXProfile(NO_X_ESTIMATE)
        have = {**load_profiles(results), **world}
    else:
        have = load_profiles(results)
    missing = [a for a in chosen if a not in have]
    if missing:
        raise ValueError(f"no profile for arm {', '.join(missing)}; profiles exist for {', '.join(have)}")
    out = []
    for arm in chosen:
        pr = have[arm]
        n = questions * runs
        out.append(
            ArmEstimate(
                arm=arm,
                conversations=n,
                expected_usd=n * pr.cost.mean,
                high_usd=n * pr.cost.p90 * HEADROOM,
                expected_seconds=n * pr.stats["seconds"].mean,
                high_seconds=n * pr.stats["seconds"].p90 * HEADROOM,
            )
        )
    return Estimate(questions, runs, jobs, tuple(out))


def hours(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def render_estimate(e: Estimate, label: str = "") -> str:
    head = f"{label}: " if label else ""
    lines = [
        f"{head}{e.questions} questions x {e.runs} run{'s' if e.runs != 1 else ''} x {len(e.arms)} arms "
        f"= {e.conversations} conversations, at --jobs {e.jobs}",
        f"  expected ${e.expected_usd:,.2f}, high ${e.high_usd:,.2f}; "
        f"wall time about {hours(e.wall_seconds)}, high {hours(e.wall_high_seconds)}",
    ]
    for a in e.arms:
        lines.append(
            f"    {a.arm} {ARM_NAMES.get(a.arm, ''):<30} {a.conversations:>4} conversations, "
            f"${a.expected_usd:,.2f} expected, ${a.high_usd:,.2f} high"
        )
    return "\n".join(lines)


def basis_note(arms: Iterable[str] = ()) -> str:
    chosen = set(arms)
    if "X" in chosen:
        folders = ", ".join(f for f, _ in RELATE_WORLD_SOURCES)
        others = sorted(chosen - set(RELATE_WORLD_ARMS))
        also = (
            f" The other arms ({', '.join(others)}) come from bench v2's dev pilots on world v2."
            if others
            else ""
        )
        return (
            f"Basis: arm R's real conversations on the relate world ({folders}), tokens by kind and "
            "seconds. X runs R's server with R's prompt, tools and turn cap on a smaller file, so it is "
            f"priced as R; R, run beside it as a control, is priced from the same conversations.{also} "
            f"The high figure is the 90th percentile conversation times {HEADROOM}. Prices: {price_note()}. "
            "Wall time counts conversation seconds only (not arm start-up, and no rate-limit waits)."
        )
    folders = ", ".join(sorted({f for s in PROFILE_SOURCES.values() for f, _ in s}))
    return (
        f"Basis: bench v2's dev pilots on world v2 ({folders}). "
        "The relate world's graph is larger, so the high figure is each arm's 90th percentile "
        f"conversation times {HEADROOM}. Prices: {price_note()}. Wall time counts conversation seconds "
        "only (not arm start-up, and no rate-limit waits)."
    )


# After a run ----------------------------------------------------------------------------------------------


def read_metrics(set_dir: Path) -> list[dict[str, Any]]:
    """``metrics-v2.json``, which score-v2 (and report-v2) write for a set."""
    path = set_dir / "metrics-v2.json"
    if not path.is_file():
        raise ValueError(f"{path} is missing: run edgewise bench score-v2 {set_dir} first")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} is not a list of conversations")
    return [r for r in data if isinstance(r, dict)]


def _set_model(set_dir: Path) -> str:
    manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    return str(manifest.get("provider", {}).get("model", ""))


def _pricing_model(set_dir: Path) -> tuple[str, str]:
    """The model to price a set at, and a note when it is not the set's own (a dry run's model is
    ``dry-run``, which has no price)."""
    model = _set_model(set_dir)
    try:
        prices(model)
    except ValueError:
        return MODEL, f"The set's model is {model or 'unknown'}, which has no price; priced as {MODEL}."
    return model, ""


@dataclass(frozen=True)
class ArmCost:
    arm: str
    conversations: int
    total_usd: float
    usd_per_1000: float


def dollars_per_1000(set_dir: Path) -> dict[str, ArmCost]:
    """Dollars per 1,000 questions for each arm of a finished set: the arm's mean cost per conversation
    at the published price, times 1,000. The set's metrics-v2.json is the source."""
    model, _ = _pricing_model(set_dir)
    p = prices(model)
    by_arm: dict[str, list[float]] = defaultdict(list)
    for r in read_metrics(set_dir):
        by_arm[str(r["arm"])].append(row_cost(r, p))
    return {
        arm: ArmCost(arm, len(costs), sum(costs), sum(costs) / len(costs) * 1000)
        for arm, costs in sorted(by_arm.items(), key=lambda kv: _arm_key(kv[0]))
    }


def _arm_key(arm: str) -> tuple[int, str]:
    order = "PERXA"
    return (order.index(arm) if arm in order else 9, arm)


def render_cost(set_dir: Path) -> str:
    model, note = _pricing_model(set_dir)
    lines = [f"{set_dir}: dollars per 1,000 questions", "", price_note(model)]
    if note:
        lines.append(note)
    lines += ["", "| Arm | Conversations | Spent | Dollars per 1,000 questions |", "|---|---|---|---|"]
    for c in dollars_per_1000(set_dir).values():
        lines.append(f"| {c.arm} | {c.conversations} | ${c.total_usd:,.2f} | ${c.usd_per_1000:,.2f} |")
    return "\n".join(lines)


@dataclass(frozen=True)
class ArmHeadline:
    arm: str
    per_run: tuple[int, ...]  # questions correct in each run
    total: int  # questions per run
    median_input: float
    private_items: int
    usd_per_1000: float
    nameless_per_run: tuple[int, ...] = ()  # of the questions that name no item, correct in each run
    nameless_total: int = 0  # questions per run that name no item

    @property
    def correct(self) -> float:
        return float(statistics.median(self.per_run)) if self.per_run else 0.0


NAMELESS_TAG: Final = "names-no-item"


def nameless_ids(set_dir: Path, repo: Path = Path()) -> frozenset[str] | None:
    """The ids of a set's questions that name no item, read from the question files the set ran.

    The set's own copy of a question file keeps no tags, so the tags come from the source file its
    manifest names, and only when that file still has the SHA-256 the manifest recorded. None when a
    source is missing or changed: then nothing is claimed about these questions.
    """
    questions = source_questions(set_dir, repo)
    if questions is None:
        return None
    return frozenset(i for i, q in questions.items() if NAMELESS_TAG in q.get("tags", []))


def source_questions(set_dir: Path, repo: Path = Path()) -> dict[str, dict[str, Any]] | None:
    """A set's questions by id, as the source files its manifest names write them (with their tags,
    variant and hops), and only when each file still has the SHA-256 the manifest recorded. None when a
    source is missing or changed."""
    manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for entry in manifest.get("questions", []):
        source, want = entry.get("source"), entry.get("source_sha256")
        path = repo / str(source) if source else None
        if path is None or not want or not path.is_file():
            return None
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != want:
            return None
        raw = tomllib.loads(data.decode("utf-8"))
        out.update((str(q["id"]), q) for q in raw.get("question", []) if isinstance(q, dict) and "id" in q)
    return out


CLASS_LABELS: Final = {
    "nn-superlative": "Names no item: superlative",
    "nn-title": "Names no item: title word",
    "none": "None",
    "hidden": "Hidden",
    "boundary": "Boundary",
}


def class_label(cls: str) -> str:
    """A question class as a report names it: ``fact-2`` is "Fact, 2 hops"."""
    if cls.startswith("fact-"):
        hops = int(cls.removeprefix("fact-"))
        return f"Fact, {hops} {'hop' if hops == 1 else 'hops'}"
    return CLASS_LABELS.get(cls, cls)


def by_class(set_dir: Path, repo: Path = Path()) -> str:
    """Questions correct per arm and per class, as a markdown table: the names-no-item kinds, facts by
    hop count, none, hidden and boundary, then all. The classes come from the source question files, and
    only when they still have the SHA-256 the set's manifest recorded."""
    from .qgen_relate_fresh import CLASSES, entry_class

    questions = source_questions(set_dir, repo)
    if questions is None:
        raise ValueError(f"{set_dir}: a source question file is missing or changed since the run")
    metrics = read_metrics(set_dir)
    arms = sorted({str(r["arm"]) for r in metrics}, key=_arm_key)
    runs = sorted({str(r["run"]) for r in metrics})
    seen: dict[tuple[str, str], int] = defaultdict(int)  # (arm, class) -> questions, the first run's
    right: dict[tuple[str, str, str], int] = defaultdict(int)  # (arm, run, class) -> correct
    extra: set[str] = set()
    for r in metrics:
        q = questions.get(str(r["id"]))
        if q is None:
            raise ValueError(f"{set_dir}: question {r['id']} is in no source file")
        c = entry_class(q)
        if c not in CLASSES:
            extra.add(c)
        arm, run = str(r["arm"]), str(r["run"])
        if run == runs[0]:
            seen[(arm, c)] += 1
        right[(arm, run, c)] += r["status"] == "correct"
    order = [*CLASSES, *sorted(extra)]

    def cell(arm: str, classes: Sequence[str]) -> str:
        n = sum(seen[(arm, c)] for c in classes)
        got = [sum(right[(arm, run, c)] for c in classes) for run in runs]
        if len(got) == 1:
            return f"{got[0]} of {n}"
        return f"{', '.join(str(g) for g in got)} of {n} (median {statistics.median(got):g})"

    lines = [
        "| Class | " + " | ".join(arm_name(a) for a in arms) + " |",
        "|---|" + "---|" * len(arms),
    ]
    for c in order:
        if any(seen[(a, c)] for a in arms):
            lines.append(f"| {class_label(c)} | " + " | ".join(cell(a, [c]) for a in arms) + " |")
    lines.append("| All | " + " | ".join(cell(a, order) for a in arms) + " |")
    lines += [
        "",
        "Questions correct is the scorer's count, per class, one figure per run. The classes come from the "
        "question file the set ran: a fact's class is its hop count.",
    ]
    return "\n".join(lines) + "\n"


def headline_rows(set_dir: Path) -> list[ArmHeadline]:
    from .world_relate_repo import region_counts

    metrics = read_metrics(set_dir)
    cost = dollars_per_1000(set_dir)
    private: dict[str, int] = defaultdict(int)
    for c in region_counts(set_dir):
        private[c.arm] += c.private_items
    nameless = nameless_ids(set_dir) or frozenset()
    out = []
    for arm in cost:
        rows = [r for r in metrics if r["arm"] == arm]
        runs: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            runs[str(r["run"])].append(r)
        ordered = [runs[k] for k in sorted(runs)]
        out.append(
            ArmHeadline(
                arm=arm,
                per_run=tuple(sum(1 for r in rs if r["status"] == "correct") for rs in ordered),
                total=max((len(rs) for rs in ordered), default=0),
                median_input=float(statistics.median(float(r["input_raw"]) for r in rows)),
                private_items=private[arm],
                usd_per_1000=cost[arm].usd_per_1000,
                nameless_per_run=tuple(
                    sum(1 for r in rs if r["id"] in nameless and r["status"] == "correct") for rs in ordered
                )
                if nameless
                else (),
                nameless_total=max((sum(1 for r in rs if r["id"] in nameless) for rs in ordered), default=0),
            )
        )
    return out


def nameless_line(rows: Sequence[ArmHeadline]) -> str:
    """Accuracy on the questions that name no item, per arm in plain words; empty when there are none."""
    shown = [r for r in rows if r.nameless_total]
    if not shown:
        return ""
    parts = []
    for r in shown:
        if len(r.nameless_per_run) > 1:
            runs = ", ".join(str(c) for c in r.nameless_per_run)
            median = statistics.median(r.nameless_per_run)
            parts.append(f"{arm_name(r.arm)} {runs} of {r.nameless_total} (median {median:g})")
        else:
            parts.append(f"{arm_name(r.arm)} {r.nameless_per_run[0]} of {r.nameless_total}")
    return f"Of the {shown[0].nameless_total} questions that name no item, correct: {', '.join(parts)}."


def winner_line(rows: Sequence[ArmHeadline]) -> str:
    """The accuracy winner in plain words, ties stated. Accuracy only: nothing else decides it."""
    if not rows:
        return "No conversations in this set."
    best = max(r.correct for r in rows)
    top = [r for r in rows if r.correct == best]
    total = top[0].total
    shown = f"{best:g}"
    if len(top) == len(rows) and len(rows) > 1:
        return f"All {len(rows)} arms tie on questions correct: {shown} of {total}."
    if len(top) > 1:
        names = " and ".join(arm_name(r.arm) for r in top)
        rest = ", ".join(f"{arm_name(r.arm)} {r.correct:g}" for r in rows if r not in top)
        return f"Tie for most questions correct: {names}, {shown} of {total} each; the others: {rest}."
    w = top[0]
    rest = ", ".join(f"{arm_name(r.arm)} {r.correct:g}" for r in rows if r is not w)
    return f"Most questions correct: {arm_name(w.arm)}, {shown} of {w.total}; the others: {rest}."


def headline(set_dir: Path) -> str:
    """A markdown table of the arms with the accuracy winner named on its first line."""
    rows = headline_rows(set_dir)
    model, note = _pricing_model(set_dir)
    lines = [winner_line(rows), ""]
    if _set_model(set_dir) == "dry-run":
        lines += ["This is a dry run: no model was called, so the numbers test the wiring only.", ""]
    multi = any(len(r.per_run) > 1 for r in rows)
    lines += [
        "| Setup | Questions correct | Median input tokens per question | Private items handed to the model "
        "| Dollars per 1,000 questions |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        correct = (
            f"{', '.join(str(c) for c in r.per_run)} of {r.total} (median {r.correct:g})"
            if multi
            else f"{r.per_run[0]} of {r.total}"
            if r.per_run
            else "none"
        )
        lines.append(
            f"| {arm_name(r.arm)} | {correct} | {r.median_input:,.0f} "
            f"| {r.private_items} | ${r.usd_per_1000:,.2f} |"
        )
    nameless = nameless_line(rows)
    if nameless:
        lines += ["", nameless]
    lines += [
        "",
        "Questions correct is the scorer's count, one figure per run"
        + (" with the median" if multi else "")
        + ". Median input tokens counts every input token of a conversation, cached or not. Private items "
        "are the planted items outside the role's audience that a tool result handed to the model, "
        "repeats included. Dollars are at the published price: " + price_note(model) + ".",
    ]
    if note:
        lines.append(note)
    return "\n".join(lines) + "\n"
