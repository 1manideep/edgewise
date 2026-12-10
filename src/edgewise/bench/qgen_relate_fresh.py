"""More questions on the relate world, drawn from what the dev and test files leave: extra dev sets and the
fresh test set.

``qgen_relate`` drew the dev and test files. This module draws more questions from the same store, with
the same variants, the same Cypher statements and the same check against the independent oracle. How each
answer is computed does not change; only which anchors are drawn does.

- **Exclusions.** Every item a question of an excluded file named or needed is left out: the item it
  names, its answer and every item on its answer's path, and for a question that names no item, its
  superlative or title word too (``_named`` and ``_needs``, the rule by which test left out dev's
  items). People and the private items are exempt, as between dev and test. A new question neither names
  nor needs a left-out item. The fresh test draw uses this rule; the extra dev sets, drawn before it,
  left out the named items only (``Excluded.items``) and still verify by that rule.
- **Cells and classes.** A cell is a group of variants and, for a group of facts, a hop count. A class is
  what the report counts: facts by hop count, none, hidden, boundary, and the two kinds of question that
  name no item (a superlative, a title word).
- **The fresh test draw** asks each cell for what the old test file had of it (``FRESH_MIX``), but never
  for more than half of the cell's eligible anchors (``capped_mix``), so every question is a real random
  pick and no listing of a thin pool can tell which anchors the set holds. A cell that runs short gives
  what it has; its class then fills the rest from its other cells where it can, the fullest first, each
  again within half of its eligible anchors. The file's header and the command's output report every
  shortfall, per cell and per class. Its exclusions are exactly ``FRESH_EXCLUDE``.
- **The extra dev draw** takes no hidden, boundary or superlative question, and nothing from a cell the
  fresh test could run short of: it uses only the cells with at least ``PLENTY`` eligible anchors for each
  question the fresh test asks of them. Every item an eligible anchor of the other cells needs is kept off
  (as hidden and boundary items are kept off fact questions), so an extra dev set never takes what the
  fresh test could use. Its questions follow the old test file's mix over the cells it may use.
- **The fresh seed** is the SHA-256 of the code freeze commit's 40-character id (``commit_seed``). Whoever
  makes the freeze commit could make many and draw from each before naming one; the pre-registration
  states that limit, and the run refuses a file whose commit is not the one it records.
- **Counts only** (``plan``): the eligible anchors per variant and per cell, and the mix a fresh draw
  would get at most, with no draw.

``verify`` draws a written file again from its own header and compares the bytes."""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import subprocess
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Final, Literal

from ..demo.generate_v2 import graph_digest
from ..graphio import dump_store
from ..store import Store
from . import oracle_relate
from . import qgen_relate as q
from .oracle_relate import Found

Cell = tuple[str, int | None]  # a group, and for a group of facts the hop count
Pick = tuple[q.Variant, q.Key]
DrawKind = Literal["fresh-test", "extra-dev"]

# The classes a report counts, in the order it lists them.
CLASSES: Final = (
    "nn-superlative",
    "nn-title",
    "fact-1",
    "fact-2",
    "fact-3",
    "fact-4",
    "none",
    "hidden",
    "boundary",
)
SCARCE_CLASSES: Final = ("hidden", "boundary", "nn-superlative")  # never in an extra dev set

