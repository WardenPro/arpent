#!/usr/bin/env python3
"""Mutation testing of the lines a branch changed (mutmut 3, Linux only).

    python scripts/mutate_diff.py [--base <ref>] [--max-children N] [--time-limit MIN]
                                  [--shard I/N | --plan]

Takes the Python modules of `arpent/` changed since `--base` (default: the
merge base with origin/main; committed, uncommitted and untracked work alike),
has mutmut run, in the functions that contain a changed line, the mutants whose
mutated code takes in one (a mutant of an unchanged line could fail nothing, so
it is not run), and fails on every mutant left undetected on a changed line.
Each one is printed with `mutmut show`: kill it with a test or, when no test
can (the same behaviour for every input), say why next to the code, on the
mutated line or in the comment right above it:

    # equivalent mutant: SQL keywords are case-insensitive

Such a survivor is excused, not failed, and listed with its reason.

A justification covers the survivors of one place: the variants of one string
(case, XX) are one, an operator or an argument next to it is another. One whose
reason is about several places says how many, `# equivalent mutant (2): ...`.
With more places surviving than it says, all its survivors fail.

mutmut only mutates the body of top-level functions and of the methods of
top-level classes, and skips decorated ones (@staticmethod and @classmethod
aside). The changed lines it cannot mutate are listed, not failed.

`--time-limit` caps the command's wall-clock time, in minutes from its start
(the CI job's own limit, less what comes before and after): at the limit mutmut
is stopped as on Ctrl-C, and the report gives the survivors among the mutants
it tested and how many it did not test. The command then fails: the lines of
the untested mutants are not checked.

`--shard I/N` tests one mutant in N, from the I-th on: the N shards of one
commit and one base test every mutant between them, each one once. The mutants
of a function that a justification may cover go to one shard, which counts
their places. `--plan`
runs nothing and needs only Python: it says how many shards the diff is worth
(none when there is nothing to mutate) and gives them to the CI, which starts a
job for each.

A mutant that blocks is timed out, as when it outlasts mutmut's own limit: it
counts as detected, and the report names it. mutmut's limit grows with the time
of the covering tests, past the job's own for the most tested functions, so each
mutant's process watches itself (see HangGuard).

The run has its own mutmut configuration, laid over `[tool.mutmut]` of
pyproject.toml (the nightly run's) without changing it, and its own directory,
`mutants-diff/`, emptied first. mutmut forks: on Windows, run this in Coder.

Exit codes: 0 nothing undetected on a changed line but excused survivors (or
nothing to mutate, as printed), 1 survivors or stopped at the time limit, 2
usage, git or mutmut error.
"""
from __future__ import annotations

import _thread
import argparse
import ast
import contextlib
import functools
import importlib.util
import io
import json
import math
import multiprocessing
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "arpent/"
MUTANTS_DIR = "mutants-diff"
# mutmut runs the suite inside a copy of the project that holds the package, the
# tests and what it is told to copy. These are the other files the tests read;
# when a test starts reading a new one, the run stops at once and names the test.
ALSO_COPY = [".github/", ".devcontainer/", ".dockerignore", ".env.example", "deploy/", "docker/", "e2e/",
             "frontend/src/lib/", "scripts/"]
# The schemathesis pass checks status codes against the schema and the
# benchmarks time 20 000 listings: neither checks a result, and every mutant of
# a function they reach would pay for them again (about a minute for the fuzz).
# test_verify checks the CI's commands against the whole checkout, frontend/
# included, which the copy does not hold: it tests no result of the package.
TESTS = ["tests/", "--ignore=tests/test_api_fuzz.py", "--ignore=tests/test_benchmarks.py",
         "--ignore=tests/test_verify.py"]
