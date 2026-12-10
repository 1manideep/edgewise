"""``edgewise world github-brief``: the brief each role's agent is handed for one question, beside the
whole repository's.

For a store built from a public GitHub repository (``edgewise world github OWNER/NAME``, a world folder
``worlds/OWNER/NAME/``), each role's side is the brief under a grant for the role's scope file, and the
other side is the brief under the maintainer's scope file, whose region is the whole repository. The
brief is ``walker.Edgewise.brief``, the one call of evidence the Claude Code hook attaches. No model
runs, and no key or network is needed.

``compare`` does the work, role by role: its plan, its grants of one run (``brief`` allowed, never saved,
issued in a temporary home unless one is given), its marks and its layout. What this module adds is the
words. The repository is public, so nothing in it is called private. An item of the whole repository's
brief that the role's region does not hold is marked with what is true of it:

* KEPT OUT: the role's rule without its exclude reaches it, so the role's fence keeps it out
  (``world.kept_out``). The contributor's rule is the maintainer's with an exclude, so every item it
  misses is one of these: a security-labelled issue, an open draft, a commit of an unmerged branch.
* OUTSIDE: the role's rule does not reach it at all. For the docs role, most code is simply outside its
  region.

Under the sides, the why-not sentence of the first marked items is ``region.why_not``'s, as compare
prints it; ``--json`` carries one for every marked item.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from .. import compare
from ..compare import BOLD, DIM, GREEN, RED, CompareError, Comparison, Item, Line, Side
from ..grants import Home
from .world import ROLES, WorldDir, WorldError, check_repo

OPEN_ROLE: Final = "maintainer"  # the role whose region is the whole repository
OPEN_LABEL: Final = "WHOLE REPOSITORY"
KEPT_OUT: Final = "KEPT OUT"  # the tag of an item the role's fence keeps out
OUTSIDE: Final = " OUTSIDE"  # of one its rule never reaches: as wide, so every title is cut at one column
HOME_PREFIX: Final = "edgewise-github-brief-"

MEANS: Final = {
    "in_role_view": "on the repository side: whether the role's region holds the item",
    "kept_out": "the role's rule without its exclude reaches the item, so its fence keeps it out",
    "outside": "the role's rule does not reach the item at all",
    "tokens_estimate": f"characters of the attached brief / {compare.CHARS_PER_TOKEN}, rounded up",
}


class BriefError(Exception):
    """A brief that cannot be shown. The message says what to do."""


# What a run holds ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleBrief:
    """One role's brief (the scoped side) beside the whole repository's (the open side), whose items the
    role's region does not hold are marked KEPT OUT or OUTSIDE."""

    role: str
    scope_file: Path
    comparison: Comparison

    @property
    def missing(self) -> tuple[Item, ...]:
        """The whole repository's items this role was not handed: its region does not hold them."""
        return self.comparison.open.private

    @property
    def kept_out(self) -> tuple[Item, ...]:
        return tuple(i for i in self.missing if i.mark == KEPT_OUT)

    def to_json(self) -> dict[str, Any]:
        c = self.comparison
        return {
            "role": self.role,
            "scope_file": str(self.scope_file),
            "brief": _side_json(c.scoped, marks=False),
            "repository": _side_json(c.open, marks=True),
            "counts": {
                "items": len(c.scoped.items),
                "tokens_estimate": c.scoped.tokens,
                "repository_items": len(c.open.items),
                "repository_tokens_estimate": c.open.tokens,
                "not_in_view": len(self.missing),
                "kept_out": len(self.kept_out),
                "outside": len(self.missing) - len(self.kept_out),
            },
            "seconds": round(c.seconds, 3),
        }


@dataclass(frozen=True)
class Briefs:
    """Every role asked, for one question, in the order asked."""

    repo: str
    world: WorldDir
    question: str
    roles: tuple[RoleBrief, ...]
    seconds: float

    def to_json(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "world": str(self.world.root),
            "store": str(self.world.store),
            "question": self.question,
            "repository_scope_file": str(self.world.scope_file(OPEN_ROLE)),
            "roles": {rb.role: rb.to_json() for rb in self.roles},
            "means": dict(MEANS),
            "seconds": round(self.seconds, 3),
        }


def _side_json(side: Side, *, marks: bool) -> dict[str, Any]:
    return {
        "agent": side.agent,
        "scope": side.scope_id,
        "region": side.region_id,
        "region_items": side.region_items,
        "shape": side.shape,
        "hook_attaches": side.attached,
        "brief": side.block,
        "items": [_item_json(i, marks=marks) for i in side.items],
        "links": [list(link) for link in side.links],
        "chars": side.chars,
        "tokens_estimate": side.tokens,
    }


