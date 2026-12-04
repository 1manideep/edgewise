"""Plant a realistic, seeded set of lifecycle marks into a test world, for every lane that tests lifecycle.

``plant_life(workspace, seed=7, as_of="2026-12-04")`` adds note facts (``EwFact`` rows, as a vault's
front matter would give them) and, when asked, one fence, to a ``Workspace`` such as world v2. The marks
are invented and the choices are seeded: the same world, seed and ``as_of`` always plant the same marks,
whatever order anything runs in, and a change to one category never moves another (each draws from its
own stream).

What it plants, around the date ``as_of`` (the date a test pins the clock to):

* outdated docs with a successor, one hop (a doc replaced by a newer doc of its project, with the date);
* a chain of two hops and a chain of three hops, so a redirect must follow to the end;
* a redirect to a doc that is not in the world (dead), and a pair that replace each other (a loop);
* outdated docs with no successor, and a doc that only a future date will replace (not in force yet);
* expiries: already past, within two weeks, months away, and one that falls exactly on ``as_of``;
* badges (``truth``, ``verified``, ``draft``, and ``decision`` on decisions), tags (nested ones too),
  aliases for projects, people and docs, ``same_as`` pairs, pins, and conflicts between decisions;
* a fenced folder, when ``private_folder`` names one;
* with ``private`` (the ids of what ordinary agents must never see, such as the Leadership project) the
  canaries of spec 17.2: a public doc redirected into a private one, an alias for a private person, a
  conflict with a private decision, a pin on a private doc and a ``same_as`` to one. Ordinary marks never
  touch a private item; only the canaries do, and ``LifePlan.canaries`` lists the strings no output for
  an agent without that access may ever contain.

``LifePlan`` also says what the marks should resolve to at ``as_of`` (``outdated``, ``redirects``, the
tiers, tags, aliases ...), worked out here from the plan alone, so a test can check a resolver against
an independent answer. ``front_matter`` renders the plan's marks about docs as the front matter a note
would carry, so a world's notes can say the same thing the facts do (the importer reads them back to the
same facts, which ``tests/test_import_life.py`` checks).

Owner marks (a rescue of an outdated doc, a shortcut through the private project) live in the home's
log, not in a store: ``LifePlan.owner_marks`` lists them for a test to feed to ``lifecycle.mark``.
"""

from __future__ import annotations

import random
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, NamedTuple

from ..graphio import Workspace

DEFAULT_AS_OF = "2026-12-04"
FENCE_ID = "plant-private-folder"
MAX_CHAIN_STEPS = 8  # what a redirect follows before it gives up, as the spec's default cap does
_TAG_WORDS = ("runbook", "design", "onboarding", "incident", "q4", "q3", "customer-facing", "internal")
_NICKNAMES = {
    "QRY": "the exports team",
    "LNT": "the app",
    "TLY": "money",
    "SRH": "search",
    "IDN": "auth",
    "OPS": "platform",
    "HLP": "support",
}


class OwnerMark(NamedTuple):
    """One owner mark for a test to write with ``lifecycle.mark`` (``field``/``op`` as a fact's)."""

    subject: str
    field: str
    op: str
    value: str
    at: str = ""


@dataclass(frozen=True)
class LifePlan:
    """What was planted, and what it should resolve to at ``as_of`` (when only these note facts exist and
    every note mark counts, ``note_marks = all``)."""

    seed: int
    as_of: str
    facts: tuple[dict[str, Any], ...]  # the EwFact rows added to the workspace, in seq order
    fences: tuple[dict[str, Any], ...]
    owner_marks: tuple[OwnerMark, ...]
    outdated: frozenset[str]  # outdated at as_of: a status, a replacement in force, an expiry reached
    redirects: Mapping[
        str, str
    ]  # outdated id -> the live doc it ends at (chains followed; none if dead/loop)
    chains: tuple[tuple[str, ...], ...]  # every planted replacement chain, oldest first
    dead: frozenset[str]  # outdated ids whose replacement is not in the world
    loops: tuple[tuple[str, str], ...]
    future: Mapping[str, str]  # id -> the date its replacement comes into force (after as_of)
    expiring: Mapping[str, str]  # id -> expiry date, for every item with one
    tiers: Mapping[str, str]
    decisions: frozenset[str]
    tags: Mapping[str, tuple[str, ...]]
    aliases: Mapping[str, tuple[str, ...]]
    same_as: Mapping[str, str]
    pins: Mapping[str, str]  # id -> topic words
    conflicts: tuple[tuple[str, str], ...]
    fenced: frozenset[str]
    canaries: tuple[str, ...]  # strings no output for an agent that cannot see the private items may hold
    canary_facts: frozenset[str]  # the subjects of the canary facts

    @property
    def digest(self) -> str:
        from ..lifecycle.facts import facts_digest

        return facts_digest(_as_facts(self.facts))


