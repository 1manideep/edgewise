"""Keys for the uses of a store's secret, and the keyed digests of what an agent writes.

A store's secret (``Home.store_secret``) signs its Ratchet grants. Every other use takes its own key,
derived from the secret under one label per use, so no two uses ever share a key.

Two of those uses let a log say "the same question" without the question. A receipt never holds an
agent's text. Two things in the audit chain are made from it, each an HMAC-SHA256 under its own key:

* ``question_hash``, in every receipt of a question: the hash of the question, normalized, so the
  receipts (and the ledger that mirrors them) can be grouped by question.
* the agent's free text in the arguments Ratchet authorizes (a search's ``text``, a ``goal``, an
  answer's ``text``) is replaced by its digest before Ratchet sees it. Ratchet keeps a plain SHA-256 of
  a call's arguments in its ALLOW and DENY entries, and a plain hash of text anyone can guess (a likely
  question, with the session id from the next receipt) can be tested against it.

Why keyed:

* **No guessing.** Without the secret nobody can test a guess against a digest, so an audit log or a
  ledger that leaves the machine says which calls asked the same question, and nothing about what it
  was. A plain hash would let anyone hash likely questions and compare.
* **Never across stores.** Each store has its own secret, so the same question gets a different hash
  on every store: a hash names a question only among the receipts of one store.

The same question gives the same hash: it is compared after Unicode normalization (NFKC), case folding
and collapsing runs of white space, so "Who owns OPS-205?" and "who owns  OPS-205?" match. The text in
call arguments is digested as written, since Ratchet hashed it as written.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata

SECRET_BYTES = 32


def derive(secret: bytes, label: bytes) -> bytes:
    """The key for one use of a store's secret: HMAC-SHA256 of the use's label under the secret."""
    if len(secret) < SECRET_BYTES:
        raise ValueError(f"A store secret has {SECRET_BYTES} bytes.")
    return hmac.new(secret, label, hashlib.sha256).digest()


QUESTION_LABEL = b"edgewise question hash v1"
TEXT_LABEL = b"edgewise agent text v1"
SPACE = re.compile(r"\s+")
# What a question hash looks like: 64 lower-case hex digits.
HASH = re.compile(r"[0-9a-f]{64}")


def normalize(question: str) -> str:
    """The form two askings of one question share: NFKC, case folded, white space collapsed."""
    return SPACE.sub(" ", unicodedata.normalize("NFKC", question).casefold()).strip()


def question_hash(key: bytes, question: str) -> str:
    """HMAC-SHA256 of the normalized question under ``key`` (from ``derive(secret, QUESTION_LABEL)``),
    as 64 hex digits."""
    return hmac.new(key, normalize(question).encode("utf-8"), hashlib.sha256).hexdigest()


def text_digest(key: bytes, text: str) -> str:
    """HMAC-SHA256 of ``text`` as written under ``key`` (from ``derive(secret, TEXT_LABEL)``), marked so a
    reader of Ratchet's arguments sees it is a digest: ``hmac-sha256:<64 hex digits>``."""
    return "hmac-sha256:" + hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()


__all__ = [
    "HASH",
    "QUESTION_LABEL",
    "SECRET_BYTES",
    "TEXT_LABEL",
    "derive",
    "normalize",
    "question_hash",
    "text_digest",
]
