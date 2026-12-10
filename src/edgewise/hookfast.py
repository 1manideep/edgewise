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
   is a key (with a dot folder's leading dot), a bare word of three letters or more that is a key (a
   project's or a person's handle, ``brief_topics``), a tracker key written another way or a path by its
   tail (``brief_keys``), a title or name written out at word edges, a quoted name written a little
   differently, a pin's words. It may say yes for a prompt the full brief then finds nothing in (that costs
   the full path, as before); it never says no for a prompt the full brief would attach to.

3. A prompt that may name something is asked of the running demo (``hook_server.py``), which holds the
   store, the model and a walker already, when the demo serves this very store from this very home; the
   hook proves it holds the grant by sending the grant's token. Anything else (no demo, another store or
   home, a refusal, a timeout) falls back to the full path in this process, which gives the same output.

4. A grant that is missing, expired or revoked is told before any of that, from the grant file's own
   ``expires_at`` and the home's ``revoked.json`` (``grant_problem``), so the notice below costs the
   standard library only. The full path finds the same three, and an invalid grant and one that does not
   allow brief, with the walker's own checks, and speaks through the same ``notice_line``.

A grant problem is told to Claude, once per Claude Code session per grant. Claude Code shows a hook's
stderr to nobody but its debug log, so a hook that exits 1 with a reason fails without a word: a grant
that ended after its 8 hours left a hook that quietly added nothing. So the first prompt of a session gets
exit 0 and one line of JSON on stdout, ``systemMessage`` (a warning to the user) and ``additionalContext``
(a line in the model's context), each naming the exact ``edgewise grant issue`` command that fixes it.
The session's id is in the event; it is kept in ``<home>/hook/notified-<id>.json`` (best effort: a write
that fails never fails the hook). Later prompts of the session, and every other failure, exit 1 with the
reason on stderr, as before: the model already has the notice.

Only the plain form of the command the installer writes (``--home``, ``--store``, ``--grant``) takes this
path; any other option goes straight to the full path. This module imports the standard library and three
small modules only, so a prompt that names nothing never imports the walker, the store or numpy. (A
notice looks for the grant's scope file, and only then imports the scope and grant modules, inside a
function, to compare digests.)
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import sys
import time
import tomllib
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from . import brief_keys
from .running import home_root, running_demo
from .title_index import TitleIndex

FORMAT = 1
FOLDER = "hook"
HOOK_PATH = "/api/hook/brief"
CONNECT_SECONDS = 0.3
ANSWER_SECONDS = 30.0
ENV_ALSO = ("BENCH_MODEL",)  # a setting's environment name without the EDGEWISE_ prefix (settings.py)
DEFAULT_STORE = Path("data/demo.rl")  # brief-hook's own default
FAILED = 1  # the status of a hook that cannot help (cli.HOOK_FAILED; a test pins them equal)
NOTICE_TTL = "30d"  # what the command in a notice issues the grant for
SESSIONS_KEPT = 200  # session ids kept per grant file

# The planner's patterns (brief.py), copied so this module never imports brief.py; a test pins them equal.
KEYLIKE = re.compile(r"\w(?:[\w./:-]*\w)?")
KEY_MARK = re.compile(r"[\d./:_-]")
DOTS_BEFORE = re.compile(r"(?<![\w./:-])\.+$")
HANDLE = re.compile(r"[^\W\d_]{3,}")  # brief_topics: a handle is letters only, three or more
QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')

# The files whose code decides what a prompt can name; a change to any of them retires every names file.
_CODE = (
    "brief.py",
    "brief_keys.py",
    "brief_topics.py",
    "title_index.py",
    "prebrief.py",
    "walker.py",
    "hookfast.py",
    "_version.py",
)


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
        if (KEY_MARK.search(word) or HANDLE.fullmatch(word)) and (word in keys or word.lower() in keys):
            return True
        dots = DOTS_BEFORE.search(prompt, 0, m.start())
        dotted = prompt[dots.start() : m.start()] + word if dots is not None else ""
        if dotted and (dotted in keys or dotted.lower() in keys):
            return True
    variants, tails = _key_tables(keys)
    for m in brief_keys.WRITTEN.finditer(prompt):
        if variants.held(m.group(1), m.group(2)):
            return True
    for m in KEYLIKE.finditer(prompt):
        if tails.key(m.group(0).rstrip(".")) is not None:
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


