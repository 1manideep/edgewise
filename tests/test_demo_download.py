"""``edgewise demo --download``: the prebuilt world v2 store, the checks before it is used, the copy the
demo writes to, and the fall back to building it here.

The good asset is a world v2 built with the hashing embedder (a few seconds, offline): the graph digest
does not depend on the vectors, so it passes the same check the released asset does. The pins are
pointed at it, so no test needs the 11 MB release asset or the network."""

from __future__ import annotations

import hashlib
import http.server
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import resources
from edgewise.cli import app
from edgewise.demo import download, firstrun, generate_v2, worlds
from edgewise.demo.worlds import build_v2
from edgewise.model_mirror import FilePin
from tests.conftest import DIMS, ROOT, V2_SCHEMA

BUILT = b"built here"  # what the stand-in for build_v2 leaves behind
NOTHING = "http://127.0.0.1:1/nothing.rl"  # nothing listens on port 1
DIGEST_LINE = "  checking the graph against the digest the repository records..."
GAVE_UP = "Building it on this machine instead."


def _pin_of(path: Path) -> FilePin:
    with path.open("rb") as f:
        return FilePin(download.ASSET, hashlib.file_digest(f, "sha256").hexdigest(), path.stat().st_size)


@pytest.fixture(scope="module")
def asset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """World v2, built as ``edgewise demo`` builds it but with the hashing embedder."""
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    schema = tmp_path_factory.mktemp("schema") / "world-v2.schema.toml"
    schema.write_text(text)
    out = tmp_path_factory.mktemp("asset") / download.ASSET
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(generate_v2, "SCHEMA_FILE", str(schema))
        mp.setattr(resources, "SHIPPED", {p: ROOT / p for p in resources.SHIPPED})
        build_v2(out, lambda line: None)
    return out


