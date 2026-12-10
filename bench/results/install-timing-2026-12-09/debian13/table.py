"""Print the Dec 9 Debian 13 timing table (Markdown) from the run JSONs in this folder.

    python3 bench/results/install-timing-2026-12-09/debian13/table.py

Columns as in the Dec 5 table of docs/judge-path.md. "Start, model" runs from `edgewise demo` starting to
the embedding model being ready; "Build" to the world being built (with its size); "Seed" to the two demo
walks; "Regions" to the stored regions; "Serve" to both MCP links answering. "Install" is everything
between the clone and `edgewise demo` (venv and package install). Seconds, one run each.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
ORDER = (
    "readme-3.13-cold",
    "readme-3.13-warm",
    "uv-3.11-cold",
    "uv-3.11-warm",
    "pip-3.13-cold",
    "pip-3.13-warm",
    "pip-3.11-cold",
    "pip-3.11-warm",
    "readme-3.13-cold-relate-cli",
    "readme-3.13-warm-relate-cli",
    "readme-3.13-again",
)


def first_at(console: list[dict], pattern: str) -> tuple[float, str]:
    for c in console:
        first = c["phase"].startswith(("demo, first run", "demo: first run"))
        if first and re.search(pattern, c["line"].strip()):
            return c["t"], c["line"].strip()
    raise SystemExit(f"no console line matches {pattern!r}")


def row(name: str) -> str:
    d = json.loads((HERE / f"{name}.json").read_text())
    phases = {p["phase"]: p for p in d["phases"]}
    clone = phases["git clone"]["seconds"]
    install = sum(
        p["seconds"] for p in d["phases"] if p["phase"] != "git clone" and not p["phase"].startswith("demo")
    )
    links = phases["demo: first run, until both MCP links answered"]
    probe = links["probe"]
    assert probe["scoped"]["blocked_by"] == ["QRY-112", "TLY-7"], probe
    assert probe["open"]["blocked_by"] == ["LDR-13", "QRY-112", "TLY-7"], probe
    console = d["console"]
    model, _ = first_at(console, r"^World v2 is not built")  # printed once the model is ready
    built, line = first_at(console, r"^Built world")
    size = re.search(r"(\d+) MB", line)
    seeded, _ = first_at(console, r"demo agents walked")
    regions, _ = first_at(console, r"^Stored the regions")
    again = phases.get("demo: second run, until both MCP links answered")
    cells = [
        name,
        f"`{d['commit'][:7]}`",
        d["venv_python"].removeprefix("Python "),
        d["phases"][0]["load_before"].split(",")[0],
        f"{clone:.1f}",
        f"{install:.1f}",
        f"{model:.1f}",
        f"{built - model:.1f} ({size.group(1) if size else '?'} MB)",
        f"{seeded - built:.1f}",
        f"{regions - seeded:.1f}",
        f"{links['seconds'] - regions:.1f}",
        f"**{d['total_seconds_to_first_mcp_answer']:.1f}**",
        f"{again['seconds']:.1f}" if again else "",
    ]
    return "| " + " | ".join(cells) + " |"


def main() -> None:
    print(
        "| Run | Code | Python | Load | Clone | Install | Start, model | Build | Seed | Regions | Serve "
        "| **Total** | Second start |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for name in ORDER:
        print(row(name))


if __name__ == "__main__":
    main()
