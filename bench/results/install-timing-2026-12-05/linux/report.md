# README "Try it" on Linux, word for word (commit 7a7ea66)

This run was at `7a7ea66`, the code before the store-open and model-load cuts that followed it on the
same day. The Mac numbers it is set beside are the Dec 5 Mac run in this folder's parent
([../](../command.txt)), at the same code.

## Verdict
The four README lines work on Linux with no change and no missing system package. Cold, from a clone to
both MCP links answering: 54.9 s and 54.3 s (uv fetches Python 3.13), 52.9 s (Python 3.13 already on the
machine). A second start: 11.0 s to both links (5.8 s to the UI). Each number is one run.

## Machine (one machine, one network)
- A cloud virtual machine: Debian GNU/Linux 13 (trixie), kernel 6.12 x86_64
- glibc 2.41 (the README needs 2.28 or newer)
- system `python3` 3.13.5, so two modes below
- 16 vCPU, 62 GiB RAM, load average 0.1 at the start of each run, a datacenter network, a network disk
- uv 0.13.13, installed into its own virtual environment first (3.5 to 3.7 s; not one of the README's lines)

## What was run and how
Every run: a new, empty `HOME` (its own uv cache, pip cache, uv-managed Pythons and model cache, no
virtual environment), with `UV_CACHE_DIR`, `XDG_CACHE_HOME`, `EDGEWISE_HOME` and `EDGEWISE_MODEL_CACHE`
all inside it, and `PATH` = uv's folder plus the system folders. The runner is the repository's own
`scripts/time_first_run.py --installer readme`: it reads the bash block under "## Try it" and runs each
line in a new bash that has sourced `.venv/bin/activate`; the demo phase ends when both MCP links have
answered "which tickets block QRY-49?" through the virtual environment's own MCP client. The one change to
the script, in a copy on the machine, set the variables above.

The README's lines, as run:
```
git clone https://github.com/1manideep/edgewise && cd edgewise     # changed, see below
uv venv --python 3.13 && source .venv/bin/activate
uv pip install -e .
edgewise demo
```
The one change to the lines: the clone came from a local bare repository made from a git bundle of
`7a7ea66` (18 MB). A local clone took 1.3 s; a clone from GitHub is bound by the network and will take
longer, so the clone time here is a floor.

Two modes, because the machine has Python 3.13 already:
- **managed**: `UV_PYTHON_PREFERENCE=only-managed`, so uv ignores the system 3.13 and fetches CPython
  3.13.18 (34 MiB), as on a machine with no Python 3.13 (Ubuntu 22.04 or 24.04, a Mac with 3.9). This is
  the run to set beside the Mac's.
- **system**: no override; uv uses the system Python 3.13.5, as on Debian 13.

## Times
The phases, the steps inside the demo and the pip run are in [table.md](table.md).

The build's digest check passed on Linux x86_64 with ONNX Runtime 1.32.0 ("Built world v2 in 23s:
data/demo-v2.rl, 127 MB"). Both links gave the README's answers: scoped QRY-112 and TLY-7; open adds
LDR-13.

## What a judge sees
- The scoped link at this commit offers five tools: answer, find, path, walk, why (no `brief`, so the
  timer asked none). One more call through each link: `walk` on Ticket:QRY-49 returned 11 links on scoped
  and 12 on open (the extra one is `<-BLOCKS- Ticket:LDR-13`); `path` QRY-49 to LDR-13 on open returns the
  one-hop chain, and on scoped answers "Unknown node id 'Ticket:LDR-13'. Use an id returned earlier in this
  session.", which names nothing of the private project. 1.7 to 2.5 s each.
- `edgewise who-can-see --store data/demo-v2.rl Ticket:LDR-13`: "seen by 1 region. v2-open@b76e7a643162
  (grants: demo (active)): every Ticket."; `Project:LDR` the same. `Ticket:QRY-49`: 5 regions, among them
  v2-crew (grant demo-scoped) and v2-open. About 2.3 s per call.

## What a Linux judge would hit
- No warning, no error, no missing system package, nothing compiled: all 62 packages were prebuilt
  manylinux x86_64 wheels (the largest: onnxruntime 26.5 MiB, numpy 15 MiB, relate-db 10.5 MiB). The
  demo printed no warning.
- uv's Python download: 34 MiB, 0.8 s here. The model: 5 files, about 3 s, 65 MB on disk.
- No browser on a server: the timer passes `--no-open`; plain `edgewise demo` prints the address.
- Seeding (9.8 s) and storing the regions (3.4 s) took about twice the Mac's time; the build was about
  25% faster. Both are CPU work in one process, so a laptop with fewer fast cores will sit nearer the
  Mac's numbers. The network was a datacenter's; a home network adds time to the roughly 100 MB of
  wheels, Python and model.
- Disk after one run: 548 MB of `HOME` (uv cache 354 MB, Python 111 MB, model 65 MB) plus the clone's
  150 MB `data` folder.
- The runs' `timing.json` say "home: reused (warm)" because the timer was given `--home`; each `HOME`
  was new and empty (Python, wheels and model were downloaded and the world built in every run).

## Not tested
musl (Alpine; unsupported, as the README says), aarch64 Linux, an Ubuntu image (the 2.28 glibc floor was
not exercised: this machine has 2.41), WSL.
