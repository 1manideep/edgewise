"""Shares: the owner lets one AI read the notes another wrote (docs/specs/one-memory-many-ais.md section 3).

A share says: reader R may read the notes written by author A, on the nodes R can already see, in store S,
until time T. Notes are private to their author until the owner shares them. A share adds nothing to a
region: a shared note shows only when its node is a member of the reader's own region (``memory.visible``).

On disk, beside the grants:

    shares/<reader>.<author>.toml    the rule, four lines the owner can read; its SHA-256 is in the token
    shares/<reader>.<author>.token   JSON: reader, author, the reader's fingerprint, store id, the rule's
                                     digest and text, the Ratchet token, and when it was issued

The token is issued with the store's broker secret, like a grant, and bound to the reader's key: only the
reader's walker can present it. Its caveats allow one action, ``read_notes`` on ``edgewise-memory://<store>``
with ``author`` and ``share_digest`` fixed, so editing the rule file (another author, another reader, another
store) makes it fail. ``live`` checks each of a reader's shares on every call with a broker that has no
audit sink (a check is not an action), and reads ``revoked.json`` each time, so a revoke takes effect on the
reader's next call with no restart. ``add`` and ``revoke`` are the owner's actions: each appends one SHARE or
UNSHARE line to the audit log.

A share is always a new issue, never an attenuation: it widens what a reader sees, and grants only narrow.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ratchet_core import (
    Broker,
    ProposedToolCall,
    RatchetError,
    Token,
    WorkloadIdentity,
    arg_constraint_caveat,
    build_entry,
    deserialize_token,
    extract_expires_at,
    max_depth_caveat,
    resource_caveat,
    serialize_token,
    tool_name_caveat,
)

from . import memory
from .audit import SharedAuditSink
from .grants import (
    AGENT_NAME,
    FileRevocationStore,
    GrantError,
    Home,
    _write_private,
    grant_status,
    list_grants,
    load_agent,
)
from .region import open_region
from .scope import compile_scope
from .store import Store

KIND = "notes-by-author"
TOOL = "read_notes"
FOLDER = "shares"
SHARE_VERSION = 1
ID_PREFIX = "s-"
RULE_HEADER = (
    "# Written by edgewise share add. The share's token carries this file's SHA-256:\n"
    "# edit it and the share stops.\n"
)

# Why a share does not hold, in the words ``share list`` uses (Ratchet's reason codes).
STATES = {
    "REVOKED": "revoked",
    "EXPIRED": "expired",
    "CAVEAT_NOT_SATISFIED": "broken: its rule file was changed",
    "INVALID_SIGNATURE": "broken: not signed for this store",
    "NOT_BOUND": "broken: the reader's key changed",
    "INTERNAL_ERROR": "broken: the check failed",
}


class ShareError(ValueError):
    """A share cannot be made, found or read. The message says what to do."""


def resource(store_id: str) -> str:
    return f"edgewise-memory://{store_id}"


def rule_text(reader: str, author: str, store_id: str) -> str:
    """The rule file, byte for byte (its digest is in the token)."""
    return (
        RULE_HEADER
        + f'kind   = "{KIND}"\n'
        + f'reader = "{reader}"\n'
        + f'author = "{author}"\n'
        + f'store  = "{store_id}"\n'
    )


def rule_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_rule(text: str) -> tuple[str, str, str]:
    """(reader, author, store) from a rule file. Refuses any other shape."""
    try:
        body = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ShareError(f"not a share rule ({e})") from e
    if set(body) != {"kind", "reader", "author", "store"} or body["kind"] != KIND:
        raise ShareError(f'a share rule has exactly kind = "{KIND}", reader, author and store')
    reader, author, store = body["reader"], body["author"], body["store"]
    if not all(isinstance(v, str) for v in (reader, author, store)):
        raise ShareError("a share rule's reader, author and store are strings")
    return reader, author, store


def _name(name: str, role: str) -> str:
    if not AGENT_NAME.fullmatch(name):
        raise ShareError(f"{name!r} is not a valid agent name ({role}).")
    return name


def folder(home: Home) -> Path:
    return home.root / FOLDER


def rule_path(home: Home, reader: str, author: str) -> Path:
    return folder(home) / f"{_name(reader, 'reader')}.{_name(author, 'author')}.toml"


def token_path(home: Home, reader: str, author: str) -> Path:
    return rule_path(home, reader, author).with_suffix(".token")


@dataclass(frozen=True)
class Share:
    reader: str
    author: str
    fingerprint: str  # the reader's key, which the token is bound to
    store_id: str
    share_digest: str
    rule: str
    token: Token
    issued_at: str

    @property
    def token_id(self) -> str:
        return self.token.token_id

    @property
    def id(self) -> str:
        """The id the owner sees everywhere: ``s-`` and the first 8 hex digits of the token id."""
        return ID_PREFIX + self.token_id[:8]

    @property
    def expires_at(self) -> float:
        value = extract_expires_at(self.token.caveats)
        return float(value) if value is not None else 0.0

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": SHARE_VERSION,
                "id": self.id,
                "reader": self.reader,
                "author": self.author,
                "fingerprint": self.fingerprint,
                "store_id": self.store_id,
                "share_digest": self.share_digest,
                "rule": self.rule,
                "issued_at": self.issued_at,
                "expires_at": datetime.fromtimestamp(self.expires_at, UTC).isoformat(),
                "token_id": self.token_id,
                "token": serialize_token(self.token),
            },
            indent=2,
        )

    @classmethod
    def load(cls, path: str | Path) -> Share:
        try:
            body = json.loads(Path(path).read_text(encoding="utf-8"))
            if body.get("version") != SHARE_VERSION:
                raise ShareError(f"{path} is from another version of Edgewise; add the share again.")
            return cls(
                reader=str(body["reader"]),
                author=str(body["author"]),
                fingerprint=str(body["fingerprint"]),
                store_id=str(body["store_id"]),
                share_digest=str(body["share_digest"]),
                rule=str(body["rule"]),
                token=deserialize_token(str(body["token"])),
                issued_at=str(body["issued_at"]),
            )
        except FileNotFoundError as e:
            raise ShareError(f"No share file at {path}") from e
        except (KeyError, ValueError, TypeError, RatchetError) as e:
            if isinstance(e, ShareError):
                raise
            raise ShareError(f"{path} is not a valid share file") from e


def check_pair(home: Home, reader: str, author: str) -> None:
    """Refuse a pair no share can be made for: a bad name, an AI sharing with itself, an unknown agent."""
    _name(reader, "reader")
    _name(author, "author")
    if reader == author:
        raise ShareError("An AI already reads its own notes; a share is from one AI to another.")
    for name in (reader, author):  # a share names agents that exist, so a typo cannot wait for a future one
        try:
            load_agent(home, name)
        except GrantError as e:
            raise ShareError(str(e)) from e


def reader_regions(home: Home, store: Store, reader: str) -> dict[str, frozenset[str]]:
    """Region id to member ids, for each active grant ``reader`` holds on ``store``: the nodes it can see
    there, read as the walker reads them (the stored region, checked against its digest)."""
    out: dict[str, frozenset[str]] = {}
    for grant in list_grants(home):
        if grant.agent != reader or grant.store_id != store.meta.store_id or grant.region_id in out:
            continue
        if grant_status(home, grant) == "active":
            _, out[grant.region_id] = open_region(store, compile_scope(grant.scope(), store.schema))
    return out


@dataclass(frozen=True)
class Preview:
    """What a share from ``author`` to ``reader`` would show now (spec sections 3.2 and 6.3)."""

    reader: str
    author: str
    store_id: str
    regions: Mapping[str, int]  # the reader's regions on the store, with their member counts
    would_show: tuple[memory.Note, ...]  # the author's notes on nodes the reader can see, newest first
    outside: int  # the author's notes on nodes the reader cannot see: they stay hidden


def preview(home: Home, store: Store, *, reader: str, author: str) -> Preview:
    """The author's notes the reader would read under a share, counted now with the one visibility rule
    (``memory.visible``), and how many more stay hidden on nodes outside the reader's region. ``share add``
    prints it before asking for the yes; ``share list`` counts with it."""
    check_pair(home, reader, author)
    regions = reader_regions(home, store, reader)
    if not regions:
        raise ShareError(
            f"{reader} holds no active grant on {store.path}, so a share would show it nothing. "
            f"Give it one first: edgewise client add {reader} ... --store {store.path}"
        )
    members = frozenset().union(*regions.values())
    store_id = store.meta.store_id
    with memory.MemoryReader(home) as notes:
        written = notes.notes_by(store_id, author)
    shown = tuple(
        n
        for n in written
        if memory.visible(n, reader=reader, store_id=store_id, members=members, authors={author})
    )
    counts = {region_id: len(ids) for region_id, ids in sorted(regions.items())}
    return Preview(reader, author, store_id, counts, shown, len(written) - len(shown))


def issue(
    home: Home, *, reader: str, author: str, store_id: str, ttl_seconds: float, human: str = "owner"
) -> Share:
    """Mint a share (spec section 3.2). Writes nothing: ``add`` saves it and records the owner's yes."""
    check_pair(home, reader, author)
    if ttl_seconds <= 0:
        raise ShareError("The time to live must be positive.")
    identity = load_agent(home, reader)
    text = rule_text(reader, author, store_id)
    digest = rule_digest(text)
    try:
        broker = Broker(secret=home.store_secret(store_id))
    except GrantError as e:
        raise ShareError(f"{e} Give the reader a grant on this store first.") from e
    token = broker.issue(
        human_identity=human,
        primary_identity=identity,  # sender-bound: only the reader's walker can use it
        caveats=[
            tool_name_caveat(f"({TOOL})"),
            resource_caveat(re.escape(resource(store_id))),
            arg_constraint_caveat("author", equals=author),
            arg_constraint_caveat("share_digest", equals=digest),
            max_depth_caveat(0),
        ],
        ttl_seconds=ttl_seconds,
    )
    return Share(
        reader=reader,
        author=author,
        fingerprint=identity.fingerprint,
        store_id=store_id,
        share_digest=digest,
        rule=text,
        token=token,
        issued_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
    )


