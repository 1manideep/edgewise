"""The second route for the embedding model: when the Hub fails, the same pinned files from a mirror.

The mirror is a local web server on 127.0.0.1 (or a file:// folder) that serves the files copied from the
real model cache, so these tests use no network and run in seconds. The Hub is made to fail at once, as a
firewall that refuses it does. Every model cache is a new, empty temporary folder.
"""

from __future__ import annotations

import dataclasses
import shutil
import socket
import threading
import urllib.parse
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from edgewise import embed, model_mirror
from edgewise.demo import firstrun
from edgewise.embed import PINNED, EmbedderUnavailable, FastEmbedder, default_cache_dir, pinned_files
from edgewise.model_mirror import MIRROR_ENV, FilePin, MirrorError, fetch_pinned

MODEL = "BAAI/bge-small-en-v1.5"
PIN = PINNED[MODEL]
# The real model, read from the cache the other model tests use. Never written to.
SOURCE = PIN.folder(default_cache_dir())


def _model_cached() -> bool:
    return all((SOURCE / f.name).is_file() for f in PIN.file_pins)


# A mirror on 127.0.0.1 ------------------------------------------------------------------------------------


class Mirror(ThreadingHTTPServer):
    """Serves the files in ``root`` by name. ``bad`` makes one file arrive wrong: ``flipped`` (one bit
    changed), ``longer`` (more bytes than the file, no length sent), ``says-longer`` (a Content-Length
    above the file's) or ``truncated`` (the right length announced, half the bytes sent)."""

    daemon_threads = True

    def __init__(self, root: Path) -> None:
        super().__init__(("127.0.0.1", 0), _Serve)
        self.root = root
        self.bad: dict[str, str] = {}
        self.asked: list[str] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/model"


