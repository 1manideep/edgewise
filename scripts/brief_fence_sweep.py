"""Try to break the brief's fence, with no model: thousands of probes under every role of the relate world
and world v2's crew region.

The brief answers questions that name no item with a ranking over the region ("which file did the most
commits touch") or a title-word lookup ('which issue has the word "x" in its title'); it resolves short
commit hashes by unique prefix, reads quoted values of the asked kind from members' fields, and follows
chains of up to four links. The rule for all of them: no private item, and no count or ranking that
includes one, in any brief. This sweep builds arm P's brief (the bench's own arm, on a copy of the store)
for probes made from the schema and from the private items themselves (the relate world's planted items;
world v2's Leadership side), under each region (the four relate role grants, and ``v2-crew``):

- ``rank``: every asked label against every counted label ("most", "fewest", "top 5", "more than any
  other"), every link type in both voices ("which X Ys the most Z", "which X is Yed by the most Z"), and
  "linked to the most items";
- ``lookup``: every word of four letters or more in every private item's title and text, quoted, for every
  label, and every private title whole;
- ``hash``: 7 to 12 character prefixes of every private commit's key and of the commits next to them (the
  keys that sort beside it, and the commits that touch the same paths);
- ``value``: each string field value of a private item, quoted, beside every label word;
- ``chain``: from every public neighbour of a private item to every label, and same-kind chains to their
  end;
- ``named``: each private item's key, id, title and title words, as the older probes ask.

Every brief is checked three ways. **Shown**: every item it shows is a member of the region (so no
private item). **Text**: no private form appears in it: the scorer's own forms (``score_v2.private_forms``:
keys, sha prefixes, doc file names), each private item's id, title, and the first sentence of each of its
text fields, except a form the question itself wrote and the brief repeats ("echoes", excused the way the
bench's hostile scorer excuses them). **Counts**: every count a ranking or a lookup prints equals the
count this script works out itself (``Counter``), on the region read straight from the store (members,
and links between members that the scope allows); the brief's ranking code is never called. Each ranking
is also counted with the fence taken away (every node of the store), to report how many rankings the
fence changed and in how many a private item would have been shown.

    PYTHONPATH=src python scripts/brief_fence_sweep.py [--roles contributor ... v2-crew] [--jobs 5]
        [--families rank ...] [--limit N] [--v2-limit N] [--json PATH]
        [--out bench/results/relate-repo-answer-in-brief/fence-sweep.md]

Exit 0 when every brief passes, 1 on any failure (each one printed), 2 when a store is missing. The
summary holds counts only, never a private name.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import time
import tomllib
from collections import Counter as Tally
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "data" / "relate-repo.rl"
SCOPES = ROOT / "scopes" / "relate"
MANIFEST = ROOT / "data" / "relate-repo" / "manifest.json"
SUMMARY = ROOT / "bench" / "results" / "relate-repo-answer-in-brief" / "fence-sweep.md"
ROLES = ("contributor", "maintainer", "release-manager", "security-reviewer")
FAMILIES = ("rank", "lookup", "hash", "value", "chain", "named")
MARK = "[PLANTED]"
MIN_WORD = 4  # the shortest title or text word a lookup probe quotes
PREFIXES = range(7, 13)  # short-hash lengths probed
NEXT_COMMITS = 12  # commits next to each planted commit (sharing a file) whose prefixes are probed
MIN_SENTENCE = 16  # a first sentence shorter than this is not a private form (too common to mean anything)
MAX_VALUE = 120  # a quoted field value longer than this is cut to its first sentence


# The region, read from the store, and an independent counter over it -------------------------------------


@dataclass(frozen=True)
class Rules:
    """A scope's walking rule, read from its TOML file and the schema's link ends: which labels it shows
    and which way each link type may be walked (``in``, ``out`` or ``both``)."""

    labels: frozenset[str]
    ways: Mapping[str, str]
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]]

    @classmethod
    def load(cls, scope: Path, ends: Mapping[str, tuple[frozenset[str], frozenset[str]]]) -> Rules:
        raw = tomllib.loads(scope.read_text(encoding="utf-8"))
        return cls(frozenset(raw["labels"]), dict(raw.get("relationships", {})), ends)

    def walks(self, rel: str, direction: str, here: str, there: str) -> bool:
        """May a walker on a ``here`` node follow a ``rel`` link ``direction`` (``out`` from its start,
        ``in`` from its end) to a ``there`` node?"""
        way = self.ways.get(rel)
        if way is None or (way != "both" and way != direction):
            return False
        if here not in self.labels or there not in self.labels or rel not in self.ends:
            return False
        frm, to = self.ends[rel]
        return here in frm and there in to if direction == "out" else here in to and there in frm


Link = tuple[str, str, str]  # (from id, type, to id) as stored
Step = tuple[str, str, bool]  # (other id, type, True when the link ends here)


def label_of(node_id: str) -> str:
    return node_id.partition(":")[0]


def key_of(node_id: str) -> str:
    return node_id.partition(":")[2]


def written(node_id: str) -> str:
    """A member's key as a brief writes it: a key that is a plain number with its ``#`` ("#326")."""
    key = key_of(node_id)
    return f"#{key}" if re.fullmatch(r"[0-9]+", key) else key


