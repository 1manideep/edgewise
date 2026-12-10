"""Check the prompt hook's quick path against the full brief on a large corpus of prompts.

The quick path (src/edgewise/hookfast.py ``may_name``) must never say "names nothing" for a prompt the full
brief attaches to (``prebrief.names_an_item(brief_once(...))``). This builds prompts from every key and
every title or name of a grant's region, each in a varied sentence (lower case, quoted, punctuated,
written a little differently inside quotes), plus coding prompts that name nothing, runs both on each, and
counts. It exits 1 on any prompt the quick path would skip that the full brief attaches to.

    python scripts/hook_prefilter_check.py --store data/demo-v2.rl --scope bench/v2/scope-crew.toml

It works in a throwaway home (a new grant, its receipts), so nothing is written to yours. The store must
already hold the scope's region (``edgewise demo`` stores it at its first start).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
from pathlib import Path

from edgewise.grants import Home, grant_for_store
from edgewise.hookfast import Names, may_name
from edgewise.prebrief import brief_once, names_an_item, region_names
from edgewise.title_index import TitleIndex
from edgewise.walker import Edgewise

KEY_FORMS = (
    "which tickets is {k} blocked by?",
    "Fix the flaky test for {k} and check what blocks it",
    "what about {lk}",
    "Look at ({k}), then review the diff.",
    "{k}: who owns it?",
    "is {k}.",
    "Compare {k} with the release notes",
    "Please summarise {k}'s history",
)
TITLE_FORMS = (
    "Tell me about {t}",
    "What blocks {t}?",
    "the {lt} issue keeps coming back",
    'Status of "{t}" please',
    'Status of "{wt}" please',
    "{T}!",
    "Before I start: {t}, what decided it?",
    "Who reported {t}",
)
NOISE = (
    "Refactor src/report_filter.py",
    "Add a retry with backoff to the HTTP client",
    "Why does the test suite take so long on CI?",
    "Rename the variable tmp to buffer in utils.py",
    "Write a docstring for parse_args",
    "Bump the version to 2.4.1 and update the changelog",
    "Fix the off-by-one in the pagination helper",
    "Make the login form accessible to screen readers",
    "Explain what this regex does: ^[a-z0-9_-]{3,16}$",
    "Can you run the linter and fix what it finds?",
    "Port the cron job from bash to Python 3.13",
    "Split the 400-line function in server/app.py into smaller ones",
    "Add type hints to models/user.py",
    "Why is memory growing in the worker after 2h?",
    "Delete the unused imports across the repo",
    "Update the README badge for the new CI",
    "Use pathlib instead of os.path in scripts/build.py",
    "Check PR #482 for style issues",
    "Profile the startup and tell me what is slow",
    "Migrate the settings from YAML to TOML",
)
NOISE_WORDS = (
    "cache", "buffer", "parser", "token", "stream", "retry", "socket", "timeout", "handler", "config",
    "schema", "queue", "worker", "build", "deploy", "commit", "branch", "merge", "rebase", "lint", "format",
    "docstring", "import", "module", "function", "class", "method",
)  # fmt: skip


def wobble(title: str, rng: random.Random) -> str:
    """The title written a little differently: case, punctuation and spacing changed."""
    words = title.split()
    out = [w.upper() if rng.random() < 0.3 else w.capitalize() for w in words]
    return (rng.choice([", ", "  ", " - ", " "])).join(out) + rng.choice(["", "!", "."])


def corpus(keys: list[str], titles: list[str], seed: int) -> list[str]:
    rng = random.Random(seed)  # noqa: S311 - a fixed seed varies the sentences; nothing secret
    out: list[str] = []
    for i, k in enumerate(keys):
        out.append(KEY_FORMS[i % len(KEY_FORMS)].format(k=k, lk=k.lower()))
    for i, t in enumerate(titles):
        form = TITLE_FORMS[i % len(TITLE_FORMS)]
        out.append(form.format(t=t, lt=t.lower(), T=t.upper(), wt=wobble(t, rng)))
    out.extend(NOISE)
    for _ in range(1500):
        n = rng.randint(3, 12)
        words = [rng.choice(NOISE_WORDS) for _ in range(n)]
        if rng.random() < 0.3:
            words.append(f"src/{rng.choice(NOISE_WORDS)}_{rng.randint(1, 99)}.py")
        if rng.random() < 0.2:
            words.append(f"v{rng.randint(0, 9)}.{rng.randint(0, 20)}.{rng.randint(0, 9)}")
        if rng.random() < 0.2:
            words.append(f"{rng.choice(['ABC', 'XYZ', 'PR', 'JIRA', 'BUG'])}-{rng.randint(1, 999)}")
        out.append(" ".join(words).capitalize())
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", type=Path, default=Path("data/demo-v2.rl"))
    ap.add_argument("--scope", type=Path, default=Path("bench/v2/scope-crew.toml"))
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=None, help="Write the counts here as JSON.")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="hook-prefilter-") as tmp:
        home = Home(Path(tmp) / "home")
        grant = grant_for_store(
            home, args.store, agent="prefilter-check", scope_path=args.scope, ttl_seconds=3600, brief=True
        )
        with Edgewise.open(args.store, grant=grant, home=home) as ew:
            brief_once(ew, "warm up")
            body = region_names(ew)
            if body is None:
                print(
                    "This region is under a lens: the quick path is off for it, so there is nothing to check."
                )
                return 0
            names = Names(
                frozenset(body["keys"]),
                TitleIndex({t: ["*"] for t in body["titles"]}),
                tuple(frozenset(p) for p in body["pins"]),
            )
            lex = ew.briefer.lex
            keys = sorted({i.partition(":")[2] for i in lex.gists})
            titles = sorted({" ".join(t.split()) for t in lex.gists.values() if 6 <= len(t.strip()) <= 120})
            prompts = corpus(keys, titles, args.seed)
            counts = {"prompts": len(prompts), "both": 0, "quick_only": 0, "neither": 0, "missed": 0}
            missed: list[str] = []
            exhausted = 0
            started = time.monotonic()
            for prompt in prompts:
                quick = may_name(prompt, names)
                result = brief_once(ew, prompt)
                exhausted += bool(result.budget_exhausted)
                full = names_an_item(result)
                if full and not quick:
                    counts["missed"] += 1
                    missed.append(prompt)
                elif full:
                    counts["both"] += 1
                elif quick:
                    counts["quick_only"] += 1
                else:
                    counts["neither"] += 1
            took = time.monotonic() - started
    report = {
        **counts,
        "keys": len(keys),
        "titles": len(titles),
        "budget_exhausted": exhausted,
        "seconds": round(took, 1),
        "missed_examples": missed[:20],
    }
    text = json.dumps(report, indent=2)
    print(text)
    if args.out is not None:
        args.out.write_text(text + "\n", encoding="utf-8")
    return 1 if counts["missed"] or exhausted else 0


if __name__ == "__main__":
    sys.exit(main())
