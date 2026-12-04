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


def life_settings(h: Home, settings: Any = None) -> Any:
    """The resolver's settings as the walker reads them: the run's ``settings`` when given, else the home's
    settings file and the environment."""
    from . import lifecycle
    from .settings import load

    s = settings if settings is not None else load(home=h.root)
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
    st: Store, h: Home, scopes: Path, item: str, at: str, only: str | None, settings: Any = None
) -> list[tuple[Any, Any]]:
    """The regions that hold ``item`` as a member, each with its view at ``at``."""
    from . import lifecycle
    from .lifecycle import RegionContext

    ls = life_settings(h, settings)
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


# What the UI shows and writes ------------------------------------------------------------------------------
#
# Plain JSON values, built from the same library calls the commands use. Owner only: none of it is ever
# built for a link's view, and all of it is about items the owner can see in his own store.

MAX_RULES_BYTES = 1_000_000
BADGE_WORDS = ("truth", "verified", "draft", "decision")
MARK_WHATS = (
    "outdated",
    "live",
    "expires",
    "badge",
    "tag",
    "untag",
    "alias",
    "same",
    "pin",
    "unpin",
    "conflict",
    "unconflict",
)
WITHDRAWABLE = (
    "status",
    "expires",
    "replaced_by",
    "badge",
    "tier",
    "decision",
    "tag",
    "alias",
    "pin",
    "same_as",
)


def instant(as_of: str | None) -> str:
    """The moment a read is made at (a date or an instant; none is now), or a refusal in a sentence."""
    from . import lifecycle

    try:
        return lifecycle.as_of_instant(as_of)
    except lifecycle.FactError as e:
        raise OwnerError(f"as_of: {e}.") from None


def fact_json(f: Any) -> dict[str, Any]:
    """One fact as the owner reads it: where it came from, what it says, and whether it counts."""
    return {
        "seq": f.seq,
        "source": f.source,
        "actor": f.actor,
        "origin": f.origin,
        "subject": f.subject,
        "field": f.field,
        "op": f.op,
        "value": f.value,
        "at": f.at,
        "recorded": f.recorded,
        "counts": f.rank > 0,
    }


def view_json(view: Any, item: str) -> dict[str, Any]:
    """What one region's view says about one member."""
    from .lifecycle import LifeView

    if view is LifeView.EMPTY:
        return {"status": "live", "since": "", "successor": None}
    successor = view.succ.get(item)
    return {
        "status": "outdated" if view.is_outdated(item) else "live",
        "since": view.outdated.get(item, ""),
        "successor": successor.to if successor else None,
        "tier": view.tier.get(item),
        "decision": item in view.decision,
        "tags": sorted(view.tags.get(item, ())),
        "aliases": sorted(a for a, ids in view.aliases.items() if item in ids),
        "same_as": view.same_as.get(item),
        "pins": sorted(t for t, i in view.pins.items() if i == item),
        "conflicts": sorted({b if a == item else a for a, b in view.conflicts if item in (a, b)}),
        "life_digest": view.life_digest,
    }


def lifecycle_report(
    st: Store, h: Home, scopes: Path, item: str, as_of: str | None = None, only: str | None = None
) -> dict[str, Any]:
    """Every fact about ``item``, the winner of each field, and what each stored region shows of it
    (``GET /api/lifecycle/<id>``). The item must be in the store; the caller checked."""
    from . import lifecycle

    at = instant(as_of)
    sid = st.meta.store_id
    facts = facts_about(st, h, sid, item, at)
    fields = [
        {
            "field": w.field,
            "value": w.value,
            "winner": fact_json(w.fact) if w.fact is not None else None,
            "facts": [fact_json(f) for f in sorted(w.facts, key=lambda f: (-f.rank, f.seq))],
        }
        for w in lifecycle.explain(facts, at, life_settings(h))
    ]
    seen = []
    for ctx, view in stored_region_views(st, h, scopes, item, at, only):
        agents = sorted({g.agent for g in list_grants(h) if g.store_id == sid and g.region_id == ctx.id})
        seen.append({"region": ctx.id, "agents": agents, **view_json(view, item)})
    return {
        "id": item,
        "as_of": at,
        "facts": [fact_json(f) for f in facts],
        "fields": fields,
        "regions": seen,
    }