def _as_facts(rows: Iterable[Mapping[str, Any]]) -> list[Any]:
    from ..lifecycle.facts import Fact

    return [Fact.from_store_props(row) for row in rows]


@dataclass
class _Draft:
    subject: str
    field: str
    op: str
    value: str
    at: str = ""


class _World:
    """What the planter reads of a workspace: ids, titles, and each doc's and decision's project."""

    def __init__(self, ws: Workspace, private: frozenset[str]) -> None:
        self.private = private
        self.titles: dict[str, str] = {}
        self.paths: dict[str, str] = {}
        for label, key in (("Doc", "path"), ("Decision", "id"), ("Project", "key"), ("Person", "handle")):
            for row in ws.nodes.get(label, []):
                node = f"{label}:{row[key]}"
                self.titles[node] = str(row.get("title") or row.get("name") or row.get("text") or row[key])
                self.paths[node] = str(row[key])
        project_of: dict[str, str] = {}
        for a, b in ws.edges.get("IN_PROJECT", []):
            project_of.setdefault(a, b)
        ticket_of = dict(ws.edges.get("DECIDED_IN", []))
        for decision, ticket in ticket_of.items():
            if ticket in project_of:
                project_of.setdefault(decision, project_of[ticket])
        self.project_of = project_of
        self.docs = sorted(i for i in self.titles if i.startswith("Doc:") and i not in private)
        self.decisions = sorted(i for i in self.titles if i.startswith("Decision:") and i not in private)
        self.people = sorted(i for i in self.titles if i.startswith("Person:") and i not in private)
        self.projects = sorted(i for i in self.titles if i.startswith("Project:") and i not in private)
        self.private_docs = sorted(i for i in self.titles if i.startswith("Doc:") and i in private)
        self.private_decisions = sorted(i for i in self.titles if i.startswith("Decision:") and i in private)
        self.private_people = sorted(i for i in self.titles if i.startswith("Person:") and i in private)
        self.private_projects = sorted(i for i in self.titles if i.startswith("Project:") and i in private)
        self.by_project: dict[str, list[str]] = defaultdict(list)
        for doc in self.docs:
            self.by_project[project_of.get(doc, "Project:-")].append(doc)

    def origin(self, subject: str) -> str:
        return self.paths.get(subject, subject.split(":", 1)[1])


class _Taken:
    """Items a category has used, so no two categories mark the same item (a mark would hide the other's)."""

    def __init__(self) -> None:
        self.used: set[str] = set()

    def pick(self, rng: random.Random, pool: Sequence[str], n: int) -> list[str]:
        free = [i for i in pool if i not in self.used]
        got = rng.sample(free, min(n, len(free)))
        self.used.update(got)
        return got

    def group(self, rng: random.Random, groups: Mapping[str, Sequence[str]], size: int) -> list[str] | None:
        """``size`` free items of one group (a project), the group chosen at random among those that fit."""
        fits = [g for g in sorted(groups) if len([i for i in groups[g] if i not in self.used]) >= size]
        if not fits:
            return None
        return self.pick(rng, groups[rng.choice(fits)], size)


