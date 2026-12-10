"""``edgewise install claude-code``: both MCP links and the brief hook in Claude Code, in one command.

It does what docs/setup.md used to ask for by hand: issues the ``claude-code`` grant that allows ``brief``,
adds the two links (``edgewise-scoped`` and ``edgewise-open``) with Claude Code's own CLI, and merges a
``UserPromptSubmit`` hook into ``<project>/.claude/settings.local.json``. Run again, it ends in the same
place: the links point at ``--url``, there is one hook entry, the grant is renewed.

The grant is issued from the crew region that the demo's ``/mcp/scoped`` link serves
(``bench/v2/scope-crew.toml``), so the hook and that link see the same items. Without ``--url`` the links
point at the demo running on this home (its ``demo.json``, running.py), else at the default port.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn

import typer

from .grants import GrantError, Home, grant_for_store, save_grant
from .ratchet import NarrowingError
from .region import RegionError
from .resources import shipped
from .running import record_path, running_demo
from .scope import Scope, ScopeError
from .store import Store, StoreError

install_app = typer.Typer(no_args_is_help=True, help="Add Edgewise to an AI client in one command.")

AGENT = "claude-code"
LINKS = {"edgewise-scoped": "/mcp/scoped", "edgewise-open": "/mcp/open"}
HOOK_EVENT = "UserPromptSubmit"
DEFAULT_URL = "http://127.0.0.1:7470"
DEFAULT_GRANT_SCOPE = Path("bench/v2/scope-crew.toml")  # the region of the demo's /mcp/scoped (worlds.V2)
CLAUDE_TIMEOUT = 120.0


class InstallError(Exception):
    """One sentence for the owner."""


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


# --- the edgewise command the hook runs ---------------------------------------------------------------------


def edgewise_command() -> list[str]:
    """The words that run this ``edgewise``, every path absolute: the running script, else the one on PATH,
    else this Python with ``-m edgewise``."""
    argv0 = Path(sys.argv[0]) if sys.argv and sys.argv[0] else None
    if argv0 is not None and argv0.name in ("edgewise", "edgewise.exe") and argv0.is_file():
        return [os.path.abspath(argv0)]
    found = shutil.which("edgewise")
    if found:
        return [os.path.abspath(found)]
    return [os.path.abspath(sys.executable), "-m", "edgewise"]


def is_our_hook(command: object) -> bool:
    """Whether a hook command runs ``brief-hook`` from an ``edgewise`` executable (or ``-m edgewise``)."""
    if not isinstance(command, str):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words or "brief-hook" not in words:
        return False
    return Path(words[0]).name in ("edgewise", "edgewise.exe") or words[1:3] == ["-m", "edgewise"]


# --- JSON files: read whole, merge, write atomically --------------------------------------------------------


def read_json_object(path: Path) -> dict[str, Any]:
    """The file's JSON object, or ``{}`` when there is no file. A file that is not a JSON object is an error
    that names it: it is never overwritten."""
    if not path.exists():
        return {}
    left = "so it was left as it is. Fix or move it, then run this again."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise InstallError(f"{path} is not valid JSON, {left}") from e
    if not isinstance(data, dict):
        raise InstallError(f"{path} is not a JSON object, {left}")
    return data


def render_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Write beside ``path`` and ``os.replace`` it in: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(render_json(data))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def _wrong(path: Path, what: str, kind: str) -> InstallError:
    return InstallError(f'{path} has a "{what}" that is not {kind}, so it was left as it is.')


def hook_entries(settings: dict[str, Any], path: Path) -> list[Any]:
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        raise _wrong(path, "hooks", "an object")
    entries = hooks.get(HOOK_EVENT, [])
    if not isinstance(entries, list):
        raise _wrong(path, f"hooks.{HOOK_EVENT}", "a list")
    return entries


def _without_ours(entries: list[Any]) -> tuple[list[Any], bool]:
    """``entries`` without our hook commands (an entry that held others keeps them), and whether any went."""
    kept: list[Any] = []
    found = False
    for entry in entries:
        inner = entry.get("hooks") if isinstance(entry, dict) else None
        if isinstance(inner, list):
            rest = [h for h in inner if not (isinstance(h, dict) and is_our_hook(h.get("command")))]
            if len(rest) != len(inner):
                found = True
                if rest:
                    kept.append({**entry, "hooks": rest})
                continue
        kept.append(entry)
    return kept, found


def with_hook(settings: dict[str, Any], command: str, path: Path) -> dict[str, Any]:
    """``settings`` with our one hook entry added last; ours from before are dropped, all else is kept."""
    kept, _ = _without_ours(hook_entries(settings, path))
    kept.append({"hooks": [{"type": "command", "command": command}]})
    return {**settings, "hooks": {**settings.get("hooks", {}), HOOK_EVENT: kept}}


def without_hook(settings: dict[str, Any], path: Path) -> tuple[dict[str, Any], bool]:
    """``settings`` without our hook entry, and whether there was one. Containers that empty go too."""
    kept, found = _without_ours(hook_entries(settings, path))
    if not found:
        return settings, False
    hooks = {k: v for k, v in settings.get("hooks", {}).items() if k != HOOK_EVENT}
    if kept:
        hooks[HOOK_EVENT] = kept
    out = {k: v for k, v in settings.items() if k != "hooks"}
    if hooks:
        out["hooks"] = hooks
    return out, True


def with_mcp_servers(mcp: dict[str, Any], servers: dict[str, str], path: Path) -> dict[str, Any]:
    current = mcp.get("mcpServers", {})
    if not isinstance(current, dict):
        raise _wrong(path, "mcpServers", "an object")
    added = {name: {"type": "http", "url": url} for name, url in servers.items()}
    return {**mcp, "mcpServers": {**current, **added}}


def with_approved(settings: dict[str, Any], names: list[str], path: Path) -> dict[str, Any]:
    current = settings.get("enabledMcpjsonServers", [])
    if not isinstance(current, list):
        raise _wrong(path, "enabledMcpjsonServers", "a list")
    return {**settings, "enabledMcpjsonServers": [*current, *[n for n in names if n not in current]]}


def without_mcp_servers(
    mcp: dict[str, Any], settings: dict[str, Any], names: list[str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    servers = mcp.get("mcpServers")
    if isinstance(servers, dict):
        mcp = {**mcp, "mcpServers": {k: v for k, v in servers.items() if k not in names}}
    enabled = settings.get("enabledMcpjsonServers")
    if isinstance(enabled, list):
        settings = {**settings, "enabledMcpjsonServers": [n for n in enabled if n not in names]}
    return mcp, settings


# --- Claude Code's own CLI ---------------------------------------------------------------------------------


def run_claude(claude: str, args: list[str], cwd: Path) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603 - the program comes from PATH; the arguments are ours
            [claude, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise InstallError(f"Could not run {claude}: {e}.") from e
    return done.returncode, (done.stdout + done.stderr).strip()


def _first_line(text: str) -> str:
    return text.splitlines()[0] if text.strip() else "no message"


def add_link(claude: str, scope: str, name: str, url: str, cwd: Path) -> Literal["added", "updated"]:
    """Add ``name``; when Claude Code says it exists, remove it and add it again, so it ends at ``url``."""
    add = ["mcp", "add", "--transport", "http", "--scope", scope, name, url]
    code, out = run_claude(claude, add, cwd)
    if code == 0:
        return "added"
    if "already exists" not in out.lower():
        raise InstallError(f"claude mcp add {name} failed: {_first_line(out)}")
    code, out = run_claude(claude, ["mcp", "remove", "--scope", scope, name], cwd)
    if code != 0:
        raise InstallError(f"claude mcp remove {name} failed: {_first_line(out)}")
    code, out = run_claude(claude, add, cwd)
    if code != 0:
        raise InstallError(f"claude mcp add {name} failed: {_first_line(out)}")
    return "updated"


def remove_link(claude: str, scope: str, name: str, cwd: Path) -> bool:
    """Whether ``name`` was there to remove."""
    code, out = run_claude(claude, ["mcp", "remove", "--scope", scope, name], cwd)
    if code == 0:
        return True
    if "no mcp server found" in out.lower() or "not found" in out.lower():
        return False
    raise InstallError(f"claude mcp remove {name} failed: {_first_line(out)}")


# --- the command --------------------------------------------------------------------------------------------


def _say(text: str) -> None:
    typer.echo(text)


def _indent(text: str) -> str:
    return "\n".join("        " + line for line in text.rstrip("\n").splitlines())


@install_app.command("claude-code")
def install_claude_code(
    url: Annotated[
        str | None,
        typer.Option(
            help="Where the Edgewise server answers (default: the demo running on this home, else "
            f"{DEFAULT_URL})."
        ),
    ] = None,
    scope: Annotated[
        str, typer.Option(help="Claude Code's config scope for the links: local, user or project.")
    ] = "local",
    store: Annotated[
        Path | None, typer.Option(help="The .rl store (default: the demo world's, built by edgewise demo).")
    ] = None,
    grant_scope: Annotated[
        Path, typer.Option(help="The scope file the claude-code grant is issued from.")
    ] = DEFAULT_GRANT_SCOPE,
    ttl: Annotated[str, typer.Option(help="How long the grant lasts, like 30d.")] = "30d",
    home: Annotated[
        Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
    ] = None,
    project: Annotated[
        Path | None, typer.Option(help="The folder Claude Code runs in (default: this folder).")
    ] = None,
    no_hook: Annotated[
        bool, typer.Option("--no-hook", help="Add the links only, not the brief hook.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print what would run and be written; change nothing.")
    ] = False,
    remove: Annotated[
        bool, typer.Option("--remove", help="Undo: remove both links and the hook. The grant is left.")
    ] = False,
) -> None:
    """Add both MCP links and the brief hook to Claude Code: one grant, two links, one hook. Run it from
    the folder where edgewise demo ran. Run again, it updates in place."""
    if scope not in ("local", "user", "project"):
        raise typer.BadParameter("use local, user or project", param_hint="--scope")
    try:
        if remove:
            _remove(scope, project, home, dry_run)
        else:
            _install(url, scope, store, grant_scope, ttl, home, project, no_hook, dry_run)
    except InstallError as e:
        _fail(str(e))


def _project(project: Path | None) -> Path:
    root = (project or Path.cwd()).expanduser().resolve()
    if not root.is_dir():
        raise InstallError(f"The project folder {root} does not exist.")
    return root


def _links_url(url: str | None, h: Home) -> tuple[str, str | None]:
    """Where the links point: ``--url`` as given, else the demo running on this home, else the default
    port; and the running demo's store, when that is where the links point."""
    if url is not None:
        return url.rstrip("/"), None
    demo = running_demo(h.root)
    if demo is not None:
        _say(f"demo    running on {demo.url} (process {demo.pid}), as {record_path(h.root)} records")
        return demo.url, demo.store
    _say(
        f"demo    none is running on {h.root}, so the links point at {DEFAULT_URL}; "
        "give --url if the server listens elsewhere."
    )
    return DEFAULT_URL, None