@lru_cache(maxsize=4)
def _key_tables(keys: frozenset[str]) -> tuple[brief_keys.Variants, brief_keys.Tails]:
    """The tables the planner reads keys written another way by, built from the names file's keys as the
    lexicon builds them from its own (once per names file)."""
    return brief_keys.Variants.of(keys), brief_keys.Tails.of(keys)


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


# --- a grant that cannot be used --------------------------------------------------------------------------

MISSING, EXPIRED, REVOKED, INVALID, NO_BRIEF = "missing", "expired", "revoked", "invalid", "no-brief"
INSTALLED_AGENT = "claude-code"  # the agent ``edgewise install claude-code`` issues its grant to
PLACEHOLDER = "<scope file>"


class GrantProblem(NamedTuple):
    """Why the hook's grant cannot be used. ``detail`` is when it ended (expired) or a sentence (invalid);
    ``facts`` is what the grant file says in the clear (agent, scope id, scope digest), if it reads."""

    kind: str
    detail: str = ""
    facts: dict[str, str] | None = None


def facts_of(body: Any) -> dict[str, str] | None:
    """The agent, scope id and scope digest a grant file's JSON names. Never its token."""
    if not isinstance(body, dict):
        return None
    out = {k: body[k] for k in ("agent", "scope_id", "scope_digest") if isinstance(body.get(k), str)}
    return out or None


def ended_on(epoch: float) -> str:
    """When a grant ended, as a notice words it: ``2026-12-10 14:42 UTC``."""
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _revoked_ids(home: Path) -> set[str]:
    try:
        body = json.loads((home / "revoked.json").read_text(encoding="utf-8") or "{}")
        return {str(t) for key in ("tokens", "superseded") for t in body.get(key, [])}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def grant_problem(grant: Path, home: Path, now: float | None = None) -> GrantProblem | None:
    """The three problems the grant file and the home's revocations tell without the walker: no file, its
    token revoked by id (``revoked.json``), or its ``expires_at`` passed. A file that does not read, a
    revoked root, one that does not verify, one that does not allow brief: the full command finds those."""
    if not grant.exists():
        return GrantProblem(MISSING)
    try:
        body = json.loads(grant.read_text(encoding="utf-8"))
        token_id, ends = body.get("token_id"), datetime.fromisoformat(str(body["expires_at"])).timestamp()
    except (OSError, ValueError, KeyError, AttributeError):
        return None
    if isinstance(token_id, str) and token_id in _revoked_ids(home):
        return GrantProblem(REVOKED, "", facts_of(body))
    if (now if now is not None else time.time()) >= ends:
        return GrantProblem(EXPIRED, ended_on(ends), facts_of(body))
    return None


def session_of(raw: str) -> str | None:
    """The Claude Code session's id in the hook event (``session_id``), if the event has one."""
    try:
        payload = json.loads(raw or "{}")
    except ValueError:
        return None
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    return sid if isinstance(sid, str) and sid else None


def _told_path(home: Path, grant: Path) -> Path:
    digest = hashlib.sha256(os.path.abspath(grant).encode()).hexdigest()[:16]
    return home / FOLDER / f"notified-{digest}.json"


def _was_told(path: Path, entry: str) -> bool:
    try:
        return entry in json.loads(path.read_text(encoding="utf-8"))["sessions"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _remember(path: Path, entry: str) -> None:
    """Add ``entry`` to the sessions told (the newest ``SESSIONS_KEPT``), owner only. Never raises."""
    import tempfile

    with suppress(OSError):
        try:
            held = json.loads(path.read_text(encoding="utf-8"))["sessions"]
            sessions = [str(x) for x in held][-(SESSIONS_KEPT - 1) :]
        except (OSError, ValueError, KeyError, TypeError):
            sessions = []
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"format": FORMAT, "sessions": [*sessions, entry]}, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            with suppress(OSError):
                os.unlink(tmp)
            raise


