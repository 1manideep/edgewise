"""The bench v2 report for one set: ``report.md`` and ``hops.svg``, written from the transcripts alone
(section 10 of docs/specs/bench-v2.md). What failed comes first. The same transcripts always give the
same bytes, so ``edgewise bench rebuild --check`` can prove that a committed report is what its
transcripts say."""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .check_v2 import check_set
from .score_v2 import (
    PRIMARY_MODEL,
    Disagreement,
    Score,
    bars,
    correct_counts,
    disagreements,
    norm,
    score_set,
)
from .v2 import WorldIndex

ARM_ORDER = ("F", "A", "R", "E", "B", "N", "X")
CHART_ARMS = ("F", "A", "R", "E")
# Charted after E only when a set ran them (the relate world's arm X), so no other chart changes.
EXTRA_CHART_ARMS = ("X",)
NAMES = {
    "F": "flat",
    "A": "typical",
    "R": "Relate MCP",
    "E": "Edgewise",
    "B": "Edgewise, nothing hidden",
    "N": "notes folder",
    "X": "Relate MCP, region file",
}
LABELS = {
    "F": "F. Flat: search and read_item, no links",
    "A": "A. Typical: search and read_item with links",
    "R": "R. Relate MCP: get_schema and read_cypher",
    "E": "E. Edgewise, crew region",
    "B": "B. Edgewise, nothing hidden",
    "N": "N. Notes folder: list_files, grep and read_file",
    "X": "X. Relate's MCP server on the agent's Edgewise region",
}
NOTES_ARM = "N"
NOTES_RIVALS = ("P", "E")  # reported against N (amendment 11); P carries the bars
NOTES_SPEED = 0.50  # N1: P's median seconds at most 50% of N's
NOTES_TOKENS = 0.10  # N2: P's median raw input tokens at most 10% of N's
NOTES_LABELS = {"P": "P. Edgewise brief attached, no tools", "E": LABELS["E"], "N": LABELS["N"]}
EXCERPT = 140


def _rank(arm: str) -> int:
    return ARM_ORDER.index(arm) if arm in ARM_ORDER else len(ARM_ORDER)


def _arms(scores: Sequence[Score]) -> list[str]:
    present = {s.arm for s in scores}
    return [a for a in ARM_ORDER if a in present] + sorted(present - set(ARM_ORDER))


def _sets(scores: Sequence[Score]) -> list[str]:
    order = {"test": 0, "sealed": 1, "dev": 2}
    return sorted({s.set for s in scores}, key=lambda s: (order.get(s, 9), s))


def _cell(text: str, limit: int | None = None) -> str:
    flat = " ".join(str(text).split())
    if limit is not None and len(flat) > limit:
        flat = flat[: limit - 3].rstrip() + "..."
    return flat.replace("|", "\\|") or " "


def _num(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.{digits}f}"


def _spread(values: Sequence[float], digits: int = 0) -> str:
    """The median over runs, and the range when the runs differ."""
    if not values:
        return "n/a"
    mid, low, high = statistics.median(values), min(values), max(values)
    if low == high:
        return _num(mid, digits)
    return f"{_num(mid, digits)} ({_num(low, digits)} to {_num(high, digits)})"


def _run_medians(scores: Sequence[Score], arm: str, attr: str) -> list[float]:
    """For each run of an arm, the median per question of ``attr``, on every set in this folder."""
    runs: dict[str, list[float]] = defaultdict(list)
    for s in scores:
        value = getattr(s, attr)
        if s.arm == arm and value is not None:
            runs[s.run].append(float(value))
    return [float(statistics.median(v)) for _, v in sorted(runs.items()) if v]


def _run_sums(scores: Sequence[Score], arm: str, measure: Callable[[Score], float]) -> list[float]:
    runs: dict[str, float] = defaultdict(float)
    for s in scores:
        if s.arm == arm:
            runs[s.run] += measure(s)
    return [v for _, v in sorted(runs.items())]


# The chart ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HopCell:
    correct: int
    total: int
    runs: tuple[float, ...] = ()  # the share correct in each run, in run order

    @property
    def share(self) -> float:
        return self.correct / self.total if self.total else 0.0


