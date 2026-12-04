"""Tests for vm/edgewise-fetch-secret with the network replaced: the value lands in a mode-600 file owned by
the named user, is never printed, and bad values or answers are refused without writing anything.

    python3 deploy/gcp/tests/test-fetch-secret.py
"""

from __future__ import annotations

import base64
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pwd
import stat
import sys
import tempfile
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "vm" / "edgewise-fetch-secret"
loader = importlib.machinery.SourceFileLoader("fetch_secret", str(SCRIPT))
spec = importlib.util.spec_from_loader("fetch_secret", loader)
assert spec is not None
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)

SECRET_VALUE = "sk-test-0123456789-not-a-real-key"  # noqa: S105
me = pwd.getpwuid(os.getuid()).pw_name
passed = failed = 0


def check(what: str, ok: bool) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  ok    {what}")
    else:
        failed += 1
        print(f"  FAIL  {what}")


def fake_get(payload: str, calls: list[str]):  # type: ignore[no-untyped-def]
    def get(url: str, headers: dict[str, str], timeout: float = 10.0) -> bytes:
        calls.append(url)
        if url.endswith("/project/project-id"):
            return b"edgewise-demo"
        if url.endswith("/token"):
            return json.dumps({"access_token": "tok"}).encode()
        assert headers.get("Authorization") == "Bearer tok"
        return json.dumps({"payload": {"data": base64.b64encode(payload.encode()).decode()}}).encode()

    return get


def run(argv: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            module.main(["edgewise-fetch-secret", *argv])
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue() + err.getvalue()


with tempfile.TemporaryDirectory() as tmp:
    target = Path(tmp) / "run" / "secrets.env"
    calls: list[str] = []
    module.get = fake_get(SECRET_VALUE + "\n", calls)
    code, said = run(["edgewise-api-key", str(target), "ANTHROPIC_API_KEY", me])
    check("a good secret is written (exit 0)", code == 0)
    check("the file holds NAME=value", target.read_text() == f"ANTHROPIC_API_KEY={SECRET_VALUE}\n")
    check("the file is mode 600", stat.S_IMODE(target.stat().st_mode) == 0o600)
    check("the file belongs to the named user", target.stat().st_uid == os.getuid())
    check("the value is never printed", SECRET_VALUE not in said)
    check(
        "it asked for the latest version of that one secret",
        any("/secrets/edgewise-api-key/versions/latest:access" in c for c in calls),
    )
    check("no temporary file is left behind", [p.name for p in target.parent.iterdir()] == ["secrets.env"])

    other = Path(tmp) / "other.env"
    for label, value in [
        ("an empty value", ""),
        ("a value with a newline inside", "a\nb"),
        ("a quote in the value", 'a"b'),
    ]:
        module.get = fake_get(value, [])
        code, said = run(["edgewise-api-key", str(other), "ANTHROPIC_API_KEY", me])
        check(f"{label} is refused and nothing is written", code == 1 and not other.exists())

    def http_error(url: str, headers: dict[str, str], timeout: float = 10.0) -> bytes:
        raise urllib.error.HTTPError(url, 403, "denied", {}, None)  # type: ignore[arg-type]

    module.get = http_error
    code, said = run(["edgewise-api-key", str(other), "ANTHROPIC_API_KEY", me])
    check(
        "a 403 from Secret Manager fails with its code and writes nothing",
        code == 1 and "403" in said and not other.exists(),
    )
    check("an odd secret name is refused", run(["bad name;", str(other), "K", me])[0] == 1)
    check(
        "an unknown user is refused", run(["edgewise-api-key", str(other), "K", "no-such-user-xyz"])[0] == 1
    )

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
