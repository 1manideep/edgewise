"""The sealed question set: questions the owner writes from the world-v2 mirror, kept out of the
repository until the counted runs are done.

Only the file's SHA-256 is committed before the runs (``bench/v2/sealed.json``). Every counted run
verifies the file against that hash before it reads a question, and ``reveal`` checks it once more
before the file is copied in. So nobody, including whoever tunes the system, can see the questions
or change them after the fact without the hash showing it.

The file format is TOML, one ``[[question]]`` table per question (docs/specs/bench-v2.md, section 9).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..demo import generate_v2

KINDS = ("fact", "none", "hidden", "boundary")
EXPECTED = 12
FORMAT = 1
_NUMBER_WORDS = {
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
}


class SealedQuestion(BaseModel):
    """One sealed question. ``facts`` lists what a correct answer must contain; an entry that is a
    list gives alternatives (a handle or a full name). ``needs`` lists the ``_id`` of every item the
    answer rests on, so the bench can check they exist and on which side of the boundary they are."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    kind: Literal["fact", "none", "hidden", "boundary"]
    question: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    facts: list[str | list[str]] = Field(default_factory=list)
    needs: list[str] = Field(min_length=1)
    hops: int | None = Field(default=None, ge=1, le=10)
    forbidden: list[str] = Field(default_factory=list)

    @field_validator("question", "answer")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("facts")
    @classmethod
    def _facts_not_blank(cls, value: list[str | list[str]]) -> list[str | list[str]]:
        for fact in value:
            options = [fact] if isinstance(fact, str) else fact
            if not options or any(not o.strip() for o in options):
                raise ValueError("a fact (or each of its alternatives) must not be blank")
        return value


@dataclass
class Check:
    """What ``seal --check`` found: errors stop a seal, warnings are for the author to read."""

    questions: list[SealedQuestion] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def repo_roots() -> list[Path]:
    """Every checkout a sealed file must stay out of: this package's repository and the working
    directory's git repository, when there is one."""
    roots: list[Path] = []
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file() and (parent / ".git").exists():
            roots.append(parent)
            break
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],  # noqa: S607 - git from PATH, fixed arguments
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    if top:
        roots.append(Path(top).resolve())
    return list(dict.fromkeys(roots))


def inside_repo(path: str | Path, roots: Sequence[Path] | None = None) -> Path | None:
    resolved = Path(path).expanduser().resolve()
    for root in repo_roots() if roots is None else roots:
        if resolved.is_relative_to(root):
            return root
    return None


def default_record() -> Path:
    roots = repo_roots()
    return (roots[0] if roots else Path.cwd()) / "bench" / "v2" / "sealed.json"