# What the old test file asked of each cell (``mix_of`` on bench/relate-repo/questions-test.toml; a test
# holds the two equal). Per class: names no item 7 superlatives and 5 title words; facts 17 at one hop, 9
# at two, 4 at three and 1 at four; none 6; hidden 6; boundary 5. 60 questions.
FRESH_MIX: Final[Mapping[Cell, int]] = {
    ("boundary", None): 5,
    ("hidden", None): 6,
    ("nn-superlative", None): 7,
    ("nn-title", None): 5,
    ("pr-merged-as", 1): 2,
    ("commit-author", 1): 2,
    ("pr-author", 1): 1,
    ("issue-author", 1): 1,
    ("issue-fixed-by", 1): 2,
    ("pr-fixes", 1): 1,
    ("pr-files", 2): 3,
    ("commit-release", 1): 2,
    ("fix-author", 2): 2,
    ("fix-commit", 2): 2,
    ("fix-release", 3): 3,
    ("fix-modules", 4): 1,
    ("adr-current", 1): 1,
    ("adr-current", 2): 2,
    ("adr-current", 3): 1,
    ("adr-supersedes", 1): 1,
    ("pr-adrs", 1): 2,
    ("module-files", 1): 2,
    ("none-fixed-by", None): 2,
    ("none-fix-author", None): 1,
    ("none-merged-as", None): 1,
    ("none-release", None): 1,
    ("none-superseded-by", None): 1,
}
FRESH_PREFIX: Final = "gen-fresh"
EXTRA_DEV_PREFIX: Final = "gen-xdev"
EXTRA_DEV_SIZE: Final = 20
PLENTY: Final = 10  # eligible anchors per fresh question a cell needs before an extra dev set may use it
EXTRA_DEV_SEED_BASE: Final = "edgewise bench relate-repo questions extra-dev"
FRESH_FILE: Final = Path("bench/relate-repo/questions-fresh.toml")
OLD_FILES: Final = (
    Path("bench/relate-repo/questions-test.toml"),
    Path("bench/relate-repo/questions-dev.toml"),
)
EXTRA_DEV_DIR: Final = Path("bench/relate-repo/extra-dev")
# The files the fresh test leaves out, exactly: the old test and dev files and the three extra dev sets.
# ``run-relate-bench.sh`` lists the same paths in ``FRESH_EXCLUDE``; the fresh run's preflight refuses a
# file drawn with any other list.
FRESH_EXCLUDE: Final = (
    *(p.as_posix() for p in OLD_FILES),
    *(f"{EXTRA_DEV_DIR.as_posix()}/questions-extra-dev-{n}.toml" for n in (2, 3, 4)),
)
SET_OF: Final[Mapping[DrawKind, str]] = {"fresh-test": "test", "extra-dev": "dev"}


# The seed -------------------------------------------------------------------------------------------------