class _Serve(BaseHTTPRequestHandler):
    server: Mirror

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        name = urllib.parse.unquote(self.path.removeprefix("/model/"))
        self.server.asked.append(name)
        path = self.server.root / name
        if "/" in name or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        bad = self.server.bad.get(name)
        if bad == "flipped":
            data = data[:-1] + bytes([data[-1] ^ 1])
        self.send_response(200)
        if bad == "says-longer":
            self.send_header("Content-Length", str(len(data) + 1))
        elif bad != "longer":
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            if bad == "truncated":
                self.wfile.write(data[: len(data) // 2])
            elif bad == "longer":
                self.wfile.write(data)
                for _ in range(64):  # 4 MB more than the pin; the client stops after one byte of it
                    self.wfile.write(b"x" * 65536)
            else:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client stopped reading, as it should
        self.close_connection = True


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The five pinned files, copied from the real cache, as a release would hold them."""
    if not _model_cached():
        pytest.skip("the local embedding model is not downloaded yet")
    folder = tmp_path_factory.mktemp("release")
    for f in PIN.file_pins:
        shutil.copyfile(SOURCE / f.name, folder / f.name)
    return folder


@pytest.fixture
def mirror(files: Path) -> Iterator[Mirror]:
    server = Mirror(files)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(5)


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "models"
    monkeypatch.setenv("EDGEWISE_MODEL_CACHE", str(folder))
    monkeypatch.delenv(MIRROR_ENV, raising=False)
    for name in embed.OFFLINE_ENV:
        monkeypatch.delenv(name, raising=False)
    return folder


class Hub:
    """The Hub as a firewall that refuses it leaves it: every call fails at once. Counts the calls."""

    def __init__(self) -> None:
        self.calls = 0

    def refuse(self, *args: object, **kwargs: object) -> None:
        self.calls += 1
        raise httpx.ConnectError("[Errno 111] Connection refused")


@pytest.fixture
def hub_down(monkeypatch: pytest.MonkeyPatch) -> Hub:
    import huggingface_hub

    hub = Hub()
    monkeypatch.setattr(huggingface_hub, "get_hf_file_metadata", hub.refuse)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", hub.refuse)
    return hub


def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the cached model asked the network for something")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def _leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.glob(".*.part")) if folder.is_dir() else []


# The whole route, with the real model -----------------------------------------------------------------------


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_the_hub_fails_the_mirror_serves_and_the_demo_carries_on(
    cache: Path, mirror: Mirror, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MIRROR_ENV, mirror.url)
    said: list[str] = []
    assert firstrun.fetch_model(MODEL, 384, said.append, timeout=120)
    assert hub_down.calls == 1  # the bounded first question, and nothing more
    assert said[0].startswith("Downloading the local embedding model")
    assert said[1] == (
        "The Hugging Face Hub did not answer (ConnectError: [Errno 111] Connection refused). Fetching the "
        f"same pinned files from the mirror in {MIRROR_ENV} (127.0.0.1:{mirror.server_address[1]}) instead."
    )
    assert said[2].startswith("  model ready in ")
    assert len(said) == 3
    assert sorted(mirror.asked) == sorted(f.name for f in PIN.file_pins)
    folder = PIN.folder(cache)
    for f in PIN.file_pins:
        assert model_mirror.matches(folder / f.name, f), f.name
    assert _leftovers(folder) == []
    assert firstrun.model_on_disk()

    # Every later load finds the model on disk: no Hub, no mirror, no network at all.
    _no_network(monkeypatch)
    asked = len(mirror.asked)
    vector = FastEmbedder().embed_query("why is the export blocked")
    assert len(vector) == 384
    assert vector[:3] == pytest.approx([-0.056255, -0.004418, 0.038556], abs=1e-4)  # test_embed's GOLDEN
    assert hub_down.calls == 1
    assert len(mirror.asked) == asked


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_a_file_url_mirror_serves_an_air_gapped_machine(
    cache: Path, files: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MIRROR_ENV, files.as_uri())
    assert pinned_files(PIN, cache) == PIN.folder(cache)
    for f in PIN.file_pins:
        assert model_mirror.matches(PIN.folder(cache) / f.name, f), f.name
    assert hub_down.calls == 1


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_files_that_already_match_are_kept_and_a_wrong_one_is_fetched_again(
    cache: Path, files: Path, mirror: Mirror, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MIRROR_ENV, mirror.url)
    folder = PIN.folder(cache)
    folder.mkdir(parents=True)
    shutil.copyfile(files / PIN.weights, folder / PIN.weights)
    (folder / "config.json").write_text("{}")  # wrong: fetched again
    pinned_files(PIN, cache)
    assert sorted(mirror.asked) == sorted(f.name for f in PIN.file_pins if f.name != PIN.weights)
    for f in PIN.file_pins:
        assert model_mirror.matches(folder / f.name, f), f.name


# Files that arrive wrong never land ---------------------------------------------------------------------


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
@pytest.mark.parametrize(
    ("bad", "said"),
    [
        ("flipped", "does not have the pinned sha256 d241a60d5e8f"),
        ("longer", "sent more than the pinned 711396 bytes"),
        ("says-longer", "is 711397 bytes, more than the pinned 711396"),
        ("truncated", "was cut off after 355698 of its 711396 bytes"),
    ],
)
def test_a_file_that_arrives_wrong_is_refused_and_nothing_is_left_in_place(
    bad: str, said: str, cache: Path, mirror: Mirror, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MIRROR_ENV, mirror.url)
    mirror.bad["tokenizer.json"] = bad
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder().embed_query("x")
    message = str(caught.value)
    assert f"tokenizer.json from {mirror.url}/tokenizer.json {said}" in message
    assert "so it was refused" in message
    folder = PIN.folder(cache)
    assert not (folder / "tokenizer.json").exists()
    assert not (folder / PIN.weights).exists()  # it stopped at the first bad file; the weights come last
    assert _leftovers(folder) == []
    assert not firstrun.model_on_disk()


# Both routes down -----------------------------------------------------------------------------------------


def _dead_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}/model"


def test_both_routes_down_names_both_and_every_way_out(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default second route is the GitHub release; here it points at a closed port."""
    monkeypatch.setitem(PINNED, MODEL, dataclasses.replace(PIN, mirror=_dead_url()))
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder().embed_query("x")
    message = str(caught.value)
    assert "\n" not in message
    assert message.startswith("The local embedding model could not be downloaded by either route. ")
    assert "The Hugging Face Hub failed: ConnectError: [Errno 111] Connection refused." in message
    assert "The GitHub release failed too: special_tokens_map.json could not be fetched from" in message
    for host in (*embed.MODEL_HOSTS, *model_mirror.GITHUB_HOSTS):
        assert host in message, host
    assert MIRROR_ENV in message
    assert "set EDGEWISE_MODEL_CACHE to it" in message
    assert "—" not in message
    assert "--" not in message
    assert _leftovers(PIN.folder(cache)) == []


def test_both_routes_down_leave_no_empty_model_folder(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty model folder would look like a download to anything that checks for the folder."""
    monkeypatch.setenv(MIRROR_ENV, _dead_url())
    with pytest.raises(EmbedderUnavailable):
        FastEmbedder().embed_query("x")
    assert not any(cache.glob("models--*")), sorted(str(p) for p in cache.rglob("*"))


def test_a_failed_fetch_keeps_a_folder_that_was_there(tmp_path: Path) -> None:
    folder = tmp_path / "models--x" / "snapshots" / "abc"
    folder.mkdir(parents=True)
    with pytest.raises(MirrorError):
        fetch_pinned(_dead_url(), [FilePin("config.json", "0" * 64, 10)], folder / "inner")
    assert folder.is_dir()
    assert not (folder / "inner").exists()


@pytest.mark.parametrize("name", embed.OFFLINE_ENV)
def test_offline_set_asks_no_github_release(
    name: str, cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the GitHub release was asked with the Hub client offline")

    monkeypatch.setattr(embed, "fetch_pinned", refuse)
    monkeypatch.setenv(name, "1")
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder().embed_query("x")
    message = str(caught.value)
    assert f"{name} is set, so neither the Hugging Face Hub nor the GitHub release was asked" in message
    assert f"unset {name}" in message
    assert MIRROR_ENV in message  # a way out that keeps the switch on
    assert not any(cache.glob("models--*"))


def test_offline_set_still_uses_a_mirror_named_on_purpose(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def fetch(base: str, pins: object, folder: Path) -> list[str]:
        asked.append(base)
        return []  # fetches nothing, so the load fails after it

    monkeypatch.setattr(embed, "fetch_pinned", fetch)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv(MIRROR_ENV, "file:///srv/model")
    with pytest.raises(EmbedderUnavailable):
        FastEmbedder().embed_query("x")
    assert asked == ["file:///srv/model"]


def test_the_offline_switch_is_read_the_way_the_hub_client_reads_it(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in embed.OFFLINE_ENV:
        monkeypatch.delenv(name, raising=False)
    for value in ("", "0", "false", "no"):
        monkeypatch.setenv("HF_HUB_OFFLINE", value)
        assert embed.offline_switch() == ""
    for value in ("1", "on", "Yes", "TRUE"):
        monkeypatch.setenv("HF_HUB_OFFLINE", value)
        assert embed.offline_switch() == "HF_HUB_OFFLINE"
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    assert embed.offline_switch() == ""  # the Hub client reads only the first one that has a value
    monkeypatch.delenv("HF_HUB_OFFLINE")
    assert embed.offline_switch() == "TRANSFORMERS_OFFLINE"


def test_both_routes_down_with_a_mirror_set_names_that_mirror(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = _dead_url()
    monkeypatch.setenv(MIRROR_ENV, dead)
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder().embed_query("x")
    message = str(caught.value)
    assert f"The mirror in {MIRROR_ENV} ({dead}) failed too:" in message
    assert f"unset {MIRROR_ENV} to use the GitHub release (github.com and " in message
    assert "huggingface.co" in message
    assert "EDGEWISE_MODEL_CACHE" in message


def test_a_mirror_that_is_not_a_web_or_file_address_is_refused(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MIRROR_ENV, "ftp://example.org/model")
    with pytest.raises(EmbedderUnavailable, match=f"{MIRROR_ENV} must be an https://, http:// or file://"):
        FastEmbedder().embed_query("x")


def test_a_pin_without_file_pins_uses_the_hub_only(
    cache: Path, hub_down: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PINNED, MODEL, dataclasses.replace(PIN, file_pins=()))
    with pytest.raises(EmbedderUnavailable, match="downloads once"):
        FastEmbedder().embed_query("x")
    assert hub_down.calls == 1  # snapshot_download only: no first question, and no mirror


def test_the_hub_is_asked_first_with_a_limit(cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Hub that accepts a connection and never answers costs ``HUB_TIMEOUT_SECONDS``, not the run."""
    import huggingface_hub

    asked: list[tuple[str, object]] = []

    def metadata(url: str, timeout: object) -> None:
        asked.append((url, timeout))
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(huggingface_hub, "get_hf_file_metadata", metadata)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", pytest.fail)
    monkeypatch.setitem(PINNED, MODEL, dataclasses.replace(PIN, mirror=_dead_url()))
    with pytest.raises(EmbedderUnavailable, match="The Hugging Face Hub failed: ReadTimeout: timed out"):
        FastEmbedder().embed_query("x")
    url = f"https://huggingface.co/{PIN.repo}/resolve/{PIN.revision}/{PIN.weights}"
    assert asked == [(url, embed.HUB_TIMEOUT_SECONDS)]
    assert embed.HUB_TIMEOUT_SECONDS <= 30


class _Meta:
    def __init__(self, location: str) -> None:
        self.location = location


@pytest.mark.model
@pytest.mark.skipif(not _model_cached(), reason="the local embedding model is not downloaded yet")
def test_a_hub_whose_storage_host_refuses_falls_back_at_once(
    cache: Path, mirror: Mirror, monkeypatch: pytest.MonkeyPatch
) -> None:
    """huggingface.co answers, but the host it sends the bytes to does not. The Hub client would retry
    that for minutes; the first byte, asked with a limit, shows it in one request."""
    import huggingface_hub

    storage = Mirror(Path("/nonexistent"))  # answers every request with 404
    threading.Thread(target=storage.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        monkeypatch.setattr(
            huggingface_hub, "get_hf_file_metadata", lambda url, timeout: _Meta(f"{storage.url}/weights")
        )
        monkeypatch.setattr(huggingface_hub, "snapshot_download", pytest.fail)
        monkeypatch.setenv(MIRROR_ENV, mirror.url)
        said: list[str] = []
        assert firstrun.fetch_model(MODEL, 384, said.append, timeout=120)
    finally:
        storage.shutdown()
        storage.server_close()
    assert storage.asked == ["weights"]
    assert said[1].startswith(
        "The Hugging Face Hub did not answer (its storage host 127.0.0.1 failed with HTTPStatusError: "
        "Client error '404 Not Found'"
    )
    assert firstrun.model_on_disk()


def test_when_the_storage_probe_and_the_mirror_both_fail_the_hub_still_gets_its_try(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe tries one storage host; the Hub client may reach others. So with the mirror down too,
    the Hub's own download still runs, and its failure is in the message."""
    import huggingface_hub

    def refused(url: str, timeout: object) -> _Meta:
        return _Meta(_dead_url() + "/weights")

    tried: list[str] = []

    def snapshot(**kwargs: object) -> str:
        tried.append(str(kwargs["repo_id"]))
        raise OSError("storage refused")

    monkeypatch.setattr(huggingface_hub, "get_hf_file_metadata", refused)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    monkeypatch.setitem(PINNED, MODEL, dataclasses.replace(PIN, mirror=_dead_url()))
    with pytest.raises(EmbedderUnavailable) as caught:
        FastEmbedder().embed_query("x")
    assert tried == [PIN.repo]
    message = str(caught.value)
    assert "The Hugging Face Hub failed: its storage host 127.0.0.1 failed with ConnectError" in message
    assert "and its download then failed with OSError: storage refused." in message
    assert "The GitHub release failed too" in message


# The fetch itself, on tiny files ---------------------------------------------------------------------------


def _tiny(tmp_path: Path) -> tuple[Path, list[FilePin]]:
    import hashlib

    source = tmp_path / "source"
    source.mkdir()
    pins = []
    for name, data in (("a.json", b'{"a": 1}'), ("b.onnx", b"weights" * 100)):
        (source / name).write_bytes(data)
        pins.append(FilePin(name, hashlib.sha256(data).hexdigest(), len(data)))
    return source, pins


def test_two_fetches_at_once_both_land_the_same_checked_files(tmp_path: Path) -> None:
    source, pins = _tiny(tmp_path)
    dest = tmp_path / "dest"
    errors: list[BaseException] = []

    def fetch() -> None:
        try:
            for _ in range(20):
                for p in pins:
                    model_mirror.fetch_one(f"{source.as_uri()}/{p.name}", p, dest / p.name)
        except BaseException as e:  # handed to the test below
            errors.append(e)

    dest.mkdir()
    workers = [threading.Thread(target=fetch) for _ in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(30)
    assert errors == []
    assert all(model_mirror.matches(dest / p.name, p) for p in pins)
    assert _leftovers(dest) == []


def test_a_missing_file_names_the_file_and_leaves_nothing(tmp_path: Path) -> None:
    source, pins = _tiny(tmp_path)
    (source / "b.onnx").unlink()
    dest = tmp_path / "dest"
    with pytest.raises(MirrorError, match=r"b\.onnx could not be fetched from file://"):
        fetch_pinned(source.as_uri(), pins, dest)
    assert sorted(p.name for p in dest.iterdir()) == ["a.json"]  # the file that passed stays
