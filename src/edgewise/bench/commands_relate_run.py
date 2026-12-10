"""The one-command run of the relate bench: its checks before a run, its estimate, and what it prints
after. ``bench/relate-repo/run-relate-bench.sh`` calls these; ``commands.register`` adds them to the
``edgewise bench`` group.

Nothing here calls a model. ``relate-preflight`` reads the key's presence only and never prints any
part of it."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, NoReturn

import typer

PREREGISTRATION = Path("bench/PREREGISTRATION-relate-repo.md")
DEV = Path("bench/relate-repo/questions-dev.toml")
TEST = Path("bench/relate-repo/questions-test.toml")
ROLE = "contributor"
KEY = "ANTHROPIC_API_KEY"
Level = Literal["dry", "smoke", "counted", "dev", "all", "test", "fresh"]
LEVELS = ("dry", "smoke", "counted", "dev", "all", "test", "fresh")  # test: the test file as a pilot (arm X)
# What a fresh test run needs unchanged since the code freeze commit: the code, the grants, the schema.
FROZEN_PATHS = ("src", "scopes", "relate-repo.schema.toml", "pyproject.toml", "uv.lock")
SMOKE_QUESTIONS = 2
SHA_LINE = re.compile(r"^- `([^`]+)`: SHA-256 `([0-9a-f]{64})`", re.M)
# An approved status line: "**Status: APPROVED" then a space, comma, period or the closing stars. So
# "**Status: NOT APPROVED", "**Status: DRAFT ... approval" and "**Status: APPROVEDX" are not approved.
APPROVED_LINE = re.compile(r"^\*\*Status: APPROVED(?=[ ,.*])")
DRAFT_LINE = re.compile(r"^This is a draft\b", re.M)
# The pre-registration's table of the files the fresh test leaves out, and its recorded freeze commit.
EXCLUDE_ROW = re.compile(r"^\| `([^`]+)` \| `([0-9a-f]{64})` \|$", re.M)
FREEZE_LINE = re.compile(r"^- \*\*Freeze commit:\*\* (.*)$", re.M)
# Ignored files the fresh run's code check lets be under the frozen paths: Python's bytecode caches.
CACHE_FILE = re.compile(r"(^|/)__pycache__/[^/]+\.pyc$")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


# Checks ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def _git(repo: Path, *args: str) -> tuple[int, str]:
    exe = shutil.which("git") or "git"
    try:
        done = subprocess.run([exe, *args], capture_output=True, text=True, check=False, cwd=repo)  # noqa: S603
    except OSError as e:
        return 127, str(e)
    return done.returncode, done.stdout.strip()


def _rel(path: Path, repo: Path) -> str:
    """A question file's path as the pre-registration writes it: relative to the repository, with slashes."""
    try:
        return Path(os.path.relpath(path.resolve(), repo.resolve())).as_posix()
    except ValueError:
        return path.as_posix()


def _sha256(path: Path) -> str:
    from .runner_v2 import sha256_file

    return sha256_file(path)


def package_versions(names: Sequence[str] = ("anthropic", "mcp", "typer")) -> str:
    """The installed versions of the packages the arms call, for the run's record. Read from the
    installed metadata; not compared with ``uv.lock``."""
    from importlib.metadata import PackageNotFoundError, version

    out = []
    for name in names:
        try:
            out.append(f"{name} {version(name)}")
        except PackageNotFoundError:
            out.append(f"{name} not installed")
    return ", ".join(out)


def key_present(env_file: Path | None, environ: Mapping[str, str]) -> tuple[bool, str]:
    """Whether ANTHROPIC_API_KEY is set in the environment or in ``env_file``. Presence only: the value
    is never returned, printed or logged. The environment wins, as ``load_env_file`` has it."""
    if environ.get(KEY, "").strip():
        return True, "set in the environment"
    if env_file is not None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.removeprefix("export ").partition("=")
            if name.strip() == KEY and value.strip().strip("'\""):
                return True, f"set in {env_file}"
    where = f"the environment or {env_file}" if env_file is not None else "the environment (no --env-file)"
    return False, f"{KEY} is not set in {where}"


