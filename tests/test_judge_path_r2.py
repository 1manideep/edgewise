"""The judge path, round 2: what a judge met following the README from a fresh clone, each fixed.

1. ``grant issue ... --brief`` while ``edgewise demo`` runs (the README's own order) works: the demo stores
   the regions of ``scopes/v2`` before it serves. A grant that would still have to write says so in one
   sentence, and so do ``region add``, ``region refresh`` and ``rules apply``.
2. ``brief-hook`` that cannot help never blocks the prompt: its reason on stderr, exit 1 (Claude Code: 0
   adds stdout to the context, 2 blocks the prompt). The one exception is a grant that is missing, expired,
   revoked, invalid or does not allow brief: the first prompt of a Claude Code session gets exit 0 and a JSON
   notice, and the rest of the session the exit 1 above (tests/test_hook_notice.py has the notice itself).
3. ``edgewise demo`` from any folder, in an editable install: the quick start's repository paths resolve to
   the checkout's own files. A file that is nowhere is one sentence, not a traceback.
4. The suite fetches the model before any test decides to skip; offline, those tests say why.
5. The download's messages name every host a firewall must allow.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Home, Store, region, resources
from edgewise.cli import app
from edgewise.demo import firstrun
from edgewise.embed import MODEL_HOSTS, EmbedderUnavailable, FastEmbedder, hosts_to_allow
from edgewise.grants import grant_for_store
from tests.conftest import ROOT, SCOPES
from tests.test_cli_life import T5, write_rules

V2_SCOPES = ROOT / "scopes" / "v2"


def cli(*args: str, stdin: str | None = None) -> tuple[int, str, str]:
    """Run ``edgewise`` in this process: exit code, stdout, stderr."""
    out = CliRunner().invoke(app, list(args), input=stdin)
    if out.exception is not None and not isinstance(out.exception, SystemExit):
        raise out.exception
    return out.exit_code, out.stdout, out.stderr


@contextmanager
def held(store: Path) -> Iterator[None]:
    """``store`` open in another process, as a running server holds it once its first call opened it."""
    code = (
        "import sys; from edgewise.store import Store; s = Store.open(sys.argv[1], read_only=True); "
        "print('open', flush=True); sys.stdin.read()"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(store)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "open"
        yield
    finally:
        assert child.stdin is not None
        child.stdin.close()
        child.wait(timeout=30)


def one_sentence(text: str) -> str:
    line = text.strip()
    assert "\n" not in line, line
    assert "Traceback" not in line, line
    assert "storage locked" not in line, line
    return line


@pytest.fixture
def v2(v2_store_path: Path, tmp_path: Path) -> Path:
    """A fresh copy of world v2 (hashed vectors) holding only the regions the world is built with."""
    path = tmp_path / "data" / "demo-v2.rl"
    path.parent.mkdir()
    shutil.copyfile(v2_store_path, path)
    return path


# 1. grant issue --brief while the demo runs ----------------------------------------------------------------


def test_grant_issue_brief_works_while_the_demo_serves_in_the_readmes_order(
    v2: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    home = tmp_path / ".edgewise"
    served: list[object] = []
    monkeypatch.setattr(uvicorn, "run", lambda app_, **kw: served.append(app_))
    code, _, err = cli("demo", "--store", str(v2), "--home", str(home), "--no-open")
    assert code == 0, err
    assert served, "the demo reached its server"
    assert "so grant issue on them works while the demo runs" in err
    with held(v2):  # the demo's server, after its first MCP call
        code, out, err = cli(
            "grant", "issue", "--agent", "claude-code", "--scope", str(V2_SCOPES / "claude-code.toml"),
            "--store", str(v2), "--home", str(home), "--brief", "--ttl", "30d",
        )  # fmt: skip
        assert code == 0, err
        assert "tools  find, walk, path, answer, why, brief" in out
        grant = next((home / "grants").glob("claude-code.claude-code.*.token"))
        code, out, err = cli(
            "brief-hook", "--store", str(v2), "--home", str(home), "--grant", str(grant),
            stdin=json.dumps({"prompt": "What fixes QRY-49?"}),
        )  # fmt: skip
        assert code == 0, err
        assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    # A second start stores nothing, and says nothing about it.
    code, _, err = cli("demo", "--store", str(v2), "--home", str(home), "--no-open")
    assert code == 0, err
    assert "Stored the regions" not in err


def test_every_scope_the_readme_grants_from_is_stored_by_the_demo(v2: Path, tmp_path: Path) -> None:
    from edgewise.demo.seed import store_regions

    with Store.open(v2, read_only=True) as st:
        before = {r.id.split("@")[0] for r in region.all_regions(st)}
    wrote = store_regions(Home(tmp_path / "h"), v2, V2_SCOPES)
    with Store.open(v2, read_only=True) as st:
        after = {r.id.split("@")[0] for r in region.all_regions(st)}
    assert {p.stem for p in V2_SCOPES.glob("*.toml")} <= after
    assert len(wrote) == len(after - before) > 0
    assert store_regions(Home(tmp_path / "h"), v2, V2_SCOPES) == []  # a later run writes nothing


def test_a_grant_that_must_still_write_says_what_to_do_in_one_sentence(v2: Path, tmp_path: Path) -> None:
    scope = tmp_path / "narrow.toml"
    scope.write_text((V2_SCOPES / "claude-code.toml").read_text().replace("depth = 2", "depth = 1", 1))
    with held(v2):
        code, _, err = cli(
            "grant", "issue", "--agent", "x", "--scope", str(scope), "--store", str(v2),
            "--home", str(tmp_path / "h"), "--brief",
        )  # fmt: skip
    assert code == 1
    line = one_sentence(err)
    assert line.startswith("A running Edgewise server (edgewise demo, serve, host or ui) has ")
    assert "the first grant on narrow.toml" in line
    assert "stop that server (Ctrl+C), run this command again, then start the server again." in line


@pytest.mark.parametrize("command", ["add", "refresh"])
def test_region_add_and_refresh_on_a_held_store_say_what_to_do(
    v2: Path, tmp_path: Path, command: str
) -> None:
    scope = str(V2_SCOPES / "claude.toml")
    with held(v2):
        code, _, err = cli("region", command, scope, "--store", str(v2), "--home", str(tmp_path / "h"))
    assert code == 1
    assert f"and region {command} must write to it" in one_sentence(err)


def test_rules_apply_on_a_held_store_names_both_ways_on(store_path: Path, tmp_path: Path) -> None:
    store = tmp_path / "w.rl"
    shutil.copyfile(store_path, store)
    home = tmp_path / "home"
    write_rules(home, store, f"private id {T5}\n")
    with held(store):
        code, _, err = cli("rules", "apply", "--store", str(store), "--home", str(home))
    assert code == 1
    line = one_sentence(err)
    assert "and rules apply (its fences live in the store) must write to it" in line
    assert line.endswith("or, if that server is edgewise ui, apply the same text on its Rules page.")
    code, out, err = cli("rules", "apply", "--store", str(store), "--home", str(home))
    assert code == 0, err  # the lock was the only thing in the way
    assert "fences written: 1" in out


# 2. brief-hook: errors never reach the model and never block the prompt --------------------------------


EVENT = json.dumps({"prompt": "What blocks the CSV export?"})
# A prompt of a Claude Code session that was told about its grant already: the failure is quiet again.
TOLD = json.dumps({"prompt": "What blocks the CSV export?", "session_id": "s-1"})


def told_once(*args: str) -> None:
    """Run the hook once as the first prompt of session ``s-1``: it tells Claude (exit 0, JSON on stdout)."""
    code, out, err = cli(*args, stdin=TOLD)
    assert (code, err) == (0, "")
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


def assert_hook_failed(code: int, out: str, err: str, *expected: str) -> None:
    assert code == 1  # Claude Code: a non-blocking error, shown to the user only
    assert out == ""  # nothing that could be added to the model's context
    line = one_sentence(err)
    assert line.startswith("edgewise brief-hook added no evidence to this prompt: ")
    for text in expected:
        assert text in line


def test_brief_hook_with_no_grant_file_fails_on_stderr_without_blocking(
    store_path: Path, tmp_path: Path
) -> None:
    missing = tmp_path / "grants" / "claude-code.token"
    args = ("brief-hook", "--store", str(store_path), "--grant", str(missing), "--home", str(tmp_path / "h"))
    told_once(*args)
    code, out, err = cli(*args, stdin=TOLD)  # the session has the notice: quiet, as it always was
    assert_hook_failed(code, out, err, "No grant file at", f"--store {store_path} --brief")


def test_brief_hook_with_a_grant_that_does_not_allow_brief_says_so(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    g = grant_for_store(home, store_path, agent="a", scope_path=SCOPES / "open.toml", ttl_seconds=600)
    file = home.grant_path(g.agent, g.scope_id, g.store_id)
    args = ("brief-hook", "--store", str(store_path), "--grant", str(file), "--home", str(home.root))
    told_once(*args)
    code, out, err = cli(*args, stdin=TOLD)
    assert_hook_failed(code, out, err, "does not allow brief", "Issue it again with --brief")


def test_brief_hook_with_no_store_or_no_grant_option_fails_the_same_way(tmp_path: Path) -> None:
    none = str(tmp_path / "none.rl")
    code, out, err = cli("brief-hook", "--store", none, "--grant", "g.token", stdin=EVENT)
    assert_hook_failed(code, out, err, "there is no store at", "--store")
    code, out, err = cli("brief-hook", "--store", none, stdin=EVENT)
    assert_hook_failed(code, out, err, "no --grant was given")


@pytest.mark.parametrize("argv", [["--no-such-option"], ["--store"], ["--as-of", "x", "extra"]])
def test_a_mistyped_brief_hook_command_never_exits_2_which_would_block_the_prompt(argv: list[str]) -> None:
    code, out, _ = cli("brief-hook", *argv, stdin=EVENT)
    assert code == 1
    assert out == ""


def test_brief_hook_that_works_still_answers_on_stdout_with_exit_0(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    open_ = SCOPES / "open.toml"
    g = grant_for_store(home, store_path, agent="a", scope_path=open_, ttl_seconds=600, brief=True)
    file = home.grant_path(g.agent, g.scope_id, g.store_id)
    code, out, err = cli(
        "brief-hook", "--store", str(store_path), "--grant", str(file), "--home", str(home.root),
        stdin=json.dumps({"prompt": "What blocks ATL-1?"}),
    )  # fmt: skip
    assert (code, err) == (0, "")
    assert "additionalContext" in json.loads(out)["hookSpecificOutput"]


def test_other_commands_keep_exit_2_for_a_usage_error() -> None:
    assert cli("grant", "issue", "--no-such-option")[0] == 2


# 3. edgewise demo from any folder, in an editable install ------------------------------------------------


def test_from_an_empty_folder_every_quick_start_path_is_the_checkouts_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert resources.CHECKOUT == ROOT  # these tests import the package from the checkout, as -e does
    for repo_path in resources.SHIPPED:
        found = resources.shipped(repo_path)
        assert found == ROOT / repo_path, repo_path  # the file itself: no copy that could drift
        assert found.exists(), repo_path
    assert resources.shipped(Path("scopes/v2/claude-code.toml")) == V2_SCOPES / "claude-code.toml"
    assert resources.shipped(Path("README.md")) == Path("README.md")  # only the quick start's names


def test_an_installed_wheel_is_never_taken_for_a_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "venv" / "lib" / "python3.13" / "site-packages" / "edgewise"
    site.mkdir(parents=True)
    installed = site / "resources.py"
    installed.write_text(Path(resources.__file__).read_text())
    assert resources._checkout(installed) is None
    # Nothing then resolves outside the package: a name the package does not ship stays as typed.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resources, "CHECKOUT", None)
    name = Path("bench/v2/scope-open.toml")
    monkeypatch.setattr(resources, "SHIPPED", {name: site / "_data" / "scope-open.toml"})
    assert resources.shipped(name) == name


def test_a_folder_with_a_pyproject_is_not_a_checkout_unless_it_holds_this_file(tmp_path: Path) -> None:
    other = tmp_path / "project"
    (other / "src" / "edgewise").mkdir(parents=True)
    (other / "pyproject.toml").write_text('[project]\nname = "edgewise"\n')
    lookalike = other / "src" / "edgewise" / "resources.py"
    lookalike.write_text(Path(resources.__file__).read_text())
    # Its own resources.py is this layout: it counts for itself, never for a file elsewhere.
    assert resources._checkout(lookalike) == other.resolve()
    assert resources._checkout(Path(resources.__file__)) == ROOT
    stray = tmp_path / "elsewhere" / "pkg" / "resources.py"
    stray.parent.mkdir(parents=True)
    stray.write_text("")
    (tmp_path / "pyproject.toml").write_text("")
    assert resources._checkout(stray) is None  # a pyproject.toml two levels up is not enough


def test_a_demo_file_that_is_nowhere_is_one_sentence_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resources, "CHECKOUT", None)  # as a package that ships nothing would
    monkeypatch.setattr(resources, "DATA", tmp_path / "no-data")
    monkeypatch.setattr(
        resources, "SHIPPED", {k: tmp_path / "no-data" / k for k in resources.SHIPPED}, raising=True
    )
    monkeypatch.setenv("EDGEWISE_WORLDS", str(tmp_path / "worlds"))
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", str(tmp_path / "empty-cache"))
    code, _, err = cli("demo", "--no-open", "--home", str(tmp_path / "h"))
    assert code == 1
    line = one_sentence(err)
    assert line.startswith("edgewise demo cannot find world-v2.schema.toml, which it is built from: ")
    assert "run it from the folder you cloned" in line


# 4. The model is fetched before collection; offline, the skips say why ------------------------------------


def test_offline_the_model_tests_skip_with_a_reason_that_names_the_network(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "EDGEWISE_MODEL_CACHE": str(tmp_path / "empty-cache"),
        "HF_ENDPOINT": "http://127.0.0.1:9",  # nothing listens there: a network that reaches no host
        "EDGEWISE_MODEL_MIRROR": "http://127.0.0.1:9",  # and the second route, the GitHub release, too
        "PYTHONPATH": str(ROOT / "src"),
    }
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "tests/test_embed.py"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stdout[-2000:]
    skips = [line for line in done.stdout.splitlines() if line.startswith("SKIPPED")]
    assert len(skips) == 2, done.stdout[-2000:]
    for line in skips:
        assert "the embedding model could not be downloaded before the run" in line
        assert "it needs a network that reaches huggingface.co and the hosts" in line


# 5. The hosts a firewall must allow ------------------------------------------------------------------------


def test_the_timeout_and_the_unavailable_messages_name_every_model_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert set(MODEL_HOSTS) == {
        "huggingface.co",
        "cdn-lfs.huggingface.co",
        "us.aws.cdn.hf.co",
        "us.gcp.cdn.hf.co",
        "cas-server.xethub.hf.co",
        "cas-bridge.xethub.hf.co",
        "transfer.xethub.hf.co",
    }
    timeout = firstrun._timeout_message(180)
    assert "\n" not in timeout
    for host in MODEL_HOSTS:
        assert host in timeout

    def offline(*args: object, **kwargs: object) -> Path:
        raise OSError("no network")

    monkeypatch.setattr("edgewise.embed.pinned_files", offline)
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder(cache_dir=tmp_path / "cache").embed_query("edgewise")
    assert hosts_to_allow() in str(caught.value)