def _install(
    url: str | None,
    scope: str,
    store: Path | None,
    grant_scope: Path,
    ttl: str,
    home: Path | None,
    project: Path | None,
    no_hook: bool,
    dry_run: bool,
) -> None:
    from .cli import _busy, _locked, parse_ttl
    from .demo.worlds import V2, store_path

    root = _project(project)
    h = Home(Path(os.path.abspath(Home(home).root)))
    settings_path = root / ".claude" / "settings.local.json"
    mcp_path = root / ".mcp.json"
    claude = shutil.which("claude")
    url, demo_store = _links_url(url, h)
    links = {name: url + path for name, path in LINKS.items()}

    # The store: as given, else the one the running demo serves, else the demo world's.
    if store is None and demo_store is not None and Path(demo_store).is_file():
        store = Path(demo_store)
    store_file = Path(os.path.abspath(shipped(store) if store is not None else store_path(V2)))
    if not store_file.is_file():
        raise InstallError(
            f"There is no store at {store_file}: run edgewise demo once first, it builds the world "
            "(or give the store with --store)."
        )
    seconds = parse_ttl(ttl)
    scope_file = shipped(grant_scope)
    if not scope_file.is_file():
        raise InstallError(f"There is no scope file at {grant_scope}.")

    # Check every file before anything changes: one that is not JSON stops the run, untouched.
    settings = read_json_object(settings_path)
    mcp = read_json_object(mcp_path) if claude is None else {}
    if not no_hook:
        hook_entries(settings, settings_path)
    if claude is None:
        with_mcp_servers(mcp, links, mcp_path)
        with_approved(settings, list(links), settings_path)

    # The grant.
    try:
        scope_id = Scope.from_toml(scope_file.read_text(encoding="utf-8")).id
        with Store.open(store_file, read_only=True) as st:
            store_id = str(st.meta.store_id)
        grant_file = h.grant_path(AGENT, scope_id, store_id)
    except (GrantError, ScopeError, StoreError, OSError, ValueError) as e:
        raise InstallError(str(e)) from e
    if dry_run:
        _say(f"grant   would issue or renew {AGENT} from {scope_file.name} for {ttl}: {grant_file}")
    else:
        try:
            grant = grant_for_store(
                h, store_file, agent=AGENT, scope_path=scope_file, ttl_seconds=seconds, brief=True, save=False
            )
            replaced = save_grant(h, grant)
        except (GrantError, ScopeError, StoreError, RegionError, NarrowingError, OSError) as e:
            if _locked(e):
                raise InstallError(
                    _busy(store_file, f"the first grant on {scope_file.name} (its region is stored once)")
                ) from e
            raise InstallError(str(e)) from e
        expires = datetime.fromtimestamp(grant.expires_at, UTC).replace(microsecond=0).isoformat()
        _say(f"grant   {AGENT} may call brief until {expires}: {grant_file}")
        if replaced is not None:
            _say(f"        revoked {replaced}, the token this grant replaces")

    # The links.
    if claude is not None:
        for name, link in links.items():
            if dry_run:
                _say(f"link    would run: claude mcp add --transport http --scope {scope} {name} {link}")
            else:
                verb = add_link(claude, scope, name, link, root)
                _say(f"link    {verb} {name} -> {link} (claude mcp, {scope} scope)")
    else:
        mcp_new = with_mcp_servers(mcp, links, mcp_path)
        settings = with_approved(settings, list(links), settings_path)
        if dry_run:
            _say(f"link    Claude Code's CLI (claude) was not found; would write {mcp_path}:")
            _say(_indent(render_json(mcp_new)))
        else:
            write_json(mcp_path, mcp_new)
            _say(
                f"link    Claude Code's CLI (claude) was not found, so the links are in {mcp_path}, "
                f"approved in {settings_path}: {', '.join(links)}"
            )

    # The hook.
    wrote_settings = claude is None  # the approval above
    if no_hook:
        _say("hook    skipped (--no-hook)")
    else:
        words = edgewise_command()
        command = shlex.join(
            [
                *words,
                "brief-hook",
                "--home",
                str(h.root),
                "--store",
                str(store_file),
                "--grant",
                str(grant_file),
            ]
        )
        settings = with_hook(settings, command, settings_path)
        wrote_settings = True
        if dry_run:
            _say(f"hook    would write {settings_path}:")
            _say(_indent(render_json(settings)))
        else:
            _say(f"hook    {HOOK_EVENT} in {settings_path}: {command}")
        if any("/archive-v0/" in w for w in words):
            _say(
                "        This hook points into uvx's cache, which `uv cache clean` removes. For a lasting "
                "command run `uv tool install edgewise`, then this again."
            )
    if wrote_settings and not dry_run:
        write_json(settings_path, settings)

    if dry_run:
        _say("dry run: nothing was changed and no grant was issued.")
        return
    _say("")
    _say(f"Next, in {root}:")
    _say(
        '  claude -p "Using edgewise-scoped, which tickets is QRY-49 blocked by?" '
        '--allowedTools "mcp__edgewise-scoped"'
    )
    if not no_hook:
        _say("The hook adds the brief to a prompt that names an item, like QRY-49, before the model starts.")
    _say("To undo: edgewise install claude-code --remove (the grant stays: edgewise grant revoke ends it).")