def check_preregistration(repo: Path, prereg: Path, files: Mapping[str, Path]) -> list[Check]:
    """The pre-registration, as the counted run needs it: present, committed as it stands, APPROVED, and
    recording the SHA-256 each question file has now."""
    path = prereg if prereg.is_absolute() else repo / prereg
    name = _rel(path, repo)
    if not path.is_file():
        return [Check("pre-registration", False, f"{name} does not exist")]
    out = []
    tracked = _git(repo, "ls-files", "--error-unmatch", name)[0] == 0
    unchanged = _git(repo, "diff", "--quiet", "HEAD", "--", name)[0] == 0
    if tracked and unchanged:
        out.append(Check("pre-registration committed", True, f"{name} is committed as it stands"))
    else:
        why = "is not tracked by git" if not tracked else "has changes that are not committed"
        out.append(Check("pre-registration committed", False, f"{name} {why}: commit it first"))
    text = path.read_text(encoding="utf-8")
    status = next((ln for ln in text.splitlines() if ln.startswith("**Status")), "")
    status_ok, draft_left = APPROVED_LINE.match(status) is not None, DRAFT_LINE.search(text) is not None
    if not status_ok:
        why = (
            f"the status line does not start '**Status: APPROVED' ({status.strip('* ') or 'no status line'})"
        )
    else:
        why = "the status is APPROVED but the draft paragraph ('This is a draft ...') is still there"
    approved = status_ok and not draft_left
    out.append(Check("pre-registration approved", approved, status.strip("* ") if approved else why))
    recorded = {m.group(1): m.group(2) for m in SHA_LINE.finditer(text)}
    for label, qpath in files.items():
        rel = _rel(qpath, repo)
        want = recorded.get(rel)
        if not qpath.is_file():
            out.append(Check(f"SHA-256 of {label} file", False, f"{rel} does not exist"))
        elif want is None:
            out.append(Check(f"SHA-256 of {label} file", False, f"{name} records no SHA-256 for {rel}"))
        else:
            have = _sha256(qpath)
            same = have == want
            out.append(
                Check(
                    f"SHA-256 of {label} file",
                    same,
                    f"{rel} matches the pre-registration ({have[:12]})"
                    if same
                    else f"{rel} is {have[:12]} but {name} records {want[:12]}",
                )
            )
    return out


def run_preflight(
    *,
    level: Level,
    dev: Path,
    test: Path,
    prereg: Path = PREREGISTRATION,
    repo: Path = Path(),
    env_file: Path | None = None,
    store: Path | None = None,
    manifest: Path | None = None,
    tools: Path | None = None,
    environ: Mapping[str, str] | None = None,
    region_export: Path | None = None,
) -> list[Check]:
    """Every check a stage needs, in order. A check that fails is named and does not stop the others.
    With ``region_export``, arm X's file is also checked as X checks it before it starts."""
    from .._version import __version__
    from . import world_relate_repo as relate
    from .arm_relate import DEFAULT_TOOLS, RelateMissingError, locate

    environ = os.environ if environ is None else environ
    need_test = level in ("dry", "counted", "all", "test", "fresh")
    need_dev = level != "fresh"  # the fresh run asks its test file alone
    paid = level != "dry"
    out = [
        Check(
            "python environment",
            True,
            f"Python {sys.version.split()[0]}, edgewise {__version__}, {package_versions()}",
        )
    ]

    world = None
    try:
        world = relate.load_world(ROLE, store=store or relate.STORE, manifest=manifest or relate.MANIFEST)
        out.append(
            Check(
                "store",
                True,
                f"{world.store} is the built world: {world.digest[:19]}, region {world.region}, "
                f"{len(world.private)} private items",
            )
        )
    except (relate.WorldError, OSError, ValueError, KeyError) as e:
        out.append(Check("store", False, str(e)))

    try:
        found = locate(tools or DEFAULT_TOOLS)
        out.append(Check("Relate for arm R", True, f"Relate {found.version} at {found.path}"))
    except (RelateMissingError, OSError) as e:
        out.append(Check("Relate for arm R", False, str(e)))

    if region_export is not None:
        out.append(_region_check(region_export, world))

    files = {"fresh test": test} if level == "fresh" else {"dev": dev, "test": test}
    wanted = {k: p for k, p in files.items() if (k == "dev" and need_dev) or (k != "dev" and need_test)}
    texts: str | None = None
    ids: dict[str, set[str]] = {}
    for label, qpath in wanted.items():
        if not qpath.is_file():
            out.append(Check(f"{label} questions", False, f"{qpath} does not exist"))
            continue
        if world is None:
            out.append(Check(f"{label} questions", False, f"{qpath} not checked: the store did not load"))
            continue
        if texts is None:
            texts = relate.store_texts(world.store)
        found_q = relate.check_questions(qpath, world, texts=texts)
        ids[label] = {q.id for q in found_q.questions}
        if found_q.errors:
            shown = "; ".join(found_q.errors[:5])
            more = f" (and {len(found_q.errors) - 5} more)" if len(found_q.errors) > 5 else ""
            out.append(
                Check(f"{label} questions", False, f"{qpath}: {len(found_q.errors)} errors: {shown}{more}")
            )
        else:
            out.append(
                Check(
                    f"{label} questions",
                    True,
                    f"{qpath}: {len(found_q.questions)} questions, 0 errors, "
                    f"{len(found_q.warnings)} warnings",
                )
            )
    if len(ids) == 2 and ids["dev"] & ids["test"]:
        both = sorted(ids["dev"] & ids["test"])
        out.append(Check("question ids", False, f"dev and test share ids: {', '.join(both[:5])}"))

    if level == "fresh":
        out += check_fresh(repo, test, world.store if world is not None else None, prereg)
    if level in ("counted", "all", "fresh"):
        out += check_preregistration(repo, prereg, files)
        code, dirty = _git(repo, "status", "--porcelain", "--untracked-files=no")
        if code != 0:
            out.append(Check("clean tree", False, "git status failed"))
        elif dirty:
            n = len(dirty.splitlines())
            out.append(
                Check(
                    "clean tree", False, f"{n} tracked file(s) changed or staged; commit or revert them first"
                )
            )
        else:
            out.append(Check("clean tree", True, "no tracked file changed (the counted run's own rule)"))
    if paid:
        ok, detail = key_present(env_file, environ)
        out.append(Check(f"{KEY}", ok, detail))
    return out


