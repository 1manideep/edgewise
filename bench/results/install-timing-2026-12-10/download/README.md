# `edgewise demo --download`, from a fresh clone to the banner

Three runs on Dec 10, 2026, on a 16-core Debian 13 VM, each by `fresh_clone.sh` in this folder:

| Run | Load average before | uv venv | uv pip install -e . | `edgewise demo --download` to the banner | Total | `git status` after |
|---|---|---|---|---|---|---|
| [run1](run1/) | 1.95 | 0.2 s | 3.3 s | 18.0 s | **21.5 s** | empty |
| [run2](run2/) | 4.78 | 0.1 s | 3.4 s | 18.2 s | **21.6 s** | empty |
| [run3](run3/) | 4.13 | 0.1 s | 3.5 s | 18.8 s | **22.4 s** | empty |

Each run clones the repository's HEAD into a new folder, with a new empty `HOME` (no uv cache, no model, no world), and times the README's lines after the clone: `uv venv --python 3.13`, `source .venv/bin/activate`, `uv pip install -e .`, then `edgewise demo --download` until it prints the `MCP, scoped` line. Then it stops the demo with Ctrl+C and runs `git status --porcelain` in the clone. `demo.log` has every line the demo printed, with the seconds since the install ended; `load.txt` has `uptime` before and after.

What the totals leave out, so they are not the time on your machine:

- **The clone.** The repository was cloned from a folder on the same disk.
- **The 47 MB file's trip over the internet.** `fresh_clone.sh` serves the release file from a folder on the same machine (`EDGEWISE_DEMO_V2_URL`), so the download step took under a second. From GitHub it takes as long as your link needs for 47 MB.
- **A Python download.** The VM has Python 3.13, so `uv venv` found it.

The embedding model (64 MiB) and the package's wheels did come over the internet, in each run.

Without `--download` the store is built on the machine. Building it, this VM went from a fresh clone to both MCP links answering in 62.4 s at load 13 and 97.5 s at load 21 on Dec 9 ([the judge path's matrix](../../../../docs/judge-path.md#dec-9-debian-13-python-311-and-313-uv-pip-and-uvx)), and an Apple M2 laptop in 1 min 08 s on Dec 5 ([docs/setup.md](../../../../docs/setup.md#how-long-the-first-run-takes)). Those runs count the clone and end later, when both links have answered the README's question, so they are a longer measure than the totals above.

To run it again, from the repository's root, with `demo-v2-compact.rl` from the release `demo-data-v2` in a folder of its own:

```bash
bash bench/results/install-timing-2026-12-10/download/fresh_clone.sh . <folder with demo-v2-compact.rl> /tmp/timing-run 40
```

It exits 0 when the banner came within 40 s and the clone's status is empty. The three runs above were made with this script, with uv found at a fixed path instead of on the `PATH`.

## Python 3.12 and 3.14

The README says Python 3.11 to 3.14; the runs above and the judge path's matrix used 3.13 and 3.11. Two more runs of this script (uv at a fixed path, as above), on the same VM at 07:14Z, from a clone of lane-docs2 at 2f7f0d8, with `PYV=3.12` and `PYV=3.14`. Only Python 3.13 is installed on the VM, so in these two runs `uv venv` also downloaded the Python.

| Run | Python | Load average before | uv venv (with the Python download) | uv pip install -e . | `edgewise demo --download` to the banner | Total | `git status` after |
|---|---|---|---|---|---|---|---|
| [python-3.12](python-3.12/) | 3.12.16 | 4.11 | 1.4 s | 4.4 s | 20.4 s | **26.1 s** | empty |
| [python-3.14](python-3.14/) | 3.14.10 | 4.39 | 1.3 s | 4.2 s | 20.3 s | **25.8 s** | empty |

`python.txt` in each folder is `python --version` in the new environment.

