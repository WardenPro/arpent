"""`scripts/bench_compare.py`: what makes the nightly benchmark job red."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("bench_compare", ROOT / "scripts/bench_compare.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def run(tool, monkeypatch, tmp_path):
    """`main` on made-up times: a list of runs per checkout, in ms."""
    def go(before, now):
        calls = []
        times = {tmp_path: iter(before), tool.HERE: iter(now)}

        def pytest_run(cmd, *, cwd, check, stdout):
            assert check and cmd[1:4] == ["-m", "pytest", "tests/test_benchmarks.py"]
            calls.append((cwd, cmd[0]))
            out = next(a.split("=")[1] for a in cmd if a.startswith("--benchmark-json="))
            Path(out).write_text(json.dumps({"benchmarks": [
                {"name": n, "stats": {"median": ms / 1000}} for n, ms in next(times[cwd]).items()]}))

        monkeypatch.setattr(tool.subprocess, "run", pytest_run)
        return tool.main([str(tmp_path), str(tmp_path / "python")]), calls
    return go


def test_each_checkout_runs_with_its_own_python_in_turn(run, tool, tmp_path):
    code, calls = run([{"a": 10}] * 3, [{"a": 10}] * 3)
    old, new = (tmp_path, str(tmp_path / "python")), (tool.HERE, sys.executable)
    assert code == 0
    assert calls == [old, new, new, old, old, new]


def test_the_best_run_counts_and_a_fifth_slower_is_red(run, capsys):
    before = [{"a": 10, "b": 50}, {"a": 30, "b": 50}, {"a": 30, "b": 50}]
    assert run(before, [{"a": 40, "b": 50}, {"a": 40, "b": 50}, {"a": 11.9, "b": 50}])[0] == 0
    assert "| a | 10.0 | 11.9 | +19% |" in capsys.readouterr().out
    assert run(before, [{"a": 12.2, "b": 40}] * 3)[0] == 1
    out = capsys.readouterr().out
    assert "| a | 10.0 | 12.2 | +22% ❌ |" in out and "| b | 50.0 | 40.0 | -20% |" in out
    assert out.rstrip().endswith("Plus de 20% plus lent que la référence : a")


def test_a_benchmark_of_one_checkout_is_shown_not_compared(run, capsys):
    assert run([{"a": 10, "gone": 5}] * 3, [{"a": 10, "new": 900}] * 3)[0] == 0
    out = capsys.readouterr().out
    assert "| gone | 5.0 | — | non comparé |" in out
    assert "| new | — | 900.0 | non comparé |" in out


def test_it_asks_for_the_reference(tool, capsys):
    assert tool.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_the_nightly_job_reruns_the_reference(tool):
    """Never a comparison with times measured on another machine."""
    job = (ROOT / ".github/workflows/nightly.yml").read_text().split("  benchmarks:")[1]
    job = re.split(r"\n  \w+:\n", job)[0]
    assert "python scripts/bench_compare.py ../reference ../reference/.venv/bin/python" in job
    assert "--benchmark-compare" not in job
    # Without `shell: bash` a step has no pipefail: `| tee` would turn a red run green.
    assert "shell: bash" in job.split("- name: Run and compare")[1].split("run: |")[0]