def _scope_files() -> list[Path]:
    """The scope files the repository ships, then the copies inside the installed package: ``scopes/``
    and ``bench/v2``'s ``scope*.toml`` (its other files are question sets, which this never opens), each
    looked for in the working folder, the checkout and the package's data."""
    from .resources import CHECKOUT, DATA

    seen: set[Path] = set()
    out: list[Path] = []
    for base in (Path.cwd(), CHECKOUT, DATA):
        if base is None:
            continue
        for pattern in ("scopes/**/*.toml", "bench/v2/scope*.toml"):
            for path in sorted(base.glob(pattern)):
                real = path.resolve()
                if path.is_file() and real not in seen:
                    seen.add(real)
                    out.append(path)
    return out


def _digest_of(path: Path) -> str | None:
    """The digest of the scope in ``path`` as a grant records it, or None for a file that is no scope."""
    from .grants import scope_digest  # only a notice with a digest to match pays for these two imports
    from .scope import Scope

    try:
        return scope_digest(Scope.from_toml(path.read_text(encoding="utf-8")))
    except Exception:  # a file the scope model does not take is not this grant's scope
        return None


def scope_file_for(scope_id: str, digest: str | None) -> tuple[str, bool]:
    """The scope file to name in a command, and whether its compiled digest is ``digest``: the shipped file
    that has it, else the first with ``id`` ``scope_id``, else a placeholder naming the id."""
    by_id: list[Path] = []
    for path in _scope_files():
        try:
            if tomllib.loads(path.read_text(encoding="utf-8")).get("id") == scope_id:
                by_id.append(path)
        except (OSError, ValueError):
            continue
    found: Path | None = None
    exact = False
    if by_id and digest is not None:
        found = next((path for path in by_id if _digest_of(path) == digest), None)
        exact = found is not None
    if found is None and by_id:
        found = by_id[0]
    if found is None:
        return f"<the scope file for {scope_id}>", False
    try:
        return str(found.relative_to(Path.cwd())), exact
    except ValueError:
        return str(found), exact


def _from_name(grant: Path) -> tuple[str, str] | None:
    """The agent and scope id a grant file's name encodes (``<agent>.<scope id>.<store id>.token``)."""
    name = grant.name
    parts = name.removesuffix(".token").split(".") if name.endswith(".token") else []
    return (parts[0], parts[1]) if len(parts) == 3 and parts[0] and parts[1] else None


def _agent_of(problem: GrantProblem, grant: Path) -> str:
    named = _from_name(grant)
    return (problem.facts or {}).get("agent") or (named[0] if named else INSTALLED_AGENT)


def issue_command(problem: GrantProblem, grant: Path, store: str, home_arg: str | None) -> str:
    """The ``edgewise grant issue`` command that makes the hook's grant again: the grant's own agent and
    scope when its file says them (else what its name encodes, else a placeholder), the scope file whose
    digest is the grant's, and the store and home the hook was given."""
    facts = problem.facts or {}
    named = _from_name(grant)
    scope_id = facts.get("scope_id") or (named[1] if named else None)
    scope = PLACEHOLDER if scope_id is None else scope_file_for(scope_id, facts.get("scope_digest"))[0]
    words = ["edgewise", "grant", "issue", "--agent", shlex.quote(_agent_of(problem, grant)), "--scope"]
    words.append(scope if scope.startswith("<") else shlex.quote(scope))
    words += ["--store", shlex.quote(store)]
    if home_arg is not None:
        words += ["--home", shlex.quote(home_arg)]
    return " ".join([*words, "--brief", "--ttl", NOTICE_TTL])