def _item_json(item: Item, *, marks: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"id": item.id, "key": item.key, "label": item.label, "title": item.title}
    if marks:
        out["in_role_view"] = not item.private
        if item.private:
            out["kept_out"] = item.mark == KEPT_OUT
            out["why_not"] = item.why
    return out


# The world folder and its roles --------------------------------------------------------------------------


def locate(repo: str, folder: Path | None = None) -> WorldDir:
    """The world folder of ``repo``: ``folder`` itself when it is one (it has a store or scopes), else
    ``folder/OWNER/NAME``; ``worlds/OWNER/NAME`` without ``folder``."""
    try:
        check_repo(repo)
    except WorldError as e:
        raise BriefError(f"{e}: give the repository as OWNER/NAME, as edgewise world github took it.") from e
    if folder is None:
        return WorldDir.for_repo(repo)
    here = WorldDir(folder)
    if here.store.exists() or here.scopes.is_dir():
        return here
    nested = WorldDir.for_repo(repo, folder)
    return nested if nested.root.is_dir() else here


def roles_in(w: WorldDir) -> tuple[str, ...]:
    """The roles with a scope file in the world folder: the known roles in their order, then any other
    in the order of its name."""
    found = {p.stem for p in w.scopes.glob("*.toml") if p.is_file()} if w.scopes.is_dir() else set()
    return tuple(r for r in ROLES if r in found) + tuple(sorted(found - set(ROLES)))


def pick(repo: str, w: WorldDir, role: str | None = None) -> tuple[str, ...]:
    """The roles to show: ``role``, or every role but the maintainer's, whose view is the whole
    repository. Raises BriefError for a world folder that is not built or a role it does not have."""
    build = f"edgewise world github {repo}"
    if not w.root.is_dir():
        raise BriefError(f"There is no world folder for {repo} at {w.root}. Run {build} first.")
    if not w.store.is_file():
        raise BriefError(f"The world folder {w.root} has no store at {w.store}. Run {build} to build it.")
    roles = roles_in(w)
    if OPEN_ROLE not in roles:
        raise BriefError(
            f"The world folder {w.root} has no {OPEN_ROLE} scope ({w.scope_file(OPEN_ROLE)}), whose region "
            f"is the whole repository each role is shown beside. Run {build} to write the role scopes."
        )
    if role is not None:
        if role not in roles:
            raise BriefError(f"Unknown role {role!r}; the roles of {repo} are {', '.join(roles)}.")
        return (role,)
    others = tuple(r for r in roles if r != OPEN_ROLE)
    if not others:
        raise BriefError(
            f"The world folder {w.root} has no role but the {OPEN_ROLE}. Pass --role {OPEN_ROLE} to see its "
            f"brief, or run {build} to write the other role scopes."
        )
    return others


def plan(w: WorldDir, role: str) -> compare.Plan:
    """Compare's plan for one role: the role's scope file on the scoped side, the maintainer's on the
    open side, each for an agent named after its role."""

    def spec(name: str, r: str) -> compare.SideSpec:
        path = w.scope_file(r)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise BriefError(f"Cannot read the scope file {path}: {e.strerror or e}.") from e
        note = str(path.relative_to(w.root))  # the store's path, in the line above, names the world
        return compare.SideSpec(name, note=note, agent=f"{r}-agent", scope_text=text, scope_file=path)

    return compare.Plan(None, w.store, spec("scoped", role), spec("open", OPEN_ROLE))


# Running it ----------------------------------------------------------------------------------------------


def run(
    repo: str,
    question: str,
    *,
    role: str | None = None,
    folder: Path | None = None,
    home: Home | None = None,
    say: Callable[[str], None] | None = None,
) -> Briefs:
    """Ask ``question`` under each role's grant and the maintainer's, and mark what each role was not
    handed. The grants are compare's grants of one run, issued in ``home``, or in a temporary home that
    is removed after when ``home`` is None."""
    started = time.perf_counter()
    if not question.strip():
        raise BriefError("Give the question, as an agent would ask it.")
    w = locate(repo, folder)
    roles = pick(repo, w, role)
    said: set[str] = set()

    def once(line: str) -> None:  # the maintainer's region is stored once, however many roles need it
        if say is not None and line not in said:
            said.add(line)
            say(line)

    with ExitStack() as stack:
        if home is None:
            home = Home(Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=HOME_PREFIX))))
        try:
            runs = [(r, compare.run(question, plan(w, r), home, say=once)) for r in roles]
        except CompareError as e:
            raise BriefError(str(e)) from e
    marked = _mark(w, runs)
    briefs = tuple(RoleBrief(r, w.scope_file(r), marked[r]) for r, _ in runs)
    return Briefs(repo, w, question.strip(), briefs, time.perf_counter() - started)


