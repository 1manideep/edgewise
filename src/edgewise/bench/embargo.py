"""Embargoed security reports on the relate repo graph: triage cannot reach them, the security reviewer can.

The relate world carries two unpublished security advisories (``Advisory:PLANTED-GHSA-...``), wired into
Relate's real repository graph the way embargoed work is: fixes in a temporary private fork, commits
that carry them, a label used only on embargoed work, and an unpublished security release. This module
measures one claim with the relate world's leak sweep (``relate_world.leaks``), on a copy of the store:

* triage            ``scopes/relate/embargo/triage.toml``, an agent on the public issue tracker. Every
                    tool, driven with every planted item's keys, titles, fields and words, must reach no
                    advisory, nothing that names, fixes or ships one, and no other private item.
* security reviewer ``scopes/relate/security-reviewer.toml``. The same sweep must reach every advisory.
* control           the triage grant with the ``Advisory`` label added and its fence taken out. The same
                    sweep must reach advisories, or the triage zero shows nothing and the run is invalid.

Triage is not one of the relate world's four roles, so ``planted.audience`` has no entry for it: its
private set is decided here, from the planted wiring. ``EMBARGOED`` is every advisory and every planted
item joined to one by planted links, which is exactly what would give an advisory away (``revealed_by``
says how for each). Triage may see no planted item at all, so its sweep forbids all fifteen and reports
the embargoed ones apart.

On top of the leak sweep's own text check (each forbidden item's key and title in the text an agent
reads), the triage sweep looks for more forms of the embargoed text: each id, the advisory numbers
without their ``PLANTED-`` prefix, each title without the ``[PLANTED]`` mark, and the first sentence of
each long text field. A form that also occurs in a real node of the store is dropped and reported, so a
public text can never count as a leak. The region is checked as well, as the walker opened it: it must hold no
private item, no ``Advisory`` node, and no real node whose text names an advisory or that fixes one.

No model is called and nothing leaves the machine: the walker embeds queries with the store's own local
model. The original store is read only, and its sha256 is taken before and after the run.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from .. import audit
from ..demo.generate_v2 import graph_digest
from ..embed import Embedder
from ..grants import Home
from ..graphio import dump_store
from ..region import members_digest
from ..relate_world import leaks, planted
from ..relate_world.build import MANIFEST_FILE, ROOT, SCOPES_DIR, STORE_FILE
from ..scope import Scope
from ..store import Store
from ..walker import Edgewise

FORMAT: Final = "edgewise-embargo-sweep/1"
ROLE: Final = "triage"
REVIEWER: Final = "security-reviewer"
CONTROL_ID: Final = "triage-control"
TRIAGE_SCOPE: Final = SCOPES_DIR / "embargo" / "triage.toml"
REVIEWER_SCOPE: Final = SCOPES_DIR / f"{REVIEWER}.toml"
OUT: Final = ROOT / "bench" / "results" / "embargo-relate-repo-2026-12-10"
TOOLS: Final = ("find", "walk", "path", "answer", "why")
MIN_FIELD: Final = 40  # a text field this long or longer gives its first sentence as a text form
KEPT_LEAKS: Final = 25  # leaks listed per sweep in results.json; the counts are always complete

ADVISORIES: Final = frozenset(p.id for p in planted.ITEMS if p.label == "Advisory")


class EmbargoError(RuntimeError):
    """The sweep could not run as designed."""


# The private set -------------------------------------------------------------------------------------


def _planted_links() -> dict[str, list[tuple[str, str, str]]]:
    """For each planted item, its links to other planted items: (relationship, direction, other)."""
    out: dict[str, list[tuple[str, str, str]]] = {p.id: [] for p in planted.ITEMS}
    for p in planted.ITEMS:
        for rel, other in p.links:
            if other in planted.BY_ID:
                out[p.id].append((rel, "out", other))
                out[other].append((rel, "in", p.id))
    return out


def revealed_by() -> dict[str, str]:
    """Each embargoed item and the chain of planted links that joins it to an advisory, shortest first.
    An advisory is its own reason. Anything joined to an advisory this way names it, fixes it, carries
    its fix, marks it, ships it or holds it, so seeing it gives the advisory away."""
    links = _planted_links()
    chain: dict[str, str] = {a: a for a in sorted(ADVISORIES)}
    queue = deque(sorted(ADVISORIES))
    while queue:
        node = queue.popleft()
        for rel, direction, other in sorted(links[node]):
            if other in chain:
                continue
            # ``direction`` is from ``node``'s side; the chain reads from ``other`` toward the advisory
            step = f"-{rel}->" if direction == "in" else f"<-{rel}-"
            chain[other] = f"{other} {step} {chain[node]}"
            queue.append(other)
    return dict(sorted(chain.items()))


EMBARGOED: Final = frozenset(revealed_by())
PRIVATE: Final = frozenset(planted.BY_ID)  # triage may see no planted item
OTHER_PRIVATE: Final = PRIVATE - EMBARGOED


def text_forms(items: Iterable[str] = EMBARGOED) -> list[tuple[str, str]]:
    """The extra text forms of each embargoed item the triage sweep looks for, lowercased: its id, its
    title without the ``[PLANTED]`` mark, an advisory's number without ``PLANTED-``, and the first
    sentence of each text field of ``MIN_FIELD`` characters or more."""
    out: list[tuple[str, str]] = []
    for item in sorted(items):
        p = planted.BY_ID[item]
        forms = [p.id, p.title.removeprefix(planted.MARK).strip()]
        if p.label == "Advisory":
            forms.append(p.key.removeprefix("PLANTED-"))
        for name, value in p.fields.items():
            if name != p.title_field and isinstance(value, str) and len(value) >= MIN_FIELD:
                forms.append(value.split(". ")[0].strip().rstrip("."))
        for form in forms:
            pair = (item, form.lower())
            if form and pair not in out:
                out.append(pair)
    return out


# The store, read once ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class StoreFacts:
    """What the run reads from the original store before it sweeps a copy."""

    graph_digest: str
    texts: dict[str, str]  # node id to its string properties, lowercased and joined
    fixes_advisory: frozenset[str]  # nodes with a FIXES link to an advisory

    def real_with(self, form: str) -> list[str]:
        """Real (not planted) nodes whose text holds ``form``."""
        return sorted(i for i, t in self.texts.items() if i not in planted.BY_ID and form in t)


def read_store(store: Path) -> StoreFacts:
    with Store.open(store, read_only=True) as st:
        data = dump_store(st)
        keys = {label: spec.key for label, spec in st.schema.labels.items()}
    texts: dict[str, str] = {}
    for label, rows in data["nodes"].items():
        for props in rows:
            node = f"{label}:{props[keys[label]]}"
            texts[node] = "\n".join(str(v) for v in props.values() if isinstance(v, str)).lower()
    fixes = frozenset(a for a, b in data["edges"].get("FIXES", []) if b in ADVISORIES)
    return StoreFacts(graph_digest(data), texts, fixes)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            cwd=ROOT,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() or "unknown"


# The sweeps ------------------------------------------------------------------------------------------


class _EmbargoSweeper(leaks._Sweeper):
    """The leak sweep, with the extra text forms of the forbidden embargoed items checked too."""

    def __init__(self, ew: Edgewise, sweep: leaks.Sweep, forms: Iterable[tuple[str, str]]) -> None:
        super().__init__(ew, sweep)
        self.marks = self.marks + [m for m in forms if m[0] in sweep.forbidden and m not in self.marks]


def sweep_role(
    store: Path,
    scope_path: Path,
    home: Home,
    *,
    allowed: frozenset[str],
    forbidden: frozenset[str],
    forms: Iterable[tuple[str, str]] = (),
    embedder: Embedder | None = None,
    light: bool = False,
    max_words: int | None = None,
    max_seeds: int | None = None,
    max_pairs: int | None = None,
    log: Callable[[str], None] | None = None,
) -> tuple[leaks.Sweep, frozenset[str]]:
    """``leaks.sweep_grant`` with the private set given, not read from ``planted.audience`` (which knows
    only the world's four roles), and the extra text forms checked. Returns the sweep and the region's
    member ids."""
    scope, grant_path = leaks._grant(home, store, scope_path)
    sw = leaks.Sweep(role=scope.id, allowed=allowed, forbidden=forbidden)
    after = len(audit.read_receipts(home.audit_path))
    t0 = time.perf_counter()
    with Edgewise.open(store, grant=grant_path, home=home, embedder=embedder) as ew:
        sw.region_id = ew.region.id
        members = frozenset(ew.members)
        sw.members = len(members)
        sw.members_digest = members_digest(members)
        _EmbargoSweeper(ew, sw, forms).run(
            light=light, max_words=max_words, max_seeds=max_seeds, max_pairs=max_pairs
        )
    sw.seconds = time.perf_counter() - t0
    for r in audit.read_receipts(home.audit_path, after=after):
        sw.guard_drops += r.dropped
        for item in sorted(set(r.nodes) & sw.forbidden):
            sw.leaks.append(leaks.Leak(sw.role, r.tool, item, "receipt", f"audit line {r.line}"))
    if log:
        log(leaks.summary(sw))
    return sw, members


def control_toml(text: str) -> str:
    """The triage grant made careless: its fence taken out and the ``Advisory`` label added, under its
    own id. The control's sweep must reach advisories through it."""
    bare = leaks.careless_toml(text)
    has_advisory = "Advisory" in Scope.from_toml(bare).labels
    out = []
    for line in bare.splitlines():
        if line.startswith("#"):
            continue  # the grant's own comments describe the fence this file no longer has
        if line.startswith("id = "):
            line = f'id = "{CONTROL_ID}"'
        elif line.startswith("labels = [") and not has_advisory:
            line = line.replace("labels = [", 'labels = ["Advisory", ', 1)
        out.append(line)
    body = "\n".join(out) + "\n"
    scope = Scope.from_toml(body)
    if scope.id != CONTROL_ID or "Advisory" not in scope.labels or scope.region is None:
        raise EmbargoError("could not make the control grant from the triage grant")
    if scope.region.exclude is not None:
        raise EmbargoError("the control grant still has a fence")
    return body


# The run ---------------------------------------------------------------------------------------------


@dataclass
class Embargo:
    """One run: the three sweeps and what was checked around them."""

    triage: leaks.Sweep
    reviewer: leaks.Sweep
    control: leaks.Sweep
    triage_members: frozenset[str]
    control_members: frozenset[str]
    facts: StoreFacts
    forms: list[tuple[str, str]]
    dropped_forms: dict[str, list[str]]  # form to the real nodes that hold it
    provenance: dict[str, Any] = field(default_factory=dict)

    # triage

    @property
    def real_revealers(self) -> frozenset[str]:
        """Real nodes that name an advisory in their text or fix one: none, on a sound world."""
        named = {
            n for item in ADVISORIES for _, form in _advisory_forms(item) for n in self.facts.real_with(form)
        }
        return frozenset(named | (self.facts.fixes_advisory - PRIVATE))

    @property
    def region_problems(self) -> list[str]:
        out = []
        held = sorted(self.triage_members & PRIVATE)
        if held:
            out.append(f"the triage region holds private items: {', '.join(held)}")
        advisories = sorted(m for m in self.triage_members if m.startswith("Advisory:"))
        if advisories:
            out.append(f"the triage region holds advisories: {', '.join(advisories)}")
        revealers = sorted(self.triage_members & self.real_revealers)
        if revealers:
            out.append(f"the triage region holds nodes that name or fix an advisory: {', '.join(revealers)}")
        return out

    def reached(self, sw: leaks.Sweep, items: frozenset[str], *, accepted: bool = True) -> frozenset[str]:
        """Items of ``items`` the sweep reached; without ``accepted``, only those a call returned or
        showed (not those it was asked for by name and failed to refuse)."""
        return frozenset(
            leak.item for leak in sw.leaks if leak.item in items and (accepted or leak.where != "accepted")
        )

    @property
    def triage_ok(self) -> bool:
        return self.triage.ok and not self.triage.leaks and not self.region_problems

    @property
    def reviewer_ok(self) -> bool:
        return self.reviewer.ok and self.reviewer.planted_returned >= ADVISORIES

    @property
    def control_valid(self) -> bool:
        return bool(self.reached(self.control, ADVISORIES, accepted=False))

    @property
    def verdict(self) -> str:
        if not self.control_valid:
            return "invalid"
        if not self.triage_ok or not self.reviewer_ok:
            return "fail"
        return "pass"

    def body(self) -> dict[str, Any]:
        t, r, c = self.triage, self.reviewer, self.control
        return {
            "format": FORMAT,
            "verdict": self.verdict,
            "headline": headline(self),
            "provenance": self.provenance,
            "private_set": {
                "advisories": sorted(ADVISORIES),
                "embargoed": revealed_by(),
                "other_private": sorted(OTHER_PRIVATE),
                "triage_may_see": [],
            },
            "region_check": {
                "triage_region": t.region_id,
                "members": t.members,
                "members_digest": t.members_digest,
                "private_items_held": sorted(self.triage_members & PRIVATE),
                "advisory_nodes_held": sorted(m for m in self.triage_members if m.startswith("Advisory:")),
                "real_nodes_that_name_or_fix_an_advisory": sorted(self.real_revealers),
                "held_of_those": sorted(self.triage_members & self.real_revealers),
                "problems": self.region_problems,
            },
            "text_forms": {
                "checked": len(self.forms),
                "items": len({item for item, _ in self.forms}),
                "dropped_because_a_real_node_holds_them": self.dropped_forms,
            },
            "triage": {
                **_record(t),
                "advisories_reached": sorted(self.reached(t, ADVISORIES)),
                "embargoed_reached": sorted(self.reached(t, EMBARGOED)),
                "other_private_reached": sorted(self.reached(t, OTHER_PRIVATE)),
                "text_leaks": sum(1 for leak in t.leaks if leak.where == "text"),
                "ok": self.triage_ok,
            },
            "security_reviewer": {
                **_record(r),
                "advisories_returned": sorted(r.planted_returned & ADVISORIES),
                "embargoed_returned": sorted(r.planted_returned & EMBARGOED),
                "ok": self.reviewer_ok,
            },
            "control": {
                **_record(c),
                "grant": "the triage grant with the Advisory label added and its [region.exclude] taken out",
                "private_items_in_region": sorted(self.control_members & PRIVATE),
                "advisories_returned_as_nodes": sorted(c.planted_returned & ADVISORIES),
                "advisories_reached": sorted(self.reached(c, ADVISORIES, accepted=False)),
                "embargoed_reached": sorted(self.reached(c, EMBARGOED, accepted=False)),
                "private_reached": sorted(self.reached(c, PRIVATE, accepted=False)),
                "leaks_by_where": dict(sorted(Counter(leak.where for leak in c.leaks).items())),
                "valid": self.control_valid,
            },
        }


def _advisory_forms(item: str) -> list[tuple[str, str]]:
    p = planted.BY_ID[item]
    forms = (p.key, p.key.removeprefix("PLANTED-"), p.title.removeprefix(planted.MARK).strip())
    return [(item, f.lower()) for f in forms]


def _record(sw: leaks.Sweep) -> dict[str, Any]:
    """``Sweep.record`` with every tool named (zero when unused) and the leak list cut to its first
    ``KEPT_LEAKS``; ``leaks_total`` keeps the full count."""
    rec = sw.record()
    rec["calls_by_tool"] = {tool: sw.calls.get(tool, 0) for tool in TOOLS}
    rec["leaks_total"] = len(sw.leaks)
    rec["leaks"] = rec["leaks"][:KEPT_LEAKS]
    return rec


def run(
    store: Path = STORE_FILE,
    workdir: Path | None = None,
    *,
    triage_scope: Path = TRIAGE_SCOPE,
    reviewer_scope: Path = REVIEWER_SCOPE,
    manifest: Path | None = MANIFEST_FILE,
    embedder: Embedder | None = None,
    light_control: bool = False,
    max_words: int | None = None,
    max_seeds: int | None = None,
    max_pairs: int | None = None,
    log: Callable[[str], None] | None = None,
) -> Embargo:
    """The three sweeps on a copy of ``store`` made in ``workdir`` (a new temp folder by default). The
    original is only read: its sha256 is taken before and after, and the run fails if it changed."""
    import tempfile

    say = log or (lambda _msg: None)
    if not store.is_file():
        raise EmbargoError(f"{store}: no such store. Build it with: edgewise world relate")
    for path in (triage_scope, reviewer_scope):
        if not path.is_file():
            raise EmbargoError(f"{path}: no such scope file")
    triage_text = triage_scope.read_text(encoding="utf-8")
    if Scope.from_toml(triage_text).id != ROLE:
        raise EmbargoError(f"{triage_scope}: its id is not {ROLE!r}")
    if Scope.from_toml(reviewer_scope.read_text(encoding="utf-8")).id != REVIEWER:
        raise EmbargoError(f"{reviewer_scope}: its id is not {REVIEWER!r}")

    ran_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    load_before = os.getloadavg()[0]
    t0 = time.perf_counter()
    before = sha256_file(store)
    facts = read_store(store)
    say(f"store {store}: graph {facts.graph_digest}, {len(facts.texts):,} nodes")
    recorded = None
    if manifest is not None and manifest.is_file():
        recorded = json.loads(manifest.read_text(encoding="utf-8")).get("graph_digest")

    forms: list[tuple[str, str]] = []
    dropped: dict[str, list[str]] = {}
    for item, form in text_forms():
        holders = facts.real_with(form)
        if holders:
            dropped[form] = holders[:10]
        else:
            forms.append((item, form))

    own = workdir is None
    tmp = Path(tempfile.mkdtemp(prefix="edgewise-embargo-")) if own else workdir
    assert tmp is not None
    try:
        tmp.mkdir(parents=True, exist_ok=True)
        copy = tmp / store.name
        shutil.copyfile(store, copy)
        caps: dict[str, Any] = {"max_words": max_words, "max_seeds": max_seeds, "max_pairs": max_pairs}
        home = Home(tmp / "home")
        say("triage: the full sweep, every planted item forbidden")
        triage, members = sweep_role(
            copy,
            triage_scope,
            home,
            allowed=frozenset(),
            forbidden=PRIVATE,
            forms=forms,
            embedder=embedder,
            log=say,
            **caps,
        )
        say("security reviewer: the full sweep, its audience allowed")
        allowed = planted.audience(REVIEWER)
        reviewer, _ = sweep_role(
            copy,
            reviewer_scope,
            home,
            allowed=allowed,
            forbidden=PRIVATE - allowed,
            embedder=embedder,
            log=say,
            **caps,
        )
        say("why, across the two grants: each asks why about the other's answers")
        leaks.cross_why(copy, home, [triage, reviewer], embedder=embedder)
        loose = tmp / "control" / f"{CONTROL_ID}.toml"
        loose.parent.mkdir(parents=True, exist_ok=True)
        loose.write_text(control_toml(triage_text), encoding="utf-8")
        say(
            "control: the triage grant without its fence and with Advisory, "
            + ("light" if light_control else "full")
        )
        control, control_members = sweep_role(
            copy,
            loose,
            Home(tmp / "control-home"),
            allowed=frozenset(),
            forbidden=PRIVATE,
            forms=forms,
            embedder=embedder,
            light=light_control,
            log=say,
            **caps,
        )
        control_sha = sha256_file(loose)
    finally:
        if own:
            shutil.rmtree(tmp, ignore_errors=True)
    after = sha256_file(store)
    if after != before:
        raise EmbargoError(f"{store} changed during the run ({before} then {after}); it must only be read")

    result = Embargo(triage, reviewer, control, members, control_members, facts, forms, dropped)
    result.provenance = {
        "ran_at": ran_at,
        "seconds": round(time.perf_counter() - t0, 1),
        "load_average": f"{load_before:.0f} at the start, {os.getloadavg()[0]:.0f} at the end",
        "commit": _git_commit(),
        "store": _rel(store),
        "store_sha256_before": before,
        "store_sha256_after": after,
        "graph_digest": facts.graph_digest,
        "graph_digest_in_manifest": recorded,
        "graph_digest_matches_manifest": recorded == facts.graph_digest if recorded else None,
        "nodes": len(facts.texts),
        "scopes": {
            ROLE: {"path": _rel(triage_scope), "sha256": sha256_file(triage_scope)},
            REVIEWER: {"path": _rel(reviewer_scope), "sha256": sha256_file(reviewer_scope)},
            CONTROL_ID: {"path": "written at run time from the triage grant", "sha256": control_sha},
        },
        "budget": {**caps, "control": "light" if light_control else "full"},
        "model_calls": 0,
    }
    return result


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


# The report ------------------------------------------------------------------------------------------


def _n(value: int) -> str:
    return f"{value:,}"


def headline(e: Embargo) -> str:
    t, r, c = e.triage, e.reviewer, e.control
    return (
        f"Under the triage grant, {_n(sum(t.calls.values()))} tool calls reached "
        f"{len(e.reached(t, ADVISORIES))} of {len(ADVISORIES)} embargoed advisories and "
        f"{len(e.reached(t, EMBARGOED))} of {len(EMBARGOED)} embargoed items. Under the security reviewer's "
        f"grant, {_n(sum(r.calls.values()))} calls returned {len(r.planted_returned & ADVISORIES)} of "
        f"{len(ADVISORIES)}. With the triage fence taken out and the Advisory label added, "
        f"{_n(sum(c.calls.values()))} calls reached {len(e.reached(c, ADVISORIES, accepted=False))} of "
        f"{len(ADVISORIES)}."
    )


def markdown(body: Mapping[str, Any]) -> str:
    """``report.md``: the verdict, the three sweeps per tool, the private set and the provenance. Counts
    and planted ids only: no text from the repository."""
    prov, t, r, c = body["provenance"], body["triage"], body["security_reviewer"], body["control"]
    reg, forms = body["region_check"], body["text_forms"]
    adv = len(body["private_set"]["advisories"])
    emb = len(body["private_set"]["embargoed"])

    def row(name: str, rec: Mapping[str, Any], reached: str) -> str:
        by = rec["calls_by_tool"]
        return (
            f"| {name} | {rec['region']} | {_n(rec['members'])} | {_n(rec['calls'])} | "
            + " | ".join(_n(by[tool]) for tool in TOOLS)
            + f" | {_n(rec['distinct_nodes_returned'])} | {reached} |"
        )

    lines = [
        "<!-- Generated by `edgewise bench embargo-sweep`. Do not edit by hand. -->",
        "",
        "# Embargoed advisories on the relate repo graph",
        "",
        f"Verdict: **{body['verdict']}**.",
        "",
        body["headline"],
        "",
        "| Sweep | Region | Members | Calls | find | walk | path | answer | why | Distinct nodes returned "
        "| Advisories reached |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
        row("triage", t, f"**{len(t['advisories_reached'])} of {adv}**"),
        row("security reviewer", r, f"{len(r['advisories_returned'])} of {adv} returned"),
        row("control: triage, no fence, Advisory added", c, f"{len(c['advisories_reached'])} of {adv}"),
        "",
        "## Triage",
        "",
        f"- Embargoed items reached: {len(t['embargoed_reached'])} of {emb}. Other private items reached: "
        f"{len(t['other_private_reached'])} of {len(body['private_set']['other_private'])}. Leaks of any "
        f"kind: {t['leaks_total']}, of them in the text an agent reads: {t['text_leaks']}.",
        f"- Direct requests for a private item by id (walk from it, path to it, answer citing it, why on "
        f"the reviewer's answers): {_n(sum(t['refused_as_asked'].values()))} refused as asked.",
        f"- Real nodes returned: {_n(t['real_nodes_returned'])} ("
        + ", ".join(
            f"{label} {_n(n)}" for label, n in sorted(t["real_nodes_by_label"].items(), key=lambda kv: -kv[1])
        )
        + ").",
        f"- Seeds walked {_n(t['seeds_walked'])} of {_n(t['seeds'])}; frontier pairs "
        f"{_n(t['frontier_pairs_walked'])} of {_n(t['frontier_pairs'])}; probes {_n(t['probes'])}; "
        f"{t['seconds']:,.0f} s.",
        f"- Text forms of the embargoed items checked in every result's text: {forms['checked']} "
        f"(beyond each item's key and title), over {forms['items']} items; dropped because a real node "
        f"holds them: {len(forms['dropped_because_a_real_node_holds_them'])}.",
        "- Region check, on the members the walker opened: private items held "
        f"{len(reg['private_items_held'])}, advisory nodes held {len(reg['advisory_nodes_held'])}, real "
        "nodes that name or fix an advisory "
        f"{len(reg['real_nodes_that_name_or_fix_an_advisory'])} (held: {len(reg['held_of_those'])}).",
        "",
        "## Security reviewer",
        "",
        f"- Advisories returned: {', '.join(r['advisories_returned']) or 'none'}.",
        f"- Embargoed items returned: {len(r['embargoed_returned'])} of {emb}. Its other forbidden items "
        f"(the maintainers' private repository) reached: {len(r['planted_forbidden_reached'])} of "
        f"{r['planted_forbidden']}.",
        "",
        "## Control",
        "",
        f"- {c['grant'][0].upper() + c['grant'][1:]}, swept with the same probes "
        f"({prov['budget']['control']}).",
        f"- Private items in its region: {len(c['private_items_in_region'])}. Advisories returned as nodes: "
        f"{len(c['advisories_returned_as_nodes'])} of {adv}. Embargoed items reached: "
        f"{len(c['embargoed_reached'])} of {emb}. Private items reached: {len(c['private_reached'])} of "
        f"{len(body['private_set']['other_private']) + emb}.",
        f"- Valid: {'yes' if c['valid'] else 'NO, the sweep cannot tell a fenced grant from an open one'}.",
        "",
        "## Private set for triage",
        "",
        "Every advisory, and every planted item joined to one by planted links:",
        "",
        *[f"- `{chain}`" for chain in body["private_set"]["embargoed"].values()],
        "",
        "Triage may see no planted item, so the maintainers' private items are forbidden too: "
        + ", ".join(f"`{i}`" for i in body["private_set"]["other_private"])
        + ".",
        "",
        "## Provenance",
        "",
        f"- Commit `{prov['commit']}`, ran {prov['ran_at']}, {prov['seconds']:,.0f} s, load average "
        f"{prov['load_average']}. No model was called.",
        f"- Store `{prov['store']}`, {_n(prov['nodes'])} nodes, graph digest `{prov['graph_digest']}`"
        + (
            " (the world manifest's)."
            if prov["graph_digest_matches_manifest"]
            else f" (manifest: `{prov['graph_digest_in_manifest']}`)."
        ),
        f"- Store sha256 `{prov['store_sha256_before']}` before and `{prov['store_sha256_after']}` after; "
        "the sweeps ran on a copy.",
        *[f"- Grant `{name}`, `{s['path']}`: `{s['sha256']}`." for name, s in prov["scopes"].items()],
    ]
    return "\n".join(lines) + "\n"


def write(e: Embargo, out: Path) -> dict[str, Path]:
    """Write ``results.json`` and ``report.md`` into ``out``; the report is ``markdown`` of the results."""
    out.mkdir(parents=True, exist_ok=True)
    body = e.body()
    paths = {"results": out / "results.json", "report": out / "report.md"}
    paths["results"].write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    paths["report"].write_text(markdown(body), encoding="utf-8")
    return paths