def _region_check(path: Path, world: object | None) -> Check:
    """Arm X's region export, checked against the world as X checks it before it starts."""
    from .arm_region import RegionExportError, check_export
    from .world_relate_repo import RelateWorld

    name = "region export for arm X"
    if not isinstance(world, RelateWorld):
        return Check(name, False, f"{path} not checked: the store did not load")
    try:
        found = check_export(path, world)
    except (RegionExportError, OSError) as e:
        return Check(name, False, str(e))
    return Check(
        name,
        True,
        f"{path} is the {found.region} region: {found.members:,} members, content "
        f"{found.content_digest[:19]}, file sha256 {found.sha256[:12]}",
    )


def check_fresh(repo: Path, fresh: Path, store: Path | None, prereg: Path) -> list[Check]:
    """The fresh test file, as its run needs it: exactly the draw its header describes (the seed the
    SHA-256 of the freeze commit, each excluded file as recorded, the same bytes again), drawn from the
    freeze commit the pre-registration records and with exactly the five exclusions it lists, and
    nothing in the repository changed since that commit but the fresh file and the pre-registration."""
    from ..store import Store
    from . import qgen_relate_fresh as fr

    if not fresh.is_file():
        return [Check("fresh draw", False, f"{fresh} does not exist")]
    if store is None:
        return [Check("fresh draw", False, f"{fresh} not checked: the store did not load")]
    try:
        header = fr.read_header(fresh.read_text(encoding="utf-8"))
        with Store.open(store, read_only=True) as opened:
            problems = fr.verify(fresh, fr.load(opened), repo)
    except (ValueError, OSError, KeyError, tomllib.TOMLDecodeError) as e:
        return [Check("fresh draw", False, f"{fresh}: {e}")]
    if header.draw != "fresh-test":
        problems.append(f"{fresh} is a {header.draw} draw, not the fresh test")
    if problems:
        return [Check("fresh draw", False, "; ".join(problems))]
    commit = header.commit or ""
    path = prereg if prereg.is_absolute() else repo / prereg
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    return [
        Check(
            "fresh draw",
            True,
            f"{fresh} is the draw its header describes: seed SHA-256 of {commit[:12]}, "
            f"{len(header.excluded)} files excluded as recorded",
        ),
        _freeze_recorded(commit, text, _rel(path, repo)),
        _exclusions_recorded(header.excluded, fr.FRESH_EXCLUDE, text, _rel(path, repo)),
        _code_frozen(repo, commit, allowed={_rel(fresh, repo), _rel(path, repo)}),
        _nothing_untracked(repo),
    ]