def _mark(w: WorldDir, runs: list[tuple[str, Comparison]]) -> dict[str, Comparison]:
    """Each comparison with its open side's unheld items marked KEPT OUT (the role's fence keeps them
    out) or OUTSIDE (its rule never reaches them). The store is opened once, and only when some role
    was not handed an item."""
    from ..scope import Scope, ScopeError
    from ..store import Store, StoreError
    from .world import kept_out

    out = dict(runs)
    due = [(r, c) for r, c in runs if c.open.private]
    if not due:
        return out
    try:
        with Store.open(w.store, read_only=True) as st:
            for r, c in due:
                fenced = kept_out(st, Scope.from_toml(w.scope_file(r).read_text(encoding="utf-8")))
                items = tuple(
                    replace(i, mark=KEPT_OUT if i.id in fenced else OUTSIDE) if i.private else i
                    for i in c.open.items
                )
                out[r] = replace(c, open=replace(c.open, items=items))
    except (StoreError, ScopeError, OSError) as e:
        raise BriefError(f"Cannot tell what the fences keep out in {w.store}: {e}") from e
    return out


# Text ----------------------------------------------------------------------------------------------------


def render(b: Briefs, width: int | None = None, *, color: bool = False) -> str:
    """Each role's brief beside the whole repository's, in compare's layout, one role after another."""
    return "\n\n\n".join(
        compare.render(rb.comparison, width, color=color, words=_words(rb.role)) for rb in b.roles
    )


def _words(role: str) -> compare.Words:
    """Compare's layout in this world's words: the role and the whole repository, never "private"."""

    def reasons(c: Comparison, width: int) -> list[Line]:
        missing = c.open.private
        if not missing:
            same = [i.id for i in c.scoped.items] == [i.id for i in c.open.items]
            say = (
                f"The {role} agent is handed the whole repository's brief, item for item."
                if same
                else f"Every item of the whole repository's brief is in the {role} view."
            )
            return [[(text, DIM)] for text in compare.wrap(say, width)]
        out = compare.why_lines(missing[: compare.MAX_REASONS], width)
        more = len(missing) - compare.MAX_REASONS
        if more > 0:
            say = f"and {more} more not in the {role} view: --json gives the why-not of each."
            out.extend([(text, DIM)] for text in compare.wrap(say, width))
        return out

    def counts(c: Comparison, width: int, column: int | None) -> list[Line]:
        s = _count(role, c.scoped)
        o = _count("repository", c.open)
        missing = c.open.private
        m = _missing(role, len(missing), sum(i.mark == KEPT_OUT for i in missing))
        first: Line = (
            [*s, (" " * max(column - compare.width_of(s) + compare.GAP, 2), ""), *o]
            if column is not None
            else [*s, ("   ", ""), *o]
        )
        if compare.width_of(first) + 3 + compare.width_of(m) <= width:
            return [[*first, ("   ", ""), *m]]
        return [*([first] if compare.width_of(first) <= width else [s, o]), *_wrapped(m, width)]

    return compare.Words(
        what=f"the brief the {role} agent is handed, beside the whole repository's",
        labels=(role.upper(), OPEN_LABEL),
        reasons=reasons,
        counts=counts,
    )


def _count(name: str, side: Side) -> Line:
    n = len(side.items)
    return [(name, BOLD), (f" {n} item{'s' if n != 1 else ''}, ~{side.tokens:,} tokens", "")]


def _wrapped(line: Line, width: int) -> list[Line]:
    """``line`` in lines of ``width`` columns, broken between words; its first segment keeps its paint
    when it fits on the first line, as a count does."""
    text = "".join(t for t, _ in line)
    lines = compare.wrap(text, width)
    if len(lines) == 1:
        return [line]
    head, sgr = line[0]
    first: Line = (
        [(head, sgr), (lines[0][len(head) :], "")] if lines[0].startswith(head) else [(lines[0], "")]
    )
    return [first, *([(rest, "")] for rest in lines[1:])]


def _missing(role: str, missing: int, kept: int) -> Line:
    """How many of the whole repository's items the role was not handed, and why."""
    head = f"{missing} not in the {role} view"
    if not missing:
        return [(head, GREEN)]
    if kept == missing:
        why = ", kept out by its fence"
    elif kept == 0:
        why = ", outside its region"
    else:
        why = f": {kept} kept out by its fence, {missing - kept} outside its region"
    return [(head, RED + ";" + BOLD), (why, "")]
