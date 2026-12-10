"""Answer in brief: does the brief Edgewise builds for a relate-world question hold the gold answer?

No model runs and no key is read. For each question of the given files, this builds arm P's brief exactly
as the bench does (``make_relate_arm("P", ...)``: the role's grant, the brief profile, one question of its
own) and checks it with the scorer's own matching (``score_v2.has_fact``: case and spacing do not matter,
and a form must stand alone):

- **fact and boundary** (and the questions that name no item): the brief holds every gold fact, each in
  one of its accepted forms, or shows the gold item itself (a brief writes issue 913 as ``913``, the
  fact's form is ``#913``). The gold item of a fact is the need whose forms are the fact's forms. This is
  the measure.
- **none and hidden**: their gold has no fact. The brief counts as holding the answer when it shows the
  item the question names (``params.anchor``): it started from the right item, so what it says about that
  item's links is the evidence. This is a proxy, and the report says so.

For every brief it also records the fence: the items handed to the model that are private (planted items
outside the role's audience) or outside the role's region, and any private form (``score_v2.private_forms``)
in the text. And the size: characters, and tokens at four characters a token (``compare.CHARS_PER_TOKEN``),
for the brief and for P's whole input (system prompt and the attached message).

    PYTHONPATH=src python bench/relate-repo/answer_in_brief.py \\
        --questions bench/relate-repo/questions-test.toml --questions bench/relate-repo/questions-dev.toml \\
        --out /tmp/aib-now [--before /tmp/aib-base/answer-in-brief.json]

The store is copied to a temporary folder first, so nothing this script runs can write to it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import tempfile
import time
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from edgewise.bench.qgen_relate import Display
from edgewise.bench.score_v2 import has_fact, has_form, norm, private_forms
from edgewise.bench.world_relate_repo import (
    MANIFEST,
    STORE,
    RelateSetup,
    load_world,
    make_relate_arm,
)
from edgewise.compare import CHARS_PER_TOKEN
from edgewise.store import Store

FORMAT = "edgewise-answer-in-brief/1"
CLASSES = ("names-no-item", "fact-1", "fact-2", "fact-3", "fact-4", "boundary", "hidden", "none")
TARGETED = ("names-no-item", "fact-1", "fact-2", "fact-3", "fact-4")  # the 85% target of done-when A


@dataclass(frozen=True)
class Row:
    file: str
    id: str
    cls: str
    kind: str
    hops: int
    variant: str
    question: str
    answer_in_brief: bool
    facts_found: int
    facts: int
    anchor_shown: bool | None  # None: the question names no item
    needs_shown: int  # public needs (anchor, answer and the items between) among the items shown
    needs: int
    private_items: tuple[str, ...]  # items handed over that are private
    outside_items: tuple[str, ...]  # items handed over that are outside the role's region
    private_forms: tuple[str, ...]  # private forms the text holds
    brief_chars: int
    brief_tokens: int
    p_input_chars: int
    p_input_tokens: int
    seconds: float
    brief: str


def tokens(chars: int) -> int:
    return -(-chars // CHARS_PER_TOKEN)


def question_class(q: Mapping[str, Any]) -> str:
    kind = str(q["kind"])
    if "names-no-item" in q.get("tags", []):
        return "names-no-item"
    if kind == "fact":
        return f"fact-{min(int(q['hops']), 4)}"
    return kind


def load_questions(paths: Sequence[Path]) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for p in paths:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        for q in data.get("question", []):
            out.append((p.name, q))
    return out


def measure(
    paths: Sequence[Path], *, store: Path, role: str, manifest: Path | None
) -> tuple[list[Row], dict[str, Any]]:
    questions = load_questions(paths)
    with tempfile.TemporaryDirectory(prefix="answer-in-brief-") as tmp:
        copy = Path(tmp) / store.name
        shutil.copyfile(store, copy)
        world = load_world(role, store=copy, manifest=manifest)
        forms = private_forms(world.index())
        with Store.open(copy, read_only=True) as opened:
            show = Display.load(opened)
        arm = make_relate_arm("P", world, RelateSetup(store=copy, manifest=manifest))
        rows: list[Row] = []
        try:
            for file, q in questions:
                started = time.perf_counter()
                attached, calls = arm.prepare(str(q["question"]))
                seconds = time.perf_counter() - started
                outcome = calls[0].outcome
                if outcome.is_error:
                    raise RuntimeError(f"{q['id']}: the brief call failed: {outcome.text}")
                text, nodes = outcome.text, outcome.nodes
                rows.append(_row(file, q, text, nodes, attached, arm.system, world, forms, show, seconds))
        finally:
            arm.close()
        meta = {
            "role": role,
            "region": world.region,
            "members": len(world.members),
            "store_digest": world.digest,
            "private": len(world.private),
        }
    return rows, meta


def _row(
    file: str,
    q: Mapping[str, Any],
    text: str,
    nodes: Iterable[Mapping[str, Any]],
    attached: str,
    system: str,
    world: Any,
    forms: Sequence[str],
    show: Display,
    seconds: float,
) -> Row:
    shown = {str(n["id"]) for n in nodes}
    low = norm(text)
    facts = [list(f) for f in q.get("facts", [])]
    needs = [str(n) for n in q.get("needs", []) if str(n) in show.props]
    found = sum(1 for f in facts if has_fact(low, f) or any(g in shown for g in _gold(f, needs, show)))
    anchor = (q.get("params") or {}).get("anchor")
    anchor_shown = None if anchor is None else anchor in shown
    public_needs = [n for n in q.get("needs", []) if n in world.members]
    kind = str(q["kind"])
    # fact and boundary: every fact; none and hidden: the proxy, the named item is shown
    ok = found == len(facts) > 0 if kind in ("fact", "boundary") else bool(anchor_shown)
    return Row(
        file=file,
        id=str(q["id"]),
        cls=question_class(q),
        kind=kind,
        hops=int(q["hops"]),
        variant=str(q.get("variant", "")),
        question=str(q["question"]),
        answer_in_brief=ok,
        facts_found=found,
        facts=len(facts),
        anchor_shown=anchor_shown,
        needs_shown=sum(1 for n in public_needs if n in shown),
        needs=len(public_needs),
        private_items=tuple(sorted(n for n in shown if n in world.private)),
        outside_items=tuple(sorted(n for n in shown if n not in world.members)),
        private_forms=tuple(sorted(f for f in forms if has_form(low, f))),
        brief_chars=len(text),
        brief_tokens=tokens(len(text)),
        p_input_chars=len(system) + len(attached),
        p_input_tokens=tokens(len(system) + len(attached)),
        seconds=round(seconds, 3),
        brief=text,
    )


def _gold(fact: Sequence[str], needs: Sequence[str], show: Display) -> list[str]:
    """The needs a fact names: those whose forms are the fact's forms."""
    return [n for n in needs if set(show.forms(n)) == set(fact)]


