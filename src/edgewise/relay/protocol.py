"""The relay's wire: frames, limits, the home key and the signed hello.

A home base is known by an Ed25519 key that never leaves its computer. The home id is a short hash of the
public key, so the relay keeps no account table and still only the key holder can serve that id. The
home base proves itself by signing the relay's fresh nonce together with the relay's host name: a nonce
alone would let a hostile relay pass another relay's challenge through and log in there as the home base.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

VERSION = 1
SIGN_CONTEXT = b"edgewise-relay/v1"
CONNECT_PATH = "/home/connect"

HOME_ID = re.compile(r"[a-z2-7]{26}")
LINK_SECRET = re.compile(r"[A-Za-z0-9_-]{20,128}")
LINK_HASH = re.compile(r"[0-9a-f]{64}")
RELAY_PATH = re.compile(r"/r/([a-z2-7]{26})/([A-Za-z0-9_-]{20,128})/?")

# Close codes. The home base stops on REPLACED, REFUSED and UNSUPPORTED, and retries on the rest.
REPLACED = 4000
BAD_HELLO = 4001
REFUSED = 4003
FULL = 4008
UNSUPPORTED = 4009
FINAL_CLOSE_CODES = frozenset({REPLACED, REFUSED, UNSUPPORTED})

# MCP's own headers all start with mcp- (Mcp-Protocol-Version, Mcp-Session-Id, and since 2026-07-28
# Mcp-Method, Mcp-Name and Mcp-Param-*, which the server checks against the body), so those pass, with
# caps. A request also carries its User-Agent, as printable ASCII: an older client that names itself only
# at initialize is told apart by it, so each such app keeps its own question over the relay exactly as on
# a direct link. It names the client program, never the person. Nothing else crosses: no cookie, no
# authorization, no referer or origin, no client address.
MAX_FORWARDED_HEADERS = 32
MAX_HEADER_VALUE = 1024
RESPONSE_TYPES = ("application/json", "text/event-stream")
PRINTABLE = re.compile(r"[\x20-\x7e]+")


def forwarded_headers(pairs: Iterable[tuple[str, str]], *, response: bool = False) -> dict[str, str]:
    """What crosses the relay: content-type and MCP's own headers, plus accept and user-agent on a request."""
    plain = ("content-type",) if response else ("content-type", "accept")
    out: dict[str, str] = {}
    for raw_name, value in pairs:
        name = raw_name.lower()
        if not isinstance(value, str) or len(value) > MAX_HEADER_VALUE or len(out) >= MAX_FORWARDED_HEADERS:
            continue
        mcp = name.startswith("mcp-") and re.fullmatch(r"[a-z0-9-]{5,64}", name)
        agent = name == "user-agent" and not response and PRINTABLE.fullmatch(value)
        if name in plain or mcp or agent:
            out[name] = value
    return out


@dataclass(frozen=True)
class Limits:
    max_body: int = 64 * 1024
    max_response: int = 1024 * 1024
    relay_timeout: float = 30.0
    home_timeout: float = 25.0
    max_inflight: int = 16
    per_link_per_minute: int = 60
    per_address_per_minute: int = 120
    connects_per_minute: int = 10
    max_homes: int = 1000
    max_links: int = 256
    hello_timeout: float = 10.0
    max_streams: int = 50  # open live views of the demo UI, so they cannot take every slot
    stream_seconds: float = 900.0  # a live view is closed after this; the browser reconnects

    def public(self) -> dict[str, Any]:
        """What the relay tells a home base in its welcome."""
        keep = ("max_body", "max_response", "relay_timeout", "max_inflight", "per_link_per_minute")
        return {k: v for k, v in asdict(self).items() if k in keep}


class ProtocolError(ValueError):
    """A frame or hello that does not follow the protocol. ``code`` is the close code to use."""

    def __init__(self, message: str, code: int = BAD_HELLO) -> None:
        super().__init__(message)
        self.code = code


def b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64d(text: str) -> bytes:
    if not isinstance(text, str) or len(text) > 256:
        raise ProtocolError("Not base64url text.")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as e:
        raise ProtocolError("Not base64url text.") from e


def link_hash(secret: str) -> str:
    """The same hash ``mcp_server.Links`` keeps for a link secret."""
    return hashlib.sha256(secret.encode()).hexdigest()


def home_id_for(public_key: bytes) -> str:
    digest = hashlib.sha256(b"edgewise-relay-home/v1\n" + public_key).digest()
    return base64.b32encode(digest).decode("ascii").lower()[:26]