# mutmut's workers, per CPU. A mutant that hangs a test (a task that never ends,
# say) holds its worker, without CPU, until `TEST_LIMIT`. With twice as many
# workers as CPUs, the others keep the CPUs busy meanwhile.
WORKERS_PER_CPU = 2
# Seconds one test of a mutant's run may take before pytest leaves with 1, which
# kills the mutant. The other runs only print where such a test is (see hang_guard).
# mutmut's own limit is 15 times the time of all the tests that cover the function:
# 44 minutes for the chat's answers (177 s of tests), so that a single mutant that
# hangs there outlasted the job (#217). Wall-clock time, on CPUs shared by twice as
# many workers: ten times the slowest test, 5.5 s with a worker per CPU.
TEST_LIMIT = 60
# Seconds a mutant's run may go without a test phase (setup, call, teardown) or
# the session moving on, before HangGuard times it out. Under TEST_LIMIT, so that
# a test that hangs is timed out, and named, rather than killed by pytest.
HANG_LIMIT = 0.9 * TEST_LIMIT
# The exit code mutmut reads as "timeout" (its own workers use it).
TIMEOUT_EXIT_CODE = 36
# How a diff is cut for the CI (--plan). A mutant is only known once mutmut has
# parsed the files, which takes the whole installation: the plan counts changed
# lines instead, at three mutants a line (2.1 to 3.4 on the PRs of ten mutants or
# more). It only sizes the jobs: what each one tests comes from the mutants.
# About 180 mutants a shard: a shard first spends about ten minutes on what every
# one repeats (installation, statistics, clean tests), so that much smaller ones
# would mostly pay for that. 500 mutants usually take from five to twelve, but those
# of a function many tests go through are slow: 415 of `assistant.loop.run` were
# stopped at 30 minutes with 69 left (#203), and 114 of the chat's answers, up to
# 220 s each, take eleven minutes on eight workers (#217).
LINES_PER_SHARD = 60
MAX_SHARDS = 6
# Verdicts that leave a changed line untested.
FAILING = frozenset({"survived", "no tests"})
# A mutant mutmut did not run: stopped at the time limit, or mutmut failed.
NOT_RUN = "not checked"
# What stops the run at --time-limit (see time_limit): used by nothing else here,
# sent again every so many seconds once taken, until mutmut is done.
TIME_LIMIT_SIGNAL = signal.SIGUSR1
TIME_LIMIT_RESEND = 10.0
SEPARATOR = "ǁ"  # mutmut's, between a class and a method name

_SHARD = re.compile(r"(\d+)/(\d+)")

# The comment that excuses a survivor: on the mutated line, or in the block of
# comment lines right above it, where the reason may go on over the next lines.
# Group 1 is the number of places it covers (one, if not said), 2 the reason.
JUSTIFICATION = re.compile(r"#\s*equivalent mutant(?:\s*\((\d+)\))?:\s*(\S.*?)\s*$")
# What is left of an argument once mutmut has put None in its place, or taken it
# away: the commas and spaces around the gap.
_GAP = re.compile(r"(?<=\()[\s,]+|[\s,]+(?=[,)])")
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
_QUOTED = re.compile(r'"(.+)"')
# A full commit SHA, as `git merge-base` prints it: the only base shortened.
_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Function:
    """A function as mutmut sees it."""

    key: str  # x_name, or xǁClassǁname for a method
    first: int  # first line, decorators included
    last: int
    mutable: bool  # False where mutmut makes no mutant (decorated, nested class)
    justified: bool = False  # on a mutant: a justification may cover it


@dataclass(frozen=True)
class Mutant:
    key: str
    status: str
    lines: frozenset[int]  # lines of the source file that the mutant changes
    diff: str = ""
    reason: str = ""  # why it is equivalent, as written in the code; "" if not said
    # With a reason: the line and the number of places of the justification, and
    # the place of this mutant (see place_of).
    marker: int = 0
    places: int = 1
    place: tuple[object, ...] = ()
    overreach: str = ""  # why its justification does not excuse it after all


@dataclass(frozen=True)
class Justification:
    line: int  # of the marker
    places: int
    reason: str


@dataclass(frozen=True)
class Shard:
    """One of the `count` parts of a run, numbered from 1."""

    index: int
    count: int

    def __str__(self) -> str:
        return f"{self.index}/{self.count}"

    def of(self, names: list[str], together: Mapping[str, str] | None = None) -> list[str]:
        """Its part of `names`: one in `count`. The mutants of a function follow
        one another and run the same tests, so that dealing them out one by one
        gives every shard as many, and as long ones, as the others. Those that
        `together` gives the same group are dealt as one."""
        units: dict[str, list[str]] = {}
        for name in names:
            units.setdefault((together or {}).get(name, name), []).append(name)
        return [name for unit in list(units.values())[self.index - 1::self.count] for name in unit]


WHOLE = Shard(1, 1)


def parse_shard(text: str) -> Shard:
    """`2/6` as given to --shard."""
    match = _SHARD.fullmatch(text)
    shard = Shard(int(match[1]), int(match[2])) if match else Shard(0, 0)
    if not 1 <= shard.index <= shard.count:
        raise argparse.ArgumentTypeError(f"expected I/N with 1 <= I <= N, not {text!r}")
    return shard


def plan(lines: int) -> list[Shard]:
    """The shards for a diff with `lines` changed lines in functions mutmut mutates."""
    count = min(math.ceil(lines / LINES_PER_SHARD), MAX_SHARDS)
    return [Shard(i, count) for i in range(1, count + 1)]


def title(shard: Shard = WHOLE) -> str:
    """The heading of the report, which says which shard it is, if there are several."""
    part = "" if shard.count == 1 else f", lot {shard}"
    return f"### Mutation du diff (Python){part}\n\n"