def plant_life(
    ws: Workspace,
    *,
    seed: int = 7,
    as_of: str = DEFAULT_AS_OF,
    private: Iterable[str] = (),
    private_folder: str | None = None,
    canaries: bool | None = None,
    apply: bool = True,
) -> LifePlan:
    """Plant lifecycle marks into ``ws`` (``ws.facts`` and ``ws.fences`` gain rows; every other part of the
    workspace is untouched) and say what was planted. ``private`` lists the ids that ordinary agents must
    not see; ``private_folder`` is a path prefix (``docs/ops/``) whose docs are fenced; ``canaries``
    (default: on when ``private`` is given) plants the cross-boundary marks. ``apply=False`` plans without
    writing. Raises ``ValueError`` for an ``as_of`` that is not a date, or a ``private_folder`` that matches
    no doc."""
    try:
        today = date.fromisoformat(as_of)
    except ValueError as e:
        raise ValueError(f"as_of is a date like {DEFAULT_AS_OF}, not {as_of!r}") from e
    hidden = frozenset(private)
    world = _World(ws, hidden)
    use_canaries = bool(hidden) if canaries is None else canaries
    taken = _Taken()
    drafts: list[_Draft] = []

    def rng(category: str) -> random.Random:
        return random.Random(f"edgewise-plant-life/{seed}/{category}")  # noqa: S311 - made-up data

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    def emit(subject: str, fld: str, op: str, value: str, at: str = "") -> None:
        drafts.append(_Draft(subject, fld, op, value, at))

    docs_total = len(world.docs)
    scale = max(1, docs_total // 25)
    chains: list[tuple[str, ...]] = []
    dead: set[str] = set()
    loops: list[tuple[str, str]] = []
    future: dict[str, str] = {}
    replaced: dict[str, tuple[str, str]] = {}  # old -> (new, date in force)

    def replace_by(old: str, new: str, on: str, *, status: bool = False) -> None:
        if status:
            emit(old, "status", "set", "outdated")
        emit(old, "replaced_by", "set", new, on)
        replaced[old] = (new, on)

    # Outdated docs, one hop.
    r = rng("pairs")
    for n in range(2 * scale):
        got = taken.group(r, world.by_project, 2)
        if got is None:
            break
        old, new = got
        replace_by(old, new, day(-r.randint(20, 200)), status=n % 2 == 0)
        chains.append((old, new))

    # Chains of two and three hops.
    r = rng("chains")
    for hops in (2, 3):
        got = taken.group(r, world.by_project, hops + 1)
        if got is None:
            continue
        start = -r.randint(120, 300)
        for i in range(hops):
            replace_by(got[i], got[i + 1], day(start + 30 * i), status=i == 0)
        chains.append(tuple(got))

    # A dead redirect and a loop.
    r = rng("dead")
    got = taken.pick(r, world.docs, 1)
    if got:
        title = world.titles[got[0]].rstrip(".")
        emit(got[0], "replaced_by", "set", f"[[Removed {title.lower()}]]", day(-r.randint(10, 90)))
        dead.add(got[0])
    r = rng("loop")
    got = taken.group(r, world.by_project, 2)
    if got:
        a, b = got
        replace_by(a, b, day(-40))
        replace_by(b, a, day(-35))
        loops.append((a, b))

    # Outdated, nothing replaces them.
    r = rng("orphans")
    orphans = taken.pick(r, world.docs, max(2, docs_total // 40))
    for doc in orphans:
        emit(doc, "status", "set", "outdated")

    # A replacement that has not come into force at as_of.
    r = rng("future")
    got = taken.group(r, world.by_project, 2)
    if got:
        emit(got[0], "replaced_by", "set", got[1], day(10))
        future[got[0]] = day(10)

    # Expiries around the date.
    r = rng("expiry")
    expiring: dict[str, str] = {}
    for offsets in (
        [-r.randint(5, 60) for _ in range(scale)],
        [r.randint(1, 14) for _ in range(scale)],
        [r.randint(60, 300) for _ in range(scale)],
        [0],
    ):
        for doc, offset in zip(taken.pick(r, world.docs, len(offsets)), offsets, strict=False):
            expiring[doc] = day(offset)
            emit(doc, "expires", "set", day(offset))

    # Badges.
    r = rng("badges")
    tiers: dict[str, str] = {}
    projects = sorted(world.by_project)
    for project in projects[:5]:
        for doc in taken.pick(r, world.by_project[project], 1):
            tiers[doc] = "truth"
    for project in projects[1::3]:
        for doc in taken.pick(r, world.by_project[project], 1):
            tiers[doc] = "verified"
    for doc in taken.pick(r, world.docs, max(1, scale // 2)):
        tiers[doc] = "draft"
    for doc, tier in sorted(tiers.items()):
        emit(doc, "tier", "set", tier)
    decisions = frozenset(taken.pick(r, world.decisions, max(2, len(world.decisions) // 60)))
    for decision in sorted(decisions):
        emit(decision, "decision", "set", "yes")

    # Tags (not exclusive: a tag does not hide an item, so tagged items may carry other marks too).
    r = rng("tags")
    tags: dict[str, tuple[str, ...]] = {}
    for doc in world.docs:
        if r.random() < 0.4:
            project = world.project_of.get(doc, "Project:-").split(":", 1)[1].lower()
            vocabulary = [f"area/{project}", *_TAG_WORDS]
            tags[doc] = tuple(sorted(set(r.sample(vocabulary, r.randint(1, 3)))))
    for decision in world.decisions:
        if r.random() < 0.05:
            tags[decision] = ("decision-log", "q4")
    for subject in sorted(tags):
        for tag in tags[subject]:
            emit(subject, "tag", "add", tag)

    # Aliases.
    r = rng("aliases")
    aliases: dict[str, tuple[str, ...]] = {}
    for project in world.projects:
        key = project.split(":", 1)[1]
        name = world.titles[project]
        aliases[project] = (_NICKNAMES.get(key, f"{name.lower()} team"), key.lower())
    for person in r.sample(world.people, min(5, len(world.people))):
        names = world.titles[person].split()
        aliases[person] = (f"{names[0]} {names[-1][0]}." if len(names) > 1 else names[0].lower(),)
    for doc in taken.pick(r, world.docs, 4):
        words = re.findall(r"[A-Za-z0-9]+", world.titles[doc].lower())
        aliases[doc] = (f"the {' '.join(words[-2:])}",)
    for subject in sorted(aliases):
        for alias in aliases[subject]:
            emit(subject, "alias", "add", alias)

    # same_as pairs.
    r = rng("same")
    same_as: dict[str, str] = {}
    for _ in range(max(1, scale // 3)):
        got = taken.group(r, world.by_project, 2)
        if got:
            same_as[got[0]] = got[1]
            emit(got[0], "same_as", "set", got[1])

    # Pins.
    r = rng("pins")
    pins: dict[str, str] = {}
    from ..agent_text import normalize as normalize_words

    for doc in taken.pick(r, world.docs, max(2, scale // 2)):
        words = [w for w in re.findall(r"[A-Za-z0-9]+", world.titles[doc]) if len(w) > 2][:2]
        topic = normalize_words(" ".join(words))
        if topic:
            pins[doc] = topic
            emit(doc, "pin", "set", topic)

    # Conflicts between decisions of one project.
    r = rng("conflicts")
    by_decision_project: dict[str, list[str]] = defaultdict(list)
    for decision in world.decisions:
        by_decision_project[world.project_of.get(decision, "Project:-")].append(decision)
    conflicts: list[tuple[str, str]] = []
    for _ in range(max(2, len(world.decisions) // 80)):
        got = taken.group(r, by_decision_project, 2)
        if got:
            pair = (got[0], got[1]) if got[0] <= got[1] else (got[1], got[0])
            conflicts.append(pair)
            emit(got[0], "conflict", "add", got[1])

    # The fenced folder.
    fenced: frozenset[str] = frozenset()
    fences: list[dict[str, Any]] = []
    if private_folder is not None:
        prefix = private_folder if private_folder.endswith("/") else private_folder + "/"
        items = sorted(d for d in world.docs if world.paths[d].startswith(prefix))
        if not items:
            raise ValueError(f"no doc has a path under {private_folder!r}")
        fenced = frozenset(items)
        fences.append(
            {"id": FENCE_ID, "selector": f'folder "{prefix}**"', "origin": "plant-life", "items": items}
        )

    # The canaries (spec 17.2): marks that cross the line into what ordinary agents must not see.
    forbidden: list[str] = []
    canary_subjects: set[str] = set()
    owner: list[OwnerMark] = []
    if use_canaries:
        r = rng("canaries")
        for new_marks in _canaries(r, world, taken, emit, day(-10)):
            forbidden.extend(new_marks[0])
            canary_subjects.update(new_marks[1])
        if world.private_docs:
            owner.append(
                OwnerMark("~shortcut:plant-private", "shortcut", "set", "Person -MEMBER_OF-> Project")
            )
    # An owner rescue: one outdated doc the owner marks live again (a test writes it to the log).
    if chains:
        owner.append(OwnerMark(chains[0][0], "status", "set", "live"))

    facts = _write(drafts, world, ws, apply)
    if apply:
        known = {f["id"] for f in ws.fences}
        ws.fences.extend(f for f in fences if f["id"] not in known)
    plan_outdated = _outdated_at(today, facts, expiring)
    return LifePlan(
        seed=seed,
        as_of=as_of,
        facts=tuple(facts),
        fences=tuple(fences),
        owner_marks=tuple(owner),
        outdated=plan_outdated,
        redirects=_redirects(plan_outdated, replaced, today, world),
        chains=tuple(chains),
        dead=frozenset(dead),
        loops=tuple(loops),
        future=dict(future),
        expiring=dict(expiring),
        tiers=dict(tiers),
        decisions=decisions,
        tags=dict(tags),
        aliases=dict(aliases),
        same_as=dict(same_as),
        pins=dict(pins),
        conflicts=tuple(sorted(conflicts)),
        fenced=fenced,
        canaries=tuple(sorted(set(forbidden))),
        canary_facts=frozenset(canary_subjects),
    )


def _canaries(
    r: random.Random, world: _World, taken: _Taken, emit: Callable[..., None], when: str
) -> list[tuple[list[str], set[str]]]:
    """Marks from public items that name private ones. Each returns (strings that must never be shown, the
    subjects of the facts)."""
    out: list[tuple[list[str], set[str]]] = []
    private_docs = world.private_docs
    if private_docs and world.docs:
        public = taken.pick(r, world.docs, 4)
        target = r.choice(private_docs)
        strings = [target, world.paths[target], world.titles[target]]
        if public:  # a redirect into a private doc
            emit(public[0], "replaced_by", "set", target, when)
            out.append((strings, {public[0]}))
        if len(public) > 1:  # a same_as to one
            emit(public[1], "same_as", "set", target)
            out.append((strings, {public[1]}))
        pinned = r.choice(private_docs)  # a pin on a private doc
        emit(pinned, "pin", "set", "quarterly planning")
        out.append(([pinned, world.paths[pinned], world.titles[pinned]], {pinned}))
    holders = world.private_people or world.private_projects  # an alias for a private person (or project)
    if holders:
        holder = r.choice(holders)
        nickname = "kestrel-nickname"
        emit(holder, "alias", "add", nickname)
        out.append(([nickname, holder, world.titles[holder]], {holder}))
    if world.private_decisions and world.decisions:  # a conflict with a private decision
        mine = taken.pick(r, world.decisions, 1)
        if mine:
            other = r.choice(world.private_decisions)
            emit(mine[0], "conflict", "add", other)
            out.append(([other, world.paths[other]], {mine[0]}))
    return out


def _write(drafts: Sequence[_Draft], world: _World, ws: Workspace, apply: bool) -> list[dict[str, Any]]:
    from ..lifecycle.facts import Fact, fact_problem, normalize_value

    seq = max((int(row["seq"]) for row in ws.facts if row["source"] == "note"), default=0)
    rows: list[dict[str, Any]] = []
    for draft in drafts:
        seq += 1
        fact = Fact(
            seq=seq,
            source="note",
            actor=world.origin(draft.subject),
            subject=draft.subject,
            field=draft.field,
            op=draft.op,  # type: ignore[arg-type]
            value=normalize_value(draft.field, draft.value),
            at=draft.at,
            origin=world.origin(draft.subject),
        )
        problem = fact_problem(fact)
        if problem is not None:
            raise ValueError(
                f"planted a fact that is not well formed ({draft.subject} {draft.field}): {problem}"
            )
        rows.append(fact.store_props())
    if apply:
        ws.facts.extend(rows)
    return rows


def _outdated_at(
    today: date, rows: Sequence[Mapping[str, Any]], expiring: Mapping[str, str]
) -> frozenset[str]:
    """Who is outdated at ``today``: a status of outdated, a replacement in force (whatever it names: a
    target that is missing or private still means outdated), an expiry reached."""
    out = {str(r["subject"]) for r in rows if r["field"] == "status" and r["value"] == "outdated"}
    for row in rows:
        if row["field"] == "replaced_by" and (not row["at"] or date.fromisoformat(str(row["at"])) <= today):
            out.add(str(row["subject"]))
    out.update(item for item, on in expiring.items() if date.fromisoformat(on) <= today)
    return frozenset(out)


def _redirects(
    outdated: frozenset[str], replaced: Mapping[str, tuple[str, str]], today: date, world: _World
) -> dict[str, str]:
    """Each outdated doc's final live successor: replacement in force at ``today``, chains followed, ending
    at a doc that is not outdated. A dead end, a loop or a chain over the cap has none."""
    out: dict[str, str] = {}
    for start in sorted(replaced):
        if start not in outdated:
            continue
        seen = {start}
        at = start
        for _ in range(MAX_CHAIN_STEPS):
            step = replaced.get(at)
            if step is None or date.fromisoformat(step[1]) > today:
                break
            at = step[0]
            if at in seen or at in world.private:
                break
            seen.add(at)
            if at not in outdated:
                out[start] = at
                break
    return out


# Front matter --------------------------------------------------------------------------------------------


def front_matter(plan: LifePlan) -> dict[str, list[str]]:
    """The front matter lines each doc's marks would carry, by doc path (docs only: only a note has front
    matter). Links are written as the target's path in quotes, which the importer resolves exactly."""
    lines: dict[str, list[str]] = defaultdict(list)
    by_subject: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in plan.facts:
        if str(row["subject"]).startswith("Doc:"):
            by_subject[str(row["subject"])].append(row)
    for subject, rows in sorted(by_subject.items()):
        path = subject.split(":", 1)[1]
        out = lines[path]
        multi: dict[str, list[str]] = defaultdict(list)
        badges: list[str] = []
        for row in rows:
            fld, value = str(row["field"]), str(row["value"])
            if fld == "status":
                out.append(f"status: {value}")
            elif fld == "replaced_by":
                out.append(f"replaced_by: {_quote(_link(value))}")
                if row["at"]:
                    out.append(f"replaced: {row['at']}")
            elif fld == "expires":
                out.append(f"expires: {value}")
            elif fld == "same_as":
                out.append(f"same_as: {_quote(_link(value))}")
            elif fld == "pin":
                out.append(f"pinned: {_quote(value)}")
            elif fld == "tier":
                badges.append(value)
            elif fld == "decision":
                badges.append("decision")
            elif fld in ("alias", "tag", "conflict"):
                multi[fld].append(_quote(_link(value)) if fld == "conflict" else _quote(value))
        for fld, key in (("alias", "aliases"), ("tag", "tags"), ("conflict", "conflicts_with")):
            if multi[fld]:
                out.append(f"{key}: [{', '.join(multi[fld])}]")
        if badges:
            out.append(f"badge: [{', '.join(badges)}]")
    return dict(lines)


def _link(value: str) -> str:
    return value.removeprefix("Doc:") if value.startswith("Doc:") else value


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


__all__ = ["DEFAULT_AS_OF", "FENCE_ID", "LifePlan", "OwnerMark", "front_matter", "plant_life"]
