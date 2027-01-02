"""Benchmarks of this checkout against those of a reference one, on this machine.

    python scripts/bench_compare.py ../reference ../reference/.venv/bin/python

A time is only worth another one measured on the same machine: GitHub's differ
by more than half between two nights, for the same code. So the nightly job
does not compare its times with those kept from the last good night: it runs the
code of that night again, here, in turn with today's, and compares the two.

Each checkout runs its own `tests/test_benchmarks.py` with its own Python and
packages, ROUNDS times; a benchmark's time is the best of its medians. One that
only one checkout has is shown and not compared. Exits 1 when one is more than
LIMIT slower.
"""
from __future__ import annotations

import json
import subprocess  # nosec B404 — runs pytest, fixed arguments
import sys
import tempfile
from pathlib import Path

ROUNDS = 3
LIMIT = 0.20
HERE = Path(__file__).resolve().parent.parent


def measure(root: Path, python: str, out: Path) -> dict[str, float]:
    """One run of the benchmarks of `root`: the median of each, in ms."""
    subprocess.run(  # nosec B603
        [python, "-m", "pytest", "tests/test_benchmarks.py", "--benchmark-only",
         f"--benchmark-json={out}", "-q"],
        cwd=root, check=True, stdout=sys.stderr)
    return {b["name"]: b["stats"]["median"] * 1000
            for b in json.loads(out.read_text())["benchmarks"]}


def best(runs: list[dict[str, float]]) -> dict[str, float]:
    """The best time of each benchmark: what slows a run down is never the code."""
    return {name: min(run[name] for run in runs) for name in runs[0]}


def report(before: dict[str, float], now: dict[str, float]) -> tuple[str, list[str]]:
    """The table of the two, and the benchmarks that are too slow."""
    lines = ["| benchmark | référence (ms) | maintenant (ms) | écart |", "|---|---|---|---|"]
    slow = []
    for name in sorted(before | now):
        if name not in before or name not in now:
            shown = [f"{times[name]:.1f}" if name in times else "—" for times in (before, now)]
            lines.append(f"| {name} | {shown[0]} | {shown[1]} | non comparé |")
            continue
        change = now[name] / before[name] - 1
        if change > LIMIT:
            slow.append(name)
        lines.append(f"| {name} | {before[name]:.1f} | {now[name]:.1f} "
                     f"| {change:+.0%}{' ❌' if change > LIMIT else ''} |")
    return "\n".join(lines), slow


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: bench_compare.py <reference checkout> <its python>", file=sys.stderr)
        return 2
    # `absolute`, not `resolve`: a virtualenv's Python is a link to the system's.
    sides = [(Path(argv[0]).resolve(), str(Path(argv[1]).absolute())), (HERE, sys.executable)]
    runs: list[list[dict[str, float]]] = [[], []]
    with tempfile.TemporaryDirectory() as tmp:
        for turn in range(ROUNDS):
            # The order alternates: a machine that slows down slows both alike.
            for side in (0, 1) if turn % 2 == 0 else (1, 0):
                runs[side].append(measure(*sides[side], Path(tmp) / "run.json"))
    table, slow = report(best(runs[0]), best(runs[1]))
    print(table)
    if slow:
        print(f"\nPlus de {LIMIT:.0%} plus lent que la référence : {', '.join(slow)}")
    return 1 if slow else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
