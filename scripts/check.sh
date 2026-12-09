#!/usr/bin/env bash
# The local check, in place of CI: lint, format, strict types, the lock file, and the fast test tier.
#
#   bash scripts/check.sh
#
# Run it from any folder, in an environment with the dev tools (pip install -e ".[dev]", or
# uv sync --extra dev and then source .venv/bin/activate). PYTHON picks the interpreter (default: python).
# The full suite is plain `pytest`; it is not part of this check because it takes far longer.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Check the code in this checkout, whichever copy of the package is installed.
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
PY=${PYTHON:-python}
began=$(date +%s)

step() {
    local name=$1
    shift
    local t=$(date +%s)
    printf '\n== %s\n' "$name"
    "$@"
    printf -- '   %s: ok in %s s\n' "$name" $(($(date +%s) - t))
}

step "ruff check" "$PY" -m ruff check src tests
step "ruff format --check" "$PY" -m ruff format --check src tests
step "mypy, strict (settings in pyproject.toml)" "$PY" -m mypy
if command -v uv >/dev/null 2>&1; then
    step "uv.lock matches pyproject.toml" uv lock --locked
else
    printf '\n== uv.lock matches pyproject.toml\n   skipped: uv is not installed\n'
fi
step "fast tests: pytest -m \"not slow\"" "$PY" -m pytest -m "not slow" -q

printf '\ncheck passed in %s s\n' $(($(date +%s) - began))