def _path(field: str) -> str:
    """The path of a `+++` line. git ends a path that has a space with a tab, and
    quotes one with a quote, a backslash or a control character, C-style (octal
    escapes are bytes of its UTF-8)."""
    field = field.removesuffix("\t")
    quoted = _QUOTED.fullmatch(field)
    if quoted is None:
        return field
    return quoted[1].encode().decode("unicode_escape").encode("latin-1").decode()


def parse_diff(text: str) -> dict[str, set[int]]:
    """New-side numbers of the added or modified lines of `git diff -U0`, by file.

    A hunk lists its removed lines, then its added ones: counting the added ones
    is enough to know where it ends, and a line inside it is never read as a
    header. (A removed line outside the count starts with "-": no header does.)
    A deleted file, `+++ /dev/null`, only has hunks that add nothing."""
    changed: dict[str, set[int]] = {}
    path: str | None = None
    pending = 0  # added lines of the current hunk not read yet
    for line in text.splitlines():
        if pending > 0:
            if line.startswith("+"):
                pending -= 1
            continue
        if line.startswith("+++ "):
            path = _path(line[4:]).removeprefix("b/")
            continue
        hunk = _HUNK.match(line)
        if hunk:
            start = int(hunk[1])
            pending = 1 if hunk[2] is None else int(hunk[2])
            if path is not None and pending > 0:
                changed.setdefault(path, set()).update(range(start, start + pending))
    return changed


def is_target(path: str) -> bool:
    """A module of the package, not a test, a migration or an entry point."""
    *dirs, name = path.split("/")
    return (
        path.startswith(PACKAGE)
        and name.endswith(".py")
        and name not in ("__main__.py", "conftest.py")
        and not name.startswith("test_")
        and not name.endswith("_test.py")
        and not {"tests", "test", "migrations"} & set(dirs)
    )


