"""scripts/mutate_diff.py: which lines a branch changed, which functions mutmut
should mutate for them, and which survivors are on those lines."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterable, Iterator
from fnmatch import fnmatchcase
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.exceptions import Abort

# Named after its path, the way mutmut names it, so that the script's own
# mutation run can tell which tests cover which of its functions.
_SPEC = importlib.util.spec_from_file_location(
    "scripts.mutate_diff", Path(__file__).resolve().parent.parent / "scripts" / "mutate_diff.py")
assert _SPEC and _SPEC.loader
mutate_diff = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = mutate_diff
_SPEC.loader.exec_module(mutate_diff)

Function = mutate_diff.Function
Mutant = mutate_diff.Mutant
Shard = mutate_diff.Shard


# --- git diff -U0 -> changed lines -------------------------------------------

def test_a_modified_hunk_gives_its_new_side_lines():
    diff = textwrap.dedent("""\
        diff --git a/arpent/x.py b/arpent/x.py
        index 1111111..2222222 100644
        --- a/arpent/x.py
        +++ b/arpent/x.py
        @@ -10,2 +10,3 @@ def f():
        -    a = 1
        -    b = 2
        +    a = 10
        +    b = 20
        +    c = 30
        @@ -40 +41 @@ def g():
        -    return 1
        +    return 2
        """)
    assert mutate_diff.parse_diff(diff) == {"arpent/x.py": {10, 11, 12, 41}}


def test_a_pure_deletion_changes_no_line():
    diff = textwrap.dedent("""\
        --- a/arpent/x.py
        +++ b/arpent/x.py
        @@ -5,2 +4,0 @@ def f():
        -    a = 1
        -    b = 2
        """)
    assert mutate_diff.parse_diff(diff) == {}


def test_new_and_deleted_files():
    diff = textwrap.dedent("""\
        --- /dev/null
        +++ b/arpent/new.py
        @@ -0,0 +1,3 @@
        +import os
        +
        +X = 1
        --- a/arpent/gone.py
        +++ /dev/null
        @@ -1,2 +0,0 @@
        -import os
        -Y = 2
        """)
    assert mutate_diff.parse_diff(diff) == {"arpent/new.py": {1, 2, 3}}


def test_content_that_looks_like_a_header_stays_content():
    # A removed "-- note" and an added "++ b/other.py" print as "--- note" and
    # "+++ b/other.py" inside the hunk: they are lines, not a new file, even the
    # last line of the hunk.
    diff = textwrap.dedent("""\
        --- a/arpent/x.py
        +++ b/arpent/x.py
        @@ -3,2 +3,2 @@
        --- note
        -@@ -1 +1 @@
        +x = 1
        +++ b/other.py
        \\ No newline at end of file
        @@ -9 +9 @@
        -a
        +b
        """)
    assert mutate_diff.parse_diff(diff) == {"arpent/x.py": {3, 4, 9}}


@pytest.mark.parametrize(("field", "path"), [
    # What git prints (core.quotePath=false): a tab after a path with a space,
    # C-style quotes around one with a quote, a backslash or a control character.
    ("b/arpent/a b.py\t", "arpent/a b.py"),
    ('"b/arpent/q\\"t.py"', 'arpent/q"t.py'),
    ('"b/arpent/a \\\\b.py"\t', "arpent/a \\b.py"),
    ('"b/arpent/\\a\\b\\t\\n\\v\\f\\r\\303\\251é.py"', "arpent/\a\b\t\n\v\f\réé.py"),
    ('"b/arpent/"', "arpent/"),
    ('"', '"'),
])
def test_paths_are_read_as_git_prints_them(field, path):
    diff = f"--- {field}\n+++ {field}\n@@ -1 +1 @@\n-a\n+b\n"
    assert mutate_diff.parse_diff(diff) == {path: {1}}


@pytest.mark.parametrize(("path", "expected"), [
    ("arpent/tools/borrowing.py", True),
    ("arpent/api/__init__.py", True),
    ("arpent/api/__main__.py", False),
    ("arpent/appdb/migrations/versions/0005_alerts.py", False),
    ("arpent/appdb/migrations/env.py", False),
    ("arpent/tests/test_x.py", False),
    ("arpent/tests/helpers.py", False),
    ("arpent/test/helpers.py", False),
    ("arpent/test_helpers.py", False),
    ("arpent/x_test.py", False),
    ("arpent/conftest.py", False),
    ("arpent/web/static/map.js", False),
    ("arpent/data.pyi", False),
    ("tests/test_borrowing.py", False),
    ("scripts/mutate_diff.py", False),
    ("e2e/arpent/x.py", False),
])
def test_targets_are_the_python_modules_of_the_package(path, expected):
    assert mutate_diff.is_target(path) is expected


# --- changed lines -> functions mutmut can mutate ----------------------------

SOURCE = textwrap.dedent("""\
    import os

    X = 1


    def top(a):
        return a + 1


    @decorator
    def decorated():
        return 2


    class C:
        attr = 3

        def method(self):
            return 4

        @staticmethod
        def static():
            return 5

        @property
        def prop(self):
            return 6

        @classmethod
        @cache
        def stacked(cls):
            return 7

        class Inner:
            def deep(self):
                return 8


    async def coro():
        def nested():
            return 9
        return nested()


    class D:
        @classmethod
        def make(cls):
            return 10
    """)


def _line(text: str) -> int:
    return SOURCE.splitlines().index(text) + 1


def test_a_changed_body_line_targets_its_function():
    assert mutate_diff.touched_functions(SOURCE, {_line("    return a + 1")}) == [
        Function("x_top", 6, 7, mutable=True)]


def test_module_and_class_level_lines_target_nothing():
    lines = {_line("X = 1"), _line("    attr = 3"), _line("import os")}
    assert mutate_diff.touched_functions(SOURCE, lines) == []


def test_methods_are_named_after_their_class():
    lines = {_line("        return 4"), _line("        return 5")}
    assert mutate_diff.touched_functions(SOURCE, lines) == [
        Function("xǁCǁmethod", 18, 19, mutable=True),
        Function("xǁCǁstatic", 21, 23, mutable=True)]


def test_decorated_functions_and_nested_classes_are_not_mutable():
    # mutmut leaves them alone: decorators run at import time, and only the
    # direct methods of a top-level class get trampolines.
    lines = {_line("    return 2"), _line("        return 6"), _line("        return 7"),
             _line("            return 8")}
    assert mutate_diff.touched_functions(SOURCE, lines) == [
        Function("x_decorated", 10, 12, mutable=False),
        Function("xǁCǁprop", 25, 27, mutable=False),
        Function("xǁCǁstacked", 29, 32, mutable=False),
        Function("xǁC.Innerǁdeep", 35, 36, mutable=False)]


def test_a_lone_staticmethod_or_classmethod_is_mutable():
    lines = {_line("        return 5"), _line("        return 10")}
    assert mutate_diff.touched_functions(SOURCE, lines) == [
        Function("xǁCǁstatic", 21, 23, mutable=True),
        Function("xǁDǁmake", 46, 48, mutable=True)]


def test_a_decorator_line_belongs_to_its_function():
    assert mutate_diff.touched_functions(SOURCE, {_line("    @staticmethod")}) == [
        Function("xǁCǁstatic", 21, 23, mutable=True)]


def test_a_nested_function_is_mutated_with_the_outer_one():
    assert mutate_diff.touched_functions(SOURCE, {_line("        return 9")}) == [
        Function("x_coro", 39, 42, mutable=True)]


def test_the_first_and_last_lines_of_a_function_count():
    assert mutate_diff.touched_functions(SOURCE, {6}) == [Function("x_top", 6, 7, mutable=True)]
    assert mutate_diff.touched_functions(SOURCE, {7}) == [Function("x_top", 6, 7, mutable=True)]
    assert mutate_diff.touched_functions(SOURCE, {5, 8, 9}) == []


@pytest.mark.parametrize(("path", "key", "pattern"), [
    ("arpent/tools/borrowing.py", "x_annuity_factor", "arpent.tools.borrowing.x_annuity_factor__mutmut_*"),
    ("arpent/api/__init__.py", "xǁAppǁrun", "arpent.api.xǁAppǁrun__mutmut_*"),
    ("arpent/store.py", "x_get", "arpent.store.x_get__mutmut_*"),
])
def test_mutant_patterns_follow_mutmut_names(path, key, pattern):
    assert mutate_diff.mutant_pattern(path, key) == pattern


# --- survivors -> the ones on a changed line ---------------------------------

FILE = textwrap.dedent("""\
    class C:
        def f(self, a, b):
            return g(
                a,
                b,
            )

        def h(self, x):
            return x + 1
    """).splitlines()


def test_the_mutated_line_is_found_in_the_span_of_the_mutant():
    # `mutmut show` prints the function on its own, dedented: line numbers and
    # indentation are the function's, not the file's.
    show = textwrap.dedent("""\
        # arpent.x.xǁCǁf__mutmut_2: survived
        --- arpent/x.py
        +++ arpent/x.py
        @@ -2,5 +2,4 @@
             return g(
                 a,
        -        b,
             )""")
    assert mutate_diff.mutated_lines(show, 3, 6, FILE) == {5}
    assert mutate_diff.mutated_lines(show, 3, 4, FILE) == {3, 4}


def test_an_operator_mutant_is_on_its_own_line():
    show = "--- arpent/x.py\n+++ arpent/x.py\n@@ -1,2 +1,2 @@\n def h(self, x):\n-    return x + 1\n+    return x - 1"
    assert mutate_diff.mutated_lines(show, 9, 9, FILE) == {9}


def test_an_unindented_line_is_found_too():
    show = "--- arpent/y.py\n+++ arpent/y.py\n@@ -1,2 +1,2 @@\n-def f(a=1):\n+def f(a=2):\n     return a"
    assert mutate_diff.mutated_lines(show, 1, 2, ["def f(a=1):", "    return a"]) == {1}


def test_without_a_removed_line_the_whole_span_counts():
    show = "--- arpent/x.py\n+++ arpent/x.py\n@@ -1 +1,2 @@\n def h(self, x):\n+    pass"
    assert mutate_diff.mutated_lines(show, 8, 9, FILE) == {8, 9}


def _mutant(status: str, *lines: int) -> Any:  # a Mutant
    return Mutant(f"arpent.x.x_f__mutmut_{status}_{lines}", status, frozenset(lines))


def test_only_survivors_on_changed_lines_are_kept():
    kept = [_mutant("survived", 4), _mutant("no tests", 7, 8)]
    # A mutant left unrun is counted apart: the command stopped, or mutmut failed.
    dropped = [_mutant("survived", 5), _mutant("killed", 4), _mutant("timeout", 4),
               _mutant("caught by type check", 4), _mutant("no tests", 1, 2), _mutant("not checked", 9)]
    assert mutate_diff.failing_on_changed(dropped + kept, {3, 4, 8, 9}) == kept


SHA = "0123456789abcdef0123456789abcdef01234567"
HEAD = "### Mutation du diff (Python)\n\nBase `0123456789ab` : 12 mutants sur les lignes modifiées"


@pytest.mark.parametrize(("base", "label"), [
    (SHA, "0123456789ab"),                                   # a full SHA, as merge-base prints it
    ("origin/claude/mypy-tri", "origin/claude/mypy-tri"),    # a branch: never cut
    ("origin/main", "origin/main"),
    ("HEAD~1", "HEAD~1"),
    ("abc123", "abc123"),                                    # a short SHA, already short
    (SHA[:39], SHA[:39]),                                    # hex, but not a whole SHA
    (SHA + "8", SHA + "8"),
    ("0123456789abcdef0123456789abcdef0123456g", "0123456789abcdef0123456789abcdef0123456g"),
])
def test_the_base_is_shortened_only_when_it_is_a_full_sha(base, label):
    assert mutate_diff.base_label(base) == label


def test_the_summary_names_a_branch_base_whole():
    text = mutate_diff.summary([], total=12, base="origin/claude/mypy-tri")
    assert text.startswith("### Mutation du diff (Python)\n\nBase `origin/claude/mypy-tri` : 12 mutants")


def test_the_summary_lists_each_survivor_with_its_diff():
    survivor = Mutant("arpent.x.x_f__mutmut_3", "survived", frozenset({4}), "-    return 1\n+    return 2")
    assert mutate_diff.summary([survivor], total=12, base=SHA) == (
        f"{HEAD}, **1 survivant** "
        "(à tuer par un test ou, s'il est équivalent, à justifier dans le code : "
        "`# equivalent mutant: <raison>`) :\n"
        "\n`arpent.x.x_f__mutmut_3` (survived)\n\n```diff\n-    return 1\n+    return 2\n```\n")


def test_the_summary_counts_the_survivors():
    two = [Mutant(f"arpent.x.x_f__mutmut_{n}", "no tests", frozenset({4}), "d") for n in (1, 2)]
    text = mutate_diff.summary(two, total=12, base=SHA)
    assert text.startswith(f"{HEAD}, **2 survivants** (")
    assert "```\n\n`arpent.x.x_f__mutmut_2` (no tests)" in text


def test_the_summary_says_so_when_nothing_survives():
    assert mutate_diff.summary([], total=12, base=SHA) == (
        f"{HEAD}, aucun ne survit.\n")


EXCUSED = Mutant("arpent.x.x_f__mutmut_7", "survived", frozenset({4}),
                 '-    sql = "IS NULL"\n+    sql = "is null"', "SQL keywords are case-insensitive")


def test_the_summary_lists_the_excused_survivors_with_their_reason():
    assert mutate_diff.summary([], total=12, base=SHA, excused=[EXCUSED]) == (
        f"{HEAD}, aucun survivant non justifié.\n"
        "\n1 mutant équivalent, justifié dans le code :\n"
        "\n`arpent.x.x_f__mutmut_7` (survived) : SQL keywords are case-insensitive\n"
        '\n```diff\n-    sql = "IS NULL"\n+    sql = "is null"\n```\n')


def test_the_summary_lists_both_the_failing_and_the_excused():
    survivor = Mutant("arpent.x.x_f__mutmut_3", "survived", frozenset({4}), "d")
    text = mutate_diff.summary([survivor], total=12, base=SHA,
                               excused=[EXCUSED, EXCUSED])
    assert text.startswith(f"{HEAD}, **1 survivant** (")
    assert "\n2 mutants équivalents, justifiés dans le code :\n" in text
    assert text.index("mutmut_3") < text.index("mutmut_7")


STOPPED = (f"### Mutation du diff (Python)\n\nBase `{SHA[:12]}` : **arrêté à la limite de 38.5 min**, "
           "9 mutants testés sur les 12 des lignes modifiées ; les 3 autres ne l'ont pas été, "
           "et le job échoue pour eux. Parmi les mutants testés")


def test_the_summary_of_a_stopped_run_says_how_many_were_not_tested():
    assert mutate_diff.summary([], total=12, base=SHA, untested=3, limit=38.5) == f"{STOPPED}, aucun ne survit.\n"


def test_the_summary_of_a_stopped_run_lists_the_survivors_so_far():
    survivor = Mutant("arpent.x.x_f__mutmut_3", "survived", frozenset({4}), "d")
    text = mutate_diff.summary([survivor], total=12, base=SHA, excused=[EXCUSED], untested=3, limit=38.5)
    assert text.startswith(f"{STOPPED}, **1 survivant** (")
    assert "\n`arpent.x.x_f__mutmut_3` (survived)\n" in text
    assert "\n1 mutant équivalent, justifié dans le code :\n" in text
    excused_only = mutate_diff.summary([], total=12, base=SHA, excused=[EXCUSED], untested=3, limit=38.5)
    assert excused_only.startswith(f"{STOPPED}, aucun survivant non justifié.\n")


def test_the_summary_says_which_shard_it_is():
    survivor = Mutant("arpent.x.x_f__mutmut_3", "survived", frozenset({4}), "d")
    shard = {"shard": Shard(2, 6), "overall": 2702}
    assert mutate_diff.summary([], total=450, base=SHA, **shard) == (
        "### Mutation du diff (Python), lot 2/6\n\n"
        "Base `0123456789ab` : 450 mutants dans ce lot, sur les 2702 des lignes modifiées, aucun ne survit.\n")
    assert mutate_diff.summary([survivor], total=450, base=SHA, **shard).startswith(
        "### Mutation du diff (Python), lot 2/6\n\n"
        "Base `0123456789ab` : 450 mutants dans ce lot, sur les 2702 des lignes modifiées, **1 survivant** (")
    assert mutate_diff.summary([], total=450, base=SHA, untested=3, limit=30, **shard) == (
        "### Mutation du diff (Python), lot 2/6\n\n"
        "Base `0123456789ab` : **arrêté à la limite de 30 min**, 447 mutants testés sur les 450 de ce lot "
        "(2702 sur les lignes modifiées, tous lots confondus) ; les 3 autres ne l'ont pas été, "
        "et le job échoue pour eux. Parmi les mutants testés, aucun ne survit.\n")


def test_the_only_shard_reads_as_an_undivided_run():
    assert (mutate_diff.summary([], total=12, base=SHA, shard=Shard(1, 1), overall=12)
            == mutate_diff.summary([], total=12, base=SHA))


# --- shards ------------------------------------------------------------------

@pytest.mark.parametrize(("mutants", "count"), [(0, 3), (1, 1), (2, 3), (17, 1), (77, 4), (2702, 6)])
def test_the_shards_test_every_mutant_once_in_equal_parts(mutants, count):
    names = [f"m{n}" for n in range(mutants)]
    parts = [Shard(i, count).of(names) for i in range(1, count + 1)]
    assert sorted(name for part in parts for name in part) == sorted(names)  # complete, none twice
    assert max(map(len, parts)) - min(map(len, parts)) <= 1
    assert parts == [Shard(i, count).of(list(names)) for i in range(1, count + 1)]


def test_the_mutants_of_a_function_are_dealt_out_to_every_shard():
    # They take the same tests, hence the same time.
    names = [f"slow{n}" for n in range(6)] + [f"fast{n}" for n in range(6)]
    assert Shard(1, 3).of(names) == ["slow0", "slow3", "fast0", "fast3"]
    assert Shard(3, 3).of(names) == ["slow2", "slow5", "fast2", "fast5"]


@pytest.mark.parametrize(("text", "shard"), [("1/1", Shard(1, 1)), ("2/6", Shard(2, 6)), ("10/10", Shard(10, 10))])
def test_a_shard_is_read_as_it_is_written(text, shard):
    assert mutate_diff.parse_shard(text) == shard
    assert str(shard) == text


@pytest.mark.parametrize("text", ["", "2", "0/3", "4/3", "0/0", "1/0", "-1/3", "1/3x", "a/b", "1/2/3"])
def test_a_shard_that_does_not_exist_is_refused(text, capsys):
    with pytest.raises(SystemExit) as leaving:
        mutate_diff.main([f"--shard={text}"])
    assert leaving.value.code == 2
    assert f"argument --shard: expected I/N with 1 <= I <= N, not {text!r}\n" in capsys.readouterr().err


@pytest.mark.parametrize(("lines", "count"), [
    (0, 0), (1, 1), (60, 1), (61, 2), (120, 2), (121, 3), (300, 5), (301, 6), (361, 6), (50_000, 6)])
def test_the_plan_grows_with_the_changed_lines_up_to_six_shards(lines, count):
    assert mutate_diff.plan(lines) == [Shard(i, count) for i in range(1, count + 1)]


COMMENTED = """def f(rows):
    sql = "IS NULL"  # equivalent mutant: SQL keywords are case-insensitive
    # Asked once per chunk.
    # equivalent mutant: an empty chunk asks
    #   for nothing.
    n = len(rows)
    # equivalent mutant:
    m = 2
    # equivalent mutant: too far above

    k = 3
    return n