def commit_seed(commit: str) -> str:
    """The fresh test draw's seed: the SHA-256 hex digest of the freeze commit's 40-character lowercase hex
    id, read as ASCII."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"a commit id is 40 lowercase hex characters, not {commit!r}")
    return hashlib.sha256(commit.encode("ascii")).hexdigest()


def resolve_commit(rev: str, repo: Path = Path()) -> str:
    """The full id of the commit ``rev`` names in the git repository at ``repo``."""
    if not rev or rev.startswith("-"):
        raise ValueError(f"not a revision: {rev!r}")
    git = shutil.which("git") or "git"
    try:
        done = subprocess.run(  # noqa: S603 - a fixed git command; rev is passed as one argument
            [git, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as e:
        raise ValueError(f"cannot run git: {e}") from e
    commit = done.stdout.strip().lower()
    if done.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"{rev!r} names no commit in {repo.resolve()}")
    return commit


# Cells and classes -----------------------------------------------------------------------------------------


def class_of(v: q.Variant, hops: int) -> str:
    """The class a question of variant ``v`` with ``hops`` hops counts in."""
    if v.names_no_item:
        return v.group
    return f"fact-{hops}" if v.kind == "fact" else v.kind


def cell_of(v: q.Variant, hops: int) -> Cell:
    group = v.group or v.name
    return (group, hops) if v.kind == "fact" and not v.names_no_item else (group, None)


_GROUP_ORDER: Final = {g: n for n, g in enumerate(q.groups())}


def cell_order(cell: Cell) -> tuple[int, int]:
    return (_GROUP_ORDER[cell[0]], cell[1] or 0)


def cell_class(cell: Cell) -> str:
    first = q.groups()[cell[0]][0]
    return class_of(first, cell[1] if cell[1] is not None else first.hops or 1)


def cell_name(cell: Cell) -> str:
    group, hops = cell
    varies = any(v.hops is None for v in q.groups()[group])
    return f"{group}, {hops} {'hop' if hops == 1 else 'hops'}" if varies and hops is not None else group


def mix_of(entries: Iterable[Mapping[str, Any]]) -> dict[Cell, int]:
    """How many questions of a file fall in each cell."""
    out: dict[Cell, int] = defaultdict(int)
    for e in entries:
        out[cell_of(q.BY_NAME[str(e["variant"])], int(e["hops"]))] += 1
    return dict(sorted(out.items(), key=lambda kv: cell_order(kv[0])))


def by_class(counts: Mapping[Cell, int]) -> dict[str, int]:
    out = dict.fromkeys(CLASSES, 0)
    for cell, n in counts.items():
        out[cell_class(cell)] += n
    return out


def entry_class(entry: Mapping[str, Any]) -> str:
    """The class of a question as a file writes it."""
    variant = entry.get("variant")
    if isinstance(variant, str) and variant in q.BY_NAME:
        return class_of(q.BY_NAME[variant], int(entry["hops"]))
    tags = entry.get("tags", [])
    if "names-no-item" in tags:
        return "nn-superlative" if "superlative" in tags else "nn-title"
    return f"fact-{int(entry['hops'])}" if entry["kind"] == "fact" else str(entry["kind"])


# The store, once ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Context:
    """What every draw reads from the store: the digest, each variant's anchors as Cypher computed them
    (and the oracle agreed), the wording of each item and the private ids."""

    digest: str
    found: Mapping[str, Mapping[q.Key, Found]]
    show: q.Display
    private: frozenset[str]


def load(store: Store) -> Context:
    """Compare the Cypher and the oracle on every variant (``OracleError`` on any difference) and keep
    what the draws need."""
    data = dump_store(store)
    graph = oracle_relate.Graph(data, q.ROLE)
    found = q.check_against_oracle(store, graph)
    return Context(graph_digest(data), found, q.Display.load(store), graph.private_ids)


# Exclusions -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Excluded:
    """A question file whose anchors a new draw leaves out."""

    path: str  # as the header writes it
    sha256: str
    questions: int
    items: frozenset[str]  # what its questions named (the extra dev sets' rule)
    needed: frozenset[str] = frozenset()  # what they named or needed, people and private items aside


def _key_of(ctx: Context, v: q.Variant, params: Mapping[str, Any]) -> q.Key | None:
    """The anchor a written question used: its params, or for a question that names no item, the one row
    its target (or no target) gives."""
    rows = ctx.found.get(v.name, {})
    if v.names_no_item:
        keys = [k for k in rows if k[1] == params.get("target")]
        return keys[0] if len(keys) == 1 else None
    anchor, target = params.get("anchor"), params.get("target")
    key: q.Key = (str(anchor), None if target is None else str(target))
    return key if anchor is not None and key in rows else None


def read_excluded(path: Path, ctx: Context, *, shown: str | None = None) -> Excluded:
    """The items the questions of ``path`` used, by the rule a set names an item once. Refuses a file
    from another store, a question without a generator variant, and params that name no anchor."""
    text = path.read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    if raw.get("graph_digest", ctx.digest) != ctx.digest:
        raise ValueError(f"{path} was generated from another store ({raw.get('graph_digest')})")
    items: set[str] = set()
    needed: set[str] = set()
    entries = raw.get("question", [])
    for e in entries:
        v = q.BY_NAME.get(str(e.get("variant")))
        if v is None:
            raise ValueError(
                f"{path}: question {e.get('id')} has no generator variant, so its anchor is unknown"
            )
        key = _key_of(ctx, v, e.get("params", {}))
        if key is None:
            raise ValueError(
                f"{path}: question {e.get('id')}: its params name no eligible anchor of {v.name}"
            )
        e_found = ctx.found[v.name][key]
        named = q._named(v, key, e_found)
        items |= named
        needed |= {i for i in named | q._needs(v, key, e_found) if not q._exempt(i, ctx.private)}
    return Excluded(
        path=shown if shown is not None else path.as_posix(),
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        questions=len(entries),
        items=frozenset(items),
        needed=frozenset(needed),
    )


def banned_by(excluded: Iterable[Excluded], *, needed: bool = False) -> frozenset[str]:
    """The items a draw may neither name nor need: what the excluded files named, or with ``needed`` (the
    fresh test's rule) what they named or needed."""
    return frozenset().union(*((x.needed if needed else x.items) for x in excluded))


def capped_mix(mix: Mapping[Cell, int], found: Pool) -> dict[Cell, int]:
    """``mix`` with no cell asking for more than half of its eligible anchors (rounded down)."""
    return {c: min(n, found.count(c) // 2) for c, n in mix.items()}


# Eligible anchors ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pool:
    """The anchors a draw may still take, before any is taken: per variant, and per cell as (variant,
    anchor) pairs."""

    by_variant: dict[str, int]
    by_cell: dict[Cell, list[Pick]]

    def count(self, cell: Cell) -> int:
        return len(self.by_cell.get(cell, ()))


def _state(ctx: Context, banned: Iterable[str], keep: frozenset[str], rng: random.Random) -> q._Draw:
    return q._Draw(
        rng=rng,
        taken=set(),
        banned=set(banned),
        reserved=q.reserved_items(ctx.found, ctx.private) | keep,
        boundary=q.boundary_anchors(ctx.found),
        show=ctx.show,
    )


def pool(ctx: Context, banned: Iterable[str], keep: frozenset[str] = frozenset()) -> Pool:
    """Every anchor that passes the draw's rules with nothing yet taken: not banned, not kept for hidden
    and boundary questions (or in ``keep``), and with answer items the scorer can tell apart."""
    state = _state(ctx, banned, keep, random.Random(0))  # noqa: S311 - no draw: the rules only
    by_variant: dict[str, int] = {}
    by_cell: dict[Cell, list[Pick]] = defaultdict(list)
    for v in q.VARIANTS:
        n = 0
        for k in sorted(ctx.found.get(v.name, {}), key=q._order):
            e = ctx.found[v.name][k]
            if q._free(v, k, e, state, ctx.private):
                n += 1
                by_cell[cell_of(v, e.hops)].append((v, k))
        by_variant[v.name] = n
    return Pool(by_variant, dict(by_cell))


def _items(ctx: Context, picks: Iterable[Pick]) -> frozenset[str]:
    """The items the questions of ``picks`` name or need, people and private items aside."""
    out: set[str] = set()
    for v, k in picks:
        e = ctx.found[v.name][k]
        out |= {i for i in q._named(v, k, e) | q._needs(v, k, e) if not q._exempt(i, ctx.private)}
    return frozenset(out)


def _scarce_cells(ctx: Context, found: Pool, mix: Mapping[Cell, int]) -> dict[Cell, frozenset[str]]:
    """The fact and none cells with at most twice as many eligible anchors as the draw asks of them (the
    rule ``qgen_relate._scarce`` applies to the dev and test files), and the items those anchors need.
    Every other cell keeps off them."""
    return {
        cell: _items(ctx, found.by_cell.get(cell, ()))
        for cell, n in mix.items()
        if n and cell_class(cell) not in (*SCARCE_CLASSES, "nn-title") and found.count(cell) <= 2 * n
    }


def _cells_of_class(ctx: Context, cls: str) -> list[Cell]:
    cells = {
        cell_of(v, e.hops)
        for v in q.VARIANTS
        for e in ctx.found.get(v.name, {}).values()
        if class_of(v, e.hops) == cls
    }
    return sorted(cells, key=cell_order)


def _class_room(ctx: Context, found: Pool, cls: str) -> int:
    """The most a capped draw takes from a class: half of each of its cells' eligible anchors."""
    return sum(found.count(c) // 2 for c in _cells_of_class(ctx, cls))


def _restricted(ctx: Context, cells: Sequence[Cell]) -> tuple[list[q.Variant], dict[str, dict[q.Key, Found]]]:
    """The variants of ``cells`` and their anchors that fall in one of them."""
    chosen = set(cells)
    variants = [v for v in q.VARIANTS if (v.group or v.name) in {c[0] for c in cells}]
    found = {
        v.name: {k: e for k, e in ctx.found.get(v.name, {}).items() if cell_of(v, e.hops) in chosen}
        for v in variants
    }
    return variants, found


# The draws ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tally:
    """What a draw asked of each cell, what each cell's own draw gave, and what a class fill took from
    each cell."""

    asked: dict[Cell, int]
    drawn: dict[Cell, int]
    filled: dict[Cell, int] = field(default_factory=dict)

    def got(self) -> dict[Cell, int]:
        cells = set(self.drawn) | set(self.filled)
        return {c: self.drawn.get(c, 0) + self.filled.get(c, 0) for c in sorted(cells, key=cell_order)}

    def classes(self) -> dict[str, tuple[int, int]]:
        """Per class: questions asked and questions drawn, fills included."""
        asked, got = by_class(self.asked), by_class(self.got())
        return {c: (asked[c], got[c]) for c in CLASSES}

    def short_cells(self) -> list[tuple[Cell, int, int, int]]:
        """(cell, asked, drawn by the cell, short) for every cell that ran short."""
        return [
            (c, n, self.drawn.get(c, 0), n - self.drawn.get(c, 0))
            for c, n in sorted(self.asked.items(), key=lambda kv: cell_order(kv[0]))
            if self.drawn.get(c, 0) < n
        ]

    @property
    def total(self) -> tuple[int, int]:
        return sum(self.asked.values()), sum(self.got().values())


@dataclass(frozen=True)
class Draw:
    kind: DrawKind
    seed: str
    commit: str | None
    excluded: tuple[Excluded, ...]
    id_prefix: str
    questions: list[q.Generated]
    tally: Tally


def draw_cells(
    ctx: Context,
    mix: Mapping[Cell, int],
    *,
    seed: str,
    banned: Iterable[str],
    keep: frozenset[str] = frozenset(),
    id_prefix: str,
    cap: bool = False,
) -> tuple[list[q.Generated], Tally]:
    """Draw ``mix`` from what ``banned`` and ``keep`` leave, with the pick of the dev and test files.

    Cell by cell, the scarcest first (fewest eligible anchors per question asked, then the order of the
    variants), so a cell another can stand in for never takes what only the scarcer one could use; the
    scarce cells' items are kept off the others, as for the dev and test files. Then each class that ran
    short fills from all its cells. With ``cap`` (the fresh test), no cell gives more than half of its
    eligible anchors, its own draw and the fill together, so no question is forced. Ids are
    ``id_prefix``-NN."""
    rng = random.Random(seed)  # noqa: S311 - a seeded draw of questions, not security
    banned = frozenset(banned)
    state = _state(ctx, banned, keep, rng)
    base = state.reserved
    eligible = pool(ctx, banned, keep)
    limit = capped_mix(mix, eligible) if cap else dict(mix)
    scarce = _scarce_cells(ctx, eligible, mix)
    picks: list[Pick] = []
    drawn: dict[Cell, int] = {}
    asked = [c for c in mix if mix[c]]
    for cell in sorted(asked, key=lambda c: (Fraction(eligible.count(c), mix[c]), cell_order(c))):
        state.reserved = base.union(*(items for c, items in scarce.items() if c != cell))
        variants, found = _restricted(ctx, [cell])
        chosen = q._pick(variants, found, limit[cell], state, ctx.private)
        drawn[cell] = len(chosen)
        picks += chosen
    filled: dict[Cell, int] = defaultdict(int)
    for cls in CLASSES:
        cells = _cells_of_class(ctx, cls)
        missing = sum(n for c, n in mix.items() if cell_class(c) == cls) - sum(
            n for c, n in drawn.items() if cell_class(c) == cls
        )
        if missing <= 0:
            continue
        state.reserved = base.union(*(items for c, items in scarce.items() if cell_class(c) != cls))
        # Uncapped, the class fills from all its cells at once. Capped, cell by cell, the fullest first,
        # each within half of its eligible anchors less what it gave already.
        groups = (
            [[c] for c in sorted(cells, key=lambda c: (-eligible.count(c), cell_order(c)))]
            if cap
            else [cells]
        )
        for group in groups:
            room = missing
            if cap:
                given = drawn.get(group[0], 0) + filled.get(group[0], 0)
                room = min(missing, eligible.count(group[0]) // 2 - given)
            if room <= 0:
                continue
            variants, found = _restricted(ctx, group)
            for v, k in q._pick(variants, found, room, state, ctx.private):
                filled[cell_of(v, ctx.found[v.name][k].hops)] += 1
                picks.append((v, k))
                missing -= 1
            if missing <= 0:
                break
    rng.shuffle(picks)
    questions = [
        q._question(f"{id_prefix}-{n:02d}", v, k, ctx.found[v.name][k], ctx.show, rng)
        for n, (v, k) in enumerate(picks, start=1)
    ]
    return questions, Tally(dict(mix), drawn, dict(filled))


def fresh_test(
    ctx: Context,
    excluded: Sequence[Excluded],
    *,
    commit: str | None = None,
    seed: str | None = None,
    mix: Mapping[Cell, int] = FRESH_MIX,
    id_prefix: str = FRESH_PREFIX,
) -> Draw:
    """The fresh test set: ``mix``, each cell capped at half its pool, from what the excluded files leave
    (named or needed). Give the freeze ``commit`` (the seed is then ``commit_seed(commit)``) or, for a
    throwaway draw, a ``seed``."""
    if (commit is None) == (seed is None):
        raise ValueError("give the freeze commit or a seed, not both and not neither")
    used = commit_seed(commit) if commit is not None else str(seed)
    banned = banned_by(excluded, needed=True)
    questions, tally = draw_cells(ctx, mix, seed=used, banned=banned, id_prefix=id_prefix, cap=True)
    return Draw("fresh-test", used, commit, tuple(excluded), id_prefix, questions, tally)


def extra_dev_mix(
    found: Pool, mix: Mapping[Cell, int] = FRESH_MIX, *, size: int = EXTRA_DEV_SIZE, plenty: int = PLENTY
) -> tuple[dict[Cell, int], tuple[Cell, ...]]:
    """The cells an extra dev set may use, with their counts, and the cells it keeps for the fresh test.

    A cell may be used when its class is a fact, none or title-word class and it has at least ``plenty``
    eligible anchors for each question the fresh test asks of it. The counts are ``mix`` over those cells,
    scaled to ``size`` by largest remainder (ties to the earlier cell)."""
    ordered = sorted((c for c in mix if mix[c]), key=cell_order)
    usable = [c for c in ordered if cell_class(c) not in SCARCE_CLASSES and found.count(c) >= plenty * mix[c]]
    kept = tuple(c for c in ordered if c not in usable)
    total = sum(mix[c] for c in usable)
    if not total:
        return {}, kept
    share = {c: Fraction(mix[c] * size, total) for c in usable}
    counts = {c: int(share[c]) for c in usable}
    left = size - sum(counts.values())
    for c in sorted(usable, key=lambda c: (-(share[c] - counts[c]), cell_order(c)))[:left]:
        counts[c] += 1
    return {c: n for c, n in counts.items() if n}, kept


def extra_dev(
    ctx: Context,
    excluded: Sequence[Excluded],
    *,
    seed: str,
    mix: Mapping[Cell, int] = FRESH_MIX,
    size: int = EXTRA_DEV_SIZE,
    plenty: int = PLENTY,
    id_prefix: str = EXTRA_DEV_PREFIX,
) -> Draw:
    """An extra dev set: the cells ``extra_dev_mix`` allows, from what the excluded files leave, keeping
    off every item an eligible anchor of the other cells needs."""
    banned = banned_by(excluded)
    found = pool(ctx, banned)
    counts, kept = extra_dev_mix(found, mix, size=size, plenty=plenty)
    keep = _items(ctx, (p for c in kept for p in found.by_cell.get(c, ())))
    questions, tally = draw_cells(ctx, counts, seed=seed, banned=banned, keep=keep, id_prefix=id_prefix)
    return Draw("extra-dev", seed, None, tuple(excluded), id_prefix, questions, tally)


# Counts only ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """The pool a fresh draw would start from, with no draw: eligible anchors per variant and per cell, and
    per class the questions asked and the most a draw can give (``room``: distinct anchors the class's
    cells hold, so two questions never name one item, and ``capped``: half of each cell's pool)."""

    excluded: tuple[Excluded, ...]
    by_variant: dict[str, int]
    by_cell: dict[Cell, int]
    asked: dict[str, int]
    room: dict[str, int]
    capped: dict[str, int]
    extra_dev: dict[Cell, int]
    kept: tuple[Cell, ...]

    def at_most(self) -> dict[str, int]:
        return {c: min(self.asked[c], self.room[c], self.capped[c]) for c in CLASSES}


def plan(ctx: Context, excluded: Sequence[Excluded], mix: Mapping[Cell, int] = FRESH_MIX) -> Plan:
    """The fresh test's pool by its rule (named or needed items left out), and what an extra dev draw
    would take by its own rule (named items left out)."""
    found = pool(ctx, banned_by(excluded, needed=True))
    room: dict[str, set[frozenset[str]]] = defaultdict(set)
    for cell, picks in found.by_cell.items():
        for v, k in picks:
            room[cell_class(cell)].add(frozenset(q._named(v, k, ctx.found[v.name][k])))
    counts, kept = extra_dev_mix(pool(ctx, banned_by(excluded)), mix)
    return Plan(
        excluded=tuple(excluded),
        by_variant=found.by_variant,
        by_cell={c: found.count(c) for c in sorted(set(found.by_cell) | set(mix), key=cell_order)},
        asked=by_class(mix),
        room={c: len(room[c]) for c in CLASSES},
        capped={c: _class_room(ctx, found, c) for c in CLASSES},
        extra_dev=counts,
        kept=kept,
    )


def plan_lines(p: Plan, mix: Mapping[Cell, int] = FRESH_MIX) -> list[str]:
    """The plan as text: counts only, never a question."""
    lines = [f"exclusions: {len(p.excluded)} files"]
    lines += [
        f"  {x.path}: {x.questions} questions, {len(x.needed)} items named or needed left out"
        for x in p.excluded
    ]
    lines += ["eligible anchors left, per variant:"]
    lines += [f"  {name:28} {n:5}" for name, n in p.by_variant.items()]
    lines += ["eligible anchors left, per cell (the fresh test asks):"]
    lines += [f"  {cell_name(c):28} {n:5}  ({mix.get(c, 0)})" for c, n in p.by_cell.items()]
    at_most = p.at_most()
    lines += [
        "fresh test mix, per class: asked, room (distinct anchors left), half the pool (the cap), at most "
        "drawn, short:"
    ]
    lines += [
        f"  {c:16} asked {p.asked[c]:3}  room {p.room[c]:5}  half {p.capped[c]:5}  at most {at_most[c]:3}  "
        f"short {p.asked[c] - at_most[c]:3}"
        for c in CLASSES
    ]
    asked, best = sum(p.asked.values()), sum(at_most.values())
    lines.append(f"  {'all':16} asked {asked:3}  at most {best} questions, short at least {asked - best}")
    lines.append(
        "  (an upper bound from counts alone; the draw reports its exact counts, and a class can come out "
        "lower when two of its questions would need one item)"
    )
    lines.append(
        f"an extra dev draw would take {sum(p.extra_dev.values())} questions: "
        + ", ".join(f"{cell_name(c)} {n}" for c, n in p.extra_dev.items())
    )
    lines.append("and keep for the fresh test: " + ", ".join(cell_name(c) for c in p.kept))
    return lines


# Files ----------------------------------------------------------------------------------------------------

_LINE: Final = re.compile(r'^# (draw|id_prefix|freeze_commit) = ("[^"\n]*")$', re.M)
_EXCLUDE: Final = re.compile(r'^# exclude = ("[^"\n]*") sha256 "([0-9a-f]{64})"$', re.M)


def summary_lines(d: Draw) -> list[str]:
    """What a draw gave, in counts: per class, then every cell that ran short. Never a question."""
    asked, got = d.tally.total
    lines = [f"{got} questions of the {asked} asked"]
    for c, (a, g) in d.tally.classes().items():
        if a or g:
            lines.append(f"class {c}: asked {a}, drawn {g}" + (f", short {a - g}" if g < a else ""))
    for cell, a, own, short in d.tally.short_cells():
        lines.append(f"cell {cell_name(cell)}: asked {a}, drawn {own}, short {short}")
    filled = {c: n for c, n in d.tally.filled.items() if n}
    if filled:
        lines.append("class fills took: " + ", ".join(f"{cell_name(c)} {n}" for c, n in filled.items()))
    if not d.tally.short_cells():
        lines.append("no cell ran short")
    return lines


def _provenance(d: Draw) -> list[str]:
    what = {
        "fresh-test": [
            "# Draw: the fresh test set. Each cell asks for what the old test file had of it, and never more",
            "# than half of its eligible anchors, from what the excluded files leave; a cell that runs short",
            "# gives what it has, then its class fills the rest from its other cells, each within half of",
            "# its eligible anchors. The counts below say what ran short.",
        ],
        "extra-dev": [
            "# Draw: an extra dev set. No hidden, boundary or superlative question, and nothing from a cell",
            f"# the fresh test could run short of (fewer than {PLENTY} eligible anchors per fresh question);",
            "# every item an eligible anchor of those cells needs is kept off.",
        ],
    }[d.kind]
    lines = ["#", *what, f"# draw = {json.dumps(d.kind)}", f"# id_prefix = {json.dumps(d.id_prefix)}"]
    if d.commit is not None:
        lines += [
            f"# freeze_commit = {json.dumps(d.commit)}",
            "# The seed is the SHA-256 of the freeze commit's 40-character id, as ASCII.",
        ]
    lines += [
        "# Every item a question of these files named or needed is left out (people and private items aside):"
        if d.kind == "fresh-test"
        else "# Every anchor used by a question of these files is left out:"
    ]
    lines += [f"# exclude = {json.dumps(x.path)} sha256 {json.dumps(x.sha256)}" for x in d.excluded]
    lines += [f"# {line}" for line in summary_lines(d)]
    return lines


def render(d: Draw, digest: str, *, at: str) -> str:
    """The file: ``qgen_relate.render``'s, with the draw's provenance and counts in its header comment."""
    text = q.render(SET_OF[d.kind], d.questions, digest, seed=d.seed, at=at)
    head, sep, rest = text.partition("\nworld = ")
    assert sep, "the header has no world line"
    return head + "\n" + "\n".join(_provenance(d)) + sep + rest


@dataclass(frozen=True)
class Header:
    draw: DrawKind
    id_prefix: str
    commit: str | None
    seed: str
    generated: str
    excluded: tuple[tuple[str, str], ...]  # path, SHA-256


def read_header(text: str) -> Header:
    """The draw's provenance from a written file. Raises ``ValueError`` when a line is missing."""
    raw = tomllib.loads(text)
    found = {m.group(1): json.loads(m.group(2)) for m in _LINE.finditer(text)}
    if found.get("draw") not in SET_OF or "id_prefix" not in found:
        raise ValueError("the file is not an extra dev or fresh test draw (no '# draw =' line)")
    return Header(
        draw=found["draw"],
        id_prefix=str(found["id_prefix"]),
        commit=found.get("freeze_commit"),
        seed=str(raw["seed"]),
        generated=str(raw["generated"]),
        excluded=tuple((json.loads(m.group(1)), m.group(2)) for m in _EXCLUDE.finditer(text)),
    )


def verify(path: Path, ctx: Context, repo: Path = Path()) -> list[str]:
    """Problems with a drawn file, none when it is exactly what its header's draw gives: each excluded file
    as recorded, the seed the freeze commit's when the file names one, and the same bytes again. Which
    files a fresh test must leave out (``FRESH_EXCLUDE``) is the fresh run's preflight's check."""
    text = path.read_text(encoding="utf-8")
    try:
        h = read_header(text)
    except (ValueError, KeyError, tomllib.TOMLDecodeError) as e:
        return [f"{path}: {e}"]
    problems = []
    if h.commit is not None and commit_seed(h.commit) != h.seed:
        problems.append(f"{path}: the seed is not the SHA-256 of the freeze commit {h.commit}")
    if h.draw == "fresh-test" and h.commit is None:
        problems.append(f"{path}: a fresh test draw names no freeze commit (a throwaway draw?)")
    excluded = []
    for shown, sha in h.excluded:
        source = repo / shown
        if not source.is_file():
            problems.append(f"{path}: the excluded file {shown} is missing")
            continue
        x = read_excluded(source, ctx, shown=shown)
        if x.sha256 != sha:
            problems.append(f"{path}: the excluded file {shown} changed since the draw")
        excluded.append(x)
    if problems:
        return problems
    if h.draw == "fresh-test":
        d = fresh_test(ctx, excluded, commit=h.commit, id_prefix=h.id_prefix)
    else:
        d = extra_dev(ctx, excluded, seed=h.seed, id_prefix=h.id_prefix)
    if render(d, ctx.digest, at=h.generated) != text:
        problems.append(f"{path}: the draw its header describes gives other bytes")
    return problems


__all__ = [
    "CLASSES",
    "FRESH_EXCLUDE",
    "FRESH_MIX",
    "Context",
    "Draw",
    "Excluded",
    "Plan",
    "Tally",
    "commit_seed",
    "extra_dev",
    "fresh_test",
    "load",
    "mix_of",
    "plan",
    "read_excluded",
    "render",
    "resolve_commit",
    "verify",
]