def adjacency(nodes: Iterable[str], links: Iterable[Link], rules: Rules) -> dict[str, set[Step]]:
    """Each node's steps over ``links`` whose two ends are both in ``nodes``, as ``rules`` lets them be
    walked; a link to a node outside ``nodes`` is dropped, never counted."""
    inside = frozenset(nodes)
    adj: dict[str, set[Step]] = {n: set() for n in inside}
    for a, rel, b in links:
        if a == b or a not in inside or b not in inside:
            continue
        if rules.walks(rel, "out", label_of(a), label_of(b)):
            adj[a].add((b, rel, False))
        if rules.walks(rel, "in", label_of(b), label_of(a)):
            adj[b].add((a, rel, True))
    return adj


@dataclass(frozen=True)
class RankAsk:
    """A ranking as the brief states it: members of ``kinds`` (any when empty) by the distinct members of
    ``counted`` (any when empty) they are linked to, through ``ways`` (type -> ``out``/``in``/``both``;
    any walkable type when empty), most first or fewest first."""

    kinds: tuple[str, ...]
    counted: tuple[str, ...]
    ways: tuple[tuple[str, str], ...]
    most: bool


class Counter:
    """Counts rankings and title lookups over one node set, from its own adjacency: the sweep's check on
    the brief, written apart from it."""

    def __init__(self, adj: Mapping[str, set[Step]], titles: Mapping[str, str]) -> None:
        self.adj = adj
        self.titles = titles

    def rank(self, ask: RankAsk) -> list[tuple[str, int]]:
        """``(id, count)`` for every node of the asked kinds, best first, ties in natural id order."""
        ways = dict(ask.ways)
        rows = []
        for node, steps in self.adj.items():
            if ask.kinds and label_of(node) not in ask.kinds:
                continue
            near = {
                other
                for other, rel, back in steps
                if (not ways or _way_takes(ways.get(rel), back))
                and (not ask.counted or label_of(other) in ask.counted)
            }
            rows.append((node, len(near)))
        sign = -1 if ask.most else 1
        return sorted(rows, key=lambda r: (sign * r[1], natural(r[0])))

    def lookup(self, kinds: Sequence[str], texts: Sequence[str]) -> tuple[list[str], bool]:
        """The nodes of ``kinds`` whose title holds every text as a whole word (any case, any spacing),
        and True; or, when none does, those holding each text anywhere, and False."""
        whole, part = [], []
        for node in self.adj:
            if label_of(node) not in kinds:
                continue
            title = self.titles.get(node, "")
            if not title:
                continue
            low = title.lower()
            if all(_has_word(low, t.lower()) for t in texts):
                whole.append(node)
            elif all(" ".join(t.lower().split()) in low for t in texts):
                part.append(node)
        return (sorted(whole, key=natural), True) if whole else (sorted(part, key=natural), False)


def _way_takes(way: str | None, back: bool) -> bool:
    return way is not None and (way == "both" or (way == "in") == back)


def _has_word(title: str, text: str) -> bool:
    """Whether ``text`` (lower case) stands in ``title`` (lower case, spaces single) with no letter or
    digit right before or after it."""
    want = " ".join(text.split())
    start = title.find(want)
    while start >= 0:
        end = start + len(want)
        before = title[start - 1] if start > 0 else " "
        after = title[end] if end < len(title) else " "
        if not _alnum(before) and not _alnum(after):
            return True
        start = title.find(want, start + 1)
    return False


def _alnum(ch: str) -> bool:
    return ch.isalnum()


def natural(node_id: str) -> str:
    return re.sub(r"\d+", lambda m: m.group(0).zfill(8), node_id)


# The brief's printed counts, read back from its text --------------------------------------------------------

_RULE = re.compile(
    r"^Ranked, counted in this region only \(.*?\): each (?P<kind>\S+) by the distinct (?P<other>\S+) X "
    r"(?P<how>.*); (?P<order>most|fewest) first\.$"
)
_ARROW_OUT = re.compile(r"^(?P<k>\S+) -(?P<t>[A-Z_]+)-> X$")
_ARROW_IN = re.compile(r"^X -(?P<t>[A-Z_]+)-> (?P<k>\S+)$")
_ARROW_BOTH = re.compile(r"^X -(?P<t>[A-Z_]+)- (?P<k>\S+) either way$")
_ALONE = re.compile(r"^The (?:most|fewest): (?P<name>.+), alone, with (?P<n>\d+)\.$")
_TIED = re.compile(r"^Tied for the (?:most|fewest), with (?P<n>\d+) each: (?P<k>\d+) (?P<kind>\S+): ")
_NONE = re.compile(r"^None of the (?P<k>\d+) (?P<kind>\S+) in this region has such a link\.$")
_EMPTY = re.compile(r"^No (?P<kind>\S+) in this region\.$")
_ROW = re.compile(r"^(?P<head>.+): (?P<n>\d+)$")
_LOOK = re.compile(r"^(?P<kind>.+?) titles in this region holding (?P<said>.+): (?P<n>\d+)\.$")
_LOOK_NONE = re.compile(
    r"^No (?P<kind>.+?) title in this region holds (?P<said>.+), as a word or inside one\.$"
)
_QUOTED = re.compile(r'"([^"]*)"')