def _mutable(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if not node.decorator_list:
        return True
    [first, *others] = node.decorator_list
    return not others and isinstance(first, ast.Name) and first.id in ("staticmethod", "classmethod")


def touched_functions(source: str, lines: Iterable[int]) -> list[Function]:
    """The functions that contain one of `lines`, in file order, as mutmut sees them:
    top-level functions (a nested function goes with its outer one) and methods,
    named the way mutmut names them."""
    wanted = set(lines)
    found: list[Function] = []

    def visit(body: list[ast.stmt], class_name: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                last = node.end_lineno or node.lineno
                if wanted.isdisjoint(range(first, last + 1)):
                    continue
                key = f"x{SEPARATOR}{class_name}{SEPARATOR}{node.name}" if class_name else f"x_{node.name}"
                found.append(Function(key, first, last, _mutable(node) and "." not in class_name))
            elif isinstance(node, ast.ClassDef):
                visit(node.body, f"{class_name}.{node.name}" if class_name else node.name)

    visit(ast.parse(source).body, "")
    return found


def mutant_pattern(path: str, key: str) -> str:
    """The `mutmut run` pattern for every mutant of one function of `path`."""
    module = path.removesuffix(".py").replace("/", ".")
    return f"{module}.{key}__mutmut_*".replace(".__init__.", ".")


def mutated_lines(show: str, first: int, last: int, file_lines: list[str]) -> set[int]:
    """The lines of the source file that a mutant changes.

    `show` is the output of `mutmut show`: a diff of the function alone, with its
    own line numbers and indentation. Its removed lines are looked up, stripped,
    among the file's lines `first`..`last` (the span of the mutated code). The
    whole span counts when the diff removes nothing or a line is not found."""
    removed: set[str] = set()
    in_hunk = False
    for line in show.splitlines():
        if line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("-"):
            removed.add(line[1:].strip())
    text_by_line = {n: file_lines[n - 1].strip() for n in range(first, last + 1)}
    if not removed or not removed <= set(text_by_line.values()):
        return set(text_by_line)
    return {n for n, text in text_by_line.items() if text in removed}


def _comment(text: str) -> str | None:
    """The text of a comment-only line, None for any other line."""
    stripped = text.strip()
    return stripped[1:].strip() if stripped.startswith("#") else None


def find_justification(lines: Iterable[int], file_lines: list[str]) -> Justification | None:
    """The justification of the mutant of `lines`, as written next to them.

    The marker goes on a mutated line itself, or in the comment lines right
    above one, where the reason may run on over the comment lines that follow."""
    for n in sorted(lines):
        if not 1 <= n <= len(file_lines):
            continue
        inline = JUSTIFICATION.search(file_lines[n - 1])
        if inline:
            return Justification(n, int(inline[1] or 1), inline[2])
        top = n - 1
        while top > 0 and _comment(file_lines[top - 1]) is not None:
            top -= 1
        block = file_lines[top:n - 1]
        for i, text in enumerate(block):
            found = JUSTIFICATION.search(text)
            if found:
                more = [_comment(t) or "" for t in block[i + 1:]]
                return Justification(top + i + 1, int(found[1] or 1), " ".join([found[2], *more]).strip())
    return None


def place_of(show: str, span: list[int] | None, key: str) -> tuple[object, ...]:
    """What tells the places of a line apart: the source a mutant replaces, as
    mutmut records it, and the new code. The span alone would take two arguments
    of a call for one place. Case and mutmut's XX are dropped from the code, so
    that the variants of one string are one, and so are None and the commas of
    the gap, so that an argument replaced by None and one taken away are one.
    Without a span, the mutant is a place of its own."""
    added = "".join(line[1:].strip() for line in show.splitlines()
                    if line.startswith("+") and not line.startswith("+++"))
    code = _GAP.sub("", added.replace("None", ""))
    return (tuple(span) if span else key, code.replace("XX", "").casefold())


def judge(mutants: list[Mutant]) -> list[Mutant]:
    """The mutants of one file, without the excuse of a justification that does
    not say as many places as its survivors have."""
    covered: dict[int, set[tuple[object, ...]]] = {}
    for m in mutants:
        if m.reason:
            covered.setdefault(m.marker, set()).add(m.place)
    judged = []
    for m in mutants:
        count = len(covered.get(m.marker, ())) if m.reason else 0
        if count > m.places:
            m = replace(m, reason="", overreach=(
                f"la justification de la ligne {m.marker} (« {m.reason} ») couvre {count} endroits "
                f"au lieu de {m.places} : les séparer, ou écrire `equivalent mutant ({count}):` "
                "si la raison vaut pour chacun"))
        judged.append(m)
    return judged


def failing_on_changed(mutants: Iterable[Mutant], changed: set[int]) -> list[Mutant]:
    """The mutants left undetected on one of the `changed` lines."""
    return [m for m in mutants if m.status in FAILING and not m.lines.isdisjoint(changed)]


def base_label(base: str) -> str:
    """How the report names `base`: a full commit SHA cut to 12 characters, a
    named ref (`origin/main`, a branch, `HEAD~1`) or a short SHA left whole."""
    return base[:12] if _SHA.fullmatch(base) else base


def summary(survivors: list[Mutant], *, total: int, base: str,
            excused: Iterable[Mutant] = (), untested: int = 0, limit: float = 0,
            shard: Shard = WHOLE, overall: int = 0, timed_out: Iterable[Mutant] = ()) -> str:
    """Markdown for the run's summary on GitHub (in French, like the other ones).

    `survivors` fail the run; `excused` are the survivors whose equivalence the
    code explains, listed with their reason so that the review reads each one.
    `untested` mutants were left when the run stopped at `limit` minutes: the
    summary says so first, since the job fails for them whatever the others say.
    `total` counts the mutants of `shard`, out of the `overall` ones of the diff.
    `timed_out` are the mutants a time limit stopped: detected, but named."""
    whose = "des lignes modifiées"
    if shard.count > 1:
        whose = f"de ce lot ({overall} sur les lignes modifiées, tous lots confondus)"
    head = f"{title(shard)}Base `{base_label(base)}` : "
    if untested:
        head += (f"**arrêté à la limite de {limit:g} min**, {total - untested} mutants testés "
                 f"sur les {total} {whose} ; les {untested} autres ne l'ont pas été, "
                 "et le job échoue pour eux. Parmi les mutants testés")
    elif shard.count > 1:
        head += f"{total} mutants dans ce lot, sur les {overall} des lignes modifiées"
    else:
        head += f"{total} mutants sur les lignes modifiées"
    excused, timed_out = list(excused), list(timed_out)
    if survivors:
        plural = "s" if len(survivors) > 1 else ""
        out = [f"{head}, **{len(survivors)} survivant{plural}** "
               "(à tuer par un test ou, s'il est équivalent, à justifier dans le code : "
               "`# equivalent mutant: <raison>`) :\n"]
        out += [f"\n`{m.key}` ({m.status}){' : ' + m.overreach if m.overreach else ''}"
                f"\n\n```diff\n{m.diff}\n```\n" for m in survivors]
    elif excused:
        out = [f"{head}, aucun survivant non justifié.\n"]
    else:
        out = [f"{head}, aucun ne survit.\n"]
    if excused:
        plural = "s" if len(excused) > 1 else ""
        out.append(f"\n{len(excused)} mutant{plural} équivalent{plural}, justifié{plural} "
                   "dans le code :\n")
        out += [f"\n`{m.key}` ({m.status}) : {m.reason}\n\n```diff\n{m.diff}\n```\n"
                for m in excused]
    if timed_out:
        plural = "s" if len(timed_out) > 1 else ""
        out.append(f"\n{len(timed_out)} mutant{plural} bloqué{plural}, tué{plural} par le délai :\n")
        out += [f"\n`{m.key}`\n\n```diff\n{m.diff}\n```\n" for m in timed_out]
    return "".join(out)


# --- git ---------------------------------------------------------------------

def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd, check=True,
                          capture_output=True, encoding="utf-8").stdout


def changed_lines(base: str, cwd: Path, paths: Iterable[str] = ()) -> dict[str, set[int]]:
    """Lines changed since `base` under `paths` (default: everywhere): committed,
    uncommitted, and untracked files whole."""
    diff = _git(["diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames",
                 "--src-prefix=a/", "--dst-prefix=b/", base, "--", *paths], cwd)
    changed = parse_diff(diff)
    for path in _git(["ls-files", "--others", "--exclude-standard", "--", *paths], cwd).splitlines():
        count = len((cwd / path).read_text(encoding="utf-8", errors="replace").splitlines())
        if count:
            changed[path] = set(range(1, count + 1))
    return changed


# --- mutmut ------------------------------------------------------------------

def configure_mutmut(files: list[str], processes: int = 1) -> None:
    """Lay this run's settings over `[tool.mutmut]`, which stays the nightly's.

    `processes` run the suite the first time, when mutmut records which tests
    reach which function: in one process that is the longest step of a small run.
    The second time, on the mutants' own tests ("clean tests"), it stays in
    mutmut's process, the one every mutant is forked from: a suite that fails
    there would count every mutant as killed, and no other process can tell.

    mutmut 3 reads ./pyproject.toml and has no option for another file, so its
    reader is wrapped. The forked workers inherit the wrapped reader."""
    import mutmut.configuration as mutmut_config

    overrides: dict[str, Any] = {
        "source_paths": [PACKAGE],
        "only_mutate": files,
        "mutants_dir": MUTANTS_DIR,
        "also_copy": ALSO_COPY,
        "pytest_add_cli_args_test_selection": TESTS,
        "pytest_add_cli_args": ["--benchmark-disable", "-o", f"faulthandler_timeout={TEST_LIMIT}"],
        "pytest_add_cli_args_stats_run": ["-n", str(processes), "--dist", "worksteal"],
        "process_isolation": "fork",
    }
    project = mutmut_config._config_reader()

    def reader(key: str, default: Any) -> Any:
        return overrides[key] if key in overrides else project(key, default)

    mutmut_config._config_reader = lambda: reader
    mutmut_config.reset_config()


def mutmut(*argv: str) -> int:
    """Run a mutmut command in this process; its exit code."""
    from click.exceptions import Abort
    from mutmut.__main__ import cli

    try:
        code = cli.main(list(argv), prog_name="mutmut", standalone_mode=False)
    except SystemExit as e:  # mutmut leaves on its own, e.g. when no test covers a mutant
        code = e.code
    except Abort:  # Ctrl-C (or the time limit) outside the mutants' loop, which handles its own
        print("mutmut: interrupted", file=sys.stderr)
        return 1
    except AssertionError as e:  # how mutmut reports, e.g., a pattern that matches nothing
        print(f"mutmut: {e}", file=sys.stderr)
        return 1
    # As Python reads an exit status: None is success, a message is a failure.
    if code is None:
        return 0
    return code if isinstance(code, int) else 1


@contextlib.contextmanager
def time_limit(seconds: float | None) -> Iterator[list[bool]]:
    """Interrupt what runs inside, as Ctrl-C would, once `seconds` have gone by
    (None: never); the list it gives then holds True.

    mutmut stops its workers on Ctrl-C and keeps the verdicts it has recorded.
    The signal comes from a thread of this process, not from an interval timer:
    mutmut runs the suite in this process, and a test that sets a timer of its
    own (this file's, say) would cancel ours. A handler takes no signal before
    its own deadline, and the thread sends it again until the block is left,
    every second until a handler takes it (one that a test put in for a while
    gives it back), then every ten: an interruption a test swallows (one that
    expects KeyboardInterrupt) is raised again. It waits while mutmut writes a
    verdict file, so that the file is never cut halfway. (Python runs the
    handler in the main thread, mutmut's own: blocking the signal there would
    not do, the kernel may hand it to another thread.)"""
    fired: list[bool] = []
    if seconds is None:
        yield fired
        return
    from mutmut.mutation.data import SourceFileMutationData

    deadline = time.monotonic() + seconds
    saving = deferred = False

    def handler(signum: int, frame: object) -> None:
        nonlocal deferred
        if time.monotonic() < deadline:  # not this limit's signal
            return
        if not fired:
            fired.append(True)
        if saving:
            deferred = True
        else:
            raise KeyboardInterrupt

    save = SourceFileMutationData.save

    def held_save(self: SourceFileMutationData) -> None:
        nonlocal saving, deferred
        saving = True
        try:
            save(self)
        finally:
            saving = False
        if deferred:
            deferred = False
            raise KeyboardInterrupt

    done = threading.Event()

    def watch() -> None:
        if done.wait(seconds):
            return
        while not done.is_set():
            os.kill(os.getpid(), TIME_LIMIT_SIGNAL)
            done.wait(TIME_LIMIT_RESEND if fired else 1)

    previous = signal.signal(TIME_LIMIT_SIGNAL, handler)
    SourceFileMutationData.save = held_save  # type: ignore[method-assign]
    watcher = threading.Thread(target=watch, name="time-limit", daemon=True)
    watcher.start()
    try:
        yield fired
    finally:
        done.set()
        watcher.join()
        signal.signal(TIME_LIMIT_SIGNAL, previous)
        SourceFileMutationData.save = save  # type: ignore[method-assign]


class HangGuard:
    """A pytest plugin for one mutant's run: leaves the process with mutmut's
    timeout code once nothing has moved for `limit` seconds.

    pytest's faulthandler_timeout does not hold there: pytest cancels it as soon
    as a test fails, which leaves that test's teardown without a limit, and what
    -x leaves to the end of the session never had one.

    Nothing a test does can put it off: its thread is not one that `threading`
    lists, it sets no signal or timer, and it keeps its own clock and exit, which
    a test may replace in `time` and `os`. It needs the GIL to run: a test that
    holds it (a regex that backtracks) is left to faulthandler_timeout."""

    def __init__(self, limit: float, clock: Callable[[], float] = time.monotonic,
                 leave: Callable[[int], object] = os._exit) -> None:
        self.limit, self.clock, self.leave = limit, clock, leave
        self.moved = clock()
        _thread.start_new_thread(self._watch, ())

    def _watch(self) -> None:
        never = _thread.allocate_lock()
        never.acquire()
        while (left := self.moved + self.limit - self.clock()) > 0:
            never.acquire(timeout=left)
        self.leave(TIMEOUT_EXIT_CODE)

    def _beat(self) -> None:
        self.moved = self.clock()

    def pytest_collectreport(self) -> None:
        self._beat()

    def pytest_runtest_logstart(self) -> None:
        self._beat()

    def pytest_runtest_logreport(self) -> None:  # one for each phase of a test
        self._beat()

    def pytest_sessionfinish(self) -> None:  # before the last fixtures are torn down
        self._beat()


@contextlib.contextmanager
def hang_guard(seconds: float) -> Iterator[None]:
    """Give the pytest run of every mutant forked inside a HangGuard of `seconds`, and
    let faulthandler_timeout end it.

    Those runs only. The first ones, of the whole suite, have no mutant to kill:
    a test that is merely slow there, on a loaded machine, would fail the run of
    mutmut before it tested anything."""
    from mutmut.runners.harness import PytestRunner

    run_tests = PytestRunner.run_tests

    def guarded(self: PytestRunner, *, mutant_name: str | None, tests: Iterable[str]) -> int:
        # Without a name, it is the forced failure, run in mutmut's own process.
        if mutant_name is not None:  # in the mutant's own process, gone afterwards
            self._pytest_add_cli_args = [*self._pytest_add_cli_args,
                                         "-o", "faulthandler_exit_on_timeout=true"]
            self.execute_pytest = functools.partial(  # type: ignore[method-assign]
                self.execute_pytest, plugins=[HangGuard(seconds)])
        return run_tests(self, mutant_name=mutant_name, tests=tests)

    PytestRunner.run_tests = guarded  # type: ignore[method-assign]
    try:
        yield
    finally:
        PytestRunner.run_tests = run_tests  # type: ignore[method-assign]


def _show(key: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mutmut("show", key)
    return out.getvalue().strip()


def select_mutants(path: str, functions: list[Function], changed: set[int]) -> dict[str, Function]:
    """The mutants of `functions` in `path` whose mutated code takes in one of the
    `changed` lines, by name, with their function.

    mutmut makes them the same way here as in its run: same source, same settings
    (configure_mutmut first), so the same names. Only these can fail on a changed
    line (see mutated_lines, which looks no further than this code), and running
    the others, often most of a long function, only costs time. A mutant whose
    code mutmut does not locate is kept: its whole function counts."""
    from mutmut.mutation.file_mutation import mutate_file_contents
    from mutmut.utils.format_utils import get_mutant_name

    source = Path(path).read_text(encoding="utf-8")
    file_lines = source.splitlines()
    mutated = mutate_file_contents(path, source, None, set())
    selected: dict[str, Function] = {}
    for name in mutated.mutant_names:
        key = get_mutant_name(Path(path), name)
        function = next((f for f in functions if fnmatchcase(key, mutant_pattern(path, f.key))), None)
        if function is None:
            continue
        span = mutated.source_span_by_mutant_name.get(name)
        first, last = (span.start_line, span.end_line) if span else (function.first, function.last)
        if not changed.isdisjoint(range(first, last + 1)):
            reached = find_justification(range(first, last + 1), file_lines)
            selected[key] = replace(function, justified=reached is not None)
    return selected


def select_all(targets: dict[str, list[Function]], changed: dict[str, set[int]],
               processes: int) -> dict[str, dict[str, Function]]:
    """select_mutants for each file of `targets`, in its order; the files without
    a mutant are left out. Several files share the CPUs: parsing takes seconds each."""
    paths = list(targets)
    args = (paths, targets.values(), [changed[path] for path in paths])
    if len(paths) == 1 or processes == 1:
        found = list(map(select_mutants, *args))
    else:
        # Forked, the workers inherit configure_mutmut's settings.
        with ProcessPoolExecutor(processes, multiprocessing.get_context("fork")) as pool:
            found = list(pool.map(select_mutants, *args))
    return {path: mutants for path, mutants in zip(paths, found, strict=True) if mutants}


def load_mutants(path: str, selected: dict[str, Function]) -> list[Mutant] | None:
    """The `selected` mutants of `path` (see select_mutants), from mutmut's files;
    None without them. A mutant mutmut did not run has no line: it is counted,
    not shown."""
    from mutmut.stats import status_by_exit_code

    meta = Path(MUTANTS_DIR) / f"{path}.meta"
    if not meta.is_file():
        return None
    data = json.loads(meta.read_text(encoding="utf-8"))
    spans = data.get("source_span_by_key", {})
    file_lines = Path(path).read_text(encoding="utf-8").splitlines()
    mutants: list[Mutant] = []
    for key, code in data["exit_code_by_key"].items():
        function = selected.get(key)
        if function is None:
            continue
        status = status_by_exit_code[code]
        if status == "timeout":
            mutants.append(Mutant(key, status, frozenset(), _show(key)))
            continue
        if status not in FAILING:  # NOT_RUN included
            mutants.append(Mutant(key, status, frozenset()))
            continue
        first, last = (spans[key][0], spans[key][2]) if key in spans else (function.first, function.last)
        show = _show(key)
        lines = frozenset(mutated_lines(show, first, last, file_lines))
        found = find_justification(lines, file_lines)
        if found is None:
            mutants.append(Mutant(key, status, lines, show))
        else:
            mutants.append(Mutant(key, status, lines, show, found.reason, found.line, found.places,
                                  place_of(show, spans.get(key), key)))
    return mutants


# --- main --------------------------------------------------------------------

def _report(text: str) -> None:
    print(text)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def _output(name: str, value: str) -> None:
    """An output of the CI step, printed elsewhere."""
    line = f"{name}={value}"
    print(line)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _ranges(numbers: list[int]) -> str:
    spans: list[list[int]] = []
    for n in numbers:
        if spans and spans[-1][1] == n - 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def find_targets(changed: dict[str, set[int]]) -> dict[str, list[Function]]:
    """The functions to mutate for the `changed` lines, by file. Prints them, and
    the changed lines that mutmut does not mutate."""
    targets: dict[str, list[Function]] = {}
    not_mutated: list[str] = []
    for path, lines in sorted(changed.items()):
        functions = touched_functions((ROOT / path).read_text(encoding="utf-8"), lines)
        mutable = [f for f in functions if f.mutable]
        print(f"{path}: {', '.join(f.key for f in mutable) or 'no function to mutate'}")
        if mutable:
            targets[path] = mutable
        not_mutated += [f"{path}: {f.key} (decorated, or in a nested class)" for f in functions
                        if not f.mutable]
        outside = [n for n in sorted(lines) if not any(f.first <= n <= f.last for f in functions)]
        if outside:
            not_mutated.append(f"{path}: lines {_ranges(outside)} (outside any function)")
    if not_mutated:
        print("Changed, but mutmut does not mutate:\n  " + "\n  ".join(not_mutated))
    return targets


def _changed_targets(ref: str | None, shard: Shard = WHOLE) -> (
        int | tuple[str, dict[str, set[int]], dict[str, list[Function]]]):
    """The base, the changed lines and the functions to mutate, by file; the exit
    code of the command when git fails or, as reported, there is nothing to mutate."""
    try:
        base = ref or _git(["merge-base", "HEAD", "origin/main"], ROOT).strip()
        changed = {p: n for p, n in changed_lines(base, ROOT, [PACKAGE]).items() if is_target(p)}
    except subprocess.CalledProcessError as e:
        print(f"git failed: {' '.join(e.cmd)}\n{e.stderr}", file=sys.stderr)
        return 2
    if not changed:
        _report(f"{title(shard)}Aucun module Python de `{PACKAGE}` modifié depuis `{base_label(base)}` : rien à muter.")
        return 0
    targets = find_targets(changed)
    if not targets:
        _report(f"{title(shard)}Aucune fonction que mutmut sait muter parmi les lignes modifiées : rien à muter.")
        return 0
    return base, changed, targets


def _main_plan(ref: str | None) -> int:
    """--plan: the shards of the diff, as the JSON list a CI matrix reads."""
    found = _changed_targets(ref)
    if isinstance(found, int):
        if found == 0:
            _output("shards", "[]")
        return found
    _, changed, targets = found
    lines = sum(any(f.first <= n <= f.last for f in functions)
                for path, functions in targets.items() for n in changed[path])
    print(f"Changed lines to mutate: {lines}")
    _output("shards", json.dumps([str(shard) for shard in plan(lines)]))
    return 0


def main(argv: list[str] | None = None) -> int:
    started = time.monotonic()
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--base", help="commit to diff against (default: merge base with origin/main)")
    parser.add_argument("--max-children", type=int, help=f"mutmut workers (default: {WORKERS_PER_CPU} per CPU)")
    parser.add_argument("--time-limit", type=float, metavar="MIN",
                        help="stop mutmut this many minutes after the start and report what it tested "
                             "(default: no limit)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--shard", type=parse_shard, metavar="I/N", default=WHOLE,
                      help="test only the I-th of N equal parts of the mutants (default: all of them)")
    mode.add_argument("--plan", action="store_true",
                      help="run nothing: say how many shards the diff is worth, as the step output `shards`")
    args = parser.parse_args(argv)
    if args.plan:
        return _main_plan(args.base)
    if sys.platform == "win32":
        print("mutmut forks one process per mutant: run this on Linux, e.g. in Coder", file=sys.stderr)
        return 2
    for module, package in (("mutmut", "mutmut"), ("xdist", "pytest-xdist")):
        if importlib.util.find_spec(module) is None:
            print(f"{package} is missing: pip install -r requirements-dev.lock", file=sys.stderr)
            return 2

    os.chdir(ROOT)
    found = _changed_targets(args.base, args.shard)
    if isinstance(found, int):
        return found
    base, changed, targets = found
    cpus = os.cpu_count() or 1
    workers = args.max_children or WORKERS_PER_CPU * cpus
    processes = min(cpus, workers)  # of the suite, and of what comes before it
    heading = title(args.shard)
    configure_mutmut(sorted(targets), processes)
    selected = select_all(targets, changed, processes)
    overall = sum(len(mutants) for mutants in selected.values())
    print(f"Mutants on the changed lines: {overall}")
    if not selected:
        _report(f"{heading}mutmut ne produit aucun mutant sur les lignes modifiées : rien à tester.")
        return 0
    together = {key: f"{path}:{f.key}" for path, mutants in selected.items()
                for key, f in mutants.items() if f.justified}
    names = args.shard.of([key for mutants in selected.values() for key in mutants], together)
    if args.shard.count > 1:
        print(f"Mutants of shard {args.shard}: {len(names)}")
        if not names:
            _report(f"{heading}Aucun des {overall} mutants des lignes modifiées ne revient à ce lot : rien à tester.")
            return 0
        kept = set(names)
        selected = {path: mine for path, mutants in selected.items()
                    if (mine := {key: f for key, f in mutants.items() if key in kept})}
    shutil.rmtree(MUTANTS_DIR, ignore_errors=True)
    limit = None if args.time_limit is None else args.time_limit * 60 - (time.monotonic() - started)
    with time_limit(limit) as stopped, hang_guard(HANG_LIMIT):
        code = mutmut("run", "--max-children", str(workers), *names)
    by_path = {path: load_mutants(path, mine) for path, mine in selected.items()}
    mutants = [m for loaded in by_path.values() for m in loaded or []]
    untested = len(set(names) - {m.key for m in mutants if m.status != NOT_RUN})
    if stopped:
        print(f"Stopped at the time limit ({args.time_limit:g} min): {untested} of {len(names)} mutants not tested")
    elif None in by_path.values() or code != 0 or untested or {m.key for m in mutants} != set(names):
        _report(f"{heading}mutmut a échoué (code {code}) : voir le journal du job.")
        return 2

    undetected = [m for path, loaded in by_path.items()
                  for m in judge(failing_on_changed(loaded or [], changed[path]))]
    survivors = [m for m in undetected if not m.reason]
    excused = [m for m in undetected if m.reason]
    for m in undetected:
        note = f"equivalent: {m.reason}" if m.reason else m.overreach
        print(f"\n{m.diff}" + (f"\n({note})" if note else ""))
    _report(summary(survivors, total=len(names), base=base, excused=excused,
                    untested=untested, limit=args.time_limit or 0, shard=args.shard, overall=overall,
                    timed_out=[m for m in mutants if m.status == "timeout"]))
    return 1 if survivors or untested else 0


if __name__ == "__main__":
    sys.exit(main())
