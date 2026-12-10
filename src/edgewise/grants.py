"""Grants: Ratchet tokens that bind one agent identity to one scope on one store, with an expiry.

Local state lives in an Edgewise home (``$EDGEWISE_HOME``, default ``./.edgewise``, git-ignored):

    agents/<name>.json        an agent's Ed25519 identity (private key; mode 600)
    secrets/<store_id>        32 random bytes per store, the broker's signing secret (mode 600)
    answers/<answer_id>.json  answers agents recorded, with the path each rests on (mode 600)
    links.json                hashes of HTTP link secrets and the grant each one opens
    grants/<agent>.<scope>.<store>.token
                              a grant: the serialized token plus the exact scope text it was issued for
    revoked.json              revoked token ids and roots, read on every check
    audit.jsonl               the hash-chained audit log (Ratchet's decisions and Edgewise's receipts)

The store secret also keys the question hash in every receipt and the digests that stand in for an
agent's own words in what Ratchet hashes, each under a key of its own (agent_text.py).

A grant pins its scope three times over. The token carries ``scope`` (the id), ``scope_digest`` (a hash
of the scope's content) and ``region`` (the id of the stored region its rule gives, see region.py) as
argument constraints, and the gate adds all three to every call from the grant itself, never from the
agent. Editing the scope text in a grant file, or presenting a token with a different scope or region,
fails authorization.

A grant can be narrowed (``narrow_grant``, used by ``edgewise ratchet``). The narrower scope is pinned
by a Ratchet attenuation: one more argument constraint, ``narrowing_<n>``, equal to the narrower scope's
digest. The grant file keeps the scopes it was narrowed from, so the gate can still satisfy the root's
constraints, and each one is checked to narrow the one before. The token it replaces is superseded:
refused when presented itself, while the narrower token that descends from it keeps working.

Every field of a grant file is a claim until it is checked against the signed token. ``verify_grant`` makes
the gate's own checks before anything reads a field: the token's signature under this home's key for the
store, its binding to the key of the agent the file names, the scopes it was narrowed through against
the narrowings the token pins, and the file's store, scopes, digests and region against the token's
caveats, in the call the gate itself builds (``Grant.call_args``). Every path that takes a grant file
(export, ``serve``, a link, a link's view, the demo's grants, ``grant list`` and the grants the UI shows)
runs it first.

A read grant's tool caveat names the five read tools. A write grant's also names ``remember``, the one
tool that writes (a note in the shared memory, see memory.py), and a grant issued with ``--propose`` names
``propose`` (an agent's suggestion that a mark be made, inert until the owner accepts it). Which tools a
grant has is read from its signed token, never from a field of the grant file, and narrowing can drop
``remember`` or ``propose`` but nothing can add them: Ratchet ANDs a new tool caveat with the old one, so a
read grant stays a read grant.

A grant can also carry a budget (budgets.py): calls per tool in a sliding window, UTC hours, and a model
pool's calls and characters. The token pins it like the scope, as one more argument constraint,
``budget``, equal to its digest, and the gate adds the digest to every call from the grant. A file whose
budget was edited, added or taken away does not verify. Narrowing keeps the budget. A grant without one
has no such constraint and no such field, so its token and file are what they always were.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from ratchet_core import (
    ACTION_CAVEAT_KINDS,
    Broker,
    CaveatKind,
    Decision,
    Ed25519WorkloadIdentity,
    ProposedToolCall,
    RatchetError,
    RatchetNotNarrowing,
    RevocationStore,
    Token,
    WorkloadIdentity,
    arg_constraint_caveat,
    attenuate,
    build_entry,
    deserialize_token,
    evaluate_caveat,
    expires_at_caveat,
    extract_bound_to,
    extract_expires_at,
    max_depth_caveat,
    resource_caveat,
    serialize_token,
    tool_name_caveat,
    verify_signature,
)

from . import audit, durable, provenance
from .agent_text import QUESTION_LABEL, TEXT_LABEL, derive, question_hash, text_digest
from .audit import SharedAuditSink
from .budgets import Budget
from .scope import CompiledScope, Scope, narrowing_problem

TOOLS = ("find", "walk", "path", "answer", "why")
BRIEF_TOOL = "brief"
WRITE_TOOL = "remember"
WRITE_TOOLS = (*TOOLS, WRITE_TOOL)
PROPOSE_TOOL = "propose"
# Every tool a grant can name, in protocol order. ``brief`` and ``propose`` are opt-in: today's read grant
# keeps its caveat.
KNOWN_TOOLS = (*TOOLS, BRIEF_TOOL, WRITE_TOOL, PROPOSE_TOOL)
AGENT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
STORE_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
GRANT_VERSION = 2
NARROWING = "narrowing_"
BUDGET = "budget"  # the argument constraint that pins a grant's budget, and its field in a grant file

log = logging.getLogger("edgewise.grants")


class GrantError(ValueError):
    """A grant, identity or secret is missing, malformed or cannot be issued."""


# Home --------------------------------------------------------------------------------------------------


class Home:
    def __init__(self, root: str | Path | None = None) -> None:
        env = os.environ.get("EDGEWISE_HOME")
        self.root = Path(root) if root is not None else Path(env) if env else Path.cwd() / ".edgewise"

    @property
    def audit_path(self) -> Path:
        return self.root / "audit.jsonl"

    @property
    def revoked_path(self) -> Path:
        return self.root / "revoked.json"

    def agent_path(self, name: str) -> Path:
        return self.root / "agents" / f"{_agent_name(name)}.json"

    def grant_path(self, agent: str, scope_id: str, store_id: str) -> Path:
        """Where the agent's grant for this scope on this store lives. The store is part of the name, so
        one agent can hold the same scope on two stores, and re-issuing on one never revokes the other."""
        if not isinstance(store_id, str) or not STORE_ID.fullmatch(store_id):
            raise GrantError(f"store id {store_id!r} is not valid")
        return self.root / "grants" / f"{_agent_name(agent)}.{scope_id}.{store_id}.token"

    def secret_path(self, store_id: str) -> Path:
        if not isinstance(store_id, str) or not STORE_ID.fullmatch(store_id):
            raise GrantError(f"store id {store_id!r} is not valid")
        return self.root / "secrets" / store_id

    def store_secret(self, store_id: str, *, create: bool = False) -> bytes:
        path = self.secret_path(store_id)
        if path.exists():
            data = path.read_bytes()
            if len(data) != 32:
                raise GrantError(f"{path} is not a 32-byte secret")
            return data
        if not create:
            raise GrantError("No grant has been issued for this store yet (no store secret).")
        # Under the audit log's lock, so no append signs the head between the secret appearing and the
        # head being signed for it (audit.admit).
        with audit.log_lock(self.audit_path):
            if path.exists():
                return self.store_secret(store_id)
            before = self.keys(audit.HEAD_LABEL)
            data = secrets.token_bytes(32)
            # Atomically: the secret appears whole or not at all, since a reader checks ``exists`` above
            # without this lock (an exclusive create, then a write, showed it empty for a moment). The
            # lock and the second ``exists`` keep the first writer's secret: nothing replaces one.
            durable.replace(path, data, mode=0o600)
            audit.admit(self.audit_path, before, self.keys(audit.HEAD_LABEL))
        return data

    def store_ids(self) -> list[str]:
        """The stores this home holds a secret for."""
        folder = self.root / "secrets"
        if not folder.is_dir():
            return []
        return sorted(p.name for p in folder.iterdir() if STORE_ID.fullmatch(p.name) and p.is_file())

    def keys(self, label: bytes) -> dict[str, bytes]:
        """One key per store secret in this home, each derived for the use ``label`` names."""
        return {sid: derive(self.store_secret(sid), label) for sid in self.store_ids()}


def _agent_name(name: str) -> str:
    if not isinstance(name, str) or not AGENT_NAME.fullmatch(name):
        raise GrantError(f"agent name {name!r} is not valid: use lowercase letters, digits and hyphens")
    return name


def _write_private(path: Path, data: bytes, *, overwrite: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if overwrite else os.O_EXCL)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError as e:
        raise GrantError(f"{path} already exists") from e
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


# Identities ----------------------------------------------------------------------------------------------


def new_agent(home: Home, name: str) -> Ed25519WorkloadIdentity:
    key = Ed25519PrivateKey.generate()
    identity = Ed25519WorkloadIdentity(_agent_name(name), key)
    raw = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    body = {
        "agent_id": name,
        "fingerprint": identity.fingerprint,
        "private_key": base64.b64encode(raw).decode(),
    }
    _write_private(home.agent_path(name), json.dumps(body, indent=2).encode())
    return identity


def load_agent(home: Home, name: str) -> Ed25519WorkloadIdentity:
    path = home.agent_path(name)
    if not path.exists():
        raise GrantError(f"No agent named {name!r}. Add it with: edgewise agent add {name}")
    body = json.loads(path.read_text())
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(body["private_key"]))
    identity = Ed25519WorkloadIdentity(name, key)
    if identity.fingerprint != body.get("fingerprint"):
        raise GrantError(f"{path}: the stored fingerprint does not match the key")
    return identity


def list_agents(home: Home) -> list[tuple[str, str]]:
    folder = home.root / "agents"
    out = []
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        body = json.loads(path.read_text())
        out.append((str(body["agent_id"]), str(body["fingerprint"])))
    return out


# Revocation ----------------------------------------------------------------------------------------------


class FileRevocationStore(RevocationStore):
    """Revocations kept in a JSON file and read on every check, so revoking from the CLI takes effect
    in a server that is already running.

    Revocations only ever grow. A revoke adds to the set under an exclusive lock, so two revokes at
    once both stick, and writes the whole file durably (a fresh temporary file, flushed, renamed over
    the old one, the folder flushed), so a reader never sees half a file and a power loss never brings
    a revoked grant back.

    A superseded token was replaced by a narrower one made from it. It is refused when presented
    itself, but unlike a revoked token it does not take down the tokens that descend from it. The file
    names superseded tokens only when there are some, so a file without any reads as it always did."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def _load(self) -> tuple[set[str], set[str], set[str]]:
        try:
            raw = self._path.read_text()
        except FileNotFoundError:
            return set(), set(), set()
        body = json.loads(raw or "{}")
        return set(body.get("roots", [])), set(body.get("tokens", [])), set(body.get("superseded", []))

    def _add(
        self, *, roots: Iterable[str] = (), tokens: Iterable[str] = (), superseded: Iterable[str] = ()
    ) -> None:
        with durable.locked(self._path):
            held = self._load()
            new = (held[0] | set(roots), held[1] | set(tokens), held[2] | set(superseded))
            if new == held:
                return  # revoked already
            body: dict[str, list[str]] = {"roots": sorted(new[0]), "tokens": sorted(new[1])}
            if new[2]:
                body["superseded"] = sorted(new[2])
            durable.replace(self._path, json.dumps(body, indent=2).encode("utf-8"))

    def revoke_root(self, root_id: str) -> None:
        self._add(roots=[root_id])

    def revoke_token(self, token_id: str) -> None:
        self._add(tokens=[token_id])

    def supersede(self, token_id: str) -> None:
        self._add(superseded=[token_id])

    def is_root_revoked(self, root_id: str) -> bool:
        return root_id in self._load()[0]

    def is_any_token_revoked(self, chain: Iterable[str]) -> bool:
        _, revoked, superseded = self._load()
        ids = list(chain)  # root to self
        return any(token_id in revoked for token_id in ids) or bool(ids and ids[-1] in superseded)


