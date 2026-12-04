"""Download Stack Exchange data dumps (one 7z file per site) from the Internet Archive.

    python scripts/realdata/stackexchange_fetch.py --out RAW_DIR softwareengineering dba security ...
    python scripts/realdata/stackexchange_fetch.py --list

The dumps are published by Stack Exchange at https://archive.org/details/stackexchange under CC BY-SA
(the license of every post is in its ContentLicense field). A site name is the part of its domain before
".stackexchange.com", or the whole domain for the others ("serverfault", "askubuntu", "superuser",
"mathoverflow.net", "stackoverflow"). The Internet Archive serves a single connection slowly, so each file
is fetched in parallel byte ranges and its MD5 is checked against the archive's own listing. Files already
present with the right MD5 are kept. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ITEM = "stackexchange"
LISTING = f"https://archive.org/metadata/{ITEM}"
DOWNLOAD = f"https://archive.org/download/{ITEM}/"
PARTS = 12


def _context() -> ssl.SSLContext:
    cafile = "/etc/ssl/cert.pem"  # python.org builds on macOS ship without a CA bundle
    return ssl.create_default_context(cafile=cafile if os.path.exists(cafile) else None)


def archive_name(site: str) -> str:
    """The file name of a site's dump: ``dba`` is ``dba.stackexchange.com.7z``."""
    if "." in site:
        return site + ".7z"
    if site in {"serverfault", "askubuntu", "superuser", "stackoverflow"}:
        return f"{site}.com.7z"
    return f"{site}.stackexchange.com.7z"


def listing(ctx: ssl.SSLContext) -> dict[str, Any]:
    with urllib.request.urlopen(LISTING, timeout=120, context=ctx) as r:  # noqa: S310
        data: dict[str, Any] = json.load(r)
    return data


def _range(url: str, first: int, last: int, ctx: ssl.SSLContext) -> bytes:
    for attempt in range(8):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={first}-{last}"})  # noqa: S310
            with urllib.request.urlopen(req, timeout=120, context=ctx) as r:  # noqa: S310
                data: bytes = r.read()
            if len(data) == last - first + 1:
                return data
        except OSError:
            pass
        time.sleep(2 + attempt)
    raise RuntimeError(f"bytes {first}-{last} of {url} would not download")


def md5_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(name: str, entry: dict[str, Any], out: Path, ctx: ssl.SSLContext) -> dict[str, Any]:
    target = out / name
    size, md5 = int(entry["size"]), entry["md5"]
    if target.exists() and target.stat().st_size == size and md5_file(target) == md5:
        print(f"{name}: already here", file=sys.stderr)
    else:
        url = DOWNLOAD + name
        chunk = -(-size // PARTS)
        spans = [(i * chunk, min(size, (i + 1) * chunk) - 1) for i in range(PARTS) if i * chunk < size]
        with ThreadPoolExecutor(max_workers=PARTS) as pool:
            parts = list(pool.map(lambda s: _range(url, s[0], s[1], ctx), spans))
        tmp = target.with_suffix(".part")
        with tmp.open("wb") as f:
            for blob in parts:
                f.write(blob)
        del parts
        if md5_file(tmp) != md5:
            tmp.unlink()
            raise RuntimeError(f"{name}: the MD5 does not match the archive's listing")
        tmp.replace(target)
        print(f"{name}: {size / 1e6:.0f} MB, MD5 ok", file=sys.stderr)
    return {"file": name, "bytes": size, "md5": md5, "source_mtime": entry.get("mtime")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("sites", nargs="*", help="site names, e.g. dba security workplace")
    parser.add_argument("--out", type=Path, help="folder for the .7z files")
    parser.add_argument("--list", action="store_true", help="list the sites and their sizes, then stop")
    args = parser.parse_args(argv)
    ctx = _context()
    meta = listing(ctx)
    files = {f["name"]: f for f in meta["files"] if f["name"].endswith(".7z")}
    if args.list:
        for name, f in sorted(files.items(), key=lambda kv: -int(kv[1]["size"])):
            print(f"{int(f['size']) / 1e6:8.0f} MB  {name.removesuffix('.7z')}")
        return 0
    if not args.sites or args.out is None:
        parser.error("give --out and at least one site (or --list)")
    args.out.mkdir(parents=True, exist_ok=True)
    got = []
    for site in args.sites:
        name = archive_name(site)
        if name not in files:
            parser.error(f"{name} is not in the Internet Archive listing")
        got.append(fetch(name, files[name], args.out, ctx))
    manifest = {
        "source": f"https://archive.org/details/{ITEM}",
        "license": "CC BY-SA (per post, see ContentLicense)",
        "listing_updated": meta.get("item_last_updated"),
        "retrieved_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "files": got,
    }
    (args.out / "fetch-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