def _freeze_recorded(commit: str, prereg_text: str, name: str) -> Check:
    """The draw's freeze commit is the one the pre-registration records on its "Freeze commit:" line."""
    found = FREEZE_LINE.search(prereg_text)
    recorded = re.fullmatch(r"`?([0-9a-f]{40})`?\.?", found.group(1).strip()) if found else None
    if recorded is None:
        return Check("freeze commit recorded", False, f"{name} records no freeze commit (a 40-character id)")
    if recorded.group(1) != commit:
        return Check(
            "freeze commit recorded",
            False,
            f"the draw's commit {commit[:12]} is not the freeze commit {name} records "
            f"({recorded.group(1)[:12]})",
        )
    return Check(
        "freeze commit recorded", True, f"the draw's commit is the one {name} records ({commit[:12]})"
    )


def _exclusions_recorded(
    excluded: Sequence[tuple[str, str]], wanted: Sequence[str], prereg_text: str, name: str
) -> Check:
    """The draw left out exactly ``wanted``, in that order, each with the SHA-256 the pre-registration's
    table records."""
    paths = [p for p, _ in excluded]
    if paths != list(wanted):
        return Check(
            "fresh exclusions", False, f"the draw left out {paths}, not the {len(wanted)} files {wanted}"
        )
    table = {m.group(1): m.group(2) for m in EXCLUDE_ROW.finditer(prereg_text)}
    wrong = [p for p, sha in excluded if table.get(p) != sha]
    if wrong:
        return Check(
            "fresh exclusions", False, f"{name} records another SHA-256, or none, for {', '.join(wrong)}"
        )
    return Check(
        "fresh exclusions", True, f"the {len(wanted)} files {name} lists, each with the SHA-256 it records"
    )


def _code_frozen(repo: Path, commit: str, *, allowed: set[str]) -> Check:
    """Nothing tracked changed between the freeze commit and HEAD but the ``allowed`` files, and the
    freeze commit is an ancestor of HEAD."""
    if _git(repo, "merge-base", "--is-ancestor", commit, "HEAD")[0] != 0:
        return Check("code frozen", False, f"the freeze commit {commit[:12]} is not an ancestor of HEAD")
    code, changed = _git(repo, "diff", "--name-only", "--no-renames", commit, "HEAD")
    if code != 0:
        return Check("code frozen", False, f"git diff against {commit[:12]} failed")
    others = sorted(set(changed.splitlines()) - allowed)
    if others:
        shown = ", ".join(others[:5]) + (f" (and {len(others) - 5} more)" if len(others) > 5 else "")
        return Check(
            "code frozen",
            False,
            f"{len(others)} file(s) besides {' and '.join(sorted(allowed))} changed since {commit[:12]}: "
            f"{shown}",
        )
    return Check(
        "code frozen", True, f"nothing but {' and '.join(sorted(allowed))} changed since {commit[:12]}"
    )


def _nothing_untracked(repo: Path) -> Check:
    """No untracked or ignored file under the frozen paths (``PYTHONPATH=src`` would import one), bytecode
    caches aside."""
    code, listed = _git(
        repo, "status", "--porcelain", "--untracked-files=all", "--ignored", "--", *FROZEN_PATHS
    )
    if code != 0:
        return Check("no untracked code", False, "git status failed")
    extra = [ln[3:] for ln in listed.splitlines() if ln[:2] in ("??", "!!") and not CACHE_FILE.search(ln[3:])]
    if extra:
        shown = ", ".join(extra[:5]) + (f" (and {len(extra) - 5} more)" if len(extra) > 5 else "")
        return Check("no untracked code", False, f"{len(extra)} untracked or ignored file(s): {shown}")
    return Check("no untracked code", True, f"no untracked or ignored file under {', '.join(FROZEN_PATHS)}")


def question_count(path: Path) -> int:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = data.get("question", [])
    return len(entries) if isinstance(entries, list) else 0


