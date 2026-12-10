# `bash examples/crew-org-chart/run.sh`, timed

Three runs in a row on Dec 10, 2026, on a 16-core Debian 13 VM shared with other jobs, each the wall clock of `bash examples/crew-org-chart/run.sh` from start to exit:

| Run | Load average before | Wall clock | Exit |
|---|---|---|---|
| [run1](run1.log) | 18.63 | 46.6 s | 0 |
| [run2](run2.log) | 12.82 | 46.3 s | 0 |
| [run3](run3.log) | 8.45 | 45.5 s | 0 |

`times.txt` and `load.txt` hold the raw times and `uptime` before and after each run; each `run<N>.log` is everything the run printed, with the bold escapes taken out. The code was `lane-docs2` at `46a927f` merged with `lane-fixes` at `a180f65`, the crew example's fix that makes the Product agent's line print 347 on every build of world v2 (each log's line 152). The store was world v2 as the release `demo-data-v2` ships it, prebuilt and compacted (`demo-v2-compact.rl`, the file `edgewise demo --download` fetches), copied to `data/demo-v2.rl`.

To time it again, after `edgewise demo` has made `data/demo-v2.rl` once, from the repository's root with the virtual environment active:

```bash
time bash examples/crew-org-chart/run.sh
```