def _record(home: Home, share: Share, decision: str, reason: str, human: str) -> None:
    """One SHARE or UNSHARE line in the hash-chained audit log, with the owner as the delegation chain."""
    sink = SharedAuditSink(home.audit_path)
    sink.append(
        build_entry(
            prev_hash=sink.last_hash(),
            delegation_chain=(f"human:{human}",),
            tool_name="share",
            args={
                "reader": share.reader,
                "author": share.author,
                "share_id": share.id,
                "share_digest": share.share_digest,
                "expires_at": datetime.fromtimestamp(share.expires_at, UTC).isoformat(),
            },
            resource=resource(share.store_id),
            decision=decision,
            reason_code=reason,
            token_id=share.token_id,
            store_raw_args=True,
        )
    )


def list_shares(home: Home) -> list[Share]:
    """Every share file in the home, live or not, by reader then author. Unreadable files are skipped."""
    out = []
    for path in sorted(folder(home).glob("*.token")) if folder(home).is_dir() else []:
        try:
            out.append(Share.load(path))
        except ShareError:
            continue
    return out


def check(home: Home, share: Share, identity: WorkloadIdentity, *, rule: str | None = None) -> str:
    """Ratchet's verdict on ``share`` presented by ``identity``: ``ALLOW`` or a reason code. The rule is
    read from the rule file unless given. No audit line: a check is not an action."""
    if rule is None:
        try:
            rule = rule_path(home, share.reader, share.author).read_text(encoding="utf-8")
        except (OSError, ShareError):
            return "CAVEAT_NOT_SATISFIED"
    try:
        reader, author, store_id = parse_rule(rule)
        secret = home.store_secret(share.store_id)
    except (ShareError, GrantError):
        return "CAVEAT_NOT_SATISFIED"
    if (reader, author, store_id) != (share.reader, share.author, share.store_id):
        return "CAVEAT_NOT_SATISFIED"
    broker = Broker(secret=secret, revocation_store=FileRevocationStore(home.revoked_path))
    decision = broker.authorize(
        share.token,
        presenting_identity=identity,
        proposed_tool_call=ProposedToolCall(
            tool_name=TOOL,
            args={"author": author, "share_digest": rule_digest(rule)},
            resource=resource(store_id),
        ),
    )
    return "ALLOW" if decision.allowed else decision.reason_code