def _program_lines(text: str) -> list[dict[str, Any]]:
    from .lifecycle import rules as rules_

    parsed = rules_.parse_partial(text)
    by_number = {ln.number: ln for ln in parsed.program.lines}
    out = []
    for n, raw in enumerate(text.splitlines(), start=1):
        ln = by_number.get(n)
        stmt = ln.statement if ln is not None else None
        out.append(
            {
                "n": n,
                "text": raw,
                "kind": type(stmt).__name__ if stmt is not None else None,
                "matched": None,
                "held": False,
            }
        )
    return out


def rules_report(st: Store, h: Home, as_of: str | None = None) -> dict[str, Any]:
    """The rules file as the UI draws it (``GET /api/rules``): its lines with what each matches over the
    whole store, its problems, and where it stands against the text in force."""
    from . import lifecycle
    from .lifecycle import compile as compile_
    from .lifecycle import rules as rules_

    sid = st.meta.store_id
    at = instant(as_of)
    path = rules_path(h, sid)
    in_force = lifecycle.applied_rules(h, sid)
    applied = None if in_force is None else {"seq": in_force.seq, "digest": in_force.digest}
    if not path.is_file():
        return {
            "path": str(path),
            "exists": False,
            "applied": applied,
            "in_sync": False,
            "lines": [],
            "diagnostics": [],
            "fences": 0,
        }
    rt = read_rules(h, sid, None)
    text = rt.files[HOME_FILE]
    lines = _program_lines(text)
    checked = rules_.check_text(text, check_options(st, h, rt))
    try:
        held = [{"file": f, "line": n, "text": t} for f, n, t in compile_.held_lines(rt.files)]
    except rules_.RulesError:
        held = []  # a text that does not parse holds nothing: its diagnostics say why
    counts: dict[int, int] = {}
    fences = 0
    try:
        done = compile_.owner_pass(st, rt.files, facts=compile_.owner_facts(st, h), as_of=at)
        for run in rules_.run_order(rt.files):
            if run.file == HOME_FILE and run.seq in done.matched:
                counts[run.number] = done.matched[run.seq]
        fences = len(done.fences)
    except rules_.RulesError:
        pass  # a text with errors has no counts; its diagnostics say why
    for row in lines:
        row["matched"] = counts.get(row["n"])
        row["held"] = any(x["file"] == HOME_FILE and x["line"] == row["n"] for x in held)
    return {
        "path": str(path),
        "exists": True,
        "applied": applied,
        "in_sync": in_force is not None and compile_.applied_digest(rt.files) == in_force.digest,
        "lines": lines,
        "diagnostics": [d.to_dict() for d in checked.diagnostics],
        "held": held,
        "fences": fences,
    }


def preview_json(pv: Any) -> dict[str, Any]:
    """What an apply would do, in counts (never item ids or rule text beyond the owner's own lines)."""
    return {
        "digest": pv.digest,
        "added": list(pv.added),
        "removed": list(pv.removed),
        "unchanged": pv.unchanged,
        "widens": pv.widens,
        "needs_refresh": pv.needs_refresh,
        "regions": [{"region": r.region, **r.counts()} for r in pv.regions],
        "agents": [
            {
                "agent": a.agent,
                "before": len(a.before),
                "after": len(a.after),
                "gained": len(a.gained),
                "lost": len(a.lost),
            }
            for a in pv.agents
        ],
        "widening": [
            {"kind": w.kind, "file": w.file, "line": w.line, "message": w.message} for w in pv.widening
        ],
        "idle": [str(i) for i in pv.idle],
        "report": pv.report(),
    }


class Widened(OwnerError):
    """A text that gives an agent more than it had, refused without the owner's explicit step. ``preview``
    is the JSON of what it would do."""

    def __init__(self, message: str, preview: dict[str, Any]) -> None:
        super().__init__(message)
        self.preview = preview


class Invalid(OwnerError):
    """A rules text with errors; ``lines`` are the problems."""

    def __init__(self, message: str, lines: list[str]) -> None:
        super().__init__(message)
        self.lines = lines