""".splitlines()


@pytest.mark.parametrize(("lines", "reason"), [
    ({2}, "SQL keywords are case-insensitive"),
    ({6}, "an empty chunk asks for nothing."),          # the block above, reason run on
    ({6, 2}, "SQL keywords are case-insensitive"),      # the first line that says it
    ({8}, ""),                                          # a marker without a reason
    ({11}, ""),                                         # not right above: a blank line between
    ({12}, ""),                                         # nothing said
    ({0, 99}, ""),                                      # outside the file
])
def test_the_reason_is_read_next_to_the_mutated_line(lines, reason):
    found = mutate_diff.find_justification(lines, COMMENTED)
    assert (found.reason if found else "") == reason


@pytest.mark.parametrize(("numbers", "text"), [
    ([], ""), ([3], "3"), ([3, 4, 5, 8, 10, 11], "3-5, 8, 10-11"), ([1, 3], "1, 3")])
def test_line_numbers_are_shown_as_ranges(numbers, text):
    assert mutate_diff._ranges(numbers) == text


# --- the mutants of the changed lines ------------------------------------------

SELECT_PY = textwrap.dedent("""\
    def f(a):
        if a > 1:
            return 1
        return g(
            a,
            "b",
        )


    def h():
        return 4
    """)
SELECT_F = Function("x_f", 1, 7, mutable=True)


@pytest.fixture
def mutmut_project(tmp_path, monkeypatch):
    """A project in tmp_path with SELECT_PY as arpent/m.py, and this run's mutmut
    settings, put back afterwards."""
    import mutmut.configuration as mutmut_config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mutmut_config, "_config_reader", mutmut_config._config_reader)
    monkeypatch.setattr(mutmut_config, "_config", None)
    (tmp_path / "arpent").mkdir()
    (tmp_path / "arpent" / "m.py").write_text(SELECT_PY)
    mutate_diff.configure_mutmut(["arpent/m.py"])


def _mutants_of_f(*numbers: int) -> dict[str, Function]:
    return {f"arpent.m.x_f__mutmut_{n}": SELECT_F for n in numbers}


@pytest.mark.usefixtures("mutmut_project")
def test_only_the_mutants_of_the_changed_lines_are_run():
    # mutmut makes 9 mutants of f: 1-2 on line 2 (the comparison), 3 on line 3,
    # 4-7 on the call of lines 4-7 (an argument removed...), 8-9 on line 6.
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {2}) == _mutants_of_f(1, 2)
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {3}) == _mutants_of_f(3)
    # A mutant of the whole call may change line 6: it is run with line 6's own.
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {6}) == _mutants_of_f(4, 5, 6, 7, 8, 9)
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {1, 2, 3, 4, 5, 6, 7}) == _mutants_of_f(
        *range(1, 10))


@pytest.mark.usefixtures("mutmut_project")
def test_only_the_mutants_of_the_given_functions_are_run():
    h = Function("x_h", 10, 11, mutable=True)
    assert mutate_diff.select_mutants("arpent/m.py", [h], {2, 11}) == {"arpent.m.x_h__mutmut_1": h}
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {11}) == {}


def test_a_mutant_mutmut_does_not_locate_counts_its_whole_function(mutmut_project, monkeypatch):
    import mutmut.mutation.file_mutation as file_mutation

    made = SimpleNamespace(mutant_names=["x_f__mutmut_1", "x_h__mutmut_1"], source_span_by_mutant_name={})
    monkeypatch.setattr(file_mutation, "mutate_file_contents", lambda *args: made)
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {7}) == _mutants_of_f(1)
    assert mutate_diff.select_mutants("arpent/m.py", [SELECT_F], {8}) == {}


@pytest.mark.parametrize("processes", [1, 2])
def test_the_mutants_of_several_files_come_in_the_order_of_the_files(mutmut_project, tmp_path, processes):
    (tmp_path / "arpent" / "n.py").write_text(SELECT_PY)
    (tmp_path / "arpent" / "a.py").write_text(SELECT_PY)
    targets = {path: [SELECT_F] for path in ("arpent/n.py", "arpent/a.py", "arpent/m.py")}
    changed = {"arpent/m.py": {3}, "arpent/n.py": {2}, "arpent/a.py": {1}}   # no mutant of line 1
    found = mutate_diff.select_all(targets, changed, processes)
    assert list(found.items()) == [
        ("arpent/n.py", {"arpent.n.x_f__mutmut_1": SELECT_F, "arpent.n.x_f__mutmut_2": SELECT_F}),
        ("arpent/m.py", _mutants_of_f(3))]


# --- mutmut's files -> mutants -----------------------------------------------

# "return 1" twice: only the span of a mutant tells which one it changes.
M_PY = "def f(a):\n    if a:\n        return 1\n    if a > 1:\n        return 1\n    return 2\n"
F = Function("x_f", 1, 6, mutable=True)


def _show_of(key: str, removed: str, added: str) -> str:
    body = M_PY.replace(f"{removed}\n", f"-{removed}\n+{added}\n", 1).replace("\n    ", "\n     ")
    return f"# {key}: survived\n--- arpent/m.py\n+++ arpent/m.py\n@@ -1,6 +1,6 @@\n {body}"


def _meta(tmp_path: Path, data: dict[str, Any]) -> None:
    (tmp_path / "arpent").mkdir()
    (tmp_path / "arpent" / "m.py").write_text(M_PY)
    meta = tmp_path / mutate_diff.MUTANTS_DIR / "arpent" / "m.py.meta"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps(data))


def test_mutants_are_read_from_mutmuts_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _meta(tmp_path, {
        "exit_code_by_key": {
            "arpent.m.x_f__mutmut_1": 1,       # killed
            "arpent.m.x_f__mutmut_2": 0,       # survived, with its span
            "arpent.m.x_g__mutmut_1": 0,       # not selected
            "arpent.m.x_f__mutmut_3": 5,       # no tests, no span: the function's
            "arpent.m.x_f__mutmut_4": None,    # not run: counted, not shown
        },
        "source_span_by_key": {"arpent.m.x_f__mutmut_2": [5, 15, 5, 16]},
    })
    shows = {
        "arpent.m.x_f__mutmut_2": _show_of("arpent.m.x_f__mutmut_2", "        return 1", "        return 3"),
        "arpent.m.x_f__mutmut_3": _show_of("arpent.m.x_f__mutmut_3", "    return 2", "    return 3"),
    }
    monkeypatch.setattr(mutate_diff, "_show", shows.__getitem__)

    selected = {f"arpent.m.x_f__mutmut_{n}": F for n in (1, 2, 3, 4)}
    assert mutate_diff.load_mutants("arpent/m.py", selected) == [
        Mutant("arpent.m.x_f__mutmut_1", "killed", frozenset()),
        Mutant("arpent.m.x_f__mutmut_2", "survived", frozenset({5}), shows["arpent.m.x_f__mutmut_2"]),
        Mutant("arpent.m.x_f__mutmut_3", "no tests", frozenset({6}), shows["arpent.m.x_f__mutmut_3"]),
        Mutant("arpent.m.x_f__mutmut_4", "not checked", frozenset()),
    ]


def test_without_spans_the_whole_function_is_searched(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _meta(tmp_path, {"exit_code_by_key": {"arpent.m.x_f__mutmut_2": 0}})
    show = _show_of("arpent.m.x_f__mutmut_2", "        return 1", "        return 3")
    monkeypatch.setattr(mutate_diff, "_show", lambda key: show)
    assert mutate_diff.load_mutants("arpent/m.py", {"arpent.m.x_f__mutmut_2": F}) == [
        Mutant("arpent.m.x_f__mutmut_2", "survived", frozenset({3, 5}), show)]


def test_without_mutmuts_files_there_are_no_mutants(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert mutate_diff.load_mutants("arpent/m.py", {"arpent.m.x_f__mutmut_1": F}) is None


# --- git: committed, uncommitted and untracked work --------------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout


def test_changed_lines_cover_commits_edits_and_new_files(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "diff.mnemonicPrefix", "true")   # a user's config: c/ and w/
    pkg = tmp_path / "arpent"
    pkg.mkdir()
    (pkg / "a.py").write_text("x = 1\ny = 2\nz = 3\n")
    (pkg / "b.py").write_text("b = 1\n")
    (pkg / "c d.py").write_text("c = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    base = _git(tmp_path, "rev-parse", "HEAD").strip()

    (pkg / "a.py").write_text("x = 1\ny = 20\nz = 3\n")
    _git(tmp_path, "commit", "-q", "-am", "committed")
    (pkg / "b.py").write_text("b = 1\nc = 2\n")           # uncommitted
    (pkg / "c d.py").write_text("c = 1\nd = 2\n")         # a space: git adds a tab
    (pkg / "new.py").write_text("n = 1\nm = 2\n")         # untracked
    (pkg / "é.py").write_text("e = 1\n", encoding="utf-8")  # untracked, quoted by default
    (pkg / "empty.py").write_text("")
    (tmp_path / ".gitignore").write_text("ignored.py\n")
    (pkg / "ignored.py").write_text("i = 1\n")

    assert mutate_diff.changed_lines(base, tmp_path) == {
        "arpent/a.py": {2}, "arpent/b.py": {2}, "arpent/c d.py": {2}, "arpent/new.py": {1, 2},
        "arpent/é.py": {1}, ".gitignore": {1}}
    assert mutate_diff.changed_lines(base, tmp_path, ["arpent/b.py"]) == {"arpent/b.py": {2}}


def test_an_unknown_base_is_an_error_not_an_empty_diff(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    with pytest.raises(subprocess.CalledProcessError):
        mutate_diff.changed_lines("no-such-ref", tmp_path)


# --- mutmut, in this process -------------------------------------------------

class _Cli:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def main(self, args: list[str], **kwargs: Any) -> object:
        self.calls.append((args, kwargs))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.mark.parametrize(("outcome", "code"), [
    (None, 0), (3, 3), (SystemExit(None), 0), (SystemExit(0), 0), (SystemExit(4), 4),
    (SystemExit("a message"), 1), (AssertionError("nothing matches"), 1), (Abort(), 1)])
def test_mutmut_runs_in_this_process_and_gives_its_exit_code(monkeypatch, capsys, outcome, code):
    cli = _Cli(outcome)
    monkeypatch.setitem(sys.modules, "mutmut.__main__", SimpleNamespace(cli=cli))
    assert mutate_diff.mutmut("run", "arpent.m.x_f__mutmut_*") == code
    # Not standalone: click would leave the process on its own.
    assert cli.calls == [(["run", "arpent.m.x_f__mutmut_*"], {"prog_name": "mutmut", "standalone_mode": False})]
    if isinstance(outcome, AssertionError):
        assert capsys.readouterr().err == "mutmut: nothing matches\n"
    if isinstance(outcome, Abort):  # Ctrl-C, or the time limit, outside the mutants' loop
        assert capsys.readouterr().err == "mutmut: interrupted\n"


def test_show_captures_what_mutmut_prints(monkeypatch):
    calls = []

    def mutmut(*argv: str) -> int:
        calls.append(argv)
        print("\n# arpent.m.x_f__mutmut_1: survived\n--- arpent/m.py\n")
        return 0

    monkeypatch.setattr(mutate_diff, "mutmut", mutmut)
    assert mutate_diff._show("arpent.m.x_f__mutmut_1") == "# arpent.m.x_f__mutmut_1: survived\n--- arpent/m.py"
    assert calls == [("show", "arpent.m.x_f__mutmut_1")]


@pytest.fixture
def no_time_limit_left() -> Iterator[None]:
    """Each test leaves the signal's handler and the threads as it found them:
    under mutmut, this file runs inside the time limit of the run itself."""
    handler, threads = signal.getsignal(mutate_diff.TIME_LIMIT_SIGNAL), set(threading.enumerate())
    yield
    assert signal.getsignal(mutate_diff.TIME_LIMIT_SIGNAL) is handler
    assert set(threading.enumerate()) <= threads


@pytest.mark.usefixtures("no_time_limit_left")
def test_the_time_limit_interrupts_as_ctrl_c_would():
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt), mutate_diff.time_limit(0.05) as stopped:
        assert stopped == []
        time.sleep(5)
    assert stopped == [True]
    assert time.monotonic() - started < 4   # not the 5 s, however busy the machine


@pytest.mark.usefixtures("no_time_limit_left")
def test_without_a_time_limit_nothing_is_interrupted():
    with mutate_diff.time_limit(None) as stopped:
        time.sleep(0.05)
    assert stopped == []


@pytest.mark.usefixtures("no_time_limit_left")
def test_a_time_limit_left_early_stops_nothing():
    with mutate_diff.time_limit(0.2) as stopped:
        pass
    time.sleep(0.4)
    assert stopped == []


@pytest.mark.usefixtures("no_time_limit_left")
def test_the_signal_before_the_deadline_is_not_the_limits():
    with mutate_diff.time_limit(30) as stopped:
        os.kill(os.getpid(), mutate_diff.TIME_LIMIT_SIGNAL)
        time.sleep(0.05)
    assert stopped == []


@pytest.mark.usefixtures("no_time_limit_left")
def test_a_time_limit_inside_another_does_not_lose_the_outer_one():
    # mutmut runs the suite in its own process: this file's tests run inside
    # the limit of the run that mutates the package.
    with pytest.raises(KeyboardInterrupt), mutate_diff.time_limit(0.1) as outer:
        with mutate_diff.time_limit(30) as inner:
            time.sleep(0.3)           # the outer limit goes off here, to the inner handler
        time.sleep(5)                 # and is sent again once that one is gone
    assert (outer, inner) == ([True], [])


@pytest.mark.usefixtures("no_time_limit_left")
def test_an_interruption_swallowed_is_raised_again(monkeypatch):
    monkeypatch.setattr(mutate_diff, "TIME_LIMIT_RESEND", 0.1)
    with pytest.raises(KeyboardInterrupt), mutate_diff.time_limit(0.05) as stopped:
        with contextlib.suppress(KeyboardInterrupt):   # a test that expects one, say
            time.sleep(5)
        time.sleep(5)
    assert stopped == [True]


@pytest.mark.usefixtures("no_time_limit_left")
def test_the_time_limit_lets_a_running_save_finish(monkeypatch):
    from mutmut.mutation.data import SourceFileMutationData

    saved = []

    def slow_save(self: object) -> None:
        time.sleep(0.3)               # the alarm goes off meanwhile, and waits
        saved.append(self)

    monkeypatch.setattr(SourceFileMutationData, "save", slow_save)
    data = object.__new__(SourceFileMutationData)
    # mutmut has other threads, and the kernel may hand them the signal.
    other = threading.Event()
    thread = threading.Thread(target=other.wait)
    thread.start()
    try:
        with pytest.raises(KeyboardInterrupt), mutate_diff.time_limit(0.05) as stopped:
            data.save()
            time.sleep(5)             # not reached: the alarm goes off as save returns
    finally:
        other.set()
        thread.join()
    assert saved == [data]
    assert stopped == [True]
    assert SourceFileMutationData.save is slow_save


def test_the_run_settings_lie_over_the_nightly_ones(monkeypatch):
    import mutmut.configuration as mutmut_config

    nightly = {"source_paths": ["elsewhere/"], "only_mutate": ["arpent/tools/borrowing.py"], "debug": True}
    monkeypatch.setattr(mutmut_config, "_config_reader", lambda: lambda key, default: nightly.get(key, default))
    resets: list[bool] = []
    monkeypatch.setattr(mutmut_config, "reset_config", lambda: resets.append(True))

    mutate_diff.configure_mutmut(["arpent/a.py", "arpent/b.py"], 4)

    read = mutmut_config._config_reader()
    assert {key: read(key, None) for key in (
        "source_paths", "only_mutate", "mutants_dir", "also_copy",
        "pytest_add_cli_args_test_selection", "pytest_add_cli_args", "pytest_add_cli_args_stats_run",
        "process_isolation")} == {
        "source_paths": ["arpent/"],
        "only_mutate": ["arpent/a.py", "arpent/b.py"],
        "mutants_dir": "mutants-diff",
        "also_copy": mutate_diff.ALSO_COPY,
        "pytest_add_cli_args_test_selection": mutate_diff.TESTS,
        "pytest_add_cli_args": ["--benchmark-disable", "-o", "faulthandler_timeout=60"],
        "pytest_add_cli_args_stats_run": ["-n", "4", "--dist", "worksteal"],
        "process_isolation": "fork",
    }
    assert read("debug", False) is True          # the nightly's
    # The clean tests stay in the process the mutants are forked from.
    assert read("pytest_add_cli_args_clean_run", []) == []
    assert read("max_stack_depth", 7) == 7       # mutmut's default
    assert resets == [True]                      # its cached config is dropped


def test_the_report_goes_to_the_console_and_to_the_run_summary(tmp_path, monkeypatch, capsys):
    summary_file = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    mutate_diff._report("one")
    mutate_diff._report("deux é")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY")
    mutate_diff._report("three")
    assert capsys.readouterr().out == "one\ndeux é\nthree\n"
    assert summary_file.read_text(encoding="utf-8") == "one\ndeux é\n"


# --- the command ---------------------------------------------------------------

MODULE = textwrap.dedent("""\
    def f(a):
        return a + 1


    @decorator
    def g():
        return 2

    X = 3


    def h():
        return 4
    """)
TITLE = "### Mutation du diff (Python)\n\n"
MERGE_BASE = "feedc0ffee0123456789feedc0ffee0123456789"


@pytest.fixture
def command(tmp_path, monkeypatch):
    """main() on a project in tmp_path, with git and mutmut replaced."""
    monkeypatch.chdir(tmp_path)                    # main() moves to ROOT: back afterwards
    (tmp_path / "arpent").mkdir()
    (tmp_path / "arpent" / "m.py").write_text(MODULE)
    run = SimpleNamespace(changed={"arpent/m.py": {2}}, mutants=[], selected=None, code=0,
                          git=[], diffs=[], configured=[], selects=[], mutmut=[], loaded=[],
                          summary=tmp_path / "summary.md", output=tmp_path / "output")

    def git(args: list[str], cwd: Path) -> str:
        run.git.append((args, cwd))
        return MERGE_BASE + "\n"

    def changed_lines(base: str, cwd: Path, paths: Iterable[str] = ()) -> dict[str, set[int]]:
        run.diffs.append((base, cwd, list(paths)))
        return run.changed

    def mutmut(*argv: str) -> int:
        run.mutmut.append(argv)
        return run.code

    def select_mutants(path: str, functions: list[Function], changed: set[int]) -> dict[str, Function]:
        """By default, the mutants that mutmut is to report."""
        run.selects.append((path, functions, changed))
        if run.selected is not None:
            return run.selected.get(path, {})
        return {m.key: f for m in run.mutants or [] for f in functions
                if fnmatchcase(m.key, mutate_diff.mutant_pattern(path, f.key))}

    def load_mutants(path: str, selected: dict[str, Function]) -> list[Mutant] | None:
        run.loaded.append((path, selected))
        return run.mutants

    monkeypatch.setattr(mutate_diff, "ROOT", tmp_path)
    monkeypatch.setattr(mutate_diff, "_git", git)
    monkeypatch.setattr(mutate_diff, "changed_lines", changed_lines)
    monkeypatch.setattr(mutate_diff, "configure_mutmut", lambda *args: run.configured.append(args))
    monkeypatch.setattr(mutate_diff.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(mutate_diff, "mutmut", mutmut)
    monkeypatch.setattr(mutate_diff, "select_mutants", select_mutants)
    monkeypatch.setattr(mutate_diff, "load_mutants", load_mutants)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(run.summary))
    monkeypatch.setenv("GITHUB_OUTPUT", str(run.output))
    return run


def test_the_command_fails_on_a_survivor_of_a_changed_line(command, tmp_path, capsys):
    (tmp_path / "arpent" / "n.py").write_text(MODULE)
    command.changed = {"arpent/m.py": {1, 2, 7, 9, 13}, "arpent/n.py": {7},
                       "arpent/tests/test_m.py": {1}, "README.md": {1}}
    on_changed = Mutant("arpent.m.x_f__mutmut_1", "survived", frozenset({2}), "diff one")
    command.mutants = [on_changed, Mutant("arpent.m.x_f__mutmut_2", "survived", frozenset({3}), "diff two"),
                       Mutant("arpent.m.x_f__mutmut_3", "killed", frozenset())]
    (tmp_path / "mutants-diff" / "old").mkdir(parents=True)

    assert mutate_diff.main(["--base", "abc123", "--max-children", "3"]) == 1

    assert command.git == []
    assert command.diffs == [("abc123", tmp_path, ["arpent/"])]
    # Never more processes than the workers asked for.
    assert command.configured == [(["arpent/m.py"], 3)]
    assert not (tmp_path / "mutants-diff").exists()
    f, h = Function("x_f", 1, 2, mutable=True), Function("x_h", 12, 13, mutable=True)
    assert command.selects == [("arpent/m.py", [f, h], {1, 2, 7, 9, 13})]
    keys = [f"arpent.m.x_f__mutmut_{n}" for n in (1, 2, 3)]
    assert command.mutmut == [("run", "--max-children", "3", *keys)]
    assert command.loaded == [("arpent/m.py", dict.fromkeys(keys, f))]
    out = capsys.readouterr().out
    assert out.startswith("arpent/m.py: x_f, x_h\narpent/n.py: no function to mutate\n"
                          "Changed, but mutmut does not mutate:\n"
                          "  arpent/m.py: x_g (decorated, or in a nested class)\n"
                          "  arpent/m.py: lines 9 (outside any function)\n"
                          "  arpent/n.py: x_g (decorated, or in a nested class)\n"
                          "Mutants on the changed lines: 3\n\ndiff one\n")
    assert "diff two" not in out
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([on_changed], total=3, base="abc123") + "\n")


def test_an_excused_survivor_does_not_fail_the_command(command, capsys):
    excused = Mutant("arpent.m.x_f__mutmut_1", "survived", frozenset({2}), "diff one", "same SQL")
    command.mutants = [excused, Mutant("arpent.m.x_f__mutmut_2", "killed", frozenset())]

    assert mutate_diff.main(["--base", "abc123"]) == 0

    assert "\ndiff one\n(equivalent: same SQL)\n" in capsys.readouterr().out
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([], total=2, base="abc123", excused=[excused]) + "\n")


def test_the_command_passes_when_nothing_survives_on_a_changed_line(command):
    command.mutants = [Mutant("arpent.m.x_f__mutmut_1", "survived", frozenset({1}), "diff"),
                       Mutant("arpent.m.x_f__mutmut_2", "killed", frozenset())]
    assert mutate_diff.main(["--base", "abc123"]) == 0
    # Two workers per CPU, by default.
    assert command.mutmut == [("run", "--max-children", "8", "arpent.m.x_f__mutmut_1", "arpent.m.x_f__mutmut_2")]
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([], total=2, base="abc123") + "\n")


def test_the_command_diffs_against_the_merge_base_by_default(command, tmp_path):
    command.changed = {"README.md": {1}, "arpent/tests/test_m.py": {1}}
    assert mutate_diff.main([]) == 0
    assert command.git == [(["merge-base", "HEAD", "origin/main"], tmp_path)]
    assert command.diffs[0][0] == MERGE_BASE
    assert command.mutmut == []
    assert command.summary.read_text(encoding="utf-8") == (
        f"{TITLE}Aucun module Python de `arpent/` modifié depuis `feedc0ffee01` : rien à muter.\n")


def test_the_command_names_a_branch_base_whole(command):
    command.changed = {}
    assert mutate_diff.main(["--base", "origin/claude/mypy-tri"]) == 0
    assert command.diffs[0][0] == "origin/claude/mypy-tri"
    assert command.summary.read_text(encoding="utf-8") == (
        f"{TITLE}Aucun module Python de `arpent/` modifié depuis `origin/claude/mypy-tri` : "
        "rien à muter.\n")


def test_the_command_has_nothing_to_do_without_a_function_mutmut_mutates(command, capsys):
    command.changed = {"arpent/m.py": {7}}
    assert mutate_diff.main(["--base", "abc123"]) == 0
    assert command.configured == command.mutmut == []
    assert capsys.readouterr().out.startswith("arpent/m.py: no function to mutate\n")
    assert command.summary.read_text(encoding="utf-8") == (
        f"{TITLE}Aucune fonction que mutmut sait muter parmi les lignes modifiées : rien à muter.\n")


def test_the_command_has_nothing_to_test_without_mutants_on_the_changed_lines(command):
    assert mutate_diff.main(["--base", "abc123"]) == 0
    assert command.configured == [(["arpent/m.py"], 4)]
    assert command.selects == [("arpent/m.py", [Function("x_f", 1, 2, mutable=True)], {2})]
    assert command.mutmut == command.loaded == []
    assert command.summary.read_text(encoding="utf-8") == (
        f"{TITLE}mutmut ne produit aucun mutant sur les lignes modifiées : rien à tester.\n")


@pytest.mark.parametrize(("code", "mutants"), [
    (0, None),                                                          # no files from mutmut
    (1, [Mutant("arpent.m.x_f__mutmut_1", "killed", frozenset())]),    # mutmut failed midway
    (0, []),                                                            # a mutant left out
    (0, [Mutant("arpent.m.x_f__mutmut_2", "killed", frozenset())]),    # another numbering
    (0, [Mutant("arpent.m.x_f__mutmut_1", "not checked", frozenset())]),  # left unrun
])
def test_the_command_reports_a_mutmut_failure(command, code, mutants):
    command.code, command.mutants = code, mutants
    command.selected = {"arpent/m.py": {"arpent.m.x_f__mutmut_1": Function("x_f", 1, 2, mutable=True)}}
    assert mutate_diff.main(["--base", "abc123"]) == 2
    assert command.summary.read_text(encoding="utf-8") == (
        f"{TITLE}mutmut a échoué (code {code}) : voir le journal du job.\n")


def _stopping(command: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, fired: bool = True) -> None:
    """time_limit, recording its seconds, says it went off (or not)."""
    command.seconds = []

    @contextlib.contextmanager
    def time_limit(seconds: float | None) -> Iterator[list[bool]]:
        command.seconds.append(seconds)
        yield [True] if fired else []

    monkeypatch.setattr(mutate_diff, "time_limit", time_limit)


def test_the_command_stopped_at_its_time_limit_reports_what_it_tested(command, monkeypatch, capsys):
    _stopping(command, monkeypatch)
    command.code = 1                                   # mutmut interrupted
    survivor = Mutant("arpent.m.x_f__mutmut_1", "survived", frozenset({2}), "diff one")
    command.mutants = [survivor, Mutant("arpent.m.x_f__mutmut_2", "killed", frozenset()),
                       Mutant("arpent.m.x_f__mutmut_3", "not checked", frozenset())]
    f = Function("x_f", 1, 2, mutable=True)
    command.selected = {"arpent/m.py": {f"arpent.m.x_f__mutmut_{n}": f for n in (1, 2, 3, 4)}}

    assert mutate_diff.main(["--base", "abc123", "--time-limit", "0.5"]) == 1

    [seconds] = command.seconds
    assert 25 < seconds <= 30                          # from the command's start
    assert "Stopped at the time limit (0.5 min): 2 of 4 mutants not tested\n" in capsys.readouterr().out
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([survivor], total=4, base="abc123", untested=2, limit=0.5) + "\n")


def test_the_command_stopped_with_every_mutant_tested_reports_as_usual(command, monkeypatch):
    _stopping(command, monkeypatch)
    command.code = 1
    command.mutants = [Mutant("arpent.m.x_f__mutmut_1", "killed", frozenset())]
    assert mutate_diff.main(["--base", "abc123", "--time-limit", "40"]) == 0
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([], total=1, base="abc123") + "\n")


def test_the_command_has_no_time_limit_by_default(command, monkeypatch):
    _stopping(command, monkeypatch, fired=False)
    command.mutants = [Mutant("arpent.m.x_f__mutmut_1", "killed", frozenset())]
    assert mutate_diff.main(["--base", "abc123"]) == 0
    assert command.seconds == [None]


def _shards(command: SimpleNamespace, tmp_path: Path) -> list[Mutant]:
    """Two files with a changed line each: three mutants, then two. (Run them with
    `--max-children 1`: another process would not find the fixture's functions.)"""
    (tmp_path / "arpent" / "n.py").write_text(MODULE)
    command.changed = {"arpent/m.py": {2}, "arpent/n.py": {2}}
    f = Function("x_f", 1, 2, mutable=True)
    command.selected = {f"arpent/{name}.py": {f"arpent.{name}.x_f__mutmut_{n}": f for n in range(1, count + 1)}
                        for name, count in (("m", 3), ("n", 2))}
    return [Mutant(key, "killed", frozenset()) for found in command.selected.values() for key in found]


def test_the_shards_of_the_command_run_every_mutant_once(command, tmp_path, monkeypatch, capsys):
    everything = _shards(command, tmp_path)
    monkeypatch.setattr(mutate_diff, "load_mutants", lambda path, selected: [
        m for m in everything if m.key in selected])
    for shard in ("1/2", "2/2"):
        assert mutate_diff.main(["--base", "abc123", "--max-children", "1", "--shard", shard]) == 0
    run = [argv[3:] for argv in command.mutmut]
    assert run == [("arpent.m.x_f__mutmut_1", "arpent.m.x_f__mutmut_3", "arpent.n.x_f__mutmut_2"),
                   ("arpent.m.x_f__mutmut_2", "arpent.n.x_f__mutmut_1")]
    out = capsys.readouterr().out
    assert "Mutants on the changed lines: 5\nMutants of shard 1/2: 3\n" in out
    assert "Mutants on the changed lines: 5\nMutants of shard 2/2: 2\n" in out
    assert command.summary.read_text(encoding="utf-8") == "".join(
        mutate_diff.summary([], total=total, base="abc123", shard=Shard(i, 2), overall=5) + "\n"
        for i, total in ((1, 3), (2, 2)))


def test_a_shard_fails_on_its_own_survivor_and_on_a_mutant_left_out(command, tmp_path, monkeypatch):
    _shards(command, tmp_path)
    survivor = Mutant("arpent.n.x_f__mutmut_1", "survived", frozenset({2}), "diff")
    loaded = {"arpent/n.py": [survivor]}

    def load_mutants(path: str, selected: dict[str, Function]) -> list[Mutant] | None:
        command.loaded.append((path, list(selected)))
        return loaded.get(path)

    monkeypatch.setattr(mutate_diff, "load_mutants", load_mutants)
    # A file with none of the shard's mutants is not looked for.
    assert mutate_diff.main(["--base", "abc123", "--max-children", "1", "--shard", "4/5"]) == 1
    assert command.loaded == [("arpent/n.py", ["arpent.n.x_f__mutmut_1"])]
    # The shard's other mutant is missing from mutmut's files.
    loaded["arpent/m.py"] = []
    command.summary.unlink()
    assert mutate_diff.main(["--base", "abc123", "--max-children", "1", "--shard", "1/3"]) == 2
    assert command.summary.read_text(encoding="utf-8") == (
        "### Mutation du diff (Python), lot 1/3\n\nmutmut a échoué (code 0) : voir le journal du job.\n")


def test_a_shard_without_a_mutant_has_nothing_to_test(command, tmp_path):
    _shards(command, tmp_path)
    assert mutate_diff.main(["--base", "abc123", "--max-children", "1", "--shard", "6/6"]) == 0
    assert command.mutmut == []
    assert command.summary.read_text(encoding="utf-8") == (
        "### Mutation du diff (Python), lot 6/6\n\n"
        "Aucun des 5 mutants des lignes modifiées ne revient à ce lot : rien à tester.\n")


def test_the_plan_counts_the_lines_mutmut_mutates_and_runs_nothing(command, tmp_path, monkeypatch, capsys):
    (tmp_path / "arpent" / "n.py").write_text(MODULE)
    monkeypatch.setattr(mutate_diff, "LINES_PER_SHARD", 1)
    # Not counted: lines 7 (a decorated function) and 9 (outside any function).
    command.changed = {"arpent/m.py": {1, 2, 7, 9}, "arpent/n.py": {13}, "README.md": {1}}
    # The CI plans on a bare Python, any laptop may.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(importlib.util, "find_spec", lambda *args: None)
    assert mutate_diff.main(["--base", "abc123", "--plan"]) == 0
    assert command.configured == command.selects == command.mutmut == []
    assert command.diffs == [("abc123", tmp_path, ["arpent/"])]
    assert capsys.readouterr().out.endswith('Changed lines to mutate: 3\nshards=["1/3", "2/3", "3/3"]\n')
    assert command.output.read_text(encoding="utf-8") == 'shards=["1/3", "2/3", "3/3"]\n'
    assert not command.summary.exists()


@pytest.mark.parametrize(("changed", "why"), [
    ({"README.md": {1}}, "Aucun module Python de `arpent/` modifié depuis `abc123` : rien à muter."),
    ({"arpent/m.py": {7}}, "Aucune fonction que mutmut sait muter parmi les lignes modifiées : rien à muter.")])
def test_the_plan_of_nothing_to_mutate_has_no_shard_and_says_why(command, changed, why):
    command.changed = changed
    assert mutate_diff.main(["--base", "abc123", "--plan"]) == 0
    assert command.output.read_text(encoding="utf-8") == "shards=[]\n"
    assert command.summary.read_text(encoding="utf-8") == f"{TITLE}{why}\n"


def test_a_plan_without_its_diff_fails_and_plans_nothing(command, monkeypatch, capsys):
    def changed_lines(base: str, cwd: Path, paths: Iterable[str] = ()) -> dict[str, set[int]]:
        raise subprocess.CalledProcessError(128, ["git", "diff", base], stderr="fatal: bad revision\n")

    monkeypatch.setattr(mutate_diff, "changed_lines", changed_lines)
    assert mutate_diff.main(["--base", "nope", "--plan"]) == 2
    assert capsys.readouterr().err == "git failed: git diff nope\nfatal: bad revision\n\n"
    assert not command.output.exists()


def test_the_plan_is_only_printed_outside_the_ci(command, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT")
    assert mutate_diff.main(["--base", "abc123", "--plan"]) == 0
    assert capsys.readouterr().out.endswith('\nshards=["1/1"]\n')


def test_the_plan_is_for_every_shard(capsys):
    with pytest.raises(SystemExit) as leaving:
        mutate_diff.main(["--plan", "--shard", "1/2"])
    assert leaving.value.code == 2
    assert "argument --shard: not allowed with argument --plan" in capsys.readouterr().err


def test_the_command_reports_a_git_failure(command, monkeypatch, capsys):
    def changed_lines(base: str, cwd: Path, paths: Iterable[str] = ()) -> dict[str, set[int]]:
        raise subprocess.CalledProcessError(128, ["git", "diff", base], stderr="fatal: bad revision\n")

    monkeypatch.setattr(mutate_diff, "changed_lines", changed_lines)
    assert mutate_diff.main(["--base", "nope"]) == 2
    assert capsys.readouterr().err == "git failed: git diff nope\nfatal: bad revision\n\n"


def test_the_command_needs_linux(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    assert mutate_diff.main(["--base", "abc123"]) == 2
    assert capsys.readouterr().err == (
        "mutmut forks one process per mutant: run this on Linux, e.g. in Coder\n")


def test_the_command_explains_itself(capsys):
    with pytest.raises(SystemExit) as leaving:
        mutate_diff.main(["--help"])
    assert leaving.value.code == 0
    usage = " ".join(capsys.readouterr().out.split())   # argparse wraps to the terminal
    assert "] Mutation testing of the lines a branch changed (mutmut 3, Linux only). options:" in usage
    assert "--base BASE commit to diff against (default: merge base with origin/main)" in usage
    assert "--max-children MAX_CHILDREN mutmut workers (default: 2 per CPU)" in usage
    assert ("--time-limit MIN stop mutmut this many minutes after the start and report what it tested "
            "(default: no limit)") in usage
    assert "--shard I/N test only the I-th of N equal parts of the mutants (default: all of them)" in usage
    assert "--plan run nothing: say how many shards the diff is worth, as the step output `shards`" in usage


def test_the_command_wants_a_number_of_workers(capsys):
    with pytest.raises(SystemExit) as leaving:
        mutate_diff.main(["--max-children", "many"])
    assert leaving.value.code == 2
    assert "invalid int value: 'many'" in capsys.readouterr().err


@pytest.mark.parametrize(("module", "package"), [("mutmut", "mutmut"), ("xdist", "pytest-xdist")])
def test_the_command_needs_its_tools(monkeypatch, capsys, module, package):
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *rest: None if name == module else find_spec(name, *rest))
    assert mutate_diff.main(["--base", "abc123"]) == 2
    assert capsys.readouterr().err == f"{package} is missing: pip install -r requirements-dev.lock\n"


# --- a mutant that blocks -------------------------------------------------------

def test_the_guard_times_a_run_out_once_nothing_moves():
    now, left = [100.0], threading.Event()
    codes: list[int] = []

    def leave(code: int) -> None:
        codes.append(code)
        left.set()

    threads = threading.active_count()
    guard = mutate_diff.HangGuard(0.2, lambda: now[0], leave)
    assert threading.active_count() == threads     # no thread for a test to count
    for hook in (guard.pytest_collectreport, guard.pytest_runtest_logstart,
                 guard.pytest_runtest_logreport, guard.pytest_sessionfinish):
        now[0] += 0.15
        hook()
        assert guard.moved == now[0]
    assert not left.wait(0.4)                       # its clock has not moved
    now[0] += 0.25
    assert left.wait(5)
    assert codes == [mutate_diff.TIMEOUT_EXIT_CODE]


def test_the_guard_leaves_with_a_code_mutmut_reads_as_a_timeout():
    from mutmut.stats import status_by_exit_code

    assert status_by_exit_code[mutate_diff.TIMEOUT_EXIT_CODE] == "timeout"
    assert mutate_diff.HANG_LIMIT < mutate_diff.TEST_LIMIT


def test_only_a_mutants_own_run_is_guarded(monkeypatch):
    from mutmut.runners.harness import PytestRunner

    calls: list[tuple[str | None, list[str], dict[str, Any]]] = []

    def run_tests(self: Any, *, mutant_name: str | None, tests: Iterable[str]) -> int:
        return self.execute_pytest([*tests], mutant=mutant_name)

    def execute_pytest(self: Any, params: list[str], mutant: str | None, **kwargs: Any) -> int:
        # mutmut's adds these to what it is given.
        calls.append((mutant, params + self._pytest_add_cli_args, kwargs))
        return 0

    monkeypatch.setattr(PytestRunner, "run_tests", run_tests)
    monkeypatch.setattr(PytestRunner, "execute_pytest", execute_pytest)
    monkeypatch.setattr(mutate_diff, "HangGuard", lambda seconds: f"guard of {seconds}")

    def runner() -> PytestRunner:
        made = object.__new__(PytestRunner)
        made._pytest_add_cli_args = ["-v"]
        return made

    with mutate_diff.hang_guard(7):
        runner().run_tests(mutant_name=None, tests=["a"])           # the forced failure
        runner().run_tests(mutant_name="m", tests=["b"])
    # Only the mutant's run is ended by a test that takes too long.
    assert calls == [(None, ["a", "-v"], {}), ("m", ["b", "-v", "-o", "faulthandler_exit_on_timeout=true"],
                                               {"plugins": ["guard of 7"]})]
    assert PytestRunner.run_tests is run_tests


def test_a_mutant_timed_out_is_read_with_its_diff(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _meta(tmp_path, {"exit_code_by_key": {"arpent.m.x_f__mutmut_2": mutate_diff.TIMEOUT_EXIT_CODE}})
    monkeypatch.setattr(mutate_diff, "_show", lambda key: f"diff of {key}")
    assert mutate_diff.load_mutants("arpent/m.py", {"arpent.m.x_f__mutmut_2": F}) == [
        Mutant("arpent.m.x_f__mutmut_2", "timeout", frozenset(), "diff of arpent.m.x_f__mutmut_2")]


def test_the_summary_names_the_mutants_timed_out():
    timed_out = [Mutant(f"arpent.m.x_f__mutmut_{n}", "timeout", frozenset(), f"diff {n}") for n in (1, 2)]
    assert mutate_diff.summary([], total=3, base="main", timed_out=timed_out) == (
        f"{TITLE}Base `main` : 3 mutants sur les lignes modifiées, aucun ne survit.\n"
        "\n2 mutants bloqués, tués par le délai :\n"
        "\n`arpent.m.x_f__mutmut_1`\n\n```diff\ndiff 1\n```\n"
        "\n`arpent.m.x_f__mutmut_2`\n\n```diff\ndiff 2\n```\n")


def test_the_command_passes_and_names_a_mutant_timed_out(command):
    timed_out = Mutant("arpent.m.x_f__mutmut_1", "timeout", frozenset(), "diff one")
    command.mutants = [timed_out]
    assert mutate_diff.main(["--base", "abc123"]) == 0
    assert command.summary.read_text(encoding="utf-8") == (
        mutate_diff.summary([], total=1, base="abc123", timed_out=[timed_out]) + "\n")


GIVE_BACK = textwrap.dedent("""\
    def give_back(lock, times):
        if times > 0:
            lock.release()
    """)
# A lock the mutant `times > 1` never gives back: the test fails, then its
# fixture waits for ever. The fixture is only told of the lock once give_back has
# returned: mutmut's forced failure, in its own process, must not wait too.
GIVE_BACK_TESTS = textwrap.dedent("""\
    import threading

    import pytest

    from arpent import m


    def held():
        lock = threading.Lock()
        lock.acquire()
        return lock


    @pytest.fixture(scope="{scope}")
    def given_back():
        locks = []
        yield locks
        for lock in locks:
            lock.acquire()


    @pytest.mark.parametrize("turn", [1, 2])
    def test_give_back(given_back, turn):
        lock = held()
        m.give_back(lock, 1)
        given_back.append(lock)
        assert not lock.locked()


    def test_nothing_to_give_back():
        lock = held()
        m.give_back(lock, 0)
        assert lock.locked()
    """)
# mutmut's own limit is 15 times (the time of the covering tests + this many
# seconds): hours, as for a function that minutes of tests cover.
BLOCKING_PROJECT = textwrap.dedent("""\
    [tool.pytest.ini_options]
    testpaths = ["tests"]

    [tool.mutmut]
    source_paths = ["arpent/"]
    timeout_constant = 600
    """)


def _toy_project(root: Path, tests: str) -> None:
    """A repository of its own, with this script and `give_back` not yet written."""
    script = (Path(__file__).resolve().parent.parent / "scripts" / "mutate_diff.py").read_text(encoding="utf-8")
    assert "\nTEST_LIMIT = 60\n" in script
    files = {"scripts/mutate_diff.py": script.replace("\nTEST_LIMIT = 60\n", "\nTEST_LIMIT = 5\n"),
             "arpent/__init__.py": "", "arpent/m.py": "def give_back(lock, times):\n    pass\n",
             "tests/__init__.py": "", "tests/test_m.py": tests,
             "pyproject.toml": BLOCKING_PROJECT, ".gitignore": "mutants-diff/\n__pycache__/\n"}
    for name, content in files.items():
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text(content, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    (root / "arpent" / "m.py").write_text(GIVE_BACK, encoding="utf-8")


# "function": the teardown of the failed test itself. "module": the teardown
# left to the end of the session, which -x reaches with the next test unrun.
# It runs mutmut itself, too long and too heavy inside a mutation run.
@pytest.mark.skipif(sys.platform == "win32", reason="mutmut forks")
@pytest.mark.skipif("MUTANT_UNDER_TEST" in os.environ, reason="runs mutmut inside mutmut")
@pytest.mark.parametrize("scope", ["function", "module"])
def test_a_mutant_that_blocks_after_a_failure_is_timed_out_and_named(tmp_path, scope):
    _toy_project(tmp_path, GIVE_BACK_TESTS.format(scope=scope))
    # Nothing of a mutation or CI run that this suite may itself be in.
    env = {name: value for name, value in os.environ.items()
           if name != "MUTANT_UNDER_TEST" and not name.startswith("GITHUB_")}

    done = subprocess.run(
        [sys.executable, "scripts/mutate_diff.py", "--base", "HEAD", "--time-limit", "1.5", "--max-children", "1"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=400)

    report = done.stdout[done.stdout.index("### Mutation du diff"):]
    assert done.returncode == 0, done.stdout + done.stderr
    assert "1 mutant bloqué, tué par le délai" in report
    assert "`arpent.m.x_give_back__mutmut_2`" in report
    assert "+    if times > 1:" in report


# --- what a justification covers ------------------------------------------------

PRICED = textwrap.dedent("""\
    def f(rows, run):
        # equivalent mutant: SQL keywords are case-insensitive
        return run("price IS NOT NULL", rows > 1)
    """)
PRICED_LINE = '    return run("price IS NOT NULL", rows > 1)'
# Each mutant of its line: the source mutmut says it replaces, and the new line.
LITERAL, CALL, TEST = [3, 15, 3, 34], [3, 11, 3, 45], [3, 36, 3, 44]
PRICED_MUTANTS = {
    "xx": (LITERAL, '    return run("XXprice IS NOT NULLXX", rows > 1)'),
    "lower": (LITERAL, '    return run("price is not null", rows > 1)'),
    "upper": (LITERAL, '    return run("PRICE IS NOT NULL", rows > 1)'),
    "operator": (TEST, '    return run("price IS NOT NULL", rows >= 1)'),
    "no_query": (CALL, '    return run(None, rows > 1)'),
    "no_rows": (CALL, '    return run("price IS NOT NULL", None)'),
    "rows_dropped": (CALL, '    return run("price IS NOT NULL", )'),
    "query_dropped": (CALL, '    return run(rows > 1)'),
}


def _judged(command: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
            source: str, survivors: list[str]) -> int:
    """The command's verdict on `source`, whose `survivors` (of PRICED_MUTANTS)
    mutmut left alive: its files are written, and read for real."""
    shift = source.splitlines().index(PRICED_LINE) + 1 - 3
    keys = {name: f"arpent.m.x_f__mutmut_{n}" for n, name in enumerate(survivors, 1)}
    (tmp_path / "arpent" / "m.py").write_text(source)
    command.changed = {"arpent/m.py": {3 + shift}}
    command.selected = {"arpent/m.py": dict.fromkeys(keys.values(), Function("x_f", 1, 3 + shift, mutable=True))}
    meta = {"exit_code_by_key": dict.fromkeys(keys.values(), 0), "source_span_by_key": {}}
    shows = {}
    for name, key in keys.items():
        (first, start, last, end), line = PRICED_MUTANTS[name]
        meta["source_span_by_key"][key] = [first + shift, start, last + shift, end]
        shows[key] = (f"# {key}: survived\n--- arpent/m.py\n+++ arpent/m.py\n@@ -1,3 +1,3 @@\n"
                      f" def f(rows, run):\n-{PRICED_LINE}\n+{line}\n")

    def run(*argv: str) -> int:
        path = tmp_path / mutate_diff.MUTANTS_DIR / "arpent" / "m.py.meta"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(meta))
        return 0

    monkeypatch.setattr(mutate_diff, "mutmut", run)
    monkeypatch.setattr(mutate_diff, "load_mutants", LOAD_MUTANTS)
    monkeypatch.setattr(mutate_diff, "_show", shows.__getitem__)
    return mutate_diff.main(["--base", "abc123"])


LOAD_MUTANTS = mutate_diff.load_mutants


@pytest.mark.parametrize("neighbour", ["operator", "no_query", "no_rows"])
def test_a_justification_does_not_hide_the_mutant_next_to_the_one_it_is_about(
        command, tmp_path, monkeypatch, neighbour):
    assert _judged(command, tmp_path, monkeypatch, PRICED, ["lower", "upper", neighbour]) == 1
    report = command.summary.read_text(encoding="utf-8")
    assert "**3 survivants**" in report
    assert ("la justification de la ligne 2 (« SQL keywords are case-insensitive ») "
            "couvre 2 endroits au lieu de 1") in report


def test_two_arguments_of_a_call_are_two_places(command, tmp_path, monkeypatch):
    assert _judged(command, tmp_path, monkeypatch, PRICED, ["no_query", "no_rows"]) == 1


# mutmut's two mutants of an argument: None in its place, and it taken away.
@pytest.mark.parametrize("survivors", [["no_rows", "rows_dropped"], ["no_query", "query_dropped"]])
def test_an_argument_replaced_and_dropped_is_one_place(command, tmp_path, monkeypatch, survivors):
    assert _judged(command, tmp_path, monkeypatch, PRICED, survivors) == 0


def test_the_variants_of_one_string_are_one_place(command, tmp_path, monkeypatch):
    assert _judged(command, tmp_path, monkeypatch, PRICED, ["xx", "lower", "upper"]) == 0


def test_a_justification_says_how_many_places_it_covers(command, tmp_path, monkeypatch):
    said = PRICED.replace("equivalent mutant:", "equivalent mutant (2):")
    assert _judged(command, tmp_path, monkeypatch, said, ["lower", "upper", "operator"]) == 0
    assert "justifiés dans le code" in command.summary.read_text(encoding="utf-8")


def test_the_number_a_justification_says_is_not_exceeded(command, tmp_path, monkeypatch):
    said = PRICED.replace("equivalent mutant:", "equivalent mutant (2):")
    assert _judged(command, tmp_path, monkeypatch, said, ["lower", "operator", "no_rows"]) == 1
    assert "couvre 3 endroits au lieu de 2" in command.summary.read_text(encoding="utf-8")


# Shards run on machines of their own: what one justification covers is only
# counted if its mutants all go to the same one.
def test_the_mutants_a_justification_may_cover_go_to_one_shard(mutmut_project, tmp_path):
    (tmp_path / "arpent" / "m.py").write_text(PRICED)
    function = Function("x_f", 1, 3, mutable=True)
    selected = mutate_diff.select_mutants("arpent/m.py", [function], {3})
    together = {key for key, f in selected.items() if f.justified}
    assert together == set(selected) and len(together) > 3
    shards = [Shard(i, 3).of(list(selected), dict.fromkeys(together, "f")) for i in (1, 2, 3)]
    assert sorted(shards, key=len) == [[], [], list(selected)]


def test_the_shards_keep_together_and_still_test_every_mutant_once():
    names = [f"m{n}" for n in range(1, 8)]
    together = {"m2": "g", "m5": "g"}
    assert [Shard(i, 3).of(names, together) for i in (1, 2, 3)] == [
        ["m1", "m4"], ["m2", "m5", "m6"], ["m3", "m7"]]