def live(home: Home, *, reader: str, identity: WorkloadIdentity, store_id: str) -> list[Share]:
    """The shares ``identity`` can use as ``reader`` on ``store_id`` right now, checked one by one (spec
    section 3.2). Read fresh on every call: no cache, so a revoke or an expiry counts on the next call."""
    out = []
    for path in (
        sorted(folder(home).glob(f"{_name(reader, 'reader')}.*.token")) if folder(home).is_dir() else []
    ):
        try:
            share = Share.load(path)
        except ShareError:
            continue
        if (
            share.reader != reader
            or share.store_id != store_id
            or path != token_path(home, reader, share.author)
        ):
            continue
        if check(home, share, identity) == "ALLOW":
            out.append(share)
    return out


def status(home: Home, share: Share) -> str:
    """``active``, ``revoked``, ``expired`` or ``broken: ...``, as the reader's next call would find it."""
    try:
        identity = load_agent(home, share.reader)
    except GrantError:
        return "broken: the reader no longer exists"
    verdict = check(home, share, identity)
    return "active" if verdict == "ALLOW" else STATES.get(verdict, f"broken: {verdict}")


def find(home: Home, share_id: str) -> Share:
    """The share with this id (``s-3f9a2c1b``)."""
    if not re.fullmatch(rf"{ID_PREFIX}[0-9a-f]{{8}}", share_id):
        raise ShareError(f"{share_id!r} is not a share id; they look like s-3f9a2c1b (edgewise share list).")
    found = [s for s in list_shares(home) if s.id == share_id]
    if not found:
        raise ShareError(f"No share {share_id} in this home (edgewise share list).")
    if len(found) > 1:  # two token ids that share their first 8 hex digits: never seen, refused anyway
        raise ShareError(f"Two shares have the id {share_id}; revoke them by their files.")
    return found[0]