@pytest.fixture
def served(asset: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The pins are the asset's; the cache folder is this test's own."""
    monkeypatch.setattr(download, "PIN", _pin_of(asset))
    monkeypatch.setenv("EDGEWISE_WORLDS", str(tmp_path / "cache" / "worlds"))
    monkeypatch.delenv(download.URL_ENV, raising=False)
    return asset


def _run(url: str, out: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[bool, list[str]]:
    monkeypatch.setenv(download.URL_ENV, url)
    said: list[str] = []
    return download.fetch_world(out, said.append), said


@pytest.fixture
def http_server(tmp_path: Path) -> Iterator[Any]:
    """``serve(folder)`` starts a server of that folder and returns its address; all stop at the end."""
    servers: list[http.server.ThreadingHTTPServer] = []

    def serve(folder: Path) -> str:
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a: Any, **k: Any) -> None:
                super().__init__(*a, directory=str(folder), **k)

            def log_message(self, *a: Any) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def test_a_good_asset_over_file_is_used_and_copied(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "data" / "demo-v2.rl"
    ok, said = _run(served.as_uri(), out, monkeypatch)
    assert ok, said
    assert out.read_bytes() == served.read_bytes()
    kept = download.cache_file()
    assert kept.name == f"demo-v2-{download.PIN.sha256[:12]}.rl"
    assert kept.read_bytes() == served.read_bytes()
    assert not kept.samefile(out)
    assert said[0].startswith("Downloading world v2, prebuilt, from the release demo-data-v2-r16 (")
    assert DIGEST_LINE in said
    done = r"Downloaded world v2 in \d+s: .*demo-v2\.rl, \d+ MB\. From now on it starts at once\."
    assert re.fullmatch(done, said[-1])


def test_a_good_asset_over_http_is_used(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, http_server: Any
) -> None:
    out = tmp_path / "demo-v2.rl"
    base = http_server(served.parent)
    ok, said = _run(f"{base}/{served.name}", out, monkeypatch)
    assert ok, said
    assert out.read_bytes() == served.read_bytes()


def test_the_working_copy_may_grow_without_touching_the_kept_download(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "demo-v2.rl"
    assert _run(served.as_uri(), out, monkeypatch)[0]
    with out.open("ab") as f:
        f.write(b"more")
    assert hashlib.sha256(download.cache_file().read_bytes()).hexdigest() == download.PIN.sha256


def test_the_cache_is_reused_with_no_network(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "demo-v2.rl"
    assert _run(served.as_uri(), out, monkeypatch)[0]
    out.unlink()
    ok, said = _run(NOTHING, out, monkeypatch)
    assert ok, said
    assert out.read_bytes() == served.read_bytes()
    assert not any(line.startswith("Downloading") for line in said)
    assert said[0].startswith("  using the download kept in ")


def test_a_kept_download_that_changed_is_fetched_again(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "demo-v2.rl"
    assert _run(served.as_uri(), out, monkeypatch)[0]
    out.unlink()
    with download.cache_file().open("ab") as f:
        f.write(b"x")
    ok, said = _run(served.as_uri(), out, monkeypatch)
    assert ok, said
    assert said[0].startswith("Downloading")
    assert out.read_bytes() == served.read_bytes()


def test_a_wrong_sha_is_refused_and_leaves_nothing(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "srv" / download.ASSET
    bad.parent.mkdir()
    data = bytearray(served.read_bytes())
    data[len(data) // 2] ^= 1  # one bit, same size
    bad.write_bytes(data)
    out = tmp_path / "demo-v2.rl"
    ok, said = _run(bad.as_uri(), out, monkeypatch)
    assert not ok
    assert not out.exists()
    assert list(download.cache_file().parent.iterdir()) == []
    assert said[-1].startswith("Could not download world v2: ")
    assert said[-1].endswith(GAVE_UP)
    assert "sha256" in said[-1]
    assert DIGEST_LINE not in said  # the bytes failed first: the file was never opened


def test_a_wrong_size_is_refused(served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    short = tmp_path / "srv" / download.ASSET
    short.parent.mkdir()
    short.write_bytes(served.read_bytes()[:-1000])
    out = tmp_path / "demo-v2.rl"
    ok, said = _run(short.as_uri(), out, monkeypatch)
    assert not ok
    assert "cut off" in said[-1]
    assert not out.exists()


def test_a_right_sha_with_the_wrong_graph_is_refused_and_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The committed world v1 store, pinned by its own sha256: the bytes pass, the graph does not."""
    v1 = ROOT / "data" / "demo.rl"
    monkeypatch.setattr(download, "PIN", _pin_of(v1))
    monkeypatch.setenv("EDGEWISE_WORLDS", str(tmp_path / "cache" / "worlds"))
    out = tmp_path / "demo-v2.rl"
    ok, said = _run(v1.as_uri(), out, monkeypatch)
    assert not ok
    assert DIGEST_LINE in said
    assert said[-1].startswith("Could not download world v2: ")
    assert said[-1].endswith(GAVE_UP)
    assert not out.exists()
    assert not download.cache_file().exists()


@pytest.mark.parametrize("url", [NOTHING, "file:///no/such/folder/a.rl"])
def test_an_unreachable_url_says_so_in_one_line(
    url: str, served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "demo-v2.rl"
    ok, said = _run(url, out, monkeypatch)
    assert not ok
    assert said[-1].startswith("Could not download world v2: ")
    assert said[-1].endswith(GAVE_UP)
    assert "\n" not in said[-1]
    assert not out.exists()


def test_an_http_error_falls_back(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, http_server: Any
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    ok, said = _run(f"{http_server(empty)}/gone.rl", tmp_path / "demo-v2.rl", monkeypatch)
    assert not ok
    assert "HTTP 404" in said[-1]


def test_an_address_that_is_not_https_http_or_file_falls_back(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ok, said = _run("ftp://example.invalid/a.rl", tmp_path / "demo-v2.rl", monkeypatch)
    assert not ok
    assert download.URL_ENV in said[-1]


def test_the_default_is_the_release_asset() -> None:
    assert download.DEFAULT_URL == (
        "https://github.com/1manideep/edgewise/releases/download/demo-data-v2-r16/demo-v2.rl"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", download.PIN.sha256)
    assert download.PIN.size == 11_309_056  # the 1.6.0 file, compacted (the 1.5.0 one was 46,772,224)


# Through the command ----------------------------------------------------------------------------------


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The demo command with the model, the build, the seeding and the server stood in for. Returns the
    paths the stand-in build was asked to build."""
    asked: list[str] = []

    def fake_build(out: Path, say: Any) -> float:
        asked.append(str(out))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(BUILT)
        return 1.0

    monkeypatch.setattr(firstrun, "model_on_disk", lambda *a, **k: True)
    monkeypatch.setattr(worlds, "build_v2", fake_build)
    monkeypatch.setattr("edgewise.cli._demo_ready", lambda *a, **k: object())
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: None)
    return asked


def _demo(args: list[str], tmp_path: Path) -> Any:
    return CliRunner().invoke(app, ["demo", "--no-open", "--home", str(tmp_path / "home"), *args])


def test_the_flag_downloads_instead_of_building(
    served: Path, builds: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(download.URL_ENV, served.as_uri())
    out = tmp_path / "data" / "demo-v2.rl"
    result = _demo(["--download", "--store", str(out)], tmp_path)
    assert result.exit_code == 0, result.output
    assert builds == []
    assert out.read_bytes() == served.read_bytes()
    assert "Downloaded world v2 in " in result.output
    assert "MCP, scoped" in result.output


def test_an_existing_store_starts_at_once_and_nothing_is_fetched(
    served: Path, builds: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(download.URL_ENV, NOTHING)
    out = tmp_path / "demo-v2.rl"
    out.write_bytes(b"mine")
    result = _demo(["--download", "--store", str(out)], tmp_path)
    assert result.exit_code == 0, result.output
    assert out.read_bytes() == b"mine"
    assert "Download" not in result.output
    assert builds == []


def test_a_failed_download_builds_here_with_one_line_and_no_traceback(
    served: Path, builds: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(download.URL_ENV, NOTHING)
    out = tmp_path / "demo-v2.rl"
    result = _demo(["--download", "--store", str(out)], tmp_path)
    assert result.exit_code == 0, result.output
    assert builds == [str(out)]
    assert out.read_bytes() == BUILT
    lines = [x for x in result.output.splitlines() if x.startswith("Could not download")]
    assert len(lines) == 1
    assert lines[0].endswith(GAVE_UP)
    assert "Traceback" not in result.output
    assert "Built world v2 in " in result.output


def test_without_the_flag_nothing_is_downloaded(
    served: Path, builds: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(download.URL_ENV, served.as_uri())
    out = tmp_path / "demo-v2.rl"
    result = _demo(["--store", str(out)], tmp_path)
    assert result.exit_code == 0, result.output
    assert builds == [str(out)]
    assert "Download" not in result.output
    assert not download.cache_file().exists()


def test_world_v1_with_the_flag_says_it_does_not_apply_and_changes_nothing(
    served: Path, builds: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(download.URL_ENV, served.as_uri())
    before = (ROOT / "data" / "demo.rl").read_bytes()
    result = _demo(["--world", "v1", "--download"], tmp_path)
    assert result.exit_code == 0, result.output
    assert "Downloading applies to world v2 only" in result.output
    assert builds == []
    assert not download.cache_file().exists()
    assert (ROOT / "data" / "demo.rl").read_bytes() == before


# The store a checkout commits -------------------------------------------------------------------------


def test_the_committed_store_is_the_release_asset_byte_for_byte() -> None:
    """data/demo-v2.rl is committed: the same bytes as the release asset, so the demo needs no download."""
    assert download.matches(ROOT / "data" / "demo-v2.rl", download.PIN)


def test_committed_is_the_checkout_path_with_the_pinned_bytes_only(
    served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = tmp_path / "data" / "demo-v2.rl"
    store.parent.mkdir()
    store.write_bytes(served.read_bytes())
    assert download.committed(Path("data/demo-v2.rl"))
    assert download.committed(store)  # the same file, named from the root
    elsewhere = tmp_path / "demo-v2.rl"
    elsewhere.write_bytes(served.read_bytes())
    assert not download.committed(elsewhere)  # a downloaded copy outside a checkout is a working store
    with store.open("ab") as f:
        f.write(b"more")
    assert not download.committed(store)  # a store something wrote to is a working store again


@pytest.mark.parametrize("pristine", [True, False])
def test_the_demo_stores_no_region_in_the_committed_store(
    pristine: bool, served: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from edgewise import cli
    from edgewise.demo import seed
    from edgewise.grants import Home

    monkeypatch.chdir(tmp_path)
    store = Path("data/demo-v2.rl")
    store.parent.mkdir()
    store.write_bytes(served.read_bytes() + (b"" if pristine else b"grown"))
    stored: list[Path] = []
    grant = SimpleNamespace(scope_id="s", store_id="t")
    monkeypatch.setattr(seed, "regions_due", lambda path, folder: [folder])
    monkeypatch.setattr(seed, "store_regions", lambda h, path, folder, due=None: stored.append(path) or [])
    monkeypatch.setattr(seed, "seed", lambda *a, **k: 0)
    monkeypatch.setattr(seed, "ensure_grants", lambda h, path, agents: dict.fromkeys(agents, grant))
    monkeypatch.setattr("edgewise.hosted.host_app", lambda *a, **k: object())
    cli._demo_ready(worlds.V2, store, Home(tmp_path / "home"))
    assert stored == ([] if pristine else [store])