# Grants ------------------------------------------------------------------------------------------------


def scope_digest(scope: Scope) -> str:
    canon = json.dumps(scope.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


@dataclass(frozen=True)
class Binding:
    """A scope a grant was issued or narrowed for: its id, digest, region and exact text."""

    scope_id: str
    scope_digest: str
    region_id: str
    scope_toml: str

    def scope(self) -> Scope:
        scope = Scope.from_toml(self.scope_toml)
        if scope.id != self.scope_id or scope_digest(scope) != self.scope_digest:
            raise GrantError("The scope in this grant file was changed after the grant was issued.")
        if scope.region_id != self.region_id:
            raise GrantError("The region in this grant file does not match its scope.")
        return scope

    def to_dict(self) -> dict[str, str]:
        return {
            "scope_id": self.scope_id,
            "scope_digest": self.scope_digest,
            "region": self.region_id,
            "scope": self.scope_toml,
        }

    @classmethod
    def from_dict(cls, body: Mapping[str, Any]) -> Binding:
        return cls(str(body["scope_id"]), str(body["scope_digest"]), str(body["region"]), str(body["scope"]))


@dataclass(frozen=True)
class Grant:
    agent: str
    fingerprint: str
    store_id: str
    scope_id: str
    scope_digest: str
    region_id: str
    scope_toml: str
    token: Token
    issued_at: str
    # The scopes this grant was narrowed from, the issued one first. Empty for a grant never narrowed.
    narrowed_from: tuple[Binding, ...] = ()
    # What the grant may spend beyond its scope's limits (budgets.py), pinned by its digest. None for most.
    budget: Budget | None = None

    @property
    def token_id(self) -> str:
        return self.token.token_id

    @property
    def binding(self) -> Binding:
        return Binding(self.scope_id, self.scope_digest, self.region_id, self.scope_toml)

    @property
    def bindings(self) -> tuple[Binding, ...]:
        """Every scope of this grant, the issued one first and the one in force last."""
        return (*self.narrowed_from, self.binding)

    def call_args(self) -> dict[str, str]:
        """What the gate adds to every call: the issued scope, digest and region, which the root token
        requires, and the digest of each narrower scope, which each narrowing requires."""
        chain = self.bindings
        root = chain[0]
        args = {"scope": root.scope_id, "scope_digest": root.scope_digest, "region": root.region_id}
        for n, step in enumerate(chain[1:], start=1):
            args[f"{NARROWING}{n}"] = step.scope_digest
        if self.budget is not None:
            args[BUDGET] = self.budget.digest
        return args

    def check_narrowings(self) -> None:
        """Each scope narrows the one before it, and the token pins exactly these narrowings."""
        chain = self.bindings
        scopes = [b.scope() for b in chain]
        for n in range(1, len(scopes)):
            problem = narrowing_problem(scopes[n - 1], scopes[n])
            if problem is not None:
                raise GrantError(f"This grant file is not a narrowing of the grant it came from: {problem}.")
        wanted = {f"{NARROWING}{n}": chain[n].scope_digest for n in range(1, len(chain))}
        if _pins(self.token) != wanted:
            raise GrantError("The narrowings in this grant file do not match its token.")

    @property
    def expires_at(self) -> float:
        value = extract_expires_at(self.token.caveats)
        return float(value) if value is not None else 0.0

    @property
    def tools(self) -> tuple[str, ...]:
        """The Edgewise tools the signed token allows, in protocol order: those every tool caveat on it
        matches, as Ratchet checks them (the caveats AND together)."""
        patterns = [c.params.get("pattern") for c in self.token.caveats if c.kind is CaveatKind.TOOL_NAME]
        return tuple(
            tool
            for tool in KNOWN_TOOLS
            if all(isinstance(p, str) and re.fullmatch(p, tool) for p in patterns)
        )

    @property
    def can_write(self) -> bool:
        """Whether this grant may call ``remember``."""
        return WRITE_TOOL in self.tools

    @property
    def can_propose(self) -> bool:
        """Whether this grant may call ``propose``."""
        return PROPOSE_TOOL in self.tools

    def scope(self) -> Scope:
        """The scope in force: the issued one, or the narrowest. Refuses a scope text that no longer
        matches the token."""
        scope = Scope.from_toml(self.scope_toml)
        if scope.id != self.scope_id or scope_digest(scope) != self.scope_digest:
            raise GrantError("The scope in this grant file was changed after the grant was issued.")
        return scope

    def to_json(self) -> str:
        narrowed = {"narrowed_from": [b.to_dict() for b in self.narrowed_from]} if self.narrowed_from else {}
        budget = {BUDGET: json.loads(self.budget.canonical())} if self.budget is not None else {}
        return json.dumps(
            {
                "version": GRANT_VERSION,
                "agent": self.agent,
                "fingerprint": self.fingerprint,
                "store_id": self.store_id,
                "scope_id": self.scope_id,
                "scope_digest": self.scope_digest,
                "region": self.region_id,
                "issued_at": self.issued_at,
                "expires_at": datetime.fromtimestamp(self.expires_at, UTC).isoformat(),
                "token_id": self.token_id,
                "scope": self.scope_toml,
                "token": serialize_token(self.token),
                **narrowed,
                **budget,
            },
            indent=2,
        )

    def save(self, path: Path, *, overwrite: bool = True) -> Path:
        _write_private(path, self.to_json().encode(), overwrite=overwrite)
        return path

    @classmethod
    def load(cls, path: str | Path) -> Grant:
        try:
            body = json.loads(Path(path).read_text())
            if not isinstance(body, dict):
                raise GrantError(f"{path} is not a valid grant file: it is not a grant object")
            if body.get("version") == 1:
                # Version 1 named the eight v1 tools and had no region; its token cannot be narrowed
                # into a v2 grant, so the owner issues a new one.
                raise GrantError(f"{path} is a grant for the v1 tools; issue a new one.")
            if body.get("version") != GRANT_VERSION:
                raise GrantError(f"{path} is from another version of Edgewise; issue a new grant.")
            grant = cls(
                agent=str(body["agent"]),
                fingerprint=str(body["fingerprint"]),
                store_id=str(body["store_id"]),
                scope_id=str(body["scope_id"]),
                scope_digest=str(body["scope_digest"]),
                region_id=str(body["region"]),
                scope_toml=str(body["scope"]),
                token=deserialize_token(str(body["token"])),
                issued_at=str(body["issued_at"]),
                narrowed_from=tuple(Binding.from_dict(b) for b in body.get("narrowed_from", [])),
                budget=Budget.model_validate(body[BUDGET]) if BUDGET in body else None,
            )
            if grant.narrowed_from or _pins(grant.token):
                grant.check_narrowings()
            return grant
        except FileNotFoundError as e:
            raise GrantError(f"No grant file at {path}") from e
        except (KeyError, ValueError, TypeError, RatchetError) as e:
            if isinstance(e, GrantError):
                raise
            raise GrantError(f"{path} is not a valid grant file: {_unreadable(e)}") from e


def _unreadable(e: Exception) -> str:
    """Why a grant file did not load, in a few words."""
    if isinstance(e, UnicodeDecodeError):
        return "it is not text"
    if isinstance(e, json.JSONDecodeError):
        return "it is not JSON (cut off or overwritten?)"
    if isinstance(e, KeyError):
        return f"it has no {e.args[0]!r} field"
    if isinstance(e, RatchetError):
        return "its token does not parse"
    return "a field has the wrong type"


def _pins(token: Token) -> dict[str, Any]:
    """The narrowings a token pins: ``narrowing_<n>`` to the digest of the scope it narrowed to."""
    return {
        str(c.params.get("key")): c.params.get("equals")
        for c in token.caveats
        if c.kind is CaveatKind.ARG_CONSTRAINT and str(c.params.get("key", "")).startswith(NARROWING)
    }


def _budget_pins(token: Token) -> list[Any]:
    """The budget digests a token pins: none, or one."""
    return [
        c.params.get("equals")
        for c in token.caveats
        if c.kind is CaveatKind.ARG_CONSTRAINT and c.params.get("key") == BUDGET
    ]


def _resource(store_id: str) -> str:
    return f"edgewise://{store_id}"


def tool_pattern(tools: Sequence[str]) -> str:
    """The tool caveat's pattern for ``tools``: ``(find|walk|path|answer|why)`` for a read grant."""
    return "(" + "|".join(re.escape(t) for t in tools) + ")"


def _tools(*, write: bool, brief: bool, propose: bool = False) -> tuple[str, ...]:
    return (
        *TOOLS,
        *((BRIEF_TOOL,) if brief else ()),
        *((WRITE_TOOL,) if write else ()),
        *((PROPOSE_TOOL,) if propose else ()),
    )


def issue_grant(
    home: Home,
    *,
    store_id: str,
    agent: str,
    scope: Scope,
    scope_toml: str,
    ttl_seconds: float,
    human: str = "owner",
    write: bool = False,
    brief: bool = False,
    propose: bool = False,
    budget: Budget | None = None,
) -> Grant:
    """Mint a grant. The scope must already have been compiled against the store's schema. A write grant
    may also leave notes (``remember``); a ``propose`` grant may also suggest marks (``propose``); a read
    grant is exactly the five read tools. A ``budget`` (budgets.py) is pinned by its digest; without one
    the token is exactly what it always was."""
    if ttl_seconds <= 0:
        raise GrantError("The time to live must be positive.")
    if Scope.from_toml(scope_toml) != scope:
        raise GrantError("The scope text does not match the scope.")
    identity = load_agent(home, agent)
    digest = scope_digest(scope)
    broker = Broker(secret=home.store_secret(store_id, create=True))
    token = broker.issue(
        human_identity=human,
        primary_identity=identity,
        caveats=[
            tool_name_caveat(tool_pattern(_tools(write=write, brief=brief, propose=propose))),
            resource_caveat(re.escape(_resource(store_id))),
            arg_constraint_caveat("scope", equals=scope.id),
            arg_constraint_caveat("scope_digest", equals=digest),
            arg_constraint_caveat("region", equals=scope.region_id),
            *([arg_constraint_caveat(BUDGET, equals=budget.digest)] if budget is not None else []),
            max_depth_caveat(0),
        ],
        ttl_seconds=ttl_seconds,
    )
    return Grant(
        agent=agent,
        fingerprint=identity.fingerprint,
        store_id=store_id,
        scope_id=scope.id,
        scope_digest=digest,
        region_id=scope.region_id,
        scope_toml=scope_toml,
        token=token,
        issued_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
        budget=budget,
    )


def attenuate_grant(
    home: Home, grant: Grant, *, ttl_seconds: float | None = None, tools: Sequence[str] | None = None
) -> Grant:
    """A narrower copy of a grant: a sooner expiry, fewer tools, or both. Never wider: asking for a tool
    the grant does not have (``remember`` on a read grant) is refused, and Ratchet would refuse its calls
    anyway, since a new tool caveat only ever ANDs with the old one."""
    caveats = []
    if ttl_seconds is not None:
        caveats.append(expires_at_caveat(time.time() + ttl_seconds))
    if tools is not None:
        unknown = [t for t in tools if t not in KNOWN_TOOLS]
        if unknown or not tools:
            raise GrantError(f"Unknown or empty tool list: {', '.join(unknown) or 'none given'}")
        if not set(tools) <= set(grant.tools):
            raise GrantError("A grant can only be narrowed. Issue a new grant to widen it.")
        caveats.append(tool_name_caveat(tool_pattern(tools)))
    if not caveats:
        raise GrantError("Say what to narrow: a shorter time to live, fewer tools, or both.")
    try:
        token = attenuate(grant.token, secret=home.store_secret(grant.store_id), new_caveats=caveats)
    except RatchetNotNarrowing as e:
        raise GrantError("A grant can only be narrowed. Issue a new grant to widen it.") from e
    return replace(grant, token=token)


def narrow_grant(home: Home, grant: Grant, scope: Scope, scope_toml: str) -> Grant:
    """The grant narrowed to ``scope``, as a Ratchet attenuation that pins the new scope's digest.

    Refuses a scope that is not a narrowing of the one in force. The returned grant is not saved, and
    the grant it came from still works until it is superseded (see ``supersede``).
    """
    if Scope.from_toml(scope_toml) != scope:
        raise GrantError("The scope text does not match the scope.")
    problem = narrowing_problem(grant.scope(), scope)
    if problem is not None:
        raise GrantError(f"A grant can only be narrowed, and this would not be: {problem}.")
    digest = scope_digest(scope)
    n = len(grant.narrowed_from) + 1
    try:
        token = attenuate(
            grant.token,
            secret=home.store_secret(grant.store_id),
            new_caveats=[arg_constraint_caveat(f"{NARROWING}{n}", equals=digest)],
        )
    except RatchetNotNarrowing as e:  # pragma: no cover - an added argument constraint always narrows
        raise GrantError("A grant can only be narrowed. Issue a new grant to widen it.") from e
    narrowed = replace(
        grant,
        scope_id=scope.id,
        scope_digest=digest,
        region_id=scope.region_id,
        scope_toml=scope_toml,
        token=token,
        issued_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
        narrowed_from=grant.bindings,
    )
    narrowed.check_narrowings()
    return narrowed


def supersede(home: Home, token_id: str) -> None:
    """Refuse ``token_id`` from now on, while the narrower tokens made from it keep working."""
    FileRevocationStore(home.revoked_path).supersede(token_id)


def revoke(home: Home, token_id: str) -> None:
    FileRevocationStore(home.revoked_path).revoke_token(token_id)


def save_grant(home: Home, grant: Grant) -> str | None:
    """Save ``grant`` as its agent's grant for its scope, and revoke the grant that file held: replaced,
    that token would stay live with nothing left to list it (a copy of the old file would keep working).

    Only the grant this one replaces is revoked: one this home issued (it verifies) to the same agent for
    the same scope, and still active. A file that does not verify, or that holds another agent's or
    scope's grant, names no token to revoke. The read, the revoke (durable, under the revocation store's
    own lock) and the write happen under one lock, so two re-issues at once leave one live token. The old
    token is revoked before the new file is written: a failure in between leaves no working grant, never
    two. Returns the revoked token id, or None.

    The revoke goes through the revocation store's one writer (``FileRevocationStore._add``), which keeps
    the tokens ``edgewise ratchet`` superseded. It runs where a grant is issued (``grant_for_store``,
    ``grant issue``, ``client add``), never in ``Grant.save``: the ratchet saves a narrowed grant over the
    file of the token it supersedes, and revoking that token would take down the narrowed one with it."""
    path = home.grant_path(grant.agent, grant.scope_id, grant.store_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with durable.locked(path.parent):
        try:
            old: Grant | None = Grant.load(path)
        except (GrantError, OSError):  # no file yet, or one that is not a grant: no token in it
            old = None
        replaced = (
            old.token_id
            if old is not None
            and (old.agent, old.scope_id) == (grant.agent, grant.scope_id)
            and old.token_id != grant.token_id
            and grant_status(home, old) == "active"
            else None
        )
        if replaced is not None:
            revoke(home, replaced)
        grant.save(path)
    return replaced


@dataclass(frozen=True)
class InvalidGrant:
    """A file in ``grants/`` that is not a grant this home issued: stale, from another version, damaged,
    or one that does not verify (forged, or from another home)."""

    path: Path
    reason: str  # GrantError's message, which names the path

    @property
    def line(self) -> str:
        return f"invalid grant: {self.reason}"


def scan_grants(home: Home) -> tuple[list[Grant], list[InvalidGrant]]:
    """Every grant file in the home: the ones that load and verify, and the ones that do not, each with its
    reason. One bad file never hides the others, and is never taken for a grant. Nothing is deleted."""
    folder = home.root / "grants"
    good: list[Grant] = []
    bad: list[InvalidGrant] = []
    for path in sorted(folder.glob("*.token")) if folder.is_dir() else []:
        try:
            grant = Grant.load(path)
        except GrantError as e:
            bad.append(InvalidGrant(path, str(e)))
            continue
        except OSError as e:  # unreadable: a folder by that name, or no permission
            bad.append(InvalidGrant(path, f"{path} cannot be read: {e.strerror or e}"))
            continue
        why = _unverified(home, grant)
        if why is None:
            good.append(grant)
        else:
            bad.append(InvalidGrant(path, f"{path} does not verify: {why}"))
    return good, bad


_reported: set[tuple[str, str]] = set()


def list_grants(home: Home) -> list[Grant]:
    """The grants that load. Each file that does not is skipped, and reported once on stderr (the
    ``edgewise.grants`` logger), so one stale token never takes down the server, the CLI or another
    grant. ``edgewise grant list`` lists them too."""
    good, bad = scan_grants(home)
    for item in bad:
        key = (str(item.path), item.reason)
        if key not in _reported:
            _reported.add(key)
            log.warning(item.line)
    return good


def _unverified(home: Home, grant: Grant) -> str | None:
    """Why ``grant`` would fail the gate's own checks, in a few words, or None if it passes them."""
    try:
        secret = home.store_secret(grant.store_id)
    except GrantError:
        return f"this home holds no key for store {grant.store_id}"
    if not verify_signature(grant.token, secret):
        return "its token is not signed with this home's key for the store (forged, or from another home)"
    try:
        identity = load_agent(home, grant.agent)
    except GrantError:
        return f"this home holds no agent named {grant.agent}"
    bound = extract_bound_to(grant.token.caveats)
    if bound != identity.fingerprint or grant.fingerprint != identity.fingerprint:
        return f"its token is bound to another agent's key, not {grant.agent}'s"
    try:
        scopes = [binding.scope() for binding in grant.bindings]
    except ValueError:  # GrantError for a changed text, ScopeError or a TOML error for a broken one
        return "its scope text does not match the scope id and digest it names"
    if any(s.region_id != b.region_id for s, b in zip(scopes, grant.bindings, strict=True)):
        return "its region does not match its scope"
    try:
        grant.check_narrowings()
    except ValueError:
        return "the narrowings it records are not the ones its token pins"
    pins = _budget_pins(grant.token)
    if grant.budget is not None and not pins:
        return "its budget is not pinned by its token"
    if grant.budget is None and pins:
        return "its token pins a budget the file does not hold"
    if grant.budget is not None and pins != [grant.budget.digest]:
        return "its budget is not the one its token was signed for"
    tools = grant.tools
    if not tools:
        return "its token allows no Edgewise tool"
    # The call the gate builds from this file (Gate.authorize): the store, the scope, digest and region it
    # was issued for, the digest of each scope it was narrowed to, and one tool the token allows. Every
    # action caveat the token carries must hold for it.
    call = ProposedToolCall(tool_name=tools[0], args=grant.call_args(), resource=_resource(grant.store_id))
    if not all(evaluate_caveat(c, call) for c in grant.token.caveats if c.kind in ACTION_CAVEAT_KINDS):
        return "its store, scope, digest or region is not the one its token was signed for"
    return None


def verify_grant(home: Home, grant: Grant) -> None:
    """Refuse a grant file the gate would refuse: one whose token is not signed with this home's key for
    its store, is bound to another key than its agent's, was signed for another store, scope, digest or
    region than the file names, or pins other narrowings than the file records. It checks what a file can
    claim, not revocation, supersession or expiry (grant_status).
    Raises GrantError; the message says why."""
    why = _unverified(home, grant)
    if why is not None:
        raise GrantError(f"The grant for {grant.agent} on scope {grant.scope_id} does not verify: {why}.")


def grant_status(home: Home, grant: Grant, now: float | None = None) -> str:
    """``active``, ``revoked``, ``expired``, or ``invalid`` for a file that fails verify_grant."""
    if _unverified(home, grant) is not None:
        return "invalid"
    store = FileRevocationStore(home.revoked_path)
    if store.is_root_revoked(grant.token.root_id) or store.is_any_token_revoked(grant.token.chain):
        return "revoked"
    return "expired" if (now or time.time()) >= grant.expires_at else "active"


# The gate ------------------------------------------------------------------------------------------------

DENIED = {
    "EXPIRED": "this grant has expired",
    "REVOKED": "this grant was revoked",
    "CAVEAT_NOT_SATISFIED": "this grant does not cover that call",
    "INVALID_SIGNATURE": "this grant is not valid for this store",
    "NOT_BOUND": "this grant belongs to a different agent",
    "INTERNAL_ERROR": "the check failed, so the call was refused",
}
# Call arguments that hold an agent's own words. Ratchet keeps a plain SHA-256 of every call's
# arguments in its ALLOW and DENY entries, so these reach it only as keyed digests (agent_text.py).
AGENT_TEXT = frozenset({"text", "goal", "value", "question"})


class Gate:
    """The policy enforcement point in front of the walker: every call is authorized by Ratchet, and
    every completed call leaves a receipt in the same hash-chained log."""

    def __init__(self, home: Home, grant: Grant, identity: WorkloadIdentity, store_id: str) -> None:
        self.home = home
        self.grant = grant
        self.identity = identity
        self.resource = _resource(store_id)
        self.audit = SharedAuditSink(home.audit_path)  # other processes append to the same log
        try:
            secret = home.store_secret(store_id)
        except GrantError:
            secret = secrets.token_bytes(32)  # nothing was issued here, so every token fails to verify
        # The key that seals this store's answers (provenance.seal), derived once, like the secret.
        self.answer_key = derive(secret, provenance.DIGEST_LABEL)
        self.broker = Broker(
            secret=secret, revocation_store=FileRevocationStore(home.revoked_path), audit_sink=self.audit
        )
        self.broker.identity_registry.register(identity)
        self._question_key = derive(secret, QUESTION_LABEL)
        self._text_key = derive(secret, TEXT_LABEL)

    def question_hash(self, question: str) -> str:
        """The keyed hash of ``question`` that every receipt of it carries: the same for the same
        question on this store, and nothing anyone without the store secret can test a guess against."""
        return question_hash(self._question_key, question)

    def _private(self, key: str, value: Any) -> Any:
        """An argument as Ratchet may see it: the agent's own words as their keyed digest."""
        return text_digest(self._text_key, value) if key in AGENT_TEXT and isinstance(value, str) else value

    def authorize(self, tool: str, args: Mapping[str, Any]) -> Decision:
        # The scope and region come from the grant, never from the agent: agent values are replaced.
        # The agent's own words go in as keyed digests, since Ratchet hashes the arguments in the clear.
        call_args = {
            **{k: self._private(k, v) for k, v in args.items() if not k.startswith(NARROWING)},
            **self.grant.call_args(),
        }
        return self.broker.authorize(
            self.grant.token,
            presenting_identity=self.identity,
            proposed_tool_call=ProposedToolCall(tool_name=tool, args=call_args, resource=self.resource),
        )

    def receipt(self, tool: str, body: Mapping[str, Any], reason: str) -> None:
        entry = build_entry(
            prev_hash=self.audit.last_hash(),
            delegation_chain=(self.identity.uri,),
            tool_name=tool,
            args=dict(body),
            resource=self.resource,
            decision="RESULT",
            reason_code=reason,
            token_id=self.grant.token_id,
            store_raw_args=True,
        )
        self.audit.append(entry)


def grant_for_store(
    home: Home,
    store_path: str | Path,
    *,
    agent: str,
    scope_path: str | Path,
    ttl_seconds: float,
    human: str = "owner",
    save: bool = True,
    write: bool = False,
    brief: bool = False,
    propose: bool = False,
    budget: Budget | None = None,
) -> Grant:
    """Issue a grant on a store from a scope file: checks the scope against the store's own schema,
    writes the scope's region into the store if it is not there yet, creates the agent if it does not
    exist yet, and saves the grant under the home (save_grant: the grant it replaces is revoked).
    ``write`` adds ``remember``; ``brief`` adds ``brief``; ``propose`` adds ``propose``; ``budget`` pins a
    budget (budgets.py). The region is
    computed with ``home``, whose marks and rules a ``[region.select]`` reading tags, badges or ``ids
    from`` files needs (without them ``region.compute`` refuses such a selection)."""
    wanted = GrantRequest(
        agent, scope_path, ttl_seconds, human, write=write, brief=brief, propose=propose, budget=budget
    )
    return grants_for_store(home, store_path, [wanted], save=save)[0]


@dataclass(frozen=True)
class GrantRequest:
    """One grant for ``grants_for_store``: the arguments ``grant_for_store`` takes for it. ``ends_by``
    (a grant issued again for the rest of its time) ends the grant a second before it at the latest,
    instead of ``ttl_seconds`` from now."""

    agent: str
    scope_path: str | Path
    ttl_seconds: float
    human: str = "owner"
    write: bool = False
    brief: bool = False
    propose: bool = False
    budget: Budget | None = None
    ends_by: float | None = None


def grants_for_store(
    home: Home, store_path: str | Path, wanted: Sequence[GrantRequest], *, save: bool = True
) -> list[Grant]:
    """``grant_for_store`` for each request, in order, on one store: each grant binds and is checked
    exactly as that one's is.

    Opening a store costs Relate about 0.6 s on world v2's, so the store is opened once, read-only, to
    read its id, check every scope against its schema and find each region that is missing, stored for
    another rule, or shows an item a fence now keeps out: the test ``region.ensure`` makes before it
    writes. Only those regions go through ``region.ensure``, which opens the store again to write them
    (and checks again first). A stored region that passes is left alone, as ``region.ensure`` leaves it.
    Every scope file is read and checked before a region is written or a grant issued, so a bad one
    issues none."""
    from .region import _shows_fenced, ensure, load
    from .scope import compile_scope
    from .store import Store

    texts = [Path(w.scope_path).read_text(encoding="utf-8") for w in wanted]
    scopes = [Scope.from_toml(text) for text in texts]
    with Store.open(store_path, read_only=True) as store:
        store_id = store.meta.store_id
        compiled = [compile_scope(scope, store.schema) for scope in scopes]
        due: dict[str, CompiledScope] = {}
        for c in compiled:
            found = load(store, c.region_id)
            if found is None or found.rule_digest != c.rule_digest or _shows_fenced(store, c):
                due.setdefault(c.region_id, c)
    for c in due.values():
        ensure(store_path, c, home=home)
    grants: list[Grant] = []
    for w, scope, text in zip(wanted, scopes, texts, strict=True):
        if not home.agent_path(w.agent).exists():
            new_agent(home, w.agent)
        grant = issue_grant(
            home,
            store_id=store_id,
            agent=w.agent,
            scope=scope,
            scope_toml=text,
            ttl_seconds=w.ttl_seconds if w.ends_by is None else w.ends_by - time.time() - 1,
            human=w.human,
            write=w.write,
            brief=w.brief,
            propose=w.propose,
            budget=w.budget,
        )
        if save:
            save_grant(home, grant)
        grants.append(grant)
    return grants