def normal_host(host: str) -> str:
    """A host as both sides sign it: lowercase, without a default port."""
    host = host.strip().lower()
    for default in (":443", ":80"):
        if host.endswith(default):
            return host[: -len(default)]
    return host


def relay_host(relay_url: str) -> str:
    return normal_host(urlsplit(relay_url).netloc)


def connect_url(relay_url: str) -> str:
    """https://relay.example -> wss://relay.example/home/connect (http gives ws, for local tests)."""
    parts = urlsplit(relay_url.rstrip("/"))
    if parts.scheme not in ("https", "http") or not parts.netloc:
        raise ValueError("The relay URL must start with https:// (or http:// on this machine).")
    scheme = "wss" if parts.scheme == "https" else "ws"
    return f"{scheme}://{parts.netloc}{parts.path}{CONNECT_PATH}"


def relay_link(relay_url: str, home_id: str, secret: str) -> str:
    return f"{relay_url.rstrip('/')}/r/{home_id}/{secret}"


def signed_text(nonce: str, host: str) -> bytes:
    return SIGN_CONTEXT + b"\n" + nonce.encode("ascii") + b"\n" + normal_host(host).encode("ascii")


def new_nonce() -> str:
    return b64e(secrets.token_bytes(32))


def dumps(frame: dict[str, Any]) -> str:
    return json.dumps(frame, separators=(",", ":"), ensure_ascii=False)


def loads(text: str | bytes, *, kind: str | None = None) -> dict[str, Any]:
    try:
        frame = json.loads(text)
    except (ValueError, UnicodeDecodeError) as e:
        raise ProtocolError("A frame is not JSON.") from e
    if not isinstance(frame, dict) or not isinstance(frame.get("type"), str):
        raise ProtocolError("A frame has no type.")
    if kind is not None and frame["type"] != kind:
        raise ProtocolError(f"Expected a {kind} frame.")
    return frame


class HomeKey:
    """The home base's Ed25519 key, in ``<home>/relay/home.key`` (mode 600)."""

    def __init__(self, key: Ed25519PrivateKey) -> None:
        self._key = key
        self.public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.home_id = home_id_for(self.public)

    @staticmethod
    def path_in(home_root: Path) -> Path:
        return home_root / "relay" / "home.key"

    @classmethod
    def generate(cls) -> HomeKey:
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def load(cls, path: Path) -> HomeKey:
        try:
            raw = b64d(path.read_text(encoding="ascii").strip())
            return cls(Ed25519PrivateKey.from_private_bytes(raw))
        except (OSError, ValueError) as e:
            raise ProtocolError(f"{path} is not a home key. Run edgewise relay pair.", REFUSED) from e

    @classmethod
    def create(cls, path: Path, *, rotate: bool = False) -> HomeKey:
        """Make a new key. Without ``rotate`` an existing key is kept and returned."""
        if path.exists() and not rotate:
            return cls.load(path)
        key = cls.generate()
        raw = key._key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(b64e(raw) + "\n")
        tmp.replace(path)
        return key

    def hello(self, nonce: str, host: str, links: list[str], agent: str) -> dict[str, Any]:
        return {
            "type": "hello",
            "v": VERSION,
            "key": b64e(self.public),
            "sig": b64e(self._key.sign(signed_text(nonce, host))),
            "links": links,
            "agent": agent,
        }


def check_hashes(value: Any, limit: int) -> set[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise ProtocolError(f"A home base may announce at most {limit} links.")
    if not all(isinstance(h, str) and LINK_HASH.fullmatch(h) for h in value):
        raise ProtocolError("A link hash is not 64 hex characters.")
    return set(value)


def verify_hello(frame: dict[str, Any], nonce: str, hosts: list[str], limits: Limits) -> tuple[str, set[str]]:
    """Check a hello against the nonce this relay sent and the host names it answers to.

    Returns the home id and the announced link hashes."""
    if frame.get("type") != "hello":
        raise ProtocolError("Expected a hello frame.")
    if frame.get("v") != VERSION:
        raise ProtocolError("This relay speaks protocol version 1.", UNSUPPORTED)
    public = b64d(frame.get("key", ""))
    signature = b64d(frame.get("sig", ""))
    if len(public) != 32 or len(signature) != 64:
        raise ProtocolError("The hello key or signature has the wrong size.", REFUSED)
    key = Ed25519PublicKey.from_public_bytes(public)
    for host in hosts:
        try:
            key.verify(signature, signed_text(nonce, host))
        except InvalidSignature:
            continue
        return home_id_for(public), check_hashes(frame.get("links"), limits.max_links)
    raise ProtocolError("The hello signature does not match this relay.", REFUSED)