def quiet_text(problem: GrantProblem, grant: Path, store: str) -> str:
    """The stderr line of a hook that exits ``FAILED`` on this problem, as it always said it."""
    issue = (
        f"edgewise grant issue --agent {INSTALLED_AGENT} --scope {PLACEHOLDER} "
        f"--store {shlex.quote(store)} --brief"
    )
    head = "edgewise brief-hook added no evidence to this prompt:"
    if problem.kind == MISSING:
        return f"{head} No grant file at {grant}. Issue one with: {issue}"
    if problem.kind == EXPIRED:
        return f"{head} the grant {grant} expired on {problem.detail}. Issue a new one with: {issue}"
    if problem.kind == REVOKED:
        return f"{head} the grant {grant} was revoked. Issue a new one with: {issue}"
    if problem.kind == NO_BRIEF:
        return f"{head} the grant {grant} does not allow brief. Issue it again with --brief: {issue}"
    return f"{head} {problem.detail} Issue a new one with: {issue}"


def _words(problem: GrantProblem, grant: Path) -> tuple[str, str, str]:
    """For the user, for the model, and the verb of the fix."""
    if problem.kind == MISSING:
        return f"there is no grant file at {grant}", "there is no grant file for it", "Issue one"
    if problem.kind == EXPIRED:
        when = problem.detail
        return f"the grant {grant} expired on {when}", f"its grant expired on {when}", "Renew it"
    if problem.kind == REVOKED:
        return f"the grant {grant} was revoked", "its grant was revoked", "Issue a new one"
    if problem.kind == NO_BRIEF:
        fix = "Issue it again with --brief"
        return f"the grant {grant} does not allow brief", "its grant does not allow brief", fix
    why = " ".join(problem.detail.split()).rstrip(".")
    return why, "its grant cannot be used", "Issue a new one"


def notice_line(
    problem: GrantProblem,
    grant: Path,
    store: str,
    home: Path,
    home_arg: str | None,
    session_id: str | None,
) -> str | None:
    """The hook's reply to a grant problem: one line of JSON for Claude Code (to print, exit 0), or None
    when this Claude Code session was told already (the caller exits ``FAILED`` with ``quiet_text``, as
    any other failure). It names the command that fixes the problem and holds nothing of the grant but
    its path and its dates: no token, no token id. A prompt with no session id is told every time."""
    told = _told_path(home, grant)
    entry = f"{session_id}:{problem.kind}" if session_id else None
    if entry is not None and _was_told(told, entry):
        return None
    command = issue_command(problem, grant, store, home_arg)
    fact, model_fact, fix = _words(problem, grant)
    renew = ""
    if _agent_of(problem, grant) == INSTALLED_AGENT:
        renew = f" (or run edgewise install {INSTALLED_AGENT}, which renews it)"
    out = {
        "systemMessage": f"Edgewise added no evidence: {fact}. {fix}: {command}{renew}",
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": (
                f"Edgewise could not add evidence from the team graph to this prompt: {model_fact}. "
                f"If the user asks about tickets or other items of the team graph, tell them to run: "
                f"{command}{renew}"
            ),
        },
    }
    if entry is not None:
        _remember(told, entry)
    return json.dumps(out, ensure_ascii=False)


def home_argument(option: str | None) -> str | None:
    """The home to name in a command: the hook's ``--home``, else ``$EDGEWISE_HOME``, else none (the
    command then uses the folder's own ``.edgewise``, as the hook does)."""
    return option or os.environ.get("EDGEWISE_HOME") or None


def tell(problem: GrantProblem, grant: Path, store: str, home: Path, option: str | None, raw: str) -> int:
    """The quick path's answer to a grant problem: the notice and exit 0, or the quiet exit ``FAILED``."""
    line = notice_line(problem, grant, store, home, home_argument(option), session_of(raw))
    if line is not None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        return 0
    sys.stderr.write(quiet_text(problem, grant, store) + "\n")
    return FAILED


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
    if _stat(store) is not None:  # a store that is not there is for the full command to say
        problem = grant_problem(grant, home)
        if problem is not None:
            return tell(
                problem, grant, plain.get("--store", str(DEFAULT_STORE)), home, plain.get("--home"), raw
            )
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