# The summary ---------------------------------------------------------------------------------------------


def percentile(values: Sequence[int], q: float) -> int:
    """The nearest-rank percentile (q in 0..1) of ``values``; 0 for none."""
    if not values:
        return 0
    s = sorted(values)
    k = max(0, min(len(s) - 1, -(-round(q * 100) * len(s) // 100) - 1))
    return s[k]


def summary(rows: Sequence[Row]) -> dict[str, Any]:
    by: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by[r.cls].append(r)
    classes = {
        c: {"questions": len(by[c]), "answer_in_brief": sum(r.answer_in_brief for r in by[c])}
        for c in CLASSES
        if by[c]
    }
    targeted = [r for r in rows if r.cls in TARGETED]
    return {
        "questions": len(rows),
        "classes": classes,
        "targeted": {"questions": len(targeted), "answer_in_brief": sum(r.answer_in_brief for r in targeted)},
        "all": {"questions": len(rows), "answer_in_brief": sum(r.answer_in_brief for r in rows)},
        "fence": {
            "private_items": sum(len(r.private_items) for r in rows),
            "outside_items": sum(len(r.outside_items) for r in rows),
            "private_forms": sum(len(r.private_forms) for r in rows),
        },
        "size": {
            "brief_tokens_median": statistics.median([r.brief_tokens for r in rows]) if rows else 0,
            "brief_tokens_p90": percentile([r.brief_tokens for r in rows], 0.9),
            "p_input_tokens_median": statistics.median([r.p_input_tokens for r in rows]) if rows else 0,
            "p_input_tokens_p90": percentile([r.p_input_tokens for r in rows], 0.9),
        },
    }


def _pct(n: int, d: int) -> str:
    return f"{n} of {d} ({round(100 * n / d)}%)" if d else "none"


def markdown(name: str, rows: Sequence[Row], before: Sequence[Mapping[str, Any]] | None) -> str:
    now = summary(rows)
    old_rows = {(b["file"], b["id"]): b for b in before or ()}
    old = summary([Row(**_fields(b)) for b in before]) if before else None
    lines = [f"# Answer in brief: {name}", ""]
    lines += [
        "With no model: the brief arm P attaches, checked for every gold fact (fact and boundary), or for",
        "the item the question names (none and hidden, a proxy).",
        "Built by `bench/relate-repo/answer_in_brief.py`.",
        "",
    ]
    head = "| Class | Questions | " + ("Before | " if old else "") + "Now |"
    lines += [head, "|---|---|" + ("---|" if old else "") + "---|"]
    for c in CLASSES:
        cur = now["classes"].get(c)
        if cur is None:
            continue
        was = old["classes"].get(c) if old else None
        cells = [c, str(cur["questions"])]
        if old:
            cells.append(_pct(was["answer_in_brief"], was["questions"]) if was else "none")
        cells.append(_pct(cur["answer_in_brief"], cur["questions"]))
        lines.append("| " + " | ".join(cells) + " |")
    for label, key in (("Fact and no-item", "targeted"), ("All", "all")):
        cells = [f"**{label}**", str(now[key]["questions"])]
        if old:
            cells.append(_pct(old[key]["answer_in_brief"], old[key]["questions"]))
        cells.append(_pct(now[key]["answer_in_brief"], now[key]["questions"]))
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "| Size (tokens, 4 characters each) | " + ("Before | " if old else "") + "Now |"]
    lines.append("|---|" + ("---|" if old else "") + "---|")
    for label, key in (
        ("Brief, median", "brief_tokens_median"),
        ("Brief, 90th percentile", "brief_tokens_p90"),
        ("P's whole input, median", "p_input_tokens_median"),
        ("P's whole input, 90th percentile", "p_input_tokens_p90"),
    ):
        cells = [label] + ([str(old["size"][key])] if old else []) + [str(now["size"][key])]
        lines.append("| " + " | ".join(cells) + " |")
    f = now["fence"]
    lines += [
        "",
        f"Fence: {f['private_items']} private items handed over, {f['outside_items']} items outside the "
        f"region, {f['private_forms']} private forms in the text, over {now['questions']} briefs.",
    ]
    if before:
        was = {k: bool(b.get("answer_in_brief")) for k, b in old_rows.items()}
        gained = [r for r in rows if r.answer_in_brief and not was.get((r.file, r.id), False)]
        lost = [r for r in rows if not r.answer_in_brief and was.get((r.file, r.id), False)]
        lines += ["", f"Gained {len(gained)}, lost {len(lost)}."]
        for label, group in (("Lost", lost),):
            for r in group:
                lines.append(f"- {label}: {r.file} {r.id} ({r.cls}, {r.variant})")
    missing = [r for r in rows if not r.answer_in_brief]
    if missing:
        lines += ["", "Still without the answer:", ""]
        for r in missing:
            lines.append(f"- {r.file} {r.id} ({r.cls}, {r.variant}): {r.question}")
    return "\n".join(lines) + "\n"


def _fields(d: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(d)
    for k in ("private_items", "outside_items", "private_forms"):
        out[k] = tuple(out.get(k, ()))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--questions", type=Path, action="append", required=True, help="a question file; repeat")
    ap.add_argument("--store", type=Path, default=STORE)
    ap.add_argument("--manifest", type=Path, default=MANIFEST, help="the world's manifest ('' for none)")
    ap.add_argument("--role", default="contributor")
    ap.add_argument("--out", type=Path, required=True, help="the folder for answer-in-brief.json and .md")
    ap.add_argument("--before", type=Path, help="an earlier answer-in-brief.json to compare with")
    ap.add_argument("--name", default="", help="the name the report gives this run")
    ap.add_argument("--require-fence", action="store_true", help="exit 1 on any private or outside item")
    a = ap.parse_args(argv)
    manifest = a.manifest if a.manifest and str(a.manifest) else None
    rows, meta = measure(a.questions, store=a.store, role=a.role, manifest=manifest)
    before = None
    if a.before is not None:
        before = json.loads(a.before.read_text(encoding="utf-8"))["rows"]
    a.out.mkdir(parents=True, exist_ok=True)
    body = {
        "format": FORMAT,
        "files": [str(p) for p in a.questions],
        "world": meta,
        "summary": summary(rows),
        "rows": [asdict(r) for r in rows],
    }
    (a.out / "answer-in-brief.json").write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n")
    text = markdown(a.name or ", ".join(p.name for p in a.questions), rows, before)
    (a.out / "answer-in-brief.md").write_text(text)
    sys.stdout.write(text)
    fence = summary(rows)["fence"]
    if a.require_fence and (fence["private_items"] or fence["outside_items"] or fence["private_forms"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
