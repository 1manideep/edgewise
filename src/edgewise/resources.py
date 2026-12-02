"""Files the quick start names by repository path, found again when there is no repository.

The README says ``data/demo.rl`` and ``scopes/open.toml``. In a checkout those are the files in the
working folder. From an installed wheel (``pip install``, ``uvx --from git+...``) the working folder
is anywhere, so the same names resolve to copies shipped inside the package (``edgewise/_data``).
A path that exists is always used as typed: nothing here overrides a file you have.
"""

from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).parent / "_data"

# repository path -> path inside edgewise/_data (see [tool.hatch.build.targets.wheel.force-include])
SHIPPED = {
    Path("data/demo.rl"): DATA / "demo.rl",
    Path("scopes"): DATA / "scopes",
    Path("bench/results"): DATA / "bench" / "results",
    Path("edgewise.schema.toml"): DATA / "edgewise.schema.toml",
    Path("pawl.schema.toml"): DATA / "pawl.schema.toml",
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
    return path
