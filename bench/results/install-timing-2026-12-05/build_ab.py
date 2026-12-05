"""Wall time of ``worlds.build_v2`` (world v2: 6,968 texts embedded, two bench regions, the digest read
back), with the build's vectors embedded ahead on N threads, or N = 0: the path before (no embedding
ahead, the embedder is the model itself). The model must be cached. One build per call:

    PYTHONPATH=src python bench/results/install-timing-2026-12-05/build_ab.py <scratch .rl path> <N>
"""

import sys
import time
from pathlib import Path

from edgewise.demo import worlds

workers = int(sys.argv[2])
if workers == 0:

    class Plain:
        def __init__(self, inner, planned, workers):
            self.inner = inner

        def __enter__(self):
            return self.inner

        def __exit__(self, *exc):
            return None

    worlds.Ahead = Plain
else:
    worlds.embed_workers = lambda: workers
out = Path(sys.argv[1])
out.unlink(missing_ok=True)
started = time.monotonic()
worlds.build_v2(out, lambda line: None)
took = time.monotonic() - started
print(f"{'before' if workers == 0 else 'ahead'} workers={workers} build {took:.1f} s", flush=True)
out.unlink()
