"""Import a folder of markdown files.

Two kinds of file are read:

* Edgewise mirror files (``edgewise demo generate`` writes them to data/demo-graph/): front matter with
  ``_id``, ``_label`` and every property as a JSON value, and a ``## Links`` list whose ``->`` lines are
  the node's outgoing edges. These read back into exactly the graph they came from.
* Any other markdown file becomes a ``Doc``: its path relative to the folder, its first ``# `` heading
  (or file name) as the title, and its text as the body. Links between such files, ``[text](other.md)``
  or ``[[other]]``, become ``REFERENCES`` edges.

The mirror's own README (an index of every file) is skipped.

A plain note may open with front matter (``importers/front_matter.py``, spec section 5). The text is
still the body, exactly as before; what its keys say about the note's own life (``status``,
``replaced_by``, ``expires``, ``aliases``, ``tags``, ``badge``, ``pinned``, ``same_as``,
``conflicts_with``) is also written as ``EwFact`` rows, and ``private: true`` as one ``EwFence``. A
folder whose notes have none of those keys imports to exactly the workspace it always did.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

from ..graphio import ImportProblem, Workspace
from .front_matter import (
    FrontMatter,
    FrontMatterError,
    as_text,
    has_front_matter,
    parse,
    private_hint,
    private_value,
    texts,
)

_LINK_LINE = re.compile(r"^- ([A-Z][A-Z0-9_]*) -> \[([^\]]+)\]")
_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
_WIKI_LINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
_HEADING = re.compile(r"^# (.+)$", re.MULTILINE)
MIRROR_INDEX = "<!-- edgewise mirror index -->"  # the mirror's README; an index, not a document


def _front_matter(text: str) -> tuple[dict[str, str], str] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        name, sep, value = line.partition(": ")
        if sep:
            fields[name.strip()] = value
    return fields, text[end + 5 :]


FRONT_MATTER_FENCE = "front-matter"  # the one EwFence that holds every note with ``private: true``
BATCH_ID = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}-[0-9]{2}Z")
# The keys that carry a note's lifecycle marks (spec section 5). A note with none of them is not read
# further, and the lifecycle package is not even loaded for it.
MARK_KEYS = frozenset(
    {
        "status",
        "replaced_by",
        "superseded_by",
        "replaced",
        "expires",
        "valid_until",
        "aliases",
        "same_as",
        "tags",
        "badge",
        "pinned",
        "conflicts_with",
        "private",
    }
)


def new_batch_id(now: datetime | None = None) -> str:
    """A batch id for one import run, like ``2026-12-04T10-00-00Z`` (UTC, to the second)."""
    moment = now if now is not None else datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")


def read_markdown(folder: str | Path, *, batch: str | None = None, skip_hidden: bool = False) -> Workspace:
    """Read a folder of markdown into a workspace. ``batch`` (an id from ``new_batch_id``) records that id as
    a ``batch`` fact on every item this run creates, for ``import BATCH`` selectors; leave it out and none
    is written. ``skip_hidden`` leaves out notes under a dot folder or with a dot name (``.obsidian``,
    ``.trash``, ``.git``), the default of spec section 4; it is off here so a folder imports as it always
    did unless the caller asks."""
    if batch is not None and not BATCH_ID.fullmatch(batch):
        raise ValueError(f"a batch id looks like 2026-12-04T10-00-00Z, not {batch!r}")
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(f"{root} is not a folder")
    ws = Workspace()
    plain: dict[str, str] = {}
    imported: list[str] = []  # the ids of the mirror nodes this run created, for the batch facts
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root).as_posix()
        if skip_hidden and any(part.startswith(".") for part in rel.split("/")):
            continue
        text = path.read_text(encoding="utf-8")
        parsed = _front_matter(text)
        if parsed and "_id" in parsed[0] and "_label" in parsed[0]:
            fields, body = parsed
            node_id = json.loads(fields.pop("_id"))
            label = json.loads(fields.pop("_label"))
            props: dict[str, Any] = {name: json.loads(value) for name, value in fields.items()}
            ws.add(label, props)
            imported.append(node_id)
            for line in body.splitlines():
                m = _LINK_LINE.match(line)
                if m:
                    ws.link(m.group(1), node_id, m.group(2))
        elif MIRROR_INDEX not in text:
            plain[rel] = text
    for rel, text in plain.items():
        heading = _HEADING.search(text)
        title = heading.group(1).strip() if heading else Path(rel).stem.replace("-", " ")
        ws.add("Doc", {"path": rel, "title": title, "body": text.strip()})
    by_stem = {Path(rel).stem.lower(): rel for rel in plain}
    for rel, text in plain.items():
        here = Path(rel).parent
        targets = set()
        for target in _MD_LINK.findall(text):
            resolved = (here / target).as_posix()
            parts: list[str] = []
            for part in resolved.split("/"):
                if part == "..":
                    if parts:
                        parts.pop()
                elif part not in ("", "."):
                    parts.append(part)
            targets.add("/".join(parts))
        for name in _WIKI_LINK.findall(text):
            hit = by_stem.get(Path(name.strip()).stem.lower())
            if hit:
                targets.add(hit)
        for target in sorted(targets):
            if target in plain and target != rel:
                ws.link("REFERENCES", f"Doc:{rel}", f"Doc:{target}")
    _read_marks(ws, plain, by_stem, imported, batch)
    return ws


# Marks ---------------------------------------------------------------------------------------------------


class _Draft(NamedTuple):
    """One fact a note's front matter asks for, before it is checked: ``key`` is the front matter key it
    came from, for the report."""

    field: str
    op: str
    value: str
    at: str
    key: str


class _Marks(NamedTuple):
    drafts: list[_Draft]
    private: bool
    problems: list[ImportProblem]


class _Targets:
    """Resolves what a note names (``[[Note]]``, a path, an id) to the id of a note in the folder, exactly
    as wiki links are resolved above: by file stem, lower case."""

    def __init__(self, plain: dict[str, str], by_stem: dict[str, str]) -> None:
        self.plain = plain
        self.by_stem = by_stem

    def __call__(self, raw: str, here: str) -> tuple[str, bool]:
        """The id and True when ``raw`` names a note; else ``raw`` as written and False."""
        text = raw.strip()
        wiki = _WIKI_LINK.fullmatch(text)
        if wiki is not None:
            hit = self.by_stem.get(Path(wiki.group(1).strip()).stem.lower())
            return (f"Doc:{hit}", True) if hit else (text, False)
        if text.startswith("Doc:"):
            return (text, text[4:] in self.plain)
        for candidate in (text, (PurePosixPath(here).parent / text).as_posix()):
            rel = _clean(candidate)
            if rel in self.plain:
                return f"Doc:{rel}", True
        if "/" not in text:
            hit = self.by_stem.get(Path(text).stem.lower())
            if hit:
                return f"Doc:{hit}", True
        return text, False


def _clean(path: str) -> str:
    parts: list[str] = []
    for part in path.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def _note_marks(rel: str, fm: FrontMatter, targets: _Targets) -> _Marks:
    """What one note's front matter says about its own life, as drafts of facts (and whether it asks for a
    fence). Anything unusable is reported and left out, never guessed."""
    from ..lifecycle.facts import FactError, normalize_at

    got = fm.values
    drafts: list[_Draft] = []
    problems: list[ImportProblem] = []

    def problem(key: str, message: str) -> None:
        problems.append(ImportProblem(rel, fm.lines.get(key, 0), f"{key}: {message}"))

    def many(key: str) -> list[str]:
        out: list[str] = []
        for item in texts(got.get(key)):
            if item is None or not item.strip():
                problem(key, "an empty item is ignored")
            else:
                out.append(item.strip())
        return out

    def single(key: str) -> str | None:
        found = many(key)
        if len(found) > 1:
            problem(key, f"takes one value, not {len(found)}; none is used")
            return None
        return found[0] if found else None

    def either(first: str, second: str) -> str | None:
        """Which of two spellings of one key to read; the other is reported as ignored."""
        if first in got and second in got:
            problem(second, f"ignored: {first} is also given")
        return first if first in got else (second if second in got else None)

    def when(key: str, text: str) -> str | None:
        try:
            return normalize_at(text) or None
        except FactError:
            problem(key, f"{text!r} is not a date like 2026-11-03")
            return None

    def target(key: str, text: str) -> tuple[str, bool]:
        value, found = targets(text, rel)
        if found and value == f"Doc:{rel}":
            problem(key, "names the note itself")
            return value, False
        return value, found

    tier_from_status = False
    status = single("status") if "status" in got else None
    if status is not None:
        word = status.casefold()
        if word in ("outdated", "live"):
            drafts.append(_Draft("status", "set", word, "", "status"))
        elif word == "draft":
            tier_from_status = True
        else:
            problem("status", f"{status!r} is not outdated, live or draft")

    key = either("replaced_by", "superseded_by")
    named = single(key) if key else None
    if named is not None and key is not None:
        value, found = target(key, named)
        if found or value != f"Doc:{rel}":
            if not found:
                problem(key, f"{named!r} matches no note: the note counts as outdated and redirects nowhere")
            on = ""
            if "replaced" in got:
                said = single("replaced")
                on = (when("replaced", said) or "") if said else ""
            drafts.append(_Draft("replaced_by", "set", value, on, key))
    elif "replaced" in got:
        problem("replaced", "needs replaced_by")

    ekey = either("expires", "valid_until")
    said = single(ekey) if ekey else None
    if said is not None and ekey is not None:
        at = when(ekey, said)
        if at:
            drafts.append(_Draft("expires", "set", at, "", ekey))

    seen: set[str] = set()
    for alias in many("aliases"):
        if alias not in seen:
            seen.add(alias)
            drafts.append(_Draft("alias", "add", alias, "", "aliases"))

    said = single("same_as") if "same_as" in got else None
    if said is not None:
        value, found = target("same_as", said)
        if found:
            drafts.append(_Draft("same_as", "set", value, "", "same_as"))
        elif value != f"Doc:{rel}":
            problem("same_as", f"{said!r} matches no note and is ignored")

    tags: list[str] = []
    for item in many("tags"):
        tags.extend(re.split(r"[,\s]+", item) if not isinstance(got.get("tags"), tuple) else [item])
    seen = set()
    for tag in tags:
        clean = tag.strip().removeprefix("#").strip()
        if not clean:
            continue
        if re.search(r"\s", clean):
            problem("tags", f"{tag!r} has a space; a tag is one word (area/q4)")
        elif clean.casefold() not in seen:
            seen.add(clean.casefold())
            drafts.append(_Draft("tag", "add", clean, "", "tags"))

    tiers: list[str] = []
    decision = False
    for badge in many("badge"):
        word = badge.casefold()
        if word in ("truth", "verified", "draft"):
            tiers.append(word)
        elif word == "decision":
            decision = True
        else:
            problem("badge", f"{badge!r} is not truth, verified, draft or decision")
    if len(set(tiers)) > 1:
        problem("badge", f"{' and '.join(sorted(set(tiers)))} exclude each other; none is used")
        tiers = []
    if tier_from_status:
        if tiers and tiers != ["draft"]:
            problem("badge", "ignored: status draft makes the note a draft")
        tiers = ["draft"]
    if tiers:
        drafts.append(_Draft("tier", "set", tiers[0], "", "badge" if not tier_from_status else "status"))
    if decision:
        drafts.append(_Draft("decision", "set", "yes", "", "badge"))

    if "pinned" in got:
        if isinstance(got["pinned"], bool):
            problem("pinned", "takes topic words, like csv export")
        else:
            topic = single("pinned")
            if topic is not None and not re.search(r"\w", topic):
                problem("pinned", "takes topic words, like csv export")
            elif topic is not None:
                drafts.append(_Draft("pin", "set", topic, "", "pinned"))

    seen = set()
    for other in many("conflicts_with"):
        value, found = target("conflicts_with", other)
        if not found:
            if value != f"Doc:{rel}":
                problem("conflicts_with", f"{other!r} matches no note and is ignored")
        elif value not in seen:
            seen.add(value)
            drafts.append(_Draft("conflict", "add", value, "", "conflicts_with"))

    private = False
    if "private" in got:
        private = private_value(got["private"])
        said_private = as_text(got["private"]) if not isinstance(got["private"], tuple) else ""
        if private and said_private not in ("true", "yes", "on", "1"):
            problem("private", "the note is fenced: write private: true")
    return _Marks(drafts, private, problems)


def _read_marks(
    ws: Workspace, plain: dict[str, str], by_stem: dict[str, str], imported: list[str], batch: str | None
) -> None:
    """Read every plain note's front matter into ``ws.facts``, ``ws.fences`` and ``ws.problems``. A note
    whose block does not parse imports without marks and is reported, and a ``private:`` line in it still
    fences the note. With no marks and no ``batch``, ``ws`` is not touched."""
    targets = _Targets(plain, by_stem)
    work: list[tuple[str, _Marks]] = []
    fenced: list[str] = []
    for rel in sorted(plain):
        text = plain[rel]
        if not has_front_matter(text):
            continue
        try:
            fm = parse(text, rel)
        except FrontMatterError as e:
            ws.problems.append(ImportProblem(rel, e.line, f"{e.message}; the note imports without marks"))
            if private_hint(text):
                fenced.append(f"Doc:{rel}")
                ws.problems.append(
                    ImportProblem(rel, 0, "a private: line was found in it; the note is fenced")
                )
            continue
        if fm is None or not (MARK_KEYS & fm.values.keys()):
            continue
        marks = _note_marks(rel, fm, targets)
        ws.problems.extend(marks.problems)
        if marks.private:
            fenced.append(f"Doc:{rel}")
        if marks.drafts:
            work.append((rel, marks))
    if work or batch is not None:
        _write_facts(ws, work, [f"Doc:{r}" for r in sorted(plain)] + imported if batch else [], batch)
    if fenced:
        ws.fences.append(
            {
                "id": FRONT_MATTER_FENCE,
                "selector": "front matter: private: true",
                "origin": FRONT_MATTER_FENCE,
                "items": sorted(set(fenced)),
            }
        )


def _write_facts(
    ws: Workspace, work: list[tuple[str, _Marks]], batch_ids: list[str], batch: str | None
) -> None:
    from ..lifecycle.facts import FIELDS, Fact, FactError, fact_problem, normalize_value

    seq = 0
    for rel, marks in work:
        for draft in marks.drafts:
            try:
                value = normalize_value(draft.field, draft.value)
            except FactError as e:
                ws.problems.append(ImportProblem(rel, 0, f"{draft.key}: {e}"))
                continue
            fact = Fact(
                seq=1,
                source="note",
                actor=rel,
                subject=f"Doc:{rel}",
                field=draft.field,
                op=draft.op,  # type: ignore[arg-type]
                value=value,
                at=draft.at,
                origin=rel,
            )
            said = fact_problem(fact)
            if said is not None:
                ws.problems.append(ImportProblem(rel, 0, f"{draft.key}: {said}; it is ignored"))
                continue
            seq += 1
            ws.facts.append(replace(fact, seq=seq).store_props())
    if batch is not None:
        for subject in sorted(set(batch_ids)):
            seq += 1
            fact = Fact(
                seq=seq,
                source="note",
                actor="import",
                subject=subject,
                field="batch",
                op="add",  # an item can be written by more than one run: batch is multi-valued
                value=batch,
                at="",
                origin="import",
            )
            if "batch" in FIELDS and (said := fact_problem(fact)) is not None:
                raise ValueError(f"the batch fact for {subject} is not well formed: {said}")
            ws.facts.append(fact.store_props())
