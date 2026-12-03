"""Keys for the uses of a store's secret.

A store's secret (``Home.store_secret``) signs its Ratchet grants. Every other use takes its own key,
derived from the secret under one label per use, so no two uses ever share a key.
"""

from __future__ import annotations

import hashlib
import hmac

SECRET_BYTES = 32


def derive(secret: bytes, label: bytes) -> bytes:
    """The key for one use of a store's secret: HMAC-SHA256 of the use's label under the secret."""
    if len(secret) < SECRET_BYTES:
        raise ValueError(f"A store secret has {SECRET_BYTES} bytes.")
    return hmac.new(secret, label, hashlib.sha256).digest()