def apply_rules(
    store_path: Path,
    h: Home,
    scopes: Path,
    *,
    text: str | None = None,
    widen: bool = False,
    lift: Sequence[str] = (),
    dry_run: bool = False,
    pin_lines: str | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """``rules apply`` for the UI (``POST /api/rules/apply``): the same checks, the same preview, the same
    ``compile.apply``, so the same receipts. ``text`` is the new home file; it is saved over the owner's
    file only after the apply went through."""
    from . import durable, lifecycle
    from .lifecycle import compile as compile_

    at = instant(as_of)
    with Store.open(store_path, read_only=True) as st:
        sid = st.meta.store_id
        file = rules_path(h, sid)
        if text is None:
            rt = read_rules(h, sid, None)
        else:
            if len(text.encode("utf-8")) > MAX_RULES_BYTES:
                raise OwnerError("The rules text is too long.")
            in_force = lifecycle.applied_rules(h, sid)
            files = {n: t for n, t in (in_force.files.items() if in_force else ()) if n.startswith("folder:")}
            files[HOME_FILE] = text
            rt = RulesText(files, in_force, file, sid)
        ids_from_refused(rt)
        found = check_files(st, h, rt, widen=widen, lift=lift)
        if found[0] == "error":
            raise Invalid("The text has errors, so nothing was applied.", found[1:])
        stored = stored_scopes(st, h, scopes)
        pv = compile_.preview(st, h, rt.files, scopes=stored, as_of=at)
    shown = preview_json(pv)
    if pv.widens and not widen:
        raise Widened(
            "This text gives an agent more than it had, so nothing was applied. "
            "Read what it widens, then confirm.",
            shown,
        )
    if dry_run:
        return {"applied": False, "preview": shown}
    with Store.open(store_path, read_only=not pv.fences_changed) as st:
        done = compile_.apply(st, h, rt.files, widen=widen, scopes=stored, as_of=at)
        pinned = pin_ids(st, h, rt, pin_lines, at) if pin_lines else 0
    if text is not None:
        durable.replace(file, text.encode("utf-8"), full=False)
    return {
        "applied": True,
        "entry": done.entry.seq if done.entry is not None else None,
        "preview": shown,
        "fences_written": done.fences_written,
        "regions_narrowed": len(done.preview.narrowed),
        "scopes_written": len(done.written),
        "scopes_removed": len(done.removed),
        "pinned": pinned,
    }


def proposals_report(st: Store, h: Home, scopes: Path) -> dict[str, Any]:
    """Every proposal, oldest first, with the owner's answer, and the chain patterns agents learned
    (``GET /api/proposals``)."""
    from . import lifecycle, pathmem
    from .grants import GrantError

    sid = st.meta.store_id
    rows = [
        {
            "seq": p.entry.seq,
            "state": p.state,
            "agent": p.entry.actor,
            "subject": p.entry.subject,
            "field": p.entry.field,
            "op": p.entry.op,
            "value": p.entry.value,
            "recorded": p.entry.recorded,
            "answered": p.answer.seq if p.answer is not None else None,
        }
        for p in lifecycle.proposals(h, sid)
    ]
    learned: list[dict[str, Any]] = []
    try:
        key = pathmem.derive_key(h.store_secret(sid))
        for scope in stored_scopes(st, h, scopes):
            found = region.load(st, scope.region_id)
            if found is None:
                continue
            for p in pathmem.proposals(h.root, found.id, key=key, members_digest=found.members_digest):
                learned.append(
                    {
                        "region": found.id,
                        "pattern": str(p.pattern),
                        "agents": list(p.agents),
                        "uses": p.uses,
                        "questions": p.questions,
                    }
                )
    except (GrantError, pathmem.PathMemoryError):
        pass  # no secret yet, or nothing remembered: no shortcut to offer
    return {"proposals": rows, "shortcuts": learned}


def memory_report(st: Store, h: Home, agent: str) -> dict[str, Any]:
    """What an agent's path memory holds, in counts only (``GET /api/memory/<agent>``)."""
    from . import pathmem
    from .grants import GrantError

    try:
        key = pathmem.derive_key(h.store_secret(st.meta.store_id))
    except GrantError:
        return {"agent": agent, "regions": []}
    rows = []
    for r in region.all_regions(st):
        path = h.root / pathmem.DIR_NAME / agent / f"{r.id}.json"
        if not path.is_file():
            continue
        status, state = pathmem._read(path, agent, r.id, key)  # counts only: it never rewrites the file
        ok = status == "ok" and state is not None
        rows.append(
            {
                "region": r.id,
                "verified": ok,
                "items": len(state.items) if ok and state else 0,
                "patterns": len(state.patterns) if ok and state else 0,
                "tiles": len(state.tiles) if ok and state else 0,
            }
        )
    return {"agent": agent, "regions": rows}


def marks_from_body(body: Any) -> tuple[list[Any], tuple[str, ...]]:
    """The owner's marks a ``POST /api/marks`` body asks for, as library ``Mark`` rows, and the ids they
    name (which must be in the store). The words are the command line's: ``what`` is outdated, live,
    expires, badge, tag, untag, alias, same, pin, unpin, conflict or unconflict, and ``withdraw`` names a
    field to take back (``edgewise unmark``)."""
    from .lifecycle import Mark

    if not isinstance(body, dict):
        raise OwnerError("The body is one JSON object.")
    item = body.get("item")
    if not isinstance(item, str) or not item:
        raise OwnerError('Name the item to mark: {"item": "Ticket:QRY-12", ...}.')

    def text(key: str) -> str:
        v = body.get(key)
        if v is None:
            return ""
        if not isinstance(v, str):
            raise OwnerError(f"{key} is text.")
        return v

    value, other, on = text("value"), text("replaced_by"), text("on")
    withdraw = body.get("withdraw")
    if withdraw is not None:
        if not isinstance(withdraw, str) or withdraw not in WITHDRAWABLE:
            raise OwnerError(f"withdraw is one of: {', '.join(WITHDRAWABLE)}.")
        if withdraw in ("badge", "tier", "decision"):
            word = value.strip().lower()
            fields = (
                ["decision"]
                if (withdraw == "decision" or word == "decision")
                else ["tier"]
                if (withdraw == "tier" or word in ("truth", "verified", "draft"))
                else ["tier", "decision"]
            )
            return [Mark(item, f, op="clear") for f in fields], (item,)
        return [Mark(item, withdraw, value, op="clear")], (item,)
    what = body.get("what")
    if what not in MARK_WHATS:
        raise OwnerError(f"what is one of: {', '.join(MARK_WHATS)}.")
    if (other or on) and what != "outdated":
        raise OwnerError("replaced_by and on go with outdated only.")
    if (
        what in ("expires", "badge", "tag", "untag", "alias", "same", "pin", "conflict", "unconflict")
        and not value
    ):
        raise OwnerError(f"Say the value for {what}.")
    ids: tuple[str, ...] = (item,)
    if what == "outdated":
        rows = [Mark(item, "status", "outdated", at=on)]
        if other:
            rows.append(Mark(item, "replaced_by", other, at=on))
            ids = (item, other)
    elif what == "live":
        rows = [Mark(item, "status", "live")]
    elif what == "expires":
        rows = [Mark(item, "expires", value)]
    elif what == "badge":
        word = value.strip().lower()
        if word not in BADGE_WORDS:
            raise OwnerError(f"A badge is one of {', '.join(BADGE_WORDS)}, not {value!r}.")
        rows = [Mark(item, "decision", "yes") if word == "decision" else Mark(item, "tier", word)]
    elif what == "tag":
        rows = [Mark(item, "tag", value, op="add")]
    elif what == "untag":
        rows = [Mark(item, "tag", value, op="remove")]
    elif what == "alias":
        rows = [Mark(item, "alias", value, op="add")]
    elif what == "same":
        if value == item:
            raise OwnerError("An item is the same as itself already.")
        rows, ids = [Mark(item, "same_as", value)], (item, value)
    elif what == "pin":
        rows = [Mark(item, "pin", value)]
    elif what == "unpin":
        rows = [Mark(item, "pin", op="clear")]
    elif what == "conflict":
        if value == item:
            raise OwnerError("An item cannot conflict with itself.")
        rows, ids = [Mark(item, "conflict", value, op="add")], (item, value)
    else:  # unconflict
        rows, ids = (
            [Mark(item, "conflict", value, op="remove"), Mark(value, "conflict", item, op="remove")],
            (item, value),
        )
    return rows, ids
