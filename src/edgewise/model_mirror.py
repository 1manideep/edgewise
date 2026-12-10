"""The second route for the local embedding model: the same pinned files from a plain web server.

The model normally comes from the Hugging Face Hub (``embed.pinned_files``). A network that blocks the
Hub would then stop the first run. So the pinned files are also published, unchanged, as assets of one
GitHub release, one asset per file under its own name, and this module fetches them from there when the
Hub fails. ``EDGEWISE_MODEL_MIRROR`` points it at another copy instead: an internal server (https:// or
http://) or a folder (file://) for a machine with no network at all.

Whatever the source, every file must have its pinned size and sha256. Each one streams into a temporary
file in the destination folder, hashed as it is written; more bytes than the pinned size stops the
transfer at once. Only a file that passes both checks is moved into place, atomically, so a second
process fetching at the same time, or a transfer cut off half way, never leaves a wrong file where the
model loads from. Files already in place that match their pins are kept.

This module knows nothing about embedders; ``embed.py`` decides when to use it and what to tell the user.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

MIRROR_ENV = "EDGEWISE_MODEL_MIRROR"

# A release download asks github.com, which redirects to the host that serves the bytes.
GITHUB_HOSTS = ("github.com", "release-assets.githubusercontent.com")

# Seconds any one network operation (connect, or one read) may wait. The whole first run has its own,
# longer limit (``firstrun.MODEL_TIMEOUT_SECONDS``).
REQUEST_TIMEOUT_SECONDS = 30.0

SCHEMES = ("https", "http", "file")
_CHUNK = 1 << 16


@dataclass(frozen=True)
class FilePin:
    """One file of a pinned model: its name in the model folder, its sha256 and its size in bytes."""

    name: str
    sha256: str
    size: int


class MirrorError(Exception):
    """The mirror could not supply a file that matches its pin. The message names the file and why."""


def mirror_base(default: str) -> str:
    """The address the files are fetched from: ``EDGEWISE_MODEL_MIRROR`` if set, else ``default``.

    Empty when neither is set. Raises ``MirrorError`` for an address that is not https, http or file."""
    raw = os.environ.get(MIRROR_ENV, "").strip()
    base = raw or default
    if not base:
        return ""
    scheme = urllib.parse.urlsplit(base).scheme.lower()
    if scheme not in SCHEMES:
        raise MirrorError(
            f"{MIRROR_ENV} must be an https://, http:// or file:// address of a folder with the model's "
            f"files, not {base!r}."
        )
    return base.rstrip("/")


def host_of(base: str) -> str:
    """The host a mirror address names, or its folder for a file:// address."""
    parts = urllib.parse.urlsplit(base)
    if parts.scheme.lower() == "file":
        return urllib.request.url2pathname(parts.path)
    return parts.netloc or base


def matches(path: Path, pin: FilePin) -> bool:
    """Whether ``path`` is a file with ``pin``'s size and sha256."""
    if not path.is_file() or path.stat().st_size != pin.size:
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == pin.sha256


def fetch_pinned(
    base: str, pins: Iterable[FilePin], folder: Path, timeout: float = REQUEST_TIMEOUT_SECONDS
) -> list[str]:
    """Put every pinned file in ``folder``, fetching from ``base`` each one that is missing or does not
    match its pin. Returns the names fetched. Raises ``MirrorError`` at the first file that fails; the
    files already checked stay, and nothing unchecked is left behind. A folder this call made and left
    empty is removed again, so a failed fetch never leaves what looks like a model folder."""
    made = _missing(folder)
    folder.mkdir(parents=True, exist_ok=True)
    fetched = []
    try:
        for pin in sorted(pins, key=lambda p: p.size):  # the small files first: a broken mirror shows at once
            if matches(folder / pin.name, pin):
                continue
            fetch_one(f"{base}/{urllib.parse.quote(pin.name)}", pin, folder / pin.name, timeout)
            fetched.append(pin.name)
    except BaseException:
        _remove_if_empty(made)
        raise
    return fetched


def _missing(folder: Path) -> list[Path]:
    """``folder`` and each of its parents that does not exist yet, innermost first."""
    missing = []
    while not folder.exists() and folder.parent != folder:
        missing.append(folder)
        folder = folder.parent
    return missing


def _remove_if_empty(folders: list[Path]) -> None:
    """Remove these folders, innermost first, until one is not empty (another process may be fetching
    into it): that one and its parents stay."""
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            return


def _short(error: BaseException) -> str:
    text = str(error).strip().splitlines()
    return f"{type(error).__name__}: {text[0]}"[:200] if text else type(error).__name__


def fetch_one(
    url: str,
    pin: FilePin,
    dest: Path,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
    on_bytes: Callable[[int], None] | None = None,
) -> None:
    """Fetch ``url`` into ``dest`` if it has ``pin``'s size and sha256; otherwise raise ``MirrorError``
    and leave ``dest`` as it was. ``on_bytes``, if given, is called with the bytes fetched so far after
    each chunk."""
    fd, part = tempfile.mkstemp(dir=dest.parent, prefix=f".{pin.name}.", suffix=".part")
    got = 0
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, "wb") as out:
            # The scheme is https, http or file, checked in mirror_base: file:// is the air-gapped case.
            request = urllib.request.Request(url, headers={"User-Agent": "edgewise-model-mirror"})  # noqa: S310
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                length = response.headers.get("Content-Length", "")
                if length.isdigit() and int(length) > pin.size:
                    raise MirrorError(
                        f"{pin.name} from {url} is {int(length)} bytes, more than the pinned {pin.size}, "
                        "so it was refused."
                    )
                # Never read past one byte more than the pin: enough to know the file is too long.
                while chunk := response.read(min(_CHUNK, pin.size + 1 - got)):
                    got += len(chunk)
                    if got > pin.size:
                        raise MirrorError(
                            f"{pin.name} from {url} sent more than the pinned {pin.size} bytes, so it was "
                            "refused."
                        )
                    digest.update(chunk)
                    out.write(chunk)
                    if on_bytes is not None:
                        on_bytes(got)
            if got != pin.size:
                raise MirrorError(_cut_off(pin, url, got))
            if digest.hexdigest() != pin.sha256:
                raise MirrorError(
                    f"{pin.name} from {url} does not have the pinned sha256 {pin.sha256[:12]}, so it was "
                    "refused."
                )
            out.flush()
            os.fsync(out.fileno())
        os.chmod(part, 0o644)
        os.replace(part, dest)
    except MirrorError:
        _remove(part)
        raise
    except http.client.IncompleteRead as e:
        _remove(part)
        raise MirrorError(_cut_off(pin, url, got + len(e.partial))) from e
    except urllib.error.HTTPError as e:
        _remove(part)
        raise MirrorError(f"{pin.name} could not be fetched from {url}: HTTP {e.code} {e.reason}.") from e
    except (OSError, http.client.HTTPException) as e:  # URLError, timeouts and resets are OSErrors
        _remove(part)
        raise MirrorError(f"{pin.name} could not be fetched from {url}: {_short(e)}.") from e
    except BaseException:
        _remove(part)
        raise


def _cut_off(pin: FilePin, url: str, got: int) -> str:
    return f"{pin.name} from {url} was cut off after {got} of its {pin.size} bytes, so it was refused."


def _remove(path: str) -> None:
    with suppress(FileNotFoundError):
        os.unlink(path)
