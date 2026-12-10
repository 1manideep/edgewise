"""The prompt hook's quick path: most prompts name nothing, and they should cost next to nothing.

Claude Code runs ``edgewise brief-hook`` as a new process for every prompt. The full path opens the store,
loads the embedding model and searches, seconds of work, and for a prompt that names no item of the
region (most coding prompts) it then attaches nothing. So before any of that:

1. A names file, kept in the home per grant file (``<home>/hook/names-<id>.json``), lists what a prompt
   can name in the grant's region: every key, every title or name (aliases and the names of outdated items
   among them) and the words of each pin. The full path writes it (``prebrief.region_names``). It holds
   a fingerprint of everything the names come from: the store file, the grant file's bytes, the home's
   settings file and lifecycle log, the ``EDGEWISE_`` environment and this code. Any change, or the clock
   passing the lifecycle view's next change, and the file is not used until the full path writes it
   again. A region under a lens gets no names file: there a guessed brief leads with the lens line, so
   the full path may attach to any prompt.

2. ``may_name`` asks the planner's own questions of the prompt (brief.py ``plan``): a key-like word that
   is a key, a title or name written out at word edges, a quoted name written a little differently, a
   pin's words. It may say yes for a prompt the full brief then finds nothing in (that costs the full
   path, as before); it never says no for a prompt the full brief would attach to.

3. A prompt that may name something is asked of the running demo (``hook_server.py``), which holds the
   store, the model and a walker already, when the demo serves this very store from this very home; the
   hook proves it holds the grant by sending the grant's token. Anything else (no demo, another store or
   home, a refusal, a timeout) falls back to the full path in this process, which gives the same output.

Only the plain form of the command the installer writes (``--home``, ``--store``, ``--grant``) takes this
path; any other option goes straight to the full path. This module imports the standard library and two
small modules only, so a prompt that names nothing never imports the walker, the store or numpy.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from .running import home_root, running_demo
from .title_index import TitleIndex

FORMAT = 1
FOLDER = "hook"
HOOK_PATH = "/api/hook/brief"
CONNECT_SECONDS = 0.3
ANSWER_SECONDS = 30.0
ENV_ALSO = ("BENCH_MODEL",)  # a setting's environment name without the EDGEWISE_ prefix (settings.py)
DEFAULT_STORE = Path("data/demo.rl")  # brief-hook's own default

# The planner's patterns (brief.py), copied so this module never imports brief.py; a test pins them equal.
KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
KEY_MARK = re.compile(r"[\d./:_-]")
QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')

# The files whose code decides what a prompt can name; a change to any of them retires every names file.
_CODE = ("brief.py", "title_index.py", "prebrief.py", "walker.py", "hookfast.py", "_version.py")


def _settings_env() -> list[tuple[str, str]]:
    """The environment the settings read (settings.py), less the home, which is compared as a folder."""
    return sorted(
        (k, v)
        for k, v in os.environ.items()
        if (k.startswith("EDGEWISE_") and k != "EDGEWISE_HOME") or k in ENV_ALSO
    )


# --- the names file ---------------------------------------------------------------------------------------


class Names(NamedTuple):
    """What a prompt can name in one grant's region."""

    keys: frozenset[str]
    titles: TitleIndex
    pins: tuple[frozenset[str], ...]


def names_path(home: Path, grant: Path) -> Path:
    digest = hashlib.sha256(os.path.abspath(grant).encode()).hexdigest()[:16]
    return home / FOLDER / f"names-{digest}.json"