def stage_estimates(
    dev_n: int, test_n: int, runs: int, jobs: int, arms: list[str], stage: str = "all"
) -> str:
    from . import relate_costs as rc

    parts = []
    try:
        smoke = rc.estimate(min(SMOKE_QUESTIONS, dev_n), 1, arms, jobs=jobs)
        counted = rc.estimate(test_n, runs, arms, jobs=jobs)
        dev = rc.estimate(dev_n, runs, arms, jobs=jobs)
    except rc.NoXProfile as e:
        return str(e)  # X's runs are not in this tree: one plain line instead of an estimate
    # Arm X is not in the first pre-registration: its run on the test file is a pilot, never counted. On
    # the fresh test file it is counted, once PREREGISTRATION-2 declares it (run-relate-bench-x.sh checks).
    test_label = "test file (a pilot, never counted)" if "X" in arms else "counted (test file)"
    chosen = {
        "smoke": [("smoke", smoke)],
        "counted": [(test_label, counted)],
        "test": [(test_label, counted)],
        "fresh": [("fresh test file (counted)", counted)],
        "dev": [("dev", dev)],
    }
    for label, est in chosen.get(stage, [("smoke", smoke), (test_label, counted), ("dev", dev)]):
        parts.append(rc.render_estimate(est, label))
    if stage == "all":
        total = rc.Estimate(0, runs, jobs, (*smoke.arms, *counted.arms, *dev.arms))
        parts.append(
            f"all three: expected ${total.expected_usd:,.2f}, high ${total.high_usd:,.2f}; "
            f"wall time about {rc.hours(total.wall_seconds)}, high {rc.hours(total.wall_high_seconds)}"
        )
    parts.append(rc.basis_note(arms))
    return "\n\n".join(parts)