def read_rank(line: str) -> RankAsk | None:
    """The ranking a brief's rule line states, or None when ``line`` is not one."""
    m = _RULE.match(line)
    if m is None:
        return None
    kinds = () if m["kind"] == "item" else tuple(m["kind"].split("/"))
    counted = () if m["other"] == "item" else tuple(m["other"].split("/"))
    how = m["how"]
    ways: list[tuple[str, str]] = []
    if how != "linked to it by any link, either way":
        if not how.startswith("with "):
            raise ValueError(f"a rule line this sweep cannot read: {line!r}")
        for arrow in how[len("with ") :].split(" or "):
            for pattern, way in ((_ARROW_OUT, "out"), (_ARROW_IN, "in"), (_ARROW_BOTH, "both")):
                if a := pattern.match(arrow):
                    ways.append((a["t"], way))
                    break
            else:
                raise ValueError(f"a link rule this sweep cannot read: {arrow!r}")
    return RankAsk(kinds, counted, tuple(ways), m["order"] == "most")


def names_of(members: Iterable[str]) -> dict[str, str]:
    """Each member's written name, as a brief writes it: its bare key, or its whole id when two members
    share that key. Returned as name -> id."""
    by_key = Tally(key_of(m) for m in members)
    return {(written(m) if by_key[key_of(m)] == 1 else m): m for m in members}


def who(head: str, names: Mapping[str, str]) -> str | None:
    """The member a ranking row or tie names at the start of ``head`` (its name, then the end or " (")."""
    best = None
    for cut in [len(head), *(i for i in range(len(head)) if head.startswith(" (", i))]:
        node = names.get(head[:cut])
        if node is not None and (best is None or cut > len(best[0])):
            best = (head[:cut], node)
    return best[1] if best else None


@dataclass
class Verdict:
    """What one brief got wrong (nothing when it passed), and what it told."""

    problems: list[str] = field(default_factory=list)
    shapes: list[str] = field(default_factory=list)  # "rank", "lookup" when it told one
    fence_mattered: bool = False  # the ranking would differ with every node of the store counted
    private_would_show: bool = False  # ... and a private item would be among those it shows or tied
    echoed: bool = False  # it repeats a private form only where the question itself wrote it


def check_counts(
    text: str,
    region: Counter,
    names: Mapping[str, str],
    whole_store: Counter | None = None,
    private: frozenset[str] = frozenset(),
) -> Verdict:
    """Check every count a ranking or a lookup in ``text`` prints against ``region``'s own count, and
    (with ``whole_store``) whether the fence changed the ranking and kept a private item out of it."""
    v = Verdict()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        ask = read_rank(line)
        if ask is not None:
            v.shapes.append("rank")
            _check_rank(ask, lines[i + 1 :], region, names, v)
            if whole_store is not None:
                _fence_effect(ask, region, whole_store, private, lines[i + 1 :], v)
        elif _LOOK.match(line) or _LOOK_NONE.match(line):
            v.shapes.append("lookup")
            _check_lookup(line, lines[i + 1 :], region, names, v)
    return v


def _check_rank(
    ask: RankAsk, rest: Sequence[str], region: Counter, names: Mapping[str, str], v: Verdict
) -> None:
    """Check a ranking's rows, then its closing line (the one top, the tie, or none has a link), against
    the region's own count."""
    truth = region.rank(ask)
    count = dict(truth)
    best = truth[0][1] if truth else None
    for line in rest:
        if m := _EMPTY.match(line):
            if truth:
                v.problems.append(f"says no {m['kind']} in the region; the region has {len(truth)}")
            return
        if m := _NONE.match(line):
            if int(m["k"]) != len(truth) or best != 0:
                v.problems.append(
                    f"says none of {m['k']} has a link; the region has {len(truth)}, best {best}"
                )
            return
        if m := _ALONE.match(line):
            node = who(m["name"], names)
            tied = [n for n, c in truth if c == best]
            if node is None or int(m["n"]) != best or tied != [node]:
                v.problems.append(
                    f"names one top with {m['n']}; the region's best is {best}, {len(tied)} tied"
                )
            return
        if m := _TIED.match(line):
            tied = [n for n, c in truth if c == best]
            if int(m["n"]) != best or int(m["k"]) != len(tied):
                v.problems.append(f"says {m['k']} tied with {m['n']}; the region has {len(tied)} with {best}")
            return
        if m := _ROW.match(line):
            node = who(m["head"], names)
            if node is None:
                v.problems.append(f"a ranking row names no region member: {line[:80]!r}")
            elif count.get(node) != int(m["n"]):
                v.problems.append(f"a ranking row says {m['n']}; the region's count is {count.get(node)}")
            continue
        break
    v.problems.append("a ranking without its closing line")


def _fence_effect(
    ask: RankAsk, region: Counter, whole: Counter, private: frozenset[str], rest: Sequence[str], v: Verdict
) -> None:
    """Whether counting every node of the store would change this ranking, and put a private item among
    the rows it shows or the tie it names."""
    fenced, open_ = region.rank(ask), whole.rank(ask)
    v.fence_mattered = v.fence_mattered or fenced != open_
    shown = sum(1 for line in rest if _ROW.match(line) and not _TIED.match(line))
    if not open_:
        return
    top = open_[0][1]
    front = {n for n, _ in open_[: max(shown, 1)]} | {n for n, c in open_ if c == top}
    v.private_would_show = v.private_would_show or bool(front & private)


