"""What the owner's commands and the UI's write routes share: the checks and the reads that stand in front
of the lifecycle library (spec section 6).

``edgewise rules ...``, ``edgewise lifecycle show`` and ``edgewise.ui_api`` all go through these, so the
command line and the UI refuse the same things in the same words, and write through the same library
functions with the same receipts. A refusal is an ``OwnerError`` whose message is the sentence the owner
reads. Nothing here prints, and nothing here is reachable by an agent.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import region
from .grants import Home, list_agents, list_grants
from .region import RegionError
from .scope import CompiledScope, Scope, ScopeError, compile_scope
from .store import Store

HOME_FILE = "home"


class OwnerError(ValueError):
    """Something the owner asked for that is refused. The message is the sentence he reads."""


def known_scopes(st: Store, home: Home, scopes: Path) -> dict[str, CompiledScope]:
    """Region id to compiled scope, from the scope files in ``scopes`` and the grants in ``home``."""
    texts = [path.read_text(encoding="utf-8") for path in sorted(scopes.glob("*.toml"))]
    texts += [g.scope_toml for g in list_grants(home) if g.store_id == st.meta.store_id]
    known: dict[str, CompiledScope] = {}
    for text in texts:
        try:
            compiled = compile_scope(Scope.from_toml(text), st.schema)
        except ScopeError:
            continue
        known[compiled.region_id] = compiled
    return known


def need_items(st: Store, *ids: str) -> None:
    """Refuse an id the store does not hold. The owner typed it, so naming it back is no disclosure."""
    for item in ids:
        label = st.schema.label_of(item)
        rows = (
            st.run(f"MATCH (n:`{label}`) WHERE n._id = $id RETURN 1 AS one LIMIT 1", {"id": item})
            if label is not None
            else []
        )
        if not rows:
            raise OwnerError(
                f"No item {item!r} in this store. Ids look like Ticket:QRY-12 (the label, a colon, the key)."
            )


@dataclass(frozen=True)
class RulesText:
    """The rules text a command works on: the files (folder files of the text in force, then ``home``), the
    text in force, and where the home file lives."""

    files: dict[str, str]
    in_force: Any
    path: Path
    sid: str


def rules_path(h: Home, sid: str) -> Path:
    return h.root / "rules" / f"{sid}.rules"


def read_rules(h: Home, sid: str, file: Path | None) -> RulesText:
    from . import lifecycle
    from .lifecycle import rules as rules_

    path = file if file is not None else rules_path(h, sid)
    try:
        text = rules_.decode_source(path.read_bytes())
    except FileNotFoundError:
        raise OwnerError(f"There is no rules file yet. Write one at {path}.") from None
    in_force = lifecycle.applied_rules(h, sid)
    files = {n: t for n, t in (in_force.files.items() if in_force else ()) if n.startswith("folder:")}
    files[HOME_FILE] = text
    return RulesText(files, in_force, path, sid)


def check_options(st: Store, h: Home, rt: RulesText, *, widen: bool = False, lift: Sequence[str] = ()) -> Any:
    """What the checker needs beyond the text: the schema, the tags and agents the home has, and the home
    file in force (so it can say what a new text widens)."""
    from . import lifecycle
    from .lifecycle import rules as rules_
    from .lifecycle.log import read as read_log

    tags = {f.value for f in lifecycle.store_facts(st) if f.field == "tag" and f.op == "add"}
    tags |= {f.value for f in read_log(h, rt.sid).owner_facts if f.field == "tag" and f.op == "add"}
    agents = {name for name, _ in list_agents(h)}
    previous = None
    if rt.in_force is not None:
        agents |= {
            a.agent
            for text in rt.in_force.files.values()
            for a in (s for s in rules_.parse_partial(text).program.statements if hasattr(s, "agent"))
        }
        if HOME_FILE in rt.in_force.files:
            previous = rules_.parse_partial(rt.in_force.files[HOME_FILE]).program
    return rules_.CheckOptions(
        schema=st.schema,
        known_tags=tags,
        known_agents=agents,
        previous=previous,
        widen=widen,
        lift=tuple(lift),
    )


def check_files(st: Store, h: Home, rt: RulesText, *, widen: bool, lift: Sequence[str]) -> list[str]:
    """Check every file of the text; the lines to print, and whether any is an error (the first item)."""
    from dataclasses import replace as replace_

    from .lifecycle import rules as rules_

    base = check_options(st, h, rt, widen=widen, lift=lift)
    out: list[str] = []
    errors = False
    for name, text in rt.files.items():
        options = base if name == HOME_FILE else replace_(base, origin="folder", previous=None)
        result = rules_.check_text(text, options)
        errors = errors or not result.ok
        tag = "" if name == HOME_FILE else f"{name}: "
        out += [f"{d.severity}: {tag}{d}" for d in result.diagnostics]
    return ["error" if errors else "ok", *out]


def stored_scopes(st: Store, h: Home, scopes: Path) -> list[Any]:
    """The compiled scope of each stored region we can name, read from the scope files, the rules' own
    compiled scopes and the grants. A region that does not open (its members drifted) is left out: the
    owner is told to run ``region verify``, and nothing here guesses."""
    from .lifecycle import RegionContext
    from .lifecycle import compile as compile_

    known = known_scopes(st, h, scopes)
    compiled = h.root / Path(*compile_.SCOPES_DIR)
    if compiled.is_dir():
        known = {**known_scopes(st, h, compiled), **known}
    stored = {r.id for r in region.all_regions(st)}
    out = []
    for rid, scope in sorted(known.items()):
        if rid not in stored:
            continue
        try:
            RegionContext.open(st, scope)
        except (RegionError, ScopeError):
            continue
        out.append(scope)
    return out


def ids_from_refused(rt: RulesText) -> None:
    """``ids from "file"`` needs the log to snapshot the file when the rules are applied, which it cannot
    record yet; refuse rather than evaluate a line over an empty list."""
    import re as re_

    for text in rt.files.values():
        if any(re_.match(r"[^#\n]*\bids\s+from\b", line) for line in text.splitlines()):
            raise OwnerError(
                '`ids from "file"` is not supported yet: the log cannot record the file. Use `id X` lines.'
            )


def pin_ids(st: Store, h: Home, rt: RulesText, lines: str, as_of: str) -> int:
    """``--pin-ids 7,9``: write the facts home lines 7 and 9 give over the whole store as owner facts, so
    the line reaches regions whose scope hides what it selects (a deliberate, receipted owner step)."""
    import re as re_

    from . import lifecycle
    from .lifecycle import compile as compile_

    try:
        wanted = {int(n) for n in re_.split(r"[,\s]+", lines.strip()) if n}
    except ValueError:
        raise OwnerError("Name lines of the home file by number, like 7,9.") from None
    if not wanted:
        raise OwnerError("Name lines of the home file by number, like 7,9.")
    done = compile_.owner_pass(st, rt.files, facts=compile_.owner_facts(st, h), as_of=as_of)
    marks = []
    for f in done.facts:
        n = int(f.actor.rpartition(":")[2])
        if f.origin == "home" and n in wanted:
            marks.append(lifecycle.Mark(f.subject, f.field, f.value, f.op, f.at))
    for n in sorted(wanted):
        if not any(int(f.actor.rpartition(":")[2]) == n and f.origin == "home" for f in done.facts):
            raise OwnerError(
                f"Line {n} of the home file gives no lifecycle fact: "
                "is it a lifecycle line that matches something?"
            )
    lifecycle.mark_many(h, rt.sid, marks)
    return len(marks)


def life_settings(h: Home) -> Any:
    """The resolver's settings from the home's settings file, as the walker reads them."""
    from . import lifecycle
    from .settings import load

    s = load(home=h.root)
    return lifecycle.LifeSettings(
        note_marks=s.get_str("lifecycle.note_marks"),  # type: ignore[arg-type]
        redirect_max_steps=s.get_int("lifecycle.redirect_max_steps"),
        same_as=s.get_bool("aliases.same_as"),
        pins=s.get_bool("pins.enabled"),
        conflicts=s.get_bool("conflicts.enabled"),
        shortcuts=s.get_bool("shortcuts.enabled"),
    )


def owner_rule_facts(st: Store, h: Home, files: Any, at: str) -> list[Any]:
    from .lifecycle import compile as compile_

    if not files:
        return []
    return list(compile_.owner_pass(st, files, facts=compile_.owner_facts(st, h), as_of=at).facts)


def facts_about(st: Store, h: Home, sid: str, item: str, at: str) -> list[Any]:
    """Every fact about one item, from every source, in source order: the store's, the log's (the owner's
    and the agents' proposals) and what the rules in force say over the whole store."""
    from . import lifecycle
    from .lifecycle.log import read as read_log

    stored = [f for f in lifecycle.store_facts(st, frozenset({item})) if f.subject == item]
    state = read_log(h, sid)
    logged = [f for f in (e.fact() for e in state.entries) if f is not None and f.subject == item]
    in_force = lifecycle.applied_rules(h, sid, state)
    ruled = [
        f for f in owner_rule_facts(st, h, in_force.files if in_force else None, at) if f.subject == item
    ]
    return [*stored, *ruled, *logged]


def stored_region_views(
    st: Store, h: Home, scopes: Path, item: str, at: str, only: str | None
) -> list[tuple[Any, Any]]:
    """The regions that hold ``item`` as a member, each with its view at ``at``."""
    from . import lifecycle
    from .lifecycle import RegionContext

    ls = life_settings(h)
    out = []
    for scope in stored_scopes(st, h, scopes):
        if only is not None and not scope.region_id.startswith(only):
            continue
        ctx = RegionContext.open(st, scope)
        if item in ctx.members:
            out.append((ctx, lifecycle.resolve(st, scope, h, at, settings=ls)))
    return out


def view_line(view: Any, item: str) -> str:
    from .lifecycle import LifeView

    if view is LifeView.EMPTY:
        return "live, no badge"
    parts = []
    if view.is_outdated(item):
        since = view.outdated[item]
        parts.append(f"outdated{f' since {since}' if since else ''}")
        r = view.succ.get(item)
        parts.append(f"replaced by {r.to}" if r else "no successor in this region")
    else:
        parts.append("live")
    if item in view.tier:
        parts.append(f"badge {view.tier[item]}")
    if item in view.decision:
        parts.append("a decision")
    if item in view.tags:
        parts.append(f"tags: {', '.join(sorted(view.tags[item]))}")
    names = sorted(a for a, ids in view.aliases.items() if item in ids)
    if names:
        parts.append(f"also called: {', '.join(names)}")
    if item in view.same_as:
        parts.append(f"the same as {view.same_as[item]}")
    topics = sorted(t for t, i in view.pins.items() if i == item)
    if topics:
        parts.append(f"pinned for: {', '.join(topics)}")
    flagged = sorted({b if a == item else a for a, b in view.conflicts if item in (a, b)})
    if flagged:
        parts.append(f"disagrees with: {', '.join(flagged)}")
    return "; ".join(parts)