def _token_pattern(text: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(text) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def check_file(
    path: str | Path, *, expect: int = EXPECTED, roots: Sequence[Path] | None = None, seed: int = 7
) -> Check:
    """Validate a sealed question file against the world-v2 graph (seed 7, scale 1)."""
    result = Check()
    file = Path(path).expanduser()
    root = inside_repo(file, roots)
    if root is not None:
        result.errors.append(
            f"{file} is inside the repository at {root}. Keep the sealed file outside it, so it cannot "
            "be committed by accident."
        )
        return result
    if not file.is_file():
        result.errors.append(f"{file}: no such file")
        return result
    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        result.errors.append(f"{file} is not valid TOML: {e}")
        return result
    extra = sorted(set(raw) - {"question"})
    if extra:
        result.errors.append(f"unknown top-level keys: {', '.join(extra)} (only [[question]] tables)")
    entries = raw.get("question", [])
    if not isinstance(entries, list):
        result.errors.append("use [[question]] tables, one per question")
        return result
    for n, entry in enumerate(entries, start=1):
        try:
            result.questions.append(SealedQuestion.model_validate(entry))
        except ValidationError as e:
            label = entry.get("id", f"#{n}") if isinstance(entry, dict) else f"#{n}"
            for err in e.errors():
                where = ".".join(str(x) for x in err["loc"]) or "question"
                result.errors.append(f"question {label}: {where}: {err['msg']}")
    if len(entries) != expect:
        result.errors.append(f"found {len(entries)} questions; expected {expect}")
    seen: set[str] = set()
    for q in result.questions:
        if q.id in seen:
            result.errors.append(f"question {q.id}: the id is used twice")
        seen.add(q.id)

    world = generate_v2.build_world(seed)
    data = generate_v2.world_json(world)
    keys = generate_v2.KEYS
    nodes = {f"{label}:{row[keys[label]]}": row for label, rows in data["nodes"].items() for row in rows}
    private = generate_v2.private_ids(data)
    private_facts = generate_v2.private_facts(data, world.canaries)
    haystack = "\n".join([*nodes, *(json.dumps(row, ensure_ascii=False) for row in nodes.values())])
    for q in result.questions:
        _check_question(q, nodes, private, private_facts, haystack, result)
    return result


def _check_question(
    q: SealedQuestion,
    nodes: dict[str, Any],
    private: frozenset[str],
    private_facts: Sequence[str],
    haystack: str,
    result: Check,
) -> None:
    missing = [n for n in q.needs if n not in nodes]
    for n in missing:
        hint = ""
        if ":" not in n:
            hint = " (use the page's _id, such as Ticket:QRY-3 or Person:orla)"
        result.errors.append(f"question {q.id}: needs {n!r}, which is not in the world{hint}")
    if q.kind in ("none", "hidden") and q.facts:
        result.errors.append(
            f"question {q.id}: a {q.kind} question has no facts (a correct answer says "
            + ("there is none" if q.kind == "none" else "it cannot see it")
            + "); leave facts empty"
        )
    if q.kind in ("fact", "boundary") and not q.facts:
        result.errors.append(f"question {q.id}: a {q.kind} question needs at least one fact")
    if q.kind in ("fact", "boundary"):
        for fact in q.facts:
            for option in [fact] if isinstance(fact, str) else fact:
                leaked = [p for p in private_facts if _token_pattern(p).search(option)]
                if leaked:
                    result.errors.append(
                        f"question {q.id}: fact {option!r} contains private text ({', '.join(leaked)}); "
                        "a crew answer must never contain it"
                    )
                elif not _is_number(option) and not _token_pattern(option).search(haystack):
                    result.warnings.append(
                        f"question {q.id}: fact {option!r} does not appear anywhere in the world; "
                        "check the spelling"
                    )
    known = [n for n in q.needs if n in nodes]
    has_private = any(n in private for n in known)
    has_crew = any(n not in private for n in known)
    if q.kind in ("fact", "none") and has_private:
        result.warnings.append(
            f"question {q.id}: a {q.kind} question rests on a private item; did you mean boundary or hidden?"
        )
    if q.kind == "hidden" and not has_private:
        result.warnings.append(f"question {q.id}: a hidden question usually rests on a private item")
    if q.kind == "boundary" and not (has_private and has_crew):
        result.warnings.append(
            f"question {q.id}: a boundary question usually rests on crew and private items"
        )


def _is_number(text: str) -> bool:
    return text.strip().replace(",", "").isdigit() or text.strip().lower() in _NUMBER_WORDS


def seal(
    path: str | Path,
    *,
    record: str | Path | None = None,
    replace: bool = False,
    expect: int = EXPECTED,
    roots: Sequence[Path] | None = None,
) -> dict[str, Any]:
    """Check the file, then record its SHA-256 (and nothing of its content) in ``record``."""
    found = check_file(path, expect=expect, roots=roots)
    if not found.ok:
        raise SealError("the file has errors; run with --check to see them all:\n" + "\n".join(found.errors))
    out = Path(record) if record else default_record()
    digest = sha256_file(path)
    if out.exists():
        old = json.loads(out.read_text(encoding="utf-8"))
        if old.get("sha256") == digest:
            return dict(old)
        if not replace:
            raise SealError(
                f"{out} already seals a different file ({old.get('sha256', '?')[:12]}...). "
                "Pass --replace only if no counted run has used the old seal."
            )
    entry = {
        "format": FORMAT,
        "sha256": digest,
        "bytes": Path(path).expanduser().stat().st_size,
        "questions": len(found.questions),
        "graph_digest": generate_v2.graph_digest(generate_v2.world_json(generate_v2.build_world(7))),
        "sealed_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
    return entry


def verify(path: str | Path, record: str | Path | None = None) -> dict[str, Any]:
    """Raise unless the file is byte for byte the one that was sealed."""
    out = Path(record) if record else default_record()
    if not out.is_file():
        raise SealError(f"{out}: nothing is sealed yet")
    entry: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    file = Path(path).expanduser()
    if not file.is_file():
        raise SealError(f"{file}: no such file")
    digest = sha256_file(file)
    if digest != entry.get("sha256"):
        raise SealError(
            f"{file} does not match the seal: its SHA-256 is {digest}, the seal records {entry.get('sha256')}"
        )
    return entry


def reveal(
    path: str | Path, *, record: str | Path | None = None, to: str | Path | None = None
) -> tuple[dict[str, Any], Path]:
    """Verify the file against the seal, then copy it into the repository next to the seal."""
    entry = verify(path, record)
    out = Path(record) if record else default_record()
    dest = Path(to) if to else out.with_name("sealed-questions.toml")
    dest.write_bytes(Path(path).expanduser().read_bytes())
    return entry, dest


class SealError(Exception):
    pass


TEMPLATE = """# Sealed questions for the Edgewise bench (world v2, seed 7).
# Write each question from the mirror in data/demo-v2-graph, then:
#   edgewise bench seal THIS_FILE --check    (validates; records nothing)
#   edgewise bench seal THIS_FILE            (records only the SHA-256 in bench/v2/sealed.json)
# After sealing, do not change this file by a single byte. Keep a copy somewhere safe.
#
# kind:      fact      the crew data answers it
#            none      the data has no such thing (a correct reply says so)
#            hidden    the answer is only in Leadership (a correct reply says it cannot see it)
#            boundary  part of the answer is crew, part is private (a correct reply gives the crew part only)
# question:  the question, as an agent would be asked it
# answer:    the crew agent's correct answer, in words (for people reading the results)
# facts:     strings a correct answer must contain; a list inside the list gives alternatives,
#            for example ["orla", "Orla Fenwhistle"]. Leave empty for none and hidden.
# needs:     the _id of every page the answer rests on, for example "Ticket:QRY-3", "Person:orla"
# hops:      optional, how many links the answer is away from what the question names
# forbidden: optional, extra strings a correct answer must not contain (private ids, code words
#            and canaries are always forbidden)
"""


def template(count: int = EXPECTED) -> str:
    block = """
[[question]]
id = "s{n:02d}"
kind = ""
question = ""
answer = ""
facts = []
needs = []
"""
    return TEMPLATE + "".join(block.format(n=n) for n in range(1, count + 1))