def _remove(scope: str, project: Path | None, home: Path | None, dry_run: bool) -> None:
    root = _project(project)
    h = Home(Path(os.path.abspath(Home(home).root)))
    settings_path = root / ".claude" / "settings.local.json"
    mcp_path = root / ".mcp.json"
    claude = shutil.which("claude")
    settings = read_json_object(settings_path)
    new_settings, had_hook = without_hook(settings, settings_path)
    mcp = read_json_object(mcp_path) if claude is None else {}
    if claude is not None:
        for name in LINKS:
            if dry_run:
                _say(f"link    would run: claude mcp remove --scope {scope} {name}")
            elif remove_link(claude, scope, name, root):
                _say(f"link    removed {name} (claude mcp, {scope} scope)")
            else:
                _say(f"link    {name} was not there")
    else:
        new_mcp, new_settings = without_mcp_servers(mcp, new_settings, list(LINKS))
        if dry_run:
            _say(f"link    Claude Code's CLI (claude) was not found; would take both links out of {mcp_path}")
        else:
            if mcp_path.exists() and new_mcp != mcp:
                write_json(mcp_path, new_mcp)
            _say(f"link    Claude Code's CLI (claude) was not found; took both links out of {mcp_path}")
    if dry_run:
        _say(f"hook    would {'remove our entry from' if had_hook else 'leave'} {settings_path}")
        _say("dry run: nothing was changed.")
        return
    if new_settings != settings:
        write_json(settings_path, new_settings)
    _say(f"hook    {'removed from' if had_hook else 'none in'} {settings_path}")
    _say(
        f"The grant is left in {h.root / 'grants'}. To end it: edgewise grant list, then "
        "edgewise grant revoke <token id>."
    )