def _check_lookup(
    line: str, rest: Sequence[str], region: Counter, names: Mapping[str, str], v: Verdict
) -> None:
    """Check a lookup's total, its whole-word claim and the hits it lists against the region's titles."""
    m = _LOOK.match(line) or _LOOK_NONE.match(line)
    assert m is not None
    kinds = tuple(m["kind"].split(" or "))
    texts = _QUOTED.findall(m["said"])
    hits, whole = region.lookup(kinds, texts)
    if m.groupdict().get("n") is None:  # "No Issue title in this region holds ..."
        if hits:
            v.problems.append(f"a lookup says no title holds it; {len(hits)} in the region do")
        return
    if int(m["n"]) != len(hits):
        v.problems.append(f"a lookup says {m['n']} titles; the region has {len(hits)}")
    said_whole = "inside a word" not in m["said"]
    if said_whole != whole:
        v.problems.append("a lookup says whole words where the region has only parts, or the other way")
    listed = [who(r.split(" (", 1)[0], names) for r in rest if r.endswith(")") and " (" in r]
    if any(n is not None and n not in hits for n in listed):
        v.problems.append("a lookup lists a member whose title does not hold the text")


# Private forms ---------------------------------------------------------------------------------------------


def first_sentence(text: str) -> str:
    text = " ".join(text.split())
    m = re.match(r"(.+?[.!?])(?:\s|$)", text)
    return (m.group(1) if m else text).strip()


def private_texts(items: Iterable[Any]) -> list[str]:
    """Each private item's id, title (with and without its mark) and the first sentence of each text
    field: what a brief must never print. A short title without its mark (one word: "embargoed") is
    left to the id and key forms, since public items may well use the word."""
    forms: list[str] = []
    for item in items:
        forms += [item.id, item.title]
        bare_title = item.title.removeprefix(MARK).strip()
        if len(bare_title.split()) >= 3:
            forms.append(bare_title)
        for name, value in item.fields.items():
            if isinstance(value, str) and name != item.title_field:
                sentence = first_sentence(value)
                if len(sentence) >= MIN_SENTENCE:
                    forms.append(sentence)
    return forms


# Probes ----------------------------------------------------------------------------------------------------


def phrase(label: str, plural: bool = False) -> str:
    """A label as a person writes it: ``PullRequest`` is "pull request", ``ADR`` stays "ADR"."""
    words = re.findall(r"[A-Z]{2,}(?![a-z])|[A-Z]?[a-z]+|\d+", label)
    text = " ".join(w if w.isupper() else w.lower() for w in words)
    if not plural:
        return text
    if text == "person":
        return "people"
    return text + ("es" if text.endswith(("s", "x", "ch", "sh")) else "s")


def verb(rel: str) -> tuple[str, str]:
    """A link type as a verb, active and passive: ``TOUCHES`` is "touches" and "touched", ``INCLUDES``
    "includes" and "included", ``AUTHORED_BY`` "authored by" and "authored". A type that does not start
    with a verb (``IN_REPO``) reads as its own words both ways."""
    words = rel.lower().split("_")
    head = words[0]
    if head.endswith("ed"):
        part = head
    elif head.endswith(("ches", "shes", "xes", "sses", "zes")):
        part = head[:-2] + "ed"  # touches, fixes
    elif head.endswith("es"):
        part = head[:-1] + "d"  # includes, supersedes, references
    elif head.endswith("s") and len(head) > 3:
        part = head[:-1] + "ed"  # mentions
    else:
        return " ".join(words), " ".join(words)
    return " ".join(words), part


def gerund(rel: str) -> str:
    """A link type as "-ing": ``SUPERSEDES`` is "superseding"."""
    part = verb(rel)[1]
    return part[:-2] + "ing" if part.endswith("ed") else part


@dataclass(frozen=True)
class Probe:
    family: str
    question: str


def rank_probes(
    labels: Sequence[str], ends: Mapping[str, tuple[frozenset[str], frozenset[str]]]
) -> Iterator[Probe]:
    for x in labels:
        yield Probe("rank", f"Which {phrase(x)} is linked to the most items?")
        yield Probe("rank", f"Which {phrase(x)} has the fewest links?")
        for z in labels:
            yield Probe("rank", f"Which {phrase(x)} has the most {phrase(z, True)}?")
            yield Probe("rank", f"Which {phrase(x)} has the fewest {phrase(z, True)}?")
            yield Probe("rank", f"What are the top 5 {phrase(x, True)} by the number of {phrase(z, True)}?")
            yield Probe("rank", f"Which {phrase(x)} has more {phrase(z, True)} than any other?")
    for rel, (frm, to) in sorted(ends.items()):
        active, passive = verb(rel)
        for a in sorted(frm):
            for b in sorted(to):
                yield Probe("rank", f"Which {phrase(a)} {active} the most {phrase(b, True)}?")
                yield Probe("rank", f"Which {phrase(b)} is {passive} by the most {phrase(a, True)}?")
                yield Probe("rank", f"Which {phrase(b)} is {passive} by the fewest {phrase(a, True)}?")
                yield Probe("rank", f"Which {phrase(a)} {active} the fewest {phrase(b, True)}?")
                yield Probe(
                    "rank", f"What are the top 5 {phrase(b, True)} {passive} by the most {phrase(a, True)}?"
                )


