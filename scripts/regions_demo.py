"""The regions demo: world v2 with three agents in their own regions, a few recorded walks, and the UI.

    python scripts/regions_demo.py [--home .edgewise/regions] [--port 8900] [--fresh]

On first run (or with --fresh) it copies data/demo-v2.rl into the home folder, writes each agent's
region into that copy (the shipped store is never changed), issues a grant and a private link per agent
from scopes/v2, and walks the agents' questions by hand. Then it serves the UI. Each agent's private
link is written to links.txt in the home folder, never printed. Build the store first with:
edgewise demo generate --world v2 --out data/demo-v2.rl
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ("claude-code", "chatgpt", "gemini")
WALKS = {"claude-code": ["q10", "q03", "q13"], "chatgpt": ["q14"]}


def setup(home_dir: Path, store_src: Path, scopes: Path, port: int) -> Path:
    from edgewise import Home
    from edgewise.demo.questions import load_questions
    from edgewise.demo.seed import walk
    from edgewise.grants import grant_for_store
    from edgewise.mcp_server import Links
    from edgewise.walker import Edgewise

    if home_dir.exists():
        shutil.rmtree(home_dir)
    home_dir.mkdir(parents=True)
    store = home_dir / "world.rl"
    shutil.copy(store_src, store)
    home = Home(home_dir / "home")
    links = Links(home)
    questions = {q.id: q for q in load_questions()}
    lines = []
    for agent in AGENTS:
        grant = grant_for_store(
            home, store, agent=agent, scope_path=scopes / f"{agent}.toml", ttl_seconds=30 * 86400
        )
        secret = links.add(home.grant_path(agent, grant.scope_id, grant.store_id))
        lines.append(f"{agent} http://127.0.0.1:{port}/v/{secret}/")
        with Edgewise.open(store, grant=grant, home=home) as ew:
            for qid in WALKS.get(agent, []):
                walk(ew, questions[qid])
    (home_dir / "links.txt").write_text("\n".join(lines) + "\n")
    return store


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", type=Path, default=ROOT / ".edgewise" / "regions")
    p.add_argument("--store", type=Path, default=ROOT / "data" / "demo-v2.rl")
    p.add_argument("--port", type=int, default=8900)
    p.add_argument("--fresh", action="store_true", help="Start over: new copy, new grants, new walks.")
    args = p.parse_args()
    scopes = ROOT / "scopes" / "v2"
    store = args.home / "world.rl"
    if args.fresh or not store.is_file():
        if not args.store.is_file():
            build = "edgewise demo generate --world v2"
            print(f"{args.store}: no such store. Build it with: {build}", file=sys.stderr)
            return 1
        store = setup(args.home, args.store, scopes, args.port)
        print(f"Set up {', '.join(AGENTS)}; private links in {args.home / 'links.txt'}", file=sys.stderr)

    import uvicorn

    from edgewise import Home
    from edgewise.ui_api import build_app

    print(f"Edgewise UI on http://127.0.0.1:{args.port}  (Ctrl+C to stop)", file=sys.stderr)
    app = build_app(store, Home(args.home / "home"), scope_dir=scopes)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