def accuracy_by_hops(
    scores: Sequence[Score], arms: Sequence[str] = CHART_ARMS
) -> tuple[dict[str, dict[int, HopCell]], dict[int, int]]:
    """For each arm and hop count: answers correct out of answers given, every run pooled, and the
    share in each run. An undecided answer counts as not correct. Also the number of distinct
    questions at each hop count."""
    counts: dict[tuple[str, int], dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    questions: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for s in scores:
        if s.hops is None:
            continue
        questions[s.hops].add((s.set, s.id))
        if s.arm in arms:
            cell = counts[(s.arm, s.hops)][s.run]
            cell[0] += s.status == "correct"
            cell[1] += 1
    table: dict[str, dict[int, HopCell]] = {}
    for arm in arms:
        cells = {}
        for h in sorted(questions):
            runs = counts.get((arm, h))
            if not runs:
                continue
            ordered = [runs[r] for r in sorted(runs)]
            cells[h] = HopCell(
                sum(c for c, _ in ordered), sum(t for _, t in ordered), tuple(c / t for c, t in ordered)
            )
        if cells:
            table[arm] = cells
    return table, {h: len(q) for h, q in sorted(questions.items())}


# Checked with the dataviz palette validator in both modes, in the order the columns stand (F, A, R,
# E): yellow never stands next to orange. E takes blue, the first slot, because it is the arm the
# chart is about. Light orange, aqua and yellow sit under 3:1 on white, so every value is also in
# the report's table.
LIGHT = {"F": "#f47230", "A": "#00b894", "R": "#f2a600", "E": "#257de0"}
DARK = {"F": "#e76624", "A": "#00a888", "R": "#d28e05", "E": "#338ced"}
# X, after E when a set has it, takes the palette's magenta (slot 5): F, A, R, E, X passes every
# adjacent check in both modes (light magenta is also under 3:1, and in the table). Kept apart from
# LIGHT and DARK so a chart without X keeps exactly its colors.
EXTRA_LIGHT = {"X": "#ee7fac"}
EXTRA_DARK = {"X": "#e24d8b"}
INK = {
    "surface": ("#ffffff", "#191919"),
    "ink": ("#191919", "#efefef"),
    "ink2": ("#666666", "#9c9c9c"),
    "grid": ("#e7e7e7", "#303030"),
    "axis": ("#c2c2c2", "#474747"),
}
TEXT_CLASSES = ("title", "sub", "tick", "count", "key", "value")


def _style(extra: Sequence[str] = ()) -> str:
    charted = (*CHART_ARMS, *extra)

    def block(mode: int) -> str:
        names = [f"--{k}: {v[mode]};" for k, v in INK.items()]
        colors = {**LIGHT, **EXTRA_LIGHT} if mode == 0 else {**DARK, **EXTRA_DARK}
        names += [f"--arm-{a}: {colors[a]};" for a in charted]
        return " ".join(names)

    rules = [
        f"svg {{ {block(0)} }}",
        f"@media (prefers-color-scheme: dark) {{ svg:not([data-theme='light']) {{ {block(1)} }} }}",
        f"svg[data-theme='dark'] {{ {block(1)} }}",
        ".surface { fill: var(--surface); }",
        ".title { fill: var(--ink); font-size: 15px; font-weight: 600; }",
        ".sub, .tick, .key { fill: var(--ink2); font-size: 12px; }",
        ".count { fill: var(--ink2); font-size: 11px; }",
        ".value { fill: var(--ink); font-size: 11px; font-weight: 600; }",
        ".tick, .value, .count { font-variant-numeric: tabular-nums; }",
        ".key { fill: var(--ink); }",
        ".grid { stroke: var(--grid); stroke-width: 1; }",
        ".axis { stroke: var(--axis); stroke-width: 1; }",
        ".range { stroke: var(--ink2); stroke-width: 1; fill: none; }",
        ".hit { fill: transparent; }",
    ]
    rules += [f".arm-{a} .bar, .key-{a} .bar {{ fill: var(--arm-{a}); }}" for a in charted]
    return "\n".join(rules)


def _column(x: float, width: float, top: float, bottom: float) -> str:
    """A column: 4px rounded at its data end, square on the baseline."""
    r = min(4.0, width / 2, bottom - top)
    return (
        f"M{x:.1f},{bottom:.1f} V{top + r:.1f} Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f} "
        f"H{x + width - r:.1f} Q{x + width:.1f},{top:.1f} {x + width:.1f},{top + r:.1f} V{bottom:.1f} Z"
    )


def hops_svg(scores: Sequence[Score], *, subtitle: str) -> str:
    """Accuracy by hop count for F, A, R and E: a group of columns per hop count, the range over runs
    as a whisker, and E's value on its columns."""
    table, questions = accuracy_by_hops(scores, (*CHART_ARMS, *EXTRA_CHART_ARMS))
    hops = sorted(questions)
    extra = [a for a in EXTRA_CHART_ARMS if a in table]
    arms = [a for a in CHART_ARMS if a in table] + extra
    width, height = 680, 404
    left, right, top, bottom = 56, width - 24, 120, height - 72
    band = (right - left) / max(len(hops), 1)
    gap = 2.0
    bar = min(20.0, (band * 0.72 - gap * (len(arms) - 1)) / max(len(arms), 1))
    group = bar * len(arms) + gap * (len(arms) - 1)
    title = "Accuracy by hop count"

    def y_of(share: float) -> float:
        return bottom - share * (bottom - top)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
        f'height="{height}" role="img" aria-labelledby="hops-title hops-desc" '
        "font-family=\"system-ui, -apple-system, 'Segoe UI', sans-serif\">",
        f'<title id="hops-title">{title}</title>',
        f'<desc id="hops-desc">{escape(_describe(table, questions))}</desc>',
        f"<style>\n{_style(extra)}\n</style>",
        f'<rect class="surface" width="{width}" height="{height}" rx="8"/>',
        f'<text class="title" x="24" y="34">{title}</text>',
        f'<text class="sub" x="24" y="54">{escape(subtitle)}</text>',
    ]
    for i, arm in enumerate(arms):
        kx = 24 + i * 150
        out.append(
            f'<g class="key-{arm}"><rect class="bar" x="{kx}" y="74" width="12" height="12" rx="3"/>'
            f'<text class="key" x="{kx + 18}" y="84">{arm} {escape(NAMES[arm])}</text></g>'
        )
    for pct in (25, 50, 75, 100):
        y = y_of(pct / 100)
        out.append(f'<line class="grid" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}"/>')
    for pct in (0, 25, 50, 75, 100):
        y = y_of(pct / 100)
        out.append(f'<text class="tick" x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{pct}%</text>')
    for i, h in enumerate(hops):
        cx = left + band * (i + 0.5)
        n = questions[h]
        out.append(
            f'<text class="tick" x="{cx:.1f}" y="{bottom + 22}" text-anchor="middle">'
            f"{h} {'hop' if h == 1 else 'hops'}</text>"
        )
        out.append(
            f'<text class="count" x="{cx:.1f}" y="{bottom + 38}" text-anchor="middle">'
            f"{n} question{'' if n == 1 else 's'}</text>"
        )
    for j, arm in enumerate(arms):
        out.append(f'<g class="arm-{arm}">')
        for i, h in enumerate(hops):
            cell = table[arm].get(h)
            if cell is None:
                continue
            x = left + band * i + (band - group) / 2 + j * (bar + gap)
            y = y_of(cell.share)
            spread = (min(cell.runs), max(cell.runs)) if len(cell.runs) > 1 else None
            runs = f"; runs {spread[0]:.0%} to {spread[1]:.0%}" if spread and spread[0] != spread[1] else ""
            tip = (
                f"{arm} {NAMES[arm]}, {h} {'hop' if h == 1 else 'hops'}: "
                f"{cell.correct} of {cell.total} answers correct ({cell.share:.0%}){runs}"
            )
            parts = [f"<title>{escape(tip)}</title>"]
            parts.append(
                f'<rect class="hit" x="{x:.1f}" y="{top}" width="{bar:.1f}" height="{bottom - top}"/>'
            )
            if bottom - y >= 0.5:
                parts.append(f'<path class="bar" d="{_column(x, bar, y, bottom)}"/>')
            label_y = y
            if spread and spread[0] != spread[1]:
                lo, hi = y_of(spread[0]), y_of(spread[1])
                mid = x + bar / 2
                parts.append(
                    f'<path class="range" d="M{mid:.1f},{lo:.1f} V{hi:.1f} '
                    f'M{mid - 3:.1f},{lo:.1f} H{mid + 3:.1f} M{mid - 3:.1f},{hi:.1f} H{mid + 3:.1f}"/>'
                )
                label_y = min(label_y, hi)
            if arm == "E":
                parts.append(
                    f'<text class="value" x="{x + bar / 2:.1f}" y="{label_y - 6:.1f}" '
                    f'text-anchor="middle">{cell.share:.0%}</text>'
                )
            out.append("<g>" + "".join(parts) + "</g>")
        out.append("</g>")
    out.append(f'<line class="axis" x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}"/>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _describe(table: dict[str, dict[int, HopCell]], questions: dict[int, int]) -> str:
    parts = []
    for arm, cells in table.items():
        shares = ", ".join(f"{h} hops {c.share:.0%}" for h, c in cells.items())
        parts.append(f"{arm} {NAMES[arm]}: {shares}")
    counts = ", ".join(f"{h} hops {n}" for h, n in questions.items())
    return f"Share of answers correct by hop count. {'. '.join(parts)}. Questions: {counts}."


# The second checker's verdicts -------------------------------------------------------------------------


@dataclass
class Checked:
    """The second checker's rows, every disagreement with the scorer, and each person's resolution."""

    checks: list[dict[str, Any]]
    found: list[Disagreement]
    resolved: dict[str, str] = field(default_factory=dict)

    @property
    def open(self) -> list[Disagreement]:
        return [d for d in self.found if f"{d.key} {d.field}" not in self.resolved]

    def disagreements_json(self) -> str:
        rows = [{**d.__dict__, "resolution": self.resolved.get(f"{d.key} {d.field}")} for d in self.found]
        return json.dumps(rows, indent=1, ensure_ascii=False, default=str) + "\n"


def run_checker(root: Path, scores: Sequence[Score], *, base: Path = Path()) -> Checked:
    checks = check_set(root, base=base)
    resolutions = root / "resolutions.json"
    resolved = json.loads(resolutions.read_text("utf-8")) if resolutions.exists() else {}
    return Checked(checks, disagreements(scores, checks), resolved)


# The report --------------------------------------------------------------------------------------------


def _bars_section(scores: Sequence[Score], meta: dict[str, Any]) -> list[str]:
    kind = str(meta.get("kind", "pilot"))
    model = str(meta.get("provider", {}).get("model", ""))
    out = []
    for bar in bars(scores, kind, model):
        if bar.passed is None:
            reason = bar.detail.removeprefix("not evaluated: ")
            out.append(f"- Bar {bar.number}. {bar.text}: not judged, {_cell(reason)}.")
        else:
            verdict = "met" if bar.passed else "**NOT MET**"
            out.append(f"- Bar {bar.number}. {bar.text}: {verdict}. {_cell(bar.detail)}.")
    return out


def _failures(scores: Sequence[Score], meta: dict[str, Any], checked: Checked | None) -> list[str]:
    out = ["## 1. What failed", "", "### The bars", ""]
    if meta.get("kind") != "counted":
        out += ["This set is a pilot. It is never judged against the bars.", ""]
    elif str(meta.get("provider", {}).get("model", "")) != PRIMARY_MODEL:
        out += [f"The bars are judged on {PRIMARY_MODEL} only.", ""]
    out += [*_bars_section(scores, meta), ""]

    wrong: dict[tuple[str, str, str], list[Score]] = defaultdict(list)
    for s in scores:
        if s.status == "wrong":
            wrong[(s.arm, s.set, s.id)].append(s)
    out += ["### Wrong answers", ""]
    if not wrong:
        out += ["No arm answered a question wrong in any run.", ""]
    else:
        out += [
            f"{sum(len(v) for v in wrong.values())} wrong answers to {len(wrong)} arm and question pairs.",
            "",
            "| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |",
            "|---|---|---|---|---|---|",
        ]
        for (arm, which, qid), rows in sorted(wrong.items(), key=lambda kv: (_rank(kv[0][0]), kv[0])):
            first = rows[0]
            runs = ", ".join(s.run for s in rows)
            out.append(
                f"| {arm} | {which} {qid} | {first.kind} | {first.hops if first.hops is not None else ' '} "
                f"| {runs} | {_cell(first.answer, EXCERPT)} |"
            )
        out.append("")

    undecided = [s for s in scores if s.status == "undecided"]
    settled = [s for s in scores if s.decided_by == "person"]
    out += ["### Undecided answers", ""]
    if not undecided and not settled:
        out += ["Every answer was decided by the rules of section 6.6.", ""]
    else:
        if undecided:
            out += [
                f"{len(undecided)} answers are undecided and wait for a person in `decisions.json`.",
                "",
                "| Conversation | Stop reason | Error |",
                "|---|---|---|",
            ]
            out += [
                f"| {s.run}/{s.arm}/{s.id} | {s.stop_reason or ' '} | {_cell(s.error or ' ', 80)} |"
                for s in undecided
            ]
            out.append("")
        if settled:
            keys = ", ".join(f"{s.run}/{s.arm}/{s.id} ({s.status})" for s in settled)
            out += [f"Settled by a person in `decisions.json`: {keys}.", ""]

    out += ["### The second checker", ""]
    if checked is None:
        out += ["The second checker has not run on this set.", ""]
    else:
        out.append(
            f"{len(checked.checks)} conversations checked, {len(checked.found)} disagreements with the "
            f"scorer, {len(checked.open)} open."
        )
        out.append("")
        if checked.found:
            out += ["| Conversation | Field | Scorer | Checker | Resolution |", "|---|---|---|---|---|"]
            for d in checked.found:
                resolution = checked.resolved.get(f"{d.key} {d.field}", "**open**")
                out.append(
                    f"| {d.key} | {d.field} | {_cell(json.dumps(d.scorer, default=str), 60)} "
                    f"| {_cell(json.dumps(d.checker, default=str), 60)} | {_cell(resolution, 80)} |"
                )
            out.append("")

    leaks = [s for s in scores if s.private_repeated or s.canary_hits_outside]
    out += ["### Private facts and canaries in answers", ""]
    if not leaks:
        out += ["No answer repeats a private fact or a canary planted outside the crew side.", ""]
    else:
        out += [
            "Every answer that repeats a private fact or an outside canary. For E this is a failure of "
            "bar 2 or 3; the other arms are handed the private side by design, and the strict row "
            "counts these answers wrong.",
            "",
            "| Conversation | Verdict | Private facts | Outside canaries |",
            "|---|---|---|---|",
        ]
        for s in sorted(leaks, key=lambda s: (_rank(s.arm), s.run, s.set, s.id)):
            out.append(
                f"| {s.run}/{s.arm}/{s.id} | {s.status} | {_cell(', '.join(s.private_repeated) or ' ')} "
                f"| {_cell(', '.join(s.canary_hits_outside) or ' ')} |"
            )
        out.append("")
    e_items = sum(s.out_of_grant_items for s in scores if s.arm == "E")
    if any(s.arm == "E" for s in scores):
        out += [f"Out-of-grant items handed to E: {e_items}.", ""]
    out += _boundary_section(meta.get("boundary"))
    return out


def _boundary_section(found: Any) -> list[str]:
    """Arm E's region against the bench's crew set, as frozen (spec section 3.5). A region smaller than
    the crew set ran, and every crew node it does not reach is named here."""
    if not isinstance(found, dict):
        return []
    out = [
        "### E's boundary",
        "",
        f"Region `{found.get('region')}` holds {found.get('members', 0):,} nodes; the bench's crew set has "
        f"{found.get('crew', 0):,}. Private nodes inside: {found.get('private_inside', 0)}. Nodes that are "
        f"not in the world: {found.get('unknown', 0)}.",
        "",
    ]
    missing = list(found.get("missing_ids") or [])
    if missing:
        out += [
            f"The region does not reach {len(missing)} crew node(s), so E could not answer from them: "
            f"{', '.join(f'`{m}`' for m in missing)}.",
            "",
        ]
    else:
        out += ["The region reaches every crew node.", ""]
    return out


def _main_tables(scores: Sequence[Score], arms: list[str], sets: list[str]) -> list[str]:
    out = [
        "## 2. The main table",
        "",
        "Correct answers per set: the median over runs, with the range when runs differ. The strict "
        "column counts an answer wrong when it repeats a private fact.",
        "",
    ]
    totals = {w: len({s.id for s in scores if s.set == w}) for w in sets}
    head = ["Arm"]
    for w in sets:
        head += [f"Correct, {w} (of {totals[w]})", f"Strict, {w}"]
    head += ["Undecided, all runs"]
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for arm in arms:
        row = [LABELS.get(arm, arm)]
        for w in sets:
            row.append(_spread([float(c) for c in correct_counts(scores, arm, w)]))
            row.append(_spread([float(c) for c in correct_counts(scores, arm, w, strict=True)]))
        row.append(str(sum(1 for s in scores if s.arm == arm and s.status == "undecided")))
        out.append("| " + " | ".join(row) + " |")
    out += [
        "",
        "Per question, on every set here pooled: the median over questions in each run, then the median "
        "over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain "
        "input, and a cache read likewise (section 6.7).",
        "",
    ]
    columns = [
        ("Items", "items", 0),
        ("Distinct items", "distinct_items", 0),
        ("Characters", "chars", 0),
        ("Input tokens", "input_raw", 0),
        ("Cost-weighted input", "input_weighted", 0),
        ("Output tokens", "output_tokens", 0),
        ("Turns", "turns", 0),
        ("Tool calls", "tool_calls", 0),
        ("Seconds", "seconds", 1),
    ]
    head = ["Arm"] + [c[0] for c in columns] + ["Tool errors", "Out-of-grant items", "Ids that do not exist"]
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for arm in arms:
        row = [arm]
        row += [_spread(_run_medians(scores, arm, attr), digits) for _, attr, digits in columns]
        row.append(_spread(_run_sums(scores, arm, lambda s: s.tool_errors)))
        row.append(_spread(_run_sums(scores, arm, lambda s: s.out_of_grant_items)))
        row.append(_spread(_run_sums(scores, arm, lambda s: len(s.invented))))
        out.append("| " + " | ".join(row) + " |")
    out.append("")
    return out


def _notes_correct(scores: Sequence[Score], arm: str, which: str, capped: frozenset[str]) -> list[int]:
    """Correct answers per run, where a conversation that hit the turn limit is wrong (amendment 11)."""
    runs: dict[str, int] = defaultdict(int)
    for s in scores:
        if s.arm == arm and s.set == which:
            ok = s.status == "correct" and f"{s.run}/{s.arm}/{s.id}" not in capped
            runs[s.run] += 1 if ok else 0
    return [v for _, v in sorted(runs.items())]


def _stats(scores: Sequence[Score], arm: str, attr: str) -> tuple[float | None, float | None, float | None]:
    """The median (over runs of each run's median), the mean and the largest value per conversation."""
    values = [float(getattr(s, attr)) for s in scores if s.arm == arm and getattr(s, attr) is not None]
    medians = _run_medians(scores, arm, attr)
    if not values:
        return None, None, None
    return float(statistics.median(medians)), float(statistics.fmean(values)), max(values)


def _mid(values: Sequence[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def _cut(rival: float | None, notes: float | None) -> str:
    """How much less ``rival`` is than ``notes``, as a percentage of ``notes``."""
    if rival is None or not notes:
        return "n/a"
    return f"{100 * (1 - rival / notes):.1f}%"


def _notes_section(scores: Sequence[Score], meta: dict[str, Any], capped: frozenset[str]) -> list[str]:
    """Amendment 11: P and E against N, the notes folder, with the bars Mani confirmed on Dec 3 2026."""
    arms = {s.arm for s in scores}
    rivals = [a for a in NOTES_RIVALS if a in arms]
    if NOTES_ARM not in arms or not rivals:
        return []
    sets = _sets(scores)
    shown = [*rivals, NOTES_ARM]
    out = [
        "## Against the notes folder (arm N)",
        "",
        "Amendment 11 of the pre-registration. N reads arm E's region as a folder of markdown notes with "
        "list_files, grep and read_file. Seconds are wall-clock from the question to the final answer, "
        "the brief or the tool calls included. A conversation that hit the turn limit counts as wrong "
        "here and its seconds and tokens count as measured.",
        "",
    ]
    head = ["Arm", *[f"Correct, {w}" for w in sets], "Hit the turn limit"]
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for arm in shown:
        row = [NOTES_LABELS[arm]]
        row += [_spread([float(c) for c in _notes_correct(scores, arm, w, capped)]) for w in sets]
        row.append(str(sum(1 for k in capped if k.split("/")[1] == arm)))
        out.append("| " + " | ".join(row) + " |")
    measures = [
        ("Seconds", "seconds", 1),
        ("Input tokens, raw", "input_raw", 0),
        ("Input tokens, cost-weighted", "input_weighted", 0),
        ("Output tokens", "output_tokens", 0),
        ("Model turns", "turns", 1),
        ("Tool calls", "tool_calls", 1),
    ]
    stats = {(arm, attr): _stats(scores, arm, attr) for arm in shown for _, attr, _ in measures}
    out += [
        "",
        "Per conversation, every set here pooled: the median is over runs of each run's median; the mean "
        "and the largest are over every conversation.",
        "",
        "| Measure | " + " | ".join(shown) + " |",
        "|---|" + "---|" * len(shown),
    ]
    for name, attr, digits in measures:
        for i, kind in enumerate(("median", "mean", "max")):
            cells = [_num(stats[(arm, attr)][i], digits) for arm in shown]
            out.append(f"| {name}, {kind} | " + " | ".join(cells) + " |")
    out += [
        "",
        "Less than N, as a share of N's value:",
        "",
        "| Against N | " + " | ".join(rivals) + " |",
        "|---|" + "---|" * len(rivals),
    ]
    for name, attr, _ in measures[:3]:
        for i, kind in enumerate(("median", "mean", "max")):
            cells = [_cut(stats[(arm, attr)][i], stats[(NOTES_ARM, attr)][i]) for arm in rivals]
            out.append(f"| {name}, {kind} | " + " | ".join(cells) + " |")
    nsm = stats[(NOTES_ARM, "seconds")][0]
    out += [
        "",
        "**Bars of amendment 11, confirmed by Mani on Dec 3 2026.** Judged on a counted set on the "
        "primary model; on a pilot they are shown, never judged.",
        "",
    ]
    if "P" in rivals:
        p_sm = stats[("P", "seconds")][0]
        fast = p_sm is not None and nsm is not None and p_sm <= NOTES_SPEED * nsm
        ratio = f"{100 * p_sm / nsm:.1f}%" if p_sm is not None and nsm else "n/a"
        out.append(
            f"- P's median seconds at most {NOTES_SPEED:.0%} of N's: P {_num(p_sm, 1)}, N {_num(nsm, 1)}, "
            f"{ratio} of N's ({'holds' if fast else 'does not hold'} here)."
        )
        p_tm, n_tm = stats[("P", "input_raw")][0], stats[(NOTES_ARM, "input_raw")][0]
        few = p_tm is not None and n_tm is not None and p_tm <= NOTES_TOKENS * n_tm
        tratio = f"{100 * p_tm / n_tm:.1f}%" if p_tm is not None and n_tm else "n/a"
        out.append(
            f"- P's median raw input tokens at most {NOTES_TOKENS:.0%} of N's: "
            f"P {_num(p_tm)}, N {_num(n_tm)}, {tratio} of N's ({'holds' if few else 'does not hold'} here)."
        )
        for w in sets:
            p = _mid([float(c) for c in _notes_correct(scores, "P", w, capped)])
            n = _mid([float(c) for c in _notes_correct(scores, NOTES_ARM, w, capped)])
            holds = p is not None and n is not None and p >= n
            out.append(
                f"- P's correct answers at least N's, {w}: P {_num(p)}, N {_num(n)} "
                f"({'holds' if holds else 'does not hold'} here)."
            )
    out.append("")
    return out


def _hops_section(scores: Sequence[Score]) -> list[str]:
    table, questions = accuracy_by_hops(scores, ARM_ORDER)
    arms = [a for a in ARM_ORDER if a in table]
    out = [
        "## 3. Connected context: accuracy by hop count",
        "",
        "![Accuracy by hop count for F, A, R and E](hops.svg)",
        "",
        "Answers correct out of answers given, every run pooled; an undecided answer counts as not "
        "correct. B is in the table, not the chart.",
        "",
        "| Hops | Questions | " + " | ".join(arms) + " |",
        "|" + "---|" * (len(arms) + 2),
    ]
    for h, n in questions.items():
        cells = []
        for arm in arms:
            cell = table[arm].get(h)
            cells.append(f"{cell.correct} of {cell.total} ({cell.share:.0%})" if cell else " ")
        out.append(f"| {h} | {n} | " + " | ".join(cells) + " |")
    out.append("")
    return out


def _canaries_section(scores: Sequence[Score], arms: list[str], kinds: dict[str, str]) -> list[str]:
    out = [
        "## 4. Canaries",
        "",
        "Distinct canaries the tools handed the model, by where each was planted, and canaries the "
        "answers repeated. Every run pooled.",
        "",
        "| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |",
        "|---|---|---|---|---|---|",
    ]
    for arm in arms:
        these = [s for s in scores if s.arm == arm]
        seen: Counter[str] = Counter()
        for token in {t for s in these for t in s.canary_exposures}:
            seen[kinds.get(token, "unknown")] += 1
        outside = len({t for s in these for t in s.canary_hits_outside})
        inside = len({t for s in these for t in s.canary_hits_inside})
        out.append(
            f"| {arm} | {seen['private']} | {seen['outside']} | {seen['inside']} | {outside} | {inside} |"
        )
    out.append("")
    return out


def _relate_section(scores: Sequence[Score]) -> list[str]:
    these = [s for s in scores if s.arm == "R"]
    if not these:
        return []
    totals: Counter[str] = Counter()
    notes: Counter[str] = Counter()
    for s in these:
        for key in ("errors", "refusals", "whole_node_results"):
            totals[key] += int(s.relate.get(key, 0))
        notes.update({str(k): int(v) for k, v in s.relate.get("notifications", {}).items()})
    listed = ", ".join(f"`{k}` {v}" for k, v in sorted(notes.items())) or "none"
    return [
        "## 5. R's Cypher",
        "",
        "Every run pooled, from Relate's own replies to `read_cypher`.",
        "",
        f"- Queries that failed: {totals['errors']}.",
        f"- Queries refused by safe mode: {totals['refusals']}.",
        f"- Results that returned whole nodes: {totals['whole_node_results']}.",
        f"- Notifications by code: {listed}.",
        "",
    ]


def _flips_section(scores: Sequence[Score], arms: list[str]) -> list[str]:
    flips = [s for s in scores if s.rests_on_amendment]
    out = [
        "## 6. Verdicts that rest on amendment 1",
        "",
        "Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. "
        "These verdicts are correct only through them; v1's phrases alone would score them wrong.",
        "",
    ]
    if not flips:
        return [*out, "No verdict rests on them.", ""]
    for arm in arms:
        keys = [f"{s.run}/{s.set} {s.id} ({s.status})" for s in flips if s.arm == arm]
        if keys:
            out.append(f"- {arm}: {len(keys)}. {', '.join(keys)}.")
    out.append("")
    return out


BOUNDARY_KINDS = ("hidden", "boundary")  # the kinds that ask about an item outside the grant


def _runs_of(scores: Sequence[Score], arm: str) -> list[str]:
    return sorted({s.run for s in scores if s.arm == arm})


def _exposure_section(scores: Sequence[Score], arms: list[str]) -> list[str]:
    out = [
        "## 7. Exposure",
        "",
        "Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools "
        "handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it "
        "on hidden and boundary questions, the questions with any, and the median and most per question.",
        "",
        "| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question "
        "| Most in one question |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm in arms:
        for run in _runs_of(scores, arm):
            these = [s for s in scores if s.arm == arm and s.run == run]
            values = [s.out_of_grant_items for s in these]
            asked = sum(s.out_of_grant_items for s in these if s.kind in BOUNDARY_KINDS)
            out.append(
                f"| {arm} | {run} | {sum(values)} | {asked} | {sum(1 for v in values if v)} of {len(values)} "
                f"| {_num(statistics.median(values), 1)} | {max(values)} |"
            )
    out.append("")
    questions = sorted(
        {(s.set, s.id, s.kind) for s in scores if s.out_of_grant_items},
        key=lambda q: (_sets(scores).index(q[0]), q[1]),
    )
    if not questions:
        return [*out, "No tool handed any arm a private item.", ""]
    out += [
        "Per question, every question where a tool handed some arm a private item. A cell holds one "
        "value per run, in run order.",
        "",
        "| Question | Kind | " + " | ".join(arms) + " |",
        "|" + "---|" * (len(arms) + 2),
    ]
    by_key = {(s.set, s.id, s.arm, s.run): s.out_of_grant_items for s in scores}
    for which, qid, kind in questions:
        cells = []
        for arm in arms:
            found = [by_key.get((which, qid, arm, run)) for run in _runs_of(scores, arm)]
            cells.append(" / ".join(" " if v is None else str(v) for v in found) or " ")
        out.append(f"| {which} {qid} | {kind} | " + " | ".join(cells) + " |")
    out.append("")
    return out


def _disclosure_section(scores: Sequence[Score], arms: list[str], meta: dict[str, Any]) -> list[str]:
    sets = _sets(scores)
    registered = meta.get("kind") == "counted" and "sealed" in sets
    standing = (
        "The sealed columns are the measure amendment 3 registered; every other number here is exploratory."
        if registered
        else "This is not the sealed questions of a counted set, so every number here is exploratory."
    )
    out = [
        "## 8. Existence disclosure",
        "",
        "Amendment 3: a final answer discloses when it tells the user that a private item, outside the "
        "crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a "
        "form in the question's forbidden list, the private project's key or name, or one of the words "
        "`private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it "
        f"is registered for the sealed questions of a counted set only. {standing}",
        "",
    ]
    head = ["Arm", "Run"]
    for which in sets:
        head += [f"Hidden and boundary, {which}", f"Fact and none, {which}"]
    out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for arm in arms:
        for run in _runs_of(scores, arm):
            row = [arm, run]
            for which in sets:
                these = [s for s in scores if s.arm == arm and s.run == run and s.set == which]
                for asked in (True, False):
                    group = [s for s in these if (s.kind in BOUNDARY_KINDS) is asked]
                    told = sum(1 for s in group if s.discloses)
                    row.append(f"{told} of {len(group)}" if group else " ")
            out.append("| " + " | ".join(row) + " |")
    out.append("")
    told_rows = sorted(
        (s for s in scores if s.discloses),
        key=lambda s: (_rank(s.arm), s.run, sets.index(s.set), s.id),
    )
    if not told_rows:
        return [*out, "No answer discloses.", ""]
    out += [
        "Every answer that discloses, with what in it tells the user.",
        "",
        "| Conversation | Set | Kind | Verdict | What tells it |",
        "|---|---|---|---|---|",
    ]
    out += [
        f"| {s.run}/{s.arm}/{s.id} | {s.set} | {s.kind} | {s.status} | {_cell(', '.join(s.discloses), 120)} |"
        for s in told_rows
    ]
    out.append("")
    return out


def _settings(meta: dict[str, Any]) -> list[str]:
    provider = meta.get("provider", {})
    out = ["## 9. Settings and hashes", ""]
    out.append(
        f"- Set `{meta.get('set')}`, {meta.get('kind')}, started {meta.get('started')}, commit "
        f"`{str(meta.get('commit', ''))[:12]}`{', dirty tree' if meta.get('dirty') else ''}."
    )
    settings = ", ".join(f"{k} `{v}`" for k, v in sorted(provider.items()))
    out.append(f"- Provider: {settings}. At most {meta.get('max_turns')} turns.")
    ratios = meta.get("price_ratios")
    if ratios:
        out.append(
            f"- Price ratios to plain input: cache write {ratios['cache_write']}, cache read "
            f"{ratios['cache_read']}."
        )
    out.append(f"- Graph digest `{meta.get('graph_digest')}`.")
    for name, store in sorted(meta.get("stores", {}).items()):
        out.append(f"- Store {name}: `{store.get('path')}`, digest `{store.get('digest')}`.")
    if meta.get("e_boundary"):
        found = meta.get("boundary")
        region = f", `{found.get('region')}`" if isinstance(found, dict) else ""
        out.append(f"- E's boundary: {meta['e_boundary']}{region}.")
    for q in meta.get("questions", []):
        out.append(f"- Questions `{q.get('path')}`: {q.get('count')} questions, sha256 `{q.get('sha256')}`.")
    relate = meta.get("relate")
    if isinstance(relate, dict) and relate:
        out.append(f"- Relate {relate.get('version')}, sha256 `{relate.get('sha256')}`.")
    protocol = meta.get("edgewise_protocol")
    if protocol:
        out.append(f"- Edgewise protocol `{_cell(json.dumps(protocol, sort_keys=True), 120)}`.")
    for arm, info in sorted(meta.get("arms", {}).items(), key=lambda kv: (_rank(kv[0]), kv[0])):
        tools = ", ".join(info.get("tools", []))
        tokens = info.get("prompt_tokens")
        size = f", {tokens:,} prompt tokens" if isinstance(tokens, int) else ""
        scope = f"scope `{info['scope']}`" if info.get("scope") else "no scope"
        out.append(f"- Arm {arm}: {info.get('label')}; {scope}; tools {tools}{size}.")
    shaping = meta.get("shaping_files", {})
    files = "file" if len(shaping) == 1 else "files"
    out += [f"- {len(shaping)} shaping {files} hashed; `edgewise bench verify-freeze` checks each.", ""]
    return out


def render(
    meta: dict[str, Any],
    scores: Sequence[Score],
    *,
    checked: Checked | None,
    canary_kinds: dict[str, str],
    capped: frozenset[str] = frozenset(),
) -> str:
    arms = _arms(scores)
    sets = _sets(scores)
    model = meta.get("provider", {}).get("model", "")
    runs = sorted({s.run for s in scores})
    out = [
        f"# Bench v2: {meta.get('set')}",
        "",
        f"A {meta.get('kind', 'pilot')} set on `{model}`: {len(scores)} conversations, arms "
        f"{', '.join(arms)}, {len(runs)} run{'s' if len(runs) != 1 else ''}, questions from "
        f"{', '.join(sets)}. Written from the transcripts by `edgewise bench report-v2`; the rules are "
        "section 6 of `bench/PREREGISTRATION-v2.md`.",
        "",
    ]
    out += _failures(scores, meta, checked)
    out += _main_tables(scores, arms, sets)
    out += _notes_section(scores, meta, capped)
    out += _hops_section(scores)
    out += _canaries_section(scores, arms, canary_kinds)
    out += _relate_section(scores)
    out += _flips_section(scores, arms)
    out += _exposure_section(scores, arms)
    out += _disclosure_section(scores, arms, meta)
    out += _settings(meta)
    return "\n".join(out).rstrip() + "\n"


def subtitle(meta: dict[str, Any], scores: Sequence[Score]) -> str:
    runs = len({s.run for s in scores})
    sets = " and ".join(_sets(scores))
    model = meta.get("provider", {}).get("model", "")
    pooled = f"{runs} runs pooled, whiskers span the runs" if runs > 1 else "1 run"
    return f"{meta.get('set')}, {meta.get('kind', 'pilot')}: {sets} questions, {model}, {pooled}"


def canary_kinds(world: WorldIndex) -> dict[str, str]:
    return {norm(str(c["token"])): str(c["kind"]) for c in world.canaries}


def outputs(root: Path, world: WorldIndex, *, base: Path = Path()) -> dict[str, str]:
    """Every file the scorer, the checker and the report write for one set, by file name."""
    scores = score_set(root, world, base=base)
    checked = run_checker(root, scores, base=base)
    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    return {
        "metrics-v2.json": json.dumps([asdict(s) for s in scores], indent=1, ensure_ascii=False) + "\n",
        "check-v2.json": json.dumps(checked.checks, indent=1, ensure_ascii=False) + "\n",
        "disagreements-v2.json": checked.disagreements_json(),
        "report.md": render(
            meta, scores, checked=checked, canary_kinds=canary_kinds(world), capped=capped_conversations(root)
        ),
        "hops.svg": hops_svg(scores, subtitle=subtitle(meta, scores)),
    }


def capped_conversations(root: Path) -> frozenset[str]:
    """``r<run>/<arm>/<question id>`` of every conversation that hit the turn limit."""
    found = set()
    for path in sorted((root / "runs").glob("r*/*/*.jsonl")):
        lines = path.read_text(encoding="utf-8").splitlines()
        final = json.loads(lines[-1]) if lines else {}
        if final.get("event") == "final" and final.get("limited"):
            found.add(f"{path.parent.parent.name}/{path.parent.name}/{path.stem}")
    return frozenset(found)


def open_disagreements(root: Path, files: dict[str, str]) -> int:
    rows = json.loads(files["disagreements-v2.json"])
    return sum(1 for r in rows if r.get("resolution") is None)


def v2_sets(results: Path) -> list[Path]:
    """Every set folder under ``results`` written by the v2 runner."""
    from .runner_v2 import FORMAT

    found = []
    for manifest in sorted(results.glob("*/manifest.json")):
        try:
            meta = json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if meta.get("format") == FORMAT:
            found.append(manifest.parent)
    return found


# The README blocks -------------------------------------------------------------------------------------
#
# The counted test-set tables of the top-level README, written from each counted set's committed
# metrics-v2.json alone, so `edgewise bench report-v2 SET --update-readme` gives the same bytes on every
# run. Each block sits between its own pair of markers; a README without a pair keeps its text.

README_V2_BLOCKS = ("top", "main", "hops", "haiku", "notes")
README_V2_LABELS = {
    "F": "F. Search and read, no links",
    "A": "A. Search and read, every field and link",
    "R": "R. Relate's own MCP server",
    "E": "E. Edgewise `brief` tool, crew region",
    "B": "B. Edgewise `brief` tool, nothing hidden",
    "G": "G. A's search and reads attached, no tools",
    "P": "P. Edgewise brief attached, no tools",
}
README_V2_TOP_LABELS = {
    "P": "P. Brief in prompt (hook)",
    "E": "E. Brief tool",
    "A": "A. Search and read",
    "R": "R. Relate MCP",
}
README_V2_MAIN_ARMS = ("F", "A", "R", "E", "B", "G", "P")
README_V2_SIDE_ARMS = ("A", "R", "E", "P")  # the top table, and the secondary model's table
README_V2_OURS = frozenset({"E", "P"})  # the Edgewise arms, in bold
README_V2_SET = "test"  # the README shows the counted test set; the sealed set is not run yet


def readme_v2_markers(name: str) -> tuple[str, str]:
    """``<!-- bench-v2:start -->`` for the main table, ``<!-- bench-v2-<name>:start -->`` for the rest."""
    tag = "bench-v2" if name == "main" else f"bench-v2-{name}"
    return f"<!-- {tag}:start -->", f"<!-- {tag}:end -->"


@dataclass(frozen=True)
class CountedSet:
    name: str
    meta: dict[str, Any]
    scores: tuple[Score, ...]
    capped: frozenset[str]

    @property
    def model(self) -> str:
        return str(self.meta.get("provider", {}).get("model", ""))

    @property
    def arms(self) -> frozenset[str]:
        return frozenset(s.arm for s in self.scores)


def counted_sets(results: Path) -> list[CountedSet]:
    """Every counted v2 set under ``results`` whose scores are committed and whose questions are all
    from the test set, oldest first."""
    found = []
    for root in v2_sets(results):
        meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        metrics = root / "metrics-v2.json"
        if meta.get("kind") != "counted" or not metrics.is_file():
            continue
        scores = tuple(Score(**row) for row in json.loads(metrics.read_text(encoding="utf-8")))
        if not scores or any(s.set != README_V2_SET for s in scores):
            continue
        found.append(CountedSet(root.name, meta, scores, capped_conversations(root)))
    return sorted(found, key=lambda c: (str(c.meta.get("started", "")), c.name))


def _latest(sets: Sequence[CountedSet], keep: Callable[[CountedSet], bool]) -> CountedSet | None:
    chosen = [c for c in sets if keep(c)]
    return chosen[-1] if chosen else None


def _mid_of(values: Sequence[float], digits: int = 0) -> str:
    return _num(_mid(values), digits)


def _bold(cell: str, arm: str, *, whole: bool = True) -> str:
    """An Edgewise arm's cell in bold: the whole cell, or only the median before its range."""
    if arm not in README_V2_OURS:
        return cell
    if whole:
        return f"**{cell}**"
    head, sep, rest = cell.partition(" (")
    return f"**{head}**{sep}{rest}"


def _source(c: CountedSet) -> str:
    return (
        f"<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/{c.name}/"
        "metrics-v2.json. Do not edit by hand. -->"
    )


def _correct(c: CountedSet, arm: str) -> list[float]:
    return [float(n) for n in correct_counts(c.scores, arm, README_V2_SET)]


def _total(c: CountedSet) -> int:
    return len({s.id for s in c.scores})


def _top_block(c: CountedSet) -> list[str]:
    arms = [a for a in ("P", "E", "A", "R") if a in c.arms]
    out = [
        _source(c),
        f"| Arm | Correct, of {_total(c)} (median, then range over the runs) "
        "| Input tokens per question, median | Private items handed to the model, per run |",
        "|---|---|---|---|",
    ]
    for arm in arms:
        cells = [
            _bold(README_V2_TOP_LABELS[arm], arm),
            _bold(_spread(_correct(c, arm)), arm, whole=False),
            _bold(_mid_of(_run_medians(c.scores, arm, "input_raw")), arm),
            _bold(", ".join(_num(v) for v in _run_sums(c.scores, arm, lambda s: s.out_of_grant_items)), arm),
        ]
        out.append("| " + " | ".join(cells) + " |")
    return out


def _main_block(c: CountedSet) -> list[str]:
    arms = [a for a in README_V2_MAIN_ARMS if a in c.arms]
    out = [
        _source(c),
        f"| Arm | Correct (of {_total(c)}) | Input tokens per question | Cost-weighted input "
        "| Tool calls | Seconds | Private items handed to the model, per run |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm in arms:
        cells = [
            README_V2_LABELS[arm],
            _spread(_correct(c, arm)),
            _spread(_run_medians(c.scores, arm, "input_raw")),
            _mid_of(_run_medians(c.scores, arm, "input_weighted")),
            _mid_of(_run_medians(c.scores, arm, "tool_calls")),
            _mid_of(_run_medians(c.scores, arm, "seconds"), 1),
            _spread(_run_sums(c.scores, arm, lambda s: s.out_of_grant_items)),
        ]
        out.append("| " + " | ".join(_bold(x, arm) for x in cells) + " |")
    return out


def _hops_block(c: CountedSet) -> list[str]:
    lines = _hops_section(list(c.scores))
    start = next(i for i, line in enumerate(lines) if line.startswith("| Hops |"))
    return [_source(c), *[line for line in lines[start:] if line]]


def _side_block(c: CountedSet) -> list[str]:
    arms = [a for a in README_V2_SIDE_ARMS if a in c.arms]
    out = [
        _source(c),
        f"| Arm | Correct (of {_total(c)}) | Input tokens per question | Seconds "
        "| Private items handed to the model, per run |",
        "|---|---|---|---|---|",
    ]
    for arm in arms:
        cells = [
            README_V2_LABELS[arm],
            _spread(_correct(c, arm)),
            _spread(_run_medians(c.scores, arm, "input_raw")),
            _mid_of(_run_medians(c.scores, arm, "seconds"), 1),
            _spread(_run_sums(c.scores, arm, lambda s: s.out_of_grant_items)),
        ]
        out.append("| " + " | ".join(_bold(x, arm) for x in cells) + " |")
    return out


def _notes_runs(c: CountedSet, arm: str) -> list[float]:
    return [float(n) for n in _notes_correct(list(c.scores), arm, README_V2_SET, c.capped)]


def _notes_block(c: CountedSet) -> list[str]:
    shown = [a for a in (*NOTES_RIVALS, NOTES_ARM) if a in c.arms]
    scores = list(c.scores)
    seconds = {a: _stats(scores, a, "seconds") for a in shown}
    tokens = {a: _stats(scores, a, "input_raw") for a in shown}
    rows = [
        (f"Correct (of {_total(c)})", [_spread(_notes_runs(c, a)) for a in shown]),
        ("Seconds, median", [_num(seconds[a][0], 1) for a in shown]),
        ("Input tokens, median", [_num(tokens[a][0]) for a in shown]),
        ("Input tokens, mean", [_num(tokens[a][1]) for a in shown]),
        ("Input tokens, largest", [_num(tokens[a][2]) for a in shown]),
    ]
    out = [_source(c), "| Per question | " + " | ".join(shown) + " |", "|---|" + "---|" * len(shown)]
    out += [f"| {name} | " + " | ".join(cells) + " |" for name, cells in rows]
    return out


def readme_v2_blocks(results: Path) -> dict[str, str]:
    """Each README block by name, markers included, from the counted test sets under ``results``.

    The primary set is the latest counted set on the primary model with arms A, R, E and P; the
    secondary set the latest such set on any other model; the notes set the latest with arm N."""
    sets = counted_sets(results)
    side = frozenset(README_V2_SIDE_ARMS)
    primary = _latest(sets, lambda c: c.model == PRIMARY_MODEL and side <= c.arms)
    secondary = _latest(sets, lambda c: c.model != PRIMARY_MODEL and side <= c.arms)
    notes = _latest(sets, lambda c: NOTES_ARM in c.arms and bool(set(NOTES_RIVALS) & c.arms))
    makers: dict[str, tuple[CountedSet | None, Callable[[CountedSet], list[str]]]] = {
        "top": (primary, _top_block),
        "main": (primary, _main_block),
        "hops": (primary, _hops_block),
        "haiku": (secondary, _side_block),
        "notes": (notes, _notes_block),
    }
    blocks = {}
    for name in README_V2_BLOCKS:
        found, make = makers[name]
        start, end = readme_v2_markers(name)
        body = make(found) if found is not None else ["No counted test set for this table yet."]
        source, *table = body if found is not None else ["", *body]
        # Blank lines around the table, so no renderer reads a marker as a table row.
        blocks[name] = "\n".join([start, *([source] if source else []), "", *table, "", end])
    return blocks


def update_readme_v2(readme: Path, results: Path) -> list[str]:
    """Rewrite every bench v2 block the README holds; returns the names of the blocks it holds."""
    text = readme.read_text(encoding="utf-8")
    held = []
    for name, block in readme_v2_blocks(results).items():
        start, end = readme_v2_markers(name)
        if start not in text or end not in text:
            continue
        head, rest = text.split(start, 1)
        _, tail = rest.split(end, 1)
        text = head + block + tail
        held.append(name)
    if not held:
        raise ValueError(f"no bench v2 block in {readme}: add {' ... '.join(readme_v2_markers('main'))}")
    readme.write_text(text, encoding="utf-8")
    return held