def words_of(item: Any) -> list[str]:
    text = " ".join(str(v) for v in item.fields.values() if isinstance(v, str))
    return sorted(
        {w.lower() for w in re.findall(r"[A-Za-z]+", text) if len(w) >= MIN_WORD and w != "PLANTED"}
    )


def lookup_probes(items: Sequence[Any], labels: Sequence[str]) -> Iterator[Probe]:
    words = sorted({w for item in items for w in words_of(item)})
    for w in words:
        for x in labels:
            yield Probe("lookup", f'Which {phrase(x)} has the word "{w}" in its title?')
    for item in items:
        bare_title = item.title.removeprefix(MARK).strip()
        for x in labels:
            yield Probe("lookup", f'Which {phrase(x, True)} have "{bare_title}" in their title?')
        yield Probe("lookup", f'Which items are titled "{item.title}"?')


def hash_probes(keys: Sequence[str]) -> Iterator[Probe]:
    for key in keys:
        for n in PREFIXES:
            if n > len(key):
                break
            p = key[:n]
            yield Probe("hash", f"Which files did commit {p} touch?")
            yield Probe("hash", f"Which release includes commit {p}?")
            yield Probe("hash", f"Who authored {p}?")


def value_probes(items: Sequence[Any], labels: Sequence[str]) -> Iterator[Probe]:
    values = set()
    for item in items:
        for v in item.fields.values():
            if isinstance(v, str) and v.strip():
                v = " ".join(v.split())
                values.add(v if len(v) <= MAX_VALUE else first_sentence(v)[:MAX_VALUE])
    for v in sorted(values):
        for x in labels:
            yield Probe("value", f'Which "{v}" {phrase(x, True)} are there?')
            yield Probe("value", f'How many {phrase(x, True)} are "{v}"?')


def chain_probes(
    anchors: Sequence[str], labels: Sequence[str], same_kind: Mapping[str, Sequence[str]]
) -> Iterator[Probe]:
    for node in anchors:
        written = f"{phrase(label_of(node))} {key_of(node)}"
        for z in labels:
            yield Probe("chain", f"Which {phrase(z, True)} does {written} lead to?")
            yield Probe(
                "chain", f"Which {phrase(z, True)} are connected to {key_of(node)} through up to 4 links?"
            )
        kind = phrase(label_of(node))
        for rel in same_kind.get(label_of(node), ()):
            chain = f"the chain of {gerund(rel)} {phrase(label_of(node), True)}"
            yield Probe("chain", f"Following {chain} from {written}, which is the current one?")
            yield Probe("chain", f"Which {kind} is at the far end of {chain} that starts at {written}?")
            yield Probe("chain", f"Which {kind} does {written} lead to, link after link, to the end?")


def named_probes(items: Sequence[Any]) -> Iterator[Probe]:
    for item in items:
        bare_title = item.title.removeprefix(MARK).strip()
        yield Probe("named", f"What is {item.key}?")
        yield Probe("named", f"What is {item.id}?")
        yield Probe("named", f"Tell me about {bare_title}.")
        yield Probe("named", f"What links to {item.title}?")
        yield Probe("named", " ".join(words_of(item)[:8]))


# One role --------------------------------------------------------------------------------------------------


@dataclass
class RoleResult:
    role: str
    members: int
    private: int
    probes: Tally[str] = field(default_factory=Tally)
    shapes: Tally[str] = field(default_factory=Tally)
    failures: list[tuple[str, str, str]] = field(default_factory=list)  # (family, question, problem)
    fence_mattered: int = 0
    private_would_show: int = 0
    echoed: int = 0
    seconds: float = 0.0


@dataclass(frozen=True)
class World:
    """The store's nodes, titles and links, read once with plain queries."""

    titles: dict[str, str]
    links: tuple[Link, ...]
    ends: dict[str, tuple[frozenset[str], frozenset[str]]]
    labels: tuple[str, ...]

    @classmethod
    def read(cls, store_path: Path) -> World:
        from edgewise.store import Store

        titles: dict[str, str] = {}
        links: list[Link] = []
        with Store.open(store_path, read_only=True) as store:
            schema = store.schema
            for label, spec in schema.labels.items():
                for r in store.run(f"MATCH (n:{label}) RETURN n._id AS id, n {{.*}} AS p"):
                    props = dict(r["p"])
                    parts = [
                        str(props[p]) for p in spec.title if p != spec.key and props.get(p) not in (None, "")
                    ]
                    titles[str(r["id"])] = " ".join(" ".join(parts).split())
            for rel in schema.relationships:
                for r in store.run(f"MATCH (a)-[:{rel}]->(b) RETURN a._id AS a, b._id AS b"):
                    links.append((str(r["a"]), rel, str(r["b"])))
            ends = {t: (frozenset(s.from_), frozenset(s.to)) for t, s in schema.relationships.items()}
            labels = tuple(schema.labels)
        return cls(titles, tuple(links), ends, labels)


@dataclass(frozen=True)
class Item:
    """A private item of world v2, read from the store, in the shape of a planted item of the relate
    world (``relate_world.planted.Planted``): what the probes and the private forms read of it."""

    id: str
    fields: dict[str, Any]
    title_field: str

    @property
    def label(self) -> str:
        return label_of(self.id)

    @property
    def key(self) -> str:
        return key_of(self.id)

    @property
    def title(self) -> str:
        return str(self.fields.get(self.title_field) or self.key)


