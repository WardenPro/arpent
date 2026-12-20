#!/usr/bin/env python3
"""Mutation testing of the lines a branch changed (mutmut 3, Linux only).

    python scripts/mutate_diff.py [--base <ref>] [--max-children N]

Takes the Python modules of `arpent/` changed since `--base` (default: the
merge base with origin/main; committed, uncommitted and untracked work alike),
has mutmut run the mutants of the functions that contain a changed line whose
mutated code takes in a changed line (a mutant of an unchanged line of such a
function could fail nothing, so it is not run), and fails on every mutant left
undetected on a changed line. Each one is printed with
`mutmut show`: kill it with a test or, when no test can (the same behaviour
for every input), say why next to the code, on the mutated line or in the
comment right above it:

    # equivalent mutant: SQL keywords are case-insensitive

Such a survivor is excused, not failed, and listed with its reason.

mutmut only mutates the body of top-level functions and of the methods of
top-level classes, and skips decorated ones (@staticmethod and @classmethod
aside). The changed lines it cannot mutate are listed, not failed.

The run has its own mutmut configuration, laid over `[tool.mutmut]` of
pyproject.toml (the nightly run's) without changing it, and its own directory,
`mutants-diff/`, emptied first. mutmut forks: on Windows, run this in Coder.

Exit codes: 0 nothing undetected on a changed line but excused survivors (or
nothing to mutate, as printed), 1 survivors, 2 usage, git or mutmut error.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "arpent/"
MUTANTS_DIR = "mutants-diff"
# mutmut runs the suite inside a copy of the project that holds the package, the
# tests and what it is told to copy. These are the other files the tests read;
# when a test starts reading a new one, the run stops at once and names the test.
ALSO_COPY = [".github/", ".devcontainer/", ".dockerignore", ".env.example", "deploy/", "docker/", "e2e/", "scripts/"]
# The schemathesis pass checks status codes against the schema and the
# benchmarks time 20 000 listings: neither checks a result, and every mutant of
# a function they reach would pay for them again (about a minute for the fuzz).
# test_verify checks the CI's commands against the whole checkout, frontend/
# included, which the copy does not hold: it tests no result of the package.
# The .env.example check reads the package's text, where mutmut writes every
# mutant of a file at once: `os.getenv("XXARPENT_CACHE_DBXX")` fails it for any
# changed file that reads a variable, and it can tell no mutant from another.
TESTS = ["tests/", "--ignore=tests/test_api_fuzz.py", "--ignore=tests/test_benchmarks.py",
         "--ignore=tests/test_verify.py",
         "--deselect=tests/test_config_files.py::test_env_example_lists_every_variable_the_code_reads"]
# mutmut's workers, per CPU. A mutant that hangs a test (a task that never ends,
# say) holds its worker, without CPU, until mutmut's time limit: 15 times the
# time of the tests that cover its function, nine minutes each for eight mutants
# of one PR. With twice as many workers as CPUs, the others keep the CPUs busy
# meanwhile. The limit is wall-clock time, so a busy CPU stretches it: at most
# twice, where a survivor ran up to 2.5 times its estimate on its own, far from 15.
WORKERS_PER_CPU = 2
# Verdicts that leave a changed line untested.
FAILING = frozenset({"survived", "no tests", "not checked"})
SEPARATOR = "ǁ"  # mutmut's, between a class and a method name
TITLE = "### Mutation du diff (Python)\n\n"

# The comment that excuses a survivor: on the mutated line, or in the block of
# comment lines right above it, where the reason may go on over the next lines.
JUSTIFICATION = re.compile(r"#\s*equivalent mutant:\s*(\S.*?)\s*$")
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


@dataclass(frozen=True)
class Mutant:
    key: str
    status: str
    lines: frozenset[int]  # lines of the source file that the mutant changes
    diff: str = ""
    reason: str = ""  # why it is equivalent, as written in the code; "" if not said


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


def justification(lines: Iterable[int], file_lines: list[str]) -> str:
    """Why the mutant of `lines` is equivalent, as written next to them; "" if not.

    The marker goes on a mutated line itself, or in the comment lines right
    above one, where the reason may run on over the comment lines that follow."""
    for n in sorted(lines):
        if not 1 <= n <= len(file_lines):
            continue
        inline = JUSTIFICATION.search(file_lines[n - 1])
        if inline:
            return inline[1]
        top = n - 1
        while top > 0 and _comment(file_lines[top - 1]) is not None:
            top -= 1
        block = file_lines[top:n - 1]
        for i, text in enumerate(block):
            found = JUSTIFICATION.search(text)
            if found:
                more = [_comment(t) or "" for t in block[i + 1:]]
                return " ".join([found[1], *more]).strip()
    return ""


def failing_on_changed(mutants: Iterable[Mutant], changed: set[int]) -> list[Mutant]:
    """The mutants left undetected on one of the `changed` lines."""
    return [m for m in mutants if m.status in FAILING and not m.lines.isdisjoint(changed)]


def base_label(base: str) -> str:
    """How the report names `base`: a full commit SHA cut to 12 characters, a
    named ref (`origin/main`, a branch, `HEAD~1`) or a short SHA left whole."""
    return base[:12] if _SHA.fullmatch(base) else base


def summary(survivors: list[Mutant], *, total: int, base: str,
            excused: Iterable[Mutant] = ()) -> str:
    """Markdown for the run's summary on GitHub (in French, like the other ones).

    `survivors` fail the run; `excused` are the survivors whose equivalence the
    code explains, listed with their reason so that the review reads each one."""
    head = f"{TITLE}Base `{base_label(base)}` : {total} mutants sur les lignes modifiées"
    excused = list(excused)
    if survivors:
        plural = "s" if len(survivors) > 1 else ""
        out = [f"{head}, **{len(survivors)} survivant{plural}** "
               "(à tuer par un test ou, s'il est équivalent, à justifier dans le code : "
               "`# equivalent mutant: <raison>`) :\n"]
        out += [f"\n`{m.key}` ({m.status})\n\n```diff\n{m.diff}\n```\n" for m in survivors]
    elif excused:
        out = [f"{head}, aucun survivant non justifié.\n"]
    else:
        return f"{head}, aucun ne survit.\n"
    if excused:
        plural = "s" if len(excused) > 1 else ""
        out.append(f"\n{len(excused)} mutant{plural} équivalent{plural}, justifié{plural} "
                   "dans le code :\n")
        out += [f"\n`{m.key}` ({m.status}) : {m.reason}\n\n```diff\n{m.diff}\n```\n"
                for m in excused]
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

def configure_mutmut(files: list[str]) -> None:
    """Lay this run's settings over `[tool.mutmut]`, which stays the nightly's.

    mutmut 3 reads ./pyproject.toml and has no option for another file, so its
    reader is wrapped. The forked workers inherit the wrapped reader."""
    import mutmut.configuration as mutmut_config

    overrides: dict[str, Any] = {
        "source_paths": [PACKAGE],
        "only_mutate": files,
        "mutants_dir": MUTANTS_DIR,
        "also_copy": ALSO_COPY,
        "pytest_add_cli_args_test_selection": TESTS,
        "pytest_add_cli_args": ["--benchmark-disable"],
        "process_isolation": "fork",
    }
    project = mutmut_config._config_reader()

    def reader(key: str, default: Any) -> Any:
        return overrides[key] if key in overrides else project(key, default)

    mutmut_config._config_reader = lambda: reader
    mutmut_config.reset_config()


def mutmut(*argv: str) -> int:
    """Run a mutmut command in this process; its exit code."""
    from mutmut.__main__ import cli

    try:
        code = cli.main(list(argv), prog_name="mutmut", standalone_mode=False)
    except SystemExit as e:  # mutmut leaves on its own, e.g. when no test covers a mutant
        code = e.code
    except AssertionError as e:  # how mutmut reports, e.g., a pattern that matches nothing
        print(f"mutmut: {e}", file=sys.stderr)
        return 1
    # As Python reads an exit status: None is success, a message is a failure.
    if code is None:
        return 0
    return code if isinstance(code, int) else 1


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

    mutated = mutate_file_contents(path, Path(path).read_text(encoding="utf-8"), None, set())
    selected: dict[str, Function] = {}
    for name in mutated.mutant_names:
        key = get_mutant_name(Path(path), name)
        function = next((f for f in functions if fnmatchcase(key, mutant_pattern(path, f.key))), None)
        if function is None:
            continue
        span = mutated.source_span_by_mutant_name.get(name)
        first, last = (span.start_line, span.end_line) if span else (function.first, function.last)
        if not changed.isdisjoint(range(first, last + 1)):
            selected[key] = function
    return selected


def load_mutants(path: str, selected: dict[str, Function]) -> list[Mutant] | None:
    """The `selected` mutants of `path` (see select_mutants), from mutmut's files;
    None without them."""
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
        if status not in FAILING:
            mutants.append(Mutant(key, status, frozenset()))
            continue
        first, last = (spans[key][0], spans[key][2]) if key in spans else (function.first, function.last)
        show = _show(key)
        lines = frozenset(mutated_lines(show, first, last, file_lines))
        mutants.append(Mutant(key, status, lines, show, justification(lines, file_lines)))
    return mutants


# --- main --------------------------------------------------------------------

def _report(text: str) -> None:
    print(text)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def _ranges(numbers: list[int]) -> str:
    spans: list[list[int]] = []
    for n in numbers:
        if spans and spans[-1][1] == n - 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--base", help="commit to diff against (default: merge base with origin/main)")
    parser.add_argument("--max-children", type=int, help=f"mutmut workers (default: {WORKERS_PER_CPU} per CPU)")
    args = parser.parse_args(argv)
    if sys.platform == "win32":
        print("mutmut forks one process per mutant: run this on Linux, e.g. in Coder", file=sys.stderr)
        return 2
    if importlib.util.find_spec("mutmut") is None:
        print("mutmut is missing: pip install -r requirements-dev.lock", file=sys.stderr)
        return 2

    os.chdir(ROOT)
    try:
        base = args.base or _git(["merge-base", "HEAD", "origin/main"], ROOT).strip()
        changed = {p: n for p, n in changed_lines(base, ROOT, [PACKAGE]).items() if is_target(p)}
    except subprocess.CalledProcessError as e:
        print(f"git failed: {' '.join(e.cmd)}\n{e.stderr}", file=sys.stderr)
        return 2
    if not changed:
        _report(f"{TITLE}Aucun module Python de `{PACKAGE}` modifié depuis `{base_label(base)}` : rien à muter.")
        return 0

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
    if not targets:
        _report(f"{TITLE}Aucune fonction que mutmut sait muter parmi les lignes modifiées : rien à muter.")
        return 0

    configure_mutmut(sorted(targets))
    selected = {path: select_mutants(path, functions, changed[path]) for path, functions in targets.items()}
    selected = {path: found for path, found in selected.items() if found}
    print(f"Mutants on the changed lines: {sum(len(found) for found in selected.values())}")
    if not selected:
        _report(f"{TITLE}mutmut ne produit aucun mutant sur les lignes modifiées : rien à tester.")
        return 0
    shutil.rmtree(MUTANTS_DIR, ignore_errors=True)
    workers = args.max_children or WORKERS_PER_CPU * (os.cpu_count() or 1)
    code = mutmut("run", "--max-children", str(workers), *(key for found in selected.values() for key in found))
    by_path = {path: load_mutants(path, found) for path, found in selected.items()}
    mutants = [m for found in by_path.values() for m in found or []]
    if (None in by_path.values() or code != 0
            or {m.key for m in mutants} != {key for found in selected.values() for key in found}):
        _report(f"{TITLE}mutmut a échoué (code {code}) : voir le journal du job.")
        return 2

    undetected = [m for path, found in by_path.items() for m in failing_on_changed(found or [], changed[path])]
    survivors = [m for m in undetected if not m.reason]
    excused = [m for m in undetected if m.reason]
    for m in undetected:
        print(f"\n{m.diff}" + (f"\n(equivalent: {m.reason})" if m.reason else ""))
    _report(summary(survivors, total=len(mutants), base=base, excused=excused))
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
