"""Build the GitHub release that is the embedding model's second route, ready to upload.

    PYTHONPATH=src python scripts/model_mirror.py --out DIR [--from-cache CACHE_DIR]

Edgewise downloads its embedding model from the Hugging Face Hub, and if the Hub fails, the same pinned
files from the release ``model-bge-small-en-v1.5-aa8f8b06`` of this repository (``embed.PINNED``,
``model_mirror.py``). This script makes that release's assets in DIR, which must be new or empty:

- the five files fastembed reads, unchanged: from the Hub at the pinned commit, or copied from a model
  cache (``--from-cache``, the folder that holds ``models--Qdrant--bge-small-en-v1.5-onnx-Q``);
- ``LICENSE``: the MIT licence of BAAI/bge-small-en-v1.5, word for word from FlagEmbedding's LICENSE;
- ``README.md``: where the files come from and how Edgewise checks them;
- ``SHA256SUMS``: the sha256 of every asset, in the format ``sha256sum -c`` reads.

Every model file must match its pinned sha256 and size, or nothing is written. Then it prints the
``gh release create`` command that would publish DIR. It never runs it: publishing is a separate step,
done by hand.
"""

from __future__ import annotations

import argparse
import hashlib
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from edgewise.embed import PINNED
from edgewise.model_mirror import matches

MODEL = "BAAI/bge-small-en-v1.5"
REPO = "1manideep/edgewise"
LICENSE_URL = "https://raw.githubusercontent.com/FlagOpen/FlagEmbedding/master/LICENSE"

# FlagEmbedding's LICENSE, byte for byte (its sha256 is checked below, and was checked against
# LICENSE_URL when this was written). BAAI/bge-small-en-v1.5's model card says MIT and links it; the
# Qdrant port's model card says MIT too.
LICENSE = """MIT License

Copyright (c) 2022 staoxiao

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
LICENSE_SHA256 = "587a673933425dbc36ec61268d3b954051b2d3ef3c9b322ede357976055ffdd5"


def tag() -> str:
    pin = PINNED[MODEL]
    return f"model-{MODEL.split('/')[-1]}-{pin.revision[:8]}"


def readme() -> str:
    pin = PINNED[MODEL]
    rows = "\n".join(f"| `{f.name}` | {f.size} | `{f.sha256}` |" for f in pin.file_pins)
    return f"""# The embedding model Edgewise uses, as a second download route

These files are the local embedding model of [Edgewise](https://github.com/{REPO}), published here so a
machine that cannot reach the Hugging Face Hub can still download it.

## Where they come from

- The model is [{MODEL}](https://huggingface.co/{MODEL}) by BAAI, under the MIT licence
  (its model card; the licence text is in `LICENSE`, from {LICENSE_URL}).
- The files are the quantized ONNX port [{pin.repo}](https://huggingface.co/{pin.repo}) at commit
  `{pin.revision}`, also MIT on its model card. This is the copy fastembed loads.
- They are copied unchanged: each file has the same bytes as on the Hub at that commit.

## How Edgewise checks them

Edgewise downloads the model from the Hub first. Only if that fails does it fetch these files from this
release (or from the address in `EDGEWISE_MODEL_MIRROR`). Every file is checked against the sha256 and
size pinned in Edgewise's source (`src/edgewise/embed.py`) before it is used. A file that does not match
is refused and never loaded.

| File | Bytes | sha256 |
| --- | ---: | --- |
{rows}

`SHA256SUMS` lists the same digests, for `sha256sum -c SHA256SUMS`.
"""


def collect(out: Path, cache: Path | None) -> None:
    """Put the five pinned files in ``out``, from ``cache`` or the Hub, each checked against its pin."""
    pin = PINNED[MODEL]
    if cache is not None:
        source = pin.folder(cache.expanduser())
        for f in pin.file_pins:
            if not (source / f.name).is_file():
                raise SystemExit(f"{source / f.name}: no such file. Is {cache} a model cache folder?")
            shutil.copyfile(source / f.name, out / f.name)
    else:
        from huggingface_hub import hf_hub_download

        with tempfile.TemporaryDirectory() as hub_cache:
            for f in pin.file_pins:
                got = hf_hub_download(pin.repo, f.name, revision=pin.revision, cache_dir=hub_cache)
                shutil.copyfile(got, out / f.name)
    for f in pin.file_pins:
        if not matches(out / f.name, f):
            raise SystemExit(
                f"{out / f.name} does not have the pinned sha256 {f.sha256[:12]} and size {f.size}."
            )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="A new or empty folder for the release assets.")
    ap.add_argument(
        "--from-cache", type=Path, help="Copy the files from this model cache instead of the Hub."
    )
    a = ap.parse_args()
    if hashlib.sha256(LICENSE.encode()).hexdigest() != LICENSE_SHA256:
        raise SystemExit("the LICENSE text in this script is not FlagEmbedding's; it was changed")
    out: Path = a.out.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    try:
        collect(out, a.from_cache)
    except BaseException:
        shutil.rmtree(out)
        raise
    (out / "LICENSE").write_text(LICENSE, encoding="utf-8")
    notes = out / "README.md"
    notes.write_text(readme(), encoding="utf-8")
    pin = PINNED[MODEL]
    names = [*(f.name for f in pin.file_pins), "LICENSE", "README.md"]
    sums = "".join(f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}\n" for n in names)
    (out / "SHA256SUMS").write_text(sums, encoding="utf-8")
    assets = [str(out / n) for n in [*names, "SHA256SUMS"]]
    title = f"Embedding model {MODEL} (Qdrant ONNX port, commit {pin.revision[:8]})"
    command = [
        "gh", "release", "create", tag(), "--repo", REPO, "--title", title, "--notes-file", str(notes),
        *assets,
    ]  # fmt: skip
    print(f"Wrote {len(assets)} assets to {out}, every model file checked against its pin.", file=sys.stderr)
    print("To publish them (needs the repository owner's yes), run:", file=sys.stderr)
    print(shlex.join(command))


if __name__ == "__main__":
    main()
