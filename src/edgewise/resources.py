"""Files the quick start names by repository path, found again when there is no repository.

The README says ``data/demo.rl`` and ``scopes/open.toml``, and ``edgewise demo`` builds world v2
from ``world-v2.schema.toml`` and ``bench/v2``'s two scopes. In a checkout those are the files in the
working folder. From an installed wheel (``pip install``, ``uvx --from git+...``) the working folder
is anywhere, so the same names resolve to copies shipped inside the package (``edgewise/_data``). An
editable install (``pip install -e .``) has no such copies: there the names resolve to the checkout's own
files, from any folder.
A path that exists is always used as typed: nothing here overrides a file you have.
"""

from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).parent / "_data"


def _checkout(here: Path) -> Path | None:
    """The checkout this file runs from, in an editable install (``pip install -e .``), else None.

    An editable install imports the package from the checkout's ``src/edgewise``, where there is no
    ``_data``: the checkout itself holds the same files, so they are read there, with no copy to drift.
    A folder counts only if it has a ``pyproject.toml`` and its ``src/edgewise/resources.py`` is this very
    file, so an installed wheel (or a folder that merely holds a pyproject.toml) is never taken for one."""
    here = here.resolve()
    root = here.parents[2]
    mine = root / "src" / "edgewise" / "resources.py"
    if (root / "pyproject.toml").is_file() and mine.is_file() and mine.resolve() == here:
        return root
    return None


CHECKOUT = _checkout(Path(__file__))

# repository path -> path inside edgewise/_data (see [tool.hatch.build.targets.wheel.force-include])
SHIPPED = {
    Path("data/demo.rl"): DATA / "demo.rl",
    Path("scopes"): DATA / "scopes",
    Path("bench/results"): DATA / "bench" / "results",
    Path("edgewise.schema.toml"): DATA / "edgewise.schema.toml",
    Path("pawl.schema.toml"): DATA / "pawl.schema.toml",
    # World v2 is built on first use (demo/worlds.py): its schema, its two scopes, and the digest it
    # must read back as.
    Path("world-v2.schema.toml"): DATA / "world-v2.schema.toml",
    Path("bench/v2/scope-open.toml"): DATA / "bench" / "v2" / "scope-open.toml",
    Path("bench/v2/scope-crew.toml"): DATA / "bench" / "v2" / "scope-crew.toml",
    Path("data/demo-v2-graph/README.md"): DATA / "demo-v2-graph" / "README.md",
}


def shipped(path: Path) -> Path:
    """``path`` as typed if it exists here, else its copy inside the package, else ``path`` unchanged."""
    if path.exists() or path.is_absolute():
        return path
    for repo_path, packaged in SHIPPED.items():
        if path == repo_path or repo_path in path.parents:
            candidate = packaged / path.relative_to(repo_path)
            if candidate.exists():
                return candidate
            if CHECKOUT is not None and (CHECKOUT / path).exists():
                return CHECKOUT / path
    return path
