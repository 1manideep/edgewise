# Linux, README "Try it", commit 7a7ea66: the numbers

Seconds, one run per column. m1 and m2: uv fetches Python 3.13 (`UV_PYTHON_PREFERENCE=only-managed`);
s1: uv uses the system Python 3.13.5. The Mac column is `after-readme-word-for-word-cold` in this folder's
parent, at the same code. How the runs were made: [report.md](report.md).

| Phase | Mac | m1 | m2 | s1 | Second start (m1) |
|---|---|---|---|---|---|
| git clone | 2.2 | 1.3 | 1.3 | 1.3 | |
| `uv venv --python 3.13` (and fetch Python) | 2.7 | 1.2 | 1.1 | 0.2 | |
| `uv pip install -e .` | 8.2 | 4.1 | 4.1 | 3.3 | |
| `edgewise demo`, to the UI answering | | 43.9 | 43.5 | 43.7 | 5.8 |
| `edgewise demo`, to both MCP links answering | | 48.3 | 47.8 | 48.1 | 11.0 |
| **Total, clone to both links** | **67.8** | **54.9** | **54.3** | **52.9** | |

Inside the demo, read off its console:

| Step | Mac | m1 | m2 | s1 |
|---|---|---|---|---|
| Start and the local model (64 MB download) | 13.9 | 5.2 | 5.3 | 4.9 |
| Build world v2 (6,968 texts embedded, digest checked) | 30.2 | 23.0 | 22.3 | 22.9 |
| Seed: two demo agents walk 6 questions | 4.9 | 9.8 | 9.8 | 9.9 |
| Store the regions of 7 scopes | 1.7 | 3.4 | 3.4 | 3.5 |
| Serve, to the printed address | 3.9 | 2.4 | 2.4 | 2.4 |
| Both links answering (find and walk on each) | | 4.4 | 4.3 | 4.4 |

The README's pip lines (p1, a new `HOME`, system Python 3.13.5): clone 1.3, venv 2.2, `pip install -e .`
21.6, `edgewise demo` to both links 46.6, **total 71.7**.