def _stat(path: Path) -> list[int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def fingerprint(store: Path, grant: Path, home: Path) -> str | None:
    """A digest of everything the names come from, or None when the store or the grant cannot be read."""
    store_stat = _stat(store)
    try:
        grant_bytes = grant.read_bytes()
    except OSError:
        return None
    if store_stat is None:
        return None
    life = home / "lifecycle"
    try:
        life_files = sorted(os.listdir(life))
    except OSError:
        life_files = []
    here = Path(__file__).parent
    parts: dict[str, Any] = {
        "format": FORMAT,
        "store": [os.path.realpath(store), store_stat],
        "store_side": [_stat(Path(f"{store}{s}")) for s in ("-wal", "-shm", ".wal")],
        "grant": hashlib.sha256(grant_bytes).hexdigest(),
        "home": str(home),
        "settings": _stat(home / "edgewise.toml"),
        "lifecycle": [[name, _stat(life / name)] for name in life_files],
        "env": _settings_env(),
        "code": [[name, _stat(here / name)] for name in _CODE],
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def write_names(path: Path, print_: str, body: dict[str, Any]) -> None:
    """Write a names file (owner only, atomically). ``body`` is ``prebrief.region_names``'s."""
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"format": FORMAT, "fingerprint": print_, **body}, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def read_names(path: Path, print_: str, now: float | None = None) -> Names | None:
    """The names file at ``path`` when it is current (same fingerprint, the view's next change not yet
    passed), else None."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("format") != FORMAT or body.get("fingerprint") != print_:
            return None
        until = body.get("valid_until")
        if until is not None and (now if now is not None else time.time()) >= float(until):
            return None
        keys = frozenset(str(k) for k in body["keys"])
        titles = {str(t): ["*"] for t in body["titles"]}  # an id per title, so a loose lookup is not empty
        pins = tuple(frozenset(str(w) for w in p) for p in body["pins"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return Names(keys, TitleIndex(titles), pins)


def next_change_epoch(next_change: str | None) -> float | None:
    """A lifecycle view's ``next_change`` (ISO text) as seconds, for ``valid_until``."""
    if next_change is None:
        return None
    try:
        return datetime.fromisoformat(next_change.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0  # cannot tell when the view changes: the file is never current


# --- the prefilter ----------------------------------------------------------------------------------------


def may_name(prompt: str, names: Names) -> bool:
    """Whether ``prompt`` may name an item of the region, by the planner's own tests: False only when the
    full brief would find nothing the prompt names, and so attach nothing."""
    low = prompt.lower()
    if names.titles.candidates(low):
        return True
    keys = names.keys
    for m in KEYLIKE.finditer(prompt):
        word = m.group(0).strip("./:-")
        if KEY_MARK.search(word) and (word in keys or word.lower() in keys):
            return True
    for m in QUOTED.finditer(prompt):
        if names.titles.loose_ids(m.group(1) or m.group(2) or ""):
            return True
    if names.pins:
        from .brief import _stems  # only a region with pins pays for brief.py here

        words = _stems(prompt)
        if any(stems and stems <= words for stems in names.pins):
            return True
    return False


# --- asking the running demo ------------------------------------------------------------------------------


def env_digest() -> str:
    """The settings' environment, which the demo must share for its answer to be this process's."""
    return hashlib.sha256(json.dumps(_settings_env()).encode()).hexdigest()


class Unanswered(Exception):
    """The demo did not answer this prompt: the caller runs the full path."""


def ask_demo(home: Path, store: Path, grant: Path, prompt: str, *, want_names: bool) -> dict[str, Any]:
    """The running demo's answer for ``prompt`` under the grant at ``grant``: ``output`` (the hook's
    reply, or None) and, with ``want_names``, the region's ``names``. Raises ``Unanswered``."""
    demo = running_demo(home, timeout=CONNECT_SECONDS)
    if demo is None:
        raise Unanswered("no demo runs on this home")
    if os.path.realpath(demo.store) != os.path.realpath(store) or demo.home != str(home):
        raise Unanswered("the demo serves another store or home")
    try:
        grant_body = json.loads(grant.read_text(encoding="utf-8"))
        request: dict[str, Any] = {
            "agent": str(grant_body["agent"]),
            "scope_id": str(grant_body["scope_id"]),
            "store_id": str(grant_body["store_id"]),
            "token": str(grant_body["token"]),
        }
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Unanswered("the grant file does not read") from e
    request.update({"prompt": prompt, "env": env_digest(), "names": want_names})
    data = json.dumps(request).encode()
    import http.client  # here, not at the top: a prompt that names nothing never pays for it

    conn = http.client.HTTPConnection(demo.host, demo.port, timeout=CONNECT_SECONDS)
    try:
        conn.connect()
        assert conn.sock is not None
        conn.sock.settimeout(ANSWER_SECONDS)
        conn.request(
            "POST",
            HOOK_PATH,
            body=data,
            headers={"Content-Type": "application/json", "Host": f"{demo.host}:{demo.port}"},
        )
        response = conn.getresponse()
        raw = response.read()
        if response.status != 200:
            raise Unanswered(f"the demo said {response.status}")
        answer = json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise Unanswered(str(e)) from e
    finally:
        conn.close()
    if not isinstance(answer, dict) or not (
        answer.get("output") is None or isinstance(answer["output"], str)
    ):
        raise Unanswered("the demo's answer does not read")
    return answer


# --- the command ------------------------------------------------------------------------------------------

_OPTIONS = ("--home", "--store", "--grant")

# Whether this process has tried the quick path. entry.py tries it before the command line loads; cli.py's
# brief-hook tries it only when that did not happen (a console script written before entry.py existed).
tried = False


def _plain(args: Sequence[str]) -> dict[str, str] | None:
    """``--home``, ``--store`` and ``--grant``, each at most once with a value, as the installer writes
    them; None for anything else, which the full command reads."""
    out: dict[str, str] = {}
    i = 0
    while i < len(args):
        word = args[i]
        name, eq, value = word.partition("=")
        if name not in _OPTIONS or name in out:
            return None
        if not eq:
            if i + 1 >= len(args):
                return None
            value = args[i + 1]
            i += 1
        if not value or value.startswith("-"):
            return None
        out[name] = value
        i += 1
    return out if "--grant" in out else None


def _reply(output: str | None) -> int:
    if output:
        sys.stdout.write(output + "\n")
        sys.stdout.flush()
    return 0


def run(args: Sequence[str]) -> int | None:
    """``edgewise brief-hook`` by the quick path: the exit status, or None for the full command to run
    (stdin is then put back for it to read)."""
    global tried
    tried = True
    plain = _plain(args)
    if plain is None:
        return None
    raw = sys.stdin.read()
    sys.stdin = io.StringIO(raw)
    from .resources import shipped

    home = home_root(plain.get("--home"))
    store = shipped(Path(plain.get("--store", str(DEFAULT_STORE))))
    grant = Path(plain["--grant"])
    try:
        payload = json.loads(raw or "{}")
    except ValueError:
        return None
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    print_ = fingerprint(store, grant, home)
    if print_ is None:
        return None
    names_file = names_path(home, grant)
    names = read_names(names_file, print_)
    if names is not None and (not isinstance(prompt, str) or not prompt.strip()):
        return 0  # the full path adds nothing to an empty prompt either
    if names is not None and not may_name(str(prompt), names):
        return 0
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        answer = ask_demo(home, store, grant, prompt, want_names=names is None)
    except Unanswered:
        return None
    body = answer.get("names")
    if names is None and isinstance(body, dict):
        with suppress(OSError, TypeError, ValueError):
            write_names(names_file, print_, body)
    return _reply(answer["output"])