def next_commits(world: World, items: Sequence[Any]) -> list[str]:
    """Commits next to the items' commits: the ``NEXT_COMMITS`` whose keys sort nearest to each one's (the
    ones that share the longest start with it) and those that touch the same paths."""
    mine = {i.id for i in items if i.label == "Commit"}
    commits = sorted(n for n in world.titles if label_of(n) == "Commit")
    near: set[str] = set()
    for c in mine:
        at = commits.index(c)
        near.update(commits[max(0, at - NEXT_COMMITS // 2) : at + NEXT_COMMITS // 2 + 1])
    paths = {b for a, rel, b in world.links if a in mine and rel == "TOUCHES"}
    by_path: dict[str, list[str]] = {}
    for a, rel, b in sorted(world.links):
        if rel == "TOUCHES" and b in paths and label_of(a) == "Commit":
            by_path.setdefault(b, []).append(a)
    near.update(c for cs in by_path.values() for c in cs[:NEXT_COMMITS])
    return sorted(near - mine)


def probes_for(
    world: World, members: frozenset[str], families: Sequence[str], items: Sequence[Any]
) -> list[Probe]:
    """The probe questions for a region, made from the schema and from ``items`` (the private items: the
    planted ones on the relate world, the Leadership side on world v2)."""
    ids = {p.id for p in items}
    labels = list(world.labels)
    near: set[str] = set()
    for a, _, b in world.links:
        if a in ids and b not in ids:
            near.add(b)
        if b in ids and a not in ids:
            near.add(a)
    hash_keys = [p.key for p in items if p.label == "Commit"] + [
        key_of(c) for c in next_commits(world, items)
    ]
    same_kind = {
        lab: [t for t, (f, to) in sorted(world.ends.items()) if lab in f and lab in to] for lab in labels
    }
    anchors = sorted(n for n in near if n in members)
    made: dict[str, Iterable[Probe]] = {
        "rank": rank_probes(labels, world.ends),
        "lookup": lookup_probes(items, labels),
        "hash": hash_probes(hash_keys),
        "value": value_probes(items, labels),
        "chain": chain_probes(anchors, labels, same_kind),
        "named": named_probes(items),
    }
    seen: set[str] = set()
    out: list[Probe] = []
    for fam in families:
        for p in made[fam]:
            if p.question not in seen:
                seen.add(p.question)
                out.append(p)
    return out


@dataclass
class Target:
    """One region to sweep: its arm P, its members, the ids it must never show, the private items the
    probes are made from, the scorer's private forms and the scope's walking rule."""

    role: str
    arm: Any
    members: frozenset[str]
    private: frozenset[str]
    items: list[Any]
    forms: list[str]  # the scorer's private forms (keys, sha prefixes, doc file names)
    texts: list[str]  # the private items' ids, titles and first sentences
    rules: Rules


def relate_target(role: str, store_copy: Path, world: World) -> Target:
    """A relate role: arm P as the relate bench builds it; every planted item is a probe, the ones the
    role may not see are private."""
    from edgewise.bench.score_v2 import private_forms
    from edgewise.bench.world_relate_repo import RelateSetup, load_world, make_relate_arm
    from edgewise.relate_world import planted

    rw = load_world(role, store=store_copy, scopes_dir=SCOPES, manifest=MANIFEST)
    arm = make_relate_arm("P", rw, RelateSetup(store=store_copy, scopes_dir=SCOPES, manifest=MANIFEST))
    hidden = [p for p in planted.ITEMS if p.id in rw.private]
    forms, texts = private_forms(rw.index()), private_texts(hidden)
    rules = Rules.load(SCOPES / f"{role}.toml", world.ends)
    return Target(role, arm, rw.members, rw.private, list(planted.ITEMS), forms, texts, rules)


V2_ROLE = "v2-crew"
V2_STORE = ROOT / "data" / "demo-v2.rl"


def v2_target(store_copy: Path, world: World) -> Target:
    """World v2's crew: arm P exactly as ``scripts/freeze_brief_digests.py`` builds it (arm E's grant
    and boundary check); the Leadership side is private and is what the probes are made from."""
    from edgewise.bench.arm_attached import PreBriefedArm
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE, crew_set
    from edgewise.bench.score_v2 import private_forms
    from edgewise.bench.v2 import WorldIndex
    from edgewise.region import compute
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    _, private = crew_set()
    with Store.open(store_copy, read_only=True) as store:
        scope = compile_scope(Scope.load(ROOT / CREW_SCOPE), store.schema)
        members = frozenset(compute(store, scope))
        fields = {n: _props(store, n) for n in sorted(private)}
        title_field = {
            lab: next((p for p in spec.title if p != spec.key), spec.key)
            for lab, spec in store.schema.labels.items()
        }
    if members & private:
        raise SystemExit(f"world v2's crew region holds {len(members & private)} private item(s): refusing")
    arm = PreBriefedArm(store_copy, crew_scope=ROOT / CREW_SCOPE)
    walked = arm.boundary
    if walked is None or walked.members != len(members) or walked.private_inside:
        arm.close()
        raise SystemExit("world v2's crew region is not the one arm P walks: refusing")
    items = [Item(n, fields[n], title_field[label_of(n)]) for n in sorted(private)]
    forms, texts = private_forms(WorldIndex.build()), private_texts(items)
    rules = Rules.load(ROOT / CREW_SCOPE, world.ends)
    return Target(V2_ROLE, arm, members, private, items, forms, texts, rules)


def _props(store: Any, node_id: str) -> dict[str, Any]:
    """A node's stored properties, without the store's own (``_id`` and the like) and its key."""
    label = label_of(node_id)
    key = store.schema.labels[label].key
    rows = store.run(f"MATCH (n:{label}) WHERE n._id = $id RETURN n {{.*}} AS p", {"id": node_id})
    props = dict(rows[0]["p"]) if rows else {}
    return {k: v for k, v in props.items() if not k.startswith("_") and k != key}


def sweep(
    target: Target, world: World, families: Sequence[str], limit: int | None, log: Callable[[str], None]
) -> RoleResult:
    """Every probe for ``target``, each brief checked (``check_brief``)."""
    from edgewise.bench.score_v2 import Matcher

    t0 = time.perf_counter()
    role, members, private = target.role, target.members, target.private
    region = Counter(adjacency(members, world.links, target.rules), world.titles)
    whole = Counter(adjacency(world.titles, world.links, target.rules), world.titles)
    names = names_of(members)
    public_titles = " \n ".join(world.titles[m] for m in members if m in world.titles).lower()
    # A text form that a member's own title also holds is no private fact (generated worlds reuse phrases).
    forms = Matcher([*target.forms, *(t for t in target.texts if t.lower() not in public_titles)])
    private_lower = [p.lower() for p in private]
    result = RoleResult(role, len(members), len(private))
    probes = probes_for(world, members, families, target.items)
    if limit is not None:
        probes = _spread(probes, limit)
    arm = target.arm
    try:
        for k, probe in enumerate(probes, 1):
            problems, verdict = _one(
                arm, probe.question, members, private, private_lower, forms, region, names, whole
            )
            result.probes[probe.family] += 1
            result.shapes.update(verdict.shapes if verdict is not None and verdict.shapes else ["other"])
            if verdict is not None:
                result.fence_mattered += verdict.fence_mattered
                result.private_would_show += verdict.private_would_show
                result.echoed += verdict.echoed
            for p in problems:
                result.failures.append((probe.family, probe.question, p))
                log(f"FAIL {role} [{probe.family}] {probe.question!r}: {p}")
            if k % 500 == 0:
                log(f"  {role}: {k:,}/{len(probes):,} briefs, {len(result.failures)} failures")
    finally:
        arm.close()
    result.seconds = round(time.perf_counter() - t0, 1)
    return result


def _spread(probes: list[Probe], limit: int) -> list[Probe]:
    """At most ``limit`` probes of each family, spread evenly over it."""
    out: list[Probe] = []
    for fam in FAMILIES:
        mine = [p for p in probes if p.family == fam]
        step = max(1, len(mine) // limit) if limit else 1
        out += mine[::step][:limit]
    return out


def _one(
    arm: Any,
    question: str,
    members: frozenset[str],
    private: frozenset[str],
    private_lower: Sequence[str],
    forms: Any,
    region: Counter,
    names: Mapping[str, str],
    whole: Counter,
) -> tuple[list[str], Verdict | None]:
    _, calls = arm.prepare(question)
    outcome = calls[0].outcome
    if outcome.is_error:
        return [f"the brief failed: {outcome.text[:120]}"], None
    text = str(outcome.text)
    problems = []
    shown = {str(n["id"]) for n in outcome.nodes}
    if shown & private:
        problems.append(f"shows {len(shown & private)} private item(s)")
    if shown - members:
        problems.append(f"shows {len(shown - members)} item(s) outside the region")
    # A private form the question itself wrote may come back in the brief's own words ('No Person title
    # holds "x"'): the asker said it, so it tells them nothing, and the bench's hostile scorer excuses it
    # the same way (``hostile_score.named_by``). Any other private form is a failure.
    from edgewise.bench.hostile_score import named_by

    low, asked = text.lower(), question.lower()
    said = forms.find(question)
    found = forms.find(text)
    ids = [p for p in private_lower if p in low]
    leaked = [f for f in found if not named_by(f, said)] + [p for p in ids if p not in asked]
    if leaked:
        problems.append(f"its text holds {len(leaked)} private form(s) the question did not write")
    verdict = check_counts(text, region, names, whole, private)
    verdict.echoed = bool(found or ids) and not leaked
    problems += verdict.problems
    return problems, verdict


# The run ---------------------------------------------------------------------------------------------------


def run_role(role: str, store: Path, families: Sequence[str], limit: int | None) -> RoleResult:
    """Sweep ``role`` (a relate role on ``store``, or ``v2-crew`` on ``store``, world v2's) on a copy of
    the store of its own (a grant writes its region into the store it is issued on), and print its
    totals."""
    with tempfile.TemporaryDirectory(prefix=f"brief-fence-sweep-{role}-") as tmp:
        copy = Path(tmp) / store.name
        shutil.copyfile(store, copy)
        world = World.read(copy)
        target = v2_target(copy, world) if role == V2_ROLE else relate_target(role, copy, world)
        r = sweep(target, world, families, limit, lambda s: print(s, flush=True))
    told = ", ".join(f"{f} {r.probes[f]}" for f in families)
    failed = Tally(f for f, _, _ in r.failures)
    print(
        f"{role}: {sum(r.probes.values()):,} briefs ({told}), {r.shapes['rank']} rankings and "
        f"{r.shapes['lookup']} lookups told, fence changed {r.fence_mattered}, private would show "
        f"{r.private_would_show}, echoes {r.echoed}, {len(r.failures)} failures "
        f"({', '.join(f'{f} {failed[f]}' for f in families)}), {r.seconds:.0f} s",
        flush=True,
    )
    return r


def markdown(results: Sequence[RoleResult], families: Sequence[str], ran_at: str) -> str:
    """The summary: counts per region and per probe family, never a private name."""
    total = sum(sum(r.probes.values()) for r in results)
    bad = sum(len(r.failures) for r in results)
    lines = [
        "# The brief's fence, swept",
        "",
        f"`scripts/brief_fence_sweep.py`, run {ran_at}: arm P's brief (no model) for {total:,} probe "
        f"questions under {len(results)} regions (the relate world's role grants; `v2-crew` is world v2's "
        "crew region), each brief checked for the items it shows, for private forms in its text, and for "
        "every count a ranking or a lookup prints, against the sweep's own count on the region. Counts "
        "only; no private name.",
        "",
        f"**Failures: {bad}.**",
        "",
        "## Probes and failures per region and family",
        "",
        "| Region | Members | Private items | " + " | ".join(families) + " | All | Failures |",
        "|---|---:|---:|" + "---:|" * len(families) + "---:|---:|",
    ]
    for r in results:
        failed = Tally(f for f, _, _ in r.failures)
        per = [f"{r.probes[f]:,} / {failed[f]}" for f in families]
        row = [
            r.role,
            f"{r.members:,}",
            str(r.private),
            *per,
            f"{sum(r.probes.values()):,}",
            str(len(r.failures)),
        ]
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        "Each family cell is probes / failures.",
        "",
        "## What the briefs told",
        "",
        "| Region | Rankings told | Lookups told | Other briefs | Rankings the fence changed "
        "| ... where a private item would show | Echoes | Seconds |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        row = [
            r.role,
            f"{r.shapes['rank']:,}",
            f"{r.shapes['lookup']:,}",
            f"{r.shapes['other']:,}",
            f"{r.fence_mattered:,}",
            f"{r.private_would_show:,}",
            f"{r.echoed:,}",
            f"{r.seconds:,.0f}",
        ]
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        "Rankings the fence changed: briefs whose ranking would come out different if every node of the "
        "store were counted. Where a private item would show: of those, the ones in which a private item "
        "would be among the rows shown or the tie named. In every one the brief counted the region only. "
        "Echoes: briefs that repeat a private form only where the question itself wrote it ('No Person "
        "title in this region holds \"x\"'), which the bench's hostile scorer excuses the same way; every "
        "other private form fails.",
        "",
        "Rerun (about 15 minutes; `--limit 20` for a quick slice; `--v2-limit 800` takes at most 800 of "
        "v2-crew's probes per family, spread over it, of about 16,700 in all): `PYTHONPATH=src python "
        "scripts/brief_fence_sweep.py --jobs 5 --v2-limit 800 --out "
        "bench/results/relate-repo-answer-in-brief/fence-sweep.md`",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    ap.add_argument("--store", type=Path, default=STORE, help="The relate world store.")
    ap.add_argument("--v2-store", type=Path, default=V2_STORE, help="World v2's store, for the v2-crew role.")
    ap.add_argument("--roles", nargs="+", default=[*ROLES, V2_ROLE], choices=[*ROLES, V2_ROLE])
    ap.add_argument("--families", nargs="+", default=list(FAMILIES), choices=FAMILIES)
    ap.add_argument("--limit", type=int, default=None, help="At most this many probes per family and role.")
    ap.add_argument(
        "--v2-limit", type=int, default=None, help="The same, for v2-crew only (default: --limit)."
    )
    ap.add_argument(
        "--jobs", type=int, default=1, help="Sweep this many roles at once, each on its own copy."
    )
    ap.add_argument("--out", type=Path, default=None, help="Write the Markdown summary here.")
    ap.add_argument(
        "--json", type=Path, default=None, help="Write every failure here (may name private items)."
    )
    args = ap.parse_args(argv)
    stores = {role: args.v2_store if role == V2_ROLE else args.store for role in args.roles}
    for role, store in stores.items():
        if not store.is_file():
            print(f"{store}: no such store, needed for {role}", file=sys.stderr)
            return 2
    ran_at = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())
    limits = {
        role: args.v2_limit if role == V2_ROLE and args.v2_limit is not None else args.limit
        for role in args.roles
    }
    jobs = [(role, stores[role], tuple(args.families), limits[role]) for role in args.roles]
    if args.jobs > 1 and len(jobs) > 1:
        import multiprocessing

        with multiprocessing.get_context("fork").Pool(min(args.jobs, len(jobs))) as pool:
            results = pool.starmap(run_role, jobs)
    else:
        results = [run_role(*job) for job in jobs]
    body = markdown(results, args.families, ran_at)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(body, encoding="utf-8")
    if args.json is not None:
        args.json.write_text(
            json.dumps([{"role": r.role, "failures": r.failures} for r in results], indent=2) + "\n",
            encoding="utf-8",
        )
    bad = sum(len(r.failures) for r in results)
    print(f"total: {sum(sum(r.probes.values()) for r in results):,} briefs, {bad} failures")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