def current(home: Home, reader: str, author: str) -> Share | None:
    """The share ``reader`` holds from ``author`` that is still active, if any. A home keeps one share per
    pair, whatever the store: its files are named for the pair (``shares/<reader>.<author>.toml``)."""
    path = token_path(home, reader, author)
    if not path.exists():
        return None
    try:
        found = Share.load(path)
    except ShareError:
        return None
    return found if status(home, found) == "active" else None


def check_new(home: Home, reader: str, author: str) -> None:
    """Refuse a second share for a pair while the first is active: change a share by revoking it."""
    old = current(home, reader, author)
    if old is not None:
        raise ShareError(
            f"{reader} already reads {author}'s notes ({old.id}, until {ends_on(old)}). "
            f"To change it, revoke it first: edgewise share revoke {old.id}"
        )


def add(home: Home, share: Share, *, human: str = "owner") -> Share:
    """Save a share the owner said yes to and record it: the rule file, the token file, one SHARE line.
    Refuses while the same reader already holds an active share from the same author; a revoked or
    expired one is replaced (the audit log keeps its SHARE and UNSHARE lines)."""
    reader, author = share.reader, share.author
    check_new(home, reader, author)
    _write_private(rule_path(home, reader, author), share.rule.encode("utf-8"), overwrite=True)
    _write_private(token_path(home, reader, author), share.to_json().encode("utf-8"), overwrite=True)
    _record(home, share, "SHARE", "OWNER_YES", human)
    return share


def revoke(home: Home, share_id: str, *, human: str = "owner") -> Share:
    """End a share: its token id goes into ``revoked.json``, which every check reads, and one UNSHARE line
    is recorded. The files stay, so ``share list`` still shows it, as revoked."""
    share = find(home, share_id)
    store = FileRevocationStore(home.revoked_path)
    if store.is_any_token_revoked(share.token.chain) or store.is_root_revoked(share.token.root_id):
        raise ShareError(f"{share.id} is already revoked.")
    store.revoke_token(share.token_id)
    _record(home, share, "UNSHARE", "OWNER_REVOKED", human)
    return share


def uses(home: Home, share_ids: Iterable[str]) -> dict[str, tuple[int, float | None]]:
    """For each share id: how many calls showed notes through it, and when the last one was (epoch
    seconds). Read from the ``shares`` field of RESULT receipts. A line that is not a receipt this can
    read (a torn last line, a hashed body) counts for nothing: ``audit verify`` is what reports it."""
    wanted = set(share_ids)
    out: dict[str, tuple[int, float | None]] = dict.fromkeys(wanted, (0, None))
    path = home.audit_path
    if not wanted or not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if '"shares' not in line:
                continue
            try:
                rec: dict[str, Any] = json.loads(line)
                if rec.get("decision") != "RESULT":
                    continue
                used = set(json.loads(rec["args_digest"]).get("shares") or ()) & wanted
                at = float(rec["timestamp"])
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for sid in used:
                out[sid] = (out[sid][0] + 1, at)
    return out


def ends_on(share_or_time: Share | float) -> str:
    """The UTC date a share (or an expiry time) ends on, as the owner reads it: 2026-12-17."""
    at = share_or_time.expires_at if isinstance(share_or_time, Share) else share_or_time
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%d")