# Commands -------------------------------------------------------------------------------------------------


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("relate-estimate")
    def relate_estimate_command(
        dev: Annotated[Path, typer.Option(help="The dev question file.")] = DEV,
        test: Annotated[Path, typer.Option(help="The test question file.")] = TEST,
        runs: Annotated[int, typer.Option(help="Runs of every conversation.")] = 1,
        jobs: Annotated[int, typer.Option(help="Conversations in flight at once.")] = 4,
        arms: Annotated[
            str,
            typer.Option(
                help="Arms, comma-separated. With X (Relate's MCP server on the role's region export), X "
                "and R are priced from R's conversations on the relate world."
            ),
        ] = "P,E,R",
        stage: Annotated[
            str,
            typer.Option(
                help="smoke, counted, dev, fresh or all; test is counted's figure, as a pilot; fresh is the "
                "fresh test file's, counted."
            ),
        ] = "all",
        dev_count: Annotated[
            int | None, typer.Option(help="Use this many dev questions instead of counting the file.")
        ] = None,
        test_count: Annotated[
            int | None, typer.Option(help="Use this many test questions instead of counting the file.")
        ] = None,
    ) -> None:
        """Price and time the relate bench run before it runs. Calls no model.

        The figures come from bench v2's dev pilots on world v2; the high figure carries headroom for
        the relate world's larger graph (see the note it prints)."""
        try:
            dn = dev_count if dev_count is not None else question_count(dev)
            tn = test_count if test_count is not None else question_count(test)
            chosen = [a.strip().upper() for a in arms.split(",") if a.strip()]
            text = stage_estimates(dn, tn, runs, jobs, chosen, stage)
        except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
            _fail(f"estimate failed: {e}")
        typer.echo(text)

    @bench_app.command("relate-preflight")
    def relate_preflight_command(
        level: Annotated[
            str,
            typer.Option(
                "--for",
                help="dry, smoke, counted, dev, all, test (the test file as a pilot) or fresh (--test is the "
                "fresh file).",
            ),
        ] = "all",
        dev: Annotated[Path, typer.Option(help="The dev question file.")] = DEV,
        test: Annotated[Path, typer.Option(help="The test question file.")] = TEST,
        prereg: Annotated[Path, typer.Option(help="The pre-registration.")] = PREREGISTRATION,
        env_file: Annotated[
            Path | None, typer.Option(help="A KEY=value file that may hold ANTHROPIC_API_KEY.")
        ] = None,
        runs: Annotated[int, typer.Option(help="Runs per arm, for the estimate.")] = 1,
        jobs: Annotated[int, typer.Option(help="Conversations in flight, for the estimate.")] = 4,
        store: Annotated[Path | None, typer.Option(help="The relate world's store.")] = None,
        world_manifest: Annotated[Path | None, typer.Option(help="The world's build manifest.")] = None,
        relate_tools: Annotated[
            Path | None, typer.Option(help="Where Relate for arm R is installed.")
        ] = None,
        no_estimate: Annotated[
            bool, typer.Option("--no-estimate", help="Do not print the estimate.")
        ] = False,
        region_export: Annotated[
            Path | None,
            typer.Option(help="Also check arm X's region export, as X checks it before it starts."),
        ] = None,
    ) -> None:
        """Check everything a stage of the relate bench needs, and name each failure. Calls no model.

        Exits 1 if any check fails. The API key is checked for presence only."""
        if level not in LEVELS:
            _fail(f"--for takes {', '.join(LEVELS)}.")
        if env_file is None and Path(".env").is_file():
            env_file = Path(".env")
        checks = run_preflight(
            level=level,  # type: ignore[arg-type]
            dev=dev,
            test=test,
            prereg=prereg,
            env_file=env_file,
            store=store,
            manifest=world_manifest,
            tools=relate_tools,
            region_export=region_export,
        )
        for c in checks:
            typer.echo(f"  {'ok  ' if c.ok else 'FAIL'} {c.name}: {c.detail}")
        failed = [c for c in checks if not c.ok]
        if not no_estimate and level != "dry":
            try:
                typer.echo("")
                fresh = level == "fresh"
                typer.echo(
                    stage_estimates(
                        0 if fresh else question_count(dev),
                        question_count(test),
                        runs,
                        jobs,
                        ["P", "E", "R"],
                        "counted" if fresh else "all",
                    )
                )
            except (OSError, ValueError, tomllib.TOMLDecodeError):
                typer.echo("(no estimate: a question file could not be read)")
        if failed:
            typer.echo("")
            typer.echo(f"preflight failed: {', '.join(c.name for c in failed)}", err=True)
            raise typer.Exit(1)
        typer.echo(f"\npreflight for {level} passed")

    @bench_app.command("relate-ids")
    def relate_ids_command(
        questions: Annotated[Path, typer.Argument(help="A question file.")],
        first: Annotated[int, typer.Option("--first", help="How many ids.")] = SMOKE_QUESTIONS,
    ) -> None:
        """Print the first question ids of a file, comma-separated (for run-v2 --only)."""
        try:
            data = tomllib.loads(questions.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as e:
            _fail(str(e))
        ids = [str(q["id"]) for q in data.get("question", []) if isinstance(q, dict) and "id" in q]
        if not ids:
            _fail(f"{questions} has no questions")
        typer.echo(",".join(ids[:first]))

    @bench_app.command("relate-errors")
    def relate_errors_command(
        root: Annotated[Path, typer.Argument(help="A set folder.")],
    ) -> None:
        """List conversations that ended in an error (an API failure, an arm that would not start).

        Reads the transcripts, so it works before scoring. Exits 1 if there is any. run-v2 skips a
        conversation that has a file, so a resumed set does not retry them."""
        bad = []
        total = 0
        for path in sorted((root / "runs").glob("r*/*/*.jsonl")):
            total += 1
            events = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
            final = next((e for e in reversed(events) if e.get("event") == "final"), None)
            error = None if final is None else final.get("error")
            if final is None:
                error = "no final event"
            if error:
                bad.append(f"{path.relative_to(root)}: {str(error)[:160]}")
        typer.echo(f"{root}: {total} conversations, {len(bad)} with an error")
        for line in bad:
            typer.echo(f"  {line}")
        if bad:
            raise typer.Exit(1)

    @bench_app.command("relate-headline")
    def relate_headline_command(
        root: Annotated[Path, typer.Argument(help="A scored set folder.")],
    ) -> None:
        """The arms side by side: questions correct, median input tokens, private items handed to the
        model and dollars per 1,000 questions, with the accuracy winner named first."""
        from .relate_costs import headline

        try:
            typer.echo(headline(root), nl=False)
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))

    @bench_app.command("relate-by-class")
    def relate_by_class_command(
        root: Annotated[Path, typer.Argument(help="A scored set folder.")],
    ) -> None:
        """Questions correct per arm and per class: the questions that name no item (superlative, title
        word), facts by hop count, none, hidden and boundary, then all."""
        from .relate_costs import by_class

        try:
            typer.echo(by_class(root), nl=False)
        except (OSError, ValueError, KeyError, tomllib.TOMLDecodeError) as e:
            _fail(str(e))

    @bench_app.command("relate-cost")
    def relate_cost_command(
        root: Annotated[Path, typer.Argument(help="A scored set folder.")],
    ) -> None:
        """Dollars per 1,000 questions for each arm of a finished set, at the published price."""
        from .relate_costs import render_cost

        try:
            typer.echo(render_cost(root))
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
